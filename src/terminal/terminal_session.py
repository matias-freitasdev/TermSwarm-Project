"""Uma sessão de terminal: widget VTE + shell próprio + diretório atual.

Cada instância possui seu próprio PTY, processo de shell, histórico visual e
estado.  A sessão não conhece a interface (barra lateral etc.); comunica
mudanças por sinais GObject.
"""

from __future__ import annotations

import logging
import os
import time

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
gi.require_version("Vte", "2.91")

from gi.repository import Gdk, GLib, GObject, Pango, Vte  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.themes import get_theme  # noqa: E402
from terminal.cwd_tracker import parse_osc7_uri  # noqa: E402
from terminal.process_manager import (  # noqa: E402
    ProcessManager,
    process_start_time,
)
from terminal.shell_integration import ShellIntegration  # noqa: E402

log = logging.getLogger(__name__)

# Paleta "TermSwarm Dark": fundo quase preto, texto claro e cores ANSI
# legíveis com detalhes em roxo claro.  Índices 0-7: normais; 8-15: brilhantes.
TERMINAL_FOREGROUND = "#e5e3f0"
TERMINAL_BACKGROUND = "#0f0f15"
TERMINAL_CURSOR = "#c9b8ff"
TERMINAL_CURSOR_TEXT = "#1a1528"
TERMINAL_HIGHLIGHT_BG = "#4a3d7a"
TERMINAL_HIGHLIGHT_FG = "#ffffff"
TERMINAL_PALETTE = (
    "#1f1f2b",  # preto
    "#e06c87",  # vermelho
    "#8fce8b",  # verde
    "#e3c07b",  # amarelo
    "#82a8ff",  # azul
    "#c39bf0",  # magenta
    "#6fd0d6",  # ciano
    "#c9c7d8",  # branco
    "#5d5c70",  # preto brilhante
    "#f48aa2",  # vermelho brilhante
    "#a9dd9f",  # verde brilhante
    "#f0d38c",  # amarelo brilhante
    "#9ec0ff",  # azul brilhante
    "#d7b7ff",  # magenta brilhante
    "#8ee6e6",  # ciano brilhante
    "#f5f3fc",  # branco brilhante
)

CWD_POLL_INTERVAL_MS = 1500
CWD_POLL_INITIAL_DELAY_MS = 300
ACTIVITY_EMIT_INTERVAL_S = 0.08


def _rgba(hex_color: str) -> Gdk.RGBA:
    color = Gdk.RGBA()
    if not color.parse(hex_color):
        log.warning("Cor inválida: %s", hex_color)
    return color


