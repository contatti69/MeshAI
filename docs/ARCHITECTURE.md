# Architettura di MeshAI — Parte I (Core LAN)

**Versione**: 0.2.5 · **Snapshot del codice**: 2026-12-05

> Stato: **Parte I (Core LAN): M0–M8 implementati e coperti da test, salvo la
> matrice cross-OS della spike M2 e la build M8**. Esistono librerie di dominio,
> hub HTTP (`/v1`, `/api`, `/cp`), server del nodo, watchdog, servizi di
> piattaforma, CLI, script/CI, packaging e una GUI con 10 pagine verificata in
> browser headless. La suite ha **248 test verdi** (164 unit, 59 integrazione, 21
> sicurezza, 4 e2e).
> **Mancano o non sono eseguiti**: `scheduler.py` (quote/priorità), tray, TLS,
> TP/replica, **matrice T1–T6 su due macchine** e **build dei pacchetti**.
> L'inferenza reale è stata eseguita **in single-node** (llama.cpp da engine pack,
> 48 tok/s misurati); il PP tra due macchine no. Il repository è in scrittura
> attiva: qui vale lo snapshot del 2026-12-04.
> Il motore è **solo llama.cpp da un engine pack verificato**: senza pack
> `available=false`, `source="missing-pack"` e job falliti con
> `E_BACKEND_UNAVAILABLE` (nessun motore simulato, nessun modello demo).
> Per ogni componente la tabella indica lo stato reale; «pianificato» significa
> che il file non esiste.

---

## 1. Vista d'insieme

```text
┌─────────────────────────────── HUB (una macchina) ───────────────────────────────┐
│  GUI locale (http://127.0.0.1:8788)   ·   API OpenAI (/v1)   ·   API interna (/api)│
│  JobManager · Planner · Registry · Pairing · ModelStore · Metrics · Report · DB   │
│  Engine launcher (llama.cpp con --rpc)   ·   nessun motore di riserva (solo pack)  │
└─────────┬───────────────────────────────────────────────┬─────────────────────────┘
          │ control plane (HTTP/JSON + PSK Bearer)         │ data plane (ggml RPC 50052+)
          ▼                                                ▼
┌───────────────── NODO A (Windows + NVIDIA) ─────────────────┐
│  nodo agent: pairing, heartbeat, manifest, prepare, stop      │
│  rpc-server (llama.cpp) + supervisione processi/porte/limiti  │
└──────────────────────────────────────────────────────────────┘
          ▲ (identico per NODO B, C, …)
```

Invariante: il **control plane non trasporta mai inferenza**; il **data plane
non è raggiungibile dal client**; la **GUI non è esposta in LAN**.

## 2. Componenti

