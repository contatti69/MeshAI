"""Servizi di sistema: systemd --user, launchd, Task Scheduler (cap. 11.3).

Installazione **solo su richiesta** (`meshai service install --role node`), con
log su file, stop pulito e disinstallazione che non cancella i dati. Nessun
`sudo`, nessun avvio doppio (lock file gestito dall'agente).
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import is_macos, is_windows, run_command

SERVICE_NAME = "meshai"
TASK_PREFIX = "MeshAI"


def exec_command(role: str) -> list[str]:
    """Comando con cui eseguire hub/nodo (sorgenti o binario PyInstaller)."""
    if getattr(sys, "frozen", False):  # pragma: no cover - build packaged
        binary = "node" if role == "node" else "hub"
        return [sys.executable, binary] if role == "hub" else [sys.executable]
    python = sys.executable
    if is_windows():
        # senza console: l'avvio automatico non deve aprire una finestra
        windowless = Path(python).with_name("pythonw.exe")
        if windowless.exists():
            python = str(windowless)
    if role == "node":
        return [python, "-m", "meshai", "node"]
    return [python, "-m", "meshai", "start", "--no-browser"]


def _quoted(command: list[str]) -> str:
    return " ".join(shlex.quote(part) for part in command)


def _windows_command_line(command: list[str]) -> str:
    """Command line per `schtasks /TR` (virgolette corrette sui percorsi con spazi)."""
    return subprocess.list2cmdline([str(part) for part in command])


# ---------------------------------------------------------------------------
# Linux: systemd --user
# ---------------------------------------------------------------------------
def systemd_unit_path(role: str) -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "systemd" / "user" / f"{SERVICE_NAME}-{role}.service"


def render_systemd_unit(role: str, command: list[str], *, working_dir: str | None = None) -> str:
    lines = [
        "[Unit]",
        f"Description=MeshAI {role}",
        "After=network-online.target",
        "Wants=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"ExecStart={_quoted(command)}",
        "Restart=on-failure",
        "RestartSec=5",
        "KillMode=mixed",
        "TimeoutStopSec=15",
    ]
    if working_dir:
        lines.append(f"WorkingDirectory={working_dir}")
    lines += [
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# macOS: launchd LaunchAgent
# ---------------------------------------------------------------------------
def launchd_plist_path(role: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"net.meshai.{role}.plist"


def render_launchd_plist(role: str, command: list[str], *, label: str | None = None) -> str:
    label = label or f"net.meshai.{role}"
    program = command[0]
    args = command[1:]
    args_xml = "".join(f"        <string>{_xml_escape(arg)}</string>\n" for arg in args)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        f"    <key>Label</key>\n    <string>{label}</string>\n"
        "    <key>ProgramArguments</key>\n    <array>\n"
        f"        <string>{_xml_escape(program)}</string>\n"
        f"{args_xml}"
        "    </array>\n"
        "    <key>RunAtLoad</key>\n    <true/>\n"
        "    <key>KeepAlive</key>\n    <false/>\n"
        "    <key>ProcessType</key>\n    <string>Interactive</string>\n"
        "</dict>\n"
        "</plist>\n"
    )


def _xml_escape(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ---------------------------------------------------------------------------
# Windows: Task Scheduler all'accesso
# ---------------------------------------------------------------------------
def windows_task_name(role: str) -> str:
    return f"{TASK_PREFIX}-{role}"


def windows_task_create_command(role: str, command: list[str]) -> list[str]:
    return [
        "schtasks",
        "/Create",
        "/TN",
        windows_task_name(role),
        "/SC",
        "ONLOGON",
        "/TR",
        _windows_command_line(command),
        "/RL",
        "LIMITED",
        "/F",
    ]


def windows_task_delete_command(role: str) -> list[str]:
    return ["schtasks", "/Delete", "/TN", windows_task_name(role), "/F"]


# ---------------------------------------------------------------------------
# API comune
# ---------------------------------------------------------------------------
def install(role: str) -> dict[str, Any]:
    if role not in ("hub", "node"):
        return {"ok": False, "error": "ruolo non valido (hub|node)"}
    command = exec_command(role)
    if is_windows():
        args = windows_task_create_command(role, command)
        result = run_command(args, timeout=40)
        payload: dict[str, Any] = {
            "ok": result.ok,
            "role": role,
            "mode": "task-scheduler",
            "task": windows_task_name(role),
            "command": _windows_command_line(command),
            "stdout": result.stdout.strip()[:500],
            "stderr": result.stderr.strip()[:500],
        }
        if not result.ok:
            # Task Scheduler bloccato (criteri aziendali, permessi): si usa la
            # cartella Startup del profilo, stesso effetto "parte all'accesso".
            from . import shortcuts

            fallback = shortcuts.install_startup_shortcut(role=role)
            payload["fallback"] = fallback
            payload["ok"] = bool(fallback.get("ok"))
            payload["mode"] = "startup-folder"
        return payload
    if is_macos():
        path = launchd_plist_path(role)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_launchd_plist(role, command), encoding="utf-8")
        args = ["launchctl", "load", "-w", str(path)]
    else:
        path = systemd_unit_path(role)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_systemd_unit(role, command), encoding="utf-8")
        run_command(["systemctl", "--user", "daemon-reload"], timeout=20)
        args = ["systemctl", "--user", "enable", "--now", f"{SERVICE_NAME}-{role}.service"]
    result = run_command(args, timeout=40)
    return {
        "ok": result.ok,
        "role": role,
        "mode": "systemd" if not (is_windows() or is_macos()) else "launchd",
        "command": _quoted(command),
        "stdout": result.stdout.strip()[:500],
        "stderr": result.stderr.strip()[:500],
    }


def uninstall(role: str) -> dict[str, Any]:
    if is_windows():
        args = windows_task_delete_command(role)
        result = run_command(args, timeout=40)
        from . import shortcuts

        removed_startup = shortcuts.remove_startup_shortcut(role=role)
        return {
            "ok": True,
            "role": role,
            "task_removed": result.ok,
            "startup_removed": removed_startup.get("removed") or [],
        }
    if is_macos():
        path = launchd_plist_path(role)
        args = ["launchctl", "unload", "-w", str(path)] if path.exists() else ["true"]
    else:
        run_command(["systemctl", "--user", "disable", "--now", f"{SERVICE_NAME}-{role}.service"], timeout=30)
        path = systemd_unit_path(role)
        args = ["rm", "-f", str(path)]
    result = run_command(args, timeout=40)
    return {"ok": result.ok, "role": role, "stdout": result.stdout.strip()[:300], "stderr": result.stderr.strip()[:300]}


def status(role: str) -> dict[str, Any]:
    if is_windows():
        result = run_command(["schtasks", "/Query", "/TN", windows_task_name(role)], timeout=15)
        from . import shortcuts

        startup = shortcuts.startup_dir() / f"{shortcuts.SHORTCUT_NAME}-{role}.lnk"
        return {
            "ok": result.ok or startup.is_file(),
            "role": role,
            "installed": result.ok or startup.is_file(),
            "mode": "task-scheduler" if result.ok else ("startup-folder" if startup.is_file() else None),
            "detail": (result.stdout or result.stderr).strip()[:400],
            "startup_shortcut": str(startup) if startup.is_file() else None,
        }
    if is_macos():
        path = launchd_plist_path(role)
        return {"ok": True, "role": role, "installed": path.exists(), "unit": str(path)}
    path = systemd_unit_path(role)
    result = run_command(["systemctl", "--user", "is-active", f"{SERVICE_NAME}-{role}.service"], timeout=10)
    return {
        "ok": True,
        "role": role,
        "installed": path.exists(),
        "unit": str(path),
        "active": (result.stdout or "").strip() == "active",
    }
