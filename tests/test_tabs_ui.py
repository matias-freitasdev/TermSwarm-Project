"""Testes de interface das abas internas (Etapa 2.2).

Cobrem criação, alternância, renomeação, fechamento com proteção da aba
âncora, preservação de página/processo ao alternar, independência entre
sessões, atalhos e visibilidade da faixa.  A limpeza completa de painéis
split por aba é validada na Etapa 2.3; aqui garantimos que o split da Etapa 1
continua funcionando na aba âncora e que raízes de aba extra não corrompem a
árvore de painéis.
"""

from __future__ import annotations

import os
import time
import types

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Interface de abas requer GTK/VTE e um servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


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
    before = env.win.tab_manager.count(env.win.manager.active.token)
    env.win.new_tab()
    session_token = env.win.manager.active.token
    assert wait_until(
        lambda: env.win.tab_manager.count(session_token) == before + 1
    )
    tab = env.win.tab_manager.active_tab(session_token)
    terminal = env.win.panel_manager.get(tab.root_token)
    assert wait_running(terminal)
    pump(0.2)
    return tab, terminal


def key_event(keyval, *, shift=False):
    state = Gdk.ModifierType.CONTROL_MASK
    if shift:
        state |= Gdk.ModifierType.SHIFT_MASK
    return types.SimpleNamespace(state=state, keyval=keyval)


def chip_labels(win):
    return [
        w["label"].get_text()
        for w in win.tab_strip._chips.values()
    ]


# --------------------------------------------------------------------- criação
def test_nova_aba_cria_terminal_independente_e_chip(env):
    win = env.win
    main = make_main(env)

    tab, terminal = make_tab(env)

    # Aba registrada, chip renderizado e terminal auxiliar real.
    assert tab.session_token == main.token
    assert tab.is_anchor is False
    assert win.tab_manager.count(main.token) == 2
    assert len(win.tab_strip._chips) == 2
    assert win.tab_strip.get_visible()

    # Nenhuma sessão principal/sidebar extra foi criada.
    assert [s.token for s in win.manager.sessions] == [main.token]
    assert set(win.sidebar._items.keys()) == {main.token}
    assert win.panel_manager.kind_of(terminal.token) == "tab-root"
    assert terminal.pid != main.pid
    assert pid_exists(terminal.pid)


# --------------------------------------------------------------- alternância
def test_alternar_abas_mostra_pagina_certa_e_preserva_widget(env):
    win = env.win
    main = make_main(env)
    anchor_page = win._pages[main.token]
    tab2, term2 = make_tab(env)
    tab2_page = win._pages[tab2.root_token]

    # A aba recém-criada fica visível no Stack.
    assert win.stack.get_visible_child() is tab2_page

    # Volta para a âncora: mesma página (sem recriar terminal).
    win._on_tab_selected(win.tab_manager.tabs_for(main.token)[0].id)
    pump(0.1)
    assert win.stack.get_visible_child() is anchor_page

    # Vai para a aba extra: mesma página e processo vivos.
    win._on_tab_selected(tab2.id)
    pump(0.1)
    assert win.stack.get_visible_child() is tab2_page
    assert win._pages[tab2.root_token] is tab2_page
    assert pid_exists(term2.pid)
    assert pid_exists(main.pid)


def test_comando_em_aba_permanece_ao_alternar(env):
    win = env.win
    main = make_main(env)
    tab2, term2 = make_tab(env)

    marker = env.tmp / "aba2.txt"
    term2.terminal.feed_child(f"echo CONTEUDO_ABA2 > {marker}\r".encode())
    assert wait_until(marker.exists)
    assert marker.read_text().strip() == "CONTEUDO_ABA2"

    # Alterna para a âncora e de volta; o shell da aba 2 continua respondendo.
    anchor_id = win.tab_manager.tabs_for(main.token)[0].id
    win._on_tab_selected(anchor_id)
    pump(0.2)
    win._on_tab_selected(tab2.id)
    pump(0.2)

    marker2 = env.tmp / "aba2_depois.txt"
    term2.terminal.feed_child(f"echo AINDA_VIVA > {marker2}\r".encode())
    assert wait_until(marker2.exists)
    assert marker2.read_text().strip() == "AINDA_VIVA"
    assert pid_exists(term2.pid)


