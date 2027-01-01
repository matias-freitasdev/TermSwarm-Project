"""Command Palette do TermSwarm (Etapa 2).

Widget GTK integrado como overlay à janela principal.  A palette é apenas a
camada de apresentação/navegação:

* lê os comandos/metadados de :mod:`ui.shortcut_registry`;
* filtra em tempo real por nome, descrição, categoria, palavras-chave e
  atalhos (sem recriar a lista a cada tecla);
* navega com as setas/PageUp/PageDown/Tab, executa com Enter e fecha com Esc;
* delega a execução ao callback ``on_execute`` (o ``MainWindow`` reutiliza os
  callbacks já existentes) e o fechamento ao callback ``on_close``.
"""

from __future__ import annotations

import logging
from typing import Callable

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from ui.shortcut_registry import (  # noqa: E402
    PALETTE_CATEGORY_LABELS,
    ShortcutEntry,
    entry_matches,
)

log = logging.getLogger(__name__)


class CommandPalette(Gtk.Box):
    """Painel compacto de pesquisa e execução de comandos."""

    def __init__(
        self,
        *,
        on_execute: Callable[[ShortcutEntry], object],
        on_close: Callable[[bool], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.get_style_context().add_class("command-palette")
        self.set_size_request(600, -1)
        self.set_halign(Gtk.Align.CENTER)

        self._on_execute = on_execute
        self._on_close = on_close
        self._presented = False
        self._executing = False
        self._suspend_filter = False
        self._updating_selection = False

        self._entries: list[ShortcutEntry] = []
        self._row_entries: list[tuple[Gtk.ListBoxRow, ShortcutEntry]] = []
        self._visible_rows: list[tuple[Gtk.ListBoxRow, ShortcutEntry]] = []
        self._visible_entries: list[ShortcutEntry] = []
        self._selected_index = -1
        self.last_error: BaseException | None = None
        self.max_list_height = 300
        self._scroll_idle_source = 0

        self._build_ui()

    # ------------------------------------------------------------- construção
    def _build_ui(self) -> None:
        search_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        search_wrap.get_style_context().add_class("command-palette-search-wrap")

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Pesquisar comandos…")
        self.search_entry.set_hexpand(True)
        self.search_entry.get_style_context().add_class("command-palette-search")
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.search_entry.connect("key-press-event", self._on_search_key_press)
        self.search_entry.connect("activate", lambda *_: self.execute_selected())
        search_wrap.pack_start(self.search_entry, True, True, 0)
        self.pack_start(search_wrap, False, False, 0)

        self.results_scroll = Gtk.ScrolledWindow()
        self.results_scroll.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC
        )
        self.results_scroll.set_hexpand(True)
        self.results_scroll.set_vexpand(False)
        self.results_scroll.set_propagate_natural_height(True)
        self.results_scroll.set_max_content_height(300)
        self.results_scroll.get_style_context().add_class("command-palette-scroll")

        results_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        results_container.get_style_context().add_class("command-palette-results")

        self.listbox = Gtk.ListBox()
        self.listbox.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.listbox.set_activate_on_single_click(True)
        self.listbox.set_can_focus(False)
        self.listbox.get_style_context().add_class("command-palette-list")
        self.listbox.connect("row-activated", self._on_row_activated)
        self.listbox.connect("row-selected", self._on_row_selected)
        results_container.pack_start(self.listbox, False, False, 0)

        self.empty_label = Gtk.Label()
        self.empty_label.get_style_context().add_class("command-palette-empty")
        self.empty_label.set_line_wrap(True)
        self.empty_label.set_justify(Gtk.Justification.CENTER)
        self.empty_label.set_markup(
            "<b>Nenhum comando encontrado</b>\n"
            "<span>Tente buscar por outro termo, categoria ou atalho.</span>"
        )
        results_container.pack_start(self.empty_label, False, False, 0)

        self.results_scroll.add(results_container)
        self.pack_start(self.results_scroll, False, False, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.get_style_context().add_class("command-palette-footer")
        hint = Gtk.Label(
            label="↑ ↓ Navegar   Enter Executar   Esc Fechar", xalign=0.0
        )
        hint.set_hexpand(True)
        hint.get_style_context().add_class("command-palette-hint")
        self.count_label = Gtk.Label(label="0 comandos", xalign=1.0)
        self.count_label.get_style_context().add_class("command-palette-count")
        footer.pack_start(hint, True, True, 0)
        footer.pack_end(self.count_label, False, False, 0)
        self.pack_start(footer, False, False, 0)

        self.empty_label.hide()

    # --------------------------------------------------------------- estado
    @property
    def is_presented(self) -> bool:
        return self._presented

    @property
    def selected_index(self) -> int:
        return self._selected_index

    @property
    def selected_entry(self) -> ShortcutEntry | None:
        if 0 <= self._selected_index < len(self._visible_entries):
            return self._visible_entries[self._selected_index]
        return None

    def visible_entries(self) -> list[ShortcutEntry]:
        return list(self._visible_entries)

    def visible_entry_ids(self) -> list[str]:
        return [entry.id for entry in self._visible_entries]

    def commands(self) -> list[ShortcutEntry]:
        return list(self._entries)

    def set_max_list_height(self, height: int) -> None:
        """Ajusta a altura máxima da lista ao espaço disponível na janela."""
        self.max_list_height = max(96, int(height))
        self.results_scroll.set_max_content_height(self.max_list_height)

    # ------------------------------------------------------------- abertura
    def present(self, entries: list[ShortcutEntry] | tuple[ShortcutEntry, ...]) -> None:
        """Carrega os comandos disponíveis e abre a palette."""
        self._entries = list(entries)
        self.last_error = None
        self._executing = False
        self._presented = False
        self._suspend_filter = True
        try:
            self._rebuild_rows()
            self.search_entry.set_text("")
        finally:
            self._suspend_filter = False
        # A MainWindow marca a palette como ``no_show_all`` para que o
        # ``show_all()`` inicial da janela não a exiba.  Aqui mostramos os
        # filhos explicitamente e voltamos a protegê-la contra show_all futuros.
        self.set_no_show_all(False)
        self.show_all()
        self.set_no_show_all(True)
        self.apply_filter("")
        self._presented = True
        self.search_entry.grab_focus()
        GLib.idle_add(self._focus_search)

    def _focus_search(self) -> bool:
        if self._presented:
            self.search_entry.grab_focus()
        return False

    def mark_closed(self) -> None:
        """Marca a palette como fechada (chamado pelo MainWindow)."""
        self._presented = False
        if self._scroll_idle_source:
            GLib.source_remove(self._scroll_idle_source)
            self._scroll_idle_source = 0

    def request_close(self, restore_focus: bool = True) -> bool:
        """Solicita fechamento (Esc/clique fora); retorna se estava aberta."""
        if not self._presented:
            return False
        self._presented = False
        try:
            self._on_close(bool(restore_focus))
        except Exception:  # pragma: no cover - callback defensivo
            log.exception("Falha ao fechar a Command Palette")
        return True

    # ---------------------------------------------------------- construção
    def _rebuild_rows(self) -> None:
        for row in list(self.listbox.get_children()):
            self.listbox.remove(row)
            row.destroy()
        self._row_entries = []
        self._visible_rows = []
        self._visible_entries = []
        self._selected_index = -1

        for entry in self._entries:
            row = Gtk.ListBoxRow()
            row.get_style_context().add_class("command-palette-row")
            row.set_activatable(True)
            row.set_selectable(True)
            row.set_can_focus(False)
            row.add(self._build_row_content(entry))
            self.listbox.add(row)
            self._row_entries.append((row, entry))

    def _build_row_content(self, entry: ShortcutEntry) -> Gtk.Widget:
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        content.get_style_context().add_class("command-palette-row-content")

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        text_box.set_hexpand(True)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_text = str(entry.title or "").strip() or entry.id
        title = Gtk.Label(label=title_text, xalign=0.0)
        title.get_style_context().add_class("command-palette-title")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        title.set_max_width_chars(52)
        top.pack_start(title, False, False, 0)

        category_label = PALETTE_CATEGORY_LABELS.get(
            entry.palette_category, ""
        ).strip()
        if category_label:
            category = Gtk.Label(label=category_label)
            category.get_style_context().add_class("command-palette-category")
            category.set_valign(Gtk.Align.CENTER)
            top.pack_start(category, False, False, 0)
        text_box.pack_start(top, False, False, 0)

        description_text = str(entry.description or "").strip()
        if description_text:
            description = Gtk.Label(label=description_text, xalign=0.0)
            description.get_style_context().add_class(
                "command-palette-description"
            )
            description.set_ellipsize(Pango.EllipsizeMode.END)
            description.set_max_width_chars(64)
            text_box.pack_start(description, False, False, 0)

        content.pack_start(text_box, True, True, 0)

        if entry.combos:
            shortcut_box = self._build_shortcut(entry)
            shortcut_box.set_valign(Gtk.Align.CENTER)
            content.pack_end(shortcut_box, False, False, 0)
        return content

    @staticmethod
    def _build_shortcut(entry: ShortcutEntry) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.set_halign(Gtk.Align.END)
        box.get_style_context().add_class("command-palette-shortcut")
        combo = entry.combos[0]
        for position, token in enumerate(combo.tokens):
            if position > 0:
                separator = Gtk.Label(label="+")
                separator.get_style_context().add_class("keycap-separator")
                box.pack_start(separator, False, False, 0)
            keycap = Gtk.Label(label=token)
            keycap.get_style_context().add_class("keycap")
            keycap.set_valign(Gtk.Align.CENTER)
            box.pack_start(keycap, False, False, 0)
        if len(entry.combos) > 1:
            more = Gtk.Label(label=f"+{len(entry.combos) - 1}")
            more.get_style_context().add_class("command-palette-more")
            box.pack_start(more, False, False, 0)
        if len(entry.combos) > 1:
            box.set_tooltip_text(" ou ".join(entry.shortcut_labels))
        return box

    # ------------------------------------------------------------- pesquisa
    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        if self._suspend_filter:
            return
        self.apply_filter(entry.get_text())

    def apply_filter(self, query: str) -> int:
        """Filtra apenas por visibilidade (sem recriar linhas)."""
        visible_rows: list[tuple[Gtk.ListBoxRow, ShortcutEntry]] = []
        for row, entry in self._row_entries:
            match = entry_matches(entry, query)
            row.set_visible(match)
            if match:
                visible_rows.append((row, entry))
        self._visible_rows = visible_rows
        self._visible_entries = [entry for _row, entry in visible_rows]

        has_results = bool(visible_rows)
        self.listbox.set_visible(has_results)
        self.empty_label.set_visible(not has_results)

        self._updating_selection = True
        try:
            if has_results:
                self._selected_index = 0
                self.listbox.select_row(visible_rows[0][0])
            else:
                self._selected_index = -1
                self.listbox.unselect_all()
        finally:
            self._updating_selection = False
        self._update_highlight()
        if has_results:
            self._schedule_scroll_selected()
        self._update_count()
        return len(visible_rows)

    def _update_count(self) -> None:
        count = len(self._visible_entries)
        self.count_label.set_text(
            "1 comando" if count == 1 else f"{count} comandos"
        )

    # ------------------------------------------------------------- seleção
    def _update_highlight(self) -> None:
        selected_row = None
        if 0 <= self._selected_index < len(self._visible_rows):
            selected_row = self._visible_rows[self._selected_index][0]
        for row, _entry in self._row_entries:
            context = row.get_style_context()
            if row is selected_row:
                context.add_class("selected")
            else:
                context.remove_class("selected")

    def _select_index(self, index: int) -> None:
        if not self._visible_rows:
            return
        index = max(0, min(len(self._visible_rows) - 1, index))
        row = self._visible_rows[index][0]
        self._selected_index = index
        self._updating_selection = True
        try:
            self.listbox.select_row(row)
        finally:
            self._updating_selection = False
        self._update_highlight()
        self._schedule_scroll_selected()

    def _on_row_selected(self, _listbox, row) -> None:
        if self._updating_selection:
            return
        if row is None:
            self._selected_index = -1
        else:
            for index, (candidate, _entry) in enumerate(self._visible_rows):
                if candidate is row:
                    self._selected_index = index
                    break
        self._update_highlight()

    def move_selection(self, delta: int) -> ShortcutEntry | None:
        count = len(self._visible_entries)
        if count == 0:
            return None
        if self._selected_index < 0:
            base = 0 if delta >= 0 else count - 1
        else:
            base = (self._selected_index + delta) % count
        self._select_index(base)
        return self.selected_entry

    def select_next(self) -> ShortcutEntry | None:
        return self.move_selection(1)

    def select_previous(self) -> ShortcutEntry | None:
        return self.move_selection(-1)

    def _schedule_scroll_selected(self) -> None:
        if self._scroll_idle_source:
            GLib.source_remove(self._scroll_idle_source)
        self._scroll_idle_source = GLib.idle_add(self._scroll_selected_into_view)

    def _scroll_selected_into_view(self) -> bool:
        self._scroll_idle_source = 0
        if not self._presented and not self.get_visible():
            return False
        if self._selected_index < 0:
            return False
        if self._selected_index >= len(self._visible_rows):
            return False
        row = self._visible_rows[self._selected_index][0]
        allocation = row.get_allocation()
        if allocation.height <= 0:
            return False
        adjustment = self.results_scroll.get_vadjustment()
        top = float(allocation.y)
        bottom = top + float(allocation.height)
        value = adjustment.get_value()
        page = adjustment.get_page_size()
        if top < value:
            adjustment.set_value(top)
        elif bottom > value + page:
            adjustment.set_value(bottom - page)
        return False

    # ------------------------------------------------------------- teclado
    def _on_search_key_press(self, _widget, event) -> bool:
        keyval = getattr(event, "keyval", None)
        state = getattr(event, "state", 0) or 0
        if keyval == Gdk.KEY_Escape:
            self.request_close(True)
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Page_Down):
            self.move_selection(1)
            return True
        if keyval in (Gdk.KEY_Up, Gdk.KEY_Page_Up):
            self.move_selection(-1)
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            backwards = bool(state & Gdk.ModifierType.SHIFT_MASK) or (
                keyval == Gdk.KEY_ISO_Left_Tab
            )
            self.move_selection(-1 if backwards else 1)
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.execute_selected()
            return True
        # Digitação/Backspace seguem para o SearchEntry.
        return False

    def _on_row_activated(self, _listbox, row) -> None:
        if not self._presented or row is None:
            return
        for index, (candidate, entry) in enumerate(self._visible_rows):
            if candidate is row:
                self._selected_index = index
                self._update_highlight()
                if self.selected_entry is entry:
                    self.execute_selected()
                return

    # ------------------------------------------------------------ execução
    def execute_selected(self) -> bool:
        """Executa o comando selecionado uma única vez e fecha a palette."""
        if not self._presented or self._executing:
            return False
        entry = self.selected_entry
        if entry is None:
            return False

        self._executing = True
        self._presented = False
        self.last_error = None
        try:
            self._on_close(False)
            try:
                result = self._on_execute(entry)
            except Exception as exc:
                self.last_error = exc
                log.exception(
                    "Falha ao executar comando da Command Palette: %s", entry.id
                )
                return False
            return result is not False
        finally:
            self._executing = False
