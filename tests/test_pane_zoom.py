"""Testes do Zoom de Painéis (TermSwarm 1.1 — Etapa 4A).

O zoom é uma alteração temporária de *apresentação*: o painel escolhido ocupa
toda a área da aba enquanto os demais ficam apenas ocultos.  Estes testes
usam GTK3/VTE e shells reais (como os demais testes de split) e cobrem:

* ativar zoom no painel focado e restaurar a divisão;
* preservar árvore, proporções, frames, páginas, terminais, PIDs e conteúdo;
* zoom independente por aba interna;
* fechar o painel maximizado (com e sem colapso da divisão);
* criar divisão enquanto o zoom está ativo;
* alternar zoom/restauro repetidamente;
* painel único (comando inerte);
* atalho Ctrl+Shift+M e Command Palette (comandos contextuais);
* compatibilidade com restauração de Workspaces;
* limpeza do estado temporário (stage, refs e foco).
"""

from __future__ import annotations

import json
import os
import time
import types

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Zoom de painéis requer GTK/VTE e um servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.workspace import WorkspaceStorage  # noqa: E402
import ui.main_window as mw  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.pane_tree import HORIZONTAL, VERTICAL  # noqa: E402
from ui.shortcut_registry import (  # noqa: E402
    SHORTCUTS,
    available_commands,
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
        lambda: session is not None and session.pid and session.state == "running",
        timeout,
    )


def key_event(keyval, *, ctrl=True, shift=True, alt=False):
    state = 0
    if ctrl:
        state |= Gdk.ModifierType.CONTROL_MASK
    if shift:
        state |= Gdk.ModifierType.SHIFT_MASK
    if alt:
        state |= Gdk.ModifierType.MOD1_MASK
    return types.SimpleNamespace(state=state, keyval=keyval)


def stage_buttons(widget) -> list[Gtk.Button]:
    found: list[Gtk.Button] = []

    def walk(node) -> None:
        if isinstance(node, Gtk.Button):
            found.append(node)
        if hasattr(node, "get_children"):
            for child in node.get_children():
                walk(child)

    walk(widget)
    return found


def zoom_stages(workspace) -> list[Gtk.Widget]:
    return [
        child
        for child in workspace.get_children()
        if child.get_style_context().has_class("pane-zoom-stage")
    ]


def all_labels(widget) -> list[str]:
    labels: list[str] = []
    if isinstance(widget, Gtk.Label):
        labels.append(widget.get_text())
    for child in getattr(widget, "get_children", lambda: [])():
        labels.extend(all_labels(child))
    return labels


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "TERMINATION_GRACE_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_KILL_WAIT_MS", 60)
    monkeypatch.setattr(mw, "TERMINATION_POLL_MS", 10)
    monkeypatch.setattr(mw, "confirm_close_session", lambda _p, _s: True)

    windows: list[MainWindow] = []
    apps: list[FakeApp] = []

    def make_window(workspace_storage=None) -> MainWindow:
        runtime_dir = tmp_path / f"runtime-{len(windows)}"
        runtime_dir.mkdir(exist_ok=True)
        app = FakeApp()
        apps.append(app)
        window = MainWindow(
            app,
            Settings(),
            FakeStorage(),
            runtime_dir,
            workspace_storage=workspace_storage,
        )
        windows.append(window)
        pump(0.05)
        return window

    win = make_window()
    yield types.SimpleNamespace(
        win=win,
        make_window=make_window,
        windows=windows,
        tmp=tmp_path,
    )

    for window in windows:
        if not window._closing:
            window.close_app()
    for app in apps:
        wait_until(lambda a=app: a.quitted, timeout=10.0)
    pump(0.2)


def make_main(env, window=None):
    win = window or env.win
    session = win.manager.create_session()
    assert session is not None
    assert wait_running(session)
    pump(0.25)
    return session


def make_panel(env, main_session, orientation=HORIZONTAL, window=None):
    win = window or env.win
    before = len(win._panels)
    if orientation == HORIZONTAL:
        win.split_session_vertical(main_session)
    else:
        win.split_session_horizontal(main_session)
    assert wait_until(lambda: len(win._panels) == before + 1)
    token = list(win._panels)[-1]
    panel = win.panel_manager.get(token)
    assert wait_running(panel)
    pump(0.2)
    return panel


