"""Sistema centralizado de temas do TermSwarm.

Única fonte de verdade para cores da interface (tokens GTK) e do terminal
(paleta ANSI do VTE).  A interface GTK3 não suporta variáveis CSS ``var()``;
em vez disso, cada tema gera um bloco de ``@define-color`` (veja
:func:`gtk_color_definitions`) que é prependido ao ``theme.css`` — o arquivo
CSS referencia os tokens por nome (``@accent``, ``@bg_sidebar`` etc.).

Todos os quatro temas são escuros, preservando a legibilidade dos terminais
e dos programas em execução.  O tema ``default`` reproduz exatamente a
identidade visual original.
"""

from __future__ import annotations

from dataclasses import dataclass, field

DEFAULT_THEME_ID = "default"

# Ordem de exibição no seletor.
THEME_ORDER: tuple[str, ...] = ("default", "galaxy", "forest", "graphite")

THEME_LABELS: dict[str, str] = {
    "default": "Padrão",
    "galaxy": "Galaxy",
    "forest": "Forest",
    "graphite": "Graphite",
}


@dataclass(frozen=True)
class TerminalTheme:
    foreground: str
    background: str
    cursor: str
    cursor_text: str
    highlight_background: str
    highlight_foreground: str
    palette: tuple[str, ...]


@dataclass(frozen=True)
class ThemeDefinition:
    id: str
    label: str
    # Tokens de interface -> hex (viram @define-color no GTK CSS).
    colors: dict[str, str]
    terminal: TerminalTheme
    # Três amostras para a mini-prévia do seletor.
    preview: tuple[str, str, str] = field(default=("#0d0d12", "#1a1a2a", "#8b61ff"))


# Paleta ANSI padrão original (TermSwarm Dark), preservada.
_DEFAULT_PALETTE = (
    "#1f1f2b", "#e06c87", "#8fce8b", "#e3c07b",
    "#82a8ff", "#c39bf0", "#6fd0d6", "#c9c7d8",
    "#5d5c70", "#f48aa2", "#a9dd9f", "#f0d38c",
    "#9ec0ff", "#d7b7ff", "#8ee6e6", "#f5f3fc",
)

_GALAXY_PALETTE = (
    "#141833", "#ff7a93", "#7fe0b0", "#ffd479",
    "#6aa2ff", "#b58cff", "#6fe0e6", "#d6dbff",
    "#3a4170", "#ff9db0", "#a6eccb", "#ffe2a0",
    "#93bdff", "#cfb0ff", "#a5f0f2", "#f2f4ff",
)

_FOREST_PALETTE = (
    "#16241c", "#e07a86", "#7fd6a0", "#d8c879",
    "#7fb0e0", "#b59ce0", "#6fcfb0", "#d7e6db",
    "#33503f", "#f09aa4", "#a6e6c0", "#e8dca0",
    "#a3c8ee", "#cdb8f0", "#96e6cc", "#eef7f0",
)

_GRAPHITE_PALETTE = (
    "#232323", "#d98a97", "#93c7a6", "#d8c48a",
    "#8fb0d6", "#bda6d8", "#8fd0cb", "#d8d8d8",
    "#4a4a4a", "#e8a7b1", "#b0dcc0", "#e6d6a4",
    "#adc8e6", "#d3c2e8", "#aee2de", "#f4f4f4",
)


def _theme(
    theme_id: str,
    colors: dict[str, str],
    terminal: TerminalTheme,
    preview: tuple[str, str, str],
) -> ThemeDefinition:
    return ThemeDefinition(
        id=theme_id,
        label=THEME_LABELS[theme_id],
        colors=colors,
        terminal=terminal,
        preview=preview,
    )


