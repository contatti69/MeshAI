# Test e matrice di verifica

**Stato**: la suite **esiste ed è verde**. Snapshot verificato il **2026-12-05**
su Windows, **Python 3.13.2**, venv `.venv`: la suite inietta un motore fittizio
(`tests/fake_engine.py`) perché il prodotto **non ha un motore simulato**, mentre
la verifica `--live` usa `llama.cpp` reale e un GGUF vero. Non è una verifica su
tre sistemi operativi: la matrice T1–T6 resta «non eseguita» e la spike M2 è
stata eseguita solo in single-node. Vedi i limiti al §10.

> Regola di onestà: una funzione non è «fatta» se non è dimostrabile con un test
> o una misura. Le celle non eseguite restano «non eseguite in questo ambiente».
> Nel prodotto non esistono risposte simulate: senza engine pack i job falliscono
> con `E_BACKEND_UNAVAILABLE`. Le misure prodotte dal doppio di test sono marcate
> `source="test"` e non possono essere scambiate per `measured`.

---

## 1. Esito sintetico (eseguito)

| Voce | Valore reale |
|---|---|
| Data dell'esecuzione | 2026-12-05 |
| Ambiente | Windows, Python 3.13.2, venv `.venv`, motore iniettato dalla suite (`FakeEngine`) |
| Comando | `.venv\Scripts\python.exe -m pytest tests -q` |
| Test raccolti / eseguiti | **293** |
| Esito | **293 passed**, nessun fallimento |
| Ripartizione | 194 unit · 66 integrazione · 21 sicurezza · 4 end-to-end · 8 failover |
| E2E reale | `scripts/smoke_local.py` → `SMOKE OK` (hub + nodo, processi veri, nessun motore) |
| Verifica live (manuale) | `scripts/smoke_local.py --live` → motore e GGUF reali: 48 tok/s `measured`, SSE, stop, report, nessun orfano |
| UI | 10 pagine verificate in browser headless; screenshot in `docs/evidence/` |

`pytest` dentro il venv attivo funziona con lo stesso comando abbreviato
(`pytest tests`: `pyproject.toml` aggiunge già `-q`). L'esito è **293 passed**;
l'output della suite è conservato
in [`docs/evidence/pytest_2026-12-05_0.4.0.txt`](evidence/pytest_2026-12-05_0.4.0.txt).

**Verificato in questa release**: build one-file dell'eseguibile unico
(`packaging/pyinstaller/portable.spec`) eseguita e provata (avvio, GUI,
`/api/status`, motore attivo) — vedi
[`docs/evidence/standalone_2026-12-05.txt`](evidence/standalone_2026-12-05.txt).

**Non è stato verificato**: CI sui tre sistemi operativi, build one-folder hub/nodo,
installer Inno Setup, matrice T1–T6 su due macchine fisiche, PP distribuito con
pesi reali (la catena `llama-server --rpc` + `rpc-server` tra host diversi),
Playwright.

## 2. Piramide reale (file e numeri)

