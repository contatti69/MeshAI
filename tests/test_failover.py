"""Test del failover hub (logica pura, nessuna rete). Esegui: pytest tests/test_failover.py"""

from __future__ import annotations

from meshai import failover as fo


def _entry(node_id: str, priority: int, state: str, url: str | None = None) -> dict:
    return {
        "node_id": node_id,
        "priority": priority,
        "state": state,
        "enabled": True,
        "url": url or f"http://{node_id}:8789",
        "promoted_at": None,
    }


def test_hub_entry_legacy_announcement_is_primary():
    peer = {"role": "hub", "node_id": "hub-vecchio", "address": "192.168.1.55", "http_ports": {"control": 8789}}
    entry = fo.hub_entry(peer, legacy_priority=200)
    assert entry is not None
    assert entry["priority"] == 200
    assert entry["state"] == fo.PRIMARY
    assert entry["url"] == "http://192.168.1.55:8789"
    assert fo.hub_entry({"role": "node", "node_id": "x"}) is None


def test_ranking_priority_then_node_id():
    low = _entry("zzz", 100, fo.PRIMARY)
    high = _entry("aaa", 150, fo.PRIMARY)
    assert fo.pick_primary([low, high])["node_id"] == "aaa"
    tie = _entry("a", 100, fo.PRIMARY)
    tie2 = _entry("b", 100, fo.PRIMARY)
    assert fo.pick_primary([tie2, tie])["node_id"] == "a"
    # uno standby non e' mai il primary eletto
    assert fo.pick_primary([_entry("s", 900, fo.STANDBY)]) is None


def test_single_hub_becomes_primary_after_startup_grace():
    election = fo.HubElection(node_id="me", priority=100, startup_grace_s=5.0)
    assert election.state == fo.STANDBY
    election.observe([], now=0.0)
    assert election.state == fo.STANDBY
    decision = election.observe([], now=6.0)
    assert decision["changed"] is True
    assert election.state == fo.PRIMARY
    assert election.promotions == 1


def test_standby_takes_over_only_after_absent_s():
    better = _entry("pc", 200, fo.PRIMARY)
    election = fo.HubElection(node_id="vm", priority=100, absent_s=15.0, startup_grace_s=5.0)
    # il primary e' vivo: resto in riserva a lungo
    for moment in (0.0, 10.0, 30.0, 60.0):
        election.observe([better], now=moment)
        assert election.state == fo.STANDBY
    # il primary sparisce: 14 s non bastano, 16 s si'
    election.observe([], now=70.0)
    election.observe([], now=84.0)
    assert election.state == fo.STANDBY
    election.observe([], now=86.0)
    assert election.state == fo.PRIMARY


def test_primary_hands_back_only_after_stable_s():
    better = _entry("pc", 200, fo.PRIMARY)
    election = fo.HubElection(
        node_id="vm", priority=100, absent_s=15.0, stable_s=15.0, startup_grace_s=5.0
    )
    election.observe([], now=0.0)
    election.observe([], now=6.0)
    assert election.state == fo.PRIMARY
    # il primary torna: cede il ruolo solo dopo stable_s
    election.observe([better], now=20.0)
    assert election.state == fo.PRIMARY
    election.observe([better], now=34.0)
    assert election.state == fo.PRIMARY
    election.observe([better], now=36.0)
    assert election.state == fo.STANDBY
    assert election.demotions == 1


def test_primary_keeps_role_if_better_hub_is_unstable():
    better = _entry("pc", 200, fo.PRIMARY)
    election = fo.HubElection(node_id="vm", priority=100, stable_s=15.0, startup_grace_s=5.0)
    election.observe([], now=0.0)
    election.observe([], now=6.0)
    assert election.state == fo.PRIMARY
    election.observe([better], now=10.0)
    election.observe([], now=20.0)  # better sparito prima di stable_s
    election.observe([better], now=25.0)  # riappare: il conteggio riparte
    election.observe([better], now=30.0)
    assert election.state == fo.PRIMARY


def test_disabled_or_announced_state_is_respected():
    election = fo.HubElection(node_id="me", priority=100)
    block = election.block()
    assert block["state"] in (fo.PRIMARY, fo.STANDBY)
    off = fo.HubElection(node_id="me", priority=100, enabled=False)
    assert off.block()["state"] == fo.PRIMARY


def test_node_switch_on_failover_and_handback():
    pc = _entry("pc", 200, fo.PRIMARY, url="http://192.168.1.55:8789")
    vm = _entry("vm", 100, fo.PRIMARY, url="http://192.168.1.76:8789")
    vm_standby = dict(vm, state=fo.STANDBY)
    # hub sparito: si va sul primary diverso da quello attuale
    assert fo.node_wants_switch([vm], "http://192.168.1.55:8789", handback=False) == vm["url"]
    # hub attuale dato per sparito ma ancora annunciato: si va su un ALTRO hub
    assert fo.node_wants_switch([pc, vm], pc["url"], handback=False) == vm["url"]
    # nessun altro hub attivo: si resta (e si riprova piu' tardi)
    assert fo.node_wants_switch([pc], pc["url"], handback=False) is None
    # hub attuale vivo ma scavalcato, il primary migliore e' tornato: si rientra
    assert (
        fo.node_wants_switch([pc, vm_standby], vm["url"], handback=True) == pc["url"]
    )
    # rientro disattivato: si resta
    assert (
        fo.node_wants_switch([pc, vm_standby], vm["url"], handback=True, switch_back=False)
        is None
    )
    # hub attuale primary ma scavalcato da uno migliore: si passa al migliore
    assert fo.node_wants_switch([pc, vm], vm["url"], handback=True) == pc["url"]
    # hub attuale gia' il migliore: nessun cambio (niente lampeggi)
    assert fo.node_wants_switch([pc, vm], pc["url"], handback=True) is None
