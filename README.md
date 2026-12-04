# MeshAI

**Un'unica AI locale distribuita sui tuoi computer.** MeshAI collega due o più
PC della stessa rete locale in un solo motore di inferenza: un **hub** espone
una GUI web locale e un'API compatibile OpenAI, i **nodi** accoppiati eseguono
parte del modello. Nessun cloud, nessun account, nessuna telemetria.

- **Local-first**: dopo il download dei modelli funziona offline; l'unica rete
  usata è quella locale tra i tuoi computer.
- **Niente da configurare**: un codice di accoppiamento di 8 cifre e un QR.
- **Una sola AI**: chi usa la chat o l'API non deve sapere su quante macchine
  sta girando il modello.

> ⚠️ **Stato (snapshot 2026-12-04)**: la **Parte I — Core LAN è completa e
> verificata a livello di codice e di test**. Esistono hub, API `/v1` e `/api`,
> control plane, agente nodo, CLI, GUI con 9 pagine, packaging e **157 test
> verdi**. **Non** sono stati eseguiti: spike M2 su hardware reale, build
> PyInstaller/installer, matrice T1–T6 su due macchine, federazione (Parte II).
> Senza engine pack il motore è `mock` (simulato, `source=simulated`). Questo
> documento è uno snapshot: vedi [Stato reale](#stato-reale-del-progetto).

---

## Stato reale del progetto

Verificato leggendo il repository e la suite (snapshot del **2026-12-04**).
Sono presenti **41 moduli Python** nella package `meshai` (dominio, hub, API,
agente nodo, CLI, motori, piattaforma), la GUI in `meshai/ui/` (`index.html`,
`app.css`, `app.js`, `core.js`, `views.js`, `i18n/it.json`, `i18n/en.json`), due
file dati (`catalog/models.json`, `engine/engine-packs.json`), la cartella
`tests/`, `scripts/`, `packaging/`, `.github/workflows/`, `pyproject.toml` e
questa documentazione.

### Presente e verificato

| Componente | File | Cosa c'è davvero |
|---|---|---|
| Metadati e protocollo | `meshai/__init__.py` | `__version__ = "0.1.0"`, `PROTOCOL_VERSION = 1`, `APP_NAME`, `APP_ID` |
| Avvio `python -m meshai` | `meshai/__main__.py` | entry point che inoltra alla CLI: `python -m meshai start\|node\|version\|…` |
| Errori tipizzati | `errors.py` | **35 codici `E_*`** con testo it/en, rimedio copiabile, `http_status`, `retryable` |
| Percorsi per OS | `paths.py` | Windows/Linux/macOS, override `MESHAI_HOME`/`MESHAI_CONFIG`/`MESHAI_MODELS`, scritture atomiche, `0600` |
| Configurazione | `config.py` | schema TOML validato (sezioni `app`, `network`, `engine`, `storage`, `sharing`, `federation`), default, backup `config.bak-<ts>`, reset, migrazione |
| Schemi dati | `models.py` | pydantic v2: manifest nodo, modelli GGUF, piano, job, misure, bench, pairing |
| Database | `db.py` | SQLite `schema_version = 1`, 13 tabelle + indici, WAL, migrazioni idempotenti, eventi, retention |
| Pairing | `pairing.py` | codice 8 cifre (TTL 300 s, max 5 tentativi), PSK 32 byte, SAS 6 cifre, QR SVG, approvazione/revoca |
| Segreti | `secrets.py` | chiave locale `data/secret.key` (`0600`) + cifratura Fernet delle PSK nel DB |
| Control plane (client) | `transport.py` | `NodeClient` (hub→nodo) e `HubControlClient` (nodo→hub), PSK Bearer, retry, mappatura errori remoti |
| Control plane (server hub) | `api/control.py` | `/cp/health`, `/cp/node/hello`, `/cp/node/heartbeat`, `/cp/node/manifest` |
| Server del nodo | `node_agent.py`, `node_main.py` | `/node/health`, `/node/info`, `/node/pair`, `/node/manifest`, `/node/status`, `/node/prepare`, `/node/lease`, `/node/stop`, `/node/release`, `/node/metrics`, `/node/probe` |
| Registro nodi | `registry.py` | stato runtime, heartbeat, RTT/throughput misurati, `sweep`, sovranità, snapshot |
| Hardware | `hardware.py` | CPU/RAM/GPU/disco/rete (psutil, NVML, rocm-smi, system_profiler), `build_manifest`, `hardware_score` |
| GGUF | `gguf.py` | parser dei metadati (niente stime), rifiuto dei file corrotti, quantizzazione |
| Modelli | `models_store.py`, `downloader.py`, `catalog/models.json` | catalogo curato, download con ripresa, `sha256`, import, sidecar, modello `demo-simulato` dichiarato |
| Planner | `planner.py` | single + PP (max 4 stage), split per velocità stimata, KV con GQA/MQA, motivi per nodo, `speed_source` |
| Job | `jobs.py` | `JobManager`: creazione, prepare, avvio, stop, degrado dichiarato, riconciliazione, report |
| Misure | `metrics.py` | raccolta con `source`, aggregati, baseline, speedup solo con baseline misurata |
| Report | `report.py` | JSON + Markdown + export CSV |
| Scoperta | `discovery.py` | mDNS **opzionale**, spenta di default |
| Logging | `logging_setup.py` | JSON lines con redazione di token/segreti |
| Motori | `engine/base.py`, `llamacpp.py`, `rpc.py`, `packs.py`, `mock.py` | interfaccia `EngineBackend`/`EngineSession`, launcher llama.cpp, supervisore `rpc-server`, engine pack, **motore `mock` simulato** dichiarato |
| Avvio applicazione | `app.py` | due server uvicorn sullo stesso loop: GUI/API `127.0.0.1:8788` e control plane `:8789`; rifiuta un secondo hub |
| API client | `api/app.py`, `openai.py`, `internal.py` | `/v1` (models, chat/completions SSE, completions, embeddings, health), `/api` (status, pairing, nodi, modelli, piano, job, bench, metrics, diag, events, reports, settings, logs, system) |
| CLI | `cli/main.py` | `version`, `start`, `node`, `pair`, `status`, `models`, `plan`, `chat`, `jobs`, `bench`, `diag`, `service` |
| GUI | `meshai/ui/` | 9 pagine (Home, Nodi, Modelli, Chat, Job, Misure, Impostazioni, Diagnosi, Federazione), i18n it/en, tema chiaro/scuro, nessuna risorsa esterna |
| Test | `tests/` | **157 test**: 101 unit, 34 integrazione, 18 sicurezza, 4 e2e (incluso lo smoke reale hub+nodo) |
| Script | `scripts/` | `smoke_local.py` (E2E reale), `soak.py`, `release_check.py`, `build_all.ps1`, `build_all.sh` |
| Packaging | `packaging/` | spec PyInstaller hub/node, Inno Setup, portable, Linux desktop/systemd/AppImage/deb, macOS plist/dmg |
| CI | `.github/workflows/` | `ci.yml`, `e2e.yml`, `release.yml` |
| Evidenze UI | `docs/evidence/` | screenshot di Home, Nodi, Job, Misure, Impostazioni, Diagnosi |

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
| **M3** — Catalogo, download, import, stime, pagina Modelli | **completata lato codice e test**; download di rete reale non eseguito qui |
| **M4** — llama.cpp, job single + PP, chat `/v1`, monitor | **completata con motore mock e nodi finti**; non su hardware reale |
| **M5** — Watchdog, lease, degrado, riconciliazione | **completata e coperta da 8 test di resilienza**; quote/priorità assenti |
| **M6** — Misure, bench, storico, export | **completata e testata**; valori reali assenti (mock `simulated`) |
| **M7** — UI 9 pagine, i18n, accessibilità | **completata e verificata in browser headless**; tray non implementato |
| **M8** — Servizi, packaging 3 OS, CI | **parziale**: script/spec/workflow presenti, **nessuna build prodotta** |
| **M9** — TP/replica, quote, TLS, hardening, release | **parziale (solo documentazione)**; TP/replica/TLS/tray non implementati |

**Conseguenze pratiche oggi**

- `pip install -e .` installa il comando `meshai`; dai sorgenti funziona anche
  `python -m meshai …` (esiste `__main__.py`).
- L'hub si avvia su `127.0.0.1:8788` con `/v1` e `/api`, e il control plane su
  `:8789`; la GUI è servita da `meshai/ui/` ed è stata verificata in browser
  headless (screenshot in `docs/evidence/`).
- L'agente nodo espone `/node/*`; il pairing HTTP è collegato a `pairing.py` e
  provato end-to-end dallo smoke.
- **La suite è eseguibile e verde**: `.venv\Scripts\python.exe -m pytest tests -q`
  → `157 passed` (Windows, Python 3.13.2, motore mock).
- **Spike M2 non eseguita**: nessun tok/s, TTFT o comportamento cross-OS è stato
  misurato; senza engine pack il motore è `mock` e le misure sono simulate.
- **Nessuna build prodotta**: `packaging/` è completo ma non è stato lanciato
  PyInstaller/Inno Setup/AppImage/DMG.

Verifiche possibili subito (nessun server, nessuna GPU):

```bash
python -m meshai version
# → MeshAI 0.1.0 (protocollo 1)

python -c "import meshai; print(meshai.__version__, meshai.PROTOCOL_VERSION)"
# → 0.1.0 1

python -c "from meshai.errors import all_error_codes; print(len(list(all_error_codes())))"
# → 35

python -c "from meshai.config import default_config; c=default_config(); print(c.network.gui_host, c.network.gui_port, c.network.control_port, c.engine.backend, c.federation.enabled)"
# → 127.0.0.1 8788 8789 auto False

python -c "from meshai.paths import resolve_paths; print(resolve_paths().db_file)"
# → percorso del DB nel tuo profilo utente

python -c "from meshai.engine.mock import MockEngine; print(MockEngine().detect().build_id)"
# → mock-0.1.0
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

1. l'hub genera un codice effimero di 8 cifre (TTL 300 s) e un QR
   `meshai://pair?host=…&port=8789&code=…&fp=…`;
2. il nodo invia `hello`; l'hub verifica codice, scadenza e tentativi e
   risponde con una **PSK** di 32 byte; entrambi mostrano una **SAS** di 6 cifre
   da confrontare a voce;
3. il nodo resta `pending` finché il proprietario non lo approva, poi manda il
   manifest (hardware, motore, rete) e un heartbeat ogni 5 s;
4. si sceglie un modello GGUF: il planner ne stima la memoria, propone single o
   pipeline parallel e il job parte;
5. `llama-server` sull'hub streama i token al client via SSE mentre i nodi
   eseguono i loro stage tramite `rpc-server` (orchestrazione pronta, mai
   eseguita su hardware reale: in sua assenza si usa il motore `mock`);
6. la pagina Job mostra stage, tok/s, TTFT, VRAM per nodo; `Stop` libera VRAM,
   processi e porte su tutte le macchine.

### Porte e bind (fonte unica, spec §4.1)

| Servizio | Porta default | Bind default | Esposizione |
|---|---|---|---|
| GUI/API dell'hub (`/`, `/v1`, `/api`) | 8788 | `127.0.0.1` (obbligatorio) | solo locale, sempre |
| Control plane hub ↔ nodi | 8789 | `lan` = interfaccia privata; oppure `loopback` | LAN solo in modalità `lan` |
| HTTP del nodo (control plane in ingresso) | 8790 | interfaccia privata | LAN solo in modalità `lan` |
| Portale federazione | 8791 | `127.0.0.1` | spento: Parte II non implementata |
| Data plane RPC | 50052–50099 (48 porte) | interfaccia privata | solo `lan`, mai in `federation` |

Vincoli applicati in `config.py`: la GUI **non** può essere esposta in LAN
(validator che rifiuta host non loopback) e `0.0.0.0` è **vietato**; si sceglie
`loopback`, `lan` o un IP esplicito. Nessun avvio silenzioso su porta diversa:
conflitto → `E_PORT_IN_USE`.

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
meshai node [--hub IP:PORT]                    # nodo; pairing da GUI o con --code
meshai pair --code 12345678 --hub 192.168.1.10 # accoppiamento da terminale
meshai status [--json]                         # hub, nodi, job
meshai models list|download <id>|import <path>|verify
meshai plan --model <id> [--json]              # dry-run della topologia e motivi
meshai chat --model <id> "prompt" [--stream]   # test rapido da terminale
meshai jobs list|status <id>|stop <id>|kill <id>
meshai bench --model <id> [--repeat 3]
meshai diag [--json]                           # diagnosi (richiede l'hub attivo)
meshai service install|uninstall|status        # servizio di sistema
meshai version
```

Poi si apre `http://127.0.0.1:8788/`. Regole CLI: `--json` per automazione,
exit code `0`/`1`, messaggi in italiano, ogni comando lascia eventi nel DB.
Nota: `meshai diag` interroga l'hub via HTTP su `127.0.0.1:8788`; senza hub
attivo risponde `E_NODE_OFFLINE`.

## Demo e verifica

### Demo eseguibile oggi (loopback, motore simulato)

```powershell
# 1) suite completa (157 test, di cui lo smoke E2E reale)
.venv\Scripts\python.exe -m pytest tests -q

# 2) solo lo smoke E2E: due processi reali, porte 18788/18789/18790
.venv\Scripts\python.exe scripts\smoke_local.py
# → SMOKE OK: pairing -> job -> chat -> stop, nessun orfano; misure source=simulated.
```

Lo smoke avvia hub e nodo veri, esegue pairing con codice e SAS, approvazione,
heartbeat, un job con il modello `demo-simulato`, chat non-stream e SSE, stop,
report, diagnosi e controllo dei processi orfani. Dimostra il **flusso**, non le
prestazioni.

### Demo su due PC (obiettivo di accettazione, spec §0.1)

Su due computer della stessa rete, senza server, DNS o account:

1. si installa MeshAI su entrambi;
2. sul primo si avvia l'app: la Home mostra «Nessun nodo collegato», il codice di
   accoppiamento e il QR;
3. sul secondo si avvia il **nodo headless** con l'indirizzo dell'hub e il codice
   mostrato dall'hub: il nodo compare nella GUI del primo con hardware, VRAM/RAM
   e stato, in attesa di approvazione;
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
│   ├── __init__.py             versione 0.1.0, PROTOCOL_VERSION 1
│   ├── __main__.py             `python -m meshai`
│   ├── errors.py               35 codici E_*, it/en, rimedi
│   ├── paths.py                percorsi OS, override env, scritture atomiche
│   ├── config.py               schema TOML, default, backup, reset
│   ├── models.py               schemi pydantic (manifest, piano, job, misure)
│   ├── db.py                   SQLite schema v1, WAL, migrazioni, eventi
│   ├── secrets.py              chiave locale + PSK cifrate (Fernet)
│   ├── pairing.py              codice, PSK, SAS, approvazione, revoca
│   ├── transport.py            client control plane hub<->nodo (PSK Bearer)
│   ├── registry.py             stato nodi, heartbeat, RTT/throughput, sweep
│   ├── hardware.py             CPU/GPU/RAM/disco/rete, manifest, score
│   ├── gguf.py                 parser metadati GGUF
│   ├── models_store.py         catalogo, download, import, verifica
│   ├── downloader.py           download con ripresa + sha256 remoto
│   ├── catalog/models.json     catalogo curato
│   ├── planner.py              single/PP, ammissione, motivi, speed_source
│   ├── jobs.py                 JobManager: prepare -> running -> stop
│   ├── metrics.py              misure, baseline, speedup
│   ├── report.py               report JSON/Markdown/CSV
│   ├── discovery.py            mDNS opzionale (spento)
│   ├── logging_setup.py        JSON lines + redazione segreti
│   ├── watchdog.py             heartbeat scaduto, degrado, cleanup
│   ├── hub.py                  servizi hub, bind, diag, settings
│   ├── app.py                  avvio GUI/API + control plane
│   ├── node_agent.py           server del nodo + run_node/pair_node
│   ├── node_main.py            entry point del bundle nodo
│   ├── api/                    app, openai (/v1), internal (/api), control (/cp)
│   ├── cli/main.py             CLI completa
│   ├── engine/                 base, llamacpp, rpc, packs, mock
│   ├── platform/               processi, bind, browser, servizi di sistema
│   └── ui/                     index.html, app.css, app.js, core.js, views.js, i18n/
├── tests/
│   ├── conftest.py · support.py
│   ├── unit/                   6 file, 101 test
│   ├── integration/            2 file, 34 test
│   ├── security/               1 file, 18 test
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
| `pytest`, `pytest-asyncio` *(extra `dev`)* | suite di test (157 test verdi) | `unittest` (meno ergonomico) |
| `build`, `pyinstaller` *(extra `dev`)* | pacchetti per Windows/Linux/macOS | cx_Freeze, Briefcase |
| `playwright` *(extra `dev`)* | dichiarata per i test UI previsti | verifica fatta con Edge headless + `node --check`; nessun test Playwright eseguito |

Niente Node.js, niente database server (SQLite è nella standard library),
niente Kubernetes o Ray obbligatorio. Nessuna dipendenza contatta servizi di
rete al primo avvio.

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

## Limitazioni dichiarate

- **Nessuna misura su hardware reale**: la spike M2 è bloccante e non è stata
  eseguita; nessun valore di tok/s, TTFT o speedup è dichiarato.
- **Motore `mock`**: senza engine pack quello attivo è `mock`, **simulato**.
  Produce risposte deterministiche con misure `source="simulated"`; serve a
  testare orchestrazione, streaming e stop, **non** a misurare prestazioni.
- **Backend `llamacpp` non eseguito**: costruzione comandi (`llama-server
  --rpc`, `rpc-server`), health, streaming e stop sono implementati e coperti da
  unit test sui comandi, ma mai provati con binari e pesi reali.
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
| [`docs/TESTING.md`](docs/TESTING.md) | 157 test, comandi, matrice T1–T7 con esiti reali, limiti |
| [`docs/ROADMAP.md`](docs/ROADMAP.md) | milestone M0–M9, F0–F6, criteri §28 |
| [`docs/USER_GUIDE_it.md`](docs/USER_GUIDE_it.md) · [`docs/USER_GUIDE_en.md`](docs/USER_GUIDE_en.md) | guida utente passo-passo |
| [`docs/INSTALL_WINDOWS.md`](docs/INSTALL_WINDOWS.md) · [Linux](docs/INSTALL_LINUX.md) · [macOS](docs/INSTALL_MACOS.md) | installazione per sistema |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) · [`CHANGELOG.md`](CHANGELOG.md) | come contribuire, stato delle milestone |

## Licenza

MIT — Copyright (c) 2026 MeshAI contributors. Testo completo in
[`LICENSE`](LICENSE).

Il motore llama.cpp e i modelli GGUF hanno licenze proprie: la licenza di ogni
modello è mostrata e accettata prima del download e registrata nel sidecar.
