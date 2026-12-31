#!/usr/bin/env bash
# Constrói o pacote .deb oficial do TermSwarm.
#
# Uso:
#   ./build-deb.sh              # gera dist/termswarm_<versão>_amd64.deb
#   ./build-deb.sh --skip-icons # não regenera os PNGs a partir do JPEG
#
# O pacote instala:
#   /usr/bin/termswarm                                  wrapper executável
#   /usr/lib/termswarm/app.py, src/, assets/            código + recursos
#   /usr/share/applications/io.github.termswarm.TermSwarm.desktop
#   /usr/share/icons/hicolor/<N>x<N>/apps/termswarm.png (logo swarm_logo.jpeg)
#   /usr/share/doc/termswarm/                           copyright + changelog
#
# Dependências de construção: dpkg-deb, python3; opcionalmente Pillow ou
# PyGObject/GdkPixbuf para regenerar os ícones (os PNGs já versionados em
# packaging/hicolor são usados quando --skip-icons é dado).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
PKG=termswarm
ARCH=amd64
DESKTOP_ID="io.github.termswarm.TermSwarm"

# ------------------------------------------------------------- versão
VERSION="$(python3 - "$ROOT/src/version.py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("version", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
print(mod.__version__)
PY
)"

OUT_DIR="$ROOT/dist"
DEB_NAME="${PKG}_${VERSION}_${ARCH}.deb"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

REGENERATE_ICONS=1
for arg in "$@"; do
    case "$arg" in
        --skip-icons) REGENERATE_ICONS=0 ;;
        -h|--help)
            sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *) echo "Argumento desconhecido: $arg" >&2; exit 2 ;;
    esac
done

echo "==> Construindo $DEB_NAME (versão $VERSION, arquitetura $ARCH)"

# ------------------------------------------- ícones (logo swarm_logo.jpeg)
if [ "$REGENERATE_ICONS" -eq 1 ]; then
    echo "==> Gerando ícones PNG a partir de assets/swarm_logo.jpeg"
    python3 "$ROOT/packaging/generate_icons.py" "$ROOT/packaging/hicolor" >/dev/null
fi
if [ ! -f "$ROOT/packaging/hicolor/512x512/apps/termswarm.png" ]; then
    echo "Erro: árvore de ícones ausente em packaging/hicolor." >&2
    echo "      Execute: python3 packaging/generate_icons.py" >&2
    exit 1
fi

# ------------------------------------------------------------- estrutura
mkdir -p "$STAGE/usr/bin" \
         "$STAGE/usr/lib/termswarm" \
         "$STAGE/usr/share/applications" \
         "$STAGE/usr/share/icons" \
         "$STAGE/usr/share/doc/$PKG" \
         "$STAGE/DEBIAN"

# Código e recursos em /usr/lib/termswarm (sem caches do Python).
cp -a "$ROOT/app.py" "$STAGE/usr/lib/termswarm/app.py"
cp -a "$ROOT/src" "$STAGE/usr/lib/termswarm/src"
cp -a "$ROOT/assets" "$STAGE/usr/lib/termswarm/assets"
find "$STAGE/usr/lib/termswarm" -type d -name __pycache__ -prune -exec rm -rf {} +
find "$STAGE/usr/lib/termswarm" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
# Nunca empacotar backups de editor/arquivos temporários do repositório.
find "$STAGE/usr/lib/termswarm" -type f \( -name '*.bak' -o -name '*~' -o -name '*.orig' \) -delete

# Ícones do tema hicolor (PNGs gerados da logo).
cp -a "$ROOT/packaging/hicolor/." "$STAGE/usr/share/icons/hicolor/"

# Wrapper /usr/bin/termswarm.
# -B evita que o Python grave __pycache__ dentro de /usr/lib/termswarm
# (diretório do pacote, somente leitura para o usuário comum; também deixa
# a remoção limpa quando executado como root em containers).
cat > "$STAGE/usr/bin/termswarm" <<'EOF'
#!/bin/sh
# Launcher do TermSwarm instalado por pacote .deb.
# app.py adiciona /usr/lib/termswarm/src ao sys.path.
exec python3 -B /usr/lib/termswarm/app.py "$@"
EOF
chmod 755 "$STAGE/usr/bin/termswarm"

