"""Linha de uma sessão na barra lateral."""

from __future__ import annotations

import math
import time
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from agents.quota import QuotaSnapshot, present_quota  # noqa: E402
from config.themes import get_theme  # noqa: E402
from terminal.cwd_tracker import format_cwd  # noqa: E402
from ui.icons import agent_image_pixbuf, icon_pixbuf  # noqa: E402
from ui.theme import current_theme  # noqa: E402

# Quanto tempo o indicador de atividade permanece aceso após a última saída.
ACTIVITY_HOLD_MS = 1100
# Intervalo mínimo entre reinícios do temporizador (evita churn em saída intensa).
ACTIVITY_RESTART_S = 0.5

_NOTIFICATION_GLYPHS = {
    "completed": "✓",
    "authorization": "!",
    "interaction": "?",
    "error": "✕",
}


def _hex_rgb(color: str) -> tuple[float, float, float]:
    text = (color or "").lstrip("#")
    if len(text) != 6:
        return (0.36, 0.36, 0.44)
    try:
        return tuple(int(text[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return (0.36, 0.36, 0.44)


def _rounded_rect(cr, x: float, y: float, width: float, height: float, radius: float):
    radius = max(0.0, min(radius, width / 2.0, height / 2.0))
    cr.new_sub_path()
    cr.arc(x + width - radius, y + radius, radius, -math.pi / 2.0, 0.0)
    cr.arc(x + width - radius, y + height - radius, radius, 0.0, math.pi / 2.0)
    cr.arc(x + radius, y + height - radius, radius, math.pi / 2.0, math.pi)
    cr.arc(x + radius, y + radius, radius, math.pi, 3.0 * math.pi / 2.0)
    cr.close_path()


def session_icon_pixbuf(session, selected: bool = False):
    """Pixbuf do ícone da sessão.

    Sessões de agente usam a imagem real do agente (arquivo de ``assets/``);
    sessões normais mantêm o ícone de terminal.
    """
    agent_spec = getattr(session, "agent_spec", None)
    if agent_spec is not None and getattr(agent_spec, "icon", None):
        pixbuf = agent_image_pixbuf(agent_spec.icon, 20)
        if pixbuf is not None:
            return pixbuf
        # Fallback: ícone SVG correspondente, caso a imagem real não
        # esteja disponível (por exemplo, sem suporte a webp no GdkPixbuf).
        return icon_pixbuf(agent_spec.icon, 20)
    return icon_pixbuf("terminal-active" if selected else "terminal", 20)


class QuotaBar(Gtk.DrawingArea):
    """Barra discreta de uso da quota (verde/amarelo/laranja/vermelho/cinza)."""

    def __init__(self) -> None:
        super().__init__()
        self._available = False
        self._fraction = 0.0
        self._color = "#5d5c70"
        self._level = "unavailable"
        self.set_size_request(42, 6)
        self.set_valign(Gtk.Align.CENTER)
        self.set_hexpand(True)
        self.connect("draw", self._on_draw)

    def set_state(self, fraction: float, color: str, available: bool, level: str) -> None:
        fraction = max(0.0, min(1.0, float(fraction)))
        if (
            fraction == self._fraction
            and color == self._color
            and bool(available) == self._available
            and level == self._level
        ):
            return
        self._fraction = fraction
        self._color = color
        self._available = bool(available)
        self._level = level
        self.queue_draw()

    def _on_draw(self, widget, cr) -> bool:
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        if width <= 0 or height <= 0:
            return False
        radius = height / 2.0
        if not self._available:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.05)
            _rounded_rect(cr, 0, 0, width, height, radius)
            cr.fill()
            r, g, b = _hex_rgb(self._color)
            cr.set_source_rgba(r, g, b, 0.75)
            cr.set_line_width(1.0)
            cr.set_dash([2.0, 2.0])
            _rounded_rect(cr, 0.5, 0.5, max(0.0, width - 1.0), max(0.0, height - 1.0), radius)
            cr.stroke()
            cr.set_dash([])
            return False
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.11)
        _rounded_rect(cr, 0, 0, width, height, radius)
        cr.fill()
        if self._fraction > 0.0:
            fill_width = max(0.0, min(width, width * self._fraction))
            if fill_width > 0.0:
                r, g, b = _hex_rgb(self._color)
                cr.set_source_rgba(r, g, b, 1.0)
                _rounded_rect(cr, 0.0, 0.0, fill_width, height, min(radius, fill_width / 2.0))
                cr.fill()
        return False


class ActivityDot(Gtk.DrawingArea):
    """Pequeno ponto que acende quando o terminal produz saída."""

    def __init__(self) -> None:
        super().__init__()
        self._active = False
        self.set_size_request(12, 12)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._on_draw)

    def set_active(self, active: bool) -> None:
        active = bool(active)
        if active != self._active:
            self._active = active
            self.queue_draw()

    def _on_draw(self, widget, cr) -> bool:
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        cx, cy = width / 2.0, height / 2.0
        if self._active:
            # Cor de destaque do tema ativo (o padrão reproduz o violeta original).
            accent = _hex_rgb(get_theme(current_theme()).colors["accent_soft"])
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.24)
            cr.arc(cx, cy, 5.6, 0.0, math.tau)
            cr.fill()
            cr.set_source_rgba(accent[0], accent[1], accent[2], 0.98)
            cr.arc(cx, cy, 3.0, 0.0, math.tau)
            cr.fill()
        else:
            cr.set_source_rgba(1.0, 1.0, 1.0, 0.15)
            cr.arc(cx, cy, 2.4, 0.0, math.tau)
            cr.fill()
        return False


