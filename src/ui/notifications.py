"""Controlador de notificações nativas e som discreto do TermSwarm.

O controlador não cria balões/próprio sistema de notificações: ele traduz
:class:`agents.events.AgentEvent` em ``Gio.Notification`` e envia pelo
``Gio.Application``.  Em ambientes de teste ou apps falsos sem
``send_notification``, nada é enviado.

O único som nativo usado é a campainha do display (``Gdk.Display.beep``),
leve e sem arquivos de áudio/dependências extras.  Por isso não há seletor de
arquivos de som: a especificação só o pede quando existe implementação nativa
confiável de seleção.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gio", "2.0")
from gi.repository import Gdk, Gio  # noqa: E402

from agents.events import (  # noqa: E402
    AUTHORIZATION,
    COMPLETED,
    ERROR,
    INTERACTION,
    AgentEvent,
)

log = logging.getLogger(__name__)


class NotificationController:
    """Aplica preferências, envia notificações e rastreia IDs por sessão."""

    def __init__(
        self,
        app: Any,
        settings: Any,
        *,
        sender: Callable[[str, Any], None] | None = None,
        withdrawer: Callable[[str], None] | None = None,
        sound_player: Callable[[], None] | None = None,
    ) -> None:
        self.app = app
        self.settings = settings
        self._sender = sender or self._default_send
        self._withdrawer = withdrawer or self._default_withdraw
        self._sound_player = sound_player or self._default_sound
        # token -> IDs de notificação ativas/recentes.
        self._notification_ids: dict[str, list[str]] = {}
        # Histórico mínimo para testes e diagnóstico.
        self.sent: list[tuple[str, str, str, str]] = []

    # ------------------------------------------------------------ preferências
    def is_kind_enabled(self, kind: str) -> bool:
        if not bool(getattr(self.settings, "notifications_enabled", True)):
            return False
        field = {
            COMPLETED: "notify_completed",
            AUTHORIZATION: "notify_authorization",
            INTERACTION: "notify_interaction",
            ERROR: "notify_error",
        }.get(kind)
        if field is None:
            return False
        return bool(getattr(self.settings, field, True))

    def sound_enabled(self) -> bool:
        return bool(
            getattr(self.settings, "notifications_enabled", True)
            and getattr(self.settings, "notification_sound_enabled", True)
        )

    # --------------------------------------------------------------- envio
    def dispatch(
        self,
        event: AgentEvent,
        *,
        session_name: str | None = None,
        agent_label: str | None = None,
    ) -> bool:
        """Envia a notificação se o tipo estiver habilitado.

        Retorna ``True`` quando uma notificação nativa foi entregue ao sender.
        O destaque visual da aba é responsabilidade da MainWindow e acontece
        independentemente do retorno.
        """
        if event is None or not self.is_kind_enabled(event.kind):
            return False

        agent = agent_label or self._agent_label(event.provider)
        target = session_name or "Sessão do agente"
        title = f"{agent} · {event.title}"
        body = f"{target}: {event.summary}"

        notification = Gio.Notification.new(title)
        notification.set_body(body)
        try:
            if event.kind in (AUTHORIZATION, ERROR):
                notification.set_priority(Gio.NotificationPriority.URGENT)
            elif event.kind == INTERACTION:
                notification.set_priority(Gio.NotificationPriority.HIGH)
            else:
                notification.set_priority(Gio.NotificationPriority.NORMAL)
        except Exception:  # pragma: no cover - prioridade é opcional
            log.debug("Não foi possível definir prioridade da notificação", exc_info=True)

        notification_id = f"termswarm:{event.session_token}:{event.event_id}"
        try:
            self._sender(notification_id, notification)
        except Exception:  # pragma: no cover - D-Bus/desktop pode falhar
            log.debug("Falha ao enviar notificação nativa", exc_info=True)
            return False

        self._notification_ids.setdefault(event.session_token, []).append(
            notification_id
        )
        self.sent.append((notification_id, event.kind, title, body))
        if self.sound_enabled():
            try:
                self._sound_player()
            except Exception:  # pragma: no cover - som não é crítico
                log.debug("Falha ao tocar som de notificação", exc_info=True)
        return True

    def clear_session(self, session_token: str) -> None:
        """Remove notificações ainda presentes na central do sistema."""
        token = str(session_token or "")
        for notification_id in self._notification_ids.pop(token, []):
            try:
                self._withdrawer(notification_id)
            except Exception:  # pragma: no cover
                log.debug("Falha ao retirar notificação", exc_info=True)

    # ------------------------------------------------------------- adaptadores
    def _default_send(self, notification_id: str, notification: Any) -> None:
        send = getattr(self.app, "send_notification", None)
        if callable(send):
            send(notification_id, notification)

    def _default_withdraw(self, notification_id: str) -> None:
        withdraw = getattr(self.app, "withdraw_notification", None)
        if callable(withdraw):
            withdraw(notification_id)

    @staticmethod
    def _default_sound() -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.beep()

    @staticmethod
    def _agent_label(provider: str | None) -> str:
        labels = {
            "codex": "Codex",
            "claude": "Claude Code",
            "gemini": "Gemini",
            "opencode": "OpenCode",
        }
        return labels.get(str(provider or ""), "Agente")
