"""Testes de integração da Etapa 1 — Restaurar Workspaces.

Usam GTK/VTE reais (janela sem exibir + shells reais), como os testes de abas
e splits existentes.  Validam o ciclo completo: usar o ambiente → salvar →
fechar/reabrir → restaurar abas, splits, proporções, CWDs, agentes, nomes,
aba/painel ativos, configuração, fallback de diretório inexistente, JSON
inválido, restauração desativada, preservação do arquivo em falha e autosave
antes do fechamento limpo.
"""

from __future__ import annotations

import json
import os
import shlex
import time
import types

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Restauração de workspace requer GTK/VTE e servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.workspace import (  # noqa: E402
    PaneSpec,
    SessionSpec,
    TabSpec,
    WorkspaceSnapshot,
    WorkspaceStorage,
    workspace_to_dict,
)
from ui.pane_tree import HORIZONTAL, VERTICAL  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


# ------------------------------------------------------------------ helpers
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


def pump(seconds: float = 0.15) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def wait_until(predicate, timeout: float = 10.0) -> bool:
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


def all_terminals_running(win) -> bool:
    sessions = list(win.manager.sessions)
    if not sessions:
        return False
    if any(not (s.pid and s.state == "running") for s in sessions):
        return False
    for token in win.panel_manager.all_tokens():
        panel = win.panel_manager.get(token)
        if panel is None or not (panel.pid and panel.state == "running"):
            return False
    return True


def proc_cwd(pid: int) -> str | None:
    try:
        return os.path.realpath(f"/proc/{pid}/cwd")
    except OSError:
        return None


def cd_session(session, path) -> None:
    """Executa ``cd`` no shell real e espera o OSC 7 reportar o novo CWD."""
    session.terminal.feed_child(f"cd {shlex.quote(str(path))}\r".encode())
    assert wait_until(
        lambda: os.path.realpath(session.cwd) == os.path.realpath(str(path)),
        timeout=5.0,
    ), f"shell não mudou para {path} (cwd={session.cwd})"


@pytest.fixture
def harness(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "TERMINATION_GRACE_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_KILL_WAIT_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_POLL_MS", 10)
    monkeypatch.setattr(mw, "confirm_close_session", lambda _p, _s: True)
    windows: list[MainWindow] = []

    def make(workspace_path, settings=None, home=None):
        runtime = tmp_path / f"runtime-{len(windows)}"
        runtime.mkdir(exist_ok=True)
        win = MainWindow(
            FakeApp(),
            settings or Settings(),
            FakeStorage(),
            runtime,
            home=home,
            workspace_storage=WorkspaceStorage(workspace_path),
        )
        windows.append(win)
        pump(0.05)
        return win

    yield types.SimpleNamespace(make=make, windows=windows, tmp=tmp_path)

    for win in windows:
        if not win._closing:
            win.close_app()
    for win in windows:
        wait_until(lambda w=win: w.app.quitted, timeout=10.0)
    pump(0.2)


def close_window(win) -> None:
    if not win._closing:
        win.close_app()
    assert wait_until(lambda: win.app.quitted, timeout=10.0)
    pump(0.15)


def start_window(win) -> None:
    win.show_all()
    win.start()


def write_snapshot(path, snapshot) -> None:
    assert WorkspaceStorage(path).save(snapshot)


def simple_snapshot(name="Backend", cwd="/tmp", agent=None) -> WorkspaceSnapshot:
    return WorkspaceSnapshot(
        active_session=0,
        sessions=[
            SessionSpec(
                name=name,
                agent=agent,
                active_tab=0,
                tabs=[
                    TabSpec(
                        title=name,
                        custom_title=False,
                        active_pane=0,
                        tree=PaneSpec(kind="leaf", cwd=cwd),
                    )
                ],
            )
        ],
    )


def make_fake_agent(bin_dir, command: str) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / command
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)


