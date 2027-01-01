"""Testes da Command Palette (Etapa 2).

Cobrem registro/metadados, pesquisa em tempo real, navegação, execução de
callbacks existentes, disponibilidade contextual, integração com o
``MainWindow`` (atalho, foco, sem vazamento de teclas), temas, redimensionamento
e listas grandes.
"""

from __future__ import annotations

import os
import time
import types
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Command Palette requer GTK/VTE e um servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.themes import THEME_ORDER  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.command_palette import CommandPalette  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.shortcut_registry import (  # noqa: E402
    COMMANDS,
    EXTRA_COMMANDS,
    PALETTE_CATEGORIES,
    PALETTE_CATEGORY_LABELS,
    SHORTCUTS,
    ShortcutEntry,
    available_commands,
    context_commands,
    entry_matches,
    get_command,
    search_commands,
)


# --------------------------------------------------------------------- helpers
class FakeApp:
    def __init__(self) -> None:
        self.quitted = False

    def add_window(self, _window) -> None:
        return None

    def quit(self) -> None:
        self.quitted = True


class FakeStorage:
    def __init__(self) -> None:
        self.saved = []

    def save(self, settings) -> bool:
        self.saved.append(settings)
        return True


def pump(seconds: float = 0.15) -> None:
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


def wait_running(session) -> bool:
    return wait_until(
        lambda: session is not None and session.pid and session.state == "running"
    )


def key_event(keyval, *, ctrl=True, shift=False, alt=False):
    state = 0
    if ctrl:
        state |= Gdk.ModifierType.CONTROL_MASK
    if shift:
        state |= Gdk.ModifierType.SHIFT_MASK
    if alt:
        state |= Gdk.ModifierType.MOD1_MASK
    return types.SimpleNamespace(state=state, keyval=keyval)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "TERMINATION_GRACE_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_KILL_WAIT_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_POLL_MS", 10)
    monkeypatch.setattr(mw, "confirm_close_session", lambda _p, _s: True)

    runtime_dir = tmp_path / "palette-runtime"
    runtime_dir.mkdir()
    app = FakeApp()
    storage = FakeStorage()
    win = MainWindow(app, Settings(), storage, runtime_dir)
    pump(0.05)
    yield types.SimpleNamespace(win=win, app=app, storage=storage, tmp=tmp_path)
    if not win._closing:
        win.close_app()
    wait_until(lambda: app.quitted, timeout=8.0)
    pump(0.15)


def make_main(env):
    session = env.win.manager.create_session()
    assert session is not None
    assert wait_running(session)
    pump(0.2)
    return session


def make_tab(env):
    before = env.win.tab_manager.count(env.win.manager.active.token)
    env.win.new_tab()
    token = env.win.manager.active.token
    assert wait_until(lambda: env.win.tab_manager.count(token) == before + 1)
    tab = env.win.tab_manager.active_tab(token)
    assert wait_running(env.win.panel_manager.get(tab.root_token))
    pump(0.15)
    return tab


# ---------------------------------------------------------------- registro
def test_registro_carrega_todos_comandos_sem_duplicatas():
    ids = [entry.id for entry in COMMANDS]
    assert len(ids) == len(set(ids))
    assert len(COMMANDS) == len(SHORTCUTS) + len(EXTRA_COMMANDS)
    # Todas as entradas de atalho continuam no catálogo da palette.
    shortcut_ids = {entry.id for entry in SHORTCUTS}
    assert shortcut_ids <= set(ids)
    assert "palette.open" in shortcut_ids
    # Os 22 atalhos pré-existentes permanecem intactos.
    assert {
        "session.new", "session.close_shift", "session.close_context",
        "tab.new", "tab.prev", "tab.next", "tab.close", "tab.rename",
        "pane.split_vertical", "pane.split_horizontal", "pane.close",
        "nav.pane_next", "nav.pane_prev", "nav.session_next",
        "nav.session_prev", "nav.session_index", "terminal.copy",
        "terminal.paste", "app.font_increase", "app.font_decrease",
        "app.font_reset", "app.dialog_cancel",
    } <= shortcut_ids


