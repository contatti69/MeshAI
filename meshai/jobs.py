"""Job distribuiti: macchina a stati, prepare->ready->running, stop pulito (cap. 4.2/9).

Responsabilita':
* pianificare (planner) e persistere job e stage;
* preparare i nodi (porte RPC allocate dall'hub, `prepare` sul control plane);
* avviare/fermare il motore (llama.cpp o simulato) e liberare tutto;
* registrare eventi e misure con provenienza;
* gestire il **degrado dichiarato** quando un nodo sparisce;
* riconciliare lo stato al riavvio (nessun job "running" fantasma, nessun orfano).
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator

from .config import Config
from .db import Database, utcnow_iso
from .engine import EngineBackend, EngineJobContext, EngineSession, get_engine
from .engine.base import Chunk
from .errors import MeshError
from .metrics import MetricsCollector
from .models import (
    JobStageView,
    JobView,
    ModelRecord,
    PlanDecision,
    StagePlan,
)
from .paths import Paths
from .planner import PlannerOptions, plan as plan_topology
from .registry import NodeRegistry
from .report import build_report, write_report
from .transport import NodeClient, NodeEndpoint

_DEFAULT_PROMPT = "Rispondi in italiano in due frasi: cos'e' MeshAI?"
_ACTIVE_STATUSES = ("planned", "preparing", "ready", "running", "stopping")


@dataclass
class JobRuntime:
    job_id: str
    model: ModelRecord
    plan: PlanDecision
    ctx: int
    params: dict[str, Any]
    privacy: str
    session: EngineSession | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    error: MeshError | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    clients: dict[str, NodeClient] = field(default_factory=dict)
    rpc_endpoints: dict[str, str] = field(default_factory=dict)
    used_ports: set[int] = field(default_factory=set)
    total_tokens_in: int = 0
    total_tokens_out: int = 0
    started_monotonic: float = 0.0


class JobManager:
    def __init__(
        self,
        config: Config,
        paths: Paths,
        db: Database,
        registry: NodeRegistry,
        metrics: MetricsCollector,
        model_store,
        *,
        engine: EngineBackend | None = None,
        local_node_id: str | None = None,
    ) -> None:
        self.config = config
        self.paths = paths
        self.db = db
        self.registry = registry
        self.metrics = metrics
        self.model_store = model_store
        self.engine = engine or get_engine(config, paths)
        self.local_node_id = local_node_id
        self.engine_info = self.engine.detect()
        self._runtimes: dict[str, JobRuntime] = {}
        self._model_locks: dict[str, asyncio.Lock] = {}
        self._used_ports: set[int] = set()
        self._closed = False

    # ------------------------------------------------------------------ public
    def engine_available(self) -> bool:
        return bool(self.engine_info.available)

    def engine_snapshot(self) -> dict[str, Any]:
        return self.engine_info.model_dump()

    async def create_job(
        self,
        model_id: str,
        *,
        ctx: int | None = None,
        params: dict[str, Any] | None = None,
        privacy: str = "lan",
        autostart: bool = True,
    ) -> JobView:
        model = self.model_store.get(model_id)
        ctx_value = int(ctx or self.config.engine.ctx_default)
        meta = model.meta
        if meta.ctx_max and ctx_value > meta.ctx_max:
            raise MeshError(
                "E_VALIDATION",
                detail=(
                    f"ctx {ctx_value} oltre il massimo dichiarato dal modello "
                    f"({meta.ctx_max})"
                ),
            )
        if self.engine_info.id != "mock" and not self.model_store.file_ok(model):
            raise MeshError(
                "E_MODEL_FILE_MISSING",
                detail=(
                    f"il modello {model.id} non ha un file GGUF valido: "
                    "scaricalo o importalo dalla pagina Modelli"
                ),
            )
        job_params = dict(params or {})
        plan = plan_topology(
            model,
            self.registry.list_nodes(),
            PlannerOptions(
                ctx=ctx_value,
                margin=self.config.engine.margin_vram,
                overhead_ratio=self.config.engine.overhead_ratio,
                privacy=privacy,  # type: ignore[arg-type]
            ),
        )
        job_id = f"job-{uuid.uuid4().hex[:10]}"
        params_json = json.dumps(job_params, ensure_ascii=False)
        self.db.execute(
            "INSERT INTO jobs(id, model_id, strategy, topology_json, status, privacy, ctx, "
            "params_json, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                job_id,
                model.id,
                plan.strategy,
                plan.model_dump_json(),
                "planned",
                privacy,
                ctx_value,
                params_json,
                utcnow_iso(),
            ),
        )
        self._save_stages(job_id, plan.stages)
        self._add_job_event(job_id, "job_created", {"strategy": plan.strategy})
        runtime = JobRuntime(
            job_id=job_id,
            model=model,
            plan=plan,
            ctx=ctx_value,
            params=job_params,
            privacy=privacy,
        )
        self._runtimes[job_id] = runtime
        if not plan.ok:
            reasons = "; ".join(
                f"{item.node_id}: {item.message}" for item in plan.discarded[:6]
            )
            if not reasons:
                reasons = plan.explanation[0] if plan.explanation else "nessun nodo utilizzabile"
            error = MeshError(
                "E_PLAN_FAILED",
                detail=(
                    "Nessuna topologia valida per il modello e i nodi disponibili. "
                    f"Motivi: {reasons[:700]}"
                ),
            )
            self._fail(job_id, error)
            raise error
        if autostart:
            await self.start_job(job_id)
        return self.get(job_id)

    async def ensure_job(
        self,
        model_id: str,
        *,
        ctx: int | None = None,
        params: dict[str, Any] | None = None,
        privacy: str = "lan",
    ) -> JobView:
        """Restituisce un job running per il modello o ne crea uno (single-flight)."""
        model = self.model_store.get(model_id)
        ctx_value = int(ctx or self.config.engine.ctx_default)
        lock = self._model_locks.setdefault(model_id, asyncio.Lock())
        async with lock:
            for job in self.list_jobs(status="running", limit=100):
                if job.model_id == model_id and job.ctx == ctx_value:
                    return job
            return await self.create_job(
                model_id, ctx=ctx_value, params=params, privacy=privacy
            )

    async def start_job(self, job_id: str) -> JobView:
        runtime = self._runtimes.get(job_id)
        if runtime is None:
            raise MeshError(
                "E_JOB_STATE",
                detail="job non gestito da questo processo (riavvia l'hub o ricrea il job)",
            )
        async with runtime.lock:
            if runtime.session is not None and runtime.ready.is_set():
                return self.get(job_id)
            self._set_status(job_id, "preparing")
            try:
                await self._prepare_nodes(runtime)
                context = EngineJobContext(
                    job_id=job_id,
                    model=runtime.model,
                    plan=runtime.plan,
                    ctx=runtime.ctx,
                    params=runtime.params,
                    nodes=self._node_manifests(runtime.plan),
                    rpc_endpoints=dict(runtime.rpc_endpoints),
                    data_dir=self.paths.data_dir,
                    logs_dir=self.paths.logs_dir,
                    model_path=self.model_store.model_path(runtime.model),
                    load_timeout_s=self.config.engine.load_timeout_s,
                    infer_timeout_s=self.config.engine.infer_timeout_s,
                    local_node_id=self.local_node_id,
                )
                runtime.session = self.engine.create_session(context)
                info = await runtime.session.start()
                runtime.started_monotonic = time.monotonic()
                self._record_start_metrics(runtime, info)
                self.db.execute(
                    "UPDATE jobs SET started_at=?, strategy=? WHERE id=?",
                    (utcnow_iso(), runtime.plan.strategy, job_id),
                )
                self._set_status(job_id, "running")
                runtime.ready.set()
                self._add_job_event(
                    job_id,
                    "job_running",
                    {
                        "strategy": runtime.plan.strategy,
                        "stages": len(runtime.plan.stages),
                        "engine": self.engine_info.id,
                    },
                )
            except MeshError as exc:
                runtime.error = exc
                self._add_job_event(job_id, "job_error", {"code": exc.code})
                await self._teardown(runtime, force=True)
                self._fail(job_id, exc)
                raise
            except Exception as exc:  # pragma: no cover - difensivo
                error = MeshError("E_INTERNAL", detail=f"avvio job fallito: {exc}")
                runtime.error = error
                await self._teardown(runtime, force=True)
                self._fail(job_id, error)
                raise error from exc
        return self.get(job_id)

    async def stop_job(self, job_id: str, *, force: bool = False) -> JobView:
        runtime = self._runtimes.get(job_id)
        if runtime is None:
            job = self.get(job_id)
            if job.status in _ACTIVE_STATUSES:
                self._finish_db_job(job_id, "stopped")
            return self.get(job_id)
        async with runtime.lock:
            self._set_status(job_id, "stopping")
            try:
                await self._teardown(runtime, force=force)
            finally:
                runtime.session = None
                self._finish_db_job(job_id, "stopped")
                self._add_job_event(job_id, "job_stopped", {"force": force})
                self._write_report(job_id)
        return self.get(job_id)

    async def chat(
        self,
        job_id: str,
        messages: list[dict[str, Any]],
        params: dict[str, Any] | None = None,
    ) -> AsyncIterator[Chunk]:
        runtime = self._runtimes.get(job_id)
        if runtime is None:
            raise MeshError("E_JOB_NOT_FOUND")
        if runtime.error is not None:
            raise runtime.error
        if runtime.session is None or not runtime.ready.is_set():
            raise MeshError(
                "E_JOB_STATE", detail=f"job {job_id} non e' in esecuzione"
            )
        runtime.params = {**runtime.params, **(params or {})}
        usage: dict[str, Any] = {}
        timings: dict[str, Any] = {}
        emitted = 0
        async for chunk in runtime.session.chat(messages, runtime.params):
            if chunk.done:
                usage = chunk.usage or {}
                timings = chunk.timings or {}
            else:
                emitted += 1
            yield chunk
        self._record_generation_metrics(runtime, timings, usage, emitted)

    async def complete(
        self, job_id: str, messages: list[dict[str, Any]], params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        text_parts: list[str] = []
        final: Chunk | None = None
        async for chunk in self.chat(job_id, messages, params):
            if chunk.text:
                text_parts.append(chunk.text)
            if chunk.done:
                final = chunk
        return {
            "text": "".join(text_parts),
            "usage": (final.usage if final else {}) or {},
            "timings": (final.timings if final else {}) or {},
        }

    # -- lettura --------------------------------------------------------------
    def get(self, job_id: str) -> JobView:
        row = self.db.query_one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if row is None:
            raise MeshError("E_JOB_NOT_FOUND")
        return self._row_to_view(row)

    def list_jobs(self, *, status: str | None = None, limit: int = 50) -> list[JobView]:
        if status:
            rows = self.db.query(
                "SELECT * FROM jobs WHERE status=? ORDER BY created_at DESC LIMIT ?",
                (status, int(limit)),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (int(limit),)
            )
        return [self._row_to_view(row) for row in rows]

    def job_events(self, job_id: str) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM job_events WHERE job_id=? ORDER BY id", (job_id,)
        )
        return [
            {
                "id": row["id"],
                "at": row["at"],
                "kind": row["kind"],
                "payload": json.loads(row["payload_json"] or "{}"),
            }
            for row in rows
        ]

    def active_jobs(self) -> list[JobView]:
        rows = self.db.query(
            "SELECT * FROM jobs WHERE status IN ('planned','preparing','ready','running','stopping')"
        )
        return [self._row_to_view(row) for row in rows]

    # -- resilienza -----------------------------------------------------------
    async def handle_node_lost(self, node_id: str) -> list[str]:
        """Degrado dichiarato: PP->single se possibile, altrimenti job fallito."""
        affected: list[str] = []
        for runtime in list(self._runtimes.values()):
            if node_id not in runtime.plan.node_ids():
                continue
            if runtime.session is None:
                continue
            affected.append(runtime.job_id)
            reason = f"nodo {node_id} perso durante il job"
            remaining = [
                node for node in self.registry.usable_nodes() if node.id != node_id
            ]
            replacement: PlanDecision | None = None
            if remaining:
                candidate = plan_topology(
                    runtime.model,
                    remaining,
                    PlannerOptions(
                        ctx=runtime.ctx,
                        margin=self.config.engine.margin_vram,
                        overhead_ratio=self.config.engine.overhead_ratio,
                        privacy=runtime.privacy,  # type: ignore[arg-type]
                    ),
                )
                # ripianificazione dichiarata: qualunque topologia valida senza il nodo perso
                if candidate.ok and node_id not in candidate.node_ids():
                    replacement = candidate
            if replacement is not None:
                await self._degrade(runtime, replacement, reason)
            else:
                await self._fail_runtime(
                    runtime,
                    MeshError(
                        "E_NODE_LOST",
                        detail=(
                            f"{reason} e il modello non entra in un solo nodo rimasto: "
                            "job interrotto (nessuna risposta parziale)"
                        ),
                    ),
                )
        return affected

    async def _degrade(self, runtime: JobRuntime, new_plan: PlanDecision, reason: str) -> None:
        async with runtime.lock:
            await self._teardown(runtime, force=True)
            runtime.plan = new_plan
            runtime.error = None
            runtime.ready.clear()
            self.db.execute(
                "UPDATE jobs SET strategy=?, topology_json=?, degraded=1, "
                "degradation_reason=?, status='preparing' WHERE id=?",
                (
                    new_plan.strategy,
                    new_plan.model_dump_json(),
                    (
                        f"{reason}: ripianificazione a {new_plan.strategy} "
                        f"con {len(new_plan.stages)} stage "
                        f"({', '.join(stage.node_id for stage in new_plan.stages)})"
                    ),
                    runtime.job_id,
                ),
            )
            self._save_stages(runtime.job_id, new_plan.stages)
            self._add_job_event(
                runtime.job_id,
                "job_degraded",
                {"reason": reason, "strategy": new_plan.strategy},
            )
            try:
                await self._prepare_nodes(runtime)
                context = EngineJobContext(
                    job_id=runtime.job_id,
                    model=runtime.model,
                    plan=runtime.plan,
                    ctx=runtime.ctx,
                    params=runtime.params,
                    nodes=self._node_manifests(runtime.plan),
                    rpc_endpoints=dict(runtime.rpc_endpoints),
                    data_dir=self.paths.data_dir,
                    logs_dir=self.paths.logs_dir,
                    model_path=self.model_store.model_path(runtime.model),
                    load_timeout_s=self.config.engine.load_timeout_s,
                    infer_timeout_s=self.config.engine.infer_timeout_s,
                    local_node_id=self.local_node_id,
                )
                runtime.session = self.engine.create_session(context)
                await runtime.session.start()
                runtime.started_monotonic = time.monotonic()
                self._set_status(runtime.job_id, "running")
                runtime.ready.set()
            except MeshError as exc:
                await self._fail_runtime(runtime, exc)

    async def _fail_runtime(self, runtime: JobRuntime, error: MeshError) -> None:
        runtime.error = error
        await self._teardown(runtime, force=True)
        self._fail(runtime.job_id, error)

    async def shutdown(self) -> None:
        """Stop pulito di tutti i job all'uscita (lease/porte libere)."""
        self._closed = True
        for runtime in list(self._runtimes.values()):
            if runtime.session is not None:
                async with runtime.lock:
                    try:
                        await self._teardown(runtime, force=False)
                    except Exception:  # pragma: no cover - best effort
                        pass
            self._finish_db_job(runtime.job_id, "stopped", only_if_active=True)

    def reconcile_startup(self) -> int:
        """Job rimasti attivi da un processo morto -> failed con motivo."""
        rows = self.db.query(
            "SELECT id FROM jobs WHERE status IN ('planned','preparing','ready','running','stopping')"
        )
        for row in rows:
            self.db.execute(
                "UPDATE jobs SET status='failed', ended_at=?, error_code='E_INTERNAL', "
                "error_msg=? WHERE id=?",
                (
                    utcnow_iso(),
                    "processo interrotto dal riavvio di MeshAI (job riconciliato)",
                    row["id"],
                ),
            )
            self._add_job_event(
                row["id"], "job_reconciled", {"reason": "riavvio hub"}
            )
        self.db.execute("UPDATE reservations SET status='released' WHERE status='held'")
        return len(rows)

    async def bench(
        self, model_id: str, *, repeat: int = 1, prompt: str = _DEFAULT_PROMPT
    ) -> dict[str, Any]:
        """Bench ripetibile: misura tok/s e TTFT su prompt e seed fissi."""
        repeat = max(1, min(int(repeat), 10))
        job = await self.create_job(
            model_id,
            params={"max_tokens": 64, "seed": 42, "bench": True},
            privacy="lan",
        )
        tok_values: list[float] = []
        ttft_values: list[float] = []
        try:
            for _ in range(repeat):
                result = await self.complete(
                    job.id,
                    [{"role": "user", "content": prompt}],
                    {"max_tokens": 64, "seed": 42, "temperature": 0.0},
                )
                timings = result["timings"]
                if timings.get("tok_s") is not None:
                    tok_values.append(float(timings["tok_s"]))
                if timings.get("ttft_ms") is not None:
                    ttft_values.append(float(timings["ttft_ms"]))
        finally:
            await self.stop_job(job.id)
        tok_s = round(sum(tok_values) / len(tok_values), 2) if tok_values else None
        ttft_ms = round(sum(ttft_values) / len(ttft_values), 1) if ttft_values else None
        speedup = self.metrics.speedup_for(model_id, tok_s)
        bench = self.metrics.record_bench(
            model_id=model_id,
            strategy=job.strategy,
            nodes=job.plan.node_ids() if job.plan else [],
            tok_s=tok_s,
            ttft_ms=ttft_ms,
            speedup=speedup.get("value"),
            config={
                "repeat": repeat,
                "ctx": job.ctx,
                "prompt": prompt,
                "seed": 42,
                "engine": self.engine_info.id,
            },
        )
        self.db.add_event(
            "bench_completed",
            {"model_id": model_id, "strategy": job.strategy, "tok_s": tok_s},
        )
        return {
            "bench": bench.model_dump(),
            "speedup": speedup,
            "samples": {"tok_s": tok_values, "ttft_ms": ttft_values},
            "simulated": self.engine_info.id == "mock",
        }

    # -- interni: nodi --------------------------------------------------------
    async def _prepare_nodes(self, runtime: JobRuntime) -> None:
        runtime.rpc_endpoints.clear()
        runtime.clients.clear()
        for stage in runtime.plan.stages:
            if stage.local:
                self._update_stage(runtime.job_id, stage.index, status="ready", ready_ms=0)
                continue
            node = self.registry.get(stage.node_id)
            endpoint: NodeEndpoint = self.registry.endpoint_for(node)
            port = self._allocate_port()
            stage.rpc_port = port
            runtime.used_ports.add(port)
            client = NodeClient(endpoint)
            runtime.clients[stage.node_id] = client
            payload = {
                "job_id": runtime.job_id,
                "stage": stage.index,
                "device": stage.device,
                "port": port,
                "lease_s": 300,
                "ctx": runtime.ctx,
                "model": {
                    "id": runtime.model.id,
                    "sha256": runtime.model.sha256,
                    "bytes": runtime.model.bytes,
                    "name": runtime.model.name,
                },
                "layers_from": stage.layers_from,
                "layers_to": stage.layers_to,
            }
            try:
                result = await client.prepare(
                    payload, timeout=float(self.config.network.prepare_timeout_s)
                )
            except MeshError:
                self._update_stage(runtime.job_id, stage.index, status="failed")
                raise
            runtime.rpc_endpoints[stage.node_id] = f"{endpoint.host}:{port}"
            self._update_stage(
                runtime.job_id,
                stage.index,
                status="ready",
                ready_ms=result.get("ready_ms"),
                load_ms=result.get("load_ms"),
            )
            self._reserve(
                node_id=stage.node_id,
                job_id=runtime.job_id,
                vram_gb=stage.expected_vram_gb,
                lease_s=3600,
            )
            self._add_job_event(
                runtime.job_id,
                "stage_ready",
                {"stage": stage.index, "node_id": stage.node_id, "port": port},
            )

    def _node_manifests(self, plan: PlanDecision) -> dict[str, Any]:
        manifests = {}
        for stage in plan.stages:
            try:
                manifests[stage.node_id] = self.registry.get(stage.node_id).manifest
            except MeshError:
                continue
        return {key: value for key, value in manifests.items() if value is not None}

    # -- interni: teardown ----------------------------------------------------
    async def _teardown(self, runtime: JobRuntime, *, force: bool) -> None:
        if runtime.session is not None:
            try:
                await runtime.session.stop(force=force)
            except Exception:  # pragma: no cover - best effort
                pass
            runtime.session = None
        for node_id, client in list(runtime.clients.items()):
            stage = runtime.plan.stage_for_node(node_id)
            if stage is None:
                continue
            try:
                await client.stop(runtime.job_id, force=force)
            except MeshError:
                pass
            try:
                await client.release(runtime.job_id)
            except MeshError:
                pass
        runtime.clients.clear()
        runtime.rpc_endpoints.clear()
        for port in runtime.used_ports:
            self._used_ports.discard(port)
        runtime.used_ports.clear()
        self.db.execute(
            "UPDATE reservations SET status='released' WHERE job_id=? AND status='held'",
            (runtime.job_id,),
        )
        runtime.ready.clear()

    def _allocate_port(self) -> int:
        for candidate in self.config.network.rpc_ports():
            if candidate in self._used_ports:
                continue
            self._used_ports.add(candidate)
            return candidate
        raise MeshError(
            "E_PORT_IN_USE",
            detail=(
                "nessuna porta RPC libera nell'intervallo configurato "
                f"{self.config.network.rpc_base_port}+{self.config.network.rpc_port_count}"
            ),
        )

    def _reserve(self, *, node_id: str, job_id: str, vram_gb: float | None, lease_s: int) -> None:
        from datetime import datetime, timedelta, timezone

        expires = (
            datetime.now(timezone.utc) + timedelta(seconds=lease_s)
        ).isoformat(timespec="seconds")
        self.db.execute(
            "INSERT INTO reservations(node_id, job_id, vram_gb, ram_gb, slots, "
            "expires_at, status) VALUES(?,?,?,?,1,?,'held')",
            (node_id, job_id, vram_gb, None, expires),
        )

    # -- interni: DB ----------------------------------------------------------
    def _save_stages(self, job_id: str, stages: list[StagePlan]) -> None:
        self.db.execute("DELETE FROM job_stages WHERE job_id=?", (job_id,))
        for stage in stages:
            self.db.execute(
                "INSERT INTO job_stages(job_id, stage, node_id, device, layers_from, "
                "layers_to, port, status, expected_vram_gb, node_local) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    job_id,
                    stage.index,
                    stage.node_id,
                    stage.device,
                    stage.layers_from,
                    stage.layers_to,
                    stage.rpc_port,
                    "pending",
                    stage.expected_vram_gb,
                    1 if stage.local else 0,
                ),
            )

    def _update_stage(
        self,
        job_id: str,
        stage_index: int,
        *,
        status: str,
        ready_ms: int | None = None,
        load_ms: int | None = None,
    ) -> None:
        sets = ["status=?"]
        params: list[Any] = [status]
        if ready_ms is not None:
            sets.append("ready_ms=?")
            params.append(int(ready_ms))
        if load_ms is not None:
            sets.append("load_ms=?")
            params.append(int(load_ms))
        params.extend([job_id, stage_index])
        self.db.execute(
            f"UPDATE job_stages SET {', '.join(sets)} WHERE job_id=? AND stage=?",
            params,
        )

    def _set_status(self, job_id: str, status: str) -> None:
        self.db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job_id))
        self._add_job_event(job_id, f"job_{status}")

    def _finish_db_job(self, job_id: str, status: str, *, only_if_active: bool = False) -> None:
        sql = "UPDATE jobs SET status=?, ended_at=? WHERE id=?"
        params: list[Any] = [status, utcnow_iso(), job_id]
        if only_if_active:
            sql = (
                "UPDATE jobs SET status=?, ended_at=? WHERE id=? AND status IN "
                "('planned','preparing','ready','running','stopping')"
            )
        self.db.execute(sql, params)

    def _fail(self, job_id: str, error: MeshError) -> None:
        self.db.execute(
            "UPDATE jobs SET status='failed', ended_at=?, error_code=?, error_msg=? WHERE id=?",
            (utcnow_iso(), error.code, error.message()[:500], job_id),
        )
        self._add_job_event(
            job_id, "job_failed", {"code": error.code, "detail": (error.detail or "")[:300]}
        )
        self._write_report(job_id)

    def _add_job_event(self, job_id: str, kind: str, payload: dict[str, Any] | None = None) -> None:
        self.db.execute(
            "INSERT INTO job_events(job_id, at, kind, payload_json) VALUES(?,?,?,?)",
            (job_id, utcnow_iso(), kind, json.dumps(payload or {}, ensure_ascii=False)),
        )

    def _record_start_metrics(self, runtime: JobRuntime, info: dict[str, Any]) -> None:
        source = info.get("source", "measured")
        load_ms = info.get("load_ms")
        self.metrics.record(
            job_id=runtime.job_id,
            node_id=self.local_node_id or "hub",
            metric="load_ms",
            value=load_ms,
            unit="ms",
            source=source,
        )
        for stage in runtime.plan.stages:
            stage_info = (info.get("stages") or {}).get(stage.node_id) or {}
            if stage.expected_vram_gb is not None:
                self.metrics.record(
                    job_id=runtime.job_id,
                    node_id=stage.node_id,
                    metric="vram_expected_gb",
                    value=stage.expected_vram_gb,
                    unit="GB",
                    source="estimate",
                )
            if stage_info.get("ready_ms") is not None:
                self.metrics.record(
                    job_id=runtime.job_id,
                    node_id=stage.node_id,
                    metric="stage_ready_ms",
                    value=float(stage_info["ready_ms"]),
                    unit="ms",
                    source=stage_info.get("source", source),
                )

    def _record_generation_metrics(
        self,
        runtime: JobRuntime,
        timings: dict[str, Any],
        usage: dict[str, Any],
        emitted: int,
    ) -> None:
        source = timings.get("source", "measured")
        for metric, unit in (
            ("tok_s", "tok/s"),
            ("ttft_ms", "ms"),
            ("tpot_ms", "ms"),
        ):
            value = timings.get(metric)
            self.metrics.record(
                job_id=runtime.job_id,
                node_id=self.local_node_id or "hub",
                metric=metric,
                value=float(value) if value is not None else None,
                unit=unit,
                source=source if value is not None else "unavailable",
            )
        tokens_out = int(usage.get("completion_tokens") or emitted)
        tokens_in = int(usage.get("prompt_tokens") or 0)
        runtime.total_tokens_in += tokens_in
        runtime.total_tokens_out += tokens_out
        for node_id, per_node in (timings.get("per_node") or {}).items():
            for metric in ("tok_s", "ttft_ms"):
                value = per_node.get(metric)
                self.metrics.record(
                    job_id=runtime.job_id,
                    node_id=node_id,
                    metric=metric,
                    value=float(value) if value is not None else None,
                    unit="tok/s" if metric == "tok_s" else "ms",
                    source=per_node.get("source", "unavailable"),
                )
        self.db.execute(
            "INSERT INTO usage(node_id, model_id, job_id, at, seconds, tokens_in, "
            "tokens_out, source) VALUES(?,?,?,?,?,?,?,?)",
            (
                self.local_node_id or "hub",
                runtime.model.id,
                runtime.job_id,
                utcnow_iso(),
                timings.get("ms", 0) / 1000 if timings.get("ms") else None,
                tokens_in,
                tokens_out,
                source,
            ),
        )

    def _write_report(self, job_id: str) -> None:
        try:
            job = self.get(job_id)
            report = build_report(self.db, job, metrics_summary=self.metrics.job_summary(job_id))
            write_report(self.paths.reports_dir, report, job_id=job_id)
        except Exception:  # pragma: no cover - il report non deve rompere il job
            pass

    def _row_to_view(self, row) -> JobView:
        stages: list[JobStageView] = []
        for stage_row in self.db.query(
            "SELECT * FROM job_stages WHERE job_id=? ORDER BY stage", (row["id"],)
        ):
            stages.append(
                JobStageView(
                    job_id=row["id"],
                    stage=stage_row["stage"],
                    node_id=stage_row["node_id"],
                    device=stage_row["device"] or "cpu",
                    layers_from=stage_row["layers_from"] or 0,
                    layers_to=stage_row["layers_to"] or 0,
                    port=stage_row["port"],
                    status=stage_row["status"],
                    expected_vram_gb=stage_row["expected_vram_gb"],
                    ready_ms=stage_row["ready_ms"],
                    load_ms=stage_row["load_ms"],
                    node_local=bool(stage_row["node_local"]),
                )
            )
        plan = None
        if row["topology_json"]:
            try:
                plan = PlanDecision.model_validate_json(row["topology_json"])
            except ValueError:  # pragma: no cover
                plan = None
        for stage in stages:
            node = next((n for n in self.registry.list_nodes() if n.id == stage.node_id), None)
            if node is not None:
                stage.node_name = node.name or node.id
        params: dict[str, Any] = {}
        try:
            params = json.loads(row["params_json"] or "{}")
        except ValueError:  # pragma: no cover
            params = {}
        return JobView(
            id=row["id"],
            model_id=row["model_id"],
            strategy=row["strategy"],
            status=row["status"],
            privacy=row["privacy"],
            ctx=row["ctx"] or 0,
            params=params,
            created_at=row["created_at"],
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            error_code=row["error_code"],
            error_msg=row["error_msg"],
            degraded=bool(row["degraded"]),
            degradation_reason=row["degradation_reason"],
            stages=stages,
            plan=plan,
        )
