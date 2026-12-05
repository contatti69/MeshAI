"""API interna dell'hub `/api`: stato, nodi, modelli, piano, job, misure, diagnosi."""

from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..discovery import MdnsDiscovery
from ..errors import MeshError
from ..models import JobView
from ..planner import PlannerOptions, estimate_fit, plan as plan_topology
from ..report import build_report, export_csv, report_markdown

router = APIRouter(prefix="/api")


# ---------------------------------------------------------------------------
# helper
# ---------------------------------------------------------------------------
def _svc(request: Request):
    return request.app.state.services


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        payload = await request.json()
    except ValueError as exc:
        raise MeshError("E_VALIDATION", detail="body JSON non valido") from exc
    if not isinstance(payload, dict):
        raise MeshError("E_VALIDATION", detail="body JSON deve essere un oggetto")
    return payload


class PlanRequest(BaseModel):
    model_id: str
    ctx: int | None = None
    privacy: Literal["local", "lan", "any"] = "lan"


class JobRequest(BaseModel):
    model_id: str
    ctx: int | None = None
    privacy: Literal["local", "lan", "any"] = "lan"
    params: dict[str, Any] = Field(default_factory=dict)


class BenchRequest(BaseModel):
    model_id: str
    repeat: int = 1


class ImportRequest(BaseModel):
    path: str
    license: str = "sconosciuta"
    copy_local: bool = True


class NameRequest(BaseModel):
    name: str


class SovereigntyRequest(BaseModel):
    sovereignty: Literal["open", "closed"]


class NetworkScanRequest(BaseModel):
    """Opzioni della scansione LAN (`POST /api/network/scan`)."""

    cidrs: list[str] = Field(default_factory=list)
    timeout_ms: int = Field(350, ge=50, le=5000)
    concurrency: int = Field(128, ge=1, le=512)
    icmp: bool = True
    resolve_names: bool = True
    max_hosts: int = Field(1024, ge=1, le=8192)


class ReleasePublishRequest(BaseModel):
    """Pubblicazione di una release sulla LAN (`POST /api/releases/publish`)."""

    version: str
    artifact_path: str
    channel: Literal["stable", "patch"] = "stable"
    notes: str = ""
    #: variante manuale della release (eseguibile unico): opzionale
    manual_path: str | None = None


class AutoPairRequest(BaseModel):
    """Collegamento automatico di un nodo locale rilevato (nessun codice)."""

    host: str
    port: int | None = None
    node_id: str = ""


class PairingSendRequest(BaseModel):
    """Invio del codice a un nodo remoto raggiungibile (direzione hub -> nodo)."""

    code: str
    node_url: str
    fingerprint: str = ""


# ---------------------------------------------------------------------------
# stato, onboarding, federazione
# ---------------------------------------------------------------------------
@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return services.status()


@router.post("/onboarding/ack")
async def onboarding_ack(request: Request) -> dict[str, Any]:
    services = _svc(request)
    services.acknowledge_onboarding()
    return {"ok": True, "first_run": False}