def two_pane_workspace(env):
    """Sessão principal + 1 painel; retorna (main, panel, workspace)."""
    main = make_main(env)
    panel = make_panel(env, main, HORIZONTAL)
    workspace = env.win._workspaces[main.token]
    return main, panel, workspace


# ============================================ 1. ativar zoom no painel focado
def test_zoom_ativo_no_painel_focado_oculta_demais_e_mostra_indicador(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)

    # O painel recém-criado é o ativo/focado.
    assert workspace.active_token == panel.token
    assert win.toggle_pane_zoom() is True

    assert workspace.is_zoomed()
    assert workspace.zoomed_token == panel.token
    assert workspace in win.split_stack.get_children()
    # A stage temporária existe e o paned original foi apenas ocultado.
    assert zoom_stages(workspace) == [workspace._zoom_stage]
    assert workspace._zoom_stage.get_visible()
    assert not workspace._normal_root.get_visible()
    # A página do painel ampliado foi reparentada para o host do zoom.
    page = win._pages[panel.token]
    assert page.get_parent() is workspace._zoom_host
    # A página do painel oculto continua viva e no frame original.
    hidden_page = win._pages[main.token]
    assert hidden_page is not page
    assert hidden_page.get_parent() is not workspace._zoom_host
    assert main.token in workspace.tree.tokens()

    labels = all_labels(workspace._zoom_stage)
    assert any("Painel maximizado" in text for text in labels if text)
    restore_buttons = [
        b for b in stage_buttons(workspace._zoom_stage)
        if "Restaurar" in (b.get_label() or "")
    ]
    assert len(restore_buttons) == 1


def test_zoom_no_painel_primario_tambem_funciona(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)

    # Foca/amplia a raiz primária (cujo frame empacota a página diretamente).
    workspace.focus_token(main.token)
    assert win.zoom_active_pane() is True
    assert workspace.zoomed_token == main.token
    assert win._pages[main.token].get_parent() is workspace._zoom_host

    assert win.restore_pane_zoom() is True
    assert not workspace.is_zoomed()
    assert win._pages[main.token].get_parent() is workspace._frames[main.token]


# ============================================ 2. restaurar divisão original
def test_restaurar_devolve_paginas_aos_frames_e_mostra_divisao(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    frames_before = dict(workspace._frames)

    win.toggle_pane_zoom()
    assert workspace.is_zoomed()
    win.toggle_pane_zoom()

    assert not workspace.is_zoomed()
    assert workspace.zoomed_token is None
    assert workspace._zoom_stage is None
    assert workspace._zoom_host is None
    assert zoom_stages(workspace) == []
    assert workspace._normal_root.get_visible()
    # Mesmos frames (nenhum rebuild ocorre no zoom/restauro simples).
    assert workspace._frames == frames_before
    # Páginas de volta aos lugares originais.
    assert win._pages[panel.token].get_parent() is frames_before[panel.token].get_children()[0]
    assert win._pages[main.token].get_parent() is frames_before[main.token]


def test_botao_visual_restaura_paineis(env):
    win = env.win
    _main, _panel, workspace = two_pane_workspace(env)
    win.toggle_pane_zoom()
    button = next(
        b for b in stage_buttons(workspace._zoom_stage)
        if "Restaurar" in (b.get_label() or "")
    )
    button.emit("clicked")
    pump(0.1)
    assert not workspace.is_zoomed()
    assert zoom_stages(workspace) == []


# ================================== 3. preservar proporções dos divisores
def test_proporcoes_da_arvore_permanecem_inalteradas_com_zoom(env):
    win = env.win
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, win.panel_manager.get(p1.token), VERTICAL)
    workspace = win._workspaces[main.token]

    # Proporções distintas em cada split da árvore.
    root_split = workspace.tree.root
    inner_split = next(c for c in root_split.children if c.kind == "split")
    root_split.ratio = 0.37
    inner_split.ratio = 0.61
    snapshot = [
        (node.nid, node.orientation, round(node.ratio, 6))
        for node in [root_split, inner_split]
    ]

    for _ in range(5):
        win.toggle_pane_zoom()
        win.toggle_pane_zoom()

    after = [
        (node.nid, node.orientation, round(node.ratio, 6))
        for node in [workspace.tree.root,
                     next(c for c in workspace.tree.root.children if c.kind == "split")]
    ]
    assert after == snapshot


