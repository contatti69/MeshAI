"""Engine pack: binari del motore pinned per OS/arch con sha256 (cap. 9.2/15.1).

Un engine pack e' una cartella `<engine_dir>/<build_id>/` con `llama-server` e il
server RPC (`rpc-server` nelle build <= b9823, `ggml-rpc-server` da b9824).
Il manifest degli pack e' `engine-packs.json` (bundled + eventuale file utente).
Regola: **nessun binario non verificato** viene eseguito; l'installazione passa
sempre da `engine/installer.py` (sha256 dell'archivio +, se dichiarati, dei binari).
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
#: nomi accettati del server RPC (rinominato in `ggml-rpc-server` da b9824)
RPC_BINARY_ALIASES = ("rpc-server", "ggml-rpc-server")
BINARY_ALIASES: dict[str, tuple[str, ...]] = {
    "llama-server": ("llama-server",),
    "rpc-server": RPC_BINARY_ALIASES,
    "ggml-rpc-server": RPC_BINARY_ALIASES,
}


def load_pack_manifest(extra: Path | None = None) -> dict[str, Any]:
    """Legge il manifest degli engine pack (bundled + eventuale extra utente)."""
    data: dict[str, Any] = {"schema": 1, "packs": []}
    for path in (p for p in (_PACK_FILE, extra) if p is not None):
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:  # pragma: no cover
            raise MeshError("E_VALIDATION", detail=f"engine pack manifest non valido: {exc}") from exc
        data["packs"].extend(raw.get("packs", []))
    return data


def pack_for_platform(pack: dict[str, Any]) -> bool:
    os_value = pack.get("os")
    arch_value = pack.get("arch")
    return (not os_value or os_value == os_name()) and (not arch_value or arch_value == arch_name())


def installed_packs(engine_dir: Path) -> list[dict[str, Any]]:
    """Elenca gli engine pack installati e verificabili su disco.

    Ordine: pack attivo per primo, poi versione piu' recente (il numero di build
    `bXXXXX` viene confrontato numericamente, non come stringa).
    """
    found: list[dict[str, Any]] = []
    if not engine_dir.is_dir():
        return found
    for candidate in sorted(engine_dir.iterdir()):
        if not candidate.is_dir() or candidate.name.startswith("."):
            continue
        server = _find_binary(candidate, "llama-server")
        if server is None:
            continue
        record = read_pack_record(candidate)
        found.append(
            {
                "build_id": candidate.name,
                "path": str(candidate),
                "llama_server": str(server),
                "rpc_server": str(_find_binary(candidate, "rpc-server") or ""),
                "variant": _guess_variant(candidate, server),
                "version": record.get("version") or None,
                "active": bool(record.get("active")),
            }
        )
    found.sort(key=_pack_order, reverse=True)
    return found


def _pack_order(pack: dict[str, Any]) -> tuple[int, int]:
    version = str(pack.get("version") or pack.get("build_id") or "")
    numbers = "".join(ch for ch in version if ch.isdigit())
    build = int(numbers) if numbers else 0
    return (1 if pack.get("active") else 0, build)


def read_pack_record(directory: Path) -> dict[str, Any]:
    """Legge `<pack>/pack.json` (metadati scritti dall'installer).

    `utf-8-sig` accetta anche il BOM (file modificato a mano su Windows): senza
    BOM si comporta come `utf-8`.
    """
    path = directory / "pack.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):  # pragma: no cover - file corrotto
        return {}
    return data if isinstance(data, dict) else {}


def write_pack_record(directory: Path, record: dict[str, Any]) -> None:
    """Scrive `<pack>/pack.json` in modo atomico."""
    from ..paths import atomic_write_text

    atomic_write_text(directory / "pack.json", json.dumps(record, indent=2, ensure_ascii=False))


def _find_binary(directory: Path, stem: str) -> Path | None:
    """Trova un binario per nome (con alias e `.exe`, anche nei sottotipi)."""
    base = stem[:-4] if stem.lower().endswith(".exe") else stem
    aliases = BINARY_ALIASES.get(base, (base,))
    names: set[str] = set()
    for alias in aliases:
        names.add(alias)
        names.add(f"{alias}.exe")
    for name in names:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    # fallback: un livello di sottocartella (alcune build estraggono in `bin/`)
    for child in directory.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        for name in names:
            candidate = child / name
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
