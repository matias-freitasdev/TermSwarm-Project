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

from dataclasses import dataclass, field

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk  # noqa: E402


# ---------------------------------------------------------------------- tipos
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
    """Um comando com uma ou mais combinações equivalentes."""

    id: str
    category: str
    title: str
    description: str
    combos: tuple[KeyCombo, ...]
    context: str = ""
    keywords: tuple[str, ...] = field(default_factory=tuple)

    def search_text(self, category_label: str) -> str:
        parts = [
            self.title,
            self.description,
            self.context,
            category_label,
            " ".join(self.keywords),
        ]
        for combo in self.combos:
            # Formas com e sem separador para a busca por combinação.
            parts.append(" ".join(combo.tokens))
            parts.append("+".join(combo.tokens))
            parts.append(combo.key_label)
        return " ".join(parts).lower()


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
        title="Nova sessão",
        description="Cria um novo terminal/sessão principal na barra lateral.",
        combos=(_ks("T", Gdk.KEY_T, Gdk.KEY_t),),
        keywords=("terminal", "nova", "criar"),
    ),
    ShortcutEntry(
        id="session.close_shift",
        category="sessions",
        title="Encerrar sessão (atalho direto)",
        description=(
            "Abre o diálogo de encerramento da sessão ativa, mesmo quando há "
            "um programa em primeiro plano."
        ),
        combos=(_ks("W", Gdk.KEY_W, Gdk.KEY_w),),
        keywords=("fechar", "encerrar", "sessão"),
    ),
    ShortcutEntry(
        id="session.close_context",
        category="sessions",
        title="Encerrar sessão (contextual)",
        description=(
            "No prompt do shell, abre o diálogo de encerramento. Se houver um "
            "programa ou TUI em primeiro plano, o atalho é repassado ao programa."
        ),
        combos=(_k("W", Gdk.KEY_W, Gdk.KEY_w),),
        context="Comportamento depende do primeiro plano do terminal.",
        keywords=("fechar", "encerrar", "ctrl+w"),
    ),
    # --------------------------------------------------------------- Abas
    ShortcutEntry(
        id="tab.new",
        category="tabs",
        title="Nova aba interna",
        description="Cria uma aba interna independente dentro da sessão ativa.",
        combos=(_ks("N", Gdk.KEY_N, Gdk.KEY_n),),
        keywords=("aba", "nova aba", "guia"),
    ),
    ShortcutEntry(
        id="tab.prev",
        category="tabs",
        title="Aba anterior",
        description="Ativa a aba interna anterior (navegação circular).",
        combos=(_k("Page Up", Gdk.KEY_Page_Up),),
        keywords=("aba", "anterior", "página"),
    ),
    ShortcutEntry(
        id="tab.next",
        category="tabs",
        title="Próxima aba",
        description="Ativa a próxima aba interna (navegação circular).",
        combos=(_k("Page Down", Gdk.KEY_Page_Down),),
        keywords=("aba", "próxima", "página"),
    ),
    ShortcutEntry(
        id="tab.close",
        category="tabs",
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
        title="Fechar painel dividido",
        description=(
            "Encerra o painel split focado e colapsa a divisão, preservando os "
            "demais painéis da aba."
        ),
        combos=(_ks("X", Gdk.KEY_X, Gdk.KEY_x),),
        keywords=("painel", "fechar", "split", "x"),
    ),
    # --------------------------------------------------------- Navegação
    ShortcutEntry(
        id="nav.pane_next",
        category="navigation",
        title="Próximo painel",
        description="Move o foco para o próximo painel da aba atual.",
        combos=(_ks("J", Gdk.KEY_J, Gdk.KEY_j),),
        keywords=("navegar", "painel", "foco", "j"),
    ),
    ShortcutEntry(
        id="nav.pane_prev",
        category="navigation",
        title="Painel anterior",
        description="Move o foco para o painel anterior da aba atual.",
        combos=(_ks("K", Gdk.KEY_K, Gdk.KEY_k),),
        keywords=("navegar", "painel", "foco", "k"),
    ),
    ShortcutEntry(
        id="nav.session_next",
        category="navigation",
        title="Próxima sessão",
        description="Seleciona a próxima sessão principal (navegação circular).",
        combos=(_k("Tab", Gdk.KEY_Tab),),
        keywords=("sessão", "próxima", "tab", "alternar"),
    ),
    ShortcutEntry(
        id="nav.session_prev",
        category="navigation",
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
        title="Copiar",
        description="Copia a seleção de texto do terminal para a área de transferência.",
        combos=(_ks("C", Gdk.KEY_C, Gdk.KEY_c),),
        keywords=("copiar", "copy", "clipboard"),
    ),
    ShortcutEntry(
        id="terminal.paste",
        category="terminal",
        title="Colar",
        description="Cola o conteúdo da área de transferência no terminal.",
        combos=(_ks("V", Gdk.KEY_V, Gdk.KEY_v),),
        keywords=("colar", "paste", "clipboard"),
    ),
    # --------------------------------------------- Aplicativo/preferências
    ShortcutEntry(
        id="app.font_increase",
        category="app",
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
        title="Restaurar fonte padrão",
        description="Volta o tamanho da fonte para o valor padrão.",
        combos=(
            KeyCombo(
                key_label="0",
                keyvals=(Gdk.KEY_0, Gdk.KEY_KP_0),
                shift=None,
            ),
        ),
        keywords=("fonte", "zoom", "reset", "padrão"),
    ),
    ShortcutEntry(
        id="app.dialog_cancel",
        category="app",
        title="Cancelar / fechar diálogo",
        description=(
            "Fecha diálogos de confirmação e cancela a edição inline do nome "
            "da aba."
        ),
        combos=(_plain("Esc", Gdk.KEY_Escape),),
        keywords=("esc", "escape", "cancelar", "fechar", "diálogo"),
    ),
)


# ------------------------------------------------------------- consultas
def entries_by_category(category_id: str) -> tuple[ShortcutEntry, ...]:
    return tuple(e for e in SHORTCUTS if e.category == category_id)


def get_entry(entry_id: str) -> ShortcutEntry | None:
    for entry in SHORTCUTS:
        if entry.id == entry_id:
            return entry
    return None


_MODIFIER_TOKENS = {"ctrl", "control", "shift", "alt", "cmd", "meta", "super"}


def normalize_query(query: str) -> str:
    """Normaliza a busca: minúsculas, '+' vira espaço, espaços colapsados."""
    text = (query or "").lower().replace("+", " ")
    return " ".join(text.split())


def _combo_token_sets(entry: ShortcutEntry) -> list[set[str]]:
    return [{token.lower() for token in combo.tokens} for combo in entry.combos]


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

    # Busca textual por nome/descrição/categoria e também pelos keycaps.
    text_haystack = " ".join(
        [
            entry.title,
            entry.description,
            entry.context,
            CATEGORY_LABELS.get(entry.category, ""),
            " ".join(entry.keywords),
            " ".join(
                token
                for combo in entry.combos
                for token in combo.tokens
            ),
        ]
    ).lower()
    text_haystack = " ".join(text_haystack.split())
    compact_haystack = text_haystack.replace(" ", "")

    return all(
        token in text_haystack or token in compact_haystack
        for token in tokens
    )


def search_shortcuts(query: str) -> tuple[ShortcutEntry, ...]:
    """Filtra entradas por texto da descrição ou da combinação de teclas."""
    return tuple(e for e in SHORTCUTS if entry_matches(e, query))
