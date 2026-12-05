"""Test della rete di disponibilita' (snapshot, tabella peer, beacon, seed scan)."""

from __future__ import annotations

import asyncio
import json
import socket

import pytest

from meshai.availability import (
    AVAILABILITY_KIND,
    AVAILABILITY_PROTOCOL,
    AvailabilityMesh,
    default_broadcast_targets,
    snapshot_from_manifest,
    validate_snapshot,
)
from meshai.config import NetworkSection
from tests.support import free_port, make_manifest, start_json_server


def _free_udp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _snapshot(node_id: str = "peer-1", role: str = "node", **extra) -> dict:
    payload = {
        "kind": AVAILABILITY_KIND,
        "protocol": AVAILABILITY_PROTOCOL,
        "app": "MeshAI",
        "role": role,
        "node_id": node_id,
        "name": node_id,
        "cpu": {"model": "CPU test", "cores": 4, "threads": 8, "ram_free_gb": 3.5},
        "gpus": [],
    }
    payload.update(extra)
    return payload


class _Clock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


# ---------------------------------------------------------------------------
# snapshot e validazione
# ---------------------------------------------------------------------------
def test_snapshot_dal_manifest():
    manifest = make_manifest("nodo-disp", vram_free_gb=6.0, gpu=True)
    snapshot = snapshot_from_manifest(
        manifest,
        role="node",
        paired=True,
        approved=True,
        jobs_running=1,
        accepting_jobs=False,
        uptime_s=12.34,
        http_ports={"node": 8790},
    )
    assert snapshot["kind"] == AVAILABILITY_KIND
    assert snapshot["protocol"] == AVAILABILITY_PROTOCOL
    assert snapshot["role"] == "node"
    assert snapshot["node_id"] == "nodo-disp"
    assert snapshot["cpu"]["cores"] == 8
    assert snapshot["gpus"][0]["vram_free_gb"] == 6.0
    assert snapshot["http_ports"] == {"node": 8790}
    assert snapshot["paired"] is True
    assert snapshot["accepting_jobs"] is False
    assert snapshot["jobs_running"] == 1
    assert snapshot["uptime_s"] == 12.3
    # e' JSON-serializzabile (va sulla rete)
    json.dumps(snapshot, ensure_ascii=False)


def test_validazione_annunci():
    assert validate_snapshot(_snapshot())["node_id"] == "peer-1"
    assert validate_snapshot(None) is None
    assert validate_snapshot({"kind": "altro"}) is None
    assert validate_snapshot({**_snapshot(), "protocol": 99}) is None
    assert validate_snapshot({**_snapshot(), "node_id": ""}) is None
    assert validate_snapshot("stringa") is None


# ---------------------------------------------------------------------------
# tabella peer: ingest, self-ignore, TTL, vista
# ---------------------------------------------------------------------------
def test_ingest_ignora_se_stesso_e_deduplica():
    mesh = AvailabilityMesh(
        role="hub",
        node_id="self",
        snapshot_provider=lambda: {},
        port=_free_udp_port(),
        broadcast_targets=[],
    )
    assert mesh.ingest(_snapshot("self"), source="beacon") is False
    assert mesh.peers() == []
    assert mesh.ingest(_snapshot("peer-1"), source="beacon", address="10.0.0.5") is True
    assert mesh.ingest(_snapshot("peer-1", name="rinominato"), source="beacon") is True
    peers = mesh.peers()
    assert len(peers) == 1
    assert peers[0]["name"] == "rinominato"
    assert peers[0]["reachable"] is True
    assert peers[0]["source"] == "beacon"


def test_peer_scade_dopo_il_ttl():
    clock = _Clock()
    events: list[tuple[str, str]] = []
    mesh = AvailabilityMesh(
        role="hub",
        node_id="self",
        snapshot_provider=lambda: {},
        port=_free_udp_port(),
        ttl_s=10.0,
        clock=clock,
        on_peer_update=lambda event, peer: events.append((event, peer["node_id"])),
    )
    mesh.ingest(_snapshot("peer-1"))
    assert len(mesh.peers()) == 1
    clock.value += 5
    assert len(mesh.peers()) == 1
    clock.value += 10
    assert mesh.peers() == []
    assert ("expired", "peer-1") in events


def test_vista_e_summary():
    mesh = AvailabilityMesh(
        role="hub",
        node_id="self",
        snapshot_provider=lambda: _snapshot("self", role="hub"),
        port=_free_udp_port(),
        broadcast_targets=[],
        interval_s=3,
        ttl_s=9,
    )
    mesh.ingest(_snapshot("peer-gpu", accepting_jobs=True, gpus=[{"vendor": "nvidia"}]))
    mesh.ingest(_snapshot("peer-cpu", accepting_jobs=False))
    view = mesh.view()
    assert view["enabled"] is True
    assert view["port"] == mesh.port
    assert view["ttl_s"] == 9
    assert view["self"]["node_id"] == "self"
    assert view["count"] == 2
    summary = mesh.summary()
    assert summary["count"] == 2
    assert summary["accepting"] == 1
    assert summary["with_gpu"] == 1