def test_metadados_e_categorias_obrigatorias_da_palette():
    expected = [
        ("terminal", "Terminal"),
        ("tabs", "Abas"),
        ("panes", "Painéis"),
        ("agents", "Agentes"),
        ("workspaces", "Workspaces"),
        ("appearance", "Aparência"),
        ("settings", "Configurações"),
    ]
    assert list(PALETTE_CATEGORIES) == expected
    assert PALETTE_CATEGORY_LABELS == dict(expected)

    categories_present = set()
    for entry in COMMANDS:
        assert entry.id
        assert entry.title.strip()
        assert isinstance(entry.description, str) and entry.description.strip()
        assert entry.palette_category in PALETTE_CATEGORY_LABELS
        assert isinstance(entry.keywords, tuple)
        assert isinstance(entry.combos, tuple)
        categories_present.add(entry.palette_category)
    assert categories_present == set(PALETTE_CATEGORY_LABELS)

    palette_entry = get_command("palette.open")
    assert palette_entry is not None
    assert palette_entry.display_shortcut == "Ctrl+Shift+P"
    assert any(combo.ctrl and combo.shift for combo in palette_entry.combos)


def test_comando_sem_descricao_nao_quebra_busca_nem_renderizacao():
    entry = ShortcutEntry(
        id="test.sem_descricao",
        category="terminal",
        palette_category="terminal",
        title="Comando sem descrição",
        description="",
        combos=(),
        keywords=("atalho-sem-texto",),
    )
    assert entry_matches(entry, "sem")
    assert entry_matches(entry, "atalho-sem-texto")
    assert search_commands("sem descricao", entries=[entry]) == (entry,)

    palette = CommandPalette(
        on_execute=lambda _e: True, on_close=lambda _restore: None
    )
    content = palette._build_row_content(entry)
    labels: list[str] = []

    def collect(widget):
        if isinstance(widget, Gtk.Label):
            labels.append(widget.get_text())
        for child in getattr(widget, "get_children", lambda: [])():
            collect(child)

    collect(content)
    assert "Comando sem descrição" in labels
    assert "Terminal" in labels


# ---------------------------------------------------------------- pesquisa
def test_pesquisa_por_nome_descricao_categoria_e_atalho():
    assert "terminal.clear" in {
        e.id for e in search_commands("limpar terminal")
    }
    assert "terminal.paste" in {
        e.id for e in search_commands("área de transferência")
    }
    appearance = {e.id for e in search_commands("aparência")}
    assert "appearance.theme.galaxy" in appearance
    settings = {e.id for e in search_commands("configurações")}
    assert {"settings.preferences", "settings.shortcuts"} <= settings

    chord = search_commands("ctrl+shift+e")
    assert [e.id for e in chord] == ["pane.split_vertical"]
    palette_chord = search_commands("ctrl+shift+p")
    assert [e.id for e in palette_chord] == ["palette.open"]


def test_pesquisa_parcial_case_insensitive_e_sem_acento():
    upper = [e.id for e in search_commands("TEMA")]
    lower = [e.id for e in search_commands("tema")]
    assert upper == lower
    assert "appearance.theme.default" in upper

    assert [e.id for e in search_commands("configuracoes")] == [
        e.id for e in search_commands("configurações")
    ]
    # Busca parcial por prefixo de palavra.
    assert "settings.preferences" in {
        e.id for e in search_commands("prefer")
    }


def test_pesquisa_sem_resultados_retorna_vazio():
    assert search_commands("zzz-comando-que-nao-existe") == ()
    assert search_commands("") == available_commands(None)


