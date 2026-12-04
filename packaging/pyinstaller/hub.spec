# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-folder per il **hub** MeshAI (GUI + API + orchestrazione).

Build (dalla radice del repo):

    python -m PyInstaller --clean --noconfirm packaging/pyinstaller/hub.spec

Output: ``dist/MeshAI-Hub/`` (``MeshAI-Hub.exe`` su Windows, ``MeshAI-Hub`` su
Linux/macOS). Installer Windows, .deb/AppImage e .app prendono tutto da lì.

Scelte dichiarate:
* **one-folder** (cap. 15.1): avvio senza decompressione a ogni lancio e
  aggiornamento incrementale; il one-file resta un'opzione futura.
* niente console su Windows (cap. 14.2): la GUI è nel browser, i log vanno su
  file tramite ``meshai.paths``.
* le risorse (``meshai/ui``, JSON di catalogo/engine, icone) sono incluse **solo
  se presenti**: in questa milestone alcune cartelle non esistono ancora e il
  build non deve rompersi.
* entry point dichiarato: ``meshai.app:main``. Se il modulo non è ancora nel
  repo si ripiega su ``meshai/__main__.py`` e infine sulla CLI, così la CI può
  fare smoke test del bundle; il ripiego stampa un avviso.
"""

import importlib.util
import sys
from pathlib import Path

# --- contesto del repo -------------------------------------------------------
# PyInstaller imposta SPECPATH alla cartella che contiene questo file.
PROJECT_ROOT = Path(SPECPATH).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

APP_NAME = "MeshAI-Hub"
#: ordine di preferenza per il modulo di ingresso del hub
ENTRY_CANDIDATES = ("meshai/app.py", "meshai/__main__.py", "meshai/cli/main.py")


def _entry_module(candidates):
    """Ritorna il modulo Python della prima entry point realmente presente."""
    for rel in candidates:
        if (PROJECT_ROOT / rel).is_file():
            module = rel[: -len(".py")].replace("/", ".")
            if rel != candidates[0]:
                print(
                    f"{APP_NAME}: ATTENZIONE {candidates[0]} assente, "
                    f"uso {module} (ripiego temporaneo, non per la release)",
                    file=sys.stderr,
                )
            return module
    raise SystemExit(f"{APP_NAME}: nessuna entry point trovata tra {candidates}")


def _datas():
    """Coppie (sorgente, cartella di destinazione) delle risorse esistenti."""
    datas = []

    # GUI statica + i18n it/en (cap. 10.1): servita dal processo hub.
    ui_dir = PROJECT_ROOT / "meshai" / "ui"
    if ui_dir.is_dir():
        datas.append((str(ui_dir), "meshai/ui"))

    # Catalogo modelli (cap. 7.1) e manifest degli engine pack (cap. 15.1).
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
# Un modulo dentro un package eseguito come script perde gli import relativi:
# generiamo quindi un launcher minimo in build/ (cartella usa e getta).
_launcher = PROJECT_ROOT / "build" / "_launchers" / "hub_entry.py"
_launcher.parent.mkdir(parents=True, exist_ok=True)
_launcher.write_text(
    "# generato da packaging/pyinstaller/hub.spec - non modificare a mano\n"
    f"from {_entry_module(ENTRY_CANDIDATES)} import main\n\n"
    'if __name__ == "__main__":\n'
    "    raise SystemExit(main())\n",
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

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX sui binari Python: falsi positivi antivirus, non lo usiamo
    console=False,
    disable_windowed_traceback=False,
    icon=ICON,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name=APP_NAME,
)