@router.get("/federation")
async def federation(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return {
        "enabled": False,
        "requested": services.config.federation.enabled,
        "implemented": False,
        "note": (
            "La federazione (Parte II del progetto) non e' implementata in questa "
            "release: la modalita' lan resta l'unica attiva e non contatta Internet."
        ),
    }


@router.api_route(
    "/federation/{rest:path}",
    methods=["GET", "POST", "PUT", "DELETE"],
    include_in_schema=False,
)
async def federation_disabled(rest: str) -> dict[str, Any]:
    raise MeshError("E_FEDERATION_DISABLED", detail=f"/api/federation/{rest}")


# ---------------------------------------------------------------------------
# pairing e nodi
# ---------------------------------------------------------------------------
@router.post("/pairing/code")
async def pairing_code(request: Request) -> dict[str, Any]:
    """Genera un codice per i collegamenti **remoti** (i nodi locali sono auto)."""
    services = _svc(request)
    view = services.pairing.generate_code()
    payload = view.model_dump()
    payload["pairing"] = services.pairing_summary()
    if services.binds.get("control_host") in ("127.0.0.1", "::1"):
        payload["warning"] = (
            "il control plane e' in ascolto solo su loopback: nessun altro PC puo' "
            "accoppiarsi. Imposta network.control_host = 'lan' e riavvia MeshAI."
        )
    elif services.pairing.control_host in ("0.0.0.0",):
        payload["warning"] = (
            "il control plane e' in ascolto su tutte le interfacce: per i nodi "
            "remoti pubblica la GUI/control plane solo su VPN/TLS e usa il codice."
        )
    return payload


@router.get("/pairing")
async def pairing_info(request: Request) -> dict[str, Any]:
    """Riepilogo del modello di autenticazione (auto in locale, codice remoto)."""
    services = _svc(request)
    return {"pairing": services.pairing_summary()}


@router.post("/pairing/send")
async def pairing_send(
    request: Request, payload: PairingSendRequest
) -> dict[str, Any]:
    """Manda il codice a un nodo **remoto** raggiungibile (hub -> nodo).

    Serve al pannello quando il nodo non puo' essere avviato con `--code` e la
    porta HTTP del nodo e' raggiungibile (LAN/tailnet). Il nodo chiama poi il
    control plane dell'hub con il codice e resta `pending` fino all'approvazione.
    """
    import httpx

    services = _svc(request)
    node_url = str(payload.node_url or "").rstrip("/")
    if not node_url.startswith(("http://", "https://")):
        raise MeshError("E_VALIDATION", detail="node_url deve essere http(s)://...")
    hub_url = f"http://{services.pairing.control_host}:{services.pairing.control_port}"
    result: dict[str, Any] = {"ok": False, "hub_url": hub_url, "node_url": node_url}
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"{node_url}/node/pair",
                json={
                    "code": payload.code,
                    "hub_url": hub_url,
                    "fingerprint": payload.fingerprint,
                },
            )
        result["status_code"] = response.status_code
        try:
            result["result"] = response.json() if response.content else {}
        except ValueError:  # pragma: no cover
            result["result"] = {}
        result["ok"] = response.status_code < 400
    except httpx.HTTPError as exc:
        raise MeshError("E_NODE_OFFLINE", detail=f"{type(exc).__name__}: {exc}") from exc
    services.db.add_event(
        "pairing_code_sent",
        {
            "node_url": node_url,
            "ok": result["ok"],
            "status_code": result.get("status_code"),
        },
        actor="hub",
    )
    return result


@router.post("/nodes/auto-pair")
async def nodes_auto_pair(
    request: Request, payload: AutoPairRequest
) -> dict[str, Any]:
    """Collega **senza codice** un nodo MeshAI locale rilevato (es. dalla LAN)."""
    services = _svc(request)
    return await services.auto_pair_node(
        payload.host, payload.port, node_id=payload.node_id, source="api"
    )


@router.post("/nodes/auto-pair/available")
async def nodes_auto_pair_available(request: Request) -> dict[str, Any]:
    """Prova a collegare tutti i nodi locali visti dalla rete di disponibilita'."""
    services = _svc(request)
    results = await services.auto_pair_from_availability()
    return {"attempted": len(results), "results": results}


@router.get("/nodes")
async def nodes(request: Request) -> dict[str, Any]:
    services = _svc(request)
    items = services.registry.snapshot()
    # SAS dei nodi in attesa: serve al proprietario per verificare a voce/canale
    # separato che il nodo remoto sia davvero quello giusto prima di approvare.
    for item in items:
        if item.get("status") != "pending" or item.get("is_local"):
            continue
        try:
            item["sas"] = services.pairing.node_sas(str(item["id"]))
        except MeshError:  # pragma: no cover - PSK assente
            item["sas"] = None
        item["pairing_mode"] = "code"
    for item in items:
        if item.get("is_local"):
            item["pairing_mode"] = "local"
    return {
        "nodes": items,
        "counts": services.registry.count_by_status(),
        "local_node_id": services.local_node_id,
        "pairing": services.pairing_summary(),
    }


@router.get("/nodes/discover")
async def nodes_discover() -> dict[str, Any]:
    discovery = MdnsDiscovery(role="hub")
    found = discovery.browse(timeout=2.5)
    return {"mdns": found, "note": "mDNS e' opzionale; l'inserimento manuale di IP:porta resta disponibile"}


@router.post("/nodes/probe")
async def nodes_probe(request: Request) -> dict[str, Any]:
    services = _svc(request)
    results = await services.probe_nodes()
    return {"probed": results}


@router.post("/network/scan")
async def network_scan(
    request: Request, payload: NetworkScanRequest | None = None
) -> dict[str, Any]:
    """Scansiona la LAN: host vivi, MeshAI attivo e latenza (ordinata)."""
    services = _svc(request)
    options = payload or NetworkScanRequest()
    cidrs = [cidr for cidr in options.cidrs if str(cidr or "").strip()]
    return await services.scan_network(
        cidrs=cidrs or None,
        timeout_ms=options.timeout_ms,
        concurrency=options.concurrency,
        icmp=options.icmp,
        resolve_names=options.resolve_names,
        max_hosts=options.max_hosts,
    )