| Componente | File | Responsabilità | Stato |
|---|---|---|---|
| Metadati / protocollo | `__init__.py` | `0.2.5`, `PROTOCOL_VERSION = 1` | presente |
| Avvio modulo | `__main__.py` | `python -m meshai <comando>` senza install | presente |
| Errori | `errors.py` | 43 codici `E_*`, it/en, rimedio, `http_status`, `retryable` | presente |
| Percorsi | `paths.py` | risoluzione per OS, override env, scritture atomiche | presente |
| Configurazione | `config.py` | schema TOML, default, validazione, backup, reset, migrazione | presente |
| Schemi dati | `models.py` | pydantic v2: manifest, modello, piano, job, misure, pairing | presente |
| Persistenza | `db.py` | SQLite v1, 13 tabelle, WAL, migrazioni idempotenti, eventi, retention | presente |
| Segreti | `secrets.py` | chiave locale `secret.key` + Fernet per le PSK | presente |
| Pairing | `pairing.py` | **automatico in locale** (PSK subito, nodo approvato), **codice 8 cifre per il remoto**, PSK, SAS, QR, approvazione, revoca | presente |
| Riconoscimento locale/remoto | `localnet.py` | loopback, stessa /24, `pairing.extra_local_cidrs`; decisione della procedura di auth | presente |
| Control plane (client) | `transport.py` | `NodeClient`, `HubControlClient`, PSK Bearer, retry | presente |
| Registro nodi | `registry.py` | stato runtime, heartbeat, RTT/throughput, sweep, sovranità | presente |
| Hardware | `hardware.py` | CPU/GPU/RAM/disco/rete, `build_manifest`, `hardware_score` | presente |
| GGUF | `gguf.py` | parser dei metadati (mai stimati) | presente |
| Modelli | `models_store.py`, `downloader.py`, `catalog/models.json` | catalogo, download con ripresa, `sha256`, import, sidecar | presente |
| Planner | `planner.py` | single/PP, ammissione, motivi, `speed_source` | presente |
| Job | `jobs.py` | `JobManager`: prepare, running, stop, degrado, riconciliazione | presente |
| Misure | `metrics.py` | serie con `source`, aggregati, baseline, speedup | presente |
| Report | `report.py` | JSON, Markdown, CSV | presente |
| Scoperta | `discovery.py` | mDNS opzionale (spento) | presente |
| Scansione LAN | `lanscan.py` | host vivi, MeshAI attivo, latenza; ordinamento per velocità | presente |
| Rete di disponibilità | `availability.py` | beacon UDP con risorse, peer TTL, seed da scansione, **auto-auth dei nodi LAN non accoppiati** | presente |
| Release/aggiornamenti | `updates.py` | manifest+sha256 in LAN, staging nodi, apply wheel | presente |
| Icona desktop | `platform/shortcuts.py` | `.ico` generata, `.lnk`/`.desktop`/`.command`, Startup | presente |
| Logging | `logging_setup.py` | JSON lines + redazione | presente |
| Motori | `engine/base.py`, `llamacpp.py`, `rpc.py`, `packs.py`, `installer.py` | interfacce, unico backend llama.cpp, launcher, supervisore RPC, pack e installazione: senza pack `available=false`, `source="missing-pack"` | presente |
| Piattaforma | `platform/__init__.py`, `services.py` | spawn, kill dell'albero, bind, browser, IP privato, servizi di sistema | presente |
| Avvio app | `app.py` | due server uvicorn sullo stesso loop: GUI/API `127.0.0.1:8788` e control plane `:8789`; rifiuta un secondo hub e apre il browser su quello vivo | presente |
| Servizi hub | `hub.py` | costruzione di DB, registry, `PairingManager`, `ModelStore`, `JobManager`, `MetricsCollector`, watchdog | presente |
| API HTTP | `api/app.py`, `openai.py`, `internal.py`, `control.py` | `/v1` (models, chat/completions SSE, completions, embeddings, health), `/api` (status, pairing, nodes, models, plan, jobs, bench, metrics, diag, events, reports, settings, logs, system), `/cp` (health, hello, heartbeat, manifest), header di sicurezza e handler `E_*` | presente |
| Server nodo | `node_agent.py`, `node_main.py` | `/node/health`, `/info`, `/pair` (`auto` locale / codice remoto), `/manifest`, `/status`, `/prepare`, `/lease`, `/stop`, `/release`, `/metrics`, `/probe` | presente |
| Watchdog | `watchdog.py` | heartbeat scaduto, degrado, cleanup | presente |
| CLI | `cli/main.py` | comandi §10.2; `python -m meshai` via `__main__.py` | presente |
| GUI | `ui/index.html`, `app.css`, `app.js`, `core.js`, `views.js`, `ui/i18n/*.json` | interfaccia locale con 10 pagine (Home/pairing, nodi, rete, modelli, chat, job, misure, impostazioni, diagnosi, federazione), i18n it/en, asset locali; verificata in browser headless | presente e verificata |
| Test | `tests/unit`, `tests/integration`, `tests/security`, `tests/e2e` | 293 test: 194 unit, 66 integrazione, 21 sicurezza, 4 e2e, 8 failover (incluso lo smoke reale con auto-auth locale) | presenti e verdi |
| Script | `scripts/smoke_local.py`, `soak.py`, `release_check.py`, `build_all.*` | smoke E2E, soak, controlli di release, build | presenti |
| Packaging | `packaging/` | PyInstaller hub/node + **portable.spec (one-file, variante manuale)**, Inno Setup, portable, Linux (desktop/systemd/AppImage/deb), macOS (plist/DMG) | presente; **eseguibile unico costruito e verificato** qui |
| CI | `.github/workflows/ci.yml`, `e2e.yml`, `release.yml` | matrix 3 OS, E2E notturno, release su tag | definita; **non eseguita su runner** |
| Ammissione/coda | `scheduler.py` | quote, priorità, preemption | **pianificato** (M9): la sezione `[sharing]` esiste ma non è applicata |

## 3. Porte e bind (fonte unica, spec §4.1)

