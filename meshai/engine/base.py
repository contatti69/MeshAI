"""Interfaccia comune dei motori di inferenza (cap. 9.1).

L'app non parla mai il protocollo di un backend diretto: ogni motore implementa
`EngineBackend` e produce una `EngineSession` per il singolo job.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Protocol

from ..models import EngineInfo, ModelRecord, NodeManifest, PlanDecision


@dataclass
class Chunk:
    """Un pezzo di output in streaming."""

    text: str = ""
    done: bool = False
    usage: dict[str, Any] | None = None
    timings: dict[str, Any] | None = None
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineJobContext:
    """Tutto cio' che serve a un motore per avviare un job."""

    job_id: str
    model: ModelRecord
    plan: PlanDecision
    ctx: int
    params: dict[str, Any]
    nodes: dict[str, NodeManifest]
    #: node_id -> "ip:porta" del data plane RPC gia' avviato sul nodo
    rpc_endpoints: dict[str, str] = field(default_factory=dict)
    data_dir: Path = field(default_factory=lambda: Path("."))
    logs_dir: Path = field(default_factory=lambda: Path("."))
    model_path: Path | None = None
    load_timeout_s: int = 240
    infer_timeout_s: int = 600
    #: nodo locale (hub) che partecipa al piano, se presente
    local_node_id: str | None = None


class EngineSession(Protocol):
    """Sessione di inferenza per un job gia' pianificato."""

    engine_id: str

    async def start(self) -> dict[str, Any]:
        """Avvia processi/risorse e attende il ready. Ritorna il dettaglio."""

    def chat(self, messages: list[dict[str, Any]], params: dict[str, Any]) -> AsyncIterator[Chunk]:
        """Genera la risposta in streaming."""

    async def stop(self, *, force: bool = False) -> None:
        """Ferma tutto e libera le risorse (VRAM, porte, processi)."""

    async def metrics(self) -> dict[str, Any]:
        """Misure dell'ultima generazione (o `{}` se non disponibili)."""

    async def health(self) -> dict[str, Any]:
        """Stato sintetico della sessione."""


class EngineBackend(Protocol):
    """Motore installabile (llama.cpp, mock, estensioni v1)."""

    id: str

    def detect(self) -> EngineInfo:
        """Rileva binari, versione, build e device disponibili."""

    def create_session(self, ctx: EngineJobContext) -> EngineSession:
        """Crea la sessione per un job."""
