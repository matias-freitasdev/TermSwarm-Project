"""Caminhos de recursos empacotados com o TermSwarm."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
RESOURCES_DIR = PACKAGE_DIR / "resources"
ICONS_DIR = RESOURCES_DIR / "icons"
STYLES_DIR = RESOURCES_DIR / "styles"
THEME_CSS = STYLES_DIR / "theme.css"
