"""Testes específicos do Split Terminal (Etapa 1).

Cobrem, com GTK/VTE e shells reais:

* split vertical (lado a lado) e horizontal (empilhado);
* três ou mais painéis e divisões aninhadas;
* alternância de foco entre painéis (classe visual + token ativo);
* comandos simultâneos em shells/PTYs/PIDs independentes;
* fechamento individual com sobrevivência dos demais;
* encerramento real dos processos (não apenas remoção de widget);
* fechamento da sessão principal limpando todos os painéis;
* desativação do split sem processos órfãos;
* encerramento da janela/app limpando tudo;
* ausência de sessões extras na sidebar / SessionManager;
* atalhos de teclado e itens de menu.

Os testes criam a janela real (sem exibi-la) e usam o laço principal do GTK
para despachar os callbacks assíncronos de spawn e encerramento.
"""

from __future__ import annotations

import os
import time
import types
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Split Terminal requer um servidor gráfico (GTK/VTE).",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from terminal.process_manager import tagged_pids  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pane_tree import HORIZONTAL, VERTICAL  # noqa: E402


# --------------------------------------------------------------------- helpers
class FakeApp:
    def __init__(self) -> None:
        self.quitted = False

    def add_window(self, _window) -> None:
        return None

    def quit(self) -> None:
        self.quitted = True


class FakeStorage:
    def save(self, _settings) -> None:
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


def wait_running(session, timeout: float = 8.0) -> bool:
    return wait_until(
        lambda: session.pid is not None and session.state == "running", timeout
    )


def live_processes(panel_manager, session) -> dict[int, int]:
    roots = {session.pid: session.start_time or 0} if session.pid else {}
    return panel_manager.process_manager.collect([session.token], roots)


def pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def all_paneds(widget) -> list[Gtk.Paned]:
    found: list[Gtk.Paned] = []

    def walk(node) -> None:
        if isinstance(node, Gtk.Paned):
            found.append(node)
        if hasattr(node, "get_children"):
            for child in node.get_children():
                walk(child)

    walk(widget)
    return found


@pytest.fixture
def env(tmp_path, monkeypatch):
    # Encerramento rápido (produção usa 2000/1000 ms).
    monkeypatch.setattr(mw, "TERMINATION_GRACE_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_KILL_WAIT_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_POLL_MS", 10)
    # Evita o diálogo modal de confirmação durante os testes.
    monkeypatch.setattr(
        mw, "confirm_close_session", lambda _parent, _session: True
    )

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    app = FakeApp()
    window = MainWindow(app, Settings(), FakeStorage(), runtime_dir)
    pump(0.05)

    yield types.SimpleNamespace(win=window, app=app, tmp=tmp_path)

    if not window._closing:
        window.close_app()
    wait_until(lambda: app.quitted, timeout=8.0)
    pump(0.2)


def make_main(env):
    session = env.win.manager.create_session()
    assert session is not None
    assert wait_running(session)
    pump(0.25)  # deixa o shell interativo estabilizar antes de enviar comandos
    return session


def make_panel(env, main_session, orientation=HORIZONTAL):
    before = len(env.win._panels)
    if orientation == HORIZONTAL:
        env.win.split_session_vertical(main_session)
    else:
        env.win.split_session_horizontal(main_session)
    assert wait_until(lambda: len(env.win._panels) == before + 1)
    token = list(env.win._panels)[-1]
    panel = env.win.panel_manager.get(token)
    assert wait_running(panel)
    pump(0.2)
    return panel


# ============================================================ 1. estrutura
def test_split_vertical_cria_paned_horizontal_lado_a_lado(env):
    main = make_main(env)
    panel = make_panel(env, main, HORIZONTAL)

    workspace = env.win._workspaces[main.token]
    paneds = all_paneds(workspace)
    assert len(paneds) == 1
    assert paneds[0].get_orientation() == Gtk.Orientation.HORIZONTAL
    assert workspace.tree.tokens() == [main.token, panel.token]
    # A camada split ficou visível e o Stack original oculto.
    assert env.win.split_stack.get_visible()
    assert not env.win.stack.get_visible()


def test_split_horizontal_cria_paned_vertical_empilhado(env):
    main = make_main(env)
    panel = make_panel(env, main, VERTICAL)

    workspace = env.win._workspaces[main.token]
    paneds = all_paneds(workspace)
    assert len(paneds) == 1
    assert paneds[0].get_orientation() == Gtk.Orientation.VERTICAL
    assert workspace.tree.tokens() == [main.token, panel.token]


