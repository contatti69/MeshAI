"""Rete di disponibilita' MeshAI: beacon UDP in LAN con le risorse dei peer.

Ogni istanza MeshAI (hub o nodo) pubblica un piccolo annuncio JSON con lo stato
e le risorse della macchina (CPU/RAM/GPU, motore, job attivi, porte HTTP) e
ascolta gli annunci degli altri peer sulla stessa porta UDP. La tabella dei peer
ha un **TTL**: chi smette di annunciare sparisce da solo.

Due sorgenti di scoperta, complementari:

1. **beacon UDP broadcast** — funziona anche tra istanze non accoppiate: e' la
   "rete di disponibilita'" che si forma da sola nella LAN;
2. **probe HTTP** dopo la scansione LAN (`absorb_scan`) — usa gli endpoint
   pubblici `/node/availability` e `/cp/availability` per i casi in cui il
   broadcast e' bloccato dal firewall o la sottorete e' diversa.

Privacy (RT1): gli annunci contengono **solo** dati hardware e di stato; mai
prompt, token, modelli, PSK o percorsi. I pacchetti sono UDP broadcast locali e
non escono dalla rete. La funzione si spegne con `network.availability = false`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
import time
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from . import PROTOCOL_VERSION, __version__
from .logging_setup import get_logger

logger = get_logger("meshai.availability")

#: marcatore del documento scambiato sulla rete di disponibilita'
AVAILABILITY_KIND = "meshai-availability"
#: pacchetto di scoperta "chi c'e'?" (risposta immediata senza attendere il beacon)
DISCOVERY_KIND = "meshai-discovery"
#: versione del formato degli annunci (indipendente dal protocollo di controllo)
AVAILABILITY_PROTOCOL = 1
DEFAULT_PORT = 8792
DEFAULT_INTERVAL_S = 5.0
DEFAULT_TTL_S = 20.0
#: un annuncio e' piccolo: niente payload arbitrari
MAX_PACKET_BYTES = 4096
#: limite di sicurezza della tabella peer
MAX_PEERS = 256
#: indirizzo di broadcast "generale" (oltre a quelli delle sottoreti)
GLOBAL_BROADCAST = "255.255.255.255"
#: timeout dei probe HTTP di disponibilita'
HTTP_TIMEOUT_S = 2.0
#: endpoint pubblici che espongono un annuncio di disponibilita'
NODE_AVAILABILITY_PATH = "/node/availability"
HUB_AVAILABILITY_PATH = "/cp/availability"


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# costruzione dell'annuncio
# ---------------------------------------------------------------------------
def snapshot_from_manifest(
    manifest: Any,
    *,
    role: str,
    node_id: str | None = None,
    paired: bool | None = None,
    approved: bool | None = None,
    jobs_running: int = 0,
    accepting_jobs: bool = True,
    uptime_s: float | None = None,
    http_ports: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Annuncio compatto e serializzabile con le risorse dichiarate dal peer.

    Usa il manifest del nodo (gia' prodotto da `hardware.build_manifest`): se un
    dato non e' rilevabile resta `None`, mai inventato (RT5).
    """
    cpu = getattr(manifest, "cpu", None)
    disk = getattr(manifest, "disk", None)
    network = getattr(manifest, "network", None)
    engine = getattr(manifest, "engine", None)
    gpus = getattr(manifest, "gpus", []) or []
    return {
        "kind": AVAILABILITY_KIND,
        "protocol": AVAILABILITY_PROTOCOL,
        "app": "MeshAI",
        "version": __version__,
        "role": str(role),
        "node_id": str(node_id or getattr(manifest, "node_id", "") or ""),
        "name": getattr(manifest, "name", None) or None,
        "os": getattr(manifest, "os", None),
        "arch": getattr(manifest, "arch", None),
        "engine": engine.model_dump() if hasattr(engine, "model_dump") else None,
        "cpu": (
            {
                "model": getattr(cpu, "model", None),
                "cores": getattr(cpu, "cores", None),
                "threads": getattr(cpu, "threads", None),
                "ram_total_gb": getattr(cpu, "ram_total_gb", None),
                "ram_free_gb": getattr(cpu, "ram_free_gb", None),
            }
            if cpu is not None
            else None
        ),
        "gpus": [
            gpu.model_dump() if hasattr(gpu, "model_dump") else dict(gpu)
            for gpu in gpus
        ],
        "disk": (
            {"models_free_gb": getattr(disk, "models_free_gb", None)}
            if disk is not None
            else None
        ),
        "network": (
            {
                "private_ip": getattr(network, "private_ip", None),
                "iface": getattr(network, "iface", None),
                "rtt_ms": getattr(network, "rtt_ms", None),
                "mbps": getattr(network, "mbps", None),
            }
            if network is not None
            else None
        ),
        "http_ports": dict(http_ports or {}),
        "paired": paired,
        "approved": approved,
        "jobs_running": int(jobs_running),
        "accepting_jobs": bool(accepting_jobs),
        "uptime_s": round(uptime_s, 1) if uptime_s is not None else None,
        "sent_at": _utcnow(),
    }


