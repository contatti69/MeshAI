#!/usr/bin/env bash
# build_deb.sh - costruisce il pacchetto Debian/Ubuntu di MeshAI dal bundle
# PyInstaller (cap. 15.1 / 14.3).
#
# Uso:
#   bash packaging/linux/deb/build_deb.sh [--version X.Y.Z] [--dist DIR]
#                                        [--arch amd64] [--keep]
#
# Prerequisiti:
#   * dist/MeshAI-Hub e dist/MeshAI-Node gia' costruiti (scripts/build_all.sh);
#   * dpkg-deb (pacchetto dpkg-dev su Debian/Ubuntu).
#
# Output: dist/meshai_<versione>_<arch>.deb e il suo sha256 stampato a video.
# Il pacchetto installa in /opt/meshai (bundle + runtime Python), mette i
# wrapper in /usr/bin, la voce di menu in /usr/share/applications e le unit
# systemd --user in /usr/lib/systemd/user.
#
# I dati utente NON sono nel pacchetto: restano in XDG (cap. 11.1).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
VERSION=""
DIST_DIR="$REPO_ROOT/dist"
ARCH="amd64"
KEEP=0

die() { printf 'errore: %s\n' "$*" >&2; exit 1; }
log() { printf '==> %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --version) VERSION="${2:?manca il valore di --version}"; shift 2 ;;
    --dist)    DIST_DIR="${2:?manca il valore di --dist}"; shift 2 ;;
    --arch)    ARCH="${2:?manca il valore di --arch}"; shift 2 ;;
    --keep)    KEEP=1; shift ;;
    -h|--help) sed -n '2,25p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) die "opzione sconosciuta: $1" ;;
  esac
done

command -v dpkg-deb >/dev/null 2>&1 \
  || die "dpkg-deb non trovato: installa dpkg-dev (Debian/Ubuntu) per creare il .deb"

if [ -z "$VERSION" ]; then
  VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    "$REPO_ROOT/meshai/__init__.py" | head -n1)"
fi
[ -n "$VERSION" ] || die "versione non trovata in meshai/__init__.py (usa --version)"

case "$VERSION" in
  [0-9]*.[0-9]*.[0-9]*) : ;;
  *) die "versione non semver: '$VERSION'" ;;
esac

HUB_DIR="$DIST_DIR/MeshAI-Hub"
NODE_DIR="$DIST_DIR/MeshAI-Node"
[ -d "$HUB_DIR" ] || die "manca $HUB_DIR: esegui prima scripts/build_all.sh"

PKG_ROOT="$REPO_ROOT/build/deb/meshai_${VERSION}_${ARCH}"
OUT="$DIST_DIR/meshai_${VERSION}_${ARCH}.deb"

log "preparo $PKG_ROOT"
rm -rf "$PKG_ROOT"
mkdir -p "$PKG_ROOT/opt/meshai/hub" \
         "$PKG_ROOT/opt/meshai/node" \
         "$PKG_ROOT/usr/bin" \
         "$PKG_ROOT/usr/share/applications" \
         "$PKG_ROOT/usr/share/icons/hicolor/256x256/apps" \
         "$PKG_ROOT/usr/lib/systemd/user" \
         "$PKG_ROOT/usr/share/doc/meshai" \
         "$PKG_ROOT/DEBIAN"

log "copio i bundle PyInstaller in /opt/meshai"
cp -a "$HUB_DIR/." "$PKG_ROOT/opt/meshai/hub/"
if [ -d "$NODE_DIR" ]; then
  cp -a "$NODE_DIR/." "$PKG_ROOT/opt/meshai/node/"
else
  printf "avviso: %s assente, il pacchetto conterra' solo il hub\n" "$NODE_DIR" >&2
fi