def test_disponibilidade_contextual_filtra_comandos():
    # Contexto vazio (sem sessão) esconde ações dependentes de sessão/página.
    empty = types.SimpleNamespace(
        _closing=False,
        manager=types.SimpleNamespace(active=None, sessions=[]),
        settings=Settings(),
        _workspace_save_enabled=True,
    )
    ids = {e.id for e in available_commands(empty)}
    assert "session.new" in ids
    assert "appearance.theme.default" in ids
    assert "settings.preferences" in ids
    assert "session.close_shift" not in ids
    assert "tab.new" not in ids
    assert "pane.split_vertical" not in ids
    assert "terminal.paste" not in ids

    # Com sessão/página ativa, os comandos contextuais aparecem.
    class FakeTerminal:
        def get_has_selection(self):
            return False

    class FakePage:
        terminal = FakeTerminal()

    session = types.SimpleNamespace(token="tok-1", name="Terminal 1")
    active_ctx = types.SimpleNamespace(
        _closing=False,
        manager=types.SimpleNamespace(active=session, sessions=[session]),
        tab_manager=MagicMock(),
        settings=Settings(),
        _workspace_save_enabled=True,
        _active_terminal_page=lambda: FakePage(),
        session_has_split=lambda _s: False,
    )
    active_ctx.tab_manager.active_tab.return_value = types.SimpleNamespace(
        is_anchor=True
    )
    ids = {e.id for e in available_commands(active_ctx)}
    assert "session.close_shift" in ids
    assert "tab.new" in ids
    assert "pane.split_vertical" in ids
    assert "terminal.paste" in ids
    assert "workspace.save" in ids
    # Sem seleção e sem split, ações contextuais continuam ocultas.
    assert "terminal.copy" not in ids
    assert "pane.close" not in ids
    assert "pane.deactivate" not in ids


def test_context_commands_inclui_sessoes_e_abas_existentes():
    class FakeTab:
        def __init__(self, tab_id, title):
            self.id = tab_id
            self.title = title

    session = types.SimpleNamespace(
        token="tok-1",
        name="Terminal 1",
        agent_id=None,
        agent_spec=None,
    )
    tabs = [FakeTab("tok-1-t1", "Terminal 1"), FakeTab("tok-1-t2", "Aba 2")]
    tab_manager = MagicMock()
    tab_manager.tabs_for.return_value = tabs
    tab_manager.get.side_effect = lambda tab_id: next(
        (tab for tab in tabs if tab.id == tab_id), None
    )
    ctx = types.SimpleNamespace(
        manager=types.SimpleNamespace(active=session, sessions=[session]),
        tab_manager=tab_manager,
    )
    entries = context_commands(ctx)
    ids = {entry.id for entry in entries}
    assert "session.focus.tok-1" in ids
    assert "tab.focus.tok-1-t1" in ids
    assert "tab.focus.tok-1-t2" in ids
    # Sessões/abas inexistentes não ficam disponíveis.
    available = {entry.id for entry in available_commands(ctx)}
    assert "session.focus.tok-1" in available
    assert "tab.focus.tok-1-t2" in available


# ---------------------------------------------------------------- navegação
def test_navegacao_selecao_inicial_setas_e_wrap():
    executed: list[str] = []
    closed: list[bool] = []
    palette = CommandPalette(
        on_execute=lambda entry: executed.append(entry.id) or True,
        on_close=lambda restore: closed.append(restore),
    )
    entries = [
        get_command("session.new"),
        get_command("appearance.theme.default"),
        get_command("settings.preferences"),
    ]
    palette.present(entries)
    assert palette.is_presented
    assert palette.selected_index == 0
    assert palette.selected_entry.id == "session.new"
    assert palette.select_next().id == "appearance.theme.default"
    assert palette.selected_index == 1
    assert palette.select_previous().id == "session.new"
    # Wrap circular.
    assert palette.select_previous().id == "settings.preferences"
    assert palette.selected_index == 2
    assert palette.select_next().id == "session.new"
    palette.select_next()
    palette.select_next()
    assert palette.selected_entry.id == "settings.preferences"

    # Enter executa uma única vez e fecha.
    palette.execute_selected()
    assert executed == ["settings.preferences"]
    assert closed == [False]
    assert not palette.is_presented
    # Segunda chamada não duplica execução.
    assert palette.execute_selected() is False
    assert executed == ["settings.preferences"]