| Servizio | Porta default | Bind default | Esposizione | Note nel codice |
|---|---|---|---|---|
| GUI/API hub (`/`, `/v1`, `/api`) | **8788** | `127.0.0.1` obbligatorio | solo locale, sempre | il validator rifiuta host non loopback |
| Control plane hub↔nodi | **8789** | `lan` (interfaccia privata) o `loopback` | LAN solo in `lan` | `control_host` accetta `loopback`/`lan`/IP; `0.0.0.0` vietato |
| HTTP del nodo | **8790** | interfaccia privata del nodo | LAN solo in `lan` | `node_host`, `node_port` |
| Rete di disponibilità | **8792** (UDP) | broadcast delle sottoreti private | solo locale | `availability_port`, `availability_interval_s`, `availability_ttl_s` |
| Portale federazione | **8791** | `127.0.0.1` | spento (Parte II) | `federation.enabled = false` |
| Data plane RPC | **50052–50099** | interfaccia privata | solo `lan` | `rpc_base_port = 50052`, `rpc_port_count = 48` |

Regole applicate: nessun servizio su `0.0.0.0` senza scelta esplicita (il
validator lo rifiuta con `E_VALIDATION`), GUI mai in LAN, un bind per servizio,
conflitto di porta → `E_PORT_IN_USE` senza avvio silenzioso su altra porta.

## 4. Flussi

### 4.1 Control plane

Endpoint reali nel client (`transport.py`), con PSK:

| Direzione | Metodo e path | Auth | Uso |
|---|---|---|---|
| hub→nodo | `GET /node/health` | nessuna | salute del nodo e probe RTT |
| hub→nodo | `GET /node/manifest` | Bearer PSK | capability aggiornate |
| hub→nodo | `POST /node/prepare` | Bearer PSK | shard plan, modello, avvio `rpc-server` |
| hub→nodo | `POST /node/stop` | Bearer PSK | `{job_id, force}` |
| hub→nodo | `POST /node/release` | Bearer PSK | libera prenotazioni e porte |
| hub→nodo | `POST /node/lease` | Bearer PSK | rinnovo TTL |
| hub→nodo | `GET /node/metrics` | Bearer PSK | misure aggregate |
| hub→nodo | `GET /node/probe?bytes=` | Bearer PSK | throughput misurato (1 MiB) |
| nodo→hub | `POST /cp/node/hello` | nessuna (pairing) | `auto` (locale) oppure `code` (remoto), manifest, `node_id`; risposta con PSK/SAS e stato |
| nodo→hub | `POST /cp/node/heartbeat` | Bearer PSK | risorse libere ogni 5 s |
| nodo→hub | `POST /cp/node/manifest` | Bearer PSK | manifest dopo il pairing |

**Importante**: questi endpoint sono implementati **su entrambi i lati**:
il server HTTP del nodo (`node_agent.py`) e il router `/cp/*` dell'hub
(`api/control.py`) esistono e sono in ascolto su 8790 e 8789 quando i processi
sono avviati. La suite li esercita con client ASGI in-process e con nodi finti;
lo smoke E2E usa i processi reali. Resta non verificato il comportamento su due
macchine fisiche e con il data plane `llama.cpp` reale.

### 4.1b Autenticazione dei nodi (locale automatica, remota a codice)

La procedura dipende dalla **provenienza** del client, decisa in `localnet.py`
(loopback, stessa /24 degli indirizzi dell'hub, reti in `pairing.extra_local_cidrs`).

- **Locale (`auto-local`)**: il nodo all'avvio prova l'hub noto o lo scopre con
  `discover_peers`; chiama `/cp/node/hello` con `auto: true` e riceve subito una
  PSK, risultando `online` e già approvato. Anche l'hub, appena la rete di
  disponibilità vede un nodo LAN non accoppiato, gli chiede
  `POST /node/pair {"auto": true}`: il nodo chiama a sua volta l'hub e viene
  autenticato. Se l'hub non è ancora acceso il nodo ritenta in background.
- **Remota**: senza codice l'hub risponde `E_PAIR_CODE_REQUIRED` (400); con
  `auto: true` da fuori rete risponde `E_PAIR_LOCAL_ONLY` (403). La procedura
  remota richiede codice TTL 300 s, impronta dell'hub, SAS e approvazione; il
  nodo resta `pending` e non riceve job.
- **Revoca**: un nodo revocato non viene riattivato dall'auto-auth
  (`E_PAIR_REVOKED`, evento `node_auto_pair_denied`); un nuovo codice lo riporta
  in `pending` e richiede una nuova approvazione. Se l'hub revoca, il nodo
  dimentica la PSK quando l'heartbeat riceve `E_AUTH`/`E_NODE_NOT_FOUND`.
- **Configurazione**: `[pairing] auto_local` (default `true`), `code_ttl_s`,
  `max_attempts`, `require_approval_remote`, `extra_local_cidrs`.

### 4.2 Sequenza di un job (`jobs.py`)

1. `create_job(model_id, ctx, params, privacy)` — valida il modello e il `ctx`
   (rifiuta oltre `meta.ctx_max` con `E_VALIDATION`), calcola il piano con
   `planner.plan()`, salva job e stage.
2. `start_job(job_id)` — status `preparing`: alloca le porte RPC dall'intervallo
   configurato, invia `prepare` ai nodi non locali, crea le prenotazioni
   (`reservations`, status `held`), avvia la sessione del motore.
3. `chat(...)` / `complete(...)` — status `running`, streaming dei `Chunk`;
   le misure vengono registrate con `source`.
4. `stop_job(job_id, force)` — status `stopping` → `stopped`: chiusura dei
   processi, `release` dei nodi, prenotazioni `released`, report scritto.
5. `handle_node_lost(node_id)` — degrado dichiarato: nuovo piano con i nodi
   rimasti, `degraded = 1` e `degradation_reason`, poi `preparing → running`; se
   nessun piano è valido il job va `failed` con motivo.
6. `reconcile_startup()` — job rimasti attivi senza processi → `failed`
   (`E_INTERNAL`), prenotazioni `held` → `released`.

### 4.3 Data plane

- L'hub legge il GGUF dal **proprio** disco e `llama-server --rpc` streama i
  tensori: i nodi **non** hanno bisogno del file. Il `sha256` è verificato
  sull'hub al download/import.
- Le porte RPC le alloca l'hub (`_allocate_port` sull'intervallo
  `rpc_base_port … +rpc_port_count`), poi le comunica con `prepare`.
