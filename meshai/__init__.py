"""MeshAI - un'unica AI locale distribuita sui tuoi computer.

Modalita' `lan` (default): hub + nodi accoppiati nella stessa rete fiduciaria,
nessun contatto con Internet, nessuna telemetria, nessun account.
"""

from __future__ import annotations

__version__ = "0.2.10"
#: Versione del protocollo di controllo hub<->nodo (cap. 8 del prompt di progetto).
PROTOCOL_VERSION = 1
#: Nome visibile del prodotto.
APP_NAME = "MeshAI"
#: Identificativo usato per file, servizi e URL (senza spazi).
APP_ID = "meshai"

__all__ = ["__version__", "PROTOCOL_VERSION", "APP_NAME", "APP_ID"]