| Livello | File presenti | Test | Cosa coprono | Esito |
|---|---|---|---|---|
| **Unit — config** | `tests/unit/test_config.py` | 14 | default, validatori, `0.0.0.0` vietato, GUI loopback, backup, reset, override env, TOML invalido | verde |
| **Unit — percorsi/errori/DB** | `tests/unit/test_paths_errors_db.py` | 17 | percorsi per OS, scritture atomiche, 43 codici `E_*`, serializzazione, migrazioni, WAL, retention, rollback, riapertura | verde |
| **Unit — GGUF/planner** | `tests/unit/test_gguf_planner.py` | 22 | parser GGUF e rifiuto file corrotti, formula KV con GQA/MQA, single/PP, split layer, motivi di scarto, build diverse, privacy, nodi pending/offline | verde |
| **Unit — pairing/segreti** | `tests/unit/test_pairing_secrets.py` | 23 | auto-auth locale, codice 8 cifre, QR SVG, SAS, monouso, scadenza, limite tentativi, approvazione/revoca, revoca non aggirabile dall'auto-auth, PSK cifrata | verde |
| **Unit — rete locale** | `tests/unit/test_localnet.py` | 7 | riconoscimento loopback/stessa /24/CIDR extra, host non IPv4, indirizzi dell'hub, URL del control plane | verde |
| **Unit — engine/modelli/misure** | `tests/unit/test_engine_models_metrics.py` | 21 | motore iniettato (`FakeEngine`) al posto di quello reale, comandi `llama-server`/`rpc-server`, tensor split, `auto` vs `llamacpp` esplicito e motore dichiarato non disponibile senza pack, engine pack e checksum, import GGUF e sidecar (anche architetture non `llama`), purga dei record `builtin:simulated`, licenza download, speedup con e senza baseline | verde |
| **Unit — trasversali** | `tests/unit/test_misc.py` | 16 | redazione segreti, logging JSON, i18n it/en, asset offline, parser CLI, `version`, errori tipizzati, unit systemd/launchd/Task Scheduler, hardware score/manifest, report JSON/MD/CSV | verde |
| **Unit — agente** | `tests/unit/test_agent.py` | 4 | tool della chat agentica (catalogo, descrizioni, abilitazione), risposte senza chiamate reali al modello | verde |
| **Unit — scansione LAN** | `tests/unit/test_lanscan.py` | 11 | parsing ping/ARP, sottoreti e troncamento, filtri interfacce, ordinamento per velocità, server MeshAI finti (hub/nodo), host irraggiungibile | verde |
| **Unit — rete di disponibilità** | `tests/unit/test_availability.py` | 10 | snapshot/validazione annunci, self-ignore, deduplica e TTL, beacon UDP reale su loopback, seed da scansione, target di broadcast, config | verde |
| **Unit — release/aggiornamenti** | `tests/unit/test_updates.py` | 18 | versioni semantiche, nomi artefatti sicuri, archivio release, sha256, download/staging reale, apply wheel/non-wheel, copia locale sul PC (`release-copies`/`latest`), chiusura update dopo riavvio, config `[updates]` | verde |
| **Unit — installazione motore** | `tests/unit/test_engine_installer.py` | 10 | download con ripresa, verifica `sha256` di archivio e binari, attivazione, aggiornamento del pack | verde |
| **Unit — profili di piattaforma** | `tests/unit/test_platform_profile.py` | 9 | categorie hardware, stime tok/s, suggerimenti per categoria | verde |
| **Unit — repository GGUF** | `tests/unit/test_repocatalog.py` | 4 | sorgenti collegate, filtri dei file, normalizzazione delle voci | verde |
| **Unit — installazione** | `tests/unit/test_install.py` | 8 | icona `.ico` generata, comandi launcher/autostart, task Windows, pythonw, installer (icona desktop e avvio hub di default), scorciatoia `.lnk` reale | verde |
| **Integrazione — API hub** | `tests/integration/test_hub_api.py` | 51 | `/api/status` e modello di pairing, onboarding, auto-auth locale (`/cp/node/hello`), rifiuto dell'auto-auth remota, auto-pair `/api/nodes/auto-pair`, SAS dei pending, revoca non aggirabile, nodi e revoca, scansione LAN, disponibilità, release/publish/artifact/unpublish, heartbeat con update, modelli, piano, chat non-stream e SSE, riuso job, stop, `/v1/models` ed errori OpenAI, ctx oltre limite, settings, federazione spenta, diag, eventi, API key, bench, report | verde |
| **Integrazione — engine, setup, repository, agente** | `tests/integration/test_engine_agent_api.py` | 7 | `/api/engine`, `/api/setup`, `/api/models/repos`, import remoto, `/api/agent/tools` e `/api/agent/chat` | verde |
| **Integrazione — resilienza** | `tests/integration/test_resilience.py` | 8 | PP su nodi finti, degrado e ripianificazione, nodo perso senza alternativa, prepare fallita, watchdog, riconciliazione al riavvio, stop idempotente, chat dopo stop | verde |
| **Sicurezza** | `tests/security/test_security.py` | 21 | auth nodo 401, health pubblico senza segreti, pairing errato/tentativi, auto-auth disattivabile, auto-pair rifiutato da remoto, nodo che dimentica la PSK revocata, heartbeat e revoca, control plane autenticato, GUI solo loopback, payload malformato, import e slug senza path traversal | verde |
| **Failover hub** | `tests/test_failover.py` | 8 | hub attivo/riserva, subentro e rientro, priorità, grace period all'avvio | verde |
| **E2E** | `tests/e2e/test_local.py` | 4 | smoke reale hub+nodo, validità JSON i18n, sintassi JS con `node --check`, accessibilità minima di `index.html`/`app.css` | verde |

