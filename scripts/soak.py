#!/usr/bin/env python3
"""soak.py - soak test di MeshAI con join/leave di nodi finti (cap. 17.1/17.2).

Fa entrare e uscire nodi finti con lo **stesso percorso di un nodo reale** e
misura se il hub resta sano: nessun 5xx, latenze stabili, censimento coerente.
E' il test "1 h con join/leave nodo, nessun leak" (cap. 17.1) e il soak della
DoD (cap. 28).

Endpoint usati (cap. A.2 e §8.3; percorsi reali in meshai/api/internal.py e
meshai/api/control.py)::

    GUI/API (default http://127.0.0.1:8788)
        GET  /api/status              health, versione, bind (gui/control/node)
        POST /api/pairing/code        codice effimero (TTL 300 s)
        POST /api/nodes/{id}/approve  il proprietario approva -> nodo online
        POST /api/nodes/{id}/revoke   revoca = il nodo esce
        GET  /api/nodes               elenco e conteggi
        GET  /api/metrics?hours=H     aggregati
    Control plane (da /api/status -> binds.control)
        GET  /cp/health
        POST /cp/node/hello           {code, node_id, name, manifest} -> PSK
        POST /cp/node/heartbeat       {node_id, ...} con "Bearer <PSK>"

Un **join** e' codice -> hello (pending + PSK) -> approve (online); un **leave**
e' la revoca. Le PSK restano solo in memoria e non vengono mai stampate.

Uso::

    python scripts/soak.py --hours 1 --nodes 2
    python scripts/soak.py --hours 0.05 --nodes 2 --json      # smoke in CI

Exit code: 0 ok · 1 sopra --max-error-rate · 2 hub irraggiungibile ·
3 control plane irraggiungibile · 130 interrotto con Ctrl-C.

Solo standard library: nessuna installazione richiesta.
"""

from __future__ import annotations

import argparse
import json
import platform
import random
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