def test_posicao_real_dos_paneds_preservada_apos_zoom(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    win.show_all()
    win.resize(1200, 800)
    pump(0.6)

    paned = next(iter(workspace._paned_nodes.values()))[0]
    # Define uma posição explícita e espera o Gtk.Paned alocar.
    workspace.tree.root.ratio = 0.42
    workspace.apply_ratios()
    assert wait_until(lambda: paned.get_allocated_width() > 100)
    pump(0.4)
    target = int(paned.get_allocated_width() * 0.42)
    paned.set_position(target)
    pump(0.2)
    position_before = paned.get_position()
    assert abs(position_before - target) <= 4

    win.toggle_pane_zoom()
    pump(0.25)
    win.toggle_pane_zoom()
    pump(0.4)

    assert paned.get_position() == position_before
    # A proporção do modelo continua consistente.
    assert abs(workspace.tree.root.ratio - 0.42) < 0.05


# ================================== 4. preservar referências dos painéis
def test_referencias_de_arvore_frames_e_paginas_preservadas(env):
    win = env.win
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, main, VERTICAL)
    workspace = win._workspaces[main.token]

    tokens_before = workspace.tree.tokens()
    pages_before = {t: win._pages[t] for t in tokens_before}
    frames_before = dict(workspace._frames)
    nodes_before = dict(workspace._paned_nodes)
    tree_root_before = workspace.tree.root

    win.toggle_pane_zoom()
    win.toggle_pane_zoom()

    assert workspace.tree.tokens() == tokens_before
    assert workspace.tree.root is tree_root_before
    assert {t: win._pages[t] for t in tokens_before} == pages_before
    assert workspace._frames == frames_before
    assert workspace._paned_nodes == nodes_before
    for token in tokens_before:
        assert win._pages[token].get_parent() is not None


