"""Janela principal do TermSwarm."""

from __future__ import annotations

import logging
import os

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from config.settings import (  # noqa: E402
    DEFAULT_FONT_SIZE,
    MAX_FONT_SIZE,
    MAX_SCROLLBACK_LINES,
    MAX_SIDEBAR_WIDTH,
    MAX_WINDOW_DIMENSION,
    MIN_FONT_SIZE,
    MIN_SCROLLBACK_LINES,
    MIN_SIDEBAR_WIDTH,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    Settings,
    clamp,
)
from agents.runtime import AgentRuntime  # noqa: E402
from config.storage import SettingsStorage  # noqa: E402
from paths import APP_LOGO, ICONS_DIR  # noqa: E402
from terminal.panel_manager import PanelManager  # noqa: E402
from terminal.process_manager import ProcessManager  # noqa: E402
from terminal.session_manager import SessionManager  # noqa: E402
from terminal.shell_integration import (  # noqa: E402
    ShellIntegration,
    detect_user_shell,
)
from ui.dialogs import confirm_close_session, show_error  # noqa: E402
from ui.icons import app_logo_pixbuf, icon_pixbuf  # noqa: E402
from ui.pane_tree import HORIZONTAL as PANE_HORIZONTAL  # noqa: E402
from ui.pane_tree import VERTICAL as PANE_VERTICAL  # noqa: E402
from ui.sidebar import Sidebar  # noqa: E402
from ui.split_view import SplitView  # noqa: E402
from ui.terminal_view import TerminalPage  # noqa: E402

log = logging.getLogger(__name__)

SAVE_DEBOUNCE_MS = 400

# Tempos do encerramento controlado (SIGTERM → espera → SIGHUP/SIGKILL).
TERMINATION_GRACE_MS = 2000
TERMINATION_KILL_WAIT_MS = 1000
TERMINATION_POLL_MS = 50


