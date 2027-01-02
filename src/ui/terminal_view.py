"""Página de terminal exibida na área principal (VTE + barra de rolagem + menu)."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402


class TerminalPage(Gtk.Overlay):
    """Envolve o widget VTE de uma sessão sem recriá-lo ao alternar sessões."""

    def __init__(self, session, actions) -> None:
        super().__init__()
        self.session = session
        self.actions = actions
        self.terminal = session.terminal
        self.get_style_context().add_class("terminal-page")

        self.add(self.terminal)

        self.scrollbar = Gtk.Scrollbar(orientation=Gtk.Orientation.VERTICAL)
        self.scrollbar.set_adjustment(self.terminal.get_vadjustment())
        self.scrollbar.set_halign(Gtk.Align.END)
        self.scrollbar.set_valign(Gtk.Align.FILL)
        self.scrollbar.set_can_focus(False)
        self.scrollbar.get_style_context().add_class("terminal-scrollbar")
        self.add_overlay(self.scrollbar)
        self.scrollbar.set_no_show_all(True)
        self.scrollbar.hide()

        adjustment = self.terminal.get_vadjustment()
        adjustment.connect("changed", self._update_scrollbar)
        self._update_scrollbar(adjustment)

        self.terminal.connect("button-press-event", self._on_button_press)
        self.terminal.connect("destroy", self._on_terminal_destroy)

        self._build_menu()

    # ------------------------------------------------------------ rolagem
    def _update_scrollbar(self, adjustment) -> None:
        needed = (adjustment.get_upper() - adjustment.get_lower()) > (
            adjustment.get_page_size() + 0.5
        )
        if self.scrollbar.get_visible() != needed:
            self.scrollbar.set_visible(needed)

    # --------------------------------------------------------------- menu
    def _build_menu(self) -> None:
        self._menu = Gtk.Menu()
        self._menu.get_style_context().add_class("terminal-menu")

        self._copy_item = self._add_menu_item("Copiar", self.actions.copy_active)
        self._add_menu_item("Colar", self.actions.paste_active)
        self._menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item("Selecionar tudo", self._select_all)
        self._add_menu_item("Limpar terminal", self._clear_terminal)
        self._menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item("Novo terminal", self.actions.new_session)
        self._menu.append(Gtk.SeparatorMenuItem())
        # Ações de Split Terminal (Etapa 1).  Os callbacks recebem a própria
        # sessão da página clicada, então o split nasce no painel correto.
        self._add_menu_item(
            "Dividir vertical (lado a lado)",
            lambda: self.actions.split_session_vertical(self.session),
        )
        self._add_menu_item(
            "Dividir horizontal (em cima/embaixo)",
            lambda: self.actions.split_session_horizontal(self.session),
        )
        # Zoom temporário de painel (Etapa 4A).  Os dois itens são mutuamente
        # exclusivos e aparecem apenas no estado aplicável (controlados no
        # popup em _on_button_press).  no_show_all impede o show_all() do menu
        # de exibi-los antes da avaliação contextual.
        self._zoom_item = self._add_menu_item(
            "Maximizar painel",
            lambda: self.actions.zoom_pane_for_session(self.session),
        )
        self._zoom_item.set_no_show_all(True)
        self._zoom_item.hide()
        self._zoom_restore_item = self._add_menu_item(
            "Restaurar painéis",
            self.actions.restore_pane_zoom,
        )
        self._zoom_restore_item.set_no_show_all(True)
        self._zoom_restore_item.hide()
        self._deactivate_item = self._add_menu_item(
            "Fechar todos os painéis divididos",
            self.actions.deactivate_split,
        )
        self._menu.append(Gtk.SeparatorMenuItem())
        self._add_menu_item(
            f"Encerrar {self.session.name}",
            lambda: self.actions.request_close_session(self.session),
        )
        self._menu.show_all()

    def _add_menu_item(self, label: str, callback) -> Gtk.MenuItem:
        item = Gtk.MenuItem(label=label)
        item.connect("activate", lambda *_: callback())
        self._menu.append(item)
        return item

    def _on_button_press(self, widget, event) -> bool:
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 3:
            self.terminal.grab_focus()
            self._copy_item.set_sensitive(self.terminal.get_has_selection())
            has_split = False
            zoom_state = None
            try:
                has_split = bool(self.actions.session_has_split(self.session))
            except Exception:
                has_split = False
            try:
                zoom_state = self.actions.pane_zoom_state_for(self.session)
            except Exception:
                zoom_state = None
            self._deactivate_item.set_sensitive(has_split)
            self._menu.show_all()
            # O show_all recursivo não reexibe itens com no_show_all; ainda
            # assim definimos a visibilidade depois, para robustez entre GTKs.
            self._zoom_item.set_visible(zoom_state == "zoomable")
            self._zoom_restore_item.set_visible(zoom_state == "zoomed")
            self._menu.popup_at_pointer(event)
            return True
        return False

    # ------------------------------------------------------------- ações
    def _select_all(self) -> None:
        self.terminal.select_all()

    def _clear_terminal(self) -> None:
        # Apenas limpa o conteúdo (tabstops), preservando o prompt/histórico
        # da sessão ativa. O segundo argumento False evita apagar o histórico.
        self.terminal.reset(True, False)

    def focus_terminal(self) -> None:
        self.terminal.grab_focus()

    # ------------------------------------------------------------ limpeza
    def _on_terminal_destroy(self, widget) -> None:
        self.session.notify_view_destroyed()
