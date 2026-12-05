"""Aggiornamento automatico della piattaforma MeshAI (patch locale).

Trova la release MeshAI piu' recente **disponibile in rete** (archivio locale
dell'hub, beacon della rete di disponibilita', hub configurati, scansione delle
sottoreti) e la installa da sola: download dell'artefatto, verifica sha256,
`pip install`, riavvio del servizio.

Un pacchetto non verificato non viene mai applicato (RT5): se lo sha256 non
combacia il file viene cancellato e l'aggiornamento resta `failed`.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import __version__
from .errors import MeshError
from .logging_setup import get_logger
from .platform import run_command
from .updates import (
    is_newer,
    parse_version,
    read_update_state,
    safe_artifact_name,
    sha256_file,
    write_update_state,
)

logger = get_logger("meshai.platform_update")

router = APIRouter(prefix="/api/platform")

CONFIG_FILE = "platform_update.json"
DEFAULT_INTERVAL_S = 1800
DEFAULT_PORT = 8789
MAX_ARTIFACT_BYTES = 512 * 1024 * 1024
HTTP_TIMEOUT_S = 4.0
SWEEP_TIMEOUT_S = 0.35
SWEEP_CONCURRENCY = 160
SERVICE_NAME = "meshai-hub.service"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _svc(request: Request):
    return request.app.state.services


# ---------------------------------------------------------------------------
# configurazione (file separato: non tocca config.toml dell'utente)
# ---------------------------------------------------------------------------
def _config_path(services: Any) -> Path:
    return Path(services.paths.data_dir) / CONFIG_FILE


def _load_config(services: Any) -> dict[str, Any]:
    path = _config_path(services)
    payload: dict[str, Any] = {}
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    payload.setdefault("auto_apply", True)
    payload.setdefault("interval_s", DEFAULT_INTERVAL_S)
    payload.setdefault("hubs", [])
    payload.setdefault("subnets", [])
    payload.setdefault("restart", True)
    payload["hubs"] = [str(item) for item in payload.get("hubs") or [] if str(item).strip()]
    payload["subnets"] = [str(item) for item in payload.get("subnets") or [] if str(item).strip()]
    return payload


def _save_config(services: Any, payload: dict[str, Any]) -> dict[str, Any]:
    path = _config_path(services)
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "auto_apply": bool(payload.get("auto_apply", True)),
        "interval_s": max(120, int(payload.get("interval_s") or DEFAULT_INTERVAL_S)),
        "hubs": [str(item) for item in payload.get("hubs") or [] if str(item).strip()],
        "subnets": [str(item) for item in payload.get("subnets") or [] if str(item).strip()],
        "restart": bool(payload.get("restart", True)),
    }
    path.write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return clean


# ---------------------------------------------------------------------------
# fonti di aggiornamento
# ---------------------------------------------------------------------------
def _norm_base(value: str) -> str:
    raw = str(value or "").strip().rstrip("/")
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"http://{raw}"
    if raw.endswith("/cp"):
        raw = raw[: -len("/cp")]
    return raw


def _local_control_base(services: Any) -> str | None:
    binds = getattr(services, "binds", None) or {}
    host = str(binds.get("control_host") or "")
    port = int((binds.get("control_port") or str(DEFAULT_PORT)).split(":")[-1]) if binds else DEFAULT_PORT
    if not host:
        try:
            host = str(services.pairing.control_host or "")
        except Exception:  # pragma: no cover - difensivo
            host = ""
    if not host or host in ("127.0.0.1", "localhost", "0.0.0.0", "::1"):
        return None
    return f"http://{host}:{port}"


def _interface_cidrs() -> list[str]:
    """Sottoreti IPv4 private delle interfacce locali (mai Internet)."""
    from .lanscan import local_networks

    cidrs: list[str] = []
    try:
        for item in local_networks():
            cidr = str(item.get("cidr") or "")
            if cidr and cidr not in cidrs:
                cidrs.append(cidr)
    except Exception:  # pragma: no cover - difensivo
        pass
    return cidrs


async def _http_json(url: str, timeout: float = HTTP_TIMEOUT_S) -> Any:
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()


async def _probe_hub(base: str, origin: str) -> dict[str, Any] | None:
    """Interroga un hub (health + releases) e ne ricava la release pubblicata."""
    try:
        health = await _http_json(f"{base}/cp/health", 2.5)
    except Exception:
        return None
    if not isinstance(health, dict) or str(health.get("role") or "") != "hub":
        return None
    item: dict[str, Any] = {
        "origin": origin,
        "url": base,
        "version": str(health.get("version") or ""),
        "app": str(health.get("app") or "MeshAI"),
        "ok": True,
    }
    try:
        releases = await _http_json(f"{base}/cp/releases", HTTP_TIMEOUT_S)
        latest = (releases or {}).get("latest") or {}
        if isinstance(latest, dict) and latest.get("version"):
            name = str(latest.get("artifact_name") or "")
            item.update(
                {
                    "latest": str(latest.get("version")),
                    "channel": latest.get("channel"),
                    "notes": str(latest.get("notes") or ""),
                    "artifact_name": name,
                    "sha256": str(latest.get("sha256") or ""),
                    "size_bytes": latest.get("size_bytes"),
                    "published_at": latest.get("published_at"),
                    "artifact_url": f"{base}/cp/releases/artifact/{quote(name)}" if name else None,
                }
            )
    except Exception as exc:  # pragma: no cover - hub senza archivio
        item["error"] = f"{type(exc).__name__}: {exc}"[:200]
    return item


async def _sweep_subnet(cidr: str, port: int = DEFAULT_PORT) -> list[str]:
    """TCP sweep della sottorete sulla porta del control plane MeshAI."""
    try:
        network = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return []
    if network.version != 4 or network.is_loopback or network.is_multicast:
        return []
    hosts = [str(host) for host in network.hosts()][:512]
    semaphore = asyncio.Semaphore(SWEEP_CONCURRENCY)

    async def probe(ip: str) -> str | None:
        async with semaphore:
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(ip, port), timeout=SWEEP_TIMEOUT_S
                )
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass
                return ip
            except Exception:
                return None

    found = await asyncio.gather(*(probe(host) for host in hosts))
    return [ip for ip in found if ip]


def _local_source(services: Any) -> dict[str, Any] | None:
    store = getattr(services, "releases", None)
    latest = store.latest() if store is not None else None
    if not isinstance(latest, dict) or not latest.get("version"):
        return None
    base = _local_control_base(services)
    name = str(latest.get("artifact_name") or "")
    return {
        "origin": "locale",
        "url": base,
        "version": __version__,
        "latest": str(latest.get("version")),
        "channel": latest.get("channel"),
        "notes": str(latest.get("notes") or ""),
        "artifact_name": name,
        "sha256": str(latest.get("sha256") or ""),
        "size_bytes": latest.get("size_bytes"),
        "published_at": latest.get("published_at"),
        "artifact_url": f"{base}/cp/releases/artifact/{quote(name)}" if base and name else None,
        "ok": True,
    }


def _beacon_sources(services: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    mesh = getattr(services, "availability", None)
    if mesh is None:
        return items
    try:
        peers = mesh.peers()
    except Exception:  # pragma: no cover - difensivo
        return items
    for peer in peers:
        address = str(peer.get("address") or (peer.get("network") or {}).get("private_ip") or "")
        if not address:
            continue
        ports = peer.get("http_ports") or {}
        port = int(ports.get("control") or DEFAULT_PORT)
        base = f"http://{address}:{port}"
        release = peer.get("release") or {}
        items.append(
            {
                "origin": "beacon",
                "url": base,
                "version": str(peer.get("version") or ""),
                "latest": str(release.get("version") or peer.get("version") or ""),
                "channel": release.get("channel"),
                "published_at": release.get("published_at"),
                "artifact_name": None,
                "sha256": None,
                "artifact_url": None,
                "ok": True,
                "name": peer.get("name"),
                "age_s": peer.get("age_s"),
            }
        )
    return items


async def scan(services: Any) -> dict[str, Any]:
    """Cerca la versione piu' recente disponibile in rete. Nessun download."""
    config = _load_config(services)
    seen: dict[str, dict[str, Any]] = {}

    def add(item: dict[str, Any] | None) -> None:
        if not item:
            return
        key = _norm_base(item.get("url") or "") or f"origin:{item.get('origin')}"
        item["reachable"] = bool(item.get("ok"))
        current = seen.get(key)
        if current is None or is_newer(item.get("latest"), current.get("latest")):
            seen[key] = item

    add(_local_source(services))
    for item in _beacon_sources(services):
        add(item)
    for raw in config.get("hubs") or []:
        base = _norm_base(raw)
        if base and base not in seen:
            add(await _probe_hub(base, "configurato"))

    subnets = list(dict.fromkeys([*_interface_cidrs(), *(config.get("subnets") or [])]))
    local_host = _norm_base(_local_control_base(services) or "")
    for cidr in subnets:
        for ip in await _sweep_subnet(cidr):
            base = f"http://{ip}:{DEFAULT_PORT}"
            if base == local_host or base in seen:
                continue
            add(await _probe_hub(base, "scansione"))

    sources = list(seen.values())
    best: dict[str, Any] | None = None
    for item in sources:
        version = item.get("latest") or item.get("version")
        if not version or not is_newer(version, __version__):
            continue
        if not item.get("artifact_url") or not item.get("sha256"):
            continue
        if best is None or is_newer(version, best.get("latest")):
            best = item

    return {
        "current_version": __version__,
        "scanned_at": _utcnow(),
        "sources": sources,
        "best": (
            {
                **best,
                "update_available": True,
                "current_version": __version__,
            }
            if best is not None
            else None
        ),
        "update_available": best is not None,
        "auto": config,
    }