class SessionItem(Gtk.ListBoxRow):
    """Item da lista de sessões: ícone, nome, diretório, atividade e lixeira."""

    def __init__(
        self,
        session,
        on_delete: Callable[[object], None] | None = None,
        quota_runtime=None,
    ) -> None:
        super().__init__()
        self.session = session
        self._on_delete = on_delete
        self._quota_runtime = quota_runtime
        self._quota_handler_id = 0
        self.quota_row = None
        self.quota_bar = None
        self.quota_label = None
        self._activity_source = 0
        self._activity_mark = 0.0
        self._selected = False

        context = self.get_style_context()
        context.add_class("session-row")
        self.set_selectable(True)
        self.set_activatable(True)

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        outer.get_style_context().add_class("session-row-content")

        self.icon = Gtk.Image.new_from_pixbuf(
            session_icon_pixbuf(session)
        )
        self.icon.set_valign(Gtk.Align.CENTER)
        outer.pack_start(self.icon, False, False, 0)

        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        texts.set_valign(Gtk.Align.CENTER)
        texts.set_hexpand(True)

        self.name_label = Gtk.Label(label=session.name, xalign=0.0)
        self.name_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.name_label.set_max_width_chars(18)
        self.name_label.get_style_context().add_class("session-name")

        self.cwd_label = Gtk.Label(label=format_cwd(session.cwd, session.home), xalign=0.0)
        self.cwd_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.cwd_label.set_max_width_chars(24)
        self.cwd_label.get_style_context().add_class("session-cwd")
        self._update_cwd_tooltip(session.cwd)

        texts.pack_start(self.name_label, False, False, 0)

        if getattr(session, "agent_spec", None) is not None:
            self.quota_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.quota_row.set_valign(Gtk.Align.CENTER)
            self.quota_row.get_style_context().add_class("quota-row")
            self.quota_bar = QuotaBar()
            self.quota_label = Gtk.Label(label="", xalign=0.0)
            self.quota_label.set_ellipsize(Pango.EllipsizeMode.END)
            self.quota_label.set_max_width_chars(16)
            self.quota_label.get_style_context().add_class("quota-label")
            self.quota_row.pack_start(self.quota_bar, True, True, 0)
            self.quota_row.pack_start(self.quota_label, False, False, 0)
            texts.pack_start(self.quota_row, False, False, 0)

        texts.pack_start(self.cwd_label, False, False, 0)
        outer.pack_start(texts, True, True, 0)

        self.notification_dot = Gtk.Label(label="●")
        self.notification_dot.get_style_context().add_class("session-notify-dot")
        self.notification_dot.set_no_show_all(True)
        self.notification_dot.hide()
        outer.pack_start(self.notification_dot, False, False, 0)

        self.activity = ActivityDot()
        outer.pack_start(self.activity, False, False, 0)

        self.delete_button = Gtk.Button()
        self.delete_button.set_relief(Gtk.ReliefStyle.NONE)
        self.delete_button.set_can_focus(False)
        self.delete_button.set_valign(Gtk.Align.CENTER)
        self.delete_button.get_style_context().add_class("delete-btn")
        self.delete_button.set_image(Gtk.Image.new_from_pixbuf(icon_pixbuf("trash", 16)))
        self.delete_button.set_tooltip_text(f"Encerrar {session.name}")
        self.delete_button.connect("clicked", self._on_delete_clicked)
        outer.pack_end(self.delete_button, False, False, 0)

        self.add(outer)
        self.show_all()

        self._handler_ids = [
            session.connect("cwd-changed", self._on_cwd_changed),
            session.connect("activity", self._on_activity),
        ]
        if getattr(session, "agent_spec", None) is not None:
            self._handler_ids.append(
                session.connect("model-changed", self._on_model_changed)
            )
            if self._quota_runtime is not None:
                self._quota_handler_id = self._quota_runtime.connect(
                    "quota-changed", self._on_quota_changed
                )
            self._refresh_quota()
        self.connect("destroy", self._on_destroy)

    # ------------------------------------------------------- notificações
    def set_notification(self, kind: str | None, summary: str = "") -> None:
        """Mostra/limpa o indicador estruturado de evento do agente."""
        context = self.get_style_context()
        dot_context = self.notification_dot.get_style_context()
        for class_name in list(context.list_classes()):
            if class_name.startswith("notify-") or class_name == "session-notify":
                context.remove_class(class_name)
        for class_name in list(dot_context.list_classes()):
            if class_name.startswith("notify-"):
                dot_context.remove_class(class_name)

        if not kind:
            self.notification_dot.set_text("●")
            self.notification_dot.hide()
            self.set_tooltip_text(None)
            return

        self.notification_dot.set_text(_NOTIFICATION_GLYPHS.get(kind, "●"))
        context.add_class("session-notify")
        context.add_class(f"notify-{kind}")
        dot_context.add_class(f"notify-{kind}")
        self.notification_dot.set_tooltip_text(summary or "Notificação do agente")
        self.notification_dot.show()
        self.set_tooltip_text(summary or "Notificação do agente")

    # -------------------------------------------------------------- ações
    def _on_delete_clicked(self, button) -> None:
        if self._on_delete is not None:
            self._on_delete(self.session)

    # ------------------------------------------------------------- eventos
    def _on_cwd_changed(self, session, path: str) -> None:
        self.cwd_label.set_text(format_cwd(path, session.home))
        self._update_cwd_tooltip(path)

    def _on_model_changed(self, session) -> None:
        self.name_label.set_text(session.name)
        self.name_label.set_tooltip_text(session.name)
        self.delete_button.set_tooltip_text(f"Encerrar {session.name}")

    def _on_quota_changed(self, runtime, provider: str, snapshot) -> None:
        agent_spec = getattr(self.session, "agent_spec", None)
        if agent_spec is not None and provider == agent_spec.provider:
            self._apply_quota(snapshot)

    def _refresh_quota(self) -> None:
        agent_spec = getattr(self.session, "agent_spec", None)
        if agent_spec is None or self.quota_bar is None:
            return
        provider = agent_spec.provider
        if self._quota_runtime is not None:
            snapshot = self._quota_runtime.current_snapshot(provider)
            hint = self._quota_runtime.quota_refresh_hint(provider)
        else:
            snapshot = QuotaSnapshot.unavailable(provider, "Quota da conta indisponível.")
            hint = None
        self._apply_quota(snapshot, hint=hint)

    def _apply_quota(self, snapshot, hint: str | None = None) -> None:
        if self.quota_bar is None or self.quota_label is None or self.quota_row is None:
            return
        agent_spec = getattr(self.session, "agent_spec", None)
        if self._quota_runtime is not None and hint is None and agent_spec is not None:
            hint = self._quota_runtime.quota_refresh_hint(agent_spec.provider)
        presentation = present_quota(snapshot, now=time.time(), refresh_hint=hint)
        self.quota_bar.set_state(
            presentation.fraction,
            presentation.color,
            presentation.available,
            presentation.level,
        )
        self.quota_label.set_text(presentation.short_label)
        for widget in (self.quota_row, self.quota_bar, self.quota_label):
            widget.set_tooltip_text(presentation.tooltip)
        self.quota_bar.get_accessible().set_name(
            f"Quota da conta: {presentation.short_label}"
        )

    def _update_cwd_tooltip(self, path: str) -> None:
        self.cwd_label.set_tooltip_text(path or None)

    def _on_activity(self, session) -> None:
        now = time.monotonic()
        if self._activity_source:
            if now - self._activity_mark < ACTIVITY_RESTART_S:
                return
            GLib.source_remove(self._activity_source)
            self._activity_source = 0
        self._activity_mark = now
        self.activity.set_active(True)
        self._activity_source = GLib.timeout_add(ACTIVITY_HOLD_MS, self._clear_activity)

    def _clear_activity(self) -> bool:
        self._activity_source = 0
        self.activity.set_active(False)
        return False

    # ------------------------------------------------------------- estado
    def set_selected(self, selected: bool) -> None:
        selected = bool(selected)
        if selected == self._selected:
            return
        self._selected = selected
        self.icon.set_from_pixbuf(
            session_icon_pixbuf(self.session, selected=selected)
        )

    # ------------------------------------------------------------ limpeza
    def detach(self) -> None:
        """Desconecta os sinais da sessão antes de o widget ser destruído."""
        for handler_id in self._handler_ids:
            try:
                self.session.disconnect(handler_id)
            except (TypeError, ValueError):
                pass
        self._handler_ids = []
        if self._quota_handler_id and self._quota_runtime is not None:
            try:
                self._quota_runtime.disconnect(self._quota_handler_id)
            except (TypeError, ValueError):
                pass
        self._quota_handler_id = 0
        self._stop_activity_timer()

    def _stop_activity_timer(self) -> None:
        if self._activity_source:
            GLib.source_remove(self._activity_source)
            self._activity_source = 0

    def _on_destroy(self, widget) -> None:
        self.detach()
        self._on_delete = None
        self._quota_runtime = None
