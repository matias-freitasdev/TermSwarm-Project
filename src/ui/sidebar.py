"""Barra lateral de gerenciamento de sessões."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from agents.specs import AGENTS  # noqa: E402
from ui.icons import icon_pixbuf  # noqa: E402
from ui.session_item import SessionItem  # noqa: E402


class Sidebar(Gtk.Box):
    """Cabeçalho, lista rolável de sessões e botão fixo "Nova aba"."""

    def __init__(
        self,
        on_new_session: Callable[[], None],
        on_select_session: Callable[[object], None],
        on_delete_session: Callable[[object], None],
        *,
        on_new_agent: Callable[[object], None] | None = None,
        runtime=None,
        agents=AGENTS,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._on_select = on_select_session
        self._on_delete = on_delete_session
        self._on_new_session = on_new_session
        self._on_new_agent = on_new_agent
        self._runtime = runtime
        self._agents = tuple(agents)
        self._agent_items: dict[str, Gtk.MenuItem] = {}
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

        self._build_new_tab_footer()
        self.show_all()

    def _build_new_tab_footer(self) -> None:
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        footer.get_style_context().add_class("sidebar-footer")

        self.new_tab_button = Gtk.MenuButton()
        self.new_tab_button.set_relief(Gtk.ReliefStyle.NONE)
        self.new_tab_button.set_valign(Gtk.Align.CENTER)
        self.new_tab_button.set_hexpand(True)
        self.new_tab_button.get_style_context().add_class("new-tab-btn")
        self.new_tab_button.set_tooltip_text("Nova aba: terminal ou agente de IA")
        self.new_tab_button.get_accessible().set_name("Nova aba")

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        content.set_halign(Gtk.Align.CENTER)
        content.pack_start(
            Gtk.Image.new_from_pixbuf(icon_pixbuf("plus", 14)), False, False, 0
        )
        content.pack_start(Gtk.Label(label="Nova aba"), False, False, 0)
        self.new_tab_button.add(content)

        self.new_tab_menu = Gtk.Menu()
        self.new_tab_menu.get_style_context().add_class("new-tab-menu")
        for agent in self._agents:
            item = Gtk.MenuItem(label=self._agent_label(agent, installed=True))
            item.connect("activate", self._on_agent_item_activated, agent.id)
            self.new_tab_menu.append(item)
            self._agent_items[agent.id] = item
        self.new_tab_menu.append(Gtk.SeparatorMenuItem())
        terminal_item = Gtk.MenuItem(label="Terminal normal")
        terminal_item.connect("activate", lambda *_: self._on_new_session())
        self.new_tab_menu.append(terminal_item)
        self.new_tab_menu.show_all()

        self.new_tab_button.set_popup(self.new_tab_menu)
        self.new_tab_button.connect("toggled", self._on_new_tab_toggled)
        self._refresh_agent_menu()
        footer.pack_start(self.new_tab_button, True, True, 0)
        self.pack_end(footer, False, False, 0)

    def _agent_installed(self, agent) -> bool:
        if self._runtime is not None:
            finder = getattr(self._runtime, "find_executable", None)
            if finder is not None:
                return finder(agent) is not None
        return agent.is_installed()

    @staticmethod
    def _agent_label(agent, *, installed: bool) -> str:
        if agent.provider_label:
            label = f"{agent.menu_label} ({agent.provider_label})"
        else:
            label = agent.menu_label
        if not installed:
            label += " — não instalado"
        return label

    def _refresh_agent_menu(self) -> None:
        for agent in self._agents:
            item = self._agent_items.get(agent.id)
            if item is None:
                continue
            installed = self._agent_installed(agent)
            item.set_label(self._agent_label(agent, installed=installed))
            item.set_sensitive(installed)
            if installed:
                item.set_tooltip_text(
                    f"Abrir {agent.menu_label} ({agent.provider_label}) em uma sessão"
                )
            else:
                item.set_tooltip_text(
                    f"Comando '{agent.command}' não encontrado no PATH nem em "
                    "diretórios de instalação comuns ou de gerenciadores de versão"
                )

    def _on_new_tab_toggled(self, button) -> None:
        if button.get_active():
            self._refresh_agent_menu()

    def _on_agent_item_activated(self, item, agent_id: str) -> None:
        if not item.get_sensitive():
            return
        agent = next((a for a in self._agents if a.id == agent_id), None)
        if agent is None or self._on_new_agent is None:
            return
        if not self._agent_installed(agent):
            self._refresh_agent_menu()
            return
        self._on_new_agent(agent)

    # ------------------------------------------------------------- API
    def add_session(self, session) -> None:
        item = SessionItem(
            session,
            on_delete=self._on_item_delete,
            quota_runtime=self._runtime,
        )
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
