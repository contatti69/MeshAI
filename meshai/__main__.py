"""Entry point per `python -m meshai` (esecuzione dai sorgenti, senza install)."""

from __future__ import annotations

import sys

from .cli.main import main

if __name__ == "__main__":
    sys.exit(main())
