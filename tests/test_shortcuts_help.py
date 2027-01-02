"""Testes da Central de Ajuda / Atalhos de teclado (TermSwarm 1.0.0).

Cobre os 12 pontos do SDD: botão, ícone, menu, abertura da janela,
categorias, keycaps, buscas (descrição/combinação/sem resultado),
correspondência entre o registro central e o handler real de teclas,
preservação dos atalhos e integridade da headerbar.
"""

from __future__ import annotations

import os
import time
import types
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Central de atalhos requer GTK e servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from ui.icons import icon_pixbuf  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.shortcut_registry import (  # noqa: E402
    CATEGORIES,
    SHORTCUTS,
    get_entry,
)
from ui.shortcuts_window import ShortcutsWindow  # noqa: E402


def pump(seconds: float = 0.12) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def wait_until(predicate, timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(0.05)
        try:
            if predicate():
                return True
        except Exception:
            pass
    return False


class FakeApp:
    def __init__(self) -> None:
        self.quitted = False

    def add_window(self, _w) -> None:
        return None

    def quit(self) -> None:
        self.quitted = True


class FakeStorage:
    def save(self, _s) -> bool:
        return True


@pytest.fixture
def win(tmp_path):
    window = MainWindow(
        FakeApp(), Settings(), FakeStorage(), tmp_path / "help-runtime"
    )
    pump(0.1)
    yield window
    if not window._closing:
        window.close_app()
    wait_until(lambda: window.app.quitted, timeout=8.0)
    pump(0.1)


def _all_labels(widget):
    labels = []
    if isinstance(widget, Gtk.Label):
        labels.append(widget.get_text())
    for child in getattr(widget, "get_children", lambda: [])():
        labels.extend(_all_labels(child))
    return labels


def _key_event(combo):
    state = 0
    if combo.ctrl:
        state |= Gdk.ModifierType.CONTROL_MASK
    if combo.shift:
        state |= Gdk.ModifierType.SHIFT_MASK
    if combo.alt:
        state |= Gdk.ModifierType.MOD1_MASK
    return types.SimpleNamespace(state=state, keyval=combo.keyvals[0])


# ----------------------------------------------------------- 1-3: header/menu
def test_botao_ajuda_existe_com_tooltip_e_nome_acessivel(win):
    assert hasattr(win, "help_button")
    assert isinstance(win.help_button, Gtk.MenuButton)
    assert win.help_button.get_tooltip_text() == "Ajuda"
    assert win.help_button.get_accessible().get_name() == "Ajuda"
    # Empacotado na header (a visibilidade real exige show_all, feito no app).
    assert win.help_button.get_parent() is not None
    assert not win.help_button.get_no_show_all()


def test_icone_interrogacao_carrega(win):
    pixbuf = icon_pixbuf("help", 16)
    assert (pixbuf.get_width(), pixbuf.get_height()) == (16, 16)
    image = win.help_button.get_image()
    assert image is not None
    # O SVG real tem pixels visíveis (não é o fallback transparente 1x1).
    data = pixbuf.read_pixel_bytes().get_data()
    assert any(data[i + 3] > 20 for i in range(0, len(data), 4))


def test_menu_ajuda_contem_atalhos_e_aciona_abertura(win):
    menu = win.help_button.get_popup()
    labels = [i.get_label() for i in menu.get_children() if isinstance(i, Gtk.MenuItem)]
    assert "Atalhos de teclado" in labels

    win.show_keyboard_shortcuts = MagicMock()
    win.help_shortcuts_item.emit("activate")
    win.show_keyboard_shortcuts.assert_called_once()


# ----------------------------------------------------------- 4-6: janela/conteudo
def test_abre_central_com_titulo_e_instancia_unica(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        assert isinstance(shortcuts, ShortcutsWindow)
        assert shortcuts.get_title() == "Atalhos de teclado"
        assert shortcuts.get_visible()
        assert win._shortcuts_window is shortcuts
        assert win.show_keyboard_shortcuts() is shortcuts
    finally:
        shortcuts.destroy()
        pump(0.1)
    assert win._shortcuts_window is None


def test_central_exibe_as_seis_categorias(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        assert set(shortcuts._sections) == {cid for cid, _ in CATEGORIES}
        labels = _all_labels(shortcuts)
        for _cid, label in CATEGORIES:
            assert label.upper() in labels
    finally:
        shortcuts.destroy()


def test_central_exibe_keycaps_das_combinacoes(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        labels = set(_all_labels(shortcuts))
        for token in ("Ctrl", "Shift", "E", "N", "F4", "Page Up"):
            assert token in labels, f"keycap ausente: {token}"
    finally:
        shortcuts.destroy()


# ----------------------------------------------------------- 7-9: pesquisa
def test_pesquisa_por_descricao_filtra(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        count = shortcuts.apply_filter("dividir")
        ids = shortcuts.visible_entry_ids()
        assert count >= 2
        assert "pane.split_vertical" in ids
        assert "pane.split_horizontal" in ids
    finally:
        shortcuts.destroy()


def test_pesquisa_por_combinacao_exata(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        count = shortcuts.apply_filter("ctrl+shift+e")
        assert count == 1
        assert shortcuts.visible_entry_ids() == ["pane.split_vertical"]
    finally:
        shortcuts.destroy()


def test_pesquisa_sem_resultados_mostra_estado_vazio(win):
    shortcuts = win.show_keyboard_shortcuts()
    try:
        count = shortcuts.apply_filter("zzz-atalho-inexistente")
        assert count == 0
        assert shortcuts.empty_label.get_visible()
        assert shortcuts.visible_entry_ids() == []
    finally:
        shortcuts.destroy()


# ------------------------------------------- 10: registro <-> handler real
# Mapeia cada entrada do registro para o método/objeto que o handler invoca.
def _install_spies(win):
    spies = {
        "session.new": MagicMock(),
        "session.close_shift": MagicMock(),
        "session.close_context": MagicMock(),
        "tab.new": MagicMock(),
        "tab.prev": MagicMock(),
        "tab.next": MagicMock(),
        "tab.close": MagicMock(),
        "tab.rename": MagicMock(),
        "pane.split_vertical": MagicMock(),
        "pane.split_horizontal": MagicMock(),
        "pane.close": MagicMock(),
        "pane.maximize": MagicMock(),
        "nav.pane_next": MagicMock(),
        "nav.pane_prev": MagicMock(),
        "nav.session_next": MagicMock(),
        "nav.session_prev": MagicMock(),
        "nav.session_index": MagicMock(),
        "terminal.copy": MagicMock(),
        "terminal.paste": MagicMock(),
        "app.font_increase": MagicMock(),
        "app.font_decrease": MagicMock(),
        "app.font_reset": MagicMock(),
        "palette.open": MagicMock(),
    }
    win.new_session = spies["session.new"]
    win.request_close_active = MagicMock()
    spies["session.close_shift"] = win.request_close_active
    spies["session.close_context"] = win.request_close_active
    win.new_tab = spies["tab.new"]
    win._cycle_active_tab = spies["tab.next"]  # mesmo método para prev/next
    spies["tab.prev"] = win._cycle_active_tab
    win._close_active_tab = spies["tab.close"]
    win._rename_active_tab = spies["tab.rename"]
    win.split_focused_vertical = spies["pane.split_vertical"]
    win.split_focused_horizontal = spies["pane.split_horizontal"]
    win.close_focused_panel = spies["pane.close"]
    win.toggle_pane_zoom = spies["pane.maximize"]
    win.focus_next_panel = spies["nav.pane_next"]
    win.focus_previous_panel = spies["nav.pane_prev"]
    win.copy_active = spies["terminal.copy"]
    win.paste_active = spies["terminal.paste"]
    win.change_font_size = spies["app.font_increase"]
    win.reset_font_size = spies["app.font_reset"]
    win.open_command_palette = spies["palette.open"]
    win.manager.select_next = spies["nav.session_next"]
    win.manager.select_previous = spies["nav.session_prev"]
    win.manager.select_index = spies["nav.session_index"]
    return spies


@pytest.mark.parametrize(
    "entry_id",
    [e.id for e in SHORTCUTS if e.id != "app.dialog_cancel"],
)
def test_cada_atalho_registrado_e_despachado_pelo_handler(win, entry_id):
    entry = get_entry(entry_id)
    assert entry is not None
    spies = _install_spies(win)

    event = _key_event(entry.combos[0])
    handled = win._on_key_press(win, event)

    assert handled is True, f"handler não tratou {entry_id}"
    target = spies[entry_id]
    if entry_id in ("session.close_shift", "session.close_context"):
        # Ambos chamam request_close_active (compartilhado).
        assert win.request_close_active.called
    elif entry_id in ("tab.prev", "tab.next"):
        assert win._cycle_active_tab.called
    elif entry_id in ("app.font_increase", "app.font_decrease"):
        assert win.change_font_size.called
    else:
        target.assert_called()


def test_atalho_esc_contextual_esta_registrado_como_dialogo():
    esc = get_entry("app.dialog_cancel")
    assert esc is not None
    assert esc.combos[0].keyvals[0] == Gdk.KEY_Escape
    assert esc.combos[0].ctrl is False


# ----------------------------------------------------------- 11-12: preservacao
def test_atalhos_existentes_estao_todos_no_registro():
    ids = {e.id for e in SHORTCUTS}
    expected = {
        "session.new", "session.close_shift", "session.close_context",
        "tab.new", "tab.prev", "tab.next", "tab.close", "tab.rename",
        "pane.split_vertical", "pane.split_horizontal", "pane.close",
        "pane.maximize",
        "nav.pane_next", "nav.pane_prev", "nav.session_next",
        "nav.session_prev", "nav.session_index",
        "terminal.copy", "terminal.paste",
        "app.font_increase", "app.font_decrease", "app.font_reset",
    }
    assert expected <= ids


def test_headerbar_preserva_controles_e_adiciona_ajuda(win):
    for name in (
        "sidebar_toggle_button",
        "config_button",
        "appearance_button",
        "help_button",
    ):
        assert getattr(win, name) is not None
    # A header continua sendo uma Gtk.HeaderBar.
    assert isinstance(win.get_titlebar(), Gtk.HeaderBar)