# ---------------------------------------------------------------------------
# beacon UDP reale su loopback
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_beacon_udp_tra_due_istanze():
    receiver = AvailabilityMesh(
        role="hub",
        node_id="hub-a",
        snapshot_provider=lambda: _snapshot("hub-a", role="hub"),
        port=_free_udp_port(),
        bind_host="127.0.0.1",
        broadcast_targets=[],
        interval_s=0.2,
        ttl_s=5,
    )
    sender = AvailabilityMesh(
        role="node",
        node_id="nodo-b",
        snapshot_provider=lambda: _snapshot("nodo-b", role="node"),
        port=_free_udp_port(),
        bind_host="127.0.0.1",
        broadcast_targets=[("127.0.0.1", receiver.port)],
        interval_s=0.2,
        ttl_s=5,
    )
    await receiver.start()
    await sender.start()
    try:
        assert receiver.listening is True
        sent = 0
        for _ in range(40):
            sent += await sender.send_once()
            if receiver.peers():
                break
            await asyncio.sleep(0.05)
        assert sent >= 1
        peers = receiver.peers()
        assert [peer["node_id"] for peer in peers] == ["nodo-b"]
        assert peers[0]["source"] == "beacon"
        assert peers[0]["address"] == "127.0.0.1"
        assert receiver.view()["received"] >= 1
    finally:
        await sender.stop()
        await receiver.stop()
    assert receiver.listening is False


# ---------------------------------------------------------------------------
# seed HTTP dopo la scansione LAN
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_absorb_scan_unisce_peer_meshai():
    port = free_port()
    snapshot = _snapshot("nodo-scan", role="node")
    server = await start_json_server(
        "127.0.0.1", port, {"/node/availability": {"ok": True, "availability": snapshot}}
    )
    mesh = AvailabilityMesh(
        role="hub",
        node_id="hub-self",
        snapshot_provider=lambda: _snapshot("hub-self", role="hub"),
        port=_free_udp_port(),
        broadcast_targets=[],
    )
    try:
        seeded = await mesh.absorb_scan(
            [
                {
                    "ip": "127.0.0.1",
                    "reachable": True,
                    "meshai": {"role": "node", "roles": ["node"], "version": "0.1.2"},
                    "open_ports": [port],
                }
            ],
            node_port=port,
            control_port=free_port(),
        )
    finally:
        server.close()
        await server.wait_closed()
    assert seeded == 1
    peers = mesh.peers()
    assert peers[0]["node_id"] == "nodo-scan"
    assert peers[0]["source"] == "probe"
    assert peers[0]["cpu"]["cores"] == 4


@pytest.mark.asyncio
async def test_absorb_scan_seed_senza_endpoint():
    """Se l'endpoint non risponde, resta la presenza osservata dalla scansione."""
    mesh = AvailabilityMesh(
        role="hub",
        node_id="hub-self",
        snapshot_provider=lambda: _snapshot("hub-self", role="hub"),
        port=_free_udp_port(),
        broadcast_targets=[],
    )
    seeded = await mesh.absorb_scan(
        [
            {
                "ip": "127.0.0.1",
                "reachable": True,
                "hostname": "nodo-x",
                "latency_ms": 3.2,
                "meshai": {"role": "hub", "roles": ["hub"], "node_id": "hub-remoto"},
                "open_ports": [free_port()],
            }
        ],
        node_port=free_port(),
        control_port=free_port(),
    )
    assert seeded == 1
    peer = mesh.peers()[0]
    assert peer["node_id"] == "hub-remoto"
    assert peer["source"] == "scan"
    assert peer["cpu"] is None


def test_default_broadcast_targets():
    targets = default_broadcast_targets(
        8792,
        networks=[
            {"cidr": "192.168.1.0/24"},
            {"cidr": "10.0.0.0/30"},
        ],
    )
    addresses = [address for address, _port in targets]
    assert "255.255.255.255" in addresses
    assert "192.168.1.255" in addresses
    assert "10.0.0.3" in addresses
    assert all(port == 8792 for _address, port in targets)


# ---------------------------------------------------------------------------
# configurazione
# ---------------------------------------------------------------------------
def test_config_availability_default_e_vincoli():
    section = NetworkSection()
    assert section.availability is True
    assert section.availability_port == 8792
    assert section.availability_interval_s == 5
    assert section.availability_ttl_s == 20
    with pytest.raises(ValueError):
        NetworkSection(availability_interval_s=10, availability_ttl_s=15)
    with pytest.raises(ValueError):
        NetworkSection(availability_port=70000)
    with pytest.raises(ValueError):
        NetworkSection(availability_interval_s=0)
    # con la rete spenta il TTL non viene controllato
    assert NetworkSection(
        availability=False, availability_interval_s=30, availability_ttl_s=10
    ).availability is False