# ------------------------------------------------- 1. ciclo completo
def test_restaura_workspace_completo_abas_splits_cwds_nomes_e_ativos(harness):
    tmp = harness.tmp
    workspace_path = tmp / "config" / "workspace.json"
    backend = tmp / "backend"
    backend_pane = tmp / "backend-pane"
    logs = tmp / "logs"
    logs_pane = tmp / "logs-pane"
    frontend = tmp / "frontend"
    for directory in (backend, backend_pane, logs, logs_pane, frontend):
        directory.mkdir()

    win = harness.make(workspace_path)

    # Sessão 1 (backend) com aba âncora renomeada e split vertical.
    session1 = win.manager.create_session()
    assert wait_running(session1)
    pump(0.2)
    session1.name = "Backend"
    cd_session(session1, backend)
    anchor_tab = win.tab_manager.tabs_for(session1.token)[0]
    win._on_tab_rename(anchor_tab.id, "Servidor")

    win.split_session_vertical(session1)
    assert wait_until(lambda: len(win._panels) == 1)
    pane1_token = next(iter(win._panels))
    pane1 = win.panel_manager.get(pane1_token)
    assert wait_running(pane1)
    cd_session(pane1, backend_pane)

    # Aba extra "Logs" com split horizontal e CWDs próprios.
    win.new_tab()
    assert wait_until(lambda: win.tab_manager.count(session1.token) == 2)
    tab2 = win.tab_manager.tabs_for(session1.token)[1]
    root2 = win.panel_manager.get(tab2.root_token)
    assert wait_running(root2)
    cd_session(root2, logs)
    win._on_tab_rename(tab2.id, "Logs")
    win.split_session_horizontal(root2)
    assert wait_until(lambda: len(win._panels) == 2)
    pane2 = next(
        win.panel_manager.get(t) for t in win._panels if t != pane1_token
    )
    assert wait_running(pane2)
    cd_session(pane2, logs_pane)
    pump(0.2)

    # Sessão 2 (frontend), sem split.
    session2 = win.manager.create_session()
    assert wait_running(session2)
    pump(0.15)
    session2.name = "Frontend"
    cd_session(session2, frontend)

    # Torna a aba "Logs" e o painel pane2 ativos na sessão 1; volta para a
    # sessão 1 (índice 0) para provar que a sessão ativa é restaurada e não
    # apenas a última criada.
    win._on_tab_selected(tab2.id)
    win._workspaces[tab2.root_token].focus_token(pane2.token)
    win.manager.set_active(session1)
    pump(0.2)
    ws_anchor = win._workspaces[session1.token]
    ws_tab2 = win._workspaces[tab2.root_token]
    assert ws_anchor.tree.root.orientation == HORIZONTAL
    assert ws_tab2.tree.root.orientation == VERTICAL
    # Proporções personalizadas definidas imediatamente antes de fechar.
    ws_anchor.tree.root.ratio = 0.7
    ws_tab2.tree.root.ratio = 0.35
    assert win._active_panel_token == pane2.token

    close_window(win)

    # O arquivo salvo contém o estado esperado.
    stored = WorkspaceStorage(workspace_path).load()
    assert stored is not None
    assert stored.active_session == 0
    assert [s.name for s in stored.sessions] == ["Backend", "Frontend"]
    assert stored.sessions[0].active_tab == 1
    tab_specs = stored.sessions[0].tabs
    assert [t.title for t in tab_specs] == ["Servidor", "Logs"]
    assert tab_specs[0].custom_title is True and tab_specs[1].custom_title is True
    assert tab_specs[0].tree.ratio == pytest.approx(0.7)
    assert tab_specs[0].tree.orientation == HORIZONTAL
    assert tab_specs[1].active_pane == 1
    assert tab_specs[1].tree.orientation == VERTICAL
    assert tab_specs[1].tree.ratio == pytest.approx(0.35)

    # Reabre: restauração automática + tema preservado pelas configurações.
    restored_settings = Settings(theme_name="forest")
    win2 = harness.make(workspace_path, restored_settings)
    start_window(win2)
    assert wait_until(
        lambda: len(win2.manager.sessions) == 2
        and len(win2.panel_manager) == 3
        and all_terminals_running(win2)
    ), "workspace não foi totalmente restaurado"
    pump(0.25)

    s1, s2 = win2.manager.sessions
    assert (s1.name, s2.name) == ("Backend", "Frontend")
    assert win2.settings.theme_name == "forest"
    assert win2.manager.active is s1

    tabs1 = win2.tab_manager.tabs_for(s1.token)
    assert [t.title for t in tabs1] == ["Servidor", "Logs"]
    assert tabs1[0].custom_title is True and tabs1[1].custom_title is True
    assert win2.tab_manager.active_tab_id(s1.token) == tabs1[1].id

    # Estrutura das árvores e proporções.
    new_ws_anchor = win2._workspaces[s1.token]
    new_ws_tab2 = win2._workspaces[tabs1[1].root_token]
    assert new_ws_anchor.tree.leaf_count() == 2
    assert new_ws_anchor.tree.root.orientation == HORIZONTAL
    assert new_ws_anchor.tree.root.ratio == pytest.approx(0.7)
    assert new_ws_tab2.tree.leaf_count() == 2
    assert new_ws_tab2.tree.root.orientation == VERTICAL
    assert new_ws_tab2.tree.root.ratio == pytest.approx(0.35)

    def _paned_ratio_matches(workspace, orientation, expected):
        paned = next(
            p
            for p, node in workspace._paned_nodes.values()
            if node.orientation == orientation
        )

        def _check():
            total = (
                paned.get_allocated_width()
                if orientation == "horizontal"
                else paned.get_allocated_height()
            )
            return total > 10 and abs(paned.get_position() / total - expected) < 0.05

        return wait_until(_check, timeout=3.0)

    # A proporção chega ao Gtk.Paned real da aba ativa.
    ok = _paned_ratio_matches(new_ws_tab2, "vertical", 0.35)
    if not ok:
        pg = next(p for p, n in new_ws_tab2._paned_nodes.values() if n.orientation == "vertical")
        print("DEBUG ratio", new_ws_tab2.tree.root.ratio, "pending", new_ws_tab2._ratios_pending, "src", new_ws_tab2._ratio_idle_source, "paned_nodes", list(new_ws_tab2._paned_nodes),
              "alloc", pg.get_allocated_width(), pg.get_allocated_height(),
              "pos", pg.get_position(), "mapped", pg.get_mapped(), "vis", pg.get_visible(),
              "ws", new_ws_tab2.get_mapped(), new_ws_tab2.get_allocated_width(), new_ws_tab2.get_allocated_height(),
              "splitvis", win2.split_stack.get_visible(), win2.split_stack.get_visible_child())
    assert ok
    # Painel ativo restaurado (índice 1 = segundo painel da árvore).
    assert new_ws_tab2.tree.tokens().index(new_ws_tab2.active_token) == 1
    assert win2._active_panel_token == new_ws_tab2.active_token
    assert win2.split_stack.get_visible_child() is new_ws_tab2

    # Ao trocar para a aba que não era a ativa, a proporção do workspace
    # restaurado também é aplicada ao widget recém-mapeado.
    win2._on_tab_selected(tabs1[0].id)
    pump(0.1)
    assert _paned_ratio_matches(new_ws_anchor, "horizontal", 0.7)

    # CWDs de cada terminal restaurado (propriedade da sessão e processo real).
    anchor_tokens = new_ws_anchor.tree.tokens()
    tab2_tokens = new_ws_tab2.tree.tokens()
    expected = [
        (win2._session_for_token(anchor_tokens[0], s1), backend),
        (win2._session_for_token(anchor_tokens[1], s1), backend_pane),
        (win2._session_for_token(tab2_tokens[0], s1), logs),
        (win2._session_for_token(tab2_tokens[1], s1), logs_pane),
        (s2, frontend),
    ]
    for session, target in expected:
        assert session is not None
        assert os.path.realpath(session.cwd) == os.path.realpath(target)
        assert proc_cwd(session.pid) == os.path.realpath(target)

    # Nenhuma sessão duplicada ao chamar start novamente.
    win2.start()
    win2._start_workspace()
    pump(0.2)
    assert len(win2.manager.sessions) == 2
    assert len(win2.panel_manager) == 3


