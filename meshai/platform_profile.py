"""Profili di piattaforma ("categorie di harness") e stime tok/s dichiarate.

Ogni macchina viene classificata in una **categoria di piattaforma** in base a CPU,
GPU/VRAM e architettura. Le categorie servono a:

* suggerire i modelli adatti in base alla velocita' **stimata** in token/secondo;
* spiegare in UI perche' un modello e' consigliato o sconsigliato;
* confrontare nodi diversi della mesh con lo stesso metro.

Regola di trasparenza (RT5): qui non si misura nulla. Le stime sono euristiche
bandwidth-bound dichiarate come `source="estimate"` e riportano le assunzioni.
Le misure vere arrivano solo da job/bench (`source="measured"`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

#: efficienza dichiarata della banda di memoria in decode (token singolo)
GPU_EFFICIENCY = 0.62
CPU_EFFICIENCY = 0.45
#: frazione della VRAM dichiarata realmente utilizzabile dal motore
VRAM_USABLE = 0.82
#: frazione della RAM dichiarata utilizzabile in fallback CPU
RAM_USABLE = 0.60
#: GB per token letti oltre ai pesi (KV cache, attenzione, logits): stima dichiarata
PER_TOKEN_OVERHEAD_GB = 0.35

#: bit per parametro delle quantizzazioni K-quant piu' comuni (stime dichiarate)
QUANT_BITS: dict[str, float] = {
    "Q2_K": 2.6,
    "Q3_K_S": 3.4,
    "Q3_K_M": 3.9,
    "Q3_K_L": 4.3,
    "IQ3_XS": 3.3,
    "IQ4_XS": 4.25,
    "Q4_0": 4.5,
    "Q4_K_S": 4.6,
    "Q4_K_M": 4.85,
    "Q5_0": 5.5,
    "Q5_K_S": 5.5,
    "Q5_K_M": 5.7,
    "Q6_K": 6.56,
    "Q8_0": 8.5,
    "F16": 16.0,
    "BF16": 16.0,
    "F32": 32.0,
}

#: GPU note: (regex sul nome, GB/s teorici di banda, categoria)
GPU_TABLE: list[tuple[str, float, str]] = [
    (r"rtx\s*50[89]0|rtx\s*4090|rtx\s*4080", 900.0, "gpu_high"),
    (r"rtx\s*40[67]0|rtx\s*30[89]0|rtx\s*3080", 500.0, "gpu_mid"),
    (r"rtx\s*3060|rtx\s*4060|rtx\s*3070|rtx\s*2070|rtx\s*2080", 360.0, "gpu_mid"),
    (r"rtx\s*2060|gtx\s*1660|gtx\s*1650|rtx\s*a2000", 192.0, "gpu_entry"),
    (r"gtx\s*1080|gtx\s*1070|gtx\s*1060|gtx\s*980|gtx\s*970", 192.0, "gpu_entry"),
    (r"rx\s*6[67]00|rx\s*6[89]00", 400.0, "gpu_mid"),
    (r"rx\s*570|rx\s*580|rx\s*5500", 224.0, "gpu_entry"),
    (r"apple\s*m1|m1\s*(pro|max|ultra)", 120.0, "apple_silicon"),
    (r"apple\s*m2|apple\s*m3|apple\s*m4", 150.0, "apple_silicon"),
    (r"intel.*(iris|uhd|hd graphics)", 35.0, "igpu"),
    (r"vulkan|mesa", 35.0, "igpu"),
]

#: CPU note: (regex, GB/s stimati). Fallback: 20 GB/s desktop, 10 GB/s ARM.
CPU_TABLE: list[tuple[str, float]] = [
    (r"i[357]-3\d{3}|core.*3\d{3}", 25.6),
    (r"i[357]-4\d{3}|i[357]-6\d{3}", 34.1),
    (r"i[357]-7\d{3}|i[357]-8\d{3}|i[357]-9\d{3}", 45.0),
    (r"ryzen\s*[357]\s*[1-3]\d{3}", 42.0),
    (r"ryzen\s*[579]\s*[4-9]\d{3}", 60.0),
    (r"xeon|epyc|threadripper", 80.0),
    (r"celeron|pentium|atom|n100|n5105", 18.0),
    (r"apple\s*m1", 68.25),
    (r"apple\s*m[234]", 100.0),
    (r"a55|a53|armv7", 10.0),
]

#: catalogo delle categorie (id stabile -> descrizione i18n)
PLATFORM_CLASSES: list[dict[str, Any]] = [
    {"id": "cpu_only", "label_it": "Solo CPU", "label_en": "CPU only",
     "hint_it": "Nessuna GPU dedicata: conta la banda di memoria del sistema.",
     "hint_en": "No dedicated GPU: system memory bandwidth matters."},
    {"id": "igpu", "label_it": "iGPU / Vulkan", "label_en": "iGPU / Vulkan",
     "hint_it": "GPU integrata con memoria condivisa: adatta a modelli piccoli.",
     "hint_en": "Integrated GPU with shared memory: fine for small models."},
    {"id": "gpu_entry", "label_it": "GPU base (≤6 GB VRAM)", "label_en": "Entry GPU (≤6 GB VRAM)",
     "hint_it": "Schede come GTX 1060/1660: ottime con 3B Q4, discrete con 7-8B.",
     "hint_en": "Cards like GTX 1060/1660: great with 3B Q4, fair with 7-8B."},
    {"id": "gpu_mid", "label_it": "GPU media (8-16 GB VRAM)", "label_en": "Mid GPU (8-16 GB VRAM)",
     "hint_it": "8-16 GB di VRAM: 7-8B Q4 e alcuni 13B Q4.",
     "hint_en": "8-16 GB VRAM: 7-8B Q4 and some 13B Q4."},
    {"id": "gpu_high", "label_it": "GPU alta (>16 GB VRAM)", "label_en": "High GPU (>16 GB VRAM)",
     "hint_it": "Oltre 16 GB di VRAM: 13B-30B quantizzati.",
     "hint_en": "Over 16 GB VRAM: quantized 13B-30B."},
    {"id": "apple_silicon", "label_it": "Apple Silicon (Metal)", "label_en": "Apple Silicon (Metal)",
     "hint_it": "Memoria unificata: conta la banda e i GB disponibili.",
     "hint_en": "Unified memory: bandwidth and available GB matter."},
    {"id": "arm_box", "label_it": "Box ARM / mini PC", "label_en": "ARM box / mini PC",
     "hint_it": "CPU ARM (box TV, SBC): modelli 1-3B quantizzati.",
     "hint_en": "ARM CPU (TV box, SBC): quantized 1-3B models."},
]

_CLASS_INDEX = {item["id"]: item for item in PLATFORM_CLASSES}


def class_label(class_id: str, lang: str = "it") -> str:
    item = _CLASS_INDEX.get(class_id) or _CLASS_INDEX["cpu_only"]
    return str(item["label_en"] if lang == "en" else item["label_it"])


def class_hint(class_id: str, lang: str = "it") -> str:
    item = _CLASS_INDEX.get(class_id) or _CLASS_INDEX["cpu_only"]
    return str(item["hint_en"] if lang == "en" else item["hint_it"])


@dataclass(frozen=True)
class PlatformProfile:
    """Categoria + numeri reali della macchina su cui stimare i tok/s."""

    class_id: str
    label_it: str
    label_en: str
    kind: str  # cpu | gpu | apple
    bandwidth_gbs: float
    cpu_bandwidth_gbs: float
    vram_gb: float | None
    ram_gb: float | None
    cpu_model: str = ""
    gpu_model: str = ""
    device: str = "cpu"
    source: str = "estimate"
    notes: list[str] = field(default_factory=list)

    def public(self, lang: str = "it") -> dict[str, Any]:
        return {
            "class_id": self.class_id,
            "label": self.label_en if lang == "en" else self.label_it,
            "hint": class_hint(self.class_id, lang),
            "kind": self.kind,
            "bandwidth_gbs": round(self.bandwidth_gbs, 1),
            "cpu_bandwidth_gbs": round(self.cpu_bandwidth_gbs, 1),
            "vram_gb": self.vram_gb,
            "ram_gb": self.ram_gb,
            "cpu_model": self.cpu_model,
            "gpu_model": self.gpu_model,
            "device": self.device,
            "source": self.source,
            "notes": list(self.notes),
        }


def quant_bits(quant: str | None) -> float:
    """Bit per parametro della quantizzazione (stima dichiarata)."""
    if not quant:
        return QUANT_BITS["Q4_K_M"]
    key = str(quant).upper().strip()
    if key in QUANT_BITS:
        return QUANT_BITS[key]
    match = re.search(r"(I?Q\d+(?:_[A-Z0-9]+)?)", key)
    if match:
        candidate = match.group(1)
        if candidate in QUANT_BITS:
            return QUANT_BITS[candidate]
        # IQ* prima di Q*: "IQ3_XS" non e' una variante di Q3
        if candidate.startswith("IQ1"):
            return 1.75
        if candidate.startswith("IQ2"):
            return 2.40
        if candidate.startswith("IQ3"):
            return 3.40
        if candidate.startswith("IQ4"):
            return 4.25
        if candidate.startswith("Q2"):
            return 2.9
        if candidate.startswith("Q3"):
            return 3.9
        if candidate.startswith("Q4"):
            return 4.8
        if candidate.startswith("Q5"):
            return 5.6
        if candidate.startswith("Q6"):
            return 6.6
        if candidate.startswith("Q8"):
            return 8.5
    return QUANT_BITS["Q4_K_M"]


def params_b_from_bytes(size_bytes: int | None, quant: str | None) -> float | None:
    """Parametri (miliardi) stimati da dimensione file + quantizzazione."""
    if not size_bytes or size_bytes <= 0:
        return None
    bits = quant_bits(quant)
    return round((size_bytes * 8) / (bits * 1e9), 2)


def _match(table: Iterable[Any], text: str) -> float | None:
    lowered = (text or "").lower()
    for row in table:
        pattern, value = row[0], row[1]
        if re.search(pattern, lowered):
            return value
    return None


def _gpu_class_and_bandwidth(name: str, vram_gb: float | None, vendor: str) -> tuple[str, float]:
    lowered = (name or "").lower()
    for pattern, bandwidth, class_id in GPU_TABLE:
        if re.search(pattern, lowered):
            if class_id == "igpu" and vendor == "nvidia":
                continue
            return class_id, bandwidth
    # fallback dichiarato: ~22 GB/s per GB di VRAM, minimo 40 GB/s
    vram = float(vram_gb or 0.0)
    if vram >= 16:
        return "gpu_high", max(500.0, vram * 22.0)
    if vram >= 8:
        return "gpu_mid", max(280.0, vram * 22.0)
    return "gpu_entry", max(120.0, vram * 22.0)


def classify(
    *,
    cpu_model: str = "",
    cpu_cores: int = 0,
    ram_gb: float | None = None,
    gpus: list[dict[str, Any]] | None = None,
    os_name: str = "",
    arch: str = "",
) -> PlatformProfile:
    """Classifica una macchina in una categoria di piattaforma con stima dichiarata."""
    notes: list[str] = []
    cpu_bw = _match(CPU_TABLE, cpu_model)
    if cpu_bw is None:
        if arch in {"arm64", "aarch64"}:
            cpu_bw = 10.0
            notes.append("CPU ARM: banda stimata 10 GB/s")
        else:
            cpu_bw = 20.0 if (cpu_cores or 4) < 8 else 30.0
            notes.append("CPU non riconosciuta: banda stimata dal numero di core")
    best: dict[str, Any] | None = None
    for gpu in gpus or []:
        # consideriamo solo GPU con VRAM dichiarata e vendor grafico reale
        if not gpu.get("vram_total_gb"):
            continue
        if best is None or float(gpu.get("vram_total_gb") or 0) > float(best.get("vram_total_gb") or 0):
            best = gpu
    if best is None:
        # nessuna GPU dedicata: iGPU o solo CPU
        is_arm = arch in {"arm64", "aarch64"}
        class_id = "arm_box" if is_arm else "cpu_only"
        return PlatformProfile(
            class_id=class_id,
            label_it=class_label(class_id),
            label_en=class_label(class_id, "en"),
            kind="cpu",
            bandwidth_gbs=cpu_bw,
            cpu_bandwidth_gbs=cpu_bw,
            vram_gb=None,
            ram_gb=ram_gb,
            cpu_model=cpu_model,
            device="cpu",
            notes=notes,
        )
    vendor = str(best.get("vendor") or "").lower()
    name = str(best.get("name") or "")
    vram = float(best.get("vram_total_gb") or 0.0)
    if vendor == "apple":
        bandwidth = _match(GPU_TABLE, name) or 120.0
        return PlatformProfile(
            class_id="apple_silicon",
            label_it=class_label("apple_silicon"),
            label_en=class_label("apple_silicon", "en"),
            kind="apple",
            bandwidth_gbs=bandwidth,
            cpu_bandwidth_gbs=cpu_bw,
            vram_gb=ram_gb,
            ram_gb=ram_gb,
            cpu_model=cpu_model,
            gpu_model=name,
            device=str(best.get("device") or "metal"),
            notes=notes + ["memoria unificata: usata la RAM dichiarata"],
        )
    class_id, bandwidth = _gpu_class_and_bandwidth(name, vram, vendor)
    if class_id == "igpu" and vram <= 0:
        class_id = "cpu_only"
    return PlatformProfile(
        class_id=class_id,
        label_it=class_label(class_id),
        label_en=class_label(class_id, "en"),
        kind="gpu",
        bandwidth_gbs=bandwidth,
        cpu_bandwidth_gbs=cpu_bw,
        vram_gb=round(vram, 2) if vram else None,
        ram_gb=ram_gb,
        cpu_model=cpu_model,
        gpu_model=name,
        device=str(best.get("device") or "cuda:0"),
        notes=notes,
    )


def classify_manifest(manifest: Any) -> PlatformProfile:
    """Classifica un `NodeManifest` (o un dict con la stessa forma)."""
    data = manifest.model_dump() if hasattr(manifest, "model_dump") else dict(manifest or {})
    cpu = data.get("cpu") or {}
    gpus = data.get("gpus") or []
    return classify(
        cpu_model=str(cpu.get("model") or ""),
        cpu_cores=int(cpu.get("cores") or 0),
        ram_gb=cpu.get("ram_total_gb") or data.get("ram_total_gb"),
        gpus=[gpu if isinstance(gpu, dict) else getattr(gpu, "model_dump", lambda: {})() for gpu in gpus],
        os_name=str(data.get("os") or ""),
        arch=str(data.get("arch") or ""),
    )


def representative_profile(class_id: str) -> PlatformProfile:
    """Profilo rappresentativo di una categoria (per i suggerimenti nella UI)."""
    presets: dict[str, dict[str, Any]] = {
        "cpu_only": dict(cpu_model="Core i5-8400", cpu_cores=6, ram_gb=16.0),
        "arm_box": dict(cpu_model="ARM Cortex-A55", cpu_cores=4, ram_gb=4.0, arch="arm64"),
        "igpu": dict(cpu_model="Core i5-9400", cpu_cores=6, ram_gb=16.0,
                     gpus=[{"vendor": "intel", "name": "Intel Iris Xe", "vram_total_gb": 2.0,
                            "device": "vulkan:0"}]),
        "gpu_entry": dict(cpu_model="Core i5-8400", cpu_cores=6, ram_gb=16.0,
                          gpus=[{"vendor": "nvidia", "name": "GTX 1060", "vram_total_gb": 6.0,
                                 "device": "cuda:0"}]),
        "gpu_mid": dict(cpu_model="Ryzen 5 5600", cpu_cores=6, ram_gb=32.0,
                        gpus=[{"vendor": "nvidia", "name": "RTX 3060", "vram_total_gb": 12.0,
                               "device": "cuda:0"}]),
        "gpu_high": dict(cpu_model="Ryzen 9 7900X", cpu_cores=12, ram_gb=64.0,
                         gpus=[{"vendor": "nvidia", "name": "RTX 4090", "vram_total_gb": 24.0,
                                "device": "cuda:0"}]),
        "apple_silicon": dict(cpu_model="Apple M2", cpu_cores=8, ram_gb=16.0,
                              gpus=[{"vendor": "apple", "name": "Apple M2", "vram_total_gb": 16.0,
                                     "device": "metal"}]),
    }
    preset = presets.get(class_id) or presets["cpu_only"]
    return classify(**preset)


def estimate_tok_s(
    size_bytes: int | None,
    quant: str | None,
    profile: PlatformProfile,
) -> dict[str, Any]:
    """Stima dichiarata dei tok/s in decode per un modello su un profilo.

    Modello bandwidth-bound: ogni token legge i pesi dalla memoria. Se il modello
    non entra in VRAM, una parte gira su CPU con la banda del sistema.
    """
    if not size_bytes or size_bytes <= 0:
        return {
            "tok_s": None,
            "source": "estimate",
            "basis": "size_missing",
            "assumptions": "dimensione del file non dichiarata: nessuna stima",
            "fits_vram": None,
        }
    size_gb = size_bytes / 1e9
    #: overhead dichiarato per token (KV cache, attenzione, logits): evita stime
    #: assurde per file minuscoli e rende confrontabili modelli di taglia simile
    per_token_gb = size_gb + PER_TOKEN_OVERHEAD_GB
    assumptions = (
        f"banda GPU {profile.bandwidth_gbs:.0f} GB/s · efficienza {GPU_EFFICIENCY:.0%}; "
        f"banda CPU {profile.cpu_bandwidth_gbs:.0f} GB/s · efficienza {CPU_EFFICIENCY:.0%}; "
        f"overhead {PER_TOKEN_OVERHEAD_GB:.2f} GB per token"
    )
    if profile.kind == "cpu":
        rate = (profile.bandwidth_gbs * CPU_EFFICIENCY) / per_token_gb
        fits = False
    else:
        vram = float(profile.vram_gb or 0.0) * VRAM_USABLE
        if vram <= 0:
            rate = (profile.bandwidth_gbs * CPU_EFFICIENCY) / per_token_gb
            fits = False
        elif size_gb <= vram:
            rate = (profile.bandwidth_gbs * GPU_EFFICIENCY) / per_token_gb
            fits = True
        else:
            gpu_gb = vram
            cpu_gb = size_gb - gpu_gb
            gpu_time = gpu_gb / max(profile.bandwidth_gbs * GPU_EFFICIENCY, 1e-6)
            cpu_time = (cpu_gb + PER_TOKEN_OVERHEAD_GB) / max(
                profile.cpu_bandwidth_gbs * CPU_EFFICIENCY, 1e-6
            )
            rate = 1.0 / max(gpu_time + cpu_time, 1e-6)
            fits = False
            assumptions += f"; {gpu_gb:.1f} GB in VRAM e {cpu_gb:.1f} GB su CPU"
    tok_s = max(0.3, min(rate, 2000.0))
    return {
        "tok_s": round(tok_s, 1),
        "source": "estimate",
        "basis": "memory_bandwidth",
        "assumptions": assumptions,
        "fits_vram": fits,
        "size_gb": round(size_gb, 2),
        "params_b": params_b_from_bytes(size_bytes, quant),
        "quant_bits": quant_bits(quant),
    }


def usable_memory_gb(profile: PlatformProfile) -> float:
    """Memoria utilizzabile stimata per i pesi (VRAM se c'e', altrimenti RAM)."""
    if profile.kind in {"gpu", "apple"}:
        vram = float(profile.vram_gb or 0.0) * VRAM_USABLE
        if profile.kind == "apple":
            vram = float(profile.ram_gb or 0.0) * RAM_USABLE
        ram = float(profile.ram_gb or 0.0) * RAM_USABLE
        return round(max(vram, ram * 0.5), 2)
    return round(float(profile.ram_gb or 0.0) * RAM_USABLE, 2)


def recommend(
    models: Iterable[dict[str, Any]],
    profile: PlatformProfile,
    *,
    limit: int = 6,
    ctx_vram_penalty: float = 0.90,
    min_params_b: float | None = None,
) -> list[dict[str, Any]]:
    """Suggerisce i modelli migliori per un profilo, ordinati per tok/s stimati.

    `models` e' una lista di dict con almeno `id`, `name`, `bytes`, `quant`
    (le voci remote dei repository hanno `repo_id`/`file_path`).
    Il modello e' "suggerito" solo se entra nella memoria utilizzabile con un
    margine (`ctx_vram_penalty`), se la stima di velocita' e' credibile e se non
    e' un modellino sotto la soglia di qualita' dichiarata (`min_params_b`:
    1.5B su GPU, 1.0B su CPU) che sarebbe solo veloce ma poco utile.
    """
    scored: list[dict[str, Any]] = []
    usable = usable_memory_gb(profile) * ctx_vram_penalty
    floor = (
        float(min_params_b)
        if min_params_b is not None
        else (1.5 if profile.kind in {"gpu", "apple"} else 1.0)
    )
    for model in models:
        size = model.get("bytes")
        if not size:
            continue
        size_gb = float(size) / 1e9
        estimate = estimate_tok_s(int(size), model.get("quant"), profile)
        entry = dict(model)
        entry.update(estimate)
        # la provenienza del modello (repository/catalogo) non e' la fonte della
        # stima: teniamole distinte
        entry["estimate_source"] = estimate.get("source") or "estimate"
        if model.get("source"):
            entry["source"] = model["source"]
        declared_params = model.get("params_b")
        if declared_params:
            # il nome del file e' piu' affidabile della stima da dimensione/quant
            entry["params_b"] = declared_params
        params_b = declared_params or params_b_from_bytes(int(size), model.get("quant"))
        tok_s = float(estimate.get("tok_s") or 0.0)
        too_small = bool(params_b) and float(params_b) < floor
        if profile.kind in {"gpu", "apple"}:
            recommended = bool(estimate.get("fits_vram")) and tok_s >= 5.0 and not too_small
            if recommended:
                reason = "entra nella memoria della GPU e resta veloce"
            elif too_small:
                reason = f"molto piccolo ({float(params_b):.1f}B): veloce ma di qualita' limitata"
            elif size_gb <= usable and tok_s > 0:
                reason = "entra nella memoria ma e' lento (offload su CPU)"
            else:
                reason = f"servono {size_gb:.1f} GB, disponibili circa {usable:.1f} GB"
        else:
            recommended = size_gb <= usable and tok_s >= 2.0 and not too_small
            if recommended:
                reason = "entra nella memoria disponibile"
            elif too_small:
                reason = f"molto piccolo ({float(params_b):.1f}B): veloce ma di qualita' limitata"
            else:
                reason = f"servono {size_gb:.1f} GB, disponibili circa {usable:.1f} GB"
        entry["recommended"] = bool(recommended)
        entry["reason"] = reason
        scored.append(entry)
    scored.sort(key=lambda item: (item.get("recommended", False), item.get("tok_s") or 0), reverse=True)
    return scored[:limit]


def platform_classes(lang: str = "it") -> list[dict[str, Any]]:
    """Elenco delle categorie con profilo rappresentativo e numeri dichiarati."""
    result: list[dict[str, Any]] = []
    for item in PLATFORM_CLASSES:
        profile = representative_profile(str(item["id"]))
        result.append(
            {
                "id": item["id"],
                "label": item["label_en"] if lang == "en" else item["label_it"],
                "hint": item["hint_en"] if lang == "en" else item["hint_it"],
                "profile": profile.public(lang),
            }
        )
    return result


def disk_usage(path: Path | None = None) -> dict[str, Any] | None:
    """Spazio libero/totale del disco che ospita `path` (None se non rilevabile)."""
    target = path
    try:
        import psutil

        probe = target
        while probe is not None and not probe.exists():
            probe = probe.parent
        usage = psutil.disk_usage(str(probe or Path.home()))
        return {
            "free_gb": round(usage.free / 1e9, 2),
            "total_gb": round(usage.total / 1e9, 2),
            "used_gb": round(usage.used / 1e9, 2),
        }
    except Exception:  # pragma: no cover - psutil assente
        return None
