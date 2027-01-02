"""Instalação privada de hooks/eventos por sessão para agentes de IA.

Nenhum arquivo global do usuário é alterado.  Cada sessão recebe arquivos
próprios dentro do diretório temporário do TermSwarm:

* Claude Code: ``--settings`` adicional com hooks oficiais;
* Gemini CLI: ``GEMINI_CLI_HOME`` privado, com ``settings.json`` mesclado e
  symlinks para credenciais/estado do usuário;
* OpenCode: plugin local carregado por ``OPENCODE_CONFIG_CONTENT`` em processo
  ``--standalone``;
* Codex: não usa hooks; o runtime lê o transcript JSONL oficial.

Os hooks gravam apenas metadados mínimos em JSONL 0600.  O script do Gemini
imprime ``{}`` (JSON válido e silencioso), conforme exigido pela documentação.
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any, Mapping

from agents.events import sanitize_hook_payload

HOOK_RECORDER_SCRIPT = r'''#!/usr/bin/env python3
"""Gravador mínimo de eventos de hook do TermSwarm."""

import json
import os
import sys
import time
import uuid

MAX_INPUT = 1_000_001


def main() -> int:
    if len(sys.argv) < 4:
        return 0
    target, provider, kind_hint = sys.argv[1], sys.argv[2], sys.argv[3]
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT)
        payload = json.loads(raw.decode("utf-8", "replace")) if raw.strip() else {}
    except Exception:
        payload = {}

    # A filtragem real é repetida no Python do TermSwarm; aqui reduzimos o que
    # entra no arquivo para evitar preservar conteúdo de conversa.
    allowed = {
        "hook_event_name", "event_name", "notification_type", "tool_name",
        "toolName", "session_id", "sessionId", "tool_use_id", "toolUseID",
        "id", "request_id", "requestId", "call_id", "callId", "turn_id",
        "turnId", "stop_hook_active",
    }
    event = {}
    if isinstance(payload, dict):
        for key in allowed:
            if key in payload:
                value = payload[key]
                if isinstance(value, bool):
                    event[key] = value
                elif isinstance(value, (str, int)):
                    text = str(value).strip()
                    if text:
                        event[key] = text[:200]

    record = {
        "schema": "termswarm.hook-event/v1",
        "event_id": uuid.uuid4().hex,
        "provider": provider,
        "kind_hint": kind_hint,
        "recorded_at_ns": time.time_ns(),
        "event": event,
    }
    try:
        directory = os.path.dirname(target) or "."
        os.makedirs(directory, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (json.dumps(record, separators=(",", ":")) + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except Exception:
        # Hooks não podem quebrar o agente.
        pass

    # O Gemini exige que stdout seja JSON válido quando o hook produz saída.
    if provider == "gemini":
        try:
            sys.stdout.write("{}\n")
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

OPENCODE_PLUGIN_TEMPLATE = r'''import fs from "node:fs";

const EVENT_FILE = __EVENT_FILE__;
const EVENT_TYPES = [
  "session.execution.succeeded",
  "session.execution.failed",
  "session.execution.interrupted",
  "permission.asked",
  "form.created",
  "permission.replied",
  "form.replied",
  "form.cancelled",
];

try {
  fs.closeSync(fs.openSync(EVENT_FILE, "a", 0o600));
  fs.chmodSync(EVENT_FILE, 0o600);
} catch {}

export default {
  id: "termswarm-agent-notifications",
  setup(ctx) {
    const controller = new AbortController();
    let queue = Promise.resolve();
    const append = (record) => {
      queue = queue
        .then(() => fs.promises.appendFile(
          EVENT_FILE,
          JSON.stringify(record) + "\n",
          { mode: 0o600 }
        ))
        .catch(() => {});
    };

    void (async () => {
      try {
        const stream = await ctx.event.subscribe({
          types: EVENT_TYPES,
          signal: controller.signal,
        });
        for await (const event of stream) {
          append({
            schema: "termswarm.opencode-event/v1",
            id: event?.id,
            type: event?.type,
            data: event?.data ?? event?.properties ?? event,
          });
        }
      } catch (error) {
        append({
          schema: "termswarm.opencode-event/v1",
          type: "termswarm.plugin_error",
          error: String(error && error.message ? error.message : error),
        });
      }
    })();

    return () => controller.abort();
  },
};
'''


def _write_private(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if isinstance(content, str):
        content = content.encode("utf-8")
    temporary = path.with_name(f".{path.name}.tmp")
    fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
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


def safe_token(token: str) -> str:
    cleaned = "".join(ch for ch in str(token) if ch.isalnum() or ch in "._-")
    return (cleaned[:80] or "session").strip() or "session"


def write_recorder_script(base_dir: os.PathLike[str] | str) -> Path:
    """Cria o script único de hooks no diretório privado da execução."""
    path = Path(base_dir) / "agents" / "hook_recorder.py"
    _write_private(path, HOOK_RECORDER_SCRIPT)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def hook_command(
    recorder_path: Path,
    event_path: Path,
    provider: str,
    kind_hint: str,
    *,
    python_executable: str | None = None,
) -> str:
    python = python_executable or sys.executable or "python3"
    return " ".join(
        shlex.quote(part)
        for part in (
            python,
            str(recorder_path),
            str(event_path),
            provider,
            kind_hint,
        )
    )


def claude_hooks_config(
    recorder_path: Path,
    event_path: Path,
    *,
    python_executable: str | None = None,
) -> dict[str, Any]:
    def command(kind: str) -> str:
        return hook_command(
            recorder_path,
            event_path,
            "claude",
            kind,
            python_executable=python_executable,
        )

    def entry(kind: str, matcher: str | None = None) -> dict[str, Any]:
        item: dict[str, Any] = {
            "hooks": [{"type": "command", "command": command(kind)}]
        }
        if matcher:
            item["matcher"] = matcher
        return item

    return {
        "Stop": [entry("completed")],
        "StopFailure": [entry("error")],
        "PermissionRequest": [entry("authorization")],
        "Notification": [entry("claude_notification")],
        "PreToolUse": [entry("interaction", "AskUserQuestion")],
        # Depois que a permissão é respondida, a ferramenta executa; este hook
        # limpa o estado de autorização pendente para permitir um novo pedido
        # legítimo no mesmo turno.
        "PostToolUse": [entry("authorization_resolved")],
    }


def gemini_hooks_config(
    recorder_path: Path,
    event_path: Path,
    *,
    python_executable: str | None = None,
) -> dict[str, Any]:
    def command(kind: str) -> str:
        return hook_command(
            recorder_path,
            event_path,
            "gemini",
            kind,
            python_executable=python_executable,
        )

    def entry(kind: str, matcher: str | None = None) -> dict[str, Any]:
        item: dict[str, Any] = {
            "hooks": [{"type": "command", "command": command(kind)}]
        }
        if matcher:
            item["matcher"] = matcher
        return item

    return {
        "AfterAgent": [entry("completed")],
        "Notification": [entry("authorization")],
        "PreToolUse": [entry("interaction", "ask_user")],
        "AfterTool": [entry("authorization_resolved")],
    }


def _merge_gemini_hooks(
    base_settings: Mapping[str, Any] | None,
    our_hooks: Mapping[str, Any],
) -> dict[str, Any]:
    merged: dict[str, Any] = dict(base_settings or {})
    existing_hooks = merged.get("hooks")
    hooks: dict[str, Any] = dict(existing_hooks) if isinstance(existing_hooks, dict) else {}
    for event_name, definitions in our_hooks.items():
        current = hooks.get(event_name)
        if isinstance(current, list):
            hooks[event_name] = [*current, *definitions]
        else:
            hooks[event_name] = list(definitions)
    merged["hooks"] = hooks
    return merged


def prepare_gemini_private_home(
    base_dir: os.PathLike[str] | str,
    token: str,
    original_home: os.PathLike[str] | str,
    hooks: Mapping[str, Any],
) -> tuple[Path, Path]:
    """Cria ``GEMINI_CLI_HOME`` privado preservando credenciais/config do usuário.

    O Gemini 0.74 rejeita ``GEMINI_CLI_SYSTEM_SETTINGS_PATH`` fora de diretórios
    protegidos por root.  Em vez de alterar ``~/.gemini/settings.json``, criamos
    um home próprio da sessão, symlinkamos os demais arquivos/diretórios do
    ``~/.gemini`` original (credenciais, extensões, trust) e gravamos o
    ``settings.json`` mesclado com os hooks oficiais.  O ``tmp`` de sessões é
    novo e isolado; o watcher do TermSwarm aponta para ele.
    """
    safe = safe_token(token)
    root = Path(base_dir) / "agents" / "gemini-home" / safe
    gemini_dir = root / ".gemini"
    gemini_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(gemini_dir, 0o700)
    except OSError:
        pass

    original_gemini = Path(original_home).expanduser() / ".gemini"
    original_settings: dict[str, Any] = {}
    if original_gemini.is_dir():
        settings_file = original_gemini / "settings.json"
        if settings_file.is_file():
            try:
                loaded = json.loads(settings_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    original_settings = loaded
            except (OSError, ValueError):
                original_settings = {}

        for item in original_gemini.iterdir():
            # settings.json é mesclado/gravado abaixo; tmp recebe sessões novas.
            if item.name in {"settings.json", "tmp"}:
                continue
            link = gemini_dir / item.name
            if link.exists() or link.is_symlink():
                continue
            try:
                os.symlink(item, link)
            except OSError:
                # Se symlink não for permitido (filesystem restritivo), copiamos
                # apenas arquivos pequenos de configuração; credenciais seguem
                # acessíveis no HOME original se o CLI respeitar outro caminho.
                if item.is_file() and item.stat().st_size <= 1_000_000:
                    try:
                        link.write_bytes(item.read_bytes())
                        os.chmod(link, 0o600)
                    except OSError:
                        pass

    settings_path = gemini_dir / "settings.json"
    settings = _merge_gemini_hooks(original_settings, hooks)
    _write_private(settings_path, json.dumps(settings, ensure_ascii=False, indent=2))
    (gemini_dir / "tmp").mkdir(parents=True, exist_ok=True, mode=0o700)
    return root, settings_path


def write_opencode_plugin(
    base_dir: os.PathLike[str] | str,
    token: str,
    event_path: Path,
) -> Path:
    safe = safe_token(token)
    plugin_dir = Path(base_dir) / "agents" / "opencode" / safe
    plugin_path = plugin_dir / "index.js"
    content = OPENCODE_PLUGIN_TEMPLATE.replace(
        "__EVENT_FILE__", json.dumps(str(event_path))
    )
    _write_private(plugin_path, content)
    return plugin_dir


def opencode_config_env(
    plugin_dir: Path,
    *,
    existing_config_content: str | None = None,
) -> dict[str, str]:
    """Gera ``OPENCODE_CONFIG_CONTENT`` preservando plugins/config já existentes."""
    config: dict[str, Any] = {}
    if existing_config_content:
        try:
            parsed = json.loads(existing_config_content)
            if isinstance(parsed, dict):
                config = parsed
        except (ValueError, TypeError):
            # Se o conteúdo existente não for JSON objeto, não tentamos
            # reescrevê-lo; o plugin ainda é entregue por arquivo local abaixo.
            config = {}

    plugins = config.get("plugins")
    if not isinstance(plugins, list):
        plugins = []
    plugins.append({"package": str(plugin_dir)})
    config["plugins"] = plugins
    return {"OPENCODE_CONFIG_CONTENT": json.dumps(config, ensure_ascii=False)}


def create_session_event_file(
    base_dir: os.PathLike[str] | str, token: str
) -> Path:
    safe = safe_token(token)
    path = Path(base_dir) / "agents" / "events" / f"events-{safe}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.close(fd)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path
