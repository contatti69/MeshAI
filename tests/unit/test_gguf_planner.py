"""Test parser GGUF e planner (stime memoria, single/PP, motivi di scarto)."""

from __future__ import annotations

import pytest

from meshai.errors import MeshError
from meshai.gguf import parse_model_meta, quant_from_file_type, read_gguf_metadata, read_model_meta
from meshai.models import NodeRecord, PlanDecision
from meshai.planner import (
    PlannerOptions,
    estimate_fit,
    estimate_stage_gb,
    kv_bytes,
    node_capacity_gb,
    plan,
    split_layers,
)
from tests.support import build_gguf, make_manifest, make_model_record


def node(manifest, *, status: str = "online", local: bool = False, rtt: float | None = 2.0) -> NodeRecord:
    return NodeRecord(
        id=manifest.node_id,
        name=manifest.name,
        status=status,  # type: ignore[arg-type]
        sovereignty=manifest.sovereignty,
        manifest=manifest,
        is_local=local,
        rtt_ms=rtt,
    )


# ------------------------------------------------------------------- GGUF --
def test_lettura_metadati_gguf(tmp_path):
    path = build_gguf(tmp_path / "modello.gguf")
    metadata = read_gguf_metadata(path)
    assert metadata["general.architecture"] == "llama"
    assert metadata["llama.block_count"] == 32
    assert metadata["__gguf_version__"] == 3


def test_parse_model_meta(tmp_path):
    path = build_gguf(tmp_path / "m.gguf", n_layers=24, hidden=3072, n_heads=24, n_kv_heads=8)
    meta, size = read_model_meta(path)
    assert meta.n_layers == 24
    assert meta.hidden == 3072
    assert meta.n_heads == 24
    assert meta.n_kv_heads == 8
    assert meta.ctx_max == 8192
    assert meta.chat_template is True
    assert quant_from_file_type(meta.file_type) == "Q4_K_M"
    assert size and size > 0


def test_n_kv_heads_default(tmp_path):
    path = build_gguf(tmp_path / "m.gguf")
    metadata = read_gguf_metadata(path)
    metadata.pop("llama.attention.head_count_kv")
    meta = parse_model_meta(metadata)
    assert meta.n_kv_heads == meta.n_heads == 32


def test_metadati_mancanti_strict(tmp_path):
    path = build_gguf(tmp_path / "m.gguf", omit_layers=True)
    meta = parse_model_meta(read_gguf_metadata(path))
    assert meta.n_layers is None
    with pytest.raises(MeshError) as info:
        parse_model_meta(read_gguf_metadata(path), strict=True)
    assert info.value.code == "E_MODEL_META_MISSING"


def test_file_non_gguf_rifiutato(tmp_path):
    path = tmp_path / "finto.gguf"
    path.write_bytes(b"NOT-GGUF-1234")
    with pytest.raises(MeshError) as info:
        read_gguf_metadata(path)
    assert info.value.code == "E_MODEL_META_MISSING"


def test_file_troncato_rifiutato(tmp_path):
    path = build_gguf(tmp_path / "m.gguf")
    path.write_bytes(path.read_bytes()[:20])
    with pytest.raises(MeshError):
        read_gguf_metadata(path)


# ----------------------------------------------------------------- stime --
def test_kv_bytes_formula():
    model = make_model_record()
    expected = 2 * 32 * 8 * (4096 / 32) * 8192 * 2
    assert kv_bytes(model.meta, 8192) == int(expected) == 1_073_741_824


def test_kv_ctx_invalid():
    model = make_model_record()
    with pytest.raises(MeshError) as info:
        kv_bytes(model.meta, 0)
    assert info.value.code == "E_VALIDATION"


def test_metadati_incompleti_non_stimano():
    model = make_model_record()
    model.meta.n_layers = None
    with pytest.raises(MeshError) as info:
        kv_bytes(model.meta, 4096)
    assert info.value.code == "E_MODEL_META_MISSING"


def test_split_layers_somma_e_minimo():
    assert split_layers(40, [3, 1]) == [30, 10]
    assert sum(split_layers(40, [3, 1]) or []) == 40
    assert all(layers >= 1 for layers in split_layers(5, [1, 1, 1, 1, 1]) or [])
    assert split_layers(2, [1, 1, 1]) is None


def test_capacita_nodo_vram_e_ram():
    gpu_node = node(make_manifest("gpu", vram_free_gb=7.0))
    assert node_capacity_gb(gpu_node) == (7.0, "cuda:0")
    cpu_node = node(make_manifest("cpu", gpu=False, ram_free_gb=10.0))
    assert node_capacity_gb(cpu_node) == (10.0, "cpu")
    unknown = node(make_manifest("x", gpu=False, ram_free_gb=None))
    assert node_capacity_gb(unknown) == (None, "cpu")


# ----------------------------------------------------------------- piano --
def test_single_quando_il_modello_entra():
    model = make_model_record(bytes_=2_400_000_000)
    nodes = [node(make_manifest("n1", vram_free_gb=8.0))]
    decision = plan(model, nodes, PlannerOptions(ctx=4096))
    assert decision.ok is True
    assert decision.strategy == "single"
    assert len(decision.stages) == 1
    assert decision.stages[0].layers_to == 32
    assert decision.explanation


