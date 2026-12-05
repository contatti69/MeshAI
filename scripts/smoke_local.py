#!/usr/bin/env python3
"""Smoke test E2E locale: hub + nodo + **auto-autenticazione** + job + chat + stop.

Avvia due processi MeshAI reali su questa macchina (home temporanee, porte
dedicate). Il nodo viene fatto partire con `--hub` e **senza codice**: deve
autenticarsi da solo (stesso PC = loopback), comparire `online` senza alcuna
approvazione manuale e ricevere i job. Poi crea un job col modello demo simulato,
chiede una chat (stream e non-stream), ferma il job e verifica che non restino
processi o porte orfane.

Uso:  python scripts/smoke_local.py [--keep]
Exit 0 = tutto ok. Le misure sono del motore simulato (`source=simulated`).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

GUI_PORT = 18788
CONTROL_PORT = 18789
NODE_PORT = 18790
REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

FAILED: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILED.append(name)


def write_config(home: Path, *, role: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    if role == "hub":
        content = f"""
[app]
language = "it"
theme = "dark"
tray = false
open_browser = false

[network]
gui_host = "127.0.0.1"
gui_port = {GUI_PORT}
control_host = "loopback"
control_port = {CONTROL_PORT}
node_host = "loopback"
node_port = {NODE_PORT}
rpc_transport = "clear"
mdns = false
tls = false
rpc_base_port = 59052
rpc_port_count = 16
heartbeat_interval_s = 1
node_timeout_s = 6

[engine]
backend = "auto"
margin_vram = 0.15
ctx_default = 4096
"""
    else:
        content = f"""
[app]
language = "it"
tray = false
open_browser = false

[network]
gui_port = {GUI_PORT}
control_host = "loopback"
control_port = {CONTROL_PORT}
node_host = "loopback"
node_port = {NODE_PORT}
rpc_transport = "clear"
heartbeat_interval_s = 1

