"""Testes dos watchers de modelo real (Gemini e Codex) e formatação."""

from __future__ import annotations

import json
import os
import time

from agents.models import (
    CodexModelWatcher,
    GeminiModelWatcher,
    extract_codex_model_from_line,
    extract_gemini_model_from_line,
    format_codex_model,
    format_gemini_model,
    sanitize_model_id,
)


def test_format_gemini_model_from_observed_ids_without_inventing_versions():
    assert format_gemini_model("gemini-3.8-flash") == "3.8 Flash"
    assert format_gemini_model("gemini-2.5-pro") == "2.5 Pro"
    assert format_gemini_model("gemini-2.5-flash-preview-05-20") == "2.5 Flash Preview 05 20"
    assert format_gemini_model("custom-model") == "custom-model"
    assert format_gemini_model("") is None
    assert format_gemini_model(None) is None
    assert format_gemini_model(123) is None


def test_format_codex_model_preserves_identifier():
    assert format_codex_model("gpt-5.4-codex") == "gpt-5.4-codex"
    assert format_codex_model("  gpt-5  ") == "gpt-5"
    assert format_codex_model("") is None
    assert format_codex_model(None) is None


def test_sanitize_model_id_rejects_control_or_garbage():
    assert sanitize_model_id("gemini-3.8-flash") == "gemini-3.8-flash"
    assert sanitize_model_id("claude-sonnet-4-5@20260101") == "claude-sonnet-4-5@20260101"
    assert sanitize_model_id("model with spaces") is None
    assert sanitize_model_id("bad\nline") is None
    assert sanitize_model_id("") is None
    assert sanitize_model_id(None) is None


def test_extract_gemini_model_from_observed_session_line():
    # Formato real observado: type "gemini" com campo model.
    line = json.dumps(
        {
            "id": "x",
            "timestamp": "2026-12-04T22:32:17Z",
            "type": "gemini",
            "content": "resposta",
            "thoughts": [],
            "tokens": {},
            "model": "gemini-3.8-flash",
        }
    )
    assert extract_gemini_model_from_line(line) == "gemini-3.8-flash"


def test_extract_gemini_model_ignores_user_and_other_messages():
    assert extract_gemini_model_from_line('{"type":"user","content":"gemini model"}') is None
    assert extract_gemini_model_from_line('{"type":"gemini","content":"sem modelo"}') is None
    assert extract_gemini_model_from_line("not json gemini model") is None


def test_extract_gemini_model_long_line_fallback_without_full_parse():
    # Linha > 512 KB com type gemini e model no início: extrai sem carregar JSON.
    prefix = '{"type":"gemini","model":"gemini-2.5-pro","content":"'
    line = prefix + ("a" * 600_000) + '"}'
    assert extract_gemini_model_from_line(line) == "gemini-2.5-pro"


def test_extract_codex_model_from_turn_context():
    line = json.dumps({"type": "turn_context", "payload": {"model": "gpt-5.4-codex"}})
    assert extract_codex_model_from_line(line) == "gpt-5.4-codex"
    assert extract_codex_model_from_line('{"type":"event_msg","payload":{"model":"x"}}') is None
    assert extract_codex_model_from_line("not json turn_context") is None


def test_gemini_watcher_correlates_session_by_first_line_and_streams_new_lines(tmp_path):
    tmp = tmp_path / ".gemini" / "tmp" / "proj"
    chats = tmp / "chats"
    chats.mkdir(parents=True)
    session_id = "12345678-aaaa-bbbb-cccc-1234567890ab"
    now = time.time()

    # Outra sessão recente, com prefixo diferente, não deve ser confundida.
    other = chats / "session-2026-12-04T22-32-17deadbe.jsonl"
    other.write_text(json.dumps({"sessionId": "outra-sessao", "type": "meta"}) + "\n", encoding="utf-8")
    os.utime(other, (now, now))

    real = chats / "session-2026-12-04T22-32-17beee4a.jsonl"
    first = json.dumps({"sessionId": session_id, "type": "session_meta"}) + "\n"
    real.write_text(first, encoding="utf-8")
    os.utime(real, (now, now))

    watcher = GeminiModelWatcher(session_id, since=now - 5, tmp_dir=tmp_path / ".gemini" / "tmp")
    assert watcher.poll(now=100.0) is None  # ainda sem mensagem do modelo
    assert watcher.path == real

    user_line = json.dumps({"type": "user", "content": "oi"}) + "\n"
    with open(real, "a", encoding="utf-8") as handle:
        handle.write(user_line)
    assert watcher.poll(now=101.0) is None

    # Linha parcial (sem \n) não deve ser processada ainda.
    gemini_line = json.dumps({"type": "gemini", "content": "ok", "model": "gemini-3.8-flash"})
    with open(real, "a", encoding="utf-8") as handle:
        handle.write(gemini_line[:20])
    assert watcher.poll(now=102.0) is None
    with open(real, "a", encoding="utf-8") as handle:
        handle.write(gemini_line[20:] + "\n")
    assert watcher.poll(now=103.0) == "gemini-3.8-flash"
    # Sem mudança de modelo, não reemite.
    assert watcher.poll(now=104.0) is None


def test_codex_watcher_matches_cwd_and_reads_turn_context(tmp_path):
    sessions = tmp_path / "sessions" / "2026" / "12" / "30"
    sessions.mkdir(parents=True)
    now = time.time()
    cwd = "/home/matias/projeto"

    # Sessão de outro diretório, mesmo recente, é ignorada.
    other = sessions / "rollout-other.jsonl"
    other.write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": "/outro"}}) + "\n",
        encoding="utf-8",
    )
    os.utime(other, (now, now))

    real = sessions / "rollout-real.jsonl"
    real.write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": cwd, "id": "abc"}})
        + "\n",
        encoding="utf-8",
    )
    os.utime(real, (now, now))

    claimed = set()
    watcher = CodexModelWatcher(
        cwd, since=now - 5, sessions_dir=tmp_path / "sessions", claimed=claimed
    )
    assert watcher.poll(now=100.0) is None
    assert watcher.path == real
    assert str(real.resolve()) in claimed

    # Um segundo watcher no mesmo cwd não reivindica o mesmo transcript.
    second = CodexModelWatcher(
        cwd, since=now - 5, sessions_dir=tmp_path / "sessions", claimed=claimed
    )
    assert second.poll(now=100.0) is None
    assert second.path is None

    line = json.dumps({"type": "turn_context", "payload": {"model": "gpt-5.4-codex"}})
    with open(real, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    assert watcher.poll(now=101.0) == "gpt-5.4-codex"
    assert watcher.poll(now=102.0) is None


def test_codex_watcher_ignores_old_files(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    old = sessions / "rollout-old.jsonl"
    old.write_text(
        json.dumps({"type": "session_meta", "payload": {"cwd": "/proj"}}) + "\n",
        encoding="utf-8",
    )
    old_time = time.time() - 3600
    os.utime(old, (old_time, old_time))
    watcher = CodexModelWatcher(
        "/proj", since=time.time() - 5, sessions_dir=sessions, claimed=set()
    )
    assert watcher.poll(now=100.0) is None
    assert watcher.path is None