def test_tres_paineis_e_divisoes_aninhadas(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    # Divide o painel recém-criado na outra orientação.
    p2 = make_panel(env, env.win.panel_manager.get(p1.token), VERTICAL)

    workspace = env.win._workspaces[main.token]
    assert workspace.tree.leaf_count() == 3
    assert workspace.tree.split_count() == 2
    orientations = {p.get_orientation() for p in all_paneds(workspace)}
    assert orientations == {
        Gtk.Orientation.HORIZONTAL,
        Gtk.Orientation.VERTICAL,
    }
    # O segundo split está aninhado dentro do primeiro.
    root = workspace.tree.root
    assert root.kind == "split"
    nested = [c for c in root.children if c.kind == "split"]
    assert len(nested) == 1
    assert [c.token for c in nested[0].children] == [p1.token, p2.token]


def test_foco_cicla_entre_paineis_e_atualiza_classe_ativa(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, env.win.panel_manager.get(p1.token), VERTICAL)
    workspace = env.win._workspaces[main.token]

    # O último painel criado começa ativo.
    assert workspace.active_token == p2.token
    frame = workspace._frames[p2.token]
    assert frame.get_style_context().has_class("pane-active")

    env.win.focus_next_panel()
    first = workspace.active_token
    assert first in (main.token, p1.token, p2.token)
    assert workspace._frames[first].get_style_context().has_class("pane-active")
    # Apenas um frame ativo por vez.
    active = [
        t for t, f in workspace._frames.items()
        if f.get_style_context().has_class("pane-active")
    ]
    assert active == [first]

    env.win.focus_previous_panel()
    assert workspace.active_token is not None
    assert workspace.active_token != first or workspace.tree.leaf_count() == 1


# ================================================== 2/3. processos e comandos
def test_comandos_simultaneos_em_shells_e_pids_independentes(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)

    # PIDs e grupos de processo distintos (cada shell é líder do seu grupo).
    assert main.pid and p1.pid and p2.pid
    assert len({main.pid, p1.pid, p2.pid}) == 3
    try:
        groups = {os.getpgid(p.pid) for p in (main, p1, p2)}
        assert len(groups) == 3
    except ProcessLookupError:
        pytest.fail("Shells deveriam estar vivos para checar o grupo")

    marker_main = env.tmp / "main.txt"
    marker_p1 = env.tmp / "p1.txt"
    marker_p2 = env.tmp / "p2.txt"
    main.terminal.feed_child(f"echo MAIN > {marker_main}\r".encode())
    p1.terminal.feed_child(f"echo P1 > {marker_p1}\r".encode())
    p2.terminal.feed_child(f"echo P2 > {marker_p2}\r".encode())

    assert wait_until(lambda: marker_main.exists() and marker_p1.exists() and marker_p2.exists())
    assert marker_main.read_text().strip() == "MAIN"
    assert marker_p1.read_text().strip() == "P1"
    assert marker_p2.read_text().strip() == "P2"


def test_rastreamento_de_filhos_por_token_e_encerramento_individual(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)

    # Coloca um processo filho (sleep) em primeiro plano em cada painel.
    p1.terminal.feed_child(b"sleep 30\r")
    p2.terminal.feed_child(b"sleep 30\r")

    def child_sleeps(session):
        procs = live_processes(env.win.panel_manager, session)
        return {pid for pid in procs if pid != session.pid}

    assert wait_until(lambda: len(child_sleeps(p1)) >= 1)
    assert wait_until(lambda: len(child_sleeps(p2)) >= 1)
    children_p1 = child_sleeps(p1)
    children_p2 = child_sleeps(p2)
    # O rastreamento por token isola os processos de cada painel.
    assert children_p1.isdisjoint(children_p2)

    # Fecha apenas o p1.
    p1_pid = p1.pid
    env.win.panel_manager.close_panel(p1.token)
    assert wait_until(lambda: p1.token not in env.win._pages)
    assert wait_until(lambda: not live_processes(env.win.panel_manager, p1))
    assert wait_until(lambda: not pid_exists(p1_pid))

    # p2 e a sessão principal continuam vivos e rastreados.
    assert live_processes(env.win.panel_manager, p2)
    assert main.pid and pid_exists(main.pid)
    # O filho do p2 sobreviveu; o do p1 morreu.
    assert child_sleeps(p2)
    assert not children_p1 & set(live_processes(env.win.panel_manager, p2))


def test_fechar_painel_mantem_outro_funcional(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)

    env.win.panel_manager.close_panel(p1.token)
    assert wait_until(lambda: p1.token not in env.win._pages)
    pump(0.3)

    # O painel restante continua aceitando e executando comandos.
    marker = env.tmp / "survivor.txt"
    p2.terminal.feed_child(f"echo OK > {marker}\r".encode())
    assert wait_until(lambda: marker.exists())
    assert marker.read_text().strip() == "OK"
    assert p2.token in env.win._pages
    assert main.token in env.win._pages


def test_fechar_sessao_principal_encerra_todos_os_paineis(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)
    pids = [main.pid, p1.pid, p2.pid]

    env.win.manager.close_session(main)

    assert wait_until(lambda: len(env.win.panel_manager) == 0)
    assert wait_until(lambda: main.token not in env.win._workspaces)
    for pid in pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid), timeout=8.0)
    # Nenhum processo remanescente com os tokens dos painéis.
    assert tagged_pids([p1.token, p2.token]) == set()


def test_desativar_split_encerra_paineis_sem_orfaos(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)
    panel_pids = [p1.pid, p2.pid]

    env.win.deactivate_split()

    assert wait_until(lambda: len(env.win.panel_manager) == 0)
    assert wait_until(lambda: not env.win.split_stack.get_visible())
    assert env.win.stack.get_visible()
    assert env.win._split_mode is False
    for pid in panel_pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid))
    # A sessão principal permanece viva.
    assert pid_exists(main.pid)
    assert main.token in env.win._pages


