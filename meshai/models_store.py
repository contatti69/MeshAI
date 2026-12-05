"""Modelli: catalogo curato, download con ripresa, import GGUF, verifica (cap. 7).

Regole:
* il download richiede la **licenza accettata** prima di iniziare;
* lo sha256 e' obbligatorio: se non e' dichiarato nel catalogo viene risolto dalla
  fonte ufficiale; se non e' risolvibile il download viene **rifiutato**
  (`E_CHECKSUM_UNAVAILABLE`), mai accettato senza verifica;
* l'import locale legge i metadati GGUF reali e genera il sidecar;
* non esistono modelli dimostrativi: ogni modello installato ha un file GGUF reale
  su disco (il motore simulato e' stato rimosso).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
from pathlib import Path
from typing import Any

from .config import Config, effective_models_dir
from .db import Database, utcnow_iso
from .downloader import Progress, download_with_resume, remote_sha256
from .errors import MeshError
from .gguf import quant_from_file_type, read_model_meta
from .models import CatalogEntry, ModelMeta, ModelRecord
from .paths import Paths, atomic_write_text

_CATALOG_FILE = Path(__file__).with_name("catalog") / "models.json"


def _hash_file(path: Path, *, chunk: int = 4 * 1024 * 1024) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(chunk), b""):
            hasher.update(block)
    return hasher.hexdigest()


class ModelStore:
    def __init__(self, config: Config, paths: Paths, db: Database, *, engine_id: str = "llamacpp") -> None:
        self.config = config
        self.paths = paths
        self.db = db
        self.engine_id = engine_id
        self._downloads: dict[str, Progress] = {}
        self._download_lock = threading.Lock()

    # -- carts -----------------------------------------------------------------
    @property
    def models_dir(self) -> Path:
        return effective_models_dir(self.config, self.paths)

    def catalog(self) -> list[CatalogEntry]:
        entries: list[CatalogEntry] = []
        for path in (_CATALOG_FILE, self.models_dir / "catalog.user.json"):
            if not path.is_file():
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:  # pragma: no cover
                raise MeshError("E_VALIDATION", detail=f"catalogo non valido {path}: {exc}") from exc
            for item in raw.get("models", []):
                entries.append(CatalogEntry.model_validate(item))
        return entries

    def catalog_entry(self, model_id: str) -> CatalogEntry:
        for entry in self.catalog():
            if entry.id == model_id:
                return entry
        raise MeshError("E_MODEL_NOT_FOUND")

    def installed(self) -> list[ModelRecord]:
        rows = self.db.query("SELECT * FROM models ORDER BY installed_at DESC")
        return [self._row_to_record(row) for row in rows]

    def get(self, model_id: str) -> ModelRecord:
        row = self.db.query_one("SELECT * FROM models WHERE id=?", (model_id,))
        if row is None:
            raise MeshError("E_MODEL_NOT_FOUND")
        return self._row_to_record(row)

    def model_path(self, record: ModelRecord) -> Path | None:
        if not record.path:
            return None
        return Path(record.path)

    def file_ok(self, record: ModelRecord) -> bool:
        path = self.model_path(record)
        if path is None:
            return False
        return path.is_file()

    # -- licenza --------------------------------------------------------------
    def _accepted_licenses(self) -> list[str]:
        raw = self.db.get_meta("accepted_licenses", "[]") or "[]"
        try:
            return list(json.loads(raw))
        except ValueError:  # pragma: no cover
            return []

    def license_accepted(self, model_id: str) -> bool:
        return model_id in self._accepted_licenses()

    def accept_license(self, model_id: str) -> None:
        entry = self.catalog_entry(model_id)
        accepted = self._accepted_licenses()
        if model_id not in accepted:
            accepted.append(model_id)
            self.db.set_meta("accepted_licenses", json.dumps(accepted))
        self.db.execute(
            "UPDATE models SET license_accepted=1 WHERE id=?", (model_id,)
        )
        self.db.add_event("model_license_accepted", {"model_id": model_id, "license": entry.license})

    # -- import ---------------------------------------------------------------
    def import_gguf(
        self,
        path: str | Path,
        *,
        license_name: str = "sconosciuta",
        accept: bool = True,
        copy: bool = True,
    ) -> ModelRecord:
        source = Path(path).expanduser()
        if not source.is_file():
            raise MeshError("E_MODEL_FILE_MISSING", detail=f"file non trovato: {source}")
        if source.suffix.lower() != ".gguf":
            raise MeshError("E_VALIDATION", detail="il file importato deve essere .gguf")
        try:
            meta, _ = read_model_meta(source, strict=False)
        except MeshError:
            meta = ModelMeta(source="gguf:unreadable")
        destination = source
        if copy:
            destination = self.models_dir / "imported" / source.name
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists() or destination.stat().st_size != source.stat().st_size:
                shutil.copyfile(source, destination)
        record = ModelRecord(
            id=_slug(destination.stem),
            name=destination.stem,
            path=str(destination),
            bytes=destination.stat().st_size,
            sha256=_hash_file(destination),
            quant=quant_from_file_type(meta.file_type) or _quant_from_name(destination.name),
            meta=meta,
            license=license_name,
            license_accepted=accept,
            source=f"import:{source.name}",
        )
        if record.meta.n_layers is None:
            self.db.add_event(
                "model_import_meta_missing",
                {"model_id": record.id, "file": destination.name},
            )
        self._upsert(record)
        self._write_sidecar(destination, record)
        self.db.add_event("model_imported", {"model_id": record.id, "bytes": record.bytes})
        return record

    # -- download -------------------------------------------------------------
    def download_status(self, model_id: str) -> dict[str, Any]:
        with self._download_lock:
            progress = self._downloads.get(model_id)
        if progress is None:
            return {"model_id": model_id, "state": "idle"}
        state = "failed" if progress.error else ("cancelled" if progress.cancelled else "downloading")
        return {"model_id": model_id, "state": state, **progress.as_dict()}

    def cancel_download(self, model_id: str) -> None:
        with self._download_lock:
            progress = self._downloads.get(model_id)
        if progress is not None:
            progress.cancelled = True

    def download(self, model_id: str) -> ModelRecord:
        """Scarica (o riprende) un modello del catalogo. Bloccante: usare un thread."""
        entry = self.catalog_entry(model_id)
        if entry.license and not self.license_accepted(model_id):
            raise MeshError(
                "E_VALIDATION",
                detail=(
                    f"licenza '{entry.license}' non accettata: accetta la licenza "
                    "(API POST /api/models/{id}/accept-license o GUI) prima del download"
                ),
            )
        expected_sha = entry.sha256 or remote_sha256(entry.source_url)
        if not expected_sha:
            raise MeshError(
                "E_CHECKSUM_UNAVAILABLE",
                detail=f"nessuno sha256 ufficiale disponibile per {entry.id}",
            )
        destination = (
            self.models_dir
            / (entry.org or "imported")
            / entry.id
            / (entry.file_name or f"{entry.id}.gguf")
        )
        if destination.exists():
            if expected_sha and _hash_file(destination) == expected_sha:
                return self.get(entry.id)
        if entry.bytes:
            free = shutil.disk_usage(str(self.models_dir)).free
            if free < int(entry.bytes * 1.1):
                raise MeshError(
                    "E_DISK_SPACE",
                    detail=(
                        f"servono circa {round(entry.bytes / 1e9, 1)} GB, "
                        f"liberi {round(free / 1e9, 1)} GB in {self.models_dir}"
                    ),
                )
            limit_gb = float(getattr(self.config.storage, "max_gb", 0.0) or 0.0)
            if limit_gb > 0:
                used = sum(int(record.bytes or 0) for record in self.installed())
                need_gb = (used + int(entry.bytes)) / 1e9
                if need_gb > limit_gb:
                    raise MeshError(
                        "E_DISK_SPACE",
                        detail=(
                            f"il download porterebbe i modelli a {round(need_gb, 1)} GB, "
                            f"oltre il limite configurato di {round(limit_gb, 1)} GB "
                            "(storage.max_gb in Impostazioni o nel primo avvio)"
                        ),
                    )
        self.models_dir.mkdir(parents=True, exist_ok=True)
        progress = Progress(total_bytes=entry.bytes)
        with self._download_lock:
            self._downloads[model_id] = progress
        self.db.add_event("model_download_started", {"model_id": model_id, "url": entry.source_url})
        try:
            download_with_resume(
                entry.source_url,
                destination,
                expected_sha256=expected_sha,
                progress=progress,
            )
            meta, _ = read_model_meta(destination, strict=False)
            record = ModelRecord(
                id=entry.id,
                name=entry.name,
                path=str(destination),
                bytes=destination.stat().st_size,
                sha256=expected_sha,
                quant=entry.quant or quant_from_file_type(meta.file_type),
                meta=meta,
                license=entry.license,
                license_accepted=True,
                source=entry.source_url,
            )
            self._upsert(record)
            self._write_sidecar(destination, record)
            self.db.add_event(
                "model_downloaded", {"model_id": model_id, "bytes": record.bytes}
            )
            return record
        except MeshError as exc:
            progress.error = exc.message()
            self.db.add_event(
                "model_download_failed", {"model_id": model_id, "code": exc.code}
            )
            raise
        finally:
            with self._download_lock:
                if progress.error or progress.cancelled:
                    self._downloads.pop(model_id, None)
                else:
                    self._downloads[model_id] = progress

    # -- verifica -------------------------------------------------------------
    def verify(self, model_id: str) -> dict[str, Any]:
        record = self.get(model_id)
        if not record.path:
            return {"model_id": model_id, "ok": False, "reason": "nessun file GGUF associato al modello"}
        path = Path(record.path)
        if not path.is_file():
            return {"model_id": model_id, "ok": False, "reason": f"file mancante: {path}"}
        actual = _hash_file(path)
        ok = bool(record.sha256) and actual.lower() == record.sha256.lower()
        return {
            "model_id": model_id,
            "ok": ok,
            "sha256": actual,
            "expected": record.sha256,
            "bytes": path.stat().st_size,
            "reason": None if ok else "sha256 diverso: il file e' corrotto o modificato",
        }

    # -- metadati -------------------------------------------------------------
    def refresh_metadata(self) -> list[str]:
        """Rilegge i metadati GGUF dei modelli installati che non li dichiarano.

        I cataloghi con architetture diverse da `llama` (qwen2, gemma2, ...)
        venivano importati senza `block_count`/`embedding_length`: senza questi
        campi il planner rifiuta il job. L'operazione e' idempotente e non
        inventa nulla: aggiorna solo i record il cui file GGUF e' leggibile.
        """
        refreshed: list[str] = []
        for record in self.installed():
            if record.meta.n_layers is not None and record.meta.hidden is not None:
                continue
            path = self.model_path(record)
            if path is None or not path.is_file():
                continue
            try:
                meta, _ = read_model_meta(path, strict=False)
            except MeshError:
                continue
            if meta.n_layers is None and meta.hidden is None:
                continue
            record.meta = meta
            self._upsert(record)
            refreshed.append(record.id)
        if refreshed:
            self.db.add_event("model_meta_refreshed", {"model_ids": refreshed})
        return refreshed

    # -- pulizia delle versioni precedenti ------------------------------------
    def purge_simulated_models(self) -> int:
        """Rimuove i modelli fittizi dei DB creati dalle versioni con motore mock.

        Il motore simulato e' stato rimosso: un record `demo-simulato` senza file
        GGUF non deve restare nell'elenco (resterebbe selezionabile ma non
        eseguibile). Operazione idempotente, eseguita a ogni avvio dell'hub.
        """
        rows = self.db.query("SELECT id FROM models WHERE source=?", ("builtin:simulated",))
        for row in rows:
            self.db.execute("DELETE FROM models WHERE id=?", (row["id"],))
        if rows:
            self.db.add_event(
                "model_demo_purged", {"model_ids": [row["id"] for row in rows]}
            )
        return len(rows)

    # -- helper ---------------------------------------------------------------
    def _upsert(self, record: ModelRecord) -> None:
        self.db.execute(
            "INSERT INTO models(id, name, path, bytes, sha256, quant, layers, hidden, "
            "n_heads, n_kv_heads, ctx_max, license, license_accepted, source, meta_json, "
            "installed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, path=excluded.path, "
            "bytes=excluded.bytes, sha256=excluded.sha256, quant=excluded.quant, "
            "layers=excluded.layers, hidden=excluded.hidden, n_heads=excluded.n_heads, "
            "n_kv_heads=excluded.n_kv_heads, ctx_max=excluded.ctx_max, "
            "license=excluded.license, license_accepted=excluded.license_accepted, "
            "source=excluded.source, meta_json=excluded.meta_json, "
            "installed_at=excluded.installed_at",
            (
                record.id,
                record.name,
                record.path,
                record.bytes,
                record.sha256,
                record.quant,
                record.meta.n_layers,
                record.meta.hidden,
                record.meta.n_heads,
                record.meta.n_kv_heads,
                record.meta.ctx_max,
                record.license,
                1 if record.license_accepted else 0,
                record.source,
                record.meta.model_dump_json(),
                record.installed_at,
            ),
        )

    def _row_to_record(self, row) -> ModelRecord:
        try:
            meta = ModelMeta.model_validate_json(row["meta_json"] or "{}")
        except ValueError:  # pragma: no cover
            meta = ModelMeta()
        return ModelRecord(
            id=row["id"],
            name=row["name"],
            path=row["path"],
            bytes=row["bytes"],
            sha256=row["sha256"],
            quant=row["quant"],
            meta=meta,
            license=row["license"],
            license_accepted=bool(row["license_accepted"]),
            source=row["source"],
            installed_at=row["installed_at"] or utcnow_iso(),
        )

    def _write_sidecar(self, gguf_path: Path, record: ModelRecord) -> None:
        sidecar = gguf_path.with_suffix(gguf_path.suffix + ".json")
        payload = record.model_dump()
        payload["sidecar_schema"] = 1
        atomic_write_text(sidecar, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    def view(self, record: ModelRecord) -> dict[str, Any]:
        data = record.model_dump()
        data["file_ok"] = self.file_ok(record)
        data["license_accepted"] = record.license_accepted or self.license_accepted(record.id)
        data["size_gb"] = round(record.bytes / 1e9, 3) if record.bytes else None
        return data


def _slug(value: str) -> str:
    cleaned = "".join(ch.lower() if ch.isalnum() else "-" for ch in value)
    return "-".join(part for part in cleaned.split("-") if part) or "modello"


def _quant_from_name(name: str) -> str | None:
    upper = name.upper()
    for quant in ("Q8_0", "Q6_K", "Q5_K_M", "Q4_K_M", "Q4_0", "Q5_K_S", "Q4_K_S", "Q3_K_M", "F16"):
        if quant in upper:
            return quant
    return None
