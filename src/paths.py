"""Caminhos de recursos empacotados com o TermSwarm."""

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
# Raiz do projeto no modo desenvolvimento (``src/`` -> raiz) ou
# ``/usr/lib/termswarm`` no pacote .deb (``.../termswarm/src`` -> .../termswarm).
PROJECT_DIR = PACKAGE_DIR.parent
RESOURCES_DIR = PACKAGE_DIR / "resources"
ICONS_DIR = RESOURCES_DIR / "icons"
STYLES_DIR = RESOURCES_DIR / "styles"
THEME_CSS = STYLES_DIR / "theme.css"

# Imagens de marca e dos agentes, distribuídas na pasta ``assets/``.
ASSETS_DIR = PROJECT_DIR / "assets"
APP_LOGO = ASSETS_DIR / "swarm_logo.jpeg"
