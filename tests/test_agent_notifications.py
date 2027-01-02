"""Testes da Etapa 3: eventos inteligentes e notificações de agentes.

Os testes não enviam notificações reais: o ``Gio.Notification`` é construído
apenas dentro do controlador, mas o sender é sempre mockado.  Da mesma forma,
hooks e transcripts são arquivos temporários; nenhum agente real é executado.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from agents.events import (
    AUTHORIZATION,
    AUTHORIZATION_RESOLVED,
    COMPLETED,
    ERROR,
    INTERACTION,
    AgentEvent,
    EventDeduplicator,
    JsonlEventWatcher,
    parse_codex_event_line,
    parse_hook_record,
    parse_opencode_event_record,
)
from agents.notification_hooks import (
    claude_hooks_config,
    create_session_event_file,
    gemini_hooks_config,
    write_opencode_plugin,
    write_recorder_script,
)
from agents.runtime import AgentRuntime
from agents.specs import AgentSpec, AGENTS_BY_ID
from config.settings import Settings
from terminal.tab_manager import TabManager
from ui.notifications import NotificationController

gi = pytest.importorskip("gi")
gi.require_version("Gtk", "3.0")
from gi.repository import GObject, Gtk  # noqa: E402


# --------------------------------------------------------------------- helpers
class FakeAgentSession(GObject.GObject):
    __gtype_name__ = "TermSwarmTestNotificationSession"
    __gsignals__ = {
        "activity": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self, token: str, name: str | None = None) -> None:
        super().__init__()
        self.token = token
        self.name = name or f"Agente {token}"
        self.agent_spec = None
        self.model_id = None
        self.model_display = None

    def set_model(self, model_id, display):
        self.model_id = model_id
        self.model_display = display


class FakeFetch:
    def __call__(self, *args, **kwargs):
        from agents.collectors import CodexFetchResult

        return CodexFetchResult(error="teste isolado")


def make_runtime(tmp_path: Path, *, env_extra: dict | None = None) -> AgentRuntime:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("codex", "claude", "gemini", "opencode"):
        path = bin_dir / name
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)

    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "PATH": str(bin_dir),
        "HOME": str(home),
        "CODEX_HOME": str(tmp_path / "codex-home"),
    }
    if env_extra:
        env.update(env_extra)
    return AgentRuntime(
        tmp_path / "runtime",
        home=str(home),
        env=env,
        codex_fetch=FakeFetch(),
        start_timer=False,
    )


def hook_envelope(kind: str, **event_fields) -> str:
    return json.dumps(
        {
            "schema": "termswarm.hook-event/v1",
            "event_id": f"hook-{kind}-{len(event_fields)}",
            "provider": "test",
            "kind_hint": kind,
            "recorded_at_ns": time.time_ns(),
            "event": event_fields,
        },
        ensure_ascii=False,
    )


def event(
    token: str = "ses-1",
    kind: str = COMPLETED,
    event_id: str = "evt-1",
    provider: str = "claude",
    **kwargs,
) -> AgentEvent:
    return AgentEvent(
        session_token=token,
        provider=provider,
        kind=kind,
        event_id=event_id,
        summary=kwargs.pop("summary", "Resumo de teste."),
        **kwargs,
    )


def append_line(path: Path, line: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


# ----------------------------------------------------------- parsing/hooks
def test_parse_hook_records_for_four_event_types_and_claude_notification():
    completed = parse_hook_record(
        hook_envelope(COMPLETED, hook_event_name="Stop", session_id="claude-1"),
        "claude",
    )
    assert completed.kind == COMPLETED
    assert completed.session_token == ""
    assert completed.data["session_id"] == "claude-1"

    auth = parse_hook_record(
        hook_envelope(
            "claude_notification",
            hook_event_name="Notification",
            notification_type="permission_prompt",
            tool_name="Bash",
        ),
        "claude",
    )
    assert auth.kind == AUTHORIZATION
    assert auth.tool_name == "Bash"
    assert auth.auth_key

    interaction = parse_hook_record(
        hook_envelope(
            INTERACTION,
            hook_event_name="PreToolUse",
            tool_name="AskUserQuestion",
            tool_use_id="tu_123",
        ),
        "claude",
    )
    assert interaction.kind == INTERACTION
    assert interaction.event_id.endswith("tu_123")

    error = parse_hook_record(
        hook_envelope(ERROR, hook_event_name="StopFailure", reason="boom"),
        "claude",
    )
    assert error.kind == ERROR

    # idle_prompt não é pedido de ação e não deve virar notificação.
    idle = parse_hook_record(
        hook_envelope(
            "claude_notification",
            notification_type="idle_prompt",
        ),
        "claude",
    )
    assert idle is None


def test_gemini_notification_is_authorization_but_unknown_notification_is_ignored():
    allowed = parse_hook_record(
        hook_envelope(
            AUTHORIZATION,
            hook_event_name="Notification",
            notification_type="ToolPermission",
            tool_name="write_file",
        ),
        "gemini",
    )
    assert allowed.kind == AUTHORIZATION
    assert allowed.provider == "gemini"

    # O parser do envelope já traz kind authorization; um registro branco de
    # Notification desconhecida não deve inventar evento.
    unknown_raw = json.dumps(
        {
            "hook_event_name": "Notification",
            "notification_type": "SomeFutureType",
            "message": "something happened",
        }
    )
    assert parse_hook_record(unknown_raw, "gemini") is None


def test_parse_opencode_structured_events():
    completed = parse_opencode_event_record(
        json.dumps(
            {
                "id": "evt-done",
                "type": "session.execution.succeeded",
                "data": {"sessionID": "ses_open_1"},
            }
        )
    )
    assert completed.kind == COMPLETED
    assert completed.provider == "opencode"

    failed = parse_opencode_event_record(
        json.dumps(
            {
                "id": "evt-err",
                "type": "session.execution.failed",
                "data": {
                    "sessionID": "ses_open_1",
                    "error": {"type": "provider.auth", "message": "bad"},
                },
            }
        )
    )
    assert failed.kind == ERROR
    assert failed.data["error_type"] == "provider.auth"

    permission = parse_opencode_event_record(
        json.dumps(
            {
                "id": "evt-perm",
                "type": "permission.asked",
                "data": {"sessionID": "ses_open_1", "id": "per_1"},
            }
        )
    )
    assert permission.kind == AUTHORIZATION
    assert "per_1" in permission.auth_key

    form = parse_opencode_event_record(
        json.dumps(
            {
                "type": "form.created",
                "data": {"form": {"id": "form_1", "sessionID": "ses", "title": "Qual?"}},
            }
        )
    )
    assert form.kind == INTERACTION
    assert "Qual?" in form.summary

    assert (
        parse_opencode_event_record(
            json.dumps({"type": "termswarm.plugin_error", "error": "x"})
        )
        is None
    )


def test_parse_codex_event_msg_maps_official_structured_types():
    records = [
        {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "t1"}},
        {
            "type": "event_msg",
            "payload": {
                "type": "exec_approval_request",
                "turn_id": "t1",
                "call_id": "call-1",
            },
        },
        {
            "type": "event_msg",
            "payload": {"type": "request_user_input", "turn_id": "t1", "item_id": "i1"},
        },
        {
            "type": "event_msg",
            "payload": {"type": "stream_error", "turn_id": "t2", "error_type": "boom"},
        },
        {"type": "event_msg", "payload": {"type": "turn_aborted", "turn_id": "t3"}},
    ]
    events = [parse_codex_event_line(json.dumps(item)) for item in records]
    kinds = [item.kind if item else None for item in events]
    assert kinds == [COMPLETED, AUTHORIZATION, INTERACTION, ERROR, None]


def test_jsonl_watcher_reads_only_complete_lines_and_ignores_bad_json(tmp_path):
    path = tmp_path / "events.jsonl"
    path.write_text("", encoding="utf-8")
    watcher = JsonlEventWatcher(path, "claude")

    append_line(
        path,
        hook_envelope(COMPLETED, hook_event_name="Stop"),
    )
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('{"incompleto":')  # sem newline: não pode ser lido ainda
    events = watcher.poll()
    assert len(events) == 1
    assert events[0].kind == COMPLETED

    append_line(path, "não-json")
    append_line(
        path,
        hook_envelope(ERROR, hook_event_name="StopFailure"),
    )
    events = watcher.poll()
    assert [e.kind for e in events] == [ERROR]
    assert watcher.poll() == []


# ------------------------------------------------------------- deduplicação
def test_deduplicator_handles_identity_auth_pending_sessions_and_cleanup():
    dedup = EventDeduplicator()

    assert dedup.accept("s1", event("s1", COMPLETED, "done-1")) is True
    assert dedup.accept("s1", event("s1", COMPLETED, "done-1")) is False

    # Mesmo evento em sessão diferente é legítimo.
    assert dedup.accept("s2", event("s2", COMPLETED, "done-1")) is True

    auth1 = event(
        "s1",
        AUTHORIZATION,
        "auth-primary",
        auth_key="Bash:perm",
    )
    auth_secondary = event(
        "s1",
        AUTHORIZATION,
        "auth-notification",
        auth_key="Bash:perm",
    )
    assert dedup.accept("s1", auth1) is True
    # Sinal secundário da mesma autorização enquanto ela está pendente.
    assert dedup.accept("s1", auth_secondary) is False

    # Tipos diferentes na mesma sessão continuam passando.
    assert dedup.accept("s1", event("s1", INTERACTION, "ask-1")) is True

    # Conclusão/erro encerra o turno e permite nova autorização legítima.
    assert dedup.accept("s1", event("s1", COMPLETED, "done-2")) is True
    new_auth = event(
        "s1",
        AUTHORIZATION,
        "auth-new",
        auth_key="Bash:perm",
    )
    assert dedup.accept("s1", new_auth) is True

    dedup.remove_session("s1")
    assert dedup.accept("s1", event("s1", COMPLETED, "done-1")) is True


def test_authorization_resolved_clears_pending_auth_without_emitting():
    dedup = EventDeduplicator()
    auth = event("s1", AUTHORIZATION, "a1", auth_key="k")
    assert dedup.accept("s1", auth) is True
    resolved = event("s1", AUTHORIZATION_RESOLVED, "r1")
    assert dedup.accept("s1", resolved) is False
    assert dedup.accept("s1", event("s1", AUTHORIZATION, "a2", auth_key="k")) is True


# ------------------------------------------------------------ runtime/hooks
def test_prepare_claude_creates_private_hooks_and_event_watcher(tmp_path):
    runtime = make_runtime(tmp_path)
    spec = AGENTS_BY_ID["claude"]
    prepared = runtime.prepare_session(spec, "tok-claude", str(tmp_path))

    assert prepared.event_watcher is not None
    assert prepared.event_path is not None
    settings = json.loads(prepared.claude_settings_path.read_text(encoding="utf-8"))
    assert settings["statusLine"]["type"] == "command"
    assert {"Stop", "StopFailure", "PermissionRequest", "Notification", "PreToolUse"} <= set(
        settings["hooks"]
    )
    command = settings["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert str(prepared.event_path) in command
    assert "hook_recorder.py" in command
    runtime.shutdown()


def test_prepare_gemini_uses_private_home_merged_settings_and_env(tmp_path):
    original_home = tmp_path / "original-home"
    gemini_dir = original_home / ".gemini"
    gemini_dir.mkdir(parents=True)
    (gemini_dir / "oauth_creds.json").write_text('{"token":"secret"}')
    (gemini_dir / "settings.json").write_text(
        json.dumps({"theme": "dark", "hooks": {"SessionStart": []}})
    )

    runtime = make_runtime(tmp_path, env_extra={"HOME": str(original_home)})
    spec = AGENTS_BY_ID["gemini"]
    prepared = runtime.prepare_session(spec, "tok-gemini", str(tmp_path))

    gemini_home = Path(prepared.env["GEMINI_CLI_HOME"])
    settings_path = gemini_home / ".gemini" / "settings.json"
    data = json.loads(settings_path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert {"AfterAgent", "Notification", "PreToolUse"} <= set(data["hooks"])
    # Credenciais originais são preservadas via symlink, sem edição global.
    assert (gemini_home / ".gemini" / "oauth_creds.json").is_symlink()
    assert prepared.event_watcher is not None
    runtime.shutdown()


def test_prepare_opencode_uses_standalone_plugin_and_config_content(tmp_path):
    runtime = make_runtime(tmp_path)
    spec = AGENTS_BY_ID["opencode"]
    prepared = runtime.prepare_session(spec, "tok-open", str(tmp_path))

    assert prepared.command == "opencode --standalone"
    config = json.loads(prepared.env["OPENCODE_CONFIG_CONTENT"])
    plugin_path = Path(config["plugins"][0]["package"])
    assert plugin_path.joinpath("index.js").is_file()
    assert str(prepared.event_path) in plugin_path.joinpath("index.js").read_text()
    assert prepared.event_watcher is not None
    runtime.shutdown()


def test_hook_recorder_script_is_silent_valid_json_for_gemini_and_sanitizes(tmp_path):
    recorder = write_recorder_script(tmp_path)
    claude_event = tmp_path / "claude.jsonl"
    gemini_event = tmp_path / "gemini.jsonl"

    payload = {
        "hook_event_name": "Notification",
        "notification_type": "ToolPermission",
        "tool_name": "write_file",
        "secret": "não deve ser gravado",
        "tool_input": {"content": "segredo"},
    }
    claude = subprocess.run(
        [sys.executable, str(recorder), str(claude_event), "claude", "authorization"],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=10,
    )
    assert claude.returncode == 0
    assert claude.stdout == b""
    record = json.loads(claude_event.read_text().splitlines()[0])
    assert record["event"]["tool_name"] == "write_file"
    assert "secret" not in record["event"]
    assert "tool_input" not in record["event"]

    gemini = subprocess.run(
        [sys.executable, str(recorder), str(gemini_event), "gemini", "authorization"],
        input=json.dumps(payload).encode(),
        capture_output=True,
        timeout=10,
    )
    assert gemini.returncode == 0
    assert json.loads(gemini.stdout.decode()) == {}
    assert gemini_event.exists()


@pytest.mark.parametrize(
    ("provider", "line", "expected_kind"),
    [
        (
            "claude",
            hook_envelope(COMPLETED, hook_event_name="Stop", session_id="c1"),
            COMPLETED,
        ),
        (
            "gemini",
            hook_envelope(AUTHORIZATION, notification_type="ToolPermission"),
            AUTHORIZATION,
        ),
        (
            "opencode",
            json.dumps(
                {
                    "type": "session.execution.failed",
                    "id": "e1",
                    "data": {"sessionID": "x", "error": {"type": "boom"}},
                }
            ),
            ERROR,
        ),
    ],
)
def test_runtime_emits_structured_hook_events_once(
    tmp_path, provider, line, expected_kind
):
    runtime = make_runtime(tmp_path)
    spec = AGENTS_BY_ID[provider]
    session = FakeAgentSession(f"token-{provider}")
    prepared = runtime.prepare_session(spec, session.token, str(tmp_path))
    runtime.attach_session(session, prepared)
    entry = runtime._sessions[session.token]

    received: list[AgentEvent] = []
    runtime.connect("agent-event", lambda _r, event: received.append(event))

    # Duas cópias da mesma linha/ID não podem gerar duas notificações.
    append_line(prepared.event_path, line)
    append_line(prepared.event_path, line)
    runtime._poll_event_watcher(entry)

    assert len(received) == 1
    assert received[0].kind == expected_kind
    assert received[0].session_token == session.token
    assert received[0].provider == provider

    runtime.detach_session(session)
    assert session.token not in runtime._sessions
    runtime.shutdown()


def test_codex_transcript_events_are_detected_and_deduplicated(tmp_path):
    codex_home = tmp_path / "codex-home"
    sessions = codex_home / "sessions" / "2026" / "01" / "02"
    sessions.mkdir(parents=True)
    cwd = tmp_path / "proj"
    cwd.mkdir()
    transcript = sessions / "rollout-test.jsonl"

    def msg(payload):
        return json.dumps({"type": "event_msg", "payload": payload})

    transcript.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "type": "session_meta",
                        "payload": {"cwd": str(cwd), "id": "codex-session"},
                    }
                ),
                msg({"type": "task_complete", "turn_id": "turn-1"}),
                msg({"type": "task_complete", "turn_id": "turn-1"}),
                msg(
                    {
                        "type": "exec_approval_request",
                        "turn_id": "turn-1",
                        "call_id": "call-1",
                    }
                ),
                msg(
                    {
                        "type": "request_user_input",
                        "turn_id": "turn-1",
                        "item_id": "item-1",
                    }
                ),
                msg({"type": "stream_error", "turn_id": "turn-2"}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    runtime = make_runtime(tmp_path, env_extra={"CODEX_HOME": str(codex_home)})
    session = FakeAgentSession("token-codex")
    prepared = runtime.prepare_session(AGENTS_BY_ID["codex"], session.token, str(cwd))
    runtime.attach_session(session, prepared)
    entry = runtime._sessions[session.token]

    received: list[AgentEvent] = []
    runtime.connect("agent-event", lambda _r, event: received.append(event))
    runtime._poll_watcher(entry)

    assert [event.kind for event in received] == [
        COMPLETED,
        AUTHORIZATION,
        INTERACTION,
        ERROR,
    ]
    assert all(event.provider == "codex" for event in received)
    runtime.shutdown()


def test_gemini_plain_error_words_are_not_heuristic_events(tmp_path):
    # O Gemini 0.74 não expõe hook estável de erro; texto de transcript não
    # pode virar notificação apenas por conter "error"/"failed".
    path = tmp_path / "gemini-events.jsonl"
    path.write_text(
        json.dumps(
            {
                "type": "gemini",
                "content": "Error: something failed while running the tool",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    watcher = JsonlEventWatcher(path, "gemini")
    assert watcher.poll() == []


def test_activity_silence_and_unknown_agent_never_create_event(tmp_path):
    runtime = make_runtime(tmp_path)

    claude = FakeAgentSession("silent-claude")
    prepared = runtime.prepare_session(AGENTS_BY_ID["claude"], claude.token, str(tmp_path))
    runtime.attach_session(claude, prepared)

    unknown_spec = AgentSpec(
        id="hypothetical",
        label="Hypothetical",
        menu_label="Hypothetical",
        provider="hypothetical",
        provider_label="",
        command="hypothetical-agent",
    )
    unknown = FakeAgentSession("silent-unknown")
    unknown.agent_spec = unknown_spec
    unknown_prepared = runtime.prepare_session(unknown_spec, unknown.token, str(tmp_path))
    assert unknown_prepared.event_watcher is None
    runtime.attach_session(unknown, unknown_prepared)

    received: list[AgentEvent] = []
    runtime.connect("agent-event", lambda _r, event: received.append(event))

    for _ in range(5):
        claude.emit("activity")
        unknown.emit("activity")
        runtime.note_activity(claude)
        runtime.note_activity(unknown)
        runtime._tick_body()

    assert received == []
    runtime.shutdown()


# ------------------------------------------------------------ controlador UI
def test_notification_controller_respects_master_type_and_sound_settings():
    sender = MagicMock()
    sound = MagicMock()
    settings = Settings(
        notifications_enabled=True,
        notify_completed=True,
        notify_authorization=False,
        notify_interaction=True,
        notify_error=True,
        notification_sound_enabled=True,
    )
    controller = NotificationController(
        object(), settings, sender=sender, sound_player=sound
    )

    assert controller.dispatch(event(kind=COMPLETED, event_id="c")) is True
    assert controller.dispatch(event(kind=AUTHORIZATION, event_id="a")) is False
    assert sound.call_count == 1
    assert sender.call_count == 1
    notification_id, notification = sender.call_args.args
    assert notification_id.startswith("termswarm:ses-1:")
    assert "concluída" in controller.sent[0][2].lower()
    assert "Sessão do agente" in controller.sent[0][3]
    assert notification is not None

    settings.notifications_enabled = False
    assert controller.dispatch(event(kind=ERROR, event_id="e")) is False
    assert sender.call_count == 1
    assert sound.call_count == 1


def test_notification_controller_clear_session_withdraws_ids():
    withdraw = MagicMock()
    controller = NotificationController(
        object(),
        Settings(),
        sender=MagicMock(),
        withdrawer=withdraw,
        sound_player=MagicMock(),
    )
    controller.dispatch(event("s9", COMPLETED, "c1"))
    controller.dispatch(event("s9", ERROR, "e1"))
    controller.clear_session("s9")
    assert withdraw.call_count == 2
    controller.clear_session("s9")
    assert withdraw.call_count == 2


# ------------------------------------------------------------ modelo/aba UI
def test_tab_manager_notification_state_survives_strip_rebuild():
    manager = TabManager()
    manager.register_anchor("ses", "ses", "Claude")
    tab = manager.anchor_tab("ses")
    manager.set_notification("ses", AUTHORIZATION, "Aprove?", tab.id)

    assert tab.notification_kind == AUTHORIZATION
    assert manager.active_tab("ses").notification_kind == AUTHORIZATION

    manager.clear_notification(tab.id)
    assert tab.notification_kind is None

    manager.set_notification("ses", COMPLETED, "Pronto")
    manager.clear_session_notifications("ses")
    assert manager.anchor_tab("ses").notification_kind is None


@pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="TabStrip requer GTK.",
)
def test_tab_strip_renders_notification_class_and_dot():
    from ui.tab_strip import TabStrip

    manager = TabManager()
    manager.register_anchor("ses", "ses", "Claude")
    manager.set_notification("ses", ERROR, "Falhou")
    tab = manager.anchor_tab("ses")

    strip = TabStrip(
        on_select=lambda _id: None,
        on_close=lambda _id: None,
        on_new=lambda: None,
        on_rename=lambda _id, _title: None,
    )
    strip.set_tabs(manager.tabs_for("ses"), tab.id)
    widgets = strip._chips[tab.id]
    classes = widgets["event_box"].get_style_context().list_classes()
    assert "has-notification" in classes
    assert "notify-error" in classes
    assert widgets["notify_dot"].get_visible()
    assert "notify-error" in widgets["notify_dot"].get_style_context().list_classes()


# ------------------------------------------------------------ preferências
def test_notifications_preferences_section_exposes_all_controls():
    from ui.preferences import _build_notifications_section

    parent = types.SimpleNamespace(settings=Settings())
    section, controls = _build_notifications_section(parent)
    assert section is not None
    assert controls["master"].get_active() is True
    assert set(controls["types"]) == {
        "notify_completed",
        "notify_authorization",
        "notify_interaction",
        "notify_error",
    }
    controls["master"].set_active(False)
    assert all(not check.get_sensitive() for check in controls["types"].values())
    assert not controls["sound"].get_sensitive()


def test_settings_notification_defaults_and_old_config_compatibility():
    assert Settings().notifications_enabled is True
    assert Settings().notify_completed is True
    assert Settings().notification_sound_enabled is True

    old_payload = {
        "sidebar_width": 300,
        "font_family": "Mono",
        "font_size": 12,
        "scrollback_lines": 5000,
        "window_width": 1000,
        "window_height": 700,
        "window_maximized": False,
        "dont_show_close_confirmation": False,
        "confirm_terminal_deletion": True,
        "theme_name": "galaxy",
        "restore_workspace": False,
    }
    restored = Settings.from_dict(old_payload)
    assert restored.notifications_enabled is True
    assert restored.notify_error is True
    assert restored.theme_name == "galaxy"
    assert restored.restore_workspace is False

    customized = Settings.from_dict(
        {
            "notifications_enabled": False,
            "notify_completed": False,
            "notification_sound_enabled": False,
        }
    )
    assert customized.notifications_enabled is False
    assert customized.notify_completed is False
    assert customized.notification_sound_enabled is False
    assert "notifications_enabled" in customized.to_dict()


def test_detach_disconnects_session_activity_signal_and_clears_dedup(tmp_path):
    runtime = make_runtime(tmp_path)
    session = MagicMock()
    session.token = "mock-token"
    session.connect.return_value = 4321
    prepared = runtime.prepare_session(AGENTS_BY_ID["claude"], session.token, str(tmp_path))

    runtime.attach_session(session, prepared)
    runtime._event_deduplicator.accept(
        session.token, event(session.token, COMPLETED, "done")
    )
    runtime.detach_session(session)

    session.disconnect.assert_called_once_with(4321)
    assert session.token not in runtime._event_deduplicator._seen
    runtime.shutdown()


# ------------------------------------------------------------ preferências UI
@pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Preferências requerem GTK.",
)
def test_preferences_apply_persists_notification_toggles(monkeypatch):
    from ui import preferences as preferences_ui

    saved: list[tuple[str, object]] = []
    monkeypatch.setattr(
        preferences_ui,
        "set_setting",
        lambda key, value: saved.append((key, value)) or True,
    )

    parent = Gtk.Window()
    parent.settings = Settings()

    def fake_run(dialog):
        switches: list[Gtk.Switch] = []
        checks: list[Gtk.CheckButton] = []
        buttons: list[Gtk.Button] = []

        def collect(widget):
            if isinstance(widget, Gtk.Switch):
                switches.append(widget)
            elif isinstance(widget, Gtk.CheckButton):
                checks.append(widget)
            elif isinstance(widget, Gtk.Button):
                buttons.append(widget)
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    collect(child)

        collect(dialog)
        # Ordem estável do diálogo: confirmação, master de notificações, som,
        # restauração do workspace.
        switches[1].set_active(False)
        checks[0].set_active(False)  # notify_completed
        apply_button = next(b for b in buttons if b.get_label() == "Aplicar")
        apply_button.clicked()
        return Gtk.ResponseType.CLOSE

    monkeypatch.setattr(preferences_ui.Gtk.Dialog, "run", fake_run)
    try:
        preferences_ui.show_preferences(parent)
    finally:
        parent.destroy()

    values = dict(saved)
    assert values["notifications_enabled"] is False
    assert values["notify_completed"] is False
    assert values["notify_authorization"] is True
    assert values["notification_sound_enabled"] is True
    assert parent.settings.notifications_enabled is False
    assert parent.settings.notify_completed is False


# ------------------------------------------------------------ integração janela
@pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="MainWindow requer GTK/VTE.",
)
def test_main_window_highlights_background_session_and_clears_on_access(tmp_path):
    from ui.main_window import MainWindow

    class FakeApp:
        def add_window(self, _window):
            return None

        def quit(self):
            return None

    class FakeStorage:
        def save(self, _settings):
            return True

    runtime_dir = tmp_path / "window-runtime"
    runtime_dir.mkdir()
    win = MainWindow(FakeApp(), Settings(), FakeStorage(), runtime_dir)
    win.notification_controller._sender = MagicMock()
    win.notification_controller._sound_player = MagicMock()

    try:
        first = win.manager.create_session()
        second = win.manager.create_session()
        assert first is not None and second is not None
        assert win.manager.active.token == second.token

        completed = event(first.token, COMPLETED, "win-done", provider="gemini")
        win.agent_runtime.emit("agent-event", completed)

        anchor = win.tab_manager.anchor_tab(first.token)
        assert anchor.notification_kind == COMPLETED
        row = win.sidebar.row_for(first)
        assert row is not None
        assert "notify-completed" in row.get_style_context().list_classes()

        # Acesso à sessão remove o destaque da aba ativa/âncora e da sidebar.
        win.manager.set_active(first)
        Gtk.main_iteration_do(False)
        assert win.tab_manager.anchor_tab(first.token).notification_kind is None
        assert "notify-completed" not in row.get_style_context().list_classes()
    finally:
        win.close_app()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not win._shutdown_finished:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.02)
