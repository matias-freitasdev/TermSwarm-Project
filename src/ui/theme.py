"""Instalação e troca ao vivo do tema visual do TermSwarm.

O ``theme.css`` referencia tokens (``@accent``, ``@bg_sidebar`` etc.).  Para
cada tema, :mod:`config.themes` gera as definições ``@define-color`` que são
prependidas ao CSS estático.  A troca de tema remove o provider anterior e
instala um novo no mesmo :class:`Gdk.Screen`, atualizando toda a interface
sem reiniciar o aplicativo.
"""

from __future__ import annotations

import logging

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.themes import DEFAULT_THEME_ID, gtk_color_definitions  # noqa: E402
from paths import THEME_CSS  # noqa: E402

log = logging.getLogger(__name__)

_current_provider: Gtk.CssProvider | None = None
_current_theme: str = DEFAULT_THEME_ID


def _build_css(theme_name: str) -> bytes:
    css_text = THEME_CSS.read_text(encoding="utf-8")
    definitions = gtk_color_definitions(theme_name)
    return (definitions + "\n" + css_text).encode("utf-8")


def _install_provider(theme_name: str) -> Gtk.CssProvider:
    global _current_provider, _current_theme

    provider = Gtk.CssProvider()

    def on_parsing_error(_provider, section, error) -> None:
        log.warning("Erro de CSS (%s): %s", theme_name, error)

    provider.connect("parsing-error", on_parsing_error)
    provider.load_from_data(_build_css(theme_name))

    screen = Gdk.Screen.get_default()
    if screen is not None:
        if _current_provider is not None:
            Gtk.StyleContext.remove_provider_for_screen(screen, _current_provider)
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    _current_provider = provider
    _current_theme = theme_name
    return provider


def install_css(theme_name: str = DEFAULT_THEME_ID) -> Gtk.CssProvider:
    """Carrega o CSS do tema (chamado no startup da aplicação)."""
    return _install_provider(theme_name)


def apply_theme(theme_name: str) -> Gtk.CssProvider:
    """Troca o tema visual ao vivo, sem reiniciar."""
    return _install_provider(theme_name)


def current_theme() -> str:
    return _current_theme
