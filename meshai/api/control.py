"""Control plane dell'hub (porta 8789): pairing e heartbeat dei nodi (cap. 8.3).

Esposto solo sull'interfaccia privata (mai `0.0.0.0`, mai Internet). Non trasporta
mai inferenza: solo `hello`/`paired`, heartbeat, manifest e stato.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, Header, Request
from fastapi.responses import FileResponse, JSONResponse

from .. import APP_NAME, PROTOCOL_VERSION, __version__
from ..errors import MeshError
from ..models import NodeManifest, NodeResources
from ..updates import is_newer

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

    @app.get("/cp/availability")
    async def availability() -> dict[str, Any]:
        """Annuncio pubblico di disponibilita' (solo risorse, nessun segreto).

        Serve alla rete di disponibilita': i peer MeshAI della LAN leggono questo
        documento per sapere cosa offre l'hub. Nessun dato sensibile: niente
        prompt, niente PSK, niente percorsi.
        """
        return {"ok": True, "availability": services.availability_snapshot()}

    @app.get("/cp/releases")
    async def releases() -> dict[str, Any]:
        """Ultima release pubblicata: la leggono nodi e altri hub della LAN."""
        latest = services.releases.latest() if services.releases is not None else None
        latest_version = latest.get("version") if isinstance(latest, dict) else None
        return {
            "ok": True,
            "app": APP_NAME,
            "current_version": __version__,
            "latest": latest,
            "update_available": bool(latest_version and is_newer(latest_version, __version__)),
        }

    @app.get("/cp/releases/artifact/{name}")
    async def release_artifact(name: str) -> Any:
        """Artefatto della release servito in LAN ai nodi/hub (solo archivio)."""
        path = services.releases.artifact_path(name) if services.releases else None
        if path is None:
            raise MeshError("E_RELEASE_NOT_FOUND", detail=name)
        return FileResponse(str(path), filename=path.name)

    @app.post("/cp/node/hello")
    async def hello(request: Request) -> dict[str, Any]:
        """Accoppiamento del nodo: automatico in locale, a codice per il remoto.

        * provenienza **locale** (loopback o stessa LAN dell'hub) e nessun codice
          -> il nodo viene autenticato subito (`auto-local`, gia' approvato);
        * provenienza **remota** -> serve il codice a 8 cifre; il nodo resta
          `pending` finche' il proprietario non lo approva (con SAS).
        """
        try:
            payload = await request.json()
        except ValueError as exc:
            raise MeshError("E_VALIDATION", detail="body JSON non valido") from exc
        code = str(payload.get("code") or "")
        auto_requested = bool(payload.get("auto"))
        client_ip = request.client.host if request.client else ""
        manifest_payload = payload.get("manifest")
        manifest: NodeManifest | None = None
        if manifest_payload:
            try:
                manifest = NodeManifest.model_validate(manifest_payload)
            except ValueError as exc:
                raise MeshError(
                    "E_VALIDATION", detail=f"manifest del nodo non valido: {exc}"
                ) from exc
        node_id = payload.get("node_id")
        name = str(payload.get("name") or "")
        local = services.pairing.is_local_client(client_ip)
        if auto_requested or (not code and local):
            if not local:
                raise MeshError("E_PAIR_LOCAL_ONLY", detail=client_ip)
            if not services.pairing.auto_local:
                raise MeshError(
                    "E_PAIR_CODE_REQUIRED",
                    detail="pairing.auto_local disattivato: genera un codice",
                )
            result = services.pairing.pair_node_local(
                manifest,
                node_id=node_id,
                name=name,
                address=client_ip,
            )
            return {
                **result.model_dump(),
                "status": "online",
                "approved": True,
                "auto": True,
                "message": (
                    "nodo locale autenticato automaticamente: nessun codice "
                    "richiesto"
                ),
            }
        if not code:
            raise MeshError(
                "E_PAIR_CODE_REQUIRED",
                detail=(
                    "il collegamento arriva da fuori rete: serve un codice a 8 "
                    "cifre generato dall'hub"
                ),
            )
        result = services.pairing.pair_node(
            code,
            manifest,
            node_id=node_id,
            name=name,
            address=client_ip,
        )
        return {
            **result.model_dump(),
            "status": result.status,
            "approved": result.approved,
            "auto": False,
            "message": (
                "in attesa di approvazione da parte del proprietario dell'hub"
                if not result.approved
                else "nodo remoto collegato e approvato"
            ),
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
        # la versione dichiarata dal nodo viaggia nell'heartbeat: serve a capire
        # se l'aggiornamento annunciato lo riguarda davvero
        client_version = str(payload.get("app_version") or "").strip()
        if client_version:
            services.registry.set_app_version(node_id, client_version)
            node = services.registry.get(node_id)
        return {
            "ok": True,
            "status": node.status,
            "approved": node.status in ("online", "offline", "closed"),
            "server_time": node.last_seen,
            # aggiornamento della rete di disponibilita' per il nodo che chiede
            "availability": services.availability_for_nodes(),
            # nuova release: il nodo decide se scaricarla/installarla (updates.mode)
            "update": services.update_notice_for(node),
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
