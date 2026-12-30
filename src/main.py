"""Interface de linha de comando do TermSwarm."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from version import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="termswarm",
        description=(
            "TermSwarm — terminal gráfico com múltiplas sessões independentes "
            "para trabalhar com agentes de IA via CLIs."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"TermSwarm {__version__}",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="exibe mensagens de log detalhadas em stderr",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    log = logging.getLogger("termswarm")

    if os.geteuid() == 0:
        print(
            "TermSwarm não deve ser executado como root. "
            "Use sua conta de usuário normal.",
            file=sys.stderr,
        )
        return 1

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        print(
            "Nenhum servidor gráfico disponível (DISPLAY/WAYLAND_DISPLAY). "
            "Execute o TermSwarm dentro de uma sessão gráfica.",
            file=sys.stderr,
        )
        return 1

    try:
        gi_check()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    from application import TermSwarmApplication  # import tardio: exige GTK/VTE

    app = TermSwarmApplication()
    try:
        status = app.run([sys.argv[0]])
    except KeyboardInterrupt:  # pragma: no cover - emergência
        status = 130
    log.debug("Aplicação finalizada com status %s", status)
    return int(status or 0)


def gi_check() -> None:
    """Verifica dependências nativas antes de criar a janela."""
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Vte", "2.91")
        from gi.repository import Gtk, Vte  # noqa: F401
    except (ImportError, ValueError) as exc:
        raise RuntimeError(
            "Dependências ausentes: instale python3-gi, gir1.2-gtk-3.0 e "
            f"gir1.2-vte-2.91 (detalhe: {exc})."
        ) from exc


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
