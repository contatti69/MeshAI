"""Test motore (comandi llama.cpp, engine pack), modello store e misure."""

from __future__ import annotations

from pathlib import Path

import pytest

from meshai.engine.base import EngineJobContext
from meshai.engine.llamacpp import build_hub_command, tensor_split_for_plan
from meshai.engine.packs import detect_engine, installed_packs, verify_pack
from meshai.engine.rpc import build_rpc_command
from meshai.errors import MeshError
from meshai.metrics import MetricsCollector
from meshai.models import PlanDecision, StagePlan
from meshai.models_store import ModelStore
from tests.fake_engine import FakeEngine
from tests.support import build_gguf, make_manifest, make_model_record


# ------------------------------------------------- motore di test (suite) --
def _context(model, *, local_id="local-hub") -> EngineJobContext:
    plan = PlanDecision(
        ok=True,
        strategy="single",
        model_id=model.id,
        ctx=512,
        stages=[StagePlan(index=0, node_id=local_id, node_name="hub", layers_from=0, layers_to=32, local=True)],
    )
    return EngineJobContext(
        job_id="job-test",
        model=model,
        plan=plan,
        ctx=512,
        params={"max_tokens": 8},
        nodes={local_id: make_manifest(local_id)},
        local_node_id=local_id,
    )


def test_fake_engine_detect():
    info = FakeEngine().detect()
    assert info.id == "llamacpp" and info.available is True
    assert info.source == "test"


@pytest.mark.asyncio
async def test_fake_engine_streaming():
    model = make_model_record()
    session = FakeEngine().create_session(_context(model))
    ready = await session.start()
    assert ready["ready"] is True and ready["source"] == "test"
    chunks = [chunk async for chunk in session.chat([{"role": "user", "content": "ciao"}], {"max_tokens": 8})]
    text = "".join(chunk.text for chunk in chunks)
    assert text.startswith("Risposta del motore fittizio")
    final = chunks[-1]
    assert final.done is True
    assert final.timings["source"] == "test"
    assert final.timings["tok_s"] is not None
    assert final.usage["completion_tokens"] > 0
    await session.stop()
    assert (await session.health())["started"] is False


@pytest.mark.asyncio
async def test_fake_engine_deterministico():
    model = make_model_record()
    first = FakeEngine().create_session(_context(model))
    second = FakeEngine().create_session(_context(model))
    messages = [{"role": "user", "content": "stesso prompt"}]
    text1 = "".join([chunk.text async for chunk in first.chat(messages, {"max_tokens": 6})])
    text2 = "".join([chunk.text async for chunk in second.chat(messages, {"max_tokens": 6})])
    assert text1 == text2


# ------------------------------------------------------------- comandi ----
def test_build_hub_command():
    command = build_hub_command(
        Path("llama-server"), Path("model.gguf"), ctx=4096, port=5555,
        rpc_endpoints=["192.168.1.20:50052", "192.168.1.21:50053"],
        tensor_split=[0.5, 0.25, 0.25],
    )
    assert command[0].endswith("llama-server")
    assert "--model" in command and "model.gguf" in command
    assert command[command.index("--ctx-size") + 1] == "4096"
    assert command[command.index("--rpc") + 1] == "192.168.1.20:50052,192.168.1.21:50053"
    assert command[command.index("--tensor-split") + 1] == "0.5000,0.2500,0.2500"
    assert command[command.index("--host") + 1] == "127.0.0.1"


def test_build_rpc_command():
    command = build_rpc_command(Path("rpc-server"), "192.168.1.20", 50052, "CUDA0")
    assert command[:2] == [str(Path("rpc-server")), "--host"]
    assert "192.168.1.20" in command and "50052" in command
    assert command[-2:] == ["-d", "CUDA0"]


