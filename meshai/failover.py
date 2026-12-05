"""Failover dell'hub MeshAI: un hub **attivo** e gli altri in **standby**.

Regola di semplicita' (nessuna elezione a maggioranza, nessun consenso): ogni
hub della LAN vede gli altri annunci sulla rete di disponibilita' (beacon UDP /
probe HTTP) e calcola **la stessa classifica** in modo deterministico:

1. vince la `priority` piu' alta (config `[failover] priority`);
2. a parita' di priorita' vince il `node_id` piu' piccolo (ordine alfabetico).

Da qui due soli stati:

* **primary** — hub attivo: riceve i nodi, serve la GUI e il control plane;
* **standby** — hub acceso e pronto: non accetta nuovi nodi, ma resta in ascolto
  e subentra se il primary sparisce.

Isteresi (per non far lampeggiare il ruolo quando la rete e' instabile):

* il primary **cede** il ruolo solo se un hub migliore e' vivo da `stable_s`;
* lo standby **subentra** solo se nessun hub migliore e' vivo da `absent_s`
  (al primo avvio basta `startup_grace_s`: in una LAN con un solo hub non si
  aspetta il timeout per essere operativi).

Compatibilita': un hub che non annuncia il blocco `failover` (versione
precedente) viene considerato **primary con priorita' "legacy"** — quindi resta
l'hub attivo finche' e' vivo, e non viene mai scavalcato da uno standby.

Il modulo e' puro (nessun I/O): la parte di rete sta in `hub.py` (annuncio) e
`node_agent.py` (il nodo che cambia hub).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Iterable

PRIMARY = "primary"
STANDBY = "standby"
STATES = (PRIMARY, STANDBY)

#: priorita'/stato di un hub che non annuncia il blocco `failover`
LEGACY_PRIORITY = 200
LEGACY_STATE = PRIMARY
#: attesa massima (s) per l'osservazione di un hub migliore prima del subentro
DEFAULT_ABSENT_S = 15.0
#: un hub migliore deve restare vivo cosi' a lungo per far cedere il primary
DEFAULT_STABLE_S = 15.0
#: prima attivazione senza altri hub in LAN: non si aspetta `absent_s`,
#: ma si lascia il tempo ai beacon della LAN (intervallo 5 s) di arrivare
DEFAULT_STARTUP_GRACE_S = 12.0
#: dopo quanto un nodo considera "sparito" il suo hub (heartbeat falliti)
DEFAULT_NODE_SWITCH_S = 20.0


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def hub_entry(
    snapshot: Any,
    *,
    legacy_priority: int = LEGACY_PRIORITY,
    legacy_state: str = LEGACY_STATE,
) -> dict[str, Any] | None:
    """Osservazione di un hub ricavata dal suo annuncio di disponibilita'.

    `None` se l'annuncio non e' di un hub. Il blocco `failover` e' facoltativo:
    chi non lo pubblica (versione precedente) vale `legacy_priority` e
    `legacy_state`, cioe' resta l'hub attivo.
    """
    if not isinstance(snapshot, dict):
        return None
    if str(snapshot.get("role") or "") != "hub":
        return None
    node_id = str(snapshot.get("node_id") or "").strip()
    if not node_id:
        return None
    block = snapshot.get("failover")
    block = block if isinstance(block, dict) else {}
    state = str(block.get("state") or legacy_state)
    if state not in STATES:
        state = legacy_state
    from .availability import hub_url_from_snapshot

    return {
        "node_id": node_id,
        "priority": _as_int(block.get("priority"), legacy_priority) if block else legacy_priority,
        "state": state,
        "enabled": bool(block.get("enabled", True)) if block else True,
        "url": hub_url_from_snapshot(snapshot),
        "promoted_at": block.get("promoted_at"),
        "name": snapshot.get("name"),
    }


def same_hub(left: Any, right: Any) -> bool:
    """`True` se i due URL indicano lo stesso control plane (host:porta)."""
    def key(value: Any) -> str:
        text = str(value or "").strip().lower().rstrip("/")
        for prefix in ("http://", "https://"):
            if text.startswith(prefix):
                text = text[len(prefix) :]
        return text.split("/", 1)[0]

    a, b = key(left), key(right)
    return bool(a) and a == b


def better(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """`True` se `left` ha la precedenza su `right` nella classifica degli hub."""
    lp, rp = _as_int(left.get("priority"), 0), _as_int(right.get("priority"), 0)
    if lp != rp:
        return lp > rp
    return str(left.get("node_id") or "") < str(right.get("node_id") or "")


def pick_primary(entries: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Miglior hub *attivo* (stato primary) fra le osservazioni."""
    best: dict[str, Any] | None = None
    for entry in entries:
        if entry is None or not entry.get("enabled", True):
            continue
        if entry.get("state") != PRIMARY:
            continue
        if best is None or better(entry, best):
            best = entry
    return best


