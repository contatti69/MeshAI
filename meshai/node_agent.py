"""Agente del nodo: pairing, heartbeat, prepare/stop, metriche (cap. 4.1/8).

Il nodo non vede prompt ne' token: espone un control plane HTTP autenticato con la
sua PSK, avvia/ferma i processi del backend (`rpc-server`) e riporta risorse,
porte e stato all'hub con heartbeat ogni 5 s. Alla scadenza del lease (hub morto)
libera da solo i processi: nessun orfano.
"""

from __future__ import annotations

import asyncio
import html
import json
import os
import secrets as _secrets
import socket
import sys
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from . import PROTOCOL_VERSION, __version__
from .availability import AvailabilityMesh, snapshot_from_manifest
from .config import Config
from .engine.packs import detect_engine
from .engine.rpc import RpcSupervisor
from .errors import MeshError
from .hardware import build_manifest, detect_cpu, detect_disk, detect_gpus, detect_network, _manifest_network
from .logging_setup import get_logger
from .models import CachedModel, EngineInfo, NodeManifest, NodeResources
from .paths import Paths, atomic_write_text
from .platform import os_name, resolve_bind_host
from .transport import HubControlClient
from .updates import (
    apply_staged_update,
    download_artifact,
    mark_applied_if_current,
    update_view,
)

logger = get_logger("meshai.node")


@dataclass
class NodeState:
    config: Config
    paths: Paths
    node_id: str = ""
    psk: str = ""
    hub_url: str = ""
    approved: bool = False
    name: str = ""
    engine_info: EngineInfo | None = None
    manifest: NodeManifest | None = None
    rpc: RpcSupervisor | None = None
    started_at: float = field(default_factory=time.monotonic)
    heartbeats: int = 0
    last_heartbeat_error: str | None = None
    last_hub_status: str = "unknown"
    #: "auto-local" (senza codice) oppure "code" (collegamento remoto)
    pairing_mode: str = ""
    #: ultimo errore della procedura di autenticazione automatica
    last_pair_error: str | None = None
    #: failover: hub precedente, numero di cambi e ora dell'ultimo cambio
    hub_url_prev: str = ""
    hub_switches: int = 0
    last_failover_at: str | None = None
    loaded_jobs: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: rete di disponibilita' (AvailabilityMesh) e ultimo aggiornamento dall'hub
    availability: Any = None
    last_availability: dict[str, Any] = field(default_factory=dict)
    availability_updated_at: str | None = None
    #: stato aggiornamenti (staging/installazione release annunciata dall'hub)
    update_state: dict[str, Any] = field(default_factory=dict)
    last_update_notice: dict[str, Any] = field(default_factory=dict)
    last_update_error: str | None = None
    _update_task: Any = None

    @property
    def paired(self) -> bool:
        return bool(self.psk and self.hub_url)

    @property
    def sas(self) -> str | None:
        """SAS di 6 cifre per la conferma visiva (solo dopo l'accoppiamento)."""
        if not self.psk:
            return None
        from .pairing import derive_sas

        return derive_sas(self.psk)

    def save(self) -> None:
        payload = {
            "schema": 1,
            "node_id": self.node_id,
            "psk": self.psk,
            "hub_url": self.hub_url,
            "approved": self.approved,
            "name": self.name,
            "pairing_mode": self.pairing_mode,
        }
        atomic_write_text(
            self.paths.node_state_file,
            json.dumps(payload, indent=2) + "\n",
            private=True,
        )

    def health(self) -> dict[str, Any]:
        mesh = self.availability
        peers = mesh.peers() if mesh is not None else []
        hub_availability = self.last_availability or {}
        return {
            "app": "MeshAI",
            "role": "node",
            "version": __version__,
            "protocol": PROTOCOL_VERSION,
            "node_id": self.node_id,
            "paired": self.paired,
            "approved": self.approved,
            "hub_url": self.hub_url,
            "pairing_mode": self.pairing_mode or None,
            "last_pair_error": self.last_pair_error,
            "engine": (self.engine_info or detect_engine(self.config)).model_dump(),
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "heartbeats": self.heartbeats,
            "loaded_jobs": list(self.loaded_jobs),
            "last_heartbeat_error": self.last_heartbeat_error,
            "last_hub_status": self.last_hub_status,
            # rete di disponibilita': peer uditi localmente + aggiornamento dall'hub
            "availability": {
                "listening": bool(getattr(mesh, "listening", False)) if mesh else False,
                "peers": len(peers),
                "hub_peers": len(hub_availability.get("peers") or []),
                "hub_nodes": len(hub_availability.get("nodes") or []),
                "updated_at": self.availability_updated_at,
            },
            # failover: hub attuale/precedente e cambi effettuati
            "failover": {
                "enabled": bool(self.config.failover.enabled),
                "switch_back": bool(self.config.failover.switch_back),
                "node_switch_s": float(self.config.failover.node_switch_s),
                "hub_url": self.hub_url,
                "hub_url_prev": self.hub_url_prev or None,
                "switches": self.hub_switches,
                "last_switch_at": self.last_failover_at,
                "backup_hubs": list(self.config.failover.hub_urls or []),
            },
            # aggiornamenti automatici: release annunciata dall'hub e staging
            "update": self.update_status(),
        }

    def update_status(self) -> dict[str, Any]:
        """Stato aggiornamenti del nodo (release annunciata + staging locale)."""
        state = self.update_state or {}
        notice = self.last_update_notice or {}
        latest = notice.get("latest_version") or state.get("version")
        return {
            "available": bool(notice.get("available")),
            "current_version": __version__,
            "latest_version": latest,
            "status": state.get("status") or "idle",
            "staged_version": state.get("version"),
            "restart_required": bool(state.get("restart_required")),
            "installed_at": state.get("installed_at"),
            "last_error": self.last_update_error,
            "mode": self.config.updates.mode,
        }


