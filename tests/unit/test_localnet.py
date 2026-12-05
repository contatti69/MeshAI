"""Test del riconoscimento dei collegamenti locali (stesso PC / stessa LAN)."""

from __future__ import annotations

from meshai.localnet import (
    hub_control_url,
    hub_local_addresses,
    is_local_address,
    parse_ipv4,
    same_lan,
)


def test_parse_ipv4_accetta_solo_ipv4():
    assert str(parse_ipv4("192.168.1.10")) == "192.168.1.10"
    assert parse_ipv4("::1") is None
    assert parse_ipv4("localhost") is None
    assert parse_ipv4("") is None
    assert parse_ipv4(None) is None


def test_loopback_e_locale():
    assert is_local_address("127.0.0.1")
    assert is_local_address("127.0.5.4")
    assert is_local_address("127.0.0.1", local_addresses=[])


def test_stessa_lan_e_locale():
    hub = ["192.168.1.74"]
    assert is_local_address("192.168.1.55", local_addresses=hub)
    assert not is_local_address("192.168.2.55", local_addresses=hub)
    assert not is_local_address("10.0.0.5", local_addresses=hub)


def test_remoto_non_e_locale():
    hub = ["192.168.1.74"]
    assert not is_local_address("100.98.87.29", local_addresses=hub)  # tailnet
    assert not is_local_address("8.8.8.8", local_addresses=hub)
    assert not is_local_address("", local_addresses=hub)
    assert not is_local_address("non-un-ip", local_addresses=hub)


def test_cidr_fidati_espliciti():
    hub = ["192.168.1.74"]
    assert is_local_address(
        "100.98.87.29", local_addresses=hub, extra_cidrs=["100.64.0.0/10"]
    )
    assert is_local_address(
        "10.20.30.40", local_addresses=hub, extra_cidrs=["10.0.0.0/8"]
    )
    assert not is_local_address(
        "172.16.5.5", local_addresses=hub, extra_cidrs=["10.0.0.0/8"]
    )


def test_same_lan():
    assert same_lan("192.168.1.2", "192.168.1.74")
    assert not same_lan("192.168.1.2", "127.0.0.1")
    assert not same_lan("127.0.0.1", "127.0.0.1")


def test_hub_local_addresses_e_url():
    binds = {"control_host": "0.0.0.0", "node_host": "192.168.1.74"}
    values = hub_local_addresses(binds)
    assert "192.168.1.74" in values
    assert "0.0.0.0" not in values
    url = hub_control_url({"control_host": "0.0.0.0"}, 8789)
    assert url.startswith("http://")
    assert url.endswith(":8789")
    assert "0.0.0.0" not in url
