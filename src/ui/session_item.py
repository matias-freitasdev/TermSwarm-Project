"""Linha de uma sessão na barra lateral."""

from __future__ import annotations

import math
import time
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from terminal.cwd_tracker import format_cwd  # noqa: E402
from ui.icons import icon_pixbuf  # noqa: E402

# Quanto tempo o indicador de atividade permanece aceso após a última saída.
ACTIVITY_HOLD_MS = 1100
# Intervalo mínimo entre reinícios do temporizador (evita churn em saída intensa).
ACTIVITY_RESTART_S = 0.5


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
            cr.set_source_rgba(0.72, 0.63, 1.0, 0.24)
            cr.arc(cx, cy, 5.6, 0.0, math.tau)
            cr.fill()
            cr.set_source_rgba(0.83, 0.76, 1.0, 0.98)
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
    ) -> None:
        super().__init__()
        self.session = session
        self._on_delete = on_delete
        self._activity_source = 0
        self._activity_mark = 0.0
        self._selected = False

        context = self.get_style_context()
        context.add_class("session-row")
        self.set_selectable(True)
        self.set_activatable(True)

        outer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        outer.get_style_context().add_class("session-row-content")

        self.icon = Gtk.Image.new_from_pixbuf(icon_pixbuf("terminal", 20))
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
        texts.pack_start(self.cwd_label, False, False, 0)
        outer.pack_start(texts, True, True, 0)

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
        self.connect("destroy", self._on_destroy)

    # -------------------------------------------------------------- ações
    def _on_delete_clicked(self, button) -> None:
        if self._on_delete is not None:
            self._on_delete(self.session)

    # ------------------------------------------------------------- eventos
    def _on_cwd_changed(self, session, path: str) -> None:
        self.cwd_label.set_text(format_cwd(path, session.home))
        self._update_cwd_tooltip(path)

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
            icon_pixbuf("terminal-active" if selected else "terminal", 20)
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
        self._stop_activity_timer()

    def _stop_activity_timer(self) -> None:
        if self._activity_source:
            GLib.source_remove(self._activity_source)
            self._activity_source = 0

    def _on_destroy(self, widget) -> None:
        self.detach()
        self._on_delete = None