[engine]
backend = "auto"
"""
    (home / "config.toml").write_text(content, encoding="utf-8")


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
            return True
        except OSError:
            return False


def wait_http(url: str, *, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=1.5).status_code < 500:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    return False


def wait_until(predicate, *, timeout: float = 30.0, interval: float = 0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="non cancellare le home temporanee")
    args = parser.parse_args()

    for host, port in (("127.0.0.1", GUI_PORT), ("127.0.0.1", CONTROL_PORT), ("127.0.0.1", NODE_PORT)):
        if not port_free(host, port):
            print(f"porta {port} occupata: liberala prima del test")
            return 2

    base = Path(tempfile.mkdtemp(prefix="meshai-smoke-"))
    print(f"home temporanee: {base}")
    hub_home = base / "hub"
    node_home = base / "node"
    write_config(hub_home, role="hub")
    write_config(node_home, role="node")
    env_hub = {
        **os.environ,
        "MESHAI_HOME": str(hub_home),
        "PYTHONIOENCODING": "utf-8",
        # lo smoke test non deve scaricare engine pack / repository all'avvio
        "MESHAI_DISABLE_AUTO_ENGINE": "1",
    }
    env_node = {
        **os.environ,
        "MESHAI_HOME": str(node_home),
        "PYTHONIOENCODING": "utf-8",
        "MESHAI_DISABLE_AUTO_ENGINE": "1",
    }
    hub_log = (base / "hub.log").open("w", encoding="utf-8")
    node_log = (base / "node.log").open("w", encoding="utf-8")
    hub = subprocess.Popen(
        [PY, "-m", "meshai", "start", "--no-browser", "--port", str(GUI_PORT)],
        env=env_hub, stdout=hub_log, stderr=subprocess.STDOUT, cwd=str(REPO),
    )
    node = subprocess.Popen(
        [PY, "-m", "meshai", "node", "--hub", f"http://127.0.0.1:{CONTROL_PORT}"],
        env=env_node, stdout=node_log, stderr=subprocess.STDOUT, cwd=str(REPO),
    )
    hub_url = f"http://127.0.0.1:{GUI_PORT}"
    node_url = f"http://127.0.0.1:{NODE_PORT}"
    try:
        hub_ok = wait_http(f"{hub_url}/api/status")
        check("hub avviato", hub_ok, f"{hub_url}")
        node_ok = wait_http(f"{node_url}/node/health")
        check("nodo avviato", node_ok, f"{node_url}")
        if not hub_ok:
            hub_log.flush()
            content = (base / "hub.log").read_text(encoding="utf-8", errors="replace")
            print("--- log hub ---")
            print(content[-3000:])
            return 1
        if not node_ok:
            node_log.flush()
            print("--- log nodo ---")
            print((base / "node.log").read_text(encoding="utf-8", errors="replace")[-3000:])
            return 1
        status = httpx.get(f"{hub_url}/api/status", timeout=5).json()
        check("GUI locale risponde", status.get("role") == "hub", f"versione {status.get('version')}")
        check("motore dichiarato", "engine" in status, status.get("engine", {}).get("id", "?"))
        check("UI servita", "MeshAI" in httpx.get(f"{hub_url}/", timeout=5).text)
        i18n = httpx.get(f"{hub_url}/i18n/it.json", timeout=5).json()
        check("i18n servita", "nav" in i18n and "home" in i18n)

        # 1) autenticazione AUTOMATICA in locale: nessun codice, nessuna approvazione
        auto_node = wait_until(
            lambda: [
                n for n in httpx.get(f"{hub_url}/api/nodes", timeout=5).json()["nodes"]
                if n["id"] != "local-hub" and n["status"] == "online"
            ],
            timeout=40,
        )
        check("nodo autenticato automaticamente (senza codice)", bool(auto_node))
        node_id = auto_node[0]["id"] if auto_node else ""
        check("nodo approvato dall'hub", bool(auto_node and auto_node[0].get("approved")))
        node_health = httpx.get(f"{node_url}/node/health", timeout=5).json()
        check(
            "modalita' di accoppiamento auto-local",
            node_health.get("pairing_mode") == "auto-local",
            str(node_health.get("pairing_mode")),
        )

        # 2) heartbeat e salute del nodo
        online = wait_until(
            lambda: [
                n for n in httpx.get(f"{hub_url}/api/nodes", timeout=5).json()["nodes"]
                if n["id"] == node_id and n["status"] == "online"
            ],
            timeout=20,
        )
        check("nodo online via heartbeat", bool(online))
        node_home = httpx.get(f"{node_url}/", timeout=5).text
        check(
            "SAS mostrata sul nodo",
            "SAS" in node_home and "automatica" in node_home,
        )

        # 3) job + chat (motore simulato)
        models = httpx.get(f"{hub_url}/api/models", timeout=10).json()
        demo = [item for item in models["installed"] if item["id"] == "demo-simulato"]
        check("modello demo simulato presente", bool(demo))
        job = httpx.post(
            f"{hub_url}/api/jobs",
            json={"model_id": "demo-simulato", "ctx": 2048, "privacy": "lan"},
            timeout=120,
        )
        check("job distribuito creato", job.status_code == 200, job.text[:200])
        job_data = job.json()
        job_id = job_data.get("id", "")
        check("job in esecuzione", job_data.get("status") == "running", job_data.get("strategy", ""))
        check("topologia spiegata", bool((job_data.get("plan") or {}).get("explanation")))

        chat = httpx.post(
            f"{hub_url}/v1/chat/completions",
            json={
                "model": "demo-simulato",
                "messages": [{"role": "user", "content": "Spiega in due frasi cos'e' MeshAI."}],
                "max_tokens": 48,
                "stream": False,
            },
            timeout=180,
        )
        check("API OpenAI non-stream", chat.status_code == 200, chat.text[:120])
        body = chat.json()
        content = body["choices"][0]["message"]["content"]
        meta = body.get("meshai") or {}
        check("risposta non vuota", bool(content.strip()), content[:80])
        check("blocco mshai con job", bool(meta.get("job_id")), str(meta.get("source")))
        check("misure marcate simulate", meta.get("source") == "simulated", str(meta.get("tok_s")))

        # stream SSE
        chunks = 0
        with httpx.stream(
            "POST",
            f"{hub_url}/v1/chat/completions",
            json={
                "model": "demo-simulato",
                "messages": [{"role": "user", "content": "Conta da uno a cinque."}],
                "stream": True,
                "max_tokens": 32,
            },
            timeout=180,
        ) as stream:
            for line in stream.iter_lines():
                if line.startswith("data:") and "[DONE]" not in line:
                    chunks += 1
        check("API OpenAI streaming SSE", chunks > 1, f"{chunks} chunk")

        # 4) stop pulito
        stopped = httpx.post(f"{hub_url}/api/jobs/{job_id}/stop", timeout=60)
        check("stop job", stopped.status_code == 200, stopped.json().get("status", ""))
        report = httpx.get(f"{hub_url}/api/jobs/{job_id}/report?format=json", timeout=10)
        check("report del job", report.status_code == 200, f"{len(report.content)} byte")
        events = httpx.get(f"{hub_url}/api/jobs/{job_id}/events", timeout=10).json()["events"]
        kinds = [event["kind"] for event in events]
        check("traccia eventi del job", "job_stopped" in kinds, ",".join(kinds[-3:]))

        # 5) diag e assenza di orfani del motore
        diag = httpx.get(f"{hub_url}/api/diag", timeout=20).json()
        check("diagnosi risponde", "checks" in diag, f"{len(diag.get('checks', []))} controlli")
        try:
            import psutil

            engine_processes = [
                p.info.get("name") for p in psutil.process_iter(["name"])
                if (p.info.get("name") or "").lower() in {"llama-server", "rpc-server", "llama-server.exe", "rpc-server.exe"}
            ]
            check("nessun processo del motore orfano", not engine_processes, str(engine_processes))
        except ImportError:  # pragma: no cover
            print("[SKIP] psutil non disponibile: controllo orfani saltato")

        status_after = httpx.get(f"{hub_url}/api/status", timeout=5).json()
        check("nodi contati", status_after["nodes"]["total"] >= 2, json.dumps(status_after["nodes"]))
        check("nessun errore grave nei log hub", "Traceback" not in (hub_home / "logs" / "hub.log").read_text(encoding="utf-8", errors="replace") if (hub_home / "logs" / "hub.log").exists() else True)
    finally:
        for process in (node, hub):
            if process.poll() is None:
                process.terminate()
        for process in (node, hub):
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
        hub_log.close()
        node_log.close()
        if not args.keep:
            import shutil

            shutil.rmtree(base, ignore_errors=True)
    print()
    if FAILED:
        print(f"SMOKE FALLITO: {len(FAILED)} controlli — {FAILED}")
        return 1
    print("SMOKE OK: auto-auth locale (senza codice) -> job -> chat -> stop, nessun orfano; misure source=simulated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
