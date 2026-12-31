"""Etapa 2.3 — Split Terminal independente por aba interna.

Cada aba possui sua própria ``PaneTree``/``SplitView`` e seus próprios
terminais/processos.  Estes testes usam GTK/VTE e shells reais e validam:

* splits independentes entre abas;
* 3+ painéis e divisões aninhadas na mesma aba;
* PIDs/PGIDs independentes;
* fechamento de aba encerrando só seus processos;
* fechamento de painel preservando os demais;
* saída natural do shell da raiz removendo a aba (e seus painéis);
* fechamento de sessão/app limpando tudo;
* preservação do split e dos processos ao alternar abas.
"""

from __future__ import annotations

import os
import time
import types

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Split por aba requer GTK/VTE e um servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from terminal.process_manager import tagged_pids  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pane_tree import HORIZONTAL, VERTICAL  # noqa: E402


class FakeApp:
    def __init__(self) -> None:
        self.quitted = False

    def add_window(self, _w) -> None:
        return None

    def quit(self) -> None:
        self.quitted = True


class FakeStorage:
    def save(self, _s) -> None:
        return None


def pump(seconds: float = 0.2) -> None:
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
    return wait_until(lambda: session is not None and session.pid and session.state == "running")


def pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "TERMINATION_GRACE_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_KILL_WAIT_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_POLL_MS", 10)
    monkeypatch.setattr(mw, "confirm_close_session", lambda _p, _s: True)

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    app = FakeApp()
    win = MainWindow(app, Settings(), FakeStorage(), runtime_dir)
    pump(0.05)
    yield types.SimpleNamespace(win=win, app=app, tmp=tmp_path)
    if not win._closing:
        win.close_app()
    wait_until(lambda: app.quitted, timeout=8.0)
    pump(0.2)


def make_main(env):
    session = env.win.manager.create_session()
    assert session is not None
    assert wait_running(session)
    pump(0.25)
    return session


def make_tab(env):
    win = env.win
    session = win.manager.active
    before = win.tab_manager.count(session.token)
    win.new_tab()
    assert wait_until(lambda: win.tab_manager.count(session.token) == before + 1)
    tab = win.tab_manager.active_tab(session.token)
    root = win.panel_manager.get(tab.root_token)
    assert wait_running(root)
    pump(0.2)
    return tab, root


def split_and_get_panel(env, session, orientation=HORIZONTAL):
    """Divide o terminal de ``session`` e retorna a nova sessão de painel."""
    win = env.win
    before = set(win._panels)
    if orientation == HORIZONTAL:
        win.split_session_vertical(session)
    else:
        win.split_session_horizontal(session)
    assert wait_until(lambda: len(win._panels) == len(before) + 1)
    new_token = next(iter(set(win._panels) - before))
    panel = win.panel_manager.get(new_token)
    assert wait_running(panel)
    pump(0.15)
    return panel


def echo_marker(terminal, path, text):
    terminal.feed_child(f"echo {text} > {path}\r".encode())
    return wait_until(lambda: path.exists())


# ------------------------------------------------- 1. árvores independentes
def test_duas_abas_com_splits_independentes(env):
    win = env.win
    main = make_main(env)
    anchor = win.tab_manager.tabs_for(main.token)[0]

    p_anchor = split_and_get_panel(env, main, HORIZONTAL)

    tab2, root2 = make_tab(env)
    p_tab2 = split_and_get_panel(env, root2, VERTICAL)

    # Workspaces distintos, chaveados pelo root de cada aba.
    ws_anchor = win._workspaces[main.token]
    ws_tab2 = win._workspaces[tab2.root_token]
    assert ws_anchor is not ws_tab2
    assert ws_anchor.primary_token == main.token
    assert ws_tab2.primary_token == tab2.root_token
    assert ws_anchor.tree.leaf_count() == 2
    assert ws_tab2.tree.leaf_count() == 2

    # Folhas não compartilhadas; painéis taggeados com a aba correta.
    assert set(ws_anchor.tree.tokens()).isdisjoint(ws_tab2.tree.tokens())
    assert win.panel_manager.tab_of(p_anchor.token) == anchor.id
    assert win.panel_manager.tab_of(p_tab2.token) == tab2.id

    # Alternar abas exibe o workspace correspondente.
    win._on_tab_selected(anchor.id)
    pump(0.1)
    assert win.split_stack.get_visible_child() is ws_anchor
    win._on_tab_selected(tab2.id)
    pump(0.1)
    assert win.split_stack.get_visible_child() is ws_tab2


def test_tres_paineis_e_split_aninhado_na_mesma_aba(env):
    win = env.win
    main = make_main(env)
    tab, root = make_tab(env)

    p1 = split_and_get_panel(env, root, HORIZONTAL)
    # Divide o próprio painel p1 na orientação oposta (aninhado).
    p2 = split_and_get_panel(env, p1, VERTICAL)

    ws = win._workspaces[tab.root_token]
    assert ws.tree.leaf_count() == 3
    assert ws.tree.split_count() == 2
    orientations = {n.orientation for n in _split_nodes(ws.tree.root)}
    assert orientations == {HORIZONTAL, VERTICAL}
    # O segundo split nasceu dentro do primeiro.
    root_node = ws.tree.root
    nested = [c for c in root_node.children if c.kind == "split"]
    assert len(nested) == 1
    assert {c.token for c in nested[0].children} == {p1.token, p2.token}


def _split_nodes(node):
    if node is None:
        return
    if node.kind == "split":
        yield node
        for child in node.children:
            yield from _split_nodes(child)


