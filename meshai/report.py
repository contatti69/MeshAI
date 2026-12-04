"""Report dei job: JSON leggibile da macchina + Markdown leggibile (cap. 12.2).

Nessun dato personale e nessun segreto: solo job, topologia, misure con
provenienza, eventi e motivazione del degrado/errore. I report si possono
esportare e sono riproducibili (parametri + seed + piano).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .db import Database
from .models import JobView
from .paths import atomic_write_text


def build_report(db: Database, job: JobView, *, metrics_summary: dict[str, Any] | None = None) -> dict[str, Any]:
    events = [
        dict(row)
        for row in db.query(
            "SELECT at, kind, payload_json FROM job_events WHERE job_id=? ORDER BY id",
            (job.id,),
        )
    ]
    return {
        "schema": 1,
        "job": job.model_dump(),
        "measures": metrics_summary or {},
        "events": [
            {
                "at": event["at"],
                "kind": event["kind"],
                "payload": _safe_json(event["payload_json"]),
            }
            for event in events
        ],
        "notes": [
            "Le misure riportano sempre 'source': measured | simulated | heuristic.",
            "Valori null = metrica non misurabile (motivo nei notes delle misure).",
        ],
    }


def _safe_json(raw: str | None) -> Any:
    try:
        return json.loads(raw or "{}")
    except ValueError:  # pragma: no cover
        return {"raw": (raw or "")[:500]}


def report_markdown(report: dict[str, Any]) -> str:
    job = report.get("job", {})
    measures = report.get("measures", {})
    lines: list[str] = [
        f"# Report job {job.get('id', '?')}",
        "",
        f"- **Modello**: `{job.get('model_id')}`",
        f"- **Topologia**: {job.get('strategy')}",
        f"- **Stato**: {job.get('status')}",
        f"- **Privacy**: {job.get('privacy')}",
        f"- **ctx**: {job.get('ctx')}",
        f"- **Creato**: {job.get('created_at')}",
        f"- **Avviato**: {job.get('started_at') or '—'}",
        f"- **Terminato**: {job.get('ended_at') or '—'}",
        "",
    ]
    if job.get("degraded"):
        lines.append(f"> **Degrado dichiarato**: {job.get('degradation_reason')}")
        lines.append("")
    if job.get("error_code"):
        lines.append(f"> **Errore**: `{job.get('error_code')}` — {job.get('error_msg')}")
        lines.append("")
    stages = job.get("stages") or []
    if stages:
        lines += [
            "## Stage",
            "",
            "| # | Nodo | Device | Layer | Porta | VRAM stimata (GB) | Ready (ms) |",
            "|---|---|---|---|---|---|---|",
        ]
        for stage in stages:
            lines.append(
                f"| {stage.get('stage')} | {stage.get('node_id')} | {stage.get('device')} | "
                f"{stage.get('layers_from')}-{stage.get('layers_to')} | {stage.get('port') or '—'} | "
                f"{stage.get('expected_vram_gb') if stage.get('expected_vram_gb') is not None else '—'} | "
                f"{stage.get('ready_ms') if stage.get('ready_ms') is not None else '—'} |"
            )
        lines.append("")
    lines += [
        "## Misure",
        "",
        f"- tok/s: {_fmt(measures.get('tok_s'))}",
        f"- TTFT: {_fmt(measures.get('ttft_ms'))} ms",
        f"- TPOT: {_fmt(measures.get('tpot_ms'))} ms",
        f"- token out: {_fmt(measures.get('tokens_out'))}",
        f"- sorgenti: {measures.get('sources') or '—'}",
        "",
    ]
    for note in measures.get("notes") or []:
        lines.append(f"- _{note}_")
    explanation = (job.get("plan") or {}).get("explanation") or []
    if explanation:
        lines += ["", "## Perche' questa topologia", ""]
        lines += [f"- {item}" for item in explanation]
    warnings = (job.get("plan") or {}).get("warnings") or []
    if warnings:
        lines += ["", "## Avvisi", ""]
        lines += [f"- {item}" for item in warnings]
    lines += ["", "---", "", "_Report generato localmente da MeshAI: nessun dato inviato all'esterno._", ""]
    return "\n".join(lines)


def _fmt(value: Any) -> str:
    if value is None:
        return "non disponibile (null dichiarato)"
    return str(value)


def write_report(
    reports_dir: Path, report: dict[str, Any], *, job_id: str
) -> tuple[Path, Path]:
    """Scrive `reports/<job_id>.json` e `.md` in modo atomico."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / f"{job_id}.json"
    md_path = reports_dir / f"{job_id}.md"
    atomic_write_text(
        json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    )
    atomic_write_text(md_path, report_markdown(report))
    return json_path, md_path


def export_csv(report: dict[str, Any]) -> str:
    """CSV delle misure piatte (per foglio di calcolo)."""
    measures = report.get("measures", {})
    rows = ["metrica,valore,unita',fonte"]
    for metric, value in measures.items():
        if metric in ("per_node", "sources", "notes", "job_id", "simulated"):
            continue
        source = (measures.get("sources") or {}).get(metric, "null")
        rows.append(f"{metric},{'' if value is None else value},,{source}")
    for node_id, values in (measures.get("per_node") or {}).items():
        for metric, value in values.items():
            rows.append(f"{metric}@{node_id},{value},,measured")
    return "\n".join(rows) + "\n"