THEMES: dict[str, ThemeDefinition] = {
    "default": _theme(
        "default",
        {
            "bg_app": "#0d0d12",
            "bg_header": "#1a1a22",
            "bg_sidebar": "#1a1a2a",
            "bg_terminal": "#0d0d12",
            "surface": "#171722",
            "surface_alt": "#1b1b28",
            "border": "#2a2a3a",
            "border_strong": "#3f3f5c",
            "text_primary": "#f0eef5",
            "text_secondary": "#c8c5e0",
            "text_muted": "#8884a0",
            "accent": "#8b61ff",
            "accent_soft": "#aa96f0",
            "accent_contrast": "#1a1528",
            "accent_overlay": "#322a4a",
            "danger": "#e84560",
            "danger_soft": "#e06c87",
            "success": "#38b878",
        },
        TerminalTheme(
            foreground="#e5e3f0",
            background="#0f0f15",
            cursor="#c9b8ff",
            cursor_text="#1a1528",
            highlight_background="#4a3d7a",
            highlight_foreground="#ffffff",
            palette=_DEFAULT_PALETTE,
        ),
        ("#0d0d12", "#1a1a2a", "#8b61ff"),
    ),
    "galaxy": _theme(
        "galaxy",
        {
            "bg_app": "#090b18",
            "bg_header": "#0d1024",
            "bg_sidebar": "#101329",
            "bg_terminal": "#090b18",
            "surface": "#171b35",
            "surface_alt": "#1c2142",
            "border": "#292d4d",
            "border_strong": "#3a4070",
            "text_primary": "#f0f0ff",
            "text_secondary": "#c2c8f0",
            "text_muted": "#9298b8",
            "accent": "#4287ff",
            "accent_soft": "#965cff",
            "accent_contrast": "#080a16",
            "accent_overlay": "#232a55",
            "danger": "#ff5d7a",
            "danger_soft": "#ff8aa0",
            "success": "#3ddc97",
        },
        TerminalTheme(
            foreground="#dfe3ff",
            background="#090b18",
            cursor="#965cff",
            cursor_text="#0b0e1c",
            highlight_background="#2a2f66",
            highlight_foreground="#ffffff",
            palette=_GALAXY_PALETTE,
        ),
        ("#090b18", "#101329", "#4287ff"),
    ),
    "forest": _theme(
        "forest",
        {
            "bg_app": "#0b100e",
            "bg_header": "#0e1512",
            "bg_sidebar": "#101a15",
            "bg_terminal": "#0b100e",
            "surface": "#17251d",
            "surface_alt": "#1c2e24",
            "border": "#293b30",
            "border_strong": "#3a5545",
            "text_primary": "#e8f3eb",
            "text_secondary": "#b6d2c0",
            "text_muted": "#91a99a",
            "accent": "#38b878",
            "accent_soft": "#79d6a0",
            "accent_contrast": "#08130c",
            "accent_overlay": "#1f3a2c",
            "danger": "#e06c75",
            "danger_soft": "#e88a92",
            "success": "#79d6a0",
        },
        TerminalTheme(
            foreground="#dff0e4",
            background="#0b100e",
            cursor="#79d6a0",
            cursor_text="#08130c",
            highlight_background="#24503c",
            highlight_foreground="#ffffff",
            palette=_FOREST_PALETTE,
        ),
        ("#0b100e", "#101a15", "#38b878"),
    ),
    "graphite": _theme(
        "graphite",
        {
            "bg_app": "#101010",
            "bg_header": "#141414",
            "bg_sidebar": "#151515",
            "bg_terminal": "#101010",
            "surface": "#1d1d1d",
            "surface_alt": "#242424",
            "border": "#303030",
            "border_strong": "#454545",
            "text_primary": "#f2f2f2",
            "text_secondary": "#c4c4c4",
            "text_muted": "#929292",
            "accent": "#a0a0a0",
            "accent_soft": "#d0d0d0",
            "accent_contrast": "#1a1a1a",
            "accent_overlay": "#2e2e2e",
            "danger": "#d4617a",
            "danger_soft": "#e08a9c",
            "success": "#8fd6a0",
        },
        TerminalTheme(
            foreground="#e8e8e8",
            background="#101010",
            cursor="#d0d0d0",
            cursor_text="#161616",
            highlight_background="#3a3a3a",
            highlight_foreground="#ffffff",
            palette=_GRAPHITE_PALETTE,
        ),
        ("#101010", "#151515", "#a0a0a0"),
    ),
}


def normalize_theme_id(theme_id: str | None) -> str:
    """Retorna um id de tema válido, caindo no padrão."""
    if isinstance(theme_id, str) and theme_id in THEMES:
        return theme_id
    return DEFAULT_THEME_ID


def get_theme(theme_id: str | None) -> ThemeDefinition:
    return THEMES[normalize_theme_id(theme_id)]


def gtk_color_definitions(theme_id: str | None) -> str:
    """Gera o bloco de ``@define-color`` prependido ao CSS do app."""
    theme = get_theme(theme_id)
    lines = [
        "/* Tokens gerados por config/themes.py — tema: "
        f"{theme.id} ({theme.label}) */"
    ]
    for name, value in theme.colors.items():
        lines.append(f"@define-color {name} {value};")
    return "\n".join(lines) + "\n"