def node_availability_snapshot(state: NodeState) -> dict[str, Any]:
    """Annuncio di disponibilita' del nodo (risorse hardware + stato reale)."""
    manifest = state.manifest
    if manifest is None:  # pragma: no cover - load_state lo crea sempre
        state.manifest = scan_cached_manifest(state)
        manifest = state.manifest
    max_slots = 1
    if manifest is not None and manifest.limits is not None:
        max_slots = max(1, int(manifest.limits.max_slots or 1))
    snapshot = snapshot_from_manifest(
        manifest,
        role="node",
        node_id=state.node_id,
        paired=state.paired,
        approved=state.approved,
        jobs_running=len(state.loaded_jobs),
        accepting_jobs=state.approved and len(state.loaded_jobs) < max_slots,
        uptime_s=time.monotonic() - state.started_at,
        http_ports={"node": int(state.config.network.node_port)},
    )
    staged = (state.update_state or {}).get("version")
    latest = (state.last_update_notice or {}).get("latest_version") or staged
    snapshot["release"] = {
        "current": __version__,
        "latest": latest,
        "staged": staged,
    }
    # come e' avvenuta l'autenticazione: auto-local (senza codice) o code (remoto)
    snapshot["pairing"] = {
        "mode": state.pairing_mode or None,
        "auto_local": bool(state.config.pairing.auto_local),
        "paired": state.paired,
    }
    return snapshot


def load_state(config: Config, paths: Paths) -> NodeState:
    """Carica lo stato del nodo (o ne genera uno nuovo con `node_id` stabile)."""
    state = NodeState(config=config, paths=paths)
    file_path = paths.node_state_file
    if file_path.is_file():
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - file corrotto
            payload = {}
        state.node_id = str(payload.get("node_id") or "")
        state.psk = str(payload.get("psk") or "")
        state.hub_url = str(payload.get("hub_url") or "")
        state.approved = bool(payload.get("approved"))
        state.name = str(payload.get("name") or "")
        state.pairing_mode = str(payload.get("pairing_mode") or "")
    if not state.node_id:
        state.node_id = f"nodo-{_secrets.token_hex(3)}"
    if not state.name:
        state.name = f"nodo-{os_name()}"
    state.engine_info = detect_engine(config)
    state.manifest = scan_cached_manifest(state)
    state.rpc = RpcSupervisor(config, paths, state.engine_info)
    state.update_state = mark_applied_if_current(paths)
    state.save()
    return state


def scan_cached_models(paths: Paths) -> list[CachedModel]:
    """Modelli gia' presenti sul disco del nodo (sidecar) dichiarati all'hub."""
    cached: list[CachedModel] = []
    models_dir = paths.models_dir
    if not models_dir.is_dir():
        return cached
    for sidecar in models_dir.rglob("*.gguf.json"):
        try:
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover
            continue
        if payload.get("id"):
            cached.append(
                CachedModel(
                    id=str(payload["id"]),
                    sha256=payload.get("sha256"),
                    bytes=payload.get("bytes"),
                )
            )
    return cached


def scan_cached_manifest(state: NodeState) -> NodeManifest:
    manifest = build_manifest(
        state.node_id,
        state.config,
        name=state.name,
        engine=state.engine_info,
        cached_models=scan_cached_models(state.paths),
    )
    manifest.http_port = state.config.network.node_port
    return manifest


def build_resources(state: NodeState) -> NodeResources:
    cpu = detect_cpu()
    return NodeResources(
        node_id=state.node_id,
        cpu_pct=_cpu_percent(),
        ram_free_gb=cpu.ram_free_gb,
        gpus=detect_gpus(),
        disk_free_gb=detect_disk(state.paths.models_dir).models_free_gb,
        network=_manifest_network(state.config),  # MESH_UPDATE_MANIFEST_IP
        loaded_jobs=list(state.loaded_jobs),
        active_stage_ports=[
            info.get("port") for info in state.loaded_jobs.values() if info.get("port")
        ],
    )


def _cpu_percent() -> float | None:
    try:
        import psutil

        return round(psutil.cpu_percent(interval=None), 1)
    except Exception:  # pragma: no cover
        return None


async def pair_node(
    state: NodeState,
    hub_url: str,
    code: str,
    *,
    fingerprint: str = "",
) -> dict[str, Any]:
    """Accoppia il nodo a un hub **remoto** col codice effimero (PSK salvata 0600).

    Se il chiamante conosce l'impronta dell'hub (dal QR/URI), viene verificata
    contro quella restituita: un hub diverso fa fallire l'accoppiamento (anti-MITM).
    """
    from .pairing import MODE_CODE, verify_hub_fingerprint

    client = HubControlClient(hub_url)
    state.manifest = scan_cached_manifest(state)
    result = await client.pair(
        code,
        state.manifest.model_dump(),
        node_id=state.node_id,
        name=state.name,
    )
    verify_hub_fingerprint(fingerprint, str(result.get("fingerprint") or ""))
    state.node_id = str(result.get("node_id") or state.node_id)
    state.psk = str(result.get("psk") or "")
    state.hub_url = hub_url.rstrip("/")
    state.approved = bool(result.get("approved"))
    state.pairing_mode = MODE_CODE
    state.last_pair_error = None
    state.manifest = scan_cached_manifest(state)
    state.last_hub_status = "online" if state.approved else "pending"
    state.save()
    return {
        "node_id": state.node_id,
        "sas": result.get("sas"),
        "hub_name": result.get("hub_name"),
        "hub_url": state.hub_url,
        "status": result.get("status") or ("online" if state.approved else "pending"),
        "approved": state.approved,
        "mode": MODE_CODE,
        "message": (
            "nodo in attesa di approvazione dall'hub"
            if not state.approved
            else "nodo collegato e approvato"
        ),
    }


