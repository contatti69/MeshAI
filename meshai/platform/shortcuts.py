"""Icona sul desktop e avvio: `.lnk` (Windows), `.desktop` (Linux), `.command` (macOS).

La scorciatoia e' creata **all'installazione** (`meshai install`, installer
Windows, pacchetti Linux/macOS) e punta all'hub con la GUI: un doppio clic apre
MeshAI. Su Windows si usa `WScript.Shell` da PowerShell (nessuna dipendenza
`pywin32`); l'icona `.ico` e' generata da zero, senza asset esterni.

Nessuna modifica a percorsi di sistema o a Program Files: solo il desktop
dell'utente e, quando serve, la cartella Startup del profilo.
"""

from __future__ import annotations

import os
import shlex
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..logging_setup import get_logger
from ..paths import Paths, resolve_paths
from . import is_macos, is_windows, run_command

logger = get_logger("meshai.shortcuts")

SHORTCUT_NAME = "MeshAI"
ICON_NAME = "meshai.ico"
#: lati dell'icona generata (multi-size: 16, 32, 48)
ICON_SIZES = (16, 32, 48)
_TEAL = (15, 118, 110)
_WHITE = (255, 255, 255)


# ---------------------------------------------------------------------------
# comandi di avvio
# ---------------------------------------------------------------------------
def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def launcher_command(*, open_browser: bool = True) -> tuple[list[str], str]:
    """Comando della scorciatoia desktop: apre MeshAI (GUI inclusa)."""
    if getattr(sys, "frozen", False):  # pragma: no cover - build PyInstaller
        return [sys.executable], "frozen"
    python = Path(sys.executable)
    if is_windows():
        windowless = python.with_name("pythonw.exe")
        if windowless.exists():
            python = windowless
    command = [str(python), "-m", "meshai", "start"]
    if not open_browser:
        command.append("--no-browser")
    return command, "sources"


def autostart_command(role: str = "hub") -> tuple[list[str], str]:
    """Comando per l'avvio automatico all'accesso (senza aprire il browser)."""
    if getattr(sys, "frozen", False):  # pragma: no cover - build PyInstaller
        return [sys.executable], "frozen"
    python = Path(sys.executable)
    if is_windows():
        windowless = python.with_name("pythonw.exe")
        if windowless.exists():
            python = windowless
    if role == "node":
        return [str(python), "-m", "meshai", "node"], "sources"
    return [str(python), "-m", "meshai", "start", "--no-browser"], "sources"


def working_dir() -> Path:
    """Directory di lavoro del processo avviato dalla scorciatoia."""
    if getattr(sys, "frozen", False):  # pragma: no cover - build PyInstaller
        return Path(sys.executable).resolve().parent
    return _repo_root()


# ---------------------------------------------------------------------------
# percorsi del desktop / startup
# ---------------------------------------------------------------------------
def desktop_dir() -> Path:
    """Cartella Desktop dell'utente (localizzata, non quella del sistema)."""
    if is_windows():
        try:  # pragma: no cover - solo Windows
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "Desktop")
            resolved = os.path.expandvars(str(value))
            if resolved:
                return Path(resolved)
        except OSError:
            pass
        return Path(os.environ.get("USERPROFILE") or Path.home()) / "Desktop"
    if is_macos():
        return Path.home() / "Desktop"
    result = run_command(["xdg-user-dir", "DESKTOP"], timeout=5)
    if result.ok and result.stdout.strip():
        return Path(result.stdout.strip())
    return Path.home() / "Desktop"


def startup_dir() -> Path:
    """Cartella Startup del profilo (fallback all'avvio automatico su Windows)."""
    if is_windows():
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return (
            Path(appdata)
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
        )
    return desktop_dir()


def applications_dir() -> Path:
    """Cartella delle applicazioni per l'utente (Linux)."""
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "applications"