def _app_version() -> str:
    """Versione del repo (informativa, finisce nel manifest finto)."""
    init = Path(__file__).resolve().parent.parent / "meshai" / "__init__.py"
    try:
        for line in init.read_text(encoding="utf-8").splitlines():
            if line.startswith("__version__"):
                return line.split("=", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return "0.0.0"


APP_VERSION = _app_version()
USER_AGENT = f"meshai-soak/{APP_VERSION}"


class Unreachable(Exception):
    """Endpoint non raggiungibile (connessione rifiutata, DNS, timeout)."""


class ProtocolError(Exception):
    """Risposta non interpretabile (non JSON, campo obbligatorio assente)."""


@dataclass
class Metrics:
    """Misure raccolte durante il soak."""

    requests: int = 0
    joins: int = 0
    leaves: int = 0
    heartbeats: int = 0
    connection_errors: int = 0
    server_errors: int = 0
    client_errors: int = 0
    protocol_errors: int = 0
    latencies_ms: list[float] = field(default_factory=list)
    statuses: Counter = field(default_factory=Counter)
    nodes_last: int = 0
    nodes_max: int = 0
    hub_version: str | None = None

    @property
    def failures(self) -> int:
        return (self.connection_errors + self.server_errors
                + self.client_errors + self.protocol_errors)

    @property
    def error_rate(self) -> float:
        total = self.requests + self.failures
        return (self.failures / total) if total else 0.0


@dataclass
class FakeNode:
    """Nodo finto: nome locale, id sul hub e PSK solo in memoria."""

    name: str
    node_id: str
    psk: str
    control_url: str


def request_json(
    base_url: str,
    method: str,
    path: str,
    payload: dict | None = None,
    timeout: float = 5.0,
    token: str | None = None,
) -> tuple[int, object]:
    """Chiamata HTTP/JSON; solleva Unreachable solo per errori di trasporto."""
    url = base_url.rstrip("/") + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            if not body:
                return response.status, None
            try:
                return response.status, json.loads(body)
            except json.JSONDecodeError as exc:
                raise ProtocolError(f"{path}: risposta non JSON") from exc
    except urllib.error.HTTPError as exc:  # 4xx/5xx: il hub ha risposto
        return exc.code, None
    except urllib.error.URLError as exc:
        raise Unreachable(str(getattr(exc, "reason", exc))) from exc
    except TimeoutError as exc:
        raise Unreachable(f"timeout ({timeout:.0f}s) su {path}") from exc


def fake_manifest(name: str) -> dict:
    """Manifest plausibile di un nodo CPU-only (schema cap. 8.4)."""
    declared = {"source": "declared"}
    return {
        "protocol": 1,
        "app_version": APP_VERSION,
        "node_id": name,
        "name": name,
        "os": platform.system().lower(),
        "arch": platform.machine(),
        "os_version": platform.release(),
        "cpu": {"model": "soak-fake", "cores": 2, "threads": 4,
                "ram_total_gb": 4.0, "ram_free_gb": 2.0, **declared},
        "gpus": [],
        "disk": {"models_free_gb": 10.0, **declared},
        "network": {"iface": "loopback", "rtt_ms": 0.0, "mbps": 1000.0, **declared},
        "engine": {"id": "llamacpp-rpc", "build_id": "soak-fake",
                   "devices": ["cpu"], "available": False, **declared},
        "models_cached": [],
        "limits": {"vram_max_gb": 0.0, "ram_max_gb": 2.0, "windows": [], "max_slots": 1},
        "sovereignty": "open",
        "rpc_transport": "clear",
        "score_hint": 0.1,
    }


def heartbeat_payload(node_id: str) -> dict:
    """Risorse finte dell'heartbeat (cap. 8.3: solo misure, mai prompt)."""
    return {"node_id": node_id, "uptime_s": 1.0, "cpu_pct": 1.0,
            "ram_free_gb": 2.0, "gpus": [], "loaded_jobs": []}


def count_nodes(payload: object) -> int:
    """Nodi censiti: /api/nodes risponde {nodes: [...], counts: {...}}."""
    if isinstance(payload, dict) and isinstance(payload.get("nodes"), list):
        return len(payload["nodes"])
    return 0


def count_error(status: int, metrics: Metrics) -> None:
    """Conta l'errore per classe (5xx, 4xx) senza allargare il budget."""
    if status >= 500:
        metrics.server_errors += 1
    elif status >= 400:
        metrics.client_errors += 1


# ---------------------------------------------------------------------------
# stato del hub e del control plane (degradazione con messaggi chiari)
# ---------------------------------------------------------------------------
def probe_hub(base: str, timeout: float) -> tuple[str, str | None]:
    """Verifica /api/status; ritorna (versione, url control plane)."""
    try:
        status, payload = request_json(base, "GET", "/api/status", timeout=timeout)
    except Unreachable as exc:
        print(f"errore: hub non raggiungibile su {base} ({exc})\n"
              "  avvia il hub con:  meshai start\n"
              "  poi riprova:       python scripts/soak.py --hours 0.05 --nodes 2",
              file=sys.stderr)
        raise SystemExit(2) from exc
    if status != 200:
        print(f"errore: {base}/api/status ha risposto {status}\n"
              "  verifica la versione del hub (meshai version) e riprova",
              file=sys.stderr)
        raise SystemExit(2)
    version = payload.get("version") if isinstance(payload, dict) else None
    binds = payload.get("binds") if isinstance(payload, dict) else None
    control = binds.get("control") if isinstance(binds, dict) else None
    control_url = f"http://{control}" if isinstance(control, str) and ":" in control else None
    return (str(version) if version else "?"), control_url


def probe_control(control_url: str, timeout: float) -> None:
    """Verifica /cp/health: senza control plane i nodi finti non possono entrare."""
    try:
        status, payload = request_json(control_url, "GET", "/cp/health", timeout=timeout)
    except Unreachable as exc:
        print(f"errore: control plane non raggiungibile su {control_url} ({exc})\n"
              "  i nodi entrano via control plane (cap. 8.3), non via /api\n"
              "  rimedi: 1) network.control_host = 'lan' o '127.0.0.1' e riavvia\n"
              "          2) --control-url http://host:8789\n"
              "          3) --dry-run per misurare solo il hub",
              file=sys.stderr)
        raise SystemExit(3) from exc
    if status != 200 or not isinstance(payload, dict) or not payload.get("ok"):
        print(f"errore: {control_url}/cp/health ha risposto {status} (atteso 200 ok=true)",
              file=sys.stderr)
        raise SystemExit(3)


# ---------------------------------------------------------------------------
# ciclo di vita del nodo finto
# ---------------------------------------------------------------------------
def join_node(base: str, control_url: str | None, name: str, timeout: float,
              metrics: Metrics) -> FakeNode | None:
    """Codice -> hello (PSK) -> approve. None se il join fallisce."""
    status, payload = request_json(base, "POST", "/api/pairing/code", {}, timeout=timeout)
    metrics.statuses[f"pairing-code:{status}"] += 1
    if status >= 400 or not isinstance(payload, dict):
        count_error(status, metrics)
        return None
    code = payload.get("code")
    if not code:
        metrics.protocol_errors += 1
        print("!! POST /api/pairing/code senza campo 'code'")
        return None

    # hello sul control plane: il nodo riceve la PSK ed entra come pending.
    target = control_url or (
        f"http://{payload.get('control_host') or '127.0.0.1'}:"
        f"{payload.get('control_port') or 8789}"
    )
    hello = {"code": code, "node_id": name, "name": name,
             "manifest": fake_manifest(name)}
    try:
        status, result = request_json(target, "POST", "/cp/node/hello", hello,
                                      timeout=timeout)
    except Unreachable as exc:
        metrics.connection_errors += 1
        metrics.statuses["hello:unreachable"] += 1
        print(f"!! hello non raggiungibile su {target}: {exc}")
        return None
    metrics.statuses[f"hello:{status}"] += 1
    if status >= 400 or not isinstance(result, dict):
        count_error(status, metrics)
        return None
    node_id = result.get("node_id") or name
    psk = result.get("psk")
    if not psk:
        metrics.protocol_errors += 1
        print("!! /cp/node/hello senza PSK nella risposta")
        return None

    # approvazione del proprietario: da pending a online.
    status, _ = request_json(base, "POST", f"/api/nodes/{node_id}/approve", {},
                             timeout=timeout)
    metrics.statuses[f"approve:{status}"] += 1
    if status >= 400:
        count_error(status, metrics)
        try:  # cleanup: un pending non deve restare appeso
            request_json(base, "POST", f"/api/nodes/{node_id}/revoke", {},
                         timeout=timeout)
        except (Unreachable, ProtocolError):
            pass
        return None
    metrics.joins += 1
    return FakeNode(name=name, node_id=str(node_id), psk=str(psk), control_url=target)


def leave_node(base: str, node: FakeNode, timeout: float, metrics: Metrics) -> bool:
    """Revoca del nodo: e' l'uscita dal censimento (cap. 8.1)."""
    try:
        status, _ = request_json(base, "POST", f"/api/nodes/{node.node_id}/revoke", {},
                                 timeout=timeout)
    except Unreachable as exc:
        metrics.connection_errors += 1
        metrics.statuses["revoke:unreachable"] += 1
        print(f"!! revoca non raggiungibile ({node.name}): {exc}")
        return False
    metrics.statuses[f"revoke:{status}"] += 1
    if 200 <= status < 300:
        metrics.leaves += 1
        return True
    count_error(status, metrics)
    return False


def send_heartbeat(node: FakeNode, timeout: float, metrics: Metrics) -> None:
    """Heartbeat autenticato con la PSK del nodo (cap. 8.3)."""
    try:
        status, _ = request_json(node.control_url, "POST", "/cp/node/heartbeat",
                                 heartbeat_payload(node.node_id), timeout=timeout,
                                 token=node.psk)
    except Unreachable:
        metrics.connection_errors += 1
        metrics.statuses["heartbeat:unreachable"] += 1
        return
    metrics.statuses[f"heartbeat:{status}"] += 1
    if 200 <= status < 300:
        metrics.heartbeats += 1
    else:
        count_error(status, metrics)


def poll_hub(base: str, timeout: float, metrics: Metrics) -> None:
    """Censimento nodi: serve a vedere nodi fantasma o persi."""
    metrics.requests += 1
    try:
        status, payload = request_json(base, "GET", "/api/nodes", timeout=timeout)
    except (Unreachable, ProtocolError):
        metrics.connection_errors += 1
        return
    metrics.statuses[f"nodes:{status}"] += 1
    if status == 200:
        metrics.nodes_last = count_nodes(payload)
        metrics.nodes_max = max(metrics.nodes_max, metrics.nodes_last)
    else:
        count_error(status, metrics)


def percentile(values: list[float], p: float) -> float:
    """Percentile lineare semplice (0-100) su una lista di misure."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = int(round((p / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(index, len(ordered) - 1))]


# ---------------------------------------------------------------------------
# ciclo di soak
# ---------------------------------------------------------------------------
def run_soak(args: argparse.Namespace, hub_version: str,
             control_url: str | None) -> tuple[Metrics, dict]:
    """Ciclo join/leave con heartbeat, fino alla scadenza."""
    rng = random.Random(args.seed)
    metrics = Metrics(hub_version=hub_version)
    run_id = f"{int(time.time()) % 100000:05d}"
    names = [f"soak-{run_id}-{index}" for index in range(1, args.nodes + 1)]
    joined: dict[str, FakeNode] = {}
    started = time.monotonic()
    deadline = started + args.hours * 3600.0
    next_progress = started + 30.0
    next_heartbeat = started

    while True:
        now = time.monotonic()
        if now >= deadline:
            break
        if metrics.failures > args.max_errors:
            print(f"!! superato --max-errors ({args.max_errors}): interrompo il soak")
            break

        if joined and now >= next_heartbeat:
            for node in list(joined.values()):
                metrics.requests += 1
                send_heartbeat(node, args.timeout, metrics)
            next_heartbeat = now + args.heartbeat

        pending = [name for name in names if name not in joined]
        if not joined:
            action, target = "join", rng.choice(pending)
        elif pending and rng.random() < 0.5:
            action, target = "join", rng.choice(pending)
        else:
            action, target = "leave", rng.choice(list(joined))

        metrics.requests += 1
        measured = time.monotonic()
        try:
            if action == "join":
                node = join_node(args.base_url, control_url, target, args.timeout, metrics)
                if node is not None:
                    joined[node.name] = node
            elif leave_node(args.base_url, joined[target], args.timeout, metrics):
                joined.pop(target, None)
        except Unreachable as exc:
            metrics.connection_errors += 1
            metrics.statuses["unreachable"] += 1
            print(f"!! hub non raggiungibile durante {action}: {exc}")
        except ProtocolError as exc:
            metrics.protocol_errors += 1
            print(f"!! {exc}")
        finally:
            metrics.latencies_ms.append((time.monotonic() - measured) * 1000.0)

        if metrics.requests % max(1, args.nodes * 2) == 0:
            poll_hub(args.base_url, args.timeout, metrics)

        if now >= next_progress:
            elapsed = now - started
            print(f"   [{elapsed / 60:6.1f}/{args.hours * 60:.0f} min] "
                  f"join={metrics.joins} leave={metrics.leaves} "
                  f"hb={metrics.heartbeats} errori={metrics.failures} "
                  f"p95={percentile(metrics.latencies_ms, 95):.0f} ms "
                  f"nodi={metrics.nodes_last}")
            next_progress = now + 30.0

        time.sleep(max(0.0, args.interval * rng.uniform(0.7, 1.3)))

    if joined:
        print(f"==> uscita finale di {len(joined)} nodi")
    for name, node in list(joined.items()):
        if leave_node(args.base_url, node, args.timeout, metrics):
            joined.pop(name, None)

    summary: dict = {}
    try:
        status, payload = request_json(
            args.base_url, "GET",
            f"/api/metrics?hours={max(1, int(args.hours) + 1)}", timeout=args.timeout)
        if status == 200 and isinstance(payload, dict):
            summary = payload
    except (Unreachable, ProtocolError):
        pass
    return metrics, summary


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def report_dict(metrics: Metrics, summary: dict, args: argparse.Namespace,
                elapsed_s: float) -> dict:
    """Payload JSON del report (usato anche dai job CI)."""
    return {
        "ok": metrics.error_rate <= args.max_error_rate,
        "base_url": args.base_url,
        "hub_version": metrics.hub_version,
        "hours": args.hours,
        "nodes": args.nodes,
        "elapsed_s": round(elapsed_s, 1),
        "requests": metrics.requests,
        "joins": metrics.joins,
        "leaves": metrics.leaves,
        "heartbeats": metrics.heartbeats,
        "failures": metrics.failures,
        "connection_errors": metrics.connection_errors,
        "server_errors": metrics.server_errors,
        "client_errors": metrics.client_errors,
        "protocol_errors": metrics.protocol_errors,
        "error_rate": round(metrics.error_rate, 5),
        "latency_ms": {
            "p50": round(percentile(metrics.latencies_ms, 50), 1),
            "p95": round(percentile(metrics.latencies_ms, 95), 1),
            "max": round(max(metrics.latencies_ms, default=0.0), 1),
        },
        "nodes_max": metrics.nodes_max,
        "nodes_last": metrics.nodes_last,
        "hub_metrics": summary,
    }


def print_metrics(metrics: Metrics, summary: dict, args: argparse.Namespace,
                  elapsed_s: float) -> None:
    """Riepilogo leggibile + eventuale blocco JSON."""
    print("\n=== soak MeshAI ===")
    print(f"  hub          : {args.base_url} (versione {metrics.hub_version})")
    print(f"  durata       : {elapsed_s / 60:.1f} min (richiesti {args.hours * 60:.0f})")
    print(f"  nodi finti   : {args.nodes} - join={metrics.joins} "
          f"leave={metrics.leaves} heartbeat={metrics.heartbeats}")
    print(f"  richieste    : {metrics.requests}")
    print(f"  errori       : {metrics.failures} (connessione {metrics.connection_errors}, "
          f"5xx {metrics.server_errors}, 4xx {metrics.client_errors}, "
          f"protocollo {metrics.protocol_errors})")
    print(f"  error rate   : {metrics.error_rate * 100:.2f}%")
    print(f"  latenza      : p50 {percentile(metrics.latencies_ms, 50):.0f} ms - "
          f"p95 {percentile(metrics.latencies_ms, 95):.0f} ms - "
          f"max {max(metrics.latencies_ms, default=0.0):.0f} ms")
    print(f"  nodi nel hub : ultimo {metrics.nodes_last}, massimo {metrics.nodes_max}")
    if metrics.statuses:
        detail = ", ".join(f"{key}={value}" for key, value in sorted(metrics.statuses.items()))
        print(f"  codici HTTP  : {detail}")
    if summary:
        print(f"  /api/metrics : {json.dumps(summary, ensure_ascii=False)[:300]}")
    if args.json:
        print()
        print(json.dumps(report_dict(metrics, summary, args, elapsed_s),
                         indent=2, ensure_ascii=False))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Soak test MeshAI: join/leave di nodi finti contro il hub locale.")
    parser.add_argument("--hours", type=float, default=1.0, help="durata in ore (default 1)")
    parser.add_argument("--nodes", type=int, default=2,
                        help="nodi finti in parallelo (default 2)")
    parser.add_argument("--base-url", default="http://127.0.0.1:8788",
                        help="URL della GUI/API del hub (default http://127.0.0.1:8788)")
    parser.add_argument("--control-url", default="",
                        help="URL del control plane (default: da /api/status -> binds.control)")
    parser.add_argument("--interval", type=float, default=15.0,
                        help="pausa media tra join/leave in secondi (default 15)")
    parser.add_argument("--heartbeat", type=float, default=10.0,
                        help="intervallo heartbeat dei nodi finti (default 10 s)")
    parser.add_argument("--timeout", type=float, default=5.0,
                        help="timeout HTTP in secondi (default 5)")
    parser.add_argument("--max-error-rate", type=float, default=0.02,
                        help="frazione massima di richieste fallite (default 0.02)")
    parser.add_argument("--max-errors", type=int, default=50,
                        help="interrompe il soak oltre N errori assoluti (default 50)")
    parser.add_argument("--seed", type=int, default=0, help="seed casuale (default 0)")
    parser.add_argument("--dry-run", action="store_true",
                        help="non crea nodi: monitora solo /api/status e /api/nodes")
    parser.add_argument("--json", action="store_true", help="riepilogo anche in JSON")
    args = parser.parse_args(argv)

    if args.hours <= 0:
        parser.error("--hours deve essere > 0")
    if args.nodes < 1:
        parser.error("--nodes deve essere >= 1")
    if args.interval < 0 or args.heartbeat <= 0:
        parser.error("--interval >= 0 e --heartbeat > 0")
    for name in ("base_url", "control_url"):
        value = getattr(args, name)
        if value and not value.startswith(("http://", "https://")):
            parser.error(f"--{name.replace('_', '-')} deve iniziare con http:// o https://")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    args.base_url = args.base_url.rstrip("/")
    started = time.monotonic()
    print(f"soak MeshAI: {args.nodes} nodi finti per {args.hours:g} h su {args.base_url}")

    hub_version, discovered_control = probe_hub(args.base_url, args.timeout)
    print(f"==> hub raggiungibile (versione {hub_version})")

    if args.dry_run:
        print("==> --dry-run: monitoraggio passivo (nessun nodo creato)")
        metrics = Metrics(hub_version=hub_version)
        deadline = started + args.hours * 3600.0
        while time.monotonic() < deadline:
            poll_hub(args.base_url, args.timeout, metrics)
            time.sleep(max(0.0, args.interval))
        print_metrics(metrics, {}, args, time.monotonic() - started)
        return 0 if metrics.error_rate <= args.max_error_rate else 1

    control_url = args.control_url.rstrip("/") if args.control_url else discovered_control
    if not control_url:
        print("errore: /api/status non espone binds.control: "
              "passa --control-url http://host:8789", file=sys.stderr)
        return 3
    probe_control(control_url, args.timeout)
    print(f"==> control plane raggiungibile: {control_url}")

    try:
        metrics, summary = run_soak(args, hub_version, control_url)
    except KeyboardInterrupt:
        print("\n!! interrotto (Ctrl-C): le metriche parziali non sono attendibili")
        return 130

    print_metrics(metrics, summary, args, time.monotonic() - started)
    if metrics.error_rate > args.max_error_rate:
        print(f"FALLITO: error rate {metrics.error_rate * 100:.2f}% "
              f"> {args.max_error_rate * 100:.2f}%")
        return 1
    if metrics.joins == 0:
        print("FALLITO: nessun join completato (pairing/approve da verificare)")
        return 1
    print("OK: soak entro le soglie (nessun errore oltre il budget)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