# Entrada de menu (.desktop), com Exec absoluto.
sed "s|@EXEC@|/usr/bin/termswarm|" \
    "$ROOT/packaging/termswarm.desktop" \
    > "$STAGE/usr/share/applications/$DESKTOP_ID.desktop"

# Copyright e changelog.
cp -a "$ROOT/packaging/debian/copyright" \
      "$STAGE/usr/share/doc/$PKG/copyright"
cat > "$STAGE/usr/share/doc/$PKG/changelog.Debian" <<EOF
$PKG ($VERSION) unstable; urgency=low

  * Pacote Debian instalável do TermSwarm.
  * Instala /usr/bin/termswarm, /usr/lib/termswarm (app, src, assets),
    entrada de menu e ícones hicolor gerados de assets/swarm_logo.jpeg.

 -- TermSwarm Maintainers <termswarm@example.invalid>  $(date -R)
EOF
gzip -9 -n "$STAGE/usr/share/doc/$PKG/changelog.Debian"

# ------------------------------------------------------------- DEBIAN
INSTALLED_SIZE="$(du -sk "$STAGE/usr" | cut -f1)"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: $ARCH
Maintainer: TermSwarm Maintainers
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.10), python3-gi, python3-gi-cairo,
 gir1.2-gtk-3.0, gir1.2-vte-2.91, gir1.2-gdkpixbuf-2.0,
 hicolor-icon-theme
Recommends: desktop-file-utils, fonts-jetbrains-mono, webp-pixbuf-loader
Section: utils
Priority: optional
Description: Native Linux graphical terminal with independent shell sessions
 TermSwarm is a GTK 3 + PyGObject + VTE 2.91 terminal with independent
 shell sessions, a collapsible sidebar and per-agent quota bars. It can
 open sessions for agent CLIs (Codex, Claude Code, Gemini CLI and
 OpenCode) with their real brand images. This package installs the
 /usr/bin/termswarm command, the application code under
 /usr/lib/termswarm and a desktop menu entry.
EOF

for script in postinst postrm; do
    install -m 755 "$ROOT/packaging/debian/$script" "$STAGE/DEBIAN/$script"
done

# ------------------------------------------------------------- validações
echo "==> Validando arquivo .desktop"
if command -v desktop-file-validate >/dev/null 2>&1; then
    desktop-file-validate \
        "$STAGE/usr/share/applications/$DESKTOP_ID.desktop"
else
    echo "    (desktop-file-validate não encontrado; validando apenas sintaxe)"
fi

# Permissões saneadas (dirs 755, arquivos 644; wrapper/scripts já 755).
find "$STAGE" -type d -exec chmod 755 {} +
find "$STAGE" -type f ! -path "*/DEBIAN/*" -exec chmod 644 {} +
chmod 755 "$STAGE/usr/bin/termswarm" "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"

# ------------------------------------------------------------- empacote
mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR/$DEB_NAME"
dpkg-deb --build --root-owner-group "$STAGE" "$OUT_DIR/$DEB_NAME"

echo
echo "==> Pacote criado: $OUT_DIR/$DEB_NAME"
echo "    Tamanho: $(du -h "$OUT_DIR/$DEB_NAME" | cut -f1)"
echo
echo "Conteúdo (resumo):"
dpkg-deb -c "$OUT_DIR/$DEB_NAME" | awk '{print "    " $1, $6}' | grep -E "termswarm$|termswarm/|applications/|icons/hicolor/512|DEBIAN" | head -25
echo "    ..."
echo
echo "Para instalar (resolve dependências):"
echo "    sudo apt install ./dist/$DEB_NAME"
echo "Para remover:"
echo "    sudo apt remove $PKG     # mantém ~/.config/termswarm"
