# Roadmap

**Versione corrente**: `0.2.5` — **Parte I (Core LAN): M0–M8 implementati e
coperti da test, salvo la spike M2 e la build M8 non eseguite; M9 parziale (solo
documentazione)**
(snapshot verificato: 2026-12-05; repository attivo)
**Regola (RT8)**: ogni milestone lascia il progetto avviabile, testato e
documentato. Una milestone si dichiara «fatta» solo con le evidenze richieste
(criteri §28, test §17, misure §16).

Legenda stato: **fatto** (verificato nel repo/test) · **parziale** · **da fare** ·
**non eseguito** (nessuna promessa prima dell'esito).

Numeri di riferimento: **248 test verdi** (164 unit, 59 integrazione, 21
sicurezza, 4 e2e) su Windows/Python 3.13.2 (la suite inietta un motore di test,
`tests/fake_engine.py`, perché il prodotto non ha un motore simulato); smoke E2E
reale hub+nodo in loopback (con auto-auth locale senza codice) e **inferenza
reale in single-node** con llama.cpp e un GGUF vero (48 tok/s `measured`); GUI
verificata in browser headless. Dettagli in
[`TESTING.md`](TESTING.md).

---

## 1. Parte I — Core LAN (M0–M8, M9 opzionale)

### M0 — Scheletro e feature flag · **fatto lato codice e test**

Contenuto: repo e package, CLI `version|start|diag`, config/paths, DB e
migrazioni, GUI minima con stato dell'hub, logging, eventi.

| Elemento | Stato |
|---|---|
| `pyproject.toml` (versione, dipendenze, entry point, pytest) | fatto |
| `meshai/__init__.py` (versione, `PROTOCOL_VERSION`) | fatto |
| `meshai/errors.py` (43 codici, it/en, rimedio, retryable) | fatto |
| `meshai/paths.py` (percorsi OS, override, scritture atomiche) | fatto |
| `meshai/config.py` (schema TOML, default, validazione, backup) | fatto |
| `meshai/db.py` (SQLite schema v1, 13 tabelle, WAL, migrazioni, eventi) | fatto |
| `meshai/models.py` (schemi pydantic) e `logging_setup.py` | fatto |
| `app.py`, `hub.py` (due server: GUI/API 8788 e control plane 8789) | fatto |
| `cli/main.py` (tutti i sottocomandi) | fatto |
| `/api/status` e `/api/settings` | fatto |
| `meshai/__main__.py` (`python -m meshai`) | **fatto** |
| GUI (`ui/index.html`, `app.css`, `app.js`, `core.js`, `views.js`, i18n) | fatto — 10 pagine, verificata in browser headless |
| build PyInstaller smoke su un OS | **non eseguita** |

**Accettazione**: `meshai start` apre la GUI, test verdi, build smoke su un OS.
Oggi: hub, API, GUI e test sono verdi; la build smoke manca → non del tutto
soddisfatta.

### M1 — Pairing, nodo e manifest · **fatto lato codice, verificato in loopback**

Fatto: `pairing.py` (**autenticazione automatica in locale** senza codice, codice
a 8 cifre + QR solo per il remoto, PSK, SAS 6 cifre, approvazione, revoca),
`localnet.py` (riconoscimento locale/remoto), `registry.py` (heartbeat, sweep),
`hardware.py` (manifest), `transport.py` (client), `node_agent.py` (`/node/*`,
auto-auth all'avvio), `api/control.py` (`/cp/node/*`), CLI `node|pair|status`,
`/api/nodes*` e auto-pair, pagina Nodi e pannello «Collega nodo».
Verificato: smoke reale hub+nodo (auto-auth senza codice, SAS, heartbeat online);
test di sicurezza su 401, revoca, tentativi e auto-auth remota rifiutata.
Manca: la verifica su due macchine fisiche.
**Accettazione**: due istanze si accoppiano e si vedono (in locale senza codice);
un nodo `pending` non riceve job; la revoca funziona e non è aggirabile. Oggi:
eseguita in loopback, non su due PC.

### M2 — Spike engine cross-platform · **parziale: single-node verificato, cross-OS no**

Verifica reale di llama.cpp RPC tra OS e hardware della matrice: build pinning,
porte/firewall, streaming, stop, pulizia. Report in `docs/TESTING.md` e decisioni
chiuse (§29).
**Accettazione**: ogni cella della matrice ha un esito misurato o «non
supportato». Oggi: nessuna cella cross-OS misurata → nessuna promessa
cross-platform.
Il backend `llamacpp` (comandi, health, streaming, stop) è stato eseguito con
binari e pesi reali **in single-node** su questa macchina (pack Vulkan `b12977`,
Qwen2.5-3B-Instruct Q4_K_M: 48 tok/s `measured`, SSE, stop e report senza orfani);
il PP tra due macchine resta da eseguire.

### M3 — Modelli: catalogo, download, stima · **fatto lato codice e test**

Fatto: `gguf.py` (metadati reali, con il prefisso dell'architettura per
`qwen2`/`gemma2`/…), `models_store.py` (catalogo, import, verifica, sidecar,
pulizia dei record fittizi `builtin:simulated`, rilettura dei metadati all'avvio),
`downloader.py` (ripresa + `sha256`),
`catalog/models.json`, API `/api/models*`, CLI `models …`, pagina Modelli.
Test: import e sidecar, file corrotto, licenza obbligatoria prima del download,
stima per nodo, checksum, metadati non-`llama`.
Manca: un download reale da Internet in questo ambiente (i test usano fixture e
server HTTP finti); la verifica su un GGUF grande reale.
**Accettazione**: download/import/verifica funzionano; le stime sono dichiarate
(`source`); i file corrotti sono rifiutati (`E_CHECKSUM_MISMATCH`). Oggi:
soddisfatta a livello di codice e test.

### M4 — Backend llama.cpp, job single + PP · **fatto lato codice e test; verificato in single-node**

Fatto: `engine/` (interfacce, `llamacpp`, `rpc`, `packs`, `installer`: **unico
backend llama.cpp da engine pack verificato, nessun motore di riserva**),
`planner.py`, `jobs.py` (prepare → running → stop, degrado, riconciliazione),
`metrics.py`, `report.py`, `/v1` (models, chat/completions con SSE, completions,
embeddings), `/api/plan`, `/api/jobs*`, `/api/bench`, CLI `chat|jobs|plan|bench`,
GUI Chat e Job.
Verificato: job e chat reali in single-node (48 tok/s `measured`, SSE, stop,
report, nessun orfano) e job PP su nodi finti, degrado.
Manca: **il PP su due macchine reali**: la catena `llama-server --rpc` +
`rpc-server` tra host diversi non è mai stata eseguita.
**Accettazione**: scenari S1/S2; chat distribuita; stop senza orfani; report.
Oggi: soddisfatta in single-node con hardware e pesi reali; distribuito solo con
nodi finti.

### M5 — Resilienza, watchdog, degrado · **fatto lato codice e test**

Fatto: `watchdog.py` (heartbeat, degrado, cleanup), riconciliazione in
`jobs.py`, `sweep`/`mark_all_offline_on_startup` in `registry.py`, lease e
prenotazioni nel DB.
Test: 8 test di resilienza (PP, degrado, nodo perso, prepare fallita, watchdog,
riconciliazione, stop idempotente, chat dopo stop).
Manca: `scheduler.py` (quote, priorità, preemption) e la verifica dei tempi
reali (rilevamento ≤ 30 s, stop ≤ 5 s) su hardware.
**Accettazione**: tabella dei guasti coperta; soglie §16 rispettate. Oggi: la
copertura logica c'è, le soglie non sono misurate.

### M6 — Misure, bench, storico, export · **fatto lato codice e test**

Fatto: `metrics.py` (serie con `source`, baseline, speedup solo con baseline),
`report.py` (JSON, Markdown, CSV), tabella `bench`, `JobManager.bench`, API
`/api/metrics` e `/api/bench`, CLI `bench`, pagina Misure.
Test: speedup con/senza baseline, aggregati e storico, report nei tre formati.
**Accettazione**: nessun numero senza fonte; confronto con baseline dove
possibile; «non confrontabile» dichiarato altrove. Oggi: soddisfatta; con il
motore reale i valori sono `measured`, ma finora esiste una sola misura
single-node (48 tok/s) e nessuna baseline distribuita.

### M7 — UI completa, i18n, accessibilità · **fatto (tray escluso)**

Tutte le 10 pagine (Home, Nodi, Rete, Modelli, Chat, Job, Misure, Impostazioni,
Diagnosi, Federazione), flusso guidato in 4 passi, errori con rimedio, it/en,
tema chiaro/scuro, nessuna risorsa esterna. Verificata in browser headless
(Edge), con screenshot in `docs/evidence/`; test automatici su JSON i18n,
sintassi JS (`node --check`) e accessibilità minima.
Manca: **tray icon** (flag in config, nessuna icona) e un test Playwright
(Playwright è dichiarata ma non usata).
**Accettazione**: chiunque completa install → pair → modello → chat senza
terminale. Oggi: la UI lo consente; la verifica su un utente reale non è stata
fatta.

### M8 — Servizi, impacchettamento 3 OS, aggiornamento · **parziale**

Fatto: `platform/services.py` (servizi di sistema), `engine/packs.py`, CLI
`service`, `packaging/` completo (PyInstaller hub/node, Inno Setup, portable,
desktop/systemd/AppImage/deb Linux, Info.plist/launchd/DMG macOS),
`scripts/build_all.*`, `scripts/release_check.py`, `scripts/soak.py`, workflow
`.github/workflows/{ci,e2e,release}.yml`.
Manca: **nessuna build reale** è stata eseguita in questo ambiente; nessun
pacchetto firmato o notarizzato; nessuna esecuzione della CI su runner; nessun
aggiornamento automatico.
**Accettazione**: installazione e disinstallazione pulite sui 3 OS; nessuna
perdita di modelli senza conferma. Oggi: non verificata.

### M9 — v1 opzionale · **parziale (documentazione)**

Fatto: documentazione aggiornata e allineata allo stato reale (README,
ARCHITECTURE, PROTOCOL, TESTING, ROADMAP, guide utente e installazione,
SECURITY, CHANGELOG).
Da fare: TP su gruppo omogeneo (solo se una spike lo conferma), replica +
router, quote/priorità, TLS opzionale, hardening, tray, release firmata con
checksum.
**Accettazione**: checklist §28 completa, release pubblicata con evidenze.

---

## 2. Criteri di accettazione (§28) — stato attuale

### Funzionale

| # | Criterio | Stato |
|---|---|---|
| F1 | Installazione pulita su Windows, Linux, macOS; avvio con doppio clic; disinstallazione pulita | **non soddisfatto**: nessun installer buildato; solo install dai sorgenti |
| F2 | Collegamento in meno di 1 minuto: **in locale automatico senza codice**, per il remoto con codice/QR; nodo pending/approvato/revocato; nessun account, nessuna telemetria | **soddisfatto in loopback** (smoke reale + test); non su due PC fisici |
| F3 | Modello: download con ripresa e `sha256`, import locale, stima memoria, licenza accettata | **soddisfatto lato codice/test**; download di rete reale non eseguito qui |
| F4 | Un solo modello distribuito su ≥2 nodi: `/v1` streaming, id virtuale in `/v1/models`, chat GUI, output corretto | **parziale**: streaming e chat corretti con pesi reali in single-node; il distribuito su ≥2 nodi è provato solo con nodi finti |
| F5 | Topologie: single (fallback), PP (MVP), TP/replica (v1); planner spiega scelta e motivi di scarto | **parziale**: single e PP implementati, single verificato con pesi reali; TP/replica assenti |
| F6 | Job create/status/stop/kill; stati visibili; stop ≤ 5 s; nessun orfano | **soddisfatto lato codice e test**; stop reale verificato in single-node senza orfani; il tempo ≤ 5 s non è cronometrato |
| F7 | Guasto: nodo spento → rilevato ≤ 30 s, degrado dichiarato, report | **coperto con nodi finti**; soglia reale non misurata |
| F8 | Diagnosi con semafori e rimedi copiabili; `meshai diag` con exit code corretto | **soddisfatto**; la CLI richiede l'hub attivo |
| F9 | Misure: tok/s, TTFT, TPOT, load, rete, VRAM/RAM; baseline vs distribuito; export; «non confrontabile» | **implementato e testato**; un solo valore reale (48 tok/s single-node, `measured`), nessuna baseline distribuita |
| F10 | i18n it/en completa; nessuna risorsa esterna; funziona offline | **soddisfatto per la GUI** (it/en, asset locali) |

### Sicurezza/privacy

| # | Criterio | Stato |
|---|---|---|
| S1 | Bind `127.0.0.1` di default; LAN solo su scelta esplicita; nessuna porta su Internet; nessun UPnP/relay | **soddisfatto e testato** (GUI loopback, `0.0.0.0` rifiutato) |
| S2 | PSK per nodo, try limit, scadenza codice, revoca immediata; segreti in file `0600` (keychain non usato) | **soddisfatto e testato** (PSK Fernet, 401, revoca) |
| S3 | Data plane solo su rete fidata; rischio `rpc-server` documentato e mitigato; limiti e cleanup | **documentato**; mitigazioni di enforcement parziali (nessun TLS/RPC auth) |
| S4 | Test di sicurezza verdi; nessun dato personale nei report esportabili | **21 test verdi**; nessuna revisione di sicurezza indipendente |

### Qualità/processo

| # | Criterio | Stato |
|---|---|---|
| Q1 | Test unit+integration+E2E locale+E2E 2 nodi+UI+security; CI matrix 3 OS; soak 1 h | **parziale**: 248 test verdi su Windows, E2E loopback, UI headless; E2E 2 nodi, CI matrix e soak non eseguiti |
| Q2 | Pacchetti 3 OS con checksum, versione coerente, engine pack verificati, `release_check` verde | **non soddisfatto**: packaging presente, nessuna build prodotta |
| Q3 | Documentazione: README, INSTALL per OS, USER_GUIDE it/en, ARCHITECTURE, PROTOCOL, SECURITY, TESTING, CHANGELOG, ROADMAP | **soddisfatto** (questo set, aggiornato allo stato reale) |
| Q4 | Nessun numero inventato: dove manca la misura c'è `null` + motivo | **rispettato** |
| Q5 | Demo §0.1 eseguita e registrata nel report di release | **solo loopback**: smoke senza motore (nessuna risposta simulata) e inferenza reale single-node; due PC non eseguita |

---

## 3. Decisioni aperte

| Decisione | Default proposto | Stato |
|---|---|---|
| Motore MVP | llama.cpp (GGUF) | confermato: unico backend, eseguito con pesi reali in single-node |
| Topologia MVP | single + PP | implementata; da confermare con misure distribuite |
| GUI | browser locale + launcher; WebView nativa in v1 | browser locale implementato e verificato |
| TLS | off nel MVP, opzionale in v1 | valido, rischio documentato |
| Scoperta | mDNS spento, inserimento manuale | implementato (spento di default) |
| Hub anche nodo | sì, default | implementato (`local-hub`) |
| Preemption | `deny` di default | config presente, scheduler assente |
| Modello per la demo | 8B Q4 (o 3B per CI) | verificato con un 3B Q4_K_M in single-node su 6 GB di VRAM |
| Nome/branding | `MeshAI` (provvisorio) | valido |
| Cross-OS PP | ammesso solo se backend e build coincidono | subordinato alla spike |
| Metal su macOS | abilitato solo se la spike lo conferma | subordinato alla spike |

## 4. Rischi principali (sintesi da §29)

| # | Rischio | Mitigazione |
|---|---|---|
| 1 | llama.cpp RPC è sperimentale e senza auth | spike M2, isolamento LAN/VPN, pin della build, avvisi, fallback single |
| 2 | Build/ABI diverse tra OS | manifest `build_id`, handshake, rifiuto con rimedio |
| 3 | Data plane cross-OS più difficile del previsto | MVP con 2 nodi stesso OS/arch, poi estensione; feature flag |
| 4 | Rete lenta rende PP inutile | misure e soglie; consiglio single; nessun guadagno dichiarato |
| 5 | Packaging multi-OS complesso | browser di sistema + PyInstaller; firma in v1 |
| 6 | macOS Gatekeeper/permessi | documentazione dedicata; build locale; firma quando possibile |
| 7 | OOM/hang a metà job | ammissione con margine, watchdog, riduzione del contesto |
| 8 | Processi orfani | lease, cleanup, test di guasto (integrazione) |
| 9 | Scope creep (cloud, training, mobile) | non-obiettivi §1.3 e milestone |
| 10 | Licenze dei modelli | licenza mostrata e accettata, fonti ufficiali, nessuna redistribuzione |

---

## 5. Parte II — Federazione P2P (F0–F6) — **non implementata**

> Si apre **solo dopo** la DoD della Parte I. Le milestone sono qui **dichiarate**
> per completezza: nessun file `meshai/federation/` esiste, la modalità è spenta
> di default e non c'è alcuna esposizione a Internet. Dettagli in
> [`PART_II_FEDERATION.md`](PART_II_FEDERATION.md).

| Milestone | Contenuto | Stato |
|---|---|---|
| **F0** — Spike P2P e NAT (bloccante) | confronto `py-libp2p` vs `aioquic` + JSON firmato; QUIC, relay, NAT, 2 macchine LAN + 1 remota; report e decisione | dichiarata |
| **F1** — Goal Manifest + portale | schema, firma, portale self-hosted, candidatura con prova di capacità, ammissione automatica/manuale | dichiarata |
| **F2** — Rete P2P | identità Ed25519, gossip, DHT minima, heartbeat, leave, revoca, relay self-hosted cifrato, mappa rete | dichiarata |
| **F3** — Batch federation MVP | task, lease/claim/risultati, verifica hash/ridondanza, aggregazione con provenienza, report; 3 peer di cui uno fuori LAN | dichiarata |
| **F4** — Verifica e reputazione | audit a campione, outlier/quarantena, dispute, ledger, crediti interni, ban list | dichiarata |
| **F5** — Replica-pool | modello replicato, router, N-of-M, session affinity, latenza misurata | dichiarata |
| **F6** — Hardening, legalità, documentazione | anti-abuso, privacy modes, portale HTTPS, soak, `docs/FEDERATION.md`, matrice in `docs/TESTING.md` | dichiarata |

---

## 6. Ordine di lavoro (spec §31)

1. Piano di progetto: questa roadmap + piano operativo. **Fatto.**
2. Scheletro e M0 committato, con CI minima sui 3 OS. **Fatto lato codice/test;
   CI definita, non eseguita.**
3. Spike M2 documentata **prima** di promettere backend cross-platform.
   **Parziale: eseguita in single-node con pesi reali; la parte cross-OS e
   distribuita resta da fare (bloccante per le promesse multi-macchina).**
4. MVP M1–M6: pairing, modelli, llama.cpp, single+PP, chat, `/v1`, resilienza,
   misure; demo S1/S2 funzionante. **Fatto con inferenza reale in single-node e
   con nodi finti per il PP; manca il distribuito su due macchine.**
5. M7–M8: UI completa, it/en, servizi, installer 3 OS, engine pack, CI. **UI e
   servizi fatti; installer/engine pack reali da buildare.**
6. M9/v1: TP/replica (solo se la spike lo conferma), quote/priorità, TLS
   opzionale, hardening, documentazione completa, release firmata. **Solo
   documentazione fatta.**
7. Report di release con demo §0.1 eseguita, misure §16 e checklist §28 con
   evidenze (log, test, DB). **Da fare.**
8. Federazione: solo dopo, con le milestone F0–F6. **Non avviata.**

**Regola finale**: se una funzione non è dimostrabile con un test o una misura,
non è fatta. Meglio un MVP onesto su due PC dello stesso OS che una promessa
multipiattaforma non verificata.
