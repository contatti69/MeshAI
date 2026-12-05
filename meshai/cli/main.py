"""CLI `meshai`: automazione e diagnosi (cap. 10.2).

Regole: messaggi in italiano, exit code 0/1, `--json` per automazione, nessuna
opzione obbligatoria oltre al comando, ogni comando lascia eventi nel DB (quelli
eseguiti dall'hub tramite l'API).
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import httpx

from .. import APP_NAME, PROTOCOL_VERSION, __version__
from ..config import load_config
from ..errors import MeshError
from ..paths import resolve_paths


# ---------------------------------------------------------------------------
# helper HTTP verso l'hub locale
# ---------------------------------------------------------------------------
def _hub_base() -> str:
    paths = resolve_paths()
    config = load_config(paths)
    return f"http://{config.network.gui_host}:{config.network.gui_port}"


def _client(timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(base_url=_hub_base(), timeout=httpx.Timeout(connect=3.0, read=timeout, write=timeout, pool=timeout))


def _request(method: str, path: str, **kwargs) -> Any:
    try:
        with _client() as client:
            response = client.request(method, path, **kwargs)
    except httpx.HTTPError as exc:
        raise MeshError(
            "E_HUB_OFFLINE",
            detail=(
                f"hub non raggiungibile su {_hub_base()}: avvia MeshAI con "
                "'meshai start' oppure controlla la porta in Impostazioni"
            ),
        ) from exc
    if response.status_code >= 400:
        try:
            payload = response.json()
            error = payload.get("error") or {}
            code = str(error.get("code") or "E_INTERNAL")
            # il server manda il messaggio generico del codice in `message` e il
            # contesto specifico in `detail` (es. "la release X non e' piu'
            # recente..."): la CLI deve mostrare il dettaglio, non perderlo.
            detail = str(error.get("detail") or error.get("message") or payload)
        except ValueError:
            code = "E_INTERNAL"
            detail = f"HTTP {response.status_code}: {response.text[:300]}"
        raise MeshError(code, detail=detail)
    if not response.content:
        return {}
    return response.json()


def _print_error(exc: MeshError) -> None:
    print(f"ERRORE {exc.code}: {exc.message()}", file=sys.stderr)
    print(f"Rimedio: {exc.remediation()}", file=sys.stderr)
    if exc.detail:
        print(f"Dettaglio: {exc.detail}", file=sys.stderr)


def _fmt(value: Any) -> str:
    return "non disponibile" if value is None else str(value)


# ---------------------------------------------------------------------------
# comandi
# ---------------------------------------------------------------------------
def cmd_version(args: argparse.Namespace) -> int:
    if getattr(args, "json", False):
        print(json.dumps({"app": APP_NAME, "version": __version__, "protocol": PROTOCOL_VERSION}))
    else:
        print(f"{APP_NAME} {__version__} (protocollo {PROTOCOL_VERSION})")
        print("MIT - nessuna telemetria, nessun account, local-first")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    from ..app import run_hub

    paths = resolve_paths()
    config = load_config(paths)
    if getattr(args, "home", None):
        import os

        os.environ["MESHAI_HOME"] = str(Path(args.home).expanduser())
        paths = resolve_paths()
        config = load_config(paths)
    return run_hub(
        config,
        paths,
        gui_port=getattr(args, "port", None),
        open_browser=not getattr(args, "no_browser", False),
    )


def cmd_node(args: argparse.Namespace) -> int:
    from ..node_agent import run_node

    paths = resolve_paths()
    config = load_config(paths)
    try:
        return run_node(
            config,
            paths,
            hub_url=getattr(args, "hub", None),
            code=getattr(args, "code", None),
            host=getattr(args, "host", None),
            port=getattr(args, "port", None),
        )
    except MeshError as exc:
        _print_error(exc)
        return 1


def cmd_pair(args: argparse.Namespace) -> int:
    """Accoppia il nodo: automatico se l'hub e' locale, col codice se remoto."""
    import asyncio

    from ..node_agent import auto_pair_node, load_state, pair_node
    from ..pairing import parse_pair_uri

    paths = resolve_paths()
    config = load_config(paths)
    state = load_state(config, paths)
    hub = getattr(args, "hub", None)
    code = getattr(args, "code", None) or ""
    fingerprint = getattr(args, "fingerprint", None) or ""
    uri = getattr(args, "uri", None)
    if uri:
        info = parse_pair_uri(uri)
        code = code or info.get("code") or ""
        fingerprint = fingerprint or info.get("fp") or ""
        if not hub and info.get("host"):
            port = info.get("port") or "8789"
            hub = f"http://{info['host']}:{port}"
    if not hub:
        _print_error(
            MeshError(
                "E_VALIDATION",
                detail="serve --hub <url> oppure --uri <meshai://pair?...>",
            )
        )
        return 1
    if code:
        try:
            result = asyncio.run(
                pair_node(state, hub, code, fingerprint=fingerprint)
            )
        except MeshError as exc:
            _print_error(exc)
            return 1
        print(f"Nodo {result['node_id']} collegato a {result['hub_url']} (collegamento remoto)")
        print(f"SAS da confrontare a voce: {result['sas']}")
        if result.get("approved"):
            print("Stato: approvato dall'hub.")
        else:
            print("Stato: in attesa di approvazione dall'hub (pagina Nodi).")
        return 0
    try:
        result = asyncio.run(auto_pair_node(state, hub))
    except MeshError as exc:
        _print_error(exc)
        if exc.code in ("E_PAIR_CODE_REQUIRED", "E_PAIR_LOCAL_ONLY"):
            print("Questo hub e' remoto: usa 'meshai pair --hub <url> --code <codice>'.")
        elif exc.code == "E_PAIR_REVOKED":
            print(
                "Nodo revocato dal proprietario: serve un nuovo codice "
                "('meshai pair --hub <url> --code <codice>') e la sua approvazione."
            )
        return 1
    print(f"Nodo {result['node_id']} autenticato automaticamente su {result['hub_url']}")
    print(f"SAS di conferma: {result['sas']} · stato: {result['status']} (locale, senza codice)")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    status = _request("GET", "/api/status")
    if getattr(args, "json", False):
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0
    engine = status.get("engine") or {}
    print(
        f"{APP_NAME} {status.get('version')} · ruolo {status.get('role')} · "
        f"modalita' {status.get('mode')} · uptime {status.get('uptime_s')}s"
    )
    print(f"GUI: {status.get('gui_url')}  Motore: {engine.get('id')} ({'ok' if engine.get('available') else 'non disponibile'})")
    nodes = status.get("nodes") or {}
    print(f"Nodi: {nodes.get('online', 0)} online / {nodes.get('total', 0)} totali, {nodes.get('pending', 0)} in attesa")
    pairing = status.get("pairing") or {}
    if pairing:
        mode = "automatico in locale (senza codice)" if pairing.get("auto_local") else "solo con codice"
        print(
            f"Accoppiamento: {mode} · codice per il remoto "
            f"({pairing.get('code_ttl_s', 300)} s, tentativi max {pairing.get('max_attempts', 5)})"
        )
    for node in _request("GET", "/api/nodes").get("nodes", []):
        gpu = ", ".join(f"{g.get('name')} {g.get('vram_free_gb')}/{g.get('vram_total_gb')} GB" for g in node.get("gpus") or [])
        print(f"  - {node.get('name')} [{node.get('status')}] {node.get('os')}/{node.get('arch')} {gpu}".rstrip())
    jobs = status.get("jobs") or {}
    print(f"Job attivi: {jobs.get('active', 0)}")
    for job in jobs.get("recent", []):
        print(f"  - {job['id']} {job['model_id']} {job['strategy']} {job['status']}" + (" (degradato)" if job.get("degraded") else ""))
    for warning in status.get("warnings") or []:
        print(f"Avviso: {warning}")
    return 0


def cmd_models(args: argparse.Namespace) -> int:
    if args.subcommand == "list":
        payload = _request("GET", "/api/models")
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        installed = {item["id"] for item in payload.get("installed", [])}
        print(f"Cartella modelli: {payload.get('models_dir')}")
        for entry in payload.get("catalog", []):
            mark = "installato" if entry["id"] in installed else "catalogo"
            license_note = " (licenza accettata)" if entry.get("license_accepted") else ""
            print(f"  [{mark}] {entry['id']} · {entry.get('quant')} · {entry.get('license')}{license_note}")
        for item in payload.get("installed", []):
            if item["id"] not in {entry["id"] for entry in payload.get("catalog", [])}:
                print(f"  [installato] {item['id']} · {item.get('quant')} · {item.get('source')}")
        return 0
    if args.subcommand == "download":
        model_id = args.model_id
        if getattr(args, "accept_license", False):
            _request("POST", f"/api/models/{model_id}/accept-license")
        _request("POST", f"/api/models/{model_id}/download")
        last = -1
        while True:
            status = _request("GET", f"/api/models/{model_id}/download")
            state = status.get("state")
            fraction = status.get("fraction")
            percent = int((fraction or 0) * 100)
            if percent != last:
                print(f"download {model_id}: {percent}% ({status.get('speed_bps') or 0} B/s)")
                last = percent
            if state in ("idle", "failed", "cancelled"):
                if state == "idle":
                    print(f"modello {model_id} pronto")
                    return 0
                print(f"download {state}: {status.get('error') or 'annullato'}", file=sys.stderr)
                return 1
            time.sleep(1.0)
    if args.subcommand == "import":
        payload = _request("POST", "/api/models/import", json={"path": args.path, "license": args.license})
        print(f"importato {payload['model']['id']} ({payload['model'].get('size_gb')} GB)")
        return 0
    if args.subcommand == "verify":
        result = _request("POST", f"/api/models/{args.model_id}/verify")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    return 1


def cmd_plan(args: argparse.Namespace) -> int:
    payload = _request(
        "POST", "/api/plan", json={"model_id": args.model, "ctx": args.ctx, "privacy": "lan"}
    )
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["plan"].get("ok") else 1
    plan = payload["plan"]
    print(f"Modello: {plan.get('model_id')} · ctx {plan.get('ctx')} · motore {payload['engine']['id']}")
    print(f"Topologia scelta: {plan.get('strategy')}" + ("" if plan.get("ok") else " (nessuna topologia valida)"))
    for stage in plan.get("stages", []):
        print(
            f"  stage {stage['index']}: {stage['node_name'] or stage['node_id']} "
            f"layer {stage['layers_from']}-{stage['layers_to'] - 1} device {stage['device']} "
            f"VRAM stimata {_fmt(stage.get('expected_vram_gb'))} GB"
        )
    for reason in plan.get("discarded", []):
        print(f"  scartato {reason['node_id']}: {reason['code']} - {reason['message']}")
    for note in plan.get("explanation", []):
        print(f"  nota: {note}")
    for warning in plan.get("warnings", []):
        print(f"  avviso: {warning}")
    print(f"  fonte pesi velocita': {plan.get('speed_source')}")
    return 0 if plan.get("ok") else 1


def cmd_chat(args: argparse.Namespace) -> int:
    base = _hub_base()
    body = {
        "model": args.model,
        "messages": [{"role": "user", "content": args.prompt}],
        "stream": bool(args.stream),
        "max_tokens": args.max_tokens,
        "temperature": args.temperature,
    }
    try:
        with httpx.Client(base_url=base, timeout=httpx.Timeout(connect=5.0, read=600, write=60, pool=60)) as client:
            if not args.stream:
                response = client.post("/v1/chat/completions", json=body)
                response.raise_for_status()
                payload = response.json()
                print(payload["choices"][0]["message"]["content"])
                meta = payload.get("meshai") or {}
                print(
                    f"\n[job {meta.get('job_id')} · {meta.get('strategy')} · "
                    f"tok/s {_fmt(meta.get('tok_s'))} · TTFT {_fmt(meta.get('ttft_ms'))} ms · "
                    f"fonte {meta.get('source')}]"
                )
                return 0
            with client.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code >= 400:
                    response.read()
                    raise MeshError("E_INTERNAL", detail=response.text[:300])
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError:
                        continue
                    if chunk.get("error"):
                        raise MeshError(
                            str(chunk["error"].get("code") or "E_INTERNAL"),
                            detail=str(chunk["error"].get("message") or ""),
                        )
                    delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                    text = delta.get("content") or ""
                    if text:
                        print(text, end="", flush=True)
            print()
            return 0
    except httpx.HTTPError as exc:
        raise MeshError("E_NODE_OFFLINE", detail=f"hub non raggiungibile: {exc}") from exc


def cmd_jobs(args: argparse.Namespace) -> int:
    if args.subcommand == "list":
        payload = _request("GET", f"/api/jobs?limit={args.limit}")
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        for job in payload.get("jobs", []):
            flag = " (degradato)" if job.get("degraded") else ""
            print(f"{job['id']} · {job['model_id']} · {job['strategy']} · {job['status']}{flag} · {job['created_at']}")
        return 0
    if args.subcommand == "status":
        payload = _request("GET", f"/api/jobs/{args.job_id}")
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        job = payload["job"]
        print(f"Job {job['id']}: {job['status']} · {job['strategy']} · modello {job['model_id']} · ctx {job['ctx']}")
        for stage in job.get("stages", []):
            print(f"  stage {stage['stage']}: {stage.get('node_name') or stage['node_id']} porta {stage.get('port')} {stage['status']}")
        metrics = payload.get("metrics") or {}
        print(f"  tok/s {_fmt(metrics.get('tok_s'))} · TTFT {_fmt(metrics.get('ttft_ms'))} ms · fonte {metrics.get('sources')}")
        return 0
    if args.subcommand in ("stop", "kill"):
        endpoint = "stop" if args.subcommand == "stop" else "kill"
        _request("POST", f"/api/jobs/{args.job_id}/{endpoint}")
        print(f"job {args.job_id}: {endpoint} completato (processi e porte liberati)")
        return 0
    return 1


def cmd_bench(args: argparse.Namespace) -> int:
    payload = _request("POST", "/api/bench", json={"model_id": args.model, "repeat": args.repeat}, timeout=900)
    bench = payload.get("bench") or {}
    print(f"bench {bench.get('strategy')} · tok/s {_fmt(bench.get('tok_s'))} · TTFT {_fmt(bench.get('ttft_ms'))} ms")
    speedup = payload.get("speedup") or {}
    if speedup.get("value") is not None:
        print(f"speedup vs baseline single: {speedup['value']}x ({speedup.get('formula')})")
    else:
        print(f"speedup: non disponibile ({speedup.get('reason')})")
    return 0


def cmd_diag(args: argparse.Namespace) -> int:
    payload = _request("GET", "/api/diag")
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        symbols = {"ok": "[ OK ]", "warn": "[WARN]", "error": "[ERR ]", "info": "[INFO]"}
        for check in payload.get("checks", []):
            print(f"{symbols.get(check['status'], '[????]')} {check['title']}")
            if check.get("detail"):
                print(f"        {check['detail']}")
            if check["status"] in ("warn", "error") and check.get("remediation"):
                print(f"        rimedio: {check['remediation']}")
        print(f"\nEsito: {'sano' if payload.get('ok') else 'problemi trovati'} · motore {payload.get('engine', {}).get('id')}")
    return 0 if payload.get("ok") else 1


def cmd_scan(args: argparse.Namespace) -> int:
    """Scansione della rete locale: host vivi, MeshAI attivo e latenza."""
    body: dict[str, Any] = {"icmp": not args.no_icmp, "timeout_ms": int(args.timeout_ms)}
    if args.cidr:
        body["cidrs"] = list(args.cidr)
    payload = _request("POST", "/api/network/scan", json=body)
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    summary = payload.get("summary") or {}
    networks = ", ".join(item.get("cidr", "?") for item in payload.get("networks", []))
    print(
        f"Scansione {networks or 'nessuna rete'} · "
        f"{summary.get('hosts_total', 0)} indirizzi in {payload.get('duration_ms', 0)} ms"
    )
    print(f"{'#':>3} {'IP':<16} {'LATENZA':>10} {'MESHAI':<22} HOST")
    for index, host in enumerate(payload.get("hosts", []), 1):
        if not host.get("reachable") and not args.all:
            continue
        mesh = host.get("meshai") or {}
        if mesh:
            roles = "+".join(mesh.get("roles") or [mesh.get("role") or ""])
            mesh_label = f"{roles} v{mesh.get('version', '')}".strip()
        else:
            mesh_label = "nodo noto" if host.get("known_node") else "non attivo"
        latency = (
            f"{host['latency_ms']:.1f} ms"
            if host.get("latency_ms") is not None
            else "non misurata"
        )
        name = host.get("hostname") or host.get("mac") or ""
        print(f"{index:>3} {host['ip']:<16} {latency:>10} {mesh_label:<22} {name}".rstrip())
    print(
        f"\n{summary.get('reachable', 0)} raggiungibili · "
        f"{summary.get('meshai_active', 0)} con MeshAI attivo · "
        f"ordinati per velocita' decrescente"
    )
    return 0


def cmd_release(args: argparse.Namespace) -> int:
    """Release in LAN: pubblica o elenca (hub locale)."""
    if args.subcommand == "publish":
        payload = _request(
            "POST",
            "/api/releases/publish",
            json={
                "version": args.version,
                "artifact_path": args.artifact,
                "channel": args.channel,
                "notes": args.notes or "",
                "manual_path": getattr(args, "manual", None),
            },
        )
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            release = payload.get("release") or {}
            print(payload.get("message") or f"Nuova release {release.get('version')} disponibile")
            print(
                f"versione {release.get('version')} · canale {release.get('channel')} · "
                f"sha256 {str(release.get('sha256'))[:16]}… · annunciata a {payload.get('announced_to', 0)} destinatari"
            )
            if release.get("manual_name"):
                print(
                    f"variante manuale: {release.get('manual_name')} "
                    f"({release.get('manual_size_bytes')} byte, "
                    f"sha256 {str(release.get('manual_sha256'))[:16]}…)"
                )
            print(
                "I nodi accoppiati la ricevono nell'heartbeat; con updates.mode=stage "
                "la scaricano e verificano in automatico."
            )
        return 0
    if args.subcommand == "unpublish":
        payload = _request("DELETE", f"/api/releases/{args.version}")
        if getattr(args, "json", False):
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"Release {payload.get('removed')} ritirata: non viene piu' annunciata agli hub.")
        return 0
    view = _request("GET", "/api/releases")
    if getattr(args, "json", False):
        print(json.dumps(view, ensure_ascii=False, indent=2))
        return 0
    print(f"Versione corrente: {view.get('current_version')} · modalità update: {view.get('updates_mode')}")
    if view.get("copies_dir"):
        copies = ", ".join(view.get("pc_copies") or []) or "nessuna"
        print(f"Copie locali sul PC: {view['copies_dir']} ({copies}; 'latest' sempre aggiornata)")
    latest = view.get("latest") or {}
    if latest:
        flag = "AGGIORNAMENTO DISPONIBILE" if view.get("update_available") else "aggiornato"
        print(
            f"Ultima release: {latest.get('version')} ({latest.get('channel')}, "
            f"{latest.get('published_at')}) · {flag}"
        )
    else:
        print("Nessuna release pubblicata: usa 'meshai release publish <versione> --artifact <file>'.")
    for item in view.get("releases") or []:
        print(
            f"  - {item.get('version')} · {item.get('channel')} · {item.get('artifact_name')} "
            f"· {item.get('size_bytes')} byte · {str(item.get('sha256'))[:12]}…"
        )
        if item.get("manual_name"):
            print(
                f"    variante manuale: {item.get('manual_name')} "
                f"· {item.get('manual_size_bytes')} byte "
                f"· {str(item.get('manual_sha256'))[:12]}…"
            )
    return 0


def cmd_update(args: argparse.Namespace) -> int:
    """Aggiornamento del nodo: stato e applicazione dell'artefatto in staging."""
    from ..updates import apply_staged_update, update_view

    paths = resolve_paths()
    if args.subcommand == "apply":
        state = apply_staged_update(paths)
        if getattr(args, "json", False):
            print(json.dumps(state, ensure_ascii=False, indent=2))
        else:
            print(f"Stato aggiornamento: {state.get('status')} · versione {state.get('version')}")
            if state.get("restart_required"):
                print("Riavvia il nodo per usare la nuova versione.")
        return 0 if state.get("status") in ("installed", "ready") else 1
    view = update_view(paths)
    if getattr(args, "json", False):
        print(json.dumps(view, ensure_ascii=False, indent=2))
        return 0
    print(
        f"Versione {view.get('current_version')} · ultima annunciata {view.get('latest_version') or '—'} "
        f"· stato {view.get('status')} · modalità {view.get('mode')}"
    )
    if view.get("update_available"):
        print("Aggiornamento disponibile: il nodo lo scarica dall'hub (updates.mode).")
    if view.get("restart_required"):
        print("Riavvio richiesto per completare l'aggiornamento.")
    return 0


