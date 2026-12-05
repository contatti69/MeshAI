#!/usr/bin/env python3
"""Smoke test E2E locale: hub + nodo + **auto-autenticazione** (+ inferenza reale).

Avvia due processi MeshAI reali su questa macchina (home temporanee, porte
dedicate). Il nodo viene fatto partire con `--hub` e **senza codice**: deve
autenticarsi da solo (stesso PC = loopback), comparire `online` senza alcuna
approvazione manuale.

Due modalita':

* **default (senza motore)**: verifica la rete (auto-auth, heartbeat, UI) e la
  regola "nessuna risposta simulata": senza engine pack il motore llama.cpp e'
  dichiarato non disponibile e nessuna richiesta crea un modello implicito.
* **`--live`**: usa un engine pack llama.cpp reale e un modello GGUF reale
  (percorsi da `--engine-dir`/`--model` o dagli ambienti standard), importa il
  modello senza copiarlo, esegue job + chat (non-stream e SSE) e misura i tok/s
  (`source=measured`), poi ferma il job e verifica che non restino orfani.

Uso:
  python scripts/smoke_local.py                 # rete + rifiuto senza motore
  python scripts/smoke_local.py --live          # + inferenza reale (llama.cpp)
Exit 0 = tutto ok.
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
from pathlib import Path

import httpx

GUI_PORT = 18788
CONTROL_PORT = 18789
NODE_PORT = 18790
REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

FAILED: list[str] = []
SKIPPED: list[str] = []
ENGINE_NAMES = {"llama-server", "rpc-server", "llama-server.exe", "rpc-server.exe"}


def engine_pids() -> set[int]:
    """PID dei processi del motore gia' presenti/avviati su questa macchina."""
    try:
        import psutil
    except ImportError:  # pragma: no cover
        return set()
    found: set[int] = set()
    for process in psutil.process_iter(["pid", "name"]):
        if (process.info.get("name") or "").lower() in ENGINE_NAMES:
            found.add(int(process.info["pid"]))
    return found


def check(name: str, condition: bool, detail: str = "") -> None:
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        FAILED.append(name)


def skip(name: str, detail: str = "") -> None:
    print(f"[SKIP] {name}" + (f" — {detail}" if detail else ""))
    SKIPPED.append(name)


def write_config(home: Path, *, role: str, engine_dir: Path | None = None) -> None:
    home.mkdir(parents=True, exist_ok=True)
    engine_lines = 'backend = "auto"\n'
    if engine_dir is not None:
        # nessun download durante lo smoke: si usa il pack gia' installato
        # (TOML: barre normali, i backslash sono sequenze di escape)
        engine_path = str(engine_dir).replace("\\", "/")
        engine_lines += (
            f'engine_dir = "{engine_path}"\n'
            "auto_install = false\n"
            "update_check = false\n"
        )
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
{engine_lines}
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
{engine_lines}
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


# ---------------------------------------------------------------------------
# ricerca del motore/pesi reali per la modalita' --live
# ---------------------------------------------------------------------------
def _engine_binaries_present(directory: Path) -> bool:
    return any((directory / name).is_file() for name in ("llama-server.exe", "llama-server"))


def _normalize_engine_dir(path: Path) -> Path:
    """Accetta sia la cartella degli engine pack sia quella di un singolo pack."""
    return path.parent if _engine_binaries_present(path) else path


def _default_engine_dir() -> Path | None:
    env = os.environ.get("MESHAI_LIVE_ENGINE_DIR")
    candidates = [Path(env)] if env else []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "MeshAI" / "engine")
    candidates.append(Path.home() / ".local" / "share" / "meshai" / "engine")
    for root in candidates:
        if not root.is_dir():
            continue
        if _engine_binaries_present(root):
            return _normalize_engine_dir(root)
        for pack in sorted(root.iterdir(), reverse=True):
            if pack.is_dir() and _engine_binaries_present(pack):
                return root
    return None


def _first_gguf(root: Path) -> Path | None:
    if not root.is_dir():
        return None
    for candidate in sorted(root.rglob("*.gguf")):
        if candidate.is_file() and candidate.stat().st_size > 1_000_000:
            return candidate
    return None