# ------------------------------------------------- 2. agentes
def test_restaura_tipos_de_agente_e_reabre_cli_configurado(harness, monkeypatch):
    tmp = harness.tmp
    project = tmp / "projeto"
    project.mkdir()
    bin_dir = tmp / "fake-bin"
    make_fake_agent(bin_dir, "claude")
    make_fake_agent(bin_dir, "codex")
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")

    workspace_path = tmp / "workspace.json"
    snapshot = WorkspaceSnapshot(
        active_session=1,
        sessions=[
            SessionSpec(
                name="Claude Backend",
                agent="claude",
                active_tab=0,
                tabs=[
                    TabSpec(
                        title="Claude Backend",
                        tree=PaneSpec(kind="leaf", cwd=str(project)),
                    )
                ],
            ),
            SessionSpec(
                name="Codex Backend",
                agent="codex",
                active_tab=0,
                tabs=[
                    TabSpec(
                        title="Codex Backend",
                        tree=PaneSpec(kind="leaf", cwd=str(project)),
                    )
                ],
            ),
        ],
    )
    write_snapshot(workspace_path, snapshot)

    win = harness.make(workspace_path)
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 2 and all_terminals_running(win)
    ), "sessões de agente não foram restauradas"
    pump(0.2)

    claude_session, codex_session = win.manager.sessions
    assert claude_session.agent_spec.id == "claude"
    assert codex_session.agent_spec.id == "codex"
    assert claude_session.name == "Claude Backend"
    assert codex_session.name == "Codex Backend"
    assert claude_session.cwd == str(project)
    assert codex_session.cwd == str(project)
    # O runtime recebeu as duas sessões e preparou o CLI real de cada agente
    # (o TerminalSession envia esse comando ao shell após o spawn).
    runtime_entries = win.agent_runtime._sessions
    claude_entry = runtime_entries[claude_session.token]
    codex_entry = runtime_entries[codex_session.token]
    assert claude_entry.spec.id == "claude"
    assert codex_entry.spec.id == "codex"
    assert claude_entry.prepared.command.startswith("claude --settings ")
    assert codex_entry.prepared.command == "codex"
    assert win._last_restore_warnings == []


