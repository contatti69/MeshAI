"""Scansione della rete locale: host vivi, MeshAI attivo e latenza (cap. 8.2).

La scansione e' **solo locale**: enumera gli indirizzi IPv4 della sottorete
privata principale (o dei CIDR indicati), misura la latenza verso ogni host e
riconosce se MeshAI e' attivo leggendo gli endpoint pubblici `/node/health`
(nodo) e `/cp/health` (hub). Niente esce dalla LAN: nessun DNS esterno, nessuna
telemetria, nessun contatto con Internet (il client HTTP ignora le variabili
proxy dell'ambiente).

Come si misura la latenza, in ordine di preferenza:

1. **TCP** verso le porte MeshAI (`node_port`/`control_port`): l'handshake e'
   una misura reale di RTT e il rifiuto (`RST`) dimostra comunque che l'host e'
   vivo;
2. **ICMP** con il `ping` di sistema solo per gli host che non hanno dato
   evidenza TCP (firewall che scarta i pacchetti o host senza MeshAI).

Ordinamento: **velocita' decrescente** = latenza crescente (`latency_ms`), gli
host non raggiungibili restano in fondo. Il risultato e' sempre una misura, mai
un dato inventato (RT5): cio' che non si riesce a leggere resta `None`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import sys
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from .logging_setup import get_logger
from .platform import is_windows, run_command

logger = get_logger("meshai.lanscan")

#: indirizzi scansionati per rete quando il chiamante non impone un limite
MAX_HOSTS_DEFAULT = 1024
#: tetto assoluto per richiesta (evita scansioni enormi per errore)
MAX_HOSTS_HARD = 8192
#: timeout di default del connect TCP (ms)
DEFAULT_TIMEOUT_MS = 350
#: richieste TCP concorrenti
DEFAULT_CONCURRENCY = 128
#: attesa massima del `ping` di sistema (ms)
PING_TIMEOUT_MS = 800
#: timeout della risoluzione inversa del nome host (s)
NAME_LOOKUP_TIMEOUT_S = 0.6
#: prefisso comune delle risposte JSON di MeshAI
MESH_APP = "MeshAI"
#: reti private incluse quando si scoprono le sottoreti da sole
#: (RFC1918 + CGNAT/Tailscale: mai indirizzi pubblici)
PRIVATE_RANGES = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")

_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_MAC_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b")
_PING_LATENCY_RE = re.compile(
    r"(?:time|tempo|zeit|temps|tiempo|hora)\s*([=<])\s*([0-9]+(?:[.,][0-9]+)?)\s*ms",
    re.IGNORECASE,
)
_PING_LATENCY_FALLBACK_RE = re.compile(
    r"([=<])\s*([0-9]+(?:[.,][0-9]+)?)\s*ms", re.IGNORECASE
)
#: MAC che non identificano un dispositivo (broadcast e multicast IPv4)
_UNUSABLE_MACS = frozenset({"ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"})


# ---------------------------------------------------------------------------
# parsing puro (testabile senza rete)
# ---------------------------------------------------------------------------
def parse_ping_latency(output: str) -> float | None:
    """Estrae la latenza in ms dall'output di `ping` (italiano o inglese).

    Gestisce sia `time=3ms` sia `Tempo<1ms` (in quel caso la latenza reale e'
    sotto il millisecondo e viene riportata come 0.5 ms). `None` se assente.
    """
    text = output or ""
    for pattern in (_PING_LATENCY_RE, _PING_LATENCY_FALLBACK_RE):
        match = pattern.search(text)
        if not match:
            continue
        separator, raw_value = match.group(1), match.group(2).replace(",", ".")
        try:
            value = float(raw_value)
        except ValueError:  # pragma: no cover - regex gia' numerica
            continue
        if separator == "<":
            return round(max(value, 1.0) / 2.0, 2)
        return round(value, 2)
    return None


def _unusable_ip(ip: str) -> bool:
    """Indirizzi che non rappresentano un host (broadcast, multicast, 0.0.0.0)."""
    if ip.startswith(("0.", "255.", "224.", "239.")):
        return True
    return ip == "127.0.0.1"


def parse_arp_table(output: str) -> dict[str, str]:
    """Mappa `IP -> MAC` dall'output di `arp -a`, `arp -an` o `ip neigh show`."""
    table: dict[str, str] = {}
    for line in (output or "").splitlines():
        ip_match = _IPV4_RE.search(line)
        mac_match = _MAC_RE.search(line)
        if not ip_match or not mac_match:
            continue
        ip = ip_match.group(0)
        mac = mac_match.group(0).replace("-", ":").lower()
        if _unusable_ip(ip) or mac in _UNUSABLE_MACS or mac.startswith("01:00:5e:"):
            continue
        table[ip] = mac
    return table


