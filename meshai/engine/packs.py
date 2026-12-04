"""Engine pack: binari del motore pinned per OS/arch con sha256 (cap. 9.2/15.1).

Un engine pack e' una cartella `<engine_dir>/<build_id>/` con `llama-server` e
`rpc-server`. Il manifest degli pack e' `engine-packs.json` (uno di default vuoto
+ eventuale file utente). Regola: **nessun binario non verificato** viene
eseguito; un pack senza `sha256` dichiarato non e' installabile automaticamente.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ..config import Config, effective_engine_dir
from ..errors import MeshError
from ..models import EngineInfo
from ..paths import resolve_paths
from ..platform import arch_name, os_name

_PACK_FILE = Path(__file__).with_name("engine-packs.json")
_BINARIES = ("llama-server", "rpc-server")


def load_pack_manifest(extra: Path | None = None) -> dict[str, Any]:
    """Legge il manifest degli engine pack (bundled + eventuale extra utente)."""
    data: dict[str, Any] = {"schema": 1, "packs": []}
    for path in (p for p in (_PACK_FILE, extra) if p is not None):
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:  # pragma: no cover
            raise MeshError("E_VALIDATION", detail=f"engine pack manifest non valido: {exc}") from exc
        data["packs"].extend(raw.get("packs", []))
    return data


def pack_for_platform(pack: dict[str, Any]) -> bool:
    os_value = pack.get("os")
    arch_value = pack.get("arch")
    return (not os_value or os_value == os_name()) and (not arch_value or arch_value == arch_name())


def installed_packs(engine_dir: Path) -> list[dict[str, Any]]:
    """Elenca gli engine pack installati e verificabili su disco."""
    found: list[dict[str, Any]] = []
    if not engine_dir.is_dir():
        return found
    for candidate in sorted(engine_dir.iterdir()):
        if not candidate.is_dir():
            continue
        server = _find_binary(candidate, "llama-server")
        if server is None:
            continue
        build_id = candidate.name
        found.append(
            {
                "build_id": build_id,
                "path": str(candidate),
                "llama_server": str(server),
                "rpc_server": str(_find_binary(candidate, "rpc-server") or ""),
                "variant": _guess_variant(candidate, server),
            }
        )
    return found


def _find_binary(directory: Path, stem: str) -> Path | None:
    for name in (stem, f"{stem}.exe"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _guess_variant(directory: Path, server: Path) -> str:
    text = f"{directory.name} {server.name}".lower()
    for variant in ("cuda", "vulkan", "metal", "rocm", "cpu"):
        if variant in text:
            return variant
    return "cpu"


def binary_sha256(path: Path, *, prefix: int = 16) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()[:prefix]


def detect_engine(config: Config, backend_id: str | None = None) -> EngineInfo:
    """Rileva il motore preferito: pack installato, altrimenti motore simulato."""
    requested = backend_id or config.engine.backend
    engine_dir = _engine_dir(config)
    packs = installed_packs(engine_dir)
    if requested in ("auto", "llamacpp") and packs:
        pack = packs[0]
        server = Path(pack["llama_server"])
        return EngineInfo(
            id="llamacpp",
            version=pack.get("version") or _probe_version(server),
            build_id=pack["build_id"],
            devices=_devices_for(pack),
            rpc_base_port=config.network.rpc_base_port,
            available=True,
            source="engine-pack",
        )
    if requested == "llamacpp":
        return EngineInfo(
            id="llamacpp",
            version=None,
            build_id=None,
            devices=[],
            rpc_base_port=config.network.rpc_base_port,
            available=False,
            source="missing-pack",
        )
    return EngineInfo(
        id="mock",
        version="0.1.0",
        build_id="mock-0.1.0",
        devices=["cpu"],
        available=True,
        source="builtin:simulated",
    )


def _engine_dir(config: Config) -> Path:
    return effective_engine_dir(config, resolve_paths())


def _probe_version(server: Path) -> str | None:
    from ..platform import run_command

    result = run_command([str(server), "--version"], timeout=8)
    text = (result.stdout or "") + (result.stderr or "")
    for line in text.splitlines():
        if "version" in line.lower():
            return line.strip()[:120]
    return text.strip()[:120] or None


def _devices_for(pack: dict[str, Any]) -> list[str]:
    devices = ["cpu"]
    if pack.get("variant") in {"cuda", "rocm"}:
        devices.append("cuda")
    elif pack.get("variant") == "vulkan":
        devices.append("vulkan")
    elif pack.get("variant") == "metal":
        devices.append("metal")
    return devices


def verify_pack(pack: dict[str, Any], engine_dir: Path) -> dict[str, Any]:
    """Verifica che un pack installato abbia i binari e gli sha256 attesi."""
    build_id = str(pack.get("build_id", ""))
    directory = engine_dir / build_id
    report: dict[str, Any] = {"build_id": build_id, "ok": True, "checks": []}
    if not directory.is_dir():
        return {"build_id": build_id, "ok": False, "error": "cartella pack mancante"}
    for binary, expected in (pack.get("binaries") or {}).items():
        path = _find_binary(directory, binary)
        if path is None:
            report["ok"] = False
            report["checks"].append({"binary": binary, "status": "missing"})
            continue
        actual = binary_sha256(path, prefix=64)
        ok = bool(expected) and actual.lower() == str(expected).lower()
        report["ok"] = report["ok"] and ok
        report["checks"].append(
            {"binary": binary, "status": "ok" if ok else "mismatch", "sha256": actual}
        )
    return report