@router.get("/availability")
async def availability(request: Request) -> dict[str, Any]:
    """Rete di disponibilita': self, peer uditi e nodi accoppiati con risorse."""
    services = _svc(request)
    return services.availability_view()


# ---------------------------------------------------------------------------
# release in LAN e aggiornamenti automatici
# ---------------------------------------------------------------------------
@router.get("/releases")
async def releases_list(request: Request) -> dict[str, Any]:
    """Storico release pubblicate, ultima disponibile e stato aggiornamenti."""
    services = _svc(request)
    return services.release_view()


@router.post("/releases/publish")
async def releases_publish(
    request: Request, payload: ReleasePublishRequest
) -> dict[str, Any]:
    """Pubblica una release e la annuncia a tutti gli hub collegati in LAN."""
    services = _svc(request)
    manifest = services.publish_release(
        payload.version,
        payload.artifact_path,
        channel=payload.channel,
        notes=payload.notes,
        manual_path=payload.manual_path,
    )
    announced = await services.broadcast_release()
    message = (
        f"Nuova release {manifest.get('version')} disponibile per tutti gli hub "
        "collegati in rete locale"
    )
    if manifest.get("manual_name"):
        message += f" · variante manuale: {manifest.get('manual_name')}"
    return {
        "ok": True,
        "release": manifest,
        "announced_to": announced,
        "message": message,
    }


@router.get("/releases/artifact/{name}")
async def release_artifact(request: Request, name: str) -> Response:
    """Serve un artefatto pubblicato (solo GUI locale)."""
    services = _svc(request)
    path = services.releases.artifact_path(name)
    if path is None:
        raise MeshError("E_RELEASE_NOT_FOUND", detail=name)
    return FileResponse(str(path), filename=path.name)  # type: ignore[return-value]


@router.delete("/releases/{version}")
async def release_unpublish(request: Request, version: str) -> dict[str, Any]:
    """Ritira una release (l'artefatto resta su disco, non viene piu' annunciata)."""
    services = _svc(request)
    removed = services.releases.delete(version)
    if not removed:
        raise MeshError("E_RELEASE_NOT_FOUND", detail=version)
    services.db.add_event("release_unpublished", {"version": version}, actor="updates")
    return {"ok": True, "removed": version}


@router.get("/nodes/{node_id}")
async def node_detail(request: Request, node_id: str) -> dict[str, Any]:
    services = _svc(request)
    from ..registry import node_view

    return node_view(services.registry.get(node_id))


@router.post("/nodes/{node_id}/approve")
async def node_approve(request: Request, node_id: str) -> dict[str, Any]:
    services = _svc(request)
    node = services.registry.approve(node_id)
    return {"ok": True, "node_id": node.id, "status": node.status}


@router.post("/nodes/{node_id}/revoke")
async def node_revoke(request: Request, node_id: str) -> dict[str, Any]:
    services = _svc(request)
    jobs = await services.jobs.handle_node_lost(node_id)
    node = services.registry.revoke(node_id)
    return {"ok": True, "node_id": node.id, "status": node.status, "jobs_affected": jobs}


@router.post("/nodes/{node_id}/name")
async def node_name(request: Request, node_id: str, payload: NameRequest) -> dict[str, Any]:
    services = _svc(request)
    node = services.registry.set_name(node_id, payload.name)
    return {"ok": True, "node_id": node.id, "name": node.name}


@router.post("/nodes/{node_id}/sovereignty")
async def node_sovereignty(
    request: Request, node_id: str, payload: SovereigntyRequest
) -> dict[str, Any]:
    services = _svc(request)
    node = services.registry.set_sovereignty(node_id, payload.sovereignty)
    return {"ok": True, "node_id": node.id, "sovereignty": node.sovereignty}


# ---------------------------------------------------------------------------
# modelli
# ---------------------------------------------------------------------------
@router.get("/models")
async def models(request: Request) -> dict[str, Any]:
    services = _svc(request)
    catalog = []
    for entry in services.models.catalog():
        item = entry.model_dump()
        item["license_accepted"] = services.models.license_accepted(entry.id)
        item["installed"] = any(record.id == entry.id for record in services.models.installed())
        catalog.append(item)
    installed = [services.models.view(record) for record in services.models.installed()]
    return {"catalog": catalog, "installed": installed, "models_dir": str(services.models.models_dir)}