async def auto_pair_node(state: NodeState, hub_url: str) -> dict[str, Any]:
    """Autenticazione **automatica** del nodo su un hub locale: nessun codice.

    L'hub decide dalla provenienza del client se il collegamento e' locale
    (loopback/LAN) e in tal caso consegna subito la PSK con nodo approvato.
    Se il collegamento e' remoto l'hub risponde `E_PAIR_CODE_REQUIRED`: il nodo
    deve usare il codice (nessuna scorciatoia da fuori rete).
    """
    from .pairing import MODE_AUTO_LOCAL

    client = HubControlClient(hub_url)
    state.manifest = scan_cached_manifest(state)
    result = await client.auto_pair(
        state.manifest.model_dump(),
        node_id=state.node_id,
        name=state.name,
    )
    state.node_id = str(result.get("node_id") or state.node_id)
    state.psk = str(result.get("psk") or "")
    state.hub_url = hub_url.rstrip("/")
    state.approved = bool(result.get("approved"))
    state.pairing_mode = MODE_AUTO_LOCAL
    state.last_pair_error = None
    state.manifest = scan_cached_manifest(state)
    state.last_hub_status = "online" if state.approved else "pending"
    state.save()
    logger.info(
        "nodo autenticato automaticamente dall'hub locale",
        extra={
            "component": "node",
            "detail": {"hub_url": state.hub_url, "node_id": state.node_id},
        },
    )
    return {
        "node_id": state.node_id,
        "hub_url": state.hub_url,
        "sas": result.get("sas"),
        "hub_name": result.get("hub_name"),
        "status": "online" if state.approved else "pending",
        "approved": state.approved,
        "auto": True,
        "mode": MODE_AUTO_LOCAL,
        "message": "nodo locale autenticato automaticamente (nessun codice)",
    }


async def _auto_pair_loop(state: NodeState, stop_event: asyncio.Event) -> None:
    """Cerca l'hub locale e si autentica da solo; riprova finche' non ci riesce.

    Ordine di avvio indifferente: se l'hub non e' ancora attivo il nodo ritenta
    ogni `AUTO_PAIR_RETRY_S` secondi. Si ferma quando e' accoppiato.
    """
    retry = 15.0
    while not stop_event.is_set() and not state.paired:
        if not state.config.pairing.auto_local:
            return
        try:
            hub_url = state.hub_url
            if hub_url:
                try:
                    result = await auto_pair_node(state, hub_url)
                    logger.info("auto-accoppiamento riuscito: %s", result["hub_url"])
                except MeshError as exc:
                    state.last_pair_error = f"{exc.code}: {exc.message()}"
                    if exc.code in AUTO_PAIR_STOP_CODES:
                        # hub remoto o nodo revocato: nessuna scorciatoia locale
                        logger.info(
                            "auto-accoppiamento interrotto (%s): serve un codice",
                            exc.code,
                        )
                        return
                    logger.info("auto-accoppiamento non riuscito: %s", state.last_pair_error)
            else:
                from .availability import discover_peers, hub_url_from_snapshot

                peers = await discover_peers(
                    port=int(state.config.network.availability_port),
                    timeout_s=2.5,
                    roles=["hub"],
                )
                for peer in peers:
                    url = hub_url_from_snapshot(peer)
                    if not url:
                        continue
                    try:
                        result = await auto_pair_node(state, url)
                    except MeshError as exc:
                        state.last_pair_error = f"{exc.code}: {exc.message()}"
                        if exc.code in AUTO_PAIR_STOP_CODES:
                            return
                        continue
                    logger.info("auto-accoppiamento riuscito: %s", result["hub_url"])
                    break
        except asyncio.CancelledError:  # pragma: no cover
            raise
        except Exception:  # pragma: no cover - la rete non deve fermare il nodo
            logger.debug("ricerca dell'hub locale fallita", exc_info=True)
        if state.paired:
            return
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=retry)
        except asyncio.TimeoutError:
            continue


def maybe_request_update(state: NodeState, notice: dict[str, Any]) -> None:
    """Avvia (una sola volta) lo staging/installazione della release annunciata.

    Il download e la verifica dello sha256 avvengono in background: l'heartbeat
    non si blocca e un artefatto non valido viene scartato.
    """
    if not notice.get("available"):
        return
    mode = str(state.config.updates.mode or "stage")
    if mode == "announce" or not state.config.updates.check_on_heartbeat:
        return
    artifact = notice.get("artifact") or {}
    url = str(artifact.get("url") or "")
    version = str(notice.get("latest_version") or "")
    if not url or not version:
        state.last_update_error = (
            "artefatto non raggiungibile dall'hub (control plane in solo loopback?)"
        )
        return
    previous = state.update_state or {}
    if previous.get("version") == version and previous.get("status") in (
        "staged",
        "ready",
        "installed",
    ):
        return
    task = getattr(state, "_update_task", None)
    if task is not None and not task.done():
        return
    state._update_task = asyncio.create_task(
        _stage_update(state, notice), name=f"meshai-update-{version}"
    )


async def _stage_update(state: NodeState, notice: dict[str, Any]) -> None:
    """Scarica e verifica l'artefatto, poi applica se `updates.mode = install`."""
    artifact = notice.get("artifact") or {}
    version = str(notice.get("latest_version") or "")
    try:
        staged = await download_artifact(
            str(artifact.get("url") or ""),
            state.paths,
            version=version,
            artifact_name=str(artifact.get("name") or f"meshai-{version}.whl"),
            sha256=str(artifact.get("sha256") or ""),
            size_bytes=artifact.get("size_bytes"),
        )
        state.update_state = staged
        state.last_update_error = None
        logger.info("aggiornamento %s in staging sul nodo", version)
        if str(state.config.updates.mode) == "install":
            state.update_state = await asyncio.to_thread(apply_staged_update, state.paths)
            logger.info("aggiornamento %s installato: riavvio del nodo richiesto", version)
    except MeshError as exc:
        state.last_update_error = f"{exc.code}: {exc.message()}"
        logger.warning("aggiornamento non applicato: %s", state.last_update_error)
    except Exception:  # pragma: no cover - difensivo
        state.last_update_error = "errore inatteso durante l'aggiornamento"
        logger.exception("errore durante l'aggiornamento del nodo")


#: intervallo minimo (s) tra due verifiche di "rientro" sull'hub migliore
HANDBACK_CHECK_S = 30.0