def test_fechar_app_encerra_sessao_e_paineis(env):
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    pids = [main.pid, p1.pid]

    env.win.close_app()
    assert wait_until(lambda: env.app.quitted)
    for pid in pids:
        assert wait_until(lambda pid=pid: not pid_exists(pid))
    assert tagged_pids([main.token, p1.token]) == set()


# ============================================== 4. integração com a sidebar
def test_paineis_nao_criam_sessoes_na_sidebar_no_manager(env):
    main = make_main(env)
    make_panel(env, main, HORIZONTAL)
    make_panel(env, main, VERTICAL)

    # Apenas a sessão principal existe no SessionManager e na sidebar.
    assert [s.token for s in env.win.manager.sessions] == [main.token]
    assert set(env.win.sidebar._items.keys()) == {main.token}
    # Já os painéis ficam no registro próprio.
    assert len(env.win.panel_manager) == 2
    assert set(env.win._panels.keys()) == set(env.win.panel_manager.all_tokens())


# ============================================================ 5. atalhos/menu
def _key_event(keyval, *, shift=True):
    state = Gdk.ModifierType.CONTROL_MASK
    if shift:
        state |= Gdk.ModifierType.SHIFT_MASK
    return types.SimpleNamespace(state=state, keyval=keyval)


def test_atalhos_de_split_sao_reconhecidos_pela_janela(env):
    main = make_main(env)

    # Ctrl+Shift+E -> split vertical (lado a lado).
    handled = env.win._on_key_press(env.win, _key_event(Gdk.KEY_e))
    assert handled is True
    assert wait_until(lambda: len(env.win._panels) == 1)
    p1 = list(env.win._panels)[0]
    workspace = env.win._workspaces[main.token]
    assert all_paneds(workspace)[0].get_orientation() == Gtk.Orientation.HORIZONTAL

    # Ctrl+Shift+O -> split horizontal no painel focado.
    handled = env.win._on_key_press(env.win, _key_event(Gdk.KEY_o))
    assert handled is True
    assert wait_until(lambda: len(env.win._panels) == 2)
    p2 = [t for t in env.win._panels if t != p1][0]
    orientations = {p.get_orientation() for p in all_paneds(workspace)}
    assert Gtk.Orientation.VERTICAL in orientations

    # Ctrl+Shift+J navega entre painéis (a ordem de leitura inclui a primária).
    workspace.focus_token(p2)
    assert env.win._active_panel_token == p2
    env.win._on_key_press(env.win, _key_event(Gdk.KEY_j))
    assert workspace.active_token in workspace.tree.tokens()

    # Ctrl+Shift+X fecha o painel atualmente focado (confirmação mockada).
    workspace.focus_token(p2)
    assert env.win.panel_manager.is_panel(p2)
    env.win._on_key_press(env.win, _key_event(Gdk.KEY_x))
    assert wait_until(lambda: p2 not in env.win._pages)
    assert wait_until(lambda: len(env.win._panels) == 1)
    assert p1 in env.win._pages


def test_menu_de_contexto_contem_acoes_de_split(env):
    main = make_main(env)
    page = env.win._pages[main.token]
    labels = [
        item.get_label()
        for item in page._menu.get_children()
        if isinstance(item, Gtk.MenuItem)
    ]
    assert any("Dividir vertical" in label for label in labels)
    assert any("Dividir horizontal" in label for label in labels)
    assert any("Fechar todos os painéis" in label for label in labels)


def test_trocar_de_sessao_com_split_e_voltar_preserva_paineis(env):
    win = env.win
    session_a = make_main(env)
    panel = make_panel(env, session_a, HORIZONTAL)
    workspace_a = win._workspaces[session_a.token]

    # Cria uma segunda sessão principal: a visão volta ao Stack, mas o
    # workspace de A (com seus painéis e processos) permanece vivo.
    session_b = win.manager.create_session()
    assert wait_running(session_b)
    pump(0.3)
    assert win.stack.get_visible()
    assert not win.split_stack.get_visible()
    assert win.manager.active is session_b
    assert panel.token in win._pages
    assert win._workspaces[session_a.token] is workspace_a

    # Volta para A: a camada split é reexibida com o mesmo workspace.
    win.manager.set_active(session_a)
    pump(0.3)
    assert win.split_stack.get_visible()
    assert not win.stack.get_visible()
    assert win.split_stack.get_visible_child() is workspace_a
    assert workspace_a.has_aux_panels()
    assert panel.token in win._pages
    assert pid_exists(panel.pid)

    # Fechar B não afeta o split de A.
    win.manager.close_session(session_b)
    pump(0.3)
    assert session_b.token not in win._pages
    assert win.split_stack.get_visible()

    # Fechar A encerra também o painel.
    panel_pid = panel.pid
    win.manager.close_session(session_a)
    assert wait_until(lambda: len(win.panel_manager) == 0)
    assert wait_until(lambda: not pid_exists(panel_pid))