- Tra i nodi passano solo attivazioni; tokenizer e chat template restano
  sull'hub.
- `rpc_transport = "clear"` ammesso solo in `lan` su rete fidata con avviso;
  fuori LAN è obbligatorio `"tunnel"` (`require_tunnel_off_lan = true`).
  Disallineamento → `E_RPC_POLICY`; build diverse → `E_BUILD_MISMATCH`.

### 4.4 Richiesta chat (implementata; verificata in single-node)

```text
client (GUI o /v1) → hub API → tokenizer hub → llama-server (stage 0)
   ↔ rpc-server nodo A (stage 1) ↔ rpc-server nodo B (stage 2)
   → SSE delta → client        (metriche per stage dal launcher)
```

Il percorso è implementato solo per `llamacpp`: la suite lo esercita con nodi
finti e un motore iniettato (`tests/fake_engine.py`), perché il prodotto non ha
un motore simulato. La catena con `llama-server` reale è stata eseguita **in
single-node** su questa macchina (pack Vulkan `b12977`, Qwen2.5-3B-Instruct
Q4_K_M: 48 tok/s `measured`, SSE, stop, report, nessun orfano); la catena con
`rpc-server` tra due macchine **non** è mai stata eseguita (spike M2 non fatta).
Senza engine pack il job fallisce con `E_BACKEND_UNAVAILABLE`.

## 5. Processi, lease e pulizia

- Hub: 1 processo app/GUI + 1 launcher per job. Nodo: 1 agente + 1 `rpc-server`
  per stage.
- Prenotazioni (`reservations`) con `expires_at`: se l'hub muore, il nodo libera
  alla scadenza della lease.
- Chiusura dei processi tramite `platform.terminate_process_tree` (solo i PID
  tracciati), mai `pkill`/`taskkill` per nome.
- Stop: grace breve, target ≤ 5 s; poi `force` con kill dell'albero.

## 6. Persistenza

### 6.1 SQLite (`data_dir/meshai.db`), `schema_version = 1`

| Tabella | Campi principali | Scopo |
|---|---|---|
| `meta` | `key, value` | `schema_version`, `install_id`, `pairing_fingerprint` |
| `nodes` | `id, name, os, arch, psk_fingerprint, status, sovereignty, limits_json, manifest_json, last_seen, approved_at, created_at` | nodi accoppiati (`pending/online/offline/revoked/closed`) |
| `node_secrets` | `node_id, psk_enc` | PSK cifrata con Fernet (mai in chiaro) |
| `models` | `id, name, path, bytes, sha256, quant, layers, hidden, n_heads, n_kv_heads, ctx_max, license, license_accepted, source, meta_json, installed_at` | catalogo locale |
| `jobs` | `id, model_id, strategy, topology_json, status, privacy, ctx, params_json, created_at, started_at, ended_at, error_code, error_msg, degraded, degradation_reason` | job |
| `job_stages` | `job_id, stage, node_id, device, layers_from, layers_to, port, status, expected_vram_gb, ready_ms, load_ms, node_local` | stage per nodo |
| `job_events` | `job_id, at, kind, payload_json` | transizioni |
| `reservations` | `node_id, job_id, vram_gb, ram_gb, slots, expires_at, status` | prenotazioni (`held`/`released`) |
| `usage` | `node_id, model_id, job_id, at, seconds, tokens_in, tokens_out, source` | consumo |
| `metrics` | `job_id, node_id, metric, value, unit, source, at` | serie di misure |
| `bench` | `id, model_id, strategy, nodes_json, tok_s, ttft_ms, speedup, config_json, at` | benchmark |
| `events` | `at, kind, actor, payload_json` | audit applicativo |
| `pair_codes` | `code_hash, created_at, expires_at, used, attempts` | codici di pairing (solo hash) |