def test_enter_esc_setas_pelo_campo_de_pesquisa_e_estado_vazio():
    executed: list[str] = []
    closed: list[bool] = []
    palette = CommandPalette(
        on_execute=lambda entry: executed.append(entry.id) or True,
        on_close=lambda restore: closed.append(restore),
    )
    palette.present([get_command("session.new"), get_command("settings.shortcuts")])

    down = types.SimpleNamespace(keyval=Gdk.KEY_Down, state=0)
    up = types.SimpleNamespace(keyval=Gdk.KEY_Up, state=0)
    assert palette._on_search_key_press(palette.search_entry, down) is True
    assert palette.selected_entry.id == "settings.shortcuts"
    assert palette._on_search_key_press(palette.search_entry, up) is True
    assert palette.selected_entry.id == "session.new"

    # Digitando/Backspace não são consumidos pelo handler de navegação.
    assert palette._on_search_key_press(
        palette.search_entry, types.SimpleNamespace(keyval=Gdk.KEY_a, state=0)
    ) is False
    assert palette._on_search_key_press(
        palette.search_entry, types.SimpleNamespace(keyval=Gdk.KEY_BackSpace, state=0)
    ) is False

    assert palette._on_search_key_press(
        palette.search_entry, types.SimpleNamespace(keyval=Gdk.KEY_Return, state=0)
    ) is True
    assert executed == ["session.new"]
    assert closed == [False]

    # Estado vazio: Enter/setas/esc não quebram e Esc fecha.
    palette.present([get_command("session.new")])
    assert palette.apply_filter("nada-encontrado") == 0
    assert palette.selected_entry is None
    assert palette.visible_entry_ids() == []
    assert palette.empty_label.get_visible()
    assert not palette.listbox.get_visible()
    assert palette.move_selection(1) is None
    assert palette.execute_selected() is False
    assert palette._on_search_key_press(
        palette.search_entry, types.SimpleNamespace(keyval=Gdk.KEY_Escape, state=0)
    ) is True
    assert closed[-1] is True
    assert not palette.is_presented


def test_erro_no_callback_e_tratado_sem_duplicar_execucao():
    closed: list[bool] = []
    calls: list[str] = []

    def boom(entry):
        calls.append(entry.id)
        raise RuntimeError("falha simulada")

    palette = CommandPalette(on_execute=boom, on_close=lambda r: closed.append(r))
    palette.present([get_command("session.new")])
    assert palette.execute_selected() is False
    assert calls == ["session.new"]
    assert isinstance(palette.last_error, RuntimeError)
    assert closed == [False]
    assert not palette.is_presented
    assert palette.execute_selected() is False
    assert calls == ["session.new"]


def test_filtragem_nao_recria_linhas_e_reseleciona_primeiro():
    palette = CommandPalette(
        on_execute=lambda _e: True, on_close=lambda _r: None
    )
    palette.present(list(COMMANDS[:12]))
    rows_before = [row for row, _entry in palette._row_entries]
    assert len(rows_before) == 12

    palette.select_next()
    assert palette.selected_index == 1
    palette.apply_filter("nova")
    assert palette.selected_index == 0
    assert palette.visible_entry_ids()
    palette.apply_filter("")
    rows_after = [row for row, _entry in palette._row_entries]
    assert rows_after == rows_before
    assert all(row.get_visible() for row in rows_after)
    assert palette.selected_index == 0


