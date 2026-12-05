"""Test di sicurezza: autenticazione nodi, control plane, bind, segreti, input ostili."""

from __future__ import annotations

import re

import pytest

from meshai.errors import MeshError
from meshai.models_store import ModelStore
from tests.support import build_gguf, make_manifest, register_node


# ------------------------------------------------------- app del nodo ------
@pytest.mark.asyncio
async def test_nodo_senza_auth_401(node_api):
    response = await node_api.get("/node/manifest")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "E_AUTH"


@pytest.mark.asyncio
async def test_nodo_token_errato_401(node_state, node_api):
    node_state.psk = "a" * 64
    response = await node_api.get("/node/manifest", headers={"Authorization": "Bearer " + "b" * 64})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_nodo_token_corretto_200(node_state, node_api):
    node_state.psk = "a" * 64
    response = await node_api.get(
        "/node/manifest", headers={"Authorization": f"Bearer {node_state.psk}"}
    )
    assert response.status_code == 200
    assert response.json()["manifest"]["node_id"] == node_state.node_id


@pytest.mark.asyncio
async def test_nodo_health_pubblico_ma_senza_segreti(node_api):
    health = (await node_api.get("/node/health")).json()
    assert health["ok"] is True
    assert "psk" not in str(health).lower()


@pytest.mark.asyncio
async def test_prepare_porta_non_valida(node_state, node_api):
    node_state.psk = "a" * 64
    response = await node_api.post(
        "/node/prepare",
        json={"job_id": "j1", "port": 0},
        headers={"Authorization": f"Bearer {node_state.psk}"},
    )
    assert response.status_code in {400, 409}
    assert response.json()["error"]["code"] == "E_PORT_IN_USE"


class _FakeRpcSupervisor:
    """Supervisore RPC fittizio: registra avvii/stop senza processi reali."""

    def __init__(self) -> None:
        self.started: list[dict] = []
        self.stopped: list[tuple[str, bool]] = []

    def start(self, **kwargs) -> None:
        self.started.append(dict(kwargs))

    def stop(self, job_id: str, *, force: bool = False) -> None:
        self.stopped.append((job_id, force))

    def renew(self, job_id: str, lease_s: int) -> None:
        pass


@pytest.mark.asyncio
async def test_prepare_nodo_e_stop(node_state, node_api):
    node_state.psk = "a" * 64
    node_state.rpc = _FakeRpcSupervisor()
    headers = {"Authorization": f"Bearer {node_state.psk}"}
    prepared = await node_api.post(
        "/node/prepare", json={"job_id": "j1", "port": 59052, "device": "cpu"}, headers=headers
    )
    assert prepared.status_code == 200
    payload = prepared.json()
    assert payload["source"] == "measured"
    assert payload["engine"] == "llamacpp"
    assert payload["job_id"] == "j1"
    stopped = await node_api.post("/node/stop", json={"job_id": "j1"}, headers=headers)
    assert stopped.status_code == 200
    assert node_state.rpc.stopped == [("j1", False)]


# ---------------------------------------------------- control plane -------
@pytest.mark.asyncio
async def test_cp_health_pubblico(control_api):
    assert (await control_api.get("/cp/health")).json()["ok"] is True


