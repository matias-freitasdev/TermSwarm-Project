#!/usr/bin/env bash
# Instalação/remoção local (por usuário) do TermSwarm.
#
# Não usa sudo e não altera nada fora do diretório do usuário:
#   $PREFIX/bin/termswarm                              (link simbólico para app.py)
#   $XDG_DATA_HOME/applications/<app-id>.desktop       (entrada no menu)
#   $XDG_DATA_HOME/icons/hicolor/scalable/apps/termswarm.svg
#
# Uso:
#   ./install.sh              instala para o usuário atual
#   ./install.sh --uninstall  remove os arquivos instalados
#
# Variável opcional: TERMSWARM_PREFIX (padrão: ~/.local).

set -euo pipefail

APP_ID="io.github.termswarm.TermSwarm"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PREFIX="${TERMSWARM_PREFIX:-$HOME/.local}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$PREFIX/bin"
APPS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
LAUNCHER="$BIN_DIR/termswarm"
DESKTOP_FILE="$APPS_DIR/$APP_ID.desktop"
ICON_FILE="$ICON_DIR/termswarm.svg"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/termswarm"

usage() {
    cat <<EOF
Uso: $0 [--uninstall|--help]

Sem argumentos, instala o TermSwarm para o usuário atual:
  - $LAUNCHER
  - $DESKTOP_FILE
  - $ICON_FILE

  --uninstall   remove esses arquivos (as preferências são mantidas)
  --help        mostra esta ajuda
EOF
}

if [ "$(id -u)" -eq 0 ]; then
    echo "Erro: não execute este script como root. A instalação é por usuário." >&2
    exit 1
fi

MODE="install"
case "${1:-}" in
    "") ;;
    --uninstall|-u) MODE="uninstall" ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Opção desconhecida: $1" >&2; usage >&2; exit 2 ;;
esac

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1 && [ -d "$APPS_DIR" ]; then
        update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1 \
        && [ -f "$DATA_HOME/icons/hicolor/index.theme" ]; then
        gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

if [ "$MODE" = "uninstall" ]; then
    rm -f "$LAUNCHER" "$DESKTOP_FILE" "$ICON_FILE"
    refresh_caches
    echo "TermSwarm removido de:"
    echo "  $LAUNCHER"
    echo "  $DESKTOP_FILE"
    echo "  $ICON_FILE"
    echo "As preferências em $CONFIG_DIR foram mantidas (apague-as se quiser)."
    exit 0
fi

# Verificações mínimas antes de instalar.
if ! command -v python3 >/dev/null 2>&1; then
    echo "Erro: python3 não encontrado." >&2
    exit 1
fi
for required in "$ROOT/app.py" "$ROOT/packaging/termswarm.desktop" \
    "$ROOT/src/resources/icons/termswarm.svg"; do
    if [ ! -f "$required" ]; then
        echo "Erro: arquivo ausente: $required" >&2
        exit 1
    fi
done
if ! python3 - "$ROOT/src" <<'PY' >/dev/null 2>&1
import sys
sys.path.insert(0, sys.argv[1])
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte  # noqa: F401
PY
then
    echo "Aviso: dependências GTK 3 / VTE 2.91 (PyGObject) não parecem estar instaladas." >&2
    echo "        Instale python3-gi, gir1.2-gtk-3.0 e gir1.2-vte-2.91 antes de executar." >&2
fi

install -d -m 755 "$BIN_DIR" "$APPS_DIR" "$ICON_DIR"
chmod +x "$ROOT/app.py"
ln -sfn "$ROOT/app.py" "$LAUNCHER"
install -m 644 "$ROOT/src/resources/icons/termswarm.svg" "$ICON_FILE"

# Gera o .desktop apontando para o caminho absoluto do launcher, com aspas e
# escapes conforme a especificação Desktop Entry (o caminho pode ter espaços).
python3 - "$ROOT/packaging/termswarm.desktop" "$DESKTOP_FILE" "$LAUNCHER" <<'PY'
import pathlib
import sys

template, destination, launcher = sys.argv[1:4]
text = pathlib.Path(template).read_text(encoding="utf-8")
escaped = (
    launcher.replace("\\", "\\\\")
    .replace('"', '\\"')
    .replace("`", "\\`")
    .replace("$", "\\$")
)
text = text.replace("@EXEC@", f'"{escaped}"')
pathlib.Path(destination).write_text(text, encoding="utf-8")
PY
chmod 644 "$DESKTOP_FILE"

refresh_caches
if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate "$DESKTOP_FILE" >/dev/null 2>&1 || {
        echo "Aviso: desktop-file-validate apontou problemas em $DESKTOP_FILE" >&2
    }
fi

echo "TermSwarm instalado para o usuário atual:"
echo "  Launcher : $LAUNCHER -> $ROOT/app.py"
echo "  Menu     : $DESKTOP_FILE"
echo "  Ícone    : $ICON_FILE"
echo
echo "Execute 'termswarm' (com \$HOME/.local/bin no PATH) ou procure"
echo "'TermSwarm' no menu de aplicativos. Para remover: $0 --uninstall"
if ! printf '%s' ":$PATH:" | grep -q ":$BIN_DIR:"; then
    echo
    echo "Observação: $BIN_DIR não está no PATH desta sessão."
fi