# ---------------------------------------------------------------- execução
def test_execucao_de_todos_os_atalhos_mapeia_para_callbacks_existentes(env):
    win = env.win
    spies = {
        "new_session": MagicMock(),
        "request_close_active": MagicMock(),
        "new_tab": MagicMock(),
        "cycle": MagicMock(),
        "close_tab": MagicMock(),
        "rename_tab": MagicMock(),
        "split_v": MagicMock(),
        "split_h": MagicMock(),
        "close_panel": MagicMock(),
        "next_panel": MagicMock(),
        "prev_panel": MagicMock(),
        "select_next": MagicMock(),
        "select_prev": MagicMock(),
        "select_index": MagicMock(),
        "copy": MagicMock(),
        "paste": MagicMock(),
        "font_inc": MagicMock(),
        "font_dec": MagicMock(),
        "font_reset": MagicMock(),
        "preferences": MagicMock(),
        "shortcuts": MagicMock(),
        "apply_theme": MagicMock(return_value=True),
        "save_workspace": MagicMock(return_value=True),
        "agent": MagicMock(),
    }
    win.new_session = spies["new_session"]
    win.request_close_active = spies["request_close_active"]
    win.new_tab = spies["new_tab"]
    win._cycle_active_tab = spies["cycle"]
    win._close_active_tab = spies["close_tab"]
    win._rename_active_tab = spies["rename_tab"]
    win.split_focused_vertical = spies["split_v"]
    win.split_focused_horizontal = spies["split_h"]
    win.close_focused_panel = spies["close_panel"]
    win.focus_next_panel = spies["next_panel"]
    win.focus_previous_panel = spies["prev_panel"]
    win.manager.select_next = spies["select_next"]
    win.manager.select_previous = spies["select_prev"]
    win.manager.select_index = spies["select_index"]
    win.copy_active = spies["copy"]
    win.paste_active = spies["paste"]
    win.change_font_size = spies["font_inc"]
    spies["font_dec"] = spies["font_inc"]
    win.reset_font_size = spies["font_reset"]
    win._on_config_clicked = spies["preferences"]
    win.show_keyboard_shortcuts = spies["shortcuts"]
    win.apply_theme = spies["apply_theme"]
    win._save_workspace_now = spies["save_workspace"]
    win.new_agent_session = spies["agent"]

    expected = {
        "session.new": ("new_session", ()),
        "session.close_shift": ("request_close_active", ()),
        "session.close_context": ("request_close_active", ()),
        "tab.new": ("new_tab", ()),
        "tab.prev": ("cycle", (-1,)),
        "tab.next": ("cycle", (1,)),
        "tab.close": ("close_tab", ()),
        "tab.rename": ("rename_tab", ()),
        "pane.split_vertical": ("split_v", ()),
        "pane.split_horizontal": ("split_h", ()),
        "pane.close": ("close_panel", ()),
        "nav.pane_next": ("next_panel", ()),
        "nav.pane_prev": ("prev_panel", ()),
        "nav.session_next": ("select_next", ()),
        "nav.session_prev": ("select_prev", ()),
        "nav.session_index": ("select_index", (0,)),
        "terminal.copy": ("copy", ()),
        "terminal.paste": ("paste", ()),
        "app.font_increase": ("font_inc", (1,)),
        "app.font_decrease": ("font_dec", (-1,)),
        "app.font_reset": ("font_reset", ()),
        "settings.preferences": ("preferences", ()),
        "settings.shortcuts": ("shortcuts", ()),
        "workspace.save": ("save_workspace", ()),
        "agent.open.codex": ("agent", ()),
    }
    for command_id, (spy_name, args) in expected.items():
        entry = get_command(command_id)
        assert entry is not None
        assert win._execute_palette_command(entry) is True
        spy = spies[spy_name]
        if spy_name == "agent":
            assert spy.called
        elif spy_name == "font_inc":
            # app.font_increase e app.font_decrease compartilham o método.
            assert spy.called
        elif spy_name == "apply_theme":
            pass
        else:
            spy.assert_called_with(*args)

    # change_font_size é compartilhado por aumentar/diminuir fonte.
    font_calls = [call.args for call in spies["font_inc"].call_args_list]
    assert (1,) in font_calls and (-1,) in font_calls
    # Temas usam apply_theme com o id do argumento.
    win._execute_palette_command(get_command("appearance.theme.galaxy"))
    spies["apply_theme"].assert_called_with("galaxy")
    win.settings.theme_name = "galaxy"
    win._execute_palette_command(get_command("appearance.theme.next"))
    spies["apply_theme"].assert_called_with("forest")
    # Cancelar diálogo e abrir palette não falham.
    assert win._execute_palette_command(get_command("app.dialog_cancel")) is True
    assert win._execute_palette_command(get_command("palette.open")) is True


