#!/usr/bin/env python3
"""Gera o conjunto de ícones do TermSwarm a partir de ``assets/swarm_logo.jpeg``.

O ícone oficial do aplicativo é a foto ``assets/swarm_logo.jpeg``.  Como o
tema de ícones do Linux prefere PNG (e não aceita JPEG como ícone de tema),
este script rasteriza a logo nos tamanhos padrão do tema hicolor e escreve
a árvore::

    <saída>/<tamanho>x<tamanho>/apps/termswarm.png

Uso:
    python3 packaging/generate_icons.py [diretório_saída]

O diretório de saída padrão é ``packaging/hicolor`` (relativo à raiz do
projeto).  O build do ``.deb`` e o ``install.sh`` consomem essa árvore.

São usados, nesta ordem: Pillow (``python3-pil``) ou GdkPixbuf
(``gir1.2-gdkpixbuf-2.0`` + PyGObject), ambos já disponíveis na máquina de
desenvolvimento.
"""

from __future__ import annotations

import sys
from pathlib import Path

ICON_NAME = "termswarm.png"
# Tamanhos padrão do tema hicolor (o 512 cobre telas HiDPI; o tema escala
# para tamanhos intermediários).
SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)


def project_root() -> Path:
    return Path(__file__).resolve().parents[1]


def generate_with_pillow(logo: Path, out_root: Path) -> None:
    from PIL import Image  # type: ignore

    with Image.open(logo) as image:
        source = image.convert("RGBA")
        for size in SIZES:
            target_dir = out_root / f"{size}x{size}" / "apps"
            target_dir.mkdir(parents=True, exist_ok=True)
            resized = source.resize((size, size), Image.LANCZOS)
            resized.save(target_dir / ICON_NAME, format="PNG", optimize=True)


def generate_with_gdkpixbuf(logo: Path, out_root: Path) -> None:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf  # noqa: E402

    source = GdkPixbuf.Pixbuf.new_from_file(str(logo))
    for size in SIZES:
        target_dir = out_root / f"{size}x{size}" / "apps"
        target_dir.mkdir(parents=True, exist_ok=True)
        if source.get_width() == size and source.get_height() == size:
            pixbuf = source
        else:
            pixbuf = source.scale_simple(
                size, size, GdkPixbuf.InterpType.BILINEAR
            )
        pixbuf.savev(str(target_dir / ICON_NAME), "png", [], [])


def main(argv: list[str]) -> int:
    root = project_root()
    logo = root / "assets" / "swarm_logo.jpeg"
    if not logo.is_file():
        print(f"Erro: logo não encontrada: {logo}", file=sys.stderr)
        return 1

    out_root = Path(argv[1]) if len(argv) > 1 else root / "packaging" / "hicolor"
    out_root.mkdir(parents=True, exist_ok=True)

    try:
        generate_with_pillow(logo, out_root)
        backend = "Pillow"
    except ImportError:
        try:
            generate_with_gdkpixbuf(logo, out_root)
            backend = "GdkPixbuf"
        except Exception as exc:  # noqa: BLE001
            print(
                "Erro: não foi possível gerar os ícones. Instale python3-pil "
                f"ou o PyGObject/GdkPixbuf. Detalhe: {exc}",
                file=sys.stderr,
            )
            return 1

    generated = sorted(out_root.glob(f"*/apps/{ICON_NAME}"))
    print(f"Ícones gerados via {backend} em {out_root} ({len(generated)} tamanhos):")
    for path in generated:
        print(f"  {path.relative_to(out_root.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