def test_tensor_split_somma_uno():
    plan = PlanDecision(
        ok=True, strategy="pp", ctx=4096,
        stages=[
            StagePlan(index=0, node_id="remote", layers_from=0, layers_to=20),
            StagePlan(index=1, node_id="local-hub", layers_from=20, layers_to=32, local=True),
        ],
    )
    fractions = tensor_split_for_plan(plan)
    assert len(fractions) == 2
    assert round(sum(fractions), 4) == 1.0
    assert fractions[0] == pytest.approx(20 / 32, abs=1e-3)


# ---------------------------------------------------------- engine pack ---
def test_engine_senza_pack_non_disponibile(config):
    info = detect_engine(config)
    assert info.id == "llamacpp"
    assert info.available is False
    assert info.source == "missing-pack"


def test_pack_installato_rilevato(config, paths):
    pack_dir = paths.engine_dir / "build-llamacpp-cpu"
    pack_dir.mkdir(parents=True)
    (pack_dir / "llama-server.exe").write_bytes(b"fake-binary")
    (pack_dir / "rpc-server.exe").write_bytes(b"fake-rpc")
    packs = installed_packs(paths.engine_dir)
    assert len(packs) == 1
    assert packs[0]["build_id"] == "build-llamacpp-cpu"
    info = detect_engine(config)
    assert info.id == "llamacpp" and info.available is True
    assert info.source == "engine-pack"


def test_verify_pack_checksum(paths):
    pack_dir = paths.engine_dir / "build-x"
    pack_dir.mkdir(parents=True)
    (pack_dir / "llama-server").write_bytes(b"binary")
    report = verify_pack({"build_id": "build-x", "binaries": {"llama-server": "0" * 64}}, paths.engine_dir)
    assert report["ok"] is False
    report_missing = verify_pack({"build_id": "assente", "binaries": {}}, paths.engine_dir)
    assert report_missing["ok"] is False


# --------------------------------------------------------- model store ----
def test_purge_simulated_models(config, paths, db):
    """I record `builtin:simulated` delle versioni precedenti vengono rimossi."""
    from meshai.db import utcnow_iso
    from meshai.models import ModelMeta, ModelRecord

    legacy = ModelRecord(
        id="demo-simulato",
        name="Demo simulata",
        path="",
        bytes=0,
        sha256=None,
        quant="Q4_K_M",
        meta=ModelMeta(source="builtin:simulated"),
        license="demo",
        license_accepted=True,
        source="builtin:simulated",
        installed_at=utcnow_iso(),
    )
    store = ModelStore(config, paths, db)
    store._upsert(legacy)
    assert [record.id for record in store.installed()] == ["demo-simulato"]
    assert store.file_ok(store.get("demo-simulato")) is False
    removed = store.purge_simulated_models()
    assert removed == 1
    assert store.installed() == []


def test_import_gguf_metadati_architettura_non_llama(tmp_path, config, paths, db):
    """qwen2/gemma2 usano il prefisso dell'architettura: va letto, non ignorato."""
    source = build_gguf(
        tmp_path / "qwen2-test.gguf",
        architecture="qwen2",
        n_layers=36,
        hidden=2048,
        n_heads=16,
        n_kv_heads=2,
        ctx_max=32768,
    )
    store = ModelStore(config, paths, db)
    record = store.import_gguf(source, license_name="test")
    assert record.meta.architecture == "qwen2"
    assert record.meta.n_layers == 36
    assert record.meta.hidden == 2048
    assert record.meta.n_kv_heads == 2
    assert record.meta.ctx_max == 32768


def test_refresh_metadata_dei_modelli_legacy(tmp_path, config, paths, db):
    """I record senza n_layers/hidden vengono completati leggendo il GGUF."""
    from meshai.models import ModelMeta

    source = build_gguf(tmp_path / "gemma2-legacy.gguf", architecture="gemma2", n_layers=42, hidden=3072)
    store = ModelStore(config, paths, db)
    legacy = make_model_record("legacy-senza-meta", path=str(source))
    legacy.meta = ModelMeta(architecture="gemma2", source="gguf:metadata")
    store._upsert(legacy)
    refreshed = store.refresh_metadata()
    assert refreshed == ["legacy-senza-meta"]
    record = store.get("legacy-senza-meta")
    assert record.meta.n_layers == 42
    assert record.meta.hidden == 3072


