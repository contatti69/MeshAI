#!/usr/bin/env bash
# build_all.sh - build PyInstaller di MeshAI per Linux/macOS (hub + nodo),
# eseguibile unico (variante manuale), archivi tar.gz e checksum SHA256SUMS.
#
# Uso:
#   bash scripts/build_all.sh [--version X.Y.Z] [--python PATH]
#                             [--clean] [--skip-hub] [--skip-node]
#                             [--skip-standalone] [--skip-check] [--no-archive]
#
# Output:
#   dist/MeshAI-Hub/                        bundle hub (one-folder)
#   dist/MeshAI-Node/                       bundle nodo
#   dist/MeshAI-<ver>-<os>-<arch>-standalone  eseguibile unico (manuale)
#   dist/MeshAI-Hub-<ver>-<os>-<arch>.tar.gz
#   dist/MeshAI-Node-<ver>-<os>-<arch>.tar.gz
#   dist/SHA256SUMS
#
# Su macOS il .dmg si crea dopo: bash packaging/macos/build_dmg.sh
# Su Linux il .deb:              bash packaging/linux/deb/build_deb.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

VERSION=""
PYTHON=""
CLEAN=0
SKIP_HUB=0
SKIP_NODE=0
SKIP_STANDALONE=0
SKIP_CHECK=0
NO_ARCHIVE=0

die() { printf 'errore: %s\n' "$*" >&2; exit 1; }
log() { printf '==> %s\n' "$*"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --version)    VERSION="${2:?manca il valore di --version}"; shift 2 ;;
    --python)     PYTHON="${2:?manca il valore di --python}"; shift 2 ;;
    --clean)      CLEAN=1; shift ;;
    --skip-hub)   SKIP_HUB=1; shift ;;
    --skip-node)  SKIP_NODE=1; shift ;;
    --skip-standalone) SKIP_STANDALONE=1; shift ;;
    --skip-check) SKIP_CHECK=1; shift ;;
    --no-archive) NO_ARCHIVE=1; shift ;;
    -h|--help)    sed -n '2,24p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) die "opzione sconosciuta: $1" ;;
  esac
done

# --- versione ---------------------------------------------------------------
if [ -z "$VERSION" ]; then
  VERSION="$(sed -n 's/^__version__[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
    meshai/__init__.py | head -n1)"
fi
[ -n "$VERSION" ] || die "versione non trovata in meshai/__init__.py (usa --version)"
case "$VERSION" in
  [0-9]*.[0-9]*.[0-9]*) : ;;
  *) die "versione non semver: '$VERSION'" ;;
esac

# --- python ----------------------------------------------------------------
if [ -z "$PYTHON" ]; then
  if command -v python3 >/dev/null 2>&1; then
    PYTHON="python3"
  elif command -v python >/dev/null 2>&1; then
    PYTHON="python"
  else
    die "Python non trovato: installa Python 3.11+ (o usa --python PATH)"
  fi
fi

case "$(uname -s)" in
  Darwin) OS_TAG="macos" ;;
  Linux)  OS_TAG="linux" ;;
  *)      OS_TAG="$(uname -s | tr '[:upper:]' '[:lower:]')" ;;
esac
case "$(uname -m)" in
  arm64|aarch64) ARCH_TAG="arm64" ;;
  x86_64|amd64)  ARCH_TAG="x64" ;;
  *)             ARCH_TAG="$(uname -m)" ;;
esac
PLATFORM_TAG="${OS_TAG}-${ARCH_TAG}"

log "MeshAI $VERSION - $PLATFORM_TAG - $REPO_ROOT"

if [ "$CLEAN" -eq 1 ]; then
  log "pulizia build/ e dist/"
  rm -rf build dist
fi

log "verifica toolchain Python"
"$PYTHON" -c "import PyInstaller, sys; print('PyInstaller', PyInstaller.__version__, '| Python', sys.version.split()[0])" \
  || die "PyInstaller non disponibile: pip install -e '.[dev]'"

if [ "$SKIP_CHECK" -eq 0 ]; then
  log "release_check.py"
  "$PYTHON" scripts/release_check.py || die "release_check.py ha trovato problemi: build bloccata (--skip-check per ignorare)"
fi

build_one() {
  local spec="$1" label="$2"
  [ -f "$spec" ] || die "spec non trovato: $spec"
  log "PyInstaller: $label"
  "$PYTHON" -m PyInstaller --clean --noconfirm --log-level INFO "$spec"
}

[ "$SKIP_HUB" -eq 1 ]  || build_one packaging/pyinstaller/hub.spec  MeshAI-Hub
[ "$SKIP_NODE" -eq 1 ] || build_one packaging/pyinstaller/node.spec MeshAI-Node

mkdir -p dist

# --- eseguibile unico (variante manuale della release) ----------------------
# portable.spec produce dist/MeshAI: un solo file con interprete, dipendenze e
# GUI, senza installazione. Qui lo rinomina con versione e piattaforma.
if [ "$SKIP_STANDALONE" -eq 0 ]; then
  build_one packaging/pyinstaller/portable.spec "MeshAI (eseguibile unico)"
  if [ -f dist/MeshAI ]; then
    standalone="dist/MeshAI-${VERSION}-${PLATFORM_TAG}-standalone"
    rm -f "$standalone"
    mv dist/MeshAI "$standalone"
    chmod +x "$standalone"
    log "eseguibile unico: $standalone"
  else
    printf '!! eseguibile unico non trovato: build PyInstaller incompleta\n' >&2
  fi
fi

if [ "$NO_ARCHIVE" -eq 0 ]; then
  for bundle in MeshAI-Hub MeshAI-Node; do
    if [ ! -d "dist/$bundle" ]; then
      printf '!! bundle assente, salto l archivio: dist/%s\n' "$bundle" >&2
      continue
    fi
    archive="dist/${bundle}-${VERSION}-${PLATFORM_TAG}.tar.gz"
    log "archivio: $archive"
    rm -f "$archive"
    tar -czf "$archive" -C dist "$bundle"
  done
fi

# --- checksum --------------------------------------------------------------
if command -v sha256sum >/dev/null 2>&1; then
  SUM_CMD="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
  SUM_CMD="shasum -a 256"
else
  die "serve sha256sum (coreutils) o shasum (macOS)"
fi

log "checksum: dist/SHA256SUMS"
: > dist/SHA256SUMS
# Nomi relativi a dist/ (stesso formato su Linux e macOS: "<hash>  <file>").
(
  cd dist
  for file in *; do
    if [ ! -f "$file" ] || [ "$file" = "SHA256SUMS" ]; then
      continue
    fi
    # $SUM_CMD e' volutamente non quotato: "shasum -a 256" sono due parole.
    $SUM_CMD "$file" >> SHA256SUMS
  done
)

if [ -s dist/SHA256SUMS ]; then
  cat dist/SHA256SUMS
else
  printf '!! nessun artefatto in dist/: SHA256SUMS vuoto\n' >&2
fi

log "build completata: MeshAI $VERSION ($PLATFORM_TAG)"
printf '  bundle    : dist/MeshAI-Hub, dist/MeshAI-Node\n'
printf '  standalone: dist/MeshAI-%s-%s-standalone (eseguibile unico)\n' "$VERSION" "$PLATFORM_TAG"
printf '  deb       : bash packaging/linux/deb/build_deb.sh\n'
printf '  dmg       : bash packaging/macos/build_dmg.sh\n'