def validate_snapshot(payload: Any) -> dict[str, Any] | None:
    """Valida un annuncio ricevuto; `None` se non e' un documento MeshAI valido."""
    if not isinstance(payload, dict):
        return None
    if payload.get("kind") != AVAILABILITY_KIND:
        return None
    try:
        protocol = int(payload.get("protocol") or 0)
    except (TypeError, ValueError):
        return None
    if protocol != AVAILABILITY_PROTOCOL:
        return None
    if not str(payload.get("node_id") or "").strip():
        return None
    return payload


def _fingerprint(payload: dict[str, Any]) -> str:
    """Impronta dei campi che contano per capire se un peer e' cambiato."""
    keys = (
        "role",
        "name",
        "version",
        "cpu",
        "gpus",
        "disk",
        "network",
        "jobs_running",
        "accepting_jobs",
        "paired",
        "approved",
    )
    return json.dumps({key: payload.get(key) for key in keys}, sort_keys=True, default=str)


# ---------------------------------------------------------------------------
# trasporto UDP
# ---------------------------------------------------------------------------
class _BeaconProtocol(asyncio.DatagramProtocol):
    def __init__(self, mesh: "AvailabilityMesh") -> None:
        self._mesh = mesh

    def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
        self._mesh._on_datagram(data, addr)

    def error_received(self, exc: Exception) -> None:  # pragma: no cover - rete
        logger.debug("errore UDP disponibilita': %s", exc)


def default_broadcast_targets(
    port: int, networks: list[dict[str, Any]] | None = None
) -> list[tuple[str, int]]:
    """Indirizzi di broadcast: generale + broadcast di ogni sottorete privata."""
    targets: list[tuple[str, int]] = []
    seen: set[str] = set()
    if networks is None:
        try:
            from .lanscan import local_networks

            networks = local_networks()
        except Exception:  # pragma: no cover - rete assente
            networks = []
    for address in [GLOBAL_BROADCAST] + [
        str(ipaddress.ip_network(item["cidr"]).broadcast_address)
        for item in networks
        if item.get("cidr")
    ]:
        if address not in seen:
            seen.add(address)
            targets.append((address, int(port)))
    return targets


