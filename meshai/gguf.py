"""Parser minimo dei metadati GGUF (cap. 6.3.1).

I valori `n_layers`, `hidden`, `n_heads`, `n_kv_heads` e `ctx_max` **non si
stimano**: si leggono dal file GGUF. Questo parser legge solo l'intestazione e
le coppie chiave/valore (non i tensori) e rifiuta file corrotti con un errore
esplicito (`E_MODEL_META_MISSING`), senza inventare valori.

Riferimento formato: GGUF v1/v2/v3 (little endian).
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, BinaryIO

from .errors import MeshError
from .models import ModelMeta

GGUF_MAGIC = b"GGUF"
MAX_HEADER_BYTES = 256 * 1024 * 1024  # limite di sicurezza sui metadati
MAX_ARRAY_ITEMS = 10_000_000
MAX_STRING_BYTES = 16 * 1024 * 1024

# tipi scalari GGUF: codice -> (formato struct, dimensione)
_SCALAR: dict[int, tuple[str, int]] = {
    0: ("<B", 1),   # uint8
    1: ("<b", 1),   # int8
    2: ("<H", 2),   # uint16
    3: ("<h", 2),   # int16
    4: ("<I", 4),   # uint32
    5: ("<i", 4),   # int32
    6: ("<f", 4),   # float32
    7: ("<B", 1),   # bool
    10: ("<Q", 8),  # uint64
    11: ("<q", 8),  # int64
    12: ("<d", 8),  # float64
}
_TYPE_STRING = 8
_TYPE_ARRAY = 9


class _Reader:
    def __init__(self, handle: BinaryIO) -> None:
        self.handle = handle
        self.consumed = 0

    def read(self, size: int) -> bytes:
        if size < 0 or self.consumed + size > MAX_HEADER_BYTES:
            raise MeshError("E_MODEL_META_MISSING", detail="metadati GGUF oltre il limite di sicurezza")
        data = self.handle.read(size)
        if len(data) != size:
            raise MeshError("E_MODEL_META_MISSING", detail="file GGUF troncato nei metadati")
        self.consumed += size
        return data

    def unpack(self, fmt: str, size: int) -> Any:
        return struct.unpack(fmt, self.read(size))[0]

    def u32(self) -> int:
        return int(self.unpack("<I", 4))

    def u64(self) -> int:
        return int(self.unpack("<Q", 8))

    def string(self) -> str:
        length = self.u64()
        if length > MAX_STRING_BYTES:
            raise MeshError("E_MODEL_META_MISSING", detail="stringa GGUF oltre il limite")
        return self.read(length).decode("utf-8", errors="replace")

    def value(self, value_type: int) -> Any:
        if value_type in _SCALAR:
            fmt, size = _SCALAR[value_type]
            return self.unpack(fmt, size)
        if value_type == _TYPE_STRING:
            return self.string()
        if value_type == _TYPE_ARRAY:
            item_type = self.u32()
            count = self.u64()
            if count > MAX_ARRAY_ITEMS:
                raise MeshError("E_MODEL_META_MISSING", detail="array GGUF oltre il limite")
            # array di stringhe/oggetti: si leggono ma si restituiscono solo se piccoli
            items = [self.value(item_type) for _ in range(count)]
            return items
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail=f"tipo GGUF sconosciuto: {value_type}",
        )


def read_gguf_metadata(path: str | Path) -> dict[str, Any]:
    """Legge l'intestazione GGUF e restituisce le coppie chiave/valore."""
    file_path = Path(path)
    if not file_path.is_file():
        raise MeshError("E_MODEL_META_MISSING", detail=f"file non trovato: {file_path}")
    try:
        with file_path.open("rb") as handle:
            magic = handle.read(4)
            if magic != GGUF_MAGIC:
                raise MeshError(
                    "E_MODEL_META_MISSING",
                    detail=f"{file_path.name}: non e' un file GGUF (magic {magic!r})",
                )
            reader = _Reader(handle)
            version = reader.u32()
            if version not in (1, 2, 3):
                raise MeshError(
                    "E_MODEL_META_MISSING",
                    detail=f"{file_path.name}: versione GGUF non supportata: {version}",
                )
            if version == 1:
                tensor_count = reader.u32()
                kv_count = reader.u32()
            else:
                tensor_count = reader.u64()
                kv_count = reader.u64()
            if kv_count > 1_000_000 or tensor_count > 50_000_000:
                raise MeshError("E_MODEL_META_MISSING", detail="conteggi GGUF non plausibili")
            metadata: dict[str, Any] = {}
            for _ in range(kv_count):
                key = reader.string()
                value_type = reader.u32()
                metadata[key] = reader.value(value_type)
            metadata["__gguf_version__"] = version
            metadata["__tensor_count__"] = tensor_count
            metadata["__kv_count__"] = kv_count
            return metadata
    except MeshError:
        raise
    except (OSError, struct.error) as exc:
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail=f"lettura GGUF fallita per {file_path.name}: {exc}",
        ) from exc