def ping_args(ip: str, timeout_ms: int = PING_TIMEOUT_MS) -> list[str]:
    """Argomenti di `ping` per un singolo pacchetto, per piattaforma."""
    timeout_ms = max(100, int(timeout_ms))
    if is_windows():
        return ["ping", "-n", "1", "-w", str(timeout_ms), ip]
    if sys.platform == "darwin":
        return ["ping", "-c", "1", "-W", str(timeout_ms), ip]
    return ["ping", "-c", "1", "-W", str(max(1, round(timeout_ms / 1000))), ip]


def sort_hosts(hosts: list[dict[str, Any]]) -> None:
    """Ordina in place per velocita' decrescente (= latenza crescente).

    Prima gli host raggiungibili con latenza misurata, poi quelli raggiungibili
    senza misura, infine i non raggiungibili; a parita' di latenza l'IP decide
    (ordine stabile per la GUI).
    """
    hosts.sort(
        key=lambda host: (
            0 if host.get("reachable") else 1,
            0 if host.get("latency_ms") is not None else 1,
            host.get("latency_ms") if host.get("latency_ms") is not None else float("inf"),
            str(host.get("ip") or ""),
        )
    )


# ---------------------------------------------------------------------------
# sottoreti e indirizzi
# ---------------------------------------------------------------------------
def normalize_cidr(cidr: str) -> str:
    """Normalizza un CIDR IPv4; `ValueError` se non e' valido."""
    try:
        network = ipaddress.ip_network(str(cidr).strip(), strict=False)
    except ValueError as exc:
        raise ValueError(f"CIDR non valido: {cidr!r}") from exc
    if network.version != 4:
        raise ValueError(f"solo IPv4: {cidr!r}")
    return str(network)


def hosts_in_cidr(cidr: str, max_hosts: int = MAX_HOSTS_DEFAULT) -> tuple[list[str], bool]:
    """Indirizzi host di un CIDR (rete/broadcast esclusi), troncati a `max_hosts`."""
    network = ipaddress.ip_network(normalize_cidr(cidr), strict=False)
    limit = max(1, min(int(max_hosts), MAX_HOSTS_HARD))
    hosts: list[str] = []
    truncated = False
    for address in network.hosts():
        if len(hosts) >= limit:
            truncated = True
            break
        hosts.append(str(address))
    return hosts, truncated


def _is_private_ipv4(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:  # pragma: no cover - difensivo
        return False
    return any(address in ipaddress.ip_network(cidr) for cidr in PRIVATE_RANGES)


def primary_ipv4() -> str | None:
    """IPv4 dell'interfaccia usata per la LAN principale.

    Il `connect` UDP verso un indirizzo TEST-NET-1 (`192.0.2.0/24`, riservato
    alla documentazione) serve solo al sistema per scegliere l'interfaccia di
    uscita: **nessun pacchetto viene inviato**. `None` se non c'e' una rotta.
    """
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("192.0.2.1", 9))
        address = str(sock.getsockname()[0])
        if address and not address.startswith("127."):
            return address
    except OSError:
        return None
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:  # pragma: no cover - difensivo
                pass
    return None


