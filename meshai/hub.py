"""Servizi dell'hub: costruzione, stato, impostazioni, diagnosi (cap. 4/11).

Un unico contenitore (`HubServices`) che l'API, la CLI e i test condividono.
Qui si decide anche il **bind** dei servizi: GUI sempre loopback, control plane e
HTTP nodo sull'interfaccia privata solo in modalita' `lan` (mai `0.0.0.0`).
"""

from __future__ import annotations

import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .config import Config, effective_engine_dir, effective_models_dir, save_config
from .db import Database, utcnow_iso
from .engine.packs import detect_engine, installed_packs, verify_pack
from .hardware import build_manifest
from .logging_setup import get_logger
from .metrics import MetricsCollector
from .models import EngineInfo
from .models_store import ModelStore
from .pairing import PairingManager
from .paths import Paths, resolve_paths
from .platform import is_loopback, private_ip, resolve_bind_host, run_command
from .registry import NodeRegistry
from .secrets import SecretStore
from .transport import NodeClient
from .watchdog import Watchdog

logger = get_logger("meshai.hub")

LOCAL_NODE_ID = "local-hub"


def resolve_binds(config: Config) -> dict[str, str]:
    """Host effettivi di bind per ogni servizio (cap. 4.1)."""
    lan = bool(config.network.lan_enabled)
    control = resolve_bind_host(config.network.control_host) if lan else "127.0.0.1"
    node = resolve_bind_host(config.network.node_host) if lan else "127.0.0.1"
    return {
        "gui_host": config.network.gui_host,
        "control_host": control,
        "node_host": node,
    }


