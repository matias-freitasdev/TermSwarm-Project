"""Gerenciamento das sessões de terminal: criação, seleção e encerramento.

O gerenciador não depende da interface: mantém a lista ordenada de sessões, a
sessão ativa, a numeração sequencial e o controle dos encerramentos em
andamento (inclusive os que continuam após a janela ser fechada).
"""

from __future__ import annotations

import logging
import os
import shlex
import uuid
from typing import Callable

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GObject  # noqa: E402

from config.settings import Settings  # noqa: E402
from terminal.process_manager import ProcessManager  # noqa: E402
from terminal.shell_integration import ShellIntegration  # noqa: E402
from terminal.terminal_session import TerminalSession  # noqa: E402

log = logging.getLogger(__name__)


class SessionManager(GObject.GObject):
    """Cria, seleciona e encerra sessões independentes."""

    __gtype_name__ = "TermSwarmSessionManager"

    __gsignals__ = {
        "session-added": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "session-removed": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "session-closed": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "active-changed": (GObject.SignalFlags.RUN_LAST, None, (object,)),
        "spawn-failed": (GObject.SignalFlags.RUN_LAST, None, (str,)),
        "session-updated": (GObject.SignalFlags.RUN_LAST, None, (object,)),
    }

    def __init__(
        self,
        settings: Settings,
        shell_path: str,
        home: str,
        integration: ShellIntegration,
        process_manager: ProcessManager | None = None,
        instance_id: str | None = None,
        agent_runtime=None,
    ) -> None:
        super().__init__()
        self.settings = settings
        self.shell_path = shell_path
        self.home = home
        self.integration = integration
        self.process_manager = process_manager or ProcessManager()
        self.instance_id = instance_id or uuid.uuid4().hex[:12]
        self.agent_runtime = agent_runtime

        self.sessions: list[TerminalSession] = []
        self.active: TerminalSession | None = None
        self.shutting_down = False

        self._next_number = 1
        # Handlers do gerenciador conectados a cada sessão viva.
        self._handlers: dict[TerminalSession, list[int]] = {}
        # Sessões cujo encerramento assíncrono está em andamento.
        self._pending: set[TerminalSession] = set()
        self._shutdown_callbacks: list[Callable[[], None]] = []
        self._shutdown_notified = False

    # ------------------------------------------------------------ criação
    def create_session(
        self,
        agent=None,
        *,
        initial_cwd: str | None = None,
        name: str | None = None,
    ) -> TerminalSession | None:
        """Cria uma sessão, adiciona-a à lista, seleciona-a e inicia o shell.

        Com ``agent`` (um :class:`agents.specs.AgentSpec`), prepara e executa o
        CLI real somente se ele estiver instalado; caso contrário retorna
        ``None`` sem criar sessão.  A numeração é monotônica durante toda a
        execução, inclusive entre terminais e sessões de agente.

        ``initial_cwd`` permite restaurar o diretório de trabalho (apenas se
        existir; caso contrário usa ``home``) e ``name`` preserva um nome
        personalizado/restaurado da sessão.
        """
        if self.shutting_down:
            return None
        if agent is not None:
            if self.agent_runtime is not None:
                executable = self.agent_runtime.find_executable(agent)
            else:
                executable = agent.find_executable()
            if executable is None:
                log.info("Agente não instalado; sessão não criada: %s", agent.command)
                return None

        working_cwd = self.home
        if initial_cwd:
            try:
                if os.path.isdir(initial_cwd):
                    working_cwd = initial_cwd
            except OSError:
                pass

        number = self._next_number
        self._next_number += 1
        token = f"{self.instance_id}-{number}"
        prepared = None
        if agent is None:
            default_name = f"Terminal {number}"
            initial_command = None
        else:
            default_name = agent.label
            if self.agent_runtime is not None:
                prepared = self.agent_runtime.prepare_session(agent, token, working_cwd)
                initial_command = prepared.command
            else:
                initial_command = shlex.quote(agent.command)

        custom_name = ""
        if isinstance(name, str):
            custom_name = "".join(
                ch for ch in name if ch >= " " and ch != "\x7f"
            ).strip()[:256]
        session_name = custom_name or default_name

        session = TerminalSession(
            number=number,
            token=token,
            home=self.home,
            shell_path=self.shell_path,
            integration=self.integration,
            process_manager=self.process_manager,
            settings=self.settings,
            name=session_name,
            agent_spec=agent,
            initial_command=initial_command,
            initial_cwd=working_cwd,
            extra_env=getattr(prepared, "env", None) if agent is not None else None,
        )
        self._handlers[session] = [
            session.connect("exited", self._on_session_exited),
            session.connect("spawn-failed", self._on_spawn_failed),
            session.connect("model-changed", self._on_session_model_changed),
        ]
        self.sessions.append(session)
        if agent is not None and self.agent_runtime is not None and prepared is not None:
            try:
                self.agent_runtime.attach_session(session, prepared)
            except Exception:  # pragma: no cover - proteção do runtime de agentes
                log.exception("Falha ao registrar sessão de agente %s", session_name)
        log.info("Nova sessão: %s (token=%s)", session.name, token)
        self.emit("session-added", session)
        self.set_active(session)
        session.start()
        return session

    # ------------------------------------------------------------ seleção
    def set_active(self, session: TerminalSession | None) -> None:
        """Define a sessão visível (``None`` apenas quando não há sessões)."""
        if self.shutting_down:
            return
        if session is not None and session not in self.sessions:
            return
        if session is self.active:
            return
        self.active = session
        self.emit("active-changed", session)

    def index_of(self, session: TerminalSession | None) -> int:
        if session is None or session not in self.sessions:
            return -1
        return self.sessions.index(session)

    def select_index(self, index: int) -> bool:
        """Seleciona a sessão pela posição atual na barra lateral."""
        if 0 <= index < len(self.sessions):
            self.set_active(self.sessions[index])
            return True
        return False

    def select_next(self) -> None:
        """Seleciona a próxima sessão, voltando ao início após a última."""
        count = len(self.sessions)
        if count == 0:
            return
        index = self.index_of(self.active)
        self.set_active(self.sessions[(index + 1) % count])

    def select_previous(self) -> None:
        """Seleciona a sessão anterior, voltando ao final após a primeira."""
        count = len(self.sessions)
        if count == 0:
            return
        index = self.index_of(self.active)
        self.set_active(self.sessions[(index - 1) % count])

    # ---------------------------------------------------------- encerramento
    def close_session(self, session: TerminalSession) -> None:
        """Encerra uma sessão e apenas os processos pertencentes a ela."""
        if self.shutting_down or session not in self.sessions:
            return
        index = self.sessions.index(session)
        was_active = session is self.active
        replacement: TerminalSession | None = None
        if was_active and len(self.sessions) > 1:
            if index + 1 < len(self.sessions):
                replacement = self.sessions[index + 1]
            else:
                replacement = self.sessions[index - 1]

        self.sessions.pop(index)
        log.info("Encerrando %s", session.name)
        if self.agent_runtime is not None:
            try:
                self.agent_runtime.detach_session(session)
            except Exception:  # pragma: no cover - proteção do runtime de agentes
                log.exception("Falha ao desanexar sessão de agente")
        self.emit("session-removed", session)
        self._track_termination(session)

        if was_active:
            self.active = replacement
            self.emit("active-changed", replacement)

    def _track_termination(self, session: TerminalSession) -> None:
        if session in self._pending:
            # Encerramento já iniciado; o finalizador cuidará do resto.
            return
        self._pending.add(session)
        session.terminate(lambda s=session: self._finalize_session(s))

    def _finalize_session(self, session: TerminalSession) -> None:
        if session not in self._pending:
            return
        self._pending.discard(session)
        if self.agent_runtime is not None:
            try:
                self.agent_runtime.detach_session(session)
            except Exception:
                pass
        for handler_id in self._handlers.pop(session, []):
            try:
                session.disconnect(handler_id)
            except (TypeError, ValueError):
                pass
        try:
            session.dispose()
        except Exception:  # pragma: no cover - limpeza defensiva
            log.exception("Erro ao liberar recursos de %s", session.name)
        self._maybe_finish_shutdown()

    # ------------------------------------------------------------- eventos
    def _on_session_exited(self, session: TerminalSession, status: int) -> None:
        if self.shutting_down or session not in self.sessions:
            return
        log.info("Shell de %s encerrado naturalmente (status=%s)", session.name, status)
        self.close_session(session)

    def _on_spawn_failed(self, session: TerminalSession, message: str) -> None:
        log.error("Falha ao iniciar o shell de %s: %s", session.name, message)
        if self.shutting_down:
            return
        self.emit("spawn-failed", message)
        if session in self.sessions:
            self.close_session(session)

    def _on_session_model_changed(self, session: TerminalSession) -> None:
        if session in self.sessions:
            self.emit("session-updated", session)

    # ---------------------------------------------------------- preferências
    def update_settings(self, settings: Settings) -> None:
        """Aplica novas preferências visuais às sessões ativas."""
        self.settings = settings
        for session in self.sessions:
            session.apply_settings(settings)

    # ------------------------------------------------------- desligamento
    def shutdown(self, callback: Callable[[], None] | None = None) -> None:
        """Encerra todas as sessões e processos; chama ``callback`` ao concluir.

        Inclui encerramentos que já estavam em andamento (sessões fechadas
        pouco antes de a janela ser fechada).
        """
        if callback is not None:
            self._shutdown_callbacks.append(callback)
        if self.shutting_down:
            self._maybe_finish_shutdown()
            return
        self.shutting_down = True
        sessions = list(self.sessions)
        self.sessions.clear()
        self.active = None
        for session in sessions:
            if self.agent_runtime is not None:
                try:
                    self.agent_runtime.detach_session(session)
                except Exception:
                    pass
            self._track_termination(session)
        self._maybe_finish_shutdown()

    def _maybe_finish_shutdown(self) -> None:
        if not self.shutting_down or self._shutdown_notified:
            return
        if self._pending:
            return
        self._shutdown_notified = True
        callbacks = self._shutdown_callbacks
        self._shutdown_callbacks = []
        for callback in callbacks:
            try:
                callback()
            except Exception:  # pragma: no cover - proteção do laço principal
                log.exception("Erro no callback de desligamento")