def local_networks(max_hosts: int = MAX_HOSTS_DEFAULT) -> list[dict[str, Any]]:
    """Sottoreti IPv4 private delle interfacce attive.

    Esclude loopback, link-local (`169.254.0.0/16`), interfacce spente e
    indirizzi pubblici. `primary` indica la sottorete dell'interfaccia usata per
    la LAN principale (quella scansionata quando non si indica un CIDR). Se
    psutil non e' disponibile ritorna una lista vuota.
    """
    try:
        import psutil

        addresses = psutil.net_if_addrs()
        try:
            stats = psutil.net_if_stats()
        except Exception:  # pragma: no cover - difensivo
            stats = {}
    except Exception:  # pragma: no cover - psutil e' una dipendenza obbligatoria
        return []

    primary_ip = primary_ipv4()
    networks: dict[str, dict[str, Any]] = {}
    for iface, entries in addresses.items():
        lowered = iface.lower()
        if lowered.startswith(("loopback", "lo")):
            continue
        stat = stats.get(iface) if hasattr(stats, "get") else None
        if stat is not None and getattr(stat, "isup", True) is False:
            continue
        for entry in entries:
            if getattr(entry, "family", None) != socket.AF_INET:
                continue
            ip = str(getattr(entry, "address", "") or "")
            netmask = str(getattr(entry, "netmask", "") or "")
            if not ip or not netmask:
                continue
            if ip.startswith(("127.", "169.254.")) or not _is_private_ipv4(ip):
                continue
            try:
                network = ipaddress.ip_network(f"{ip}/{netmask}", strict=False)
            except ValueError:  # pragma: no cover - maschera anomala
                continue
            cidr = str(network)
            if cidr in networks:
                networks[cidr]["primary"] = networks[cidr]["primary"] or ip == primary_ip
                continue
            total = (
                network.num_addresses - 2
                if network.prefixlen <= 30
                else network.num_addresses
            )
            networks[cidr] = {
                "cidr": cidr,
                "iface": iface,
                "ipv4": ip,
                "netmask": netmask,
                "hosts_total": max(int(total), 1),
                "truncated": max(int(total), 1) > max(1, int(max_hosts)),
                "primary": ip == primary_ip,
            }
    found = list(networks.values())
    if found and not any(item["primary"] for item in found):
        found[0]["primary"] = True
    return found


def _local_ipv4s() -> set[str]:
    """Tutti gli IPv4 delle interfacce (per riconoscere «questo PC»)."""
    found: set[str] = set()
    try:
        import psutil

        for entries in psutil.net_if_addrs().values():
            for entry in entries:
                if getattr(entry, "family", None) == socket.AF_INET:
                    address = str(getattr(entry, "address", "") or "")
                    if address:
                        found.add(address)
    except Exception:  # pragma: no cover - difensivo
        pass
    return found


# ---------------------------------------------------------------------------
# sonde di rete
# ---------------------------------------------------------------------------
async def _tcp_probe(ip: str, port: int, timeout_s: float) -> tuple[str, float | None]:
    """TCP connect: `("open"|"refused"|"timeout"|"error", latenza_ms)`.

    `refused` (RST) e' comunque una prova che l'host e' vivo: la latenza e'
    quella dell'andata/ritorno del pacchetto, non del servizio.
    """
    started = time.perf_counter()
    try:
        _reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, int(port)), timeout=timeout_s
        )
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # pragma: no cover - chiusura best effort
            pass
        return "open", elapsed
    except TimeoutError:
        return "timeout", None
    except ConnectionRefusedError:
        return "refused", round((time.perf_counter() - started) * 1000, 2)
    except OSError:
        return "error", None


async def _http_json(
    client: httpx.AsyncClient, ip: str, port: int, path: str
) -> dict[str, Any] | None:
    """GET JSON best effort su un endpoint pubblico di MeshAI."""
    try:
        response = await client.get(f"http://{ip}:{int(port)}{path}")
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def _icmp_ping(ip: str, timeout_ms: int) -> float | None:
    """Ping ICMP con il comando di sistema; `None` se assente o irraggiungibile."""
    args = ping_args(ip, timeout_ms)
    kwargs: dict[str, Any] = {
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.DEVNULL,
    }
    if is_windows():
        import subprocess

        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        process = await asyncio.create_subprocess_exec(*args, **kwargs)
    except (FileNotFoundError, OSError):  # pragma: no cover - ping assente
        return None
    try:
        stdout, _ = await asyncio.wait_for(
            process.communicate(), timeout=max(timeout_ms / 1000.0, 0.2) + 1.5
        )
    except TimeoutError:  # pragma: no cover - ping che non termina
        try:
            process.kill()
        except ProcessLookupError:
            pass
        return None
    if process.returncode != 0:
        return None
    return parse_ping_latency(stdout.decode("utf-8", "replace") if stdout else "")


