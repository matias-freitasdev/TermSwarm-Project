"""Identificação best-effort do modelo realmente usado por cada agente.

- Claude Code: a própria status line oficial informa ``model.id`` e
  ``model.display_name`` (lido pelo runtime a partir do cache sanitizado).
- Gemini CLI: a sessão iniciada com ``--session-id`` grava o arquivo de
  histórico documentado em ``~/.gemini/tmp/<projeto>/chats``; cada mensagem do
  modelo traz o campo ``model`` efetivamente usado.
- Codex CLI: os transcripts locais em ``$CODEX_HOME/sessions`` (ou
  ``~/.codex/sessions``) trazem ``session_meta.cwd`` e ``turn_context.model``.

Os watchers só leem os campos de metadados necessários; nunca enviam conteúdo
das conversas para a interface nem para logs.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

from agents.events import AgentEvent, parse_codex_event_line

log = logging.getLogger(__name__)

_MAX_METADATA_LINE_BYTES = 2_000_000

_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,159}$")


def _clean_text(value: Any, limit: int = 160) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split()).strip()
    if not text:
        return None
    if len(text) > limit:
        return None
    return text


def format_gemini_model(model_id: str | None) -> str | None:
    """Formata ``gemini-2.5-flash`` como ``2.5 Flash`` sem inventar versões."""
    if not isinstance(model_id, str):
        return None
    text = model_id.strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered.startswith("gemini-"):
        rest = text[len("gemini-") :]
        parts = [part for part in re.split(r"[-_]", rest) if part]
        pretty: list[str] = []
        for part in parts:
            if re.fullmatch(r"\d+(?:\.\d+)*", part):
                pretty.append(part)
            elif part.isalpha():
                pretty.append(part.capitalize())
            else:
                pretty.append(part)
        if pretty:
            return " ".join(pretty)
    return text


def sanitize_model_id(value: Any) -> str | None:
    """Sanitiza um ID de modelo, rejeitando lixo e caracteres controlados.

    Retorna None se o valor for None, vazio ou não corresponder ao padrão
    de modelo seguro.  O padrão aceita letras, dígitos, pontos, underscores,
    @, /, :, + e - (até 160 caracteres).
    """
    text = _clean_text(value, limit=160)
    if text is None or not _MODEL_RE.match(text):
        return None
    return text


def format_codex_model(model_id: str | None) -> str | None:
    """Mantém o identificador informado pelo Codex, sem inventar versões."""
    if not isinstance(model_id, str):
        return None
    text = " ".join(model_id.split()).strip()
    return text[:160] or None


def _clean_line_json(line: str) -> Any:
    if len(line) > _MAX_METADATA_LINE_BYTES:
        return None
    try:
        return json.loads(line)
    except (ValueError, TypeError):
        return None


def extract_gemini_model_from_line(line: str) -> str | None:
    """Extrai o modelo de uma linha JSONL de mensagem do Gemini."""
    if "gemini" not in line or "model" not in line:
        return None
    if len(line) <= 512_000:
        data = _clean_line_json(line)
        if isinstance(data, dict):
            if data.get("type") != "gemini":
                return None
            model = data.get("model")
            if isinstance(model, str) and model.strip():
                return model.strip()
            return None
        return None
    # Linhas muito grandes (conteúdo longo): evita parsear o JSON inteiro.
    if not re.search(r'"type"\s*:\s*"gemini"', line):
        return None
    match = re.search(r'"model"\s*:\s*"([^"]+)"', line)
    if match:
        value = match.group(1).strip()
        return value or None
    return None


def extract_codex_model_from_line(line: str) -> str | None:
    if '"turn_context"' not in line:
        return None
    data = _clean_line_json(line)
    if not isinstance(data, dict) or data.get("type") != "turn_context":
        return None
    payload = data.get("payload")
    if not isinstance(payload, dict):
        return None
    model = payload.get("model")
    if isinstance(model, str) and model.strip():
        return model.strip()
    return None


def _read_new_complete_lines(
    path: Path, offset: int, max_bytes: int = 1_000_000
) -> tuple[list[str], int]:
    """Lê linhas completas a partir de ``offset`` (sem processar linha parcial)."""
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0
        if size == offset:
            return [], offset
        with open(path, "rb") as handle:
            handle.seek(offset)
            data = handle.read(max_bytes)
    except OSError:
        return [], offset
    if not data:
        return [], offset
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    chunk = data[:end]
    new_offset = offset + end + 1
    lines = [raw.decode("utf-8", "replace") for raw in chunk.split(b"\n")]
    return lines, new_offset


def _first_line(path: Path) -> str | None:
    try:
        with open(path, "rb") as handle:
            raw = handle.readline(_MAX_METADATA_LINE_BYTES + 1)
    except OSError:
        return None
    if not raw or len(raw) > _MAX_METADATA_LINE_BYTES or not raw.endswith(b"\n"):
        return None
    return raw.decode("utf-8", "replace")


class CodexModelWatcher:
    """Acompanha o transcript de uma sessão Codex e extrai ``turn_context.model``."""

    def __init__(
        self,
        cwd: str,
        since: float,
        *,
        sessions_dir: os.PathLike[str] | str | None = None,
        claimed: set[str] | None = None,
    ) -> None:
        self.cwd = os.path.normpath(cwd)
        self.since = float(since)
        if sessions_dir is not None:
            self.sessions_dir = Path(sessions_dir)
        else:
            codex_home = os.environ.get("CODEX_HOME") or "~/.codex"
            self.sessions_dir = Path(os.path.expanduser(codex_home)) / "sessions"
        self.claimed = claimed if claimed is not None else set()
        self.path: Path | None = None
        self.offset = 0
        self.model_id: str | None = None
        self.pending_events: list[AgentEvent] = []
        self._last_scan = 0.0

    def drain_events(self) -> list[AgentEvent]:
        """Retorna e limpa eventos estruturados acumulados desde o último poll."""
        events = self.pending_events
        self.pending_events = []
        return events

    def poll(self, now: float | None = None) -> str | None:
        current = time.monotonic() if now is None else now
        if self.path is None:
            if current - self._last_scan < 1.5 and self._last_scan:
                return None
            self._last_scan = current
            self._find_transcript()
        if self.path is None:
            return None
        lines, new_offset = _read_new_complete_lines(self.path, self.offset)
        if new_offset != self.offset:
            self.offset = new_offset
        previous = self.model_id
        for line in lines:
            model = extract_codex_model_from_line(line)
            if model:
                self.model_id = model
            event = parse_codex_event_line(line)
            if event is not None:
                self.pending_events.append(event)
        if self.model_id and self.model_id != previous:
            return self.model_id
        return None

    def _find_transcript(self) -> None:
        if not self.sessions_dir.is_dir():
            return
        candidates: list[tuple[float, Path]] = []
        try:
            for path in self.sessions_dir.rglob("*.jsonl"):
                key = str(path.resolve())
                if key in self.claimed:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_mtime < self.since - 2.0:
                    continue
                candidates.append((stat.st_mtime, path))
        except OSError:
            return
        candidates.sort(key=lambda item: item[0])
        for _mtime, path in candidates[:5]:
            key = str(path.resolve())
            if key in self.claimed:
                continue
            first = _first_line(path)
            if first is None:
                continue
            data = _clean_line_json(first)
            if not isinstance(data, dict) or data.get("type") != "session_meta":
                continue
            payload = data.get("payload")
            if not isinstance(payload, dict):
                continue
            cwd = payload.get("cwd")
            if not isinstance(cwd, str):
                continue
            if os.path.normpath(cwd) != self.cwd:
                continue
            self.claimed.add(key)
            self.path = path
            self.offset = 0
            return


class GeminiModelWatcher:
    """Acompanha o arquivo JSONL da sessão Gemini criada com ``--session-id``."""

    def __init__(
        self,
        session_id: str,
        since: float,
        *,
        tmp_dir: os.PathLike[str] | str | None = None,
        home: str | None = None,
    ) -> None:
        self.session_id = str(session_id)
        self.since = float(since)
        if tmp_dir is not None:
            self.tmp_dir = Path(tmp_dir)
        else:
            base = os.path.expanduser(home) if home else os.path.expanduser("~")
            self.tmp_dir = Path(base) / ".gemini" / "tmp"
        self.path: Path | None = None
        self.offset = 0
        self.model_id: str | None = None
        self._last_scan = 0.0

    def poll(self, now: float | None = None) -> str | None:
        current = time.monotonic() if now is None else now
        if self.path is None:
            if current - self._last_scan < 1.5 and self._last_scan:
                return None
            self._last_scan = current
            self._find_transcript()
        if self.path is None:
            return None
        lines, new_offset = _read_new_complete_lines(self.path, self.offset)
        if new_offset != self.offset:
            self.offset = new_offset
        previous = self.model_id
        for line in lines:
            model = extract_gemini_model_from_line(line)
            if model:
                self.model_id = model
        if self.model_id and self.model_id != previous:
            return self.model_id
        return None

    def _find_transcript(self) -> None:
        if not self.session_id or not self.tmp_dir.is_dir():
            return
        prefix = self.session_id[:8]
        candidates: list[tuple[float, Path]] = []
        try:
            for path in self.tmp_dir.glob("*/chats/session-*.jsonl"):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                if stat.st_mtime < self.since - 5.0:
                    continue
                if prefix and prefix not in path.name:
                    # O nome contém os 8 primeiros caracteres do UUID; ainda
                    # confere o sessionId na primeira linha por segurança.
                    if path.stat().st_size < 1:
                        continue
                candidates.append((stat.st_mtime, path))
        except OSError:
            return
        candidates.sort(key=lambda item: item[0], reverse=True)
        for _mtime, path in candidates[:20]:
            first = _first_line(path)
            if first is None:
                continue
            data = _clean_line_json(first)
            if isinstance(data, dict) and data.get("sessionId") == self.session_id:
                self.path = path
                self.offset = 0
                return