# ----------------------------------------------------------------- renomeação
def test_renomear_aba_pelo_callback_atualiza_chip(env):
    win = env.win
    main = make_main(env)
    tab2, _ = make_tab(env)

    win._on_tab_rename(tab2.id, "Logs do servidor")
    pump(0.1)

    assert win.tab_manager.get(tab2.id).title == "Logs do servidor"
    assert win.tab_manager.get(tab2.id).custom_title is True
    assert "Logs do servidor" in chip_labels(win)


def test_renomear_aba_pela_entry_inline(env):
    win = env.win
    main = make_main(env)
    tab2, _ = make_tab(env)

    win.tab_strip.start_rename(tab2.id)
    assert win.tab_strip._editing_id == tab2.id
    entry = win.tab_strip._chips[tab2.id]["entry"]
    entry.set_text("Deploy")
    win.tab_strip._commit(tab2.id)
    pump(0.1)

    assert win.tab_manager.get(tab2.id).title == "Deploy"
    assert "Deploy" in chip_labels(win)


# ------------------------------------------------------------- fechamento
def test_fechar_aba_extra_encerra_processo_e_ativa_vizinha(env):
    win = env.win
    main = make_main(env)
    tab2, term2 = make_tab(env)
    tab3, term3 = make_tab(env)
    assert win.tab_manager.active_tab_id(main.token) == tab3.id

    win._on_tab_close_requested(tab2.id)
    # tab2 não estava ativa; tab3 continua ativa.
    pump(0.2)
    assert win.tab_manager.count(main.token) == 2
    assert win.tab_manager.get(tab2.id) is None
    assert tab2.root_token not in win._pages
    assert wait_until(lambda: not pid_exists(term2.pid))
    # Os demais processos permanecem.
    assert pid_exists(term3.pid)
    assert pid_exists(main.pid)
    assert win.tab_manager.active_tab_id(main.token) == tab3.id


def test_fechar_aba_ativa_ativa_a_vizinha(env):
    win = env.win
    main = make_main(env)
    tab2, term2 = make_tab(env)  # ativa

    win._on_tab_close_requested(tab2.id)
    pump(0.2)
    assert win.tab_manager.count(main.token) == 1
    anchor = win.tab_manager.tabs_for(main.token)[0]
    assert win.tab_manager.active_tab_id(main.token) == anchor.id
    assert wait_until(lambda: not pid_exists(term2.pid))
    assert pid_exists(main.pid)


def test_aba_ancora_nao_pode_ser_fechada(env):
    win = env.win
    main = make_main(env)
    anchor = win.tab_manager.tabs_for(main.token)[0]

    # Pelo modelo.
    with pytest.raises(Exception):
        win.tab_manager.close_tab(anchor.id)

    # Pela UI: pedido de fechamento é ignorado.
    win._on_tab_close_requested(anchor.id)
    pump(0.1)
    assert win.tab_manager.count(main.token) == 1
    assert pid_exists(main.pid)

    # O botão ✕ da âncora fica oculto/no-show-all.
    close_btn = win.tab_strip._chips[anchor.id]["close"]
    assert close_btn.get_no_show_all() is True


# ------------------------------------------------- independência entre sessões
def test_sessoes_diferentes_tem_abas_independentes(env):
    win = env.win
    session_a = make_main(env)
    tab_a, term_a = make_tab(env)
    assert win.tab_manager.count(session_a.token) == 2

    session_b = win.manager.create_session()
    assert wait_running(session_b)
    pump(0.3)

    # A faixa agora mostra apenas a aba âncora de B.
    assert win.tab_manager.count(session_b.token) == 1
    assert len(win.tab_strip._chips) == 1
    assert win.tab_strip._chips.get(tab_a.id) is None

    # Volta para A: duas abas e o terminal da aba A vivo.
    win.manager.set_active(session_a)
    pump(0.3)
    assert len(win.tab_strip._chips) == 2
    assert win.tab_strip._chips.get(tab_a.id) is not None
    assert pid_exists(term_a.pid)

    # Fechar B não afeta a aba de A.
    win.manager.close_session(session_b)
    pump(0.3)
    assert session_b.token not in win._pages
    assert win.tab_manager.count(session_a.token) == 2
    assert pid_exists(term_a.pid)