class TerminalSession(GObject.GObject):
    """Sessão independente de terminal."""

    __gtype_name__ = "TermSwarmTerminalSession"

    __gsignals__ = {
        "cwd-changed": (GObject.SignalFlags.RUN_LAST, None, (str,)),
        "activity": (GObject.SignalFlags.RUN_LAST, None, ()),
        "exited": (GObject.SignalFlags.RUN_LAST, None, (int,)),
        "spawn-failed": (GObject.SignalFlags.RUN_LAST, None, (str,)),
        "model-changed": (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(
        self,
        number: int,
        token: str,
        home: str,
        shell_path: str,
        integration: ShellIntegration,
        process_manager: ProcessManager,
        settings: Settings,
        *,
        name: str | None = None,
        agent_spec=None,
        initial_command: str | None = None,
        initial_cwd: str | None = None,
        extra_env: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.number = int(number)
        self.agent_spec = agent_spec
        self.agent_id = agent_spec.id if agent_spec is not None else None
        self.agent_name = agent_spec.label if agent_spec is not None else None
        self.model_id: str | None = None
        self.model_display: str | None = None
        self.name = name or f"Terminal {self.number}"
        self.token = token
        self.home = home
        self.shell_path = shell_path
        self.integration = integration
        self.process_manager = process_manager

        self.cwd = self._resolve_initial_cwd(initial_cwd)
        self.pid: int | None = None
        self.start_time: int | None = None
        self.exit_status: int | None = None
        self.state = "new"  # new | spawning | running | terminating | exited | closed

        self._spawn_pending = False
        self._spawn_done = False
        self._pending_initial_command = initial_command
        self.extra_env = dict(extra_env or {})
        self._terminate_when_spawned = False
        self._terminator = None
        self._terminate_callbacks: list = []
        self._osc7_seen = False
        self._cwd_poll_source = 0
        self._last_activity_emit = 0.0
        self._disposed = False
        self._terminal_destroyed = False
        self._handler_ids: list[int] = []

        self.terminal = Vte.Terminal()
        self._setup_terminal()
        self.apply_settings(settings)
        self._connect_terminal_signals()

    # ------------------------------------------------------------------ setup
    def _setup_terminal(self) -> None:
        terminal = self.terminal
        terminal.set_hexpand(True)
        terminal.set_vexpand(True)
        terminal.set_can_focus(True)
        terminal.set_cursor_blink_mode(Vte.CursorBlinkMode.ON)
        terminal.set_cursor_shape(Vte.CursorShape.BLOCK)
        terminal.set_scroll_on_output(False)
        terminal.set_scroll_on_keystroke(True)
        terminal.set_mouse_autohide(True)
        terminal.set_allow_hyperlink(True)
        terminal.set_rewrap_on_resize(True)
        terminal.set_input_enabled(True)
        terminal.set_bold_is_bright(False)
        # As cores sao aplicadas em apply_settings() a partir do tema salvo.

    def _resolve_initial_cwd(self, initial_cwd: str | None) -> str:
        """Diretório inicial do terminal, com fallback seguro se não existir."""
        for candidate in (initial_cwd, self.home, "/"):
            if not candidate:
                continue
            try:
                if os.path.isdir(candidate):
                    return candidate
            except OSError:
                continue
        return self.home or "/"

    def apply_theme_colors(self, theme_name: str | None = None) -> None:
        """Aplica ao VTE as cores de fundo, texto, cursor, seleção e paleta ANSI."""
        if theme_name is None:
            theme_name = getattr(getattr(self, "_settings", None), "theme_name", None)
        colors = get_theme(theme_name).terminal
        terminal = self.terminal
        terminal.set_colors(
            _rgba(colors.foreground),
            _rgba(colors.background),
            [_rgba(color) for color in colors.palette],
        )
        terminal.set_color_cursor(_rgba(colors.cursor))
        terminal.set_color_cursor_foreground(_rgba(colors.cursor_text))
        terminal.set_color_highlight(_rgba(colors.highlight_background))
        terminal.set_color_highlight_foreground(_rgba(colors.highlight_foreground))

    def _connect_terminal_signals(self) -> None:
        self._handler_ids = [
            self.terminal.connect(
                "current-directory-uri-changed", self._on_cwd_uri_changed
            ),
            self.terminal.connect("contents-changed", self._on_contents_changed),
            self.terminal.connect("child-exited", self._on_child_exited),
        ]

    def apply_settings(self, settings: Settings) -> None:
        """Aplica fonte, histórico e cores do tema (pode ser chamado a qualquer momento)."""
        self._settings = settings
        description = Pango.FontDescription()
        description.set_family(settings.font_family)
        description.set_size(int(settings.font_size) * Pango.SCALE)
        self.terminal.set_font(description)
        self.terminal.set_scrollback_lines(int(settings.scrollback_lines))
        self.apply_theme_colors(settings.theme_name)

    # ---------------------------------------------------------------- spawn
    def start(self) -> None:
        """Inicia o shell da sessão no PTY do VTE."""
        if self._spawn_pending or self._spawn_done or self._disposed:
            return
        self._spawn_pending = True
        self.state = "spawning"
        launch = self.integration.build_launch(
            self.shell_path,
            self.token,
            os.environ,
            extra_env=self.extra_env,
        )
        envv = [f"{key}={value}" for key, value in launch.env.items()]
        self.terminal.spawn_async(
            Vte.PtyFlags.DEFAULT,
            self.cwd,
            launch.argv,
            envv,
            GLib.SpawnFlags.DEFAULT,
            None,
            None,
            -1,
            None,
            self._on_spawned,
            None,
        )

    def _on_spawned(self, terminal, pid, error, user_data=None) -> None:
        self._spawn_pending = False
        self._spawn_done = True

        if self._disposed:
            # A sessão foi descartada antes de o shell existir: garante que
            # nenhum processo iniciado agora fique para trás.
            if error is None and pid and pid > 0:
                start = process_start_time(int(pid)) or 0
                self.pid = int(pid)
                self.start_time = start
                self.process_manager.terminate([self.token], {self.pid: start}, None)
            return

        if error is not None or not pid or pid <= 0:
            self.state = "failed"
            message = ""
            if error is not None:
                message = getattr(error, "message", None) or str(error)
            self.emit("spawn-failed", message or "falha desconhecida ao iniciar o shell")
            return

        self.pid = int(pid)
        self.start_time = process_start_time(self.pid) or 0
        self.state = "running"
        log.debug("Sessão %s iniciada (pid=%s)", self.name, self.pid)

        if self._terminate_when_spawned:
            self._start_termination()
            return
        self._feed_initial_command()
        if not self._osc7_seen:
            self._schedule_cwd_poll(CWD_POLL_INITIAL_DELAY_MS)

    def _feed_initial_command(self) -> None:
        """Digita o comando do agente no shell real já iniciado.

        O comando é enviado como entrada do terminal (como se digitado no
        prompt), mantendo o shell interativo ativo depois que o agente sair.
        """
        command = self._pending_initial_command
        self._pending_initial_command = None
        if not command or self._disposed:
            return
        payload = (command + "\r").encode("utf-8")
        try:
            self.terminal.feed_child(payload)
        except Exception:  # pragma: no cover - VTE/PTY indisponível
            log.exception("Falha ao iniciar o comando da sessão %s", self.name)

    def set_model(self, model_id: str | None, display: str | None = None) -> None:
        """Atualiza o modelo identificado do agente e o nome exibido."""
        model_id = model_id or None
        display = display or None
        if model_id == self.model_id and display == self.model_display:
            return
        self.model_id = model_id
        self.model_display = display
        if self.agent_spec is not None:
            if self.model_display:
                self.name = f"{self.agent_spec.label} — {self.model_display}"
            else:
                self.name = self.agent_spec.label
        self.emit("model-changed")

    # ---------------------------------------------------------------- cwd
    def _on_cwd_uri_changed(self, terminal) -> None:
        uri = terminal.get_current_directory_uri()
        path = parse_osc7_uri(uri)
        if not path:
            return
        self._osc7_seen = True
        self._stop_cwd_poll()
        self._set_cwd(path)

    def _set_cwd(self, path: str) -> None:
        if path and path != self.cwd:
            self.cwd = path
            self.emit("cwd-changed", path)

    def _schedule_cwd_poll(self, delay_ms: int) -> None:
        if self._osc7_seen or self._cwd_poll_source or self._disposed or not self.pid:
            return
        self._cwd_poll_source = GLib.timeout_add(delay_ms, self._poll_cwd)

    def _poll_cwd(self) -> bool:
        """Alternativa ao OSC 7 para shells sem integração (ex.: fish, dash).

        Lê ``/proc/<pid>/cwd`` do shell.  É usado apenas enquanto a sessão
        nunca tiver recebido um OSC 7, para não sobrescrever caminhos lógicos
        (com symlinks) reportados pelo próprio shell.
        """
        self._cwd_poll_source = 0
        if self._osc7_seen or self._disposed or not self.pid:
            return False
        if self.state not in ("running",):
            return False
        try:
            path = os.readlink(f"/proc/{self.pid}/cwd")
        except OSError:
            return False
        self._set_cwd(path)
        self._cwd_poll_source = GLib.timeout_add(CWD_POLL_INTERVAL_MS, self._poll_cwd)
        return False

    def _stop_cwd_poll(self) -> None:
        if self._cwd_poll_source:
            GLib.source_remove(self._cwd_poll_source)
            self._cwd_poll_source = 0

    # ------------------------------------------------------------- activity
    def _on_contents_changed(self, terminal) -> None:
        now = time.monotonic()
        if now - self._last_activity_emit < ACTIVITY_EMIT_INTERVAL_S:
            return
        self._last_activity_emit = now
        self.emit("activity")

    # --------------------------------------------------------------- exit
    def _on_child_exited(self, terminal, status) -> None:
        self.exit_status = int(status)
        if self.state in ("terminating", "closed") or self._terminate_when_spawned:
            return
        log.debug("Shell da sessão %s encerrou (status=%s)", self.name, status)
        self.state = "exited"
        self._stop_cwd_poll()
        self.emit("exited", int(status))

    # --------------------------------------------------------- foregound job
    def is_shell_foreground(self) -> bool:
        """``True`` quando o grupo de processos em primeiro plano é o do shell.

        Ou seja: o shell está no prompt (nenhum comando/TUI externo em primeiro
        plano).  Em caso de dúvida, responde ``True``.
        """
        if self.state != "running" or not self.pid:
            return True
        try:
            pty = self.terminal.get_pty()
            fd = pty.get_fd() if pty is not None else -1
            if fd < 0:
                return True
            foreground = os.tcgetpgrp(fd)
            try:
                shell_pgid = os.getpgid(self.pid)
            except OSError:
                shell_pgid = self.pid
            return foreground == shell_pgid
        except (OSError, AttributeError):
            return True

    # --------------------------------------------------------- termination
    def terminate(self, callback=None) -> None:
        """Encerra o shell e todos os processos da sessão, de forma assíncrona.

        ``callback`` é chamado (sem argumentos) quando o encerramento termina.
        Pode ser chamado mais de uma vez; todos os callbacks são respeitados.
        """
        if callback is not None:
            self._terminate_callbacks.append(callback)
        if self.state == "closed":
            self._flush_terminate_callbacks()
            return
        if self._terminator is not None:
            return
        self.state = "terminating"
        self._stop_cwd_poll()
        if self._spawn_pending:
            self._terminate_when_spawned = True
            return
        if not self._spawn_done:
            # Nunca chegou a ser iniciada: não há processos.
            self._finish_termination()
            return
        self._start_termination()

    def _start_termination(self) -> None:
        roots: dict[int, int] = {}
        if self.pid:
            roots[self.pid] = self.start_time if self.start_time is not None else 0
        self._terminator = self.process_manager.terminate(
            [self.token], roots, self._on_terminated
        )

    def _on_terminated(self, result) -> None:
        log.debug(
            "Sessão %s encerrada em %sms (forçado=%s, restantes=%s)",
            self.name,
            result.duration_ms,
            result.forced,
            result.remaining,
        )
        self._finish_termination()

    def _finish_termination(self) -> None:
        if self.state == "closed":
            self._flush_terminate_callbacks()
            return
        self.state = "closed"
        self._stop_cwd_poll()
        self._disconnect_terminal_signals()
        self._flush_terminate_callbacks()

    def _flush_terminate_callbacks(self) -> None:
        callbacks = self._terminate_callbacks
        self._terminate_callbacks = []
        for callback in callbacks:
            try:
                callback()
            except Exception:  # pragma: no cover - proteção do laço principal
                log.exception("Erro no callback de encerramento da sessão")

    def _disconnect_terminal_signals(self) -> None:
        ids = self._handler_ids
        self._handler_ids = []
        for handler_id in ids:
            try:
                self.terminal.disconnect(handler_id)
            except (TypeError, ValueError):
                pass

    # -------------------------------------------------------------- cleanup
    def notify_view_destroyed(self) -> None:
        """Chamado quando o widget do terminal é destruído pela interface."""
        self._terminal_destroyed = True
        self._disconnect_terminal_signals()

    def dispose(self) -> None:
        """Libera o widget VTE depois que o encerramento terminou."""
        self._disposed = True
        self._stop_cwd_poll()
        if not self._terminal_destroyed:
            self._terminal_destroyed = True
            try:
                self.terminal.destroy()
            except Exception:  # pragma: no cover - widget já finalizado
                pass
