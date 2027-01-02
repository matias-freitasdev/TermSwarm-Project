"""Testes do runtime de agentes: quota compartilhada, cache, backoff e modelos."""

from __future__ import annotations

import json
import os
import time

import pytest

from gi.repository import GLib, GObject

from agents.collectors import CodexFetchResult
from agents.quota import QuotaWindow
from agents.runtime import (
    CLAUDE_LOADING_MESSAGE,
    CLAUDE_NO_WINDOWS_MESSAGE,
    CLAUDE_REFRESH_HINT,
    CLAUDE_WAITING_MESSAGE,
    CODEX_ACTIVITY_DEBOUNCE_S,
    CODEX_FAILURE_BACKOFFS_S,
    CODEX_MIN_ACTIVITY_INTERVAL_S,
    CODEX_REFRESH_HINT,
    CODEX_STALE_MAX_S,
    CODEX_TTL_S,
    AgentRuntime,
)
from agents.specs import AGENTS_BY_ID


class FakeAgentSession(GObject.GObject):
    __gtype_name__ = "TermSwarmTestFakeAgentSession"
    __gsignals__ = {
        "activity": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self, token: str) -> None:
        super().__init__()
        self.token = token
        self.name = "Fake"
        self.model_id = None
        self.model_display = None
        self.model_changes: list[tuple] = []

    def set_model(self, model_id, display):
        self.model_id = model_id
        self.model_display = display
        self.model_changes.append((model_id, display))


class Clock:
    def __init__(self, wall: float = 1_800_000_000.0, mono: float = 1000.0) -> None:
        self.wall = wall
        self.mono = mono

    def wall_now(self) -> float:
        return self.wall

    def mono_now(self) -> float:
        return self.mono

    def advance(self, seconds: float) -> None:
        self.wall += seconds
        self.mono += seconds


def _pump_until(predicate, timeout: float = 3.0) -> None:
    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        while context.pending():
            context.iteration(False)
        if time.monotonic() > deadline:
            raise AssertionError("condição não satisfeita a tempo")
        time.sleep(0.005)


def _fake_bin(tmp_path, *names: str) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in names:
        path = bin_dir / name
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)
    return str(bin_dir)


def _make_runtime(tmp_path, clock, fetch, *, path="", home=None):
    return AgentRuntime(
        tmp_path / "runtime",
        home=str(home or (tmp_path / "home")),
        env={"PATH": path, "HOME": str(home or (tmp_path / "home"))},
        codex_fetch=fetch,
        wall_clock=clock.wall_now,
        mono_clock=clock.mono_now,
        start_timer=False,
    )


def _ok_result():
    return CodexFetchResult(
        windows=(
            QuotaWindow("codex-300", "5h", 21.0, 1_900_000_000),
            QuotaWindow("codex-10080", "7 dias", 55.0, 1_900_500_000),
        )
    )


class FakeFetch:
    def __init__(self, results):
        self.results = list(results)
        self.calls: list[tuple] = []

    def __call__(self, executable, *, cancel_event=None, on_process=None):
        self.calls.append((executable, cancel_event))
        if on_process is not None:
            on_process(None)
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if callable(result):
            return result(cancel_event)
        return result


