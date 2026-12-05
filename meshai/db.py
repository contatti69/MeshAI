"""Persistenza SQLite dell'hub: schema, migrazioni idempotenti, WAL (cap. 12).

Regole:
* migrazioni **idempotenti** con `schema_version`; mai `DROP`, solo `CREATE`
  e `ALTER TABLE ... ADD COLUMN` guardati;
* WAL, transazioni brevi, connessioni chiuse;
* nessun `null` ambiguo: la provenienza delle misure sta in `source`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Sequence

SCHEMA_VERSION = 2

_TABLE_STATEMENTS: list[str] = [
    """CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS nodes (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL DEFAULT '',
        os TEXT,
        arch TEXT,
        psk_fingerprint TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        sovereignty TEXT NOT NULL DEFAULT 'open',
        limits_json TEXT NOT NULL DEFAULT '{}',
        manifest_json TEXT,
        last_seen TEXT,
        approved_at TEXT,
        created_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS node_secrets (
        node_id TEXT PRIMARY KEY,
        psk_enc TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS models (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        path TEXT NOT NULL,
        bytes INTEGER,
        sha256 TEXT,
        quant TEXT,
        layers INTEGER,
        hidden INTEGER,
        n_heads INTEGER,
        n_kv_heads INTEGER,
        ctx_max INTEGER,
        license TEXT,
        license_accepted INTEGER NOT NULL DEFAULT 0,
        source TEXT,
        meta_json TEXT,
        installed_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS jobs (
        id TEXT PRIMARY KEY,
        model_id TEXT NOT NULL,
        strategy TEXT NOT NULL,
        topology_json TEXT,
        status TEXT NOT NULL,
        privacy TEXT NOT NULL DEFAULT 'lan',
        ctx INTEGER,
        params_json TEXT,
        created_at TEXT NOT NULL,
        started_at TEXT,
        ended_at TEXT,
        error_code TEXT,
        error_msg TEXT,
        degraded INTEGER NOT NULL DEFAULT 0,
        degradation_reason TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS job_stages (
        job_id TEXT NOT NULL,
        stage INTEGER NOT NULL,
        node_id TEXT NOT NULL,
        device TEXT,
        layers_from INTEGER,
        layers_to INTEGER,
        port INTEGER,
        status TEXT NOT NULL DEFAULT 'pending',
        expected_vram_gb REAL,
        ready_ms INTEGER,
        load_ms INTEGER,
        node_local INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (job_id, stage)
    )""",
    """CREATE TABLE IF NOT EXISTS job_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        payload_json TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS reservations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        node_id TEXT,
        job_id TEXT,
        vram_gb REAL,
        ram_gb REAL,
        slots INTEGER NOT NULL DEFAULT 1,
        expires_at TEXT,
        status TEXT NOT NULL DEFAULT 'held'
    )""",
    """CREATE TABLE IF NOT EXISTS usage (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        node_id TEXT,
        model_id TEXT,
        job_id TEXT,
        at TEXT,
        seconds REAL,
        tokens_in INTEGER,
        tokens_out INTEGER,
        source TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS metrics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT,
        node_id TEXT,
        metric TEXT NOT NULL,
        value REAL,
        unit TEXT,
        source TEXT,
        at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS bench (
        id TEXT PRIMARY KEY,
        model_id TEXT,
        strategy TEXT,
        nodes_json TEXT,
        tok_s REAL,
        ttft_ms REAL,
        speedup REAL,
        config_json TEXT,
        at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        at TEXT NOT NULL,
        kind TEXT NOT NULL,
        actor TEXT,
        payload_json TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS pair_codes (
        code_hash TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used INTEGER NOT NULL DEFAULT 0,
        attempts INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_nodes_status ON nodes(status)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_job_events_job ON job_events(job_id, at)",
    "CREATE INDEX IF NOT EXISTS idx_metrics_job ON metrics(job_id, metric)",
    "CREATE INDEX IF NOT EXISTS idx_events_at ON events(at)",
    "CREATE INDEX IF NOT EXISTS idx_usage_at ON usage(at)",
]

MIGRATIONS: list[tuple[int, list[str]]] = [
    (1, _TABLE_STATEMENTS),
    (
        2,
        [
            """CREATE TABLE IF NOT EXISTS engine_packs (
                build_id TEXT PRIMARY KEY,
                os TEXT,
                arch TEXT,
                variant TEXT,
                version TEXT,
                path TEXT,
                sha256 TEXT,
                state TEXT NOT NULL DEFAULT 'installed',
                manifest_json TEXT NOT NULL DEFAULT '{}',
                installed_at TEXT
            )""",
            """CREATE TABLE IF NOT EXISTS repo_sources (
                id TEXT PRIMARY KEY,
                author TEXT,
                label TEXT,
                state TEXT NOT NULL DEFAULT 'idle',
                last_refresh TEXT,
                last_error TEXT,
                models_count INTEGER NOT NULL DEFAULT 0
            )""",
            """CREATE TABLE IF NOT EXISTS repo_models (
                repo_id TEXT NOT NULL,
                file_path TEXT NOT NULL,
                url TEXT NOT NULL,
                bytes INTEGER,
                quant TEXT,
                params_b REAL,
                license TEXT,
                downloads INTEGER,
                likes INTEGER,
                sha256 TEXT,
                source_id TEXT,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (repo_id, file_path)
            )""",
            "CREATE INDEX IF NOT EXISTS idx_repo_models_bytes ON repo_models(bytes)",
            "CREATE INDEX IF NOT EXISTS idx_repo_models_quant ON repo_models(quant)",
        ],
    ),
]


def utcnow_iso() -> str:
    """Timestamp ISO-8601 in UTC (formato stabile per DB e API)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    """Connessione SQLite thread-safe con helper di query."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
        self.migrate()

    # -- infrastruttura ------------------------------------------------------
    @property
    def connection(self) -> sqlite3.Connection:
        return self._conn

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    # -- migrazioni ----------------------------------------------------------
    def schema_version(self) -> int:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT value FROM meta WHERE key='schema_version'"
                ).fetchone()
            except sqlite3.OperationalError:
                # DB nuovo: la tabella `meta` non esiste ancora.
                return 0
        return int(row["value"]) if row else 0

    def migrate(self) -> int:
        """Applica le migrazioni mancanti; idempotente e non distruttiva."""
        current = self.schema_version()
        if current >= SCHEMA_VERSION:
            return current
        for version, statements in MIGRATIONS:
            if version <= current:
                continue
            with self.transaction() as conn:
                for statement in statements:
                    conn.execute(statement)
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(version),),
                )
            current = version
        return current

    # -- helper query --------------------------------------------------------
    def execute(self, sql: str, params: Sequence[Any] | None = None) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._conn.execute(sql, tuple(params or ()))
            self._conn.commit()
            return cursor

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, [tuple(row) for row in rows])
            self._conn.commit()

    def query(self, sql: str, params: Sequence[Any] | None = None) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params or ())).fetchall())

    def query_one(self, sql: str, params: Sequence[Any] | None = None) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, tuple(params or ())).fetchone()

    def scalar(self, sql: str, params: Sequence[Any] | None = None) -> Any:
        row = self.query_one(sql, params)
        return row[0] if row else None

    # -- meta ----------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.query_one("SELECT value FROM meta WHERE key=?", (key,))
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )

    # -- eventi --------------------------------------------------------------
    def add_event(
        self,
        kind: str,
        payload: dict[str, Any] | None = None,
        actor: str = "system",
    ) -> None:
        self.execute(
            "INSERT INTO events(at, kind, actor, payload_json) VALUES(?,?,?,?)",
            (utcnow_iso(), kind, actor, json.dumps(payload or {}, ensure_ascii=False)),
        )

    def recent_events(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT id, at, kind, actor, payload_json FROM events ORDER BY id DESC LIMIT ?",
            (int(limit),),
        )
        return [
            {
                "id": row["id"],
                "at": row["at"],
                "kind": row["kind"],
                "actor": row["actor"],
                "payload": json.loads(row["payload_json"] or "{}"),
            }
            for row in rows
        ]

    # -- retention -----------------------------------------------------------
    def cleanup_retention(self, *, keep_jobs_days: int = 30, keep_logs_days: int = 14) -> None:
        """Rimuove job/eventi vecchi oltre la retention configurata."""
        from datetime import timedelta

        cutoff_jobs = (
            datetime.now(timezone.utc) - timedelta(days=int(keep_jobs_days))
        ).isoformat(timespec="seconds")
        cutoff_events = (
            datetime.now(timezone.utc) - timedelta(days=int(keep_logs_days))
        ).isoformat(timespec="seconds")
        self.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff_jobs,))
        self.execute("DELETE FROM job_events WHERE at < ?", (cutoff_jobs,))
        self.execute("DELETE FROM metrics WHERE at < ?", (cutoff_jobs,))
        self.execute("DELETE FROM events WHERE at < ?", (cutoff_events,))
