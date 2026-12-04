"""Control plane dell'hub (porta 8789): pairing e heartbeat dei nodi (cap. 8.3).

Esposto solo sull'interfaccia privata (mai `0.0.0.0`, mai Internet). Non trasporta
mai inferenza: solo `hello`/`paired`, heartbeat, manifest e stato.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import JSONResponse

from .. import APP_NAME, PROTOCOL_VERSION, __version__
from ..errors import MeshError
from ..models import NodeManifest, NodeResources

if TYPE_CHECKING:  # pragma: no cover
    from ..hub import HubServices


def create_control_app(services: "HubServices") -> FastAPI:
    app = FastAPI(
        title=f"{APP_NAME} control plane",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.services = services

    @app.exception_handler(MeshError)
    async def mesh_error_handler(request: Request, exc: MeshError) -> JSONResponse:  # noqa: ANN001
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict())

    def _token(authorization: str | None) -> str:
        return (authorization or "").removeprefix("Bearer ").strip()

    @app.get("/cp/health")
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "app": APP_NAME,
            "role": "hub",
            "protocol": PROTOCOL_VERSION,
            "version": __version__,
        }

    @app.post("/cp/node/hello")
    async def hello(request: Request) -> dict[str, Any]:
        """Pairing: il nodo presenta il codice effimero e riceve la PSK."""
        try:
            payload = await request.json()
        except ValueError as exc:
            raise MeshError("E_VALIDATION", detail="body JSON non valido") from exc
        code = str(payload.get("code") or "")
        manifest_payload = payload.get("manifest")
        manifest: NodeManifest | None = None
        if manifest_payload:
            try:
                manifest = NodeManifest.model_validate(manifest_payload)
            except ValueError as exc:
                raise MeshError(
                    "E_VALIDATION", detail=f"manifest del nodo non valido: {exc}"
                ) from exc
        result = services.pairing.pair_node(
            code,
            manifest,
            node_id=payload.get("node_id"),
            name=str(payload.get("name") or ""),
        )
        return {
            **result.model_dump(),
            "status": "pending",
            "approved": False,
            "message": "in attesa di approvazione da parte del proprietario dell'hub",
        }

    @app.post("/cp/node/heartbeat")
    async def heartbeat(
        request: Request, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        payload = await request.json()
        node_id = str(payload.get("node_id") or "")
        services.pairing.authenticate(node_id, _token(authorization))
        resources_payload = payload.get("resources") or {}
        try:
            resources = NodeResources.model_validate(resources_payload)
        except ValueError as exc:
            raise MeshError("E_VALIDATION", detail=f"heartbeat non valido: {exc}") from exc
        node = services.registry.touch(node_id, resources)
        return {
            "ok": True,
            "status": node.status,
            "approved": node.status in ("online", "offline", "closed"),
            "server_time": node.last_seen,
        }

    @app.get("/cp/node/manifest")
    async def node_manifest(
        node_id: str, authorization: str | None = Header(default=None)
    ) -> dict[str, Any]:
        node = services.pairing.authenticate(node_id, _token(authorization))
        return {
            "ok": True,
            "node_id": node.id,
            "status": node.status,
            "manifest": node.manifest.model_dump() if node.manifest else None,
        }

    return app
