"""Carregamento (com cache) dos ícones SVG empacotados com o TermSwarm."""

from __future__ import annotations

import logging
from functools import lru_cache

import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, Gtk  # noqa: E402

from paths import ICONS_DIR  # noqa: E402

log = logging.getLogger(__name__)


@lru_cache(maxsize=None)
def icon_pixbuf(name: str, size: int | None = None) -> GdkPixbuf.Pixbuf:
    """Retorna o pixbuf do ícone ``name`` (SVG em ``resources/icons``)."""
    path = ICONS_DIR / f"{name}.svg"
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except Exception as exc:  # pragma: no cover - ícones ausentes/corrompidos
        log.warning("Não foi possível carregar o ícone %s: %s", path, exc)
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 1, 1)
        pixbuf.fill(0x00000000)
    if size and (pixbuf.get_width() != size or pixbuf.get_height() != size):
        pixbuf = pixbuf.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
    return pixbuf


def icon_image(name: str, size: int | None = None) -> Gtk.Image:
    """Cria um ``Gtk.Image`` a partir de um ícone SVG."""
    return Gtk.Image.new_from_pixbuf(icon_pixbuf(name, size))
