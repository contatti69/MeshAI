"""MeshAI - un'unica AI locale distribuita sui tuoi computer.

Modalita' `lan` (default): hub + nodi accoppiati nella stessa rete fiduciaria,
nessuna telemetria, nessun account. Le uniche connessioni verso Internet sono il
download verificato (sha256) del motore llama.cpp e l'elenco dei modelli dai
repository pubblici; entrambe si disattivano in configurazione e nessun dato
dell'utente viene inviato.
"""

from __future__ import annotations

__version__ = "0.3.0"
#: Versione del protocollo di controllo hub<->nodo (cap. 8 del prompt di progetto).
PROTOCOL_VERSION = 1
#: Nome visibile del prodotto.
APP_NAME = "MeshAI"
#: Identificativo usato per file, servizi e URL (senza spazi).
APP_ID = "meshai"

__all__ = ["__version__", "PROTOCOL_VERSION", "APP_NAME", "APP_ID"]