class MainWindow(Gtk.Window):
    """Janela única: barra lateral de sessões à esquerda, terminal à direita."""

    def __init__(
        self,
        app,
        settings: Settings,
        storage: SettingsStorage,
        runtime_dir,
        home: str | None = None,
    ) -> None:
        super().__init__(title="TermSwarm")
        app.add_window(self)
        self.app = app
        self.settings = settings
        self.storage = storage
        self.runtime_dir = runtime_dir
        self.home = home or os.path.expanduser("~")

        self._closing = False
        self._confirming = False
        if settings is not None:
            self._window_maximized = bool(settings.window_maximized)
        self._save_source = 0
        self._first_session_source = 0
        self._position_idle = 0
        self._syncing_settings = False
        self._pages: dict[str, TerminalPage] = {}
        # Painéis split auxiliares (não incluem a sessão principal):
        # token -> TerminalPage.
        self._panels: dict[str, TerminalPage] = {}
        self._active_panel_token: str | None = None
        self._split_mode = False
        # Um SplitView (árvore recursiva de Gtk.Paned) por sessão principal
        # que possui painéis divididos.
        self._workspaces: dict[str, SplitView] = {}
        self.panel_manager: PanelManager | None = None
        self._shutdown_finished = False
        self._sidebar_collapsed = False
        self.agent_runtime = AgentRuntime(self.runtime_dir, home=self.home)

        self.set_wmclass("termswarm", "TermSwarm")
        self._load_window_icon()
        self.set_default_size(
            clamp(settings.window_width, MIN_WINDOW_WIDTH, MAX_WINDOW_DIMENSION),
            clamp(settings.window_height, MIN_WINDOW_HEIGHT, MAX_WINDOW_DIMENSION),
        )
        self.set_size_request(680, 420)
        self.get_style_context().add_class("termswarm-window")

        self._build_headerbar()
        self._build_content()
        self._init_manager()
        self._sync_appearance_controls()

        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete_event)
        self.connect("window-state-event", self._on_window_state_event)
        self.connect("configure-event", self._on_configure_event)

    # ------------------------------------------------------------ ícone
    def _load_window_icon(self) -> None:
        """Usa a logo oficial (``assets/swarm_logo.jpeg``).

        O arquivo é o mesmo do ícone do pacote/.desktop; o SVG antigo
        permanece como fallback caso a imagem não esteja disponível.
        """
        candidates = (APP_LOGO, ICONS_DIR / "termswarm.svg")
        for candidate in candidates:
            try:
                if candidate.is_file():
                    self.set_icon_from_file(str(candidate))
                    return
            except Exception as exc:  # pragma: no cover - ícone opcional
                log.debug("Ícone da janela não carregado (%s): %s", candidate, exc)

    # ================================================================ layout
    def _build_headerbar(self) -> None:
        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title("TermSwarm")
        header.get_style_context().add_class("termswarm-header")

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.set_valign(Gtk.Align.CENTER)
        title_box.get_style_context().add_class("title-box")
        icon = Gtk.Image.new_from_pixbuf(app_logo_pixbuf(22))
        icon.set_tooltip_text("TermSwarm")
        title = Gtk.Label(label="TermSwarm")
        title.get_style_context().add_class("app-title")
        title_box.pack_start(icon, False, False, 0)
        title_box.pack_start(title, False, False, 0)
        header.set_custom_title(title_box)

        self.sidebar_toggle_button = Gtk.Button()
        self.sidebar_toggle_button.set_relief(Gtk.ReliefStyle.NONE)
        self.sidebar_toggle_button.set_valign(Gtk.Align.CENTER)
        self.sidebar_toggle_button.get_style_context().add_class("header-menu-btn")
        self.sidebar_toggle_button.set_image(
            Gtk.Image.new_from_pixbuf(icon_pixbuf("sidebar", 16))
        )
        self.sidebar_toggle_button.set_tooltip_text("Ocultar barra lateral")
        self.sidebar_toggle_button.get_accessible().set_name("Ocultar barra lateral")
        self.sidebar_toggle_button.connect("clicked", lambda *_: self.toggle_sidebar())
        header.pack_start(self.sidebar_toggle_button)

        # Botão de configurações ao lado do toggle da sidebar
        self.config_button = Gtk.Button()
        self.config_button.set_relief(Gtk.ReliefStyle.NONE)
        self.config_button.set_valign(Gtk.Align.CENTER)
        self.config_button.get_style_context().add_class("header-menu-btn")
        self.config_button.set_image(
            Gtk.Image.new_from_pixbuf(icon_pixbuf("preferences", 16))
        )
        self.config_button.set_tooltip_text("Configurações")
        self.config_button.connect("clicked", lambda *_: self._on_config_clicked())
        header.pack_start(self.config_button)

        self.appearance_button = Gtk.MenuButton()
        self.appearance_button.set_relief(Gtk.ReliefStyle.NONE)
        self.appearance_button.get_style_context().add_class("header-menu-btn")
        self.appearance_button.set_tooltip_text("Aparência")
        self.appearance_button.get_accessible().set_name("Aparência")
        self.appearance_button.add(Gtk.Label(label="Aa"))
        self.appearance_button.set_popover(self._build_appearance_popover())
        header.pack_end(self.appearance_button)

        self.set_titlebar(header)

    def _build_appearance_popover(self) -> Gtk.Popover:
        popover = Gtk.Popover()
        popover.set_position(Gtk.PositionType.BOTTOM)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=11)
        box.get_style_context().add_class("popover-content")

        title = Gtk.Label(label="Aparência", xalign=0.0)
        title.get_style_context().add_class("popover-title")
        box.pack_start(title, False, False, 0)

        font_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        font_label = Gtk.Label(label="Tamanho da fonte", xalign=0.0)
        font_label.set_hexpand(True)
        font_label.get_style_context().add_class("popover-row")
        self.font_minus_button = Gtk.Button(label="−")
        self.font_minus_button.set_relief(Gtk.ReliefStyle.NONE)
        self.font_minus_button.set_can_focus(False)
        self.font_minus_button.get_style_context().add_class("step-btn")
        self.font_minus_button.set_tooltip_text("Diminuir fonte (Ctrl −)")
        self.font_minus_button.connect("clicked", lambda *_: self.change_font_size(-1))
        self.font_value_label = Gtk.Label(label=str(self.settings.font_size))
        self.font_value_label.get_style_context().add_class("popover-value")
        self.font_value_label.set_xalign(0.5)
        self.font_plus_button = Gtk.Button(label="+")
        self.font_plus_button.set_relief(Gtk.ReliefStyle.NONE)
        self.font_plus_button.set_can_focus(False)
        self.font_plus_button.get_style_context().add_class("step-btn")
        self.font_plus_button.set_tooltip_text("Aumentar fonte (Ctrl +)")
        self.font_plus_button.connect("clicked", lambda *_: self.change_font_size(1))
        font_row.pack_start(font_label, True, True, 0)
        font_row.pack_start(self.font_minus_button, False, False, 0)
        font_row.pack_start(self.font_value_label, False, False, 0)
        font_row.pack_start(self.font_plus_button, False, False, 0)
        box.pack_start(font_row, False, False, 0)

        scroll_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        scroll_label = Gtk.Label(label="Histórico", xalign=0.0)
        scroll_label.set_hexpand(True)
        scroll_label.get_style_context().add_class("popover-row")
        adjustment = Gtk.Adjustment(
            value=float(self.settings.scrollback_lines),
            lower=float(MIN_SCROLLBACK_LINES),
            upper=float(MAX_SCROLLBACK_LINES),
            step_increment=500.0,
            page_increment=5000.0,
            page_size=0.0,
        )
        self.scrollback_spin = Gtk.SpinButton.new(adjustment, 500.0, 0)
        self.scrollback_spin.set_numeric(True)
        self.scrollback_spin.set_width_chars(7)
        self.scrollback_spin.set_max_width_chars(8)
        self.scrollback_spin.set_valign(Gtk.Align.CENTER)
        self.scrollback_spin.set_tooltip_text("Linhas mantidas no histórico de rolagem")
        self.scrollback_spin.connect("value-changed", self._on_scrollback_changed)
        lines_label = Gtk.Label(label="linhas")
        lines_label.get_style_context().add_class("popover-row")
        scroll_row.pack_start(scroll_label, True, True, 0)
        scroll_row.pack_start(self.scrollback_spin, False, False, 0)
        scroll_row.pack_start(lines_label, False, False, 0)
        box.pack_start(scroll_row, False, False, 0)

        hint = Gtk.Label(label="Ctrl + / Ctrl − também ajustam a fonte.", xalign=0.0)
        hint.get_style_context().add_class("popover-hint")
        box.pack_start(hint, False, False, 0)

        box.show_all()
        popover.add(box)
        return popover

    def _build_content(self) -> None:
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.paned.get_style_context().add_class("main-paned")

        self.sidebar = Sidebar(
            on_new_session=self.new_session,
            on_select_session=self._on_sidebar_select,
            on_delete_session=self.request_close_session,
            on_new_agent=self.new_agent_session,
            runtime=self.agent_runtime,
        )
        self.paned.pack1(self.sidebar, resize=True, shrink=False)

        self.terminal_area = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.terminal_area.get_style_context().add_class("terminal-area")

        # Visão padrão: uma página por sessão (comportamento original).
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.stack.set_hexpand(True)
        self.stack.set_vexpand(True)
        self.terminal_area.pack_start(self.stack, True, True, 0)

        # Camada de Split Terminal (Etapa 1): abriga um SplitView por sessão
        # com painéis divididos.  Permanece oculta no uso de painel único,
        # preservando integralmente o Gtk.Stack original.
        self.split_stack = Gtk.Stack()
        self.split_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.split_stack.set_hexpand(True)
        self.split_stack.set_vexpand(True)
        self.split_stack.hide()
        self.terminal_area.pack_start(self.split_stack, True, True, 0)

        self.paned.pack2(self.terminal_area, resize=True, shrink=False)

        self.paned.set_position(
            clamp(self.settings.sidebar_width, MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH)
        )
        self.paned.connect("notify::position", self._on_paned_position)
        self.add(self.paned)

    def _init_manager(self) -> None:
        integration = ShellIntegration(self.runtime_dir / "shell", home=self.home)
        process_manager = ProcessManager(
            grace_ms=TERMINATION_GRACE_MS,
            kill_wait_ms=TERMINATION_KILL_WAIT_MS,
            poll_ms=TERMINATION_POLL_MS,
        )
        self.manager = SessionManager(
            settings=self.settings,
            shell_path=detect_user_shell(),
            home=self.home,
            integration=integration,
            process_manager=process_manager,
            agent_runtime=self.agent_runtime,
        )
        self.manager.connect("session-added", self._on_session_added)
        self.manager.connect("session-removed", self._on_session_removed)
        self.manager.connect("active-changed", self._on_active_changed)
        self.manager.connect("spawn-failed", self._on_spawn_failed)
        self.manager.connect("session-updated", self._on_session_updated)

        # Painéis split: terminais independentes vinculados a uma sessão
        # principal, sem entrada própria na sidebar.  Reutiliza a mesma
        # integração de shell e o mesmo ProcessManager do gerenciador.
        self.panel_manager = PanelManager(
            self.manager,
            shell_path=self.manager.shell_path,
            home=self.home,
            integration=self.manager.integration,
            process_manager=self.manager.process_manager,
            settings=self.settings,
        )
        self.panel_manager.on_panel_closed = self._on_panel_session_closed

    # ============================================================== início
    def start(self) -> None:
        """Cria a sessão inicial (Terminal 1) depois que a janela é exibida."""
        if not self._first_session_source:
            self._first_session_source = GLib.idle_add(self._create_initial_session)

    def _create_initial_session(self) -> bool:
        self._first_session_source = 0
        if not self._closing and not self.manager.sessions:
            self.manager.create_session()
        return False

    # ====================================================== eventos do manager
    def _on_session_added(self, manager, session) -> None:
        page = TerminalPage(session, self)
        self._pages[session.token] = page
        self.stack.add_named(page, session.token)
        page.show_all()
        self.sidebar.add_session(session)

    def _on_session_removed(self, manager, session) -> None:
        self.sidebar.remove_session(session)

        # Encerra e remove os painéis split que pertenciam a esta sessão.
        panel_tokens: list[str] = []
        if self.panel_manager is not None:
            panel_tokens = self.panel_manager.panels_for(session.token)
            # O encerramento dos processos é assíncrono; os widgets são
            # destruídos abaixo junto com o workspace.
            self.panel_manager.close_group(session.token)
        workspace = self._workspaces.pop(session.token, None)

        for panel_token in panel_tokens:
            panel_page = self._pages.pop(panel_token, None)
            self._panels.pop(panel_token, None)
            if panel_page is not None and workspace is None:
                # Sem workspace (caso defensivo): destrói a página diretamente.
                panel_page.destroy()

        page = self._pages.pop(session.token, None)
        if page is not None:
            parent = page.get_parent()
            if parent is self.stack:
                self.stack.remove(page)
            elif parent is not None:
                parent.remove(page)
            page.destroy()

        if workspace is not None:
            if workspace.get_parent() is self.split_stack:
                self.split_stack.remove(workspace)
            workspace.destroy()

        # Se a sessão removida era a ativa, o active-changed de substituição
        # reconstrói a camada; aqui apenas garantimos que a camada split não
        # fique apontando para um workspace destruído.
        if self._active_panel_token in panel_tokens:
            self._active_panel_token = None

    def _on_active_changed(self, manager, session) -> None:
        if session is None:
            self.sidebar.select(None)
            self.set_title("TermSwarm")
            self._split_mode = False
            self._active_panel_token = None
            self.split_stack.hide()
            self.stack.show()
            # A janela permanece aberta após o fechamento da última sessão,
            # permitindo ao usuário criar uma nova sessão.
            return
        self.sidebar.select(session)
        self.set_title(f"{session.name} — TermSwarm")
        self._present_session(session)
        self._focus_active_terminal()

    def _present_session(self, session) -> None:
        """Alterna entre a visão em Stack (painel único) e o SplitView."""
        workspace = self._workspaces.get(session.token)
        if workspace is not None and workspace.has_aux_panels():
            self.stack.hide()
            self.split_stack.show()
            if workspace.get_parent() is not self.split_stack:
                self.split_stack.add_named(workspace, session.token)
            self.split_stack.set_visible_child(workspace)
            self._split_mode = True
            self._active_panel_token = workspace.active_token
        else:
            self.split_stack.hide()
            self.stack.show()
            self._split_mode = False
            self._active_panel_token = None
            page = self._pages.get(session.token)
            if page is not None:
                if page.get_parent() is not self.stack:
                    # A página primária pode ter ficado fora do Stack após o
                    # colapso de um workspace; garante a reinserção.
                    if self.stack.get_child_by_name(session.token) is None:
                        self.stack.add_named(page, session.token)
                self.stack.set_visible_child(page)

    def _close_if_empty(self) -> bool:
        if not self._closing and not self.manager.sessions and not self.manager.shutting_down:
            self.close_app()
        return False

    def _on_spawn_failed(self, manager, message: str) -> None:
        show_error(
            self,
            "Não foi possível iniciar o terminal",
            f"O shell não pôde ser iniciado.\n\nDetalhe: {message}",
        )

    def _on_session_updated(self, manager, session) -> None:
        if session is self.manager.active:
            self.set_title(f"{session.name} — TermSwarm")

    # ================================================================ ações
    def new_session(self) -> None:
        if self._closing or self.manager.shutting_down:
            return
        self.manager.create_session()

    def new_agent_session(self, agent) -> None:
        """Cria uma sessão independente com o CLI real do agente escolhido."""
        if self._closing or self.manager.shutting_down:
            return
        if not self.agent_runtime.is_installed(agent):
            show_error(
                self,
                f"{agent.menu_label} não está instalado",
                f"O comando '{agent.command}' não foi encontrado no PATH.\n\n"
                f"Instale o {agent.menu_label} ({agent.provider_label}) e tente "
                "novamente. Nenhuma sessão foi criada.",
            )
            return
        session = self.manager.create_session(agent=agent)
        if session is None and not self._closing and not self.manager.shutting_down:
            show_error(
                self,
                f"Não foi possível abrir {agent.menu_label}",
                f"O comando '{agent.command}' não pôde ser iniciado. "
                "Nenhuma sessão foi criada.",
            )

    # ====================================================== barra lateral
    def toggle_sidebar(self) -> None:
        self.set_sidebar_collapsed(not self._sidebar_collapsed)

    def _on_config_clicked(self) -> None:
        """Abre a tela de configurações."""
        from ui.preferences import show_preferences
        show_preferences(self)

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        """Recolhe/expande a barra lateral preservando a largura preferida."""
        collapsed = bool(collapsed)
        if collapsed == self._sidebar_collapsed or self._closing:
            return
        self._sidebar_collapsed = collapsed
        style = self.paned.get_style_context()
        if collapsed:
            if self._position_idle:
                GLib.source_remove(self._position_idle)
                self._position_idle = 0
            self.sidebar.hide()
            self.paned.set_position(0)
            style.add_class("sidebar-hidden")
            tooltip = "Mostrar barra lateral"
        else:
            style.remove_class("sidebar-hidden")
            self.sidebar.show_all()
            tooltip = "Ocultar barra lateral"
            GLib.idle_add(self._reapply_sidebar_position)
        self.sidebar_toggle_button.set_tooltip_text(tooltip)
        self.sidebar_toggle_button.get_accessible().set_name(tooltip)

    def _on_sidebar_select(self, session) -> None:
        if self._closing:
            return
        self.manager.set_active(session)
        self._focus_active_terminal()

    def _focus_active_terminal(self) -> None:
        page = self._active_terminal_page()
        if page is not None:
            page.focus_terminal()

    def _active_workspace(self) -> SplitView | None:
        """Workspace split da sessão principal ativa (se houver painéis)."""
        session = self.manager.active
        if session is None:
            return None
        workspace = self._workspaces.get(session.token)
        if workspace is not None and workspace.has_aux_panels():
            return workspace
        return None

    def _active_terminal_page(self) -> TerminalPage | None:
        """Página com foco real: o painel ativo no split, ou a sessão ativa."""
        workspace = self._active_workspace()
        if workspace is not None:
            token = workspace.active_token or self._active_panel_token
            page = self._pages.get(token) if token is not None else None
            if page is not None:
                return page
        session = self.manager.active
        return self._pages.get(session.token) if session is not None else None

    def copy_active(self) -> None:
        page = self._active_terminal_page()
        if page is not None and page.terminal.get_has_selection():
            page.terminal.copy_clipboard()

    def paste_active(self) -> None:
        page = self._active_terminal_page()
        if page is not None:
            page.terminal.paste_clipboard()

    # ====================================================== split terminal
    def split_session_vertical(self, session) -> None:
        """Divisão vertical (divisor vertical; painéis lado a lado)."""
        self._split_session(session, PANE_HORIZONTAL)

    def split_session_horizontal(self, session) -> None:
        """Divisão horizontal (divisor horizontal; painéis empilhados)."""
        self._split_session(session, PANE_VERTICAL)

    def split_focused_vertical(self) -> None:
        page = self._active_terminal_page()
        if page is not None:
            self.split_session_vertical(page.session)

    def split_focused_horizontal(self) -> None:
        page = self._active_terminal_page()
        if page is not None:
            self.split_session_horizontal(page.session)

    def focus_next_panel(self) -> None:
        workspace = self._active_workspace()
        if workspace is not None:
            workspace.focus_delta(1)

    def focus_previous_panel(self) -> None:
        workspace = self._active_workspace()
        if workspace is not None:
            workspace.focus_delta(-1)

    def close_focused_panel(self) -> None:
        token = self._active_panel_token
        if token and self.panel_manager is not None and self.panel_manager.is_panel(token):
            panel_session = self.panel_manager.get(token)
            if panel_session is not None:
                self.request_close_session(panel_session)

    def session_has_split(self, session) -> bool:
        """True se a sessão (ou a dona do painel) tem painéis divididos."""
        if session is None or self.panel_manager is None:
            return False
        parent = session.token
        if self.panel_manager.is_panel(parent):
            parent = self.panel_manager.parent_of(parent)
        return bool(self.panel_manager.panels_for(parent))

    def deactivate_split(self) -> None:
        """Encerra todos os painéis da sessão ativa, pela via correta.

        Usado pelo item de menu "Fechar todos os painéis divididos": cada
        painel tem seu processo encerrado pelo PanelManager (não apenas o
        widget removido), e a visão retorna ao painel único do Stack.
        """
        if self._closing or self.panel_manager is None:
            return
        session = self.manager.active
        if session is None:
            return
        parent = session.token
        if self.panel_manager.is_panel(parent):
            parent = self.panel_manager.parent_of(parent)
        if parent and self.panel_manager.panels_for(parent):
            self.panel_manager.close_group(parent)

    def _split_session(self, session, orientation: str) -> None:
        """Cria um painel independente e o insere ao lado do painel alvo."""
        if self._closing or self.manager.shutting_down or session is None:
            return
        if self.panel_manager is None:
            return

        target_token = session.token
        if self.panel_manager.is_panel(target_token):
            parent_token = self.panel_manager.parent_of(target_token)
        else:
            parent_token = target_token

        main_session = next(
            (item for item in self.manager.sessions if item.token == parent_token),
            None,
        )
        if main_session is None:
            return

        workspace = self._workspaces.get(parent_token)
        if workspace is None:
            workspace = SplitView(
                parent_token,
                page_provider=self._pages.get,
                on_close_request=self._on_pane_close_clicked,
                on_focus_change=self._on_workspace_focus,
            )
            self._workspaces[parent_token] = workspace
            self.split_stack.add_named(workspace, parent_token)

        panel_session = self.panel_manager.create_panel(main_session)
        panel_page = TerminalPage(panel_session, self)
        self._pages[panel_session.token] = panel_page
        self._panels[panel_session.token] = panel_page

        workspace.split_leaf(target_token, panel_session.token, orientation)
        self._present_workspace(parent_token)

    def _present_workspace(self, parent_token: str) -> None:
        workspace = self._workspaces.get(parent_token)
        if workspace is None:
            return
        self.stack.hide()
        self.split_stack.show()
        if workspace.get_parent() is not self.split_stack:
            self.split_stack.add_named(workspace, parent_token)
        self.split_stack.set_visible_child(workspace)
        self._split_mode = True
        self._active_panel_token = workspace.active_token

    def _on_workspace_focus(self, token: str) -> None:
        self._active_panel_token = token

    def _on_pane_close_clicked(self, token: str) -> None:
        if self.panel_manager is None:
            return
        panel_session = self.panel_manager.get(token)
        if panel_session is not None:
            self.request_close_session(panel_session)

    def _on_panel_session_closed(self, token: str, parent_token: str | None) -> None:
        """Processo do painel encerrado: remove o widget e colapsa se necessário."""
        if self._closing:
            return
        page = self._pages.pop(token, None)
        self._panels.pop(token, None)

        # Destrói a página explicitamente antes de reconstruir o workspace.
        if page is not None:
            parent = page.get_parent()
            if parent is not None:
                parent.remove(page)
            page.destroy()

        if parent_token is None:
            return
        workspace = self._workspaces.get(parent_token)
        if workspace is None:
            return

        collapsed = workspace.close_leaf(token)
        if collapsed:
            # Único painel restante é o primário: devolve sua página ao Stack.
            primary_page = self._pages.get(parent_token)
            if primary_page is not None:
                parent = primary_page.get_parent()
                if parent is not None:
                    parent.remove(primary_page)
            if workspace.get_parent() is self.split_stack:
                self.split_stack.remove(workspace)
            workspace.destroy()
            self._workspaces.pop(parent_token, None)

            if self.manager.active is not None and self.manager.active.token == parent_token:
                self._split_mode = False
                self._active_panel_token = None
                self.split_stack.hide()
                self.stack.show()
                if primary_page is not None:
                    if self.stack.get_child_by_name(parent_token) is None:
                        self.stack.add_named(primary_page, parent_token)
                    self.stack.set_visible_child(primary_page)
                    primary_page.focus_terminal()
        elif self.manager.active is not None and self.manager.active.token == parent_token:
            self._present_workspace(parent_token)

    def request_close_active(self) -> None:
        self.request_close_session(self.manager.active)

    def request_close_session(self, session) -> None:
        """Confirma e encerra apenas a sessão indicada (ou painel)."""
        if self._closing or session is None:
            return

        # Painéis split não vivem em manager.sessions, mas têm encerramento
        # próprio no PanelManager.
        if self.panel_manager is not None and self.panel_manager.is_panel(session.token):
            if self._confirming:
                return
            self._confirming = True
            try:
                confirmed = confirm_close_session(self, session)
            finally:
                self._confirming = False
            if confirmed and not self._closing:
                self.panel_manager.close_panel(session.token)
            return

        if session not in self.manager.sessions:
            return
        if self._confirming:
            return
        self._confirming = True
        try:
            confirmed = confirm_close_session(self, session)
        finally:
            self._confirming = False
        if confirmed and not self._closing:
            self.manager.close_session(session)

    def request_close_session_immediate(self, session) -> None:
        """Fecha a sessão imediatamente, sem mostrar confirmação.

        Usado quando a preferência ``dont_show_close_confirmation`` está ativada.
        """
        if self._closing or session is None:
            return
        if session not in self.manager.sessions:
            return
        self.manager.close_session(session)

    # =========================================================== preferências
    def change_font_size(self, delta: int) -> None:
        new_size = clamp(self.settings.font_size + delta, MIN_FONT_SIZE, MAX_FONT_SIZE)
        if new_size == self.settings.font_size:
            return
        self.settings.font_size = new_size
        self._apply_settings_live()

    def reset_font_size(self) -> None:
        if self.settings.font_size == DEFAULT_FONT_SIZE:
            return
        self.settings.font_size = DEFAULT_FONT_SIZE
        self._apply_settings_live()

    def _on_scrollback_changed(self, spin: Gtk.SpinButton) -> None:
        if self._syncing_settings:
            return
        value = clamp(int(spin.get_value()), MIN_SCROLLBACK_LINES, MAX_SCROLLBACK_LINES)
        if value == self.settings.scrollback_lines:
            return
        self.settings.scrollback_lines = value
        self.manager.update_settings(self.settings)
        self._schedule_save()

    def _apply_settings_live(self) -> None:
        self.manager.update_settings(self.settings)
        self._sync_appearance_controls()
        self._schedule_save()

    def _sync_appearance_controls(self) -> None:
        self._syncing_settings = True
        try:
            self.font_value_label.set_text(str(self.settings.font_size))
            self.font_minus_button.set_sensitive(self.settings.font_size > MIN_FONT_SIZE)
            self.font_plus_button.set_sensitive(self.settings.font_size < MAX_FONT_SIZE)
            self.scrollback_spin.set_value(float(self.settings.scrollback_lines))
        finally:
            self._syncing_settings = False

    def _on_paned_position(self, paned, _pspec) -> None:
        # O Gtk.Paned também altera a posição sozinho quando a janela fica
        # pequena demais. Decidimos em idle, com a alocação já atualizada, se a
        # mudança foi um arraste do usuário ou apenas falta de espaço.
        if self._closing or self._position_idle or self._sidebar_collapsed:
            return
        self._position_idle = GLib.idle_add(self._commit_paned_position)

    def _handle_width(self) -> int:
        # Largura da alça do Gtk.Paned (5 px no tema padrão).
        return 5

    def _squeezed_sidebar(self) -> bool:
        """True se a barra lateral está menor do que o desejado por falta de espaço."""
        current = self.paned.get_position()
        if current >= self.settings.sidebar_width:
            return False
        terminal_min, _natural = self.terminal_area.get_preferred_width()
        available = self.paned.get_allocated_width() - self._handle_width()
        return current > available - terminal_min

    def _commit_paned_position(self) -> bool:
        self._position_idle = 0
        if self._closing or self._sidebar_collapsed:
            return False
        if self._squeezed_sidebar():
            return False
        position = clamp(self.paned.get_position(), MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH)
        if position != self.settings.sidebar_width:
            self.settings.sidebar_width = position
            self._schedule_save()
        return False

    def _on_configure_event(self, widget, event) -> bool:
        # Ao crescer de novo, recupera a largura escolhida pelo usuário caso
        # ela tenha sido comprimida temporariamente pela janela estreita.
        if not self._closing:
            GLib.idle_add(self._reapply_sidebar_position)
        return False

    def _reapply_sidebar_position(self) -> bool:
        if self._closing:
            return False
        if self._sidebar_collapsed:
            if self.paned.get_position() != 0:
                self.paned.set_position(0)
            return False
        desired = clamp(self.settings.sidebar_width, MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH)
        if abs(self.paned.get_position() - desired) > 1:
            terminal_min, _natural = self.terminal_area.get_preferred_width()
            available = self.paned.get_allocated_width() - self._handle_width()
            target = min(desired, max(MIN_SIDEBAR_WIDTH, available - terminal_min))
            if abs(self.paned.get_position() - target) > 1:
                self.paned.set_position(target)
        return False

    def _schedule_save(self) -> None:
        if self._closing:
            return
        if self._save_source:
            GLib.source_remove(self._save_source)
        self._save_source = GLib.timeout_add(SAVE_DEBOUNCE_MS, self._flush_save)

    def _flush_save(self) -> bool:
        self._save_source = 0
        self.storage.save(self.settings)
        return False

    def _cancel_save_timer(self) -> None:
        if self._save_source:
            GLib.source_remove(self._save_source)
            self._save_source = 0

    # ========================================================== atalhos
    def _on_key_press(self, widget, event) -> bool:
        if self._closing:
            return False
        state = event.state & Gtk.accelerator_get_default_mod_mask()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        keyval = event.keyval
        if not ctrl or alt:
            return False

        if shift and keyval in (Gdk.KEY_T, Gdk.KEY_t):
            self.new_session()
            return True
        if shift and keyval in (Gdk.KEY_C, Gdk.KEY_c):
            self.copy_active()
            return True
        if shift and keyval in (Gdk.KEY_V, Gdk.KEY_v):
            self.paste_active()
            return True
        if shift and keyval in (Gdk.KEY_W, Gdk.KEY_w):
            self.request_close_active()
            return True
        # ----- Split Terminal (Etapa 1): atalhos reais de painel -----
        # E = divisão vertical (lado a lado); O = divisão horizontal (empilhado);
        # X = fechar o painel focado; J/K = navegar entre painéis.
        if shift and keyval in (Gdk.KEY_E, Gdk.KEY_e):
            self.split_focused_vertical()
            return True
        if shift and keyval in (Gdk.KEY_O, Gdk.KEY_o):
            self.split_focused_horizontal()
            return True
        if shift and keyval in (Gdk.KEY_X, Gdk.KEY_x):
            self.close_focused_panel()
            return True
        if shift and keyval in (Gdk.KEY_J, Gdk.KEY_j):
            self.focus_next_panel()
            return True
        if shift and keyval in (Gdk.KEY_K, Gdk.KEY_k):
            self.focus_previous_panel()
            return True
        if not shift and keyval == Gdk.KEY_Tab:
            self.manager.select_next()
            return True
        if shift and keyval in (Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Tab):
            self.manager.select_previous()
            return True
        if not shift and keyval in (Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3):
            self.manager.select_index(
                {Gdk.KEY_1: 0, Gdk.KEY_2: 1, Gdk.KEY_3: 2}[keyval]
            )
            return True
        if not shift and keyval in (Gdk.KEY_W, Gdk.KEY_w):
            # Ctrl+W: no prompt, solicita o encerramento da sessão; com um
            # comando/TUI em primeiro plano (que pode usar Ctrl+W), repassa a
            # combinação para a aplicação.
            session = self.manager.active
            if (
                session is not None
                and session.terminal.is_focus()
                and not session.is_shell_foreground()
            ):
                return False
            self.request_close_active()
            return True
        if keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.change_font_size(1)
            return True
        if keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.change_font_size(-1)
            return True
        if not shift and keyval in (Gdk.KEY_0, Gdk.KEY_KP_0):
            self.reset_font_size()
            return True
        return False

    # ========================================================== fechamento
    def _on_window_state_event(self, widget, event) -> bool:
        self._window_maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)
        return False

    def _on_delete_event(self, widget, event) -> bool:
        self.close_app()
        return True

    def _save_window_state(self) -> None:
        self.settings.window_maximized = bool(self._window_maximized)
        if not self._window_maximized:
            width, height = self.get_size()
            if width > 0 and height > 0:
                self.settings.window_width = clamp(
                    width, MIN_WINDOW_WIDTH, MAX_WINDOW_DIMENSION
                )
                self.settings.window_height = clamp(
                    height, MIN_WINDOW_HEIGHT, MAX_WINDOW_DIMENSION
                )

    def close_app(self, *_args) -> None:
        """Inicia o fechamento completo: salva preferências e encerra sessões."""
        if self._closing:
            return
        self._closing = True
        self._cancel_save_timer()
        if self._first_session_source:
            GLib.source_remove(self._first_session_source)
            self._first_session_source = 0
        if self._position_idle:
            GLib.source_remove(self._position_idle)
            self._position_idle = 0
        self._save_window_state()
        self.storage.save(self.settings)
        self.agent_runtime.shutdown()
        self.hide()

        # Barreira combinada: a aplicação só é finalizada depois de encerrar
        # as sessões principais E todos os painéis split, garantindo que
        # nenhum processo de painel fique órfão.
        pending = {"sessions": False, "panels": False}

        def maybe_finish() -> None:
            if pending["sessions"] and pending["panels"]:
                self._finish_shutdown()

        def sessions_done() -> None:
            pending["sessions"] = True
            maybe_finish()

        def panels_done() -> None:
            pending["panels"] = True
            maybe_finish()

        self.manager.shutdown(sessions_done)
        if self.panel_manager is not None:
            self.panel_manager.shutdown_all(panels_done)
        else:
            pending["panels"] = True

    def _finish_shutdown(self) -> None:
        if self._shutdown_finished:
            return
        self._shutdown_finished = True
        log.info("Encerramento concluído; finalizando aplicação")
        self.destroy()
        self.app.quit()
