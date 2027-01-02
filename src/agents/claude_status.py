"""Integração oficial via ``statusLine`` do Claude Code (por sessão).

O TermSwarm não altera ``~/.claude/settings.json``: cria um script temporário
no diretório privado da execução e o injeta apenas naquela sessão com
``claude --settings <arquivo>``.  O script lê o JSON enviado pelo Claude Code
no stdin, copia somente os campos necessários (modelo, rate_limits e
session_id), grava de forma atômica com permissão ``0600`` e não imprime nada
na saída padrão (não interfere na linha de status do CLI).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path

_STATUSLINE_SCRIPT = r'''#!/usr/bin/env python3
"""Gravador mínimo da status line do Claude Code para o TermSwarm."""
import json
import os
import sys
import tempfile

MAX_INPUT = 2_000_000
WINDOW_KEYS = ("five_hour", "seven_day", "spend_limit")
FIELD_KEYS = ("used_percentage", "resets_at")


def main():
    if len(sys.argv) != 2:
        return 0
    target = sys.argv[1]
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            return 0
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0

    out = {}
    model = data.get("model")
    if isinstance(model, dict):
        clean_model = {}
        for key in ("id", "display_name"):
            value = model.get(key)
            if isinstance(value, str) and value.strip():
                clean_model[key] = " ".join(value.split())[:160]
        if clean_model:
            out["model"] = clean_model

    rate_limits = data.get("rate_limits")
    if isinstance(rate_limits, dict):
        clean_limits = {}
        for key in WINDOW_KEYS:
            window = rate_limits.get(key)
            if not isinstance(window, dict):
                continue
            clean_window = {}
            for field in FIELD_KEYS:
                value = window.get(field)
                if isinstance(value, bool):
                    continue
                if isinstance(value, (int, float)) and value == value and abs(value) != float("inf"):
                    clean_window[field] = value
            if clean_window:
                clean_limits[key] = clean_window
        out["rate_limits"] = clean_limits

    session_id = data.get("session_id")
    if isinstance(session_id, str) and session_id.strip():
        out["session_id"] = session_id.strip()[:128]

    try:
        directory = os.path.dirname(target) or "."
        fd, temporary = tempfile.mkstemp(prefix=".status-", dir=directory)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(out, handle, separators=(",", ":"))
            os.replace(temporary, target)
        except Exception:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


@dataclass(frozen=True)
class ClaudeSessionFiles:
    """Arquivos temporários criados para uma sessão do Claude Code."""

    script_path: Path
    cache_path: Path
    settings_path: Path
    command: str


def statusline_script_content() -> str:
    return _STATUSLINE_SCRIPT


def _safe_token(token: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]", "_", str(token))
    return cleaned[:80] or "session"


def write_claude_session_files(
    base_dir: os.PathLike[str] | str,
    token: str,
    *,
    python_executable: str | None = None,
    extra_settings: dict | None = None,
) -> ClaudeSessionFiles:
    """Cria script, cache e ``--settings`` exclusivos de uma sessão Claude."""
    directory = Path(base_dir) / "claude"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass

    safe = _safe_token(token)
    script_path = directory / f"statusline-{safe}.py"
    cache_path = directory / f"status-{safe}.json"
    settings_path = directory / f"settings-{safe}.json"

    _write_private(script_path, statusline_script_content())

    python = python_executable or sys.executable or "python3"
    command = " ".join(
        shlex.quote(part)
        for part in (python, str(script_path), str(cache_path))
    )
    settings: dict = {"statusLine": {"type": "command", "command": command}}
    if extra_settings:
        # Configurações adicionais da própria sessão (hooks oficiais).  O
        # arquivo continua 0600 e não altera o settings global do usuário.
        settings.update(extra_settings)
    _write_private(settings_path, json.dumps(settings, ensure_ascii=False))
    return ClaudeSessionFiles(
        script_path=script_path,
        cache_path=cache_path,
        settings_path=settings_path,
        command=f"claude --settings {shlex.quote(str(settings_path))}",
    )


def _write_private(path: Path, content: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temporary, path)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