def read_arp_table() -> dict[str, str]:
    """Tabella ARP del sistema (MAC degli host visti di recente), best effort."""
    commands = [["arp", "-a"]] if is_windows() else [["ip", "neigh", "show"], ["arp", "-an"]]
    for args in commands:
        result = run_command(args, timeout=6.0)
        if not result.ok or not result.stdout.strip():
            continue
        table = parse_arp_table(result.stdout)
        if table:
            return table
    return {}


async def _resolve_hostname(ip: str, semaphore: asyncio.Semaphore) -> str | None:
    """Risoluzione inversa best effort (solo host raggiungibili)."""
    async with semaphore:
        try:
            payload = await asyncio.wait_for(
                asyncio.to_thread(socket.gethostbyaddr, ip),
                timeout=NAME_LOOKUP_TIMEOUT_S,
            )
        except (TimeoutError, OSError):
            return None
        except Exception:  # pragma: no cover - difensivo
            return None
    return str(payload[0]) if payload and payload[0] else None


def _mesh_identity(health: dict[str, Any] | None, role_hint: str) -> dict[str, Any] | None:
    """Normalizza la risposta di `/node/health` o `/cp/health` (solo MeshAI)."""
    if not isinstance(health, dict) or str(health.get("app") or "") != MESH_APP:
        return None
    engine = health.get("engine")
    return {
        "role": str(health.get("role") or role_hint),
        "version": str(health.get("version") or ""),
        "protocol": health.get("protocol"),
        "node_id": health.get("node_id"),
        "paired": health.get("paired"),
        "approved": health.get("approved"),
        "engine": engine.get("id") if isinstance(engine, dict) else None,
        "uptime_s": health.get("uptime_s"),
    }


def _empty_host(ip: str, *, is_self: bool) -> dict[str, Any]:
    """Record neutro di un host (sonda fallita o non eseguita)."""
    return {
        "ip": ip,
        "hostname": None,
        "mac": None,
        "reachable": False,
        "latency_ms": None,
        "probe": None,
        "open_ports": [],
        "meshai": None,
        "known_node": None,
        "is_self": is_self,
    }


async def _probe_meshai_ports(
    client: httpx.AsyncClient,
    ip: str,
    probes: list[tuple[int, str, str, str, float | None]],
) -> tuple[list[int], list[float], dict[str, Any] | None]:
    """Da `(porta, path, ruolo, stato, latenza)` ricava porte aperte e identita'."""
    opened = [
        (port, path, role)
        for port, path, role, status, _latency in probes
        if status == "open"
    ]
    if not opened:
        return [], [], None
    open_ports = [port for port, _path, _role in opened]
    latencies = [
        latency
        for _port, _path, _role, status, latency in probes
        if status == "open" and latency is not None
    ]
    identities: list[dict[str, Any]] = []
    for port, path, role_hint in opened:
        identity = _mesh_identity(await _http_json(client, ip, port, path), role_hint)
        if identity is not None:
            identities.append(identity)
    meshai: dict[str, Any] | None = None
    if identities:
        primary = next((item for item in identities if item["role"] == "hub"), identities[0])
        meshai = dict(primary)
        meshai["active"] = True
        meshai["roles"] = [item["role"] for item in identities]
        meshai["services"] = identities
    return open_ports, latencies, meshai


def _probe_specs(
    node_port: int,
    node_result: tuple[str, float | None],
    control_port: int,
    control_result: tuple[str, float | None],
) -> list[tuple[int, str, str, str, float | None]]:
    """Unisce i due probe alle specifiche degli endpoint `/health` di MeshAI."""
    return [
        (node_port, "/node/health", "node", node_result[0], node_result[1]),
        (control_port, "/cp/health", "hub", control_result[0], control_result[1]),
    ]


