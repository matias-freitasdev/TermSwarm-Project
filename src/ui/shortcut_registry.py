"""Registro central dos atalhos de teclado do TermSwarm.

Esta é a **fonte única de metadados** da Central de Atalhos (Etapa 2):
categorias, descrições, combinações e termos de busca.  Os atalhos em si
continuam sendo despachados pelo ``MainWindow._on_key_press`` (o handler
crítico de eventos não é reescrito); o teste
``tests/test_shortcuts_help.py`` garante que cada combinação registrada
corresponde ao comportamento real do handler e que nenhum atalho do
handler fica sem registro.

Por que os keyvals são inteiros do Gdk: permite que o teste de
correspondência construa eventos idênticos aos do GTK e que o próprio
registro ofereça um matcher reutilizável, sem duplicar listas de teclas.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # noqa: E402

from agents.specs import AGENTS, AGENTS_BY_ID  # noqa: E402
from config.settings import DEFAULT_FONT_SIZE, MAX_FONT_SIZE, MIN_FONT_SIZE  # noqa: E402
from config.themes import THEME_ORDER, THEMES  # noqa: E402


# ---------------------------------------------------------------------- tipos
def _fold_text(value: Any) -> str:
    """Minúsculas sem acentos, tolerante a valores vazios/ausentes."""
    text = "" if value is None else str(value)
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@dataclass(frozen=True)
class KeyCombo:
    """Uma combinação de teclas exibível e compatível com eventos reais.

    ``keyvals`` lista os keyvals do Gdk que disparam a mesma ação (aliases
    como ``plus``/``equal``/``KP_Add``).  Os flags espelham a condição do
    handler: ``shift=None`` significa *não importa* (atalhos de fonte não
    testam Shift); ``ctrl``/``alt`` são sempre exigidos como no código.
    """

    key_label: str
    keyvals: tuple[int, ...]
    ctrl: bool = True
    shift: bool | None = False
    alt: bool = False

    @property
    def modifiers(self) -> tuple[str, ...]:
        mods: list[str] = []
        if self.ctrl:
            mods.append("Ctrl")
        if self.shift:
            mods.append("Shift")
        if self.alt:
            mods.append("Alt")
        return tuple(mods)

    @property
    def tokens(self) -> tuple[str, ...]:
        """Tokens exibidos como keycaps individuais."""
        return (*self.modifiers, self.key_label)

    def matches_state(
        self, keyval: int, ctrl: bool, shift: bool, alt: bool
    ) -> bool:
        if keyval not in self.keyvals:
            return False
        if self.ctrl != ctrl or self.alt != alt:
            return False
        if self.shift is not None and self.shift != shift:
            return False
        return True


@dataclass(frozen=True)
class ShortcutEntry:
    """Um comando/atalho com metadados para atalhos e Command Palette.

    Os campos novos são opcionais e acrescentados ao final para manter
    compatibilidade com construções antigas do registro.
    """

    id: str
    category: str
    title: str
    description: str
    combos: tuple[KeyCombo, ...]
    context: str = ""
    keywords: tuple[str, ...] = field(default_factory=tuple)
    # Categoria visual da Command Palette (ver PALETTE_CATEGORIES).
    palette_category: str = ""
    # Predicado opcional de disponibilidade contextual (recebe a janela).
    availability: Callable[[object], bool] | None = None
    # Ação/argumento usados pela Command Palette para reutilizar callbacks.
    action: str = ""
    argument: object | None = None

    @property
    def display_shortcut(self) -> str:
        """Primeira combinação em formato textual (vazio se não houver)."""
        if not self.combos:
            return ""
        return "+".join(self.combos[0].tokens)

    @property
    def shortcut_labels(self) -> tuple[str, ...]:
        return tuple("+".join(combo.tokens) for combo in self.combos)

    def is_available(self, context: object | None) -> bool:
        """Sem contexto, apenas valida o predicado; com contexto, o avalia."""
        if self.availability is None or context is None:
            return True
        try:
            return bool(self.availability(context))
        except Exception:
            return False

    def search_text(self, category_label: str) -> str:
        keywords = " ".join(str(k) for k in (self.keywords or ()))
        palette_label = PALETTE_CATEGORY_LABELS.get(self.palette_category, "")
        parts = [
            self.title,
            self.description,
            self.context,
            category_label,
            palette_label,
            keywords,
        ]
        for combo in self.combos:
            # Formas com e sem separador para a busca por combinação.
            parts.append(" ".join(combo.tokens))
            parts.append("+".join(combo.tokens))
            parts.append(combo.key_label)
        return _fold_text(" ".join(str(part or "") for part in parts))


# ------------------------------------------------------------------ categorias
# Ordem de exibição exigida pelo SDD.
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("sessions", "Sessões"),
    ("tabs", "Abas internas"),
    ("panes", "Painéis e Split Terminal"),
    ("navigation", "Navegação"),
    ("terminal", "Terminal"),
    ("app", "Aplicativo e preferências"),
)

CATEGORY_LABELS: dict[str, str] = dict(CATEGORIES)

# Categorias exigidas pela Command Palette (ordem de exibição).  A Central de
# Atalhos continua usando CATEGORIES para não alterar a interface existente.
PALETTE_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("terminal", "Terminal"),
    ("tabs", "Abas"),
    ("panes", "Painéis"),
    ("agents", "Agentes"),
    ("workspaces", "Workspaces"),
    ("appearance", "Aparência"),
    ("settings", "Configurações"),
)
PALETTE_CATEGORY_LABELS: dict[str, str] = dict(PALETTE_CATEGORIES)
_PALETTE_CATEGORY_ORDER: dict[str, int] = {
    category_id: index
    for index, (category_id, _label) in enumerate(PALETTE_CATEGORIES)
}


# ------------------------------------------------- disponibilidade contextual
def _not_closing(context: object) -> bool:
    return not bool(getattr(context, "_closing", False))


def _active_session(context: object):
    manager = getattr(context, "manager", None)
    return getattr(manager, "active", None)


def _has_active_session(context: object) -> bool:
    return _not_closing(context) and _active_session(context) is not None


def _has_multiple_sessions(context: object) -> bool:
    if not _not_closing(context):
        return False
    manager = getattr(context, "manager", None)
    sessions = getattr(manager, "sessions", None) or ()
    return len(sessions) > 1


def _active_terminal_page(context: object):
    getter = getattr(context, "_active_terminal_page", None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            return None
    return None


def _has_active_page(context: object) -> bool:
    return _not_closing(context) and _active_terminal_page(context) is not None


def _has_selection(context: object) -> bool:
    page = _active_terminal_page(context)
    terminal = getattr(page, "terminal", None)
    if terminal is None:
        return False
    try:
        return bool(terminal.get_has_selection())
    except Exception:
        return False


def _active_tab(context: object):
    session = _active_session(context)
    tab_manager = getattr(context, "tab_manager", None)
    if session is None or tab_manager is None:
        return None
    try:
        return tab_manager.active_tab(session.token)
    except Exception:
        return None


def _has_extra_tab(context: object) -> bool:
    tab = _active_tab(context)
    return bool(tab is not None and not getattr(tab, "is_anchor", True))


def _has_split_workspace(context: object) -> bool:
    if not _not_closing(context):
        return False
    getter = getattr(context, "_active_workspace", None)
    if callable(getter):
        try:
            workspace = getter()
            if workspace is not None:
                return bool(workspace.has_aux_panels())
        except Exception:
            pass
    session = _active_session(context)
    checker = getattr(context, "session_has_split", None)
    if session is not None and callable(checker):
        try:
            return bool(checker(session))
        except Exception:
            return False
    return False


def _has_focused_panel(context: object) -> bool:
    if not _not_closing(context):
        return False
    token = getattr(context, "_active_panel_token", None)
    panel_manager = getattr(context, "panel_manager", None)
    if token is None or panel_manager is None:
        return False
    checker = getattr(panel_manager, "is_panel", None)
    if not callable(checker):
        return False
    try:
        return bool(checker(token))
    except Exception:
        return False


def _active_zoom_workspace(context: object):
    """SplitView da aba ativa que possui múltiplos painéis (ou None)."""
    if not _not_closing(context):
        return None
    getter = getattr(context, "_active_workspace", None)
    if not callable(getter):
        return None
    try:
        workspace = getter()
    except Exception:
        return None
    if workspace is None:
        return None
    # O zoom só existe em abas com divisões reais.
    has_panels = getattr(workspace, "has_aux_panels", None)
    if callable(has_panels):
        try:
            if not has_panels():
                return None
        except Exception:
            return None
    return workspace


def _can_maximize_pane(context: object) -> bool:
    workspace = _active_zoom_workspace(context)
    if workspace is None:
        return False
    try:
        return not bool(workspace.is_zoomed())
    except Exception:
        return getattr(workspace, "zoomed_token", None) is None


def _is_pane_zoomed(context: object) -> bool:
    workspace = _active_zoom_workspace(context)
    if workspace is None:
        return False
    try:
        return bool(workspace.is_zoomed())
    except Exception:
        return getattr(workspace, "zoomed_token", None) is not None


def _workspace_save_available(context: object) -> bool:
    return _has_active_session(context) and bool(
        getattr(context, "_workspace_save_enabled", True)
    )


def _agent_available(agent_id: str) -> Callable[[object], bool]:
    def check(context: object) -> bool:
        if not _not_closing(context):
            return False
        spec = AGENTS_BY_ID.get(agent_id)
        runtime = getattr(context, "agent_runtime", None)
        if spec is None or runtime is None:
            return False
        checker = getattr(runtime, "is_installed", None)
        if callable(checker):
            try:
                return bool(checker(spec))
            except Exception:
                return False
        finder = getattr(runtime, "find_executable", None)
        if callable(finder):
            try:
                return finder(spec) is not None
            except Exception:
                return False
        return False

    return check


def _font_reset_available(context: object) -> bool:
    settings = getattr(context, "settings", None)
    if settings is None:
        return True
    return int(getattr(settings, "font_size", DEFAULT_FONT_SIZE)) != DEFAULT_FONT_SIZE


def _font_available(delta: int | None = None) -> Callable[[object], bool] | None:
    if delta is None:
        return None

    def check(context: object) -> bool:
        settings = getattr(context, "settings", None)
        if settings is None:
            return True
        try:
            current = int(getattr(settings, "font_size", DEFAULT_FONT_SIZE))
        except Exception:
            return True
        if delta > 0:
            return current < MAX_FONT_SIZE
        return current > MIN_FONT_SIZE

    return check


def _session_exists(token: str) -> Callable[[object], bool]:
    def check(context: object) -> bool:
        manager = getattr(context, "manager", None)
        sessions = getattr(manager, "sessions", None) or ()
        return any(getattr(session, "token", None) == token for session in sessions)

    return check


def _tab_exists(tab_id: str) -> Callable[[object], bool]:
    def check(context: object) -> bool:
        tab_manager = getattr(context, "tab_manager", None)
        if tab_manager is None:
            return False
        try:
            return tab_manager.get(tab_id) is not None
        except Exception:
            return False

    return check


# ------------------------------------------------------------- atalhos (fonte)
def _k(key_label: str, *keyvals: int, shift: bool | None = False) -> KeyCombo:
    return KeyCombo(key_label=key_label, keyvals=tuple(keyvals), shift=shift)


def _ks(key_label: str, *keyvals: int) -> KeyCombo:
    """Combinação Ctrl+Shift."""
    return KeyCombo(key_label=key_label, keyvals=tuple(keyvals), shift=True)


def _plain(key_label: str, *keyvals: int) -> KeyCombo:
    """Tecla sem Ctrl (contextual de diálogos/Entry)."""
    return KeyCombo(
        key_label=key_label, keyvals=tuple(keyvals), ctrl=False, shift=False
    )


SHORTCUTS: tuple[ShortcutEntry, ...] = (
    # ------------------------------------------------------------ Sessões
    ShortcutEntry(
        id="session.new",
        category="sessions",
        palette_category="terminal",
        title="Nova sessão",
        description="Cria um novo terminal/sessão principal na barra lateral.",
        combos=(_ks("T", Gdk.KEY_T, Gdk.KEY_t),),
        keywords=("terminal", "nova", "criar"),
    ),
    ShortcutEntry(
        id="session.close_shift",
        category="sessions",
        palette_category="terminal",
        availability=_has_active_session,
        title="Encerrar sessão (atalho direto)",
        description=(
            "Abre o diálogo de encerramento da sessão ativa, mesmo quando há "
            "um programa em primeiro plano."
        ),
        combos=(_ks("W", Gdk.KEY_W, Gdk.KEY_w),),
        keywords=("fechar", "encerrar", "sessão", "terminal"),
    ),
    ShortcutEntry(
        id="session.close_context",
        category="sessions",
        palette_category="terminal",
        availability=_has_active_session,
        title="Encerrar sessão (contextual)",
        description=(
            "No prompt do shell, abre o diálogo de encerramento. Se houver um "
            "programa ou TUI em primeiro plano, o atalho é repassado ao programa."
        ),
        combos=(_k("W", Gdk.KEY_W, Gdk.KEY_w),),
        context="Comportamento depende do primeiro plano do terminal.",
        keywords=("fechar", "encerrar", "ctrl+w", "terminal"),
    ),
    # --------------------------------------------------------------- Abas
    ShortcutEntry(
        id="tab.new",
        category="tabs",
        palette_category="tabs",
        availability=_has_active_session,
        title="Nova aba interna",
        description="Cria uma aba interna independente dentro da sessão ativa.",
        combos=(_ks("N", Gdk.KEY_N, Gdk.KEY_n),),
        keywords=("aba", "nova aba", "guia"),
    ),
    ShortcutEntry(
        id="tab.prev",
        category="tabs",
        palette_category="tabs",
        availability=_has_active_session,
        title="Aba anterior",
        description="Ativa a aba interna anterior (navegação circular).",
        combos=(_k("Page Up", Gdk.KEY_Page_Up),),
        keywords=("aba", "anterior", "página"),
    ),
    ShortcutEntry(
        id="tab.next",
        category="tabs",
        palette_category="tabs",
        availability=_has_active_session,
        title="Próxima aba",
        description="Ativa a próxima aba interna (navegação circular).",
        combos=(_k("Page Down", Gdk.KEY_Page_Down),),
        keywords=("aba", "próxima", "página"),
    ),
    ShortcutEntry(
        id="tab.close",
        category="tabs",
        palette_category="tabs",
        availability=_has_extra_tab,
        title="Fechar aba",
        description=(
            "Fecha a aba interna ativa. A aba âncora (terminal principal) é "
            "protegida e não pode ser fechada por este atalho."
        ),
        combos=(_ks("F4", Gdk.KEY_F4),),
        keywords=("aba", "fechar", "f4"),
    ),
    ShortcutEntry(
        id="tab.rename",
        category="tabs",
        palette_category="tabs",
        availability=_has_active_session,
        title="Renomear aba",
        description=(
            "Abre a edição inline do título da aba ativa. Pressione Enter para "
            "confirmar ou Esc para cancelar."
        ),
        combos=(_ks("R", Gdk.KEY_R, Gdk.KEY_r),),
        keywords=("aba", "renomear", "título", "editar"),
    ),
    # ------------------------------------------------- Painéis e Split
    ShortcutEntry(
        id="pane.split_vertical",
        category="panes",
        palette_category="panes",
        availability=_has_active_page,
        title="Dividir terminal na vertical",
        description=(
            "Cria um novo painel lado a lado com o terminal focado "
            "(divisor vertical)."
        ),
        combos=(_ks("E", Gdk.KEY_E, Gdk.KEY_e),),
        keywords=("split", "dividir", "vertical", "painel", "e"),
    ),
    ShortcutEntry(
        id="pane.split_horizontal",
        category="panes",
        palette_category="panes",
        availability=_has_active_page,
        title="Dividir terminal na horizontal",
        description=(
            "Cria um novo painel empilhado acima/abaixo do terminal focado "
            "(divisor horizontal)."
        ),
        combos=(_ks("O", Gdk.KEY_O, Gdk.KEY_o),),
        keywords=("split", "dividir", "horizontal", "painel", "o"),
    ),
    ShortcutEntry(
        id="pane.close",
        category="panes",
        palette_category="panes",
        availability=_has_focused_panel,
        title="Fechar painel dividido",
        description=(
            "Encerra o painel split focado e colapsa a divisão, preservando os "
            "demais painéis da aba."
        ),
        combos=(_ks("X", Gdk.KEY_X, Gdk.KEY_x),),
        keywords=("painel", "fechar", "split", "x"),
    ),
    ShortcutEntry(
        id="pane.maximize",
        category="panes",
        palette_category="panes",
        # Na palette este comando só aparece quando há divisão e nenhum zoom.
        # O atalho em si é um toggle e também restaura quando já ampliado.
        availability=_can_maximize_pane,
        title="Maximizar painel",
        description=(
            "Amplia temporariamente o painel focado para ocupar toda a área de "
            "terminais, ocultando os demais sem fechar nenhuma sessão. A "
            "estrutura de divisões e as proporções são preservadas; pressione "
            "Ctrl+Shift+M novamente ou use “Restaurar painéis” para voltar."
        ),
        combos=(_ks("M", Gdk.KEY_M, Gdk.KEY_m),),
        keywords=(
            "zoom", "maximizar", "maximizado", "maximizar painel", "expandir",
            "ampliar", "tela cheia", "fullscreen", "painel", "restaurar", "m",
        ),
    ),
    # --------------------------------------------------------- Navegação
    ShortcutEntry(
        id="nav.pane_next",
        category="navigation",
        palette_category="panes",
        availability=_has_split_workspace,
        title="Próximo painel",
        description="Move o foco para o próximo painel da aba atual.",
        combos=(_ks("J", Gdk.KEY_J, Gdk.KEY_j),),
        keywords=("navegar", "painel", "foco", "j"),
    ),
    ShortcutEntry(
        id="nav.pane_prev",
        category="navigation",
        palette_category="panes",
        availability=_has_split_workspace,
        title="Painel anterior",
        description="Move o foco para o painel anterior da aba atual.",
        combos=(_ks("K", Gdk.KEY_K, Gdk.KEY_k),),
        keywords=("navegar", "painel", "foco", "k"),
    ),
    ShortcutEntry(
        id="nav.session_next",
        category="navigation",
        palette_category="terminal",
        availability=_has_multiple_sessions,
        title="Próxima sessão",
        description="Seleciona a próxima sessão principal (navegação circular).",
        combos=(_k("Tab", Gdk.KEY_Tab),),
        keywords=("sessão", "próxima", "tab", "alternar"),
    ),
    ShortcutEntry(
        id="nav.session_prev",
        category="navigation",
        palette_category="terminal",
        availability=_has_multiple_sessions,
        title="Sessão anterior",
        description="Seleciona a sessão principal anterior (navegação circular).",
        combos=(
            _ks("Tab", Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Tab),
        ),
        keywords=("sessão", "anterior", "tab", "alternar"),
    ),
    ShortcutEntry(
        id="nav.session_index",
        category="navigation",
        palette_category="terminal",
        availability=_has_multiple_sessions,
        title="Ir para a sessão 1, 2 ou 3",
        description="Seleciona diretamente uma das três primeiras sessões.",
        combos=(
            _k("1", Gdk.KEY_1),
            _k("2", Gdk.KEY_2),
            _k("3", Gdk.KEY_3),
        ),
        keywords=("sessão", "número", "índice", "1", "2", "3"),
    ),
    # ---------------------------------------------------------- Terminal
    ShortcutEntry(
        id="terminal.copy",
        category="terminal",
        palette_category="terminal",
        availability=_has_selection,
        title="Copiar",
        description="Copia a seleção de texto do terminal para a área de transferência.",
        combos=(_ks("C", Gdk.KEY_C, Gdk.KEY_c),),
        keywords=("copiar", "copy", "clipboard"),
    ),
    ShortcutEntry(
        id="terminal.paste",
        category="terminal",
        palette_category="terminal",
        availability=_has_active_page,
        title="Colar",
        description="Cola o conteúdo da área de transferência no terminal.",
        combos=(_ks("V", Gdk.KEY_V, Gdk.KEY_v),),
        keywords=("colar", "paste", "clipboard"),
    ),
    # --------------------------------------------- Aplicativo/preferências
    ShortcutEntry(
        id="app.font_increase",
        category="app",
        palette_category="appearance",
        availability=_font_available(1),
        title="Aumentar fonte",
        description="Aumenta o tamanho da fonte do terminal.",
        combos=(
            KeyCombo(
                key_label="+",
                keyvals=(Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add),
                shift=None,
            ),
        ),
        keywords=("fonte", "zoom", "aumentar", "tamanho"),
    ),
    ShortcutEntry(
        id="app.font_decrease",
        category="app",
        palette_category="appearance",
        availability=_font_available(-1),
        title="Diminuir fonte",
        description="Diminui o tamanho da fonte do terminal.",
        combos=(
            KeyCombo(
                key_label="−",
                keyvals=(Gdk.KEY_minus, Gdk.KEY_KP_Subtract),
                shift=None,
            ),
        ),
        keywords=("fonte", "zoom", "diminuir", "tamanho"),
    ),
    ShortcutEntry(
        id="app.font_reset",
        category="app",
        palette_category="appearance",
        title="Restaurar fonte padrão",
        description="Volta o tamanho da fonte para o valor padrão.",
        combos=(
            KeyCombo(
                key_label="0",
                keyvals=(Gdk.KEY_0, Gdk.KEY_KP_0),
                shift=None,
            ),
        ),
        keywords=("fonte", "zoom", "reset", "padrão", "fonte", "tamanho", "reset"),
    ),
    ShortcutEntry(
        id="palette.open",
        category="app",
        palette_category="settings",
        title="Abrir Command Palette",
        description=(
            "Abre a central de comandos para buscar e executar rapidamente "
            "ações do TermSwarm."
        ),
        combos=(_ks("P", Gdk.KEY_P, Gdk.KEY_p),),
        keywords=(
            "palette", "paleta", "command palette", "comandos", "buscar",
            "pesquisar", "central de comandos", "atalho",
        ),
    ),
    ShortcutEntry(
        id="app.dialog_cancel",
        category="app",
        palette_category="settings",
        title="Cancelar / fechar diálogo",
        description=(
            "Fecha diálogos de confirmação e cancela a edição inline do nome "
            "da aba."
        ),
        combos=(_plain("Esc", Gdk.KEY_Escape),),
        keywords=("esc", "escape", "cancelar", "fechar", "diálogo", "diálogo", "cancelar", "fechar"),
    ),
)


# ------------------------------------------- comandos adicionais (palette)
# Ações já existentes no aplicativo, expostas na Command Palette sem atalho
# próprio.  Todos os callbacks são resolvidos pelo MainWindow (sem reimplementar
# funcionalidades).  Hosts de teste que não tenham o recurso recebem
# disponibilidade falsa.
EXTRA_COMMANDS: tuple[ShortcutEntry, ...] = (
    # ------------------------------------------------------------ Terminal
    ShortcutEntry(
        id="terminal.clear",
        category="terminal",
        palette_category="terminal",
        title="Limpar terminal",
        description=(
            "Limpa o conteúdo visível do terminal ativo, preservando o "
            "processo, o histórico e o prompt."
        ),
        combos=(),
        keywords=("limpar", "clear", "tela", "terminal", "console"),
        availability=_has_active_page,
        action="terminal.clear",
    ),
    ShortcutEntry(
        id="terminal.select_all",
        category="terminal",
        palette_category="terminal",
        title="Selecionar tudo no terminal",
        description="Seleciona todo o conteúdo de texto do terminal ativo.",
        combos=(),
        keywords=("selecionar", "tudo", "select all", "terminal", "texto"),
        availability=_has_active_page,
        action="terminal.select_all",
    ),
    ShortcutEntry(
        id="terminal.focus",
        category="terminal",
        palette_category="terminal",
        title="Focar terminal ativo",
        description="Devolve o foco de teclado ao terminal ou painel ativo.",
        combos=(),
        keywords=("focar", "foco", "terminal", "painel", "teclado"),
        availability=_has_active_page,
        action="terminal.focus",
    ),
    # ------------------------------------------------------------ Painéis
    ShortcutEntry(
        id="pane.deactivate",
        category="panes",
        palette_category="panes",
        title="Fechar todos os painéis divididos",
        description=(
            "Encerra os painéis split da aba ativa e mantém apenas o "
            "terminal principal da aba."
        ),
        combos=(),
        keywords=("painel", "painéis", "split", "dividir", "fechar", "todos"),
        availability=_has_split_workspace,
        action="pane.deactivate",
    ),
    ShortcutEntry(
        id="pane.zoom_restore",
        category="panes",
        palette_category="panes",
        title="Restaurar painéis",
        description=(
            "Desfaz o zoom do painel maximizado e restaura a divisão original "
            "da aba, com os mesmos painéis, proporções, sessões, processos e "
            "conteúdo."
        ),
        # Mesma tecla do toggle: o atalho restaura quando há zoom.  Na palette
        # esta entrada só fica disponível durante o zoom.
        combos=(_ks("M", Gdk.KEY_M, Gdk.KEY_m),),
        keywords=(
            "zoom", "restaurar", "restaura", "voltar", "desfazer zoom",
            "maximizado", "painel", "painéis", "divisão", "m",
        ),
        availability=_is_pane_zoomed,
        action="pane.zoom_restore",
    ),
    # ------------------------------------------------------- Configurações
    ShortcutEntry(
        id="settings.preferences",
        category="settings",
        palette_category="settings",
        title="Abrir preferências",
        description=(
            "Abre as configurações do TermSwarm para tema, aparência, "
            "restauração de workspace e confirmações."
        ),
        combos=(),
        keywords=(
            "configurações", "configuracoes", "preferências", "preferencias",
            "ajustes", "settings", "abrir",
        ),
        action="settings.preferences",
    ),
    ShortcutEntry(
        id="settings.shortcuts",
        category="settings",
        palette_category="settings",
        title="Abrir Central de Atalhos",
        description=(
            "Abre a janela pesquisável com todos os atalhos de teclado "
            "registrados."
        ),
        combos=(),
        keywords=(
            "atalhos", "atalho", "teclado", "shortcuts", "ajuda", "help",
            "central de atalhos",
        ),
        action="settings.shortcuts",
    ),
    # ------------------------------------------------------------ Workspaces
    ShortcutEntry(
        id="workspace.save",
        category="workspaces",
        palette_category="workspaces",
        title="Salvar workspace agora",
        description=(
            "Salva imediatamente sessões, abas, splits, proporções, "
            "diretórios, agentes e títulos personalizados no workspace."
        ),
        combos=(),
        keywords=(
            "workspace", "workspaces", "salvar", "persistir", "gravar",
            "ambiente", "sessões", "abas", "layout",
        ),
        availability=_workspace_save_available,
        action="workspace.save",
    ),
    # ------------------------------------------------------------ Agentes
    *tuple(
        ShortcutEntry(
            id=f"agent.open.{agent.id}",
            category="agents",
            palette_category="agents",
            title=f"Abrir sessão {agent.menu_label}",
            description=(
                f"Abre uma nova sessão com o agente {agent.menu_label}"
                + (f" ({agent.provider_label})" if agent.provider_label else "")
                + "."
            ),
            combos=(),
            keywords=(
                "agente", "agent", "abrir", "sessão", "sessao", "nova",
                agent.id, agent.label, agent.menu_label, agent.command,
                agent.provider_label,
            ),
            availability=_agent_available(agent.id),
            action="agent.open",
            argument=agent.id,
        )
        for agent in AGENTS
    ),
    # ------------------------------------------------------------ Aparência
    *tuple(
        ShortcutEntry(
            id=f"appearance.theme.{theme_id}",
            category="appearance",
            palette_category="appearance",
            title=f"Usar tema {THEMES[theme_id].label}",
            description=(
                f"Aplica o tema {THEMES[theme_id].label} em toda a interface "
                "e nos terminais."
            ),
            combos=(),
            keywords=(
                "tema", "temas", "theme", "aparência", "aparencia", "visual",
                "cores", theme_id, THEMES[theme_id].label, "selecionar",
                "escolher", "trocar",
            ),
            action="appearance.theme",
            argument=theme_id,
        )
        for theme_id in THEME_ORDER
    ),
    ShortcutEntry(
        id="appearance.theme.next",
        category="appearance",
        palette_category="appearance",
        title="Alternar para o próximo tema",
        description="Troca para o próximo tema disponível em sequência.",
        combos=(),
        keywords=(
            "tema", "temas", "theme", "alternar", "trocar", "próximo",
            "proximo", "ciclo", "aparência", "aparencia",
        ),
        action="appearance.next_theme",
    ),
)


COMMANDS: tuple[ShortcutEntry, ...] = SHORTCUTS + EXTRA_COMMANDS


# ------------------------------------------- comandos contextuais dinâmicos
def _dynamic_session_commands(context: object) -> list[ShortcutEntry]:
    manager = getattr(context, "manager", None)
    sessions = list(getattr(manager, "sessions", None) or ())
    commands: list[ShortcutEntry] = []
    for session in sessions:
        token = getattr(session, "token", None)
        if not token:
            continue
        name = str(getattr(session, "name", None) or token)
        agent_spec = getattr(session, "agent_spec", None)
        agent_id = getattr(session, "agent_id", None) or getattr(agent_spec, "id", None)
        agent_label = (
            getattr(agent_spec, "label", None)
            or getattr(session, "agent_name", None)
            or ""
        )
        if agent_id:
            category = "agents"
            description = (
                f"Ativa, exibe e foca a sessão de agente {name}"
                + (f" ({agent_label})" if agent_label else "")
                + "."
            )
            extra_keywords = ("agente", "agent", str(agent_id), str(agent_label))
        else:
            category = "terminal"
            description = f"Ativa, exibe e foca a sessão {name} na barra lateral."
            extra_keywords = ()
        commands.append(
            ShortcutEntry(
                id=f"session.focus.{token}",
                category=category,
                palette_category=category,
                title=f"Focar sessão: {name}",
                description=description,
                combos=(),
                keywords=(
                    "sessão", "sessao", "focar", "foco", "selecionar",
                    "acessar", "ir para", "sidebar", "terminal", name,
                    *extra_keywords,
                ),
                availability=_session_exists(str(token)),
                action="session.focus",
                argument=str(token),
            )
        )
    return commands


def _dynamic_tab_commands(context: object) -> list[ShortcutEntry]:
    session = _active_session(context)
    tab_manager = getattr(context, "tab_manager", None)
    if session is None or tab_manager is None:
        return []
    try:
        tabs = list(tab_manager.tabs_for(session.token))
    except Exception:
        return []
    if len(tabs) <= 1:
        return []
    session_name = str(getattr(session, "name", None) or "")
    commands: list[ShortcutEntry] = []
    for tab in tabs:
        tab_id = getattr(tab, "id", None)
        if not tab_id:
            continue
        title = str(getattr(tab, "title", None) or tab_id)
        commands.append(
            ShortcutEntry(
                id=f"tab.focus.{tab_id}",
                category="tabs",
                palette_category="tabs",
                title=f"Focar aba: {title}",
                description=f"Ativa e exibe a aba {title} da sessão {session_name}.",
                combos=(),
                keywords=(
                    "aba", "abas", "tab", "focar", "foco", "alternar",
                    "selecionar", "ir para", title, session_name,
                ),
                availability=_tab_exists(str(tab_id)),
                action="tab.focus",
                argument=str(tab_id),
            )
        )
    return commands


def context_commands(context: object | None) -> tuple[ShortcutEntry, ...]:
    """Todos os comandos (estáticos + contextuais) para uma janela."""
    entries = list(COMMANDS)
    if context is not None:
        entries.extend(_dynamic_session_commands(context))
        entries.extend(_dynamic_tab_commands(context))
    return tuple(entries)


def _sort_palette_entries(
    entries: list[ShortcutEntry] | tuple[ShortcutEntry, ...],
) -> list[ShortcutEntry]:
    indexed = list(enumerate(entries))
    indexed.sort(
        key=lambda pair: (
            _PALETTE_CATEGORY_ORDER.get(pair[1].palette_category, 999),
            pair[0],
        )
    )
    return [entry for _index, entry in indexed]


# ------------------------------------------------------------- consultas
def entries_by_category(category_id: str) -> tuple[ShortcutEntry, ...]:
    return tuple(e for e in SHORTCUTS if e.category == category_id)


def get_entry(entry_id: str) -> ShortcutEntry | None:
    for entry in SHORTCUTS:
        if entry.id == entry_id:
            return entry
    return None


def get_command(command_id: str) -> ShortcutEntry | None:
    """Busca um comando (atalho ou comando adicional) pelo id."""
    for entry in COMMANDS:
        if entry.id == command_id:
            return entry
    return None


_MODIFIER_TOKENS = {"ctrl", "control", "shift", "alt", "cmd", "meta", "super"}


def normalize_query(query: str) -> str:
    """Normaliza a busca: minúsculas sem acentos, '+' vira espaço."""
    text = _fold_text(query).replace("+", " ")
    return " ".join(text.split())


def _combo_token_sets(entry: ShortcutEntry) -> list[set[str]]:
    return [
        {_fold_text(token) for token in combo.tokens}
        for combo in entry.combos
    ]


def _matches_chord(entry: ShortcutEntry, query_tokens: list[str]) -> bool:
    """Casa uma consulta de combinação (ex.: 'ctrl shift e') com os keycaps.

    Os tokens da consulta devem estar contidos nos keycaps de alguma combinação
    da entrada.  Modificadores omitidos na busca são tolerados (buscar
    ``ctrl e`` também encontra ``Ctrl+Shift+E``).
    """
    wanted = set(query_tokens)
    return any(wanted <= combo_tokens for combo_tokens in _combo_token_sets(entry))


def entry_matches(entry: ShortcutEntry, query: str) -> bool:
    normalized = normalize_query(query)
    if not normalized:
        return True
    tokens = normalized.split()

    # Consulta com modificador (Ctrl/Shift/Alt): intenção clara de buscar
    # pela combinação de teclas, não por texto descritivo.
    if any(token in _MODIFIER_TOKENS for token in tokens):
        return _matches_chord(entry, tokens)

    # Busca textual por nome/descrição/categoria/keywords e também pelos
    # keycaps.  Aceita descrição vazia/ausente sem quebrar o filtro.
    keywords = " ".join(str(k) for k in (entry.keywords or ()))
    text_haystack = _fold_text(
        " ".join(
            [
                str(entry.title or ""),
                str(entry.description or ""),
                str(entry.context or ""),
                CATEGORY_LABELS.get(entry.category, ""),
                PALETTE_CATEGORY_LABELS.get(entry.palette_category, ""),
                keywords,
                " ".join(
                    token
                    for combo in entry.combos
                    for token in combo.tokens
                ),
            ]
        )
    )
    text_haystack = " ".join(text_haystack.split())
    words = text_haystack.split()

    def _token_matches(token: str) -> bool:
        if token in text_haystack:
            return True
        # Também aceita consulta sem espaços para combinações/keycaps
        # ("ctrlshiftp"), mas apenas a partir do início de uma palavra para
        # evitar falsos positivos atravessando fronteiras ("mantém apenas").
        for start in range(len(words)):
            joined = ""
            for word in words[start:]:
                joined += word
                if joined.startswith(token):
                    return True
                if len(joined) >= len(token):
                    break
        return False

    return all(_token_matches(token) for token in tokens)


def search_shortcuts(query: str) -> tuple[ShortcutEntry, ...]:
    """Filtra entradas de atalho por texto/descrição/combinação."""
    return tuple(e for e in SHORTCUTS if entry_matches(e, query))


def available_commands(
    context: object | None = None,
    *,
    entries: tuple[ShortcutEntry, ...] | list[ShortcutEntry] | None = None,
) -> tuple[ShortcutEntry, ...]:
    """Comandos disponíveis no contexto atual, ordenados por categoria."""
    source = entries if entries is not None else context_commands(context)
    filtered = [
        entry
        for entry in source
        if context is None or entry.is_available(context)
    ]
    return tuple(_sort_palette_entries(filtered))


def search_commands(
    query: str = "",
    *,
    context: object | None = None,
    entries: tuple[ShortcutEntry, ...] | list[ShortcutEntry] | None = None,
) -> tuple[ShortcutEntry, ...]:
    """Filtra comandos (registro + contextuais) para a Command Palette."""
    source = available_commands(context, entries=entries)
    return tuple(entry for entry in source if entry_matches(entry, query))
