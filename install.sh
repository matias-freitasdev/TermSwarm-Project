#!/usr/bin/env bash
# Instalação/remoção local (por usuário) do TermSwarm.
#
# Não usa sudo e não altera nada fora do diretório do usuário:
#   $PREFIX/bin/termswarm                                  (link simbólico para app.py)
#   $XDG_DATA_HOME/applications/<app-id>.desktop           (entrada no menu)
#   $XDG_DATA_HOME/icons/hicolor/<N>x<N>/apps/termswarm.png (logo oficial)
#
# Os ícones PNG são gerados a partir de assets/swarm_logo.jpeg em
# packaging/hicolor/ (veja packaging/generate_icons.py). O SVG legado
# (src/resources/icons/termswarm.svg, logo antiga) é removido da instalação
# do usuário para não sombrear os PNGs novos.
#
# Uso:
#   ./install.sh              instala para o usuário atual
#   ./install.sh --uninstall  remove os arquivos instalados
#
# Variável opcional: TERMSWARM_PREFIX (padrão: ~/.local).

set -euo pipefail

APP_ID="io.github.termswarm.TermSwarm"
ICON_NAME="termswarm"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PREFIX="${TERMSWARM_PREFIX:-$HOME/.local}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
BIN_DIR="$PREFIX/bin"
APPS_DIR="$DATA_HOME/applications"
HICOLOR_DIR="$DATA_HOME/icons/hicolor"
ICON_THEME_DIR="$ROOT/packaging/hicolor"
LEGACY_ICON_FILE="$HICOLOR_DIR/scalable/apps/$ICON_NAME.svg"
LAUNCHER="$BIN_DIR/termswarm"
DESKTOP_FILE="$APPS_DIR/$APP_ID.desktop"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/termswarm"

usage() {
    cat <<EOF
Uso: $0 [--uninstall|--help]

Sem argumentos, instala o TermSwarm para o usuário atual:
  - $LAUNCHER
  - $DESKTOP_FILE
  - ícones $ICON_NAME.png em $HICOLOR_DIR/<tamanho>/apps/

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
    # O cache do tema de ícones do usuário só é atualizável se houver um
    # index.theme no diretório; na maioria dos sistemas usa-se o cache do
    # tema do sistema. A atualização do banco do menu já é suficiente para
    # novas entradas; ícones são detectados sem cache.
    if command -v gtk-update-icon-cache >/dev/null 2>&1 \
        && [ -f "$HICOLOR_DIR/index.theme" ]; then
        gtk-update-icon-cache -f -t "$HICOLOR_DIR" >/dev/null 2>&1 || true
    fi
}

remove_installed_icons() {
    rm -f "$LEGACY_ICON_FILE"
    [ -d "$ICON_THEME_DIR" ] || return 0
    for size_path in "$ICON_THEME_DIR"/*x*; do
        [ -d "$size_path/apps" ] || continue
        size="$(basename "$size_path")"
        rm -f "$HICOLOR_DIR/$size/apps/$ICON_NAME.png"
        # Remove diretórios vazios criados pela instalação.
        rmdir "$HICOLOR_DIR/$size/apps" "$HICOLOR_DIR/$size" 2>/dev/null || true
    done
}

if [ "$MODE" = "uninstall" ]; then
    rm -f "$LAUNCHER" "$DESKTOP_FILE"
    remove_installed_icons
    refresh_caches
    echo "TermSwarm removido de:"
    echo "  $LAUNCHER"
    echo "  $DESKTOP_FILE"
    echo "  ícones em $HICOLOR_DIR (e o SVG legado)"
    echo "As preferências em $CONFIG_DIR foram mantidas (apague-as se quiser)."
    exit 0
fi

# Verificações mínimas antes de instalar.
if ! command -v python3 >/dev/null 2>&1; then
    echo "Erro: python3 não encontrado." >&2
    exit 1
fi
for required in "$ROOT/app.py" "$ROOT/packaging/termswarm.desktop" \
    "$ICON_THEME_DIR/512x512/apps/$ICON_NAME.png"; do
    if [ ! -f "$required" ]; then
        echo "Erro: arquivo ausente: $required" >&2
        echo "       Gere os ícones com: python3 packaging/generate_icons.py" >&2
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

install -d -m 755 "$BIN_DIR" "$APPS_DIR"
chmod +x "$ROOT/app.py"
ln -sfn "$ROOT/app.py" "$LAUNCHER"

# Instala a árvore de ícones hicolor (PNGs gerados da logo oficial).
for size_path in "$ICON_THEME_DIR"/*x*; do
    [ -d "$size_path/apps" ] || continue
    size="$(basename "$size_path")"
    install -d -m 755 "$HICOLOR_DIR/$size/apps"
    install -m 644 "$size_path/apps/$ICON_NAME.png" \
        "$HICOLOR_DIR/$size/apps/$ICON_NAME.png"
done
# Remove a logo antiga em SVG do tema do usuário (prioridade de lookup).
rm -f "$LEGACY_ICON_FILE"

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
echo "  Ícones   : $HICOLOR_DIR/<tamanho>/apps/$ICON_NAME.png (logo swarm_logo.jpeg)"
echo
echo "Execute 'termswarm' (com \$HOME/.local/bin no PATH) ou procure"
echo "'TermSwarm' no menu de aplicativos. Para remover: $0 --uninstall"
if ! printf '%s' ":$PATH:" | grep -q ":$BIN_DIR:"; then
    echo
    echo "Observação: $BIN_DIR não está no PATH desta sessão."
fi
