"""Fixture condivise dei test (unità, integrazione, sicurezza, E2E)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# rende importabile il package durante `pytest` anche senza install
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# `--basetemp=.tmp/pytest-temp`: assicura la cartella padre (pytest crea solo
# la foglia e su Windows non crea i genitori mancanti). `.tmp/` e' in .gitignore.
(ROOT / ".tmp").mkdir(exist_ok=True)

from tests.support import free_port, write_config_file  # noqa: E402


@pytest.fixture()
def temp_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("MESHAI_HOME", str(home))
    monkeypatch.delenv("MESHAI_CONFIG", raising=False)
    monkeypatch.delenv("MESHAI_MODELS", raising=False)
    return home


@pytest.fixture()
def paths(temp_home):
    from meshai.paths import resolve_paths

    return resolve_paths()


@pytest.fixture()
def ports():
    return {
        "gui": free_port(),
        "control": free_port(),
        "node": free_port(),
    }


@pytest.fixture()
def hub_home(temp_home, ports):
    write_config_file(
        temp_home,
        gui_port=ports["gui"],
        control_port=ports["control"],
        node_port=ports["node"],
    )
    return temp_home


@pytest.fixture()
def config(paths, hub_home):
    from meshai.config import load_config

    return load_config(paths)


@pytest.fixture()
def db(paths):
    from meshai.db import Database

    paths.ensure()
    database = Database(paths.db_file)
    yield database
    database.close()


@pytest.fixture()
def secrets_store(paths):
    from meshai.secrets import SecretStore

    return SecretStore(paths.secret_file)


@pytest.fixture()
def pairing(db, secrets_store, config):
    from meshai.pairing import PairingManager

    return PairingManager(db, secrets_store, config, control_host="127.0.0.1", control_port=8789)


@pytest.fixture()
def registry(db, pairing):
    from meshai.registry import NodeRegistry

    return NodeRegistry(db, pairing)


@pytest.fixture()
def hub(paths, config):
    """Servizi hub completi con il motore di test e un modello GGUF fittizio.

    Il prodotto non ha piu' un motore simulato: la suite inietta `FakeEngine`
    (stessa interfaccia di llama.cpp) e un modello con file GGUF reale ma vuoto,
    cosi' orchestrazione, streaming e misure restano verificabili senza pesi.
    """
    from meshai.hub import build_hub
    from tests.fake_engine import FakeEngine
    from tests.support import install_fake_model

    services = build_hub(config, paths, engine=FakeEngine())
    install_fake_model(services)
    yield services
    try:
        services.db.close()
    except Exception:  # pragma: no cover
        pass


@pytest.fixture()
async def hub_api(hub):
    """Client ASGI in-process dell'app hub (GUI + /api + /v1)."""
    import httpx

    from meshai.api.app import create_hub_app

    app = create_hub_app(hub)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hub") as client:
        yield client


@pytest.fixture()
async def control_api(hub):
    """Client ASGI in-process del control plane dell'hub."""
    import httpx

    from meshai.api.control import create_control_app

    app = create_control_app(hub)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://cp") as client:
        yield client


@pytest.fixture()
def node_state(config, paths):
    from meshai.node_agent import load_state

    return load_state(config, paths)


@pytest.fixture()
async def node_api(node_state):
    import httpx

    from meshai.node_agent import create_node_app

    app = create_node_app(node_state)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://node") as client:
        yield client