@router.get("/models/{model_id}")
async def model_detail(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    record = services.models.get(model_id)
    view = services.models.view(record)
    view["fit"] = _fit_for_nodes(services, record)
    return view


@router.post("/models/{model_id}/accept-license")
async def model_accept_license(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    services.models.accept_license(model_id)
    return {"ok": True, "model_id": model_id}


@router.post("/models/{model_id}/download")
async def model_download(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    services.models.catalog_entry(model_id)  # valida esistenza nel catalogo
    existing = services.download_tasks.get(model_id)
    if existing is not None and not existing.done():
        return {"started": False, "model_id": model_id, "state": "downloading"}
    task = asyncio.create_task(
        asyncio.to_thread(services.models.download, model_id), name=f"download-{model_id}"
    )
    services.download_tasks[model_id] = task

    def _done(_task: asyncio.Task) -> None:
        services.download_tasks.pop(model_id, None)

    task.add_done_callback(_done)
    return {"started": True, "model_id": model_id, "state": "downloading"}


@router.get("/models/{model_id}/download")
async def model_download_status(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    status = services.models.download_status(model_id)
    task = services.download_tasks.get(model_id)
    if task is not None and task.done() and task.exception() is not None:
        exc = task.exception()
        status["state"] = "failed"
        status["error"] = str(exc)
    return status


@router.post("/models/{model_id}/cancel")
async def model_download_cancel(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    services.models.cancel_download(model_id)
    return {"ok": True, "model_id": model_id}


@router.post("/models/import")
async def model_import(request: Request, payload: ImportRequest) -> dict[str, Any]:
    services = _svc(request)
    record = await asyncio.to_thread(
        services.models.import_gguf,
        payload.path,
        license_name=payload.license,
        copy=payload.copy_local,
    )
    return {"ok": True, "model": services.models.view(record)}


@router.post("/models/{model_id}/verify")
async def model_verify(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    return await asyncio.to_thread(services.models.verify, model_id)


@router.get("/models/{model_id}/fit")
async def model_fit(request: Request, model_id: str) -> dict[str, Any]:
    services = _svc(request)
    record = services.models.get(model_id)
    return {"model_id": model_id, "fit": _fit_for_nodes(services, record)}


def _fit_for_nodes(services, record) -> list[dict[str, Any]]:
    options = PlannerOptions(
        ctx=services.config.engine.ctx_default,
        margin=services.config.engine.margin_vram,
        overhead_ratio=services.config.engine.overhead_ratio,
    )
    return [estimate_fit(record, node, options) for node in services.registry.list_nodes()]


# ---------------------------------------------------------------------------
# piano e job
# ---------------------------------------------------------------------------
@router.post("/plan")
async def plan_endpoint(request: Request, payload: PlanRequest) -> dict[str, Any]:
    services = _svc(request)
    record = services.models.get(payload.model_id)
    ctx = int(payload.ctx or services.config.engine.ctx_default)
    nodes = services.registry.list_nodes()
    options = PlannerOptions(
        ctx=ctx,
        margin=services.config.engine.margin_vram,
        overhead_ratio=services.config.engine.overhead_ratio,
        privacy=payload.privacy,
    )
    decision = plan_topology(record, nodes, options)
    return {
        "plan": decision.model_dump(),
        "fit": [estimate_fit(record, node, options) for node in nodes],
        "engine": services.engine_info.model_dump(),
    }


@router.get("/jobs")
async def jobs_list(request: Request, limit: int = 50, status: str | None = None) -> dict[str, Any]:
    services = _svc(request)
    jobs = services.jobs.list_jobs(limit=min(max(limit, 1), 200), status=status)
    return {"jobs": [job.model_dump() for job in jobs]}


@router.post("/jobs")
async def jobs_create(request: Request, payload: JobRequest) -> dict[str, Any]:
    services = _svc(request)
    job = await services.jobs.create_job(
        payload.model_id,
        ctx=payload.ctx,
        params=payload.params,
        privacy=payload.privacy,
    )
    return job.model_dump()


@router.get("/jobs/{job_id}")
async def job_detail(request: Request, job_id: str) -> dict[str, Any]:
    services = _svc(request)
    job = services.jobs.get(job_id)
    return {
        "job": job.model_dump(),
        "metrics": services.metrics.job_summary(job_id),
        "events": services.jobs.job_events(job_id),
    }


@router.post("/jobs/{job_id}/stop")
async def job_stop(request: Request, job_id: str) -> dict[str, Any]:
    services = _svc(request)
    job = await services.jobs.stop_job(job_id, force=False)
    return job.model_dump()


@router.post("/jobs/{job_id}/kill")
async def job_kill(request: Request, job_id: str) -> dict[str, Any]:
    services = _svc(request)
    job = await services.jobs.stop_job(job_id, force=True)
    return job.model_dump()


@router.get("/jobs/{job_id}/events")
async def job_events(request: Request, job_id: str) -> dict[str, Any]:
    services = _svc(request)
    services.jobs.get(job_id)
    return {"events": services.jobs.job_events(job_id)}


@router.get("/jobs/{job_id}/metrics")
async def job_metrics(request: Request, job_id: str) -> dict[str, Any]:
    services = _svc(request)
    services.jobs.get(job_id)
    return services.metrics.job_summary(job_id)


@router.get("/jobs/{job_id}/report")
async def job_report(request: Request, job_id: str, format: str = "json") -> Response:
    services = _svc(request)
    job = services.jobs.get(job_id)
    report = build_report(
        services.db, job, metrics_summary=services.metrics.job_summary(job_id)
    )
    if format == "md":
        return Response(content=report_markdown(report), media_type="text/markdown")
    if format == "csv":
        return Response(content=export_csv(report), media_type="text/csv")
    return Response(
        content=json.dumps(report, ensure_ascii=False, indent=2),
        media_type="application/json",
    )


@router.post("/bench")
async def bench(request: Request, payload: BenchRequest) -> dict[str, Any]:
    services = _svc(request)
    return await services.jobs.bench(payload.model_id, repeat=payload.repeat)


# ---------------------------------------------------------------------------
# misure, diagnosi, eventi, impostazioni
# ---------------------------------------------------------------------------
@router.get("/metrics")
async def metrics_endpoint(request: Request, hours: int = 24) -> dict[str, Any]:
    services = _svc(request)
    return {
        "aggregates": services.metrics.aggregates(hours=min(max(hours, 1), 720)),
        "bench": services.metrics.recent_bench(),
    }


@router.get("/diag")
async def diag(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return await services.diag()


@router.get("/events")
async def events(request: Request, limit: int = 100) -> dict[str, Any]:
    services = _svc(request)
    return {"events": services.db.recent_events(limit=min(max(limit, 1), 500))}


@router.get("/reports")
async def reports(request: Request) -> dict[str, Any]:
    services = _svc(request)
    reports_dir = services.paths.reports_dir
    items = []
    if reports_dir.is_dir():
        for path in sorted(reports_dir.glob("*.json"), reverse=True)[:100]:
            items.append({"job_id": path.stem, "path": str(path)})
    return {"reports": items, "reports_dir": str(reports_dir)}


@router.get("/settings")
async def settings_get(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return services.settings_view()


@router.post("/settings")
async def settings_set(request: Request) -> dict[str, Any]:
    services = _svc(request)
    payload = await _json_body(request)
    return services.apply_settings(payload)


@router.post("/settings/reset")
async def settings_reset(request: Request) -> dict[str, Any]:
    from ..config import reset_config

    services = _svc(request)
    config = reset_config(services.paths)
    services.config = config
    services.db.add_event("settings_reset", {})
    return {"ok": True, "restart_required": True, "settings": services.settings_view()}


@router.get("/logs/tail")
async def logs_tail(request: Request, lines: int = 120) -> dict[str, Any]:
    """Ultime righe del log structured (redatte) per la pagina Diagnosi."""
    services = _svc(request)
    path = services.paths.logs_dir / "hub.log"
    if not path.is_file():
        return {"lines": [], "path": str(path)}
    from ..logging_setup import redact

    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:  # pragma: no cover
        content = []
    tail = [redact(line) for line in content[-max(1, min(lines, 500)):]]
    return {"lines": tail, "path": str(path)}


@router.get("/system")
async def system_info(request: Request) -> dict[str, Any]:
    """Informazioni di sistema per la GUI (senza dati personali)."""
    import platform
    import sys

    services = _svc(request)
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "db_schema": services.db.schema_version(),
        "data_dir": str(services.paths.data_dir),
        "config_file": str(services.paths.config_file),
        "engine": services.engine_info.model_dump(),
        "now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "disk": _disk_info(services),
    }


def _disk_info(services) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(str(services.models.models_dir))
        return {
            "free_gb": round(usage.free / 1e9, 2),
            "total_gb": round(usage.total / 1e9, 2),
        }
    except OSError:  # pragma: no cover
        return {}