Regole: migrazioni idempotenti (`MIGRATIONS`), WAL, `busy_timeout`, indici su
stato/data/job, retention configurabile (`keep_jobs_days`, `keep_logs_days`),
provenienza sempre esplicita via colonna `source` (`measured`, `estimate`,
`gguf:metadata`, `heuristic`). Le misure `measured` esistono solo con un motore
reale: non c'è una sorgente «simulata».

### 6.2 File

| Percorso | Contenuto |
|---|---|
| `<models_dir>/<org>/<model>/<file>.gguf` + `.gguf.json` | pesi e sidecar (sha256, fonte, licenza accettata, metadati) |
| `<data_dir>/reports/<job_id>.json` e `.md` | report del job |
| `<data_dir>/engine/<build>/` | engine pack verificati |
| `<data_dir>/node_state.json` | stato locale del nodo |
| `<data_dir>/secret.key` | chiave Fernet locale (`0600`) |
| log | JSON lines con rotazione e redazione |

## 7. Macchina a stati del job

Stati reali (`models.JobStatus`): `planned`, `preparing`, `ready`, `running`,
`stopping`, `stopped`, `completed`, `failed`. Il degrado **non** è uno stato:
è un fatto registrato (`degraded`, `degradation_reason`) mentre il job è in
`running`/`preparing`.

```text
planned ──start──▶ preparing ──ready──▶ running ──stop──▶ stopping ──▶ stopped
   │                    │                  │
   │                    │                  ├──completa──▶ completed
   │                    └──errore──────────┴────────────▶ failed
   └──nessun piano valido / errore────────▶ failed  (E_PLAN_FAILED, E_VRAM_INSUFFICIENT…)
```

| Stato | Significato | Evento in `job_events` |
|---|---|---|
| `planned` | piano calcolato, in attesa di avvio | `created` |
| `preparing` | porte allocate, `prepare` ai nodi, motore in avvio | `prepare`, `stage_ready` |
| `ready` | stage pronti, sessione avviabile | — |
| `running` | inferenza in corso (può essere `degraded`) | `started`, `degraded`, `metrics` |
| `stopping` | stop richiesto, chiusura in corso | `stop_requested` |
| `stopped` | chiuso su richiesta | `stopped` |
| `completed` | generazione terminata normalmente | `completed` |
| `failed` | errore con `error_code`/`error_msg` | `failed` |

Transizione non ammessa → `E_JOB_STATE` (409). Stati attivi:
`planned, preparing, ready, running, stopping` (`_ACTIVE_STATUSES`).

## 8. Planner e ammissione (`planner.py`)

```text
plan(model, nodes, options):
  candidati = nodi usabili (online, sovranità open, build compatibile)
  stima per nodo: pesi_stage + KV(ctx) + overhead  ← dichiarata, con source
  se il modello entra in un nodo → SINGLE (miglior nodo, baseline)
  altrimenti → PP con split dei layer per velocità stimata (max 4 stage)
  ogni nodo/insieme scartato lascia DiscardReason(code, message, missing_gb)
  nessun piano valido → E_PLAN_FAILED con i motivi
```

Costanti dichiarate: `KV_DTYPE_BYTES = 2.0` (f16; KV q8/q4 = 1.0/0.5),
`MIN_STAGE_OVERHEAD_GB = 0.35`, `MAX_PP_STAGES = 4`,
`MAX_COMBINATION_CANDIDATES = 6`.

Formula KV (con GQA/MQA):

```text
kv_bytes(ctx) = 2 (K,V) * n_layers * n_kv_heads * (hidden/n_heads) * ctx * dtype_bytes
```

Regole:

