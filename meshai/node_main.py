"""Entry point del pacchetto `node` (PyInstaller/servizio) senza la CLI completa."""

from __future__ import annotations

import sys


def main() -> int:
    from .paths import resolve_paths
    from .config import load_config
    from .node_agent import run_node

    paths = resolve_paths()
    config = load_config(paths)
    argv = sys.argv[1:]
    hub = None
    code = None
    index = 0
    while index < len(argv):
        token = argv[index]
        if token in ("--hub",) and index + 1 < len(argv):
            hub = argv[index + 1]
            index += 2
            continue
        if token in ("--code",) and index + 1 < len(argv):
            code = argv[index + 1]
            index += 2
            continue
        index += 1
    try:
        return run_node(config, paths, hub_url=hub, code=code)
    except Exception as exc:  # pragma: no cover
        print(f"errore fatale del nodo: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