class AvailabilityMesh:
    """Beacon UDP + tabella peer con TTL per la rete di disponibilita' locale.

    Il chiamante fornisce `snapshot_provider` (senza argomenti) che ritorna
    l'annuncio corrente: cosi' il modulo resta indipendente da hub e nodo.
    """

    def __init__(
        self,
        *,
        role: str,
        node_id: str,
        snapshot_provider: Callable[[], dict[str, Any]],
        port: int = DEFAULT_PORT,
        interval_s: float = DEFAULT_INTERVAL_S,
        ttl_s: float = DEFAULT_TTL_S,
        bind_host: str = "0.0.0.0",
        broadcast_targets: list[tuple[str, int]] | None = None,
        on_peer_update: Callable[[str, dict[str, Any]], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.role = role
        self.node_id = str(node_id)
        self.port = int(port)
        self.interval_s = max(1.0, float(interval_s))
        self.ttl_s = max(2.0, float(ttl_s))
        self.bind_host = bind_host
        self._snapshot_provider = snapshot_provider
        self._broadcast_targets_override = broadcast_targets
        self._on_peer_update = on_peer_update
        self._clock = clock
        self._transport: asyncio.DatagramTransport | None = None
        self._send_sock: socket.socket | None = None
        self._tasks: list[asyncio.Task] = []
        self._peers: dict[str, dict[str, Any]] = {}
        self._seen_at: dict[str, float] = {}
        self._listening = False
        self._sent = 0
        self._received = 0
        self._invalid = 0
        self._self_ignored = 0
        self._started_at = _utcnow()

    # -- ciclo di vita -------------------------------------------------------
    async def start(self) -> None:
        """Apre le socket e avvia i task di beacon/prune (idempotente)."""
        if self._tasks:
            return
        loop = asyncio.get_running_loop()
        try:
            self._transport, _ = await loop.create_datagram_endpoint(
                lambda: _BeaconProtocol(self),
                local_addr=(self.bind_host, self.port),
                allow_broadcast=True,
            )
            self._listening = True
        except OSError as exc:
            # porta occupata o broadcast non permesso: si resta in solo-invio
            self._transport = None
            self._listening = False
            logger.warning(
                "rete di disponibilita' in solo invio (porta UDP %s non disponibile: %s)",
                self.port,
                exc,
            )
        self._send_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._send_sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._send_sock.setblocking(False)
        self._tasks = [
            asyncio.create_task(self._beacon_loop(), name="availability-beacon"),
            asyncio.create_task(self._prune_loop(), name="availability-prune"),
        ]
        logger.info(
            "rete di disponibilita' avviata",
            extra={
                "component": "availability",
                "detail": {
                    "role": self.role,
                    "node_id": self.node_id,
                    "port": self.port,
                    "listening": self._listening,
                },
            },
        )

    async def stop(self) -> None:
        """Ferma i task e chiude le socket (idempotente)."""
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - stop best effort
                pass
        self._tasks.clear()
        if self._transport is not None:
            try:
                self._transport.close()
            except Exception:  # pragma: no cover - best effort
                pass
            self._transport = None
        if self._send_sock is not None:
            try:
                self._send_sock.close()
            except OSError:  # pragma: no cover - best effort
                pass
            self._send_sock = None
        self._listening = False

    @property
    def listening(self) -> bool:
        return self._listening

    # -- beacon --------------------------------------------------------------
    def _targets(self) -> list[tuple[str, int]]:
        if self._broadcast_targets_override is not None:
            return list(self._broadcast_targets_override)
        return default_broadcast_targets(self.port)

    def _snapshot(self) -> dict[str, Any] | None:
        try:
            payload = self._snapshot_provider()
        except Exception:  # pragma: no cover - un errore non ferma il beacon
            logger.debug("snapshot di disponibilita' non disponibile", exc_info=True)
            return None
        if not isinstance(payload, dict):
            return None
        payload = dict(payload)
        payload["kind"] = AVAILABILITY_KIND
        payload["protocol"] = AVAILABILITY_PROTOCOL
        payload["node_id"] = self.node_id
        payload["role"] = payload.get("role") or self.role
        payload["sent_at"] = payload.get("sent_at") or _utcnow()
        return payload

    async def send_once(self) -> int:
        """Invia subito un annuncio; ritorna quanti destinatari hanno accettato."""
        snapshot = self._snapshot()
        if snapshot is None:
            return 0
        try:
            raw = json.dumps(snapshot, ensure_ascii=False, default=str).encode("utf-8")
        except (TypeError, ValueError):  # pragma: no cover - difensivo
            return 0
        raw = raw[:MAX_PACKET_BYTES]
        if self._transport is None and self._send_sock is None:
            return 0
        delivered = 0
        loop = asyncio.get_running_loop()
        for target in self._targets():
            try:
                if self._transport is not None:
                    self._transport.sendto(raw, target)
                else:
                    await loop.sock_sendto(self._send_sock, raw, target)  # type: ignore[arg-type]
                delivered += 1
                self._sent += 1
            except OSError:
                continue
        return delivered

    async def _beacon_loop(self) -> None:
        while True:
            try:
                await self.send_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - la rete non deve fermare l'app
                logger.debug("beacon di disponibilita' fallito", exc_info=True)
            await asyncio.sleep(self.interval_s)

    async def _prune_loop(self) -> None:
        while True:
            await asyncio.sleep(max(1.0, self.interval_s))
            self._prune()

    def _prune(self) -> None:
        now = self._clock()
        expired = [
            node_id
            for node_id, seen in self._seen_at.items()
            if now - seen > self.ttl_s
        ]
        for node_id in expired:
            self._seen_at.pop(node_id, None)
            peer = self._peers.pop(node_id, None)
            if peer is not None and self._on_peer_update is not None:
                try:
                    self._on_peer_update("expired", dict(peer, node_id=node_id))
                except Exception:  # pragma: no cover - callback utente
                    logger.debug("callback peer scaduto fallita", exc_info=True)

    # -- ricezione -----------------------------------------------------------
    def _on_datagram(self, data: bytes, addr) -> None:  # noqa: ANN001
        self._received += 1
        if not data or len(data) > MAX_PACKET_BYTES:
            self._invalid += 1
            return
        try:
            payload = json.loads(data.decode("utf-8", "replace"))
        except ValueError:
            self._invalid += 1
            return
        if isinstance(payload, dict) and str(payload.get("kind")) == DISCOVERY_KIND:
            # "chi c'e'?": risposta immediata al richiedente, senza aspettare il
            # prossimo beacon. Serve all'avvio del nodo per trovare subito l'hub.
            self._reply_discovery(addr)
            return
        snapshot = validate_snapshot(payload)
        if snapshot is None:
            self._invalid += 1
            return
        # il broadcast torna anche al mittente: non e' un errore
        if str(snapshot.get("node_id")) == self.node_id:
            self._self_ignored += 1
            return
        address = str(addr[0]) if isinstance(addr, tuple) and addr else None
        if not self.ingest(snapshot, source="beacon", address=address):
            self._invalid += 1

    def _reply_discovery(self, addr) -> None:  # noqa: ANN001
        """Risponde a un probe di scoperta con il proprio annuncio corrente."""
        if self._transport is None or not isinstance(addr, tuple):
            return
        snapshot = self._snapshot()
        if snapshot is None:
            return
        try:
            self._transport.sendto(json.dumps(snapshot).encode("utf-8"), addr)
        except (OSError, ValueError):  # pragma: no cover - rete
            pass

    async def send_discovery_probe(self) -> int:
        """Chiede subito agli altri MeshAI di annunciarsi (broadcast UDP)."""
        if self._send_sock is None:
            return 0
        packet = json.dumps(
            {
                "kind": DISCOVERY_KIND,
                "protocol": AVAILABILITY_PROTOCOL,
                "app": "MeshAI",
                "node_id": self.node_id,
                "role": self.role,
            }
        ).encode("utf-8")
        sent = 0
        for target in self._targets():
            try:
                self._send_sock.sendto(packet, target)
                sent += 1
            except OSError:  # pragma: no cover - rete
                continue
        return sent

    def ingest(
        self,
        payload: Any,
        *,
        source: str = "beacon",
        address: str | None = None,
    ) -> bool:
        """Registra/aggiorna un peer; `False` se l'annuncio non e' valido o e' se'."""
        snapshot = validate_snapshot(payload)
        if snapshot is None:
            return False
        node_id = str(snapshot["node_id"])
        if node_id == self.node_id:
            return False
        now = self._clock()
        previous = self._peers.get(node_id)
        record = dict(snapshot)
        record["source"] = source
        if address:
            record["address"] = address
        record["first_seen"] = (
            previous.get("first_seen") if previous is not None else _utcnow()
        )
        record["last_seen"] = _utcnow()
        self._peers[node_id] = record
        self._seen_at[node_id] = now
        if len(self._peers) > MAX_PEERS:
            oldest = sorted(self._seen_at, key=self._seen_at.get)[: len(self._peers) - MAX_PEERS]
            for stale in oldest:
                self._seen_at.pop(stale, None)
                self._peers.pop(stale, None)
        changed = previous is None or _fingerprint(previous) != _fingerprint(record)
        if changed and self._on_peer_update is not None:
            try:
                self._on_peer_update("up" if previous is None else "update", dict(record))
            except Exception:  # pragma: no cover - callback utente
                logger.debug("callback peer fallita", exc_info=True)
        return True

    # -- lettura -------------------------------------------------------------
    def _public_peer(self, node_id: str) -> dict[str, Any]:
        record = dict(self._peers.get(node_id, {}))
        seen = self._seen_at.get(node_id)
        age = round(max(0.0, self._clock() - seen), 1) if seen is not None else None
        record["age_s"] = age
        record["reachable"] = age is not None and age <= self.ttl_s
        return record

    def peers(self) -> list[dict[str, Any]]:
        """Peer correnti (ordinati per aggiornamento recente), senza se stessi."""
        self._prune()
        items = [self._public_peer(node_id) for node_id in self._peers]
        items.sort(key=lambda item: (item.get("age_s") if item.get("age_s") is not None else 1e9, str(item.get("node_id"))))
        return items

    def self_snapshot(self) -> dict[str, Any] | None:
        """Ultimo annuncio della macchina locale (per endpoint/API)."""
        return self._snapshot()

    def view(self) -> dict[str, Any]:
        """Vista serializzabile per API/GUI + stato del beacon."""
        return {
            "enabled": True,
            "role": self.role,
            "node_id": self.node_id,
            "listening": self._listening,
            "port": self.port,
            "interval_s": self.interval_s,
            "ttl_s": self.ttl_s,
            "started_at": self._started_at,
            "updated_at": _utcnow(),
            "self": self._snapshot(),
            "peers": self.peers(),
            "count": len(self._peers),
            "sent": self._sent,
            "received": self._received,
            "invalid": self._invalid,
            "self_ignored": self._self_ignored,
        }

    def summary(self) -> dict[str, Any]:
        """Contatori compatti (per `/api/status` e la Diagnosi)."""
        peers = self.peers()
        return {
            "enabled": True,
            "listening": self._listening,
            "count": len(peers),
            "accepting": sum(1 for peer in peers if peer.get("accepting_jobs")),
            "with_gpu": sum(1 for peer in peers if peer.get("gpus")),
            "sent": self._sent,
            "received": self._received,
        }

    # -- scoperta dopo la scansione LAN --------------------------------------
    async def absorb_scan(
        self,
        hosts: list[dict[str, Any]],
        *,
        node_port: int = 8790,
        control_port: int = 8789,
    ) -> int:
        """Dopo la scansione LAN, chiede l'annuncio ai peer MeshAI trovati.

        E' il ponte richiesto «se dopo il ping il peer ha MeshAI, lo rilevo e
        diventa parte della rete di disponibilita'»: prova gli endpoint HTTP
        pubblici e, se non rispondono, registra almeno la presenza osservata.
        """
        candidates = [
            host
            for host in hosts or []
            if host.get("reachable") and (host.get("meshai") or host.get("known_node"))
        ]
        if not candidates:
            return 0
        timeout = httpx.Timeout(connect=1.0, read=HTTP_TIMEOUT_S, write=1.0, pool=1.0)
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            results = await asyncio.gather(
                *(
                    self._probe_host(
                        client,
                        host,
                        node_port=int(node_port),
                        control_port=int(control_port),
                    )
                    for host in candidates
                )
            )
        return sum(1 for ok in results if ok)

    async def _probe_host(
        self,
        client: httpx.AsyncClient,
        host: dict[str, Any],
        *,
        node_port: int,
        control_port: int,
    ) -> bool:
        ip = str(host.get("ip") or "")
        mesh = host.get("meshai") or {}
        roles = set(mesh.get("roles") or ([mesh.get("role")] if mesh.get("role") else []))
        if host.get("known_node") is not None:
            roles.add("node")
        open_ports = [int(port) for port in host.get("open_ports") or []]
        candidates: list[tuple[int, str]] = []
        if "node" in roles and node_port in open_ports:
            candidates.append((node_port, NODE_AVAILABILITY_PATH))
        if "hub" in roles and control_port in open_ports:
            candidates.append((control_port, HUB_AVAILABILITY_PATH))
        # fallback: prova comunque le porte MeshAI osservate dalla scansione
        for port in open_ports[:2]:
            candidates.append((port, NODE_AVAILABILITY_PATH))
            candidates.append((port, HUB_AVAILABILITY_PATH))
        seen_urls: set[tuple[int, str]] = set()
        for port, path in candidates:
            if (port, path) in seen_urls:
                continue
            seen_urls.add((port, path))
            payload = await _fetch_json(client, f"http://{ip}:{port}{path}")
            if payload is None:
                continue
            candidate = payload.get("availability") if isinstance(payload, dict) else None
            snapshot = validate_snapshot(candidate or payload)
            if snapshot is not None:
                snapshot = dict(snapshot)
                snapshot["network"] = snapshot.get("network") or {"private_ip": ip}
                return self.ingest(snapshot, source="probe", address=ip)
        # ultima risorsa: la presenza osservata dalla scansione (risorse non note)
        seed = {
            "kind": AVAILABILITY_KIND,
            "protocol": AVAILABILITY_PROTOCOL,
            "app": "MeshAI",
            "role": str(mesh.get("role") or "node"),
            "node_id": str(
                mesh.get("node_id")
                or (host.get("known_node") or {}).get("id")
                or f"scan-{ip.replace('.', '-')}"
            ),
            "name": (host.get("known_node") or {}).get("name")
            or host.get("hostname")
            or ip,
            "version": mesh.get("version"),
            "cpu": None,
            "gpus": [],
            "resources_known": False,
            "network": {"private_ip": ip},
            "latency_ms": host.get("latency_ms"),
        }
        return self.ingest(seed, source="scan", address=ip)


async def _fetch_json(client: httpx.AsyncClient, url: str) -> dict[str, Any] | None:
    try:
        response = await client.get(url)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def discover_peers(
    *,
    port: int = DEFAULT_PORT,
    timeout_s: float = 2.5,
    roles: list[str] | None = None,
    broadcast_targets: list[tuple[str, int]] | None = None,
    bind_host: str = "0.0.0.0",
) -> list[dict[str, Any]]:
    """Scopre subito i MeshAI presenti (hub/nodi) senza aspettare i beacon.

    Manda un pacchetto ``meshai-discovery`` ai broadcast della LAN e raccoglie le
    risposte immediate degli annunci di disponibilita'. E' usato dal nodo
    all'avvio per trovare l'hub locale e autenticarsi senza codice: con
    ``roles=["hub"]`` restituisce solo gli hub. Nessun dato sensibile: gli
    annunci contengono solo risorse e stato.
    """
    wanted = {str(role) for role in (roles or [])}
    found: dict[str, dict[str, Any]] = {}
    loop = asyncio.get_running_loop()

    class _Collector(asyncio.DatagramProtocol):
        def datagram_received(self, data: bytes, addr) -> None:  # noqa: ANN001
            if not data or len(data) > MAX_PACKET_BYTES:
                return
            try:
                payload = json.loads(data.decode("utf-8", "replace"))
            except ValueError:
                return
            if isinstance(payload, dict) and str(payload.get("kind")) == DISCOVERY_KIND:
                return
            snapshot = validate_snapshot(payload)
            if snapshot is None:
                return
            item = dict(snapshot)
            address = str(addr[0]) if isinstance(addr, tuple) and addr else ""
            if address:
                item["address"] = address
            found[str(snapshot["node_id"])] = item

    try:
        transport, _ = await loop.create_datagram_endpoint(
            _Collector, local_addr=(bind_host, 0), allow_broadcast=True
        )
    except OSError:  # pragma: no cover - rete non disponibile
        return []
    try:
        packet = json.dumps(
            {
                "kind": DISCOVERY_KIND,
                "protocol": AVAILABILITY_PROTOCOL,
                "app": "MeshAI",
                "role": "discovery",
            }
        ).encode("utf-8")
        targets = list(broadcast_targets or default_broadcast_targets(port))
        deadline = loop.time() + max(0.3, float(timeout_s))
        while loop.time() < deadline:
            for target in targets:
                try:
                    transport.sendto(packet, (str(target[0]), int(target[1])))
                except (OSError, ValueError, TypeError):  # pragma: no cover
                    continue
            await asyncio.sleep(0.3)
            if found:
                if not wanted or any(
                    str(item.get("role")) in wanted for item in found.values()
                ):
                    break
    finally:
        transport.close()
    items = list(found.values())
    if wanted:
        items = [item for item in items if str(item.get("role")) in wanted]
    return items


def hub_url_from_snapshot(snapshot: dict[str, Any]) -> str | None:
    """URL del control plane dell'hub ricavato dal suo annuncio (se possibile)."""
    network = snapshot.get("network") or {}
    host = str(snapshot.get("address") or network.get("private_ip") or "").strip()
    ports = snapshot.get("http_ports") or {}
    try:
        port = int(ports.get("control") or 0)
    except (TypeError, ValueError):
        port = 0
    if not host or not port:
        return None
    if ":" in host:  # IPv6 non previsto dagli annunci (solo IPv4)
        return None
    return f"http://{host}:{port}"

