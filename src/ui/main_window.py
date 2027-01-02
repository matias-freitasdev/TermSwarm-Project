"""Janela principal do TermSwarm."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from config.themes import THEME_ORDER, normalize_theme_id  # noqa: E402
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
from agents.specs import AGENTS_BY_ID  # noqa: E402
from config.storage import SettingsStorage  # noqa: E402
from config.workspace import (  # noqa: E402
    WORKSPACE_FILE_NAME,
    PaneSpec,
    SessionSpec,
    TabSpec,
    WorkspaceSnapshot,
    WorkspaceStorage,
    pane_spec_to_node,
    serialize_pane_tree,
)
from paths import APP_LOGO, ICONS_DIR  # noqa: E402
from terminal.panel_manager import PanelManager  # noqa: E402
from terminal.process_manager import ProcessManager  # noqa: E402
from terminal.session_manager import SessionManager  # noqa: E402
from terminal.tab_manager import TabManager  # noqa: E402
from terminal.shell_integration import (  # noqa: E402
    ShellIntegration,
    detect_user_shell,
)
from ui.command_palette import CommandPalette  # noqa: E402
from ui.dialogs import confirm_close_session, show_error  # noqa: E402
from ui.icons import app_logo_pixbuf, icon_pixbuf  # noqa: E402
from ui.notifications import NotificationController  # noqa: E402
from ui.pane_tree import HORIZONTAL as PANE_HORIZONTAL  # noqa: E402
from ui.pane_tree import VERTICAL as PANE_VERTICAL  # noqa: E402
from ui.shortcut_registry import (  # noqa: E402
    ShortcutEntry,
    available_commands,
)
from ui.shortcuts_window import ShortcutsWindow  # noqa: E402
from ui.sidebar import Sidebar  # noqa: E402
from ui.split_view import SplitView  # noqa: E402
from ui.tab_strip import TabStrip  # noqa: E402
from ui.terminal_view import TerminalPage  # noqa: E402
from ui.theme import apply_theme as apply_gtk_theme  # noqa: E402

log = logging.getLogger(__name__)

SAVE_DEBOUNCE_MS = 400
WORKSPACE_SAVE_DEBOUNCE_MS = 500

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
        workspace_storage: WorkspaceStorage | None = None,
    ) -> None:
        super().__init__(title="TermSwarm")
        app.add_window(self)
        self.app = app
        self.settings = settings
        self.storage = storage
        self.runtime_dir = Path(runtime_dir)
        self.home = home or os.path.expanduser("~")
        if workspace_storage is None:
            settings_path = getattr(storage, "path", None)
            if settings_path is not None:
                workspace_storage = WorkspaceStorage(
                    Path(settings_path).with_name(WORKSPACE_FILE_NAME)
                )
            else:
                workspace_storage = WorkspaceStorage(
                    self.runtime_dir / WORKSPACE_FILE_NAME
                )
        self.workspace_storage = workspace_storage
        self._workspace_save_source = 0
        self._workspace_save_enabled = True
        self._workspace_started = False
        self._restoring_workspace = False
        self._last_restore_warnings: list[str] = []
        self._restore_warning_dialog = None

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
        # Abas internas (Etapa 2): estado puro e páginas-raiz de abas extras.
        self.tab_manager = TabManager()
        self._tab_pages: dict[str, TerminalPage] = {}
        self.tab_strip: TabStrip | None = None
        self.panel_manager: PanelManager | None = None
        self._shutdown_finished = False
        self._shortcuts_window: ShortcutsWindow | None = None
        self._sidebar_collapsed = False
        self.command_palette: CommandPalette | None = None
        self.palette_backdrop: Gtk.EventBox | None = None
        self._palette_open = False
        self._palette_previous_focus = None
        self.agent_runtime = AgentRuntime(self.runtime_dir, home=self.home)
        self.notification_controller = NotificationController(
            self.app, self.settings
        )
        self._agent_event_handler_id = self.agent_runtime.connect(
            "agent-event", self._on_agent_event
        )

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
        self._log_agent_discovery()
        self._sync_appearance_controls()

        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete_event)
        self.connect("focus-in-event", self._on_window_focus_in)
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

        # Menu Ajuda: entrada para a Central de Atalhos (e futuros itens).
        self.help_button = Gtk.MenuButton()
        self.help_button.set_relief(Gtk.ReliefStyle.NONE)
        self.help_button.set_valign(Gtk.Align.CENTER)
        self.help_button.get_style_context().add_class("header-menu-btn")
        self.help_button.set_image(
            Gtk.Image.new_from_pixbuf(icon_pixbuf("help", 16))
        )
        self.help_button.set_tooltip_text("Ajuda")
        self.help_button.get_accessible().set_name("Ajuda")
        self.help_button.set_popup(self._build_help_menu())
        header.pack_end(self.help_button)

        self.set_titlebar(header)

    def _build_help_menu(self) -> Gtk.Menu:
        """Menu Ajuda com a entrada da Central de Atalhos."""
        menu = Gtk.Menu()
        menu.get_style_context().add_class("help-menu")

        self.help_shortcuts_item = Gtk.MenuItem(label="Atalhos de teclado")
        self.help_shortcuts_item.get_accessible().set_name("Atalhos de teclado")
        self.help_shortcuts_item.connect(
            "activate", lambda *_: self.show_keyboard_shortcuts()
        )
        menu.append(self.help_shortcuts_item)

        menu.show_all()
        return menu

    def show_keyboard_shortcuts(self) -> ShortcutsWindow:
        """Abre (ou reapresenta) a Central de Atalhos em instância única."""
        if self._shortcuts_window is not None:
            self._shortcuts_window.present()
            return self._shortcuts_window

        shortcuts_window = ShortcutsWindow(self)
        self._shortcuts_window = shortcuts_window
        shortcuts_window.connect(
            "destroy", self._on_shortcuts_window_destroyed
        )
        shortcuts_window.show_all()
        shortcuts_window.present()
        return shortcuts_window

    def _on_shortcuts_window_destroyed(self, _window) -> None:
        self._shortcuts_window = None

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

        # Faixa de abas internas da sessão ativa (Etapa 2). Compartilhada:
        # seu conteúdo é o estado do TabManager para a sessão ativa.
        self.tab_strip = TabStrip(
            on_select=self._on_tab_selected,
            on_close=self._on_tab_close_requested,
            on_new=self.new_tab,
            on_rename=self._on_tab_rename,
        )
        self.tab_strip.set_no_show_all(True)
        self.tab_strip.hide()
        self.terminal_area.pack_start(self.tab_strip, False, False, 0)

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

        # Command Palette (Etapa 2): overlay sobre a interface existente.  O
        # backdrop captura cliques fora da palette e fecha o overlay.
        self.overlay = Gtk.Overlay()
        self.overlay.add(self.paned)

        self.palette_backdrop = Gtk.EventBox()
        self.palette_backdrop.get_style_context().add_class(
            "command-palette-backdrop"
        )
        self.palette_backdrop.set_hexpand(True)
        self.palette_backdrop.set_vexpand(True)
        self.palette_backdrop.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
        self.palette_backdrop.connect(
            "button-press-event", self._on_palette_backdrop_press
        )
        self.palette_backdrop.set_no_show_all(True)
        self.palette_backdrop.hide()
        self.overlay.add_overlay(self.palette_backdrop)

        self.command_palette = CommandPalette(
            on_execute=self._execute_palette_command,
            on_close=self._on_palette_close_requested,
        )
        self.command_palette.set_valign(Gtk.Align.START)
        self.command_palette.set_halign(Gtk.Align.CENTER)
        self.command_palette.set_margin_top(56)
        self.command_palette.set_margin_start(16)
        self.command_palette.set_margin_end(16)
        self.command_palette.set_margin_bottom(16)
        self.command_palette.set_no_show_all(True)
        self.command_palette.hide()
        self.overlay.add_overlay(self.command_palette)

        self.add(self.overlay)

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

    def _log_agent_discovery(self) -> None:
        """Registra os executáveis de agente descobertos no boot.

        Facilita diagnosticar diferenças de PATH entre terminal e lançamento
        gráfico (arquivo ``.desktop``): o log mostra o caminho absoluto de
        cada CLI ou a ausência dele.
        """
        try:
            from agents.specs import AGENTS

            for spec in AGENTS:
                executable = self.agent_runtime.find_executable(spec)
                if executable:
                    log.info("Agente detectado: %s -> %s", spec.command, executable)
                else:
                    log.info("Agente não detectado: %s", spec.command)
        except Exception:  # pragma: no cover - diagnóstico não pode quebrar a UI
            log.debug("Falha ao registrar descoberta de agentes", exc_info=True)

    # ============================================================== início
    def start(self) -> None:
        """Inicia a janela: restaura o workspace salvo ou cria a sessão inicial."""
        if self._first_session_source or self._workspace_started:
            return
        self._first_session_source = GLib.idle_add(self._start_workspace)

    def _start_workspace(self) -> bool:
        self._first_session_source = 0
        if self._closing:
            return False
        if self._workspace_started:
            return False
        self._workspace_started = True
        if self.manager.sessions:
            return False

        if self.settings.restore_workspace:
            snapshot = self.workspace_storage.load()
            if snapshot is not None and snapshot.sessions:
                try:
                    self._restore_workspace(snapshot)
                except Exception:
                    log.exception(
                        "Falha ao restaurar o workspace; preservando o arquivo "
                        "anterior e abrindo uma sessão padrão"
                    )
                    self._workspace_save_enabled = False
                    self._cancel_workspace_save_timer()
                    self._restoring_workspace = False
                    self._cleanup_partial_restore()
                else:
                    self._schedule_workspace_save()
                    return False

        self._create_initial_session()
        return False

    def _create_initial_session(self) -> bool:
        self._first_session_source = 0
        if not self._closing and not self.manager.sessions:
            self.manager.create_session()
        return False

    # ===================================================== workspace (Etapa 1)
    def _safe_workspace_cwd(self, cwd: str | None, warnings: list[str]) -> str:
        """Resolve o CWD para restauração; fallback seguro e aviso se faltar."""
        if cwd:
            try:
                if os.path.isdir(cwd):
                    return cwd
            except OSError:
                pass
            warnings.append(
                f"Diretório não encontrado: {cwd}. Usando {self.home}."
            )
        try:
            if self.home and os.path.isdir(self.home):
                return self.home
        except OSError:
            pass
        return "/"

    def _restore_workspace(self, snapshot: WorkspaceSnapshot) -> None:
        warnings: list[str] = []
        self._restoring_workspace = True
        try:
            for session_spec in snapshot.sessions:
                self._restore_session(session_spec, warnings)

            if self.manager.sessions:
                active_index = snapshot.active_session
                if not (0 <= active_index < len(self.manager.sessions)):
                    active_index = 0
                target = self.manager.sessions[active_index]
                self.manager.set_active(target)
                self._present_session(target)
                self._focus_active_terminal()
        finally:
            self._restoring_workspace = False

        self._last_restore_warnings = list(dict.fromkeys(warnings))
        if self._last_restore_warnings:
            self._show_workspace_warnings(self._last_restore_warnings)

    def _restore_session(
        self, session_spec: SessionSpec, warnings: list[str]
    ) -> None:
        if self.panel_manager is None or not session_spec.tabs:
            raise RuntimeError("estado de sessão inválido para restauração")

        first_tab = session_spec.tabs[0]
        first_leaves = first_tab.tree.leaves()
        if not first_leaves:
            raise RuntimeError("aba restaurada sem terminais")
        cwd = self._safe_workspace_cwd(first_leaves[0].cwd, warnings)

        agent = None
        if session_spec.agent:
            spec = AGENTS_BY_ID.get(session_spec.agent)
            if spec is None:
                warnings.append(
                    f"Agente desconhecido no workspace: {session_spec.agent}."
                )
            elif not self.agent_runtime.is_installed(spec):
                warnings.append(
                    f"{spec.label} não está instalado; a sessão foi aberta "
                    "como terminal comum."
                )
            else:
                agent = spec

        session = self.manager.create_session(
            agent=agent, initial_cwd=cwd, name=session_spec.name
        )
        if session is None and agent is not None:
            warnings.append(
                f"Não foi possível iniciar {agent.label}; a sessão foi aberta "
                "como terminal comum."
            )
            session = self.manager.create_session(
                initial_cwd=cwd, name=session_spec.name
            )
        if session is None:
            raise RuntimeError("não foi possível criar a sessão restaurada")

        self._restore_tabs(session, session_spec, warnings)

    def _restore_tabs(self, session, session_spec: SessionSpec, warnings) -> None:
        # Aba âncora: já registrada por _on_session_added com o token da sessão.
        anchor_spec = session_spec.tabs[0]
        anchor_tab = self.tab_manager.tabs_for(session.token)[0]
        if anchor_spec.title:
            anchor_tab.title = anchor_spec.title
            anchor_tab.custom_title = bool(anchor_spec.custom_title)
        self._restore_tab_tree(session, anchor_tab, anchor_spec, warnings)

        for tab_spec in session_spec.tabs[1:]:
            leaves = tab_spec.tree.leaves()
            if not leaves:
                continue
            root_cwd = self._safe_workspace_cwd(leaves[0].cwd, warnings)
            terminal = self.panel_manager.create_tab_root(
                session,
                tab_id=None,
                title=tab_spec.title,
                initial_cwd=root_cwd,
            )
            self._track_auxiliary_session(terminal)
            page = TerminalPage(terminal, self)
            self._pages[terminal.token] = page
            self.stack.add_named(page, terminal.token)
            page.show_all()

            tab = self.tab_manager.create_tab(
                session.token,
                terminal.token,
                title=tab_spec.title,
                activate=False,
            )
            self.panel_manager.set_tab_id(terminal.token, tab.id)
            self._tab_pages[tab.id] = page
            if tab_spec.custom_title:
                self.tab_manager.rename(tab.id, tab_spec.title)
            self._restore_tab_tree(session, tab, tab_spec, warnings)

        tabs = self.tab_manager.tabs_for(session.token)
        active_index = session_spec.active_tab
        if 0 <= active_index < len(tabs):
            self.tab_manager.set_active(tabs[active_index].id)
        elif tabs:
            self.tab_manager.set_active(tabs[0].id)

    def _restore_tab_tree(self, session, tab, tab_spec: TabSpec, warnings) -> None:
        leaves = tab_spec.tree.leaves()
        if not leaves:
            return
        root_token = tab.root_token
        tokens = [root_token]

        for leaf in leaves[1:]:
            panel_cwd = self._safe_workspace_cwd(leaf.cwd, warnings)
            panel_session = self.panel_manager.create_panel(
                session, tab_id=tab.id, initial_cwd=panel_cwd
            )
            self._track_auxiliary_session(panel_session)
            panel_page = TerminalPage(panel_session, self)
            self._pages[panel_session.token] = panel_page
            self._panels[panel_session.token] = panel_page
            tokens.append(panel_session.token)

        if len(tokens) <= 1:
            return

        workspace = SplitView(
            root_token,
            page_provider=self._pages.get,
            on_close_request=self._on_pane_close_clicked,
            on_focus_change=self._on_workspace_focus,
            on_layout_change=self._schedule_workspace_save,
        )
        self._workspaces[root_token] = workspace
        self.split_stack.add_named(workspace, root_token)
        root_node = pane_spec_to_node(tab_spec.tree, tokens)
        active_index = tab_spec.active_pane
        if not (0 <= active_index < len(tokens)):
            active_index = 0
        workspace.restore_tree(root_node, tokens[active_index])

    def _cleanup_partial_restore(self) -> None:
        """Encerra sessões/painéis parcialmente criados antes do fallback.

        ``close_session`` também encerra os painéis auxiliares ligados à
        sessão (via ``session-removed``) e remove abas/páginas/workspaces
        parciais, evitando terminações duplicadas.
        """
        for session in list(self.manager.sessions):
            try:
                self.manager.close_session(session)
            except Exception:  # pragma: no cover - limpeza defensiva
                log.exception("Falha ao descartar sessão parcial %s", session.token)

    def _show_workspace_warnings(self, warnings: list[str]) -> None:
        log.warning("Workspace restaurado com avisos: %s", "; ".join(warnings))
        try:
            dialog = Gtk.MessageDialog(
                transient_for=self,
                modal=False,
                message_type=Gtk.MessageType.WARNING,
                buttons=Gtk.ButtonsType.CLOSE,
                text="Alguns itens do workspace não puderam ser restaurados",
            )
            dialog.format_secondary_text("\n".join(warnings))
            dialog.get_style_context().add_class("confirm-dialog")
            dialog.connect("response", lambda d, _r: d.destroy())
            dialog.show_all()
            self._restore_warning_dialog = dialog
        except Exception:  # pragma: no cover - aviso não pode travar a UI
            log.debug("Falha ao exibir aviso de restauração", exc_info=True)

    # ------------------------------------------------- persistência automática
    def _track_auxiliary_session(self, session) -> None:
        if session is None:
            return
        try:
            session.connect("cwd-changed", self._on_workspace_cwd_changed)
        except Exception:  # pragma: no cover - proteção para sessões fake
            log.debug("Não foi possível acompanhar CWD de %s", session.token)

    def _on_workspace_cwd_changed(self, _session, _path) -> None:
        self._schedule_workspace_save()

    def _schedule_workspace_save(self) -> None:
        if (
            self._closing
            or self._restoring_workspace
            or not self._workspace_save_enabled
        ):
            return
        if self._workspace_save_source:
            GLib.source_remove(self._workspace_save_source)
        self._workspace_save_source = GLib.timeout_add(
            WORKSPACE_SAVE_DEBOUNCE_MS, self._flush_workspace_save
        )

    def _flush_workspace_save(self) -> bool:
        self._workspace_save_source = 0
        self._save_workspace_now()
        return False

    def _cancel_workspace_save_timer(self) -> None:
        if self._workspace_save_source:
            GLib.source_remove(self._workspace_save_source)
            self._workspace_save_source = 0

    def _session_for_token(self, token: str, main_session=None):
        if main_session is not None and token == main_session.token:
            return main_session
        page = self._pages.get(token)
        if page is not None and getattr(page, "session", None) is not None:
            return page.session
        if self.panel_manager is not None:
            panel = self.panel_manager.get(token)
            if panel is not None:
                return panel
        return None

    def _build_workspace_snapshot(self) -> WorkspaceSnapshot:
        sessions: list[SessionSpec] = []
        active_session_index = 0
        for index, session in enumerate(list(self.manager.sessions)):
            if session is self.manager.active:
                active_session_index = index
            tabs = self.tab_manager.tabs_for(session.token)
            active_tab_id = self.tab_manager.active_tab_id(session.token)
            tab_specs: list[TabSpec] = []
            active_tab_index = 0
            for tab_index, tab in enumerate(tabs):
                if tab.id == active_tab_id:
                    active_tab_index = tab_index
                workspace = self._workspaces.get(tab.root_token)
                if workspace is not None and workspace.has_aux_panels():
                    tree_spec = serialize_pane_tree(
                        workspace.tree,
                        lambda token, main=session: (
                            getattr(
                                self._session_for_token(token, main), "cwd", None
                            )
                        ),
                    )
                    tokens = workspace.tree.tokens()
                    active_token = workspace.tree.active_token
                    active_pane = (
                        tokens.index(active_token)
                        if active_token in tokens
                        else 0
                    )
                else:
                    root = self._session_for_token(tab.root_token, session)
                    tree_spec = PaneSpec(
                        kind="leaf", cwd=getattr(root, "cwd", None)
                    )
                    active_pane = 0
                tab_specs.append(
                    TabSpec(
                        title=tab.title,
                        custom_title=bool(tab.custom_title),
                        active_pane=active_pane,
                        tree=tree_spec,
                    )
                )
            if not tab_specs:
                continue
            spec = getattr(session, "agent_spec", None)
            agent_id = spec.id if spec is not None else getattr(session, "agent_id", None)
            sessions.append(
                SessionSpec(
                    name=session.name,
                    agent=agent_id,
                    active_tab=active_tab_index,
                    tabs=tab_specs,
                )
            )
        return WorkspaceSnapshot(
            active_session=active_session_index, sessions=sessions
        )

    def _save_workspace_now(self) -> bool:
        if not self._workspace_save_enabled:
            return False
        try:
            snapshot = self._build_workspace_snapshot()
            return self.workspace_storage.save(snapshot)
        except Exception:  # pragma: no cover - persistência não pode travar a UI
            log.exception("Falha ao salvar o workspace")
            return False

    # ====================================================== eventos do manager
    def _on_session_added(self, manager, session) -> None:
        page = TerminalPage(session, self)
        self._pages[session.token] = page
        self.stack.add_named(page, session.token)
        page.show_all()
        self.sidebar.add_session(session)
        # A primeira aba da sessão é a âncora (reaproveita o terminal principal).
        self.tab_manager.register_anchor(session.token, session.token, session.name)
        self._refresh_tab_strip()
        self._track_auxiliary_session(session)
        self._schedule_workspace_save()

    def _on_session_removed(self, manager, session) -> None:
        self.notification_controller.clear_session(session.token)
        self.sidebar.remove_session(session)

        # Abas internas desta sessão (a âncora tem o mesmo token da sessão;
        # abas extras possuem terminais-raiz auxiliares).
        tabs = self.tab_manager.tabs_for(session.token)
        workspace_keys = [tab.root_token for tab in tabs]

        # Encerra todos os terminais auxiliares (raízes de abas E painéis
        # split) que pertenciam a esta sessão.
        panel_tokens: list[str] = []
        if self.panel_manager is not None:
            panel_tokens = self.panel_manager.panels_for(session.token)
            # O encerramento dos processos é assíncrono.
            self.panel_manager.close_group(session.token)

        # Cada aba tem seu próprio SplitView, chaveado pelo root_token.
        # Destrói todos os workspaces da sessão (e as páginas-filha).
        for root_key in workspace_keys:
            workspace = self._workspaces.pop(root_key, None)
            if workspace is not None:
                if workspace.get_parent() is self.split_stack:
                    self.split_stack.remove(workspace)
                workspace.destroy()

        # Remove o estado das abas e os índices de páginas.
        self.tab_manager.close_session(session.token)
        for tab in tabs:
            self._tab_pages.pop(tab.id, None)

        # Remove páginas auxiliares que ainda tenham pai (raízes de abas
        # únicas no Stack global). Páginas filhas de workspaces destruídos
        # acima já estão sem pai e são liberadas com o contêiner.
        for aux_token in panel_tokens:
            aux_page = self._pages.pop(aux_token, None)
            self._panels.pop(aux_token, None)
            if aux_page is not None and aux_page.get_parent() is not None:
                parent = aux_page.get_parent()
                if parent is not None:
                    parent.remove(aux_page)
                aux_page.destroy()

        # Página primária (aba âncora).
        page = self._pages.pop(session.token, None)
        if page is not None and page.get_parent() is not None:
            parent = page.get_parent()
            if parent is not None:
                parent.remove(page)
            page.destroy()

        # Se a sessão removida era a ativa, o active-changed de substituição
        # reconstrói a camada; aqui apenas garantimos que a camada split não
        # fique apontando para um workspace destruído.
        if self._active_panel_token in panel_tokens:
            self._active_panel_token = None
        self._refresh_tab_strip()
        self._schedule_workspace_save()

    def _on_active_changed(self, manager, session) -> None:
        self._schedule_workspace_save()
        if session is None:
            self.sidebar.select(None)
            self.set_title("TermSwarm")
            self._split_mode = False
            self._active_panel_token = None
            self.split_stack.hide()
            self.stack.show()
            self._refresh_tab_strip()
            # A janela permanece aberta após o fechamento da última sessão,
            # permitindo ao usuário criar uma nova sessão.
            return
        self.sidebar.select(session)
        self.set_title(f"{session.name} — TermSwarm")
        self._present_session(session)
        self._clear_accessed_notification(session)
        self._focus_active_terminal()

    def _present_session(self, session) -> None:
        """Exibe a aba ativa da sessão (terminal único ou SplitView)."""
        self._refresh_tab_strip()
        tab = self.tab_manager.active_tab(session.token)
        if tab is None:
            # Defensivo: a âncora é registrada em _on_session_added.
            tab = self.tab_manager.register_anchor(
                session.token, session.token, session.name
            )
        self._present_tab(session, tab)

    def _present_tab(self, session, tab) -> None:
        """Alterna o conteúdo da área entre Stack e SplitView da aba ativa.

        Cada aba possui sua própria árvore de painéis (Etapa 2.3),
        chaveada pelo ``root_token`` da aba.  Para a aba âncora,
        ``root_token == session.token``, preservando o comportamento da
        Etapa 1.
        """
        root_token = tab.root_token if tab is not None else session.token
        workspace = self._workspaces.get(root_token)

        if workspace is not None and workspace.has_aux_panels():
            self.stack.hide()
            self.split_stack.show()
            if workspace.get_parent() is not self.split_stack:
                self.split_stack.add_named(workspace, root_token)
            self.split_stack.set_visible_child(workspace)
            self._split_mode = True
            self._active_panel_token = workspace.active_token
        else:
            self.split_stack.hide()
            self.stack.show()
            self._split_mode = False
            self._active_panel_token = None
            page = self._pages.get(root_token)
            if page is not None:
                if page.get_parent() is not self.stack:
                    # A página pode ter sido movida por um workspace; garante
                    # a reinserção no Stack ao voltar para terminal único.
                    if self.stack.get_child_by_name(root_token) is None:
                        self.stack.add_named(page, root_token)
                self.stack.set_visible_child(page)

    # ============================================================ abas internas
    def _refresh_tab_strip(self) -> None:
        if self.tab_strip is None:
            return
        session = self.manager.active if hasattr(self, "manager") else None
        if session is None or self._closing:
            self.tab_strip.hide()
            return
        tabs = self.tab_manager.tabs_for(session.token)
        if not tabs:
            self.tab_strip.hide()
            return
        self.tab_strip.set_tabs(
            tabs, self.tab_manager.active_tab_id(session.token)
        )
        self.tab_strip.show()

    def new_tab(self) -> None:
        """Cria uma aba interna (terminal independente) na sessão ativa."""
        if self._closing or self.manager.shutting_down:
            return
        session = self.manager.active
        if session is None or self.panel_manager is None:
            return

        # Cria o terminal-raiz independente (processo real) e só então
        # registra a aba no modelo puro; o vínculo tab_id é feito em seguida.
        terminal = self.panel_manager.create_tab_root(
            session, tab_id=None, title="Nova aba"
        )
        page = TerminalPage(terminal, self)
        self._pages[terminal.token] = page
        self.stack.add_named(page, terminal.token)
        page.show_all()

        tab = self.tab_manager.create_tab(
            session.token, terminal.token, title=None
        )
        self.panel_manager.set_tab_id(terminal.token, tab.id)
        self._tab_pages[tab.id] = page
        self._track_auxiliary_session(terminal)

        self._refresh_tab_strip()
        self._present_tab(session, tab)
        self._schedule_workspace_save()
        GLib.idle_add(page.focus_terminal)

    def _on_tab_selected(self, tab_id: str) -> None:
        tab = self.tab_manager.get(tab_id)
        if tab is None or self._closing:
            return
        session = next(
            (s for s in self.manager.sessions if s.token == tab.session_token),
            None,
        )
        if session is None:
            return

        if self.manager.active is None or self.manager.active.token != session.token:
            # Define a aba antes de trocar a sessão para que _present_session
            # já encontre a aba correta.
            self.tab_manager.set_active(tab_id)
            self.manager.set_active(session)  # emite active-changed
        else:
            self.tab_manager.set_active(tab_id)
            self.tab_manager.clear_notification(tab_id)
            self._present_tab(session, tab)
            self._refresh_tab_strip()
            self._focus_active_terminal()
        self._schedule_workspace_save()

    def _on_tab_rename(self, tab_id: str, title: str) -> None:
        try:
            self.tab_manager.rename(tab_id, title)
        except (KeyError, ValueError):
            log.debug("Renomeação de aba ignorada: %s", tab_id, exc_info=True)
        self._refresh_tab_strip()
        self._schedule_workspace_save()

    def _on_tab_close_requested(self, tab_id: str) -> None:
        tab = self.tab_manager.get(tab_id)
        if tab is None or tab.is_anchor or self._closing:
            return
        terminal = (
            self.panel_manager.get(tab.root_token)
            if self.panel_manager is not None
            else None
        )
        # Reaproveita a confirmação existente (respeita as preferências).
        if terminal is not None and not confirm_close_session(self, terminal):
            return
        self._perform_close_tab(tab_id)

    def _perform_close_tab(self, tab_id: str) -> None:
        """Remove completamente uma aba extra: widgets, estado e processos."""
        tab = self.tab_manager.get(tab_id)
        if tab is None or tab.is_anchor:
            return
        session = next(
            (s for s in self.manager.sessions if s.token == tab.session_token),
            None,
        )
        root_key = tab.root_token

        # Workspace próprio da aba (quando há splits). Destruí-lo destrói
        # também as TerminalPage filhas (raiz + painéis).
        workspace = self._workspaces.pop(root_key, None)
        leaf_tokens = (
            list(workspace.tree.tokens()) if workspace is not None else [root_key]
        )
        if workspace is not None:
            if workspace.get_parent() is self.split_stack:
                self.split_stack.remove(workspace)
            workspace.destroy()

        # Remove índices e destrói páginas que ainda tenham pai (caso da raiz
        # única vivendo no Stack global).
        self._tab_pages.pop(tab_id, None)
        for token in leaf_tokens:
            page = self._pages.pop(token, None)
            self._panels.pop(token, None)
            if page is not None and page.get_parent() is not None:
                parent = page.get_parent()
                if parent is not None:
                    parent.remove(page)
                page.destroy()

        # Remove o estado da aba (ativa a vizinha) e encerra os processos
        # remanescentes (raiz e painéis) vinculados ao tab_id.
        self.tab_manager.close_tab(tab_id)
        if self.panel_manager is not None:
            self.panel_manager.close_tab(tab_id)

        if session is not None and not self._closing:
            neighbor = self.tab_manager.active_tab(session.token)
            self._refresh_tab_strip()
            self._present_tab(session, neighbor)
            self._focus_active_terminal()
        self._schedule_workspace_save()

    def _close_active_tab(self) -> None:
        session = self.manager.active
        if session is None:
            return
        tab = self.tab_manager.active_tab(session.token)
        if tab is not None and not tab.is_anchor:
            self._on_tab_close_requested(tab.id)

    def _cycle_active_tab(self, delta: int) -> None:
        session = self.manager.active
        if session is None:
            return
        if delta > 0:
            tab = self.tab_manager.select_next(session.token)
        else:
            tab = self.tab_manager.select_previous(session.token)
        if tab is not None:
            self._on_tab_selected(tab.id)

    def _rename_active_tab(self) -> None:
        session = self.manager.active
        if session is None or self.tab_strip is None:
            return
        tab = self.tab_manager.active_tab(session.token)
        if tab is not None:
            self.tab_strip.start_rename(tab.id)

    def can_split_session(self, session) -> bool:
        """Split vale para terminal principal, raiz de aba ou painel."""
        if session is None or self.panel_manager is None:
            return False
        if any(s.token == session.token for s in self.manager.sessions):
            return True
        return self.panel_manager.is_panel(session.token)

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
        self._schedule_workspace_save()

    # ---------------------------------------------------- eventos de agentes
    def _main_session_for_token(self, token: str):
        return next(
            (session for session in self.manager.sessions if session.token == token),
            None,
        )

    def _on_agent_event(self, _runtime, event) -> None:
        """Recebe evento estruturado do runtime e atualiza UI/notificação."""
        if self._closing or event is None:
            return
        token = getattr(event, "session_token", "") or ""
        session = self._main_session_for_token(token)
        target_name = getattr(session, "name", None) or "Sessão do agente"
        anchor = self.tab_manager.anchor_tab(token)
        if anchor is not None and anchor.title and anchor.title != target_name:
            target_name = f"{target_name} · {anchor.title}"
        try:
            self.notification_controller.dispatch(
                event, session_name=target_name
            )
        except Exception:  # pragma: no cover - notificação nunca quebra a UI
            log.debug("Falha ao processar notificação de agente", exc_info=True)
        self._show_agent_notification(event, session)

    def _show_agent_notification(self, event, session) -> None:
        token = event.session_token
        kind = event.kind
        tab = self.tab_manager.anchor_tab(token)
        if tab is not None:
            self.tab_manager.set_notification(
                token, kind, event.summary, tab.id
            )

        if session is not None and self.sidebar is not None:
            row = self.sidebar.row_for(session)
            if row is not None:
                row.set_notification(kind, event.summary)

        if self.manager.active is not None and self.manager.active.token == token:
            self._refresh_tab_strip()

        urgent = kind in ("authorization", "interaction", "error")
        if urgent and not self.is_active():
            try:
                self.set_urgency_hint(True)
            except Exception:  # pragma: no cover
                pass

    def _clear_tab_notification(self, tab_id: str) -> None:
        tab = self.tab_manager.get(tab_id)
        if tab is None or not tab.notification_kind:
            return
        self.tab_manager.clear_notification(tab_id)
        if self.tab_strip is not None:
            self._refresh_tab_strip()

    def _clear_accessed_notification(self, session) -> None:
        """Remove destaques da sessão acessada e da linha correspondente."""
        if session is None:
            return
        # A troca de sessão é o gesto de acesso exigido; limpa o estado de
        # todas as abas daquela sessão.  A seleção direta de uma aba interna
        # limpa apenas aquela aba em _on_tab_selected().
        self.tab_manager.clear_session_notifications(session.token)
        if self.sidebar is not None:
            row = self.sidebar.row_for(session)
            if row is not None:
                row.set_notification(None)
        try:
            self.set_urgency_hint(False)
        except Exception:  # pragma: no cover
            pass
        self._refresh_tab_strip()

    def _on_window_focus_in(self, _window, _event) -> bool:
        session = getattr(self.manager, "active", None)
        if session is not None:
            self._clear_accessed_notification(session)
        return False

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
        """Workspace split da aba ativa (se a aba tiver painéis)."""
        session = self.manager.active
        if session is None:
            return None
        tab = self.tab_manager.active_tab(session.token)
        root_token = tab.root_token if tab is not None else session.token
        workspace = self._workspaces.get(root_token)
        if workspace is not None and workspace.has_aux_panels():
            return workspace
        return None

    def _active_terminal_page(self) -> TerminalPage | None:
        """Página com foco real: painel do split, aba ativa ou sessão."""
        workspace = self._active_workspace()
        if workspace is not None:
            token = workspace.active_token or self._active_panel_token
            page = self._pages.get(token) if token is not None else None
            if page is not None:
                return page
        session = self.manager.active
        if session is None:
            return None
        tab = self.tab_manager.active_tab(session.token)
        root_token = tab.root_token if tab is not None else session.token
        return self._pages.get(root_token) or self._pages.get(session.token)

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

    # --------------------------------------------------------- zoom de painel
    def zoom_active_pane(self) -> bool:
        """Maximiza o painel ativo da aba atual (se houver divisão)."""
        if self._closing:
            return False
        workspace = self._active_workspace()
        if workspace is None or workspace.is_zoomed():
            return False
        token = workspace.active_token or self._active_panel_token
        return bool(workspace.zoom_token(token))

    def restore_pane_zoom(self) -> bool:
        """Restaura a divisão original da aba ativa quando em zoom."""
        if self._closing:
            return False
        workspace = self._active_workspace()
        if workspace is None or not workspace.is_zoomed():
            return False
        return workspace.restore_zoom()

    def toggle_pane_zoom(self) -> bool:
        """Atalho único (Ctrl+Shift+M): maximiza ou restaura o painel ativo.

        Retorna ``True`` quando o zoom fica ativo após o comando.  Em aba de
        painel único o comando é propositalmente inerte.
        """
        if self._closing:
            return False
        workspace = self._active_workspace()
        if workspace is None:
            return False
        token = workspace.active_token or self._active_panel_token
        # O SplitView concentra as regras de alternância e preservação.
        return bool(workspace.toggle_zoom(token))

    def zoom_pane_for_session(self, session) -> bool:
        """Zoom a partir do menu contextual de uma página específica."""
        if self._closing or session is None:
            return False
        _main_session, tab = self._owner_tab_for_token(session.token)
        if tab is None:
            return False
        workspace = self._workspaces.get(tab.root_token)
        if workspace is None or not workspace.has_aux_panels():
            return False
        # Garante que a sessão/aba dona do painel está ativa e apresentada
        # (no uso real o clique direito já acontece na aba visível).
        main_session = next(
            (s for s in self.manager.sessions if s.token == tab.session_token),
            None,
        )
        if main_session is not None and (
            self.manager.active is None
            or self.manager.active.token != main_session.token
        ):
            self.tab_manager.set_active(tab.id)
            self.manager.set_active(main_session)  # emite active-changed
        else:
            active_tab_id = self.tab_manager.active_tab_id(tab.session_token)
            if active_tab_id != tab.id:
                self.tab_manager.set_active(tab.id)
            if self.manager.active is not None:
                self._present_tab(self.manager.active, tab)
        return bool(workspace.zoom_token(session.token))

    def pane_zoom_state_for(self, session) -> str | None:
        """Estado do zoom para o menu contextual: 'zoomed' | 'zoomable' | None."""
        if self._closing or session is None:
            return None
        try:
            _main_session, tab = self._owner_tab_for_token(session.token)
            if tab is None:
                return None
            workspace = self._workspaces.get(tab.root_token)
            if workspace is None or not workspace.has_aux_panels():
                return None
            if workspace.is_zoomed():
                return "zoomed"
            if workspace.tree.contains(session.token):
                return "zoomable"
            return None
        except Exception:
            return None

    def _owner_tab_for_token(self, token: str):
        """Retorna ``(main_session, Tab)`` donos de um terminal (raiz/painel)."""
        if self.panel_manager is None:
            return None, None
        # Terminal principal de sessão (aba âncora).
        main_session = next(
            (s for s in self.manager.sessions if s.token == token), None
        )
        if main_session is not None:
            tabs = self.tab_manager.tabs_for(main_session.token)
            anchor = next((t for t in tabs if t.is_anchor), tabs[0] if tabs else None)
            return main_session, anchor

        tab_id = self.panel_manager.tab_of(token)
        tab = self.tab_manager.get(tab_id) if tab_id else None
        if tab is not None:
            main_session = next(
                (s for s in self.manager.sessions if s.token == tab.session_token),
                None,
            )
            return main_session, tab

        # Fallback: painel sem tab_id -> aba âncora da sessão pai.
        parent = self.panel_manager.parent_of(token)
        main_session = next(
            (s for s in self.manager.sessions if s.token == parent), None
        )
        if main_session is not None:
            tabs = self.tab_manager.tabs_for(main_session.token)
            anchor = next((t for t in tabs if t.is_anchor), tabs[0] if tabs else None)
            return main_session, anchor
        return None, None

    def session_has_split(self, session) -> bool:
        """True se a aba dona do terminal tem painéis divididos."""
        if session is None:
            return False
        _main, tab = self._owner_tab_for_token(session.token)
        if tab is None:
            return False
        workspace = self._workspaces.get(tab.root_token)
        return bool(workspace is not None and workspace.has_aux_panels())

    def deactivate_split(self) -> None:
        """Encerra os painéis split da aba ativa (não de outras abas).

        Cada painel passa pelo ``close_panel``, cujo callback faz o colapso
        recursivo da árvore e devolve a raiz ao Stack.  Processos são
        encerrados pelo PanelManager, não apenas widgets removidos.
        """
        if self._closing or self.panel_manager is None:
            return
        session = self.manager.active
        if session is None:
            return
        tab = self.tab_manager.active_tab(session.token)
        if tab is None:
            return
        workspace = self._workspaces.get(tab.root_token)
        if workspace is None or not workspace.has_aux_panels():
            return
        root_token = tab.root_token
        pane_tokens = [t for t in workspace.tree.tokens() if t != root_token]
        for token in pane_tokens:
            if self.panel_manager.is_panel(token):
                self.panel_manager.close_panel(token)

    def _split_session(self, session, orientation: str) -> None:
        """Cria um painel independente na árvore da aba dona do terminal."""
        if self._closing or self.manager.shutting_down or session is None:
            return
        if self.panel_manager is None:
            return

        target_token = session.token
        main_session, owner_tab = self._owner_tab_for_token(target_token)
        if main_session is None or owner_tab is None:
            return

        root_key = owner_tab.root_token
        workspace = self._workspaces.get(root_key)
        if workspace is None:
            workspace = SplitView(
                root_key,
                page_provider=self._pages.get,
                on_close_request=self._on_pane_close_clicked,
                on_focus_change=self._on_workspace_focus,
                on_layout_change=self._schedule_workspace_save,
            )
            self._workspaces[root_key] = workspace
            self.split_stack.add_named(workspace, root_key)
        elif workspace.is_zoomed():
            # Regra do zoom: uma nova divisão sempre nasce na árvore original.
            # Restauramos a apresentação antes de alterar o PaneTree.
            workspace.restore_zoom()

        panel_session = self.panel_manager.create_panel(
            main_session, tab_id=owner_tab.id
        )
        self._track_auxiliary_session(panel_session)
        panel_page = TerminalPage(panel_session, self)
        self._pages[panel_session.token] = panel_page
        self._panels[panel_session.token] = panel_page

        workspace.split_leaf(target_token, panel_session.token, orientation)
        # Garante que a aba dona do split é a ativa e exibe seu workspace.
        if self.tab_manager.active_tab_id(main_session.token) != owner_tab.id:
            self.tab_manager.set_active(owner_tab.id)
        self._present_workspace(root_key)
        self._schedule_workspace_save()

    def _present_workspace(self, parent_token: str) -> None:
        workspace = self._workspaces.get(parent_token)
        if workspace is None:
            return
        self.stack.hide()
        self.split_stack.show()
        if workspace.get_parent() is not self.split_stack:
            self.split_stack.add_named(workspace, parent_token)
        self.split_stack.set_visible_child(workspace)
        workspace.apply_ratios()
        self._split_mode = True
        self._active_panel_token = workspace.active_token

    def _on_workspace_focus(self, token: str) -> None:
        self._active_panel_token = token
        self._schedule_workspace_save()

    def _on_pane_close_clicked(self, token: str) -> None:
        if self.panel_manager is None:
            return
        panel_session = self.panel_manager.get(token)
        if panel_session is not None:
            self.request_close_session(panel_session)

    def _on_panel_session_closed(
        self,
        token: str,
        parent_token: str | None,
        tab_id: str | None = None,
        kind: str | None = None,
    ) -> None:
        """Terminal auxiliar encerrado: remove widget e estado correspondente.

        * ``tab-root``: o shell da aba extra terminou (saída natural) — a aba
          inteira é removida, incluindo seus painéis ainda vivos.
        * ``pane``: apenas um painel split fechou — a folha é removida da
          árvore da aba e o split colapsa se restar apenas a raiz.
        """
        if self._closing:
            return
        self._schedule_workspace_save()

        # Saída natural do shell raiz de uma aba extra: fecha a aba completa.
        if kind == "tab-root" or (
            kind is None
            and tab_id is not None
            and (tab := self.tab_manager.get(tab_id)) is not None
            and token == tab.root_token
        ):
            owner_tab_id = tab_id
            if owner_tab_id is None:
                owner_tab_id = self.tab_manager.tab_id_for_root(token)
            if owner_tab_id is not None:
                self._perform_close_tab(owner_tab_id)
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

        # A árvore correta é a da aba dona do painel (não necessariamente a
        # da aba âncora da sessão).
        root_key = parent_token
        owner_tab = self.tab_manager.get(tab_id) if tab_id else None
        if owner_tab is not None:
            root_key = owner_tab.root_token

        workspace = self._workspaces.get(root_key)
        if workspace is None:
            return

        # Fechar o painel que estava maximizado deve limpar o zoom junto com a
        # folha (o close_leaf reconstrói e descarta o stage automaticamente).
        was_zoomed = workspace.zoomed_token == token

        collapsed = workspace.close_leaf(token)
        if collapsed:
            # Único terminal restante é a raiz da aba: devolve sua página ao
            # Stack e destrói o SplitView (a aba permanece).
            root_page = self._pages.get(root_key)
            if root_page is not None:
                parent = root_page.get_parent()
                if parent is not None:
                    parent.remove(root_page)
            if workspace.get_parent() is self.split_stack:
                self.split_stack.remove(workspace)
            workspace.destroy()
            self._workspaces.pop(root_key, None)

            active_session = self.manager.active
            active_tab = (
                self.tab_manager.active_tab(active_session.token)
                if active_session is not None
                else None
            )
            if (
                active_session is not None
                and active_session.token == parent_token
                and active_tab is not None
                and active_tab.root_token == root_key
            ):
                self._split_mode = False
                self._active_panel_token = None
                self.split_stack.hide()
                self.stack.show()
                if root_page is not None:
                    if self.stack.get_child_by_name(root_key) is None:
                        self.stack.add_named(root_page, root_key)
                    self.stack.set_visible_child(root_page)
                    root_page.focus_terminal()
        else:
            active_session = self.manager.active
            active_tab = (
                self.tab_manager.active_tab(active_session.token)
                if active_session is not None
                else None
            )
            if (
                active_session is not None
                and active_session.token == parent_token
                and active_tab is not None
                and active_tab.root_token == root_key
            ):
                self._present_workspace(root_key)
                if was_zoomed:
                    # O painel maximizado sumiu: o foco vai para o sobrevivente
                    # e nenhuma referência ao widget destruído permanece.
                    GLib.idle_add(self._focus_active_terminal)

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

    # ================================================================ temas
    def apply_theme(self, theme_name: str) -> bool:
        """Alterna o tema visual ao vivo e persiste a preferência.

        Atualiza o provider CSS global e recolore todos os terminais VTE
        existentes (principais, raízes de abas e painéis split).  Não altera
        processos, sessões ou qualquer estado funcional.
        """
        if self._closing:
            return False
        theme_id = normalize_theme_id(theme_name)
        self.settings.theme_name = theme_id
        try:
            self.storage.save(self.settings)
        except Exception:  # pragma: no cover - persistência não pode travar a UI
            log.debug("Falha ao persistir tema %s", theme_id, exc_info=True)

        apply_gtk_theme(theme_id)

        for session in list(self.manager.sessions):
            try:
                session.apply_theme_colors(theme_id)
            except Exception:  # pragma: no cover - proteção do laço
                log.debug("Falha ao recolorir sessão %s", session.token, exc_info=True)
        if self.panel_manager is not None:
            for token in self.panel_manager.all_tokens():
                panel = self.panel_manager.get(token)
                if panel is not None:
                    try:
                        panel.apply_theme_colors(theme_id)
                    except Exception:  # pragma: no cover
                        log.debug("Falha ao recolorir painel %s", token, exc_info=True)

        # Widgets Cairo da sidebar (ponto de atividade, barra de quota) não
        # recebem cor via CSS; forçamos redesenho com as novas cores do tema.
        self._queue_draw_deep(self.sidebar)
        return True

    @staticmethod
    def _queue_draw_deep(widget) -> None:
        try:
            widget.queue_draw()
        except Exception:  # pragma: no cover
            return
        for child in getattr(widget, "get_children", lambda: [])():
            MainWindow._queue_draw_deep(child)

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
            if self._palette_open:
                self._update_palette_max_height()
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

    # ===================================================== command palette
    def open_command_palette(self) -> bool:
        """Abre a Command Palette com os comandos disponíveis no contexto."""
        if self._closing or self.command_palette is None:
            return False
        if self._palette_open:
            self.command_palette.search_entry.grab_focus()
            return False
        self._palette_previous_focus = self.get_focus()
        # O comando de abertura da própria palette permanece registrado (e
        # disponível na Central de Atalhos), mas não se auto-oferece dentro
        # dela.  Os demais comandos vêm todos do registro central.
        entries = tuple(
            entry for entry in available_commands(self)
            if entry.id != "palette.open"
        )
        self._palette_open = True
        if self.palette_backdrop is not None:
            self.palette_backdrop.set_no_show_all(True)
            self.palette_backdrop.show()
        self._update_palette_max_height()
        self.command_palette.present(entries)
        return True

    def _update_palette_max_height(self) -> None:
        if self.command_palette is None:
            return
        _width, height = self.get_size()
        if height <= 1:
            height = int(getattr(self.settings, "window_height", 720))
        # Reserva espaço para cabeçalho, campo de busca, rodapé e margens.
        self.command_palette.set_max_list_height(
            max(120, min(360, height - 230))
        )

    def close_command_palette(self, restore_focus: bool = True) -> bool:
        """Fecha a Command Palette e opcionalmente restaura o foco anterior."""
        if not self._palette_open or self.command_palette is None:
            return False
        self._palette_open = False
        self.command_palette.mark_closed()
        self.command_palette.hide()
        if self.palette_backdrop is not None:
            self.palette_backdrop.hide()
        if restore_focus:
            self._restore_palette_focus()
        return True

    def _on_palette_close_requested(self, restore_focus: bool = True) -> None:
        self.close_command_palette(bool(restore_focus))

    def _on_palette_backdrop_press(self, _widget, _event) -> bool:
        if self._palette_open:
            self.close_command_palette(True)
            return True
        return False

    @staticmethod
    def _is_widget_within(widget, ancestor) -> bool:
        current = widget
        while current is not None:
            if current is ancestor:
                return True
            current = current.get_parent()
        return False

    def _restore_palette_focus(self) -> None:
        target = self._palette_previous_focus
        self._palette_previous_focus = None
        if target is not None and self.command_palette is not None:
            try:
                if (
                    target is not self.command_palette
                    and not self._is_widget_within(target, self.command_palette)
                    and target.get_visible()
                ):
                    target.grab_focus()
                    return
            except Exception:
                pass
        self._focus_active_terminal()

    def _restore_focus_after_palette_execution(self) -> bool:
        focus = self.get_focus()
        palette = self.command_palette
        invalid = (
            focus is None
            or not focus.get_visible()
            or (
                palette is not None
                and self._is_widget_within(focus, palette)
            )
        )
        if invalid:
            self._restore_palette_focus()
        else:
            self._palette_previous_focus = None
        return False

    def _execute_palette_command(self, entry: ShortcutEntry) -> bool:
        """Executa um comando reutilizando os callbacks já existentes."""
        if self._palette_open:
            self.close_command_palette(False)
        action = entry.action or entry.id
        try:
            return self._dispatch_palette_command(action, entry.argument)
        finally:
            GLib.idle_add(self._restore_focus_after_palette_execution)

    def _dispatch_palette_command(self, action: str, argument) -> bool:
        if action == "session.new":
            self.new_session()
        elif action in (
            "session.close_shift",
            "session.close_context",
            "session.close",
        ):
            self.request_close_active()
        elif action == "tab.new":
            self.new_tab()
        elif action == "tab.prev":
            self._cycle_active_tab(-1)
        elif action == "tab.next":
            self._cycle_active_tab(1)
        elif action == "tab.close":
            self._close_active_tab()
        elif action == "tab.rename":
            self._rename_active_tab()
        elif action == "pane.split_vertical":
            self.split_focused_vertical()
        elif action == "pane.split_horizontal":
            self.split_focused_horizontal()
        elif action == "pane.close":
            self.close_focused_panel()
        elif action == "pane.maximize":
            self.zoom_active_pane()
        elif action == "pane.zoom_restore":
            self.restore_pane_zoom()
        elif action == "nav.pane_next":
            self.focus_next_panel()
        elif action == "nav.pane_prev":
            self.focus_previous_panel()
        elif action == "nav.session_next":
            self.manager.select_next()
        elif action == "nav.session_prev":
            self.manager.select_previous()
        elif action == "nav.session_index":
            self.manager.select_index(0)
        elif action == "terminal.copy":
            self.copy_active()
        elif action == "terminal.paste":
            self.paste_active()
        elif action == "terminal.clear":
            page = self._active_terminal_page()
            if page is not None:
                page._clear_terminal()
        elif action == "terminal.select_all":
            page = self._active_terminal_page()
            if page is not None:
                page.terminal.select_all()
        elif action == "terminal.focus":
            self._focus_active_terminal()
        elif action == "pane.deactivate":
            self.deactivate_split()
        elif action == "app.font_increase":
            self.change_font_size(1)
        elif action == "app.font_decrease":
            self.change_font_size(-1)
        elif action == "app.font_reset":
            self.reset_font_size()
        elif action == "palette.open":
            # A própria palette já está abrindo; não reabrir em recursão.
            return True
        elif action == "app.dialog_cancel":
            # O fechamento da palette já cumpre o cancelamento contextual.
            return True
        elif action == "settings.preferences":
            self._on_config_clicked()
        elif action == "settings.shortcuts":
            self.show_keyboard_shortcuts()
        elif action == "workspace.save":
            if not self._save_workspace_now():
                raise RuntimeError("Não foi possível salvar o workspace")
        elif action == "agent.open":
            spec = AGENTS_BY_ID.get(str(argument))
            if spec is None:
                raise ValueError(f"Agente desconhecido: {argument!r}")
            self.new_agent_session(spec)
        elif action == "appearance.theme":
            if not self.apply_theme(str(argument)):
                raise RuntimeError(f"Tema não pôde ser aplicado: {argument!r}")
        elif action == "appearance.next_theme":
            current = normalize_theme_id(self.settings.theme_name)
            next_id = THEME_ORDER[(THEME_ORDER.index(current) + 1) % len(THEME_ORDER)]
            if not self.apply_theme(next_id):
                raise RuntimeError(f"Tema não pôde ser aplicado: {next_id!r}")
        elif action == "session.focus":
            token = str(argument)
            session = next(
                (s for s in self.manager.sessions if s.token == token), None
            )
            if session is None:
                raise LookupError(f"Sessão inexistente: {token!r}")
            self.manager.set_active(session)
            self._focus_active_terminal()
        elif action == "tab.focus":
            tab_id = str(argument)
            if self.tab_manager.get(tab_id) is None:
                raise LookupError(f"Aba inexistente: {tab_id!r}")
            self._on_tab_selected(tab_id)
        else:
            raise ValueError(f"Comando desconhecido na palette: {action!r}")
        return True

    # ========================================================== atalhos
    def _on_key_press(self, widget, event) -> bool:
        if self._closing:
            return False
        state = event.state & Gtk.accelerator_get_default_mod_mask()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        alt = bool(state & Gdk.ModifierType.MOD1_MASK)
        keyval = event.keyval

        # Com a palette aberta, navegação/execução/cancelamento pertencem a
        # ela; nenhum atalho global vaza para o terminal.
        if self._palette_open and self.command_palette is not None:
            palette = self.command_palette
            if keyval == Gdk.KEY_Escape:
                self.close_command_palette(True)
                return True
            if keyval in (Gdk.KEY_Down, Gdk.KEY_Page_Down):
                palette.move_selection(1)
                return True
            if keyval in (Gdk.KEY_Up, Gdk.KEY_Page_Up):
                palette.move_selection(-1)
                return True
            if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                backwards = bool(state & Gdk.ModifierType.SHIFT_MASK) or (
                    keyval == Gdk.KEY_ISO_Left_Tab
                )
                palette.move_selection(-1 if backwards else 1)
                return True
            if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                palette.execute_selected()
                return True
            if not ctrl and not alt:
                if palette.search_entry.is_focus():
                    return False
                palette.search_entry.grab_focus()
                return True
            return True

        if not ctrl or alt:
            return False

        if shift and keyval in (Gdk.KEY_P, Gdk.KEY_p):
            self.open_command_palette()
            return True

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
        # Ctrl+Shift+M: zoom temporário do painel focado (toggle).
        if shift and keyval in (Gdk.KEY_M, Gdk.KEY_m):
            self.toggle_pane_zoom()
            return True
        if shift and keyval in (Gdk.KEY_J, Gdk.KEY_j):
            self.focus_next_panel()
            return True
        if shift and keyval in (Gdk.KEY_K, Gdk.KEY_k):
            self.focus_previous_panel()
            return True
        # ----- Abas internas (Etapa 2.2) -----
        # N = nova aba; PageUp/PageDown = aba anterior/próxima;
        # F4 = fechar aba; R = renomear aba.
        if shift and keyval in (Gdk.KEY_N, Gdk.KEY_n):
            self.new_tab()
            return True
        if shift and keyval == Gdk.KEY_F4:
            self._close_active_tab()
            return True
        if shift and keyval in (Gdk.KEY_R, Gdk.KEY_r):
            self._rename_active_tab()
            return True
        if not shift and keyval == Gdk.KEY_Page_Up:
            self._cycle_active_tab(-1)
            return True
        if not shift and keyval == Gdk.KEY_Page_Down:
            self._cycle_active_tab(1)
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
        if self._palette_open:
            self.close_command_palette(False)
        self._closing = True
        self._cancel_save_timer()
        self._cancel_workspace_save_timer()
        self._save_workspace_now()
        if self._restore_warning_dialog is not None:
            try:
                self._restore_warning_dialog.destroy()
            except Exception:
                pass
            self._restore_warning_dialog = None
        if self._first_session_source:
            GLib.source_remove(self._first_session_source)
            self._first_session_source = 0
        if self._position_idle:
            GLib.source_remove(self._position_idle)
            self._position_idle = 0
        self._save_window_state()
        self.storage.save(self.settings)
        if self._agent_event_handler_id:
            try:
                self.agent_runtime.disconnect(self._agent_event_handler_id)
            except (TypeError, ValueError):
                pass
            self._agent_event_handler_id = 0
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
