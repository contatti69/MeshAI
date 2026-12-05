# Contribuire a MeshAI

Grazie per l'interesse. MeshAI è un progetto locale e offline-first: le
contribuzioni utili sono codice, test, traduzioni, documentazione e report di
misure su hardware reale.

> **Stato attuale del repository**: la **Parte I — Core LAN è completa lato
> codice e test**. Esistono moduli di dominio, hub, API `/v1` e `/api`, control
> plane, server del nodo, CLI, GUI con 10 pagine, packaging, workflow CI e
> **248 test verdi** (164 unit, 59 integrazione, 21 sicurezza, 4 e2e), con
> autenticazione automatica in locale e codice solo per il remoto. Restano
> fuori: spike M2 su hardware reale, build PyInstaller, matrice T1–T6, scheduler
> (quote/priorità), TLS, tray e federazione (Parte II). Prima di aprire una
> modifica, leggi `README.md` → «Stato reale del progetto» e `docs/TESTING.md`.

---

## 1. Regole non negoziabili

Valgono per ogni modifica e derivano dalle regole di ingaggio della spec
(capitolo 0.2) e dalle regole trasversali RT1–RT8 (`docs/ARCHITECTURE.md`).

| # | Regola | In pratica |
|---|---|---|
| 1 | **Nessun cloud** | Niente telemetria, analytics, crash report automatici, account, sync |
| 2 | **Nessuna porta su Internet** in modalità `lan` | La GUI ascolta su `127.0.0.1:8788`, mai `0.0.0.0` senza scelta esplicita dell'utente con avviso |
| 3 | **Niente numeri inventati** | tok/s, TTFT, VRAM, speedup: solo misurati, altrimenti `null` con motivo |
| 4 | **Niente fallback muto** | Ogni degrado è visibile in UI e scritto nel report |
| 5 | **Niente dipendenze non dichiarate** | Ogni nuova dipendenza va motivata nella PR e aggiunta a `pyproject.toml` |
| 6 | **Niente shell generica** | I nodi espongono solo i verbi del protocollo, mai un comando arbitrario |
| 7 | **Niente `pkill`/`taskkill` generico** | Solo PID e porte tracciati dall'app |
| 8 | **Niente federazione implicita** | La Parte II è spenta di default e non è implementata: non introdurre richieste verso Internet |

## 2. Convenzioni di codice

- **Python 3.11+**, solo standard library quando basta.
- **Type hints** su tutte le funzioni e i metodi pubblici; `from __future__ import annotations` in testa.
- **Docstring brevi** in italiano (il prodotto è italiano di default, il codice e i commenti restano in italiano come nel repo esistente).
- **Massimo 500 righe per file**; un file = una responsabilità (vedi la struttura in `README.md`).
- **Nomi**: `snake_case` per funzioni/variabili, `PascalCase` per classi, `E_UPPER` per i codici errore.
- **Errori**: mai eccezioni grezze verso l'utente. Si usa `meshai.errors`:
  ```python
  from meshai.errors import error

  raise error("E_NODE_LOST", node="nodo-7f3a")
  ```
  Ogni nuovo codice errore richiede: voce in `ERRORS`, testo `it` e `en`,
  `remediation_it`/`remediation_en` copiabili, `http_status`, `retryable`.
- **Percorsi**: mai stringhe assolute hardcoded. Si passa da `meshai.paths.resolve_paths()`
  e dagli override `MESHAI_HOME`, `MESHAI_CONFIG`, `MESHAI_MODELS`.
- **Scritture su disco**: sempre atomiche (`meshai.paths.atomic_write_text` /
  `atomic_write_bytes`), `private=True` per i segreti.
- **Logging**: JSON lines con `job_id`, `node_id`, `component`; nessun prompt nei log
  e redazione di token/segreti.

## 3. Test

- Ogni unità nuova (funzione, classe, endpoint) arriva con il suo test.
- Posizione: `tests/unit/`, `tests/integration/`, `tests/e2e/`, `tests/security/`;
  fixture condivise in `tests/conftest.py` e `tests/support.py` (non esiste
  `tests/fixtures/`: i dati si generano a runtime in directory temporanee).
- Comandi (Windows, venv attivo):
  ```powershell
  .venv\Scripts\python.exe -m pytest tests -q         # suite completa: 157 passed
  .venv\Scripts\python.exe -m pytest tests\unit -q    # solo unit
  .venv\Scripts\python.exe -m pytest -m slow -q       # test lenti (rete/processi reali)
  .venv\Scripts\python.exe -m pytest -m "not slow" -q # esclude rete/processi reali
  ```
  Su Linux/macOS: `.venv/bin/python -m pytest tests -q`.
