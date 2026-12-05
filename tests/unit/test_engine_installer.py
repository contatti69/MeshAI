"""Engine pack: manifest, installazione verificata, aggiornamenti (senza rete)."""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile

import pytest

from meshai.config import default_config
from meshai.downloader import Progress
from meshai.engine import installer as installer_mod
from meshai.engine.installer import EngineInstaller, load_manifest
from meshai.engine.packs import installed_packs, read_pack_record
from meshai.errors import MeshError
from meshai.platform import arch_name, os_name


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_zip(tmp_path, files: dict[str, bytes]):
    path = tmp_path / "pack.zip"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def _manifest(tmp_path, zip_path, *, binaries: dict[str, str] | None = None, variant: str = "cpu"):
    pack = {
        "build_id": f"btest-{os_name()}-{arch_name()}-{variant}",
        "version": "btest",
        "os": os_name(),
        "arch": arch_name(),
        "variant": variant,
        "asset_pattern": "llama-{build}-bin-test.zip",
        "assets": [
            {
                "url": "https://example.invalid/pack.zip",
                "sha256": _sha256(zip_path.read_bytes()),
                "size_bytes": zip_path.stat().st_size,
                "kind": "zip",
            }
        ],
        "binaries": binaries or {},
        "notes": "pack di test",
    }
    path = tmp_path / "engine-packs.json"
    path.write_text(
        json.dumps(
            {
                "schema": 2,
                "release": {
                    "repository": "x/y",
                    "latest_api": "https://api.github.com/repos/x/y/releases/latest",
                    "nightly_indirection": "nightly-tag.txt",
                    "download_url": "https://example.invalid/{build}/{asset}",
                },
                "packs": [pack],
            }
        ),
        encoding="utf-8",
    )
    return pack, path


def _installer(tmp_path, db, manifest_path, *, engine_dir=None, config=None, with_db=True):
    config = config or default_config()
    config.engine.engine_dir = str(engine_dir or (tmp_path / "engine"))
    from meshai.paths import resolve_paths

    paths = resolve_paths()
    installer = EngineInstaller(
        config,
        paths,
        db if with_db else None,
        manifest_path=manifest_path,
    )
    return installer


def _fake_download(monkeypatch, zip_path, *, seen: dict | None = None):
    def fake(url, destination, *, expected_sha256=None, progress_cb=None, timeout=60.0):  # noqa: ANN001
        if seen is not None:
            seen["url"] = url
            seen["sha"] = expected_sha256
        shutil.copy2(zip_path, destination)
        if progress_cb is not None:
            progress = Progress(total_bytes=zip_path.stat().st_size, done_bytes=zip_path.stat().st_size)
            progress_cb(progress)
        return Progress(total_bytes=zip_path.stat().st_size, done_bytes=zip_path.stat().st_size)

    monkeypatch.setattr(installer_mod, "download_with_resume", fake)


def _server_files():
    return {"llama-server.exe": b"fake-server-binary", "ggml-rpc-server.exe": b"fake-rpc-binary"}


def test_manifest_bundled_valido():
    data = load_manifest()
    assert data["schema"] == 2
    assert data["packs"]
    assert data["release"]["pinned_build"].startswith("b")
    platforms = {(pack["os"], pack["arch"]) for pack in data["packs"]}
    assert ("windows", "x86_64") in platforms
    assert ("linux", "arm64") in platforms
    assert ("macos", "arm64") in platforms
    for pack in data["packs"]:
        assert pack["assets"], pack["build_id"]
        for asset in pack["assets"]:
            assert len(asset["sha256"]) == 64
        for name, digest in (pack.get("binaries") or {}).items():
            assert len(digest) == 64, name