def pick_leader(entries: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Miglior hub in assoluto (anche standby): serve al nodo per la classifica."""
    best: dict[str, Any] | None = None
    for entry in entries:
        if entry is None or not entry.get("enabled", True):
            continue
        if best is None or better(entry, best):
            best = entry
    return best


@dataclass
class HubElection:
    """Stato del ruolo di **questo** hub, aggiornato con le osservazioni LAN."""

    node_id: str
    priority: int = 100
    enabled: bool = True
    absent_s: float = DEFAULT_ABSENT_S
    stable_s: float = DEFAULT_STABLE_S
    startup_grace_s: float = DEFAULT_STARTUP_GRACE_S
    state: str = STANDBY
    since: float = field(default_factory=time.monotonic)
    promotions: int = 0
    demotions: int = 0
    #: ultima osservazione utile (per API/GUI)
    last_winner: str = ""
    last_observed: int = 0
    _better_since: float | None = None
    _missing_since: float | None = None
    _saw_better: bool = False

    def self_entry(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "priority": int(self.priority),
            "state": self.state,
            "enabled": True,
            "url": None,
        }

    def observe(
        self, entries: Iterable[dict[str, Any]] = (), *, now: float | None = None
    ) -> dict[str, Any]:
        """Aggiorna il ruolo; restituisce `{"state", "changed", "reason", "winner"}`."""
        moment = time.monotonic() if now is None else float(now)
        others = [
            entry
            for entry in entries
            if entry
            and entry.get("node_id") != self.node_id
            and entry.get("enabled", True)
        ]
        self.last_observed = len(others)
        ranked = pick_leader([*others, {**self.self_entry(), "node_id": self.node_id}])
        winner_id = str((ranked or {}).get("node_id") or self.node_id)
        self.last_winner = winner_id
        wins = winner_id == self.node_id
        before = self.state
        reason = ""

        if wins:
            self._better_since = None
            if self._missing_since is None:
                self._missing_since = moment
            waited = moment - self._missing_since
            threshold = self.startup_grace_s if not self._saw_better else self.absent_s
            if self.state != PRIMARY and self.enabled and waited >= threshold:
                self.state = PRIMARY
                self.promotions += 1
                reason = f"nessun hub migliore vivo da {waited:.0f}s"
                self._missing_since = moment
        else:
            self._missing_since = None
            self._saw_better = True
            if self._better_since is None:
                self._better_since = moment
            if (
                self.state == PRIMARY
                and self.enabled
                and moment - self._better_since >= self.stable_s
            ):
                self.state = STANDBY
                self.demotions += 1
                reason = f"hub migliore {winner_id} stabile da {moment - self._better_since:.0f}s"

        if self.state != before:
            self.since = moment
        return {
            "state": self.state,
            "changed": self.state != before,
            "reason": reason,
            "winner": winner_id,
        }

    def view(self) -> dict[str, Any]:
        """Vista leggibile (API, GUI, log)."""
        return {
            "enabled": bool(self.enabled),
            "node_id": self.node_id,
            "priority": int(self.priority),
            "state": self.state,
            "role": "hub attivo" if self.state == PRIMARY else "hub di riserva",
            "since_s": round(time.monotonic() - self.since, 1),
            "promotions": self.promotions,
            "demotions": self.demotions,
            "winner": self.last_winner,
            "peers": self.last_observed,
            "absent_s": self.absent_s,
            "stable_s": self.stable_s,
        }

    def block(self) -> dict[str, Any]:
        """Blocco `failover` pubblicato nell'annuncio di disponibilita'."""
        if not self.enabled:
            return {"enabled": False, "priority": int(self.priority), "state": PRIMARY}
        return {
            "enabled": True,
            "priority": int(self.priority),
            "state": self.state,
            "epoch": int(self.promotions),
            "since_s": round(time.monotonic() - self.since, 1),
        }


def from_config(config: Any, *, node_id: str) -> HubElection:
    """Costruisce l'elezione dalle impostazioni `[failover]` del file di config."""
    section = getattr(config, "failover", None)
    return HubElection(
        node_id=node_id,
        priority=_as_int(getattr(section, "priority", 100), 100),
        enabled=bool(getattr(section, "enabled", True)),
        absent_s=_as_float(getattr(section, "absent_s", DEFAULT_ABSENT_S), DEFAULT_ABSENT_S),
        stable_s=_as_float(getattr(section, "stable_s", DEFAULT_STABLE_S), DEFAULT_STABLE_S),
        startup_grace_s=_as_float(
            getattr(section, "startup_grace_s", DEFAULT_STARTUP_GRACE_S),
            DEFAULT_STARTUP_GRACE_S,
        ),
    )


def node_wants_switch(
    entries: Iterable[dict[str, Any]],
    current_url: str,
    *,
    handback: bool,
    switch_back: bool = True,
) -> str | None:
    """URL dell'hub su cui il nodo dovrebbe spostarsi, oppure `None`.

    * `handback=False` (hub attuale **sparito**): si va sul miglior hub attivo
      diverso da quello attuale;
    * `handback=True` (hub attuale vivo): si torna al primary migliore quando
      e' **strettamente migliore** dell'attuale (hub che ha ceduto il ruolo, o
      hub "storico" scavalcato da uno con priorita' piu' alta).
    """
    items = [entry for entry in entries if entry and entry.get("url")]
    if not items:
        return None
    current = next(
        (entry for entry in items if same_hub(entry.get("url"), current_url)), None
    )
    if not handback:
        # hub attuale dato per sparito: si sceglie fra gli ALTRI hub attivi,
        # anche se il suo annuncio e' ancora in tabella (control plane caduto)
        others = [entry for entry in items if not same_hub(entry.get("url"), current_url)]
        best = pick_primary(others)
        return str(best["url"]) if best is not None else None
    if not switch_back:
        return None
    best = pick_primary(items)
    if best is None or same_hub(best.get("url"), current_url):
        return None
    if current is None:
        # hub attuale non piu' annunciato: e' un failover, non un rientro
        return str(best["url"])
    if current.get("state") == PRIMARY and not better(best, current):
        return None
    return str(best["url"])
