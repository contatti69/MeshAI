"""Misure: raccolta, aggregazione, baseline e speedup (cap. 16).

Regola RT5: ogni numero ha una `source`; se una metrica non e' misurabile si
registra `null` **con il motivo**, mai una stima spacciata per misura. Lo
speedup esiste solo se c'e' una baseline single misurata per lo stesso modello.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import Database, utcnow_iso
from .models import BenchResult, MetricsPoint


class MetricsCollector:
    """Registra e aggrega le serie di misure del DB."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # -- scrittura -----------------------------------------------------------
    def record(
        self,
        *,
        job_id: str | None,
        node_id: str | None,
        metric: str,
        value: float | None,
        unit: str | None = None,
        source: str = "measured",
        at: str | None = None,
    ) -> None:
        self.db.execute(
            "INSERT INTO metrics(job_id, node_id, metric, value, unit, source, at) "
            "VALUES(?,?,?,?,?,?,?)",
            (job_id, node_id, metric, value, unit, source, at or utcnow_iso()),
        )

    def record_many(self, points: list[MetricsPoint]) -> None:
        self.db.executemany(
            "INSERT INTO metrics(job_id, node_id, metric, value, unit, source, at) "
            "VALUES(?,?,?,?,?,?,?)",
            [
                (p.job_id, p.node_id, p.metric, p.value, p.unit, p.source, p.at)
                for p in points
            ],
        )

    # -- lettura -------------------------------------------------------------
    def series(self, job_id: str, metric: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM metrics WHERE job_id=?"
        params: list[Any] = [job_id]
        if metric:
            sql += " AND metric=?"
            params.append(metric)
        sql += " ORDER BY id"
        return [dict(row) for row in self.db.query(sql, params)]

    def latest_value(self, job_id: str, metric: str) -> float | None:
        row = self.db.query_one(
            "SELECT value FROM metrics WHERE job_id=? AND metric=? "
            "ORDER BY id DESC LIMIT 1",
            (job_id, metric),
        )
        return row["value"] if row else None

    def job_summary(self, job_id: str) -> dict[str, Any]:
        """Riepilogo misure del job con provenienza e valori `null` motivati."""
        rows = self.series(job_id)
        summary: dict[str, Any] = {
            "job_id": job_id,
            "tok_s": None,
            "ttft_ms": None,
            "tpot_ms": None,
            "load_ms": None,
            "tokens_out": None,
            "tokens_in": None,
            "sources": {},
            "per_node": {},
            "notes": [],
        }
        per_node: dict[str, dict[str, Any]] = {}
        for row in rows:
            node = row.get("node_id") or "hub"
            per_node.setdefault(node, {})
            if row["value"] is not None:
                per_node[node][row["metric"]] = row["value"]
                summary["sources"][row["metric"]] = row["source"] or "measured"
        summary["per_node"] = {
            node: {metric: value for metric, value in values.items()}
            for node, values in per_node.items()
        }
        for metric in ("tok_s", "ttft_ms", "tpot_ms", "load_ms", "tokens_out", "tokens_in"):
            summary[metric] = self.latest_value(job_id, metric)
        if summary["tok_s"] is None:
            summary["notes"].append(
                "tok/s non disponibile: metrica non rilevata per questo job (null dichiarato)"
            )
        if summary["ttft_ms"] is None:
            summary["notes"].append("TTFT non disponibile per questo job")
        simulated = any(source == "simulated" for source in summary["sources"].values())
        summary["simulated"] = simulated
        return summary

    def aggregates(self, hours: int = 24) -> dict[str, Any]:
        since = (datetime.now(timezone.utc) - timedelta(hours=int(hours))).isoformat(timespec="seconds")
        rows = self.db.query(
            "SELECT job_id, metric, AVG(value) AS avg_value, MAX(value) AS max_value, "
            "COUNT(*) AS samples FROM metrics WHERE at >= ? "
            "GROUP BY job_id, metric ORDER BY job_id",
            (since,),
        )
        jobs: dict[str, dict[str, Any]] = {}
        for row in rows:
            jobs.setdefault(
                row["job_id"] or "hub",
                {"job_id": row["job_id"], "metrics": {}},
            )["metrics"][row["metric"]] = {
                "avg": row["avg_value"],
                "max": row["max_value"],
                "samples": row["samples"],
            }
        return {"hours": hours, "jobs": list(jobs.values())}

    # -- baseline e speedup --------------------------------------------------
    def record_bench(
        self,
        *,
        model_id: str,
        strategy: str,
        nodes: list[str],
        tok_s: float | None,
        ttft_ms: float | None,
        speedup: float | None,
        config: dict[str, Any] | None = None,
    ) -> BenchResult:
        result = BenchResult(
            id=f"bench-{uuid.uuid4().hex[:12]}",
            model_id=model_id,
            strategy=strategy,
            nodes=nodes,
            tok_s=round(tok_s, 2) if tok_s is not None else None,
            ttft_ms=round(ttft_ms, 1) if ttft_ms is not None else None,
            speedup=round(speedup, 3) if speedup is not None else None,
            config=config or {},
        )
        self.db.execute(
            "INSERT INTO bench(id, model_id, strategy, nodes_json, tok_s, ttft_ms, "
            "speedup, config_json, at) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                result.id,
                result.model_id,
                result.strategy,
                json.dumps(result.nodes),
                result.tok_s,
                result.ttft_ms,
                result.speedup,
                json.dumps(result.config, ensure_ascii=False),
                result.at,
            ),
        )
        return result

    def baseline(self, model_id: str, *, strategy: str = "single") -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT * FROM bench WHERE model_id=? AND strategy=? AND tok_s IS NOT NULL "
            "ORDER BY at DESC LIMIT 1",
            (model_id, strategy),
        )
        if row is None:
            return None
        return {
            "id": row["id"],
            "strategy": row["strategy"],
            "tok_s": row["tok_s"],
            "ttft_ms": row["ttft_ms"],
            "at": row["at"],
            "nodes": json.loads(row["nodes_json"] or "[]"),
        }

    def speedup_for(
        self, model_id: str, tok_s: float | None, *, strategy: str = "pp"
    ) -> dict[str, Any]:
        """Speedup = tok/s distribuito / baseline single (o `null` + motivo)."""
        baseline = self.baseline(model_id)
        if tok_s is None:
            return {
                "value": None,
                "baseline": baseline,
                "reason": "tok/s distribuito non misurato: speedup non calcolabile",
            }
        if baseline is None or not baseline.get("tok_s"):
            return {
                "value": None,
                "baseline": None,
                "reason": (
                    "baseline single-node assente per questo modello: "
                    "esegui 'meshai bench --model <id>' per confrontare"
                ),
            }
        value = tok_s / float(baseline["tok_s"])
        return {
            "value": round(value, 3),
            "baseline": baseline,
            "reason": None,
            "formula": "tok_s_distribuito / tok_s_baseline_single",
        }

    def recent_bench(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self.db.query(
            "SELECT * FROM bench ORDER BY at DESC LIMIT ?", (int(limit),)
        )
        return [
            {
                "id": row["id"],
                "model_id": row["model_id"],
                "strategy": row["strategy"],
                "nodes": json.loads(row["nodes_json"] or "[]"),
                "tok_s": row["tok_s"],
                "ttft_ms": row["ttft_ms"],
                "speedup": row["speedup"],
                "config": json.loads(row["config_json"] or "{}"),
                "at": row["at"],
            }
            for row in rows
        ]