def _default_model_file() -> Path | None:
    env = os.environ.get("MESHAI_LIVE_MODEL")
    if env:
        path = Path(env).expanduser()
        return path if path.is_file() else None
    return _first_gguf(Path.home() / "MeshAI" / "models")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", action="store_true", help="non cancellare le home temporanee")
    parser.add_argument("--live", action="store_true", help="esegue anche l'inferenza reale")
    parser.add_argument("--engine-dir", default="", help="cartella dell'engine pack (modalita' --live)")
    parser.add_argument("--model", default="", help="file GGUF reale (modalita' --live)")
    args = parser.parse_args()

    live_engine: Path | None = None
    live_model: Path | None = None
    if args.live:
        if args.engine_dir:
            live_engine = _normalize_engine_dir(Path(args.engine_dir).expanduser())
        else:
            live_engine = _default_engine_dir()
        if args.model:
            live_model = Path(args.model).expanduser()
        else:
            live_model = _default_model_file()
        if live_engine is None:
            print("--live: nessun engine pack llama.cpp trovato (usa --engine-dir)")
            return 2
        if live_model is None:
            print("--live: nessun modello GGUF reale trovato (usa --model)")
            return 2
        print(f"live: engine {live_engine} · modello {live_model}")

    for host, port in (("127.0.0.1", GUI_PORT), ("127.0.0.1", CONTROL_PORT), ("127.0.0.1", NODE_PORT)):
        if not port_free(host, port):
            print(f"porta {port} occupata: liberala prima del test")
            return 2

    base = Path(tempfile.mkdtemp(prefix="meshai-smoke-"))
    print(f"home temporanee: {base}")
    # processi del motore gia' attivi (altri job dell'utente): non sono orfani
    # di questo smoke e non vanno toccati
    pre_engine = engine_pids()
    hub_home = base / "hub"
    node_home = base / "node"
    write_config(hub_home, role="hub", engine_dir=live_engine)
    write_config(node_home, role="node", engine_dir=live_engine)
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
        check("motore dichiarato", (status.get("engine") or {}).get("id") == "llamacpp", str((status.get("engine") or {}).get("id")))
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

        # 3) motore: stato reale (mai simulato)
        engine = status.get("engine") or {}
        engine_view = httpx.get(f"{hub_url}/api/engine", timeout=10).json()
        model_id = ""
        if live_model is not None:
            check("engine pack reale rilevato", engine.get("available") is True, str(engine.get("build_id")))
            check("motore da engine pack", engine.get("source") == "engine-pack", str(engine.get("source")))
            imported = httpx.post(
                f"{hub_url}/api/models/import",
                json={"path": str(live_model), "copy_local": False, "license": "test"},
                timeout=120,
            )
            check("modello reale importato", imported.status_code == 200, imported.text[:200])
            model_id = ((imported.json() or {}).get("model") or {}).get("id", "")
            check("id modello ottenuto", bool(model_id), model_id)
        else:
            check("nessun engine pack: motore non disponibile", engine.get("available") is False, str(engine.get("source")))
            check("installer pronto per il prossimo avvio", engine_view.get("auto_install") is True)
            installed_models = httpx.get(f"{hub_url}/api/models", timeout=10).json().get("installed") or []
            check("nessun modello fittizio installato", not installed_models, str([m.get("id") for m in installed_models]))
            implicit = httpx.post(
                f"{hub_url}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": "ciao"}]},
                timeout=30,
            )
            check(
                "nessun modello implicito (niente demo)",
                implicit.status_code == 404 and implicit.json().get("error", {}).get("code") == "E_MODEL_NOT_FOUND",
                implicit.text[:160],
            )
            diag = httpx.get(f"{hub_url}/api/diag", timeout=30).json()
            engine_check = [c for c in diag.get("checks", []) if c.get("id") == "engine"]
            check(
                "diagnosi: motore da installare",
                bool(engine_check) and engine_check[0].get("status") in {"warn", "error"},
                (engine_check[0].get("title") if engine_check else "controllo assente"),
            )
            skip("job + chat reali", "nessun engine pack: usa --live per l'inferenza reale")

        # 4) inferenza reale (solo --live)
        job_id = ""
        if model_id:
            job = httpx.post(
                f"{hub_url}/api/jobs",
                json={"model_id": model_id, "ctx": 2048, "privacy": "lan"},
                timeout=300,
            )
            check("job creato con llama.cpp", job.status_code == 200, job.text[:200])
            job_data = job.json() if job.status_code == 200 else {}
            job_id = job_data.get("id", "")
            if job_id:
                check("job in esecuzione", job_data.get("status") == "running", str(job_data.get("strategy")))
                check("topologia spiegata", bool((job_data.get("plan") or {}).get("explanation")))

            chat = httpx.post(
                f"{hub_url}/v1/chat/completions",
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": "Rispondi in una frase: cos'e' MeshAI?"}],
                    "max_tokens": 48,
                    "stream": False,
                },
                timeout=300,
            )
            check("API OpenAI non-stream", chat.status_code == 200, chat.text[:160])
            if chat.status_code == 200:
                body = chat.json()
                content = body["choices"][0]["message"]["content"]
                meta = body.get("meshai") or {}
                check("risposta non vuota", bool(content.strip()), content[:80])
                check("blocco meshai con job", bool(meta.get("job_id")), str(meta.get("source")))
                check("misure reali (source=measured)", meta.get("source") == "measured", str(meta.get("source")))
                check("tok/s misurati", (meta.get("tok_s") or 0) > 0, str(meta.get("tok_s")))
            else:
                skip("risposta e misure", "chat non riuscita")

            chunks = 0
            with httpx.stream(
                "POST",
                f"{hub_url}/v1/chat/completions",
                json={
                    "model": model_id,
                    "messages": [{"role": "user", "content": "Conta da uno a cinque."}],
                    "stream": True,
                    "max_tokens": 32,
                },
                timeout=300,
            ) as stream:
                for line in stream.iter_lines():
                    if line.startswith("data:") and "[DONE]" not in line:
                        chunks += 1
            check("API OpenAI streaming SSE", chunks > 1, f"{chunks} chunk")

            if job_id:
                stopped = httpx.post(f"{hub_url}/api/jobs/{job_id}/stop", timeout=120)
                check("stop job", stopped.status_code == 200, str(stopped.json().get("status", "")))
                report = httpx.get(f"{hub_url}/api/jobs/{job_id}/report?format=json", timeout=30)
                check("report del job", report.status_code == 200, f"{len(report.content)} byte")
                events = httpx.get(f"{hub_url}/api/jobs/{job_id}/events", timeout=10).json()["events"]
                kinds = [event["kind"] for event in events]
                check("traccia eventi del job", "job_stopped" in kinds, ",".join(kinds[-3:]))

            # la chat crea un job "caldo" con il ctx di default: si fermano
            # tutti i job attivi, come fa l'utente, prima di controllare gli orfani
            def _active_jobs() -> list[dict]:
                return [
                    job for job in httpx.get(f"{hub_url}/api/jobs?limit=50", timeout=10).json().get("jobs", [])
                    if job.get("status") in {"running", "preparing", "stopping"}
                ]

            for active_job in _active_jobs():
                httpx.post(f"{hub_url}/api/jobs/{active_job['id']}/stop", timeout=120)
            remaining_jobs = _active_jobs()
            check("nessun job attivo dopo lo stop", not remaining_jobs, str([j.get("id") for j in remaining_jobs]))

        # 5) diag e assenza di orfani del motore
        diag = httpx.get(f"{hub_url}/api/diag", timeout=30).json()
        check("diagnosi risponde", "checks" in diag, f"{len(diag.get('checks', []))} controlli")
        if live_model is not None:
            import psutil  # noqa: F401 - solo per il controllo orfani

            # lo stop e' graceful (WM_CLOSE): il processo puo' impiegare
            # qualche secondo a uscire, si attende invece di fallire subito
            deadline = time.time() + 20
            while time.time() < deadline and (engine_pids() - pre_engine):
                time.sleep(0.5)
            new_processes = engine_pids() - pre_engine
            check("nessun processo del motore orfano", not new_processes, str(sorted(new_processes)))

        status_after = httpx.get(f"{hub_url}/api/status", timeout=5).json()
        check("nodi contati", status_after["nodes"]["total"] >= 2, json.dumps(status_after["nodes"]))
        if (hub_home / "logs" / "hub.log").exists():
            hub_text = (hub_home / "logs" / "hub.log").read_text(encoding="utf-8", errors="replace")
            check("nessun errore grave nei log hub", "Traceback" not in hub_text)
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
        # un controllo fallito a meta' puo' lasciare un job "caldo": si chiudono
        # solo i processi del motore nati durante questo smoke (non quelli utente)
        leftovers = engine_pids() - pre_engine
        for pid in leftovers:
            try:
                from meshai.platform import terminate_process_tree

                terminate_process_tree(pid, force=True, timeout=10)
            except Exception:  # pragma: no cover - best effort
                pass
        if not args.keep:
            import shutil

            shutil.rmtree(base, ignore_errors=True)
    print()
    if FAILED:
        print(f"SMOKE FALLITO: {len(FAILED)} controlli — {FAILED}")
        return 1
    mode = "inferenza reale llama.cpp" if live_model is not None else "senza motore (nessuna risposta simulata)"
    print(f"SMOKE OK: auto-auth locale (senza codice) -> nodo online -> {mode}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
