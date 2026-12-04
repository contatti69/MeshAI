"""Planner: sceglie la topologia da modello, nodi e policy (cap. 6).

Regole implementate:
* **single** se il modello entra in un nodo (baseline sempre disponibile);
* **PP** (pipeline parallel) se non entra, dividendo i layer **per velocita'
  stimata** dei nodi, non per pari numero;
* stima memoria dichiarata: pesi + KV (formula corretta con GQA/MQA) + overhead;
* ogni nodo scartato lascia un motivo con `missing_gb` (`E_VRAM_INSUFFICIENT`);
* se un metadato GGUF manca il piano e' rifiutato (`E_MODEL_META_MISSING`),
  nessun valore inventato;
* quando un nodo non dichiara la memoria libera la stima e' «non dichiarata»
  (`E_CAPACITY_UNKNOWN`).

Il punteggio di velocita' viene da benchmark misurati se presenti, altrimenti da
un'euristica **dichiarata** (`speed_source="heuristic"`): mai spacciata per misura.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .errors import MeshError
from .models import (
    DiscardReason,
    ModelMeta,
    ModelRecord,
    NodeRecord,
    PlanDecision,
    PrivacyMode,
    StagePlan,
)

KV_DTYPE_BYTES = 2.0  # f16 di default (dichiarato nel piano; KV q8/q4 = 1.0/0.5)
MIN_STAGE_OVERHEAD_GB = 0.35
MAX_PP_STAGES = 4
MAX_COMBINATION_CANDIDATES = 6


@dataclass
class PlannerOptions:
    ctx: int = 8192
    margin: float = 0.15
    overhead_ratio: float = 0.08
    privacy: PrivacyMode = "lan"
    allow_pp: bool = True
    max_stages: int = MAX_PP_STAGES
    kv_dtype_bytes: float = KV_DTYPE_BYTES
    #: tok/s misurati per nodo (da tabella bench), usati come pesi reali
    measured_speed: dict[str, float] = field(default_factory=dict)


@dataclass
class _Candidate:
    node: NodeRecord
    speed: float
    device: str
    capacity_gb: float | None

    @property
    def node_id(self) -> str:
        return self.node.id

    @property
    def name(self) -> str:
        return self.node.name or self.node.id


# ---------------------------------------------------------------------------
# Stime memoria (formule dichiarate, cap. 6.3)
# ---------------------------------------------------------------------------
def kv_bytes(meta: ModelMeta, ctx: int, dtype_bytes: float = KV_DTYPE_BYTES) -> int:
    """`2 * n_layers * (n_kv_heads/n_heads) * hidden * ctx * dtype_bytes`."""
    if not meta.n_layers or not meta.hidden or not meta.n_heads:
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail="mancano n_layers/hidden/n_heads nei metadati GGUF",
        )
    if ctx <= 0:
        raise MeshError("E_VALIDATION", detail="ctx deve essere > 0")
    head_dim = meta.hidden / meta.n_heads
    n_kv_heads = meta.n_kv_heads or meta.n_heads
    return int(2 * meta.n_layers * n_kv_heads * head_dim * ctx * dtype_bytes)


def _weights_gb(model: ModelRecord) -> float:
    if not model.bytes:
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail="dimensione del modello non dichiarata (file GGUF mancante?)",
        )
    return model.bytes / 1e9


def fixed_overhead_gb(weights_gb: float, ratio: float) -> float:
    return max(MIN_STAGE_OVERHEAD_GB, weights_gb * ratio)


def estimate_stage_gb(
    model: ModelRecord,
    meta: ModelMeta,
    layers: int,
    ctx: int,
    opts: PlannerOptions,
) -> dict[str, float]:
    """Stima dichiarata dei byte di uno stage: pesi + KV + overhead backend."""
    if meta.n_layers is None or meta.n_layers <= 0:
        raise MeshError("E_MODEL_META_MISSING", detail="n_layers non dichiarato")
    weights = _weights_gb(model) * (layers / meta.n_layers)
    kv = kv_bytes(meta, ctx, opts.kv_dtype_bytes) / 1e9 * (layers / meta.n_layers)
    overhead = fixed_overhead_gb(weights, opts.overhead_ratio)
    return {
        "weights_gb": round(weights, 3),
        "kv_gb": round(kv, 3),
        "overhead_gb": round(overhead, 3),
        "need_gb": round(weights + kv + overhead, 3),
    }


def node_capacity_gb(node: NodeRecord) -> tuple[float | None, str]:
    """Memoria libera utilizzabile e device preferito del nodo."""
    manifest = node.manifest
    if manifest is None:
        return None, "cpu"
    best_gpu = None
    best_free = 0.0
    for gpu in manifest.gpus:
        free = gpu.vram_free_gb
        if free is None:
            continue
        if free > best_free:
            best_gpu, best_free = gpu, free
    if best_gpu is not None and best_free > 0:
        return best_free, best_gpu.device or "cuda:0"
    ram_free = manifest.cpu.ram_free_gb
    if ram_free is not None:
        return ram_free, "cpu"
    return None, "cpu"


def estimate_fit(
    model: ModelRecord, node: NodeRecord, opts: PlannerOptions
) -> dict:
    """Verdetto memoria per nodo: fits / does_not_fit / unknown, con motivo."""
    capacity, device = node_capacity_gb(node)
    result: dict = {
        "node_id": node.id,
        "node_name": node.name or node.id,
        "device": device,
        "capacity_gb": round(capacity, 3) if capacity is not None else None,
        "need_gb": None,
        "missing_gb": None,
        "verdict": "unknown",
        "source": "estimate",
        "code": None,
        "reason": None,
    }
    try:
        stage = estimate_stage_gb(model, model.meta, model.meta.n_layers or 0, opts.ctx, opts)
    except MeshError as exc:
        result["code"] = exc.code
        result["reason"] = exc.message()
        return result
    result["need_gb"] = stage["need_gb"]
    result["weights_gb"] = stage["weights_gb"]
    result["kv_gb"] = stage["kv_gb"]
    result["overhead_gb"] = stage["overhead_gb"]
    if capacity is None:
        result["code"] = "E_CAPACITY_UNKNOWN"
        result["reason"] = "memoria libera del nodo non dichiarata"
        return result
    usable = capacity * (1.0 - opts.margin)
    result["usable_gb"] = round(usable, 3)
    if stage["need_gb"] <= usable:
        result["verdict"] = "fits"
    else:
        result["verdict"] = "does_not_fit"
        result["missing_gb"] = round(stage["need_gb"] - usable, 3)
        result["code"] = "E_VRAM_INSUFFICIENT"
        result["reason"] = (
            f"mancano {result['missing_gb']} GB (servono {stage['need_gb']} GB, "
            f"disponibili {round(usable, 2)} GB con margine {int(opts.margin * 100)}%)"
        )
    return result


def split_layers(total_layers: int, weights: list[float], min_layers: int = 1) -> list[int] | None:
    """Divide i layer in proporzione ai pesi, garantendo `min_layers` per stage."""
    count = len(weights)
    if count == 0 or total_layers < count * min_layers:
        return None
    total_weight = sum(weights)
    if total_weight <= 0:
        return None
    quotas = [max(min_layers, int(total_layers * weight / total_weight)) for weight in weights]
    assigned = sum(quotas)
    # distribuisci i layer residui ai nodi con il resto maggiore
    remainders = sorted(
        range(count),
        key=lambda index: (total_layers * weights[index] / total_weight) - quotas[index],
        reverse=True,
    )
    index = 0
    while assigned < total_layers:
        quotas[remainders[index % count]] += 1
        assigned += 1
        index += 1
    while assigned > total_layers:
        # togli dai nodi con piu' layer (mai sotto il minimo)
        removable = [i for i in range(count) if quotas[i] > min_layers]
        if not removable:
            return None
        target = max(removable, key=lambda i: quotas[i])
        quotas[target] -= 1
        assigned -= 1
    return quotas


def _candidates(nodes: list[NodeRecord], opts: PlannerOptions) -> tuple[list[_Candidate], list[DiscardReason]]:
    """Filtra i nodi utilizzabili e calcola velocita' e capacita'."""
    discarded: list[DiscardReason] = []
    usable: list[NodeRecord] = []
    for node in nodes:
        if opts.privacy == "local" and not node.is_local:
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_PRIVACY_LOCAL",
                              message="privacy del job 'local': solo il nodo dell'hub e' ammesso")
            )
            continue
        if node.status == "revoked":
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_NODE_NOT_FOUND",
                              message="nodo revocato dall'hub")
            )
            continue
        if node.status == "pending":
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_NODE_NOT_APPROVED",
                              message="nodo in attesa di approvazione: non riceve job")
            )
            continue
        if node.status != "online":
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_NODE_OFFLINE",
                              message="nodo offline (heartbeat scaduto)")
            )
            continue
        if node.sovereignty == "closed":
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_SOVEREIGNTY",
                              message="nodo chiuso dal proprietario: non accetta job")
            )
            continue
        usable.append(node)

    # build del motore omogenea: si usa la build piu' diffusa, il resto e' scartato
    builds = [
        node.manifest.engine.build_id
        for node in usable
        if node.manifest is not None and node.manifest.engine.build_id
    ]
    reference_build = max(set(builds), key=builds.count) if builds else None
    filtered: list[NodeRecord] = []
    for node in usable:
        build = node.manifest.engine.build_id if node.manifest else None
        if reference_build and build and build != reference_build:
            discarded.append(
                DiscardReason(node_id=node.id, node_name=node.name, code="E_BUILD_MISMATCH",
                              message=f"build del motore diversa ({build} != {reference_build})")
            )
            continue
        filtered.append(node)

    measured = opts.measured_speed
    candidates: list[_Candidate] = []
    for node in filtered:
        capacity, device = node_capacity_gb(node)
        if node.id in measured and measured[node.id] > 0:
            speed = measured[node.id]
        elif node.manifest is not None and node.manifest.score_hint:
            speed = node.manifest.score_hint
        else:
            speed = 1.0
        candidates.append(_Candidate(node=node, speed=speed, device=device, capacity_gb=capacity))
    candidates.sort(key=lambda candidate: candidate.speed, reverse=True)
    return candidates, discarded


def _speed_source(candidates: list[_Candidate], measured: dict[str, float]) -> str:
    return "measured" if any(c.node_id in measured for c in candidates) else "heuristic"


def _stage_time(layers: int, speed: float) -> float:
    return layers / max(speed, 1e-6)


def plan(
    model: ModelRecord,
    nodes: list[NodeRecord],
    opts: PlannerOptions | None = None,
) -> PlanDecision:
    """Calcola il piano migliore e, se nessuno e' valido, i motivi per nodo."""
    opts = opts or PlannerOptions()
    decision = PlanDecision(ok=False, model_id=model.id, ctx=opts.ctx)
    if not model.meta.n_layers or not model.meta.hidden:
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail="il modello non ha metadati sufficienti per la stima della memoria",
        )
    candidates, discarded = _candidates(nodes, opts)
    decision.discarded.extend(discarded)
    decision.speed_source = _speed_source(candidates, opts.measured_speed)
    if not candidates:
        decision.explanation.append("nessun nodo utilizzabile per questo job")
        return decision

    total_layers = model.meta.n_layers
    weights_gb = _weights_gb(model)
    # -- 1) single-node ------------------------------------------------------
    best_single: tuple[float, _Candidate, dict] | None = None
    for candidate in candidates:
        try:
            stage = estimate_stage_gb(model, model.meta, total_layers, opts.ctx, opts)
        except MeshError as exc:  # pragma: no cover - gia' validato sopra
            decision.discarded.append(
                DiscardReason(node_id=candidate.node_id, code=exc.code, message=exc.message())
            )
            continue
        if candidate.capacity_gb is None:
            decision.discarded.append(
                DiscardReason(
                    node_id=candidate.node_id,
                    node_name=candidate.name,
                    code="E_CAPACITY_UNKNOWN",
                    message="memoria libera non dichiarata dal nodo",
                )
            )
            continue
        usable = candidate.capacity_gb * (1.0 - opts.margin)
        if stage["need_gb"] <= usable:
            expected = _stage_time(total_layers, candidate.speed)
            if best_single is None or expected < best_single[0]:
                best_single = (expected, candidate, stage)
        else:
            missing = round(stage["need_gb"] - usable, 3)
            decision.discarded.append(
                DiscardReason(
                    node_id=candidate.node_id,
                    node_name=candidate.name,
                    code="E_VRAM_INSUFFICIENT",
                    message=(
                        f"mancano {missing} GB (servono {stage['need_gb']} GB, "
                        f"disponibili {round(usable, 2)} GB)"
                    ),
                    missing_gb=missing,
                )
            )

    pp_plan = _best_pp_plan(model, candidates, opts, decision) if opts.allow_pp else None

    if best_single is not None:
        expected, candidate, stage = best_single
        decision.ok = True
        decision.strategy = "single"
        decision.baseline_node = candidate.node_id
        decision.baseline_time_s = round(expected, 3)
        decision.expected_time_s = round(expected, 3)
        decision.stages = [
            StagePlan(
                index=0,
                node_id=candidate.node_id,
                node_name=candidate.name,
                device=candidate.device,
                layers_from=0,
                layers_to=total_layers,
                expected_vram_gb=stage["need_gb"] if candidate.device != "cpu" else None,
                expected_ram_gb=stage["need_gb"] if candidate.device == "cpu" else None,
                network_rtt_ms=candidate.node.rtt_ms,
                local=candidate.node.is_local,
            )
        ]
        decision.explanation.append(
            f"il modello entra in un solo nodo ({candidate.name}): topologia single, "
            "baseline sempre disponibile"
        )
        if pp_plan is not None:
            decision.warnings.append(
                "esiste anche un piano PP valido: usa 'meshai bench' per confrontare "
                "distribuito vs single (nessun guadagno dichiarato senza misura)"
            )
        decision.score = round(expected, 3)
        return decision

    if pp_plan is not None:
        return pp_plan

    decision.strategy = "none"
    decision.explanation.append(
        "nessuna topologia valida: aumenta la memoria disponibile, riduci il contesto "
        "oppure aggiungi un nodo"
    )
    decision.warnings.append(
        f"il modello pesa {round(weights_gb, 2)} GB: verifica la stima con "
        "'meshai plan --model <id>' per i motivi per nodo"
    )
    return decision