- `n_layers`, `hidden`, `n_heads`, `n_kv_heads`, `ctx_max` **letti** dal GGUF
  (`gguf.py`); se mancano → `E_MODEL_META_MISSING` (422), nessun valore inventato.
  Le chiavi usano il prefisso dell'architettura dichiarata in
  `general.architecture` (`qwen2.block_count`, `gemma2.embedding_length`, …), con
  ripiego su `llama.*`/`general.*`: senza questo, i modelli non-`llama`
  importati restavano con `n_layers=null` e il planner rifiutava il job.
  All'avvio `ModelStore.refresh_metadata()` rilegge i metadati mancanti.
- Se un nodo non dichiara la memoria libera → stima «non dichiarata»
  (`E_CAPACITY_UNKNOWN`), non zero.
- Margine VRAM configurabile (`margin_vram = 0.15`), overhead
  (`overhead_ratio = 0.08`), prenotazioni verificate contro la capacità.
- Velocità dei nodi: da benchmark **misurati** se presenti, altrimenti euristica
  dichiarata (PlanDecision.speed_source = `heuristic`); mai spacciata per misura.
- Vincoli: niente TP tra vendor diversi, niente job tra build diverse
  (`E_BUILD_MISMATCH`), nodo chiuso → `E_SOVEREIGNTY`.
- Ogni piano espone `explanation[]`, `discarded[]` (motivi per nodo),
  `estimated_speedup` **solo** come stima dichiarata quando c'è una baseline.

Degrado (`jobs.handle_node_lost`), sempre visibile:

1. nuovo piano senza il nodo perso, se resta valido (`degraded = 1`);
2. altrimenti `failed` con motivo e rimedio (`E_NODE_LOST`/`E_PLAN_FAILED`);
3. mai una risposta parziale spacciata per completa.

## 9. Motori (`engine/`)

- `EngineBackend` (detect, create_session) e `EngineSession` (start, chat, stop,
  metrics, health); `EngineJobContext` porta piano, modello, nodi, endpoint RPC,
  timeout. `Chunk` è l'unità di streaming con `usage`/`timings`.
- `get_engine`: restituisce **sempre** `LlamaCppEngine`. Con `backend = "auto"`
  usa il primo engine pack **verificato** installato (e all'avvio l'hub lo
  installa da solo, `engine/installer.py`); con `backend = "llamacpp"` chiede lo
  stesso motore. Se il pack manca **non** c'è alcun ripiego: `detect()` dichiara
  `available=false`, `source="missing-pack"` e il job fallisce con
  `E_BACKEND_UNAVAILABLE` (la Diagnosi spiega il rimedio).
- Il **motore simulato non esiste più** (`engine/mock.py` è stato rimosso): non
  ci sono risposte di riempimento né misure `source="simulated"`. Nei test il
  doppio `tests/fake_engine.py` implementa lo stesso contratto solo dentro la
  suite.
- `llamacpp.py`: costruzione dei comandi (`build_hub_command`,
  `tensor_split_for_plan`), parsing delle metriche, tail dei log.
- `rpc.py`: `RpcSupervisor` avvia/ferma `rpc-server` per stage con device.
- `packs.py`: manifest degli engine pack, verifica `sha256`, `detect_engine`
  (`engine-pack` oppure `missing-pack`).

## 10. Configurazione (`config.py`)

Sezioni e default principali:

| Sezione | Campi (default) |
|---|---|
| `[app]` | `language="it"`, `theme="auto"`, `autostart=false`, `tray=true`, `open_browser=true`, `onboarding_done=false` |
| `[network]` | `gui_host="127.0.0.1"`, `gui_port=8788`, `control_host="lan"`, `control_port=8789`, `node_host="lan"`, `node_port=8790`, `rpc_transport="clear"`, `require_tunnel_off_lan=true`, `mdns=false`, `tls=false`, `rpc_base_port=50052`, `rpc_port_count=48`, `api_key=""`, `heartbeat_interval_s=5`, `node_timeout_s=15`, `prepare_timeout_s=180` |
| `[engine]` | `backend="auto"` (solo `auto`/`llamacpp`; un vecchio `"mock"` viene migrato a `"auto"`), `margin_vram=0.15`, `ctx_default=8192`, `overhead_ratio=0.08`, `load_timeout_s=240`, `infer_timeout_s=600`, `auto_install=true`, `update_check=true`, `channel="pinned"`, `variant="auto"`, `install_timeout_s=900` |
| `[storage]` | `models_dir=""`, `keep_jobs_days=30`, `keep_logs_days=14`, `max_download_mbps=0`, `max_gb=0`, `confirmed=false` |
| `[repositories]` | `enabled=true`, `refresh_hours=24`, `refresh_on_start=true`, `limit_per_source=12`, `max_model_gb=30`, `sources=[]`, `timeout_s=15` |
| `[pairing]` | `auto_local=true`, `code_ttl_s=300`, `max_attempts=5`, `require_approval_remote=true`, `extra_local_cidrs=[]` |
| `[sharing]` | `gpu_minutes_day=240`, `debt_max_minutes=60`, `windows=[]`, `sovereignty="open"`, `preempt="deny"` |
| `[federation]` | `enabled=false`, `portal_enabled=false`, `portal_host="loopback"`, `portal_port=8791`, `mode="batch"`, `require_https=true`, `max_replicas/peers`, `verification="redundant"`, `no_money=true` |