File di supporto: `tests/conftest.py` (fixture condivise, client ASGI in-process,
nodi finti) e `tests/support.py` (porte libere, config temporanea).
La cartella `tests/fixtures/` **non esiste**: le fixture sono generate a runtime
in directory temporanee (nessun GGUF o binario versionato).

## 3. Comandi

```powershell
# Windows, dalla radice del repo, venv già creato
.venv\Scripts\python.exe -m pytest tests           # suite completa: 293 passed
.venv\Scripts\python.exe -m pytest tests\unit -q   # solo unit (194)
.venv\Scripts\python.exe -m pytest tests\integration -q
.venv\Scripts\python.exe -m pytest tests\security -q
.venv\Scripts\python.exe -m pytest tests\e2e -q    # include lo smoke reale
.venv\Scripts\python.exe -m pytest -m "not slow" -q
.venv\Scripts\python.exe -m pytest -m slow -q
```

```bash
# Linux / macOS
.venv/bin/python -m pytest tests -q
```

Configurazione in `pyproject.toml`: `asyncio_mode = "auto"`,
`testpaths = ["tests"]`, `addopts = "-q --strict-markers --basetemp=.tmp/pytest-temp"`,
marker registrato `slow` («test lenti: rete/processi reali»).

Dipendenze di test reali in `pyproject.toml`: `pytest>=8`, `pytest-asyncio>=0.23`
(extra `dev`), insieme a `build`, `pyinstaller`, `playwright`. **Playwright è
dichiarata ma nessun test Playwright è stato eseguito**: la verifica UI è stata
fatta con Microsoft Edge headless (screenshot) e `node --check` per la sintassi
JavaScript.

## 4. Cosa dimostrano i test (per area)

- **API hub in-process**: `httpx.ASGITransport` sull'app FastAPI, nessuna porta
  reale occupata. Copre status, pairing, nodi, modelli, piano, job, chat SSE e
  non-stream, stop, settings, diag, events, reports, bench, API key.
- **Nodi finti**: il control plane è esercitato con agenti simulati che espongono
  gli stessi verbi (`/node/health`, `/manifest`, `/prepare`, `/stop`, `/lease`,
  `/metrics`, `/probe`); servono per PP, degrado, watchdog e riconciliazione.
- **Sicurezza**: 401 senza PSK, 401 con PSK errata, pairing invalido e limite
  tentativi, auto-auth accettata in locale e **rifiutata da remoto**, auto-auth
  disattivabile, revoca non aggirabile (nodo revocato che dimentica la PSK),
  heartbeat di nodo revocato, GUI solo su loopback, `0.0.0.0` rifiutato dalla
  config, import e slug modello senza path traversal, payload JSON malformato.
- **E2E**: due processi MeshAI reali (`python -m meshai start` e
  `python -m meshai node`), home temporanee, **autenticazione automatica locale
  senza codice** (nodo già approvato, `pairing_mode=auto-local`, SAS mostrata),
  heartbeat, **motore assente dichiarato** (`available=false`,
  `source="missing-pack"`), nessun modello implicito (`E_MODEL_NOT_FOUND`),
  diagnosi, controllo dei processi orfani. La modalità `--live` (job, chat
  non-stream e SSE, stop, report con `source=measured`) è documentata al §5.

## 5. Smoke E2E reale (`scripts/smoke_local.py`)

Lo script ha **due modalità**:

```powershell
# default: nessun engine pack, nessun modello — verifica lo stato onesto
.venv\Scripts\python.exe scripts\smoke_local.py
# ... [PASS] ... [PASS] ...
# SMOKE OK: auto-auth locale (senza codice) -> nodo online -> senza motore (nessuna risposta simulata).

# --live: engine pack llama.cpp reale + GGUF reale — inferenza vera
.venv\Scripts\python.exe scripts\smoke_local.py --live
# → misure source=measured, SSE, stop, report, nessun processo llama-server orfano
```

Cosa fa la modalità **default**, con processi veri:

1. verifica che le porte **18788 / 18789 / 18790** siano libere;
2. crea due home temporanee (`hub` e `node`) con `config.toml` dedicata;
3. avvia hub e nodo (`python -m meshai start --no-browser`, `python -m meshai node`);
4. attende `/api/status` e `/node/health`, verifica GUI, UI e i18n servite;
5. avvia il nodo **senza codice**: l'hub lo rileva e lo autentica da solo
   (`auto-local`, già approvato, SAS mostrata); attende lo stato `online` via
   heartbeat (la procedura remota con codice è coperta dai test pytest);