def _best_pp_plan(
    model: ModelRecord,
    candidates: list[_Candidate],
    opts: PlannerOptions,
    decision: PlanDecision,
) -> PlanDecision | None:
    """Prova le combinazioni di nodi (2..max_stages) e sceglie il piano PP migliore."""
    total_layers = model.meta.n_layers or 0
    pool = candidates[:MAX_COMBINATION_CANDIDATES]
    best: tuple[float, PlanDecision] | None = None
    failures: dict[str, DiscardReason] = {}
    for size in range(2, min(opts.max_stages, len(pool)) + 1):
        for combo in itertools.combinations(pool, size):
            split = split_layers(total_layers, [candidate.speed for candidate in combo])
            if split is None:
                continue
            stages: list[StagePlan] = []
            ok = True
            expected_time = 0.0
            cursor = 0
            for candidate, layers in zip(combo, split):
                try:
                    stage_estimate = estimate_stage_gb(
                        model, model.meta, layers, opts.ctx, opts
                    )
                except MeshError:  # pragma: no cover
                    ok = False
                    break
                if candidate.capacity_gb is None:
                    failures.setdefault(
                        candidate.node_id,
                        DiscardReason(
                            node_id=candidate.node_id,
                            node_name=candidate.name,
                            code="E_CAPACITY_UNKNOWN",
                            message="memoria libera non dichiarata: PP non ammesso",
                        ),
                    )
                    ok = False
                    continue
                usable = candidate.capacity_gb * (1.0 - opts.margin)
                if stage_estimate["need_gb"] > usable:
                    missing = round(stage_estimate["need_gb"] - usable, 3)
                    failures.setdefault(
                        candidate.node_id,
                        DiscardReason(
                            node_id=candidate.node_id,
                            node_name=candidate.name,
                            code="E_VRAM_INSUFFICIENT",
                            message=(
                                f"stage di {layers} layer non entra: mancano {missing} GB "
                                f"(servono {stage_estimate['need_gb']} GB, "
                                f"disponibili {round(usable, 2)} GB)"
                            ),
                            missing_gb=missing,
                        ),
                    )
                    ok = False
                    continue
                stages.append(
                    StagePlan(
                        index=cursor,
                        node_id=candidate.node_id,
                        node_name=candidate.name,
                        device=candidate.device,
                        layers_from=sum(split[:cursor]),
                        layers_to=sum(split[:cursor]) + layers,
                        expected_vram_gb=stage_estimate["need_gb"]
                        if candidate.device != "cpu"
                        else None,
                        expected_ram_gb=stage_estimate["need_gb"]
                        if candidate.device == "cpu"
                        else None,
                        network_rtt_ms=candidate.node.rtt_ms,
                        local=candidate.node.is_local,
                    )
                )
                expected_time += _stage_time(layers, candidate.speed)
                cursor += 1
            if not ok or len(stages) < 2:
                continue
            plan_decision = PlanDecision(
                ok=True,
                strategy="pp",
                model_id=model.id,
                ctx=opts.ctx,
                stages=stages,
                expected_time_s=round(expected_time, 3),
                baseline_time_s=None,
                speed_source=decision.speed_source,
                score=round(expected_time, 3),
                explanation=[
                    f"pipeline parallel su {len(stages)} nodi: "
                    + ", ".join(f"{s.node_name} layer {s.layers_from}-{s.layers_to - 1}" for s in stages),
                    "i layer sono divisi per velocita' stimata dei nodi, non in parti uguali",
                ],
            )
            unknown_rtt = [s.node_id for s in stages if s.network_rtt_ms is None]
            if unknown_rtt:
                plan_decision.warnings.append(
                    "RTT di rete non misurato: la stima del tempo non include il costo dei confini di stage"
                )
            if best is None or expected_time < best[0]:
                best = (expected_time, plan_decision)
    if best is None:
        for reason in failures.values():
            decision.discarded.append(reason)
        return None
    plan_decision = best[1]
    # baseline single (se esiste un singolo nodo che entra, anche se non scelto)
    plan_decision.warnings.append(
        "stima PP euristica: il guadagno reale va misurato con 'meshai bench' (nessun numero promesso)"
    )
    return plan_decision
