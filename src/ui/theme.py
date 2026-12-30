"""Instalação do tema visual do TermSwarm."""

from __future__ import annotations

import logging
from pathlib import Path

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from paths import THEME_CSS  # noqa: E402

log = logging.getLogger(__name__)


def install_css(css_path: Path | None = None) -> Gtk.CssProvider:
    """Carrega ``theme.css`` com prioridade de aplicação."""
    path = Path(css_path) if css_path is not None else THEME_CSS
    provider = Gtk.CssProvider()

    def on_parsing_error(_provider, _section, error) -> None:
        log.warning("Erro de CSS em %s: %s", path, error)

    provider.connect("parsing-error", on_parsing_error)
    provider.load_from_path(str(path))
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    return provider