_QUANT_BY_FILE_TYPE = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0", 8: "Q5_0", 9: "Q5_1",
    10: "Q2_K", 11: "Q3_K_S", 12: "Q3_K_M", 13: "Q3_K_L", 14: "Q4_K_S",
    15: "Q4_K_M", 16: "Q5_K_S", 17: "Q5_K_M", 18: "Q6_K",
}


def quant_from_file_type(file_type: int | None) -> str | None:
    if file_type is None:
        return None
    return _QUANT_BY_FILE_TYPE.get(int(file_type))


def _first_int(metadata: dict[str, Any], keys: list[str]) -> int | None:
    for key in keys:
        if key in metadata:
            value = metadata[key]
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                return int(value)
            if isinstance(value, list) and value:
                numbers = [int(item) for item in value if isinstance(item, (int, float))]
                if numbers:
                    return max(numbers)
    return None


def parse_model_meta(metadata: dict[str, Any], *, strict: bool = False) -> ModelMeta:
    """Estrae i campi utili per planner e stime dal dizionario GGUF.

    Le chiavi dei metadati sono prefissate dall'architettura dichiarata in
    `general.architecture` (`llama.*`, `qwen2.*`, `gemma2.*`, ...): si provano
    il prefisso dell'architettura, poi `llama.*` e `general.*` come ripiego.
    """
    architecture = metadata.get("general.architecture")
    if isinstance(architecture, list):  # pragma: no cover - difensivo
        architecture = architecture[0] if architecture else None
    arch = str(architecture).strip().lower() if architecture else None

    def keys(suffix: str, *extra: str) -> list[str]:
        found: list[str] = []
        if arch:
            found.append(f"{arch}.{suffix}")
        found.extend([f"llama.{suffix}", f"general.{suffix}"])
        found.extend(extra)
        return found

    n_layers = _first_int(metadata, keys("block_count"))
    hidden = _first_int(metadata, keys("embedding_length", "llama.embedding_length_inp"))
    n_heads = _first_int(metadata, keys("attention.head_count"))
    n_kv_heads = _first_int(metadata, keys("attention.head_count_kv"))
    ctx_max = _first_int(metadata, keys("context_length", "llama.context_length_train"))
    vocab = _first_int(
        metadata,
        keys("vocab_size", "tokenizer.ggml.tokens"),
    )
    file_type = _first_int(metadata, ["general.file_type"])
    chat_template = bool(metadata.get("tokenizer.chat_template"))
    meta = ModelMeta(
        n_layers=n_layers,
        hidden=hidden,
        n_heads=n_heads,
        n_kv_heads=n_kv_heads if n_kv_heads is not None else n_heads,
        ctx_max=ctx_max,
        vocab=vocab,
        architecture=str(architecture) if architecture is not None else None,
        file_type=file_type,
        chat_template=chat_template,
        tensor_count=int(metadata.get("__tensor_count__") or 0) or None,
        kv_count=int(metadata.get("__kv_count__") or 0) or None,
    )
    if strict and (meta.n_layers is None or meta.hidden is None):
        prefix = f"{arch}." if arch else "llama."
        raise MeshError(
            "E_MODEL_META_MISSING",
            detail=(
                f"il file GGUF non dichiara {prefix}block_count / "
                f"{prefix}embedding_length: stima memoria rifiutata "
                "(nessun valore inventato)"
            ),
        )
    return meta


def read_model_meta(path: str | Path, *, strict: bool = False) -> tuple[ModelMeta, int | None]:
    """Legge metadati e dimensione file (byte) di un GGUF."""
    metadata = read_gguf_metadata(path)
    meta = parse_model_meta(metadata, strict=strict)
    try:
        size = Path(path).stat().st_size
    except OSError:  # pragma: no cover
        size = None
    return meta, size
