"""Release in LAN e aggiornamento automatico dei nodi collegati (cap. 11.4).

MeshAI non ha un server centrale: le release viaggiano sulla **rete locale**.
L'hub pubblica un *manifest* di release (versione, canale, note, sha256) e copia
l'artefatto (wheel o pacchetto) in `<data>/releases/`. Da quel momento:

* il beacon di disponibilita' annuncia la release a **tutti gli hub della LAN**
  (campo `release`), senza bisogno di pairing;
* ogni nodo accoppiato riceve l'avviso `update` nella risposta dell'heartbeat e,
  secondo `updates.mode`, scarica l'artefatto dal control plane LAN dell'hub,
  verifica lo **sha256** e lo mette in staging (`stage`) oppure installa il wheel
  e richiede il riavvio (`install`).

Niente contatti con Internet: l'artefatto e' servito dall'hub sulla LAN
(`/cp/releases/artifact/<nome>`), e un pacchetto non verificato non viene mai
applicato (RT5: misurare, non dichiarare).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from . import PROTOCOL_VERSION, __version__
from .errors import MeshError
from .logging_setup import get_logger
from .paths import Paths, atomic_write_text
from .platform import run_command

logger = get_logger("meshai.updates")

#: file con lo storico delle release pubblicate dall'hub
RELEASES_FILE = "releases.json"
#: cartella degli artefatti distribuiti in LAN
RELEASES_DIR = "releases"
#: copia locale delle release sul PC (una cartella per versione + `latest`)
RELEASE_COPIES_DIR = "release-copies"
#: file dello stato di aggiornamento del nodo
UPDATE_STATE_FILE = "update_state.json"
#: canali supportati (stabile o patch)
CHANNELS = ("stable", "patch")
#: limite di sicurezza per un artefatto scaricato (512 MiB)
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
#: timeout del download di un artefatto dalla LAN
DOWNLOAD_TIMEOUT_S = 120.0
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,180}$")
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:[-+]([0-9A-Za-z.-]+))?$")


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# versioni
# ---------------------------------------------------------------------------
def parse_version(value: str | None) -> tuple[int, int, int] | None:
    """Converte `X.Y.Z` in tupla; `None` se il formato non e' valido."""
    match = _VERSION.match(str(value or "").strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer(candidate: str | None, current: str | None) -> bool:
    """True se `candidate` e' una versione piu' recente di `current`."""
    newer = parse_version(candidate)
    if newer is None:
        return False
    older = parse_version(current)
    if older is None:
        return True
    return newer > older


# ---------------------------------------------------------------------------
# manifest
# ---------------------------------------------------------------------------
class ReleaseManifest(BaseModel):
    """Manifest di una release pubblicata su un hub (condiviso in LAN)."""

    app: str = "MeshAI"
    version: str
    channel: Literal["stable", "patch"] = "stable"
    published_at: str = Field(default_factory=_utcnow)
    notes: str = ""
    artifact_name: str
    sha256: str
    size_bytes: int = 0
    protocol: int = PROTOCOL_VERSION
    published_by: str = "hub"
    #: variante **manuale** della stessa release (es. eseguibile unico standalone):
    #: vuota quando la release ha solo l'artefatto auto installante (wheel).
    #: Non entra nell'aggiornamento automatico dei nodi: la wheel resta l'unico
    #: artefatto applicato da `updates.mode`.
    manual_name: str = ""
    manual_sha256: str = ""
    manual_size_bytes: int = 0
    manual_kind: str = ""

    def compact(self) -> dict[str, Any]:
        """Versione ridotta per il beacon di disponibilita'."""
        return {
            "app": self.app,
            "version": self.version,
            "channel": self.channel,
            "published_at": self.published_at,
        }

    def notice(self) -> dict[str, Any]:
        """Versione per API/GUI/CLI (senza path locali)."""
        return {
            "app": self.app,
            "version": self.version,
            "channel": self.channel,
            "published_at": self.published_at,
            "notes": self.notes,
            "artifact_name": self.artifact_name,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "protocol": self.protocol,
        }


def safe_artifact_name(value: str) -> str:
    """Accetta solo un nome file semplice (niente percorsi o traversal)."""
    name = str(value or "").replace("\\", "/").split("/")[-1]
    if not _SAFE_NAME.match(name):
        raise MeshError("E_RELEASE_INVALID", detail=f"nome artefatto non valido: {value!r}")
    return name


def sha256_file(path: Path, *, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _store_artifact(source: Path, directory: Path, name: str) -> Path:
    """Copia **atomica** di un artefatto in `directory` con il nome indicato."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    temp = target.with_name(target.name + ".tmp")
    try:
        shutil.copyfile(source, temp)
        temp.replace(target)
    finally:
        try:
            temp.unlink()
        except OSError:  # pragma: no cover - best effort
            pass
    return target


# ---------------------------------------------------------------------------
# hub: archivio delle release
# ---------------------------------------------------------------------------
class ReleaseStore:
    """Archivio delle release pubblicate dall'hub (JSON + artefatti in LAN)."""

    def __init__(self, paths: Paths) -> None:
        self.paths = paths
        self.file = paths.data_dir / RELEASES_FILE
        self.artifacts_dir = paths.data_dir / RELEASES_DIR

    # -- persistenza ---------------------------------------------------------
    def _load(self) -> dict[str, Any]:
        if not self.file.is_file():
            return {"releases": []}
        try:
            payload = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - file corrotto
            logger.warning("archivio release illeggibile: %s", self.file)
            return {"releases": []}
        if not isinstance(payload, dict) or not isinstance(payload.get("releases"), list):
            return {"releases": []}
        return payload

    def _save(self, payload: dict[str, Any]) -> None:
        self.paths.data_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_text(
            self.file,
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            private=True,
        )

    # -- lettura -------------------------------------------------------------
    def list(self) -> list[dict[str, Any]]:
        releases = [
            item for item in self._load().get("releases", []) if isinstance(item, dict)
        ]
        releases.sort(key=lambda item: parse_version(item.get("version")) or (0, 0, 0), reverse=True)
        return releases

    def latest(self) -> dict[str, Any] | None:
        releases = self.list()
        return releases[0] if releases else None

    def get(self, version: str) -> dict[str, Any] | None:
        for item in self.list():
            if item.get("version") == version:
                return item
        return None

    def artifact_path(self, name: str) -> Path | None:
        """Percorso sicuro dell'artefatto, dentro `<data>/releases`."""
        try:
            safe = safe_artifact_name(name)
        except MeshError:
            return None
        candidate = (self.artifacts_dir / safe).resolve()
        root = self.artifacts_dir.resolve()
        if root not in candidate.parents and candidate != root:
            return None
        return candidate if candidate.is_file() else None

    def update_available(self, current_version: str | None = None) -> dict[str, Any] | None:
        latest = self.latest()
        if latest is None:
            return None
        return latest if is_newer(latest.get("version"), current_version or __version__) else None

    # -- scrittura -----------------------------------------------------------
    def publish(
        self,
        version: str,
        artifact: str | Path,
        *,
        channel: str = "stable",
        notes: str = "",
        published_by: str = "hub",
        manual: str | Path | None = None,
    ) -> dict[str, Any]:
        """Valida, copia e registra una release; la rende disponibile in LAN.

        ``artifact`` è la variante **auto installante** (wheel: la applicano i
        nodi con ``updates.mode``). ``manual`` è la variante **da installare a
        mano** (tipicamente l'eseguibile unico standalone): viene copiata nello
        stesso archivio, verificata con ``sha256`` e registrata nel manifest, ma
        **non** entra nell'aggiornamento automatico dei nodi.
        """
        if parse_version(version) is None:
            raise MeshError(
                "E_RELEASE_INVALID", detail=f"versione non valida: {version!r} (usa X.Y.Z)"
            )
        if channel not in CHANNELS:
            raise MeshError(
                "E_RELEASE_INVALID", detail=f"canale non valido: {channel!r} (stable|patch)"
            )
        source = Path(artifact).expanduser()
        if not source.is_file():
            raise MeshError(
                "E_RELEASE_INVALID", detail=f"artefatto non trovato: {source}"
            )
        size = source.stat().st_size
        if size <= 0 or size > MAX_ARTIFACT_BYTES:
            raise MeshError(
                "E_RELEASE_INVALID",
                detail=f"dimensione artefatto non ammessa: {size} byte",
            )
        name = safe_artifact_name(source.name)
        latest = self.latest()
        if latest is not None and not is_newer(version, latest.get("version")):
            raise MeshError(
                "E_RELEASE_INVALID",
                detail=(
                    f"la release {version} non e' piu' recente dell'ultima "
                    f"pubblicata ({latest.get('version')})"
                ),
            )
        digest = sha256_file(source)
        # prima si validano tutti gli artefatti, poi si scrive: un errore sulla
        # variante manuale non lascia la release a metà.
        manual_fields = self._prepare_manual(manual, name) if manual else {}
        _store_artifact(source, self.artifacts_dir, name)
        manifest = ReleaseManifest(
            version=str(version),
            channel=channel,  # type: ignore[arg-type]
            notes=str(notes or "")[:2000],
            artifact_name=name,
            sha256=digest,
            size_bytes=size,
            published_by=str(published_by)[:80],
            **manual_fields,
        )
        payload = self._load()
        releases = [item for item in payload.get("releases", []) if item.get("version") != version]
        releases.append(manifest.model_dump())
        payload["releases"] = releases
        payload["latest"] = version
        self._save(payload)
        # copia sempre sul PC: una cartella per versione + `latest` aggiornata
        try:
            self.write_pc_copy(manifest.model_dump())
        except OSError:  # pragma: no cover - disco pieno/permessi
            logger.warning("copia locale della release non creata su PC")
        logger.info(
            "release pubblicata",
            extra={
                "component": "updates",
                "detail": {"version": version, "channel": channel, "sha256": digest},
            },
        )
        return manifest.model_dump()

    def _prepare_manual(self, manual: str | Path, wheel_name: str) -> dict[str, Any]:
        """Valida la variante **manuale** della release e la mette in archivio.

        È l'artefatto che l'utente installa a mano (eseguibile unico "tutto
        compreso"): sta nella stessa release, con il suo `sha256`, ma non viene
        mai applicato in automatico ai nodi.
        """
        source = Path(manual).expanduser()
        if not source.is_file():
            raise MeshError(
                "E_RELEASE_INVALID", detail=f"artefatto manuale non trovato: {source}"
            )
        size = source.stat().st_size
        if size <= 0 or size > MAX_ARTIFACT_BYTES:
            raise MeshError(
                "E_RELEASE_INVALID",
                detail=f"dimensione artefatto manuale non ammessa: {size} byte",
            )
        name = safe_artifact_name(source.name)
        if name == wheel_name:
            raise MeshError(
                "E_RELEASE_INVALID",
                detail="la variante manuale deve avere un nome diverso dalla wheel",
            )
        _store_artifact(source, self.artifacts_dir, name)
        kind = "standalone-exe" if name.lower().endswith(".exe") else "standalone"
        return {
            "manual_name": name,
            "manual_sha256": sha256_file(source),
            "manual_size_bytes": size,
            "manual_kind": kind,
        }

    # -- copia locale sul PC (distribuzione e rollback) -----------------------
    @property
    def copies_dir(self) -> Path:
        """Cartella con le copie locali delle release (`release-copies`)."""
        return self.paths.data_dir / RELEASE_COPIES_DIR

    def _copy_dir_for(self, version: str) -> Path:
        safe_version = re.sub(r"[^0-9A-Za-z._-]", "_", str(version)) or "unknown"
        return self.copies_dir / safe_version

    def _copy_into(self, source: Path, directory: Path, expected: str = "") -> Path | None:
        """Copia `source` in `directory` se manca o se il suo sha256 non coincide."""
        if not source.is_file():
            return None
        target = directory / source.name
        needs_copy = not target.is_file()
        if not needs_copy and expected:
            needs_copy = sha256_file(target) != expected
        if needs_copy:
            _store_artifact(source, directory, source.name)
        return target

    def _copy_manual(self, manifest: dict[str, Any], directory: Path) -> Path | None:
        """Copia la variante manuale (eseguibile unico) accanto alla wheel."""
        name = str(manifest.get("manual_name") or "")
        if not name:
            return None
        source = self.artifact_path(name)
        if source is None:  # pragma: no cover - archivio manomesso
            logger.warning("variante manuale assente in archivio: %s", name)
            return None
        return self._copy_into(source, directory, str(manifest.get("manual_sha256") or ""))

    def write_pc_copy(self, manifest: dict[str, Any]) -> Path | None:
        """Copia gli artefatti di una release in `<data>/release-copies/<versione>`.

        La cartella contiene la wheel (**variante auto installante**), l'eventuale
        eseguibile unico (**variante manuale**), `release.json` e
        `SHA256SUMS.txt`; una copia in `latest/` è sempre aggiornata all'ultima
        release, così il PC ha sempre a disposizione i pacchetti da installare o
        ridistribuire in LAN.
        """
        name = str(manifest.get("artifact_name") or "")
        source = self.artifact_path(name)
        if source is None:
            return None
        version = str(manifest.get("version") or "unknown")
        target_dir = self._copy_dir_for(version)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = self._copy_into(source, target_dir, str(manifest.get("sha256") or ""))
        if target is None:  # pragma: no cover - artifact_path lo garantisce
            return None
        copied = [target]
        manual = self._copy_manual(manifest, target_dir)
        if manual is not None:
            copied.append(manual)
        self._write_copy_metadata(target_dir, manifest)
        latest_dir = self.copies_dir / "latest"
        latest_dir.mkdir(parents=True, exist_ok=True)
        for stale in latest_dir.iterdir():
            if stale.is_file():
                try:
                    stale.unlink()
                except OSError:  # pragma: no cover - best effort
                    pass
        for item in copied:
            self._copy_into(item, latest_dir)
        self._write_copy_metadata(latest_dir, manifest)
        return target

    def _write_copy_metadata(self, directory: Path, manifest: dict[str, Any]) -> None:
        atomic_write_text(
            directory / "release.json",
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        )
        lines = []
        if manifest.get("sha256") and manifest.get("artifact_name"):
            lines.append(f"{manifest.get('sha256')}  {manifest.get('artifact_name')}")
        if manifest.get("manual_sha256") and manifest.get("manual_name"):
            lines.append(f"{manifest.get('manual_sha256')}  {manifest.get('manual_name')}")
        atomic_write_text(directory / "SHA256SUMS.txt", "\n".join(lines) + "\n")

    def sync_copies(self) -> list[str]:
        """Ricrea le copie locali per tutte le release dell'archivio (idempotente).

        Alla fine riallinea `latest/` sull'ultima release: scrivendo in ordine di
        versione, altrimenti l'ultimo ciclo lascerebbe la copia piu' vecchia.
        """
        written: list[str] = []
        for item in self.list():
            try:
                if self.write_pc_copy(item) is not None:
                    written.append(str(item.get("version")))
            except OSError:  # pragma: no cover - best effort
                logger.warning(
                    "copia locale non aggiornata per %s", item.get("version"), exc_info=True
                )
        latest = self.latest()
        if latest is not None:
            try:
                self.write_pc_copy(latest)
            except OSError:  # pragma: no cover - best effort
                logger.warning("copia 'latest' non riallineata", exc_info=True)
        return written

    def pc_copies(self) -> list[str]:
        """Versioni con una copia locale completa sul PC (esclude `latest`)."""
        if not self.copies_dir.is_dir():
            return []
        return sorted(
            (
                item.name
                for item in self.copies_dir.iterdir()
                if item.is_dir() and item.name != "latest"
            ),
            reverse=True,
        )

    def delete(self, version: str) -> bool:
        """Rimuove una release dall'archivio (l'artefatto resta su disco)."""
        payload = self._load()
        before = len(payload.get("releases", []))
        payload["releases"] = [
            item for item in payload.get("releases", []) if item.get("version") != version
        ]
        if len(payload["releases"]) == before:
            return False
        latest = self.latest()
        payload["latest"] = latest.get("version") if latest else None
        self._save(payload)
        return True

    def view(self, current_version: str | None = None) -> dict[str, Any]:
        """Vista per API/GUI: storico, ultima release e stato dell'hub."""
        latest = self.latest()
        current = current_version or __version__
        return {
            "current_version": current,
            "latest": latest,
            # variante manuale dell'ultima release (eseguibile unico standalone):
            # `None` quando la release ha solo l'artefatto auto installante
            "manual": (
                {
                    "name": latest.get("manual_name"),
                    "sha256": latest.get("manual_sha256"),
                    "size_bytes": latest.get("manual_size_bytes"),
                    "kind": latest.get("manual_kind"),
                }
                if isinstance(latest, dict) and latest.get("manual_name")
                else None
            ),
            "releases": [item for item in self.list()],
            "update_available": bool(latest and is_newer(latest.get("version"), current)),
            "artifacts_dir": str(self.artifacts_dir),
            # copia sempre disponibile sul PC, per versione e in `latest/`
            "copies_dir": str(self.copies_dir),
            "pc_copies": self.pc_copies(),
        }


# ---------------------------------------------------------------------------
# avviso di aggiornamento per nodi e altri hub
# ---------------------------------------------------------------------------
def update_notice(
    latest: dict[str, Any] | None,
    current_version: str | None,
    *,
    artifact_url: str | None = None,
    mode: str = "stage",
) -> dict[str, Any]:
    """Payload `update` inviato ai nodi accoppiati (heartbeat)."""
    current = current_version or __version__
    if not isinstance(latest, dict):
        return {"available": False, "current_version": current}
    available = is_newer(latest.get("version"), current)
    return {
        "available": available,
        "current_version": current,
        "latest_version": latest.get("version"),
        "channel": latest.get("channel"),
        "published_at": latest.get("published_at"),
        "notes": latest.get("notes") or "",
        "mode": mode,
        "artifact": (
            {
                "name": latest.get("artifact_name"),
                "sha256": latest.get("sha256"),
                "size_bytes": latest.get("size_bytes"),
                "url": artifact_url,
            }
            if available
            else None
        ),
    }


# ---------------------------------------------------------------------------
# nodo: download, verifica, staging e installazione
# ---------------------------------------------------------------------------
def update_state_path(paths: Paths) -> Path:
    return paths.data_dir / UPDATE_STATE_FILE


def read_update_state(paths: Paths) -> dict[str, Any]:
    path = update_state_path(paths)
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # pragma: no cover - file corrotto
        return {}
    return payload if isinstance(payload, dict) else {}


def write_update_state(paths: Paths, payload: dict[str, Any]) -> None:
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(
        update_state_path(paths),
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        private=True,
    )


def mark_applied_if_current(paths: Paths) -> dict[str, Any]:
    """Chiude il ciclo se la versione installata e' quella in esecuzione.

    Dopo un riavvio del nodo con `status=installed` la nuova versione e' attiva:
    `restart_required` va azzerato, altrimenti la GUI chiede un riavvio gia'
    avvenuto. Funzione idempotente, chiamata al caricamento dello stato del nodo.
    """
    state = read_update_state(paths)
    if not state or state.get("status") != "installed":
        return state
    if str(state.get("version")) != __version__:
        return state
    state = dict(state)
    state["status"] = "applied"
    state["restart_required"] = False
    state["applied_at"] = _utcnow()
    write_update_state(paths, state)
    logger.info(
        "aggiornamento %s confermato dopo il riavvio", state.get("version")
    )
    return state


def _artifact_target(paths: Paths, version: str, name: str) -> Path:
    safe_version = re.sub(r"[^0-9A-Za-z._-]", "_", str(version)) or "unknown"
    return paths.data_dir / "updates" / safe_version / safe_artifact_name(name)


async def download_artifact(
    url: str,
    paths: Paths,
    *,
    version: str,
    artifact_name: str,
    sha256: str,
    size_bytes: int | None = None,
) -> dict[str, Any]:
    """Scarica e verifica l'artefatto di una release; lo mette in staging."""
    if not url:
        raise MeshError("E_UPDATE_FAILED", detail="URL dell'artefatto assente")
    expected = str(sha256 or "").lower()
    if len(expected) != 64:
        raise MeshError("E_UPDATE_FAILED", detail="sha256 mancante o non valido")
    target = _artifact_target(paths, version, artifact_name)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + ".part")
    digest = hashlib.sha256()
    received = 0
    try:
        timeout = httpx.Timeout(connect=5.0, read=DOWNLOAD_TIMEOUT_S, write=5.0, pool=5.0)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            async with client.stream("GET", url) as response:
                if response.status_code != 200:
                    raise MeshError(
                        "E_UPDATE_FAILED",
                        detail=f"download artefatto: HTTP {response.status_code}",
                    )
                with temp.open("wb") as handle:
                    async for chunk in response.aiter_bytes(64 * 1024):
                        received += len(chunk)
                        if received > MAX_ARTIFACT_BYTES:
                            raise MeshError(
                                "E_UPDATE_FAILED", detail="artefatto troppo grande"
                            )
                        digest.update(chunk)
                        handle.write(chunk)
        if expected != digest.hexdigest():
            raise MeshError(
                "E_UPDATE_FAILED",
                detail=(
                    "sha256 non corrispondente: artefatto scartato "
                    f"({digest.hexdigest()[:12]}… != {expected[:12]}…)"
                ),
            )
        if size_bytes and received != int(size_bytes):
            raise MeshError(
                "E_UPDATE_FAILED",
                detail=f"dimensione inattesa: {received} != {size_bytes}",
            )
        temp.replace(target)
    finally:
        try:
            temp.unlink()
        except OSError:  # pragma: no cover - best effort
            pass
    state = {
        "status": "staged",
        "version": str(version),
        "current_version": __version__,
        "artifact": str(target),
        "artifact_name": target.name,
        "sha256": digest.hexdigest(),
        "size_bytes": received,
        "source_url": url,
        "staged_at": _utcnow(),
        "restart_required": False,
    }
    write_update_state(paths, state)
    logger.info(
        "aggiornamento in staging",
        extra={"component": "updates", "detail": {"version": version, "bytes": received}},
    )
    return state


def apply_staged_update(paths: Paths) -> dict[str, Any]:
    """Applica l'aggiornamento in staging (wheel) e richiede il riavvio.

    Un pacchetto non-wheel resta in staging: l'operatore deve applicarlo a mano
    (nessuna modifica silenziosa a file di sistema).
    """
    state = read_update_state(paths)
    if state.get("status") not in ("staged", "ready", "installed"):
        raise MeshError("E_UPDATE_FAILED", detail="nessun aggiornamento in staging")
    artifact = Path(str(state.get("artifact") or ""))
    if not artifact.is_file():
        raise MeshError("E_UPDATE_FAILED", detail=f"artefatto assente: {artifact}")
    expected = str(state.get("sha256") or "")
    actual = sha256_file(artifact)
    if expected and actual != expected:
        state.update(
            {
                "status": "failed",
                "detail": "sha256 cambiato dopo lo staging: aggiornamento annullato",
                "checked_at": _utcnow(),
            }
        )
        write_update_state(paths, state)
        raise MeshError("E_UPDATE_FAILED", detail=state["detail"])
    state["artifact_sha256_verified"] = True
    if artifact.suffix.lower() != ".whl":
        state.update(
            {
                "status": "ready",
                "restart_required": True,
                "detail": "pacchetto in staging: applicalo a mano (non e' un wheel)",
                "checked_at": _utcnow(),
            }
        )
        write_update_state(paths, state)
        return state
    if getattr(sys, "frozen", False):  # pragma: no cover - build PyInstaller
        state.update(
            {
                "status": "ready",
                "restart_required": True,
                "detail": "build pacchettizzata: applica l'installer/portable della release",
                "checked_at": _utcnow(),
            }
        )
        write_update_state(paths, state)
        return state
    result = run_command(
        [sys.executable, "-m", "pip", "install", "--no-index", "--no-deps",
         "--force-reinstall", str(artifact)],
        timeout=600,
    )
    ok = result.ok
    state.update(
        {
            "status": "installed" if ok else "failed",
            "restart_required": ok,
            "installed_at": _utcnow() if ok else None,
            "detail": (result.stdout or result.stderr or "").strip()[-500:],
            "checked_at": _utcnow(),
        }
    )
    write_update_state(paths, state)
    logger.info(
        "aggiornamento applicato" if ok else "installazione aggiornamento fallita",
        extra={"component": "updates", "detail": {"version": state.get("version"), "ok": ok}},
    )
    return state


def update_view(paths: Paths, *, latest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Stato aggiornamenti del nodo (per `/node/health` e `/node/update`)."""
    state = read_update_state(paths)
    current = __version__
    latest_version = None
    if isinstance(latest, dict):
        latest_version = latest.get("version") or latest.get("latest_version")
    latest_version = latest_version or state.get("version")
    return {
        "current_version": current,
        "latest_version": latest_version or state.get("version"),
        "update_available": is_newer(latest_version or state.get("version"), current),
        "status": state.get("status") or "idle",
        "staged_version": state.get("version"),
        "restart_required": bool(state.get("restart_required")),
        "detail": state.get("detail"),
        "staged_at": state.get("staged_at"),
        "installed_at": state.get("installed_at"),
    }