# ============================ 5. preservar sessões, terminais e conteúdo
def test_sessoes_pids_e_conteudo_dos_terminais_preservados(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    main_session = win.manager.active
    panel_session = win.panel_manager.get(panel.token)
    main_terminal = main_session.terminal
    panel_terminal = panel_session.terminal
    pids = {main_session.pid, panel_session.pid}

    win.toggle_pane_zoom()
    assert workspace.zoomed_token == panel.token
    # O terminal ampliado continua sendo o mesmo objeto/PID.
    assert win._pages[panel.token].terminal is panel_terminal
    assert panel_session.pid in pids

    marker = env.tmp / "zoom-content.txt"
    panel_terminal.feed_child(f"echo ZOOM_OK > {marker}\r".encode())
    assert wait_until(lambda: marker.exists())
    assert marker.read_text().strip() == "ZOOM_OK"

    win.toggle_pane_zoom()
    pump(0.2)
    # Após restaurar, o mesmo terminal ainda responde.
    marker2 = env.tmp / "zoom-restored.txt"
    panel_terminal.feed_child(f"echo RESTORED > {marker2}\r".encode())
    assert wait_until(lambda: marker2.exists())
    assert marker2.read_text().strip() == "RESTORED"
    assert main_session.pid and panel_session.pid
    assert {main_session.pid, panel_session.pid} == pids
    assert main_terminal is win._pages[main.token].terminal


# ============================================ 6. zoom independente por aba
def test_zoom_pertence_a_aba_e_nao_vaza_para_outra(env):
    win = env.win
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    ws1 = win._workspaces[main.token]
    anchor_tab = win.tab_manager.active_tab(main.token)

    # Zoom na aba âncora.
    assert win.toggle_pane_zoom() is True
    assert ws1.is_zoomed()

    # Cria uma aba extra com split próprio.
    win.new_tab()
    assert wait_until(lambda: win.tab_manager.count(main.token) == 2)
    tab2 = win.tab_manager.active_tab(main.token)
    root2 = win.panel_manager.get(tab2.root_token)
    assert wait_running(root2)
    p2 = make_panel(env, root2, HORIZONTAL)
    ws2 = win._workspaces[tab2.root_token]

    # A aba nova não herda o zoom.
    assert ws2 is not ws1
    assert not ws2.is_zoomed()
    assert ws2._zoom_stage is None
    assert ws1.zoomed_token == p1.token

    # Volta para a aba âncora: zoom ainda lá, apresentado corretamente.
    win._on_tab_selected(anchor_tab.id)
    pump(0.2)
    assert win.split_stack.get_visible_child() is ws1
    assert ws1.is_zoomed()
    assert ws1._zoom_stage.get_visible()
    assert not ws1._normal_root.get_visible()
    assert win._pages[p1.token].get_parent() is ws1._zoom_host

    # Vai para a aba 2: layout normal dela, sem página da aba 1.
    win._on_tab_selected(tab2.id)
    pump(0.2)
    assert win.split_stack.get_visible_child() is ws2
    assert not ws2.is_zoomed()
    assert win._pages[p2.token].get_parent() is not ws1._zoom_host

    # Retorna de novo e restaura: tudo no lugar.
    win._on_tab_selected(anchor_tab.id)
    pump(0.2)
    win.restore_pane_zoom()
    assert not ws1.is_zoomed()
    assert ws1._normal_root.get_visible()


# ============================================ 7. fechar o painel maximizado
def test_fechar_painel_maximizado_com_3_paineis_limpa_zoom(env):
    win = env.win
    main = make_main(env)
    p1 = make_panel(env, main, HORIZONTAL)
    p2 = make_panel(env, win.panel_manager.get(p1.token), VERTICAL)
    workspace = win._workspaces[main.token]

    # Amplia p1 (que tem p2 como irmão dentro do split aninhado).
    workspace.focus_token(p1.token)
    win.zoom_active_pane()
    assert workspace.zoomed_token == p1.token

    win.panel_manager.close_panel(p1.token)
    assert wait_until(lambda: p1.token not in win._pages)
    pump(0.3)

    # Zoom descartado, stage removida e árvore colapsada para main + p2.
    assert workspace.zoomed_token is None
    assert workspace._zoom_stage is None
    assert zoom_stages(workspace) == []
    assert workspace.tree.tokens() == [main.token, p2.token]
    assert win._active_panel_token in (main.token, p2.token)

    # O sobrevivente continua funcional.
    marker = env.tmp / "after-close-zoom.txt"
    p2.terminal.feed_child(f"echo ALIVE > {marker}\r".encode())
    assert wait_until(lambda: marker.exists())
    assert marker.read_text().strip() == "ALIVE"


def test_fechar_unico_painel_auxiliar_zoomado_colapsa_workspace(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    win.toggle_pane_zoom()
    assert workspace.is_zoomed()

    win.panel_manager.close_panel(panel.token)
    assert wait_until(lambda: panel.token not in win._pages)
    pump(0.3)

    # O workspace de split foi destruído junto com o zoom; a stack global volta.
    assert main.token not in win._workspaces
    assert win._active_workspace() is None
    assert win.stack.get_visible()
    assert not win.split_stack.get_visible()
    assert all(
        not child.get_style_context().has_class("pane-zoom-stage")
        for child in win.split_stack.get_children()
    )

    # A interface continua utilizável: nova divisão funciona.
    new_panel = make_panel(env, main, HORIZONTAL)
    assert win._workspaces[main.token].tree.leaf_count() == 2
    assert new_panel.token in win._pages


# ============================ 8. criar divisão com zoom ativo restaura antes
def test_dividir_enquanto_zoom_ativo_restaura_e_preserva_arvore(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    win.toggle_pane_zoom()
    assert workspace.is_zoomed()

    # O painel ativo é o ampliado (panel); dividir nele.
    win.split_focused_vertical()
    assert wait_until(lambda: len(win._panels) == 2)
    pump(0.2)

    assert not workspace.is_zoomed()
    assert workspace.zoomed_token is None
    assert zoom_stages(workspace) == []
    assert workspace.tree.leaf_count() == 3
    # O painel ampliado original continua na árvore, com o novo irmão.
    assert panel.token in workspace.tree.tokens()
    new_token = next(t for t in win._panels if t != panel.token)
    assert workspace.tree.contains(new_token)
    # O novo painel nasceu na árvore original, não numa stage.
    assert win._pages[new_token].get_parent() is not workspace._zoom_host


# ================================== 9. alternar zoom/restauro repetidamente
def test_toggle_repetido_nao_duplica_stage_nem_corrompe_arvore(env):
    win = env.win
    main = make_main(env)
    make_panel(env, main, HORIZONTAL)
    make_panel(env, main, VERTICAL)
    workspace = win._workspaces[main.token]
    tokens = list(workspace.tree.tokens())
    ratios = [n.ratio for n in workspace.tree.leaves()]

    zoomed_seen = 0
    for i in range(12):
        result = win.toggle_pane_zoom()
        if i % 2 == 0:
            assert result is True
            assert workspace.is_zoomed()
            assert len(zoom_stages(workspace)) == 1
            assert workspace._zoom_host is not None
            # A cada zoom, exatamente uma página está no host temporário.
            hosted = [
                p for p in win._pages.values()
                if p.get_parent() is workspace._zoom_host
            ]
            assert len(hosted) == 1
            zoomed_seen += 1
        else:
            assert result is False
            assert not workspace.is_zoomed()
            assert zoom_stages(workspace) == []
            assert workspace._zoom_host is None

    assert zoomed_seen == 6
    assert workspace.tree.tokens() == tokens
    assert [n.ratio for n in workspace.tree.leaves()] == ratios
    # Após o ciclo final (restaurado), cada página voltou ao seu contêiner
    # original dentro da árvore de widgets normal.
    assert workspace._zoom_host is None
    for token in tokens:
        page = win._pages[token]
        frame = workspace._frames[token]
        if token == workspace.primary_token:
            assert page.get_parent() is frame
        else:
            assert page.get_parent() is frame.get_children()[0]


# ============================================ 10. comportamento painel único
def test_zoom_em_painel_unico_e_inerte(env):
    win = env.win
    main = make_main(env)

    assert win._active_workspace() is None
    assert win.toggle_pane_zoom() is False
    assert win.zoom_active_pane() is False
    assert win.restore_pane_zoom() is False
    assert main.token not in win._workspaces
    assert win.stack.get_visible()
    assert not win.split_stack.get_visible()

    # Com uma janela sem sessão ativa, o toggle também é inerte.
    empty_window = env.make_window()
    assert empty_window.toggle_pane_zoom() is False


# ============================================ 11. integração com atalhos
def test_atalho_ctrl_shift_m_faz_toggle_e_nao_ha_conflito(env):
    win = env.win
    _main, _panel, workspace = two_pane_workspace(env)

    # Nenhuma outra entrada de atalho registrada usa Ctrl+Shift+M.
    conflicts = []
    for entry in SHORTCUTS:
        for combo in entry.combos:
            if (
                combo.ctrl
                and combo.shift
                and combo.keyvals
                and Gdk.KEY_m in combo.keyvals
                and entry.id != "pane.maximize"
            ):
                conflicts.append(entry.id)
    assert conflicts == []

    handled = win._on_key_press(win, key_event(Gdk.KEY_m))
    assert handled is True
    assert workspace.is_zoomed()

    handled = win._on_key_press(win, key_event(Gdk.KEY_M))
    assert handled is True
    assert not workspace.is_zoomed()

    # Sem split, o atalho continua consumido (atalho global) mas sem efeito.
    win.deactivate_split()
    assert wait_until(lambda: not win._panels)
    pump(0.2)
    handled = win._on_key_press(win, key_event(Gdk.KEY_m))
    assert handled is True
    assert win._active_workspace() is None


def test_combo_registrado_exibe_ctrl_shift_m():
    entry = get_command("pane.maximize")
    assert entry is not None
    assert entry.display_shortcut == "Ctrl+Shift+M"
    restore = get_command("pane.zoom_restore")
    assert restore is not None
    assert restore.action == "pane.zoom_restore"


# ================================== 12. integração com Command Palette
def test_comandos_da_palette_aparecem_conforme_estado_do_zoom(env):
    win = env.win
    _main, _panel, workspace = two_pane_workspace(env)

    ids_normal = {e.id for e in available_commands(win)}
    assert "pane.maximize" in ids_normal
    assert "pane.zoom_restore" not in ids_normal

    found = search_commands("Maximizar painel", context=win)
    assert any(e.id == "pane.maximize" for e in found)
    assert not any(e.id == "pane.zoom_restore" for e in found)

    win.zoom_active_pane()
    ids_zoomed = {e.id for e in available_commands(win)}
    assert "pane.maximize" not in ids_zoomed
    assert "pane.zoom_restore" in ids_zoomed
    found_restore = search_commands("Restaurar painéis", context=win)
    assert [e.id for e in found_restore if e.id == "pane.zoom_restore"]

    win.restore_pane_zoom()
    ids_restored = {e.id for e in available_commands(win)}
    assert "pane.maximize" in ids_restored
    assert "pane.zoom_restore" not in ids_restored


def test_execucao_pela_palette_maximiza_e_restaura(env):
    win = env.win
    _main, _panel, workspace = two_pane_workspace(env)
    win.show_all()

    win.open_command_palette()
    pump(0.1)
    win.command_palette.apply_filter("Maximizar painel")
    assert win.command_palette.selected_entry.id == "pane.maximize"
    win.command_palette.execute_selected()
    pump(0.25)
    assert workspace.is_zoomed()
    assert not win._palette_open

    win.open_command_palette()
    pump(0.1)
    win.command_palette.apply_filter("Restaurar painéis")
    assert win.command_palette.selected_entry.id == "pane.zoom_restore"
    win.command_palette.execute_selected()
    pump(0.25)
    assert not workspace.is_zoomed()
    assert not win._palette_open

    # Dispatch direto das actions (caminho dos callbacks da palette).
    assert win._dispatch_palette_command("pane.maximize", None) is True
    assert workspace.is_zoomed()
    assert win._dispatch_palette_command("pane.zoom_restore", None) is True
    assert not workspace.is_zoomed()


def test_menu_contextual_reflete_estado_do_zoom(env):
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    page = win._pages[panel.token]

    assert win.pane_zoom_state_for(panel) == "zoomable"
    # Simula a atualização feita no popup do menu.
    state = win.pane_zoom_state_for(panel)
    page._zoom_item.set_visible(state == "zoomable")
    page._zoom_restore_item.set_visible(state == "zoomed")
    assert page._zoom_item.get_visible()
    assert not page._zoom_restore_item.get_visible()

    win.zoom_pane_for_session(panel)
    assert workspace.is_zoomed()
    assert win.pane_zoom_state_for(panel) == "zoomed"
    state = win.pane_zoom_state_for(panel)
    page._zoom_item.set_visible(state == "zoomable")
    page._zoom_restore_item.set_visible(state == "zoomed")
    assert not page._zoom_item.get_visible()
    assert page._zoom_restore_item.get_visible()

    # Item de restaurar do menu aciona o callback da janela.
    win.restore_pane_zoom()
    assert win.pane_zoom_state_for(main) == "zoomable"


# ================================== 13. compatibilidade com Workspaces
def test_zoom_nao_corrompe_restauracao_de_workspace(env):
    workspace_path = env.tmp / "config" / "workspace.json"
    storage = WorkspaceStorage(workspace_path)

    win1 = env.make_window(workspace_storage=storage)
    main = make_main(env, window=win1)
    panel = make_panel(env, main, HORIZONTAL, window=win1)
    ws1 = win1._workspaces[main.token]
    ws1.tree.root.ratio = 0.31
    # Zoom ativo no momento de salvar: a estrutura salva é a original.
    win1.toggle_pane_zoom()
    assert ws1.is_zoomed()
    assert win1._save_workspace_now() is True

    data = json.loads(workspace_path.read_text(encoding="utf-8"))
    tree = data["sessions"][0]["tabs"][0]["tree"]
    assert tree["kind"] == "split"
    assert len(tree["children"]) == 2
    assert abs(tree["ratio"] - 0.31) < 0.001
    # Nenhum campo de zoom é persistido.
    raw = workspace_path.read_text(encoding="utf-8")
    assert "zoom" not in raw.lower()

    # Fecha a primeira janela e abre uma segunda com o mesmo arquivo.
    win1.close_app()
    assert wait_until(lambda: win1.app.quitted)
    pump(0.2)

    win2 = env.make_window(workspace_storage=storage)
    win2.show_all()
    win2.start()
    assert wait_until(lambda: len(win2.manager.sessions) == 1)
    restored_session = win2.manager.sessions[0]
    assert wait_until(lambda: restored_session.token in win2._workspaces)
    ws2 = win2._workspaces[restored_session.token]
    assert ws2.tree.leaf_count() == 2
    assert ws2.zoomed_token is None
    assert ws2._zoom_stage is None
    assert zoom_stages(ws2) == []
    assert abs(ws2.tree.root.ratio - 0.31) < 0.01
    assert win2._active_workspace() is ws2
    # O zoom continua funcionando normalmente após restaurar.
    assert win2.toggle_pane_zoom() is True
    assert ws2.is_zoomed()
    win2.toggle_pane_zoom()
    assert not ws2.is_zoomed()
    # O painel restaurado tem shell real.
    restored_panel_token = next(
        t for t in ws2.tree.tokens() if t != restored_session.token
    )
    restored_panel = win2.panel_manager.get(restored_panel_token)
    assert wait_running(restored_panel)


# ================================== 14. limpeza de estados temporários
def test_fechar_app_com_zoom_ativo_encerra_limpo(env):
    win = env.win
    main = make_main(env)
    panel = make_panel(env, main, HORIZONTAL)
    workspace = win._workspaces[main.token]
    win.toggle_pane_zoom()
    assert workspace.is_zoomed()

    # Fechar a janela inteira com zoom ativo completa o shutdown sem travar
    # (a fixture também validaria o encerramento dos processos no teardown).
    win.close_app()
    assert wait_until(lambda: win.app.quitted, timeout=10.0)
    assert wait_until(lambda: win._shutdown_finished, timeout=10.0)
    pump(0.2)
    assert win._closing


def test_fechar_aba_inteira_com_zoom_descarta_workspace(env):
    win = env.win
    main = make_main(env)
    anchor_tab = win.tab_manager.active_tab(main.token)

    # Aba extra com split e zoom ativo.
    win.new_tab()
    assert wait_until(lambda: win.tab_manager.count(main.token) == 2)
    extra_tab = win.tab_manager.active_tab(main.token)
    root_session = win.panel_manager.get(extra_tab.root_token)
    assert wait_running(root_session)
    panel = make_panel(env, root_session, HORIZONTAL)
    workspace = win._workspaces[extra_tab.root_token]
    win.zoom_pane_for_session(panel)
    assert workspace.is_zoomed()

    # Fecha a aba inteira (mesmo caminho do botão/atalho, sem diálogo).
    win._perform_close_tab(extra_tab.id)
    pump(0.3)
    assert extra_tab.root_token not in win._workspaces
    assert win.tab_manager.get(extra_tab.id) is None

    # A aba âncora permanece e seu zoom continua disponível.
    win._on_tab_selected(anchor_tab.id)
    pump(0.2)
    assert win.tab_manager.active_tab_id(main.token) == anchor_tab.id
    assert win._active_workspace() is None  # âncora ainda sem splits
    win.split_session_vertical(main)
    assert wait_until(lambda: main.token in win._workspaces)
    anchor_ws = win._workspaces[main.token]
    assert win.toggle_pane_zoom() is True
    assert anchor_ws.is_zoomed()
    win.toggle_pane_zoom()
    assert not anchor_ws.is_zoomed()


def test_saida_natural_do_shell_zoomado_nao_deixa_estado_preso(env):
    """Quando o shell do painel zoomado sai, o callback limpa o zoom."""
    win = env.win
    main, panel, workspace = two_pane_workspace(env)
    win.toggle_pane_zoom()
    assert workspace.zoomed_token == panel.token

    # Mesmo caminho do callback de saída do painel (kind=pane).
    win._on_panel_session_closed(panel.token, main.token, None, "pane")
    pump(0.3)
    assert panel.token not in win._pages
    # Como era o único painel auxiliar, o workspace colapsou.
    assert main.token not in win._workspaces
    assert win._active_workspace() is None
    assert win._active_panel_token is None
