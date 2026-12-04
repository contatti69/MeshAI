"""Agente del nodo: pairing, heartbeat, prepare/stop, metriche (cap. 4.1/8).

Il nodo non vede prompt ne' token: espone un control plane HTTP autenticato con la
sua PSK, avvia/ferma i processi del backend (`rpc-server`) e riporta risorse,
porte e stato all'hub con heartbeat ogni 5 s. Alla scadenza del lease (hub morto)
libera da solo i processi: nessun orfano.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets as _secrets
import socket
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, Query, Request
from fastapi.responses import JSONResponse, Response

from . import PROTOCOL_VERSION, __version__
from .config import Config
from .engine.packs import detect_engine
from .engine.rpc import RpcSupervisor
from .errors import MeshError
from .hardware import build_manifest, detect_cpu, detect_disk, detect_gpus, detect_network
from .models import CachedModel, EngineInfo, NodeManifest, NodeResources
from .paths import Paths, atomic_write_text
from .platform import os_name, resolve_bind_host
from .transport import HubControlClient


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
    loaded_jobs: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def paired(self) -> bool:
        return bool(self.psk and self.hub_url)

    def save(self) -> None:
        payload = {
            "schema": 1,
            "node_id": self.node_id,
            "psk": self.psk,
            "hub_url": self.hub_url,
            "approved": self.approved,
            "name": self.name,
        }
        atomic_write_text(
            self.paths.node_state_file,
            json.dumps(payload, indent=2) + "\n",
            private=True,
        )

    def health(self) -> dict[str, Any]:
        return {
            "app": "MeshAI",
            "role": "node",
            "version": __version__,
            "protocol": PROTOCOL_VERSION,
            "node_id": self.node_id,
            "paired": self.paired,
            "approved": self.approved,
            "hub_url": self.hub_url,
            "engine": (self.engine_info or detect_engine(self.config)).model_dump(),
            "uptime_s": round(time.monotonic() - self.started_at, 1),
            "heartbeats": self.heartbeats,
            "loaded_jobs": list(self.loaded_jobs),
            "last_heartbeat_error": self.last_heartbeat_error,
            "last_hub_status": self.last_hub_status,
        }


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
    if not state.node_id:
        state.node_id = f"nodo-{_secrets.token_hex(3)}"
    if not state.name:
        state.name = f"nodo-{os_name()}"
    state.engine_info = detect_engine(config)
    state.manifest = scan_cached_manifest(state)
    state.rpc = RpcSupervisor(config, paths, state.engine_info)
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
        network=detect_network(),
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


async def pair_node(state: NodeState, hub_url: str, code: str) -> dict[str, Any]:
    """Accoppia il nodo all'hub col codice effimero e salva la PSK (0600)."""
    client = HubControlClient(hub_url)
    state.manifest = scan_cached_manifest(state)
    result = await client.pair(
        code,
        state.manifest.model_dump(),
        node_id=state.node_id,
        name=state.name,
    )
    state.node_id = str(result.get("node_id") or state.node_id)
    state.psk = str(result.get("psk") or "")
    state.hub_url = hub_url.rstrip("/")
    state.approved = False
    state.manifest = scan_cached_manifest(state)
    state.last_hub_status = "pending"
    state.save()
    return {
        "node_id": state.node_id,
        "sas": result.get("sas"),
        "hub_name": result.get("hub_name"),
        "hub_url": state.hub_url,
        "status": "pending",
        "message": "nodo in attesa di approvazione dall'hub",
    }


async def _heartbeat_loop(state: NodeState, stop_event: asyncio.Event) -> None:
    interval = max(1.0, state.config.network.heartbeat_interval_s)
    client: HubControlClient | None = None
    while not stop_event.is_set():
        if state.paired:
            client = client or HubControlClient(state.hub_url)
            try:
                payload = {"resources": build_resources(state).model_dump()}
                response = await client.heartbeat(state.node_id, state.psk, payload)
                state.heartbeats += 1
                state.last_heartbeat_error = None
                state.last_hub_status = str(response.get("status") or "unknown")
                state.approved = bool(response.get("approved"))
            except MeshError as exc:
                state.last_heartbeat_error = f"{exc.code}: {exc.message()}"
                state.last_hub_status = "offline"
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            continue


def create_node_app(state: NodeState) -> FastAPI:
    """App FastAPI del nodo (control plane autenticato con PSK)."""

    stop_event = asyncio.Event()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        heartbeat = asyncio.create_task(_heartbeat_loop(state, stop_event))
        try:
            yield
        finally:
            stop_event.set()
            heartbeat.cancel()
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

    @app.get("/node/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, **state.health()}

    @app.get("/node/info")
    async def info() -> dict[str, Any]:
        return state.health()

    @app.post("/node/pair")
    async def pair(payload: dict[str, Any]) -> dict[str, Any]:
        code = str(payload.get("code") or "")
        hub_url = str(payload.get("hub_url") or state.hub_url or "")
        if not code or not hub_url:
            raise MeshError(
                "E_VALIDATION", detail="servono 'code' e 'hub_url' per l'accoppiamento"
            )
        if payload.get("name"):
            state.name = str(payload["name"])[:80]
        return await pair_node(state, hub_url, code)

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


def run_node(
    config: Config,
    paths: Paths,
    *,
    hub_url: str | None = None,
    code: str | None = None,
    host: str | None = None,
    port: int | None = None,
) -> int:
    """Avvia l'agente nodo in primo piano (bloccante)."""
    import uvicorn

    state = load_state(config, paths)
    if hub_url:
        state.hub_url = hub_url
    if code:
        if not hub_url:
            raise MeshError(
                "E_VALIDATION", detail="per accoppiare serve anche --hub <ip:porta>"
            )
        result = asyncio.run(pair_node(state, hub_url, code))
        print(
            f"accoppiamento richiesto: nodo {result['node_id']} "
            f"SAS {result['sas']} - in attesa di approvazione"
        )
    state.save()
    bind_host, bind_port = host or "", port or 0
    if not bind_host:
        bind_host, default_port = resolve_node_bind(config)
        bind_port = bind_port or default_port
    app = create_node_app(state)
    uvicorn.run(app, host=bind_host, port=bind_port, log_level="info", access_log=False)
    return 0
