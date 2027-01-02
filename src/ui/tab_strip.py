"""Faixa de abas internas de uma sessão principal (Etapa 2.2).

Componente puramente visual: recebe a lista de :class:`terminal.tab_manager.Tab`
e renderiza um chip por aba, com:

* clique simples para alternar;
* duplo-clique no rótulo (ou :meth:`start_rename`) para renomear inline;
* botão ✕ para fechar (oculto na aba âncora, que é protegida);
* botão ``+`` para criar uma aba.

Toda a decisão de estado/processos fica no ``MainWindow`` + ``TabManager``;
esta classe apenas emite callbacks.  O estilo usa as classes CSS
``session-tab*`` definidas no tema.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from ui.icons import icon_pixbuf  # noqa: E402

log = logging.getLogger(__name__)

_NOTIFICATION_GLYPHS = {
    "completed": "✓",
    "authorization": "!",
    "interaction": "?",
    "error": "✕",
}


class TabStrip(Gtk.Box):
    """Barra horizontal de abas com rolagem e botão de criação."""

    def __init__(
        self,
        *,
        on_select: Callable[[str], None],
        on_close: Callable[[str], None],
        on_new: Callable[[], None],
        on_rename: Callable[[str, str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.get_style_context().add_class("session-tab-bar")

        self._on_select = on_select
        self._on_close = on_close
        self._on_new = on_new
        self._on_rename = on_rename

        self._chips: dict[str, dict[str, Gtk.Widget]] = {}
        self._editing_id: Optional[str] = None
        self._commit_scheduled: Optional[str] = None

        # Área rolável horizontal para muitas abas.
        self._scroller = Gtk.ScrolledWindow()
        self._scroller.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER
        )
        self._scroller.set_hexpand(True)
        self._scroller.set_vexpand(False)
        self._scroller.set_min_content_height(36)
        self._scroller.get_style_context().add_class("session-tab-scroll")

        self._chip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._chip_box.get_style_context().add_class("session-tab-chips")
        self._chip_box.set_margin_start(6)
        self._chip_box.set_margin_end(6)
        self._chip_box.set_margin_top(3)
        self._chip_box.set_margin_bottom(3)
        self._scroller.add(self._chip_box)
        self.pack_start(self._scroller, True, True, 0)

        self._add_button = Gtk.Button()
        self._add_button.set_relief(Gtk.ReliefStyle.NONE)
        self._add_button.set_valign(Gtk.Align.CENTER)
        self._add_button.set_margin_end(8)
        self._add_button.set_tooltip_text("Nova aba (Ctrl+Shift+N)")
        self._add_button.get_accessible().set_name("Nova aba interna")
        self._add_button.get_style_context().add_class("session-tab-add")
        self._add_button.set_image(Gtk.Image.new_from_pixbuf(icon_pixbuf("plus", 14)))
        self._add_button.connect("clicked", lambda *_: self._on_new())
        self.pack_end(self._add_button, False, False, 0)

        # Define flags de visibilidade dos filhos estáticos; o MainWindow
        # oculta a faixa até existir uma sessão.
        self.show_all()

    # ------------------------------------------------------------- renderização
    def set_tabs(self, tabs, active_id: Optional[str]) -> None:
        """Reconstrói os chips a partir do estado do TabManager."""
        if self._editing_id is not None:
            # Não reconstrói durante uma renomeação em andamento.
            return
        for child in self._chip_box.get_children():
            child.destroy()
        self._chips.clear()

        for tab in tabs:
            self._chip_box.pack_start(
                self._build_chip(tab, tab.id == active_id), False, False, 0
            )

        self._chip_box.show_all()
        # Garante que o chip ativo fique visível após o layout.
        if active_id is not None:
            GLib.idle_add(self._reveal_chip, active_id)

    def _build_chip(self, tab, active: bool) -> Gtk.Widget:
        event_box = Gtk.EventBox()
        event_box.get_style_context().add_class("session-tab")
        if active:
            event_box.get_style_context().add_class("active")
        notification_kind = getattr(tab, "notification_kind", None)
        if notification_kind:
            event_box.get_style_context().add_class("has-notification")
            event_box.get_style_context().add_class(
                f"notify-{notification_kind}"
            )
        event_box.set_visible_window(True)

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_start(10)
        box.set_margin_end(6)
        box.set_margin_top(3)
        box.set_margin_bottom(3)

        notify_dot = Gtk.Label(
            label=_NOTIFICATION_GLYPHS.get(notification_kind or "", "●")
        )
        notify_dot.get_style_context().add_class("tab-notify-dot")
        if notification_kind:
            notify_dot.get_style_context().add_class(
                f"notify-{notification_kind}"
            )
            notify_dot.set_tooltip_text(
                getattr(tab, "notification_summary", "")
                or "Notificação do agente"
            )
        else:
            notify_dot.set_no_show_all(True)
            notify_dot.hide()
        box.pack_start(notify_dot, False, False, 0)

        label = Gtk.Label(label=tab.title)
        label.set_xalign(0.0)
        label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        label.set_max_width_chars(20)
        label.get_style_context().add_class("session-tab-label")
        box.pack_start(label, True, True, 0)

        entry = Gtk.Entry()
        entry.set_width_chars(16)
        entry.set_max_width_chars(24)
        entry.get_style_context().add_class("session-tab-entry")
        entry.set_no_show_all(True)
        box.pack_start(entry, True, True, 0)

        close_button = Gtk.Button(label="✕")
        close_button.set_relief(Gtk.ReliefStyle.NONE)
        close_button.set_can_focus(False)
        close_button.get_style_context().add_class("session-tab-close")
        close_button.set_tooltip_text("Fechar aba (Ctrl+Shift+F4)")
        if tab.is_anchor:
            # Aba principal da sessão é protegida: o fechamento é pela sessão.
            close_button.set_no_show_all(True)
        close_button.connect(
            "clicked", lambda *_b, tid=tab.id: self._on_close(tid)
        )
        box.pack_end(close_button, False, False, 0)

        event_box.add(box)
        event_box.connect("button-press-event", self._on_chip_press, tab.id)
        entry.connect("activate", lambda _e, tid=tab.id: self._commit(tid))
        entry.connect("focus-out-event", self._on_entry_focus_out, tab.id)
        entry.connect("key-press-event", self._on_entry_key, tab.id)

        self._chips[tab.id] = {
            "event_box": event_box,
            "label": label,
            "entry": entry,
            "close": close_button,
            "notify_dot": notify_dot,
        }
        return event_box

    def _reveal_chip(self, tab_id: str) -> bool:
        widgets = self._chips.get(tab_id)
        if widgets is None:
            return False
        chip = widgets["event_box"]
        adj = self._scroller.get_hadjustment()
        if adj is None or not chip.get_realized():
            return False
        alloc = chip.get_allocation()
        # Coordenadas do chip dentro do conteúdo rolável.
        x = alloc.x
        page = adj.get_page_size()
        lower = adj.get_lower()
        value = adj.get_value()
        if x < value:
            adj.set_value(max(lower, x))
        elif x + alloc.width > value + page:
            adj.set_value(x + alloc.width - page)
        return False

    # --------------------------------------------------------------- interação
    def _on_chip_press(self, _event_box, event, tab_id: str) -> bool:
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 1:
            # Duplo clique renomeia; clique simples alterna.
            if event.type == Gdk.EventType._2BUTTON_PRESS:
                self.start_rename(tab_id)
            else:
                self._on_select(tab_id)
            return True
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 2:
            self._on_close(tab_id)
            return True
        return False

    def start_rename(self, tab_id: str) -> None:
        widgets = self._chips.get(tab_id)
        if widgets is None:
            return
        self._editing_id = tab_id
        label: Gtk.Label = widgets["label"]
        entry: Gtk.Entry = widgets["entry"]
        entry.set_text(label.get_text())
        label.hide()
        entry.show()
        entry.grab_focus()
        GLib.idle_add(lambda: entry.select_region(0, -1) or False)

    def _on_entry_key(self, entry, event, tab_id: str) -> bool:
        if event.keyval == Gdk.KEY_Escape:
            self._cancel_rename(tab_id)
            return True
        return False

    def _on_entry_focus_out(self, _entry, _event, tab_id: str) -> bool:
        # Adia o commit para não destruir a entry durante o próprio sinal.
        if self._editing_id == tab_id and self._commit_scheduled != tab_id:
            self._commit_scheduled = tab_id
            GLib.idle_add(self._commit, tab_id)
        return False

    def _cancel_rename(self, tab_id: str) -> None:
        widgets = self._chips.get(tab_id)
        self._editing_id = None
        self._commit_scheduled = None
        if widgets is not None:
            widgets["entry"].hide()
            widgets["label"].show()

    def _commit(self, tab_id: str) -> bool:
        self._commit_scheduled = None
        widgets = self._chips.get(tab_id)
        if widgets is None or self._editing_id != tab_id:
            return False
        entry: Gtk.Entry = widgets["entry"]
        text = entry.get_text().strip()
        self._editing_id = None
        if text:
            self._on_rename(tab_id, text)
        else:
            self._cancel_rename(tab_id)
        return False