async def _probe_host(
    client: httpx.AsyncClient,
    ip: str,
    *,
    node_port: int,
    control_port: int,
    timeout_s: float,
    timeout_ms: int,
    icmp: bool,
    is_self: bool,
) -> dict[str, Any]:
    """Sonda un singolo host: MeshAI, porte, latenza e stato."""
    record = _empty_host(ip, is_self=is_self)
    node_result, control_result = await asyncio.gather(
        _tcp_probe(ip, node_port, timeout_s),
        _tcp_probe(ip, control_port, timeout_s),
    )
    specs = _probe_specs(node_port, node_result, control_port, control_result)

    # 1) porte MeshAI aperte: latenza = handshake TCP, identita' = /health
    open_ports, latencies, meshai = await _probe_meshai_ports(client, ip, specs)
    if open_ports:
        record["open_ports"] = open_ports
        record["reachable"] = True
        record["probe"] = "tcp"
        record["latency_ms"] = round(min(latencies), 2) if latencies else None
        record["meshai"] = meshai
        return record

    # 2) host vivo ma porte chiuse: il RST ricevuto e' una misura di RTT
    refused_latencies = [
        latency
        for status, latency in (node_result, control_result)
        if status == "refused" and latency is not None
    ]
    if refused_latencies:
        record["reachable"] = True
        record["probe"] = "tcp"
        record["latency_ms"] = round(min(refused_latencies), 2)
        return record

    # 3) nessuna evidenza TCP: ICMP (firewall che scarta o host senza MeshAI)
    if icmp:
        latency = await _icmp_ping(ip, timeout_ms)
        if latency is not None:
            record["reachable"] = True
            record["probe"] = "icmp"
            record["latency_ms"] = latency

    # 4) l'host risponde ma il TCP era scaduto (firewall o stack congestionato
    #    dalla raffica di sonde): un secondo tentativo piu' paziente, cosi' un
    #    hub/nodo MeshAI non viene scambiato per un dispositivo generico.
    if record["reachable"]:
        retry_s = min(max(timeout_s * 2.0, 0.6), 2.0)
        node_retry, control_retry = await asyncio.gather(
            _tcp_probe(ip, node_port, retry_s),
            _tcp_probe(ip, control_port, retry_s),
        )
        retry_specs = _probe_specs(node_port, node_retry, control_port, control_retry)
        open_ports, latencies, meshai = await _probe_meshai_ports(client, ip, retry_specs)
        if open_ports:
            record["open_ports"] = open_ports
            record["probe"] = "tcp"
            record["meshai"] = meshai
            candidates = [
                value for value in [record["latency_ms"], *latencies] if value is not None
            ]
            record["latency_ms"] = round(min(candidates), 2) if candidates else None
    return record