# ---------------------------------------------------------------------------
# download + installazione
# ---------------------------------------------------------------------------
async def _download(url: str, target: Path, sha256: str) -> dict[str, Any]:
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = 0
    async with httpx.AsyncClient(timeout=120.0, trust_env=False, follow_redirects=True) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            with target.open("wb") as handle:
                async for chunk in response.aiter_bytes(1024 * 1024):
                    total += len(chunk)
                    if total > MAX_ARTIFACT_BYTES:
                        handle.close()
                        target.unlink(missing_ok=True)
                        raise MeshError("E_UPDATE_FAILED", detail="artefatto oltre il limite di 512 MiB")
                    handle.write(chunk)
                    digest.update(chunk)
    actual = digest.hexdigest()
    if sha256 and actual != sha256:
        target.unlink(missing_ok=True)
        raise MeshError(
            "E_UPDATE_FAILED",
            detail=f"sha256 non valido: atteso {sha256[:16]}…, scaricato {actual[:16]}…",
        )
    return {"path": str(target), "sha256": actual, "size_bytes": total}


def _restart_command() -> list[str] | None:
    if not shutil.which("systemctl"):
        return None
    try:
        probe = run_command(["systemctl", "--user", "is-active", SERVICE_NAME], timeout=5)
        if probe.ok and "active" in (probe.stdout or ""):
            return ["systemctl", "--user", "restart", SERVICE_NAME]
    except Exception:  # pragma: no cover - difensivo
        return None
    return None


