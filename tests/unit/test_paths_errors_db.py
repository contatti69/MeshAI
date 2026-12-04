"""Test percorsi, errori tipizzati e persistenza SQLite."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from meshai.db import Database
from meshai.errors import ERRORS, MeshError, error
from meshai.paths import atomic_write_text, resolve_paths


# ---------------------------------------------------------------- percorsi --
def test_paths_sotto_meshai_home(temp_home):
    paths = resolve_paths()
    assert paths.config_file == temp_home / "config.toml"
    assert paths.data_dir == temp_home
    assert paths.models_dir == temp_home / "models"
    assert paths.logs_dir == temp_home / "logs"
    assert paths.db_file == temp_home / "meshai.db"


def test_paths_models_override(temp_home, monkeypatch, tmp_path):
    custom = tmp_path / "modelli"
    monkeypatch.setenv("MESHAI_MODELS", str(custom))
    assert resolve_paths().models_dir == custom


def test_paths_ensure_crea_directory(paths):
    paths.ensure()
    for directory in (paths.models_dir, paths.logs_dir, paths.cache_dir, paths.reports_dir, paths.engine_dir):
        assert directory.is_dir()


def test_atomic_write_text(paths):
    target = paths.data_dir / "sub" / "file.txt"
    atomic_write_text(target, "contenuto")
    assert target.read_text(encoding="utf-8") == "contenuto"
    assert not list(target.parent.glob(".tmp-*"))


# ----------------------------------------------------------------- errori --
def test_tutti_i_codici_hanno_forma_stabile():
    assert len(ERRORS) >= 30
    for code, info in ERRORS.items():
        assert code.startswith("E_")
        assert info.it and info.en
        assert info.remediation_it and info.remediation_en
        assert 400 <= info.http_status <= 507


def test_mesh_error_serializzazione():
    exc = MeshError("E_JOB_NOT_FOUND")
    payload = exc.to_dict()
    assert payload["error"]["code"] == "E_JOB_NOT_FOUND"
    assert payload["error"]["type"] == "meshai_error"
    assert payload["error"]["retryable"] is False
    assert exc.http_status == 404
    english = exc.to_dict("en")
    assert "not found" in english["error"]["message"].lower()


def test_mesh_error_con_parametri():
    exc = error("E_VRAM_INSUFFICIENT")
    assert "VRAM" in exc.message()
    assert exc.retryable is False
    assert error("E_TIMEOUT").retryable is True


def test_codice_sconosciuto_rifiutato():
    with pytest.raises(ValueError):
        MeshError("E_INESISTENTE")


# -------------------------------------------------------------------- db --
def test_migrazione_idempotente(db):
    assert db.schema_version() == 1
    assert db.migrate() == 1
    assert db.migrate() == 1


def test_tabelle_principali(db):
    rows = db.query("SELECT name FROM sqlite_master WHERE type='table'")
    names = {row["name"] for row in rows}
    attese = {
        "meta", "nodes", "node_secrets", "models", "jobs", "job_stages",
        "job_events", "reservations", "usage", "metrics", "bench", "events", "pair_codes",
    }
    assert attese <= names


def test_meta_get_set(db):
    assert db.get_meta("mai") is None
    db.set_meta("chiave", "valore")
    assert db.get_meta("chiave") == "valore"
    db.set_meta("chiave", "altro")
    assert db.get_meta("chiave") == "altro"


def test_eventi(db):
    db.add_event("test_event", {"a": 1}, actor="test")
    events = db.recent_events(limit=5)
    assert events[0]["kind"] == "test_event"
    assert events[0]["payload"] == {"a": 1}


def test_retention_rimuove_vecchi(db):
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat(timespec="seconds")
    db.execute(
        "INSERT INTO jobs(id, model_id, strategy, status, created_at) VALUES(?,?,?,?,?)",
        ("job-vecchio", "m", "single", "stopped", old),
    )
    db.execute(
        "INSERT INTO events(at, kind, actor, payload_json) VALUES(?,?,?,?)",
        (old, "vecchio", "test", json.dumps({})),
    )
    db.cleanup_retention(keep_jobs_days=30, keep_logs_days=14)
    assert db.query_one("SELECT id FROM jobs WHERE id='job-vecchio'") is None
    assert db.query_one("SELECT kind FROM events WHERE kind='vecchio'") is None


def test_transazione_rollback(db):
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute("INSERT INTO meta(key, value) VALUES('x','1')")
            raise RuntimeError("boom")
    assert db.get_meta("x") is None


def test_wal_attivo(db):
    assert str(db.scalar("PRAGMA journal_mode")).lower() == "wal"


def test_integrity_check(db):
    assert str(db.scalar("PRAGMA integrity_check")).lower() == "ok"


def test_riapertura_db_preserva_dati(paths):
    paths.ensure()
    first = Database(paths.db_file)
    first.set_meta("persistente", "si")
    first.close()
    second = Database(paths.db_file)
    try:
        assert second.get_meta("persistente") == "si"
    finally:
        second.close()
