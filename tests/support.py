"""Helper condivisi dei test: GGUF fittizio, manifest, nodi finti, server di test."""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# porte e config
# ---------------------------------------------------------------------------
def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def write_config_file(home: Path, *, gui_port: int | None = None, control_port: int | None = None,
                      node_port: int | None = None, extra: str = "") -> Path:
    home.mkdir(parents=True, exist_ok=True)
    content = f"""
[app]
language = "it"
theme = "dark"
tray = false
open_browser = false

[network]
gui_host = "127.0.0.1"
gui_port = {gui_port or 8788}
control_host = "loopback"
control_port = {control_port or 8789}
node_host = "loopback"
node_port = {node_port or 8790}
rpc_transport = "clear"
mdns = false
heartbeat_interval_s = 1
node_timeout_s = 6
rpc_base_port = 59052
rpc_port_count = 16

[engine]
backend = "auto"
margin_vram = 0.15
ctx_default = 4096
{extra}
"""
    path = home / "config.toml"
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# GGUF fittizio (intestazione + metadati, zero tensori)
# ---------------------------------------------------------------------------
def _gguf_string(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _gguf_value(value: Any) -> tuple[int, bytes]:
    if isinstance(value, str):
        return 8, _gguf_string(value)
    if isinstance(value, bool):
        return 7, struct.pack("<B", 1 if value else 0)
    if isinstance(value, int):
        if 0 <= value < 2**32:
            return 4, struct.pack("<I", value)
        return 10, struct.pack("<Q", value)
    raise TypeError(f"tipo GGUF non supportato nel builder: {type(value)!r}")


def build_gguf(
    path: Path,
    *,
    n_layers: int = 32,
    hidden: int = 4096,
    n_heads: int = 32,
    n_kv_heads: int = 8,
    ctx_max: int = 8192,
    vocab: int = 32000,
    file_type: int = 15,
    architecture: str = "llama",
    chat_template: bool = True,
    omit_layers: bool = False,
    version: int = 3,
    extra: dict[str, Any] | None = None,
) -> Path:
    metadata: dict[str, Any] = {
        "general.architecture": architecture,
        "general.file_type": file_type,
        f"{architecture}.block_count": n_layers,
        f"{architecture}.embedding_length": hidden,
        f"{architecture}.attention.head_count": n_heads,
        f"{architecture}.attention.head_count_kv": n_kv_heads,
        f"{architecture}.context_length": ctx_max,
        f"{architecture}.vocab_size": vocab,
    }
    if chat_template:
        metadata["tokenizer.chat_template"] = "{{ messages }}"
    if omit_layers:
        metadata.pop(f"{architecture}.block_count", None)
    if extra:
        metadata.update(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = bytearray()
    payload += b"GGUF"
    payload += struct.pack("<I", version)
    payload += struct.pack("<Q", 0)  # tensor_count
    payload += struct.pack("<Q", len(metadata))
    for key, value in metadata.items():
        payload += _gguf_string(key)
        value_type, encoded = _gguf_value(value)
        payload += struct.pack("<I", value_type)
        payload += encoded
    path.write_bytes(bytes(payload))
    return path


# ---------------------------------------------------------------------------
# manifest, modelli e nodi
# ---------------------------------------------------------------------------
def make_manifest(
    node_id: str = "nodo-test",
    *,
    vram_free_gb: float | None = 8.0,
    vram_total_gb: float | None = 12.0,
    ram_free_gb: float | None = 16.0,
    cores: int = 8,
    build_id: str = "b12977-test",
    engine_id: str = "llamacpp",
    http_port: int = 8790,
    private_ip: str = "127.0.0.1",
    score_hint: float | None = None,
    gpu: bool = True,
    sovereignty: str = "open",
):
    from meshai.models import (
        CpuInfo, DiskInfo, EngineInfo, GpuInfo, LimitInfo, NetworkInfo, NodeManifest,
    )

    manifest = NodeManifest(
        node_id=node_id,
        name=node_id,
        os="linux",
        arch="x86_64",
        cpu=CpuInfo(model="Test CPU", cores=cores, threads=cores, ram_total_gb=ram_free_gb, ram_free_gb=ram_free_gb),
        gpus=(
            [GpuInfo(vendor="nvidia", name="Test GPU", vram_total_gb=vram_total_gb, vram_free_gb=vram_free_gb, device="cuda:0", source="test")]
            if gpu else []
        ),
        disk=DiskInfo(models_free_gb=100.0, source="test"),
        network=NetworkInfo(private_ip=private_ip, source="test"),
        engine=EngineInfo(id=engine_id, build_id=build_id, available=True, devices=["cpu"], source="test"),
        limits=LimitInfo(max_slots=1),
        sovereignty=sovereignty,
        http_port=http_port,
        score_hint=score_hint,
    )
    return manifest


def make_model_record(
    model_id: str = "test-model",
    *,
    n_layers: int = 32,
    hidden: int = 4096,
    n_heads: int = 32,
    n_kv_heads: int = 8,
    bytes_: int | None = 2_400_000_000,
    ctx_max: int = 8192,
    path: str = "",
    license_accepted: bool = True,
):
    from meshai.models import ModelMeta, ModelRecord

    return ModelRecord(
        id=model_id,
        name=model_id,
        path=path,
        bytes=bytes_,
        sha256="a" * 64 if path else None,
        quant="Q4_K_M",
        meta=ModelMeta(
            n_layers=n_layers,
            hidden=hidden,
            n_heads=n_heads,
            n_kv_heads=n_kv_heads,
            ctx_max=ctx_max,
            vocab=32000,
            architecture="llama",
            file_type=15,
            chat_template=True,
        ),
        license="test",
        license_accepted=license_accepted,
        source="test",
    )


def install_fake_model(services, *, model_id: str = "modello-test", n_layers: int = 32):
    """Crea un GGUF fittizio e lo registra nello store dell'hub.

    I test non hanno pesi reali: il motore di test (`tests/fake_engine.py`) non
    legge il file, ma la pipeline richiede un modello con un file GGUF valido.
    """
    target = services.paths.models_dir / "test" / f"{model_id}.gguf"
    build_gguf(target, n_layers=n_layers)
    return services.models.import_gguf(target, license_name="test", accept=True, copy=False)


def register_node(services, manifest, *, node_id: str | None = None, status: str = "online"):
    """Inserisce un nodo finto nel DB dell'hub (senza pairing reale)."""
    from meshai.db import utcnow_iso

    node_id = node_id or manifest.node_id
    row = services.db.query_one("SELECT id FROM nodes WHERE id=?", (node_id,))
    json_limits = json.dumps(manifest.limits.model_dump())
    last_seen = utcnow_iso() if status == "online" else None
    if row is None:
        services.db.execute(
            "INSERT INTO nodes(id, name, os, arch, psk_fingerprint, status, sovereignty, "
            "limits_json, manifest_json, last_seen, approved_at, created_at) "
            "VALUES(?,?,?,?,NULL,?,?,?,?,?,?,?)",
            (
                node_id, manifest.name, manifest.os, manifest.arch, status,
                manifest.sovereignty, json_limits, manifest.model_dump_json(),
                last_seen, "2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00",
            ),
        )
    else:
        services.db.execute(
            "UPDATE nodes SET status=?, manifest_json=?, last_seen=? WHERE id=?",
            (status, manifest.model_dump_json(), last_seen, node_id),
        )
    # PSK fittizia per gli endpoint (cifrata nel DB)
    services.db.execute(
        "INSERT INTO node_secrets(node_id, psk_enc) VALUES(?,?) "
        "ON CONFLICT(node_id) DO UPDATE SET psk_enc=excluded.psk_enc",
        (node_id, services.secrets.encrypt("f" * 64)),
    )
    return services.registry.get(node_id)


# ---------------------------------------------------------------------------
# nodo finto per i test del control plane
# ---------------------------------------------------------------------------
class FakeNodeClient:
    """Sostituisce `NodeClient`: registra le chiamate e risponde come un nodo."""

    calls: list[tuple[str, dict[str, Any]]] = []
    fail_prepare: bool = False
    prepared: dict[str, dict[str, Any]] = {}

    def __init__(self, endpoint) -> None:
        self.endpoint = endpoint

    async def prepare(self, payload, *, timeout: float = 120.0):
        FakeNodeClient.calls.append(("prepare", dict(payload)))
        if FakeNodeClient.fail_prepare:
            from meshai.errors import MeshError

            raise MeshError("E_VRAM_INSUFFICIENT", detail="test: prepare fallita")
        FakeNodeClient.prepared[payload["job_id"]] = payload
        return {"ok": True, "ready_ms": 12, "load_ms": 40, "source": "test"}

    async def stop(self, job_id: str, *, force: bool = False):
        FakeNodeClient.calls.append(("stop", {"job_id": job_id, "force": force}))
        FakeNodeClient.prepared.pop(job_id, None)
        return {"ok": True}

    async def release(self, job_id: str):
        FakeNodeClient.calls.append(("release", {"job_id": job_id}))
        return {"ok": True}

    async def metrics(self):
        return {"vram_peak_gb": None}

    @classmethod
    def reset(cls) -> None:
        cls.calls.clear()
        cls.fail_prepare = False
        cls.prepared.clear()


# ---------------------------------------------------------------------------
# server HTTP minimale per i test di scansione rete
# ---------------------------------------------------------------------------
async def start_json_server(host: str, port: int, routes: dict[str, Any]):
    """Avvia un server HTTP/1.1 minimale che risponde JSON sulle `routes`.

    Usato dai test di `lanscan`: simula `/node/health` e `/cp/health` di un
    MeshAI in rete locale. Ritorna il `asyncio.AbstractServer`; chi lo usa deve
    chiamare `close()` e `await wait_closed()`.
    """
    import asyncio

    async def handle(reader, writer) -> None:  # noqa: ANN001
        try:
            request = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return
        first_line = request.split(b"\r\n", 1)[0].decode("latin-1")
        parts = first_line.split(" ")
        path = parts[1].split("?")[0] if len(parts) > 1 else "/"
        payload = routes.get(path)
        try:
            if payload is None:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            else:
                body = json.dumps(payload).encode()
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                    b"Connection: close\r\n\r\n" + body
                )
            await writer.drain()
        except (ConnectionError, OSError):  # pragma: no cover - client andato via
            pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, host, int(port))