`load_config()` crea il file se manca, valida e mappa gli errori in
`E_VALIDATION`; `save_config()` scrive atomicamente con backup; `reset_config()`
ripristina i default. Nessun segreto nel file.

## 11. Requisiti di qualità

- Interfacce esplicite: `EngineBackend`, `EngineSession`, `Planner` (`plan()`),
  `Database`, `NodeRegistry`, `JobManager`, `MetricsCollector`, `ModelStore`.
- Tutto testabile con nodi finti in-process e un motore iniettato
  (`tests/fake_engine.py`), senza GPU; il prodotto non ha un motore di riserva,
  quindi le misure vere richiedono un engine pack installato e sono `measured`.
- Config validata; valori assenti come `null` dichiarato (`E_CAPACITY_UNKNOWN`),
  mai zero inventato.
- Errori tipizzati con `code` + `remediation`, mostrati da UI/CLI.
- Log JSON lines con `job_id`, `node_id`, `component`; redazione dei segreti.
- **Regola «file sotto le 500 righe» non rispettata ovunque**: `jobs.py` (~899
  righe), `ui/views.js` (~997), `hub.py` (~971), `node_agent.py` (~784),
  `cli/main.py` (~766), `lanscan.py` (~728), `updates.py` (~688),
  `availability.py` (~627), `api/internal.py` (~603), `planner.py` (~522) la
  superano. Sono debiti tecnici dichiarati, non eccezioni silenziose.
  Type hints presenti; i test per unità esistono (290 test).

## 12. Rete di disponibilità, release e aggiornamenti automatici

**Rete di disponibilità (`availability.py`)** — ogni istanza annuncia sé stessa con
un datagramma UDP JSON (porta `8792`, intervallo 5 s) sulle broadcast delle
sottoreti private e ascolta gli annunci altrui; la tabella peer ha TTL 20 s. Il
beacon è anche il segnale che fa scattare l'**autenticazione automatica** dei nodi
LAN non ancora accoppiati (vedi §4.1b). Il
documento contiene solo hardware/stato (versioni, CPU/RAM/GPU, job attivi,
release pubblicata): niente prompt, niente PSK. Dopo la scansione LAN i peer
MeshAI entrano nella rete anche via HTTP (`/node/availability`,
`/cp/availability`), così funziona pure con broadcast filtrato. L'hub invia
l'aggiornamento ai nodi accoppiati nella risposta dell'heartbeat.

**Release in LAN (`updates.py`)** — l'hub pubblica un manifest (versione
semantica, canale, note, `sha256`, dimensione) e copia l'artefatto in
`<data>/releases`. Il beacon di disponibilità riporta l'ultima release: **ogni
hub della LAN la vede senza pairing**. Il nodo riceve l'avviso `update`
nell'heartbeat, scarica l'artefatto dal control plane LAN dell'hub, verifica lo
`sha256` e lo mette in staging (`updates.mode = stage`); con `install` esegue
`pip install --no-index` del wheel e segnala `restart_required`. Un artefatto non
verificato viene scartato; `meshai release publish|list|unpublish` e
`meshai update status|apply` espongono il ciclo da CLI.
Sul PC resta **sempre** una copia della release in
`<data>/release-copies/<versione>/` (artefatto + `release.json` +
`SHA256SUMS.txt`) e in `release-copies/latest/`: all'avvio dell'hub
`sync_copies()` riallinea le copie, così il pacchetto è disponibile per
reinstallazioni e redistribuzione. La GUI mostra il nome del nodo locale
nella barra superiore (`#node-name`).

**Installazione (`platform/shortcuts.py`)** — icona `.ico` generata in Python
(nessun asset binario), scorciatoia desktop `.lnk` (WScript.Shell via PowerShell),
`.desktop` (Linux) o `.command` (macOS); su Windows, se `schtasks` è bloccato si
usa la scorciatoia nella cartella Startup del profilo. `meshai install` registra
avvio automatico e icona, `meshai uninstall` li rimuove senza toccare i dati.

