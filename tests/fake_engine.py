"""Motore fittizio per i test: llama.cpp simulato **solo dentro la suite**.

Il prodotto non ha piu' un motore simulato: questo doppio di test implementa la
stessa interfaccia di `LlamaCppEngine` (start/chat/stop/metrics/health) e serve a
esercitare orchestrazione, streaming, stop e misure senza binari ne' pesi reali.

Le misure prodotte sono marcate `source="test"`: nessun test puo' scambiarle per
una misura reale (`measured`).
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any, AsyncIterator

from meshai.engine.base import Chunk, EngineBackend, EngineJobContext
from meshai.models import EngineInfo

BUILD_ID = "b12977-test"


class FakeEngine(EngineBackend):
    """Backend deterministico con l'identita' di llama.cpp per i test."""

    id = "llamacpp"

    def detect(self) -> EngineInfo:
        return EngineInfo(
            id="llamacpp",
            version="b12977",
            build_id=BUILD_ID,
            devices=["cpu", "vulkan"],
            rpc_base_port=59052,
            available=True,
            source="test",
        )

    def create_session(self, ctx: EngineJobContext) -> "FakeSession":
        return FakeSession(ctx)


class FakeSession:
    engine_id = "llamacpp"

    def __init__(self, ctx: EngineJobContext) -> None:
        self.ctx = ctx
        self._started = False
        self._stopped = asyncio.Event()
        self._last: dict[str, Any] = {}

    async def start(self) -> dict[str, Any]:
        await asyncio.sleep(0)
        stages = {
            stage.node_id: {
                "ready_ms": 5,
                "load_ms": 10,
                "vram_gb": stage.expected_vram_gb,
                "source": "test",
            }
            for stage in self.ctx.plan.stages
        }
        self._started = True
        return {
            "ready": True,
            "load_ms": 10,
            "stages": stages,
            "backend": "llamacpp",
            "source": "test",
        }

    async def stop(self, *, force: bool = False) -> None:
        self._stopped.set()
        self._started = False

    async def health(self) -> dict[str, Any]:
        return {"engine": "llamacpp", "started": self._started, "source": "test"}

    async def metrics(self) -> dict[str, Any]:
        return dict(self._last)

    def chat(self, messages: list[dict[str, Any]], params: dict[str, Any]) -> AsyncIterator[Chunk]:
        return self._stream(messages, params)

    async def _stream(
        self, messages: list[dict[str, Any]], params: dict[str, Any]
    ) -> AsyncIterator[Chunk]:
        if not self._started:
            await self.start()
        max_tokens = int(params.get("max_tokens") or params.get("max_new_tokens") or 96)
        max_tokens = max(1, min(max_tokens, 256))
        prompt = "\n".join(str(message.get("content", "")) for message in messages)
        seed = hashlib.sha256((prompt + str(params.get("seed", ""))).encode("utf-8")).hexdigest()
        answer = (
            "Risposta del motore fittizio della suite di test MeshAI "
            f"(prompt di {len(prompt.split())} parole)."
        )
        emitted = 0
        first_token_at: float | None = None
        loop_start = asyncio.get_running_loop().time()
        for word in answer.split(" ")[:max_tokens]:
            if self._stopped.is_set():
                break
            if first_token_at is None:
                first_token_at = asyncio.get_running_loop().time()
            emitted += 1
            await asyncio.sleep(0)
            yield Chunk(text=f"{word} ")
        elapsed = max(asyncio.get_running_loop().time() - loop_start, 1e-6)
        ttft_ms = round(((first_token_at or loop_start) - loop_start) * 1000, 1)
        tok_s = round(emitted / elapsed, 1)
        usage = {
            "prompt_tokens": len(prompt.split()),
            "completion_tokens": emitted,
            "total_tokens": len(prompt.split()) + emitted,
        }
        timings = {
            "tok_s": tok_s,
            "ttft_ms": ttft_ms,
            "tpot_ms": round(1000 / tok_s, 2) if tok_s else None,
            "tokens": emitted,
            "ms": round(elapsed * 1000, 1),
            "per_node": {},
            "source": "test",
            "seed": seed[:12],
        }
        self._last = {
            "tok_s": tok_s,
            "ttft_ms": ttft_ms,
            "tokens": emitted,
            "source": "test",
        }
        yield Chunk(text="", done=True, usage=usage, timings=timings)
