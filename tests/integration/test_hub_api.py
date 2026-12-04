"""Test di integrazione dell'API hub (in-process, motore simulato)."""

from __future__ import annotations

import json

import pytest

from tests.support import make_manifest, register_node


@pytest.mark.asyncio
async def test_status_hub(hub_api):
    response = await hub_api.get("/api/status")
    assert response.status_code == 200
    status = response.json()
    assert status["role"] == "hub"
    assert status["mode"] == "lan"
    assert status["version"]
    assert status["engine"]["id"] == "mock"
    assert status["nodes"]["total"] >= 1  # nodo locale dell'hub
    assert status["federation"]["enabled"] is False
    assert status["federation"]["implemented"] is False
    assert any("simulato" in warning for warning in status["warnings"])


@pytest.mark.asyncio
async def test_onboarding(hub_api, hub):
    assert hub.first_run is True
    response = await hub_api.post("/api/onboarding/ack")
    assert response.status_code == 200
    assert response.json()["first_run"] is False
    assert (await hub_api.get("/api/status")).json()["first_run"] is False


@pytest.mark.asyncio
async def test_codice_pairing(hub_api):
    response = await hub_api.post("/api/pairing/code")
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"].isdigit() and len(payload["code"]) == 8
    assert payload["uri"].startswith("meshai://pair?")
    assert payload["fingerprint"]
    assert payload["qr_svg"] is None or "<svg" in payload["qr_svg"]


@pytest.mark.asyncio
async def test_nodi_elenco_e_locale(hub_api):
    response = await hub_api.get("/api/nodes")
    payload = response.json()
    assert payload["nodes"]
    local = payload["nodes"][0]
    assert local["is_local"] is True
    assert local["status"] == "online"
    assert local["engine"]["id"] == "mock"