## 13. Primo avvio, repository GGUF e agente (0.3.0)

**Manutenzione all'avvio (`api/app.py` lifespan → `HubServices.start_background_tasks`)**
— due task `asyncio` in background, cancellati allo shutdown:

- `engine_maintenance()` → `EngineInstaller.ensure_async()`: se non c'è un pack
  installato lo scarica (sempre `auto_install`); poi chiama
  `check_updates_async(force=True)` a **ogni avvio** e salva il risultato in
  `meta.engine_update_check`. Il loader in `engine/installer.py` verifica lo
  sha256 dell'archivio e dei binari dichiarati, estrae in `<data>/engine/<build_id>/`,
  passa da staging a attivazione e al termine richiama
  `HubServices.refresh_engine_backend()` (nuovo `EngineInfo`, `JobManager`,
  manifest del nodo locale). Stato e progresso sono in `meta.engine_install_state`
  e alimentano la Home.
- `repos_maintenance()` → `RepoCatalog.refresh()` se `refresh_on_start` o cache
  scaduta; le righe finiscono in `repo_models`/`repo_sources` (schema DB 2).

**Il motore è visibile all'avvio**, non dedotto dopo: alla costruzione dei
servizi `hub.py` scrive nel log `motore rilevato all'avvio` (engine, build,
`available`, `source`); `engine_maintenance()` apre con `motore: manutenzione
all'avvio` e chiude con `motore llama.cpp attivo all'avvio` oppure `motore
llama.cpp non disponibile all'avvio: i job non partono`. `meshai start` stampa la
riga del motore (`motore: llama.cpp <build> attivo`, altrimenti l'avviso di
installazione in corso). In `/api/status` → `engine_install` c'è ora
`checked_at` (ora dell'ultimo controllo aggiornamenti). La GUI mostra in Home
l'avviso verde «llama.cpp <build> attivo» (o il riquadro «Motore llama.cpp non
installato» con il pulsante Installa) e nella barra il badge `LLAMA.CPP · <build>`
/ `LLAMA.CPP DA INSTALLARE` / `LLAMA.CPP INSTALLAZIONE <n>%`.

**All'avvio l'hub ripulisce anche i dati legacy**: `ModelStore.purge_simulated_models()`
elimina i record `source="builtin:simulated"` creati dalle versioni con motore
simulato e `ModelStore.refresh_metadata()` rilegge i metadati GGUF dei modelli
installati che non li dichiarano (entrambe idempotenti, best effort).

**Repository GGUF (`repocatalog.py`, `catalog/repos.json`)** — per ogni sorgente
l'API HF `/api/models?author=…&filter=gguf` elenca i repository e
`/api/models/{id}/tree/main` elenca i file; si tengono solo `.gguf` sotto
`max_model_gb`, scartando proiettori multimodali, imatrix, MTP/draft, teste
speculative, LoRA, tokenizer, shard e file con parametri dichiarati incompatibili
con la dimensione. La lista resta disponibile offline (cache).

**Profili di piattaforma (`platform_profile.py`)** — `classify()` trasforma il
manifest del nodo in una delle 7 categorie; `estimate_tok_s()` applica il modello
bandwidth-bound (`banda × efficienza / (pesi + overhead per token)`) e dichiara
sempre `source="estimate"` e le assunzioni. `recommend()` filtra per memoria
disponibile e per una soglia minima di parametri (1,5 B su GPU, 1 B su CPU) e
ordina per tok/s stimati.

**Chat agentica (`agent.py`, `ui/agent.js`)** — `AgentService.stream()` apre un
job sul modello scelto, inietta un system prompt con il catalogo dei tool e legge
le risposte in streaming; se il testo contiene `{"tool": …, "args": {…}}` esegue
il tool **read-only** (stato, motore, modelli, nodi, piano, diagnosi, ricerca nei
repository), riporta il risultato al modello e continua fino a un massimo di
passi. Gli eventi SSE (`start`, `step`, `delta`, `meta`, `tool_call`,
`tool_result`, `step_end`, `final`, `error`) sono gli stessi mostrati dalla GUI
(passi, card dei tool, Stop), sul modello della chat agentica di DSH web.

**Primo avvio (`/api/setup`, `/api/setup/storage`)** — la Home propone
`models_dir` e `max_gb` (80% dello spazio libero); `apply_storage_setup()` valida
la cartella (prova di scrittura), salva `[storage]` con `confirmed = true` e
`ModelStore.start_download()` verifica sia il limite dichiarato sia lo spazio
libero reale.


