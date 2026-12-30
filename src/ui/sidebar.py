"""Barra lateral de gerenciamento de sessões."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.icons import icon_pixbuf  # noqa: E402
from ui.session_item import SessionItem  # noqa: E402


class Sidebar(Gtk.Box):
    """Cabeçalho "Terminais" + botão ``+`` + lista rolável de sessões."""

    def __init__(
        self,
        on_new_session: Callable[[], None],
        on_select_session: Callable[[object], None],
        on_delete_session: Callable[[object], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_select = on_select_session
        self._on_delete = on_delete_session
        self._items: dict[str, SessionItem] = {}
        self._syncing = False

        self.get_style_context().add_class("sidebar")
        self.set_size_request(180, -1)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header.get_style_context().add_class("sidebar-header")

        self.title_label = Gtk.Label(label="Terminais", xalign=0.0)
        self.title_label.set_hexpand(True)
        self.title_label.get_style_context().add_class("sidebar-title")

        self.new_button = Gtk.Button()
        self.new_button.set_relief(Gtk.ReliefStyle.NONE)
        self.new_button.set_valign(Gtk.Align.CENTER)
        self.new_button.get_style_context().add_class("new-session-btn")
        self.new_button.set_image(Gtk.Image.new_from_pixbuf(icon_pixbuf("plus", 16)))
        self.new_button.set_tooltip_text("Novo terminal (Ctrl+Shift+T)")
        self.new_button.get_accessible().set_name("Novo terminal")
        self.new_button.connect("clicked", lambda *_: on_new_session())

        header.pack_start(self.title_label, True, True, 0)
        header.pack_end(self.new_button, False, False, 0)
        self.pack_start(header, False, False, 0)

        self.scrolled = Gtk.ScrolledWindow()
        self.scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled.set_overlay_scrolling(True)
        self.scrolled.set_hexpand(True)
        self.scrolled.set_vexpand(True)

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.set_valign(Gtk.Align.START)
        self.listbox.get_style_context().add_class("session-list")
        self.listbox.connect("row-selected", self._on_row_selected)
        self.listbox.connect("row-activated", self._on_row_activated)

        self.scrolled.add(self.listbox)
        self.pack_start(self.scrolled, True, True, 0)
        self.show_all()

    # ------------------------------------------------------------- API
    def add_session(self, session) -> None:
        item = SessionItem(session, on_delete=self._on_item_delete)
        self._items[session.token] = item
        self.listbox.add(item)
        item.show_all()

    def remove_session(self, session) -> None:
        item = self._items.pop(session.token, None)
        if item is None:
            return
        item.detach()
        self.listbox.remove(item)
        item.destroy()

    def row_for(self, session) -> SessionItem | None:
        if session is None:
            return None
        return self._items.get(session.token)

    def select(self, session) -> None:
        """Reflete a sessão ativa na lista, sem reemitir seleção."""
        target = self.row_for(session)
        self._syncing = True
        try:
            if target is None:
                self.listbox.unselect_all()
            elif self.listbox.get_selected_row() is not target:
                self.listbox.select_row(target)
        finally:
            self._syncing = False
        for item in self._items.values():
            item.set_selected(item is target)
        if target is not None:
            self._ensure_visible(target)

    # --------------------------------------------------------- internos
    def _on_item_delete(self, session) -> None:
        self._on_delete(session)

    def _on_row_selected(self, listbox, row) -> None:
        if self._syncing or not isinstance(row, SessionItem):
            return
        for item in self._items.values():
            item.set_selected(item is row)
        self._on_select(row.session)

    def _on_row_activated(self, listbox, row) -> None:
        if isinstance(row, SessionItem):
            # Clique em uma linha já selecionada: apenas devolve o foco.
            self._on_select(row.session)

    def _ensure_visible(self, item: SessionItem) -> None:
        if not item.get_realized():
            return
        adjustment = self.scrolled.get_vadjustment()
        allocation = item.get_allocation()
        y, height = allocation.y, allocation.height
        lower = adjustment.get_lower()
        page = adjustment.get_page_size()
        value = adjustment.get_value()
        upper = max(lower, adjustment.get_upper() - page)
        if y < value:
            adjustment.set_value(max(lower, y - 3))
        elif y + height > value + page:
            adjustment.set_value(min(upper, y + height - page + 3))
