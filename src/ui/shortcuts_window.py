"""Central de Atalhos de teclado do TermSwarm (Etapa 2).

Janela GTK não modal com:

* campo de pesquisa em tempo real (nome, descrição e combinação);
* atalhos agrupados pelas categorias de :mod:`ui.shortcut_registry`;
* combinações renderizadas como pequenas teclas individuais (keycaps);
* estado vazio quando a pesquisa não encontra nada;
* rolagem vertical e layout compatível com resoluções menores.

A janela apenas **lê** o registro central; não trata nem redefine atalhos.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from ui.shortcut_registry import (  # noqa: E402
    CATEGORIES,
    ShortcutEntry,
    entry_matches,
)


class ShortcutsWindow(Gtk.Window):
    """Janela de consulta aos atalhos do aplicativo."""

    def __init__(self, parent: Gtk.Window | None = None) -> None:
        super().__init__(
            title="Atalhos de teclado",
            transient_for=parent,
            window_position=Gtk.WindowPosition.CENTER_ON_PARENT,
        )
        self.get_style_context().add_class("shortcuts-window")
        self.set_default_size(720, 580)
        # Permite encolher bem em telas menores; o conteúdo rola.
        self.set_size_request(380, 320)
        self.set_destroy_with_parent(True)

        self._sections: dict[str, dict] = {}
        self._rows: list[tuple[ShortcutEntry, Gtk.Widget]] = []

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root.get_style_context().add_class("shortcuts-root")
        self.add(root)

        # ------------------------------------------------------- pesquisa
        search_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        search_wrap.get_style_context().add_class("shortcuts-search-wrap")
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Pesquisar atalhos…")
        self.search_entry.get_style_context().add_class("shortcuts-search")
        self.search_entry.set_margin_start(16)
        self.search_entry.set_margin_end(16)
        self.search_entry.set_margin_top(14)
        self.search_entry.set_margin_bottom(10)
        self.search_entry.connect("search-changed", self._on_search_changed)
        search_wrap.pack_start(self.search_entry, False, False, 0)
        root.pack_start(search_wrap, False, False, 0)

        # --------------------------------------------------------- rolagem
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_hexpand(True)
        scrolled.set_vexpand(True)
        scrolled.get_style_context().add_class("shortcuts-scroll")

        self._content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._content.get_style_context().add_class("shortcuts-content")
        self._content.set_margin_start(18)
        self._content.set_margin_end(18)
        self._content.set_margin_top(4)
        self._content.set_margin_bottom(18)
        scrolled.add(self._content)
        root.pack_start(scrolled, True, True, 0)

        # ------------------------------------------- categorias e entradas
        for category_id, category_label in CATEGORIES:
            self._build_section(category_id, category_label)

        # Estado vazio da pesquisa.
        self.empty_label = Gtk.Label()
        self.empty_label.get_style_context().add_class("shortcuts-empty")
        self.empty_label.set_line_wrap(True)
        self.empty_label.set_justify(Gtk.Justification.CENTER)
        self.empty_label.set_markup(
            "<b>Nenhum atalho encontrado</b>\n"
            "<span>Tente buscar pelo nome do comando ou pela combinação, "
            "por exemplo “aba”, “split”, “Ctrl+Shift+N”.</span>"
        )
        self.empty_label.set_margin_top(48)
        self.empty_label.set_margin_bottom(48)
        self._content.pack_start(self.empty_label, False, False, 0)
        self.empty_label.set_no_show_all(True)

        # Foco inicial no campo de pesquisa.
        self.search_entry.grab_focus_without_selecting()

    # ---------------------------------------------------------- construção
    def _build_section(self, category_id: str, category_label: str) -> None:
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        section.get_style_context().add_class("shortcuts-section")

        header = Gtk.Label(label=category_label.upper(), xalign=0.0)
        header.get_style_context().add_class("shortcuts-category")
        section.pack_start(header, False, False, 0)

        rows_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        rows_box.get_style_context().add_class("shortcuts-rows")
        section.pack_start(rows_box, False, False, 0)

        from ui.shortcut_registry import entries_by_category

        for entry in entries_by_category(category_id):
            row = self._build_row(entry)
            rows_box.pack_start(row, False, False, 0)
            self._rows.append((entry, row))

        self._content.pack_start(section, False, False, 0)
        self._sections[category_id] = {
            "box": section,
            "rows_box": rows_box,
        }

    def _build_row(self, entry: ShortcutEntry) -> Gtk.Widget:
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        row.get_style_context().add_class("shortcut-row")

        # Coluna de texto (título + descrição + nota de contexto).
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_hexpand(True)

        title = Gtk.Label(label=entry.title, xalign=0.0)
        title.get_style_context().add_class("shortcut-title")
        text_box.pack_start(title, False, False, 0)

        description = Gtk.Label(label=entry.description, xalign=0.0)
        description.get_style_context().add_class("shortcut-description")
        description.set_line_wrap(True)
        description.set_max_width_chars(52)
        description.set_width_chars(38)
        text_box.pack_start(description, False, False, 0)

        if entry.context:
            context = Gtk.Label(label=entry.context, xalign=0.0)
            context.get_style_context().add_class("shortcut-context")
            context.set_line_wrap(True)
            context.set_max_width_chars(52)
            text_box.pack_start(context, False, False, 0)

        row.pack_start(text_box, True, True, 0)

        # Coluna de combinações (uma linha por combinação; keycaps individuais).
        keys_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        keys_box.set_halign(Gtk.Align.END)
        keys_box.set_valign(Gtk.Align.CENTER)
        keys_box.get_style_context().add_class("shortcut-keys")
        for index, combo in enumerate(entry.combos):
            if index > 0:
                or_label = Gtk.Label(label="ou")
                or_label.get_style_context().add_class("shortcut-or")
                or_label.set_halign(Gtk.Align.END)
                keys_box.pack_start(or_label, False, False, 0)
            keys_box.pack_start(self._build_combo(combo), False, False, 0)

        row.pack_start(keys_box, False, False, 0)
        return row

    @staticmethod
    def _build_combo(combo) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        box.get_style_context().add_class("keycap-group")
        tokens = list(combo.tokens)
        for position, token in enumerate(tokens):
            if position > 0:
                sep = Gtk.Label(label="+")
                sep.get_style_context().add_class("keycap-separator")
                box.pack_start(sep, False, False, 0)
            keycap = Gtk.Label(label=token)
            keycap.get_style_context().add_class("keycap")
            keycap.set_valign(Gtk.Align.CENTER)
            box.pack_start(keycap, False, False, 0)
        box.set_halign(Gtk.Align.END)
        return box

    # ------------------------------------------------------------- pesquisa
    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self.apply_filter(entry.get_text())

    def apply_filter(self, query: str) -> int:
        """Filtra as linhas em tempo real; retorna o número de visíveis."""
        visible_count = 0
        for category_id, section in self._sections.items():
            section_visible = 0
            for shortcut_entry, row in self._rows:
                if shortcut_entry.category != category_id:
                    continue
                match = entry_matches(shortcut_entry, query)
                row.set_visible(match)
                if match:
                    section_visible += 1
                    visible_count += 1
            section["box"].set_visible(section_visible > 0)

        self.empty_label.set_visible(visible_count == 0)
        return visible_count

    # --------------------------------------------------------------- teste
    def visible_entry_ids(self) -> list[str]:
        return [
            entry.id
            for entry, row in self._rows
            if row.get_visible()
        ]