@pytest.mark.asyncio
async def test_approva_revoca_nodo(hub_api, hub):
    manifest = make_manifest("nodo-int-1")
    register_node(hub, manifest, status="pending")
    response = await hub_api.post("/api/nodes/nodo-int-1/approve")
    assert response.status_code == 200
    assert (await hub_api.get("/api/nodes/nodo-int-1")).json()["status"] == "online"
    revoked = await hub_api.post("/api/nodes/nodo-int-1/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"


@pytest.mark.asyncio
async def test_nodo_sconosciuto_404(hub_api):
    response = await hub_api.get("/api/nodes/nodo-mai-visto")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "E_NODE_NOT_FOUND"


@pytest.mark.asyncio
async def test_modelli_catalogo_e_demo(hub_api):
    response = await hub_api.get("/api/models")
    payload = response.json()
    assert len(payload["catalog"]) >= 5
    ids = {item["id"] for item in payload["installed"]}
    assert "demo-simulato" in ids
    assert payload["models_dir"]


@pytest.mark.asyncio
async def test_dettaglio_modello_e_fit(hub_api):
    response = await hub_api.get("/api/models/demo-simulato")
    payload = response.json()
    assert payload["meta"]["n_layers"] == 32
    assert payload["fit"]
    verdicts = {item["verdict"] for item in payload["fit"]}
    assert verdicts & {"fits", "does_not_fit", "unknown"}


@pytest.mark.asyncio
async def test_accept_license(hub_api):
    entry_id = (await hub_api.get("/api/models")).json()["catalog"][0]["id"]
    response = await hub_api.post(f"/api/models/{entry_id}/accept-license")
    assert response.status_code == 200
    catalog = (await hub_api.get("/api/models")).json()["catalog"]
    accepted = [item for item in catalog if item["id"] == entry_id][0]
    assert accepted["license_accepted"] is True


@pytest.mark.asyncio
async def test_plan_dry_run(hub_api):
    response = await hub_api.post("/api/plan", json={"model_id": "demo-simulato", "ctx": 4096})
    assert response.status_code == 200
    payload = response.json()
    assert payload["plan"]["ok"] is True
    assert payload["plan"]["strategy"] in {"single", "pp"}
    assert payload["plan"]["explanation"]
    assert payload["fit"]


@pytest.mark.asyncio
async def test_plan_modello_sconosciuto(hub_api):
    response = await hub_api.post("/api/plan", json={"model_id": "inesistente"})
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "E_MODEL_NOT_FOUND"


@pytest.mark.asyncio
async def test_chat_e_stop_job(hub_api, hub):
    response = await hub_api.post(
        "/v1/chat/completions",
        json={
            "model": "demo-simulato",
            "messages": [{"role": "user", "content": "Ciao MeshAI"}],
            "stream": False,
            "max_tokens": 16,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["choices"][0]["message"]["content"]
    assert payload["meshai"]["job_id"]
    assert payload["meshai"]["source"] == "simulated"
    job_id = payload["meshai"]["job_id"]

    job = (await hub_api.get(f"/api/jobs/{job_id}")).json()
    assert job["job"]["status"] == "running"
    assert job["job"]["plan"]["explanation"]

    stopped = await hub_api.post(f"/api/jobs/{job_id}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"

    events = (await hub_api.get(f"/api/jobs/{job_id}/events")).json()["events"]
    kinds = {event["kind"] for event in events}
    assert {"job_created", "job_running", "job_stopped"} <= kinds

    for fmt, marker in (("json", "job_id"), ("md", "# Report job"), ("csv", "metrica")):
        report = await hub_api.get(f"/api/jobs/{job_id}/report?format={fmt}")
        assert report.status_code == 200
        assert marker in report.text


@pytest.mark.asyncio
async def test_chat_riusa_job_running(hub_api):
    first = await hub_api.post(
        "/v1/chat/completions",
        json={"model": "demo-simulato", "messages": [{"role": "user", "content": "uno"}], "max_tokens": 8},
    )
    second = await hub_api.post(
        "/v1/chat/completions",
        json={"model": "demo-simulato", "messages": [{"role": "user", "content": "due"}], "max_tokens": 8},
    )
    assert first.json()["meshai"]["job_id"] == second.json()["meshai"]["job_id"]
    await hub_api.post(f"/api/jobs/{first.json()['meshai']['job_id']}/stop")


@pytest.mark.asyncio
async def test_chat_stream_sse(hub_api):
    lines: list[str] = []
    async with hub_api.stream(
        "POST",
        "/v1/chat/completions",
        json={
            "model": "demo-simulato",
            "messages": [{"role": "user", "content": "stream"}],
            "stream": True,
            "max_tokens": 12,
        },
    ) as response:
        assert response.status_code == 200
        async for line in response.aiter_lines():
            if line.startswith("data:"):
                lines.append(line)
    assert any("[DONE]" in line for line in lines)
    deltas = [line for line in lines if "delta" in line]
    assert len(deltas) >= 2


@pytest.mark.asyncio
async def test_v1_models(hub_api):
    response = await hub_api.get("/v1/models")
    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "list"
    assert payload["data"]
    model = payload["data"][0]
    assert model["id"].startswith("meshai/")
    assert "meta" in model
    detail = await hub_api.get(f"/v1/models/{model['id']}")
    assert detail.status_code == 200


@pytest.mark.asyncio
async def test_v1_errori_openai(hub_api):
    missing = await hub_api.post(
        "/v1/chat/completions",
        json={"model": "non-esiste", "messages": [{"role": "user", "content": "x"}]},
    )
    assert missing.status_code == 404
    error = missing.json()["error"]
    assert error["code"] == "E_MODEL_NOT_FOUND"
    assert error["type"] == "meshai_error"
    embeddings = await hub_api.post("/v1/embeddings", json={"input": "x"})
    assert embeddings.status_code == 501
    assert embeddings.json()["error"]["code"] == "E_UNSUPPORTED"
    invalid = await hub_api.post("/v1/chat/completions", json={"model": "demo-simulato"})
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_job_con_ctx_oltre_limite(hub_api):
    response = await hub_api.post(
        "/api/jobs", json={"model_id": "demo-simulato", "ctx": 999999}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] in {"E_VALIDATION", "E_MODEL_META_MISSING"}


@pytest.mark.asyncio
async def test_job_non_trovato(hub_api):
    response = await hub_api.get("/api/jobs/job-inesistente")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "E_JOB_NOT_FOUND"


@pytest.mark.asyncio
async def test_settings_roundtrip(hub_api):
    settings = (await hub_api.get("/api/settings")).json()
    assert settings["config"]["network"]["gui_port"]
    assert settings["effective"]["models_dir"]
    response = await hub_api.post(
        "/api/settings",
        json={"app": {"language": "en"}, "engine": {"margin_vram": 0.2}},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["saved"] is True
    assert payload["restart_required"] is False
    assert payload["settings"]["config"]["app"]["language"] == "en"
    port_change = await hub_api.post("/api/settings", json={"network": {"gui_port": 18700}})
    assert port_change.json()["restart_required"] is True
    reset = await hub_api.post("/api/settings/reset")
    assert reset.status_code == 200


@pytest.mark.asyncio
async def test_settings_invalide(hub_api):
    response = await hub_api.post("/api/settings", json={"network": {"gui_host": "0.0.0.0"}})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_VALIDATION"
    response = await hub_api.post("/api/settings", json={"network": {"gui_port": 999999}})
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_federazione_disattivata(hub_api):
    info = await hub_api.get("/api/federation")
    assert info.json()["implemented"] is False
    disabled = await hub_api.post("/api/federation/goals")
    assert disabled.status_code == 403
    assert disabled.json()["error"]["code"] == "E_FEDERATION_DISABLED"


@pytest.mark.asyncio
async def test_diag_ed_eventi(hub_api):
    diag = (await hub_api.get("/api/diag")).json()
    assert diag["checks"]
    check_ids = {item["id"] for item in diag["checks"]}
    assert {"engine", "db", "nodes", "build"} <= check_ids
    assert isinstance(diag["ok"], bool)
    events = (await hub_api.get("/api/events?limit=20")).json()["events"]
    assert events
    system = (await hub_api.get("/api/system")).json()
    assert system["python"] and system["db_schema"] == 1
    logs = (await hub_api.get("/api/logs/tail?lines=10")).json()
    assert "lines" in logs


@pytest.mark.asyncio
async def test_ui_e_openapi(hub_api):
    index = await hub_api.get("/")
    assert index.status_code == 200
    assert "MeshAI" in index.text
    i18n = await hub_api.get("/i18n/it.json")
    assert i18n.status_code == 200 and "nav" in i18n.json()
    css = await hub_api.get("/app.css")
    assert css.status_code == 200 and "--accent" in css.text
    schema = await hub_api.get("/api/openapi.json")
    assert schema.status_code == 200 and "/v1/chat/completions" in schema.json()["paths"]


@pytest.mark.asyncio
async def test_api_key_locale(hub_api, hub):
    hub.config.network.api_key = "chiave-segreta"
    denied = await hub_api.get("/v1/models")
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "E_AUTH"
    allowed = await hub_api.get("/v1/models", headers={"Authorization": "Bearer chiave-segreta"})
    assert allowed.status_code == 200
    # la GUI locale resta accessibile
    assert (await hub_api.get("/api/status")).status_code == 200
    hub.config.network.api_key = ""


@pytest.mark.asyncio
async def test_bench_metrics(hub_api):
    bench = await hub_api.post("/api/bench", json={"model_id": "demo-simulato", "repeat": 1})
    assert bench.status_code == 200
    payload = bench.json()
    assert payload["bench"]["tok_s"] is not None
    assert payload["simulated"] is True
    metrics = (await hub_api.get("/api/metrics?hours=1")).json()
    assert metrics["bench"]


@pytest.mark.asyncio
async def test_report_assente_404(hub_api):
    response = await hub_api.get("/api/jobs/job-finto/report")
    assert response.status_code == 404
