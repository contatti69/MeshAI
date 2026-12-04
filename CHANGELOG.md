# Changelog

Tutte le modifiche rilevanti di MeshAI sono documentate qui.
Il formato segue [Keep a Changelog](https://keepachangelog.com/it/1.1.0/) e il
versioning è [Semantic Versioning](https://semver.org/lang/it/).

> **Nota sulla trasparenza**: questo file distingue ciò che **esiste ed è
> verificato** da ciò che è **pianificato**. Una voce nella sezione «Pianificato»
> **non** è una funzione disponibile.
>
> Snapshot verificato il **2026-12-04**: nella package `meshai` sono presenti
> **41 moduli** (dominio, hub, API `/v1` e `/api`, control plane, agente nodo,
> CLI, motori, piattaforma), la GUI con **9 pagine**, la cartella `tests/` con
> **157 test verdi**, `meshai/__main__.py`, `packaging/` e i workflow CI.
> **Non** sono stati eseguiti: spike M2, build PyInstaller, matrice T1–T6,
> federazione.

---

## [Non rilasciato]

### Aggiunto e verificato (Parte I — Core LAN)

**Fondamenta e avvio**

- `pyproject.toml`: package `meshai` `0.1.0`, `requires-python >= 3.11`, licenza
  MIT, dipendenze (`fastapi>=0.110,<0.116`, `uvicorn`, `httpx`, `pydantic>=2`,
  `psutil`, `cryptography`, `qrcode`), extra `discovery` (`zeroconf`) e `dev`
  (`pytest`, `pytest-asyncio`, `build`, `pyinstaller`, `playwright`), entry point
  `meshai = "meshai.cli.main:main"`, configurazione pytest (`asyncio_mode`,
  `testpaths`, marker `slow`).
- `meshai/__init__.py`: `__version__ = "0.1.0"`, `PROTOCOL_VERSION = 1`,
  `APP_NAME`, `APP_ID`.
- `meshai/__main__.py`: `python -m meshai start|node|version|…` funziona dai
  sorgenti, senza installare il comando.
- `meshai/errors.py`: **35 codici `E_*`** con testo italiano e inglese, rimedio
  copiabile per lingua, `http_status`, `retryable`; `MeshError` serializzabile
  nello stile OpenAI.
- `meshai/paths.py`: percorsi per Windows/Linux/macOS (config, dati, modelli,
  log, cache, report, engine, DB, segreti, stato nodo), override `MESHAI_HOME`,
  `MESHAI_CONFIG`, `MESHAI_MODELS`, scritture atomiche con permessi `0600`.
- `meshai/config.py`: schema TOML validato (`app`, `network`, `engine`,
  `storage`, `sharing`, `federation`), default, backup `config.bak-<ts>`,
  `reset_config`, migrazione, validatori che vietano `0.0.0.0` e impongono la GUI
  su loopback.
- `meshai/models.py`: schemi pydantic v2 per manifest del nodo, hardware,
  modelli GGUF, catalogo, piano/stage, job, misure, bench, pairing.

**Persistenza e sicurezza**

- `meshai/db.py`: SQLite `schema_version = 1` con 13 tabelle (`meta`, `nodes`,
  `node_secrets`, `models`, `jobs`, `job_stages`, `job_events`, `reservations`,
  `usage`, `metrics`, `bench`, `events`, `pair_codes`), indici, WAL, migrazioni
  idempotenti, eventi, retention.
- `meshai/secrets.py`: chiave locale `data/secret.key` (`0600`) e cifratura
  Fernet delle PSK nel DB; `new_psk()` a 32 byte.
- `meshai/pairing.py`: codice di 8 cifre (TTL 300 s, massimo 5 tentativi), QR
  SVG `meshai://pair?…`, PSK per coppia salvata cifrata, SAS di 6 cifre,
  approvazione, revoca, autenticazione con confronto a tempo costante.
- `meshai/logging_setup.py`: log JSON lines con redazione di token e segreti.
- Test di sicurezza (18): auth nodo 401, pairing errato e limite tentativi,
  heartbeat di nodo revocato, control plane autenticato, GUI solo loopback,
  `0.0.0.0` rifiutato, payload malformato, import e slug senza path traversal.

**Rete e orchestrazione**

- `meshai/transport.py`: client del control plane — `NodeClient` (hub→nodo:
  `/node/health`, `/manifest`, `/prepare`, `/stop`, `/release`, `/lease`,
  `/metrics`, `/probe`) e `HubControlClient` (nodo→hub: `/cp/node/hello`,
  `/heartbeat`, `/manifest`), `Authorization: Bearer <PSK>`, retry, mappatura
  degli errori remoti in `MeshError`.
- `meshai/api/control.py`: control plane dell'hub su `:8789` con `/cp/health`,
  `/cp/node/hello`, `/cp/node/heartbeat`, `/cp/node/manifest`.
- `meshai/node_agent.py` e `node_main.py`: server del nodo con `/node/*` e
  agente che si accoppia, invia heartbeat e partecipa al data plane.
- `meshai/registry.py`: registro dei nodi (heartbeat, RTT/throughput misurati,
  `sweep`, `mark_all_offline_on_startup`, sovranità, snapshot).
- `meshai/hardware.py`: rilevamento CPU/RAM/GPU/disco/rete e `build_manifest`.
- `meshai/planner.py`: single e PP (fino a 4 stage), split dei layer per velocità
  stimata, KV con GQA/MQA, motivi di scarto per nodo (`missing_gb`),
  `speed_source` misurato o `heuristic` dichiarato.
- `meshai/jobs.py`: `JobManager` — creazione, prepare sui nodi, avvio, stop,
  degrado dichiarato, riconciliazione, report.
- `meshai/metrics.py` e `meshai/report.py`: misure con `source`, baseline,
  speedup solo con baseline misurata, report JSON/Markdown/CSV.
- `meshai/watchdog.py`: heartbeat scaduto, degrado, cleanup.

**Modelli e motori**

- `meshai/gguf.py` (parser dei metadati GGUF, niente valori inventati),
  `models_store.py` (catalogo, download con ripresa, `sha256`, import, sidecar,
  modello `demo-simulato` dichiarato), `downloader.py`, `catalog/models.json`.
- `meshai/discovery.py`: mDNS opzionale, spento di default.
- `meshai/engine/`: `base.py` (interfacce `EngineBackend`/`EngineSession`),
  `llamacpp.py` (costruzione comandi `llama-server --rpc`/`rpc-server`, health,
  streaming, stop, metriche), `rpc.py` (supervisore `rpc-server`), `packs.py`
  (engine pack verificati con `sha256`), `mock.py` (**motore simulato**
  dichiarato: nessun modello reale, misure `source="simulated"`).
- `meshai/platform/__init__.py` e `services.py`: avvio processi senza finestra,
  chiusura dell'albero, `resolve_bind_host`, apertura browser, IP privato,
  servizi di sistema (Task Scheduler, systemd --user, launchd).

**Applicazione, API e CLI**

- `meshai/app.py`: due server uvicorn sullo stesso loop (GUI/API `127.0.0.1:8788`
  e control plane `:8789`); rifiuta un secondo hub e apre il browser su quello
  vivo.
- `meshai/hub.py`: costruzione di DB, registry, `PairingManager`, `ModelStore`,
  `JobManager`, `MetricsCollector`, watchdog; bind, impostazioni, diagnosi.
- `meshai/api/`: `/v1` (models, chat/completions SSE, completions, embeddings,
  health), `/api` (status, onboarding, federation, pairing, nodes, models, plan,
  jobs, bench, metrics, diag, events, reports, settings, logs, system), `/cp`.
- `meshai/cli/main.py`: comandi `version`, `start`, `node`, `pair`, `status`,
  `models`, `plan`, `chat`, `jobs`, `bench`, `diag`, `service`.
- `meshai/ui/`: 9 pagine (Home, Nodi, Modelli, Chat, Job, Misure, Impostazioni,
  Diagnosi, Federazione), i18n `it.json`/`en.json`, tema chiaro/scuro, nessuna
  risorsa esterna. Verificata in browser headless (Microsoft Edge) con screenshot
  in `docs/evidence/`: `home.png`, `nodes.png`, `jobs.png`, `metrics.png`,
  `settings.png`, `diag.png`.

**Test ed evidenze**

- `tests/` presente e verde: **157 test** con
  `.venv\Scripts\python.exe -m pytest tests -q` → `157 passed`
  (Windows, Python 3.13.2, motore mock). Ripartizione: **101 unit**, **34
  integrazione**, **18 sicurezza**, **4 e2e**.
- E2E reale: `scripts/smoke_local.py` avvia due processi MeshAI veri (hub + nodo,
  home temporanee, porte 18788/18789/18790), esegue pairing con codice a 8 cifre
  e SAS, approvazione, heartbeat, job con modello demo, chat non-stream e SSE,
  stop, report, eventi, diagnosi e controllo dei processi orfani → `SMOKE OK`.
- Verifiche UI automatiche: JSON i18n valido, sintassi JS con `node --check`,
  accessibilità minima (`lang`, skip-link, `aria-live`, focus visibile,
  `prefers-reduced-motion`).

**Packaging, script e CI**

- `packaging/`: spec PyInstaller hub/node, Inno Setup, portable Windows, desktop
  entry e unit systemd Linux, ricetta AppImage, `.deb`, plist launchd e script
  DMG macOS.
- `scripts/`: `smoke_local.py`, `soak.py`, `release_check.py`,
  `build_all.ps1`, `build_all.sh`.
- `.github/workflows/`: `ci.yml` (matrice 3 OS, test, release_check, diag, smoke
  build), `e2e.yml` (notturno, hub + nodi mock), `release.yml` (tag → build 3 OS,
  `SHA256SUMS`, bozza di release).

### Non ancora presente o non verificato (dichiarato qui per onestà)

- **Spike M2 su hardware reale non eseguita**: il backend `llamacpp` è
  implementato ma mai eseguito con binari/pesi reali. Senza engine pack il motore
  è `mock` (simulato) e le misure sono `source="simulated"`; nessun tok/s reale
  promesso.
- **Matrice T1–T6 non eseguita**: nessuna coppia di macchine reali, nessun
  cross-OS. Solo T7 loopback è PASS con lo smoke, e con motore mock (non RPC).
- **Nessuna build PyInstaller/installer prodotta** in questo ambiente: gli
  artefatti per i 3 OS sono script e spec, non file generati o firmati.
- **CI definita ma non eseguita** su runner in questo ambiente.
- **Scheduler/quote non implementati**: `scheduler.py` assente; quote e priorità
  restano nei campi di config (`[sharing]`) ma non sono applicate.
- **Tray non implementato**: flag `app.tray` presente, nessuna icona.
- **TLS, TP/replica non implementati**: previsti per M9/v1.
- **Federazione (Parte II) non implementata**: spenta di default, nessun
  `meshai/federation/`, nessuna esposizione a Internet.
- **`meshai diag` da CLI richiede l'hub attivo** (chiamata HTTP a
  `127.0.0.1:8788`); senza hub risponde `E_NODE_OFFLINE`.
- **Playwright dichiarata ma non usata**: i test UI eseguiti usano Edge headless,
  screenshot e `node --check`.

---

## [0.1.0] — MVC Parte I (Core LAN), non pubblicata

Prima versione della **Parte I — Core LAN**. Nessun artefatto (installer,
AppImage, DMG) è stato prodotto: la versione non è pubblicata.

### Milestone della Parte I — stato reale

| Milestone | Contenuto previsto (§27) | Stato reale |
|---|---|---|
| **M0** — Scheletro e feature flag | repo, package, CLI `version\|start\|diag`, config/paths, DB + migrazioni, GUI minima, logging, eventi | **Completata lato codice e test**: package, `paths`, `config`, `db`, `models`, `logging_setup`, `app.py`, `hub.py`, CLI completa, `__main__.py`, `/api/status` e `/api/settings`, eventi, GUI |
| **M1** — Pairing, nodo e manifest | codice/QR, PSK, approvazione, heartbeat, manifest hardware, revoca, `meshai node\|pair\|status` | **Completata e verificata in loopback**: `pairing.py`, `registry.py`, `hardware.py`, `transport.py`, `node_agent.py`, `/cp/node/*`, CLI; smoke reale con approvazione e heartbeat. **Non** su due macchine fisiche |
| **M2** — Spike engine cross-platform (bloccante) | verifica reale di llama.cpp RPC tra OS/hardware, build pinning, porte/firewall, streaming, stop, pulizia, report | **Non eseguita**: nessuna misura reale, nessun engine pack validato. Il backend è implementato ma non provato con binari/pesi |
| **M3** — Modelli | catalogo, download con ripresa e `sha256`, import GGUF, sidecar/licenza, stima memoria, UI Modelli | **Completata lato codice e test**: catalogo, download, import, parser GGUF, verifica, `demo-simulato`, API `/api/models*`, pagina Modelli; test unit su import/sidecar/checksum |
| **M4** — Backend llama.cpp, job single + PP (MVP) | adapter, launcher, `rpc-server`, planner, job `prepare→running`, chat streaming, `/v1`, monitor | **Completata lato codice e test** (mock e nodi finti): planner, jobs, `engine/*` (incluso `mock`), `/v1`, `/api/jobs*`, `/api/bench`, CLI `chat\|jobs\|bench`, GUI Chat/Job. **Non verificata su hardware reale** |
| **M5** — Resilienza, watchdog, degrado | heartbeat/lease, timeout, OOM/hang, retry/riduzione/single-node, riconciliazione, cleanup | **Completata lato codice e test di integrazione**: `watchdog.py`, riconciliazione e degrado in `jobs.py`, `sweep` in `registry.py`, 8 test di resilienza. **Mancano** `scheduler.py` (quote/priorità) |
| **M6** — Misure, bench, storico, export | metriche complete, baseline vs distribuito, `bench`, storico, export CSV/JSON, report | **Completata lato codice e test**: `metrics.py`, `report.py` (JSON/MD/CSV), API `/api/metrics`, `/api/bench`, CLI `bench`, pagina Misure; speedup solo con baseline |
| **M7** — UI completa, i18n, accessibilità | tutte le pagine §10.1, flusso guidato, errori con rimedio, it/en, tray, impostazioni | **Completata la UI (9 pagine) e i18n it/en**, verificata in browser headless con screenshot. **Tray non implementato** |
| **M8** — Servizi, pacchetti 3 OS, aggiornamento | installer, servizi di sistema, engine pack, check aggiornamenti, `release_check`, CI matrix | **Parziale**: `platform/services.py`, `engine/packs.py`, CLI `service`, `packaging/` completo (PyInstaller, Inno Setup, portable, Linux, macOS), `scripts/` e workflow. **Nessuna build eseguita**, nessun pacchetto firmato |
| **M9** — v1 opzionale | TP/replica, quote/priorità, TLS, hardening, docs complete, release firmata | **Parziale (solo documentazione)**: documentazione aggiornata e allineata allo stato reale; TP/replica, quote/priorità, TLS e tray **non implementati** |

### Pianificato per la Parte I (non implementato)

- TP (tensor parallel) e replica+router, solo se una spike misurata li conferma.
- Quote/priorità e preemption nello scheduler.
- TLS opzionale sul control plane, rotazione PSK, hardening v1.
- Tray icon e notifiche di sistema.
- Firma del codice, notarizzazione macOS e aggiornamento verificato.

### Non incluso in questa versione

- **Parte II — Federazione P2P** (capitoli 18–26): non implementata, spenta di
  default (`federation.enabled = false`), nessuna esposizione a Internet. Vedi
  `docs/PART_II_FEDERATION.md`.
- Training/fine-tuning distribuito, app mobile, marketplace di modelli, relay
  cloud di terzi, account, sincronizzazione cloud, telemetria, criptovalute.
- TLS sul control plane: opzionale, previsto per v1 (non in MVP).

### Note

- **Nessun numero di prestazioni è stato misurato in questo ambiente**: tok/s,
  TTFT, speedup, latenza e comportamento cross-OS restano `null` finché non c'è
  una misura reale registrata in `docs/TESTING.md`.
- Il motore `mock` produce misure `source="simulated"`: servono a verificare il
  flusso, non le prestazioni, e non sono accettabili come prova su hardware reale.
- La matrice di supporto (§14.1) elenca ciò che la spec dichiara; le celle «da
  spike» non sono supportate finché la spike M2 non le conferma.
- La suite è verde solo sull'ambiente Windows descritto in `docs/TESTING.md`: la
  CI a tre OS è definita ma non è stata eseguita qui.

---

## Convenzioni di versioning

- `MAJOR.MINOR.PATCH`; durante lo sviluppo `0.x.y`.
- Da `0.1.0` il protocollo di controllo è `PROTOCOL_VERSION = 1`; ogni modifica
  incompatibile dei messaggi incrementa quel numero e viene dichiarata nelle note
  di rilascio (app ↔ protocollo ↔ build del motore).
- Ogni release pubblica: artefatti per OS, `SHA256SUMS`, note, demo di
  accettazione §0.1 registrata e checklist §28 con evidenze.
- Le migrazioni del database sono compatibili in avanti; il downgrade non è
  garantito e viene dichiarato.