def _ensure_console() -> None:
    """Avvio senza console (pythonw/scorciatoia): stdout/stderr su file di log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    try:
        logs_dir = resolve_paths().logs_dir
        logs_dir.mkdir(parents=True, exist_ok=True)
        stream = open(logs_dir / "cli-console.log", "a", encoding="utf-8", buffering=1)
    except OSError:  # pragma: no cover - ripiego su temp
        import tempfile

        try:
            stream = open(
                Path(tempfile.gettempdir()) / "meshai-console.log",
                "a",
                encoding="utf-8",
                buffering=1,
            )
        except OSError:  # pragma: no cover - niente da fare
            return
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def cmd_install(args: argparse.Namespace) -> int:
    """Installa avvio automatico all'accesso e icona sul desktop."""
    from ..platform import services, shortcuts

    payload: dict[str, Any] = {}
    if not args.no_autostart:
        payload["autostart"] = services.install("hub")
    if not args.no_desktop:
        payload["desktop"] = shortcuts.create_desktop_shortcut()
    ok = all(
        bool(item.get("ok"))
        for item in payload.values()
        if isinstance(item, dict)
    )
    payload["ok"] = ok
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        autostart = payload.get("autostart") or {}
        desktop = payload.get("desktop") or {}
        if autostart:
            mode = autostart.get("mode") or "?"
            print(
                f"{'[ OK ]' if autostart.get('ok') else '[ERR ]'} avvio automatico "
                f"({mode}): {autostart.get('task') or autostart.get('path') or autostart.get('error') or ''}"
            )
        if desktop:
            print(
                f"{'[ OK ]' if desktop.get('ok') else '[ERR ]'} icona desktop: "
                f"{desktop.get('path') or desktop.get('error') or ''}"
            )
        if args.no_autostart:
            print("[INFO] avvio automatico non modificato (--no-autostart)")
        if args.no_desktop:
            print("[INFO] icona desktop non modificata (--no-desktop)")
        print(
            "MeshAI parte all'accesso e si apre dal desktop."
            if ok
            else "Alcune operazioni non sono riuscite: vedi sopra."
        )
        if ok:
            print("Suggerimento: `meshai start` per avviarlo subito, `meshai uninstall` per rimuovere tutto.")
    if args.start and ok:
        shortcuts.launch_now()
    return 0 if ok else 1


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Rimuove avvio automatico e icona desktop (dati e modelli restano)."""
    from ..platform import services, shortcuts

    payload = {
        "autostart": services.uninstall("hub"),
        "desktop": shortcuts.remove_desktop_shortcut(),
    }
    payload["ok"] = True
    if getattr(args, "json", False):
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        removed = (payload["desktop"] or {}).get("removed") or []
        print("[ OK ] avvio automatico rimosso" if payload["autostart"].get("ok") else "[WARN] avvio automatico non rimosso")
        print(f"[ OK ] scorciatoie rimosse: {len(removed)}" if removed else "[INFO] nessuna scorciatoia presente")
        print("Dati, modelli e configurazione non sono stati toccati.")
    return 0


def cmd_service(args: argparse.Namespace) -> int:
    from ..platform import services

    if args.subcommand == "install":
        result = services.install(args.role)
    elif args.subcommand == "uninstall":
        result = services.uninstall(args.role)
    else:
        result = services.status(args.role)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meshai",
        description=f"{APP_NAME} {__version__}: un'unica AI locale distribuita sui tuoi computer.",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_version = sub.add_parser("version", help="versione e protocollo")
    p_version.add_argument("--json", action="store_true")
    p_version.set_defaults(func=cmd_version)

    p_start = sub.add_parser("start", help="avvia hub + GUI locale")
    p_start.add_argument("--port", type=int, default=None)
    p_start.add_argument("--no-browser", action="store_true")
    p_start.add_argument("--home", default=None, help="directory dati alternativa")
    p_start.set_defaults(func=cmd_start)

    p_node = sub.add_parser("node", help="avvia l'agente nodo")
    p_node.add_argument("--hub", default=None, help="es. http://192.168.1.10:8789")
    p_node.add_argument("--code", default=None, help="codice di accoppiamento a 8 cifre")
    p_node.add_argument("--host", default=None)
    p_node.add_argument("--port", type=int, default=None)
    p_node.add_argument(
        "--service",
        action="store_true",
        help="modalita' servizio di sistema (avvio automatico, nessun terminale)",
    )
    p_node.set_defaults(func=cmd_node)

    p_pair = sub.add_parser(
        "pair",
        help="accoppia questo nodo: automatico in locale, codice per il remoto",
    )
    p_pair.add_argument("--hub", default=None, help="es. http://192.168.1.10:8789")
    p_pair.add_argument("--code", default=None, help="codice a 8 cifre (solo remoto)")
    p_pair.add_argument(
        "--uri",
        default=None,
        help="URI/QR dell'hub (meshai://pair?host=...&code=...&fp=...)",
    )
    p_pair.add_argument(
        "--fingerprint",
        default=None,
        help="impronta attesa dell'hub (anti-MITM, dal QR)",
    )
    p_pair.set_defaults(func=cmd_pair)

    p_status = sub.add_parser("status", help="stato hub, nodi e job")
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=cmd_status)

    p_models = sub.add_parser("models", help="catalogo, download, import, verifica")
    models_sub = p_models.add_subparsers(dest="subcommand", required=True)
    m_list = models_sub.add_parser("list")
    m_list.add_argument("--json", action="store_true")
    m_list.set_defaults(func=cmd_models)
    m_download = models_sub.add_parser("download")
    m_download.add_argument("model_id")
    m_download.add_argument("--accept-license", action="store_true")
    m_download.set_defaults(func=cmd_models)
    m_import = models_sub.add_parser("import")
    m_import.add_argument("path")
    m_import.add_argument("--license", default="sconosciuta")
    m_import.set_defaults(func=cmd_models)
    m_verify = models_sub.add_parser("verify")
    m_verify.add_argument("model_id")
    m_verify.set_defaults(func=cmd_models)

    p_plan = sub.add_parser("plan", help="dry-run della topologia e dei motivi")
    p_plan.add_argument("--model", required=True)
    p_plan.add_argument("--ctx", type=int, default=None)
    p_plan.add_argument("--json", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_chat = sub.add_parser("chat", help="prova rapida in streaming dal terminale")
    p_chat.add_argument("--model", required=True)
    p_chat.add_argument("prompt")
    p_chat.add_argument("--stream", action="store_true")
    p_chat.add_argument("--max-tokens", type=int, default=256)
    p_chat.add_argument("--temperature", type=float, default=0.7)
    p_chat.set_defaults(func=cmd_chat)

    p_jobs = sub.add_parser("jobs", help="job: list, status, stop, kill")
    jobs_sub = p_jobs.add_subparsers(dest="subcommand", required=True)
    j_list = jobs_sub.add_parser("list")
    j_list.add_argument("--limit", type=int, default=20)
    j_list.add_argument("--json", action="store_true")
    j_list.set_defaults(func=cmd_jobs)
    for name in ("status", "stop", "kill"):
        j_cmd = jobs_sub.add_parser(name)
        j_cmd.add_argument("job_id")
        j_cmd.add_argument("--json", action="store_true")
        j_cmd.set_defaults(func=cmd_jobs)

    p_bench = sub.add_parser("bench", help="benchmark ripetibile con baseline")
    p_bench.add_argument("--model", required=True)
    p_bench.add_argument("--repeat", type=int, default=1)
    p_bench.set_defaults(func=cmd_bench)

    p_diag = sub.add_parser("diag", help="diagnosi con semafori e rimedi")
    p_diag.add_argument("--json", action="store_true")
    p_diag.add_argument("--fix", action="store_true", help="applica i rimedi automatici disponibili")
    p_diag.set_defaults(func=cmd_diag)

    p_scan = sub.add_parser(
        "scan", help="scansiona la rete locale: host, MeshAI e latenza"
    )
    p_scan.add_argument(
        "--cidr",
        action="append",
        default=None,
        help="sottorete da scansionare (default: LAN principale), es. 192.168.1.0/24",
    )
    p_scan.add_argument("--timeout-ms", type=int, default=350, help="timeout del singolo probe")
    p_scan.add_argument("--no-icmp", action="store_true", help="solo TCP, senza ping")
    p_scan.add_argument("--all", action="store_true", help="mostra anche gli host non raggiungibili")
    p_scan.add_argument("--json", action="store_true")
    p_scan.set_defaults(func=cmd_scan)

    p_release = sub.add_parser("release", help="release in LAN e aggiornamenti dei nodi")
    release_sub = p_release.add_subparsers(dest="subcommand", required=True)
    r_list = release_sub.add_parser("list", help="release pubblicate e stato")
    r_list.add_argument("--json", action="store_true")
    r_list.set_defaults(func=cmd_release)
    r_publish = release_sub.add_parser("publish", help="pubblica una nuova release")
    r_publish.add_argument("version", help="versione X.Y.Z")
    r_publish.add_argument("--artifact", required=True, help="wheel/pacchetto della release (auto installante)")
    r_publish.add_argument(
        "--manual",
        default=None,
        help="eseguibile unico della stessa release (variante da installare a mano)",
    )
    r_publish.add_argument("--channel", choices=["stable", "patch"], default="stable")
    r_publish.add_argument("--notes", default="", help="note della release")
    r_publish.add_argument("--json", action="store_true")
    r_publish.set_defaults(func=cmd_release)
    r_unpublish = release_sub.add_parser("unpublish", help="ritira una release")
    r_unpublish.add_argument("version", help="versione X.Y.Z")
    r_unpublish.add_argument("--json", action="store_true")
    r_unpublish.set_defaults(func=cmd_release)

    p_update = sub.add_parser("update", help="aggiornamento del nodo (stato/apply)")
    update_sub = p_update.add_subparsers(dest="subcommand", required=True)
    for name in ("status", "apply"):
        u_cmd = update_sub.add_parser(name)
        u_cmd.add_argument("--json", action="store_true")
        u_cmd.set_defaults(func=cmd_update)

    p_install = sub.add_parser(
        "install",
        help="avvio automatico all'accesso + icona sul desktop",
    )
    p_install.add_argument("--no-autostart", action="store_true", help="non toccare l'avvio automatico")
    p_install.add_argument("--no-desktop", action="store_true", help="non creare l'icona sul desktop")
    p_install.add_argument("--start", action="store_true", help="avvia MeshAI subito dopo")
    p_install.add_argument("--json", action="store_true")
    p_install.set_defaults(func=cmd_install)

    p_uninstall = sub.add_parser(
        "uninstall",
        help="rimuove avvio automatico e icona dal desktop",
    )
    p_uninstall.add_argument("--json", action="store_true")
    p_uninstall.set_defaults(func=cmd_uninstall)

    p_service = sub.add_parser("service", help="servizio di sistema (hub|node)")
    service_sub = p_service.add_subparsers(dest="subcommand", required=True)
    for name in ("install", "uninstall", "status"):
        s_cmd = service_sub.add_parser(name)
        s_cmd.add_argument("--role", choices=["hub", "node"], default="node")
        s_cmd.set_defaults(func=cmd_service)

    return parser


def main(argv: list[str] | None = None) -> int:
    _ensure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except MeshError as exc:
        _print_error(exc)
        return 1
    except KeyboardInterrupt:  # pragma: no cover
        print("\ninterrotto", file=sys.stderr)
        return 130
    except Exception as exc:  # pragma: no cover - difensivo
        print(f"ERRORE inatteso: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
