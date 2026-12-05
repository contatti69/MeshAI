"""Helper di piattaforma condivisi: processi figli, comandi, browser (cap. 14).

Regole:
* niente console visibile su Windows (`CREATE_NO_WINDOW`);
* terminazione **solo** di PID tracciati dall'app (`taskkill /PID`), mai `pkill`;
* ogni comando esterno e' eseguito senza shell generica e con timeout.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import webbrowser
from dataclasses import dataclass

APP_TITLE = "MeshAI"


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def os_name() -> str:
    if is_windows():
        return "windows"
    if is_macos():
        return "macos"
    return "linux"


def arch_name() -> str:
    machine = (os.uname().machine if hasattr(os, "uname") else os.environ.get("PROCESSOR_ARCHITECTURE", "")).lower()
    if machine in {"amd64", "x86_64", "x64"}:
        return "x86_64"
    if machine in {"arm64", "aarch64"}:
        return "arm64"
    return machine or "unknown"


def spawn_kwargs(*, new_process_group: bool = True) -> dict:
    """Opzioni per `subprocess.Popen`: nessuna finestra, gruppo dedicato."""
    if is_windows():
        flags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            flags |= subprocess.CREATE_NO_WINDOW
        if new_process_group and hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
            flags |= subprocess.CREATE_NEW_PROCESS_GROUP
        return {"creationflags": flags}
    return {"start_new_session": new_process_group}


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_command(
    args: list[str],
    *,
    timeout: float = 10.0,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> CommandResult:
    """Esegue un comando senza shell; non solleva su exit code != 0."""
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=env,
            **(spawn_kwargs(new_process_group=False) if is_windows() else {}),
        )
        return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")
    except FileNotFoundError:
        return CommandResult(127, "", f"comando non trovato: {args[0]}")
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", f"timeout dopo {timeout}s: {args[0]}")
    except OSError as exc:  # pragma: no cover - difensivo
        return CommandResult(126, "", str(exc))


def which(name: str) -> str | None:
    return shutil.which(name)


def process_exists(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import psutil

        return psutil.pid_exists(pid)
    except Exception:  # pragma: no cover
        return False


def terminate_process_tree(pid: int, *, force: bool = False, timeout: float = 5.0) -> bool:
    """Termina un processo **dell'app** e i suoi figli (solo PID tracciato)."""
    if not process_exists(pid):
        return True
    try:
        if is_windows():
            args = ["taskkill", "/PID", str(int(pid)), "/T"]
            if force:
                args.append("/F")
            run_command(args, timeout=max(timeout, 5.0))
            return not process_exists(pid)
        import psutil

        proc = psutil.Process(pid)
        children = proc.children(recursive=True)
        for child in children:
            try:
                child.terminate()
            except psutil.Error:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except psutil.TimeoutExpired:
            for child in children:
                try:
                    child.kill()
                except psutil.Error:
                    pass
            proc.kill()
            proc.wait(timeout=timeout)
        return not proc.is_running()
    except Exception:  # pragma: no cover - difensivo
        return not process_exists(pid)


def signal_group(pid: int, sig: int = signal.SIGTERM) -> None:
    if is_windows():
        return
    try:
        os.killpg(os.getpgid(pid), sig)
    except (ProcessLookupError, PermissionError):
        pass


def open_browser(url: str) -> bool:
    try:
        return webbrowser.open(url)
    except Exception:  # pragma: no cover
        return False


def private_ip() -> str:
    """IP privato dell'interfaccia usata per la LAN; loopback se non disponibile.

    Preferisce l'indirizzo scelto dal sistema per la rotta di default (il
    `connect` UDP verso TEST-NET-1 non invia pacchetti): evita di annunciare
    interfacce virtuali come hotspot/VMware quando la LAN vera e' un'altra.
    """
    try:
        import socket as _socket

        probe = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
        try:
            probe.settimeout(0.2)
            probe.connect(("192.0.2.1", 9))
            candidate = str(probe.getsockname()[0])
        finally:
            probe.close()
        if candidate and not candidate.startswith("127.") and not candidate.startswith("169.254."):
            return candidate
    except OSError:  # pragma: no cover - nessuna rotta
        pass
    try:
        import psutil

        for iface, addrs in psutil.net_if_addrs().items():
            lowered = iface.lower()
            if lowered.startswith(("loopback", "lo")):
                continue
            for addr in addrs:
                family = getattr(addr, "family", None)
                if family == 2 and not addr.address.startswith("169.254."):
                    return addr.address
    except Exception:  # pragma: no cover
        pass
    return "127.0.0.1"


def resolve_bind_host(selector: str) -> str:
    """Traduce 'loopback'/'lan'/IP in un host concreto su cui fare bind."""
    value = (selector or "loopback").strip().lower()
    if value == "loopback":
        return "127.0.0.1"
    if value == "lan":
        return private_ip()
    return value


def is_loopback(host: str) -> bool:
    return host in {"127.0.0.1", "localhost", "::1"}
