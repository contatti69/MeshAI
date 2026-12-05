# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller **one-file** per l'eseguibile unico di MeshAI (installazione manuale).

Build (dalla radice del repo):

    python -m PyInstaller --clean --noconfirm packaging/pyinstaller/portable.spec

Output: ``dist/MeshAI.exe`` (Windows) oppure ``dist/MeshAI`` (Linux/macOS): **un
solo file** che contiene l'interprete Python, le dipendenze, la GUI e i manifest
di catalogo/engine. Non richiede Python installato né una cartella ``_internal``:
si copia dove si vuole e si lancia. È la variante **manuale** della release,
affiancata alla variante **auto installante** (installer/wheel distribuita
dall'hub e applicata dai nodi in LAN).

Perché un unico eseguibile e non due (hub + nodo):
* l'eseguibile è **polimorfo**: senza argomenti avvia l'hub (GUI nel browser),
  con ``node`` avvia il nodo, con un sottocomando CLI (``version``, ``diag``,
  ``models``, ``release``, ...) esegue la CLI. Un solo file da copiare sui PC;
* ``console=True``: nella variante manuale la finestra console mostra i log e si
  chiude per fermare MeshAI. L'installer (variante auto installante) resta senza
  console, come previsto dal cap. 14.2;
* i modelli GGUF e l'engine pack **non** sono inclusi (cap. 15.1): si scaricano
  al primo avvio con verifica ``sha256``. "Tutto compreso" significa che non
  serve installare Python o dipendenze, non che i pesi siano nel pacchetto.
* le risorse (``meshai/ui``, JSON di catalogo/engine, icone) sono incluse solo se
  presenti, così il build non si rompe su un albero parziale.
"""

import importlib.util
import sys
from pathlib import Path

# --- contesto del repo -------------------------------------------------------
# PyInstaller imposta SPECPATH alla cartella che contiene questo file.
PROJECT_ROOT = Path(SPECPATH).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

APP_NAME = "MeshAI"


def _datas():
    """Coppie (sorgente, cartella di destinazione) delle risorse esistenti."""
    datas = []

    # GUI statica + i18n it/en (cap. 10.1): servita dall'hub anche da un solo file.
    ui_dir = PROJECT_ROOT / "meshai" / "ui"
    if ui_dir.is_dir():
        datas.append((str(ui_dir), "meshai/ui"))

    # Catalogo modelli, repository GGUF e manifest degli engine pack.
    for pattern, destination in (
        ("meshai/catalog/*.json", "meshai/catalog"),
        ("meshai/engine/*.json", "meshai/engine"),
    ):
        for path in sorted(PROJECT_ROOT.glob(pattern)):
            datas.append((str(path), destination))

    # Icone opzionali (cartella non versionata: build senza icone è valida).
    for icon in ("meshai.ico", "meshai.icns", "meshai.png"):
        source = PROJECT_ROOT / "packaging" / "assets" / icon
        if source.is_file():
            datas.append((str(source), "meshai/assets"))

    return datas


def _hiddenimports():
    """Import che PyInstaller non deduce da solo."""
    hidden = [
        # uvicorn risolve loop, protocolli e lifespan per nome a runtime.
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "fastapi",
        "pydantic",
        "httpx",
        "httpcore",
        "h11",
        "anyio",
        "psutil",
        "cryptography",
        "qrcode",
        "qrcode.image.svg",
        "sqlite3",
    ]

    # Scoperta mDNS: extra opzionale `[discovery]`, incluso solo se installato.
    try:
        if importlib.util.find_spec("zeroconf") is not None:
            hidden.append("zeroconf")
    except (ImportError, ValueError):
        pass

    # Tutti i sottomoduli del package (API, cli, engine, platform...).
    try:
        from PyInstaller.utils.hooks import collect_submodules

        hidden += collect_submodules("meshai", on_error="ignore")
    except Exception:  # pragma: no cover - build host senza PyInstaller completo
        pass

    return sorted(set(hidden))


# --- launcher generato -------------------------------------------------------
# L'eseguibile unico deve comportarsi come `meshai`:
# * nessun argomento / solo opzioni -> `start` (hub + GUI, come il doppio clic);
# * `node`, `version`, `diag`, ... -> il sottocomando CLI corrispondente.
_launcher = PROJECT_ROOT / "build" / "_launchers" / "portable_entry.py"
_launcher.parent.mkdir(parents=True, exist_ok=True)
_launcher.write_text(
    "# generato da packaging/pyinstaller/portable.spec - non modificare a mano\n"
    "import sys\n"
    "\n"
    "from meshai.cli.main import main\n"
    "\n"
    "\n"
    "def _argv() -> list[str]:\n"
    "    argv = list(sys.argv[1:])\n"
    "    # doppio clic o `MeshAI.exe --port 8788`: avvia l'hub\n"
    "    if not argv or (\n"
    "        argv[0].startswith('-')\n"
    "        and argv[0] not in ('-h', '--help', '--version')\n"
    "    ):\n"
    "        argv = ['start', *argv]\n"
    "    return argv\n"
    "\n"
    "\n"
    "if __name__ == '__main__':\n"
    "    raise SystemExit(main(_argv()))\n",
    encoding="utf-8",
)

_icon = PROJECT_ROOT / "packaging" / "assets" / "meshai.ico"
ICON = str(_icon) if _icon.is_file() else None

a = Analysis(
    [str(_launcher)],
    pathex=[str(PROJECT_ROOT)],
    binaries=[],
    datas=_datas(),
    hiddenimports=_hiddenimports(),
    hookspath=[],
    runtime_hooks=[],
    # Non impacchettare strumenti di sviluppo/test (~40 MB in meno).
    excludes=["pytest", "PyInstaller", "setuptools", "pip", "playwright", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

# one-file: binari e risorse stanno dentro l'eseguibile (estrazione in %TEMP%
# al primo avvio). Nessun UPX: falsi positivi antivirus (cap. 14.2).
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ICON,
)