# ------------------------------------------------------------------- atalhos
def test_atalhos_de_aba_funcionam_pela_janela(env):
    win = env.win
    main = make_main(env)

    # Ctrl+Shift+N cria aba.
    assert win._on_key_press(win, key_event(Gdk.KEY_n, shift=True)) is True
    assert wait_until(lambda: win.tab_manager.count(main.token) == 2)
    tab2 = win.tab_manager.active_tab(main.token)

    # Mais uma aba para navegação.
    win._on_key_press(win, key_event(Gdk.KEY_n, shift=True))
    assert wait_until(lambda: win.tab_manager.count(main.token) == 3)
    tab3 = win.tab_manager.active_tab(main.token)
    assert tab3.id != tab2.id

    # Ctrl+PageUp -> aba anterior (tab2).
    assert win._on_key_press(win, key_event(Gdk.KEY_Page_Up)) is True
    pump(0.1)
    assert win.tab_manager.active_tab_id(main.token) == tab2.id

    # Ctrl+PageDown -> próxima (tab3).
    assert win._on_key_press(win, key_event(Gdk.KEY_Page_Down)) is True
    pump(0.1)
    assert win.tab_manager.active_tab_id(main.token) == tab3.id

    # Ctrl+Shift+R entra em renomeação.
    assert win._on_key_press(win, key_event(Gdk.KEY_r, shift=True)) is True
    assert win.tab_strip._editing_id == tab3.id
    win.tab_strip._cancel_rename(tab3.id)

    # Ctrl+Shift+F4 fecha a aba ativa (tab3).
    pid3 = win.panel_manager.get(tab3.root_token).pid
    assert win._on_key_press(win, key_event(Gdk.KEY_F4, shift=True)) is True
    assert wait_until(lambda: win.tab_manager.count(main.token) == 2)
    assert wait_until(lambda: not pid_exists(pid3))


# ------------------------------------------------------------- visibilidade
def test_faixa_visivel_com_sessao_e_esconde_ao_fechar(env):
    win = env.win
    main = make_main(env)
    assert win.tab_strip.get_visible()

    win.manager.close_session(main)
    pump(0.3)
    assert not win.tab_strip.get_visible()


def test_fechar_sessao_encerra_tambem_abas(env):
    win = env.win
    main = make_main(env)
    tab, terminal = make_tab(env)
    tab_pid = terminal.pid

    win.manager.close_session(main)
    assert wait_until(lambda: len(win.panel_manager) == 0)
    assert wait_until(lambda: not pid_exists(tab_pid))
    assert wait_until(lambda: not pid_exists(main.pid))


# -------------------- limite da Etapa 2.2: split por aba fica para a 2.3
def test_split_em_aba_extra_possui_arvore_propria_independente(env):
    """Etapa 2.3: qualquer aba pode ser dividida; árvores não se misturam."""
    win = env.win
    main = make_main(env)
    tab, terminal = make_tab(env)

    # Ação de split permitida no terminal principal e na raiz da aba extra.
    assert win.can_split_session(main) is True
    assert win.can_split_session(terminal) is True

    # Divide a aba extra: workspace próprio chaveado pelo root da aba.
    before_panels = len(win._panels)
    win.split_session_vertical(terminal)
    assert wait_until(lambda: len(win._panels) == before_panels + 1)
    extra_ws = win._workspaces[tab.root_token]
    assert extra_ws.primary_token == tab.root_token
    assert extra_ws.tree.leaf_count() == 2

    # A aba âncora permanece sem split e com árvore separada.
    assert main.token not in win._workspaces
    anchor = win.tab_manager.tabs_for(main.token)[0]
    win._on_tab_selected(anchor.id)
    win.split_session_vertical(main)
    assert wait_until(lambda: len(win._panels) == before_panels + 2)
    anchor_ws = win._workspaces[main.token]
    assert anchor_ws.tree.leaf_count() == 2
    assert set(anchor_ws.tree.tokens()).isdisjoint(extra_ws.tree.tokens())