def test_import_gguf_e_sidecar(tmp_path, config, paths, db):
    source = build_gguf(tmp_path / "mio-modello.gguf", n_layers=16)
    store = ModelStore(config, paths, db)
    record = store.import_gguf(source, license_name="test")
    assert record.meta.n_layers == 16
    assert record.bytes and record.bytes > 0
    assert len(record.sha256) == 64
    destination = Path(record.path)
    assert destination.is_file()
    sidecar = destination.with_suffix(destination.suffix + ".json")
    assert sidecar.is_file()
    assert store.verify(record.id)["ok"] is True


def test_import_file_corrotto_diventa_verifica_fallita(tmp_path, config, paths, db):
    source = build_gguf(tmp_path / "mod.gguf")
    store = ModelStore(config, paths, db)
    record = store.import_gguf(source)
    Path(record.path).write_bytes(Path(record.path).read_bytes() + b"x")
    result = store.verify(record.id)
    assert result["ok"] is False
    assert result["reason"]


def test_download_richiede_licenza(monkeypatch, config, paths, db):
    store = ModelStore(config, paths, db)
    entry = store.catalog()[0]
    with pytest.raises(MeshError) as info:
        store.download(entry.id)
    assert info.value.code == "E_VALIDATION"
    store.accept_license(entry.id)
    assert store.license_accepted(entry.id) is True
    monkeypatch.setattr("meshai.models_store.remote_sha256", lambda url, **kwargs: None)
    with pytest.raises(MeshError) as info:
        store.download(entry.id)
    assert info.value.code == "E_CHECKSUM_UNAVAILABLE"


def test_download_status_idle(config, paths, db):
    store = ModelStore(config, paths, db)
    assert store.download_status("x")["state"] == "idle"


# -------------------------------------------------------------- misure ----
def test_metriche_job_summary(db):
    metrics = MetricsCollector(db)
    metrics.record(job_id="j1", node_id="n1", metric="tok_s", value=12.5, unit="tok/s", source="measured")
    metrics.record(job_id="j1", node_id="n1", metric="ttft_ms", value=None, unit="ms", source="unavailable")
    summary = metrics.job_summary("j1")
    assert summary["tok_s"] == 12.5
    assert summary["ttft_ms"] is None
    assert summary["sources"]["tok_s"] == "measured"
    assert any("TTFT" in note for note in summary["notes"])


def test_speedup_senza_baseline(db):
    metrics = MetricsCollector(db)
    result = metrics.speedup_for("modello", 10.0)
    assert result["value"] is None
    assert "baseline" in (result["reason"] or "")


def test_speedup_con_baseline(db):
    metrics = MetricsCollector(db)
    metrics.record_bench(model_id="m", strategy="single", nodes=["n1"], tok_s=10.0, ttft_ms=100.0, speedup=None)
    result = metrics.speedup_for("m", 20.0)
    assert result["value"] == 2.0
    assert result["baseline"]["tok_s"] == 10.0


def test_speedup_tok_s_mancante(db):
    metrics = MetricsCollector(db)
    result = metrics.speedup_for("m", None)
    assert result["value"] is None
    assert "non misurato" in result["reason"]


def test_aggregati_e_storico_bench(db):
    metrics = MetricsCollector(db)
    metrics.record(job_id="j2", node_id="n1", metric="tok_s", value=5.0, source="measured")
    metrics.record_bench(model_id="m", strategy="pp", nodes=["n1", "n2"], tok_s=5.0, ttft_ms=200.0, speedup=0.5)
    aggregates = metrics.aggregates(hours=1)
    assert aggregates["jobs"]
    assert metrics.recent_bench()[0]["strategy"] == "pp"
