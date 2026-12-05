"""Rilevamento hardware e costruzione del manifest del nodo (cap. 8.4).

Ogni dato ha una `source`: `psutil`, `nvidia-smi`, `system_profiler`,
`rocm-smi`, `unknown`. Se un dato non e' rilevabile resta `None` (mai inventato,
RT5); il planner lo tratta come «non dichiarato».
"""

from __future__ import annotations

import json
import platform
import shutil
from pathlib import Path
from typing import Any

from . import APP_NAME, PROTOCOL_VERSION, __version__
from .config import Config
from .models import (
    CpuInfo,
    CachedModel,
    DiskInfo,
    EngineInfo,
    GpuInfo,
    LimitInfo,
    NetworkInfo,
    NodeManifest,
)
from .paths import is_macos, resolve_paths
from .platform import arch_name, os_name, private_ip, run_command


def _memory() -> tuple[float | None, float | None]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        return round(vm.total / 1e9, 2), round(vm.available / 1e9, 2)
    except Exception:  # pragma: no cover
        return None, None


def detect_cpu() -> CpuInfo:
    total_gb, free_gb = _memory()
    model = ""
    cores = 0
    threads = 0
    source = "unknown"
    try:
        import psutil

        cores = psutil.cpu_count(logical=False) or 0
        threads = psutil.cpu_count(logical=True) or 0
        source = "psutil"
    except Exception:  # pragma: no cover
        pass
    if is_macos():
        result = run_command(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5)
        if result.ok:
            model = result.stdout.strip()
    elif os_name() == "linux":
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    model = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass
    if not model:
        model = platform.processor() or platform.machine() or ""
    return CpuInfo(
        model=model,
        cores=cores,
        threads=threads,
        ram_total_gb=total_gb,
        ram_free_gb=free_gb,
        source=source,
    )


def detect_gpus() -> list[GpuInfo]:
    """GPU NVIDIA (nvidia-smi), Apple (system_profiler), AMD (best effort)."""
    gpus: list[GpuInfo] = []
    smi = shutil.which("nvidia-smi")
    if smi:
        result = run_command(
            [
                smi,
                "--query-gpu=name,memory.total,memory.free,driver_version",
                "--format=csv,noheader,nounits",
            ],
            timeout=8,
        )
        if result.ok:
            for index, line in enumerate(result.stdout.splitlines()):
                parts = [part.strip() for part in line.split(",")]
                if len(parts) < 4:
                    continue
                try:
                    total = round(float(parts[1]) / 1024, 2)
                    free = round(float(parts[2]) / 1024, 2)
                except ValueError:
                    total = free = None
                gpus.append(
                    GpuInfo(
                        vendor="nvidia",
                        name=parts[0],
                        vram_total_gb=total,
                        vram_free_gb=free,
                        driver=parts[3] or None,
                        device=f"cuda:{index}",
                        source="nvidia-smi",
                    )
                )
            if gpus:
                return gpus
    if is_macos():
        result = run_command(
            ["system_profiler", "SPDisplaysDataType", "-json"], timeout=15
        )
        if result.ok:
            try:
                data = json.loads(result.stdout)
                for item in data.get("SPDisplaysDataType", []):
                    name = item.get("sppci_model") or item.get("_name") or "Apple GPU"
                    vram_raw = str(item.get("spdisplays_vram", "") or "")
                    vram = _parse_gb(vram_raw)
                    gpus.append(
                        GpuInfo(
                            vendor="apple",
                            name=name,
                            vram_total_gb=vram,
                            vram_free_gb=None,
                            device="metal",
                            source="system_profiler",
                        )
                    )
            except (ValueError, KeyError):  # pragma: no cover
                pass
        if gpus:
            return gpus
    if os_name() == "linux" and shutil.which("rocm-smi"):
        result = run_command(["rocm-smi", "--showmeminfo", "vram", "--json"], timeout=8)
        if result.ok:
            try:
                data = json.loads(result.stdout)
                for card, values in data.items():
                    if not isinstance(values, dict):
                        continue
                    total = _bytes_to_gb(values.get("VRAM Total Memory (B)"))
                    used = _bytes_to_gb(values.get("VRAM Total Used Memory (B)"))
                    gpus.append(
                        GpuInfo(
                            vendor="amd",
                            name=str(card),
                            vram_total_gb=total,
                            vram_free_gb=round(total - used, 2) if total is not None and used is not None else None,
                            device="rocm:0",
                            source="rocm-smi",
                        )
                    )
            except (ValueError, KeyError):  # pragma: no cover
                pass
    return gpus


