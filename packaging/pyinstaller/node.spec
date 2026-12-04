# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-folder per il **nodo** MeshAI (worker, senza GUI).

Build (dalla radice del repo):

    python -m PyInstaller --clean --noconfirm packaging/pyinstaller/node.spec

Output: ``dist/MeshAI-Node/`` (``MeshAI-Node.exe`` su Windows, ``MeshAI-Node``
su Linux/macOS). È il binario registrato dal servizio di sistema (Task
Scheduler / systemd --user / launchd) con l'argomento ``--service``.

Scelte dichiarate:
* **one-folder** come il hub, così l'installer copia una cartella sola e
  l'aggiornamento non riscarica tutto.
* niente console su Windows (cap. 14.2): il nodo come servizio non deve
  mostrare finestre; i log vanno su file.
* **non** includiamo ``meshai/ui``: il nodo non serve pagine (bundle più
  piccolo). Restano catalogo ed engine JSON, usati per verificare i modelli.
* entry point dichiarato: ``meshai.node_main:main``. Se il modulo non è ancora
  nel repo si ripiega su ``meshai/node_agent.py`` e infine sulla CLI, così la
  CI può fare smoke test del bundle; il ripiego stampa un avviso.
"""

import importlib.util
import sys
from pathlib import Path

PROJECT_ROOT = Path(SPECPATH).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

APP_NAME = "MeshAI-Node"
#: ordine di preferenza per l'entry point del nodo
ENTRY_CANDIDATES = (
    "meshai/node_main.py",
    "meshai/node_agent.py",
    "meshai/cli/main.py",
)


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
    """Risorse del nodo: catalogo ed engine JSON, icone opzionali."""
    datas = []

    # Manifest engine/catalogo: servono a verificare build e modelli (cap. 15.1).
    for pattern, destination in (
        ("meshai/catalog/*.json", "meshai/catalog"),
        ("meshai/engine/*.json", "meshai/engine"),
    ):
        for path in sorted(PROJECT_ROOT.glob(pattern)):
            datas.append((str(path), destination))

    for icon in ("meshai.ico", "meshai.icns", "meshai.png"):
        source = PROJECT_ROOT / "packaging" / "assets" / icon
        if source.is_file():
            datas.append((str(source), "meshai/assets"))

    return datas


def _hiddenimports():
    """Import che PyInstaller non deduce da solo."""
    hidden = [
        # Solo il necessario a control plane + heartbeat + metriche.
        "fastapi",
        "pydantic",
        "httpx",
        "httpcore",
        "h11",
        "anyio",
        "psutil",
        "cryptography",
        "sqlite3",
    ]

    # mDNS opzionale (extra `[discovery]`).
    try:
        if importlib.util.find_spec("zeroconf") is not None:
            hidden.append("zeroconf")
    except (ImportError, ValueError):
        pass

    try:
        from PyInstaller.utils.hooks import collect_submodules

        hidden += collect_submodules("meshai", on_error="ignore")
    except Exception:  # pragma: no cover - build host senza PyInstaller completo
        pass

    return sorted(set(hidden))


_launcher = PROJECT_ROOT / "build" / "_launchers" / "node_entry.py"
_launcher.parent.mkdir(parents=True, exist_ok=True)
_launcher.write_text(
    "# generato da packaging/pyinstaller/node.spec - non modificare a mano\n"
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
    upx=False,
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