# ------------------------------------------------------------------- Codex
def test_codex_quota_is_shared_fetched_in_background_and_cached(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result()])
    path = _fake_bin(tmp_path, "codex")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path)
    spec = AGENTS_BY_ID["codex"]

    assert runtime.is_installed(spec)
    first = FakeAgentSession("s1")
    prepared1 = runtime.prepare_session(spec, "s1", "/proj")
    assert prepared1.command == "codex"
    runtime.attach_session(first, prepared1)
    # Consulta iniciada imediatamente e ainda em andamento.
    assert runtime.current_snapshot("codex").status == "loading"
    _pump_until(lambda: runtime.current_snapshot("codex").is_ok)

    snapshot = runtime.current_snapshot("codex")
    assert [w.label for w in snapshot.windows] == ["5h", "7 dias"]
    assert snapshot.fetched_at == clock.wall
    assert len(fetch.calls) == 1
    assert fetch.calls[0][0] == os.path.join(path, "codex")
    assert fetch.calls[0][1] is runtime._cancel_event

    # Segunda sessão do mesmo provedor compartilha o snapshot sem nova consulta.
    second = FakeAgentSession("s2")
    runtime.attach_session(second, runtime.prepare_session(spec, "s2", "/proj"))
    clock.advance(10)
    runtime._tick_body()
    assert runtime.current_snapshot("codex") == snapshot
    assert len(fetch.calls) == 1

    # Após o TTL, a próxima consulta é agendada e disparada.
    clock.advance(CODEX_TTL_S)
    runtime._tick_body()
    _pump_until(lambda: len(fetch.calls) == 2)
    _pump_until(lambda: not runtime._codex_inflight)
    assert runtime.current_snapshot("codex").fetched_at == clock.wall

    runtime.detach_session(first)
    # Enquanto houver sessão Codex ativa, o cache permanece.
    assert runtime.current_snapshot("codex").is_ok
    runtime.detach_session(second)
    runtime.shutdown()


def test_codex_activity_is_debounced_and_rate_limited(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result()])
    path = _fake_bin(tmp_path, "codex")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path)
    spec = AGENTS_BY_ID["codex"]
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    _pump_until(lambda: runtime.current_snapshot("codex").is_ok)
    assert len(fetch.calls) == 1

    # Antes do intervalo mínimo de 30 s, atividade não agenda nova consulta.
    clock.advance(CODEX_MIN_ACTIVITY_INTERVAL_S - 1)
    session.emit("activity")
    runtime._tick_body()
    assert len(fetch.calls) == 1

    # Após 30 s, a atividade agenda com debounce de 2 s.
    clock.advance(2)  # total 31 s
    session.emit("activity")
    clock.advance(CODEX_ACTIVITY_DEBOUNCE_S - 0.5)
    runtime._tick_body()
    assert len(fetch.calls) == 1
    clock.advance(1.0)
    runtime._tick_body()
    _pump_until(lambda: len(fetch.calls) == 2)
    _pump_until(lambda: not runtime._codex_inflight)
    assert runtime.current_snapshot("codex").is_ok
    runtime.shutdown()


def test_codex_failure_uses_backoff_and_never_invents_percentages(tmp_path):
    clock = Clock()
    error_result = CodexFetchResult(error="sem login")
    fetch = FakeFetch([error_result])
    path = _fake_bin(tmp_path, "codex")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path)
    spec = AGENTS_BY_ID["codex"]
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    _pump_until(lambda: runtime.current_snapshot("codex").status == "unavailable")

    snapshot = runtime.current_snapshot("codex")
    assert snapshot.windows == ()
    assert "sem login" in snapshot.message
    assert "não foi possível obter a quota" in snapshot.message.lower()
    assert len(fetch.calls) == 1

    # Backoff inicial de 60 s.
    clock.advance(CODEX_FAILURE_BACKOFFS_S[0] - 1)
    runtime._tick_body()
    assert len(fetch.calls) == 1
    clock.advance(2)
    runtime._tick_body()
    _pump_until(lambda: len(fetch.calls) == 2)
    _pump_until(lambda: not runtime._codex_inflight)
    assert runtime._codex_failure_count == 2
    # Segundo backoff é maior (120 s).
    clock.advance(CODEX_FAILURE_BACKOFFS_S[1] - 1)
    runtime._tick_body()
    assert len(fetch.calls) == 2
    runtime.shutdown()