# ---------------------------------------------------------------------------
# scansione completa
# ---------------------------------------------------------------------------
async def scan_network(
    *,
    cidrs: list[str] | None = None,
    node_port: int = 8790,
    control_port: int = 8789,
    timeout_ms: int = DEFAULT_TIMEOUT_MS,
    concurrency: int = DEFAULT_CONCURRENCY,
    icmp: bool = True,
    resolve_names: bool = True,
    max_hosts: int = MAX_HOSTS_DEFAULT,
) -> dict[str, Any]:
    """Scansiona la LAN e ritorna gli host in ordine di velocita' decrescente.

    Senza `cidrs` usa la sottorete privata principale delle interfacce attive
    (quella con l'IP usato per la LAN). `node_port` e `control_port` sono le
    porte MeshAI usate per riconoscere l'host e misurarne la latenza; `icmp`
    abilita il `ping` di sistema come riserva.
    """
    started = time.perf_counter()
    timeout_ms = max(50, min(int(timeout_ms), 5000))
    max_hosts = max(1, min(int(max_hosts), MAX_HOSTS_HARD))
    concurrency = max(1, min(int(concurrency), 512))
    timeout_s = timeout_ms / 1000.0

    # -- reti da scansionare --------------------------------------------------
    candidates: list[dict[str, Any]]
    if cidrs:
        candidates = [
            {"cidr": normalize_cidr(cidr), "iface": None, "ipv4": None}
            for cidr in cidrs
            if str(cidr).strip()
        ]
    else:
        detected = local_networks(max_hosts=max_hosts)
        primary = [item for item in detected if item.get("primary")] or detected[:1]
        candidates = [
            {
                "cidr": item["cidr"],
                "iface": item.get("iface"),
                "ipv4": item.get("ipv4"),
                "primary": True,
            }
            for item in primary
        ]

    network_views: list[dict[str, Any]] = []
    all_hosts: list[str] = []
    seen: set[str] = set()
    for candidate in candidates:
        hosts, truncated = hosts_in_cidr(candidate["cidr"], max_hosts)
        network_views.append(
            {
                "cidr": candidate["cidr"],
                "iface": candidate.get("iface"),
                "ipv4": candidate.get("ipv4"),
                "hosts": len(hosts),
                "truncated": truncated,
                "primary": bool(candidate.get("primary")),
            }
        )
        for ip in hosts:
            if ip not in seen:
                seen.add(ip)
                all_hosts.append(ip)

    scanned_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    summary: dict[str, Any] = {
        "hosts_total": 0,
        "reachable": 0,
        "meshai_active": 0,
        "meshai_hubs": 0,
        "meshai_nodes": 0,
        "truncated": any(item["truncated"] for item in network_views),
        "fastest": None,
        "sort": "latency_asc",
        "probe_ports": {"node": int(node_port), "control": int(control_port)},
        "icmp": bool(icmp),
    }
    if not all_hosts:
        return {
            "scanned_at": scanned_at,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "networks": network_views,
            "hosts": [],
            "summary": summary,
            "note": (
                "nessuna sottorete privata IPv4 attiva trovata: indica un CIDR "
                "esplicito (es. 192.168.1.0/24)"
                if not cidrs
                else "nessun indirizzo da scansionare nei CIDR indicati"
            ),
        }

    # -- sonde concorrenti ----------------------------------------------------
    local_ips = _local_ipv4s()
    semaphore = asyncio.Semaphore(concurrency)
    limits = httpx.Limits(max_connections=concurrency + 32, max_keepalive_connections=16)
    timeout = httpx.Timeout(connect=timeout_s, read=1.5, write=1.5, pool=timeout_s)
    async with httpx.AsyncClient(
        timeout=timeout, limits=limits, trust_env=False, follow_redirects=False
    ) as client:

        async def run(ip: str) -> dict[str, Any]:
            async with semaphore:
                try:
                    return await _probe_host(
                        client,
                        ip,
                        node_port=int(node_port),
                        control_port=int(control_port),
                        timeout_s=timeout_s,
                        timeout_ms=timeout_ms,
                        icmp=icmp,
                        is_self=ip in local_ips,
                    )
                except Exception:  # pragma: no cover - una sonda non ferma la scansione
                    logger.debug("sonda fallita per %s", ip, exc_info=True)
                    return _empty_host(ip, is_self=ip in local_ips)

        hosts = list(await asyncio.gather(*(run(ip) for ip in all_hosts)))

    # -- arricchimento: MAC da ARP e nome host -------------------------------
    arp = await asyncio.to_thread(read_arp_table)
    for host in hosts:
        mac = arp.get(host["ip"])
        if mac:
            host["mac"] = mac
        if host["is_self"]:
            host["hostname"] = socket.gethostname() or None

    if resolve_names:
        name_semaphore = asyncio.Semaphore(8)
        pending = [
            host for host in hosts if host["reachable"] and not host["hostname"]
        ]
        names = await asyncio.gather(
            *(_resolve_hostname(host["ip"], name_semaphore) for host in pending)
        )
        for host, name in zip(pending, names):
            if name:
                host["hostname"] = name

    # -- ordinamento e riepilogo ---------------------------------------------
    sort_hosts(hosts)
    reachable = [host for host in hosts if host["reachable"]]
    mesh_hosts = [host for host in reachable if host.get("meshai")]
    roles = [
        role
        for host in mesh_hosts
        for role in (host["meshai"].get("roles") or [host["meshai"].get("role")])
    ]
    summary.update(
        {
            "hosts_total": len(hosts),
            "reachable": len(reachable),
            "meshai_active": len(mesh_hosts),
            "meshai_hubs": roles.count("hub"),
            "meshai_nodes": roles.count("node"),
            "fastest": (
                {
                    "ip": reachable[0]["ip"],
                    "latency_ms": reachable[0]["latency_ms"],
                }
                if reachable
                else None
            ),
        }
    )
    return {
        "scanned_at": scanned_at,
        "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        "networks": network_views,
        "hosts": hosts,
        "summary": summary,
        "note": (
            "scansione solo locale: latenza TCP verso le porte MeshAI, ping ICMP "
            "solo per gli host senza evidenza TCP; ordinamento per velocita' "
            "decrescente (latenza crescente)"
        ),
    }