# Dispatcher della CLI in /usr/bin: i bundle one-folder devono restare nella
# loro cartella (trovano _internal/ accanto all'eseguibile), quindi qui ci sono
# solo script. `meshai start` avvia il hub, `meshai node` il nodo: è la stessa
# sintassi documentata (cap. 10.2) e usata dalle unit systemd.
cat > "$PKG_ROOT/usr/bin/meshai" <<'WRAPPER'
#!/bin/sh
# generato da packaging/linux/deb/build_deb.sh
HUB=/opt/meshai/hub/MeshAI-Hub
NODE=/opt/meshai/node/MeshAI-Node
case "${1:-}" in
  node)  shift; exec "$NODE" "$@" ;;
  start) shift; exec "$HUB" "$@" ;;
  *)     exec "$HUB" "$@" ;;
esac
WRAPPER
cat > "$PKG_ROOT/usr/bin/meshai-node" <<'WRAPPER'
#!/bin/sh
# generato da packaging/linux/deb/build_deb.sh: bundle one-folder in /opt/meshai/node
exec /opt/meshai/node/MeshAI-Node "$@"
WRAPPER
chmod 755 "$PKG_ROOT/usr/bin/meshai" "$PKG_ROOT/usr/bin/meshai-node"

log "voce di menu e icona"
sed 's|^Exec=.*|Exec=/usr/bin/meshai|' \
  "$REPO_ROOT/packaging/linux/meshai.desktop" \
  > "$PKG_ROOT/usr/share/applications/meshai.desktop"
chmod 644 "$PKG_ROOT/usr/share/applications/meshai.desktop"
if [ -f "$REPO_ROOT/packaging/assets/meshai.png" ]; then
  cp "$REPO_ROOT/packaging/assets/meshai.png" \
     "$PKG_ROOT/usr/share/icons/hicolor/256x256/apps/meshai.png"
else
  printf 'avviso: packaging/assets/meshai.png assente, pacchetto senza icona\n' >&2
fi

log "unit systemd --user"
for unit in meshai-hub.service meshai-node.service; do
  cp "$REPO_ROOT/packaging/linux/$unit" "$PKG_ROOT/usr/lib/systemd/user/$unit"
  chmod 644 "$PKG_ROOT/usr/lib/systemd/user/$unit"
done

log "documentazione e copyright"
{
  printf 'MeshAI %s - build Debian (%s)\n\n' "$VERSION" "$ARCH"
  printf 'Installazione: sudo dpkg -i meshai_%s_%s.deb\n' "$VERSION" "$ARCH"
  printf 'Avvio:         meshai start  (GUI su http://127.0.0.1:8788)\n'
  printf 'Nodo:          meshai node    (oppure: meshai service install --role node)\n'
  printf 'Dati utente:   ~/.config/meshai, ~/.local/share/meshai, ~/.local/state/meshai\n'
  printf 'Licenza:       MIT\n'
} > "$PKG_ROOT/usr/share/doc/meshai/README.Debian"

if [ -f "$REPO_ROOT/LICENSE" ]; then
  cp "$REPO_ROOT/LICENSE" "$PKG_ROOT/usr/share/doc/meshai/copyright"
fi

INSTALLED_KB="$(du -sk "$PKG_ROOT" | awk '{print $1}')"
sed -e "s|@VERSION@|$VERSION|g" \
    -e "s|@ARCH@|$ARCH|g" \
    -e "s|@INSTALLED_SIZE@|$INSTALLED_KB|g" \
    "$REPO_ROOT/packaging/linux/deb/DEBIAN/control" > "$PKG_ROOT/DEBIAN/control"
chmod 644 "$PKG_ROOT/DEBIAN/control"

# md5sums obbligatorio per dpkg --verify
( cd "$PKG_ROOT" && find . -type f ! -path './DEBIAN/*' -print0 \
    | sort -z | xargs -0 md5sum | sed 's|\./||' > DEBIAN/md5sums )
chmod 644 "$PKG_ROOT/DEBIAN/md5sums"

log "costruisco $OUT"
rm -f "$OUT"
dpkg-deb --root-owner-group --build "$PKG_ROOT" "$OUT" >/dev/null

if [ "$KEEP" -eq 0 ]; then
  rm -rf "$PKG_ROOT"
fi

log "fatto: $OUT"
if command -v sha256sum >/dev/null 2>&1; then
  sha256sum "$OUT"
else
  shasum -a 256 "$OUT"
fi