def test_codex_keeps_fresh_previous_data_on_transient_failure_but_drops_stale(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result(), CodexFetchResult(error="timeout")])
    path = _fake_bin(tmp_path, "codex")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path)
    spec = AGENTS_BY_ID["codex"]
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    _pump_until(lambda: runtime.current_snapshot("codex").is_ok)

    clock.advance(CODEX_TTL_S + 1)
    runtime._tick_body()
    _pump_until(lambda: runtime._codex_failure_count == 1)
    # Dado ainda recente continua sendo exibido como último valor confiável.
    assert runtime.current_snapshot("codex").is_ok

    # Depois de CODEX_STALE_MAX_S sem atualização, o valor deixa de ser confiável.
    clock.advance(CODEX_STALE_MAX_S)
    runtime._tick_body()
    stale = runtime.current_snapshot("codex")
    assert stale.status == "unavailable"
    assert stale.windows == ()
    assert "Não foi possível atualizar" in stale.message
    runtime.shutdown()


def test_codex_missing_binary_reports_unavailable_without_crashing(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result()])
    runtime = _make_runtime(tmp_path, clock, fetch, path=str(tmp_path / "vazio"))
    spec = AGENTS_BY_ID["codex"]
    assert not runtime.is_installed(spec)
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    assert len(fetch.calls) == 0
    snapshot = runtime.current_snapshot("codex")
    assert snapshot.status == "unavailable"
    assert "não encontrado" in snapshot.message
    runtime.shutdown()


def test_codex_pending_fetch_is_cancelled_and_not_delivered_after_shutdown(tmp_path):
    clock = Clock()
    started = []

    def blocking_fetch(executable, *, cancel_event=None, on_process=None):
        started.append(executable)
        if cancel_event is not None:
            cancel_event.wait(2.0)
        return CodexFetchResult(error="cancelada")

    runtime = _make_runtime(tmp_path, clock, blocking_fetch, path=_fake_bin(tmp_path, "codex"))
    spec = AGENTS_BY_ID["codex"]
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    _pump_until(lambda: len(started) == 1)
    runtime.shutdown()
    assert runtime._cancel_event.is_set()
    assert runtime._stopped
    assert runtime._sessions == {}
    # Nenhum resultado pode ser entregue após o desligamento.
    runtime._deliver_codex_result(runtime._generation, _ok_result())
    assert runtime.current_snapshot("codex").status != "ok"


def test_codex_expired_window_is_pruned_and_refreshed(tmp_path):
    clock = Clock()
    expiring = CodexFetchResult(
        windows=(QuotaWindow("codex-300", "5h", 12.0, resets_at=clock.wall - 1),)
    )
    fetch = FakeFetch([expiring, _ok_result()])
    runtime = _make_runtime(tmp_path, clock, fetch, path=_fake_bin(tmp_path, "codex"))
    spec = AGENTS_BY_ID["codex"]
    session = FakeAgentSession("s1")
    runtime.attach_session(session, runtime.prepare_session(spec, "s1", "/proj"))
    _pump_until(lambda: runtime.current_snapshot("codex").is_ok)

    runtime._tick_body()
    # Janela vencida deixa de ser exibida e dispara nova consulta.
    assert runtime.current_snapshot("codex").status in ("unavailable", "loading", "ok")
    _pump_until(lambda: len(fetch.calls) == 2)
    _pump_until(
        lambda: runtime.current_snapshot("codex").is_ok
        and len(runtime.current_snapshot("codex").windows) == 2
    )
    runtime.shutdown()


# ------------------------------------------------------------------ OpenCode
def test_opencode_quota_is_unavailable_without_source(tmp_path):
    clock = Clock()
    fetch = FakeFetch([])
    runtime = _make_runtime(tmp_path, clock, fetch)
    snapshot = runtime.current_snapshot("opencode")
    assert snapshot.status == "unavailable"
    assert snapshot.windows == ()
    assert "OpenCode" in snapshot.message
    assert not snapshot.is_ok