# ------------------------------------------------- 2. processos independentes
def test_pids_e_pgids_independentes_entre_abas_e_paineis(env):
    win = env.win
    main = make_main(env)
    _p_anchor = split_and_get_panel(env, main, HORIZONTAL)
    tab2, root2 = make_tab(env)
    p_tab2 = split_and_get_panel(env, root2, VERTICAL)

    sessions = [main, _p_anchor, root2, p_tab2]
    pids = [s.pid for s in sessions]
    assert len(set(pids)) == 4
    groups = {os.getpgid(pid) for pid in pids}
    assert len(groups) == 4


# --------------------------------------------- 3. fechar aba e isolamento
def test_fechar_aba_encerra_somente_seus_processos(env):
    win = env.win
    main = make_main(env)
    anchor_panel = split_and_get_panel(env, main, HORIZONTAL)

    tab2, root2 = make_tab(env)
    pane2 = split_and_get_panel(env, root2, VERTICAL)

    tab3, root3 = make_tab(env)

    dead_pids = [root2.pid, pane2.pid]
    alive_pids = [main.pid, anchor_panel.pid, root3.pid]

    win._on_tab_close_requested(tab2.id)
    assert wait_until(lambda: win.tab_manager.get(tab2.id) is None)
    for pid in dead_pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid))
    assert tab2.root_token not in win._workspaces

    # Os demais processos continuam vivos e respondendo.
    for pid in alive_pids:
        assert pid_exists(pid)
    marker = env.tmp / "tab3.txt"
    assert echo_marker(root3.terminal, marker, "TAB3_OK")
    assert marker.read_text().strip() == "TAB3_OK"

    # A aba da sessão principal e a aba 3 permanecem.
    ids = {t.id for t in win.tab_manager.tabs_for(main.token)}
    assert tab2.id not in ids
    assert tab3.id in ids


def test_fechar_um_painel_preserva_os_demais(env):
    win = env.win
    main = make_main(env)
    tab, root = make_tab(env)
    p1 = split_and_get_panel(env, root, HORIZONTAL)
    p2 = split_and_get_panel(env, p1, VERTICAL)

    ws = win._workspaces[tab.root_token]
    assert ws.tree.leaf_count() == 3

    win.panel_manager.close_panel(p1.token)
    assert wait_until(lambda: p1.token not in win._pages)
    pump(0.3)
    assert ws.tree.leaf_count() == 2
    # O outro painel e a raiz continuam vivos.
    assert pid_exists(p2.pid) and pid_exists(root.pid)
    marker = env.tmp / "p2.txt"
    assert echo_marker(p2.terminal, marker, "P2_VIVO")
    assert marker.read_text().strip() == "P2_VIVO"


# ----------------------------- 4. saída natural do shell da raiz da aba
def test_saida_natural_do_shell_remove_a_aba_e_seus_paineis(env):
    win = env.win
    main = make_main(env)
    tab, root = make_tab(env)
    pane = split_and_get_panel(env, root, HORIZONTAL)
    pane_pid = pane.pid
    root_pid = root.pid

    # Usuário digita exit no shell raiz da aba extra.
    root.terminal.feed_child(b"exit\r")

    assert wait_until(lambda: win.tab_manager.get(tab.id) is None, timeout=10)
    assert tab.id not in win._tab_pages
    assert wait_until(lambda: not pid_exists(root_pid))
    assert wait_until(lambda: not pid_exists(pane_pid))
    # Nenhum terminal auxiliar daquela aba permanece no registro.
    assert win.panel_manager.tab_of(root.token) is None
    assert win.panel_manager.tab_of(pane.token) is None
    # A aba âncora da sessão principal permanece.
    assert win.tab_manager.count(main.token) == 1
    assert pid_exists(main.pid)


# --------------------------------------------- 5. sessão e app
def test_fechar_sessao_encerra_todas_as_abas_e_paineis(env):
    win = env.win
    main = make_main(env)
    tab2, root2 = make_tab(env)
    pane2 = split_and_get_panel(env, root2, HORIZONTAL)
    tab3, root3 = make_tab(env)

    pids = [main.pid, root2.pid, pane2.pid, root3.pid]
    tokens = [main.token, root2.token, pane2.token, root3.token]

    win.manager.close_session(main)

    assert wait_until(lambda: len(win.panel_manager) == 0)
    assert wait_until(lambda: win.tab_manager.count(main.token) == 0)
    assert win._workspaces == {}
    for pid in pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid))
    assert tagged_pids(tokens) == set()


def test_fechar_app_com_abas_e_splits_nao_deixa_orfaos(env):
    win = env.win
    main = make_main(env)
    tab2, root2 = make_tab(env)
    pane2 = split_and_get_panel(env, root2, VERTICAL)
    tokens = [main.token, root2.token, pane2.token]
    pids = [main.pid, root2.pid, pane2.pid]

    win.close_app()
    assert wait_until(lambda: env.app.quitted)
    for pid in pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid))
    assert tagged_pids(tokens) == set()


# --------------------------------- 6. alternar preserva split e processo
def test_alternar_abas_preserva_split_e_processo(env):
    win = env.win
    main = make_main(env)
    anchor = win.tab_manager.tabs_for(main.token)[0]
    tab2, root2 = make_tab(env)
    pane2 = split_and_get_panel(env, root2, HORIZONTAL)
    ws2 = win._workspaces[tab2.root_token]

    # Vai para a âncora e volta.
    win._on_tab_selected(anchor.id)
    pump(0.2)
    win._on_tab_selected(tab2.id)
    pump(0.2)

    assert win._workspaces[tab2.root_token] is ws2
    assert ws2.tree.leaf_count() == 2
    assert pid_exists(pane2.pid)
    marker = env.tmp / "volta.txt"
    assert echo_marker(pane2.terminal, marker, "VOLTA")
    assert marker.read_text().strip() == "VOLTA"
