"""Errori tipizzati con codice stabile, testo i18n e rimedio copiabile (cap. 4.4/8.3).

Ogni errore esposto da API, CLI e GUI ha:
* un **codice stabile** (`E_*`) usato da test e client;
* un messaggio in italiano (default) e inglese;
* un **rimedio** concreto e copiabile (comando o azione in GUI);
* `retryable` per guidare i retry del control plane.

Nessun errore grezzo arriva all'utente: tutto passa da qui.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

#: lingua di default del prodotto
DEFAULT_LANG = "it"


@dataclass(frozen=True)
class ErrorInfo:
    code: str
    it: str
    en: str
    remediation_it: str
    remediation_en: str
    http_status: int = 400
    retryable: bool = False


def _e(
    code: str,
    it: str,
    en: str,
    remediation_it: str,
    remediation_en: str,
    *,
    status: int = 400,
    retryable: bool = False,
) -> ErrorInfo:
    return ErrorInfo(code, it, en, remediation_it, remediation_en, status, retryable)


ERRORS: dict[str, ErrorInfo] = {
    info.code: info
    for info in (
        _e("E_PAIR_INVALID", "Codice di accoppiamento non valido.", "Invalid pairing code.",
           "Controlla il codice di 8 cifre mostrato dall'hub e riprova.",
           "Check the 8-digit code shown by the hub and try again."),
        _e("E_PAIR_EXPIRED", "Codice di accoppiamento scaduto.", "Pairing code expired.",
           "Genera un nuovo codice nella pagina Home dell'hub.",
           "Generate a new code from the hub Home page.", status=410),
        _e("E_PAIR_ATTEMPTS", "Troppi tentativi di accoppiamento.", "Too many pairing attempts.",
           "Attendi 5 minuti oppure riavvia MeshAI sull'hub.",
           "Wait 5 minutes or restart MeshAI on the hub.", status=429),
        _e("E_AUTH", "Autenticazione del nodo non valida o assente.", "Missing or invalid node authentication.",
           "Rifai l'accoppiamento del nodo ('meshai pair --code <codice> --hub <ip>') e riprova.",
           "Pair the node again ('meshai pair --code <code> --hub <ip>') and retry.", status=401),
        _e("E_NODE_NOT_APPROVED", "Il nodo non e' ancora approvato dall'hub.", "Node is not approved by the hub yet.",
           "Approva il nodo dalla pagina Nodi dell'hub (porta 8788).",
           "Approve the node from the Nodes page of the hub (port 8788).", status=403),
        _e("E_NODE_NOT_FOUND", "Nodo sconosciuto.", "Unknown node.",
           "Accoppia il nodo dall'hub e riprova.", "Pair the node with the hub and retry.", status=404),
        _e("E_NODE_LOST", "Nodo non raggiungibile: heartbeat scaduto.", "Node unreachable: heartbeat timed out.",
           "Verifica che il nodo sia acceso e sulla stessa rete; poi riavvia il job.",
           "Check the node is on and on the same network, then restart the job.", status=503),
        _e("E_NODE_OFFLINE", "Nodo offline.", "Node offline.",
           "Ricollega il nodo e riprova.", "Reconnect the node and retry.", status=503),
        _e("E_HUB_OFFLINE", "Hub di MeshAI non raggiungibile.", "MeshAI hub unreachable.",
           "Avvia l'hub con 'meshai start' (o controlla la porta in Impostazioni) e riprova.",
           "Start the hub with 'meshai start' (or check the port in Settings) and retry.", status=503),
        _e("E_TIMEOUT", "Operazione scaduta.", "Operation timed out.",
           "Aumenta il timeout in Impostazioni o riprova.", "Increase the timeout in Settings or retry.",
           status=504, retryable=True),
        _e("E_VRAM_INSUFFICIENT", "VRAM/RAM insufficiente sul nodo per lo stage.", "Not enough VRAM/RAM on the node for the stage.",
           "Riduci il contesto (ctx) o il numero di layer sul nodo; in alternativa usa una topologia single-node.",
           "Lower the context (ctx) or the layers on that node, or use single-node.", status=507),
        _e("E_MODEL_META_MISSING", "Metadati GGUF mancanti: impossibile stimare la memoria.", "Missing GGUF metadata: cannot estimate memory.",
           "Reimporta il file GGUF con 'meshai models import <file>' oppure scarica il modello dal catalogo.",
           "Re-import the GGUF with 'meshai models import <file>' or download it from the catalog.", status=422),
        _e("E_CAPACITY_UNKNOWN", "Memoria disponibile del nodo non dichiarata.", "Node memory availability not reported.",
           "Il nodo deve riportare VRAM/RAM libera nell'heartbeat: riavvia l'agente nodo e controlla la Diagnosi.",
           "The node must report free VRAM/RAM in its heartbeat: restart the node agent and check Diagnostics.", status=422),
        _e("E_MODEL_NOT_FOUND", "Modello non trovato.", "Model not found.",
           "Controlla l'id con 'meshai models list'.", "Check the id with 'meshai models list'.", status=404),
        _e("E_MODEL_NOT_INSTALLED", "Il modello non e' installato localmente.", "Model is not installed locally.",
           "Scarica o importa il modello dalla pagina Modelli.", "Download or import the model from the Models page.", status=409),
        _e("E_MODEL_FILE_MISSING", "File del modello mancante su disco.", "Model file is missing on disk.",
           "Reimporta il modello o riscaricalo.", "Re-import or re-download the model.", status=409),
        _e("E_CHECKSUM_MISMATCH", "Checksum sha256 del file non corrispondente.", "File sha256 checksum mismatch.",
           "Elimina il file parziale e riscarica il modello.", "Delete the partial file and download the model again.", status=422),
        _e("E_CHECKSUM_UNAVAILABLE", "Checksum non disponibile: download rifiutato.", "Checksum unavailable: download refused.",
           "Verifica la connessione o importa il GGUF manualmente dopo aver controllato lo sha256.",
           "Check your connection or import the GGUF manually after verifying its sha256.", status=409),
        _e("E_DOWNLOAD_FAILED", "Download del modello fallito.", "Model download failed.",
           "Riprova: il download riprende da dove si era fermato.", "Retry: the download resumes where it stopped.",
           status=502, retryable=True),
        _e("E_DISK_SPACE", "Spazio su disco insufficiente.", "Not enough disk space.",
           "Libera spazio nella cartella modelli o scegline un'altra in Impostazioni.",
           "Free space in the models folder or pick another one in Settings.", status=507),
        _e("E_NOT_IMPLEMENTED", "Funzionalita' non disponibile in questa versione.", "Feature not available in this version.",
           "Consulta docs/ROADMAP.md: la funzione e' pianificata per una versione successiva.",
           "See docs/ROADMAP.md: the feature is planned for a later version.", status=501),
        _e("E_FEDERATION_DISABLED", "La modalita' federazione e' disattivata.", "Federation mode is disabled.",
           "La federazione appartiene alla Parte II ed e' spenta di default; nessuna esposizione a Internet.",
           "Federation is Part II and is off by default; no Internet exposure.", status=403),
        _e("E_QUOTA", "Quota del nodo esaurita.", "Node quota exhausted.",
           "Attendi la finestra di disponibilita' o alza la quota in Impostazioni.",
           "Wait for the availability window or raise the quota in Settings.", status=429),
        _e("E_SOVEREIGNTY", "Il nodo e' chiuso e non accetta job.", "The node is closed and does not accept jobs.",
           "Riapri il nodo dal proprietario o escludilo dal piano.",
           "Ask the owner to reopen the node or exclude it from the plan.", status=403),
        _e("E_RPC_POLICY", "Politica del data plane RPC non compatibile.", "Incompatible RPC data-plane policy.",
           "Allinea 'rpc_transport' su hub e nodi (clear solo in LAN fidata, tunnel fuori LAN).",
           "Align 'rpc_transport' on hub and nodes (clear only on trusted LAN, tunnel otherwise).", status=409),
        _e("E_BUILD_MISMATCH", "Build del motore diversa tra hub e nodo.", "Engine build mismatch between hub and node.",
           "Installa lo stesso engine pack (stesso build_id) su tutti i nodi.",
           "Install the same engine pack (same build_id) on every node.", status=409),
        _e("E_BACKEND_UNAVAILABLE", "Motore di inferenza non disponibile.", "Inference backend not available.",
           "Installa un engine pack dalla pagina Diagnosi ('meshai diag') oppure usa il motore simulato per le prove.",
           "Install an engine pack from the Diagnostics page ('meshai diag') or use the simulated engine for tests.",
           status=503),
        _e("E_PORT_IN_USE", "Porta gia' in uso.", "Port already in use.",
           "Cambia porta in Impostazioni o libera la porta indicata.",
           "Change the port in Settings or free the reported port.", status=409),
        _e("E_JOB_STATE", "Transizione di stato del job non valida.", "Invalid job state transition.",
           "Ricarica lo stato del job e riprova.", "Reload the job state and retry.", status=409),
        _e("E_JOB_NOT_FOUND", "Job non trovato.", "Job not found.",
           "Aggiorna la pagina Job e riprova.", "Refresh the Jobs page and retry.", status=404),
        _e("E_PLAN_FAILED", "Nessuna topologia valida per modello e nodi disponibili.", "No valid topology for the model and available nodes.",
           "Aggiungi un nodo con piu' memoria o riduci il contesto; 'meshai plan --model <id>' mostra i motivi per nodo.",
           "Add a node with more memory or lower the context; 'meshai plan --model <id>' shows per-node reasons.", status=409),
        _e("E_VALIDATION", "Configurazione non valida.", "Invalid configuration.",
           "Controlla i valori segnalati in Impostazioni.", "Check the highlighted values in Settings.", status=422),
        _e("E_UNSUPPORTED", "Richiesta non supportata.", "Unsupported request.",
           "Consulta l'API documentata in docs/PROTOCOL.md.", "See the API documented in docs/PROTOCOL.md.", status=501),
        _e("E_RATE_LIMITED", "Troppe richieste.", "Too many requests.",
           "Riduci la frequenza delle richieste.", "Slow down your requests.", status=429),
        _e("E_INTERNAL", "Errore interno di MeshAI.", "MeshAI internal error.",
           "Consulta i log in Impostazioni > Log e riprova.", "Check the logs in Settings > Logs and retry.", status=500),
    )
}


@dataclass
class MeshError(Exception):
    """Errore applicativo tipizzato, serializzabile per l'API."""

    code: str
    params: dict[str, Any] = field(default_factory=dict)
    detail: str | None = None

    def __post_init__(self) -> None:
        super().__init__(self.code)
        if self.code not in ERRORS:
            raise ValueError(f"codice errore sconosciuto: {self.code}")

    # -- proprieta' derivate -------------------------------------------------
    @property
    def info(self) -> ErrorInfo:
        return ERRORS[self.code]

    def message(self, lang: str = DEFAULT_LANG) -> str:
        text = self.info.it if lang == "it" else self.info.en
        try:
            return text.format(**self.params)
        except (KeyError, IndexError):
            return text

    def remediation(self, lang: str = DEFAULT_LANG) -> str:
        text = self.info.remediation_it if lang == "it" else self.info.remediation_en
        try:
            return text.format(**self.params)
        except (KeyError, IndexError):
            return text

    @property
    def http_status(self) -> int:
        return self.info.http_status

    @property
    def retryable(self) -> bool:
        return self.info.retryable

    def to_dict(self, lang: str = DEFAULT_LANG) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "error": {
                "message": self.message(lang),
                "type": "meshai_error",
                "code": self.code,
                "remediation": self.remediation(lang),
                "retryable": self.retryable,
            }
        }
        if self.detail and lang == "it":
            payload["error"]["detail"] = self.detail
        return payload

    def __str__(self) -> str:  # pragma: no cover - diagnostica
        return f"{self.code}: {self.message()}"


def error(code: str, **params: Any) -> MeshError:
    """Scorciatoia: `raise error("E_NODE_LOST", node="n1")`."""
    return MeshError(code, params)


def all_error_codes() -> Iterable[str]:
    return ERRORS.keys()
