"""Repository pubblici di modelli GGUF (Hugging Face): elenco, cache, refresh.

L'app non dipende dalla rete per funzionare: la lista dei modelli compatibili viene
estratta dai repository configurati, salvata in SQLite e riproposta dalla cache.
Il refresh avviene all'avvio se la cache e' scaduta (`repositories.refresh_hours`)
e su richiesta esplicita (`POST /api/models/repos/refresh`).

Regole:
* dati dichiarati: ogni voce riporta `source="hf-api"`, dimensione del file,
  quantizzazione stimata dal nome e sha256 LFS quando disponibile;
* nessun download automatico: qui si costruisce solo l'elenco;
* se un repository non risponde, il refresh tiene i dati precedenti e registra
  l'errore (`E_REPO_UNAVAILABLE`), senza bloccare gli altri.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import Config, RepositoriesSection
from .db import Database, utcnow_iso
from .platform_profile import params_b_from_bytes

HF_API = "https://huggingface.co/api"
HF_RESOLVE = "https://huggingface.co/{repo_id}/resolve/main/{path}"
USER_AGENT = "meshai-repos/1 (+https://meshai.local)"
_SOURCES_FILE = Path(__file__).with_name("catalog") / "repos.json"
_QUANT_RE = re.compile(r"(I?Q\d+(?:_[A-Z0-9]+){0,3}|F16|BF16|F32)", re.IGNORECASE)
_PARAMS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*B(?![a-zA-Z])", re.IGNORECASE)
#: file che non sono modelli completi: proiettori multimodali, encoder, matrici
#: di importanza (imatrix), moduli MTP/draft, teste speculative (dspark/eagle),
#: adattatori LoRA, file parziali
_SKIP_FILE_RE = re.compile(
    r"(^|[/_.\- ])(mmproj|vision|audio|embed|imatrix|mtp|draft|dspark|eagle|lora|adapter"
    r"|tokenizer|vocab)([/_.\- ]|$)|\.part$",
    re.IGNORECASE,
)
_MULTIPART_RE = re.compile(r"-\d{5}-of-\d{5}\.", re.IGNORECASE)


# ---------------------------------------------------------------------------
# sorgenti
# ---------------------------------------------------------------------------
def load_default_sources() -> list[dict[str, Any]]:
    """Sorgenti GGUF incluse nell'app (`meshai/catalog/repos.json`)."""
    if not _SOURCES_FILE.is_file():  # pragma: no cover - build rotta
        return []
    try:
        raw = json.loads(_SOURCES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # pragma: no cover
        return []
    return [item for item in raw.get("sources", []) if isinstance(item, dict) and item.get("author")]


def quant_from_filename(path: str) -> str | None:
    """Quantizzazione dedotta dal nome del file GGUF."""
    match = _QUANT_RE.search(Path(path).stem)
    if not match:
        return None
    return match.group(1).upper()


def params_from_filename(path: str) -> float | None:
    """Parametri dichiarati nel nome (es. `...-7B-...`), se presenti."""
    match = _PARAMS_RE.search(Path(path).name)
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:  # pragma: no cover
        return None
    return value if 0 < value <= 1000 else None


def license_from_payload(payload: dict[str, Any]) -> str | None:
    """Licenza dichiarata nella card HF (cardData o tag `license:`)."""
    card = payload.get("cardData") or {}
    if isinstance(card, dict):
        value = card.get("license")
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    for tag in payload.get("tags") or []:
        if isinstance(tag, str) and tag.lower().startswith("license:"):
            return tag.split(":", 1)[1].strip()
    return None


def _hf_token() -> str:
    import os

    return (os.environ.get("MESHAI_HF_TOKEN") or "").strip()


# ---------------------------------------------------------------------------
# cache
# ---------------------------------------------------------------------------
class RepoCatalog:
    """Elenco modelli dai repository pubblici, con cache SQLite e refresh."""

    def __init__(
        self,
        config: Config,
        db: Database,
        *,
        sources_file: Path | None = None,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.config = config
        self.db = db
        self.section: RepositoriesSection = config.repositories
        self._sources_file = sources_file or _SOURCES_FILE
        self._client_factory = client_factory
        self._lock = threading.Lock()
        self._refreshing = False
        self._last_error: str | None = None

    # -- sorgenti ------------------------------------------------------------
    def sources(self) -> list[dict[str, Any]]:
        """Sorgenti configurate, arricchite con lo stato della cache."""
        if self._sources_file == _SOURCES_FILE:
            defaults = load_default_sources()
        else:
            defaults = []
            try:
                raw = json.loads(self._sources_file.read_text(encoding="utf-8"))
                defaults = [item for item in raw.get("sources", []) if isinstance(item, dict)]
            except (OSError, ValueError):  # pragma: no cover
                defaults = []
        wanted = [item for item in (self.section.sources or []) if item]
        if wanted:
            defaults = [item for item in defaults if str(item.get("id")) in wanted]
        rows = {
            row["id"]: dict(row)
            for row in self.db.query("SELECT * FROM repo_sources")
        }
        result: list[dict[str, Any]] = []
        for item in defaults:
            row = rows.get(str(item.get("id"))) or {}
            result.append(
                {
                    "id": item.get("id"),
                    "label": item.get("label") or item.get("author"),
                    "author": item.get("author"),
                    "note": item.get("note") or "",
                    "priority": item.get("priority") or 0,
                    "state": row.get("state") or "idle",
                    "last_refresh": row.get("last_refresh"),
                    "last_error": row.get("last_error"),
                    "models": int(row.get("models_count") or 0),
                }
            )
        return result

    def last_refresh(self) -> str | None:
        return self.db.get_meta("repos_refreshed_at")

    def is_refreshing(self) -> bool:
        return self._refreshing

    def age_hours(self) -> float | None:
        stamp = self.last_refresh()
        if not stamp:
            return None
        try:
            when = datetime.fromisoformat(stamp)
        except ValueError:  # pragma: no cover
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        delta = datetime.now(timezone.utc) - when
        return delta.total_seconds() / 3600.0

    def needs_refresh(self) -> bool:
        if not self.section.enabled:
            return False
        age = self.age_hours()
        if age is None:
            return True
        return age >= float(self.section.refresh_hours)

    # -- refresh -------------------------------------------------------------
    def refresh(self, *, force: bool = False) -> dict[str, Any]:
        """Aggiorna l'elenco dai repository (sync: chiamare in un thread).

        Ritorna un riepilogo con sorgenti ok/errore e numero di file trovati.
        Non solleva per un singolo repository: gli errori sono nel riepilogo.
        """
        if not self.section.enabled and not force:
            return {"ok": False, "skipped": True, "reason": "repositories.enabled = false"}
        with self._lock:
            if self._refreshing:
                return {"ok": False, "busy": True}
            self._refreshing = True
        summary: dict[str, Any] = {
            "ok": True,
            "started_at": utcnow_iso(),
            "sources": [],
            "models": 0,
            "errors": [],
        }
        try:
            for source in self.sources():
                if source.get("id") is None:
                    continue
                if self.section.sources and source["id"] not in self.section.sources:
                    continue
                try:
                    count = self._refresh_source(source)
                    summary["models"] += count
                    summary["sources"].append(
                        {"id": source["id"], "models": count, "state": "ok"}
                    )
                except Exception as exc:  # noqa: BLE001 - un repo non blocca gli altri
                    message = str(exc)[:300]
                    summary["ok"] = False
                    summary["errors"].append({"id": source.get("id"), "error": message})
                    summary["sources"].append(
                        {"id": source.get("id"), "models": 0, "state": "error", "error": message}
                    )
                    self._mark_source(source, "error", message, 0)
            if summary["models"] or not summary["errors"]:
                self.db.set_meta("repos_refreshed_at", utcnow_iso())
            self.db.add_event("repos_refreshed", {
                "models": summary["models"],
                "sources": len(summary["sources"]),
                "errors": len(summary["errors"]),
            })
            return summary
        finally:
            with self._lock:
                self._refreshing = False

    def _refresh_source(self, source: dict[str, Any]) -> int:
        author = str(source.get("author") or "")
        models = self._get_json(
            f"{HF_API}/models",
            params={
                "author": author,
                "filter": "gguf",
                "sort": "downloads",
                "direction": -1,
                "limit": int(self.section.limit_per_source),
                "full": "true",
            },
        )
        if not isinstance(models, list):  # pragma: no cover - risposta inattesa
            raise RuntimeError("risposta HF inattesa (attesa una lista)")
        rows: list[tuple[Any, ...]] = []
        for payload in models:
            repo_id = str(payload.get("id") or "")
            if "/" not in repo_id:
                continue
            files = self._model_files(repo_id, payload)
            rows.extend(files)
        self._replace_source(source, rows)
        return len(rows)

    def _model_files(self, repo_id: str, payload: dict[str, Any]) -> list[tuple[Any, ...]]:
        tree = self._get_json(f"{HF_API}/models/{repo_id}/tree/main", params={"recursive": "true"})
        if not isinstance(tree, list):
            return []
        license_name = license_from_payload(payload)
        downloads = int(payload.get("downloads") or 0)
        likes = int(payload.get("likes") or 0)
        source_id = str((payload.get("author") or repo_id.split("/")[0])).lower()
        max_bytes = float(self.section.max_model_gb) * 1e9
        fetched_at = utcnow_iso()
        rows: list[tuple[Any, ...]] = []
        for item in tree:
            path = str(item.get("path") or "")
            if not path.lower().endswith(".gguf"):
                continue
            if _SKIP_FILE_RE.search(path) or _MULTIPART_RE.search(path):
                continue
            size = item.get("size")
            try:
                size_int = int(size) if size is not None else None
            except (TypeError, ValueError):
                size_int = None
            if not size_int or size_int > max_bytes:
                continue
            quant = quant_from_filename(path)
            declared = params_from_filename(path)
            implied = params_b_from_bytes(size_int, quant)
            # teste speculative / file parziali: il nome dichiara molti piu'
            # parametri di quanti il file possa contenerne alla sua quantizzazione
            if declared and implied and declared >= 3.0 and declared / implied >= 3.0:
                continue
            # file troppo piccoli per essere un modello eseguibile
            if implied is not None and implied < 0.12:
                continue
            lfs = item.get("lfs") or {}
            sha = lfs.get("oid") if isinstance(lfs, dict) else None
            rows.append(
                (
                    repo_id,
                    path,
                    HF_RESOLVE.format(repo_id=repo_id, path=path),
                    size_int,
                    quant,
                    declared or implied,
                    license_name,
                    downloads,
                    likes,
                    sha,
                    source_id,
                    fetched_at,
                )
            )
        return rows

    def _replace_source(self, source: dict[str, Any], rows: list[tuple[Any, ...]]) -> None:
        source_id = str(source.get("id"))
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM repo_models WHERE source_id=?", (source_id,))
            if rows:
                conn.executemany(
                    "INSERT OR REPLACE INTO repo_models(repo_id, file_path, url, bytes, quant, "
                    "params_b, license, downloads, likes, sha256, source_id, fetched_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    rows,
                )
        self._mark_source(source, "ok", None, len(rows))

    def _mark_source(self, source: dict[str, Any], state: str, error: str | None, count: int) -> None:
        self.db.execute(
            "INSERT INTO repo_sources(id, author, label, state, last_refresh, last_error, models_count) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, "
            "last_refresh=excluded.last_refresh, last_error=excluded.last_error, "
            "models_count=excluded.models_count",
            (
                str(source.get("id")),
                str(source.get("author") or ""),
                str(source.get("label") or ""),
                state,
                utcnow_iso(),
                (error or None),
                int(count),
            ),
        )

    def _get_json(self, url: str, *, params: dict[str, Any] | None = None) -> Any:
        headers = {"User-Agent": USER_AGENT}
        token = _hf_token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        timeout = httpx.Timeout(connect=10.0, read=float(self.section.timeout_s),
                                write=float(self.section.timeout_s), pool=float(self.section.timeout_s))
        if self._client_factory is not None:
            client = self._client_factory()
            try:
                response = client.get(url, params=params, headers=headers, timeout=timeout)
                return response.json()
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        with httpx.Client(follow_redirects=True, timeout=timeout) as client:
            response = client.get(url, params=params, headers=headers)
            if response.status_code == 429:
                raise RuntimeError("Hugging Face: troppe richieste (rate limit)")
            if response.status_code != 200:
                raise RuntimeError(f"HTTP {response.status_code} da {url}")
            return response.json()

    # -- lettura -------------------------------------------------------------
    def models(
        self,
        *,
        source: str | None = None,
        quant: str | None = None,
        query: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """File GGUF in cache (una riga per file), filtrabili."""
        clauses: list[str] = []
        params: list[Any] = []
        if source:
            clauses.append("source_id=?")
            params.append(source)
        if quant:
            clauses.append("UPPER(quant)=?")
            params.append(quant.upper())
        if query:
            clauses.append("(LOWER(repo_id) LIKE ? OR LOWER(file_path) LIKE ?)")
            needle = f"%{query.lower()}%"
            params.extend([needle, needle])
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.query(
            f"SELECT * FROM repo_models {where} ORDER BY downloads DESC, bytes ASC LIMIT ?",
            (*params, int(max(1, min(limit, 1000)))),
        )
        return [self._row_to_model(dict(row)) for row in rows]

    def model(self, repo_id: str, file_path: str) -> dict[str, Any] | None:
        row = self.db.query_one(
            "SELECT * FROM repo_models WHERE repo_id=? AND file_path=?",
            (repo_id, file_path),
        )
        return self._row_to_model(dict(row)) if row else None

    def count(self) -> int:
        value = self.db.scalar("SELECT COUNT(*) FROM repo_models")
        return int(value or 0)

    def summary(self) -> dict[str, Any]:
        return {
            "enabled": bool(self.section.enabled),
            "refreshing": self._refreshing,
            "last_refresh": self.last_refresh(),
            "next_refresh_hours": float(self.section.refresh_hours),
            "stale": self.needs_refresh(),
            "models": self.count(),
            "sources": self.sources(),
            "offline_note": "senza rete restano i modelli dell'ultimo aggiornamento riuscito",
        }

    @staticmethod
    def _row_to_model(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "repo_id": row.get("repo_id"),
            "file": row.get("file_path"),
            "url": row.get("url"),
            "bytes": row.get("bytes"),
            "quant": row.get("quant"),
            "params_b": row.get("params_b"),
            "license": row.get("license"),
            "downloads": row.get("downloads"),
            "likes": row.get("likes"),
            "sha256": row.get("sha256"),
            "source_id": row.get("source_id"),
            "fetched_at": row.get("fetched_at"),
            "source": "hf-api",
        }

    # -- download ------------------------------------------------------------
    def catalog_entry(self, repo_id: str, file_path: str) -> dict[str, Any]:
        """Voce di catalogo utente per un file remoto (pronta per il download)."""
        model = self.model(repo_id, file_path)
        if model is None:
            from .errors import MeshError

            raise MeshError("E_MODEL_NOT_FOUND", detail=f"{repo_id}/{file_path} non in cache")
        stem = Path(file_path).stem
        quant = model.get("quant") or "Q?"
        model_id = _slug(f"hf-{repo_id.split('/')[-1]}-{quant}")
        return {
            "id": model_id,
            "name": f"{repo_id.split('/')[-1]} ({quant})",
            "org": repo_id.split("/")[0],
            "file_name": Path(file_path).name,
            "source_url": model["url"],
            "bytes": model.get("bytes"),
            "sha256": model.get("sha256"),
            "quant": quant,
            "license": model.get("license") or "unknown",
            "license_url": f"https://huggingface.co/{repo_id}",
            "min_vram_gb": round((model.get("bytes") or 0) / 1e9, 1),
            "ctx_max": None,
            "notes": f"Da {repo_id} · {stem} · fonte Hugging Face",
            "official": False,
        }


def _slug(value: str, *, limit: int = 80) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", value).strip("-").lower()
    return (slug or "modello")[:limit]


def write_user_catalog(models_dir: Path, entry: dict[str, Any]) -> Path:
    """Aggiunge/aggiorna una voce in `<models_dir>/catalog.user.json` (atomico)."""
    from .paths import atomic_write_text

    path = models_dir / "catalog.user.json"
    models_dir.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"schema": 1, "models": []}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - file corrotto: si riparte
            data = {"schema": 1, "models": []}
    entries = [item for item in data.get("models", []) if isinstance(item, dict)]
    kept = [item for item in entries if item.get("id") != entry.get("id")]
    kept.append(entry)
    data["models"] = kept[-100:]
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False))
    return path
