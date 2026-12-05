"""Modelli dati (pydantic v2): manifest nodo, metadati GGUF, piano, job, misure.

Sono l'unico vocabolario condiviso tra hub, nodo, API, GUI e test. Ogni campo
`*_gb` e' dichiarato in GB decimali; `source` dice sempre **da dove viene** un
numero (misurato, letto dai metadati, oppure euristico dichiarato).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

NodeStatus = Literal["pending", "online", "offline", "revoked", "closed"]
Strategy = Literal["single", "pp", "tp", "replica", "none"]
JobStatus = Literal[
    "planned", "preparing", "ready", "running", "stopping",
    "stopped", "completed", "failed",
]
PrivacyMode = Literal["local", "lan", "any"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return utcnow().isoformat(timespec="seconds")


def gb_from_bytes(value: int | None) -> float | None:
    if value is None:
        return None
    return round(value / 1_000_000_000, 3)


def bytes_from_gb(value: float | None) -> int | None:
    if value is None:
        return None
    return int(value * 1_000_000_000)


# ---------------------------------------------------------------------------
# Hardware e manifest del nodo (cap. 8.4)
# ---------------------------------------------------------------------------
class GpuInfo(BaseModel):
    vendor: str = "unknown"
    name: str = ""
    vram_total_gb: float | None = None
    vram_free_gb: float | None = None
    driver: str | None = None
    device: str | None = None
    source: str = "unknown"


class CpuInfo(BaseModel):
    model: str = ""
    cores: int = 0
    threads: int = 0
    ram_total_gb: float | None = None
    ram_free_gb: float | None = None
    source: str = "unknown"


class DiskInfo(BaseModel):
    models_free_gb: float | None = None
    source: str = "unknown"


class NetworkInfo(BaseModel):
    iface: str | None = None
    private_ip: str | None = None
    rtt_ms: float | None = None
    mbps: float | None = None
    source: str = "unknown"


class EngineInfo(BaseModel):
    id: str = "none"
    version: str | None = None
    build_id: str | None = None
    devices: list[str] = Field(default_factory=list)
    rpc_base_port: int | None = None
    available: bool = False
    source: str = "unknown"


class LimitInfo(BaseModel):
    vram_max_gb: float | None = None
    ram_max_gb: float | None = None
    windows: list[str] = Field(default_factory=list)
    max_slots: int = 1


class CachedModel(BaseModel):
    id: str
    sha256: str | None = None
    bytes: int | None = None


class NodeManifest(BaseModel):
    """Manifest del nodo inviato all'hub (schema cap. 8.4)."""

    protocol: int = 1
    app_version: str = "0.0.0"
    node_id: str
    name: str = ""
    os: str = "unknown"
    arch: str = "unknown"
    os_version: str = ""
    cpu: CpuInfo = Field(default_factory=CpuInfo)
    gpus: list[GpuInfo] = Field(default_factory=list)
    disk: DiskInfo = Field(default_factory=DiskInfo)
    network: NetworkInfo = Field(default_factory=NetworkInfo)
    engine: EngineInfo = Field(default_factory=EngineInfo)
    models_cached: list[CachedModel] = Field(default_factory=list)
    limits: LimitInfo = Field(default_factory=LimitInfo)
    sovereignty: Literal["open", "closed"] = "open"
    rpc_transport: Literal["clear", "tunnel"] = "clear"
    #: porta HTTP del nodo (estensione dichiarata: il controllo hub->nodo usa 8790)
    http_port: int | None = None
    #: punteggio euristico dichiarato per il planner (non e' una misura)
    score_hint: float | None = None
    generated_at: str = Field(default_factory=now_iso)

    def total_vram_free_gb(self) -> float:
        return round(sum(g.vram_free_gb or 0.0 for g in self.gpus), 3)

    def total_vram_total_gb(self) -> float:
        return round(sum(g.vram_total_gb or 0.0 for g in self.gpus), 3)

    def primary_device(self) -> str:
        for gpu in self.gpus:
            if gpu.vendor == "nvidia" and (gpu.vram_free_gb or 0) > 0:
                return gpu.device or "cuda:0"
        if self.gpus and self.gpus[0].vendor == "apple":
            return "metal"
        return "cpu"


class NodeRecord(BaseModel):
    """Riga nodo dell'hub (DB + stato runtime)."""

    id: str
    name: str = ""
    os: str = "unknown"
    arch: str = "unknown"
    psk_fingerprint: str | None = None
    status: NodeStatus = "pending"
    sovereignty: Literal["open", "closed"] = "open"
    limits: LimitInfo = Field(default_factory=LimitInfo)
    manifest: NodeManifest | None = None
    last_seen: str | None = None
    approved_at: str | None = None
    created_at: str = Field(default_factory=now_iso)
    #: numeri misurati del probe di rete hub->nodo
    rtt_ms: float | None = None
    is_local: bool = False

    def is_usable(self) -> bool:
        return self.status == "online" and self.sovereignty == "open"


class NodeResources(BaseModel):
    """Payload dell'heartbeat nodo->hub."""

    node_id: str
    at: str = Field(default_factory=now_iso)
    uptime_s: float | None = None
    cpu_pct: float | None = None
    ram_free_gb: float | None = None
    gpus: list[GpuInfo] = Field(default_factory=list)
    disk_free_gb: float | None = None
    network: NetworkInfo | None = None
    loaded_jobs: list[str] = Field(default_factory=list)
    active_stage_ports: list[int] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Modelli GGUF (cap. 6.3.1 / 7)