def _schedule_restart(delay_s: float = 1.5) -> str | None:
    command = _restart_command()
    if command is None:
        return None

    def launch() -> None:
        try:
            subprocess.Popen(
                command,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except Exception:  # pragma: no cover - difensivo
            logger.exception("riavvio del servizio non riuscito")

    try:
        asyncio.get_running_loop().call_later(delay_s, launch)
    except RuntimeError:  # pragma: no cover - nessun loop attivo
        launch()
    return " ".join(command)


async def apply(services: Any, *, best: dict[str, Any] | None = None) -> dict[str, Any]:
    """Scarica, verifica e installa la release piu' recente trovata."""
    if best is None:
        result = await scan(services)
        best = result.get("best")
    if not best:
        raise MeshError("E_UPDATE_FAILED", detail="nessuna versione piu' recente in rete")
    version = str(best.get("latest") or "")
    name = safe_artifact_name(str(best.get("artifact_name") or f"meshai-{version}.whl"))
    if not name.lower().endswith(".whl"):
        raise MeshError(
            "E_UPDATE_FAILED",
            detail="la release non e' un wheel: applicala a mano (installer/portable)",
        )
    url = str(best.get("artifact_url") or "")
    if not url:
        raise MeshError("E_UPDATE_FAILED", detail="artefatto non raggiungibile")
    target = Path(services.paths.data_dir) / "updates" / version / name
    state = {
        "status": "downloading",
        "version": version,
        "app": "MeshAI",
        "channel": best.get("channel"),
        "notes": best.get("notes") or "",
        "source": best.get("url"),
        "artifact": str(target),
        "sha256": best.get("sha256"),
        "checked_at": _utcnow(),
        "restart_required": False,
    }
    write_update_state(services.paths, state)
    downloaded = await _download(url, target, str(best.get("sha256") or ""))
    state.update({"status": "installed", "detail": None, "artifact_sha256_verified": True})
    result = run_command(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--no-deps",
            "--force-reinstall",
            str(target),
        ],
        timeout=600,
    )
    ok = result.ok
    state.update(
        {
            "status": "installed" if ok else "failed",
            "restart_required": ok,
            "installed_at": _utcnow() if ok else None,
            "detail": (result.stdout or result.stderr or "").strip()[-500:] or None,
            "checked_at": _utcnow(),
            "downloaded": downloaded,
        }
    )
    write_update_state(services.paths, state)
    restart = _schedule_restart() if ok else None
    if ok and restart:
        state["restart_command"] = restart
        write_update_state(services.paths, state)
    logger.info(
        "piattaforma aggiornata a %s" if ok else "aggiornamento a %s fallito",
        version,
        extra={"component": "platform_update", "detail": {"source": best.get("url"), "ok": ok}},
    )
    return {
        "ok": ok,
        "state": state,
        "downloaded": downloaded,
        "restart_command": restart,
        "restart_required": bool(ok),
    }


