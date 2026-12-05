"""Repository GGUF: parsing dei nomi e cache nel DB (senza rete reale)."""

from __future__ import annotations

import json

import pytest

from meshai.config import default_config
from meshai.repocatalog import (
    HF_API,
    RepoCatalog,
    license_from_payload,
    params_from_filename,
    quant_from_filename,
    write_user_catalog,
)


class FakeResponse:
    def __init__(self, payload, status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, routes: dict[str, object], fail: bool = False) -> None:
        self.routes = routes
        self.fail = fail

    def get(self, url, params=None, headers=None, timeout=None):  # noqa: ANN001
        if self.fail:
            raise RuntimeError("rete non disponibile")
        if url in self.routes:
            return FakeResponse(self.routes[url])
        raise RuntimeError(f"URL non previsto: {url}")

    def close(self) -> None:
        pass


def _routes():
    models = [
        {
            "id": "bartowski/Qwen2.5-3B-Instruct-GGUF",
            "author": "bartowski",
            "downloads": 1234,
            "likes": 12,
            "cardData": {"license": "apache-2.0"},
            "tags": ["gguf", "license:apache-2.0"],
        }
    ]
    tree = [
        {"type": "file", "path": "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
         "size": 2_020_000_000, "lfs": {"oid": "a" * 64}},
        {"type": "file", "path": "mmproj-model-f16.gguf", "size": 500_000_000},
        {"type": "file", "path": "model-00001-of-00002.gguf", "size": 2_000_000_000},
        # non sono modelli completi: matrici di importanza e moduli MTP/draft
        {"type": "file", "path": "imatrix_unsloth.gguf", "size": 13_600_000},
        {"type": "file", "path": "MTP/mtp-Qwen2.5-3B-Q4_0.gguf", "size": 1_000_000_000},
        {"type": "file", "path": "README.md", "size": 1200},
    ]
    return {
        f"{HF_API}/models": models,
        f"{HF_API}/models/bartowski/Qwen2.5-3B-Instruct-GGUF/tree/main": tree,
    }


def _catalog(paths, db, monkeypatch, *, fail: bool = False) -> RepoCatalog:
    config = default_config()
    config.repositories.refresh_hours = 24
    config.repositories.sources = ["bartowski"]
    routes = _routes()
    catalog = RepoCatalog(config, db, client_factory=lambda: FakeClient(routes, fail=fail))
    return catalog


def test_parsing_nomi_gguf():
    assert quant_from_filename("Qwen2.5-3B-Instruct-Q4_K_M.gguf") == "Q4_K_M"
    assert quant_from_filename("model.Q8_0.gguf") == "Q8_0"
    assert quant_from_filename("Qwen3-8B-UD-Q4_K_XL.gguf") == "Q4_K_XL"
    assert quant_from_filename("modello.gguf") is None
    assert params_from_filename("Qwen2.5-3B-Instruct-Q4_K_M.gguf") == 3.0
    assert params_from_filename("atom-1.7B-Q4.gguf") == 1.7
    assert license_from_payload({"cardData": {"license": "mit"}}) == "mit"
    assert license_from_payload({"tags": ["license:apache-2.0"]}) == "apache-2.0"


def test_refresh_e_cache(paths, db, monkeypatch):
    catalog = _catalog(paths, db, monkeypatch)
    assert catalog.count() == 0
    assert catalog.needs_refresh() is True
    summary = catalog.refresh(force=True)
    assert summary["ok"] is True
    assert summary["models"] == 1  # mmproj, shard e README esclusi
    rows = catalog.models()
    assert len(rows) == 1
    row = rows[0]
    assert row["repo_id"] == "bartowski/Qwen2.5-3B-Instruct-GGUF"
    assert row["quant"] == "Q4_K_M"
    assert row["sha256"] == "a" * 64
    assert row["license"] == "apache-2.0"
    assert row["source"] == "hf-api"
    # la cache ora è fresca
    assert catalog.needs_refresh() is False
    # filtro per query
    assert catalog.models(query="qwen")[0]["quant"] == "Q4_K_M"
    assert catalog.models(query="nonesiste") == []
    sources = catalog.sources()
    assert sources and sources[0]["state"] == "ok"
    assert sources[0]["models"] == 1
    assert catalog.summary()["models"] == 1


def test_refresh_offline_mantiene_la_cache(paths, db, monkeypatch):
    catalog = _catalog(paths, db, monkeypatch)
    catalog.refresh(force=True)
    assert catalog.count() == 1
    offline = _catalog(paths, db, monkeypatch, fail=True)
    # stesso DB: la cache deve restare
    summary = offline.refresh(force=True)
    assert summary["ok"] is False
    assert summary["errors"]
    assert offline.count() == 1
    state = offline.sources()[0]
    assert state["state"] == "error"


def test_catalog_entry_e_catalogo_utente(paths, db, monkeypatch):
    catalog = _catalog(paths, db, monkeypatch)
    catalog.refresh(force=True)
    entry = catalog.catalog_entry("bartowski/Qwen2.5-3B-Instruct-GGUF", "Qwen2.5-3B-Instruct-Q4_K_M.gguf")
    assert entry["id"].startswith("hf-")
    assert entry["quant"] == "Q4_K_M"
    assert entry["bytes"] == 2_020_000_000
    assert entry["source_url"].startswith("https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF/resolve/main/")
    target = paths.models_dir
    target.mkdir(parents=True, exist_ok=True)
    path = write_user_catalog(target, entry)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["models"][0]["id"] == entry["id"]
    # idempotente: stesso id non duplica
    write_user_catalog(target, entry)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["models"]) == 1
    with pytest.raises(Exception):
        catalog.catalog_entry("bartowski/Sconosciuto", "x.gguf")