def port_is_free(host: str, port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((host, int(port)))
            return True
    except OSError:
        return False


@dataclass
class HubServices:
    config: Config
    paths: Paths
    db: Database
    secrets: SecretStore
    pairing: PairingManager
    registry: NodeRegistry
    metrics: MetricsCollector
    models: ModelStore
    engine_info: EngineInfo
    jobs: Any  # JobManager (import locale per evitare cicli)
    watchdog: Watchdog
    binds: dict[str, str] = field(default_factory=dict)
    started_at: float = field(default_factory=time.monotonic)
    first_run: bool = True
    local_node_id: str = LOCAL_NODE_ID
    #: task di download modelli in corso (id -> asyncio.Task)
    download_tasks: dict[str, Any] = field(default_factory=dict)
    _probe_done: bool = False

    # -- stato ---------------------------------------------------------------
    def uptime_s(self) -> float:
        return round(time.monotonic() - self.started_at, 1)

    def mode(self) -> str:
        return "federation" if self.config.federation.enabled else "lan"

    def status(self) -> dict[str, Any]:
        nodes = self.registry.list_nodes()
        online = [node for node in nodes if node.status == "online"]
        jobs = self.jobs.list_jobs(limit=5)
        active = self.jobs.active_jobs()
        models = self.models.installed()
        warnings: list[str] = []
        if self.config.network.rpc_transport == "clear":
            warnings.append(
                "data plane RPC in chiaro: ammesso solo su LAN fidata. "
                "I dati del prompt viaggiano non cifrati tra i tuoi PC."
            )
        if self.engine_info.id == "mock" or not self.engine_info.available:
            warnings.append(
                "motore simulato attivo (nessun modello reale): i job sono marcati "
                "source=simulated finche' non installi un engine pack verificato"
            )
        if not is_loopback(self.binds.get("control_host", "127.0.0.1")):
            warnings.append(
                f"control plane in ascolto su {self.binds['control_host']}:"
                f"{self.config.network.control_port} (rete privata, nessuna esposizione Internet)"
            )
        if self.config.federation.enabled:
            warnings.append(
                "federazione richiesta ma NON implementata in questa versione: "
                "modalita lan forzata, nessuna esposizione a Internet"
            )
        return {
            "app": APP_NAME,
            "version": __version__,
            "protocol": PROTOCOL_VERSION,
            "role": "hub",
            "mode": self.mode(),
            "started_at": self.db.get_meta("last_start_at"),
            "uptime_s": self.uptime_s(),
            "first_run": self.first_run,
            "gui_url": f"http://{self.binds.get('gui_host', '127.0.0.1')}:{self.config.network.gui_port}/",
            "binds": {
                "gui": f"{self.binds.get('gui_host')}:{self.config.network.gui_port}",
                "control": f"{self.binds.get('control_host')}:{self.config.network.control_port}",
                "node": f"{self.binds.get('node_host')}:{self.config.network.node_port}",
            },
            "engine": self.engine_info.model_dump(),
            "ctx_default": self.config.engine.ctx_default,
            "federation": {
                "enabled": False,
                "requested": self.config.federation.enabled,
                "implemented": False,
                "note": "Parte II non implementata in questa release",
            },
            "nodes": {
                "total": len(nodes),
                "online": len(online),
                "pending": len([n for n in nodes if n.status == "pending"]),
                "list": [node.id for node in online],
            },
            "jobs": {
                "active": len(active),
                "active_ids": [job.id for job in active],
                "recent": [
                    {
                        "id": job.id,
                        "model_id": job.model_id,
                        "strategy": job.strategy,
                        "status": job.status,
                        "degraded": job.degraded,
                    }
                    for job in jobs
                ],
            },
            "models": {"installed": len(models), "ids": [record.id for record in models]},
            "watchdog": self.watchdog.status(),
            "warnings": warnings,
            "paths": {
                "data_dir": str(self.paths.data_dir),
                "models_dir": str(effective_models_dir(self.config, self.paths)),
                "logs_dir": str(self.paths.logs_dir),
                "reports_dir": str(self.paths.reports_dir),
            },
        }

    def acknowledge_onboarding(self) -> None:
        self.db.set_meta("onboarding_done", "1")
        self.config.app.onboarding_done = True
        save_config(self.config, self.paths)
        self.first_run = False

    # -- impostazioni ---------------------------------------------------------
    def settings_view(self) -> dict[str, Any]:
        return {
            "config": self.config.model_dump(),
            "effective": {
                "models_dir": str(effective_models_dir(self.config, self.paths)),
                "engine_dir": str(effective_engine_dir(self.config, self.paths)),
                "config_file": str(self.paths.config_file),
                "db_file": str(self.paths.db_file),
            },
            "binds": self.binds,
            "engine": self.engine_info.model_dump(),
            "federation_implemented": False,
        }

    def apply_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Valida e salva la config; ritorna se serve un riavvio."""
        from pydantic import ValidationError

        from .errors import MeshError

        current = self.config.model_dump()
        merged = _deep_merge(current, payload or {})
        if isinstance(merged.get("federation"), dict):
            merged["federation"]["enabled"] = False  # Parte II non implementata
        from .config import Config as ConfigModel

        try:
            new_config = ConfigModel.model_validate(merged)
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                for err in exc.errors()
            )
            raise MeshError("E_VALIDATION", detail=details) from exc
        restart_fields = {
            "network": {"gui_port", "control_port", "control_host", "node_port", "node_host", "lan_enabled"},
            "engine": {"backend", "engine_dir"},
        }
        restart = False
        old = self.config.model_dump()
        new_dump = new_config.model_dump()
        for section, fields in restart_fields.items():
            for field_name in fields:
                if old.get(section, {}).get(field_name) != new_dump.get(section, {}).get(field_name):
                    restart = True
        save_config(new_config, self.paths)
        self.config = new_config
        self.db.add_event("settings_updated", {"restart_required": restart})
        if new_config.federation.enabled:
            self.db.execute(
                "UPDATE meta SET value='0' WHERE key='federation_requested'"
            )
        return {"saved": True, "restart_required": restart, "settings": self.settings_view()}

    # -- rete ----------------------------------------------------------------
    async def probe_nodes(self) -> list[dict[str, Any]]:
        """Misura RTT (e throughput la prima volta) verso i nodi online."""
        results: list[dict[str, Any]] = []
        for node in self.registry.online_nodes():
            if node.is_local:
                continue
            try:
                endpoint = self.registry.endpoint_for(node)
            except Exception:  # pragma: no cover
                continue
            client = NodeClient(endpoint)
            rtt = await client.measure_rtt()
            mbps = None
            if not self._probe_done:
                mbps = await client.measure_throughput_mbps()
            self.registry.set_measured_network(node.id, rtt_ms=rtt, mbps=mbps)
            results.append({"node_id": node.id, "rtt_ms": rtt, "mbps": mbps})
        self._probe_done = True
        return results

    # -- diagnosi -------------------------------------------------------------
    async def diag(self) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(check_id: str, status: str, title: str, detail: str = "", remediation: str = "") -> None:
            checks.append(
                {
                    "id": check_id,
                    "status": status,
                    "title": title,
                    "detail": detail,
                    "remediation": remediation,
                }
            )

        # porta GUI / control / nodo
        add(
            "gui_port",
            "ok",
            f"GUI in ascolto su {self.binds.get('gui_host')}:{self.config.network.gui_port}",
            "solo loopback: la GUI non e' mai esposta in LAN (cap. 4.1)",
        )
        control_host = self.binds.get("control_host", "127.0.0.1")
        if is_loopback(control_host):
            add(
                "control_lan",
                "warn",
                "control plane solo locale",
                "con 'loopback' nessun altro PC puo' accoppiarsi",
                "Impostazioni > Rete > control_host = lan (rete privata fidata)",
            )
        else:
            add(
                "control_lan",
                "ok",
                f"control plane su interfaccia privata ({control_host})",
                "raggiungibile solo dalla tua LAN; nessuna esposizione Internet",
            )
        # DB
        try:
            integrity = self.db.scalar("PRAGMA integrity_check")
            add(
                "db",
                "ok" if str(integrity).lower() == "ok" else "error",
                "Database SQLite integro",
                f"integrity_check={integrity} schema={self.db.schema_version()}",
                "Ripristina un backup da Impostazioni o riavvia MeshAI",
            )
        except Exception as exc:  # pragma: no cover
            add("db", "error", "Database non leggibile", str(exc), "Ripristina un backup")
        # motore
        engine_dir = effective_engine_dir(self.config, self.paths)
        packs = installed_packs(engine_dir)
        if self.engine_info.available and self.engine_info.id != "mock":
            add(
                "engine",
                "ok",
                f"motore {self.engine_info.id} disponibile",
                f"build={self.engine_info.build_id} version={self.engine_info.version}",
            )
            for pack in packs:
                verify = verify_pack(
                    {"build_id": pack["build_id"], "binaries": {}},
                    engine_dir,
                )
                if not verify.get("ok"):  # pragma: no cover
                    add("engine_checksum", "warn", "pack non verificato", str(verify))
        else:
            add(
                "engine",
                "warn",
                "nessun engine pack installato: motore simulato",
                "i job funzionano con source=simulated; nessun modello reale caricato",
                f"Aggiungi un engine pack verificato in {engine_dir} (vedi docs/INSTALL_*.md)",
            )
        # modelli
        models = self.models.installed()
        missing = [record.id for record in models if not self.models.file_ok(record)]
        add(
            "models",
            "ok" if not missing else "warn",
            f"{len(models)} modelli installati",
            ("file mancanti: " + ", ".join(missing)) if missing else "tutti i file presenti",
            "Reimporta o riscarica i modelli mancanti dalla pagina Modelli",
        )
        # nodi / build / vram / rete
        nodes = self.registry.list_nodes()
        online = [node for node in nodes if node.status == "online"]
        add(
            "nodes",
            "ok" if online else "warn",
            f"{len(online)}/{len(nodes)} nodi online",
            ", ".join(f"{node.name or node.id} ({node.status})" for node in nodes) or "nessun nodo accoppiato",
            "Genera un codice nella Home e accoppia un altro PC",
        )
        builds = {
            node.manifest.engine.build_id
            for node in online
            if node.manifest and node.manifest.engine.build_id
        }
        add(
            "build",
            "ok" if len(builds) <= 1 else "error",
            "build del motore omogenea" if len(builds) <= 1 else "build diverse tra i nodi",
            f"build: {sorted(builds)}" if builds else "nessun nodo con build dichiarata",
            "Installa lo stesso engine pack su tutti i nodi",
        )
        for node in online:
            manifest = node.manifest
            if manifest and manifest.gpus:
                free = round(sum(gpu.vram_free_gb or 0 for gpu in manifest.gpus), 2)
                total = round(sum(gpu.vram_total_gb or 0 for gpu in manifest.gpus), 2)
                add(
                    f"vram_{node.id}",
                    "ok" if free > 0 else "warn",
                    f"VRAM {node.name or node.id}: {free}/{total} GB liberi",
                    f"RTT {node.rtt_ms if node.rtt_ms is not None else 'non misurato'}",
                    "Chiudi altri programmi GPU se la VRAM libera e' insufficiente",
                )
        disk = self.models.installed()
        try:
            import shutil

            free_gb = round(shutil.disk_usage(str(effective_models_dir(self.config, self.paths))).free / 1e9, 1)
            add(
                "disk",
                "ok" if free_gb > 10 else "warn",
                f"spazio libero modelli: {free_gb} GB",
                f"{effective_models_dir(self.config, self.paths)}",
                "Libera spazio o cambia cartella modelli in Impostazioni",
            )
        except OSError:  # pragma: no cover
            pass
        # data plane
        add(
            "data_plane",
            "warn" if self.config.network.rpc_transport == "clear" else "ok",
            "data plane RPC in chiaro (solo LAN fidata)"
            if self.config.network.rpc_transport == "clear"
            else "data plane RPC in tunnel",
            "le attivazioni viaggiano non cifrate tra i tuoi PC: usa reti fidate",
            "Imposta network.rpc_transport = tunnel fuori dalla LAN fidata",
        )
        add(
            "federation",
            "info",
            "federazione non implementata",
            "Parte II del progetto: spenta di default, nessuna esposizione a Internet",
        )
        # processi del motore non tracciati
        orphans = _orphan_engine_processes()
        add(
            "orphans",
            "warn" if orphans else "ok",
            "nessun processo del motore orfano" if not orphans else f"{len(orphans)} processi del motore non tracciati",
            ", ".join(orphans[:5]),
            "Ferma i job e riavvia MeshAI; sui nodi il lease libera i processi",
        )
        has_error = any(item["status"] == "error" for item in checks)
        return {
            "ok": not has_error,
            "checked_at": utcnow_iso(),
            "checks": checks,
            "version": __version__,
            "engine": self.engine_info.model_dump(),
            "binds": self.binds,
        }

    # -- chiusura ------------------------------------------------------------
    async def shutdown(self) -> None:
        await self.watchdog.stop()
        try:
            await self.jobs.shutdown()
        finally:
            self.db.add_event("hub_stopped", {})
            self.db.close()


def _orphan_engine_processes() -> list[str]:
    names = {"llama-server", "llama-server.exe", "rpc-server", "rpc-server.exe"}
    found: list[str] = []
    try:
        import psutil

        for process in psutil.process_iter(["pid", "name"]):
            name = process.info.get("name") or ""
            if name in names:
                found.append(f"{name} pid={process.info.get('pid')}")
    except Exception:  # pragma: no cover
        pass
    return found


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def build_hub(
    config: Config | None = None,
    paths: Paths | None = None,
    *,
    db: Database | None = None,
) -> HubServices:
    """Costruisce tutti i servizi dell'hub (usato da app, CLI e test)."""
    from .jobs import JobManager

    paths = paths or resolve_paths()
    config = config or _load_config(paths)
    paths.ensure()
    db = db or Database(paths.db_file)
    secrets = SecretStore(paths.secret_file)
    binds = resolve_binds(config)
    pairing = PairingManager(
        db,
        secrets,
        config,
        control_host=binds["control_host"],
        control_port=config.network.control_port,
        hub_name="MeshAI hub",
    )
    registry = NodeRegistry(db, pairing)
    metrics = MetricsCollector(db)
    engine_info = detect_engine(config)
    models = ModelStore(config, paths, db, engine_id=engine_info.id)
    if engine_info.id == "mock":
        models.ensure_demo_model()
    local_manifest = build_manifest(
        LOCAL_NODE_ID,
        config,
        name=f"hub ({socket.gethostname()})",
        engine=engine_info,
        cached_models=[],
    )
    local_manifest.http_port = None
    registry.ensure_local_node(local_manifest)
    jobs = JobManager(
        config,
        paths,
        db,
        registry,
        metrics,
        models,
        local_node_id=LOCAL_NODE_ID,
    )
    watchdog = Watchdog(config, db, registry, jobs)
    first_run = db.get_meta("onboarding_done") != "1"
    db.set_meta("last_start_at", utcnow_iso())
    db.add_event(
        "hub_started",
        {
            "version": __version__,
            "mode": "lan" if not config.federation.enabled else "federation",
            "engine": engine_info.id,
            "binds": binds,
        },
    )
    reconciled = jobs.reconcile_startup()
    registry.mark_all_offline_on_startup()
    db.add_event("hub_reconciled", {"jobs_failed": reconciled})
    return HubServices(
        config=config,
        paths=paths,
        db=db,
        secrets=secrets,
        pairing=pairing,
        registry=registry,
        metrics=metrics,
        models=models,
        engine_info=engine_info,
        jobs=jobs,
        watchdog=watchdog,
        binds=binds,
        first_run=first_run,
        local_node_id=LOCAL_NODE_ID,
    )


def _load_config(paths: Paths) -> Config:
    from .config import load_config

    return load_config(paths)


def env_override_home(path: str | os.PathLike[str]) -> None:
    """Imposta MESHAI_HOME (utile per istanze portable/test)."""
    os.environ["MESHAI_HOME"] = str(Path(path).expanduser())