async def _probe_hub(url: str, *, timeout: float = 3.0) -> dict[str, Any] | None:
    """Legge l'annuncio **pubblico** di un hub (`/cp/availability`), senza PSK."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(f"{url.rstrip('/')}/cp/availability")
            if response.status_code != 200:
                return None
            payload = response.json()
    except Exception:  # pragma: no cover - hub spento o rete assente
        return None
    body = payload.get("availability") if isinstance(payload, dict) else None
    return body if isinstance(body, dict) else None


async def _hub_candidates(state: NodeState) -> list[dict[str, Any]]:
    """Hub raggiungibili adesso: scoperta in LAN + indirizzi configurati.

    La scoperta UDP e' la via normale; `failover.hub_urls` copre le reti in cui
    il broadcast non arriva (VLAN, firewall) e viene interrogata via HTTP.
    """
    from .availability import discover_peers
    from .failover import hub_entry

    legacy = int(state.config.failover.legacy_peer_priority)
    entries: list[dict[str, Any]] = []
    peers: list[dict[str, Any]] = []
    if state.config.network.availability:
        try:
            peers = await discover_peers(
                port=int(state.config.network.availability_port),
                timeout_s=2.5,
                roles=["hub"],
            )
        except Exception:  # pragma: no cover - la rete non deve fermare il nodo
            peers = []
    for peer in peers:
        entry = hub_entry(peer, legacy_priority=legacy)
        if entry is not None and entry.get("url"):
            entries.append(entry)
    known = {str(entry["url"]).lower().rstrip("/") for entry in entries}
    for raw in list(state.config.failover.hub_urls or []) + [state.hub_url]:
        url = str(raw or "").strip()
        if not url or url.lower().rstrip("/") in known:
            continue
        known.add(url.lower().rstrip("/"))
        snapshot = await _probe_hub(url)
        entry = hub_entry(snapshot, legacy_priority=legacy) if snapshot else None
        if entry is None:
            # raggiungibile ma senza annuncio: vale come hub "storico" attivo
            entry = {
                "node_id": f"probe:{url.lower().rstrip('/')}",
                "priority": legacy,
                "state": "primary",
                "enabled": True,
                "url": url,
                "promoted_at": None,
            }
        else:
            entry["url"] = entry.get("url") or url
        entries.append(entry)
    return entries


async def _recover_pairing(state: NodeState) -> bool:
    """Riaccoppia il nodo dopo che l'hub ha dimenticato la PSK (failover/rientro).

    Capita quando il nodo ha cambiato hub e al rientro l'hub storico non
    riconosce piu' la PSK: si riparte dall'accoppiamento automatico locale.
    """
    from .failover import pick_primary

    if state.paired or not state.config.pairing.auto_local:
        return False
    best = pick_primary(await _hub_candidates(state))
    if best is None or not best.get("url"):
        return False
    try:
        await auto_pair_node(state, str(best["url"]))
    except MeshError as exc:
        state.last_pair_error = f"{exc.code}: {exc.message()}"
        return False
    logger.warning("failover: nodo riaccoppiato a %s", state.hub_url)
    return True


async def _switch_hub(state: NodeState, *, handback: bool) -> bool:
    """Sposta il nodo su un altro hub (subentro) o lo riporta al migliore (rientro)."""
    from .failover import node_wants_switch

    if not state.config.pairing.auto_local:
        return False
    if handback and state.loaded_jobs:
        # c'e' un job in corso su questo nodo: il rientro aspetta che finisca
        return False
    entries = await _hub_candidates(state)
    target = node_wants_switch(
        entries,
        state.hub_url,
        handback=handback,
        switch_back=bool(state.config.failover.switch_back),
    )
    if not target or target.rstrip("/") == str(state.hub_url or "").rstrip("/"):
        return False
    previous = state.hub_url
    try:
        await auto_pair_node(state, target)
    except MeshError as exc:
        state.last_pair_error = f"{exc.code}: {exc.message()}"
        logger.info(
            "failover: hub %s non disponibile adesso (%s)", target, state.last_pair_error
        )
        return False
    state.hub_url_prev = previous
    state.hub_switches += 1
    state.last_failover_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    state.save()
    logger.warning(
        "failover: nodo spostato da %s a %s (%s)",
        previous or "-",
        state.hub_url,
        "rientro sull'hub migliore" if handback else "hub sparito",
    )
    return True


async def _heartbeat_loop(state: NodeState, stop_event: asyncio.Event) -> None:
    interval = max(1.0, state.config.network.heartbeat_interval_s)
    # il nodo non deve "saltare" su un hub piu' debole prima che lo standby
    # abbia avuto il tempo di subentrare (TTL della disponibilita' + absent_s)
    ttl_s = float(state.config.network.availability_ttl_s)
    switch_after = max(
        interval * 2.0,
        float(state.config.failover.node_switch_s),
        float(state.config.failover.absent_s) + ttl_s + 5.0,
    )
    client: HubControlClient | None = None
    failed_since: float | None = None
    last_handback = time.monotonic()
    while not stop_event.is_set():
        if not state.paired and state.config.failover.enabled:
            await _recover_pairing(state)
        if state.paired:
            if client is None or client.base_url != state.hub_url.rstrip("/"):
                # timeout corto: un hub morto non deve bloccare il failover
                client = HubControlClient(state.hub_url, timeout=max(3.0, interval * 1.5))
            started = time.monotonic()
            try:
                payload = {
                    "resources": build_resources(state).model_dump(),
                    "app_version": __version__,
                }
                response = await client.heartbeat(state.node_id, state.psk, payload)
                state.heartbeats += 1
                failed_since = None
                state.last_heartbeat_error = None
                state.last_hub_status = str(response.get("status") or "unknown")
                state.approved = bool(response.get("approved"))
                availability = response.get("availability")
                if isinstance(availability, dict):
                    state.last_availability = availability
                    state.availability_updated_at = datetime.now(
                        timezone.utc
                    ).isoformat(timespec="seconds")
                notice = response.get("update")
                if isinstance(notice, dict):
                    state.last_update_notice = notice
                    maybe_request_update(state, notice)
            except MeshError as exc:
                state.last_heartbeat_error = f"{exc.code}: {exc.message()}"
                state.last_hub_status = "offline"
                if exc.code in AUTH_LOST_CODES:
                    # revoca o hub reinizializzato: dimentica la PSK e mostralo
                    _forget_pairing(state, exc)
                    client = None
                    failed_since = None
                elif failed_since is None:
                    # il conto parte da quando il tentativo e' iniziato
                    failed_since = started
        now = time.monotonic()
        if state.paired and state.config.failover.enabled:
            if failed_since is not None and now - failed_since >= switch_after:
                if await _switch_hub(state, handback=False):
                    client, failed_since = None, None
                else:
                    # nessun altro hub adesso: riprova dopo un altro intervallo
                    failed_since = now
            elif (
                failed_since is None
                and state.config.failover.switch_back
                and now - last_handback >= max(HANDBACK_CHECK_S, switch_after)
            ):
                last_handback = now
                if await _switch_hub(state, handback=True):
                    client = None
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


def node_local_addresses(state: NodeState) -> list[str]:
    """Indirizzi del nodo usati per riconoscere i collegamenti locali (LAN/sé)."""
    values: list[str] = ["127.0.0.1"]
    manifest = state.manifest
    if manifest is not None and manifest.network.private_ip:
        values.append(str(manifest.network.private_ip))
    try:
        host, _ = resolve_node_bind(state.config)
        if host:
            values.append(str(host))
    except OSError:  # pragma: no cover - bind non disponibile
        pass
    return list(dict.fromkeys(values))


#: codici di errore con cui l'hub dichiara che il pairing non vale piu'
AUTH_LOST_CODES = frozenset({"E_AUTH", "E_NODE_NOT_FOUND"})
#: codici di errore per cui l'auto-accoppiamento non ha senso (serve il codice)
AUTO_PAIR_STOP_CODES = frozenset(
    {"E_PAIR_CODE_REQUIRED", "E_PAIR_LOCAL_ONLY", "E_PAIR_REVOKED"}
)


def _forget_pairing(state: NodeState, exc: MeshError) -> None:
    """L'hub non riconosce piu' il nodo: dimentica PSK e hub.

    Succede quando il proprietario **revoca** il nodo (la PSK viene cancellata
    dall'hub) o quando l'hub viene reinizializzato. Senza questo passaggio il nodo
    resterebbe "accoppiato" a un hub che non lo accetta e l'heartbeat fallirebbe
    per sempre: qui torna non accoppiato e mostra l'errore reale. La revoca e'
    intenzionale: l'autenticazione automatica non riattiva un nodo revocato, serve
    un nuovo codice generato dal proprietario.
    """
    previous_hub = state.hub_url
    state.psk = ""
    state.hub_url = ""
    state.approved = False
    state.pairing_mode = ""
    state.last_hub_status = "unpaired"
    state.last_pair_error = (
        f"{exc.code}: il nodo non e' piu' riconosciuto da "
        f"{previous_hub or 'hub'} (revocato o hub reinizializzato). "
        "Se e' stato revocato serve un nuovo codice generato dal proprietario "
        "('meshai pair --hub <url> --code <codice>'); se l'hub e' stato "
        "reinizializzato, riavvia MeshAI per l'autenticazione automatica."
    )
    logger.warning(
        "pairing non piu' valido (%s): PSK dimenticata", exc.code
    )
    try:
        state.save()
    except OSError:  # pragma: no cover - file di stato non scrivibile
        logger.debug("stato del nodo non salvato dopo la revoca", exc_info=True)


def create_node_app(state: NodeState) -> FastAPI:
    """App FastAPI del nodo (control plane autenticato con PSK)."""

    stop_event = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        mesh: AvailabilityMesh | None = None
        if state.config.network.availability:
            mesh = AvailabilityMesh(
                role="node",
                node_id=state.node_id,
                snapshot_provider=lambda: node_availability_snapshot(state),
                port=int(state.config.network.availability_port),
                interval_s=float(state.config.network.availability_interval_s),
                ttl_s=float(state.config.network.availability_ttl_s),
            )
            try:
                await mesh.start()
            except Exception:  # pragma: no cover - la rete non deve fermare il nodo
                logger.warning("rete di disponibilita' non avviata sul nodo", exc_info=True)
                mesh = None
        state.availability = mesh
        heartbeat = asyncio.create_task(_heartbeat_loop(state, stop_event))
        # autenticazione automatica all'avvio: se non e' ancora accoppiato, il
        # nodo cerca l'hub locale e si fa autenticare senza codice.
        pairing_task = None
        if not state.paired and state.config.pairing.auto_local:
            pairing_task = asyncio.create_task(
                _auto_pair_loop(state, stop_event), name="meshai-autopair"
            )
        try:
            yield
        finally:
            stop_event.set()
            heartbeat.cancel()
            if pairing_task is not None:
                pairing_task.cancel()
            if mesh is not None:
                await mesh.stop()
            state.availability = None
            if state.rpc is not None:
                state.rpc.stop_all()

    app = FastAPI(
        title="MeshAI node",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    def _auth(authorization: str | None) -> None:
        if not state.psk:
            raise MeshError("E_AUTH")
        token = (authorization or "").removeprefix("Bearer ").strip()
        import hmac

        if not token or not hmac.compare_digest(token, state.psk):
            raise MeshError("E_AUTH")

    def _bearer(authorization: str | None) -> str:
        return (authorization or "").removeprefix("Bearer ").strip()

    @app.exception_handler(MeshError)
    async def _mesh_error(request: Request, exc: MeshError) -> JSONResponse:  # noqa: ANN001
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def home() -> HTMLResponse:
        """Home del nodo: pagina web leggibile con stato, hub, motore e risorse.

        Prima la radice rispondeva 404/JSON: il nodo non aveva una home. Ora c'e'
        una pagina semplice (nessuna dipendenza, stile del pannello del box) che
        si aggiorna da sola leggendo /node/health, con i link agli endpoint JSON.
        """
        h = state.health()
        eng = h.get("engine") or {}

        def e(value: Any) -> str:
            return html.escape(str(value if value is not None else "—"))

        up = float(h.get("uptime_s") or 0)
        uptime = f"{int(up // 3600)}h {int(up % 3600 // 60)}m {int(up % 60)}s"
        hub_ok = bool(h.get("paired")) and bool(h.get("approved")) and str(
            h.get("last_hub_status")) not in ("offline", "unknown", "")
        badge = '<span class="badge ok">online</span>' if hub_ok else (
            '<span class="badge warn">accoppiato</span>' if h.get("paired")
            else '<span class="badge off">da accoppiare</span>')
        mode = str(h.get("pairing_mode") or state.pairing_mode or "")
        if mode == "auto-local":
            mode_label = "automatica (locale, senza codice)"
        elif mode == "code":
            mode_label = "codice (collegamento remoto)"
        else:
            mode_label = "automatica appena l'hub locale e' visibile"
        sas = state.sas or "—"
        err = h.get("last_heartbeat_error") or h.get("last_pair_error") or ""
        err_html = (f'<div class="err">ultimo errore hub: {e(err)}</div>'
                    if err else "")
        engine = f'{e(eng.get("id"))} {e(eng.get("version"))}'.strip()
        if eng.get("source"):
            engine += f' <span class="sub">({e(eng.get("source"))})</span>'
        loaded = h.get("loaded_jobs") or []
        return HTMLResponse(f"""<!doctype html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="5">
<title>MeshAI — nodo {e(h.get("node_id"))}</title>
<style>
:root{{--bg:#0d1117;--card:#161b22;--fg:#e6edf3;--dim:#8b949e;--acc:#58a6ff;
--ok:#3fb950;--warn:#d29922;--off:#f85149}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
header{{display:flex;gap:14px;align-items:center;justify-content:space-between;
padding:16px 22px;border-bottom:1px solid #30363d;background:#010409}}
h1{{margin:0;font-size:20px;display:flex;gap:10px;align-items:center}}
.logo{{width:28px;height:28px;border-radius:8px;background:var(--acc);
color:#0d1117;display:flex;align-items:center;justify-content:center;
font-weight:700;font-size:15px}}
main{{padding:20px 22px;display:grid;gap:14px;
grid-template-columns:repeat(auto-fit,minmax(260px,1fr))}}
.card{{background:var(--card);border:1px solid #30363d;border-radius:12px;
padding:14px 16px}}
.card h2{{margin:0 0 8px;font-size:12px;letter-spacing:.06em;text-transform:uppercase;
color:var(--dim);font-weight:600}}
.row{{display:flex;justify-content:space-between;gap:12px;padding:3px 0;
border-bottom:1px dashed #21262d}}
.row:last-child{{border-bottom:0}}
.k{{color:var(--dim)}}
.v{{text-align:right;word-break:break-word}}
.big{{font-size:22px;font-weight:600}}
.sub{{color:var(--dim);font-weight:400}}
.badge{{padding:3px 9px;border-radius:999px;font-size:12px;font-weight:600}}
.ok{{background:#1a7f37 33;color:var(--ok);border:1px solid #238636}}
.warn{{background:#9e6a03 33;color:var(--warn);border:1px solid #9e6a03}}
.off{{background:#da3633 33;color:var(--off);border:1px solid #da3633}}
.ok{{background:rgba(35,134,54,.25)}} .warn{{background:rgba(158,106,3,.25)}}
.off{{background:rgba(218,54,51,.25)}}
.err{{margin-top:8px;padding:8px 10px;border-radius:8px;background:#3d1d1d;
color:#ffb4ab;font-size:13px}}
.links{{display:flex;flex-wrap:wrap;gap:8px;padding:0 22px 22px}}
.links a{{color:var(--acc);text-decoration:none;font-size:13px;
border:1px solid #30363d;border-radius:8px;padding:6px 10px}}
.links a:hover{{border-color:var(--acc)}}
footer{{padding:0 22px 24px;color:var(--dim);font-size:12px}}
</style>
</head>
<body>
<header>
<h1><span class="logo">M</span> MeshAI <span class="sub">nodo</span></h1>
{badge}
</header>
<main>
<div class="card"><h2>Nodo</h2>
<div class="row"><span class="k">id</span><span class="v big" id="node-id">{e(h.get("node_id") or "—")}</span></div>
<div class="row"><span class="k">versione</span><span class="v" id="version">{e(h.get("version"))}</span></div>
<div class="row"><span class="k">protocollo</span><span class="v">{e(h.get("protocol"))}</span></div>
<div class="row"><span class="k">accoppiato</span><span class="v" id="paired">{e("sì" if h.get("paired") else "no")}</span></div>
<div class="row"><span class="k">approvato</span><span class="v" id="approved">{e("sì" if h.get("approved") else "no")}</span></div>
<div class="row"><span class="k">autenticazione</span><span class="v" id="pair-mode">{e(mode_label)}</span></div>
<div class="row"><span class="k">SAS (conferma visiva)</span><span class="v" id="sas">{e(sas)}</span></div>
</div>
<div class="card"><h2>Hub di controllo</h2>
<div class="row"><span class="k">hub</span><span class="v" id="hub">{e(h.get("hub_url") or "—")}</span></div>
<div class="row"><span class="k">stato hub</span><span class="v" id="hub-status">{e(h.get("last_hub_status") or "—")}</span></div>
<div class="row"><span class="k">ultimo heartbeat</span><span class="v" id="hb">{e(h.get("heartbeats"))}</span></div>
{e('') if not err else ''}
</div>
<div class="card"><h2>Motore</h2>
<div class="row"><span class="k">engine</span><span class="v" id="engine">{engine}</span></div>
<div class="row"><span class="k">lavori caricati</span><span class="v" id="jobs">{e(len(loaded))}</span></div>
<div class="row"><span class="k">uptime</span><span class="v" id="uptime">{e(uptime)}</span></div>
</div>
</main>
<div class="links">
<a href="/node/health">🩺 salute (JSON)</a>
<a href="/node/info">ℹ️ info (JSON)</a>
<a href="/node/metrics">📊 metriche</a>
<a href="/openapi.json">🧾 OpenAPI</a>
</div>
{err_html}
<footer>Home del nodo MeshAI {e(__version__)} — lo stato si aggiorna ogni 5 s.
In locale l'hub autentica il nodo <b>automaticamente, senza codice</b>; il codice
a 8 cifre serve solo ai collegamenti remoti. La GUI completa (nodi, modelli,
lavori) e' l'hub: <b>http://127.0.0.1:8788/</b> sul PC dell'hub.</footer>
</body>
</html>""")

    @app.get("/node/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, **state.health()}

    @app.get("/node/availability")
    async def availability_endpoint() -> dict[str, Any]:
        """Annuncio pubblico di disponibilita' del nodo + peer uditi.

        E' l'endpoint usato dai peer (e dalla scansione LAN dell'hub) per unire
        il nodo alla rete di disponibilita' anche quando il broadcast UDP non
        arriva. Solo risorse e stato: nessun segreto, nessun prompt.
        """
        mesh = state.availability
        snapshot = (
            mesh.self_snapshot() if mesh is not None else node_availability_snapshot(state)
        )
        return {
            "ok": True,
            "availability": snapshot or node_availability_snapshot(state),
            "peers": mesh.peers() if mesh is not None else [],
            "listening": bool(mesh.listening) if mesh is not None else False,
            "hub_availability": state.last_availability,
            "updated_at": state.availability_updated_at,
        }

    @app.get("/node/info")
    async def info() -> dict[str, Any]:
        return state.health()

    @app.post("/node/pair")
    async def pair(payload: dict[str, Any], request: Request) -> dict[str, Any]:
        """Accoppiamento: automatico se locale (`auto`) oppure con codice (remoto)."""
        code = str(payload.get("code") or "")
        hub_url = str(payload.get("hub_url") or state.hub_url or "").rstrip("/")
        auto = bool(payload.get("auto"))
        fingerprint = str(payload.get("fingerprint") or "")
        if payload.get("name"):
            state.name = str(payload["name"])[:80]
        if auto:
            client_ip = request.client.host if request.client else ""
            from .localnet import is_local_address

            if not is_local_address(
                client_ip,
                local_addresses=node_local_addresses(state),
                extra_cidrs=state.config.pairing.extra_local_cidrs,
            ):
                raise MeshError("E_PAIR_LOCAL_ONLY", detail=client_ip)
            if not hub_url:
                raise MeshError(
                    "E_VALIDATION",
                    detail="serve 'hub_url' per l'accoppiamento automatico",
                )
            if state.paired:
                raise MeshError("E_PAIR_ALREADY", detail=state.hub_url)
            try:
                return await auto_pair_node(state, hub_url)
            except MeshError as exc:
                state.last_pair_error = f"{exc.code}: {exc.message()}"
                raise
        if not code or not hub_url:
            raise MeshError(
                "E_VALIDATION",
                detail="servono 'code' e 'hub_url' per l'accoppiamento, "
                "oppure 'auto': true per un hub locale",
            )
        try:
            return await pair_node(state, hub_url, code, fingerprint=fingerprint)
        except MeshError as exc:
            state.last_pair_error = f"{exc.code}: {exc.message()}"
            raise

    @app.get("/node/update")
    async def update_status_endpoint() -> dict[str, Any]:
        """Stato aggiornamenti del nodo (release annunciata, staging, riavvio)."""
        return {
            "ok": True,
            "update": update_view(state.paths, latest=state.last_update_notice or None),
            "notice": state.last_update_notice or None,
        }

    @app.post("/node/update")
    async def update_apply(
        payload: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        """Applica l'aggiornamento in staging (`action=apply`, PSK richiesta)."""
        _auth(authorization)
        action = str(payload.get("action") or "apply")
        if action not in ("apply", "check"):
            raise MeshError("E_VALIDATION", detail="action deve essere apply|check")
        if action == "apply":
            state.update_state = await asyncio.to_thread(apply_staged_update, state.paths)
        return {
            "ok": True,
            "action": action,
            "update": update_view(state.paths, latest=state.last_update_notice or None),
        }

    @app.get("/node/manifest")
    async def manifest(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        state.manifest = scan_cached_manifest(state)
        return {"manifest": state.manifest.model_dump(), "approved": state.approved}

    @app.get("/node/status")
    async def status(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        return {
            **state.health(),
            "sas": state.sas,
            "rpc_processes": state.rpc.status() if state.rpc else [],
        }

    @app.post("/node/prepare")
    async def prepare(
        payload: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _auth(authorization)
        job_id = str(payload.get("job_id") or "")
        if not job_id:
            raise MeshError("E_VALIDATION", detail="job_id mancante")
        stage = int(payload.get("stage") or 0)
        device = str(payload.get("device") or "auto")
        port = int(payload.get("port") or 0)
        lease_s = int(payload.get("lease_s") or 300)
        if not 1 <= port <= 65535:
            raise MeshError("E_PORT_IN_USE", detail=f"porta RPC non valida: {port}")
        started = time.monotonic()
        engine_id = (state.engine_info or detect_engine(state.config)).id
        if engine_id == "mock":
            # il nodo simulato risponde subito: nessun processo reale avviato
            info = {"ready_ms": 25, "load_ms": 80, "source": "simulated"}
        else:
            if state.rpc is None:
                raise MeshError("E_BACKEND_UNAVAILABLE", detail="supervisore RPC assente")
            state.rpc.start(job_id=job_id, port=port, device=device, lease_s=lease_s)
            info = {
                "ready_ms": int((time.monotonic() - started) * 1000),
                "load_ms": None,
                "source": "measured",
            }
        state.loaded_jobs[job_id] = {
            "job_id": job_id,
            "stage": stage,
            "port": port,
            "device": device,
            "engine": engine_id,
            "started_at": time.monotonic(),
        }
        return {
            "ok": True,
            "job_id": job_id,
            "stage": stage,
            "port": port,
            "engine": engine_id,
            **info,
        }

    @app.post("/node/lease")
    async def lease(
        payload: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _auth(authorization)
        job_id = str(payload.get("job_id") or "")
        if state.rpc is not None:
            state.rpc.renew(job_id, int(payload.get("lease_s") or 120))
        return {"ok": True, "job_id": job_id}

    @app.post("/node/stop")
    async def stop(
        payload: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _auth(authorization)
        job_id = str(payload.get("job_id") or "")
        force = bool(payload.get("force"))
        if state.rpc is not None:
            state.rpc.stop(job_id, force=force)
        state.loaded_jobs.pop(job_id, None)
        return {"ok": True, "job_id": job_id, "stopped": True}

    @app.post("/node/release")
    async def release(
        payload: dict[str, Any], authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        _auth(authorization)
        job_id = str(payload.get("job_id") or "")
        if state.rpc is not None:
            state.rpc.stop(job_id, force=True)
        state.loaded_jobs.pop(job_id, None)
        return {"ok": True, "job_id": job_id}

    @app.get("/node/metrics")
    async def metrics(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        cpu = detect_cpu()
        gpus = detect_gpus()
        return {
            "node_id": state.node_id,
            "cpu_pct": _cpu_percent(),
            "ram_free_gb": cpu.ram_free_gb,
            "vram_peak_gb": None,
            "vram_note": "il nodo non espone VRAM peak per stage in questa versione",
            "gpus": [gpu.model_dump() for gpu in gpus],
            "rpc_processes": state.rpc.status() if state.rpc else [],
        }

    @app.get("/node/probe")
    async def probe(
        bytes: int = Query(default=1024 * 1024, ge=0, le=1024 * 1024),
        authorization: str | None = Header(default=None),
    ) -> Response:
        _auth(authorization)
        return Response(content=os.urandom(max(bytes, 0)), media_type="application/octet-stream")

    return app


def resolve_node_bind(config: Config) -> tuple[str, int]:
    """Host:porta del nodo, con fallback su loopback se l'IP privato non e' locale."""
    host = resolve_bind_host(config.network.node_host)
    port = int(config.network.node_port)
    if host != "127.0.0.1":
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind((host, 0))
        except OSError:  # pragma: no cover - host non assegnato alla macchina
            host = "127.0.0.1"
    return host, port


def _startup_auto_pair(state: NodeState) -> dict[str, Any] | None:
    """Un tentativo all'avvio: hub esplicito oppure scoperta della LAN.

    Se non riesce (hub non ancora acceso) il nodo prosegue: il task
    `_auto_pair_loop` del lifespan ritenta senza bloccare l'avvio.
    """
    if state.paired or not state.config.pairing.auto_local:
        return None
    from .availability import discover_peers, hub_url_from_snapshot

    async def _attempt() -> dict[str, Any] | None:
        if state.hub_url:
            try:
                return await auto_pair_node(state, state.hub_url)
            except MeshError as exc:
                state.last_pair_error = f"{exc.code}: {exc.message()}"
                if exc.code not in ("E_HUB_OFFLINE", "E_TIMEOUT"):
                    print(
                        f"autenticazione automatica non disponibile su "
                        f"{state.hub_url}: {exc.message()}",
                        file=sys.stderr,
                    )
                    return None
                # hub non ancora acceso: ritenta in background
                return None
        peers = await discover_peers(
            port=int(state.config.network.availability_port),
            timeout_s=2.5,
            roles=["hub"],
        )
        for peer in peers:
            url = hub_url_from_snapshot(peer)
            if not url:
                continue
            try:
                return await auto_pair_node(state, url)
            except MeshError as exc:
                state.last_pair_error = f"{exc.code}: {exc.message()}"
                if exc.code in ("E_PAIR_CODE_REQUIRED", "E_PAIR_LOCAL_ONLY", "E_PAIR_REVOKED"):
                    return None
                continue
        return None

    try:
        return asyncio.run(_attempt())
    except Exception:  # pragma: no cover - l'avvio non deve dipendere dalla rete
        logger.debug("tentativo di auto-accoppiamento all'avvio fallito", exc_info=True)
        return None


def run_node(
    config: Config,
    paths: Paths,
    *,
    hub_url: str | None = None,
    code: str | None = None,
    fingerprint: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> int:
    """Avvia l'agente nodo in primo piano (bloccante).

    In **locale** non serve il codice: se l'hub e' gia' noto (config/stato) il
    nodo si autentica subito, altrimenti lo cerca con il beacon di disponibilita'
    e ritenta in background finche' non lo trova. Il codice resta per i
    collegamenti **remoti** (`--hub URL --code CODICE`).
    """
    import uvicorn

    state = load_state(config, paths)
    if hub_url:
        state.hub_url = hub_url.rstrip("/")
    if code:
        if not hub_url:
            raise MeshError(
                "E_VALIDATION", detail="per accoppiare serve anche --hub <ip:porta>"
            )
        result = asyncio.run(
            pair_node(state, hub_url, code, fingerprint=fingerprint or "")
        )
        print(
            f"accoppiamento remoto richiesto: nodo {result['node_id']} "
            f"SAS {result['sas']} - in attesa di approvazione"
        )
    else:
        result = _startup_auto_pair(state)
        if result:
            print(
                f"autenticazione automatica riuscita: nodo {result['node_id']} "
                f"su {result['hub_url']} (SAS {result.get('sas')})"
            )
        elif state.paired:
            print(
                f"nodo gia' accoppiato a {state.hub_url} "
                f"({state.pairing_mode or 'modalita sconosciuta'})"
            )
        elif config.pairing.auto_local:
            print(
                "hub locale non trovato: il nodo si autentica da solo appena "
                "l'hub MeshAI e' visibile (nessun codice richiesto)."
            )
    state.save()
    bind_host, bind_port = host or "", port or 0
    if not bind_host:
        bind_host, default_port = resolve_node_bind(config)
        bind_port = bind_port or default_port
    _start_engine_autosetup(config, paths, state)
    app = create_node_app(state)
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info", access_log=False)
    return 0


def _start_engine_autosetup(config: Config, paths: Paths, state: NodeState) -> None:
    """Installa/aggiorna l'engine pack anche sul nodo, senza bloccare l'agente.

    Un nodo senza `ggml-rpc-server` non puo' partecipare ai job distribuiti: al
    primo avvio il motore viene scaricato e verificato come sull'hub. Il lavoro
    resta in background e non impedisce l'autenticazione con l'hub.
    """
    import threading

    if os.environ.get("MESHAI_DISABLE_AUTO_ENGINE") == "1":
        return
    if not (config.engine.auto_install or config.engine.update_check):
        return
    if (
        state.engine_info is not None
        and state.engine_info.available
        and state.engine_info.id != "mock"
        and not config.engine.update_check
    ):
        return

    def _run() -> None:
        try:
            from .engine.installer import EngineInstaller

            installer = EngineInstaller(config, paths)
            asyncio.run(installer.ensure_async())
            info = detect_engine(config)
            state.engine_info = info
            state.rpc = RpcSupervisor(config, paths, info)
            logger.info("motore del nodo: %s %s", info.id, info.build_id or "(nessuna build)")
        except Exception:  # pragma: no cover - non blocca l'agente nodo
            logger.exception("installazione del motore del nodo non riuscita")

    threading.Thread(target=_run, name="meshai-engine-setup", daemon=True).start()
