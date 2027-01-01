"""Ciclo de vida dos painéis split — terminais independentes da mesma sessão.

Cada painel adicional possui seu próprio :class:`TerminalSession` (VTE, PTY,
shell e processo próprios), exatamente como as sessões principais.  A diferença
é que painéis **não** são adicionados a ``SessionManager.sessions`` — por isso
não ganham uma entrada extra na barra lateral, conforme a regra da Etapa 1:
"os painéis devem pertencer à mesma sessão principal; não criar uma nova sessão
principal na sidebar para cada divisão".

Para que isso não gere processos órfãos, este registro acompanha cada painel,
sua sessão principal de origem e garante:

* fechamento de um painel encerra **apenas** os processos daquele token
  (via ``TerminalSession.terminate`` / ``ProcessManager``);
* fechamento da sessão principal encerra todos os painéis do seu grupo
  (:meth:`close_group`);
* encerramento da aplicação aguarda o término de todos os painéis
  (:meth:`shutdown_all`), permitindo à janela combinar esta barreira com a do
  ``SessionManager`` antes de sair.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

from config.settings import Settings
from terminal.process_manager import ProcessManager
from terminal.shell_integration import ShellIntegration
from terminal.terminal_session import TerminalSession

log = logging.getLogger(__name__)


class PanelManager:
    """Registro e encerramento controlado dos terminais de painel."""

    def __init__(
        self,
        session_manager,
        *,
        shell_path: str,
        home: str,
        integration: ShellIntegration,
        process_manager: ProcessManager,
        settings: Settings,
    ) -> None:
        self._session_manager = session_manager
        self.shell_path = shell_path
        self.home = home
        self.integration = integration
        self.process_manager = process_manager
        self.settings = settings

        # token do painel -> TerminalSession
        self._panels: dict[str, TerminalSession] = {}
        # token do painel -> token da sessão principal dona
        self._parent: dict[str, str] = {}
        # token da sessão principal -> tokens dos painéis (ordem de criação)
        self._groups: dict[str, list[str]] = {}
        # painéis cujo encerramento já foi iniciado
        self._closing: set[str] = set()
        self._next_number = 1
        # Numeração independente para terminais-raiz de abas internas.
        self._next_tab_number = 1
        # Metadados de cada terminal auxiliar: tipo ("pane" | "tab-root")
        # e aba interna à qual pertence (quando aplicável).
        self._kind: dict[str, str] = {}
        self._tab_id: dict[str, str | None] = {}

        # Callback opcional: (token, parent_token, tab_id, kind) -> None,
        # chamado depois que o terminal auxiliar foi encerrado e descartado.
        self.on_panel_closed: Optional[Callable[..., None]] = None

    # ------------------------------------------------------------- consulta
    def is_panel(self, token: Optional[str]) -> bool:
        return token is not None and token in self._panels

    def get(self, token: str) -> Optional[TerminalSession]:
        return self._panels.get(token)

    def parent_of(self, token: str) -> Optional[str]:
        return self._parent.get(token)

    def panels_for(self, parent_token: str) -> list[str]:
        return list(self._groups.get(parent_token, ()))

    def all_tokens(self) -> list[str]:
        return list(self._panels)

    def __len__(self) -> int:
        return len(self._panels)

    # --------------------------------------------------------------- criação
    def create_panel(
        self,
        parent_session,
        *,
        tab_id: str | None = None,
        initial_cwd: str | None = None,
    ) -> TerminalSession:
        """Cria e inicia um terminal independente para um painel split."""
        number = self._next_number
        self._next_number += 1
        # O prefixo do instance_id mantém a correlação com a execução; o sufixo
        # "-pN" evita colisão com os tokens "-N" das sessões principais.
        token = f"{self._session_manager.instance_id}-p{number}"
        return self._create_auxiliary(
            parent_session,
            token=token,
            number=number,
            name=f"Painel {number}",
            kind="pane",
            tab_id=tab_id,
            initial_cwd=initial_cwd,
        )

    def create_tab_root(
        self,
        parent_session,
        *,
        tab_id: str,
        title: str | None = None,
        initial_cwd: str | None = None,
    ) -> TerminalSession:
        """Cria o terminal-raiz independente de uma aba interna extra."""
        number = self._next_tab_number
        self._next_tab_number += 1
        # Sufixo "-tabN" para não colidir com sessões ("-N") nem painéis
        # split ("-pN").
        token = f"{self._session_manager.instance_id}-tab{number}"
        return self._create_auxiliary(
            parent_session,
            token=token,
            number=number,
            name=title or f"Aba {number + 1}",
            kind="tab-root",
            tab_id=tab_id,
            initial_cwd=initial_cwd,
        )

    def _create_auxiliary(
        self,
        parent_session,
        *,
        token: str,
        number: int,
        name: str,
        kind: str,
        tab_id: str | None,
        initial_cwd: str | None = None,
    ) -> TerminalSession:
        session = TerminalSession(
            number=number,
            token=token,
            home=self.home,
            shell_path=self.shell_path,
            integration=self.integration,
            process_manager=self.process_manager,
            settings=self.settings,
            name=name,
            agent_spec=None,
            initial_command=None,
            initial_cwd=initial_cwd,
        )
        # Tanto a saída natural do shell (exit) quanto uma falha de spawn
        # removem o terminal auxiliar pela mesma via de encerramento.
        session.connect("exited", self._on_panel_session_ended)
        session.connect("spawn-failed", self._on_panel_session_ended)

        self._panels[token] = session
        self._parent[token] = parent_session.token
        self._groups.setdefault(parent_session.token, []).append(token)
        self._kind[token] = kind
        self._tab_id[token] = tab_id

        log.info(
            "Novo terminal auxiliar %s (token=%s, kind=%s, aba=%s) "
            "vinculado à sessão %s",
            session.name,
            token,
            kind,
            tab_id,
            parent_session.token,
        )
        session.start()
        return session

    def kind_of(self, token: str) -> str | None:
        """Tipo do terminal auxiliar: ``pane``, ``tab-root`` ou ``None``."""
        return self._kind.get(token)

    def tab_of(self, token: str) -> str | None:
        """Id da aba interna dona do terminal auxiliar (se houver)."""
        return self._tab_id.get(token)

    def set_tab_id(self, token: str, tab_id: str) -> None:
        """Vincula um terminal auxiliar a uma aba interna (após criá-la)."""
        if token in self._panels:
            self._tab_id[token] = tab_id

    def _on_panel_session_ended(self, session: TerminalSession, *_args) -> None:
        # O shell encerrou sozinho (ou falhou ao iniciar): garante a limpeza.
        self.close_panel(session.token)

    # ----------------------------------------------------------- encerramento
    def _terminate_and_finalize(
        self, token: str, after: Optional[Callable[[], None]] = None
    ) -> None:
        """Encerra o processo de um terminal auxiliar e descarta o registro."""
        session = self._panels.get(token)
        if session is None:
            if after is not None:
                after()
            return

        if token in self._closing:
            # Encerramento já em andamento: apenas anexa o callback.
            if after is not None:
                session.terminate(after)
            return

        self._closing.add(token)

        def after_terminate() -> None:
            self._finalize(token)
            if after is not None:
                try:
                    after()
                except Exception:  # pragma: no cover - proteção do laço
                    log.exception("Erro no callback de encerramento de %s", token)

        session.terminate(after_terminate)

    def close_panel(
        self, token: str, done: Optional[Callable[[], None]] = None
    ) -> None:
        """Encerra o processo do painel split e notifica a UI para colapso."""
        parent_token = self._parent.get(token)
        tab_id = self._tab_id.get(token)
        kind = self._kind.get(token)

        def after() -> None:
            if done is not None:
                try:
                    done()
                except Exception:  # pragma: no cover - proteção do laço
                    log.exception("Erro no callback de fechamento do painel")
            if self.on_panel_closed is not None:
                try:
                    self.on_panel_closed(token, parent_token, tab_id, kind)
                except Exception:  # pragma: no cover - proteção do laço
                    log.exception("Erro ao notificar painel fechado")

        self._terminate_and_finalize(token, after)

    def close_tab(
        self, tab_id: str, done: Optional[Callable[[], None]] = None
    ) -> None:
        """Encerra todos os terminais (raiz e painéis) de uma aba interna.

        Diferente de :meth:`close_panel`, não dispara ``on_panel_closed``:
        quem remove a aba/árvore é a própria UI de abas.
        """
        tokens = [token for token, owner in self._tab_id.items() if owner == tab_id]
        if not tokens:
            if done is not None:
                done()
            return

        remaining = set(tokens)

        def one_done(token: str) -> None:
            remaining.discard(token)
            if not remaining and done is not None:
                done()

        for token in tokens:
            self._terminate_and_finalize(token, lambda t=token: one_done(t))

    def _finalize(self, token: str) -> None:
        session = self._panels.pop(token, None)
        parent = self._parent.pop(token, None)
        self._kind.pop(token, None)
        self._tab_id.pop(token, None)
        if parent is not None and parent in self._groups:
            try:
                self._groups[parent].remove(token)
            except ValueError:
                pass
            if not self._groups[parent]:
                self._groups.pop(parent, None)
        self._closing.discard(token)
        if session is not None:
            try:
                session.dispose()
            except Exception:  # pragma: no cover - limpeza defensiva
                log.exception("Erro ao descartar sessão auxiliar %s", token)

    def close_group(
        self, parent_token: str, done: Optional[Callable[[], None]] = None
    ) -> None:
        """Encerra todos os painéis pertencentes à sessão principal."""
        tokens = self.panels_for(parent_token)
        if not tokens:
            if done is not None:
                done()
            return

        remaining = set(tokens)

        def one_finished(token: str) -> None:
            remaining.discard(token)
            if not remaining and done is not None:
                done()

        for token in tokens:
            self.close_panel(token, done=lambda t=token: one_finished(t))

    def shutdown_all(self, done: Optional[Callable[[], None]] = None) -> None:
        """Encerra todos os painéis de todas as sessões (fechamento do app)."""
        tokens = list(self._panels)
        if not tokens:
            if done is not None:
                done()
            return

        remaining = set(tokens)

        def one_finished(token: str) -> None:
            remaining.discard(token)
            if not remaining and done is not None:
                done()

        for token in tokens:
            self.close_panel(token, done=lambda t=token: one_finished(t))
