"""Modelo de abas internas das sessões principais (Etapa 2.1).

Cada sessão principal (uma linha na barra lateral) pode ter várias abas de
terminal independentes.  Esta camada é **pura**: não importa GTK/VTE nem
cria processos.  Ela apenas mantém, por sessão:

* a lista ordenada de abas (:class:`Tab`);
* a aba ativa;
* numeração e títulos (renomeação);
* o token do terminal-raiz de cada aba (a primeira aba reaproveita o
  ``TerminalSession`` principal — a "aba âncora"; as demais têm um terminal
  auxiliar criado pela camada de integração);
* o índice reverso ``root_token -> tab_id``.

A árvore de painéis (splits) de cada aba continua sendo responsabilidade do
``ui.pane_tree.PaneTree``, e o ciclo de vida dos processos fica com
``SessionManager`` (terminal principal) e ``PanelManager`` (terminais
auxiliares).  Este módulo não duplica essas responsabilidades.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


class AnchorTabProtected(Exception):
    """Tentativa de fechar a aba âncora de uma sessão.

    A aba âncora é ligada ao ``TerminalSession`` do ``SessionManager`` (a
    sessão exibida na sidebar, com agente/quota).  Ela não é fechada
    individualmente: o encerramento da sessão principal encerra todas as
    abas e painéis.
    """


@dataclass
class Tab:
    """Uma aba de terminal dentro de uma sessão principal."""

    id: str
    session_token: str
    number: int
    title: str
    root_token: str
    is_anchor: bool = False
    # Depois que o usuário renomeia, o título não deve mais ser substituído
    # automaticamente (ex.: pelo nome dinâmico de uma sessão de agente).
    custom_title: bool = False
    # Estado visual de notificação do agente (None, completed, authorization,
    # interaction ou error).  Vive no modelo para sobreviver à reconstrução dos
    # chips pelo TabStrip.
    notification_kind: str | None = None
    notification_summary: str = ""


class TabManager:
    """Estado e regras das abas, sem dependência de interface."""

    def __init__(self, id_template: str = "{session}-t{number}") -> None:
        self._id_template = id_template
        # token da sessão principal -> abas ordenadas
        self._tabs: dict[str, list[Tab]] = {}
        # token da sessão principal -> id da aba ativa
        self._active: dict[str, str] = {}
        # numeração monotônica por sessão (não reutiliza números de abas
        # fechadas, preservando títulos/ids estáveis durante a execução)
        self._counters: dict[str, int] = {}
        # índices globais
        self._by_id: dict[str, Tab] = {}
        self._root_index: dict[str, str] = {}

    # ------------------------------------------------------------- utilidades
    def _make_id(self, session_token: str, number: int) -> str:
        return self._id_template.format(session=session_token, number=number)

    def _require_session(self, session_token: str) -> list[Tab]:
        tabs = self._tabs.get(session_token)
        if tabs is None:
            raise KeyError(f"sessão sem abas registradas: {session_token!r}")
        return tabs

    # --------------------------------------------------------------- registro
    def register_anchor(
        self,
        session_token: str,
        root_token: str,
        title: str | None = None,
    ) -> Tab:
        """Registra a primeira aba (âncora) de uma sessão.

        É idempotente: se a âncora já existir para a sessão, retorna a
        instância existente sem criar outra.
        """
        existing = self._tabs.get(session_token)
        if existing:
            for tab in existing:
                if tab.is_anchor:
                    return tab
            # Sessão com abas mas sem âncora não deveria ocorrer; protege.
            raise RuntimeError(f"sessão {session_token!r} sem aba âncora")

        number = 1
        tab = Tab(
            id=self._make_id(session_token, number),
            session_token=session_token,
            number=number,
            title=(title or "Aba 1"),
            root_token=root_token,
            is_anchor=True,
        )
        self._tabs[session_token] = [tab]
        self._counters[session_token] = number
        self._active[session_token] = tab.id
        self._by_id[tab.id] = tab
        self._root_index[root_token] = tab.id
        log.debug("Aba âncora registrada: %s (%s)", tab.id, root_token)
        return tab

    def create_tab(
        self,
        session_token: str,
        root_token: str,
        title: str | None = None,
        *,
        activate: bool = True,
    ) -> Tab:
        """Registra uma aba adicional com um terminal-raiz já criado.

        O chamador (camada de integração) é responsável por criar o
        terminal/processo correspondente via ``PanelManager`` antes de
        registrar a aba.
        """
        tabs = self._require_session(session_token)
        number = self._counters.get(session_token, 1) + 1
        self._counters[session_token] = number

        tab = Tab(
            id=self._make_id(session_token, number),
            session_token=session_token,
            number=number,
            title=(title or f"Aba {number}"),
            root_token=root_token,
            is_anchor=False,
        )
        tabs.append(tab)
        self._by_id[tab.id] = tab
        self._root_index[root_token] = tab.id
        if activate:
            self._active[session_token] = tab.id
        log.debug("Nova aba: %s (%s) na sessão %s", tab.id, root_token, session_token)
        return tab

    # --------------------------------------------------------------- consultas
    def tabs_for(self, session_token: str) -> list[Tab]:
        return list(self._tabs.get(session_token, ()))

    def get(self, tab_id: str) -> Tab | None:
        return self._by_id.get(tab_id)

    def is_anchor(self, tab_id: str) -> bool:
        tab = self._by_id.get(tab_id)
        return bool(tab is not None and tab.is_anchor)

    def count(self, session_token: str) -> int:
        return len(self._tabs.get(session_token, ()))

    def active_tab_id(self, session_token: str) -> str | None:
        return self._active.get(session_token)

    def active_tab(self, session_token: str) -> Tab | None:
        active_id = self._active.get(session_token)
        if active_id is None:
            return None
        return self._by_id.get(active_id)

    def tab_id_for_root(self, root_token: str) -> str | None:
        return self._root_index.get(root_token)

    def anchor_tab(self, session_token: str) -> Tab | None:
        """Retorna a aba âncora (terminal principal) de uma sessão."""
        for tab in self._tabs.get(session_token, []):
            if tab.is_anchor:
                return tab
        return None

    # ------------------------------------------------------------- notificações
    def set_notification(
        self,
        session_token: str,
        kind: str,
        summary: str = "",
        tab_id: str | None = None,
    ) -> Tab | None:
        """Registra um destaque de notificação em uma aba."""
        tab = self.get(tab_id) if tab_id else self.anchor_tab(session_token)
        if tab is None or tab.session_token != session_token:
            return None
        tab.notification_kind = str(kind or "") or None
        tab.notification_summary = str(summary or "")[:300]
        return tab

    def clear_notification(self, tab_id: str) -> Tab | None:
        """Remove o destaque de uma aba específica."""
        tab = self.get(tab_id)
        if tab is None:
            return None
        tab.notification_kind = None
        tab.notification_summary = ""
        return tab

    def clear_session_notifications(self, session_token: str) -> list[Tab]:
        """Remove destaques de todas as abas de uma sessão."""
        cleared: list[Tab] = []
        for tab in self._tabs.get(session_token, []):
            if tab.notification_kind is not None:
                tab.notification_kind = None
                tab.notification_summary = ""
                cleared.append(tab)
        return cleared

    # ----------------------------------------------------------------- seleção
    def set_active(self, tab_id: str) -> Tab:
        tab = self._by_id.get(tab_id)
        if tab is None:
            raise KeyError(f"aba inexistente: {tab_id!r}")
        self._active[tab.session_token] = tab.id
        return tab

    def select_next(self, session_token: str) -> Tab | None:
        return self._cycle(session_token, +1)

    def select_previous(self, session_token: str) -> Tab | None:
        return self._cycle(session_token, -1)

    def _cycle(self, session_token: str, delta: int) -> Tab | None:
        tabs = self._require_session(session_token)
        if not tabs:
            return None
        active_id = self._active.get(session_token)
        try:
            index = next(i for i, t in enumerate(tabs) if t.id == active_id)
        except StopIteration:
            index = 0
        index = (index + delta) % len(tabs)
        tab = tabs[index]
        self._active[session_token] = tab.id
        return tab

    # -------------------------------------------------------------- renomeação
    def rename(self, tab_id: str, title: str) -> Tab:
        tab = self._by_id.get(tab_id)
        if tab is None:
            raise KeyError(f"aba inexistente: {tab_id!r}")
        cleaned = (title or "").strip()
        if not cleaned:
            raise ValueError("o título da aba não pode ser vazio")
        tab.title = cleaned
        tab.custom_title = True
        return tab

    # ------------------------------------------------------------- fechamento
    def close_tab(self, tab_id: str) -> Tab:
        """Remove uma aba não-âncora e ativa a aba vizinha.

        O encerramento do processo/PTY correspondente é feito pelo
        chamador usando o ``root_token`` (e os painéis da aba, via
        ``PanelManager`` com ``tab_id``).  Aqui fica apenas o estado.
        """
        tab = self._by_id.get(tab_id)
        if tab is None:
            raise KeyError(f"aba inexistente: {tab_id!r}")
        if tab.is_anchor:
            raise AnchorTabProtected(
                "a aba âncora não pode ser fechada individualmente; "
                "encerre a sessão principal"
            )

        session_token = tab.session_token
        tabs = self._require_session(session_token)
        index = tabs.index(tab)
        tabs.pop(index)
        self._by_id.pop(tab.id, None)
        self._root_index.pop(tab.root_token, None)

        if self._active.get(session_token) == tab.id:
            # Após a remoção, o mesmo índice aponta para a próxima aba;
            # se a removida era a última, min() escolhe a anterior.
            neighbor_index = min(index, len(tabs) - 1)
            self._active[session_token] = tabs[neighbor_index].id

        log.debug("Aba fechada: %s", tab.id)
        return tab

    def close_session(self, session_token: str) -> list[Tab]:
        """Remove todas as abas de uma sessão (estado apenas).

        Retorna as abas removidas para a camada de integração encerrar os
        processos auxiliares.  O terminal âncora é encerrado pelo
        ``SessionManager``; os demais, pelo ``PanelManager``.
        """
        tabs = self._tabs.pop(session_token, [])
        self._active.pop(session_token, None)
        self._counters.pop(session_token, None)
        for tab in tabs:
            self._by_id.pop(tab.id, None)
            self._root_index.pop(tab.root_token, None)
        return tabs
