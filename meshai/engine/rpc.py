"""Data plane llama.cpp lato nodo: avvio e supervisione di `rpc-server` (cap. 8.5/9.2).

Il nodo **non** vede ne' rilaiza token: supervisiona il processo `rpc-server` del
backend e riporta solo stato e misure. Ogni processo ha lease TTL e viene chiuso
dall'agente alla scadenza o su `stop` dell'hub. Mai `pkill`: solo PID tracciati.
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import Config, effective_engine_dir
from ..errors import MeshError
from ..models import EngineInfo
from ..paths import Paths
from ..platform import run_command, spawn_kwargs, terminate_process_tree
from .packs import installed_packs


def build_rpc_command(rpc_binary: Path, host: str, port: int, device: str = "auto") -> list[str]:
    """Costruisce il comando `rpc-server` (verificare con la build pinnata, spike M2)."""
    command = [str(rpc_binary), "--host", host, "--port", str(int(port))]
    if device and device != "auto":
        command.extend(["-d", device])
    return command


@dataclass
class RpcProcess:
    job_id: str
    port: int
    device: str
    process: subprocess.Popen
    log_path: Path
    started_at: float = field(default_factory=time.monotonic)
    lease_expires: float = 0.0

    def snapshot(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "port": self.port,
            "device": self.device,
            "pid": self.process.pid,
            "alive": self.process.poll() is None,
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "log": str(self.log_path),
        }


class RpcSupervisor:
    """Gestisce i processi `rpc-server` di un nodo (uno per stage/job)."""

    def __init__(
        self,
        config: Config,
        paths: Paths,
        engine_info: EngineInfo | None = None,
        *,
        logs_dir: Path | None = None,
    ) -> None:
        self.config = config
        self.paths = paths
        self.engine_info = engine_info
        self.logs_dir = logs_dir or paths.logs_dir
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self._processes: dict[str, RpcProcess] = {}

    # -- risoluzione binari ---------------------------------------------------
    def _find_binary(self, name: str) -> Path:
        if self.engine_info is not None and self.engine_info.available:
            engine_dir = effective_engine_dir(self.config, self.paths)
            for pack in installed_packs(engine_dir):
                key = "llama_server" if name == "llama-server" else "rpc_server"
                raw = pack.get(key)
                if raw:
                    return Path(raw)
        raise MeshError(
            "E_BACKEND_UNAVAILABLE",
            detail=(
                "rpc-server non trovato: installa un engine pack verificato in "
                f"{effective_engine_dir(self.config, self.paths)}"
            ),
        )

    # -- ciclo di vita --------------------------------------------------------
    def start(self, *, job_id: str, port: int, device: str = "auto", lease_s: int = 120) -> dict[str, Any]:
        if job_id in self._processes and self._processes[job_id].process.poll() is None:
            return self._processes[job_id].snapshot()
        binary = self._find_binary("rpc-server")
        host = self.config.network.node_host
        if host in ("lan", "loopback"):
            from ..platform import resolve_bind_host

            host = resolve_bind_host(host)
        command = build_rpc_command(binary, host, port, device)
        log_path = self.logs_dir / f"rpc-{job_id}-{port}.log"
        log_handle = log_path.open("ab")
        try:
            process = subprocess.Popen(
                command,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                **spawn_kwargs(),
            )
        except OSError as exc:
            log_handle.close()
            raise MeshError(
                "E_BACKEND_UNAVAILABLE",
                detail=f"avvio rpc-server fallito: {exc}",
            ) from exc
        record = RpcProcess(
            job_id=job_id,
            port=port,
            device=device,
            process=process,
            log_path=log_path,
            lease_expires=time.time() + lease_s,
        )
        self._processes[job_id] = record
        # attesa breve: se il processo muore subito, errore con la coda del log
        time.sleep(0.3)
        if process.poll() is not None:
            tail = _log_tail(log_path)
            raise MeshError(
                "E_BACKEND_UNAVAILABLE",
                detail=f"rpc-server terminato subito (exit {process.returncode}): {tail}",
            )
        return record.snapshot()

    def stop(self, job_id: str, *, force: bool = False) -> bool:
        record = self._processes.get(job_id)
        if record is None:
            return True
        terminated = terminate_process_tree(record.process.pid, force=force)
        if record.process.poll() is None:  # pragma: no cover - difensivo
            try:
                record.process.kill()
            except OSError:
                pass
        self._processes.pop(job_id, None)
        return terminated

    def stop_all(self) -> None:
        for job_id in list(self._processes):
            self.stop(job_id, force=True)

    def reap_expired(self) -> list[str]:
        """Chiude i processi il cui lease e' scaduto (hub morto: pulizia autonoma)."""
        expired: list[str] = []
        now = time.time()
        for job_id, record in list(self._processes.items()):
            if record.lease_expires and record.lease_expires < now:
                self.stop(job_id, force=True)
                expired.append(job_id)
            elif record.process.poll() is not None:
                self._processes.pop(job_id, None)
        return expired

    def renew(self, job_id: str, lease_s: int = 120) -> None:
        record = self._processes.get(job_id)
        if record is not None:
            record.lease_expires = time.time() + lease_s

    def status(self) -> list[dict[str, Any]]:
        return [record.snapshot() for record in self._processes.values()]


def _log_tail(path: Path, limit: int = 800) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # pragma: no cover
        return ""
    return text[-limit:].strip()