6. verifica lo stato reale del motore: **nessun engine pack → `available=false`**
   con `source="missing-pack"`, nessun modello installato, **nessun modello
   implicito** (una chat senza modello risponde `E_MODEL_NOT_FOUND`) e diagnosi
   che chiede l'installazione del pack; i controlli job/chat sono saltati e
   dichiarati come tali;
7. esegue `/api/diag` e controlla che non restino processi
   `llama-server`/`rpc-server`, poi termina i due processi.

La modalità **`--live`** (engine pack e GGUF trovati in automatico, oppure con
`--engine-dir`/`--model`) importa il modello reale, crea il job, chiede una chat
non-stream e una in streaming SSE, verifica `source=measured` e `tok_s > 0`,
ferma il job, controlla report ed eventi, ferma tutti i job attivi e attende che
nessun processo `llama-server` resti orfano. È la verifica eseguita su questa
macchina (Windows, GTX 1060 6 GB, pack Vulkan `b12977`, Qwen2.5-3B-Instruct
Q4_K_M: **48 tok/s misurati**).

Il test pytest `test_smoke_e2e_hub_nodo` (marker `slow`) esegue lo script in
modalità **default** e fallisce se l'output non contiene `SMOKE OK`.

Limiti dichiarati: la modalità default non carica pesi reali e **non produce
risposte** (il prodotto non ha un motore simulato: senza pack i job falliscono
con `E_BACKEND_UNAVAILABLE`); la modalità `--live` non prova il data plane
`rpc-server` tra due macchine.

## 6. UI: verifica in browser headless

La GUI è stata caricata in **Microsoft Edge headless** con screenshot e senza
errori console. `index.html`, `app.css`, `app.js`, `core.js`, `views.js` e i due
file `i18n/it.json` / `i18n/en.json` caricano da `meshai/ui/`, senza risorse
esterne. Le **10 pagine** (Home, Nodi, Rete, Modelli, Chat, Job, Misure,
Impostazioni, Diagnosi, Federazione) sono state renderizzate; gli screenshot
disponibili sono:

| Pagina | File |
|---|---|
| Home | [`docs/evidence/home.png`](evidence/home.png) |
| Nodi | [`docs/evidence/nodes.png`](evidence/nodes.png) |
| Rete | [`docs/evidence/network.png`](evidence/network.png) |
| Job | [`docs/evidence/jobs.png`](evidence/jobs.png) |
| Misure | [`docs/evidence/metrics.png`](evidence/metrics.png) |
| Impostazioni | [`docs/evidence/settings.png`](evidence/settings.png) |
| Diagnosi | [`docs/evidence/diag.png`](evidence/diag.png) |

La pagina Federazione mostra lo stato «non implementata»: è la Parte II. Nella
stessa cartella ci sono anche le evidenze testuali
[`pytest_2026-12-04.txt`](evidence/pytest_2026-12-04.txt),
[`smoke_local_2026-12-04.txt`](evidence/smoke_local_2026-12-04.txt) e
[`cli_demo_2026-12-04.txt`](evidence/cli_demo_2026-12-04.txt); l'elenco completo
è in [`docs/evidence/README.md`](evidence/README.md).

Verifiche automatiche UI nella suite: JSON i18n valido per `it` e `en`, sintassi
dei tre file JS e dello script CDP con `node --check`, presenza di `lang="it"`,
skip-link, `aria-live`, focus visibile e `prefers-reduced-motion`.

## 6b. Verifica UI via CDP (connessione e risorse PC↔tvbox)

Oltre agli screenshot statici, la GUI è guidata via **Chrome DevTools Protocol**
con un browser reale (Edge/Chrome in headless). Lo script è
[`scripts/cdp_ui_check.mjs`](../scripts/cdp_ui_check.mjs) (Node.js ≥ 22, nessuna
dipendenza npm):

```powershell
node scripts/cdp_ui_check.mjs --tvbox 192.168.1.74
# [PASS] T1 ... [PASS] T8b Nodo accoppiato: annuncio di aggiornamento ricevuto
# Riepilogo: 22/22 controlli PASS
```

Cosa verifica, in chiaro e sul DOM reale della pagina:

