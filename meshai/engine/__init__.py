"""Motore disponibile: llama.cpp (engine pack verificato), selezione (cap. 9).

L'unico backend di inferenza e' `llamacpp`. Senza engine pack verificato il
motore risulta **non disponibile** (`source="missing-pack"`): i job falliscono
con `E_BACKEND_UNAVAILABLE` e la Home/Diagnosi mostrano il rimedio. All'avvio
l'hub installa da solo il pack pinnato per la piattaforma (`engine/installer.py`).

Non esiste il motore simulato: le risposte che l'utente legge sono sempre
generate da un modello GGUF reale caricato da `llama-server`.
"""

from __future__ import annotations

from ..config import Config
from ..models import EngineInfo
from ..paths import Paths
from .base import Chunk, EngineBackend, EngineJobContext, EngineSession
from .llamacpp import LlamaCppEngine
from .packs import detect_engine

__all__ = [
    "Chunk",
    "EngineBackend",
    "EngineJobContext",
    "EngineSession",
    "LlamaCppEngine",
    "detect_engine",
    "get_engine",
]


def get_engine(
    config: Config,
    paths: Paths,
    engine_info: EngineInfo | None = None,
) -> EngineBackend:
    """Restituisce il backend da usare per i job (sempre llama.cpp).

    Se il pack non e' installato il backend e' comunque `LlamaCppEngine` ma
    `detect()`/`start()` falliscono con `E_BACKEND_UNAVAILABLE`: nessun
    ripiego silenzioso su risposte simulate.
    """
    info = engine_info or detect_engine(config)
    return LlamaCppEngine(config, paths, info)
