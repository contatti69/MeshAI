"""API `/api` di motore, primo avvio, piattaforme, repository modelli e agente.

Tutte le operazioni pesanti (download del motore, refresh dei repository, agente)
girano in background o in streaming: la GUI non si blocca mai.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..agent import AgentService
from ..errors import MeshError
from ..repocatalog import write_user_catalog

router = APIRouter(prefix="/api")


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


# ---------------------------------------------------------------------------
# motore
# ---------------------------------------------------------------------------
@router.get("/engine")
async def engine_status(request: Request) -> dict[str, Any]:
    return _svc(request).engine_view()


@router.post("/engine/check")
async def engine_check(request: Request) -> dict[str, Any]:
    services = _svc(request)
    if services.engine_installer is None:  # pragma: no cover - difensivo
        raise MeshError("E_BACKEND_UNAVAILABLE", detail="installer del motore non disponibile")
    await services.engine_installer.check_updates_async(force=True)
    return services.engine_view()


@router.post("/engine/install")
async def engine_install(request: Request) -> dict[str, Any]:
    services = _svc(request)
    if services.engine_installer is None:  # pragma: no cover - difensivo
        raise MeshError("E_BACKEND_UNAVAILABLE", detail="installer del motore non disponibile")
    payload = await _json_body(request)
    view = services.engine_installer.start_install(update=bool(payload.get("update")))
    return {"started": True, "engine": view}


@router.post("/engine/install/sync")
async def engine_install_sync(request: Request) -> dict[str, Any]:
    """Installa subito (usato dai test e dalla CLI); puo' durare a lungo."""
    services = _svc(request)
    if services.engine_installer is None:  # pragma: no cover - difensivo
        raise MeshError("E_BACKEND_UNAVAILABLE", detail="installer del motore non disponibile")
    pack = services.engine_installer.preferred_pack()
    view = await services.engine_installer.install_async(pack)
    return {"started": False, "engine": view}


# ---------------------------------------------------------------------------
# primo avvio / spazio di archiviazione
# ---------------------------------------------------------------------------
@router.get("/setup")
async def setup_status(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return {
        "setup": services.setup_summary(),
        "engine": services.engine_install_summary(),
        "platform": services.platform_summary(),
        "repos": services.repos_summary(),
        "first_run": bool(services.first_run),
    }


class StorageSetupRequest(BaseModel):
    models_dir: str = ""
    max_gb: float = Field(default=0.0, ge=0, le=100000)
    confirm: bool = True


@router.post("/setup/storage")
async def setup_storage(request: Request, payload: StorageSetupRequest) -> dict[str, Any]:
    services = _svc(request)
    setup = services.apply_storage_setup(
        models_dir=payload.models_dir,
        max_gb=payload.max_gb,
        confirm=payload.confirm,
    )
    return {"ok": True, "setup": setup, "status": services.status()}


# ---------------------------------------------------------------------------
# categorie di piattaforma e suggerimenti
# ---------------------------------------------------------------------------
@router.get("/platform")
async def platform(request: Request) -> dict[str, Any]:
    return _svc(request).platform_summary()


@router.get("/platform/recommend")
async def platform_recommend(
    request: Request, class_id: str | None = None, limit: int = 6
) -> dict[str, Any]:
    return _svc(request).recommended_models(class_id=class_id, limit=min(max(limit, 1), 20))


# ---------------------------------------------------------------------------
# repository modelli (Hugging Face)
# ---------------------------------------------------------------------------
@router.get("/models/repos")
async def models_repos(request: Request) -> dict[str, Any]:
    return _svc(request).repos_view()


@router.post("/models/repos/refresh")
async def models_repos_refresh(request: Request, force: bool = True) -> dict[str, Any]:
    services = _svc(request)
    if services.repos is None:  # pragma: no cover - difensivo
        raise MeshError("E_REPO_UNAVAILABLE", detail="catalogo dei repository non disponibile")
    if services.repos.is_refreshing():
        return {"started": False, "refreshing": True, "repos": services.repos_view()}

    async def _run() -> None:
        try:
            await asyncio.to_thread(services.repos.refresh, force=force)
        except Exception:  # pragma: no cover - l'errore resta nei dati cache
            pass

    services.repo_task = asyncio.create_task(_run(), name="meshai-repos-manual")
    return {"started": True, "refreshing": True, "repos": services.repos_view()}


@router.get("/models/remote")
async def models_remote(
    request: Request,
    class_id: str | None = None,
    source: str | None = None,
    quant: str | None = None,
    q: str | None = None,
    limit: int = 120,
) -> dict[str, Any]:
    return _svc(request).remote_models_view(
        class_id=class_id,
        source=source,
        quant=quant,
        query=q,
        limit=min(max(limit, 1), 400),
    )


@router.get("/models/remote/recommend")
async def models_remote_recommend(
    request: Request, class_id: str | None = None, limit: int = 6
) -> dict[str, Any]:
    return _svc(request).recommended_models(class_id=class_id, limit=min(max(limit, 1), 20))


class RemoteImportRequest(BaseModel):
    repo_id: str
    file: str


@router.post("/models/remote/import")
async def models_remote_import(request: Request, payload: RemoteImportRequest) -> dict[str, Any]:
    services = _svc(request)
    if services.repos is None:  # pragma: no cover - difensivo
        raise MeshError("E_REPO_UNAVAILABLE", detail="catalogo dei repository non disponibile")
    entry = services.repos.catalog_entry(payload.repo_id, payload.file)
    path = write_user_catalog(services.models.models_dir, entry)
    services.db.add_event(
        "remote_model_imported",
        {"repo_id": payload.repo_id, "file": payload.file, "model_id": entry.get("id")},
    )
    return {
        "ok": True,
        "entry": entry,
        "catalog_file": str(path),
        "license_required": str(entry.get("license") or "").lower() not in {"", "unknown"},
    }


# ---------------------------------------------------------------------------
# chat agentica
# ---------------------------------------------------------------------------
@router.get("/agent/tools")
async def agent_tools(request: Request) -> dict[str, Any]:
    services = _svc(request)
    agent = services.agent or AgentService(services)
    return {
        "tools": agent.tool_catalog(),
        "engine": services.engine_info.model_dump(),
        "simulated": services.engine_info.id == "mock",
        "models": [record.id for record in services.models.installed()],
    }


@router.post("/agent/chat")
async def agent_chat(request: Request) -> StreamingResponse:
    services = _svc(request)
    payload = await _json_body(request)
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        raise MeshError("E_VALIDATION", detail="campo 'messages' obbligatorio")
    history = [
        {"role": str(item.get("role") or "user"), "content": str(item.get("content") or "")}
        for item in messages
        if isinstance(item, dict)
    ]
    model_id = payload.get("model")
    tools_enabled = bool(payload.get("tools", True))
    try:
        max_steps = int(payload.get("max_steps") or 6)
    except (TypeError, ValueError):
        max_steps = 6
    agent = services.agent or AgentService(services)

    async def event_stream():
        async for event in agent.stream(
            messages=history,
            model_id=model_id if isinstance(model_id, str) else None,
            tools_enabled=tools_enabled,
            max_steps=min(max(max_steps, 1), 12),
        ):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