def test_agente_indisponivel_abre_terminal_comum_e_avisa(harness, monkeypatch):
    tmp = harness.tmp
    workspace_path = tmp / "workspace.json"
    write_snapshot(
        workspace_path,
        simple_snapshot(name="Backend", cwd=str(tmp), agent="claude"),
    )
    monkeypatch.setattr(mw.AgentRuntime, "is_installed", lambda self, spec: False)

    win = harness.make(workspace_path)
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 1 and all_terminals_running(win)
    )
    pump(0.15)

    session = win.manager.sessions[0]
    assert session.agent_spec is None
    assert session.name == "Backend"
    assert session.cwd == str(tmp)
    assert any(
        "Claude Code" in warning and "não está instalado" in warning
        for warning in win._last_restore_warnings
    )
    assert win._restore_warning_dialog is not None
    assert win._restore_warning_dialog.get_visible()


# ------------------------------------------------- 3. diretório inexistente
def test_diretorio_inexistente_usa_home_e_informa_usuario(harness):
    tmp = harness.tmp
    missing = tmp / "diretorio-que-nao-existe"
    workspace_path = tmp / "workspace.json"
    write_snapshot(workspace_path, simple_snapshot(cwd=str(missing)))

    home = tmp / "home-seguro"
    home.mkdir()
    win = harness.make(workspace_path, home=str(home))
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 1 and all_terminals_running(win)
    )
    pump(0.15)

    session = win.manager.sessions[0]
    assert session.cwd == str(home)
    assert proc_cwd(session.pid) == os.path.realpath(home)
    assert any(str(missing) in msg for msg in win._last_restore_warnings)
    assert win._restore_warning_dialog is not None
    assert win._restore_warning_dialog.get_visible()


# ------------------------------------------------- 4. JSON inválido
@pytest.mark.parametrize(
    "payload",
    [
        "{isto nao e json",
        "[]",
        json.dumps({"version": 1, "sessions": [{"tabs": [{"tree": {"kind": "split"}}]}]}),
        json.dumps({"version": 999, "sessions": []}),
    ],
)
def test_workspace_invalido_abre_sessao_padrao_sem_quebrar(harness, payload):
    tmp = harness.tmp
    workspace_path = tmp / "workspace.json"
    workspace_path.write_text(payload, encoding="utf-8")
    win = harness.make(workspace_path)
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 1 and all_terminals_running(win)
    )
    pump(0.15)
    assert win.manager.sessions[0].name.startswith("Terminal ")
    assert win._last_restore_warnings == []


# ------------------------------------------------- 5. ativar/desativar
def test_desativar_restauracao_abre_apenas_uma_sessao_nova(harness):
    tmp = harness.tmp
    workspace_path = tmp / "workspace.json"
    snapshot = simple_snapshot(name="Backend", cwd=str(tmp))
    snapshot.sessions.append(
        SessionSpec(
            name="Frontend",
            agent=None,
            tabs=[TabSpec(title="Frontend", tree=PaneSpec(kind="leaf", cwd=str(tmp)))],
        )
    )
    write_snapshot(workspace_path, snapshot)

    win = harness.make(workspace_path, Settings(restore_workspace=False))
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 1 and all_terminals_running(win)
    )
    pump(0.2)
    assert len(win.manager.sessions) == 1
    assert win.manager.sessions[0].name.startswith("Terminal ")
    assert len(win.tab_manager.tabs_for(win.manager.sessions[0].token)) == 1
    assert win._restore_warning_dialog is None