def test_execucao_de_comandos_contextuais_e_limpar_terminal(env):
    win = env.win
    win.show_all()
    make_main(env)
    win.open_command_palette()
    # Com sessão ativa, aba e comandos contextuais aparecem.
    visible = set(win.command_palette.visible_entry_ids())
    assert {"tab.new", "session.close_shift", "pane.split_vertical",
            "terminal.clear", "workspace.save", "session.focus." + win.manager.active.token} <= visible
    tab = make_tab(env)
    # Reabre para recalcular comandos contextuais (nova aba criada).
    win.close_command_palette(False)
    win.open_command_palette()
    visible = set(win.command_palette.visible_entry_ids())
    assert "tab.close" in visible
    assert f"tab.focus.{tab.id}" in visible

    # Focar aba dinâmica.
    win.command_palette.apply_filter(f"Focar aba: {tab.title}")
    target = win.command_palette.selected_entry
    assert target is not None and target.id == f"tab.focus.{tab.id}"
    win.command_palette.execute_selected()
    pump(0.1)
    assert not win._palette_open
    assert win.tab_manager.active_tab_id(win.manager.active.token) == tab.id

    # Limpar terminal usa o callback existente da TerminalPage.
    page = win._active_terminal_page()
    assert page is not None
    page._clear_terminal = MagicMock()
    win.open_command_palette()
    win.command_palette.apply_filter("Limpar terminal")
    assert win.command_palette.selected_entry.id == "terminal.clear"
    win.command_palette.execute_selected()
    pump(0.05)
    page._clear_terminal.assert_called_once()


def test_execucao_foco_sessao_dinamica(env):
    win = env.win
    first = make_main(env)
    second = win.manager.create_session()
    assert second is not None and wait_running(second)
    pump(0.1)
    win.manager.set_active(first)
    win.open_command_palette()
    win.command_palette.apply_filter("Focar sessão")
    entries = win.command_palette.visible_entries()
    assert {e.id for e in entries} >= {
        f"session.focus.{first.token}", f"session.focus.{second.token}"
    }
    # Seleciona a segunda sessão pelo texto do título.
    win.command_palette.apply_filter(f"Focar sessão: {second.name}")
    assert win.command_palette.selected_entry.id == f"session.focus.{second.token}"
    win.command_palette.execute_selected()
    pump(0.15)
    assert win.manager.active is second


# ---------------------------------------------------------------- integração
def test_atalho_abre_fecha_esc_foco_e_sem_vazamento(env):
    win = env.win
    win.show_all()
    make_main(env)
    win._focus_active_terminal()
    pump(0.1)
    terminal_widget = win._active_terminal_page().terminal

    # Ctrl+Shift+P abre a palette como overlay e foca a pesquisa.
    assert win._on_key_press(
        win, key_event(Gdk.KEY_P, ctrl=True, shift=True)
    ) is True
    pump(0.1)
    assert win._palette_open
    assert win.command_palette.get_visible()
    assert win.palette_backdrop.get_visible()
    assert win.get_focus() is win.command_palette.search_entry

    # Nenhum atalho global vaza enquanto a palette está aberta.
    win.new_session = MagicMock()
    win.new_tab = MagicMock()
    win.manager.select_next = MagicMock()
    assert win._on_key_press(
        win, key_event(Gdk.KEY_T, ctrl=True, shift=True)
    ) is True
    assert win._on_key_press(
        win, key_event(Gdk.KEY_N, ctrl=True, shift=True)
    ) is True
    assert win._on_key_press(
        win, key_event(Gdk.KEY_Tab, ctrl=True, shift=False)
    ) is True
    win.new_session.assert_not_called()
    win.new_tab.assert_not_called()
    win.manager.select_next.assert_not_called()
    assert win._palette_open

    # Esc fecha e devolve o foco ao terminal.
    assert win._on_key_press(
        win, types.SimpleNamespace(state=0, keyval=Gdk.KEY_Escape)
    ) is True
    pump(0.15)
    assert not win._palette_open
    assert not win.command_palette.get_visible()
    assert not win.palette_backdrop.get_visible()
    assert win.get_focus() is terminal_widget or terminal_widget.is_focus()


