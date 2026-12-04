"""Motore **simulato** (test, CI e demo dichiarata).

Non esegue un modello: genera token deterministici con una latenza simulata. Serve
a testare orchestrazione, streaming, stop, watchdog e GUI senza GPU o pesi. Tutte
le misure prodotte hanno `source="simulated"` e la UI mostra l'avviso «motore
simulato»: nessun numero viene spacciato per una misura reale (RT5).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from typing import Any, AsyncIterator

from .. import __version__
from ..models import EngineInfo, ModelRecord
from .base import Chunk, EngineJobContext

_MOCK_BUILD = "mock-0.1.0"
_VOCAB = (
    "il modello simulato risponde in modo deterministico per verificare "
    "orchestrazione streaming stop e misure della topologia distribuita "
    "quando nessun engine reale e' installato la rete locale i nodi il job "
    "la chat funzionano come un'unica ai pronta senza dati inventati"
).split()


def _mock_delay() -> float:
    import os

    try:
        return float(os.environ.get("MESHAI_MOCK_DELAY", "0.006"))
    except ValueError:
        return 0.006


class MockEngine:
    """Backend sempre disponibile, dichiaratamente simulato."""

    id = "mock"

    def detect(self) -> EngineInfo:
        return EngineInfo(
            id="mock",
            version=__version__,
            build_id=_MOCK_BUILD,
            devices=["cpu"],
            rpc_base_port=None,
            available=True,
            source="builtin:simulated",
        )

    def create_session(self, ctx: EngineJobContext) -> "MockSession":
        return MockSession(ctx)


class MockSession:
    """Sessione simulata: deterministica, veloce, osservabile."""

    def __init__(self, ctx: EngineJobContext) -> None:
        self.ctx = ctx
        self.engine_id = "mock"
        self._stopped = asyncio.Event()
        self._started = False
        self._last: dict[str, Any] = {}
        self._stage_ids = [stage.node_id for stage in ctx.plan.stages] or [
            ctx.local_node_id or "local"
        ]
        self._stage_tok_s = {
            stage.node_id: _stage_speed(stage.node_id, ctx) for stage in ctx.plan.stages
        }

    # -- ciclo di vita -------------------------------------------------------
    async def start(self) -> dict[str, Any]:
        await asyncio.sleep(0.05)
        stages: dict[str, dict[str, Any]] = {}
        for stage in self.ctx.plan.stages:
            stages[stage.node_id] = {
                "ready_ms": 20,
                "load_ms": 120,
                "vram_gb": stage.expected_vram_gb,
                "source": "simulated",
            }
        self._started = True
        return {
            "ready": True,
            "load_ms": 120,
            "stages": stages,
            "backend": "mock",
            "source": "simulated",
            "warning": "motore simulato: nessun modello reale caricato",
        }

    async def stop(self, *, force: bool = False) -> None:
        self._stopped.set()
        self._started = False

    async def health(self) -> dict[str, Any]:
        return {"engine": "mock", "started": self._started, "simulated": True}

    async def metrics(self) -> dict[str, Any]:
        return dict(self._last)

    # -- generazione ---------------------------------------------------------
    def chat(
        self, messages: list[dict[str, Any]], params: dict[str, Any]
    ) -> AsyncIterator[Chunk]:
        return self._stream(messages, params)

    async def _stream(
        self, messages: list[dict[str, Any]], params: dict[str, Any]
    ) -> AsyncIterator[Chunk]:
        if not self._started:
            await self.start()
        delay = _mock_delay()
        max_tokens = int(params.get("max_tokens") or params.get("max_new_tokens") or 96)
        max_tokens = max(1, min(max_tokens, 256))
        prompt = "\n".join(str(m.get("content", "")) for m in messages)
        seed = hashlib.sha256(
            (prompt + str(params.get("seed", ""))).encode("utf-8")
        ).hexdigest()
        counter = int(seed[:8], 16)
        text = _compose_answer(messages)

        started = time.perf_counter()
        first_token_at: float | None = None
        emitted = 0
        words = text.split(" ")
        pending: list[str] = []
        for word in words:
            if self._stopped.is_set() or emitted >= max_tokens:
                break
            pending.append(word)
            emitted += 1
            if len(pending) >= 2 or emitted == len(words):
                piece = " ".join(pending) + (" " if emitted < len(words) else "")
                pending = []
                if first_token_at is None:
                    first_token_at = time.perf_counter()
                await asyncio.sleep(delay)
                yield Chunk(text=piece)
        elapsed = max(time.perf_counter() - started, 1e-6)
        ttft_ms = round(((first_token_at or started) - started) * 1000, 1)
        tok_s = round(emitted / elapsed, 1)
        per_node = {
            node_id: {
                "tok_s": round(speed * 0.5, 1),
                "ttft_ms": ttft_ms,
                "source": "simulated",
            }
            for node_id, speed in self._stage_tok_s.items()
        }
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
            "per_node": per_node,
            "source": "simulated",
            "seed": seed[:12],
            "counter": counter,
        }
        self._last = {
            "tok_s": tok_s,
            "ttft_ms": ttft_ms,
            "tokens": emitted,
            "source": "simulated",
        }
        yield Chunk(text="", done=True, usage=usage, timings=timings)


def _compose_answer(messages: list[dict[str, Any]]) -> str:
    """Risposta deterministica e chiaramente simulata, coerente col prompt."""
    last_user = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            last_user = str(message.get("content", "")).strip()
            break
    digest = hashlib.sha256(last_user.encode("utf-8")).hexdigest()
    start = int(digest[:6], 16) % max(1, len(_VOCAB) - 24)
    snippet = " ".join(_VOCAB[start : start + 24])
    return (
        "Risposta simulata dal motore di test MeshAI (nessun modello reale caricato). "
        f"Prompt ricevuto: «{last_user[:180]}». "
        f"Generazione deterministica di prova: {snippet}. "
        "Le misure di questo job sono marcate source=simulated."
    )


def _stage_speed(node_id: str, ctx: EngineJobContext) -> float:
    manifest = ctx.nodes.get(node_id)
    if manifest is not None and manifest.score_hint:
        return max(1.0, manifest.score_hint / 50.0)
    return 8.0
