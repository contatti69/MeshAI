"""Test di installazione: icona desktop, scorciatoie, avvio automatico, installer."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from meshai.platform import services, shortcuts

ROOT = Path(__file__).resolve().parent.parent.parent
IS_WINDOWS = sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# icona generata (nessun asset binario)
# ---------------------------------------------------------------------------
def test_icona_ico_valida():
    data = shortcuts.build_icon_ico()
    assert data[:4] == b"\x00\x00\x01\x00"
    count = int.from_bytes(data[4:6], "little")
    assert count == len(shortcuts.ICON_SIZES)
    assert len(data) > 5000
    # la directory ICO punta a immagini dentro il file
    offset = int.from_bytes(data[18:22], "little")
    assert 6 + 16 * count <= offset < len(data)


def test_icona_pixel_e_trasparenza():
    pixels = shortcuts.build_icon_png_rgba(32)
    assert len(pixels) == 32 and len(pixels[0]) == 32
    # angolo trasparente, centro colorato (teal) e marchio bianco
    assert pixels[0][0][3] == 0
    center = pixels[16][16]
    assert center[3] == 255
    colors = {pixel[:3] for row in pixels for pixel in row if pixel[3]}
    assert (255, 255, 255) in colors
    assert (15, 118, 110) in colors


# ---------------------------------------------------------------------------
# comandi di avvio
# ---------------------------------------------------------------------------
def test_comandi_launcher_e_autostart():
    command, kind = shortcuts.launcher_command(open_browser=True)
    assert kind in {"sources", "frozen"}
    assert command[-1] == "start"
    assert "--no-browser" not in command
    hub_command, _ = shortcuts.autostart_command("hub")
    assert hub_command[-2:] == ["start", "--no-browser"]
    node_command, _ = shortcuts.autostart_command("node")
    assert node_command[-1] == "node"


def test_task_windows_quota_i_percorsi_con_spazi():
    command = [
        r"C:\Program Files\MeshAI\pythonw.exe",
        "-m",
        "meshai",
        "start",
        "--no-browser",
    ]
    args = services.windows_task_create_command("hub", command)
    assert services.windows_task_name("hub") == "MeshAI-hub"
    assert "/TR" in args
    task_command = args[args.index("/TR") + 1]
    assert task_command.startswith('"C:\\Program Files\\MeshAI\\pythonw.exe"')
    assert "-m meshai start --no-browser" in task_command
    assert "ONLOGON" in args


def test_exec_command_hub_avvia_start_senza_console(monkeypatch, tmp_path):
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    windowless = tmp_path / "pythonw.exe"
    windowless.write_text("", encoding="utf-8")
    monkeypatch.setattr(services, "is_windows", lambda: True)
    monkeypatch.setattr(services.sys, "executable", str(python))
    hub_command = services.exec_command("hub")
    assert hub_command[0].endswith("pythonw.exe")
    assert hub_command[1:] == ["-m", "meshai", "start", "--no-browser"]
    node_command = services.exec_command("node")
    assert node_command[1:] == ["-m", "meshai", "node"]


# ---------------------------------------------------------------------------
# installer Windows: icona desktop e avvio hub di default
# ---------------------------------------------------------------------------
def test_installer_crea_icona_desktop_e_avvio_hub():
    iss = (ROOT / "packaging" / "windows" / "installer.iss").read_text(encoding="utf-8")
    assert 'Name: "{autodesktop}\\{#MyAppName}"' in iss
    # l'icona sul desktop non e' piu' opzionale (niente "unchecked" sul task)
    desktop_task = [
        line for line in iss.splitlines() if 'Name: "desktopicon"' in line
    ][0]
    assert "unchecked" not in desktop_task
    autostart_task = [
        line for line in iss.splitlines() if 'Name: "autostart"' in line
    ][0]
    assert "unchecked" not in autostart_task
    assert "hub" in autostart_task
    # l'installazione registra il task dell'hub, non quello del nodo
    assert "install -Role hub" in iss
    assert "install -Role node" not in iss
    assert "uninstall -Role hub" in iss


# ---------------------------------------------------------------------------
# scorciatoia reale sul desktop (solo Windows: usa WScript.Shell via PowerShell)
# ---------------------------------------------------------------------------
@pytest.mark.skipif(not IS_WINDOWS, reason="scorciatoia .lnk solo su Windows")
def test_crea_e_rimuove_scorciatoia_desktop(tmp_path, paths):
    desktop = tmp_path / "desktop"
    result = shortcuts.create_desktop_shortcut(desktop=desktop, paths=paths)
    assert result["ok"] is True, result
    link = Path(result["path"])
    assert link.is_file()
    assert link.suffix == ".lnk"
    icon = Path(result["icon"])
    assert icon.is_file()
    removed = shortcuts.remove_desktop_shortcut(desktop=desktop)
    assert removed["ok"] is True
    assert not link.exists()


def test_scorciatoia_dry_run_non_tocca_il_desktop(tmp_path, paths):
    result = shortcuts.create_desktop_shortcut(
        desktop=tmp_path / "desktop", dry_run=True, paths=paths
    )
    assert result["ok"] is True
    assert result["dry_run"] is True
    assert not (tmp_path / "desktop").exists()
