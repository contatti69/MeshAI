"""Backend `llamacpp`: launcher hub + data plane RPC verso i nodi (cap. 9.2).

L'hub avvia `llama-server` con i nodi RPC gia' pronti (avviati dall'agente nodo);
i pesi vengono streamati ai nodi dal backend, che tokenizza e orchestra. L'hub
inoltra la richiesta e rimanda i token in streaming SSE al client.

Nota onesta: i comandi qui costruiti seguono la documentazione di llama.cpp, ma la
**spike M2 su hardware reale non e' stata eseguita** in questo ambiente. Il
backend e' quindi "orchestrazione pronta, non verificata su macchine reali"; la
matrice in docs/TESTING.md lo dichiara, e senza engine pack installato il job
fallisce con `E_BACKEND_UNAVAILABLE` (nessun risultato finto).
"""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from ..config import Config, effective_engine_dir
from ..errors import MeshError
from ..models import EngineInfo, PlanDecision
from ..paths import Paths
from ..platform import spawn_kwargs, terminate_process_tree
from .base import Chunk, EngineJobContext, EngineSession
from .packs import installed_packs


def choose_free_port(host: str = "127.0.0.1") -> int:
    """Trova una porta libera su loopback per `llama-server`."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def build_hub_command(
    server_binary: Path,
    model_path: Path,
    *,
    ctx: int,
    port: int,
    rpc_endpoints: list[str] | None = None,
    tensor_split: list[float] | None = None,
    n_gpu_layers: int = 999,
) -> list[str]:
    """Comando di `llama-server` per un job (ordine argomenti stabile e testabile)."""
    command = [
        str(server_binary),
        "--model", str(model_path),
        "--ctx-size", str(int(ctx)),
        "--n-gpu-layers", str(int(n_gpu_layers)),
        "--host", "127.0.0.1",
        "--port", str(int(port)),
        "--parallel", "1",
        "--metrics",
    ]
    if rpc_endpoints:
        command.extend(["--rpc", ",".join(rpc_endpoints)])
    if tensor_split:
        command.extend(["--tensor-split", ",".join(f"{fraction:.4f}" for fraction in tensor_split)])
    return command


def tensor_split_for_plan(plan: PlanDecision) -> list[float]:
    """Frazioni per `--tensor-split`: stage remoti per layer, hub per il resto.

    L'ordine dei device e' quello del backend (nodi RPC, poi hub); va confermato
    con la build pinnata nella spike M2. La somma e' sempre 1.0.
    """
    total = sum(stage.layer_count for stage in plan.stages) or 1
    fractions: list[float] = []
    local_share = 0.0
    for stage in plan.stages:
        share = stage.layer_count / total
        if stage.local:
            local_share += share
        else:
            fractions.append(round(share, 4))
    if local_share > 0:
        fractions.append(round(local_share, 4))
    if not fractions:
        return []
    # normalizza per compensare gli arrotondamenti
    missing = round(1.0 - sum(fractions), 4)
    if missing:
        fractions[-1] = round(fractions[-1] + missing, 4)
    return fractions


class LlamaCppEngine:
    """Adapter del motore llama.cpp (RPC cross-platform)."""

    id = "llamacpp"

    def __init__(self, config: Config, paths: Paths, engine_info: EngineInfo | None = None) -> None:
        self.config = config
        self.paths = paths
        if engine_info is None:
            from .packs import detect_engine

            engine_info = detect_engine(config, "llamacpp")
        self.engine_info = engine_info

    # -- rilevamento ---------------------------------------------------------
    def detect(self) -> EngineInfo:
        return self.engine_info

    def server_binary(self) -> Path:
        engine_dir = effective_engine_dir(self.config, self.paths)
        for pack in installed_packs(engine_dir):
            raw = pack.get("llama_server")
            if raw:
                return Path(raw)
        raise MeshError(
            "E_BACKEND_UNAVAILABLE",
            detail=(
                "llama-server non trovato: installa un engine pack verificato "
                f"in {engine_dir} (vedi docs/INSTALL_*.md)"
            ),
        )

    def create_session(self, ctx: EngineJobContext) -> "LlamaCppSession":
        return LlamaCppSession(
            ctx,
            server_binary=self.server_binary(),
            load_timeout_s=self.config.engine.load_timeout_s,
            infer_timeout_s=self.config.engine.infer_timeout_s,
        )


class LlamaCppSession:
    """Un job distribuito: un processo `llama-server` sull'hub, nodi RPC gia' pronti."""

    engine_id = "llamacpp"

    def __init__(
        self,
        ctx: EngineJobContext,
        *,
        server_binary: Path,
        load_timeout_s: int = 240,
        infer_timeout_s: int = 600,
    ) -> None:
        self.ctx = ctx
        self.server_binary = server_binary
        self.load_timeout_s = load_timeout_s
        self.infer_timeout_s = infer_timeout_s
        self.port: int | None = None
        self.process: subprocess.Popen | None = None
        self.log_path: Path = ctx.logs_dir / f"llama-{ctx.job_id}.log"
        self._last_timings: dict[str, Any] = {}
        self._started = False
        self._stopped = False

    # -- avvio ---------------------------------------------------------------
    async def start(self) -> dict[str, Any]:
        if self.ctx.model_path is None or not self.ctx.model_path.is_file():
            raise MeshError(
                "E_MODEL_FILE_MISSING",
                detail=f"file GGUF non trovato: {self.ctx.model_path}",
            )
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.port is None:
            self.port = choose_free_port()
        rpc_endpoints = [
            self.ctx.rpc_endpoints[stage.node_id]
            for stage in self.ctx.plan.stages
            if not stage.local and stage.node_id in self.ctx.rpc_endpoints
        ]
        if len(rpc_endpoints) != len([s for s in self.ctx.plan.stages if not s.local]):
            raise MeshError(
                "E_BACKEND_UNAVAILABLE",
                detail="mancano gli endpoint RPC dei nodi del piano: prepare incompleta",
            )
        command = build_hub_command(
            self.server_binary,
            self.ctx.model_path,
            ctx=self.ctx.ctx,
            port=self.port,
            rpc_endpoints=rpc_endpoints,
            tensor_split=tensor_split_for_plan(self.ctx.plan) if rpc_endpoints else None,
        )
        started_at = time.monotonic()
        log_handle = self.log_path.open("ab")
        try:
            self.process = subprocess.Popen(
                command,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                **spawn_kwargs(),
            )
        except OSError as exc:
            log_handle.close()
            raise MeshError(
                "E_BACKEND_UNAVAILABLE", detail=f"avvio llama-server fallito: {exc}"
            ) from exc
        ready = await self._wait_ready(started_at)
        self._started = True
        return {
            "ready": True,
            "port": self.port,
            "pid": self.process.pid,
            "load_ms": ready["load_ms"],
            "rpc_endpoints": rpc_endpoints,
            "n_gpu_layers": 999,
            "tensor_split": tensor_split_for_plan(self.ctx.plan),
            "command": command[:1] + ["..."] + command[-4:],
            "backend": "llamacpp",
            "source": "measured",
        }

    async def _wait_ready(self, started_at: float) -> dict[str, Any]:
        assert self.process is not None and self.port is not None
        deadline = time.monotonic() + self.load_timeout_s
        url = f"http://127.0.0.1:{self.port}/health"
        async with httpx.AsyncClient(timeout=3.0) as client:
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    raise MeshError(
                        "E_BACKEND_UNAVAILABLE",
                        detail=(
                            f"llama-server e' terminato durante il load "
                            f"(exit {self.process.returncode}): {_log_tail(self.log_path)}"
                        ),
                    )
                try:
                    response = await client.get(url)
                    if response.status_code == 200:
                        return {"load_ms": int((time.monotonic() - started_at) * 1000)}
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.25)
        raise MeshError(
            "E_TIMEOUT",
            detail=(
                f"llama-server non pronto entro {self.load_timeout_s}s: "
                f"{_log_tail(self.log_path)}"
            ),
        )

    # -- inferenza -----------------------------------------------------------
    def chat(
        self, messages: list[dict[str, Any]], params: dict[str, Any]
    ) -> AsyncIterator[Chunk]:
        return self._stream(messages, params)

    async def _stream(
        self, messages: list[dict[str, Any]], params: dict[str, Any]
    ) -> AsyncIterator[Chunk]:
        if not self._started or self.port is None:
            raise MeshError("E_JOB_STATE", detail="sessione llama.cpp non avviata")
        payload: dict[str, Any] = {
            "model": self.ctx.model.id,
            "messages": messages,
            "stream": True,
            "temperature": params.get("temperature", 0.7),
            "top_p": params.get("top_p", 0.95),
            "max_tokens": params.get("max_tokens", 512),
        }
        for key in ("seed", "stop", "presence_penalty", "frequency_penalty"):
            if key in params and params[key] is not None:
                payload[key] = params[key]
        url = f"http://127.0.0.1:{self.port}/v1/chat/completions"
        started = time.perf_counter()
        first_token_at: float | None = None
        tokens = 0
        prompt_tokens = 0
        timings: dict[str, Any] = {}
        usage: dict[str, Any] = {}
        try:
            async with httpx.AsyncClient(timeout=self.infer_timeout_s) as client:
                async with client.stream("POST", url, json=payload) as response:
                    if response.status_code != 200:
                        body = (await response.aread()).decode("utf-8", "replace")[:500]
                        raise MeshError(
                            "E_BACKEND_UNAVAILABLE",
                            detail=f"llama-server ha risposto {response.status_code}: {body}",
                        )
                    async for line in response.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        if not data:
                            continue
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        choices = chunk.get("choices") or []
                        delta = (choices[0].get("delta") or {}) if choices else {}
                        text = delta.get("content") or ""
                        if text:
                            if first_token_at is None:
                                first_token_at = time.perf_counter()
                            tokens += 1
                            yield Chunk(text=text)
                        if chunk.get("usage"):
                            usage = chunk["usage"]
                        if chunk.get("timings"):
                            timings = chunk["timings"]
        except MeshError:
            raise
        except httpx.HTTPError as exc:
            raise MeshError(
                "E_NODE_LOST", detail=f"streaming interrotto verso llama-server: {exc}"
            ) from exc
        elapsed = max(time.perf_counter() - started, 1e-6)
        ttft_ms = round(((first_token_at or started) - started) * 1000, 1)
        predicted = timings.get("predicted_per_second")
        tok_s = round(float(predicted), 1) if predicted else round(tokens / elapsed, 1)
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or tokens)
        measured = {
            "tok_s": tok_s,
            "ttft_ms": ttft_ms,
            "tpot_ms": round(1000 / tok_s, 2) if tok_s else None,
            "tokens": completion_tokens,
            "ms": round(elapsed * 1000, 1),
            "source": "measured",
            "per_node": {
                stage.node_id: {
                    "tok_s": None,
                    "reason": "llama-server non riporta tok/s per stage sul control plane",
                }
                for stage in self.ctx.plan.stages
            },
        }
        self._last_timings = measured
        final_usage = {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        }
        yield Chunk(text="", done=True, usage=final_usage, timings=measured)

    # -- teardown ------------------------------------------------------------
    async def stop(self, *, force: bool = False) -> None:
        self._stopped = True
        self._started = False
        if self.process is None:
            return
        terminate_process_tree(self.process.pid, force=force)
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:  # pragma: no cover
            terminate_process_tree(self.process.pid, force=True)
        self.process = None

    async def metrics(self) -> dict[str, Any]:
        return dict(self._last_timings)

    async def health(self) -> dict[str, Any]:
        return {
            "engine": "llamacpp",
            "started": self._started,
            "port": self.port,
            "pid": self.process.pid if self.process else None,
            "alive": bool(self.process and self.process.poll() is None),
        }


def _log_tail(path: Path, limit: int = 1200) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # pragma: no cover
        return "(log non disponibile)"
    return text[-limit:].strip()