# ------------------------------------------------- 6. falha preserva arquivo
def test_falha_na_restauracao_preserva_workspace_anterior(harness, monkeypatch):
    tmp = harness.tmp
    workspace_path = tmp / "workspace.json"
    snapshot = simple_snapshot(name="Backend", cwd=str(tmp))
    snapshot.sessions.append(
        SessionSpec(
            name="Frontend",
            agent=None,
            tabs=[TabSpec(title="Frontend", tree=PaneSpec(kind="leaf", cwd=str(tmp)))],
        )
    )
    write_snapshot(workspace_path, snapshot)
    before = workspace_path.read_text(encoding="utf-8")

    original = MainWindow._restore_tab_tree

    def boom(self, session, tab, tab_spec, warnings):
        raise RuntimeError("falha simulada durante restauração")

    monkeypatch.setattr(MainWindow, "_restore_tab_tree", boom)

    win = harness.make(workspace_path)
    start_window(win)
    assert wait_until(
        lambda: len(win.manager.sessions) == 1
        and win.manager.sessions[0].name.startswith("Terminal ")
        and all_terminals_running(win)
    ), "fallback após falha de restauração não abriu sessão padrão"
    assert win._workspace_save_enabled is False
    close_window(win)

    # O arquivo anterior permanece byte a byte intacto.
    assert workspace_path.read_text(encoding="utf-8") == before
    monkeypatch.setattr(MainWindow, "_restore_tab_tree", original)


# ------------------------------------------------- 7. autosave / encerramento inesperado
def test_autosave_persiste_antes_de_fechamento_limpo(harness, monkeypatch):
    tmp = harness.tmp
    monkeypatch.setattr(mw, "WORKSPACE_SAVE_DEBOUNCE_MS", 50)
    workspace_path = tmp / "workspace.json"
    win = harness.make(workspace_path)
    session = win.manager.create_session()
    assert wait_running(session)
    pump(0.1)
    session.name = "Backend"
    win._on_tab_rename(
        win.tab_manager.tabs_for(session.token)[0].id, "Principal"
    )
    win._schedule_workspace_save()

    # Mesmo sem close_app(), o estado já está no disco (simula encerramento
    # inesperado/queda do processo após o debounce).
    def _saved_state():
        stored = WorkspaceStorage(workspace_path).load()
        return (
            stored
            if stored is not None
            and [s.name for s in stored.sessions] == ["Backend"]
            and stored.sessions[0].tabs[0].title == "Principal"
            else None
        )

    assert wait_until(lambda: _saved_state() is not None, timeout=3.0)
    stored = _saved_state()
    assert stored.sessions[0].tabs[0].custom_title is True
    # Não sobrou arquivo temporário da gravação atômica.
    assert not [
        p for p in workspace_path.parent.iterdir() if p.name.startswith(".workspace-")
    ]

    # Um workspace vindo desse snapshot restaura normalmente.
    win2 = harness.make(workspace_path)
    start_window(win2)
    assert wait_until(
        lambda: len(win2.manager.sessions) == 1
        and all_terminals_running(win2)
        and win2.tab_manager.tabs_for(win2.manager.sessions[0].token)[0].title
        == "Principal"
    )


# ------------------------------------------------- 8. preferência na UI
def test_preferencia_restauracao_na_ui_persiste_ao_aplicar(harness, monkeypatch):
    from ui import preferences as preferences_ui

    win = harness.make(harness.tmp / "workspace.json")
    win.settings.restore_workspace = False
    calls: list[tuple[str, object]] = []
    monkeypatch.setattr(
        preferences_ui,
        "set_setting",
        lambda key, value: calls.append((key, value)) or True,
    )

    def fake_run(dialog):
        switches = []
        buttons = []

        def collect(widget):
            if isinstance(widget, Gtk.Switch):
                switches.append(widget)
            elif isinstance(widget, Gtk.Button):
                buttons.append(widget)
            if isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    collect(child)

        collect(dialog)
        restore_switch = switches[-1]
        assert restore_switch.get_active() is False
        restore_switch.set_active(True)
        apply_button = next(b for b in buttons if b.get_label() == "Aplicar")
        apply_button.clicked()
        return Gtk.ResponseType.CLOSE

    monkeypatch.setattr(preferences_ui.Gtk.Dialog, "run", fake_run)
    preferences_ui.show_preferences(win)
    pump(0.1)

    assert win.settings.restore_workspace is True
    assert ("restore_workspace", True) in calls
    assert ("confirm_terminal_deletion", True) in calls
