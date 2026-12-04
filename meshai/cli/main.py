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
            detail = str(error.get("message") or payload)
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
    import asyncio

    from ..node_agent import load_state, pair_node

    paths = resolve_paths()
    config = load_config(paths)
    state = load_state(config, paths)
    result = asyncio.run(pair_node(state, args.hub, args.code))
    print(f"Nodo {result['node_id']} ha chiesto di accoppiarsi a {result['hub_url']}")
    print(f"SAS da confrontare a voce: {result['sas']}")
    print("Stato: in attesa di approvazione dall'hub (pagina Nodi).")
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
    if payload.get("simulated"):
        print("NOTA: motore simulato attivo (source=simulated), non un modello reale")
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

    p_pair = sub.add_parser("pair", help="accoppia questo nodo a un hub")
    p_pair.add_argument("--code", required=True)
    p_pair.add_argument("--hub", required=True)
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

    p_service = sub.add_parser("service", help="servizio di sistema (hub|node)")
    service_sub = p_service.add_subparsers(dest="subcommand", required=True)
    for name in ("install", "uninstall", "status"):
        s_cmd = service_sub.add_parser(name)
        s_cmd.add_argument("--role", choices=["hub", "node"], default="node")
        s_cmd.set_defaults(func=cmd_service)

    return parser


def main(argv: list[str] | None = None) -> int:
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