| Gruppo | Controlli |
|---|---|
| T1 | hub attivo, versione, GUI caricata su `127.0.0.1:8788` |
| T1b | nome del nodo locale nella barra superiore (`#node-name`) |
| T2 | pagina Nodi: tvbox con stato, CPU `aarch64` e RAM; PC con CPU/GPU |
| T3 | scansione LAN automatica: tvbox trovato, MeshAI `nodo + hub`, latenza, hardware |
| T4 | rete di disponibilità: beacon in ascolto su UDP 8792, peer/nodi, risorse del tvbox, seed da scansione |
| T5 | collegamento diretto PC→tvbox: `/cp/health` (hub) e `/node/health` (nodo) letti con una navigazione reale |
| T6 | nessun errore JavaScript in console |
| T7 | coerenza UI ↔ API (`/api/availability`, `/api/nodes`) |
| T8 | release in LAN annunciata e coerente con la versione locale; nodo accoppiato che ha ricevuto l'annuncio |

Il controllo **T4e** verifica la presenza del peer tvbox nella rete di
disponibilità (beacon/probe) **senza legarsi a una versione fissa**: il TVBox può
essere su una release diversa dall'hub senza far fallire la verifica.

Evidenze: [`cdp_ui_check_2026-12-05.txt`](evidence/cdp_ui_check_2026-12-05.txt),
[`cdp_home.png`](evidence/cdp_home.png), [`cdp_rete.png`](evidence/cdp_rete.png),
[`cdp_nodi.png`](evidence/cdp_nodi.png), [`cdp_release.png`](evidence/cdp_release.png).

Limite dichiarato: il test richiede **un hub in esecuzione e il tvbox raggiungibile**
in LAN; non fa parte della suite `pytest` (che resta senza rete reale) ed è
documentato come verifica manuale/CI opzionale.


## 7. Matrice manuale T1–T7

Stato reale al 2026-12-05:

| # | Hub | Nodo | Backend | Verifica | Esito in questo ambiente |
|---|---|---|---|---|---|
| T1 | Windows + NVIDIA | Windows + CPU | llama.cpp RPC | PP, chat, misure | **non eseguita** |
| T2 | Windows + NVIDIA | Linux + NVIDIA | RPC | PP cross-OS | **non eseguita** |
| T3 | Linux + NVIDIA | Linux + CPU | RPC | PP | **non eseguita** |
| T4 | Linux + NVIDIA | macOS CPU | RPC | PP eterogeneo | **non eseguita** |
| T5 | macOS | macOS | RPC CPU / Metal (se spike ok) | single/PP | **non eseguita** |
| T6 | Windows | macOS | RPC | PP cross-OS | **non eseguita** |
| T7 | qualsiasi | stesso host (loopback) | llama.cpp single (nessun RPC) | smoke/regressione | **PASS**: smoke reale senza motore (nessun modello implicito, motore non disponibile) + inferenza reale single-node con `--live` |
| T8 | Windows hub (questa macchina) | tvbox `192.168.1.74` in LAN | HTTP + UI CDP | collegamento e visualizzazione risorse/disponibilità/release | **PASS** (22/22 controlli CDP) |

T7 è l'unica riga eseguita: hub e nodo sono due processi reali sullo stesso host,
con pairing, job, chat e stop verificati in single-node con pesi reali. **Non** è
stata esercitata la parte RPC del data plane: senza engine pack il motore è
dichiarato non disponibile (`source="missing-pack"`) e i job falliscono con
`E_BACKEND_UNAVAILABLE`. T1–T6 richiedono due macchine reali e la catena
`rpc-server` tra host: non disponibili in questo ambiente.

Per ogni riga che verrà eseguita vanno registrati: comandi usati, versioni di app
ed engine (`build_id`), esito, misure (tok/s, TTFT), problemi e limiti. Le celle
non confermate restano «non supportate» nella documentazione.

## 8. Test obbligatori prima di una milestone «fatta» (§17.2) — stato

| # | Requisito | Stato reale |
|---|---|---|
| 1 | `pytest tests/ -q` verde su Windows, Linux e macOS (CI) | verde **solo Windows** in questo ambiente; CI matrix definita ma non eseguita su runner |
| 2 | `meshai diag --json` esce 0 su sistema sano, 1 con motivo | implementato; **richiede l'hub attivo** (la CLI fa una chiamata HTTP locale) |
| 3 | E2E locale: avvio → pairing → job → chat → stop senza processi residui | **verde** (smoke reale) |
| 4 | `scripts/release_check.py` verde | script presente, **non eseguito** in questo ambiente |
| 5 | Smoke build: i 3 pacchetti si avviano su macchina pulita | **non eseguito**: nessuna build PyInstaller prodotta |
| 6 | Test di guasto: kill nodo → degrado/fallback, report, nessun orfano | coperto a livello di integrazione con nodi finti (non con nodi fisici) |
| 7 | Nessuna regressione su single-node, API e chat | verde (164 unit + 79 integrazione/sicurezza) |

