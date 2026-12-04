"""API OpenAI-compatibile locale: `/v1/models`, `/v1/chat/completions` (cap. 10, A.1).

Regole:
* chi usa l'API non deve sapere su quante macchine gira (una sola AI);
* streaming SSE identico a OpenAI + blocco `meshai` con job e misure reali;
* errori nel formato OpenAI con codice stabile e rimedio;
* chiave locale opzionale (`network.api_key`), altrimenti solo loopback.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import TYPE_CHECKING, Any, AsyncIterator

from fastapi import APIRouter, Header, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..errors import MeshError
from ..models import ModelRecord
from ..planner import PlannerOptions, estimate_fit, plan as plan_topology

if TYPE_CHECKING:  # pragma: no cover
    from ..hub import HubServices

router = APIRouter(prefix="/v1")


def _check_key(services: "HubServices", authorization: str | None) -> None:
    expected = (services.config.network.api_key or "").strip()
    if not expected:
        return
    token = (authorization or "").removeprefix("Bearer ").strip()
    import hmac

    if not token or not hmac.compare_digest(token, expected):
        raise MeshError("E_AUTH")


def _resolve_model(services: "HubServices", requested: str | None) -> ModelRecord:
    """Accetta sia `meshai/<id>` sia l'id nudo; con motore mock crea la demo."""
    raw = (requested or "").strip()
    if raw.startswith("meshai/"):
        raw = raw[len("meshai/"):]
    installed = services.models.installed()
    for record in installed:
        if record.id == raw:
            return record
    if services.engine_info.id == "mock":
        demo = services.models.ensure_demo_model()
        if not raw or raw == demo.id:
            return demo
    if not raw and installed:
        return installed[0]
    if not raw and services.engine_info.id == "mock":
        return services.models.ensure_demo_model()
    raise MeshError(
        "E_MODEL_NOT_FOUND",
        detail=f"modello richiesto non installato: {requested!r}",
    )


@router.get("/models")
async def list_models(request: Request) -> dict[str, Any]:
    services: "HubServices" = request.app.state.services
    _check_key(services, request.headers.get("authorization"))
    nodes = services.registry.list_nodes()
    data: list[dict[str, Any]] = []
    for record in services.models.installed():
        decision = plan_topology(
            record,
            nodes,
            PlannerOptions(ctx=services.config.engine.ctx_default),
        )
        data.append(
            {
                "id": f"meshai/{record.id}",
                "object": "model",
                "created": 0,
                "owned_by": "meshai",
                "meta": {
                    "strategy": decision.strategy,
                    "nodes": len(decision.stages),
                    "ctx": services.config.engine.ctx_default,
                    "quant": record.quant,
                    "bytes": record.bytes,
                    "engine": services.engine_info.id,
                    "plan_ok": decision.ok,
                },
            }
        )
    return {"object": "list", "data": data}


@router.get("/models/{model_id:path}")
async def get_model(model_id: str, request: Request) -> dict[str, Any]:
    services: "HubServices" = request.app.state.services
    _check_key(services, request.headers.get("authorization"))
    record = _resolve_model(services, model_id)
    return {"id": f"meshai/{record.id}", "object": "model", "owned_by": "meshai"}


@router.post("/chat/completions")
async def chat_completions(request: Request, authorization: str | None = Header(default=None)):
    services: "HubServices" = request.app.state.services
    _check_key(services, authorization)
    try:
        body = await request.json()
    except ValueError as exc:
        raise MeshError("E_VALIDATION", detail="body JSON non valido") from exc
    if not isinstance(body, dict):
        raise MeshError("E_VALIDATION", detail="body JSON non valido")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise MeshError("E_VALIDATION", detail="campo 'messages' obbligatorio")
    record = _resolve_model(services, body.get("model"))
    ctx = body.get("ctx") or body.get("max_context") or services.config.engine.ctx_default
    params = {
        "temperature": body.get("temperature", 0.7),
        "top_p": body.get("top_p", 0.95),
        "max_tokens": body.get("max_tokens", 512),
        "seed": body.get("seed"),
        "stop": body.get("stop"),
        "presence_penalty": body.get("presence_penalty"),
        "frequency_penalty": body.get("frequency_penalty"),
    }
    job = await services.jobs.ensure_job(
        record.id, ctx=int(ctx), params=params, privacy="lan"
    )
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:16]}"
    created = int(time.time())
    if not body.get("stream"):
        result = await services.jobs.complete(job.id, messages, params)
        summary = services.metrics.job_summary(job.id)
        return {
            "id": completion_id,
            "object": "chat.completion",
            "created": created,
            "model": f"meshai/{record.id}",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": result["text"]},
                    "finish_reason": "stop",
                }
            ],
            "usage": result["usage"],
            "meshai": {
                "job_id": job.id,
                "strategy": job.strategy,
                "tok_s": result["timings"].get("tok_s"),
                "ttft_ms": result["timings"].get("ttft_ms"),
                "source": result["timings"].get("source", "measured"),
                "degraded": job.degraded,
                "nodes": len(job.stages),
                "metrics": {"tok_s": summary["tok_s"], "ttft_ms": summary["ttft_ms"]},
            },
        }

    async def stream() -> AsyncIterator[bytes]:
        yield _sse(
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": f"meshai/{record.id}",
                "choices": [{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}],
            }
        )
        try:
            async for chunk in services.jobs.chat(job.id, messages, params):
                if chunk.done:
                    timings = chunk.timings or {}
                    yield _sse(
                        {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": f"meshai/{record.id}",
                            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                            "usage": chunk.usage or {},
                            "meshai": {
                                "job_id": job.id,
                                "strategy": job.strategy,
                                "tok_s": timings.get("tok_s"),
                                "ttft_ms": timings.get("ttft_ms"),
                                "source": timings.get("source", "measured"),
                                "degraded": job.degraded,
                                "nodes": len(job.stages),
                            },
                        }
                    )
                    continue
                if chunk.text:
                    yield _sse(
                        {
                            "id": completion_id,
                            "object": "chat.completion.chunk",
                            "created": created,
                            "model": f"meshai/{record.id}",
                            "choices": [
                                {"index": 0, "delta": {"content": chunk.text}, "finish_reason": None}
                            ],
                        }
                    )
        except MeshError as exc:
            yield _sse({"error": exc.to_dict()["error"]})
        yield b"data: [DONE]\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/completions")
async def completions(request: Request, authorization: str | None = Header(default=None)):
    """Compatibilita' minima: il prompt testuale viene trattato come messaggio user."""
    services: "HubServices" = request.app.state.services
    _check_key(services, authorization)
    body = await request.json()
    prompt = body.get("prompt")
    if isinstance(prompt, list):
        prompt = "\n".join(str(item) for item in prompt)
    if not prompt:
        raise MeshError("E_VALIDATION", detail="campo 'prompt' obbligatorio")
    body = dict(body)
    body["messages"] = [{"role": "user", "content": str(prompt)}]
    body["stream"] = bool(body.get("stream"))
    # riusa l'endpoint chat (stessa semantica, misura e job)
    return await chat_completions(request, authorization)


@router.post("/embeddings")
async def embeddings(request: Request) -> JSONResponse:
    raise MeshError(
        "E_UNSUPPORTED",
        detail="embeddings non disponibili: il backend llama.cpp di questa release non le espone",
    )


@router.get("/health")
async def health() -> dict[str, Any]:
    return {"status": "ok", "service": "meshai", "api": "openai-compatible"}


def _sse(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
