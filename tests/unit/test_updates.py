"""Test delle release in LAN e dell'aggiornamento automatico dei nodi."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import socket

import pytest

from meshai.errors import MeshError
from meshai.updates import (
    ReleaseStore,
    apply_staged_update,
    download_artifact,
    is_newer,
    mark_applied_if_current,
    parse_version,
    read_update_state,
    safe_artifact_name,
    sha256_file,
    update_notice,
    update_view,
    write_update_state,
)


def _artifact(tmp_path, name: str = "meshai-9.9.9-py3-none-any.whl") -> bytes:
    payload = b"PK\x03\x04 finto wheel di test " + name.encode()
    path = tmp_path / name
    path.write_bytes(payload)
    return payload


# ---------------------------------------------------------------------------
# versioni e nomi
# ---------------------------------------------------------------------------
def test_versioni():
    assert parse_version("0.1.2") == (0, 1, 2)
    assert parse_version("1.10.0") == (1, 10, 0)
    assert parse_version("0.1") is None
    assert parse_version("x.y.z") is None
    assert is_newer("0.2.0", "0.1.2") is True
    assert is_newer("0.1.2", "0.2.0") is False
    assert is_newer("0.2.0", "0.2.0") is False
    assert is_newer("0.2.0", None) is True
    assert is_newer("non-una-versione", "0.1.0") is False


def test_nomi_artefatti_sicuri():
    assert safe_artifact_name("meshai-0.2.0.whl") == "meshai-0.2.0.whl"
    assert safe_artifact_name("C:\\temp\\meshai.whl") == "meshai.whl"
    assert safe_artifact_name("../evil.whl") == "evil.whl"
    with pytest.raises(MeshError):
        safe_artifact_name("..")
    with pytest.raises(MeshError):
        safe_artifact_name("nome con spazi.whl")


# ---------------------------------------------------------------------------
# archivio release dell'hub
# ---------------------------------------------------------------------------
def test_store_publish_e_lista(tmp_path, paths):
    store = ReleaseStore(paths)
    _artifact(tmp_path)
    assert store.latest() is None
    manifest = store.publish(
        "9.9.9",
        tmp_path / "meshai-9.9.9-py3-none-any.whl",
        channel="patch",
        notes="prima release di test",
    )
    assert manifest["version"] == "9.9.9"
    assert manifest["channel"] == "patch"
    assert manifest["artifact_name"] == "meshai-9.9.9-py3-none-any.whl"
    assert manifest["sha256"] == sha256_file(tmp_path / "meshai-9.9.9-py3-none-any.whl")
    assert store.latest()["version"] == "9.9.9"
    stored = store.artifact_path("meshai-9.9.9-py3-none-any.whl")
    assert stored is not None and stored.is_file()
    view = store.view("0.1.0")
    assert view["update_available"] is True
    assert view["releases"][0]["version"] == "9.9.9"
    # ricerche non sicure non trovano nulla
    assert store.artifact_path("../releases.json") is None


def test_store_rifiuta_release_non_valide(tmp_path, paths):
    store = ReleaseStore(paths)
    artifact_path = tmp_path / "meshai-1.0.0.whl"
    _artifact(tmp_path, "meshai-1.0.0.whl")
    store.publish("9.9.9", artifact_path)
    with pytest.raises(MeshError):
        store.publish("9.9.9", artifact_path)  # non piu' recente
    with pytest.raises(MeshError):
        store.publish("0.0.1", artifact_path)  # precedente all'ultima
    with pytest.raises(MeshError):
        store.publish("non-una-versione", artifact_path)
    with pytest.raises(MeshError):
        store.publish("9.9.10", tmp_path / "assente.whl")
    with pytest.raises(MeshError):
        store.publish("9.9.10", artifact_path, channel="canale-invalido")


def test_store_delete(tmp_path, paths):
    store = ReleaseStore(paths)
    artifact_path = tmp_path / "meshai-1.0.0.whl"
    _artifact(tmp_path, "meshai-1.0.0.whl")
    store.publish("9.9.9", artifact_path)
    assert store.delete("9.9.9") is True
    assert store.latest() is None
    assert store.delete("9.9.9") is False


# ---------------------------------------------------------------------------
# copia locale della release sul PC (sempre disponibile)
# ---------------------------------------------------------------------------
def test_copia_release_sul_pc(tmp_path, paths):
    store = ReleaseStore(paths)
    payload = _artifact(tmp_path, "meshai-1.0.0.whl")
    store.publish("9.9.9", tmp_path / "meshai-1.0.0.whl", channel="patch")
    assert store.pc_copies() == ["9.9.9"]
    version_dir = store.copies_dir / "9.9.9"
    copied = version_dir / "meshai-1.0.0.whl"
    assert copied.is_file() and copied.read_bytes() == payload
    assert (version_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").split()[0] == hashlib.sha256(payload).hexdigest()
    manifest = json.loads((version_dir / "release.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "9.9.9"
    latest_dir = store.copies_dir / "latest"
    latest_artifact = [item for item in latest_dir.iterdir() if item.suffix == ".whl"]
    assert len(latest_artifact) == 1
    assert (latest_dir / "release.json").is_file()
    assert (latest_dir / "SHA256SUMS.txt").is_file()
    view = store.view("0.1.0")
    assert view["copies_dir"] == str(store.copies_dir)
    assert view["pc_copies"] == ["9.9.9"]


def test_store_publish_con_variante_manuale(tmp_path, paths):
    """La release porta sia la wheel (auto installante) sia l'eseguibile unico."""
    store = ReleaseStore(paths)
    wheel = tmp_path / "meshai-9.9.9-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04 wheel di test")
    exe = tmp_path / "MeshAI-9.9.9-windows-x64-standalone.exe"
    exe.write_bytes(b"MZ eseguibile unico di test")

    manifest = store.publish("9.9.9", wheel, manual=exe, channel="patch")

    assert manifest["artifact_name"] == wheel.name
    assert manifest["manual_name"] == exe.name
    assert manifest["manual_sha256"] == sha256_file(exe)
    assert manifest["manual_size_bytes"] == exe.stat().st_size
    assert manifest["manual_kind"] == "standalone-exe"
    # entrambi gli artefatti finiscono nell'archivio servito in LAN
    assert store.artifact_path(wheel.name) is not None
    assert store.artifact_path(exe.name) is not None
    # la copia locale sul PC contiene entrambe le varianti, per versione e latest
    for directory in (store.copies_dir / "9.9.9", store.copies_dir / "latest"):
        assert (directory / wheel.name).is_file()
        assert (directory / exe.name).is_file()
        sums = (directory / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        assert sums == [
            f"{manifest['sha256']}  {wheel.name}",
            f"{manifest['manual_sha256']}  {exe.name}",
        ]
        copied = json.loads((directory / "release.json").read_text(encoding="utf-8"))
        assert copied["manual_name"] == exe.name
    view = store.view("9.9.9")
    assert view["manual"] == {
        "name": exe.name,
        "sha256": manifest["manual_sha256"],
        "size_bytes": exe.stat().st_size,
        "kind": "standalone-exe",
    }


def test_store_rifiuta_variante_manuale_non_valida(tmp_path, paths):
    store = ReleaseStore(paths)
    wheel = tmp_path / "meshai-9.9.9-py3-none-any.whl"
    wheel.write_bytes(b"PK\x03\x04 wheel di test")
    # file assente: la release non viene registrata
    with pytest.raises(MeshError):
        store.publish("9.9.9", wheel, manual=tmp_path / "assente.exe")
    assert store.latest() is None
    # stesso nome della wheel: rifiutato (non si sovrascrive l'auto installante)
    with pytest.raises(MeshError):
        store.publish("9.9.9", wheel, manual=wheel)
    assert store.latest() is None


def test_sync_copies_rigenera_le_copie_pc(tmp_path, paths):
    store = ReleaseStore(paths)
    _artifact(tmp_path, "meshai-1.0.0.whl")
    store.publish("9.9.9", tmp_path / "meshai-1.0.0.whl")
    shutil.rmtree(store.copies_dir)
    assert store.pc_copies() == []
    written = store.sync_copies()
    assert "9.9.9" in written
    assert store.pc_copies() == ["9.9.9"]
    assert (store.copies_dir / "latest" / "SHA256SUMS.txt").is_file()


def test_latest_e_sempre_la_release_piu_recente(tmp_path, paths):
    store = ReleaseStore(paths)
    _artifact(tmp_path, "meshai-1.0.0.whl")
    store.publish("9.9.9", tmp_path / "meshai-1.0.0.whl")
    newer = tmp_path / "meshai-10.0.0.whl"
    newer.write_bytes(b"PK\x03\x04 release 10.0.0")
    store.publish("10.0.0", newer)
    shutil.rmtree(store.copies_dir)
    store.sync_copies()
    latest_dir = store.copies_dir / "latest"
    assert (latest_dir / "meshai-10.0.0.whl").is_file()
    assert not (latest_dir / "meshai-1.0.0.whl").exists()
    manifest = json.loads((latest_dir / "release.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "10.0.0"


# ---------------------------------------------------------------------------
# avviso di aggiornamento
# ---------------------------------------------------------------------------
def test_update_notice():
    latest = {
        "version": "9.9.9",
        "channel": "patch",
        "artifact_name": "meshai-9.9.9.whl",
        "sha256": "a" * 64,
        "size_bytes": 10,
        "notes": "note",
        "published_at": "2026-12-05T00:00:00+00:00",
    }
    notice = update_notice(latest, "0.1.0", artifact_url="http://hub/cp/releases/artifact/x.whl")
    assert notice["available"] is True
    assert notice["latest_version"] == "9.9.9"
    assert notice["artifact"]["url"].startswith("http://hub/")
    assert update_notice(latest, "9.9.9")["available"] is False
    assert update_notice(None, "0.1.0")["available"] is False


# ---------------------------------------------------------------------------
# download/staging del nodo (server HTTP locale)
# ---------------------------------------------------------------------------
class _RawServer:
    def __init__(self) -> None:
        self.payload = b""
        self.server = None
        self.port = 0

    async def start(self, payload: bytes) -> None:
        self.payload = payload

        async def handle(reader, writer):  # noqa: ANN001
            try:
                await reader.readuntil(b"\r\n\r\n")
            except (asyncio.IncompleteReadError, ConnectionError):
                writer.close()
                return
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n"
                b"Content-Length: " + str(len(self.payload)).encode() + b"\r\n"
                b"Connection: close\r\n\r\n" + self.payload
            )
            await writer.drain()
            writer.close()

        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.server = await asyncio.start_server(handle, "127.0.0.1", self.port)

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()


@pytest.mark.asyncio
async def test_download_artifact_staging(paths, tmp_path):
    payload = _artifact(tmp_path, "meshai-9.9.9.whl")
    server = _RawServer()
    await server.start(payload)
    try:
        state = await download_artifact(
            f"http://127.0.0.1:{server.port}/wheel.whl",
            paths,
            version="9.9.9",
            artifact_name="meshai-9.9.9.whl",
            sha256=hashlib.sha256(payload).hexdigest(),
            size_bytes=len(payload),
        )
    finally:
        await server.stop()
    assert state["status"] == "staged"
    assert state["version"] == "9.9.9"
    assert state["sha256"] == hashlib.sha256(payload).hexdigest()
    persisted = read_update_state(paths)
    assert persisted["status"] == "staged"
    assert (paths.data_dir / "updates" / "9.9.9" / "meshai-9.9.9.whl").is_file()


@pytest.mark.asyncio
async def test_download_artifact_sha_errato(paths, tmp_path):
    payload = _artifact(tmp_path, "meshai-9.9.9.whl")
    server = _RawServer()
    await server.start(payload)
    try:
        with pytest.raises(MeshError) as excinfo:
            await download_artifact(
                f"http://127.0.0.1:{server.port}/wheel.whl",
                paths,
                version="9.9.9",
                artifact_name="meshai-9.9.9.whl",
                sha256="b" * 64,
            )
    finally:
        await server.stop()
    assert excinfo.value.code == "E_UPDATE_FAILED"
    assert read_update_state(paths) == {}


def test_apply_aggiornamento_non_wheel(paths, tmp_path):
    payload = _artifact(tmp_path, "meshai-9.9.9.zip")
    write_update_state(
        paths,
        {
            "status": "staged",
            "version": "9.9.9",
            "artifact": str(tmp_path / "meshai-9.9.9.zip"),
            "sha256": hashlib.sha256(payload).hexdigest(),
        },
    )
    state = apply_staged_update(paths)
    assert state["status"] == "ready"
    assert state["restart_required"] is True
    assert "wheel" in (state.get("detail") or "")


def test_apply_aggiornamento_wheel_installa(paths, tmp_path, monkeypatch):
    import meshai.updates as updates
    from meshai.platform import CommandResult

    payload = _artifact(tmp_path, "meshai-9.9.9-py3-none-any.whl")
    write_update_state(
        paths,
        {
            "status": "staged",
            "version": "9.9.9",
            "artifact": str(tmp_path / "meshai-9.9.9-py3-none-any.whl"),
            "sha256": hashlib.sha256(payload).hexdigest(),
        },
    )
    calls: list[list[str]] = []

    def fake_run(args, **kwargs):  # noqa: ANN001
        calls.append(list(args))
        return CommandResult(0, "ok", "")

    monkeypatch.setattr(updates, "run_command", fake_run)
    state = apply_staged_update(paths)
    assert state["status"] == "installed"
    assert state["restart_required"] is True
    assert "pip" in calls[0] and "--no-index" in calls[0]


def test_update_view(paths, tmp_path):
    view = update_view(paths)
    assert view["status"] == "idle"
    assert view["update_available"] is False
    write_update_state(
        paths,
        {"status": "staged", "version": "9.9.9", "restart_required": False},
    )
    view = update_view(paths)
    assert view["staged_version"] == "9.9.9"
    assert view["update_available"] is True


def test_chiusura_aggiornamento_dopo_riavvio(paths):
    from meshai import __version__

    write_update_state(
        paths,
        {
            "status": "installed",
            "version": __version__,
            "restart_required": True,
        },
    )
    state = mark_applied_if_current(paths)
    assert state["status"] == "applied"
    assert state["restart_required"] is False
    assert read_update_state(paths)["status"] == "applied"
    # idempotente
    assert mark_applied_if_current(paths)["status"] == "applied"
    # una versione diversa da quella in esecuzione non viene toccata
    write_update_state(
        paths,
        {"status": "installed", "version": "0.0.1", "restart_required": True},
    )
    state = mark_applied_if_current(paths)
    assert state["status"] == "installed"
    assert state["restart_required"] is True


# ---------------------------------------------------------------------------
# configurazione aggiornamenti
# ---------------------------------------------------------------------------
def test_config_updates():
    from meshai.config import UpdatesSection

    section = UpdatesSection()
    assert section.mode == "stage"
    assert section.check_on_heartbeat is True
    assert section.require_sha256 is True
    with pytest.raises(ValueError):
        UpdatesSection(mode="canale-invalido")