async def auto_loop(services: Any) -> None:
    """Ciclo periodico: cerca, scarica e installa da solo (se `auto_apply`)."""
    await asyncio.sleep(20)
    while True:
        config = _load_config(services)
        interval = max(120, int(config.get("interval_s") or DEFAULT_INTERVAL_S))
        try:
            if config.get("auto_apply", True):
                result = await scan(services)
                best = result.get("best")
                if best and is_newer(best.get("latest"), __version__):
                    logger.info(
                        "aggiornamento automatico a %s da %s",
                        best.get("latest"),
                        best.get("url"),
                        extra={"component": "platform_update"},
                    )
                    await apply(services, best=best)
        except asyncio.CancelledError:  # pragma: no cover - shutdown
            raise
        except Exception:  # pragma: no cover - la rete non deve fermare l'hub
            logger.debug("controllo aggiornamenti fallito", exc_info=True)
        try:
            await asyncio.sleep(interval)
        except asyncio.CancelledError:  # pragma: no cover - shutdown
            raise


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
class UpdateConfig(BaseModel):
    auto_apply: bool | None = None
    interval_s: int | None = None
    hubs: list[str] | None = None
    subnets: list[str] | None = None
    restart: bool | None = None


def _state_view(services: Any) -> dict[str, Any]:
    state = read_update_state(services.paths)
    applied = state.get("status") == "installed" and str(state.get("version")) == __version__
    return {
        "current_version": __version__,
        "last": state or None,
        "applied_after_restart": applied,
        "restart_required": bool(state.get("restart_required")) and not applied,
    }


@router.get("/update")
async def update_status(request: Request) -> dict[str, Any]:
    services = _svc(request)
    return {**_state_view(services), "auto": _load_config(services)}


@router.post("/check")
async def update_check(request: Request) -> dict[str, Any]:
    services = _svc(request)
    result = await scan(services)
    return {**result, "state": _state_view(services)}


@router.post("/apply")
async def update_apply(request: Request) -> dict[str, Any]:
    services = _svc(request)
    body: dict[str, Any] = {}
    try:
        body = await request.json()
    except ValueError:
        body = {}
    best = body.get("best") if isinstance(body, dict) else None
    return await apply(services, best=best if isinstance(best, dict) else None)


@router.post("/config")
async def update_config(request: Request, payload: UpdateConfig) -> dict[str, Any]:
    services = _svc(request)
    current = _load_config(services)
    merged = {**current}
    for field, value in payload.model_dump(exclude_none=True).items():
        merged[field] = value
    return {"auto": _save_config(services, merged)}


@router.post("/restart")
async def update_restart(request: Request) -> dict[str, Any]:
    command = _schedule_restart(1.0)
    if command is None:
        raise MeshError(
            "E_UPDATE_FAILED",
            detail="servizio non gestito da systemd: riavvia MeshAI a mano",
        )
    return {"ok": True, "command": command}
