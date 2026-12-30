"""Testes dos arquivos oficiais de statusLine do Claude Code."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys

from agents.claude_status import (
    statusline_script_content,
    write_claude_session_files,
)
from agents.quota import parse_claude_status_payload


def test_session_files_are_private_and_do_not_touch_user_settings(tmp_path):
    base = tmp_path / "runtime" / "agents"
    files = write_claude_session_files(base, "sessao-1")

    assert files.settings_path.is_file()
    assert files.script_path.is_file()
    assert not files.cache_path.exists()

    for path in (files.script_path, files.settings_path):
        mode = stat.S_IMODE(path.stat().st_mode)
        assert mode == 0o600, oct(mode)
    assert stat.S_IMODE(files.script_path.parent.stat().st_mode) == 0o700

    settings = json.loads(files.settings_path.read_text(encoding="utf-8"))
    assert list(settings.keys()) == ["statusLine"]
    assert settings["statusLine"]["type"] == "command"
    command = settings["statusLine"]["command"]
    assert str(files.script_path) in command
    assert str(files.cache_path) in command
    assert "--settings" in files.command
    assert str(files.settings_path) in files.command
    assert files.command.startswith("claude --settings ")


def test_session_files_token_is_sanitized_and_paths_quoted(tmp_path):
    files = write_claude_session_files(tmp_path / "a", "inst 1/../x")
    assert "/" not in files.script_path.name
    assert " " not in files.script_path.name
    assert files.settings_path.parent == files.script_path.parent

    quoted = write_claude_session_files(tmp_path / "espaço com pasta", "tok")
    settings = json.loads(quoted.settings_path.read_text(encoding="utf-8"))
    # O comando é executado por shell pelo Claude; caminhos com espaço precisam de aspas.
    assert "'" in settings["statusLine"]["command"] or "espaço" not in str(quoted.script_path)


def _run_statusline(files, payload: bytes) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(files.script_path), str(files.cache_path)],
        input=payload,
        capture_output=True,
        timeout=10,
    )


def test_statusline_script_writes_only_sanitized_fields_0600(tmp_path):
    files = write_claude_session_files(tmp_path, "abc")
    payload = {
        "session_id": "session-real-123",
        "transcript_path": "/home/user/.claude/projects/private.jsonl",
        "cwd": "/home/user/segredo",
        "workspace": {"current_dir": "/home/user/segredo"},
        "hook_event_name": "Status",
        "api_key": "sk-nao-deve-ser-gravado",
        "oauth_token": "token-secreto",
        "cost": {"total_cost_usd": 4.2},
        "exceeds_200k_tokens": True,
        "model": {
            "id": "claude-sonnet-4-5",
            "display_name": "Sonnet 4.5",
            "extra_secret": "nao-copiar",
        },
        "rate_limits": {
            "five_hour": {
                "used_percentage": 37.5,
                "resets_at": 1_900_000_000,
                "credential": "nao-copiar",
            },
            "seven_day": {"used_percentage": 61, "resets_at": 1_900_500_000},
            "spend_limit": {"used_percentage": 5, "resets_at": None},
            "outro": {"used_percentage": 99},
        },
    }
    result = _run_statusline(files, json.dumps(payload).encode())
    assert result.returncode == 0
    assert result.stdout == b""
    assert files.cache_path.exists()
    assert stat.S_IMODE(files.cache_path.stat().st_mode) == 0o600

    raw = files.cache_path.read_text(encoding="utf-8")
    assert "sk-nao-deve" not in raw
    assert "token-secreto" not in raw
    assert "nao-copiar" not in raw
    assert "segredo" not in raw
    assert "transcript" not in raw
    data = json.loads(raw)
    assert set(data.keys()) == {"model", "rate_limits", "session_id"}
    assert data["model"] == {"id": "claude-sonnet-4-5", "display_name": "Sonnet 4.5"}
    assert data["session_id"] == "session-real-123"
    assert data["rate_limits"] == {
        "five_hour": {"used_percentage": 37.5, "resets_at": 1_900_000_000},
        "seven_day": {"used_percentage": 61, "resets_at": 1_900_500_000},
        "spend_limit": {"used_percentage": 5},
    }

    status = parse_claude_status_payload(data)
    assert status.model_label == "Sonnet 4.5"
    assert [w.used_percent for w in status.windows] == [37.5, 61.0, 5.0]


def test_statusline_script_ignores_malformed_input_without_output_or_crash(tmp_path):
    files = write_claude_session_files(tmp_path, "bad")
    for payload in (b"", b"not json", b"[]", b"null", b'{"model": 3}'):
        result = _run_statusline(files, payload)
        assert result.returncode == 0
        assert result.stdout == b""
    # Sem modelo/rate_limits válidos, o cache pode existir vazio, mas não inventa dados.
    if files.cache_path.exists():
        assert json.loads(files.cache_path.read_text(encoding="utf-8")) == {}


def test_statusline_script_handles_model_only_payload(tmp_path):
    files = write_claude_session_files(tmp_path, "model")
    payload = {"session_id": "s1", "model": {"id": "claude-opus-4-1", "display_name": "Opus 4.1"}}
    assert _run_statusline(files, json.dumps(payload).encode()).returncode == 0
    data = json.loads(files.cache_path.read_text(encoding="utf-8"))
    assert data == {
        "model": {"id": "claude-opus-4-1", "display_name": "Opus 4.1"},
        "session_id": "s1",
    }
    assert parse_claude_status_payload(data).has_rate_limits is False


def test_statusline_script_content_has_no_credential_reading():
    script = statusline_script_content()
    assert ".claude" not in script
    assert "auth" not in script.lower()
    assert "stdout" not in script