def test_pp_quando_non_entra_in_un_nodo():
    model = make_model_record(bytes_=8_000_000_000, n_layers=40, hidden=4096)
    nodes = [
        node(make_manifest("n1", vram_free_gb=8.0, score_hint=200)),
        node(make_manifest("n2", vram_free_gb=8.0, score_hint=200)),
    ]
    decision = plan(model, nodes, PlannerOptions(ctx=2048))
    assert decision.ok is True
    assert decision.strategy == "pp"
    assert len(decision.stages) == 2
    assert decision.stages[0].layers_from == 0
    assert decision.stages[-1].layers_to == 40
    assert decision.speed_source == "heuristic"
    assert decision.expected_time_s is not None


def test_pp_pesi_per_velocita_misurata():
    model = make_model_record(bytes_=8_000_000_000, n_layers=40, hidden=4096)
    nodes = [
        node(make_manifest("lento", vram_free_gb=10.0, vram_total_gb=12.0, score_hint=100)),
        node(make_manifest("veloce", vram_free_gb=10.0, vram_total_gb=12.0, score_hint=100)),
    ]
    decision = plan(
        model,
        nodes,
        PlannerOptions(ctx=2048, measured_speed={"lento": 10.0, "veloce": 20.0}),
    )
    assert decision.strategy == "pp"
    assert decision.speed_source == "measured"
    by_node = {stage.node_id: stage for stage in decision.stages}
    assert by_node["veloce"].layer_count > by_node["lento"].layer_count


def test_nodo_piccolo_scartato_con_motivo():
    model = make_model_record(bytes_=8_000_000_000, n_layers=32)
    nodes = [node(make_manifest("piccolo", vram_free_gb=2.0, ram_free_gb=2.0))]
    decision = plan(model, nodes, PlannerOptions(ctx=4096))
    assert decision.ok is False
    codes = {reason.code for reason in decision.discarded}
    assert "E_VRAM_INSUFFICIENT" in codes
    reason = next(r for r in decision.discarded if r.code == "E_VRAM_INSUFFICIENT")
    assert reason.missing_gb and reason.missing_gb > 0


def test_build_diversa_scartata():
    model = make_model_record(bytes_=2_400_000_000)
    nodes = [
        node(make_manifest("n1", build_id="build-A")),
        node(make_manifest("n2", build_id="build-B")),
    ]
    decision = plan(model, nodes, PlannerOptions(ctx=4096))
    assert decision.ok is True
    assert decision.strategy == "single"
    codes = {reason.code for reason in decision.discarded}
    assert "E_BUILD_MISMATCH" in codes


def test_privacy_local_esclude_remoti():
    model = make_model_record(bytes_=2_400_000_000)
    nodes = [
        node(make_manifest("local-hub"), local=True),
        node(make_manifest("remoto")),
    ]
    decision = plan(model, nodes, PlannerOptions(ctx=4096, privacy="local"))
    assert decision.ok is True
    assert [stage.node_id for stage in decision.stages] == ["local-hub"]
    assert any(reason.code == "E_PRIVACY_LOCAL" for reason in decision.discarded)


def test_nodo_chiuso_non_riceve_job():
    model = make_model_record(bytes_=2_400_000_000)
    nodes = [node(make_manifest("chiuso", sovereignty="closed"))]
    decision = plan(model, nodes, PlannerOptions(ctx=4096))
    assert decision.ok is False
    assert any(reason.code == "E_SOVEREIGNTY" for reason in decision.discarded)


def test_nodi_pending_e_offline_scartati():
    model = make_model_record()
    nodes = [
        node(make_manifest("pending"), status="pending"),
        node(make_manifest("offline"), status="offline"),
        node(make_manifest("ok")),
    ]
    decision = plan(model, nodes, PlannerOptions(ctx=4096))
    assert decision.strategy == "single"
    assert decision.stages[0].node_id == "ok"
    codes = {reason.code for reason in decision.discarded}
    assert {"E_NODE_NOT_APPROVED", "E_NODE_OFFLINE"} <= codes


def test_metadati_mancanti_rifiuto():
    model = make_model_record()
    model.meta.n_layers = None
    with pytest.raises(MeshError) as info:
        plan(model, [node(make_manifest("n1"))], PlannerOptions(ctx=4096))
    assert info.value.code == "E_MODEL_META_MISSING"


def test_estimate_fit_verdetti():
    model = make_model_record(bytes_=2_400_000_000)
    options = PlannerOptions(ctx=4096)
    fits = estimate_fit(model, node(make_manifest("ok", vram_free_gb=12.0)), options)
    assert fits["verdict"] == "fits"
    small = estimate_fit(model, node(make_manifest("small", vram_free_gb=1.0, ram_free_gb=1.0)), options)
    assert small["verdict"] == "does_not_fit"
    assert small["code"] == "E_VRAM_INSUFFICIENT"
    unknown = estimate_fit(model, node(make_manifest("unknown", gpu=False, ram_free_gb=None)), options)
    assert unknown["verdict"] == "unknown"
    assert unknown["code"] == "E_CAPACITY_UNKNOWN"


def test_stage_estimate_coerente():
    model = make_model_record(bytes_=10_000_000_000, n_layers=40)
    stage = estimate_stage_gb(model, model.meta, 20, 2048, PlannerOptions(ctx=2048))
    assert stage["weights_gb"] == pytest.approx(5.0, abs=0.01)
    assert stage["need_gb"] > stage["weights_gb"]
