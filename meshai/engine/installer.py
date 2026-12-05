"""Installazione e aggiornamento dell'engine pack llama.cpp (cap. 9.2/15.1).

Al primo avvio l'hub sceglie il pack pinnato per la piattaforma, lo scarica con
ripresa, verifica lo **sha256 dell'archivio** (e, quando dichiarati, dei binari),
lo estrae in `<data>/engine/<build_id>/` e lo attiva. Ogni avvio controlla se
esiste una versione piu' recente (manifest pinnato e, in modalita' `upstream`,
l'ultima build nightly ufficiale) e lo segnala in Home.

Regole:
* nessun binario non verificato viene eseguito: senza sha256 il pack e' rifiutato
  (`E_ENGINE_UNVERIFIED`);
* l'installazione non blocca la GUI: gira in un thread e lo stato e' nel DB;
* un errore non corrompe l'installazione precedente (staging + sostituzione);
* la variante CUDA 13 e' esclusa per Pascal (GTX 1060): il manifest usa CUDA 12.4.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Any, Callable

import httpx

from ..config import Config, effective_engine_dir
from ..db import Database, utcnow_iso
from ..downloader import download_with_resume
from ..errors import MeshError
from ..logging_setup import get_logger
from ..paths import Paths
from ..platform import arch_name, os_name
from .packs import (
    binary_sha256,
    installed_packs,
    read_pack_record,
    write_pack_record,
)

logger = get_logger("meshai.engine.installer")

MANIFEST_PATH = Path(__file__).with_name("engine-packs.json")
STATE_META = "engine_install_state"
CHECK_META = "engine_update_check"
CHECK_TTL_S = 6 * 3600
DEFAULT_VARIANTS = {  # variante preferita per piattaforma (auto)
    "windows": "vulkan",
    "linux": "vulkan",
    "macos": "metal",
}
_VERSION_RE = re.compile(r"(\d+)")


# ---------------------------------------------------------------------------
# manifest
# ---------------------------------------------------------------------------
def load_manifest(path: Path | None = None) -> dict[str, Any]:
    """Legge il manifest degli engine pack (bundled o file utente)."""
    target = path or MANIFEST_PATH
    if not target.is_file():  # pragma: no cover - build rotta
        return {"schema": 2, "packs": []}
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:  # pragma: no cover
        raise MeshError("E_ENGINE_UNVERIFIED", detail=f"manifest engine non valido: {exc}") from exc
    return data if isinstance(data, dict) else {"schema": 2, "packs": []}


def _version_number(text: str | None) -> int:
    if not text:
        return 0
    match = _VERSION_RE.search(str(text))
    return int(match.group(1)) if match else 0


def _is_newer(candidate: str | None, current: str | None) -> bool:
    return _version_number(candidate) > _version_number(current)


def _asset_kind(name: str) -> str:
    lowered = name.lower()
    if lowered.endswith(".zip"):
        return "zip"
    if lowered.endswith(".tar.gz") or lowered.endswith(".tgz"):
        return "tar.gz"
    return "zip"


# ---------------------------------------------------------------------------
# installer
# ---------------------------------------------------------------------------
class EngineInstaller:
    """Installa/aggiorna gli engine pack e ne espone lo stato all'hub."""

    def __init__(
        self,
        config: Config,
        paths: Paths,
        db: Database | None = None,
        *,
        manifest_path: Path | None = None,
        on_installed: Callable[[], None] | None = None,
    ) -> None:
        self.config = config
        self.paths = paths
        self.db = db
        self.manifest_path = manifest_path or MANIFEST_PATH
        self.on_installed = on_installed
        self._manifest_cache: tuple[float, dict[str, Any]] | None = None
        self._busy = False
        self._lock = threading.Lock()
        self._task: asyncio.Task | None = None
        self._json_meta: dict[str, str] | None = None

    # -- meta (DB dell'hub oppure JSON per i nodi senza DB) -----------------
    @property
    def _state_file(self) -> Path:
        return self.paths.data_dir / "engine_state.json"

    def _load_json_meta(self) -> dict[str, str]:
        if self._json_meta is None:
            self._json_meta = {}
            try:
                raw = self._state_file.read_text(encoding="utf-8")
                data = json.loads(raw)
                if isinstance(data, dict):
                    self._json_meta = {str(k): str(v) for k, v in data.items()}
            except (OSError, ValueError):
                self._json_meta = {}
        return self._json_meta

    def meta_get(self, key: str) -> str | None:
        if self.db is not None:
            return self.db.get_meta(key)
        return self._load_json_meta().get(key)

    def meta_set(self, key: str, value: str) -> None:
        if self.db is not None:
            self.db.set_meta(key, value)
            return
        from ..paths import atomic_write_text

        data = dict(self._load_json_meta())
        data[key] = value
        self._json_meta = data
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self._state_file, json.dumps(data, indent=2, ensure_ascii=False))

    def _event(self, kind: str, payload: dict[str, Any]) -> None:
        if self.db is not None:
            self.db.add_event(kind, payload)

    # -- infrastruttura -----------------------------------------------------
    @property
    def engine_dir(self) -> Path:
        return effective_engine_dir(self.config, self.paths)

    def manifest(self) -> dict[str, Any]:
        try:
            mtime = self.manifest_path.stat().st_mtime
        except OSError:  # pragma: no cover
            return {"schema": 2, "packs": []}
        if self._manifest_cache and self._manifest_cache[0] == mtime:
            return self._manifest_cache[1]
        data = load_manifest(self.manifest_path)
        self._manifest_cache = (mtime, data)
        return data

    def release_info(self) -> dict[str, Any]:
        value = self.manifest().get("release")
        return value if isinstance(value, dict) else {}

    def packs_for_platform(self) -> list[dict[str, Any]]:
        platform_os = os_name()
        platform_arch = arch_name()
        packs = []
        for pack in self.manifest().get("packs", []):
            if not isinstance(pack, dict):
                continue
            if pack.get("os") and str(pack.get("os")) != platform_os:
                continue
            if pack.get("arch") and str(pack.get("arch")) != platform_arch:
                continue
            packs.append(pack)
        return packs

    def platform(self) -> dict[str, Any]:
        variants = sorted({str(pack.get("variant") or "cpu") for pack in self.packs_for_platform()})
        return {
            "os": os_name(),
            "arch": arch_name(),
            "variants": variants,
            "preferred_variant": self.preferred_variant(),
            "engine_dir": str(self.engine_dir),
        }

    def preferred_variant(self) -> str:
        configured = str(getattr(self.config.engine, "variant", "auto") or "auto").lower()
        if configured and configured != "auto":
            return configured
        return DEFAULT_VARIANTS.get(os_name(), "cpu")

    def preferred_pack(self) -> dict[str, Any] | None:
        packs = self.packs_for_platform()
        if not packs:
            return None
        variant = self.preferred_variant()
        for want in (variant, "vulkan", "cpu", "metal"):
            for pack in packs:
                if str(pack.get("variant") or "cpu") == want:
                    return pack
        return packs[0]

    def installed(self) -> list[dict[str, Any]]:
        return installed_packs(self.engine_dir)

    def current(self) -> dict[str, Any] | None:
        """Pack installato attivo (o il piu' recente) per questa piattaforma."""
        packs = self.installed()
        if not packs:
            return None
        return packs[0]

    # -- stato --------------------------------------------------------------
    def state(self) -> dict[str, Any]:
        raw = self.meta_get(STATE_META)
        if not raw:
            return {"state": "idle", "progress": 0.0, "message": None}
        try:
            data = json.loads(raw)
        except ValueError:  # pragma: no cover
            return {"state": "idle", "progress": 0.0, "message": None}
        return data if isinstance(data, dict) else {"state": "idle", "progress": 0.0}

    def _set_state(self, state: str, *, progress: float | None = None, **fields: Any) -> dict[str, Any]:
        data = self.state()
        data.update({"state": state, "updated_at": utcnow_iso()})
        if progress is not None:
            data["progress"] = round(max(0.0, min(1.0, float(progress))), 3)
        data.update(fields)
        self.meta_set(STATE_META, json.dumps(data, ensure_ascii=False))
        return data

    def _reset_state(self, **fields: Any) -> None:
        data = {"state": "idle", "progress": 0.0, "message": None}
        data.update(fields)
        self.meta_set(STATE_META, json.dumps(data, ensure_ascii=False))

    def busy(self) -> bool:
        return self._busy

    def status(self) -> dict[str, Any]:
        manifest = self.manifest()
        installed = self.installed()
        current = installed[0] if installed else None
        pinned = self.preferred_pack()
        check = self._cached_check()
        installed_version = (current or {}).get("version") or (current or {}).get("build_id")
        latest_version = (check or {}).get("latest_version") or (pinned or {}).get("version")
        update_available = bool(
            installed_version
            and latest_version
            and _is_newer(str(latest_version), str(installed_version))
        )
        notes: list[str] = []
        if not installed:
            notes.append("nessun motore installato: verra' scaricato al primo avvio se auto_install e' attivo")
        if installed and not (current or {}).get("rpc_server"):
            notes.append("server RPC non trovato nel pack installato: i job distribuiti falliranno")
        if self.config.engine.channel == "pinned":
            upstream = (check or {}).get("upstream_latest")
            if upstream and str(upstream) != str(latest_version):
                notes.append(
                    f"upstream piu' recente ({upstream}): aggiorna MeshAI oppure imposta "
                    "engine.channel = upstream per installarlo"
                )
        return {
            "engine_dir": str(self.engine_dir),
            "platform": self.platform(),
            "state": self.state(),
            "busy": self._busy,
            "installed": current,
            "installed_packs": installed,
            "pinned": pinned,
            "installed_version": installed_version,
            "latest_version": latest_version,
            "update_available": update_available,
            "channel": self.config.engine.channel,
            "auto_install": bool(self.config.engine.auto_install),
            "update_check": bool(self.config.engine.update_check),
            "release": {
                "repository": self.release_info().get("repository"),
                "pinned_build": self.release_info().get("pinned_build"),
                "version": self.release_info().get("version"),
            },
            "check": check,
            "notes": notes,
            "source": "engine-manifest",
        }

    def _cached_check(self) -> dict[str, Any] | None:
        raw = self.meta_get(CHECK_META)
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except ValueError:  # pragma: no cover
            return None
        return data if isinstance(data, dict) else None

    # -- manutenzione all'avvio --------------------------------------------
    async def ensure_async(self) -> dict[str, Any]:
        """Installazione al primo avvio + controllo aggiornamenti (non bloccante)."""
        try:
            if self.current() is None:
                if not self.config.engine.auto_install:
                    return self.status()
                pack = self.preferred_pack()
                if pack is None:
                    self._set_state(
                        "error",
                        error_code="E_BACKEND_UNAVAILABLE",
                        message="nessun engine pack per questa piattaforma nel manifesto",
                    )
                    return self.status()
                await self.install_async(pack)
            if self.config.engine.update_check:
                # a ogni avvio si guarda davvero se esiste una build piu' recente
                # (non si riusa il controllo in cache delle esecuzioni precedenti)
                await self.check_updates_async(force=True)
        except MeshError as exc:
            logger.warning("installazione motore non riuscita: %s", exc.detail or exc.code)
        except Exception:  # pragma: no cover - non blocca l'avvio dell'hub
            logger.exception("manutenzione motore fallita")
        return self.status()

    async def check_updates_async(self, *, force: bool = False) -> dict[str, Any]:
        result = await asyncio.to_thread(self._check_sync, force)
        return result

    def _check_sync(self, force: bool) -> dict[str, Any]:
        cached = self._cached_check()
        if cached and not force:
            checked = str(cached.get("checked_at") or "")
            try:
                from datetime import datetime, timezone

                when = datetime.fromisoformat(checked)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                if (datetime.now(timezone.utc) - when).total_seconds() < CHECK_TTL_S:
                    return cached
            except ValueError:  # pragma: no cover
                pass
        errors: list[str] = []
        installed = self.current()
        installed_version = (installed or {}).get("version") or (installed or {}).get("build_id")
        pinned_versions = {
            str(pack.get("version") or pack.get("build_id")) for pack in self.packs_for_platform()
        }
        pinned_latest = max(pinned_versions, key=_version_number) if pinned_versions else None
        upstream = self._upstream_release(errors)
        upstream_latest = (upstream or {}).get("build")
        latest = max(
            [item for item in (pinned_latest, upstream_latest) if item],
            key=_version_number,
            default=None,
        )
        result = {
            "checked_at": utcnow_iso(),
            "installed_version": installed_version,
            "pinned_latest": pinned_latest,
            "upstream_latest": upstream_latest,
            "upstream": upstream,
            "latest_version": latest,
            "update_available": bool(
                installed_version and latest and _is_newer(str(latest), str(installed_version))
            ),
            "channel": self.config.engine.channel,
            "source": "github-api+pinned-manifest",
            "errors": errors,
        }
        self.meta_set(CHECK_META, json.dumps(result, ensure_ascii=False))
        self._event("engine_update_checked", {
            "installed": installed_version,
            "latest": latest,
            "update_available": result["update_available"],
        })
        return result

    def _upstream_release(self, errors: list[str]) -> dict[str, Any] | None:
        """Ultima build nightly ufficiale: `/releases/latest` -> `nightly-tag.txt`."""
        release = self.release_info()
        if not release.get("latest_api") or not release.get("repository"):
            return None
        try:
            payload = _github_json(str(release["latest_api"]))
            asset_name = str(release.get("nightly_indirection") or "nightly-tag.txt")
            nightly = None
            for asset in payload.get("assets") or []:
                if asset.get("name") == asset_name:
                    nightly = asset
                    break
            if nightly is None:
                errors.append("nightly-tag.txt non trovato nella release stabile")
                return None
            text = _http_text(str(nightly.get("browser_download_url") or ""))
            build = (text or "").strip().splitlines()[0] if text else ""
            if not re.fullmatch(r"b\d+", build):
                errors.append(f"nightly-tag non riconosciuto: {build!r}")
                return None
            return {
                "build": build,
                "stable_tag": payload.get("tag_name"),
                "source_url": nightly.get("browser_download_url"),
            }
        except Exception as exc:  # noqa: BLE001 - offline non e' un errore fatale
            errors.append(str(exc)[:200])
            return None

    # -- installazione ------------------------------------------------------
    def start_install(self, *, update: bool = False) -> dict[str, Any]:
        """Avvia l'installazione in background (da API/lifespan)."""
        if self._task is not None and not self._task.done():
            raise MeshError("E_ENGINE_BUSY", detail="installazione gia' in corso")
        self._task = asyncio.ensure_future(self._install_task(update=update))
        return self.status()

    async def _install_task(self, *, update: bool) -> None:
        try:
            pack = None
            if update:
                pack = await asyncio.to_thread(self._update_pack_sync)
                if pack is None:
                    self._set_state(
                        "idle",
                        progress=1.0,
                        message="motore gia' aggiornato",
                        error_code=None,
                        error_detail=None,
                    )
                    return
            if pack is None:
                pack = self.preferred_pack()
            if pack is None:
                raise MeshError("E_BACKEND_UNAVAILABLE", detail="nessun engine pack per la piattaforma")
            await self.install_async(pack)
            if self.config.engine.update_check:
                await self.check_updates_async(force=True)
        except MeshError as exc:
            logger.warning("installazione motore: %s", exc.detail or exc.code)
        except Exception:  # pragma: no cover
            logger.exception("installazione motore fallita")

    def _update_pack_sync(self) -> dict[str, Any] | None:
        """Sceglie il pack di aggiornamento (pinnato piu' recente o upstream)."""
        check = self._check_sync(force=True)
        installed = self.current() or {}
        installed_version = installed.get("version") or installed.get("build_id")
        latest = check.get("latest_version")
        if not _is_newer(str(latest or ""), str(installed_version or "")):
            return None
        if self.config.engine.channel == "upstream":
            upstream = (check.get("upstream") or {}).get("build")
            if upstream and _is_newer(str(upstream), str(installed_version or "")):
                candidate = self._upstream_pack_sync(str(upstream))
                if candidate is not None:
                    return candidate
        return self.preferred_pack()

    async def install_async(self, pack: dict[str, Any] | None = None) -> dict[str, Any]:
        pack = pack or self.preferred_pack()
        if pack is None:
            raise MeshError("E_BACKEND_UNAVAILABLE", detail="nessun engine pack per la piattaforma")
        if not pack.get("assets"):
            raise MeshError("E_ENGINE_UNVERIFIED", detail="pack senza asset dichiarati")
        for asset in pack["assets"]:
            if not asset.get("sha256"):
                raise MeshError("E_ENGINE_UNVERIFIED", detail="asset senza sha256")
        with self._lock:
            if self._busy:
                raise MeshError("E_ENGINE_BUSY", detail="installazione gia' in corso")
            self._busy = True
        try:
            await asyncio.to_thread(self._install_sync, pack)
        finally:
            with self._lock:
                self._busy = False
        if self.on_installed is not None:
            try:
                self.on_installed()
            except Exception:  # pragma: no cover - best effort
                logger.exception("refresh del motore dopo l'installazione fallito")
        return self.status()

    def _install_sync(self, pack: dict[str, Any]) -> dict[str, Any]:
        build_id = str(pack.get("build_id") or "")
        if not build_id:
            raise MeshError("E_ENGINE_UNVERIFIED", detail="pack senza build_id")
        downloaded: list[tuple[Path, str, dict[str, Any]]] = []
        assets = list(pack.get("assets") or [])
        total_bytes = sum(int(asset.get("size_bytes") or 0) for asset in assets) or None
        downloads_dir = self.engine_dir / ".downloads"
        downloads_dir.mkdir(parents=True, exist_ok=True)
        started = utcnow_iso()
        self._set_state(
            "downloading",
            progress=0.0,
            message=f"download del motore {build_id}",
            build_id=build_id,
            version=pack.get("version"),
            started_at=started,
            finished_at=None,
            error_code=None,
            error_detail=None,
        )
        try:
            completed = 0
            last_write = 0.0

            for index, asset in enumerate(assets):
                url = str(asset.get("url") or "")
                expected = str(asset.get("sha256") or "")
                name = url.rsplit("/", 1)[-1] or f"asset-{index}.zip"
                destination = downloads_dir / f"{index}-{name}"

                def _progress(progress, _index=index) -> None:  # noqa: ANN001
                    nonlocal last_write
                    now = time.monotonic()
                    if now - last_write < 0.4 and not progress.cancelled:
                        return
                    last_write = now
                    if total_bytes:
                        done = sum(
                            int(a.get("size_bytes") or 0) for a in assets[:_index]
                        ) + int(progress.done_bytes)
                        fraction = min(1.0, done / total_bytes) * 0.75
                    else:
                        fraction = 0.75 * ((_index + (progress.fraction or 0)) / max(len(assets), 1))
                    self._set_state(
                        "downloading",
                        progress=fraction,
                        message=f"download {name}",
                        build_id=build_id,
                    )

                download_with_resume(
                    url,
                    destination,
                    expected_sha256=expected,
                    progress_cb=_progress,
                    timeout=min(float(self.config.engine.install_timeout_s), 120.0),
                )
                downloaded.append((destination, str(asset.get("kind") or _asset_kind(name)), asset))
                completed += int(asset.get("size_bytes") or 0)

            self._set_state(
                "extracting",
                progress=0.8,
                message="estrazione dei binari",
                build_id=build_id,
            )
            temp = self.engine_dir / f".tmp-{build_id}"
            _rmtree(temp)
            temp.mkdir(parents=True, exist_ok=True)
            try:
                for path, kind, _asset in downloaded:
                    if kind == "tar.gz":
                        _extract_tar(path, temp)
                    else:
                        _extract_zip(path, temp)
                self._set_state(
                    "installing",
                    progress=0.9,
                    message="verifica e attivazione",
                    build_id=build_id,
                )
                staging = self._prepare_staging(build_id, temp, pack)
                self._activate(staging, build_id, pack)
            finally:
                _rmtree(temp)

            for path, _kind, _asset in downloaded:
                try:
                    path.unlink(missing_ok=True)
                except OSError:  # pragma: no cover
                    pass
            _rmtree(downloads_dir)
            self._set_state(
                "installed",
                progress=1.0,
                message=f"motore {build_id} installato",
                build_id=build_id,
                version=pack.get("version"),
                finished_at=utcnow_iso(),
                error_code=None,
                error_detail=None,
            )
            self._event("engine_installed", {"build_id": build_id, "version": pack.get("version")})
            return {"build_id": build_id}
        except MeshError as exc:
            self._set_state(
                "error",
                message=exc.message(),
                error_code=exc.code,
                error_detail=exc.detail,
                build_id=build_id,
                finished_at=utcnow_iso(),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            self._set_state(
                "error",
                message="installazione del motore non riuscita",
                error_code="E_ENGINE_INSTALL_FAILED",
                error_detail=str(exc)[:400],
                build_id=build_id,
                finished_at=utcnow_iso(),
            )
            raise MeshError("E_ENGINE_INSTALL_FAILED", detail=str(exc)[:400]) from exc

    def _prepare_staging(self, build_id: str, temp: Path, pack: dict[str, Any]) -> Path:
        server = _locate_binary(temp, "llama-server")
        rpc = _locate_binary(temp, "rpc-server")
        if server is None:
            raise MeshError("E_ENGINE_INSTALL_FAILED", detail="llama-server non trovato nell'archivio")
        if rpc is None:
            raise MeshError(
                "E_ENGINE_INSTALL_FAILED",
                detail="server RPC non trovato nell'archivio (rpc-server/ggml-rpc-server)",
            )
        staging = self.engine_dir / f".stage-{build_id}"
        _rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        _copy_children(server.parent, staging)
        if rpc.parent != server.parent:
            shutil.copy2(rpc, staging / rpc.name)
        # verifica dei binari dichiarati nel manifest (se presenti)
        for declared, expected in (pack.get("binaries") or {}).items():
            found = _locate_binary(staging, declared)
            if found is None:
                raise MeshError("E_ENGINE_INSTALL_FAILED", detail=f"binario dichiarato assente: {declared}")
            actual = binary_sha256(found, prefix=64)
            if str(expected).lower() != actual.lower():
                raise MeshError(
                    "E_ENGINE_UNVERIFIED",
                    detail=f"sha256 di {declared} diverso: atteso {expected}, ottenuto {actual}",
                )
        _chmod_exec(staging)
        return staging

    def _activate(self, staging: Path, build_id: str, pack: dict[str, Any]) -> None:
        target = self.engine_dir / build_id
        backup: Path | None = None
        if target.exists():
            backup = self.engine_dir / f".old-{build_id}-{int(time.time())}"
            try:
                target.rename(backup)
            except OSError as exc:
                raise MeshError(
                    "E_ENGINE_INSTALL_FAILED",
                    detail=(
                        f"impossibile sostituire il pack {build_id}: {exc} "
                        "(chiudi i job in esecuzione e riprova)"
                    ),
                ) from exc
        try:
            os.replace(staging, target)
        except OSError as exc:  # pragma: no cover
            raise MeshError("E_ENGINE_INSTALL_FAILED", detail=f"sostituzione del pack fallita: {exc}") from exc
        if backup is not None:
            _rmtree(backup)
        record = {
            "build_id": build_id,
            "version": pack.get("version"),
            "variant": pack.get("variant"),
            "os": pack.get("os"),
            "arch": pack.get("arch"),
            "active": True,
            "installed_at": utcnow_iso(),
            "sha256": [asset.get("sha256") for asset in pack.get("assets") or []],
            "source": pack.get("source") or "manifest",
            "notes": pack.get("notes") or "",
            "binaries": {
                name: binary_sha256(found, prefix=64)
                for name, found in (
                    ("llama-server", _locate_binary(target, "llama-server")),
                    ("rpc-server", _locate_binary(target, "rpc-server")),
                )
                if found is not None
            },
        }
        write_pack_record(target, record)
        # un solo pack attivo alla volta
        for other in self.installed():
            if other["build_id"] == build_id:
                continue
            directory = Path(other["path"])
            old = read_pack_record(directory)
            if old:
                old["active"] = False
                write_pack_record(directory, old)
        if self.db is not None:
            self.db.execute(
                "INSERT INTO engine_packs(build_id, os, arch, variant, version, path, sha256, state, "
                "manifest_json, installed_at) VALUES(?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(build_id) DO UPDATE SET state=excluded.state, path=excluded.path, "
                "installed_at=excluded.installed_at",
                (
                    build_id,
                    str(pack.get("os") or os_name()),
                    str(pack.get("arch") or arch_name()),
                    str(pack.get("variant") or "cpu"),
                    str(pack.get("version") or ""),
                    str(target),
                    str((pack.get("assets") or [{}])[0].get("sha256") or ""),
                    "installed",
                    json.dumps(pack, ensure_ascii=False),
                    utcnow_iso(),
                ),
            )

    # -- upstream (build nightly) ------------------------------------------
    def _upstream_pack_sync(self, build: str) -> dict[str, Any] | None:
        release = self.release_info()
        repository = str(release.get("repository") or "")
        template = str(release.get("download_url") or "")
        if not repository or not template:
            return None
        pinned = self.preferred_pack()
        if pinned is None:
            return None
        pattern = str(pinned.get("asset_pattern") or "")
        if not pattern:
            return None
        names = [pattern.format(build=build)]
        for extra in pinned.get("extra_asset_patterns") or []:
            names.append(str(extra).format(build=build))
        try:
            payload = _github_json(f"https://api.github.com/repos/{repository}/releases/tags/{build}")
        except Exception:  # noqa: BLE001
            return None
        assets_by_name = {
            str(asset.get("name")): asset for asset in payload.get("assets") or []
            if isinstance(asset, dict)
        }
        resolved: list[dict[str, Any]] = []
        for name in names:
            asset = assets_by_name.get(name)
            if asset is None:
                return None
            digest = str(asset.get("digest") or "")
            if not digest.lower().startswith("sha256:"):
                return None
            url = str(asset.get("browser_download_url") or template.format(build=build, asset=name))
            resolved.append(
                {
                    "url": url,
                    "sha256": digest.split(":", 1)[1].lower(),
                    "size_bytes": asset.get("size"),
                    "kind": _asset_kind(name),
                }
            )
        return {
            "build_id": f"{build}-{pinned.get('os')}-{pinned.get('arch')}-{pinned.get('variant')}",
            "version": build,
            "os": pinned.get("os"),
            "arch": pinned.get("arch"),
            "variant": pinned.get("variant"),
            "asset_pattern": pattern,
            "extra_asset_patterns": list(pinned.get("extra_asset_patterns") or []),
            "assets": resolved,
            "binaries": {},
            "source": "upstream-github-digest",
            "notes": f"build nightly {build} verificata con il digest sha256 dell'API GitHub",
        }


# ---------------------------------------------------------------------------
# helper http / file
# ---------------------------------------------------------------------------
def _github_json(url: str, *, timeout: float = 12.0) -> dict[str, Any]:
    headers = {"User-Agent": "meshai-engine/1", "Accept": "application/vnd.github+json"}
    token = (os.environ.get("MESHAI_GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers=headers)
        if response.status_code != 200:
            raise MeshError("E_REPO_UNAVAILABLE", detail=f"HTTP {response.status_code} da {url}")
        data = response.json()
    return data if isinstance(data, dict) else {}


def _http_text(url: str, *, timeout: float = 12.0) -> str:
    if not url:
        return ""
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url, headers={"User-Agent": "meshai-engine/1"})
        if response.status_code != 200:
            raise MeshError("E_REPO_UNAVAILABLE", detail=f"HTTP {response.status_code} da {url}")
        return response.text[:200]


def _rmtree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def _copy_children(source: Path, destination: Path) -> None:
    for item in source.iterdir():
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _locate_binary(root: Path, stem: str) -> Path | None:
    from .packs import BINARY_ALIASES

    base = stem[:-4] if stem.lower().endswith(".exe") else stem
    aliases = BINARY_ALIASES.get(base, (base,))
    names: set[str] = set()
    for alias in aliases:
        names.add(alias)
        names.add(f"{alias}.exe")
    for name in names:
        direct = root / name
        if direct.is_file():
            return direct
    for path in root.rglob("*"):
        if path.is_file() and path.name in names:
            return path
    return None


def _safe_members(names: list[str], base: Path) -> None:
    base_resolved = base.resolve()
    for name in names:
        target = (base / name).resolve()
        if os.path.commonpath([str(base_resolved), str(target)]) != str(base_resolved):
            raise MeshError("E_ENGINE_INSTALL_FAILED", detail=f"archivio non sicuro: {name}")


def _extract_zip(path: Path, destination: Path) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            _safe_members(archive.namelist(), destination)
            archive.extractall(destination)
    except (zipfile.BadZipFile, OSError) as exc:
        raise MeshError("E_ENGINE_INSTALL_FAILED", detail=f"estrazione zip fallita: {exc}") from exc


def _extract_tar(path: Path, destination: Path) -> None:
    try:
        with tarfile.open(path, "r:gz") as archive:
            members = archive.getmembers()
            _safe_members([member.name for member in members], destination)
            safe = [member for member in members if not (member.issym() or member.islnk())]
            archive.extractall(destination, members=safe)
    except (tarfile.TarError, OSError) as exc:
        raise MeshError("E_ENGINE_INSTALL_FAILED", detail=f"estrazione tar.gz fallita: {exc}") from exc


def _chmod_exec(directory: Path) -> None:
    if os_name() == "windows":
        return
    for path in directory.rglob("*"):
        if path.is_file() and path.name in {
            "llama-server", "ggml-rpc-server", "rpc-server",
            "llama-cli", "llama-bench",
        }:
            try:
                path.chmod(path.stat().st_mode | 0o755)
            except OSError:  # pragma: no cover
                pass


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()
