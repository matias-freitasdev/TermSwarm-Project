"""Testes do coletor oficial de quota do Codex (app-server JSON-RPC)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from agents.collectors import CodexFetchResult, fetch_codex_rate_limits


def _make_fake_app_server(tmp_path, body: str, name: str = "fake-codex") -> str:
    script = tmp_path / name
    script.write_text(
        "#!" + sys.executable + "\n" + textwrap.dedent(body), encoding="utf-8"
    )
    script.chmod(0o755)
    return str(script)


def _fake_server_code(tmp_path, *, result, mode="normal"):
    log_path = tmp_path / "requests.jsonl"
    result_json = json.dumps(result)
    return f"""
        import json, os, sys, time
        LOG = {str(log_path)!r}
        RESULT = json.loads({result_json!r})
        MODE = {mode!r}

        def log(obj):
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps(obj) + "\\n")

        log({{"argv": sys.argv[1:]}})
        if MODE == "exit-early":
            sys.exit(3)
        for line in sys.stdin:
            if not line.strip():
                continue
            req = json.loads(line)
            log(req)
            if req.get("id") == 1:
                if MODE == "hang-init":
                    time.sleep(30)
                if MODE == "garbage":
                    print("not-json", flush=True)
                    time.sleep(30)
                if MODE == "error-init":
                    print(json.dumps({{"jsonrpc":"2.0","id":1,"error":{{"code":-1,"message":"boom"}}}}), flush=True)
                    continue
                print(json.dumps({{"jsonrpc":"2.0","id":1,"result":{{"serverInfo":{{"name":"fake"}}}}}}), flush=True)
            elif req.get("id") == 2:
                if MODE == "hang-quota":
                    time.sleep(30)
                # Envia notificação antes da resposta para garantir que é ignorada.
                print(json.dumps({{"jsonrpc":"2.0","method":"account/updated","params":{{}}}}), flush=True)
                print(json.dumps({{"jsonrpc":"2.0","id":2,"result":RESULT}}), flush=True)
                # Mantém o processo vivo até o TermSwarm encerrar (EOF não é resposta).
                time.sleep(30)
        if MODE == "eof-race":
            pass
    """


def _read_requests(tmp_path):
    path = tmp_path / "requests.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_fetch_codex_uses_official_handshake_and_parses_windows(tmp_path):
    result = {
        "rateLimits": {
            "primary": {"usedPercent": 12.5, "windowDurationMins": 300, "resetsAt": 1_900_000_000},
            "secondary": {"usedPercent": 47, "windowDurationMins": 10080, "resetsAt": 1_900_500_000},
        }
    }
    proc_marker = []
    executable = _make_fake_app_server(tmp_path, _fake_server_code(tmp_path, result=result))
    fetched = fetch_codex_rate_limits(
        executable,
        timeout=5.0,
        on_process=lambda proc: proc_marker.append(proc),
    )
    assert isinstance(fetched, CodexFetchResult)
    assert fetched.ok
    assert fetched.error is None
    assert [(w.label, w.used_percent, w.resets_at) for w in fetched.windows] == [
        ("5h", 12.5, 1_900_000_000),
        ("7 dias", 47.0, 1_900_500_000),
    ]

    requests = _read_requests(tmp_path)
    assert requests[0]["argv"] == ["app-server", "--listen", "stdio://"]
    handshake = requests[1:]
    assert handshake[0]["method"] == "initialize"
    assert handshake[0]["id"] == 1
    assert handshake[0]["params"]["clientInfo"]["name"] == "termswarm"
    assert handshake[0]["params"]["clientInfo"]["version"]
    assert handshake[1] == {"jsonrpc": "2.0", "method": "initialized", "params": {}}
    assert handshake[2]["method"] == "account/rateLimits/read"
    assert handshake[2]["id"] == 2
    assert handshake[2]["params"] == {"excludeResetCreditDetails": True}
    # on_process foi chamado com o processo e depois com None.
    assert proc_marker and proc_marker[0] is not None and proc_marker[-1] is None
    assert proc_marker[0].poll() is not None


def test_fetch_codex_no_windows_is_error_not_zero_percent(tmp_path):
    executable = _make_fake_app_server(
        tmp_path,
        _fake_server_code(tmp_path, result={"rateLimits": {"primary": None, "secondary": None}}),
    )
    fetched = fetch_codex_rate_limits(executable, timeout=5.0)
    assert not fetched.ok
    assert fetched.windows == ()
    assert fetched.error and "não retornou janelas" in fetched.error


def test_fetch_codex_handles_error_response_garbage_and_early_exit(tmp_path):
    for mode, expected in (
        ("error-init", "erro"),
        ("garbage", "tempo esgotado"),
        ("exit-early", "encerrou"),
    ):
        executable = _make_fake_app_server(
            tmp_path,
            _fake_server_code(tmp_path, result={}, mode=mode),
            name=f"fake-{mode}",
        )
        fetched = fetch_codex_rate_limits(executable, timeout=2.0)
        assert not fetched.ok, mode
        assert fetched.windows == ()
        assert expected in (fetched.error or ""), (mode, fetched.error)


def test_fetch_codex_times_out_promptly(tmp_path):
    executable = _make_fake_app_server(
        tmp_path,
        _fake_server_code(tmp_path, result={}, mode="hang-init"),
        name="fake-hang",
    )
    started = time.monotonic()
    fetched = fetch_codex_rate_limits(executable, timeout=0.5)
    elapsed = time.monotonic() - started
    assert not fetched.ok
    assert "tempo esgotado" in (fetched.error or "")
    assert elapsed < 3.0


def test_fetch_codex_cancellation_stops_waiting(tmp_path):
    executable = _make_fake_app_server(
        tmp_path,
        _fake_server_code(tmp_path, result={}, mode="hang-init"),
        name="fake-cancel",
    )
    cancel = threading.Event()
    timer = threading.Timer(0.2, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        fetched = fetch_codex_rate_limits(executable, timeout=10.0, cancel_event=cancel)
    finally:
        timer.cancel()
    elapsed = time.monotonic() - started
    assert not fetched.ok
    assert "cancelada" in (fetched.error or "")
    assert elapsed < 3.0


def test_fetch_codex_missing_executable_is_reported_without_raising(tmp_path):
    fetched = fetch_codex_rate_limits(str(tmp_path / "nao-existe"), timeout=1.0)
    assert not fetched.ok
    assert "não foi possível iniciar" in (fetched.error or "")
