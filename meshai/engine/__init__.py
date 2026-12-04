"""Motori disponibili: selezione e costruzione (cap. 9).

`backend = "auto"` usa il primo engine pack verificato installato; se non ce n'e'
uno usa il motore **simulato** dichiarato. `backend = "llamacpp"` richiesto
esplicitamente non ripiega in silenzio: i job falliscono con
`E_BACKEND_UNAVAILABLE` e la Diagnosi spiega il rimedio.
"""

from __future__ import annotations

from ..config import Config
from ..models import EngineInfo
from ..paths import Paths
from .base import Chunk, EngineBackend, EngineJobContext, EngineSession
from .llamacpp import LlamaCppEngine
from .mock import MockEngine
from .packs import detect_engine

__all__ = [
    "Chunk",
    "EngineBackend",
    "EngineJobContext",
    "EngineSession",
    "LlamaCppEngine",
    "MockEngine",
    "detect_engine",
    "get_engine",
]


def get_engine(
    config: Config,
    paths: Paths,
    engine_info: EngineInfo | None = None,
) -> EngineBackend:
    """Restituisce il backend da usare per i job."""
    info = engine_info or detect_engine(config)
    if info.id == "llamacpp" and info.available:
        return LlamaCppEngine(config, paths, info)
    if config.engine.backend == "llamacpp":
        # niente fallback muto: si restituisce il backend reale che fallira' con motivo
        return LlamaCppEngine(config, paths, info)
    return MockEngine()