# ---------------------------------------------------------------------------
# icona .ico generata (nessun asset binario nel repository)
# ---------------------------------------------------------------------------
def _rounded_teal(size: int, x: int, y: int) -> tuple[int, int, int, int]:
    margin = max(1, size // 16)
    radius = max(2, size // 5)
    inside_x = max(margin, min(x, size - 1 - margin))
    inside_y = max(margin, min(y, size - 1 - margin))
    corner_x = margin + radius if x < margin + radius else size - 1 - margin - radius
    corner_y = margin + radius if y < margin + radius else size - 1 - margin - radius
    if (x < margin or y < margin or x > size - 1 - margin or y > size - 1 - margin):
        return (0, 0, 0, 0)
    if (x < margin + radius and y < margin + radius) or (
        x > size - 1 - margin - radius and y > size - 1 - margin - radius
    ):
        dx = x - corner_x
        dy = y - corner_y
        if dx * dx + dy * dy > radius * radius:
            return (0, 0, 0, 0)
    del inside_x, inside_y
    return (*_TEAL, 255)


def _mesh_points(size: int) -> list[tuple[int, int]]:
    """Polilinea del marchio MeshAI, scalata alla dimensione dell'icona."""
    base = [(8, 20), (13, 11), (17, 17), (20, 13), (24, 20)]
    scale = size / 32.0
    return [(round(x * scale), round(y * scale)) for x, y in base]


def _draw_line(pixels: list[list[tuple[int, int, int, int]]], a: tuple[int, int],
               b: tuple[int, int], color: tuple[int, int, int, int]) -> None:
    """Bresenham con spessore 1 (l'icona e' piccola: basta)."""
    x1, y1 = a
    x2, y2 = b
    dx = abs(x2 - x1)
    dy = -abs(y2 - y1)
    sx = 1 if x1 < x2 else -1
    sy = 1 if y1 < y2 else -1
    err = dx + dy
    height = len(pixels)
    while True:
        if 0 <= y1 < height and 0 <= x1 < len(pixels[0]):
            pixels[y1][x1] = color
        if x1 == x2 and y1 == y2:
            break
        err2 = 2 * err
        if err2 >= dy:
            err += dy
            x1 += sx
        if err2 <= dx:
            err += dx
            y1 += sy


def build_icon_png_rgba(size: int = 32) -> list[list[tuple[int, int, int, int]]]:
    """Pixel RGBA (righe dall'alto) dell'icona MeshAI, per test e rendering."""
    pixels = [[_rounded_teal(size, x, y) for x in range(size)] for y in range(size)]
    points = _mesh_points(size)
    for start, end in zip(points, points[1:]):
        _draw_line(pixels, start, end, (*_WHITE, 255))
    return pixels


def _ico_image(size: int) -> bytes:
    """Blocco BMP (XOR BGRA + AND mask) di una immagine ICO."""
    pixels = build_icon_png_rgba(size)
    rows = []
    for row in reversed(pixels):  # BMP e' bottom-up
        for red, green, blue, alpha in row:
            rows.append(struct.pack("<BBBB", blue, green, red, alpha))
    xor = b"".join(rows)
    mask_row_bytes = ((size + 31) // 32) * 4
    and_mask = b"\x00" * (mask_row_bytes * size)
    header = struct.pack(
        "<IiiHHIIiiII",
        40,  # biSize
        size,
        size * 2,  # XOR + AND
        1,  # planes
        32,  # bpp
        0,  # compression
        len(xor),
        0,
        0,
        0,
        0,
    )
    return header + xor + and_mask


def build_icon_ico(sizes: tuple[int, ...] = ICON_SIZES) -> bytes:
    """Contenuto completo di un file `.ico` multi-risoluzione."""
    images = [(size, _ico_image(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = []
    for size, image in images:
        dimension = 0 if size >= 256 else size
        entries.append(
            struct.pack("<BBBBHHII", dimension, dimension, 0, 0, 1, 32, len(image), offset)
        )
        offset += len(image)
    return header + b"".join(entries) + b"".join(image for _size, image in images)


def ensure_icon(paths: Paths | None = None) -> Path:
    """Crea (una volta) l'icona `.ico` nella cartella dati e ne ritorna il percorso."""
    paths = paths or resolve_paths()
    target = paths.data_dir / ICON_NAME
    try:
        if not target.is_file() or target.stat().st_size < 100:
            paths.data_dir.mkdir(parents=True, exist_ok=True)
            target.write_bytes(build_icon_ico())
    except OSError:  # pragma: no cover - filesystem in sola lettura
        logger.warning("icona MeshAI non creata in %s", target)
    return target


# ---------------------------------------------------------------------------
# creazione / rimozione scorciatoie
# ---------------------------------------------------------------------------
def _ps_literal(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def _create_windows_lnk(
    link_path: Path,
    command: list[str],
    workdir: Path,
    icon: Path | None,
) -> bool:
    arguments = subprocess.list2cmdline([str(part) for part in command[1:]])
    script = "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "$ws = New-Object -ComObject WScript.Shell",
            f"$s = $ws.CreateShortcut({_ps_literal(str(link_path))})",
            f"$s.TargetPath = {_ps_literal(command[0])}",
            f"$s.Arguments = {_ps_literal(arguments)}",
            f"$s.WorkingDirectory = {_ps_literal(str(workdir))}",
            f"$s.Description = {_ps_literal('MeshAI - AI locale distribuita in LAN')}",
        ]
        + ([f"$s.IconLocation = {_ps_literal(str(icon))}"] if icon is not None else [])
        + ["$s.Save()"]
    )
    temp = Path(tempfile.gettempdir()) / f"meshai-shortcut-{os.getpid()}.ps1"
    try:
        temp.write_text(script, encoding="utf-8-sig")
        result = run_command(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(temp),
            ],
            timeout=40,
        )
    finally:
        try:
            temp.unlink()
        except OSError:  # pragma: no cover - best effort
            pass
    if not result.ok:
        logger.warning("scorciatoia non creata: %s", result.stderr.strip()[:300])
        return False
    return link_path.is_file()


def create_desktop_shortcut(
    *,
    name: str = SHORTCUT_NAME,
    desktop: Path | None = None,
    dry_run: bool = False,
    paths: Paths | None = None,
) -> dict[str, Any]:
    """Crea la scorciatoia sul desktop; ritorna un riepilogo serializzabile."""
    target_dir = Path(desktop) if desktop is not None else desktop_dir()
    command, kind = launcher_command(open_browser=True)
    workdir = working_dir()
    icon = ensure_icon(paths) if not dry_run else (paths or resolve_paths()).data_dir / ICON_NAME
    if is_windows():
        link = target_dir / f"{name}.lnk"
    elif is_macos():
        link = target_dir / f"{name}.command"
    else:
        link = target_dir / "meshai.desktop"
    summary: dict[str, Any] = {
        "ok": False,
        "path": str(link),
        "target": command[0],
        "arguments": subprocess.list2cmdline(command[1:]),
        "kind": kind,
        "icon": str(icon),
    }
    if dry_run:
        summary["ok"] = True
        summary["dry_run"] = True
        return summary
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        if is_windows():
            summary["ok"] = _create_windows_lnk(link, command, workdir, icon)
        elif is_macos():
            script = "#!/bin/sh\nexec " + " ".join(
                shlex.quote(part) for part in command
            ) + "\n"
            link.write_text(script, encoding="utf-8")
            link.chmod(0o755)
            summary["ok"] = link.is_file()
        else:
            entry = applications_dir() / "meshai.desktop"
            entry.parent.mkdir(parents=True, exist_ok=True)
            content = "\n".join(
                [
                    "[Desktop Entry]",
                    "Type=Application",
                    f"Name={name}",
                    "Comment=AI locale distribuita in LAN",
                    f"Exec={subprocess.list2cmdline(command)}",
                    f"Path={workdir}",
                    f"Icon={icon}",
                    "Terminal=false",
                    "Categories=Network;Utility;",
                    "",
                ]
            )
            entry.write_text(content, encoding="utf-8")
            link.write_text(content, encoding="utf-8")
            link.chmod(0o755)
            summary["ok"] = link.is_file()
    except OSError as exc:
        summary["error"] = str(exc)
        logger.warning("scorciatoia desktop non creata: %s", exc)
    return summary


def remove_desktop_shortcut(
    *, name: str = SHORTCUT_NAME, desktop: Path | None = None
) -> dict[str, Any]:
    """Rimuove la scorciatoia dal desktop (idempotente)."""
    target_dir = Path(desktop) if desktop is not None else desktop_dir()
    removed: list[str] = []
    candidates = [
        target_dir / f"{name}.lnk",
        target_dir / f"{name}.command",
        target_dir / "meshai.desktop",
    ]
    if not is_windows() and not is_macos():
        candidates.append(applications_dir() / "meshai.desktop")
    for candidate in candidates:
        try:
            if candidate.is_file():
                candidate.unlink()
                removed.append(str(candidate))
        except OSError:  # pragma: no cover - best effort
            logger.debug("impossibile rimuovere %s", candidate, exc_info=True)
    return {"ok": True, "removed": removed}


# ---------------------------------------------------------------------------
# fallback Windows: cartella Startup (se il Task Scheduler e' bloccato)
# ---------------------------------------------------------------------------
def install_startup_shortcut(*, role: str = "hub") -> dict[str, Any]:
    """Crea la scorciatoia nella cartella Startup dell'utente (Windows)."""
    command, kind = autostart_command(role)
    workdir = working_dir()
    link = startup_dir() / f"{SHORTCUT_NAME}-{role}.lnk"
    summary: dict[str, Any] = {
        "ok": False,
        "path": str(link),
        "target": command[0],
        "arguments": subprocess.list2cmdline(command[1:]),
        "kind": kind,
        "mode": "startup-folder",
    }
    if not is_windows():
        summary["error"] = "solo Windows"
        return summary
    try:
        link.parent.mkdir(parents=True, exist_ok=True)
        icon = ensure_icon()
        summary["ok"] = _create_windows_lnk(link, command, workdir, icon)
    except OSError as exc:  # pragma: no cover - permessi
        summary["error"] = str(exc)
    return summary


def remove_startup_shortcut(*, role: str = "hub") -> dict[str, Any]:
    link = startup_dir() / f"{SHORTCUT_NAME}-{role}.lnk"
    removed = False
    try:
        if link.is_file():
            link.unlink()
            removed = True
    except OSError:  # pragma: no cover - best effort
        pass
    return {"ok": True, "removed": [str(link)] if removed else []}


def launch_now() -> int:
    """Avvia MeshAI subito con lo stesso comando della scorciatoia."""
    command, _kind = launcher_command(open_browser=True)
    try:
        if is_windows():
            kwargs: dict[str, Any] = {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
        else:
            kwargs = {"start_new_session": True}
        subprocess.Popen(command, cwd=str(working_dir()), close_fds=True, **kwargs)  # noqa: S603 - comando interno
    except OSError as exc:  # pragma: no cover - eseguibile mancante
        logger.warning("avvio MeshAI non riuscito: %s", exc)
        return 1
    return 0
