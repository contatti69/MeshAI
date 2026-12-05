"""Servizi dell'hub: costruzione, stato, impostazioni, diagnosi (cap. 4/11).

Un unico contenitore (`HubServices`) che l'API, la CLI e i test condividono.
Qui si decide anche il **bind** dei servizi: GUI sempre loopback, control plane e
HTTP nodo sull'interfaccia privata solo in modalita' `lan` (mai `0.0.0.0`).

Nella **rete locale** l'hub autentica i nodi MeshAI che rileva senza codice
(vedi `_on_availability_peer` e `auto_pair_node`); il codice resta per i
collegamenti remoti (`PairingManager.pair_node`).
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .config import Config, effective_engine_dir, effective_models_dir, save_config
from .db import Database, utcnow_iso
from .engine import get_engine
from .engine.installer import EngineInstaller
from .engine.packs import detect_engine, installed_packs, verify_pack
from .errors import MeshError
from .hardware import build_manifest
from .localnet import hub_control_url, hub_local_addresses
from .logging_setup import get_logger
from .metrics import MetricsCollector
from .models import EngineInfo
from .models_store import ModelStore
from .pairing import PairingManager
from .paths import Paths, resolve_paths
from .platform import is_loopback, private_ip, resolve_bind_host, run_command
from .platform_profile import classify_manifest, disk_usage, platform_classes, recommend
from .registry import NodeRegistry
from .repocatalog import RepoCatalog
from .secrets import SecretStore
from .transport import NodeClient
from .updates import ReleaseStore, is_newer, update_notice
from .watchdog import Watchdog

logger = get_logger("meshai.hub")

LOCAL_NODE_ID = "local-hub"
#: attesa minima fra due tentativi di auto-accoppiamento verso lo stesso nodo
AUTO_PAIR_COOLDOWN_S = 60.0
#: variabile d'ambiente per disattivare download/refresh di rete all'avvio (test/smoke)
NO_AUTO_NET_ENV = "MESHAI_DISABLE_AUTO_ENGINE"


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
    #: rete di disponibilita' (AvailabilityMesh, avviata nel lifespan dell'app)
    availability: Any = None
    #: archivio delle release pubblicate in LAN (ReleaseStore)
    releases: Any = None
    #: elezione hub attivo/riserva (failover.py) e task che la aggiorna
    election: Any = None
    #: installazione/aggiornamento del motore (engine/installer.py)
    engine_installer: Any = None
    #: motore iniettato (test/estensioni): se presente sostituisce `detect_engine`
    engine_override: Any = None
    #: repository GGUF pubblici (repocatalog.py)
    repos: Any = None
    #: chat agentica (agent.py)
    agent: Any = None
    #: task di refresh manuale dei repository
    repo_task: Any = None
    #: task di manutenzione avviati dal lifespan (rete motore/repository)
    _maintenance_tasks: list[Any] = field(default_factory=list)
    _failover_task: Any = None
    _probe_done: bool = False
    #: ultimo tentativo di auto-accoppiamento per nodo (host -> monotonic)
    _auto_pair_attempts: dict[str, float] = field(default_factory=dict)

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
        if not self.engine_info.available:
            warnings.append(
                "motore llama.cpp non disponibile: nessun engine pack verificato "
                "installato. I job non partono finche' l'installazione non e' "
                "completata (Home > Installa motore)"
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
            "availability": self.availability_summary(),
            "pairing": self.pairing_summary(),
            "failover": self.failover_view(),
            "totals": self.cluster_totals(),
            "release": self.release_summary(),
            "engine_install": self.engine_install_summary(),
            "setup": self.setup_summary(),
            "platform": {"local": self.local_platform().public(self.config.app.language)},
            "repos": self.repos_summary(),
            "warnings": warnings,
            "paths": {
                "data_dir": str(self.paths.data_dir),
                "models_dir": str(effective_models_dir(self.config, self.paths)),
                "logs_dir": str(self.paths.logs_dir),
                "reports_dir": str(self.paths.reports_dir),
            },
        }

    def cluster_totals(self) -> dict[str, Any]:
        """Numeri globali della flotta: RAM, VRAM e latenza media fra i nodi.

        Somme sui soli nodi **online** (dati reali dal manifest/heartbeat), media
        aritmetica degli RTT misurati dal probe. Nessun valore inventato: i campi
        non misurati restano `None` (RT5).
        """
        from .registry import node_view

        views = [node_view(node) for node in self.registry.list_nodes()]
        online = [view for view in views if view.get("status") == "online"]
        ram_total = ram_free = vram_total = vram_free = 0.0
        rtts: list[float] = []
        with_gpu = 0
        for view in online:
            cpu = view.get("cpu") or {}
            ram_total += float(cpu.get("ram_total_gb") or 0.0)
            ram_free += float(cpu.get("ram_free_gb") or view.get("ram_free_gb") or 0.0)
            gpus = view.get("gpus") or []
            if gpus:
                with_gpu += 1
            for gpu in gpus:
                vram_total += float(gpu.get("vram_total_gb") or 0.0)
                vram_free += float(gpu.get("vram_free_gb") or 0.0)
            rtt = view.get("rtt_ms")
            if isinstance(rtt, (int, float)):
                rtts.append(float(rtt))
        return {
            "nodes_total": len(views),
            "nodes_online": len(online),
            "nodes_with_gpu": with_gpu,
            "ram_total_gb": round(ram_total, 2) if ram_total else None,
            "ram_free_gb": round(ram_free, 2) if ram_total else None,
            "vram_total_gb": round(vram_total, 2) if vram_total else None,
            "vram_free_gb": round(vram_free, 2) if vram_total else None,
            "rtt_avg_ms": round(sum(rtts) / len(rtts), 2) if rtts else None,
            "rtt_samples": len(rtts),
            "jobs_active": len(self.jobs.active_jobs()),
            "models_installed": len(self.models.installed()),
        }

    def acknowledge_onboarding(self) -> None:
        self.db.set_meta("onboarding_done", "1")
        self.config.app.onboarding_done = True
        save_config(self.config, self.paths)
        self.first_run = False

    # -- motore, piattaforma, primo avvio ------------------------------------
    def engine_view(self) -> dict[str, Any]:
        """Stato completo del motore: installato, aggiornamenti, download in corso."""
        if self.engine_installer is None:  # pragma: no cover - difensivo
            return {
                "engine_dir": str(effective_engine_dir(self.config, self.paths)),
                "installed": None,
                "state": {"state": "idle", "progress": 0.0},
                "engine": self.engine_info.model_dump(),
                "notes": ["installer non inizializzato"],
            }
        view = self.engine_installer.status()
        view["engine"] = self.engine_info.model_dump()
        return view

    def engine_install_summary(self) -> dict[str, Any]:
        if self.engine_installer is None:  # pragma: no cover - difensivo
            return {"state": {"state": "idle"}, "update_available": False}
        status = self.engine_installer.status()
        return {
            "state": status.get("state"),
            "busy": status.get("busy"),
            "installed_version": status.get("installed_version"),
            "latest_version": status.get("latest_version"),
            "pinned_latest": (status.get("check") or {}).get("pinned_latest"),
            "upstream_latest": (status.get("check") or {}).get("upstream_latest"),
            "update_available": status.get("update_available"),
            "channel": status.get("channel"),
            "checked_at": (status.get("check") or {}).get("checked_at"),
            "notes": status.get("notes") or [],
            "engine_dir": status.get("engine_dir"),
        }

    def refresh_engine_backend(self) -> EngineInfo:
        """Rilegge il motore da disco dopo un'installazione e aggiorna i servizi.

        Con un motore iniettato (`engine_override`, usato dai test) si riusa
        quello: l'ambiente di test non ha binari reali da rilevare su disco.
        """
        override = self.engine_override
        info = override.detect() if override is not None else detect_engine(self.config)
        self.engine_info = info
        try:
            backend = override if override is not None else get_engine(self.config, self.paths, info)
            info = backend.detect() if hasattr(backend, "detect") else info
            self.jobs.engine = backend
            self.jobs.engine_info = info
            self.engine_info = info
        except Exception:  # pragma: no cover - difensivo
            logger.exception("refresh del backend del motore fallito")
        self.models.engine_id = self.engine_info.id
        try:
            existing = self.registry.get(self.local_node_id)
            name = existing.name or f"hub ({socket.gethostname()})"
            manifest = build_manifest(self.local_node_id, self.config, name=name, engine=self.engine_info)
            manifest.http_port = None
            self.registry.ensure_local_node(manifest)
        except Exception:  # pragma: no cover - il manifest locale non e' critico
            logger.debug("manifest del nodo locale non aggiornato", exc_info=True)
        self.db.add_event(
            "engine_refreshed",
            {
                "engine": self.engine_info.id,
                "build": self.engine_info.build_id,
                "available": self.engine_info.available,
            },
        )
        return self.engine_info

    def local_engine_manifest(self) -> Any:
        try:
            node = self.registry.get(self.local_node_id)
            if node.manifest is not None:
                return node.manifest
        except Exception:  # pragma: no cover - nodo locale assente
            pass
        return build_manifest(self.local_node_id, self.config, engine=self.engine_info)

    def local_platform(self) -> Any:
        return classify_manifest(self.local_engine_manifest())

    def platform_summary(self) -> dict[str, Any]:
        profile = self.local_platform()
        lang = self.config.app.language
        return {
            "local": profile.public(lang),
            "classes": platform_classes(lang),
            "source": "detected+estimate",
        }

    def setup_summary(self) -> dict[str, Any]:
        """Stato del primo avvio: motore, cartella modelli e spazio dichiarato."""
        storage = self.config.storage
        models_dir = effective_models_dir(self.config, self.paths)
        usage = disk_usage(models_dir)
        free_gb = (usage or {}).get("free_gb")
        return {
            "first_run": bool(self.first_run),
            "storage_confirmed": bool(storage.confirmed),
            "models_dir": str(models_dir),
            "max_gb": float(storage.max_gb),
            "free_gb": free_gb,
            "total_gb": (usage or {}).get("total_gb"),
            "suggested_max_gb": round(float(free_gb) * 0.8, 1) if free_gb else None,
            "engine_ready": bool(self.engine_info.available and self.engine_info.id == "llamacpp"),
            "needs_setup": not bool(storage.confirmed),
        }

    def apply_storage_setup(
        self,
        *,
        models_dir: str,
        max_gb: float,
        confirm: bool = True,
    ) -> dict[str, Any]:
        """Conferma (chiedendo all'utente) cartella e spazio dei modelli."""
        target = (
            Path(models_dir).expanduser().resolve()
            if str(models_dir or "").strip()
            else effective_models_dir(self.config, self.paths)
        )
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / ".meshai-write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise MeshError(
                "E_VALIDATION",
                detail=f"cartella modelli non utilizzabile ({target}): {exc}",
            ) from exc
        if float(max_gb) < 0:
            raise MeshError("E_VALIDATION", detail="storage.max_gb non puo' essere negativo")
        usage = disk_usage(target) or {}
        free_gb = usage.get("free_gb")
        warnings: list[str] = []
        if free_gb is not None and float(max_gb) > float(free_gb):
            warnings.append(
                f"limite dichiarato {max_gb} GB maggiore dello spazio libero ({free_gb} GB)"
            )
        self.config.storage.models_dir = str(target)
        self.config.storage.max_gb = float(max_gb)
        self.config.storage.confirmed = bool(confirm)
        save_config(self.config, self.paths)
        self.db.add_event(
            "storage_configured",
            {"models_dir": str(target), "max_gb": float(max_gb), "confirmed": bool(confirm)},
        )
        view = self.setup_summary()
        view["warnings"] = warnings
        return view

    def repos_view(self) -> dict[str, Any]:
        if self.repos is None:  # pragma: no cover - difensivo
            return {"enabled": False, "models": 0, "sources": [], "last_refresh": None}
        summary = self.repos.summary()
        summary["language"] = self.config.app.language
        return summary

    def repos_summary(self) -> dict[str, Any]:
        if self.repos is None:  # pragma: no cover - difensivo
            return {"enabled": False, "models": 0, "stale": False, "refreshing": False}
        return {
            "enabled": bool(self.config.repositories.enabled),
            "models": self.repos.count(),
            "last_refresh": self.repos.last_refresh(),
            "stale": self.repos.needs_refresh(),
            "refreshing": self.repos.is_refreshing(),
        }

    def remote_models_view(
        self,
        *,
        class_id: str | None = None,
        source: str | None = None,
        quant: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Modelli dai repository con tok/s stimati per la piattaforma scelta."""
        from .platform_profile import representative_profile

        lang = self.config.app.language
        if not class_id or class_id == "local":
            profile = self.local_platform()
        else:
            profile = representative_profile(class_id)
        rows = self.repos.models(source=source, quant=quant, query=query, limit=limit) if self.repos else []
        from .platform_profile import estimate_tok_s

        enriched = []
        for row in rows:
            estimate = estimate_tok_s(row.get("bytes"), row.get("quant"), profile)
            item = dict(row)
            item.update(estimate)
            # `source` del modello (hf-api) e `estimate_source` della stima sono
            # due cose diverse: la stima non deve riscrivere la provenienza
            item["source"] = row.get("source") or "hf-api"
            item["estimate_source"] = estimate.get("source") or "estimate"
            # i parametri dichiarati nel nome del file valgono piu' della stima
            # ricavata da dimensione/quantizzazione (che sbaglia i file parziali)
            if row.get("params_b"):
                item["params_b"] = row["params_b"]
            enriched.append(item)
        enriched.sort(key=lambda item: item.get("tok_s") or 0, reverse=True)
        return {
            "profile": profile.public(lang),
            "class_id": profile.class_id,
            "models": enriched,
            "count": len(enriched),
            "cache": self.repos_summary(),
        }

    def recommended_models(self, *, class_id: str | None = None, limit: int = 6) -> dict[str, Any]:
        """Suggerimento: migliori modelli per categoria in base ai tok/s stimati."""
        from .platform_profile import representative_profile

        lang = self.config.app.language
        profile = self.local_platform() if not class_id or class_id == "local" else representative_profile(class_id)
        rows = self.repos.models(limit=300) if self.repos else []
        # includi anche il catalogo curato (se i repository sono vuoti/offline)
        for entry in self.models.catalog():
            rows.append(
                {
                    "id": entry.id,
                    "name": entry.name,
                    "bytes": entry.bytes,
                    "quant": entry.quant,
                    "license": entry.license,
                    "source": "catalog",
                }
            )
        result = recommend(rows, profile, limit=limit)
        return {"profile": profile.public(lang), "class_id": profile.class_id, "models": result}

    # -- manutenzione di rete all'avvio -------------------------------------
    def start_background_tasks(self) -> list[Any]:
        """Avvia (in background) installazione motore e refresh repository."""
        tasks: list[Any] = []
        if os.environ.get(NO_AUTO_NET_ENV) == "1":
            logger.info("manutenzione di rete saltata (%s=1)", NO_AUTO_NET_ENV)
            return tasks
        if self.engine_installer is not None and (
            self.config.engine.auto_install or self.config.engine.update_check
        ):
            tasks.append(
                asyncio.create_task(self.engine_maintenance(), name="meshai-engine-maintenance")
            )
        if self.repos is not None and self.config.repositories.enabled:
            tasks.append(
                asyncio.create_task(self.repos_maintenance(), name="meshai-repos-refresh")
            )
        self._maintenance_tasks = tasks
        return tasks

    async def engine_maintenance(self) -> None:
        """All'avvio: installa il pack se manca, controlla gli aggiornamenti e
        rende evidente (log + eventi + stato) quale motore e' stato attivato."""
        installer = self.engine_installer
        if installer is None:  # pragma: no cover
            return
        try:
            current = installer.current()
            logger.info(
                "motore: manutenzione all'avvio (installazione se mancante, "
                "controllo aggiornamenti)",
                extra={
                    "component": "engine",
                    "detail": {
                        "engine_dir": str(installer.engine_dir),
                        "installed": (current or {}).get("build_id"),
                        "auto_install": bool(self.config.engine.auto_install),
                        "update_check": bool(self.config.engine.update_check),
                    },
                },
            )
            status = await installer.ensure_async()
            state = (status or {}).get("state") or {}
            if state.get("state") == "error":
                logger.warning(
                    "motore: installazione non riuscita",
                    extra={
                        "component": "engine",
                        "detail": {
                            "error_code": state.get("error_code"),
                            "reason": state.get("error_detail") or state.get("message"),
                        },
                    },
                )
            self.refresh_engine_backend()
            info = self.engine_info
            detail = {
                "engine": info.id,
                "build": info.build_id,
                "version": info.version,
                "available": info.available,
                "install_state": (self.engine_install_summary().get("state") or {}),
            }
            if info.available:
                logger.info(
                    "motore llama.cpp attivo all'avvio",
                    extra={"component": "engine", "detail": detail},
                )
            else:
                logger.warning(
                    "motore llama.cpp non disponibile all'avvio: i job non partono",
                    extra={"component": "engine", "detail": detail},
                )
        except Exception:  # pragma: no cover - non blocca l'avvio dell'hub
            logger.exception("manutenzione del motore fallita")

    async def repos_maintenance(self) -> None:
        if self.repos is None:  # pragma: no cover
            return
        try:
            # a ogni avvio (se `refresh_on_start`) oppure quando la cache e' scaduta
            if self.repos.needs_refresh() or self.config.repositories.refresh_on_start:
                summary = await asyncio.to_thread(self.repos.refresh)
                logger.info(
                    "repository GGUF aggiornati",
                    extra={"models": summary.get("models"), "errors": len(summary.get("errors") or [])},
                )
        except Exception:  # pragma: no cover - offline non blocca l'app
            logger.warning("refresh dei repository non riuscito (offline?)", exc_info=True)

    def cancel_background_tasks(self) -> None:
        for task in getattr(self, "_maintenance_tasks", []):
            try:
                task.cancel()
            except Exception:  # pragma: no cover
                pass
        self._maintenance_tasks = []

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
            "engine_install": self.engine_install_summary(),
            "setup": self.setup_summary(),
            "repositories": self.repos_view(),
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
        # cambiare la cartella modelli dalle Impostazioni vale come conferma esplicita
        old_models_dir = (current.get("storage") or {}).get("models_dir") or ""
        new_models_dir = (merged.get("storage") or {}).get("models_dir") or ""
        if isinstance(merged.get("storage"), dict) and str(new_models_dir) != str(old_models_dir):
            merged["storage"]["confirmed"] = True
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
            "network": {
                "gui_port",
                "control_port",
                "control_host",
                "node_port",
                "node_host",
                "lan_enabled",
                "allow_generic_bind",
                "availability",
                "availability_port",
                "availability_interval_s",
                "availability_ttl_s",
            },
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
        # il pairing deve vedere subito le nuove impostazioni (auto/codice)
        self.pairing.config = new_config
        if self.engine_installer is not None:
            self.engine_installer.config = new_config
        if self.repos is not None:
            self.repos.config = new_config
            self.repos.section = new_config.repositories
        if self.agent is not None:
            self.agent.config = new_config
        engine_changed = any(
            old.get("engine", {}).get(field_name) != new_dump.get("engine", {}).get(field_name)
            for field_name in ("backend", "engine_dir", "variant")
        )
        if engine_changed:
            self.refresh_engine_backend()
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

    async def scan_network(
        self,
        *,
        cidrs: list[str] | None = None,
        timeout_ms: int = 350,
        concurrency: int = 128,
        icmp: bool = True,
        resolve_names: bool = True,
        max_hosts: int = 1024,
    ) -> dict[str, Any]:
        """Scansiona la LAN, riconosce MeshAI e annota i nodi gia' accoppiati.

        La misura e' reale (TCP/ICMP); per gli host che il registro conosce si
        aggiunge `known_node` con il manifest completo gia' sincronizzato, cosi'
        la GUI mostra l'hardware senza dover contattare il nodo.
        """
        from .errors import MeshError
        from .lanscan import scan_network as _scan_network
        from .registry import node_view

        try:
            result = await _scan_network(
                cidrs=cidrs,
                node_port=int(self.config.network.node_port),
                control_port=int(self.config.network.control_port),
                timeout_ms=timeout_ms,
                concurrency=concurrency,
                icmp=icmp,
                resolve_names=resolve_names,
                max_hosts=max_hosts,
            )
        except ValueError as exc:  # CIDR non valido o IPv6
            raise MeshError("E_VALIDATION", detail=str(exc)) from exc

        known: dict[str, Any] = {}
        for node in self.registry.list_nodes():
            if node.manifest is not None and node.manifest.network.private_ip:
                known[str(node.manifest.network.private_ip)] = node
        for host in result.get("hosts", []):
            node = known.get(host["ip"])
            if node is not None:
                host["known_node"] = node_view(node)
        result["known_nodes"] = len(known)

        # dopo la scansione i peer MeshAI entrano nella rete di disponibilita'
        if self.availability is not None:
            seeded = await self.availability.absorb_scan(
                result.get("hosts", []),
                node_port=int(self.config.network.node_port),
                control_port=int(self.config.network.control_port),
            )
            result["availability_seeded"] = seeded

        summary = result.get("summary") or {}
        self.db.add_event(
            "network_scan",
            {
                "hosts": summary.get("hosts_total", 0),
                "reachable": summary.get("reachable", 0),
                "meshai_active": summary.get("meshai_active", 0),
                "duration_ms": result.get("duration_ms"),
            },
        )
        return result

    # -- rete di disponibilita' ----------------------------------------------
    def availability_node_id(self) -> str:
        """ID univoco della macchina nella rete di disponibilità.

        Se ogni hub usasse `local-hub` (l'id interno del nodo locale) due hub
        della stessa LAN si scambierebbero per se stessi e non si vedrebbero mai;
        qui si aggiunge un suffisso derivato dall'hostname.
        """
        import re

        host = re.sub(r"[^a-z0-9]+", "-", socket.gethostname().lower()).strip("-")
        return f"{self.local_node_id}-{host or 'host'}"[:80]

    async def start_availability(self) -> Any:
        """Avvia il beacon UDP e l'ascolto dei peer (chiamato dal lifespan)."""
        if not self.config.network.availability:
            self.availability = None
            return None
        from .availability import AvailabilityMesh

        mesh = AvailabilityMesh(
            role="hub",
            node_id=self.availability_node_id(),
            snapshot_provider=self.availability_snapshot,
            port=int(self.config.network.availability_port),
            interval_s=float(self.config.network.availability_interval_s),
            ttl_s=float(self.config.network.availability_ttl_s),
            on_peer_update=self._on_availability_peer,
        )
        await mesh.start()
        self.availability = mesh
        return mesh

    async def stop_availability(self) -> None:
        if self.availability is not None:
            await self.availability.stop()
            self.availability = None

    def _on_availability_peer(self, event: str, peer: dict[str, Any]) -> None:
        """Registra gli aggiornamenti dei peer e, se locali, li autentica.

        E' il punto in cui l'app "rileva un nuovo nodo": appena la rete di
        disponibilita' vede un nodo MeshAI nella LAN **non ancora accoppiato**,
        l'hub gli chiede di collegarsi (il nodo risponde e viene autenticato
        senza codice dal control plane). Il codice resta solo per il remoto.
        """
        try:
            self.db.add_event(
                f"availability_peer_{event}",
                {
                    "node_id": peer.get("node_id"),
                    "role": peer.get("role"),
                    "source": peer.get("source"),
                },
                actor="availability",
            )
        except Exception:  # pragma: no cover - il DB non deve fermare il beacon
            logger.debug("evento peer disponibilita' non registrato", exc_info=True)
        if event == "up":
            try:
                scheduled = self.schedule_auto_pair(peer)
                if scheduled:
                    logger.info(
                        "nodo locale rilevato: avvio autenticazione automatica",
                        extra={
                            "component": "pairing",
                            "node_id": peer.get("node_id"),
                            "detail": {"address": peer.get("address")},
                        },
                    )
            except Exception:  # pragma: no cover - best effort
                logger.warning("auto-accoppiamento del peer non avviato", exc_info=True)

    # -- accoppiamento automatico in locale ----------------------------------
    def pairing_summary(self) -> dict[str, Any]:
        """Come l'hub sta gestendo l'autenticazione (per API/GUI/CLI)."""
        return {
            "auto_local": self.pairing.auto_local,
            "mode": "auto-local" if self.pairing.auto_local else "code",
            "local_addresses": list(self.pairing.local_addresses),
            "extra_local_cidrs": list(self.pairing.extra_local_cidrs),
            "code_ttl_s": self.pairing.code_ttl_s,
            "max_attempts": self.pairing.max_attempts,
            "remote_requires_code": True,
            "remote_requires_approval": self.pairing.require_approval_remote,
            "note": (
                "I nodi MeshAI dello stesso PC o della stessa LAN si autenticano "
                "da soli, senza codice. Il codice a 8 cifre serve ai collegamenti "
                "remoti (web/Internet/VPN)."
            ),
        }

    def _node_known(self, node_id: str) -> bool:
        if not node_id:
            return False
        row = self.db.query_one("SELECT id FROM nodes WHERE id=?", (node_id,))
        return row is not None

    def _auto_pair_skip(self, peer: dict[str, Any], reason: str) -> bool:
        logger.debug(
            "auto-accoppiamento non avviato per %s: %s",
            peer.get("node_id"),
            reason,
        )
        return False

    def _local_pair_host(self, peer: dict[str, Any]) -> str | None:
        """Indirizzo con cui raggiungere un nodo locale: annunciato, poi sorgente.

        Il nodo dichiara in `network.private_ip` l'interfaccia su cui ascolta;
        l'indirizzo sorgente del beacon può essere un'altra interfaccia della
        stessa macchina (es. virtuale Hyper-V/WSL) e non va usato per contattarlo.
        Si accetta il primo indirizzo **locale per l'hub**; `None` = remoto.
        """
        network = peer.get("network") or {}
        declared = str(network.get("private_ip") or "").strip()
        source = str(peer.get("address") or "").strip()
        for candidate in (declared, source):
            if candidate and self.pairing.is_local_client(candidate):
                return candidate
        return None

    def schedule_auto_pair(self, peer: dict[str, Any]) -> bool:
        """Avvia (una volta, con cooldown) il collegamento di un nodo locale.

        Sicurezze: solo peer con ruolo `node`, solo se **non gia' accoppiati**
        (il beacon dichiara `paired`), solo su indirizzi locali/fidati, cooldown
        per nodo per non generare traffico ripetuto. La fiducia vera resta
        all'`hello`: l'hub accetta la PSK automatica solo se il client TCP arriva
        da un indirizzo locale.
        """
        if not self.pairing.auto_local:
            return self._auto_pair_skip(peer, "pairing.auto_local disattivato")
        if str(peer.get("role") or "") != "node":
            return self._auto_pair_skip(peer, f"ruolo {peer.get('role')!r}")
        if bool(peer.get("paired")):
            return self._auto_pair_skip(peer, "peer gia' accoppiato")
        node_id = str(peer.get("node_id") or "")
        if node_id and self._node_known(node_id):
            return self._auto_pair_skip(peer, "nodo gia' noto all'hub")
        host = self._local_pair_host(peer)
        if not host:
            network = peer.get("network") or {}
            return self._auto_pair_skip(
                peer,
                "host non locale: "
                f"{peer.get('address')!r}/{network.get('private_ip')!r}",
            )
        ports = peer.get("http_ports") or {}
        try:
            port = int(ports.get("node") or self.config.network.node_port)
        except (TypeError, ValueError):
            port = int(self.config.network.node_port)
        key = node_id or host
        now = time.monotonic()
        last = self._auto_pair_attempts.get(key, 0.0)
        if last and now - last < AUTO_PAIR_COOLDOWN_S:
            return self._auto_pair_skip(peer, "cooldown")
        self._auto_pair_attempts[key] = now
        try:
            asyncio.get_running_loop().create_task(
                self._auto_pair_peer(host, port, expected_node_id=node_id),
                name=f"meshai-autopair-{node_id or host}",
            )
        except RuntimeError:  # pragma: no cover - nessun loop attivo (CLI/test)
            return False
        return True

    async def _auto_pair_peer(
        self,
        host: str,
        port: int,
        *,
        expected_node_id: str = "",
        source: str = "availability",
    ) -> dict[str, Any]:
        """Chiede al nodo rilevato di accoppiarsi (il nodo chiama l'hub)."""
        import httpx

        node_url = f"http://{host}:{int(port)}"
        hub_url = hub_control_url(self.binds, self.config.network.control_port)
        result: dict[str, Any] = {
            "ok": False,
            "node_url": node_url,
            "hub_url": hub_url,
            "expected_node_id": expected_node_id,
            "source": source,
            "status_code": None,
            "detail": "",
        }
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.post(
                    f"{node_url}/node/pair",
                    json={"auto": True, "hub_url": hub_url},
                )
            result["status_code"] = response.status_code
            try:
                result["result"] = response.json() if response.content else {}
            except ValueError:  # pragma: no cover - risposta non JSON
                result["result"] = {}
            result["ok"] = response.status_code < 400
        except httpx.HTTPError as exc:
            result["detail"] = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # pragma: no cover - difensivo
            result["detail"] = f"{type(exc).__name__}: {exc}"
        try:
            self.db.add_event(
                "node_auto_pair_requested" if result["ok"] else "node_auto_pair_failed",
                {
                    "node_url": node_url,
                    "expected_node_id": expected_node_id,
                    "source": source,
                    "status_code": result.get("status_code"),
                    "detail": result.get("detail") or None,
                },
                actor="hub",
            )
        except Exception:  # pragma: no cover
            logger.debug("evento auto-accoppiamento non registrato", exc_info=True)
        return result

    async def auto_pair_node(
        self,
        host: str,
        port: int | None = None,
        *,
        node_id: str = "",
        source: str = "api",
    ) -> dict[str, Any]:
        """Collega automaticamente un nodo locale rilevato (nessun codice)."""
        candidate = str(host or "").strip()
        if not candidate:
            raise MeshError("E_VALIDATION", detail="host del nodo mancante")
        if not self.pairing.is_local_client(candidate):
            raise MeshError("E_PAIR_LOCAL_ONLY", detail=candidate)
        node_port = int(port or self.config.network.node_port)
        if not 1 <= node_port <= 65535:
            raise MeshError("E_VALIDATION", detail=f"porta nodo non valida: {node_port}")
        if node_id and self._node_known(node_id):
            raise MeshError("E_PAIR_ALREADY", detail=node_id)
        return await self._auto_pair_peer(
            candidate, node_port, expected_node_id=node_id, source=source
        )

    async def auto_pair_from_availability(self) -> list[dict[str, Any]]:
        """Collega tutti i nodi locali gia' presenti nella rete di disponibilita'."""
        if self.availability is None or not self.pairing.auto_local:
            return []
        results: list[dict[str, Any]] = []
        for peer in self.availability.peers():
            if not self.schedule_auto_pair(peer):
                continue
            host = self._local_pair_host(peer) or ""
            if not host:  # pragma: no cover - peer scaduto tra le due letture
                continue
            ports = peer.get("http_ports") or {}
            port = int(ports.get("node") or self.config.network.node_port)
            results.append(
                await self._auto_pair_peer(
                    host,
                    port,
                    expected_node_id=str(peer.get("node_id") or ""),
                    source="availability-manual",
                )
            )
        return results

    def availability_snapshot(self) -> dict[str, Any]:
        """Annuncio della macchina hub: risorse reali dal manifest locale."""
        from .availability import snapshot_from_manifest

        manifest = None
        try:
            manifest = self.registry.get(self.local_node_id).manifest
        except Exception:  # pragma: no cover - registro non pronto
            manifest = None
        if manifest is None:  # pragma: no cover - difensivo
            return {
                "app": APP_NAME,
                "version": __version__,
                "role": "hub",
                "node_id": self.availability_node_id(),
                "name": socket.gethostname(),
                "cpu": None,
                "gpus": [],
                "release": self.release_compact(),
            }
        snapshot = snapshot_from_manifest(
            manifest,
            role="hub",
            node_id=self.availability_node_id(),
            jobs_running=len(self.jobs.active_jobs()),
            accepting_jobs=True,
            uptime_s=self.uptime_s(),
            http_ports={
                "control": int(self.config.network.control_port),
                "node": int(self.config.network.node_port),
            },
        )
        # l'ultima release pubblicata viaggia nel beacon: tutti gli hub della
        # LAN la vedono senza pairing (aggiornamento automatico annunciato)
        snapshot["release"] = self.release_compact()
        # ruolo hub (attivo/riserva) e priorita': gli altri hub e i nodi della
        # LAN devono poter decidere chi comanda senza chiedere al control plane
        snapshot["failover"] = self._election().block()
        return snapshot

    def _availability_nodes(self) -> list[dict[str, Any]]:
        """Risorse dei nodi accoppiati note all'hub (anche se non fanno beacon)."""
        items: list[dict[str, Any]] = []
        for node in self.registry.list_nodes():
            if node.is_local:
                continue
            manifest = node.manifest
            resources: dict[str, Any] = {
                "cpu": None,
                "gpus": [],
                "ram_free_gb": None,
                "vram_free_gb": None,
            }
            if manifest is not None:
                resources = {
                    "cpu": manifest.cpu.model_dump() if manifest.cpu else None,
                    "gpus": [gpu.model_dump() for gpu in manifest.gpus],
                    "ram_free_gb": manifest.cpu.ram_free_gb if manifest.cpu else None,
                    "vram_free_gb": round(
                        sum(g.vram_free_gb or 0 for g in manifest.gpus), 3
                    )
                    if manifest.gpus
                    else None,
                }
            items.append(
                {
                    "node_id": node.id,
                    "name": node.name or node.id,
                    "role": "node",
                    "status": node.status,
                    "reachable": node.status == "online",
                    "rtt_ms": node.rtt_ms,
                    "sovereignty": node.sovereignty,
                    "app_version": manifest.app_version
                    if manifest is not None
                    else None,
                    "engine": manifest.engine.id
                    if manifest is not None and manifest.engine
                    else None,
                    "os": node.os,
                    "arch": node.arch,
                    "resources": resources,
                }
            )
        return items

    def availability_view(self) -> dict[str, Any]:
        """Vista per `/api/availability` e per gli aggiornamenti ai nodi."""
        mesh_view = (
            self.availability.view()
            if self.availability is not None
            else {
                "enabled": False,
                "listening": False,
                "peers": [],
                "count": 0,
                "port": int(self.config.network.availability_port),
                "interval_s": float(self.config.network.availability_interval_s),
                "ttl_s": float(self.config.network.availability_ttl_s),
                "self": self.availability_snapshot(),
            }
        )
        nodes = self._availability_nodes()
        peers_by_id = {
            peer.get("node_id"): peer for peer in (mesh_view.get("peers") or [])
        }
        merged_nodes: list[dict[str, Any]] = []
        for item in nodes:
            peer = peers_by_id.pop(item["node_id"], None)
            if peer is None:
                merged_nodes.append(item)
                continue
            merged = dict(item)
            merged["source"] = peer.get("source")
            merged["age_s"] = peer.get("age_s")
            merged["accepting_jobs"] = peer.get("accepting_jobs")
            if peer.get("app_version"):
                merged["app_version"] = peer.get("app_version")
            if peer.get("release"):
                merged["release"] = peer.get("release")
            if not (merged.get("resources") or {}).get("cpu") and peer.get("cpu"):
                merged["resources"] = {
                    **(merged.get("resources") or {}),
                    "cpu": peer.get("cpu"),
                    "gpus": peer.get("gpus") or [],
                    "ram_free_gb": (peer.get("cpu") or {}).get("ram_free_gb"),
                }
            merged_nodes.append(merged)
        # i nodi accoppiati compaiono una volta sola, arricchiti dagli annunci
        # beacon; i peer restano quelli non accoppiati o visti solo in rete
        peers = list(peers_by_id.values())
        nodes = merged_nodes
        return {
            "enabled": self.availability is not None,
            "updated_at": utcnow_iso(),
            "mesh": {**mesh_view, "peers": peers, "count": len(peers)},
            "self": mesh_view.get("self") or self.availability_snapshot(),
            "peers": peers,
            "nodes": nodes,
            "counts": {
                "peers": len(peers),
                "nodes": len(nodes),
                "reachable_nodes": sum(1 for item in nodes if item["reachable"]),
                "accepting_peers": sum(
                    1 for item in peers if item.get("accepting_jobs")
                ),
            },
        }

    def availability_summary(self) -> dict[str, Any]:
        """Contatori compatti per `/api/status`."""
        if self.availability is None:
            return {"enabled": False, "count": 0, "listening": False}
        return self.availability.summary()

    def availability_for_nodes(self) -> dict[str, Any]:
        """Aggiornamento compatto inviato ai nodi accoppiati con l'heartbeat.

        Ogni nodo viene cosi' informato dei peer raggiungibili e delle risorse
        disponibili anche se il beacon UDP non arriva fino a lui.
        """
        view = self.availability_view()
        peers = [
            {
                "node_id": peer.get("node_id"),
                "name": peer.get("name"),
                "role": peer.get("role"),
                "cpu": peer.get("cpu"),
                "gpus": peer.get("gpus"),
                "disk": peer.get("disk"),
                "engine": (peer.get("engine") or {}).get("id")
                if isinstance(peer.get("engine"), dict)
                else peer.get("engine"),
                "accepting_jobs": peer.get("accepting_jobs"),
                "age_s": peer.get("age_s"),
                "source": peer.get("source"),
            }
            for peer in view.get("peers") or []
        ]
        return {
            "updated_at": view.get("updated_at"),
            "peers": peers,
            "nodes": view.get("nodes") or [],
            "count": len(peers) + len(view.get("nodes") or []),
        }

    # -- failover fra hub: uno attivo, gli altri in riserva -------------------
    def _election(self) -> Any:
        """Elezione hub attivo/riserva di questa istanza (creata una sola volta)."""
        from .failover import from_config

        if self.election is None:
            self.election = from_config(self.config, node_id=self.availability_node_id())
        return self.election

    def _failover_entries(self) -> list[dict[str, Any]]:
        """Hub visti sulla rete di disponibilita' (priorita' e stato annunciati)."""
        from .failover import hub_entry

        if self.availability is None:
            return []
        legacy = int(getattr(self.config.failover, "legacy_peer_priority", 200))
        entries: list[dict[str, Any]] = []
        for peer in self.availability.peers():
            entry = hub_entry(peer, legacy_priority=legacy)
            if entry is not None:
                entries.append(entry)
        return entries

    def failover_view(self) -> dict[str, Any]:
        """Stato del failover per API/GUI: ruolo, priorita' e hub visti."""
        election = self._election()
        view = election.view()
        if not self.config.failover.enabled:
            view["state"] = "off"
            view["role"] = "failover spento (hub sempre attivo)"
        view["status"] = view["state"]
        view["peers"] = [
            {
                "node_id": entry["node_id"],
                "priority": entry["priority"],
                "state": entry["state"],
                "url": entry["url"],
            }
            for entry in self._failover_entries()
        ]
        view["node_switch_s"] = float(self.config.failover.node_switch_s)
        view["switch_back"] = bool(self.config.failover.switch_back)
        view["legacy_peer_priority"] = int(self.config.failover.legacy_peer_priority)
        return view

    def evaluate_failover(self, *, now: float | None = None) -> dict[str, Any]:
        """Ricalcola il ruolo dell'hub; registra un evento se cambia."""
        election = self._election()
        entries = self._failover_entries()
        decision = election.observe(entries, now=now)
        if decision.get("changed"):
            self.db.add_event(
                f"failover_{election.state}",
                {
                    "reason": decision.get("reason"),
                    "winner": decision.get("winner"),
                    "peers": len(entries),
                    "priority": election.priority,
                },
                actor="failover",
            )
            logger.warning(
                "failover: questo hub ora e' %s (%s)",
                election.state,
                decision.get("reason"),
            )
        return decision

    async def _adopt_nodes(self) -> list[dict[str, Any]]:
        """Da hub appena attivo: invita i nodi della LAN a riportarsi qui."""
        try:
            return await self.auto_pair_from_availability()
        except Exception:  # pragma: no cover - best effort
            logger.debug("adozione dei nodi dopo il subentro non riuscita", exc_info=True)
            return []

    async def _failover_loop(self) -> None:
        interval = max(1.0, min(5.0, float(self.config.failover.absent_s) / 3.0))
        while True:
            await asyncio.sleep(interval)
            try:
                decision = self.evaluate_failover()
            except asyncio.CancelledError:  # pragma: no cover
                raise
            except Exception:  # pragma: no cover - il loop non deve morire
                logger.warning("valutazione del failover fallita", exc_info=True)
                continue
            if (
                decision.get("changed")
                and self.election is not None
                and self.election.state == "primary"
            ):
                await self._adopt_nodes()

    async def start_failover(self) -> None:
        """Avvia la sorveglianza del ruolo (chiamata dal lifespan dell'app)."""
        if not self.config.failover.enabled or self.availability is None:
            return
        self.evaluate_failover()
        self._failover_task = asyncio.create_task(
            self._failover_loop(), name="meshai-failover"
        )

    async def stop_failover(self) -> None:
        task, self._failover_task = self._failover_task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # pragma: no cover - stop best effort
            pass

    # -- release e aggiornamenti automatici ----------------------------------
    def _control_base_url(self) -> str | None:
        """URL LAN del control plane (dove i nodi scaricano gli artefatti)."""
        host = str(self.binds.get("control_host") or "")
        # MESH_UPDATE_CONTROL_FALLBACK: un bind su tutte le interfacce
        # (0.0.0.0) non e' un indirizzo scaricabile dai nodi: si usa l'IP LAN.
        if host in ("0.0.0.0", "::"):
            from .lanscan import primary_ipv4

            host = primary_ipv4() or ""
        if not host or host in ("127.0.0.1", "localhost", "::1"):
            return None
        return f"http://{host}:{int(self.config.network.control_port)}"

    def release_artifact_url(self, name: str | None) -> str | None:
        base = self._control_base_url()
        if base is None or not name:
            return None
        from urllib.parse import quote

        return f"{base}/cp/releases/artifact/{quote(str(name))}"

    def release_compact(self) -> dict[str, Any] | None:
        """Release corrente come annunciata nel beacon di scoperta."""
        latest = self.releases.latest() if self.releases is not None else None
        if not latest:
            return None
        return {
            "app": "MeshAI",
            "version": latest.get("version"),
            "channel": latest.get("channel"),
            "published_at": latest.get("published_at"),
        }

    def release_view(self) -> dict[str, Any]:
        """Storico release, versione corrente e disponibilita' di aggiornamento."""
        if self.releases is None:  # pragma: no cover - build_hub lo crea sempre
            return {"current_version": __version__, "latest": None, "releases": [], "update_available": False}
        view = self.releases.view(__version__)
        view["control_url"] = self._control_base_url()
        view["hub_node_id"] = self.local_node_id
        view["updates_mode"] = self.config.updates.mode
        return view

    def publish_release(
        self,
        version: str,
        artifact_path: str,
        *,
        channel: str = "stable",
        notes: str = "",
        manual_path: str | None = None,
    ) -> dict[str, Any]:
        """Pubblica una release e la annuncia a tutti gli hub della LAN.

        ``artifact_path`` è la variante **auto installante** (wheel applicata dai
        nodi); ``manual_path`` è la variante **da installare a mano** (eseguibile
        unico standalone) registrata nella stessa release.
        """
        manifest = self.releases.publish(
            version,
            artifact_path,
            channel=channel,
            notes=notes,
            manual=manual_path,
        )
        self.db.add_event(
            "release_published",
            {
                "version": manifest.get("version"),
                "channel": manifest.get("channel"),
                "sha256": manifest.get("sha256"),
                "manual_name": manifest.get("manual_name") or None,
            },
            actor="updates",
        )
        logger.info(
            "nuova release %s disponibile per tutti gli hub collegati in rete locale",
            manifest.get("version"),
            extra={"component": "updates", "detail": manifest},
        )
        return manifest

    async def broadcast_release(self) -> int:
        """Invia subito il beacon aggiornato (oltre al ciclo periodico)."""
        if self.availability is None:
            return 0
        return await self.availability.send_once()

    def update_notice_for(self, node: Any) -> dict[str, Any]:
        """Avviso di aggiornamento per un nodo accoppiato (heartbeat)."""
        latest = self.releases.latest() if self.releases is not None else None
        current = (
            node.manifest.app_version
            if node is not None and getattr(node, "manifest", None) is not None
            else None
        )
        artifact_name = latest.get("artifact_name") if isinstance(latest, dict) else None
        return update_notice(
            latest,
            current,
            artifact_url=self.release_artifact_url(artifact_name),
            mode=self.config.updates.mode,
        )

    def release_summary(self) -> dict[str, Any]:
        """Riepilogo compatto per `/api/status` e la GUI."""
        latest = self.releases.latest() if self.releases is not None else None
        latest_version = latest.get("version") if isinstance(latest, dict) else None
        return {
            "current_version": __version__,
            "latest_version": latest_version,
            "channel": latest.get("channel") if isinstance(latest, dict) else None,
            "published_at": latest.get("published_at") if isinstance(latest, dict) else None,
            "update_available": bool(latest_version and is_newer(latest_version, __version__)),
            "updates_mode": self.config.updates.mode,
        }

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
        if self.engine_info.available:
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
                "error",
                "nessun engine pack llama.cpp installato",
                "senza motore i job non partono (nessuna risposta simulata)",
                f"Installa il motore da Home ('Installa motore') o riavvia MeshAI: "
                f"il pack verificato viene scaricato in {engine_dir}",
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
        await self.stop_failover()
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
    engine: Any = None,
) -> HubServices:
    """Costruisce tutti i servizi dell'hub (usato da app, CLI e test).

    `engine` inietta un `EngineBackend` alternativo (test e estensioni): in quel
    caso il motore non viene rilevato dai binari su disco.
    """
    from .jobs import JobManager

    paths = paths or resolve_paths()
    config = config or _load_config(paths)
    paths.ensure()
    db = db or Database(paths.db_file)
    secrets = SecretStore(paths.secret_file)
    releases = ReleaseStore(paths)
    try:
        # copia locale sempre presente sul PC (anche per release gia' archiviate)
        releases.sync_copies()
    except Exception:  # pragma: no cover - copia best effort
        logger.debug("copie locali delle release non sincronizzate", exc_info=True)
    binds = resolve_binds(config)
    # host mostrato nel codice/QR: un bind generico (0.0.0.0) non e' raggiungibile
    advertised_control = binds["control_host"]
    if advertised_control in {"0.0.0.0", "::", ":::"}:
        advertised_control = private_ip()
    pairing = PairingManager(
        db,
        secrets,
        config,
        control_host=advertised_control,
        control_port=config.network.control_port,
        hub_name="MeshAI hub",
        local_addresses=hub_local_addresses(binds),
        extra_local_cidrs=list(config.pairing.extra_local_cidrs),
    )
    registry = NodeRegistry(db, pairing)
    metrics = MetricsCollector(db)
    engine_info = engine.detect() if engine is not None else detect_engine(config)
    logger.info(
        "motore rilevato all'avvio",
        extra={
            "component": "engine",
            "detail": {
                "engine": engine_info.id,
                "build": engine_info.build_id,
                "available": engine_info.available,
                "source": engine_info.source,
            },
        },
    )
    models = ModelStore(config, paths, db, engine_id=engine_info.id)
    # le versioni precedenti creavano il modello fittizio `demo-simulato`:
    # il motore simulato non esiste piu', il record va rimosso (idempotente)
    try:
        models.purge_simulated_models()
    except Exception:  # pragma: no cover - pulizia best effort
        logger.debug("pulizia dei modelli simulati non riuscita", exc_info=True)
    # i GGUF non-llama (qwen2, gemma2, ...) importati dalle versioni precedenti
    # non dichiaravano n_layers/hidden: senza questi campi il planner rifiuta il
    # job, quindi si rileggono i metadati dal file (idempotente)
    try:
        refreshed = models.refresh_metadata()
        if refreshed:
            logger.info(
                "metadati GGUF riletti per i modelli installati",
                extra={"component": "models", "detail": {"model_ids": refreshed}},
            )
    except Exception:  # pragma: no cover - best effort
        logger.debug("rilettura dei metadati GGUF non riuscita", exc_info=True)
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
        engine=engine,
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
    services = HubServices(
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
        releases=releases,
    )
    services.engine_override = engine
    services.engine_installer = EngineInstaller(
        config,
        paths,
        db,
        on_installed=services.refresh_engine_backend,
    )
    services.repos = RepoCatalog(config, db)
    from .agent import AgentService

    services.agent = AgentService(services)
    return services


def _load_config(paths: Paths) -> Config:
    from .config import load_config

    return load_config(paths)


def env_override_home(path: str | os.PathLike[str]) -> None:
    """Imposta MESHAI_HOME (utile per istanze portable/test)."""
    os.environ["MESHAI_HOME"] = str(Path(path).expanduser())
