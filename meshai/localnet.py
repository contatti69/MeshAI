"""Riconoscimento dei collegamenti **locali** (stesso PC o stessa LAN).

Regola di fiducia del progetto:

* **loopback** (127.0.0.1) = nodo sullo stesso PC dell'hub: e' locale;
* **stessa /24** di un indirizzo dell'hub = nodo nella LAN privata: e' locale;
* reti elencate in ``pairing.extra_local_cidrs`` = locali per scelta esplicita;
* qualunque altro indirizzo (Internet, Tailscale/VPN, altra LAN) e' **remoto**
  e richiede il codice a 8 cifre con conferma del proprietario.

Il controllo serve solo a decidere *quale procedura di autenticazione* usare:
non e' un permesso di accesso. Un nodo locale riceve comunque una PSK propria e
puo' essere revocato in qualsiasi momento.
"""

from __future__ import annotations

import ipaddress
from typing import Iterable

#: prefisso loopback IPv4
LOOPBACK_NETWORK = ipaddress.ip_network("127.0.0.0/8")
#: ampiezza della rete considerata "locale" attorno all'IP dell'hub
LAN_PREFIX = 24


def parse_ipv4(value: object) -> ipaddress.IPv4Address | None:
    """Converte host/IP in `IPv4Address`; `None` se non e' un IPv4 valido."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    return parsed if parsed.version == 4 else None


def same_lan(candidate: object, hub_address: object) -> bool:
    """`True` se `candidate` sta nella stessa /24 dell'IP dell'hub."""
    ip = parse_ipv4(candidate)
    local = parse_ipv4(hub_address)
    if ip is None or local is None:
        return False
    if ip.is_loopback or local.is_loopback:
        return False
    try:
        network = ipaddress.ip_network(f"{local}/{LAN_PREFIX}", strict=False)
    except ValueError:  # pragma: no cover - IP sempre valido qui
        return False
    return ip in network


def is_local_address(
    host: object,
    *,
    local_addresses: Iterable[object] = (),
    extra_cidrs: Iterable[object] = (),
) -> bool:
    """Decide se un collegamento proviene da un contesto **locale/fidato**.

    * loopback -> sempre locale (stesso PC);
    * una rete di ``extra_cidrs`` -> locale (opt-in esplicito del proprietario);
    * stessa /24 di uno di ``local_addresses`` -> locale (LAN privata).
    """
    ip = parse_ipv4(host)
    if ip is None:
        return False
    if ip.is_loopback:
        return True
    for item in extra_cidrs:
        try:
            network = ipaddress.ip_network(str(item).strip(), strict=False)
        except ValueError:
            continue
        if network.version == 4 and ip in network:
            return True
    for local in local_addresses:
        if same_lan(ip, local):
            return True
    return False


def hub_local_addresses(binds: dict[str, str]) -> list[str]:
    """Indirizzi con cui l'hub si presenta sulla macchina/LAN (senza duplicati)."""
    from .platform import private_ip

    candidates = [
        (binds or {}).get("control_host"),
        (binds or {}).get("node_host"),
        private_ip(),
    ]
    result: list[str] = []
    for value in candidates:
        text = str(value or "").strip()
        if not text or text in {"0.0.0.0", "::", ":::"}:
            continue
        if text not in result:
            result.append(text)
    return result


def hub_control_url(binds: dict[str, str], control_port: int) -> str:
    """URL del control plane su cui i nodi della LAN chiamano l'hub."""
    from .platform import private_ip

    host = str((binds or {}).get("control_host") or "").strip()
    if not host or host in {"0.0.0.0", "::", ":::"}:
        host = private_ip()
    return f"http://{host}:{int(control_port)}"
