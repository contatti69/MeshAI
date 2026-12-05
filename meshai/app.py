"""Avvio dell'hub: GUI locale + control plane in un unico processo (cap. 4.2/10).

Due server uvicorn sullo stesso event loop:
* GUI/API su `127.0.0.1:8788` (mai esposta in LAN);
* control plane sull'interfaccia privata `:8789` (solo modalita' lan).

Se la porta della GUI e' gia' occupata da un MeshAI vivo, non si avvia un secondo
hub: si apre il browser su quello esistente (nessun avvio silenzioso altrove).
"""

from __future__ import annotations

import asyncio
import sys
import webbrowser

import httpx
import uvicorn

from . import APP_NAME, __version__
from .api.app import create_hub_app
from .api.control import create_control_app
from .config import Config, load_config
from .errors import MeshError
from .hub import build_hub, port_is_free
from .logging_setup import get_logger, setup_logging
from .paths import Paths, resolve_paths

logger = get_logger("meshai.app")


def _existing_hub(host: str, port: int) -> bool:
    try:
        response = httpx.get(f"http://{host}:{port}/api/status", timeout=1.5)
        return response.status_code == 200 and "meshai" in response.text.lower()
    except httpx.HTTPError:
        return False


def run_hub(
    config: Config | None = None,
    paths: Paths | None = None,
    *,
    gui_port: int | None = None,
    open_browser: bool = True,
) -> int:
    """Avvia l'hub e blocca fino alla chiusura (Ctrl+C = stop pulito)."""
    paths = paths or resolve_paths()
    config = config or load_config(paths)
    setup_logging(paths, component="hub")
    port = int(gui_port or config.network.gui_port)
    host = config.network.gui_host
    url = f"http://{host}:{port}/"
    if not port_is_free(host, port):
        if _existing_hub(host, port):
            print(f"{APP_NAME} e' gia' in esecuzione: {url}")
            if open_browser:
                webbrowser.open(url)
            return 0
        raise MeshError(
            "E_PORT_IN_USE",
            detail=(
                f"la porta {port} e' occupata da un altro programma. "
                "Cambia porta in Impostazioni o avvia con --port <altra>."
            ),
        )
    if open_browser:
        # apri il browser solo dopo che il server e' pronto
        asyncio.get_event_loop_policy()
    print(f"{APP_NAME} {__version__} - GUI su {url}")
    print("control plane:", f"{config.network.control_host}:{config.network.control_port}")
    print("Premi Ctrl+C per fermare MeshAI (stop pulito di job e processi).")
    try:
        asyncio.run(_serve(config, paths, url, open_browser, port))
    except KeyboardInterrupt:  # pragma: no cover - gestito da uvicorn
        pass
    return 0


async def _serve(
    config: Config,
    paths: Paths,
    url: str,
    open_browser: bool,
    port: int | None = None,
) -> None:
    services = build_hub(config, paths)
    # il motore e' il cuore dell'app: anche quando il pack viene installato da
    # solo all'avvio (in background) la console dichiara l'esito, oltre al
    # progresso visibile nella Home e alle righe di log strutturate
    if services.engine_installer is not None:

        def _announce_engine_installed() -> None:
            info = services.refresh_engine_backend()
            build = info.build_id or info.version or ""
            if info.available:
                print(f"motore: llama.cpp {build} installato e attivo".rstrip())
            else:
                print(
                    "motore: installazione terminata ma il pack non e' eseguibile "
                    "(vedi Diagnosi)"
                )

        services.engine_installer.on_installed = _announce_engine_installed
    gui_app = create_hub_app(services)
    control_app = create_control_app(services)
    gui_server = uvicorn.Server(
        uvicorn.Config(
            gui_app,
            host=config.network.gui_host,
            port=int(port or config.network.gui_port),
            log_level="warning",
            access_log=False,
            lifespan="on",
        )
    )
    control_host = services.binds["control_host"]
    control_server = uvicorn.Server(
        uvicorn.Config(
            control_app,
            host=control_host,
            port=int(config.network.control_port),
            log_level="warning",
            access_log=False,
            lifespan="off",
        )
    )
    tasks = [
        asyncio.create_task(gui_server.serve(), name="gui-server"),
        asyncio.create_task(control_server.serve(), name="control-server"),
    ]
    for _ in range(100):
        if gui_server.started:
            break
        await asyncio.sleep(0.05)
    if not gui_server.started:
        for task in tasks:
            task.cancel()
        services.db.close()
        raise MeshError(
            "E_PORT_IN_USE",
            detail=f"impossibile avviare la GUI su {url}",
        )
    if open_browser:
        asyncio.get_running_loop().call_later(0.8, webbrowser.open, url)
    engine = services.engine_info
    install_state = (services.engine_install_summary().get("state") or {}).get("state")
    if engine.available:
        print(f"motore: llama.cpp {engine.build_id or engine.version or ''} attivo".rstrip())
    elif config.engine.auto_install:
        print(
            "motore: llama.cpp non ancora installato — il pacchetto verificato viene "
            "scaricato e attivato all'avvio (progresso nella Home della GUI)"
        )
    else:
        print(
            "motore: llama.cpp non ancora installato — la installazione automatica "
            "e' disattivata: usa Home > Installa motore"
        )
    logger.info(
        "hub avviato",
        extra={
            "component": "app",
            "detail": {
                "url": url,
                "control": f"{control_host}:{config.network.control_port}",
                "engine": engine.id,
                "engine_build": engine.build_id,
                "engine_available": engine.available,
                "engine_install_state": install_state,
                "mode": services.mode(),
            },
        },
    )
    try:
        await asyncio.gather(*tasks)
    finally:
        gui_server.should_exit = True
        control_server.should_exit = True


def main() -> int:
    """Entry point del pacchetto `hub` (PyInstaller) senza passare dalla CLI."""
    try:
        from .cli.main import main as cli_main

        return cli_main(["start", *sys.argv[1:]])
    except Exception as exc:  # pragma: no cover
        print(f"errore fatale all'avvio: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