- La configurazione pytest è in `pyproject.toml`:
  `asyncio_mode = "auto"`, `testpaths = ["tests"]`, marker `slow`,
  `addopts = "-q --strict-markers --basetemp=.tmp/pytest-temp"`.
- I test non richiedono GPU né rete esterna: si usano nodi finti in-process
  (fake agent) e il motore `mock` simulato (`meshai/engine/mock.py`, sempre
  dichiarato come tale: misure `source="simulated"`, nessun numero reale).
- Nessuna PR è accettabile se peggiora la suite o introduce test `skip` non
  motivati.

## 4. Internazionalizzazione (it/en)

- Italiano è la lingua di default, inglese è obbligatorio e completo (RT: R27).
- I testi stanno fuori dal codice: `meshai/ui/i18n/it.json` e `en.json` (UI) e le
  coppie `it`/`en` in `errors.py` (errori).
- Nessuna stringa visibile all'utente scritta solo in una lingua.
- Nessuna risorsa esterna/CDN: font, icone e script sono locali (`meshai/ui/assets/`),
  perché l'app deve funzionare offline.

## 5. Dipendenze

| Dipendenza | Perché | Alternativa scartata |
|---|---|---|
| `fastapi`, `uvicorn` | API `/v1` + `/api`, GUI statica, streaming SSE | Flask, aiohttp |
| `httpx` | client del control plane con timeout e retry | `requests` (sync) |
| `pydantic>=2` | schema di config, manifest, job, piano validati | dataclass + validazione manuale |
| `psutil` | RAM, CPU, dischi, processi per il manifest hardware | chiamate di sistema per OS |
| `cryptography` | PSK cifrate (Fernet), HMAC per la SAS; Ed25519 (Parte II) | `hashlib` da solo (non basta) |
| `qrcode` | QR del pairing | PNG generato a mano |
| `zeroconf` *(extra)* | scoperta mDNS opzionale, spenta di default | broadcast UDP (vietato: troppo invasivo) |
| `pytest`, `pytest-asyncio` *(dev)* | suite di test (157 test) | unittest (meno ergonomico) |
| `build`, `pyinstaller` *(dev)* | pacchetti per i 3 OS | cx_Freeze, Briefcase |
| `playwright` *(dev)* | dichiarata per i test UI previsti; **non usata** nei test eseguiti (Edge headless + `node --check`) | Selenium |

Regole per una nuova dipendenza:

1. deve essere necessaria (non «comoda»);
2. deve funzionare offline (nessuna chiamata a servizi al primo avvio);
3. deve essere compatibile con Windows, Linux e macOS;
4. licenza compatibile con MIT;
5. va motivata nella PR con una riga nel README (tabella dipendenze) e, se di
   runtime, discussa prima in issue.

Niente Kubernetes, Ray obbligatorio, DB server, Node.js/npm per il frontend.

## 6. Documentazione

Ogni modifica che cambia comportamenti, comandi, endpoint o configurazione
aggiorna nello stesso commit:

- `README.md` (stato reale, comandi, dipendenze);
- `docs/PROTOCOL.md` (endpoint e messaggi);
- `docs/ARCHITECTURE.md` (se cambiano componenti, porte, tabelle DB);
- `docs/TESTING.md` (matrice e esiti, incluse le celle «non eseguita»);
- `CHANGELOG.md` (sezione `Non rilasciato`, formato Keep a Changelog).

La documentazione **non deve promettere** ciò che non è verificato con un test o
una misura. Se una funzione non è implementata, si scrive «pianificata» e si
indica la milestone in `docs/ROADMAP.md`.

## 7. Flusso di contribuzione

1. Apri una issue che descriva problema o proposta (senza allegare dati personali).
2. Fork + branch con nome parlante (`fix/pairing-expiry`, `docs/install-macos`).
3. Commit piccoli, messaggi all'imperativo (`fix: valida il codice di pairing scaduto`).
4. Verifica locale: `pytest tests/ -q` verde e `python -m meshai diag` senza
   regressioni (la diagnosi richiede l'hub attivo: `python -m meshai start`).
5. Pull request con: cosa cambia, perché, come è stato verificato, eventuali
   misure (con hardware, versioni e comando usato).

Non allegare nelle PR: modelli GGUF, binari del motore, log con percorsi che
contengono il nome utente, chiavi PSK.

## 8. Sicurezza

Non aprire issue pubbliche per vulnerabilità: segui `SECURITY.md`.