@pytest.mark.asyncio
async def test_cp_codice_errato(control_api, hub):
    hub.pairing.generate_code()
    response = await control_api.post(
        "/cp/node/hello", json={"code": "00000000", "node_id": "nodo-ostile"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "E_PAIR_INVALID"


@pytest.mark.asyncio
async def test_cp_tentativi_limitati(control_api, hub):
    hub.pairing.generate_code()
    for _ in range(5):
        await control_api.post("/cp/node/hello", json={"code": "00000000", "node_id": "x"})
    response = await control_api.post("/cp/node/hello", json={"code": "00000000", "node_id": "x"})
    assert response.status_code == 429
    assert response.json()["error"]["code"] == "E_PAIR_ATTEMPTS"


@pytest.mark.asyncio
async def test_cp_pairing_e_heartbeat(control_api, hub):
    code = hub.pairing.generate_code().code
    hello = await control_api.post(
        "/cp/node/hello",
        json={"code": code, "node_id": "nodo-cp", "name": "Nodo CP"},
    )
    assert hello.status_code == 200
    payload = hello.json()
    assert payload["status"] == "pending"
    psk = payload["psk"]
    assert len(psk) == 64

    no_auth = await control_api.post(
        "/cp/node/heartbeat", json={"node_id": "nodo-cp", "resources": {}}
    )
    assert no_auth.status_code == 401

    heartbeat = await control_api.post(
        "/cp/node/heartbeat",
        json={"node_id": "nodo-cp", "resources": {"node_id": "nodo-cp", "ram_free_gb": 8.0}},
        headers={"Authorization": f"Bearer {psk}"},
    )
    assert heartbeat.status_code == 200
    assert heartbeat.json()["approved"] is False  # pending non approvato

    hub.registry.approve("nodo-cp")
    heartbeat2 = await control_api.post(
        "/cp/node/heartbeat",
        json={"node_id": "nodo-cp", "resources": {"node_id": "nodo-cp"}},
        headers={"Authorization": f"Bearer {psk}"},
    )
    assert heartbeat2.json()["approved"] is True
    assert heartbeat2.json()["status"] == "online"


@pytest.mark.asyncio
async def test_cp_heartbeat_nodo_revocato(control_api, hub):
    code = hub.pairing.generate_code().code
    payload = (
        await control_api.post("/cp/node/hello", json={"code": code, "node_id": "nodo-rev"})
    ).json()
    hub.registry.approve("nodo-rev")
    hub.registry.revoke("nodo-rev")
    response = await control_api.post(
        "/cp/node/heartbeat",
        json={"node_id": "nodo-rev", "resources": {}},
        headers={"Authorization": f"Bearer {payload['psk']}"},
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "E_NODE_NOT_FOUND"


@pytest.mark.asyncio
async def test_cp_manifest_autenticato(control_api, hub):
    code = hub.pairing.generate_code().code
    payload = (
        await control_api.post(
            "/cp/node/hello",
            json={"code": code, "node_id": "nodo-man", "manifest": make_manifest("nodo-man").model_dump(mode="json")},
        )
    ).json()
    manifest = await control_api.get(
        "/cp/node/manifest?node_id=nodo-man",
        headers={"Authorization": f"Bearer {payload['psk']}"},
    )
    assert manifest.status_code == 200
    assert manifest.json()["manifest"]["node_id"] == "nodo-man"
    missing = await control_api.get("/cp/node/manifest?node_id=nodo-man")
    assert missing.status_code == 401


# ------------------------------------------------------------ API hub ------
@pytest.mark.asyncio
async def test_api_hub_solo_loopback(hub_api):
    response = await hub_api.post("/api/settings", json={"network": {"gui_host": "0.0.0.0"}})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_VALIDATION"


@pytest.mark.asyncio
async def test_stop_ripetuto_non_rompe(hub_api):
    job = (
        await hub_api.post(
            "/v1/chat/completions",
            json={"model": "modello-test", "messages": [{"role": "user", "content": "x"}], "max_tokens": 4},
        )
    ).json()
    job_id = job["meshai"]["job_id"]
    assert (await hub_api.post(f"/api/jobs/{job_id}/stop")).status_code == 200
    assert (await hub_api.post(f"/api/jobs/{job_id}/stop")).status_code == 200


@pytest.mark.asyncio
async def test_payload_json_malformato(hub_api):
    response = await hub_api.post(
        "/v1/chat/completions",
        content=b"{non-json",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code in {400, 422}
    assert "error" in response.json()


# -------------------------------------------------------- input ostili -----
def test_import_non_copia_fuori_dalla_cartella_modelli(tmp_path, config, paths, db):
    strange = build_gguf(tmp_path / "..modello..gguf")
    store = ModelStore(config, paths, db)
    record = store.import_gguf(strange)
    from pathlib import Path

    destination = Path(record.path).resolve()
    assert paths.models_dir.resolve() in destination.parents
    assert "/" not in record.id and "\\" not in record.id


def test_slug_modello_senza_traversal(tmp_path, config, paths, db):
    source = build_gguf(tmp_path / "evil..name.gguf")
    store = ModelStore(config, paths, db)
    record = store.import_gguf(source)
    assert re.fullmatch(r"[a-z0-9-]+", record.id)


def test_nodo_finto_registrato_non_autentica_senza_psk(hub):
    register_node(hub, make_manifest("nodo-nopsk"))
    with pytest.raises(MeshError):
        # il nodo finto ha una PSK tecnica nel DB: autenticare con stringa vuota fallisce
        hub.pairing.authenticate("nodo-nopsk", "")

# ------------------------------------------------ auto-auth 0.2.5 -------
@pytest.mark.asyncio
async def test_auto_auth_locale_disattivabile(control_api, hub):
    hub.config.pairing.auto_local = False
    hub.pairing.config = hub.config
    response = await control_api.post(
        "/cp/node/hello", json={"auto": True, "node_id": "nodo-disabilitato"}
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "E_PAIR_CODE_REQUIRED"
    # il codice resta disponibile anche in locale (procedura manuale esplicita)
    code = hub.pairing.generate_code().code
    coded = await control_api.post(
        "/cp/node/hello", json={"code": code, "node_id": "nodo-disabilitato"}
    )
    assert coded.status_code == 200
    assert coded.json()["status"] == "pending"


@pytest.mark.asyncio
async def test_nodo_rifiuta_auto_pair_da_remoto(node_state):
    import httpx

    from meshai.node_agent import create_node_app

    transport = httpx.ASGITransport(
        app=create_node_app(node_state), client=("100.64.10.20", 4321)
    )
    async with httpx.AsyncClient(transport=transport, base_url="http://node") as client:
        response = await client.post(
            "/node/pair", json={"auto": True, "hub_url": "http://192.168.1.74:8789"}
        )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "E_PAIR_LOCAL_ONLY"


def test_nodo_dimentica_la_psk_quando_revocato(node_state):
    """Se l'hub revoca il nodo, il nodo non resta "accoppiato" a un hub che lo rifiuta."""
    import json

    from meshai.errors import MeshError
    from meshai.node_agent import _forget_pairing

    node_state.psk = "a" * 64
    node_state.hub_url = "http://192.168.1.55:8789"
    node_state.approved = True
    node_state.pairing_mode = "code"
    node_state.save()
    _forget_pairing(node_state, MeshError("E_NODE_NOT_FOUND"))
    assert node_state.paired is False
    assert node_state.psk == ""
    assert node_state.hub_url == ""
    assert node_state.approved is False
    assert node_state.pairing_mode == ""
    assert "revocato" in (node_state.last_pair_error or "").lower()
    saved = json.loads(node_state.paths.node_state_file.read_text(encoding="utf-8"))
    assert saved["psk"] == ""
    assert saved["hub_url"] == ""

