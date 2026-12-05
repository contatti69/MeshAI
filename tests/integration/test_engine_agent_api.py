"""API di motore, primo avvio, repository e chat agentica (ASGI in-process)."""

from __future__ import annotations

import json

import pytest


@pytest.mark.asyncio
async def test_engine_setup_platform(hub_api, hub):
    engine = (await hub_api.get("/api/engine")).json()
    assert engine["platform"]["os"]
    assert engine["engine_dir"]
    assert "state" in engine
    assert engine["channel"] == "pinned"
    assert engine["auto_install"] is True

    setup = (await hub_api.get("/api/setup")).json()
    assert setup["setup"]["needs_setup"] is True
    assert setup["first_run"] == setup["setup"]["first_run"]
    assert setup["platform"]["local"]["class_id"]
    assert len(setup["platform"]["classes"]) == 7
    assert setup["engine"]["state"]["state"] in {"idle", "error", "installed"}

    platform = (await hub_api.get("/api/platform")).json()
    assert platform["local"]["class_id"]
    recommend = (await hub_api.get("/api/platform/recommend?class_id=gpu_entry&limit=3")).json()
    assert recommend["class_id"] == "gpu_entry"
    assert isinstance(recommend["models"], list)


@pytest.mark.asyncio
async def test_setup_storage_con_conferma(hub_api, hub, paths):
    target = paths.data_dir / "modelli-test"
    response = await hub_api.post(
        "/api/setup/storage",
        json={"models_dir": str(target), "max_gb": 12, "confirm": True},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["setup"]["storage_confirmed"] is True
    assert payload["setup"]["models_dir"] == str(target.resolve())
    assert hub.config.storage.confirmed is True
    assert hub.config.storage.max_gb == 12.0
    assert target.is_dir()
    # il wizard non viene più mostrato
    assert payload["status"]["setup"]["needs_setup"] is False


@pytest.mark.asyncio
async def test_setup_storage_percorso_non_scrivibile(hub_api, paths):
    invalid = str(paths.config_file)  # un file, non una directory
    response = await hub_api.post(
        "/api/setup/storage", json={"models_dir": invalid, "max_gb": 1, "confirm": True}
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "E_VALIDATION"


@pytest.mark.asyncio
async def test_repos_endpoints_offline(hub_api, hub, monkeypatch):
    repos = (await hub_api.get("/api/models/repos")).json()
    assert repos["enabled"] is True
    assert repos["models"] == 0

    def fake_refresh(force=False):
        hub.db.add_event("repos_refreshed", {"fake": True})
        return {"ok": True, "models": 0, "sources": [], "errors": []}

    monkeypatch.setattr(hub.repos, "refresh", fake_refresh)
    started = (await hub_api.post("/api/models/repos/refresh")).json()
    assert started["started"] is True
    remote = (await hub_api.get("/api/models/remote?class_id=local&limit=5")).json()
    assert remote["count"] == 0
    assert remote["profile"]["class_id"]

    missing = (await hub_api.post(
        "/api/models/remote/import", json={"repo_id": "x/y", "file": "z.gguf"}
    )).json()
    assert missing["error"]["code"] == "E_MODEL_NOT_FOUND"


@pytest.mark.asyncio
async def test_remote_models_parametri_dichiarati(hub_api, hub):
    """I parametri nel nome del file non vengono sovrascritti dalla stima."""
    hub.db.execute(
        "INSERT INTO repo_models(repo_id, file_path, url, bytes, quant, params_b, license, "
        "downloads, likes, sha256, source_id, fetched_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "unsloth/Qwen3.8-27B-GGUF",
            "MTP/mtp-Qwen3.8-27B-Q4_0.gguf",
            "https://huggingface.co/unsloth/Qwen3.8-27B-GGUF/resolve/main/x.gguf",
            1_369_590_656,
            "Q4_0",
            27.0,
            "apache-2.0",
            10,
            1,
            "b" * 64,
            "unsloth",
            "2026-12-05T00:00:00+00:00",
        ),
    )
    remote = (await hub_api.get("/api/models/remote?class_id=gpu_entry&limit=5")).json()
    entry = remote["models"][0]
    assert entry["file"].endswith("mtp-Qwen3.8-27B-Q4_0.gguf")
    assert entry["params_b"] == 27.0
    assert entry["tok_s"] and entry["tok_s"] > 0
    assert entry["source"] == "hf-api"
    # a parità di file, il 27B a 1.37 GB non è credibile: l'API non inventa i tok/s
    assert entry["tok_s"] < 100


@pytest.mark.asyncio
async def test_agent_tools_e_stream(hub_api, hub):
    tools = (await hub_api.get("/api/agent/tools")).json()
    names = {tool["name"] for tool in tools["tools"]}
    assert {"system_status", "list_nodes", "plan_model", "recommend_models"} <= names
    assert tools["engine"]["id"] == "llamacpp"
    assert "simulated" not in tools

    response = await hub_api.post(
        "/api/agent/chat",
        json={
            "messages": [{"role": "user", "content": "Che stato ha la mesh?"}],
            "tools": True,
        },
        timeout=60,
    )
    assert response.status_code == 200
    events = []
    for line in response.text.splitlines():
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    assert events, response.text[:400]
    assert events[0]["type"] == "start"
    assert "simulated" not in events[0]
    assert any(event["type"] == "final" for event in events)


@pytest.mark.asyncio
async def test_agent_tool_readonly(hub, hub_api):
    result, ok = await hub.agent._execute_tool("system_status", {})
    assert ok is True
    assert "engine" in result and "version" in result
    result, ok = await hub.agent._execute_tool("tool_inesistente", {})
    assert ok is False
    assert "sconosciuto" in result["error"].lower()
    nodes, ok = await hub.agent._execute_tool("list_nodes", {})
    assert ok is True
    assert nodes["nodes"]
