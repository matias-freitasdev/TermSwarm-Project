"""Testes de sessões de agente no SessionManager e no TerminalSession."""

from __future__ import annotations

import pytest
from gi.repository import GObject

from agents.runtime import PreparedAgent
from agents.specs import AGENTS_BY_ID
from config.settings import Settings
from terminal.process_manager import ProcessManager
from terminal.session_manager import SessionManager
from terminal.shell_integration import ShellIntegration
from terminal import session_manager as session_manager_module
from terminal.terminal_session import TerminalSession


class FakeSession(GObject.GObject):
    __gtype_name__ = "TermSwarmTestFakeManagedSession"
    __gsignals__ = {
        "exited": (GObject.SignalFlags.RUN_LAST, None, (int,)),
        "spawn-failed": (GObject.SignalFlags.RUN_LAST, None, (str,)),
        "model-changed": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    instances: list["FakeSession"] = []

    def __init__(self, **kwargs) -> None:
        super().__init__()
        self.kwargs = kwargs
        self.number = kwargs["number"]
        self.token = kwargs["token"]
        self.name = kwargs["name"]
        self.home = kwargs["home"]
        self.agent_spec = kwargs.get("agent_spec")
        self.initial_command = kwargs.get("initial_command")
        self.started = False
        self.terminated = False
        self.disposed = False
        self.model_id = None
        self.model_display = None
        FakeSession.instances.append(self)

    def start(self) -> None:
        self.started = True

    def terminate(self, callback) -> None:
        self.terminated = True
        callback()

    def dispose(self) -> None:
        self.disposed = True

    def set_model(self, model_id, display):
        self.model_id = model_id
        self.model_display = display
        self.emit("model-changed")


class FakeRuntime:
    def __init__(self, installed: set[str]) -> None:
        self.installed = installed
        self.prepared_calls: list[tuple] = []
        self.attached: list[tuple] = []
        self._detached_tokens: set[str] = set()
        self.detached: list[str] = []

    def find_executable(self, spec):
        if spec.id in self.installed:
            return f"/usr/bin/{spec.command}"
        return None

    def is_installed(self, spec):
        return self.find_executable(spec) is not None

    def prepare_session(self, spec, token, cwd):
        self.prepared_calls.append((spec.id, token, cwd))
        if spec.id == "gemini":
            command = f"gemini --session-id fake-uuid-{token}"
        elif spec.id == "claude":
            command = f"claude --settings /tmp/fake-{token}.json"
        else:
            command = spec.command
        return PreparedAgent(spec=spec, provider=spec.provider, command=command)

    def attach_session(self, session, prepared):
        self.attached.append((session, prepared))

    def detach_session(self, session):
        # Detalha uma única vez cada sessão (o runtime real é idempotente).
        if session.token in self._detached_tokens:
            return
        self._detached_tokens.add(session.token)
        self.detached.append(session.token)


@pytest.fixture(autouse=True)
def _reset_instances():
    FakeSession.instances = []
    yield
    FakeSession.instances = []


def _manager(tmp_path, monkeypatch, runtime):
    monkeypatch.setattr(session_manager_module, "TerminalSession", FakeSession)
    integration = ShellIntegration(tmp_path / "shell", home=str(tmp_path))
    manager = SessionManager(
        settings=Settings(),
        shell_path="/bin/bash",
        home=str(tmp_path),
        integration=integration,
        process_manager=ProcessManager(),
        agent_runtime=runtime,
    )
    return manager


def test_manager_creates_opencode_session_without_model_detection(tmp_path, monkeypatch):
    runtime = FakeRuntime(installed={"opencode"})
    manager = _manager(tmp_path, monkeypatch, runtime)

    session = manager.create_session(agent=AGENTS_BY_ID["opencode"])
    assert session is not None
    assert session.name == "OpenCode"
    assert session.agent_spec is AGENTS_BY_ID["opencode"]
    # OpenCode não tem integração de modelo no TermSwarm: apenas o nome.
    assert session.model_id is None
    assert session.model_display is None
    assert session.initial_command == "opencode"
    assert runtime.prepared_calls == [("opencode", session.token, str(tmp_path))]


def test_manager_never_creates_session_for_missing_agent(tmp_path, monkeypatch):
    runtime = FakeRuntime(installed=set())
    manager = _manager(tmp_path, monkeypatch, runtime)
    added = []
    manager.connect("session-added", lambda _m, s: added.append(s))

    assert manager.create_session(agent=AGENTS_BY_ID["codex"]) is None
    assert manager.sessions == []
    assert added == []
    assert runtime.prepared_calls == []
    assert FakeSession.instances == []


def test_manager_creates_independent_agent_sessions_with_real_command(tmp_path, monkeypatch):
    runtime = FakeRuntime(installed={"gemini", "claude"})
    manager = _manager(tmp_path, monkeypatch, runtime)
    added = []
    active_events = []
    updated = []
    manager.connect("session-added", lambda _m, s: added.append(s))
    manager.connect("active-changed", lambda _m, s: active_events.append(s))
    manager.connect("session-updated", lambda _m, s: updated.append(s))

    normal = manager.create_session()
    assert normal.name == "Terminal 1"
    assert normal.initial_command is None
    assert normal.agent_spec is None
    assert normal.number == 1
    assert normal.started

    gemini = manager.create_session(agent=AGENTS_BY_ID["gemini"])
    assert gemini is not None
    assert gemini.name == "Gemini"
    assert gemini.agent_spec is AGENTS_BY_ID["gemini"]
    assert gemini.initial_command.startswith("gemini --session-id fake-uuid-")
    assert gemini.number == 2
    assert gemini.started
    assert runtime.prepared_calls == [("gemini", gemini.token, str(tmp_path))]
    assert runtime.attached[0][0] is gemini
    prepared = runtime.attached[0][1]
    assert prepared.provider == "gemini"
    assert prepared.command == gemini.initial_command

    claude = manager.create_session(agent=AGENTS_BY_ID["claude"])
    assert claude.name == "Claude Code"
    assert "claude --settings" in claude.initial_command
    assert claude.number == 3
    assert runtime.attached[-1][0] is claude

    # Numeração global monotônica e sessões independentes.
    another = manager.create_session()
    assert another.name == "Terminal 4"
    assert another is not normal
    assert [s.token for s in manager.sessions] == [
        normal.token,
        gemini.token,
        claude.token,
        another.token,
    ]
    assert [s for s in added] == [normal, gemini, claude, another]
    assert manager.active is another

    # Atualização de modelo de uma sessão propaga session-updated só dela.
    gemini.set_model("gemini-3.8-flash", "3.8 Flash")
    assert updated == [gemini]

    # Fechar a sessão de agente desanexa do runtime e encerra só ela.
    manager.close_session(gemini)
    assert runtime.detached == [gemini.token]
    assert gemini.terminated and gemini.disposed
    assert gemini not in manager.sessions
    assert [s for s in manager.sessions] == [normal, claude, another]
    assert normal.terminated is False
    assert claude.terminated is False

    # Desligamento desanexa e encerra todas as restantes.
    finished = []
    manager.shutdown(lambda: finished.append(True))
    assert finished == [True]
    assert sorted(runtime.detached) == sorted([gemini.token, claude.token, normal.token, another.token])
    assert all(s.terminated and s.disposed for s in (normal, claude, another))
    assert manager.create_session() is None
    assert manager.sessions == []


def test_manager_fallback_without_runtime_checks_installation_and_quotes(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gemini_bin = bin_dir / "gemini"
    gemini_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gemini_bin.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    # A descoberta robusta também procura em diretórios do HOME; isola o HOME
    # temporário para que a máquina real do desenvolvedor não vaze no teste.
    monkeypatch.setenv("HOME", str(tmp_path))

    monkeypatch.setattr(session_manager_module, "TerminalSession", FakeSession)
    integration = ShellIntegration(tmp_path / "shell", home=str(tmp_path))
    manager = SessionManager(
        settings=Settings(),
        shell_path="/bin/bash",
        home=str(tmp_path),
        integration=integration,
        process_manager=ProcessManager(),
        agent_runtime=None,
    )
    session = manager.create_session(agent=AGENTS_BY_ID["gemini"])
    assert session is not None
    assert session.initial_command == "gemini"
    assert session.kwargs.get("initial_command") == "gemini"

    assert manager.create_session(agent=AGENTS_BY_ID["codex"]) is None
    assert len(manager.sessions) == 1


# ------------------------------------------------- TerminalSession (modelo)
def _make_real_terminal_session(tmp_path, **kwargs) -> TerminalSession:
    integration = ShellIntegration(tmp_path / "shell", home=str(tmp_path))
    return TerminalSession(
        number=kwargs.pop("number", 1),
        token=kwargs.pop("token", "tok-1"),
        home=str(tmp_path),
        shell_path="/bin/bash",
        integration=integration,
        process_manager=ProcessManager(),
        settings=Settings(),
        **kwargs,
    )


def test_terminal_session_model_updates_agent_name_and_emits(tmp_path):
    spec = AGENTS_BY_ID["gemini"]
    session = _make_real_terminal_session(
        tmp_path, agent_spec=spec, name=spec.label, initial_command="echo oi"
    )
    changes = []
    session.connect("model-changed", lambda _s: changes.append(session.name))
    session.set_model("gemini-3.8-flash", "3.8 Flash")
    assert session.name == "Gemini — 3.8 Flash"
    assert changes == ["Gemini — 3.8 Flash"]
    # Mesmo modelo não reemite.
    session.set_model("gemini-3.8-flash", "3.8 Flash")
    assert changes == ["Gemini — 3.8 Flash"]
    # Sem modelo identificado, volta a exibir apenas o nome do agente.
    session.set_model(None, None)
    assert session.name == "Gemini"
    assert changes == ["Gemini — 3.8 Flash", "Gemini"]
    session.dispose()


def test_terminal_session_normal_keeps_name_on_set_model(tmp_path):
    session = _make_real_terminal_session(tmp_path)
    session.set_model("modelo-x", "Modelo X")
    assert session.name == "Terminal 1"
    session.dispose()


def test_terminal_session_feeds_initial_command_into_real_shell_input(tmp_path):
    session = _make_real_terminal_session(
        tmp_path, initial_command="gemini --session-id 123"
    )
    fed = []

    class FakeTerminal:
        def feed_child(self, payload):
            fed.append(payload)

    real_terminal = session.terminal
    session.terminal = FakeTerminal()
    session._feed_initial_command()
    assert fed == [b"gemini --session-id 123\r"]
    # Envia apenas uma vez.
    session._feed_initial_command()
    assert len(fed) == 1

    # Sessão descartada não envia comando.
    session.terminal = real_terminal
    session._disposed = True
    session._pending_initial_command = "echo tarde"
    session._feed_initial_command()
    assert len(fed) == 1
    session.dispose()


def test_terminal_session_without_initial_command_does_nothing(tmp_path):
    session = _make_real_terminal_session(tmp_path)
    fed = []

    class FakeTerminal:
        def feed_child(self, payload):
            fed.append(payload)

    real_terminal = session.terminal
    session.terminal = FakeTerminal()
    session._feed_initial_command()
    assert fed == []
    session.terminal = real_terminal
    session.dispose()
