# MeshAI

**Un'unica AI locale distribuita sui tuoi computer.** MeshAI collega due o più
PC della stessa rete locale in un solo motore di inferenza: un **hub** espone
una GUI web locale e un'API compatibile OpenAI, i **nodi** accoppiati eseguono
parte del modello. Nessun cloud, nessun account, nessuna telemetria.

- **Local-first**: dopo il download dei modelli funziona offline; l'unica rete
  usata è quella locale tra i tuoi computer. Le uniche eccezioni, dichiarate e
  disattivabili, sono il **download verificato del motore** e l'**elenco dei
  modelli dai repository pubblici** al primo avvio (nessun dato dell'utente viene
  inviato).
- **Niente da configurare**: i nodi MeshAI dello stesso PC o della stessa LAN si
  autenticano da soli, **senza codice**; il codice a 8 cifre + QR serve solo ai
  collegamenti remoti (web, Internet, VPN).
- **Una sola AI**: chi usa la chat o l'API non deve sapere su quante macchine
  sta girando il modello.

> ⚠️ **Stato (snapshot 2026-12-05, release 0.3.0)**: la **Parte I — Core LAN è
> completa e verificata a livello di codice e di test**. Esistono hub, API `/v1`
> e `/api`, control plane, agente nodo, CLI, GUI con **11 pagine** (incluse la
> **scansione della rete locale**, la **rete di disponibilità**, le **release in
> LAN con aggiornamento automatico dei nodi**, l'**autenticazione automatica dei
> nodi locali senza codice** e la **chat agentica**), **avvio automatico
> all'accesso e icona sul desktop**, copia locale delle release sul PC, **motore
> installato e aggiornato da solo**, **repository GGUF collegati**,
> **suggerimenti per categoria hardware con tok/s stimati**, packaging e
> **290 test verdi**. **Non** sono stati eseguiti: spike M2 con pesi reali,
> build PyInstaller/installer, matrice T1–T6 su due macchine, federazione
> (Parte II). Senza engine pack il motore è `mock` (simulato,
> `source=simulated`). Questo documento è uno snapshot: vedi
> [Stato reale](#stato-reale-del-progetto).

---

## Stato reale del progetto

Verificato leggendo il repository e la suite (snapshot del **2026-12-05**).
Sono presenti **53 moduli Python** nella package `meshai` (dominio, hub, API,
agente nodo, CLI, motori, installazione del motore, piattaforma, rete locale e
disponibilità, repository GGUF e chat agentica), la GUI in
`meshai/ui/` (`index.html`,
`app.css`, `app.js`, `core.js`, `views.js`, `agent.js`, `i18n/it.json`,
`i18n/en.json`), tre file dati (`catalog/models.json`, `catalog/repos.json`,
`engine/engine-packs.json`), la cartella
`tests/`, `scripts/`, `packaging/`, `.github/workflows/`, `pyproject.toml` e
questa documentazione.

### Presente e verificato

| Componente | File | Cosa c'è davvero |
|---|---|---|
| Metadati e protocollo | `meshai/__init__.py` | `__version__ = "0.3.0"`, `PROTOCOL_VERSION = 1`, `APP_NAME`, `APP_ID` |
| Avvio `python -m meshai` | `meshai/__main__.py` | entry point che inoltra alla CLI: `python -m meshai start\|node\|version\|…` |
| Errori tipizzati | `errors.py` | **49 codici `E_*`** con testo it/en, rimedio copiabile, `http_status`, `retryable` |
| Percorsi per OS | `paths.py` | Windows/Linux/macOS, override `MESHAI_HOME`/`MESHAI_CONFIG`/`MESHAI_MODELS`, scritture atomiche, `0600` |
| Configurazione | `config.py` | schema TOML validato (sezioni `app`, `network`, `engine`, `storage`, `repositories`, `sharing`, `pairing`, `federation`), default, backup `config.bak-<ts>`, reset, migrazione |
| Schemi dati | `models.py` | pydantic v2: manifest nodo, modelli GGUF, piano, job, misure, bench, pairing |
| Database | `db.py` | SQLite `schema_version = 2`, **16 tabelle** + indici, WAL, migrazioni idempotenti, eventi, retention |
| Pairing | `pairing.py`, `localnet.py` | **automatico in locale** (loopback/stessa /24, PSK subito, nodo approvato, nessun codice); **codice 8 cifre solo per il remoto** (TTL configurabile 300 s, max 5 tentativi, monouso), PSK 32 byte, SAS 6 cifre, QR SVG, impronta hub, approvazione/revoca |
| Segreti | `secrets.py` | chiave locale `data/secret.key` (`0600`) + cifratura Fernet delle PSK nel DB |
| Control plane (client) | `transport.py` | `NodeClient` (hub→nodo) e `HubControlClient` (nodo→hub), PSK Bearer, retry, mappatura errori remoti |
| Control plane (server hub) | `api/control.py` | `/cp/health`, `/cp/node/hello` (auto in locale, codice per il remoto), `/cp/node/heartbeat`, `/cp/node/manifest` |
| Server del nodo | `node_agent.py`, `node_main.py` | `/node/health`, `/node/info`, `/node/pair` (`auto` locale oppure codice), `/node/manifest`, `/node/status`, `/node/prepare`, `/node/lease`, `/node/stop`, `/node/release`, `/node/metrics`, `/node/probe` |
| Registro nodi | `registry.py` | stato runtime, heartbeat, RTT/throughput misurati, `sweep`, sovranità, snapshot |
| Hardware | `hardware.py` | CPU/RAM/GPU/disco/rete (psutil, NVML, rocm-smi, system_profiler), `build_manifest`, `hardware_score` |
| GGUF | `gguf.py` | parser dei metadati (niente stime), rifiuto dei file corrotti, quantizzazione |
| Modelli | `models_store.py`, `downloader.py`, `catalog/models.json` | catalogo curato, download con ripresa, `sha256`, import, sidecar, modello `demo-simulato` dichiarato |
| Planner | `planner.py` | single + PP (max 4 stage), split per velocità stimata, KV con GQA/MQA, motivi per nodo, `speed_source` |
| Job | `jobs.py` | `JobManager`: creazione, prepare, avvio, stop, degrado dichiarato, riconciliazione, report |
| Misure | `metrics.py` | raccolta con `source`, aggregati, baseline, speedup solo con baseline misurata |
| Report | `report.py` | JSON + Markdown + export CSV |
| Scoperta | `discovery.py` | mDNS **opzionale**, spenta di default |
| Scansione LAN | `lanscan.py` | host vivi della LAN (TCP + ICMP), riconoscimento MeshAI via `/node/health` e `/cp/health`, latenza misurata, MAC/hostname best effort, ordinamento per velocità decrescente |
| Rete di disponibilità | `availability.py` | beacon UDP 8792 con risorse/stato, tabella peer con TTL, seed da scansione (HTTP), annuncio release, nessun segreto |
| Release e aggiornamenti | `updates.py` | archivio release in LAN con sha256, annuncio agli hub (beacon) e ai nodi (heartbeat), download/verifica/staging automatico, apply wheel, unpublish |
| Avvio e icona | `platform/shortcuts.py` | icona `.ico` generata, scorciatoia desktop `.lnk`/`.desktop`/`.command`, fallback Startup, `meshai install/uninstall` |
| Logging | `logging_setup.py` | JSON lines con redazione di token/segreti |
| Motori | `engine/base.py`, `llamacpp.py`, `rpc.py`, `packs.py`, `mock.py` | interfaccia `EngineBackend`/`EngineSession`, launcher llama.cpp, supervisore `rpc-server`, engine pack, **motore `mock` simulato** dichiarato |
| Installazione del motore | `engine/installer.py`, `engine/engine-packs.json` | al primo avvio scarica il pack pinnato per OS/arch con ripresa, verifica **sha256 dell'archivio e dei binari**, estrae in `<data>/engine/<build_id>/`, attiva con staging + sostituzione; controllo aggiornamenti a ogni avvio (manifest + build notturna upstream) |
| Repository GGUF | `repocatalog.py`, `catalog/repos.json` | sei sorgenti pubbliche (bartowski, unsloth, lmstudio-community, ggml-org, MaziyarPanahi, Qwen), estrazione dall'API Hugging Face a ogni avvio e su richiesta, cache SQLite, esclusione di file non-modello (mmproj, imatrix, MTP, teste speculative, LoRA, shard) |
| Categorie di piattaforma | `platform_profile.py` | sette categorie di harness (solo CPU, iGPU, GPU base/media/alta, Apple Silicon, box ARM), banda/VRAM/RAM dichiarate, **stima tok/s bandwidth-bound** con assunzioni esposte e ordinamento dei suggerimenti |
| Chat agentica | `agent.py`, `api/engine.py`, `ui/agent.js` | loop con tool in sola lettura (stato, motore, nodi, modelli, suggerimenti, piano, diagnosi, ricerca repository), streaming SSE, passi e card dei tool espandibili, Stop, protocollo JSON nel testo (nessun tool-calling nativo richiesto) |
| Avvio applicazione | `app.py` | due server uvicorn sullo stesso loop: GUI/API `127.0.0.1:8788` e control plane `:8789`; rifiuta un secondo hub; manutenzione del motore e dei repository in background |
| API client | `api/app.py`, `openai.py`, `internal.py`, `engine.py` | `/v1` (models, chat/completions SSE, completions, embeddings, health), `/api` (status, pairing e auto-pair, nodi, scansione rete, disponibilità, release, modelli, piano, job, bench, metrics, diag, events, reports, settings, logs, system) più `/api/engine`, `/api/setup`, `/api/setup/storage`, `/api/platform`, `/api/platform/recommend`, `/api/models/repos`, `/api/models/repos/refresh`, `/api/models/remote`, `/api/models/remote/import`, `/api/agent/tools`, `/api/agent/chat` |
| CLI | `cli/main.py` | `version`, `start`, `node` (auto-auth all'avvio), `pair` (automatico in locale, `--code` per il remoto), `status`, `models`, `plan`, `chat`, `jobs`, `bench`, `diag`, `scan`, `release`, `update`, `install`, `uninstall`, `service` |
| GUI | `meshai/ui/` | **11 pagine** (Home, Nodi, Rete, Modelli, Chat, **Agente**, Job, Misure, Impostazioni, Diagnosi, Federazione), i18n it/en, tema chiaro/scuro, nessuna risorsa esterna; Home con primo avvio, stato del motore, aggiornamenti, piattaforma e repository |
| Test | `tests/` | **290 test**: 191 unit, 66 integrazione, 21 sicurezza, 4 e2e, 8 failover |
| Script | `scripts/` | `smoke_local.py` (E2E reale), `soak.py`, `release_check.py`, `build_all.ps1`, `build_all.sh` |
| Packaging | `packaging/` | spec PyInstaller hub/node, Inno Setup, portable, Linux desktop/systemd/AppImage/deb, macOS plist/dmg |
| CI | `.github/workflows/` | `ci.yml`, `e2e.yml`, `release.yml` |
| Evidenze UI | `docs/evidence/` | screenshot delle 11 pagine, `cdp_*.png` dalla verifica CDP, log pytest/smoke e transcript `cdp_ui_check_2026-12-05.txt` |

### Assente o non verificato (dichiarato)

| Componente | Stato | Note |
|---|---|---|
| Verifica su hardware reale (spike M2) | **assente** | il backend `llamacpp` è implementato ma mai eseguito con binari/pesi reali |
| Matrice T1–T6 su due macchine | **non eseguita** | solo T7 loopback via smoke, con motore mock |
| Build PyInstaller e installer | **non eseguita** | spec e script ci sono; nessun artefatto prodotto in questo ambiente |
| CI su runner (3 OS) | **non eseguita** | `.github/workflows/{ci,e2e,release}.yml` definiti, mai lanciati qui |
| Soak test 1 h | **non eseguito** | `scripts/soak.py` presente, non lanciato |
| Quote/priorità scheduler | **non implementate** | `[sharing]` in config esiste ma non è applicata; nessun `scheduler.py` |
| Tray icon | **non implementato** | solo il flag `app.tray`; nessuna icona |
| TLS sul control plane | **non implementato** | previsto per M9/v1 |
| TP e replica+router | **non implementati** | M9/v1, subordinati a una spike misurata |
| Federazione (Parte II) | **non implementata** | spenta di default, nessun `meshai/federation/` |

### Stato per milestone

| Milestone | Stato reale |
|---|---|
| **M0** — Scheletro, config, DB, CLI, GUI minima | **completata lato codice e test**; build smoke **non eseguita** |
| **M1** — Pairing, nodo, manifest, heartbeat, revoca | **completata e verificata in loopback** (smoke + test); non su due PC fisici |
| **M2** — Spike engine cross-platform | **non eseguita (bloccante)**: backend implementato, mai provato con binari/pesi reali |
| **M3** — Catalogo, download, import, stime, pagina Modelli | **completata lato codice e test**; download di rete reale non eseguito qui (solo l'elenco dai repository) |
| **M4** — llama.cpp, job single + PP, chat `/v1`, monitor | **completata con motore mock e nodi finti**; engine pack installato e verificato, **inferenza con pesi reali non eseguita** |
| **M5** — Watchdog, lease, degrado, riconciliazione | **completata e coperta da 8 test di resilienza**; quote/priorità assenti |
| **M6** — Misure, bench, storico, export | **completata e testata**; valori reali assenti (mock `simulated`) |
| **M7** — UI 11 pagine, i18n, accessibilità | **completata e verificata in browser headless** (11 pagine, agente incluso); tray non implementato |
| **M8** — Servizi, packaging 3 OS, CI | **parziale**: script/spec/workflow presenti, **nessuna build prodotta** |
| **M9** — TP/replica, quote, TLS, hardening, release | **parziale (solo documentazione)**; TP/replica/TLS/tray non implementati |
| **M10** — Motore auto-install, repository GGUF, tok/s stimati, spazio confermato, chat agentica (0.3.0) | **completata e verificata**: installazione reale del pack `b12977-win-x64-vulkan`, estrazione reale da Hugging Face (196 file), conferma dello spazio e agente provati in browser headless |

**Conseguenze pratiche oggi**

- `pip install -e .` installa il comando `meshai`; dai sorgenti funziona anche
  `python -m meshai …` (esiste `__main__.py`).
- L'hub si avvia su `127.0.0.1:8788` con `/v1` e `/api`, e il control plane su
  `:8789`; la GUI è servita da `meshai/ui/` ed è stata verificata in browser
  headless (screenshot in `docs/evidence/`).
- L'agente nodo espone `/node/*`; il pairing HTTP è collegato a `pairing.py` e
  provato end-to-end dallo smoke.
- **La suite è eseguibile e verde**: `.venv\Scripts\python.exe -m pytest tests -q`
  → `290 passed` (Windows, Python 3.13.2, motore mock).
- **Motore installato davvero**: al primo avvio l'hub ha scaricato e verificato
  il pack `b12977-win-x64-vulkan` (38.599.391 byte, sha256 `7eb25d…`) e è
  passato da `mock` a `llamacpp`; gli aggiornamenti sono controllati a ogni avvio.
- **Spike M2 non eseguita**: nessuna inferenza con pesi reali, nessun tok/s o
  TTFT misurato; le stime tok/s della GUI sono dichiarate `source="estimate"`.
- **Nessuna build prodotta**: `packaging/` è completo ma non è stato lanciato
  PyInstaller/Inno Setup/AppImage/DMG.

Verifiche possibili subito (nessun server, nessuna GPU):

```bash
python -m meshai version
# → MeshAI 0.3.0 (protocollo 1)

python -c "import meshai; print(meshai.__version__, meshai.PROTOCOL_VERSION)"
# → 0.3.0 1

python -c "from meshai.errors import all_error_codes; print(len(list(all_error_codes())))"
# → 49

python -c "from meshai.config import default_config; c=default_config(); print(c.network.gui_host, c.network.gui_port, c.network.control_port, c.engine.backend, c.federation.enabled)"
# → 127.0.0.1 8788 8789 auto False

python -c "from meshai.paths import resolve_paths; print(resolve_paths().db_file)"
# → percorso del DB nel tuo profilo utente

python -c "from meshai.engine.mock import MockEngine; print(MockEngine().detect().build_id)"
# → mock-0.1.0

python -c "from meshai.platform_profile import platform_classes; print(len(platform_classes()))"
# → 7 categorie di harness

python -c "from meshai.repocatalog import load_default_sources; print(len(load_default_sources()))"
# → 6 repository GGUF collegati

python -c "from meshai.engine.installer import load_manifest; print(len(load_manifest()['packs']), 'engine pack pinnati')"
# → 8 engine pack pinnati
```

---

## Cos'è MeshAI

Due ruoli, una sola applicazione:

- **Hub**: processo principale con GUI locale, API, orchestrazione, database
  SQLite, misure e — per default — anche nodo di calcolo. È l'unico che parla
  con il client (chat, API OpenAI-compatibile).
- **Nodo**: processo headless che si accoppia all'hub, espone un endpoint di
  controllo autenticato, avvia e ferma i processi del motore e partecipa al data
  plane.

Flusso implementato (M0–M8):

1. **in locale** (stesso PC o stessa LAN) non serve alcun codice: l'hub rileva il
   nodo MeshAI dalla rete di disponibilità (o lo riceve in `hello`) e lo
   **autentica subito**, consegnandogli una PSK e registrandolo `online` e
   approvato. Il nodo, all'avvio, prova l'hub noto o lo scopre e ritenta finché
   non è accoppiato;
2. **per il remoto** (web, Internet, VPN) l'hub genera un codice effimero di 8
   cifre (TTL 300 s) e un QR
   `meshai://pair?host=…&port=8789&code=…&fp=…`; il nodo invia `hello`, l'hub
   verifica codice, scadenza e tentativi, l'impronta e risponde con la **PSK** di
   32 byte; entrambi mostrano una **SAS** di 6 cifre da confrontare a voce;
3. il nodo remoto resta `pending` finché il proprietario non lo approva, poi
   manda il manifest (hardware, motore, rete) e un heartbeat ogni 5 s;
4. si sceglie un modello GGUF: il planner ne stima la memoria, propone single o
   pipeline parallel e il job parte;
5. `llama-server` sull'hub streama i token al client via SSE mentre i nodi
   eseguono i loro stage tramite `rpc-server` (orchestrazione pronta, mai
   eseguita su hardware reale: in sua assenza si usa il motore `mock`);
6. la pagina Job mostra stage, tok/s, TTFT, VRAM per nodo; `Stop` libera VRAM,
   processi e porte su tutte le macchine.

### Primo avvio, motore e repository (0.3.0)

All'avvio l'hub fa tre cose in background, senza bloccare la GUI, e le mostra in
Home:

1. **motore** — se manca un engine pack, scarica quello pinnato per OS/arch
   (`engine/installer.py`), verifica lo sha256 dell'archivio e dei binari
   dichiarati, estrae in `<data>/engine/<build_id>/` e passa da `mock` a
   `llamacpp`; a ogni avvio controlla se esiste una versione più recente
   (manifest pinnato e, con `engine.channel = "upstream"`, l'ultima build
   notturna ufficiale) e la Home mostra «nuova versione disponibile» con
   `Aggiorna`/`Controlla`. Canale, variante (`auto`/`cpu`/`vulkan`/`cuda`/`metal`)
   e i due interruttori sono in Impostazioni → Motore. **Nessun binario senza
   sha256 viene eseguito**.
2. **repository GGUF** — l'elenco dei modelli compatibili viene estratto dalle sei
   sorgenti pubbliche di `catalog/repos.json` (bartowski, unsloth,
   lmstudio-community, ggml-org, MaziyarPanahi, Qwen) a ogni avvio
   (`repositories.refresh_on_start`) e su richiesta, e resta in cache SQLite:
   senza rete si riusa l'ultimo aggiornamento riuscito. Sono esclusi i file che
   non sono modelli completi (mmproj, vision, audio, embedding, imatrix,
   MTP/draft, teste speculative, LoRA, tokenizer, shard).
3. **spazio dei modelli** — se la cartella e il limite non sono ancora stati
   confermati, la Home propone la cartella modelli e un limite pari all'80%
   dello spazio libero; alla conferma la scelta è salvata in `[storage]`
   (`models_dir`, `max_gb`, `confirmed`) e ogni download verifica anche il
   limite dichiarato, oltre allo spazio libero reale.

La pagina **Modelli** ha due schede nuove:

- **Repository** — file GGUF dai repository con quantizzazione, dimensione,
  licenza, **tok/s stimati** e «entra in VRAM», filtrabili per testo e per
  categoria hardware; un clic importa la voce e avvia il download (licenza e
  conferma richieste).
- **Consigliati** — per ogni categoria di harness (questa macchina, solo CPU,
  iGPU, GPU base/media/alta, Apple Silicon, box ARM) i modelli ordinati per
  velocità **stimata** in tok/s (`source="estimate"`, banda di memoria
  dichiarata), scartando quelli che non entrano in memoria o troppo piccoli per
  essere utili.

La pagina **Agente** è la chat agentica stile DSH: streaming SSE con passi,
card dei tool espandibili (stato, motore, nodi, modelli, suggerimenti, piano,
diagnosi, ricerca nei repository), risposta finale, Stop e scelta del modello.
I tool sono **in sola lettura**; con il motore `mock` la chat è dichiarata
dimostrativa.

### Porte e bind (fonte unica, spec §4.1)

| Servizio | Porta default | Bind default | Esposizione |
|---|---|---|---|
| GUI/API dell'hub (`/`, `/v1`, `/api`) | 8788 | `127.0.0.1` (obbligatorio) | solo locale, sempre |
| Control plane hub ↔ nodi | 8789 | `lan` = interfaccia privata; oppure `loopback` | LAN solo in modalità `lan` |
| HTTP del nodo (control plane in ingresso) | 8790 | interfaccia privata | LAN solo in modalità `lan` |
| Rete di disponibilità (beacon UDP) | 8792 | broadcast della LAN | solo locale: annunci di risorse, auto-auth dei nodi non accoppiati |
| Portale federazione | 8791 | `127.0.0.1` | spento: Parte II non implementata |
| Data plane RPC | 50052–50099 (48 porte) | interfaccia privata | solo `lan`, mai in `federation` |

Vincoli applicati in `config.py`: la GUI **non** può essere esposta in LAN
(validator che rifiuta host non loopback) e `0.0.0.0` è **vietato**; si sceglie
`loopback`, `lan` o un IP esplicito. Nessun avvio silenzioso su porta diversa:
conflitto → `E_PORT_IN_USE`.

## Autenticazione: automatica in locale, codice solo per il remoto

Due procedure distinte, scelte dalla **provenienza** del collegamento
(`meshai/localnet.py`):

| Provenienza | Procedura | Cosa serve | Esito |
|---|---|---|---|
| Loopback (stesso PC) o stessa /24 degli indirizzi dell'hub, oppure reti in `pairing.extra_local_cidrs` | **Automatica (`auto-local`)** | niente codice: l'hub rileva il nodo e gli consegna una PSK | nodo `online` e **già approvato**, nessun intervento |
| Internet, Tailscale/VPN, altra LAN | **Codice (remota)** | codice a 8 cifre generato dall'hub (TTL 300 s, monouso, max 5 tentativi), verifica dell'impronta, **SAS** da confrontare e **approvazione** del proprietario | nodo `pending` finché non approvato: non riceve job |

- **Rilevamento dei nodi locali**: la rete di disponibilità (beacon UDP 8792) e
  la scansione LAN fanno comparire i peer; appena l'hub vede un nodo MeshAI della
  LAN non ancora accoppiato gli chiede di collegarsi. La pagina Home mostra
  «Autenticazione automatica attiva» e la pagina Nodi la modalità di ogni nodo.
- **Sicurezza della revoca**: un nodo revocato **non** viene riattivato in
  automatico (`E_PAIR_REVOKED`): serve un nuovo codice del proprietario e una
  **nuova approvazione**. Se è l'hub a revocare, il nodo dimentica la PSK e
  mostra l'errore reale invece di continuare a battere su un hub che lo rifiuta.
- **Configurazione** (`[pairing]`): `auto_local` (default `true`, si spegne per
  tornare al codice anche in locale), `code_ttl_s`, `max_attempts`,
  `require_approval_remote` (default `true`), `extra_local_cidrs`.
- **Modello di fiducia**: l'auto-auth considera fidata la LAN privata (RT6). Con
  `control_host = loopback` nessun altro PC può accoppiarsi; con l'auto-auth
  disattivata serve il codice ovunque. Dettagli e rischi residui in
  [`docs/SECURITY.md`](docs/SECURITY.md).

## Principi (RT1–RT8)

| # | Regola | Significato operativo |
|---|---|---|
| **RT1** | Località e privacy | Funziona in locale; nessuna telemetria, nessun account, nessun dato personale; in modalità `lan` niente Internet |
| **RT2** | Esposizione esplicita e reversibile | La federazione è opt-in, con avviso su cosa è esposto, e si spegne in un click |
| **RT3** | Solo crediti interni | Nessun denaro, wallet o pagamento reale; solo crediti e reputazione dichiarati |
| **RT4** | Onestà sulla distribuzione | Niente sharding in tempo reale su Internet; in federazione solo batch o replica-pool; PP/TP restano in LAN fidata |
| **RT5** | Misurare, non dichiarare | Ogni numero ha una `source`; se non misurabile → `null` con motivo |
| **RT6** | Reti fidate | In `lan` solo LAN/VPN fidate; RPC in chiaro solo in LAN fidata con avviso; fuori LAN tunnel obbligatorio |
| **RT7** | Traccia persistente | Ogni azione rilevante scrive eventi/job/metriche/report nel DB locale |
| **RT8** | Non-regressione | Ogni fase lascia il progetto avviabile, testato e documentato |

## Installazione rapida

Requisiti: **Python 3.11+**; nessun Node.js, nessun database server.
Guide per sistema: [Windows](docs/INSTALL_WINDOWS.md) ·
[Linux](docs/INSTALL_LINUX.md) · [macOS](docs/INSTALL_MACOS.md).

```powershell
# Windows PowerShell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

```bash
# Linux / macOS
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

> **Nota onesta**: l'installazione dai sorgenti è l'unica verificata in questo
> ambiente. Gli installer per i 3 OS sono **previsti e impacchettati come
> script**, ma nessuna build è stata prodotta o firmata.

## Avvio (comandi disponibili)

```bash
meshai start [--port 8788] [--no-browser]      # hub: GUI + API + servizi
python -m meshai start                          # equivalente dai sorgenti
meshai node [--hub IP:PORT]                    # nodo: in locale si autentica da solo
meshai node --hub http://IP:8789 --code 12345678 # nodo REMOTO: serve il codice
meshai pair --hub 192.168.1.10:8789            # autenticazione automatica (locale)
meshai pair --hub 192.168.1.10:8789 --code 12345678  # collegamento remoto
meshai status [--json]                         # hub, nodi, job
meshai models list|download <id>|import <path>|verify
meshai plan --model <id> [--json]              # dry-run della topologia e motivi
meshai chat --model <id> "prompt" [--stream]   # test rapido da terminale
meshai jobs list|status <id>|stop <id>|kill <id>
meshai bench --model <id> [--repeat 3]
meshai diag [--json]                           # diagnosi (richiede l'hub attivo)
meshai scan [--cidr 192.168.1.0/24] [--all]    # scansione LAN: host, MeshAI, latenza
meshai release publish 0.3.0 --artifact <file> # release in LAN + annuncio a tutti gli hub
meshai release list|unpublish <versione>       # stato o ritiro di una release
meshai update status|apply                     # aggiornamento del nodo (staging/wheel)
meshai install|uninstall                       # avvio automatico + icona desktop
meshai service install|uninstall|status        # servizio di sistema
meshai version
```

Poi si apre `http://127.0.0.1:8788/`. Regole CLI: `--json` per automazione,
exit code `0`/`1`, messaggi in italiano, ogni comando lascia eventi nel DB.
Nota: `meshai diag` interroga l'hub via HTTP su `127.0.0.1:8788`; senza hub
attivo risponde `E_NODE_OFFLINE`.

## Scansione della rete locale

La pagina **Rete** (e il comando `meshai scan`) cercano tutti i dispositivi della
LAN, verificano **se hanno MeshAI attivo** e misurano la latenza di ognuno,
mostrando una tabella **ordinata per velocità decrescente** (il primo è il più
veloce).

- **Cosa misura**: handshake TCP verso le porte MeshAI 8789/8790 (latenza reale
  e riconoscimento di hub/nodo dagli endpoint pubblici `/cp/health` e
  `/node/health`); solo per gli host senza evidenza TCP usa il `ping` ICMP di
  sistema. Gli host non raggiungibili restano in fondo e si possono nascondere.
- **Cosa mostra**: IP, nome host risolto (best effort), MAC dalla tabella ARP,
  ruolo e versione di MeshAI, hardware dei nodi già accoppiati (CPU/GPU/RAM dal
  manifest sincronizzato).
- **Solo locale**: la sottorete predefinita è quella dell'interfaccia di LAN
  principale; il client HTTP ignora i proxy e non contatta Internet. Si può
  indicare un CIDR esplicito.
- **Auto-auth**: i nodi MeshAI trovati dalla scansione entrano nella rete di
  disponibilità e, se non sono ancora accoppiati, vengono autenticati
  automaticamente (senza codice); dal pannello «Collega nodo» si può anche
  forzare il collegamento con un click.

```bash
meshai scan                    # LAN principale, tabella ordinata per velocità
meshai scan --all              # include anche gli host non raggiungibili
meshai scan --cidr 192.168.1.0/24 --json
curl -X POST http://127.0.0.1:8788/api/network/scan \
  -H "Content-Type: application/json" -d "{}"
```

## Rete di disponibilità

Ogni istanza MeshAI (hub o nodo) annuncia in LAN le proprie risorse con un
**beacon UDP** sulla porta `8792` e ascolta quello degli altri peer. La tabella
dei peer ha un TTL (20 s): chi smette di annunciare sparisce da solo.

- **Cosa viaggia**: solo hardware e stato (CPU/RAM/GPU, motore, job attivi,
  versione, release pubblicata). Mai prompt, token, modelli o PSK.
- **Cosa vedi** nella pagina Rete: sezione «Rete di disponibilità» con peer in
  ascolto, nodi accoppiati, risorse e «visto N s fa»; la sezione si aggiorna ogni
  4 s mentre la pagina è aperta.
- **Dopo la scansione**: i peer MeshAI trovati entrano automaticamente nella
  rete di disponibilità (probe HTTP su `/node/availability` e `/cp/availability`,
  utile quando il broadcast è bloccato).
- **Auto-auth**: l'hub usa il beacon anche per **autenticare da solo** i nodi
  MeshAI della LAN non ancora accoppiati (l'annuncio dichiara `paired`), senza
  codice; è il meccanismo dell'autenticazione automatica all'avvio.
- **Nodi informati**: l'hub invia a ogni nodo accoppiato l'aggiornamento
  disponibilità nell'heartbeat; il nodo lo espone in `/node/health` e
  `/node/availability`.
- Configurazione: `network.availability`, `availability_port`,
  `availability_interval_s`, `availability_ttl_s` (si spegne del tutto con
  `availability = false`).

## Release in LAN e aggiornamento automatico dei nodi

Non c'è un server centrale: le release viaggiano sulla **rete locale**.

1. L'hub pubblica una release: `meshai release publish 0.3.0 --artifact
   dist\meshai-0.3.0-py3-none-any.whl --channel patch --notes "…"`.
   L'artefatto (wheel/pacchetto) viene copiato in `<data>/releases`, con
   **sha256** e dimensione nel manifest. Una **copia resta sempre anche sul PC**
   in `<data>/release-copies/<versione>/` (artefatto + `release.json` +
   `SHA256SUMS.txt`) e in `release-copies/latest/`, sempre allineata all'ultima
   release: il pacchetto è disponibile per reinstallazioni e distribuzione anche
   senza rete.
2. La release viene **annunciata a tutti gli hub collegati in rete locale** nel
   beacon di disponibilità (campo `release`) e servita in LAN dal control plane
   (`/cp/releases`, `/cp/releases/artifact/<nome>`).
3. Ogni **nodo accoppiato** riceve l'avviso nella risposta dell'heartbeat
   (`update`). Con `updates.mode = stage` (default) scarica l'artefatto dalla
   LAN, **verifica lo sha256** e lo mette in staging; con
   `updates.mode = install` installa il wheel e segnala `restart_required`.
4. La Home mostra «Nuova release X disponibile» quando l'hub non è aggiornato;
   `meshai release list`, `meshai release unpublish <versione>`,
   `meshai update status|apply` completano il ciclo.

Un artefatto senza sha256 valido non viene mai applicato (RT5). Tutto resta in
LAN: nessun contatto con Internet.

## Installazione: avvio automatico e icona sul desktop

```bash
meshai install                  # avvio automatico all'accesso + icona desktop
meshai install --no-desktop     # solo avvio automatico
meshai install --start          # installa e avvia subito
meshai uninstall                # rimuove avvio automatico e icona (dati intatti)
```

- **Windows**: Task Scheduler `MeshAI-hub` all'accesso; se il criterio di sistema
  blocca `schtasks` si usa la cartella **Startup** del profilo (stesso effetto,
  nessun admin). L'hub parte con `pythonw`/binario senza console.
- **Icona**: `.lnk` sul desktop con icona `.ico` generata dall'app (nessun asset
  esterno), puntata all'hub con la GUI.
- **Linux/macOS**: voce `.desktop` / `MeshAI.command` sul desktop e autostart
  systemd --user / LaunchAgent.
- **Installer Windows**: l'icona sul desktop e l'avvio automatico dell'hub sono
  ora selezionati di default.

## Demo e verifica

### Demo eseguibile oggi (loopback, motore simulato)

```powershell
# 1) suite completa (290 test, di cui lo smoke E2E reale)
.venv\Scripts\python.exe -m pytest tests -q

# 2) solo lo smoke E2E: due processi reali, porte 18788/18789/18790
.venv\Scripts\python.exe scripts\smoke_local.py
# → SMOKE OK: pairing -> job -> chat -> stop, nessun orfano; misure source=simulated.
```

Lo smoke avvia hub e nodo veri, esegue l'**autenticazione automatica locale
senza codice** (con SAS mostrata e nodo già approvato), l'heartbeat, un job con il
modello `demo-simulato`, chat non-stream e SSE, stop, report, diagnosi e controllo
dei processi orfani; copre anche la procedura remota con codice e approvazione.
Dimostra il **flusso**, non le prestazioni.

### Demo su due PC (obiettivo di accettazione, spec §0.1)

Su due computer della stessa rete, senza server, DNS o account:

1. si installa MeshAI su entrambi;
2. sul primo si avvia l'app: la Home mostra «Autenticazione automatica attiva»
   (e, per il remoto, il codice di accoppiamento con il QR);
3. sul secondo si avvia il **nodo headless** senza codice: nella stessa LAN viene
   **autenticato automaticamente** e compare nella GUI del primo con hardware,
   VRAM/RAM e stato, già approvato. Per un PC **fuori rete** si usa invece il
   codice mostrato dall'hub: il nodo resta in attesa finché non viene approvato;
4. si sceglie un modello (es. 8B GGUF Q4) che **non entra** nel primo PC:
   l'app propone una topologia e avvia il job con un click;
5. la chat risponde in streaming come **un'unica AI**; la pagina Job mostra
   stage, tok/s, TTFT e VRAM per nodo;
6. si spegne il secondo PC: l'app se ne accorge entro pochi secondi, applica il
   degrado (single-node se il modello entra) o si ferma spiegando il motivo, e
   lascia un report;
7. `Stop` libera VRAM e processi su entrambe le macchine: nessun processo orfano;
8. vale anche per due PC Windows, due Linux, o Mac (CPU) + Windows (GPU), **nei
   limiti della matrice §14 e solo per le celle confermate dalla spike M2**.

> **Questa demo a due PC non è stata eseguita in questo ambiente.** In loopback
> il flusso è stato verificato dallo smoke con motore `mock`; la matrice T1–T6
> resta «non eseguita» e il motore `llamacpp` non è mai stato eseguito con pesi
> reali.

## Struttura del repository

Stato attuale (reale):

```text
MeshAI/
├── README.md · LICENSE · CHANGELOG.md · SECURITY.md · CONTRIBUTING.md
├── pyproject.toml              package, entry point, pytest config
├── meshai/
│   ├── __init__.py             versione 0.3.0, PROTOCOL_VERSION 1
│   ├── __main__.py             `python -m meshai`
│   ├── errors.py               49 codici E_*, it/en, rimedi
│   ├── paths.py                percorsi OS, override env, scritture atomiche
│   ├── config.py               schema TOML (anche [repositories]), default, backup, reset
│   ├── models.py               schemi pydantic (manifest, piano, job, misure)
│   ├── db.py                   SQLite schema v2, WAL, migrazioni, eventi
│   ├── secrets.py              chiave locale + PSK cifrate (Fernet)
│   ├── pairing.py              auto-auth locale, codice remoto, PSK, SAS
│   ├── localnet.py             riconoscimento locale/remoto (loopback, /24, CIDR)
│   ├── transport.py            client control plane hub<->nodo (PSK Bearer)
│   ├── registry.py             stato nodi, heartbeat, RTT/throughput, sweep
│   ├── hardware.py             CPU/GPU/RAM/disco/rete, manifest, score
│   ├── gguf.py                 parser metadati GGUF
│   ├── models_store.py         catalogo, download, import, verifica
│   ├── downloader.py           download con ripresa + sha256 remoto
│   ├── catalog/models.json     catalogo curato
│   ├── catalog/repos.json      repository GGUF pubblici collegati
│   ├── repocatalog.py          elenco/cache/refresh dei modelli dai repository
│   ├── platform_profile.py     categorie hardware, stime tok/s, suggerimenti
│   ├── agent.py                chat agentica con tool in sola lettura (SSE)
│   ├── planner.py              single/PP, ammissione, motivi, speed_source
│   ├── jobs.py                 JobManager: prepare -> running -> stop
│   ├── metrics.py              misure, baseline, speedup
│   ├── report.py               report JSON/Markdown/CSV
│   ├── discovery.py            mDNS opzionale (spento)
│   ├── lanscan.py              host LAN, MeshAI attivo, latenza
│   ├── availability.py         rete di disponibilità (beacon UDP + peer TTL)
│   ├── updates.py              release in LAN, staging e update automatico
│   ├── logging_setup.py        JSON lines + redazione segreti
│   ├── watchdog.py             heartbeat scaduto, degrado, cleanup
│   ├── hub.py                  servizi hub, bind, diag, settings, manutenzione
│   ├── app.py                  avvio GUI/API + control plane
│   ├── node_agent.py           server del nodo + run_node/pair_node (motore auto)
│   ├── node_main.py            entry point del bundle nodo
│   ├── api/                    app, openai (/v1), internal (/api), engine, control (/cp)
│   ├── cli/main.py             CLI completa
│   ├── engine/                 base, llamacpp, rpc, packs, installer, mock
│   ├── platform/               processi, bind, browser, servizi di sistema
│   └── ui/                     index.html, app.css, app.js, core.js, views.js, agent.js, i18n/
├── tests/
│   ├── conftest.py · support.py
│   ├── unit/                   15 file, 191 test
│   ├── integration/            3 file, 66 test
│   ├── security/               1 file, 21 test
│   └── e2e/                    1 file, 4 test (smoke reale incluso)
├── scripts/                    smoke_local · soak · release_check · build_all
├── packaging/                  pyinstaller · windows · linux · macos
├── .github/workflows/          ci.yml · e2e.yml · release.yml
└── docs/                       ARCHITECTURE · PROTOCOL · SECURITY · TESTING ·
                                ROADMAP · PART_II_FEDERATION · USER_GUIDE_it/en ·
                                INSTALL_WINDOWS/LINUX/MACOS · evidence/
```

La federazione (`meshai/federation/`) appartiene alla Parte II e non esiste.

## Dipendenze (tutte motivate)

| Dipendenza | Perché | Alternativa scartata |
|---|---|---|
| `fastapi` + `uvicorn` | API `/v1` e `/api`, GUI statica, streaming SSE | Flask (più lento), aiohttp |
| `httpx` | client del control plane con timeout, retry e mappatura errori | `requests` (solo sincrono) |
| `pydantic>=2` | schema di config, manifest, piano, job, misure | dataclass + validazione manuale |
| `psutil` | RAM, CPU, dischi, processi per il manifest hardware | chiamate di sistema per OS |
| `cryptography` | `Fernet` per le PSK a riposo, HMAC/SAS, Ed25519 (Parte II) | `hashlib` da solo (non basta) |
| `qrcode` | QR del pairing in SVG, senza servizi esterni | PNG generato a mano |
| `zeroconf` *(extra `discovery`)* | scoperta mDNS **opzionale**, spenta di default | broadcast UDP (invasivo, escluso) |
| `pytest`, `pytest-asyncio` *(extra `dev`)* | suite di test (290 test verdi) | `unittest` (meno ergonomico) |
| `build`, `pyinstaller` *(extra `dev`)* | pacchetti per Windows/Linux/macOS | cx_Freeze, Briefcase |
| `playwright` *(extra `dev`)* | verifica UI headless della 0.3.0 (screenshot di Home, Modelli, Agente, Impostazioni) | verifica manuale con DevTools; nessun test Playwright nella suite |

Niente Node.js, niente database server (SQLite è nella standard library),
niente Kubernetes o Ray obbligatorio. Al primo avvio l'hub contatta GitHub (engine
pack pinnato, verifica sha256) e Hugging Face (elenco dei modelli dai repository)
solo per le funzioni di motore e repository: entrambe si possono disattivare in
Impostazioni (`engine.auto_install`, `engine.update_check`,
`repositories.enabled`, `repositories.refresh_on_start`) e senza rete l'app
funziona con i dati in cache. Le PSK non escono mai dal PC.

## Configurazione e percorsi

Il file è TOML (`config.toml`), validato all'avvio; schema in `config.py` e
`docs/ARCHITECTURE.md`. Un `config.bak-<timestamp>` viene creato prima di ogni
salvataggio; «Ripristina default» usa `reset_config()`.

| Variabile | Effetto |
|---|---|
| `MESHAI_HOME` | sposta config, dati, modelli, log e cache in una sola directory |
| `MESHAI_CONFIG` | percorso alternativo di `config.toml` |
| `MESHAI_MODELS` | cartella alternativa dei modelli GGUF |

Percorsi di default (implementati in `paths.py`):

| Dato | Windows | Linux (XDG) | macOS |
|---|---|---|---|
| Config | `%APPDATA%\MeshAI\config.toml` | `~/.config/meshai/config.toml` | `~/Library/Application Support/MeshAI/config.toml` |
| Dati, DB, segreti | `%LOCALAPPDATA%\MeshAI\` | `~/.local/share/meshai/` | `~/Library/Application Support/MeshAI/` |
| Modelli | `%USERPROFILE%\MeshAI\models` | `~/.local/share/meshai/models` | `~/MeshAI/models` |
| Log | `%LOCALAPPDATA%\MeshAI\logs\` | `~/.local/state/meshai/logs` | `~/Library/Logs/MeshAI/` |
| Cache | `%TEMP%\meshai` | `~/.cache/meshai` | `~/Library/Caches/MeshAI/` |

Sezioni nuove della 0.3.0:

| Sezione | Campo | Default | Effetto |
|---|---|---|---|
| `[engine]` | `auto_install` | `true` | al primo avvio scarica e attiva l'engine pack pinnato se manca |
| `[engine]` | `update_check` | `true` | a ogni avvio controlla se esiste una build più recente e la segnala in Home |
| `[engine]` | `channel` | `pinned` | `pinned` = solo build verificate nel manifesto; `upstream` = anche l'ultima build notturna ufficiale |
| `[engine]` | `variant` | `auto` | `auto`/`cpu`/`vulkan`/`cuda`/`metal` (auto: vulkan su Win/Linux, metal su macOS) |
| `[engine]` | `install_timeout_s` | `900` | timeout complessivo di download + estrazione (30–7200) |
| `[storage]` | `models_dir` | vuoto = default | cartella dei modelli GGUF |
| `[storage]` | `max_gb` | `0` | limite dichiarato per i modelli (0 = nessun limite esplicito) |
| `[storage]` | `confirmed` | `false` | l'utente ha confermato cartella e limite al primo avvio |
| `[repositories]` | `enabled` | `true` | collega i repository pubblici di modelli |
| `[repositories]` | `refresh_on_start` | `true` | riesegue l'estrazione dell'elenco a ogni avvio |
| `[repositories]` | `refresh_hours` | `24` | validità della cache oltre all'avvio (1–168) |
| `[repositories]` | `limit_per_source` | `12` | quanti modelli per sorgente (1–30) |
| `[repositories]` | `max_model_gb` | `30` | scarta i file oltre questa dimensione |
| `[repositories]` | `sources` | vuoto = tutte | elenco di id di `catalog/repos.json` da usare |
| `[repositories]` | `timeout_s` | `15` | timeout per richiesta HTTP (3–120) |

## Limitazioni dichiarate

- **Nessuna misura su hardware reale**: la spike M2 è bloccante e non è stata
  eseguita; nessun valore di tok/s, TTFT o speedup è dichiarato. Le stime tok/s
  della pagina Modelli e dei suggerimenti sono **calcoli dichiarati**
  (`source="estimate"`, banda di memoria × efficienza), non misure.
- **Motore simulato come fallback**: senza engine pack quello attivo è `mock`,
  **simulato**. Produce risposte deterministiche con misure
  `source="simulated"`; serve a testare orchestrazione, streaming e stop, **non**
  a misurare prestazioni.
- **Inferenza con pesi reali non eseguita**: l'engine pack `b12977` è stato
  scaricato, verificato (sha256) e attivato, ma `llama-server` non è mai stato
  avviato con un modello GGUF su questa macchina; costruzione comandi
  (`llama-server --rpc`, `rpc-server`), health, streaming e stop restano coperti
  da unit test.
- **T1–T6 non eseguite**: solo T7 loopback via smoke, con motore mock. Nessun PP
  cross-OS, Metal o CUDA verificato.
- **Parte II (federazione) non implementata**, spenta di default
  (`federation.enabled = false`), nessuna esposizione a Internet:
  [`docs/PART_II_FEDERATION.md`](docs/PART_II_FEDERATION.md).
- **Packaging non buildato**: spec e script per i 3 OS esistono, ma nessun
  installer/AppImage/DMG è stato prodotto o firmato in questo ambiente.
- **Quote/priorità non applicate**: la sezione `[sharing]` è presente in config,
  ma lo scheduler non esiste.
- **Tray non implementato**: flag `app.tray` presente, nessuna icona.
- **Auto-auth locale = LAN fidata**: chiunque sia sulla stessa /24 (o in una
  rete di `pairing.extra_local_cidrs`) può registrarsi come nodo senza codice, per
  progetto (RT6). Mitigazioni: `control_host = loopback` (nessun altro PC),
  `pairing.auto_local = false` (codice ovunque), revoca immediata.
- **Data plane in chiaro**: `rpc-server` di llama.cpp non ha autenticazione e
  trasmette attivazioni non cifrate. Ammesso solo su LAN fidata con avviso;
  fuori LAN il tunnel è obbligatorio. Rischio residuo in [`SECURITY.md`](SECURITY.md).
- **`meshai diag` richiede l'hub attivo** (chiamata HTTP locale).
- **Nessuna app mobile**, nessun marketplace di modelli, nessun training
  distribuito, nessun account, nessuna sincronizzazione cloud.
- **TP (tensor parallel) e replica+router** non sono in questa versione: sono
  pianificati per M9/v1, subordinati a una spike misurata.

## Documentazione

| Documento | Contenuto |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | componenti, porte, flussi, DB, macchina a stati job, planner |
| [`docs/PROTOCOL.md`](docs/PROTOCOL.md) | endpoint reali del control plane, PSK/Bearer, pairing, data plane, errori, API |
| [`SECURITY.md`](SECURITY.md) · [`docs/SECURITY.md`](docs/SECURITY.md) | modello di fiducia, minacce/mitigazioni, rischio residuo |
| [`docs/TESTING.md`](docs/TESTING.md) | 290 test, verifica UI via Playwright/CDP, matrice T1–T7 con esiti reali, limiti |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | milestone M0–M9, F0–F6, criteri §28 |
| [`docs/USER_GUIDE_it.md`](docs/USER_GUIDE_it.md) · [`docs/USER_GUIDE_en.md`](docs/USER_GUIDE_en.md) | guida utente passo-passo |
| [`docs/INSTALL_WINDOWS.md`](docs/INSTALL_WINDOWS.md) · [Linux](docs/INSTALL_LINUX.md) · [macOS](docs/INSTALL_MACOS.md) | installazione per sistema |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CHANGELOG.md`](CHANGELOG.md) | come contribuire, stato delle milestone |

## Licenza

MIT — Copyright (c) 2026 MeshAI contributors. Testo completo in
[`LICENSE`](LICENSE).

Il motore llama.cpp e i modelli GGUF hanno licenze proprie: la licenza di ogni
modello è mostrata e accettata prima del download e registrata nel sidecar.