@pytest.mark.asyncio
async def test_install_pack_verificato(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    binaries = {
        "llama-server.exe": _sha256(_server_files()["llama-server.exe"]),
        "ggml-rpc-server.exe": _sha256(_server_files()["ggml-rpc-server.exe"]),
    }
    pack, manifest_path = _manifest(tmp_path, zip_path, binaries=binaries)
    engine_dir = tmp_path / "engine"
    installer = _installer(tmp_path, db, manifest_path, engine_dir=engine_dir)
    seen: dict = {}
    _fake_download(monkeypatch, zip_path, seen=seen)

    status = await installer.install_async(pack)
    assert status["state"]["state"] == "installed"
    assert status["installed_version"] == "btest"
    assert seen["sha"] == pack["assets"][0]["sha256"]
    installed = installed_packs(engine_dir)
    assert len(installed) == 1
    assert installed[0]["active"] is True
    assert installed[0]["rpc_server"]
    record = read_pack_record(engine_dir / installed[0]["build_id"])
    assert record["version"] == "btest"
    assert record["binaries"]["llama-server"]
    # il motore reale diventa disponibile
    from meshai.engine.packs import detect_engine

    info = detect_engine(installer.config)
    assert info.id == "llamacpp" and info.available is True


@pytest.mark.asyncio
async def test_install_senza_sha_rifiutata(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    pack, manifest_path = _manifest(tmp_path, zip_path)
    pack["assets"][0].pop("sha256")
    installer = _installer(tmp_path, db, manifest_path)
    with pytest.raises(MeshError) as exc:
        await installer.install_async(pack)
    assert exc.value.code == "E_ENGINE_UNVERIFIED"


@pytest.mark.asyncio
async def test_install_binario_mancante(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, {"llama-server.exe": b"x"})  # manca il server RPC
    pack, manifest_path = _manifest(tmp_path, zip_path)
    installer = _installer(tmp_path, db, manifest_path)
    _fake_download(monkeypatch, zip_path)
    with pytest.raises(MeshError) as exc:
        await installer.install_async(pack)
    assert exc.value.code in {"E_ENGINE_INSTALL_FAILED", "E_ENGINE_UNVERIFIED"}
    assert installer.state()["state"] == "error"


@pytest.mark.asyncio
async def test_install_sha_binario_diverso(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    pack, manifest_path = _manifest(tmp_path, zip_path, binaries={"llama-server.exe": "0" * 64})
    installer = _installer(tmp_path, db, manifest_path)
    _fake_download(monkeypatch, zip_path)
    with pytest.raises(MeshError) as exc:
        await installer.install_async(pack)
    assert exc.value.code == "E_ENGINE_UNVERIFIED"


def test_zip_non_sicuro(tmp_path, db, monkeypatch):
    zip_path = tmp_path / "evil.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("../../evil.txt", b"x")
    pack, manifest_path = _manifest(tmp_path, zip_path)
    installer = _installer(tmp_path, db, manifest_path)
    _fake_download(monkeypatch, zip_path)

    async def run():
        await installer.install_async(pack)

    import asyncio

    with pytest.raises(MeshError):
        asyncio.run(run())


@pytest.mark.asyncio
async def test_preferred_variant(tmp_path, db):
    zip_path = _make_zip(tmp_path, _server_files())
    pack_cpu, manifest_path = _manifest(tmp_path, zip_path, variant="cpu")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    pack_cuda = dict(pack_cpu)
    pack_cuda["variant"] = "cuda"
    pack_cuda["build_id"] = f"btest-{os_name()}-{arch_name()}-cuda"
    data["packs"].append(pack_cuda)
    manifest_path.write_text(json.dumps(data), encoding="utf-8")
    config = default_config()
    config.engine.variant = "cuda"
    installer = _installer(tmp_path, db, manifest_path, config=config)
    assert installer.preferred_pack()["variant"] == "cuda"
    config.engine.variant = "auto"
    assert installer.preferred_pack()["variant"] in {"vulkan", "metal", "cpu"}


@pytest.mark.asyncio
async def test_check_offline_non_rompe(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    _pack, manifest_path = _manifest(tmp_path, zip_path)
    installer = _installer(tmp_path, db, manifest_path)

    def boom(url, timeout=12.0):  # noqa: ANN001
        raise RuntimeError("offline")

    monkeypatch.setattr(installer_mod, "_github_json", boom)
    result = await installer.check_updates_async(force=True)
    assert result["update_available"] is False
    assert result["errors"]
    assert result["channel"] == "pinned"
    # la cache viene riusata senza nuove chiamate
    cached = await installer.check_updates_async(force=False)
    assert cached["checked_at"] == result["checked_at"]


def test_upstream_pack_da_digest(tmp_path, db, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    pack, manifest_path = _manifest(tmp_path, zip_path)
    installer = _installer(tmp_path, db, manifest_path)
    digest = "sha256:" + "b" * 64
    payload = {
        "assets": [
            {
                "name": "llama-b99999-bin-test.zip",
                "digest": digest,
                "size": 1234,
                "browser_download_url": "https://example.invalid/llama-b99999-bin-test.zip",
            }
        ]
    }
    monkeypatch.setattr(installer_mod, "_github_json", lambda url, timeout=12.0: payload)
    candidate = installer._upstream_pack_sync("b99999")
    assert candidate is not None
    assert candidate["version"] == "b99999"
    assert candidate["build_id"].startswith("b99999-")
    assert candidate["assets"][0]["sha256"] == "b" * 64
    assert candidate["source"] == "upstream-github-digest"


@pytest.mark.asyncio
async def test_senza_db_stato_su_json(tmp_path, monkeypatch):
    zip_path = _make_zip(tmp_path, _server_files())
    pack, manifest_path = _manifest(tmp_path, zip_path)
    installer = _installer(tmp_path, None, manifest_path, with_db=False)
    _fake_download(monkeypatch, zip_path)
    await installer.install_async(pack)
    assert installer.state()["state"] == "installed"
    assert installer.status()["installed_version"] == "btest"
    # nuovo installer (stesso data dir): stato persistito su file
    fresh = _installer(tmp_path, None, manifest_path, with_db=False)
    assert fresh.state()["state"] == "installed"