# ---------------------------------------------------------------------------
class ModelMeta(BaseModel):
    """Metadati letti dal file GGUF (mai stimati)."""

    n_layers: int | None = None
    hidden: int | None = None
    n_heads: int | None = None
    n_kv_heads: int | None = None
    ctx_max: int | None = None
    vocab: int | None = None
    architecture: str | None = None
    file_type: int | None = None
    chat_template: bool = False
    tensor_count: int | None = None
    kv_count: int | None = None
    source: str = "gguf:metadata"


class ModelRecord(BaseModel):
    id: str
    name: str
    path: str
    bytes: int | None = None
    sha256: str | None = None
    quant: str | None = None
    meta: ModelMeta = Field(default_factory=ModelMeta)
    license: str | None = None
    license_accepted: bool = False
    source: str | None = None
    installed_at: str = Field(default_factory=now_iso)

    def size_gb(self) -> float | None:
        return gb_from_bytes(self.bytes)


class CatalogEntry(BaseModel):
    """Voce del catalogo curato (cap. 7.1)."""

    id: str
    name: str
    org: str = ""
    file_name: str = ""
    source_url: str = ""
    bytes: int | None = None
    sha256: str | None = None
    quant: str | None = None
    license: str | None = None
    license_url: str | None = None
    min_vram_gb: float | None = None
    ctx_max: int | None = None
    notes: str = ""
    official: bool = True


# ---------------------------------------------------------------------------
# Piano e topologia (cap. 6)
# ---------------------------------------------------------------------------
class StagePlan(BaseModel):
    index: int
    node_id: str
    node_name: str = ""
    device: str = "cpu"
    layers_from: int
    layers_to: int
    expected_vram_gb: float | None = None
    expected_ram_gb: float | None = None
    network_rtt_ms: float | None = None
    local: bool = False
    rpc_port: int | None = None

    @property
    def layer_count(self) -> int:
        return self.layers_to - self.layers_from


class DiscardReason(BaseModel):
    node_id: str
    node_name: str = ""
    code: str
    message: str
    missing_gb: float | None = None


class PlanDecision(BaseModel):
    ok: bool
    strategy: Strategy = "none"
    model_id: str = ""
    ctx: int = 8192
    stages: list[StagePlan] = Field(default_factory=list)
    discarded: list[DiscardReason] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)
    baseline_node: str | None = None
    baseline_time_s: float | None = None
    expected_time_s: float | None = None
    estimated_speedup: float | None = None
    score: float | None = None
    #: provenienza dei pesi di velocita': "measured" | "heuristic"
    speed_source: str = "heuristic"

    def node_ids(self) -> list[str]:
        return [stage.node_id for stage in self.stages]

    def stage_for_node(self, node_id: str) -> StagePlan | None:
        for stage in self.stages:
            if stage.node_id == node_id:
                return stage
        return None

    def is_distributed(self) -> bool:
        return len(self.stages) > 1


# ---------------------------------------------------------------------------
# Job, eventi, metriche, bench
# ---------------------------------------------------------------------------
class JobStageView(BaseModel):
    job_id: str
    stage: int
    node_id: str
    node_name: str = ""
    device: str = "cpu"
    layers_from: int = 0
    layers_to: int = 0
    port: int | None = None
    status: str = "pending"
    expected_vram_gb: float | None = None
    ready_ms: int | None = None
    load_ms: int | None = None
    node_local: bool = False


class JobView(BaseModel):
    id: str
    model_id: str
    strategy: str = "none"
    status: JobStatus = "planned"
    privacy: PrivacyMode = "lan"
    ctx: int = 8192
    params: dict[str, Any] = Field(default_factory=dict)
    created_at: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    error_code: str | None = None
    error_msg: str | None = None
    degraded: bool = False
    degradation_reason: str | None = None
    stages: list[JobStageView] = Field(default_factory=list)
    plan: PlanDecision | None = None


class MetricsPoint(BaseModel):
    job_id: str | None = None
    node_id: str | None = None
    metric: str
    value: float | None = None
    unit: str | None = None
    source: str = "measured"
    at: str = Field(default_factory=now_iso)


class BenchResult(BaseModel):
    id: str
    model_id: str
    strategy: str
    nodes: list[str] = Field(default_factory=list)
    tok_s: float | None = None
    ttft_ms: float | None = None
    speedup: float | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    at: str = Field(default_factory=now_iso)


# ---------------------------------------------------------------------------
# Pairing (cap. 8.1)
# ---------------------------------------------------------------------------
class PairingCodeView(BaseModel):
    code: str
    expires_in_s: int
    expires_at: str
    uri: str
    fingerprint: str
    qr_svg: str | None = None
    control_host: str = "127.0.0.1"
    control_port: int = 8789
    #: il codice serve **solo** ai collegamenti remoti (non alla LAN)
    scope: str = "remote"
    #: in locale l'hub autentica da solo i nodi MeshAI (nessun codice)
    auto_local: bool = True
    message: str = ""


class PairingResult(BaseModel):
    node_id: str
    psk: str
    sas: str
    hub_name: str = ""
    protocol: int = 1
    hub_url: str = ""
    #: impronta del control plane dell'hub: il nodo la verifica (anti-MITM)
    fingerprint: str = ""
    #: "auto-local" (locale, senza codice) oppure "code" (remoto, con codice)
    mode: str = "code"
    status: str = "pending"
    auto: bool = False
    approved: bool = False
    message: str = ""
