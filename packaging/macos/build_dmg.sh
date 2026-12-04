#!/usr/bin/env bash
# build_dmg.sh - assembla MeshAI.app dal bundle PyInstaller e crea il .dmg
# (cap. 14.4 / 15.1).
#
# Uso (su macOS, dopo scripts/build_all.sh):
#   bash packaging/macos/build_dmg.sh [--version X.Y.Z] [--sign IDENTITA']
#                                     [--no-sign] [--keep]
#
#   --sign IDENTITA'  firma con l'identita' indicata (es. "Developer ID Application: ...")
#   --no-sign         non firma (default: firma ad-hoc "--sign -")
#   --keep            lascia build/dmg/ per ispezione
#
# Prerequisiti: dist/MeshAI-Hub (obbligatorio), dist/MeshAI-Node (opzionale),
#               hdiutil (macOS), opzionale packaging/assets/meshai.icns.
#
# Output: dist/MeshAI-<versione>-<arch>.dmg
#
# Struttura del bundle (one-folder dentro .app):
#   MeshAI.app/Contents/MacOS/MeshAI-Hub        + _internal/...
#   MeshAI.app/Contents/Resources/bin/meshai-node
#   MeshAI.app/Contents/Resources/meshai.icns   (se presente)
#   MeshAI.app/Contents/Info.plist              (da packaging/macos/Info.plist)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION=""
SIGN_ID="-"
KEEP=0

die() { printf 'errore: %s\n' "$*" >&2; exit 1; }
log() { printf '==> %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="${2:?manca il valore di --version}"; shift 2 ;;
    --sign)    SIGN_ID="${2:?manca l identita di firma}"; shift 2 ;;
    --no-sign) SIGN_ID=""; shift ;;
    --keep)    KEEP=1; shift ;;
    -h|--help) sed -n '2,26p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) die "opzione sconosciuta: $1" ;;
  esac
done

[ "$(uname -s)" = "Darwin" ] || die "build_dmg.sh richiede macOS (hdiutil, codesign)"
command -v hdiutil >/dev/null 2>&1 || die "hdiutil non trovato"

if [ -z "$VERSION" ]; then
  VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$REPO_ROOT/meshai/__init__.py" | head -n1)"
fi
[ -n "$VERSION" ] || die "versione non trovata in meshai/__init__.py (usa --version)"

case "$(uname -m)" in
  arm64)  ARCH="arm64" ;;
  x86_64) ARCH="x86_64" ;;
  *)      ARCH="$(uname -m)" ;;
esac

DIST="$REPO_ROOT/dist"
HUB_DIR="$DIST/MeshAI-Hub"
NODE_BIN="$DIST/MeshAI-Node/MeshAI-Node"
[ -d "$HUB_DIR" ] || die "manca $HUB_DIR: esegui prima scripts/build_all.sh"

STAGE="$REPO_ROOT/build/dmg"
APP="$STAGE/MeshAI.app"
DMG="$DIST/MeshAI-${VERSION}-${ARCH}.dmg"
BUILD_NUMBER="$(date +%Y%m%d)"

log "preparo $APP"
rm -rf "$STAGE"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/bin"

# Bundle one-folder: tutto il contenuto del dist va dentro Contents/MacOS, cosi'
# l'eseguibile trova _internal/ accanto a se'.
cp -a "$HUB_DIR/." "$APP/Contents/MacOS/"
chmod +x "$APP/Contents/MacOS/MeshAI-Hub"

if [ -f "$NODE_BIN" ]; then
  cp "$NODE_BIN" "$APP/Contents/Resources/bin/meshai-node"
  chmod +x "$APP/Contents/Resources/bin/meshai-node"
else
  printf 'avviso: %s assente, il .app non include il nodo\n' "$NODE_BIN" >&2
fi

log "Info.plist (versione $VERSION, build $BUILD_NUMBER)"
sed -e "s|@VERSION@|$VERSION|g" -e "s|@BUILD@|$BUILD_NUMBER|g" \
  "$REPO_ROOT/packaging/macos/Info.plist" > "$APP/Contents/Info.plist"

if [ -f "$REPO_ROOT/packaging/assets/meshai.icns" ]; then
  cp "$REPO_ROOT/packaging/assets/meshai.icns" "$APP/Contents/Resources/meshai.icns"
else
  printf 'avviso: packaging/assets/meshai.icns assente, .app senza icona\n' >&2
fi

if [ -n "$SIGN_ID" ]; then
  log "firma: $SIGN_ID"
  if [ "$SIGN_ID" = "-" ]; then
    # Firma ad-hoc: sufficiente per l'esecuzione locale, NON per la distribuzione.
    codesign --force --deep --options runtime \
      --entitlements "$REPO_ROOT/packaging/macos/entitlements.plist" \
      --sign - "$APP" || printf 'avviso: firma ad-hoc fallita (bundle non firmato)\n' >&2
  else
    codesign --force --deep --options runtime \
      --entitlements "$REPO_ROOT/packaging/macos/entitlements.plist" \
      --sign "$SIGN_ID" "$APP"
  fi
  codesign --verify --deep --strict "$APP" \
    && log "verifica firma OK" \
    || printf 'avviso: verifica firma fallita\n' >&2
else
  log "firma saltata (--no-sign)"
fi

log "creo $DMG"
rm -f "$DMG"
# Link ad /Applications: l'utente trascina l'app nel Finder.
ln -sfn /Applications "$STAGE/Applications"
hdiutil create -volname "MeshAI $VERSION" -srcfolder "$STAGE" \
  -ov -format UDZO -fs HFS+ "$DMG" >/dev/null

if [ "$KEEP" -eq 0 ]; then
  rm -rf "$STAGE"
fi

log "fatto: $DMG"
if command -v shasum >/dev/null 2>&1; then
  shasum -a 256 "$DMG"
else
  sha256sum "$DMG"
fi
