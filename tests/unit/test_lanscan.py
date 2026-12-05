"""Test della scansione LAN: parsing, sottoreti, sonde e ordinamento."""

from __future__ import annotations

import socket

import pytest

from meshai import lanscan
from meshai.lanscan import (
    hosts_in_cidr,
    local_networks,
    normalize_cidr,
    parse_arp_table,
    parse_ping_latency,
    ping_args,
    scan_network,
    sort_hosts,
)
from tests.support import free_port, start_json_server

NODE_HEALTH = {
    "app": "MeshAI",
    "role": "node",
    "version": "0.1.2",
    "protocol": 1,
    "node_id": "nodo-test",
    "paired": True,
    "approved": True,
    "engine": {"id": "llamacpp"},
    "uptime_s": 42.0,
}
HUB_HEALTH = {
    "ok": True,
    "app": "MeshAI",
    "role": "hub",
    "protocol": 1,
    "version": "0.1.2",
}


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------
def test_parse_ping_latency():
    assert parse_ping_latency("Risposta da 192.168.1.1: tempo<1ms TTL=64") == 0.5
    assert parse_ping_latency("Reply from 10.0.0.1: time=3ms TTL=64") == 3.0
    assert parse_ping_latency("Antwort von 10.0.0.2: Zeit=2,5 ms TTL=64") == 2.5
    assert parse_ping_latency("Reply from 10.0.0.3: time=12ms") == 12.0
    assert parse_ping_latency("Destination host unreachable") is None
    assert parse_ping_latency("") is None


def test_parse_arp_table_tre_formati():
    windows = "  192.168.1.1           aa-bb-cc-dd-ee-ff     dynamic"
    linux = "192.168.1.2 dev wlan0 lladdr 00:11:22:33:44:55 REACHABLE"
    macos = "? (192.168.1.3) at 66:77:88:99:aa:bb on en0 ifscope [ethernet]"
    assert parse_arp_table(windows) == {"192.168.1.1": "aa:bb:cc:dd:ee:ff"}
    assert parse_arp_table(linux) == {"192.168.1.2": "00:11:22:33:44:55"}
    assert parse_arp_table(macos) == {"192.168.1.3": "66:77:88:99:aa:bb"}
    # broadcast e multicast non sono dispositivi
    table = parse_arp_table(
        "192.168.1.255 ff-ff-ff-ff-ff-ff static\n224.0.0.22 01-00-5e-00-00-16 static"
    )
    assert table == {}


def test_ping_args_per_piattaforma(monkeypatch):
    monkeypatch.setattr(lanscan, "is_windows", lambda: True)
    assert ping_args("10.0.0.1", 500) == ["ping", "-n", "1", "-w", "500", "10.0.0.1"]
    monkeypatch.setattr(lanscan, "is_windows", lambda: False)
    monkeypatch.setattr(lanscan.sys, "platform", "linux")
    assert ping_args("10.0.0.1", 1500) == ["ping", "-c", "1", "-W", "2", "10.0.0.1"]
    monkeypatch.setattr(lanscan.sys, "platform", "darwin")
    assert ping_args("10.0.0.1", 800) == ["ping", "-c", "1", "-W", "800", "10.0.0.1"]


# ---------------------------------------------------------------------------
# sottoreti
# ---------------------------------------------------------------------------
def test_normalize_cidr():
    assert normalize_cidr("192.168.1.10/24") == "192.168.1.0/24"
    with pytest.raises(ValueError):
        normalize_cidr("non-un-cidr")
    with pytest.raises(ValueError):
        normalize_cidr("fd00::/64")


def test_hosts_in_cidr():
    hosts, truncated = hosts_in_cidr("192.168.1.0/24")
    assert len(hosts) == 254 and not truncated
    assert hosts[0] == "192.168.1.1" and hosts[-1] == "192.168.1.254"
    assert hosts_in_cidr("192.168.1.0/30") == (["192.168.1.1", "192.168.1.2"], False)
    assert hosts_in_cidr("10.1.2.3/32") == (["10.1.2.3"], False)
    hosts, truncated = hosts_in_cidr("10.0.0.0/8", max_hosts=10)
    assert len(hosts) == 10 and truncated