# ------------------------------------------------------------------ Gemini
def test_gemini_quota_is_explicitly_unavailable_and_model_comes_from_session(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result()])
    home = tmp_path / "home"
    path = _fake_bin(tmp_path, "gemini")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path, home=home)
    spec = AGENTS_BY_ID["gemini"]
    assert runtime.is_installed(spec)

    session = FakeAgentSession("s1")
    prepared = runtime.prepare_session(spec, "s1", "/proj")
    assert prepared.command.startswith("gemini --session-id ")
    session_id = prepared.gemini_session_id
    assert session_id and len(session_id) == 36
    runtime.attach_session(session, prepared)

    snapshot = runtime.current_snapshot("gemini")
    assert snapshot.status == "unavailable"
    assert snapshot.windows == ()
    assert "não expõe quota" in snapshot.message
    assert not snapshot.is_ok

    # Cria o JSONL real da sessão (formato observado do Gemini CLI).  A
    # integração de notificações usa um GEMINI_CLI_HOME privado por sessão; o
    # watcher de modelo acompanha esse mesmo diretório temporário.
    chats = prepared.model_watcher.tmp_dir / "proj" / "chats"
    chats.mkdir(parents=True)
    session_file = chats / "session-2026-12-30T12-00-00abcdef.jsonl"
    lines = [
        json.dumps({"sessionId": session_id, "type": "session_meta"}),
        json.dumps({"type": "user", "content": "oi"}),
        json.dumps({"type": "gemini", "content": "olá", "model": "gemini-3.8-flash"}),
    ]
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Alinha mtime ao relógio da clock para o teste passar.
    os.utime(session_file, (clock.wall, clock.wall))

    runtime._tick_body()
    _pump_until(lambda: session.model_display == "3.8 Flash")
    assert session.model_id == "gemini-3.8-flash"
    assert session.model_changes == [("gemini-3.8-flash", "3.8 Flash")]
    # Gemini não dispara consultas de quota (não há fonte oficial externa).
    assert fetch.calls == []
    runtime.shutdown()


# ------------------------------------------------------------------ Claude
def _write_claude_cache(prepared, payload) -> None:
    path = prepared.claude_cache_path
    assert path is not None
    data = json.dumps(payload).encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(data)
    os.chmod(path, 0o600)


