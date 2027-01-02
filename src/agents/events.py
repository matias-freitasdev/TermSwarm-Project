"""Eventos estruturados de agentes para notificações do TermSwarm.

Este módulo é intencionalmente independente de GTK e de processos: ele apenas
define o contrato dos eventos, faz parsing de arquivos JSONL oficiais/hooks e
implementa deduplicação em memória.

Nenhum evento é inferido por silêncio de terminal ou por palavras comuns.  Os
eventos só nascem de:

* hooks oficiais (Claude Code e Gemini CLI);
* transcript JSONL append-only do Codex;
* plugin oficial de eventos do OpenCode.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Tipos públicos de notificação.
COMPLETED = "completed"
AUTHORIZATION = "authorization"
INTERACTION = "interaction"
ERROR = "error"

# Evento interno de ciclo de turno, usado apenas para limpar estado pendente.
AUTHORIZATION_RESOLVED = "authorization_resolved"

NOTIFICATION_KINDS: tuple[str, ...] = (
    COMPLETED,
    AUTHORIZATION,
    INTERACTION,
    ERROR,
)

KIND_LABELS: dict[str, str] = {
    COMPLETED: "Tarefa concluída",
    AUTHORIZATION: "Autorização necessária",
    INTERACTION: "Interação necessária",
    ERROR: "Erro do agente",
}

KIND_SUMMARIES: dict[str, str] = {
    COMPLETED: "O agente concluiu a tarefa.",
    AUTHORIZATION: "O agente aguarda permissão para continuar.",
    INTERACTION: "O agente precisa de uma resposta ou escolha.",
    ERROR: "O agente relatou um erro relevante.",
}

# Mantém o dedup limitado mesmo em sessões muito longas.
_MAX_SEEN_IDS_PER_SESSION = 1000
_MAX_EVENT_LINE_BYTES = 2_000_000


@dataclass(frozen=True)
class AgentEvent:
    """Evento normalizado de um agente em uma sessão TermSwarm."""

    session_token: str
    provider: str
    kind: str
    event_id: str
    summary: str
    tool_name: str | None = None
    auth_key: str | None = None
    occurred_at: float = field(default_factory=time.time)
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return KIND_LABELS.get(self.kind, "Atualização do agente")


def _clean(value: Any, limit: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split()).strip()
    if not text:
        return None
    return text[:limit]


def _event_id_from(data: dict[str, Any], *names: str) -> str | None:
    for name in names:
        value = data.get(name)
        if isinstance(value, (str, int)) and str(value).strip():
            return f"{name}:{str(value).strip()[:180]}"
    return None


def _safe_json_line(line: str) -> dict[str, Any] | None:
    if not line or len(line) > _MAX_EVENT_LINE_BYTES:
        return None
    try:
        data = json.loads(line)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _make_event(
    *,
    provider: str,
    kind: str,
    event_id: str,
    summary: str | None = None,
    tool_name: str | None = None,
    auth_key: str | None = None,
    data: dict[str, Any] | None = None,
) -> AgentEvent:
    return AgentEvent(
        session_token="",
        provider=provider,
        kind=kind,
        event_id=event_id[:240],
        summary=(summary or KIND_SUMMARIES.get(kind, "Atualização do agente."))[:300],
        tool_name=_clean(tool_name, 120),
        auth_key=_clean(auth_key, 240),
        data=data or {},
    )


# ----------------------------------------------------------- hooks genéricos
_HOOK_SCALAR_KEYS = (
    "hook_event_name",
    "event_name",
    "notification_type",
    "tool_name",
    "toolName",
    "session_id",
    "sessionId",
    "tool_use_id",
    "toolUseID",
    "id",
    "request_id",
    "requestId",
    "call_id",
    "callId",
    "turn_id",
    "turnId",
    "stop_hook_active",
)


def sanitize_hook_payload(payload: Any) -> dict[str, Any]:
    """Remove conteúdo de conversa e mantém apenas metadados de roteamento."""
    if not isinstance(payload, dict):
        return {}
    clean: dict[str, Any] = {}
    for key in _HOOK_SCALAR_KEYS:
        if key not in payload:
            continue
        value = payload[key]
        if isinstance(value, bool):
            clean[key] = value
        elif isinstance(value, (str, int)) and value == value:
            text = str(value).strip()
            if text:
                clean[key] = text[:200]
    return clean


def _hook_field(event: dict[str, Any], *names: str) -> Any:
    for name in names:
        if name in event:
            return event[name]
    return None


def parse_hook_record(line: str, provider: str | None = None) -> AgentEvent | None:
    """Converte uma linha do gravador de hooks em :class:`AgentEvent`.

    O formato do TermSwarm é um envelope ``kind_hint`` + ``event``; a função
    também aceita o payload bruto do hook para facilitar testes e diagnóstico.
    """
    data = _safe_json_line(line)
    if data is None:
        return None

    envelope_event = data.get("event")
    if isinstance(envelope_event, dict):
        event = envelope_event
        provider = provider or _clean(data.get("provider")) or "unknown"
        kind_hint = _clean(data.get("kind_hint"))
        envelope_id = _clean(data.get("event_id"), 200)
    else:
        event = data
        provider = provider or "unknown"
        kind_hint = None
        envelope_id = None

    hook_name = _clean(
        _hook_field(event, "hook_event_name", "event_name"), 100
    )
    notification_type = _clean(event.get("notification_type"), 100)
    tool_name = _clean(_hook_field(event, "tool_name", "toolName"), 120)
    session_id = _clean(_hook_field(event, "session_id", "sessionId"), 160)
    request_id = _event_id_from(
        event,
        "tool_use_id",
        "toolUseID",
        "request_id",
        "requestId",
        "call_id",
        "callId",
        "id",
    )

    kind = kind_hint
    if kind == "claude_notification":
        if notification_type == "permission_prompt":
            kind = AUTHORIZATION
        elif notification_type == "elicitation_dialog":
            kind = INTERACTION
        else:
            # idle_prompt e outros avisos não são pedidos confiáveis de ação.
            return None

    if kind == AUTHORIZATION_RESOLVED:
        return _make_event(
            provider=provider,
            kind=AUTHORIZATION_RESOLVED,
            event_id=envelope_id or request_id or f"resolved:{hook_name}:{time.time_ns()}",
            tool_name=tool_name,
        )

    if kind not in NOTIFICATION_KINDS:
        return None

    # Hooks de notificação do Gemini 0.74 só expõem ToolPermission.
    if provider == "gemini" and hook_name == "Notification":
        if notification_type and notification_type != "ToolPermission":
            return None
        kind = AUTHORIZATION

    stable_id = request_id or session_id or hook_name or kind
    # IDs estáveis da própria ferramenta (tool_use_id/request_id) são melhores
    # que o UUID da invocação do hook; na ausência deles, usa-se o envelope.
    event_id = request_id or envelope_id or f"{provider}:{kind}:{stable_id}"
    auth_key = None
    if kind == AUTHORIZATION:
        auth_key = request_id or f"{tool_name or 'permission'}:{notification_type or 'prompt'}"

    summary = None
    if kind == AUTHORIZATION and tool_name:
        summary = f"Permissão necessária para a ferramenta {tool_name}."
    elif kind == INTERACTION and tool_name:
        summary = f"O agente quer usar {tool_name} e precisa da sua resposta."

    return _make_event(
        provider=provider,
        kind=kind,
        event_id=event_id,
        summary=summary,
        tool_name=tool_name,
        auth_key=auth_key,
        data={
            "hook": hook_name,
            "notification_type": notification_type,
            "session_id": session_id,
        },
    )


# ------------------------------------------------------------- Codex JSONL
def parse_codex_event_line(line: str) -> AgentEvent | None:
    """Mapeia ``event_msg`` estruturado do rollout JSONL do Codex."""
    data = _safe_json_line(line)
    if data is None or data.get("type") != "event_msg":
        return None
    payload = data.get("payload")
    if not isinstance(payload, dict):
        return None

    event_type = _clean(payload.get("type"), 100)
    if not event_type:
        return None

    turn_id = _clean(payload.get("turn_id") or payload.get("turnId"), 160)
    item_id = _clean(payload.get("item_id") or payload.get("itemId"), 160)
    call_id = _clean(payload.get("call_id") or payload.get("callId"), 160)
    request_id = _clean(
        payload.get("request_id")
        or payload.get("requestId")
        or payload.get("id"),
        160,
    )
    correlation = request_id or call_id or item_id or turn_id or event_type

    if event_type == "task_complete":
        return _make_event(
            provider="codex",
            kind=COMPLETED,
            event_id=f"codex:completed:{turn_id or correlation}",
            data={"turn_id": turn_id},
        )

    if event_type in ("exec_approval_request", "apply_patch_approval_request"):
        tool = "apply_patch" if event_type.startswith("apply_patch") else "exec"
        return _make_event(
            provider="codex",
            kind=AUTHORIZATION,
            event_id=f"codex:auth:{correlation}",
            summary=(
                "O Codex solicita aprovação para aplicar um patch."
                if tool == "apply_patch"
                else "O Codex solicita aprovação para executar um comando."
            ),
            tool_name=tool,
            auth_key=f"codex:{event_type}:{request_id or call_id or turn_id or 'pending'}",
            data={"turn_id": turn_id, "item_id": item_id},
        )

    if event_type in ("request_user_input", "elicitation_request"):
        return _make_event(
            provider="codex",
            kind=INTERACTION,
            event_id=f"codex:interaction:{correlation}",
            summary="O Codex precisa de uma resposta ou informação.",
            tool_name="request_user_input" if event_type == "request_user_input" else "elicitation",
            data={"turn_id": turn_id, "item_id": item_id},
        )

    if event_type in ("stream_error", "error"):
        error_type = _clean(payload.get("error_type") or payload.get("errorType"), 120)
        return _make_event(
            provider="codex",
            kind=ERROR,
            event_id=f"codex:error:{turn_id or correlation}:{error_type or 'stream'}",
            summary="O Codex relatou um erro durante a execução.",
            data={"error_type": error_type, "turn_id": turn_id},
        )

    if event_type in ("exec_command_begin", "task_started"):
        # Sinal estruturado de que uma aprovação anterior foi aceita e o turno
        # começou/executou; usado apenas para liberar o estado de autorização.
        return _make_event(
            provider="codex",
            kind=AUTHORIZATION_RESOLVED,
            event_id=f"codex:resolved:{turn_id or correlation}",
            data={"turn_id": turn_id},
        )

    return None


# ----------------------------------------------------------- OpenCode plugin
def parse_opencode_event_record(line: str) -> AgentEvent | None:
    """Converte o registro JSONL produzido pelo plugin oficial do OpenCode."""
    data = _safe_json_line(line)
    if data is None:
        return None

    event_type = _clean(data.get("type"), 160)
    if not event_type or event_type == "termswarm.plugin_error":
        # Uma falha do nosso plugin não é um erro do agente e não deve gerar
        # notificação falsa.
        return None

    payload = data.get("data")
    if not isinstance(payload, dict):
        payload = data

    session_id = _clean(payload.get("sessionID") or payload.get("sessionId"), 160)
    event_id = _clean(data.get("id"), 200) or _event_id_from(
        payload, "id", "requestID", "requestId"
    )

    if event_type == "session.execution.succeeded":
        return _make_event(
            provider="opencode",
            kind=COMPLETED,
            event_id=event_id or f"opencode:completed:{session_id}:{time.time_ns()}",
            data={"session_id": session_id},
        )

    if event_type == "session.execution.failed":
        error = payload.get("error")
        error_type = None
        if isinstance(error, dict):
            error_type = _clean(error.get("type"), 120)
        return _make_event(
            provider="opencode",
            kind=ERROR,
            event_id=event_id or f"opencode:error:{session_id}:{error_type or 'unknown'}",
            summary="O OpenCode relatou uma falha na execução.",
            data={"session_id": session_id, "error_type": error_type},
        )

    if event_type == "permission.asked":
        request_id = _clean(payload.get("id") or payload.get("requestID"), 180)
        return _make_event(
            provider="opencode",
            kind=AUTHORIZATION,
            event_id=event_id or f"opencode:auth:{request_id or session_id}",
            summary="O OpenCode aguarda uma permissão.",
            tool_name=_clean((payload.get("source") or {}).get("id"))
            if isinstance(payload.get("source"), dict)
            else None,
            auth_key=f"opencode:permission:{request_id or session_id or 'pending'}",
            data={"session_id": session_id, "request_id": request_id},
        )

    if event_type == "form.created":
        form = payload.get("form")
        form_id = None
        title = None
        if isinstance(form, dict):
            form_id = _clean(form.get("id"), 180)
            title = _clean(form.get("title"), 160)
        return _make_event(
            provider="opencode",
            kind=INTERACTION,
            event_id=event_id or f"opencode:form:{form_id or session_id}",
            summary=title or "O OpenCode precisa de uma resposta em um formulário.",
            tool_name="form",
            auth_key=f"opencode:form:{form_id or session_id}",
            data={"session_id": session_id, "form_id": form_id},
        )

    if event_type in ("permission.replied", "form.replied", "form.cancelled"):
        return _make_event(
            provider="opencode",
            kind=AUTHORIZATION_RESOLVED,
            event_id=event_id or f"opencode:resolved:{session_id}:{time.time_ns()}",
            data={"session_id": session_id},
        )

    return None


# ------------------------------------------------------------- file watcher
def read_new_complete_lines(
    path: Path, offset: int, max_bytes: int = 1_000_000
) -> tuple[list[str], int]:
    """Leitura incremental sem processar linha parcial (arquivo append-only)."""
    try:
        size = path.stat().st_size
        if size < offset:
            offset = 0
        if size == offset:
            return [], offset
        with open(path, "rb") as handle:
            handle.seek(offset)
            chunk = handle.read(max_bytes)
    except OSError:
        return [], offset

    if not chunk:
        return [], offset
    end = chunk.rfind(b"\n")
    if end < 0:
        return [], offset
    complete = chunk[:end]
    new_offset = offset + end + 1
    return [line.decode("utf-8", "replace") for line in complete.split(b"\n")], new_offset


class JsonlEventWatcher:
    """Acompanha um arquivo JSONL de eventos de hook/plugin."""

    def __init__(
        self,
        path: os.PathLike[str] | str,
        provider: str,
        *,
        parser: Any | None = None,
    ) -> None:
        self.path = Path(path)
        self.provider = provider
        self.offset = 0
        self._parser = parser

    def poll(self) -> list[AgentEvent]:
        lines, new_offset = read_new_complete_lines(self.path, self.offset)
        self.offset = new_offset
        events: list[AgentEvent] = []
        for line in lines:
            if self._parser is not None:
                event = self._parser(line)
            elif self.provider == "opencode":
                event = parse_opencode_event_record(line)
            else:
                event = parse_hook_record(line, self.provider)
            if event is not None:
                events.append(event)
        return events


# ------------------------------------------------------------- deduplicação
class EventDeduplicator:
    """Deduplica eventos por sessão/identidade e autorização pendente."""

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, None]] = {}
        self._pending_auth: dict[str, str] = {}

    def accept(self, session_token: str, event: AgentEvent) -> bool:
        token = str(session_token or "")
        if not token:
            return False

        if event.kind == AUTHORIZATION_RESOLVED:
            self.clear_authorization(token)
            return False

        seen = self._seen.setdefault(token, {})
        identity = event.event_id or f"{event.kind}:{event.auth_key or time.time_ns()}"

        if event.kind == AUTHORIZATION:
            # Enquanto há uma autorização pendente na sessão, sinais
            # secundários (PermissionRequest + Notification, por exemplo) não
            # repetem o alerta.  Um evento estruturado de resolução, conclusão
            # ou erro limpa este estado e permite uma nova autorização legítima.
            if token in self._pending_auth:
                seen[identity] = None
                self._trim(seen)
                return False
            self._pending_auth[token] = event.auth_key or identity

        if identity in seen:
            return False

        seen[identity] = None
        self._trim(seen)

        if event.kind in (COMPLETED, ERROR):
            self._pending_auth.pop(token, None)
        return True

    def clear_authorization(self, session_token: str) -> None:
        self._pending_auth.pop(str(session_token or ""), None)

    def remove_session(self, session_token: str) -> None:
        token = str(session_token or "")
        self._seen.pop(token, None)
        self._pending_auth.pop(token, None)

    def clear(self) -> None:
        self._seen.clear()
        self._pending_auth.clear()

    @staticmethod
    def _trim(seen: dict[str, None]) -> None:
        if len(seen) <= _MAX_SEEN_IDS_PER_SESSION:
            return
        excess = len(seen) - _MAX_SEEN_IDS_PER_SESSION
        for key in list(seen.keys())[:excess]:
            seen.pop(key, None)


def event_identity(event: AgentEvent) -> str:
    """Auxiliar para testes/depuração."""
    return event.event_id