def test_local_networks_filtra_interfacce(monkeypatch):
    import psutil

    class Addr:
        def __init__(self, address: str, netmask: str) -> None:
            self.family = socket.AF_INET
            self.address = address
            self.netmask = netmask

    class Stat:
        def __init__(self, isup: bool) -> None:
            self.isup = isup

    monkeypatch.setattr(
        psutil,
        "net_if_addrs",
        lambda: {
            "Loopback Pseudo-Interface 1": [Addr("127.0.0.1", "255.0.0.0")],
            "Ethernet": [Addr("192.168.1.10", "255.255.255.0")],
            "Wi-Fi pubblica": [Addr("8.8.8.8", "255.255.255.0")],
            "Tailscale": [Addr("100.100.1.2", "255.255.255.255")],
            "Link": [Addr("169.254.1.2", "255.255.0.0")],
            "Spenta": [Addr("192.168.50.2", "255.255.255.0")],
        },
    )
    monkeypatch.setattr(
        psutil,
        "net_if_stats",
        lambda: {"Spenta": Stat(isup=False)},  # le altre interfacce sono su
    )
    monkeypatch.setattr(lanscan, "primary_ipv4", lambda: "192.168.1.10")

    networks = local_networks()
    cidrs = {item["cidr"] for item in networks}
    assert "192.168.1.0/24" in cidrs
    assert "100.100.1.2/32" in cidrs
    assert "192.168.50.0/24" not in cidrs  # interfaccia spenta
    assert not any(cidr.startswith(("127.", "169.254.", "8.8.8.")) for cidr in cidrs)
    primary = [item for item in networks if item["primary"]]
    assert primary and primary[0]["cidr"] == "192.168.1.0/24"


# ---------------------------------------------------------------------------
# ordinamento: velocita' decrescente = latenza crescente
# ---------------------------------------------------------------------------
def test_sort_hosts_velocita_decrescente():
    hosts = [
        {"ip": "10.0.0.9", "reachable": False, "latency_ms": None},
        {"ip": "10.0.0.4", "reachable": True, "latency_ms": None},
        {"ip": "10.0.0.2", "reachable": True, "latency_ms": 5.0},
        {"ip": "10.0.0.3", "reachable": True, "latency_ms": 1.25},
    ]
    sort_hosts(hosts)
    assert [(host["ip"], host["latency_ms"]) for host in hosts] == [
        ("10.0.0.3", 1.25),
        ("10.0.0.2", 5.0),
        ("10.0.0.4", None),
        ("10.0.0.9", None),
    ]


# ---------------------------------------------------------------------------
# scansione end-to-end contro server locali finti
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_scansione_riconosce_nodo_meshai():
    node_port = free_port()
    control_port = free_port()
    server = await start_json_server("127.0.0.1", node_port, {"/node/health": NODE_HEALTH})
    try:
        result = await scan_network(
            cidrs=["127.0.0.1/32"],
            node_port=node_port,
            control_port=control_port,
            timeout_ms=500,
            icmp=False,
            resolve_names=False,
        )
    finally:
        server.close()
        await server.wait_closed()

    assert result["summary"]["hosts_total"] == 1
    assert result["summary"]["reachable"] == 1
    assert result["summary"]["meshai_active"] == 1
    host = result["hosts"][0]
    assert host["ip"] == "127.0.0.1"
    assert host["reachable"] is True
    assert host["probe"] == "tcp"
    assert host["open_ports"] == [node_port]
    assert host["latency_ms"] is not None and host["latency_ms"] >= 0
    assert host["meshai"]["role"] == "node"
    assert host["meshai"]["active"] is True
    assert host["meshai"]["node_id"] == "nodo-test"
    assert host["is_self"] is True
    assert result["networks"][0]["cidr"] == "127.0.0.1/32"
    assert "scanned_at" in result


@pytest.mark.asyncio
async def test_scansione_hub_e_nodo_stesso_host():
    node_port = free_port()
    control_port = free_port()
    node_server = await start_json_server(
        "127.0.0.1", node_port, {"/node/health": NODE_HEALTH}
    )
    hub_server = await start_json_server(
        "127.0.0.1", control_port, {"/cp/health": HUB_HEALTH}
    )
    try:
        result = await scan_network(
            cidrs=["127.0.0.1/32"],
            node_port=node_port,
            control_port=control_port,
            timeout_ms=500,
            icmp=False,
            resolve_names=False,
        )
    finally:
        node_server.close()
        hub_server.close()
        await node_server.wait_closed()
        await hub_server.wait_closed()

    host = result["hosts"][0]
    assert sorted(host["open_ports"]) == sorted([node_port, control_port])
    assert sorted(host["meshai"]["roles"]) == ["hub", "node"]
    # il ruolo primario e' hub quando sull'host gira anche il control plane
    assert host["meshai"]["role"] == "hub"


@pytest.mark.asyncio
async def test_scansione_host_irraggiungibile():
    result = await scan_network(
        cidrs=["192.0.2.1/32"],
        timeout_ms=50,
        icmp=False,
        resolve_names=False,
        node_port=free_port(),
        control_port=free_port(),
    )
    assert result["summary"]["hosts_total"] == 1
    assert result["summary"]["reachable"] == 0
    host = result["hosts"][0]
    assert host["reachable"] is False
    assert host["latency_ms"] is None
    assert host["meshai"] is None


@pytest.mark.asyncio
async def test_scansione_cidr_non_valido():
    with pytest.raises(ValueError):
        await scan_network(cidrs=["non-un-cidr"], icmp=False)
