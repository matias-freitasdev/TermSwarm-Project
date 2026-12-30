"""Carregamento (com cache) dos ícones SVG empacotados com o TermSwarm."""

from __future__ import annotations

import logging
from functools import lru_cache

import gi

gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
from gi.repository import GdkPixbuf, Gtk  # noqa: E402

from paths import APP_LOGO, ASSETS_DIR, ICONS_DIR  # noqa: E402

log = logging.getLogger(__name__)

# Logo oficial do aplicativo (mesma imagem de assets/swarm_logo.jpeg).
APP_LOGO_PATH = APP_LOGO

AGENT_IMAGE_FILES = {
    "codex": "codex.png",
    "claude": "claude.webp",
    "gemini": "gemini.png",
    "opencode": "opencode.png",
}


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


@lru_cache(maxsize=None)
def app_logo_pixbuf(size: int | None = None) -> GdkPixbuf.Pixbuf:
    """Logo oficial do aplicativo (``assets/swarm_logo.jpeg``) em pixbuf.

    Usada no título da janela e em qualquer lugar que represente a marca
    do TermSwarm. Se o JPEG não puder ser carregado, cai para o ícone SVG
    ``termswarm``.
    """
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(APP_LOGO_PATH))
    except Exception as exc:  # pragma: no cover - arquivo ausente/corrompido
        log.warning("Não foi possível carregar a logo %s: %s", APP_LOGO_PATH, exc)
        return icon_pixbuf("termswarm", size)
    if size is not None and (
        pixbuf.get_width() != size or pixbuf.get_height() != size
    ):
        pixbuf = pixbuf.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
    return pixbuf


@lru_cache(maxsize=None)
def agent_image_pixbuf(agent_id: str, size: int | None = None):
    """Retorna o pixbuf da imagem real do agente (arquivo de ``assets/``).

    Retorna None se o agente não tiver imagem disponível.
    """
    filename = AGENT_IMAGE_FILES.get(agent_id)
    if filename is None:
        return None
    path = ASSETS_DIR / filename
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except Exception as exc:  # pragma: no cover - imagem ausente/corrompida
        log.warning("Não foi possível carregar a imagem do agente %s: %s", agent_id, exc)
        return None
    if size and (pixbuf.get_width() != size or pixbuf.get_height() != size):
        pixbuf = pixbuf.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)
    return pixbuf
