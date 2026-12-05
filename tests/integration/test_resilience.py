"""Test di resilienza: nodo perso, degrado dichiarato, watchdog, riconciliazione."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from meshai.errors import MeshError
from meshai.models import ModelRecord
from tests.support import FakeNodeClient, build_gguf, make_manifest, make_model_record, register_node

MODEL_ID = "modello-pp-test"


@pytest.fixture()
def fake_nodes(monkeypatch):
    FakeNodeClient.reset()
    import meshai.jobs as jobs_module

    monkeypatch.setattr(jobs_module, "NodeClient", FakeNodeClient)
    yield FakeNodeClient
    FakeNodeClient.reset()


def _install_model(hub, *, bytes_: int = 8_000_000_000, layers: int = 40, ctx_max: int = 8192):
    # il motore non e' piu' simulato: il job richiede un file GGUF reale su disco
    target = hub.paths.models_dir / "test" / f"{MODEL_ID}.gguf"
    build_gguf(target, n_layers=layers, ctx_max=ctx_max)
    record = make_model_record(
        MODEL_ID,
        n_layers=layers,
        hidden=4096,
        bytes_=bytes_,
        ctx_max=ctx_max,
        path=str(target),
    )
    hub.models._upsert(record)
    return record


def _remote_nodes(hub, count: int = 3, *, vram_free_gb: float = 10.0):
    # nodi eterogenei: i due "veloci" (400) rendono conveniente uno split a 3 stage
    scores = [100.0, 400.0, 400.0, 400.0]
    for index in range(count):
        register_node(
            hub,
            make_manifest(
                f"nodo-{index}",
                vram_free_gb=vram_free_gb,
                vram_total_gb=12.0,
                http_port=8790 + index,
                score_hint=scores[index % len(scores)],
            ),
        )


@pytest.mark.asyncio
async def test_job_pp_su_nodi_remoti(hub, fake_nodes):
    hub.registry.set_sovereignty(hub.local_node_id, "closed")
    _install_model(hub)
    _remote_nodes(hub)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    assert job.strategy == "pp"
    assert len(job.stages) >= 2
    assert job.status == "running"
    prepares = [call for call in fake_nodes.calls if call[0] == "prepare"]
    assert len(prepares) == len(job.stages)
    assert all(call[1]["port"] in range(59052, 59068) for call in prepares)
    await hub.jobs.stop_job(job.id)


@pytest.mark.asyncio
async def test_degrado_ripianifica_su_nodi_rimasti(hub, fake_nodes):
    hub.registry.set_sovereignty(hub.local_node_id, "closed")
    _install_model(hub)
    _remote_nodes(hub, count=3, vram_free_gb=10.0)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    assert job.strategy == "pp"
    lost_node = job.stages[0].node_id

    affected = await hub.jobs.handle_node_lost(lost_node)
    assert job.id in affected
    degraded = hub.jobs.get(job.id)
    assert degraded.degraded is True
    assert degraded.status == "running"
    assert lost_node not in [stage.node_id for stage in degraded.stages]
    assert "ripianificazione" in (degraded.degradation_reason or "")
    events = {event["kind"] for event in hub.jobs.job_events(job.id)}
    assert "job_degraded" in events
    stops = [call for call in fake_nodes.calls if call[0] == "stop"]
    assert stops
    await hub.jobs.stop_job(job.id)


@pytest.mark.asyncio
async def test_nodo_perso_senza_alternativa_fallisce(hub, fake_nodes):
    hub.registry.set_sovereignty(hub.local_node_id, "closed")
    _install_model(hub, bytes_=16_000_000_000, layers=40)
    _remote_nodes(hub, count=3, vram_free_gb=10.0)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    assert job.strategy == "pp"
    lost_node = job.stages[-1].node_id
    await hub.jobs.handle_node_lost(lost_node)
    failed = hub.jobs.get(job.id)
    assert failed.status == "failed"
    assert failed.error_code == "E_NODE_LOST"
    assert failed.error_msg
    events = {event["kind"] for event in hub.jobs.job_events(job.id)}
    assert "job_failed" in events


@pytest.mark.asyncio
async def test_prepare_fallita_fa_fallire_il_job(hub, fake_nodes):
    hub.registry.set_sovereignty(hub.local_node_id, "closed")
    _install_model(hub)
    _remote_nodes(hub)
    fake_nodes.fail_prepare = True
    with pytest.raises(MeshError) as info:
        await hub.jobs.create_job(MODEL_ID, ctx=2048)
    assert info.value.code == "E_VRAM_INSUFFICIENT"
    jobs = hub.jobs.list_jobs(limit=5)
    assert jobs[0].status == "failed"
    assert jobs[0].error_code == "E_VRAM_INSUFFICIENT"


@pytest.mark.asyncio
async def test_watchdog_marca_offline_e_degrada(hub, fake_nodes):
    hub.registry.set_sovereignty(hub.local_node_id, "closed")
    _install_model(hub)
    _remote_nodes(hub)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    old = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    hub.db.execute("UPDATE nodes SET last_seen=? WHERE id='nodo-1'", (old,))
    result = await hub.watchdog.tick()
    assert "nodo-1" in result["lost"]
    assert job.id in result["jobs_affected"]
    assert hub.registry.get("nodo-1").status == "offline"
    assert hub.jobs.get(job.id).degraded is True
    await hub.jobs.stop_job(job.id)


@pytest.mark.asyncio
async def test_riconciliazione_riavvio(hub):
    hub.db.execute(
        "INSERT INTO jobs(id, model_id, strategy, status, created_at) VALUES(?,?,?,?,?)",
        ("job-orfano", "m", "single", "running", "2026-01-01T00:00:00+00:00"),
    )
    hub.db.execute(
        "INSERT INTO reservations(node_id, job_id, vram_gb, slots, status) "
        "VALUES('nodo-x','job-orfano',4.0,1,'held')"
    )
    reconciled = hub.jobs.reconcile_startup()
    assert reconciled >= 1
    job = hub.jobs.get("job-orfano")
    assert job.status == "failed"
    assert job.error_code == "E_INTERNAL"
    assert "riavvio" in (job.error_msg or "")
    reservations = hub.db.query("SELECT status FROM reservations WHERE job_id='job-orfano'")
    assert reservations and reservations[0]["status"] == "released"


@pytest.mark.asyncio
async def test_stop_idempotente(hub, fake_nodes):
    _install_model(hub, bytes_=2_400_000_000)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    first = await hub.jobs.stop_job(job.id)
    second = await hub.jobs.stop_job(job.id)
    assert first.status == "stopped" == second.status


@pytest.mark.asyncio
async def test_chat_dopo_stop_errore_chiaro(hub, fake_nodes):
    _install_model(hub, bytes_=2_400_000_000)
    job = await hub.jobs.create_job(MODEL_ID, ctx=2048)
    await hub.jobs.stop_job(job.id)
    with pytest.raises(MeshError) as info:
        async for _chunk in hub.jobs.chat(job.id, [{"role": "user", "content": "x"}]):
            break
    assert info.value.code in {"E_JOB_STATE", "E_JOB_NOT_FOUND"}