def test_clique_fora_fecha_e_restaura_foco(env):
    win = env.win
    win.show_all()
    make_main(env)
    win._focus_active_terminal()
    pump(0.1)
    terminal_widget = win._active_terminal_page().terminal
    win.open_command_palette()
    pump(0.1)
    assert win._palette_open
    assert win.palette_backdrop.get_visible()

    # Evento de clique fora (backdrop) fecha e devolve o foco.
    handled = win._on_palette_backdrop_press(win.palette_backdrop, None)
    assert handled is True
    pump(0.1)
    assert not win._palette_open
    assert not win.command_palette.get_visible()
    assert win.get_focus() is terminal_widget or terminal_widget.is_focus()


def test_execucao_fecha_palette_e_restaura_foco_quando_aplicavel(env):
    win = env.win
    win.show_all()
    make_main(env)
    win._focus_active_terminal()
    pump(0.1)
    terminal_widget = win._active_terminal_page().terminal

    win.open_command_palette()
    win.command_palette.apply_filter("Usar tema Galaxy")
    assert win.command_palette.selected_entry.id == "appearance.theme.galaxy"
    win.command_palette.execute_selected()
    pump(0.15)
    assert not win._palette_open
    assert not win.command_palette.get_visible()
    assert win.settings.theme_name == "galaxy"
    assert win.get_focus() is terminal_widget or terminal_widget.is_focus()


def test_palette_oculta_no_show_all_inicial(env):
    win = env.win
    # A janela real chama show_all() no startup; a palette não pode aparecer.
    win.show_all()
    pump(0.05)
    assert not win.command_palette.get_visible()
    assert not win.palette_backdrop.get_visible()


# ------------------------------------------------------------- interface
def test_temas_aplicam_estilos_e_destaque_sem_erro_css(env, caplog):
    win = env.win
    win.show_all()
    win.open_command_palette()
    pump(0.1)
    assert win.get_focus() is win.command_palette.search_entry
    selected_row = win.command_palette._visible_rows[0][0]
    assert selected_row.get_style_context().has_class("selected")

    for theme_id in THEME_ORDER:
        with caplog.at_level("WARNING", logger="ui.theme"):
            assert win.apply_theme(theme_id) is True
        pump(0.05)
        assert win.settings.theme_name == theme_id
        assert win.command_palette.get_style_context().has_class(
            "command-palette"
        )
        assert selected_row.get_style_context().has_class("selected")
    assert "Erro de CSS" not in caplog.text


def test_redimensionamento_limita_altura_da_lista(env):
    win = env.win
    win.show_all()
    win.resize(1100, 760)
    pump(0.15)
    win.open_command_palette()
    pump(0.1)
    tall = win.command_palette.max_list_height
    win.resize(700, 430)
    pump(0.25)
    short = win.command_palette.max_list_height
    assert 120 <= short <= tall <= 360
    assert short < tall
    # A palette permanece utilizável e dentro da janela.
    assert win._palette_open
    assert win.command_palette.get_visible()


def test_lista_grande_filtra_e_navega_sem_travar():
    entries = []
    for index in range(800):
        entries.append(
            ShortcutEntry(
                id=f"large.{index}",
                category="terminal",
                palette_category="terminal",
                title=f"Comando sintético {index}",
                description=f"Descrição do comando número {index}",
                combos=(),
                keywords=("grande", f"termo{index}", "teste"),
            )
        )
    start = time.monotonic()
    results = search_commands("termo799", entries=entries)
    elapsed = time.monotonic() - start
    assert [e.id for e in results] == ["large.799"]
    assert elapsed < 1.0

    palette = CommandPalette(
        on_execute=lambda _e: True, on_close=lambda _r: None
    )
    subset = entries[:250]
    palette.present(subset)
    start = time.monotonic()
    assert palette.apply_filter("Comando sintético 24") > 0
    palette.move_selection(1)
    palette.move_selection(-1)
    elapsed = time.monotonic() - start
    assert elapsed < 2.0
    assert len(palette._row_entries) == 250
    assert palette.selected_entry is not None