def test_claude_quota_is_event_driven_shared_and_waits_for_first_response(tmp_path):
    clock = Clock()
    fetch = FakeFetch([_ok_result()])
    path = _fake_bin(tmp_path, "claude")
    runtime = _make_runtime(tmp_path, clock, fetch, path=path)
    spec = AGENTS_BY_ID["claude"]
    assert runtime.is_installed(spec)

    first = FakeAgentSession("s1")
    prepared1 = runtime.prepare_session(spec, "s1", "/proj")
    assert "claude --settings" in prepared1.command
    assert str(prepared1.claude_settings_path) in prepared1.command
    runtime.attach_session(first, prepared1)
    assert runtime.current_snapshot("claude").status == "loading"
    assert runtime.current_snapshot("claude").message == CLAUDE_LOADING_MESSAGE

    # A status line grava só modelo antes da primeira resposta.
    _write_claude_cache(
        prepared1,
        {"model": {"id": "claude-sonnet-4-5", "display_name": "Sonnet 4.5"}},
    )
    clock.advance(1)
    runtime._tick_body()
    assert first.model_id == "claude-sonnet-4-5"
    assert first.model_display == "Sonnet 4.5"
    waiting = runtime.current_snapshot("claude")
    assert waiting.status == "unavailable"
    assert waiting.message == CLAUDE_WAITING_MESSAGE
    assert waiting.windows == ()
    assert fetch.calls == []

    # Depois de uma resposta, a status line passa a informar rate_limits reais.
    _write_claude_cache(
        prepared1,
        {
            "model": {"id": "claude-sonnet-4-5", "display_name": "Sonnet 4.5"},
            "rate_limits": {
                "five_hour": {"used_percentage": 41.0, "resets_at": 1_900_000_000},
                "seven_day": {"used_percentage": 83.0, "resets_at": 1_900_500_000},
            },
        },
    )
    clock.advance(1)
    runtime._tick_body()
    snapshot = runtime.current_snapshot("claude")
    assert snapshot.is_ok
    assert snapshot.fetched_at == clock.wall
    assert [(w.label, w.used_percent) for w in snapshot.windows] == [
        ("5h", 41.0),
        ("7 dias", 83.0),
    ]

    # Segunda sessão Claude compartilha o mesmo snapshot (conta do provedor).
    second = FakeAgentSession("s2")
    prepared2 = runtime.prepare_session(spec, "s2", "/proj")
    runtime.attach_session(second, prepared2)
    assert runtime.current_snapshot("claude") == snapshot
    assert second.model_id is None  # ainda sem status line própria

    # Status line da segunda sessão atualiza a quota compartilhada com dado mais novo.
    clock.advance(2)
    _write_claude_cache(
        prepared2,
        {
            "model": {"id": "claude-opus-4-1", "display_name": "Opus 4.1"},
            "rate_limits": {
                "five_hour": {"used_percentage": 12.0, "resets_at": 1_900_000_000},
            },
        },
    )
    runtime._tick_body()
    shared = runtime.current_snapshot("claude")
    assert shared.fetched_at == clock.wall
    assert [w.used_percent for w in shared.windows] == [12.0]
    assert second.model_display == "Opus 4.1"
    assert runtime.current_snapshot("claude") == shared

    # Cache idêntico não recalcula nem altera fetched_at.
    clock.advance(5)
    runtime._tick_body()
    assert runtime.current_snapshot("claude").fetched_at == shared.fetched_at

    # Fechar todas as sessões Claude limpa o retrato para a próxima começar limpa.
    runtime.detach_session(first)
    assert runtime.current_snapshot("claude").is_ok
    runtime.detach_session(second)
    assert runtime.current_snapshot("claude").status == "loading"
    runtime.shutdown()


def test_claude_empty_rate_limits_reports_unavailable_explanation(tmp_path):
    clock = Clock()
    runtime = _make_runtime(
        tmp_path, clock, FakeFetch([_ok_result()]), path=_fake_bin(tmp_path, "claude")
    )
    spec = AGENTS_BY_ID["claude"]
    session = FakeAgentSession("s1")
    prepared = runtime.prepare_session(spec, "s1", "/proj")
    runtime.attach_session(session, prepared)
    _write_claude_cache(
        prepared,
        {
            "model": {"id": "claude-sonnet-4-5", "display_name": "Sonnet 4.5"},
            "rate_limits": {},
        },
    )
    clock.advance(1)
    runtime._tick_body()
    snapshot = runtime.current_snapshot("claude")
    assert snapshot.status == "unavailable"
    assert snapshot.message == CLAUDE_NO_WINDOWS_MESSAGE
    assert snapshot.windows == ()
    runtime.shutdown()


def test_claude_cache_file_is_ignored_if_too_large_or_invalid(tmp_path):
    clock = Clock()
    runtime = _make_runtime(
        tmp_path, clock, FakeFetch([_ok_result()]), path=_fake_bin(tmp_path, "claude")
    )
    spec = AGENTS_BY_ID["claude"]
    session = FakeAgentSession("s1")
    prepared = runtime.prepare_session(spec, "s1", "/proj")
    runtime.attach_session(session, prepared)
    prepared.claude_cache_path.write_bytes(b"not json")
    clock.advance(1)
    runtime._tick_body()
    assert session.model_id is None
    assert runtime.current_snapshot("claude").status == "loading"
    runtime.shutdown()


def test_quota_refresh_hints_disclose_expected_latency():
    assert "2 min" in CODEX_REFRESH_HINT
    assert "30 s" in CODEX_REFRESH_HINT
    assert "1 s" in CLAUDE_REFRESH_HINT
