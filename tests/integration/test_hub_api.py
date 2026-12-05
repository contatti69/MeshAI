"""Test di integrazione dell'API hub (in-process, motore di test della suite)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tests.support import make_manifest, register_node, start_json_server

NODE_HEALTH_FINTO = {
    "app": "MeshAI",
    "role": "node",
    "version": "0.1.2",
    "protocol": 1,
    "node_id": "nodo-scan-test",
    "paired": True,
    "approved": True,
    "engine": {"id": "llamacpp"},
    "uptime_s": 12.0,
}


@pytest.mark.asyncio
async def test_status_hub(hub_api):
    response = await hub_api.get("/api/status")
    assert response.status_code == 200
    status = response.json()
    assert status["role"] == "hub"
    assert status["mode"] == "lan"
    assert status["version"]
    assert status["engine"]["id"] == "llamacpp"
    assert status["engine"]["available"] is True
    assert status["nodes"]["total"] >= 1  # nodo locale dell'hub
    assert status["federation"]["enabled"] is False
    assert status["federation"]["implemented"] is False
    assert not any("simulat" in warning.lower() for warning in status["warnings"])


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
    assert local["engine"]["id"] == "llamacpp"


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
async def test_modelli_catalogo_e_installati(hub_api):
    response = await hub_api.get("/api/models")
    payload = response.json()
    assert len(payload["catalog"]) >= 5
    ids = {item["id"] for item in payload["installed"]}
    assert "modello-test" in ids
    assert payload["models_dir"]


@pytest.mark.asyncio
async def test_dettaglio_modello_e_fit(hub_api):
    response = await hub_api.get("/api/models/modello-test")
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
    response = await hub_api.post("/api/plan", json={"model_id": "modello-test", "ctx": 4096})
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
            "model": "modello-test",
            "messages": [{"role": "user", "content": "Ciao MeshAI"}],
            "stream": False,
            "max_tokens": 16,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["choices"][0]["message"]["content"]
    assert payload["meshai"]["job_id"]
    assert payload["meshai"]["source"] == "test"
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
        json={"model": "modello-test", "messages": [{"role": "user", "content": "uno"}], "max_tokens": 8},
    )
    second = await hub_api.post(
        "/v1/chat/completions",
        json={"model": "modello-test", "messages": [{"role": "user", "content": "due"}], "max_tokens": 8},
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
            "model": "modello-test",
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
    invalid = await hub_api.post("/v1/chat/completions", json={"model": "modello-test"})
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_job_con_ctx_oltre_limite(hub_api):
    response = await hub_api.post(
        "/api/jobs", json={"model_id": "modello-test", "ctx": 999999}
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
    assert system["python"] and system["db_schema"] == 2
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
    bench = await hub_api.post("/api/bench", json={"model_id": "modello-test", "repeat": 1})
    assert bench.status_code == 200
    payload = bench.json()
    assert payload["bench"]["tok_s"] is not None
    assert "simulated" not in payload
    metrics = (await hub_api.get("/api/metrics?hours=1")).json()
    assert metrics["bench"]


@pytest.mark.asyncio
async def test_report_assente_404(hub_api):
    response = await hub_api.get("/api/jobs/job-finto/report")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# scansione della rete locale
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scansione_rete_riconosce_meshai(hub_api, hub):
    node_port = int(hub.config.network.node_port)
    server = await start_json_server(
        "127.0.0.1", node_port, {"/node/health": NODE_HEALTH_FINTO}
    )
    try:
        response = await hub_api.post(
            "/api/network/scan",
            json={
                "cidrs": ["127.0.0.1/32"],
                "icmp": False,
                "resolve_names": False,
                "timeout_ms": 500,
                "max_hosts": 4,
            },
        )
    finally:
        server.close()
        await server.wait_closed()

    assert response.status_code == 200
    payload = response.json()
    assert payload["summary"]["hosts_total"] == 1
    assert payload["summary"]["reachable"] == 1
    assert payload["summary"]["meshai_active"] == 1
    host = payload["hosts"][0]
    assert host["meshai"]["role"] == "node"
    assert host["meshai"]["node_id"] == "nodo-scan-test"
    assert host["open_ports"] == [node_port]
    assert payload["scanned_at"]
    assert payload["duration_ms"] >= 0
    events = (await hub_api.get("/api/events?limit=20")).json()["events"]
    assert "network_scan" in {event["kind"] for event in events}


@pytest.mark.asyncio
async def test_scansione_rete_annota_nodo_accoppiato(hub_api, hub):
    manifest = make_manifest("nodo-scan", private_ip="127.0.0.1")
    register_node(hub, manifest)
    response = await hub_api.post(
        "/api/network/scan",
        json={
            "cidrs": ["127.0.0.1/32"],
            "icmp": False,
            "resolve_names": False,
            "timeout_ms": 50,
            "max_hosts": 4,
        },
    )
    assert response.status_code == 200
    host = response.json()["hosts"][0]
    assert host["known_node"]["id"] == "nodo-scan"
    assert host["known_node"]["cpu"]["model"] == "Test CPU"


@pytest.mark.asyncio
async def test_scansione_rete_cidr_non_valido(hub_api):
    response = await hub_api.post("/api/network/scan", json={"cidrs": ["non-un-cidr"]})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_VALIDATION"


@pytest.mark.asyncio
async def test_scansione_rete_default_senza_cidr(hub_api, monkeypatch):
    monkeypatch.setattr(
        "meshai.lanscan.local_networks",
        lambda max_hosts=1024: [
            {
                "cidr": "192.0.2.1/32",
                "iface": "test",
                "ipv4": "192.0.2.1",
                "netmask": "255.255.255.255",
                "hosts_total": 1,
                "truncated": False,
                "primary": True,
            }
        ],
    )
    response = await hub_api.post(
        "/api/network/scan", json={"icmp": False, "timeout_ms": 50}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["networks"][0]["cidr"] == "192.0.2.1/32"
    assert payload["summary"]["hosts_total"] == 1


# ---------------------------------------------------------------------------
# rete di disponibilita'
# ---------------------------------------------------------------------------
def _free_udp_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _availability_document(node_id: str = "nodo-avail") -> dict:
    from meshai.availability import AVAILABILITY_KIND, AVAILABILITY_PROTOCOL

    return {
        "kind": AVAILABILITY_KIND,
        "protocol": AVAILABILITY_PROTOCOL,
        "app": "MeshAI",
        "role": "node",
        "node_id": node_id,
        "name": node_id,
        "version": "0.1.2",
        "cpu": {"model": "CPU test", "cores": 8, "threads": 16, "ram_free_gb": 5.5},
        "gpus": [],
        "paired": True,
        "approved": True,
        "accepting_jobs": True,
    }


@pytest.mark.asyncio
async def test_api_availability(hub_api):
    payload = (await hub_api.get("/api/availability")).json()
    assert payload["enabled"] is False  # ASGI in-process: lifespan non eseguito
    assert payload["self"]["node_id"].startswith("local-hub")
    assert payload["self"]["role"] == "hub"
    assert payload["counts"]["peers"] == 0
    assert "mesh" in payload and "nodes" in payload
    status = (await hub_api.get("/api/status")).json()
    assert status["availability"]["enabled"] is False


@pytest.mark.asyncio
async def test_cp_availability_pubblico(control_api):
    payload = (await control_api.get("/cp/availability")).json()
    assert payload["ok"] is True
    document = payload["availability"]
    assert document["app"] == "MeshAI"
    assert document["role"] == "hub"
    assert document["node_id"].startswith("local-hub")
    assert document["node_id"] != "local-hub"  # univoco nella LAN (host suffix)
    assert "cpu" in document and "http_ports" in document


@pytest.mark.asyncio
async def test_heartbeat_include_disponibilita(control_api, hub):
    manifest = make_manifest("nodo-hb", private_ip="127.0.0.1")
    register_node(hub, manifest, node_id="nodo-hb")
    response = await control_api.post(
        "/cp/node/heartbeat",
        json={"node_id": "nodo-hb", "resources": {"node_id": "nodo-hb"}},
        headers={"Authorization": "Bearer " + "f" * 64},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "online"
    availability = body["availability"]
    assert "peers" in availability and "nodes" in availability
    assert any(item["node_id"] == "nodo-hb" for item in availability["nodes"])


@pytest.mark.asyncio
async def test_scansione_alimenta_rete_disponibilita(hub_api, hub):
    from meshai.availability import AvailabilityMesh

    node_port = int(hub.config.network.node_port)
    server = await start_json_server(
        "127.0.0.1",
        node_port,
        {
            "/node/health": {
                "app": "MeshAI",
                "role": "node",
                "version": "0.1.2",
                "protocol": 1,
                "node_id": "nodo-avail",
                "paired": True,
                "approved": True,
                "engine": {"id": "llamacpp"},
                "uptime_s": 5.0,
            },
            "/node/availability": {
                "ok": True,
                "availability": _availability_document("nodo-avail"),
            },
        },
    )
    mesh = AvailabilityMesh(
        role="hub",
        node_id="local-hub",
        snapshot_provider=hub.availability_snapshot,
        port=_free_udp_port(),
        broadcast_targets=[],
    )
    hub.availability = mesh
    try:
        scan = await hub_api.post(
            "/api/network/scan",
            json={
                "cidrs": ["127.0.0.1/32"],
                "icmp": False,
                "resolve_names": False,
                "timeout_ms": 500,
                "max_hosts": 4,
            },
        )
        assert scan.status_code == 200
        assert scan.json()["availability_seeded"] == 1
        payload = (await hub_api.get("/api/availability")).json()
    finally:
        server.close()
        await server.wait_closed()
        hub.availability = None
    assert payload["enabled"] is True
    peers = payload["peers"]
    assert any(peer["node_id"] == "nodo-avail" for peer in peers)
    peer = next(item for item in peers if item["node_id"] == "nodo-avail")
    assert peer["source"] == "probe"
    assert peer["cpu"]["cores"] == 8


@pytest.mark.asyncio
async def test_node_availability_endpoint(node_api, node_state):
    response = await node_api.get("/node/availability")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    document = payload["availability"]
    assert document["node_id"] == node_state.node_id
    assert document["role"] == "node"
    assert "cpu" in document
    assert "listening" in payload
    health = (await node_api.get("/node/health")).json()
    assert "availability" in health
    assert health["availability"]["peers"] == 0


# ---------------------------------------------------------------------------
# release in LAN e aggiornamenti automatici
# ---------------------------------------------------------------------------
def _release_artifact(tmp_path, name: str = "meshai-release-test.whl") -> tuple[Path, bytes]:
    payload = b"PK\x03\x04 release di test MeshAI " + name.encode()
    path = tmp_path / name
    path.write_bytes(payload)
    return path, payload


@pytest.mark.asyncio
async def test_releases_vuote_all_avvio(hub_api, control_api):
    view = (await hub_api.get("/api/releases")).json()
    assert view["current_version"]
    assert view["latest"] is None
    assert view["releases"] == []
    assert view["update_available"] is False
    cp = (await control_api.get("/cp/releases")).json()
    assert cp["ok"] is True
    assert cp["latest"] is None
    assert cp["update_available"] is False


@pytest.mark.asyncio
async def test_pubblica_e_distribuisce_release(hub_api, control_api, tmp_path):
    artifact, payload = _release_artifact(tmp_path)
    response = await hub_api.post(
        "/api/releases/publish",
        json={
            "version": "99.0.0",
            "artifact_path": str(artifact),
            "channel": "patch",
            "notes": "release di test in LAN",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["ok"] is True
    assert result["release"]["version"] == "99.0.0"
    assert result["release"]["sha256"]
    assert "Nuova release 99.0.0 disponibile per tutti gli hub collegati in rete locale" in result["message"]

    view = (await hub_api.get("/api/releases")).json()
    assert view["latest"]["version"] == "99.0.0"
    assert view["update_available"] is True
    # copia sempre disponibile sul PC: per versione e in `latest/`
    assert view["copies_dir"]
    assert "99.0.0" in view["pc_copies"]
    # l'annuncio viaggia anche nel beacon di disponibilita'
    availability = (await hub_api.get("/api/availability")).json()
    assert availability["self"]["release"]["version"] == "99.0.0"

    # artefatto servito sia alla GUI locale sia in LAN (control plane)
    local = await hub_api.get("/api/releases/artifact/" + artifact.name)
    assert local.status_code == 200 and local.content == payload
    lan = await control_api.get("/cp/releases/artifact/" + artifact.name)
    assert lan.status_code == 200 and lan.content == payload
    cp = (await control_api.get("/cp/releases")).json()
    assert cp["latest"]["version"] == "99.0.0"
    assert cp["update_available"] is True


@pytest.mark.asyncio
async def test_pubblicazione_release_non_valida(hub_api, tmp_path):
    response = await hub_api.post(
        "/api/releases/publish",
        json={"version": "non-una-versione", "artifact_path": str(tmp_path / "x.whl")},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_RELEASE_INVALID"
    artifact, _payload = _release_artifact(tmp_path)
    missing = await hub_api.post(
        "/api/releases/publish",
        json={"version": "99.0.0", "artifact_path": str(tmp_path / "assente.whl")},
    )
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "E_RELEASE_INVALID"
    assert (await hub_api.get("/api/releases/artifact/assente.whl")).status_code == 404


@pytest.mark.asyncio
async def test_ritira_release(hub_api, tmp_path):
    artifact, _payload = _release_artifact(tmp_path)
    published = await hub_api.post(
        "/api/releases/publish",
        json={"version": "99.0.0", "artifact_path": str(artifact)},
    )
    assert published.status_code == 200
    removed = await hub_api.delete("/api/releases/99.0.0")
    assert removed.status_code == 200
    assert removed.json()["removed"] == "99.0.0"
    assert (await hub_api.get("/api/releases")).json()["latest"] is None
    missing = await hub_api.delete("/api/releases/1.2.3")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "E_RELEASE_NOT_FOUND"


@pytest.mark.asyncio
async def test_heartbeat_annuncia_aggiornamento(control_api, hub, tmp_path):
    artifact, _payload = _release_artifact(tmp_path)
    hub.publish_release("99.0.0", str(artifact), channel="stable", notes="nota")
    hub.binds["control_host"] = "192.168.1.10"
    manifest = make_manifest("nodo-update", private_ip="127.0.0.1")
    manifest.app_version = "0.1.0"
    register_node(hub, manifest, node_id="nodo-update")
    response = await control_api.post(
        "/cp/node/heartbeat",
        json={"node_id": "nodo-update", "resources": {"node_id": "nodo-update"}},
        headers={"Authorization": "Bearer " + "f" * 64},
    )
    assert response.status_code == 200, response.text
    notice = response.json()["update"]
    assert notice["available"] is True
    assert notice["latest_version"] == "99.0.0"
    assert notice["current_version"] == "0.1.0"
    assert notice["artifact"]["sha256"]
    expected_prefix = (
        f"http://192.168.1.10:{hub.config.network.control_port}"
        "/cp/releases/artifact/"
    )
    assert notice["artifact"]["url"].startswith(expected_prefix)
    hub.binds["control_host"] = "127.0.0.1"


@pytest.mark.asyncio
async def test_heartbeat_aggiorna_versione_nodo(control_api, hub_api, hub):
    manifest = make_manifest("nodo-ver", private_ip="127.0.0.1")
    manifest.app_version = "0.1.0"
    register_node(hub, manifest, node_id="nodo-ver")
    response = await control_api.post(
        "/cp/node/heartbeat",
        json={
            "node_id": "nodo-ver",
            "resources": {"node_id": "nodo-ver"},
            "app_version": "0.2.0",
        },
        headers={"Authorization": "Bearer " + "f" * 64},
    )
    assert response.status_code == 200, response.text
    nodes = (await hub_api.get("/api/nodes")).json()["nodes"]
    entry = next(item for item in nodes if item["id"] == "nodo-ver")
    assert entry["app_version"] == "0.2.0"


@pytest.mark.asyncio
async def test_node_update_endpoint(node_api):
    response = await node_api.get("/node/update")
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["update"]["status"] == "idle"
    assert payload["update"]["current_version"]
    denied = await node_api.post("/node/update", json={"action": "apply"})
    assert denied.status_code == 401
    assert denied.json()["error"]["code"] == "E_AUTH"

# ---------------------------------------------------------------------------
# 0.2.5 - autenticazione automatica in locale, codice solo per il remoto
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_status_espone_il_modello_di_pairing(hub_api):
    status = (await hub_api.get("/api/status")).json()
    pairing = status["pairing"]
    assert pairing["auto_local"] is True
    assert pairing["mode"] == "auto-local"
    assert pairing["remote_requires_code"] is True
    assert pairing["code_ttl_s"] == 300
    # il codice generato dichiara di essere per il remoto
    code = (await hub_api.post("/api/pairing/code")).json()
    assert code["scope"] == "remote"
    assert code["auto_local"] is True
    assert "remot" in code["message"].lower()
    info = (await hub_api.get("/api/pairing")).json()
    assert info["pairing"]["auto_local"] is True


@pytest.mark.asyncio
async def test_hello_auto_locale_autentica_subito(control_api, hub_api, hub):
    response = await control_api.post(
        "/cp/node/hello",
        json={
            "auto": True,
            "node_id": "nodo-auto",
            "name": "PC locale",
            "manifest": make_manifest("nodo-auto").model_dump(mode="json"),
        },
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["auto"] is True
    assert payload["approved"] is True
    assert payload["status"] == "online"
    assert payload["mode"] == "auto-local"
    assert len(payload["psk"]) == 64
    assert payload["fingerprint"] == hub.pairing.fingerprint()
    nodes = (await hub_api.get("/api/nodes")).json()["nodes"]
    entry = next(item for item in nodes if item["id"] == "nodo-auto")
    assert entry["status"] == "online"
    assert entry["approved"] is True


@pytest.mark.asyncio
async def test_hello_senza_codice_da_locale_e_automatico(control_api):
    response = await control_api.post(
        "/cp/node/hello", json={"node_id": "nodo-auto2", "name": "locale"}
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["auto"] is True
    assert payload["approved"] is True


@pytest.mark.asyncio
async def test_hello_auto_da_remoto_rifiutato(hub):
    import httpx

    from meshai.api.control import create_control_app

    transport = httpx.ASGITransport(
        app=create_control_app(hub), client=("100.64.10.20", 4321)
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://cp") as client:
        auto = await client.post("/cp/node/hello", json={"auto": True, "node_id": "nodo-remoto"})
        assert auto.status_code == 403
        assert auto.json()["error"]["code"] == "E_PAIR_LOCAL_ONLY"
        no_code = await client.post("/cp/node/hello", json={"node_id": "nodo-remoto"})
        assert no_code.status_code == 400
        assert no_code.json()["error"]["code"] == "E_PAIR_CODE_REQUIRED"
        # col codice la procedura remota funziona e resta in attesa di approvazione
        code = hub.pairing.generate_code().code
        coded = await client.post(
            "/cp/node/hello", json={"code": code, "node_id": "nodo-remoto"}
        )
        assert coded.status_code == 200
        payload = coded.json()
        assert payload["auto"] is False
        assert payload["status"] == "pending"
        assert payload["approved"] is False


@pytest.mark.asyncio
async def test_sas_visibile_sui_nodi_pending(hub_api, control_api):
    code = (await hub_api.post("/api/pairing/code")).json()["code"]
    hello = await control_api.post(
        "/cp/node/hello", json={"code": code, "node_id": "nodo-sas", "name": "Remoto"}
    )
    assert hello.status_code == 200
    payload = hello.json()
    nodes = (await hub_api.get("/api/nodes")).json()["nodes"]
    entry = next(item for item in nodes if item["id"] == "nodo-sas")
    assert entry["status"] == "pending"
    assert entry["sas"] == payload["sas"]
    assert len(entry["sas"]) == 6


@pytest.mark.asyncio
async def test_api_auto_pair_rifiuta_host_remoto(hub_api):
    response = await hub_api.post(
        "/api/nodes/auto-pair", json={"host": "100.64.10.20", "port": 8790}
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "E_PAIR_LOCAL_ONLY"


@pytest.mark.asyncio
async def test_api_auto_pair_usa_il_nodo_locale(hub_api, hub, monkeypatch):
    """L'hub chiede al nodo locale di accoppiarsi: qui simuliamo la chiamata HTTP."""
    calls = {}

    class _FakeResponse:
        status_code = 200
        content = b"{}"

        def json(self):
            return {"ok": True, "auto": True}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):
            calls["url"] = url
            calls["json"] = json
            return _FakeResponse()

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _FakeClient)
    response = await hub_api.post(
        "/api/nodes/auto-pair", json={"host": "127.0.0.1", "port": 18790}
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert calls["url"].endswith(":18790/node/pair")
    assert calls["json"]["auto"] is True
    assert calls["json"]["hub_url"]


@pytest.mark.asyncio
async def test_nodo_revocato_non_si_riautentica_in_automatico(control_api, hub_api, hub):
    """La revoca e' definitiva per l'autenticazione automatica.

    Un nodo revocato non deve poter tornare online da solo (basta un nuovo state
    file sul nodo per richiedere `auto: true`): serve un codice esplicito del
    proprietario e una **nuova** approvazione.
    """
    first = await control_api.post(
        "/cp/node/hello", json={"auto": True, "node_id": "nodo-revocato"}
    )
    assert first.status_code == 200, first.text
    revoked = await hub_api.post("/api/nodes/nodo-revocato/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    denied = await control_api.post(
        "/cp/node/hello", json={"auto": True, "node_id": "nodo-revocato"}
    )
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "E_PAIR_REVOKED"
    nodes = (await hub_api.get("/api/nodes")).json()["nodes"]
    entry = next(item for item in nodes if item["id"] == "nodo-revocato")
    assert entry["status"] == "revoked"
    # il codice esplicito riporta il nodo in attesa: l'approvazione e' dell'owner
    code = hub.pairing.generate_code().code
    coded = await control_api.post(
        "/cp/node/hello", json={"code": code, "node_id": "nodo-revocato"}
    )
    assert coded.status_code == 200, coded.text
    assert coded.json()["status"] == "pending"
    assert coded.json()["auto"] is False
    approved = await hub_api.post("/api/nodes/nodo-revocato/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "online"


@pytest.mark.asyncio
async def test_auto_pair_usa_l_indirizzo_annunciato_non_la_sorgente(hub, monkeypatch):
    """Il beacon puÃ² arrivare da un'interfaccia virtuale (Hyper-V/WSL): per
    contattare il nodo si usa l'indirizzo che il nodo dichiara in
    `network.private_ip`, e basta che **uno** dei due sia locale per l'hub."""
    calls: list[tuple] = []

    async def fake(host: str, port: int, **kwargs):
        calls.append((host, port, kwargs))
        return {"ok": True}

    monkeypatch.setattr(hub, "_auto_pair_peer", fake)
    local = hub.pairing.local_addresses[0]
    peer = {
        "role": "node",
        "node_id": "nodo-nuovo-lan",
        "paired": False,
        "address": "100.64.10.20",  # sorgente osservata NON locale (virtale/altro)
        "network": {"private_ip": local},  # indirizzo annunciato, locale
        "http_ports": {"node": 8790},
    }
    assert hub.schedule_auto_pair(peer) is True
    await asyncio.sleep(0.05)
    assert calls and calls[0][0] == local
    assert calls[0][1] == 8790
    # nessun indirizzo locale = nodo remoto: nessun auto-accoppiamento
    remote = {**peer, "node_id": "nodo-remoto-x", "network": {"private_ip": "100.64.10.20"}}
    assert hub.schedule_auto_pair(remote) is False
