"""App FastAPI dell'hub: monta UI, `/v1` (OpenAI) e `/api` (interna)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, AsyncIterator

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import APP_NAME, __version__
from ..errors import MeshError
from ..logging_setup import get_logger
from . import internal, openai
from . import engine as engine_api
from .. import update_center

if TYPE_CHECKING:  # pragma: no cover
    from ..hub import HubServices

logger = get_logger("meshai.api")
UI_DIR = Path(__file__).resolve().parent.parent / "ui"


def create_hub_app(services: "HubServices") -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        services.watchdog.start()
        try:
            await services.start_availability()
        except Exception:  # pragma: no cover - la rete non deve impedire l'avvio
            logger.exception("rete di disponibilita' non avviata")
        try:
            await services.start_failover()
        except Exception:  # pragma: no cover - il failover non blocca l'avvio
            logger.exception("sorveglianza del failover non avviata")
        probe_task = asyncio.create_task(_probe_loop(services), name="meshai-netprobe")
        update_task = asyncio.create_task(update_center.auto_loop(services), name="meshai-platform-update")
        # installazione motore al primo avvio + refresh repository (in background)
        maintenance = services.start_background_tasks()
        # il keepalive dei peer arriva con la 0.2.9: se manca, l'hub parte lo stesso
        keepalive = getattr(update_center, "peer_keepalive", None)
        peers_task = (
            asyncio.create_task(keepalive(services), name="meshai-peer-keepalive")
            if keepalive is not None
            else None
        )
        logger.info("hub pronto", extra={"component": "api"})
        try:
            yield
        finally:
            update_task.cancel()
            if peers_task is not None:
                peers_task.cancel()
            probe_task.cancel()
            services.cancel_background_tasks()
            try:
                await services.stop_failover()
            except Exception:  # pragma: no cover - stop best effort
                logger.debug("stop failover fallito", exc_info=True)
            try:
                await services.stop_availability()
            except Exception:  # pragma: no cover - stop best effort
                logger.debug("stop rete di disponibilita' fallito", exc_info=True)
            try:
                await services.shutdown()
            except Exception:  # pragma: no cover - best effort
                logger.exception("errore nello shutdown")

    app = FastAPI(
        title=f"{APP_NAME} hub",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # noqa: ANN001
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        return response

    @app.exception_handler(MeshError)
    async def mesh_error_handler(request: Request, exc: MeshError) -> JSONResponse:  # noqa: ANN001
        lang = services.config.app.language
        return JSONResponse(status_code=exc.http_status, content=exc.to_dict(lang))

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:  # noqa: ANN001
        error = MeshError("E_VALIDATION", detail=str(exc.errors())[:400])
        return JSONResponse(status_code=422, content=error.to_dict())

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception) -> JSONResponse:  # noqa: ANN001
        logger.exception("errore non gestito")
        error = MeshError("E_INTERNAL", detail=str(exc)[:300])
        return JSONResponse(status_code=500, content=error.to_dict())

    app.state.services = services
    app.include_router(openai.router)
    # le rotte nuove vanno PRIMA di `/api/models/{model_id}` (altrimenti "repos"
    # verrebbe interpretato come id di un modello)
    app.include_router(engine_api.router)
    app.include_router(internal.router)
    app.include_router(update_center.router)

    if (UI_DIR / "index.html").is_file():
        app.mount("/", StaticFiles(directory=str(UI_DIR), html=True), name="ui")
    else:  # pragma: no cover - UI mancante in build rotta
        @app.get("/")
        async def no_ui() -> dict[str, Any]:
            return {"app": APP_NAME, "version": __version__, "ui": "missing"}

    return app


async def _probe_loop(services: "HubServices") -> None:
    """Misura RTT/throughput verso i nodi ogni 60 s (non blocca nulla)."""
    while True:
        try:
            if services.registry.online_nodes():
                await services.probe_nodes()
        except asyncio.CancelledError:  # pragma: no cover
            raise
        except Exception:  # pragma: no cover - la rete non deve fermare l'hub
            logger.debug("probe di rete fallito")
        await asyncio.sleep(60)