Soglie §16 da misurare, non da promettere: rilevazione guasto ≤ 30 s, stop ≤ 5 s,
nessun processo orfano, overhead hub ≤ 10%. L'unico dato reale è 48 tok/s in
single-node: non c'è una misura distribuita da confrontare e lo stop non è
cronometrato.

## 9. Test di guasto coperti (integrazione)

| Scenario | Comportamento verificato | Test |
|---|---|---|
| Nodo perso durante il job | degrado con ripianificazione sui nodi rimasti, `degraded=1` e motivo | `test_degrado_ripianifica_su_nodi_rimasti` |
| Nodo perso senza alternativa | job `failed` con motivo, nessuna risposta parziale | `test_nodo_perso_senza_alternativa_fallisce` |
| Prepare fallita | job fallisce con errore tracciato | `test_prepare_fallita_fa_fallire_il_job` |
| Heartbeat scaduto | watchdog marca offline e applica il degrado | `test_watchdog_marca_offline_e_degrada` |
| Riavvio dopo crash | job attivo senza processi riconciliato a `failed` | `test_riconciliazione_riavvio` |
| Stop ripetuto | idempotente, nessun errore | `test_stop_idempotente` |
| Chat dopo stop | errore chiaro, nessun processo residuo | `test_chat_dopo_stop_errore_chiaro` |
| Revoca del nodo | il nodo revocato non autentica più (heartbeat respinto) | `test_cp_heartbeat_nodo_revocato` |

Nota: la **revoca a job attivo** non è provata end-to-end; è un limite dichiarato
anche in `SECURITY.md`.

## 10. Limiti onesti (da non dimenticare mai)

- **Spike M2 eseguita solo in single-node**: il backend `llamacpp` è stato
  eseguito con binari e pesi reali su questa macchina (pack Vulkan `b12977`,
  Qwen2.5-3B-Instruct Q4_K_M: 48 tok/s `measured`, SSE, stop, report, nessun
  orfano), ma la catena `llama-server --rpc` + `rpc-server` tra due host **non** è
  mai stata eseguita. Senza engine pack il motore è dichiarato non disponibile
  (`source="missing-pack"`) e i job falliscono con `E_BACKEND_UNAVAILABLE`: **non
  esistono risposte simulate** e non c'è un modello demo.
- **T1–T6 non eseguite**: nessuna coppia di macchine reali, nessun PP cross-OS,
  nessun Metal verificato.
- **Federazione (Parte II) non implementata**, spenta di default.
- **Quote/priorità scheduler non implementate**: la sezione `[sharing]` della
  config esiste ma non è applicata.
- **Tray non implementato**: c'è solo il flag `app.tray` in config, nessuna icona.
- **Nessuna build PyInstaller/Inno Setup/AppImage/DMG prodotta** in questo
  ambiente: `packaging/` contiene spec, script e workflow, non artefatti.
- **Playwright dichiarata ma non usata** nei test eseguiti: la UI è stata
  verificata con Edge headless, screenshot e `node --check`.
- **CI definita ma non eseguita**: `.github/workflows/ci.yml`, `e2e.yml` e
  `release.yml` esistono; nessun runner li ha eseguiti in questo ambiente.
- **`meshai diag` da CLI** funziona solo con l'hub attivo: senza hub risponde
  `E_NODE_OFFLINE` (è una chiamata HTTP a `127.0.0.1:8788`).
- **Nessun soak test di 1 h eseguito**: `scripts/soak.py` esiste ma non è stato
  lanciato qui.

## 11. Criteri per dichiarare una cella «supportata»

1. test automatico verde sulla combinazione (dove automatizzabile);
2. misura reale registrata qui (tok/s, TTFT, con hardware e versioni);
3. nessun processo o porta orfani dopo lo stop;
4. nessun errore non gestito nei log;
5. comportamento documentato in `docs/ARCHITECTURE.md` e nelle guide di
   installazione.

Se manca anche uno solo di questi punti, la cella resta «non eseguita» o «non
supportata» — mai «probabilmente funziona».