def _parse_gb(text: str) -> float | None:
    digits = "".join(ch for ch in text if ch.isdigit() or ch == ".")
    try:
        return round(float(digits), 2) if digits else None
    except ValueError:
        return None


def _bytes_to_gb(value: Any) -> float | None:
    try:
        return round(int(value) / 1e9, 2)
    except (TypeError, ValueError):
        return None


def detect_disk(path: Path | None = None) -> DiskInfo:
    target = path or resolve_paths().models_dir
    try:
        import psutil

        usage = psutil.disk_usage(str(target if target.exists() else target.parent))
        return DiskInfo(models_free_gb=round(usage.free / 1e9, 2), source="psutil")
    except Exception:  # pragma: no cover
        return DiskInfo()


def detect_network() -> NetworkInfo:
    ip = private_ip()
    return NetworkInfo(
        iface=_iface_for_ip(ip),
        private_ip=ip,
        rtt_ms=None,
        mbps=None,
        source="psutil" if ip != "127.0.0.1" else "loopback",
    )


def _iface_for_ip(ip: str) -> str | None:
    try:
        import psutil

        for iface, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if getattr(addr, "address", None) == ip:
                    return iface
    except Exception:  # pragma: no cover
        pass
    return None


def detect_engine(config: Config, backend_id: str) -> EngineInfo:
    """Descrive il motore disponibile (delegato a engine.packs, import locale)."""
    from .engine.packs import detect_engine as _detect

    try:
        return _detect(config, backend_id)
    except Exception:  # pragma: no cover - difensivo: nessun motore
        return EngineInfo(id=backend_id, available=False, source="error")


def hardware_score(manifest: NodeManifest) -> float:
    """Punteggio euristico dichiarato per pesare i nodi nel planner PP.

    Non e' una misura: serve solo a distribuire i layer in assenza di benchmark.
    """
    cpu = manifest.cpu
    score = 10.0
    score += min(cpu.cores, 32) * 4.0
    score += min(cpu.ram_total_gb or 0.0, 256.0) * 0.6
    for gpu in manifest.gpus:
        score += min(gpu.vram_total_gb or 0.0, 96.0) * 12.0
        if gpu.vendor == "nvidia":
            score += 40.0
        elif gpu.vendor in {"apple", "amd"}:
            score += 20.0
    return round(score, 2)


def _manifest_network(config) -> NetworkInfo:
    """MESH_UPDATE_MANIFEST_IP: usa network.node_host se e' un IP.

    Su un nodo con due strade (NAT + LAN) la rotta di default non e'
    l'indirizzo con cui gli altri nodi devono raggiungerlo.
    """
    import re as _re

    network = detect_network()
    host = str(getattr(getattr(config, "network", None), "node_host", "") or "").strip()
    if _re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", host):
        network = network.model_copy(update={"private_ip": host, "source": "config"})
    return network


def build_manifest(
    node_id: str,
    config: Config,
    *,
    name: str = "",
    engine: EngineInfo | None = None,
    cached_models: list[CachedModel] | None = None,
) -> NodeManifest:
    """Costruisce il manifest completo del nodo locale."""
    if engine is None:
        engine = detect_engine(config, config.engine.backend)
    backend_id = engine.id
    cpu = detect_cpu()
    manifest = NodeManifest(
        protocol=PROTOCOL_VERSION,
        app_version=__version__,
        node_id=node_id,
        name=name or platform.node() or f"nodo-{node_id[:4]}",
        os=os_name(),
        arch=arch_name(),
        os_version=platform.version() or "",
        cpu=cpu,
        gpus=detect_gpus(),
        disk=detect_disk(),
        network=_manifest_network(config),  # MESH_UPDATE_MANIFEST_IP
        engine=engine or EngineInfo(id=backend_id, available=False),
        models_cached=cached_models or [],
        limits=LimitInfo(
            vram_max_gb=config.sharing.gpu_minutes_day / 60 if config.sharing.gpu_minutes_day else None,
            ram_max_gb=None,
            windows=list(config.sharing.windows),
            max_slots=1,
        ),
        sovereignty=config.sharing.sovereignty,
        rpc_transport=config.network.rpc_transport,
    )
    manifest.score_hint = hardware_score(manifest)
    return manifest


def app_name() -> str:
    return APP_NAME
