# Changelog

Tutte le modifiche rilevanti di MeshAI sono documentate qui.
Il formato segue [Keep a Changelog](https://keepachangelog.com/it/1.1.0/) e il
versioning è [Semantic Versioning](https://semver.org/lang/it/).

> **Nota sulla trasparenza**: questo file distingue ciò che **esiste ed è
> verificato** da ciò che è **pianificato**. Una voce nella sezione «Pianificato»
> **non** è una funzione disponibile.
>
> Snapshot verificato il **2026-12-05 (release 0.4.0)**: nella package `meshai`
> sono presenti **53 moduli** (dominio, hub, API `/v1` e `/api`, control plane,
> agente nodo, CLI, motori, piattaforma, rete locale, scansione LAN, rete di
> disponibilità, release/aggiornamenti, scorciatoie desktop, repository GGUF,
> profili di piattaforma e chat agentica), la GUI con **11 pagine**, la cartella
> `tests/` con **293 test verdi**, `meshai/__main__.py`, `packaging/` e i
> workflow CI.
> **Eseguita e verificata** la build PyInstaller **one-file** dell'eseguibile
> unico (`dist/MeshAI.exe`: avvio, GUI, `/api/status`, motore attivo). **Non**
> sono stati eseguiti: spike M2 come definita (cross-OS), build one-folder hub/nodo
> in questo ambiente, installer Inno Setup, pacchetti `.deb`/`.dmg`/AppImage,
> matrice T1–T6, federazione. Le voci delle release qui sotto restano la
> fotografia del periodo in cui sono state pubblicate.

---

## [0.4.0] — 2026-12-05

**Release a due varianti: accanto alla versione auto installante (wheel
pubblicata dall'hub e applicata dai nodi in LAN) c'è ora la versione manuale con
un solo eseguibile che contiene tutto (Python, dipendenze, GUI), da copiare e
avviare senza installare nulla. Insieme: motore simulato rimosso, parsing GGUF
delle architetture non `llama` corretto, inferenza reale verificata in
single-node.**

- **Nuova variante manuale della release — eseguibile unico "tutto compreso"**
  (`packaging/pyinstaller/portable.spec`, `scripts/build_all.ps1`,
  `scripts/build_all.sh`, `packaging/README.md`): `portable.spec` produce
  **un solo file** (`MeshAI.exe` su Windows, `MeshAI` altrove) con interprete
  Python, dipendenze, GUI e manifest di catalogo/engine inclusi; non servono
  Python installato né cartelle `_internal` né amministratore. L'eseguibile è
  **polimorfo**: senza argomenti avvia l'hub e apre la GUI, con `node` avvia il
  nodo, con un sottocomando esegue la CLI (`version`, `diag`, `models`,
  `release`, `install`, …). La build produce
  `dist/MeshAI-<ver>-<piattaforma>-standalone[.exe]` e aggiorna `SHA256SUMS`.
  Nella variante manuale `console=True` (i log sono nella finestra; chiuderla
  ferma MeshAI); l'installer della variante auto installante resta senza console
  (cap. 14.2). I modelli GGUF e l'engine pack restano **fuori** dal pacchetto
  (cap. 15.1): si scaricano al primo avvio con verifica `sha256`.
- **Verifica della variante manuale su questa macchina**: `MeshAI.exe version` →
  `MeshAI 0.4.0 (protocollo 1)`; hub avviato da `dist/MeshAI.exe start` su una
  home isolata → GUI servita (`GET /` 200, `app.js` 200), `/api/status`
  `role=hub`, engine pack `b12977-win-x64-vulkan` installato e attivo, nessun
  processo orfano. Primo avvio in assoluto ~15 s (scansione antivirus del file
  nuovo), avvii successivi ~3-4 s (estrazione one-file in %TEMP%).
- **Rilascio a due artefatti nella stessa release** (`updates.py`, `hub.py`,
  `api/internal.py`, `cli/main.py`): il manifest della release registra anche la
  variante manuale (`manual_name`, `manual_sha256`, `manual_size_bytes`,
  `manual_kind`). `meshai release publish <ver> --artifact <wheel> --manual
  <eseguibile>` (o `manual_path` su `POST /api/releases/publish`) copia e
  verifica entrambi gli artefatti; la copia locale sul PC
  (`release-copies/<versione>/` e `latest/`) e `SHA256SUMS.txt` contengono
  entrambe le varianti. La variante manuale **non** entra nell'aggiornamento
  automatico dei nodi: per il canale LAN resta la wheel.
- **Artefatti della 0.4.0**: `meshai-0.4.0-py3-none-any.whl` +
  `meshai-0.4.0.tar.gz` (auto installante) e
  `MeshAI-0.4.0-windows-x64-standalone.exe` (installazione manuale, nessun
  Python).

**Motore: il simulato è stato rimosso — MeshAI usa solo `llama.cpp` da un engine
pack verificato, corregge il parsing dei metadati GGUF delle architetture non
`llama` e dichiara l'inferenza reale verificata su questa macchina.**

- **Rimosso il motore simulato** (`meshai/engine/mock.py` non esiste più):
  l'unico backend di inferenza è **sempre** `llamacpp` da un engine pack
  verificato. Senza pack il motore è `llamacpp` con `available=false` e
  `source="missing-pack"`: i job falliscono con `E_BACKEND_UNAVAILABLE` e
  Home/Diagnosi mostrano il rimedio, **senza alcun ripiego silenzioso su
  risposte simulate**. All'avvio l'hub scarica, verifica con `sha256` e attiva
  da solo il pack pinnato per la piattaforma (`engine.auto_install`).
- **ROTTURA (breaking)**: `engine.backend = "mock"` non è più un valore valido e
  viene **migrato a `"auto"`** all'avvio; i valori ammessi sono solo `auto` e
  `llamacpp`. Chi aveva il vecchio valore non deve fare nulla: la migrazione è
  automatica e idempotente.
- **Rimosso il modello fittizio `demo-simulato`** (`ModelStore.purge_simulated_models`):
  all'avvio dell'hub le righe legacy con `source="builtin:simulated"` vengono
  eliminate (evento `model_demo_purged`). Non esiste più un modello
  implicito/demo: se non c'è nulla di installato, `_resolve_model` risponde
  `E_MODEL_NOT_FOUND` invece di usare un modello di riempimento.
- **Avvio esplicito sul motore**: l'hub logga all'avvio `motore rilevato
  all'avvio`, poi (manutenzione in background) `motore: manutenzione all'avvio`,
  `motore llama.cpp attivo all'avvio` oppure `motore llama.cpp non disponibile
  all'avvio`; `meshai start` stampa la riga del motore; `/api/status` →
  `engine_install` ora include `checked_at` (ora dell'ultimo controllo
  aggiornamenti); la GUI mostra in Home l'avviso verde «llama.cpp <build>
  attivo» e nella barra il badge `LLAMA.CPP · <build>` /
  `LLAMA.CPP DA INSTALLARE` / `LLAMA.CPP INSTALLAZIONE <n>%`.
- **Corretto il parsing dei metadati GGUF per le architetture non `llama`**
  (`gguf.py`): i modelli `qwen2`, `gemma2`, `phi3`, … usano il prefisso della
  propria architettura (`qwen2.block_count`, `qwen2.embedding_length`, …) e
  prima venivano letti solo `llama.*`/`general.*`: un Qwen/Gemma importato
  restava con `n_layers=null` e il planner rifiutava il job con
  `E_MODEL_META_MISSING`. Ora si prova prima il prefisso dell'architettura
  dichiarata in `general.architecture`, poi `llama.*` e `general.*`; all'avvio
  `ModelStore.refresh_metadata()` rilegge i metadati dei modelli installati che
  non li dichiarano (idempotente, non inventa valori).
- **Verifica live su questa macchina** (Windows, GTX 1060 6 GB, pack Vulkan
  `b12977`): inferenza reale con Qwen2.5-3B-Instruct Q4_K_M → **48 tok/s
  misurati** (`source=measured`), streaming SSE, stop del job e report
  funzionanti, **nessun processo `llama-server` orfano**. Restano non eseguiti il
  PP tra due macchine e la matrice T1–T6.
- **Smoke E2E a due modalità** (`scripts/smoke_local.py`): la modalità **default**
  gira senza motore e verifica che non ci siano modelli impliciti
  (`E_MODEL_NOT_FOUND`) né risposte simulate e che il motore sia dichiarato non
  disponibile; la modalità **`--live`** usa engine pack e GGUF reali ed esegue
  job + chat + stop + report controllando che non restino processi orfani. Il test
  e2e esegue la modalità default.
- **Limiti dichiarati**: il PP distribuito non è mai stato eseguito con pesi
  reali; l'unico valore misurato è quello single-node e non è una baseline per
  il distribuito; le stime tok/s restano `source="estimate"`.

---

## [0.3.0] — 2026-12-05

**Primo avvio assistito: motore installato da solo, upgrade segnalati in Home,
repository GGUF collegati, suggerimenti per categoria hardware con tok/s stimati,
spazio dei modelli confermato dall'utente e chat agentica nella GUI.**

- **Installazione del motore al primo avvio** (`engine/installer.py`, `hub.py`,
  `app.py`): l'hub sceglie il pack pinnato per OS/arch, lo scarica con ripresa,
  verifica lo **sha256 dell'archivio** (e dei binari dichiarati), lo estrae in
  `<data>/engine/<build_id>/` e lo attiva senza bloccare la GUI; un errore non
  corrompe l'installazione precedente (staging + sostituzione). La stessa
  manutenzione gira sul nodo (`node_agent.py`), che senza `ggml-rpc-server` non
  potrebbe partecipare ai job distribuiti.
- **Controllo aggiornamenti a ogni avvio** (`engine/installer.py`): manifest
  pinnato +, in modalità `upstream`, l'ultima build notturna ufficiale di
  llama.cpp; il risultato è in `/api/status` → `engine_install` e la Home mostra
  «nuova versione disponibile» con i pulsanti Aggiorna/Controlla. Il canale
  (`pinned`/`upstream`), la variante (`auto`/`cpu`/`vulkan`/`cuda`/`metal`) e i
  due interruttori sono in Impostazioni → Motore.
- **Repository GGUF collegati** (`repocatalog.py`, `catalog/repos.json`,
  `db.py` schema 2): sei sorgenti pubbliche (bartowski, unsloth,
  lmstudio-community, ggml-org, MaziyarPanahi, Qwen); l'elenco è estratto
  dall'API di Hugging Face **a ogni avvio** (`repositories.refresh_on_start`) e
  su richiesta, salvato in `repo_models`/`repo_sources` e riproposto dalla cache
  se la rete manca. Sono esclusi i file che non sono modelli completi (mmproj,
  vision, audio, embedding, imatrix, MTP/draft, teste speculative, LoRA,
  tokenizer, shard e file parziali).
- **Categorie di piattaforma e tok/s stimati** (`platform_profile.py`,
  `/api/platform`, `/api/models/remote`, `/api/platform/recommend`): sette
  categorie (solo CPU, iGPU/Vulkan, GPU base/media/alta, Apple Silicon, box ARM)
  con banda di memoria, VRAM e RAM dichiarate; la stima tok/s è
  bandwidth-bound dichiarata (`source="estimate"`, assunzioni esposte) e i
  suggerimenti scartano i modelli che non entrano in memoria o troppo piccoli per
  essere utili. Nella pagina Modelli ci sono le schede «Repository» e
  «Consigliati» per categoria, con download dal repository in un clic.
- **Spazio di archiviazione confermato dall'utente** (`hub.apply_storage_setup`,
  `/api/setup`, `/api/setup/storage`, Home): al primo avvio la Home propone la
  cartella modelli e un limite pari all'80% dello spazio libero; alla conferma
  la scelta è salvata in `[storage]` (`models_dir`, `max_gb`, `confirmed`) e ogni
  download verifica anche il limite dichiarato, oltre allo spazio libero reale.
- **Chat agentica** (`agent.py`, `api/engine.py`, `ui/agent.js`): nuova voce
  **Agente** nel menu, con streaming SSE, passi, card dei tool espandibili,
  risposta finale, Stop, scelta del modello e catalogo dei tool in sola lettura
  (stato, motore, nodi, modelli, suggerimenti, piano, diagnosi, ricerca nei
  repository). Il protocollo è JSON nel testo, quindi funziona anche con modelli
  senza tool-calling nativo; con il motore simulato la chat è dichiarata
  dimostrativa.
- **Verifiche live 0.3.0**: installazione reale del pack
  `b12977-win-x64-vulkan` (38.599.391 byte, sha256 `7eb25d…` verificato) su
  Windows con passaggio a `llamacpp`; aggiornamento simulato b12000 → b12977
  rilevato e applicato; estrazione Hugging Face reale con **196 file GGUF** da 6
  sorgenti e stime tok/s per GTX 1060 6 GB; flusso di conferma dello spazio
  provato dalla GUI con Playwright; **290 test verdi**.
- **Correzioni**: `meshai start --port` ora avvia davvero la GUI sulla porta
  indicata (prima controllava quella porta ma ne apriva un'altra); i file
  `pack.json`/manifest con BOM UTF-8 vengono letti correttamente; le stringhe
  it/en nuove avevano caratteri corrotti (`Ã¨`, `â€¦`) e sono state corrette.
- **Limiti dichiarati**: le stime tok/s non sono misure; i download dei modelli
  dai repository richiedono licenza e conferma; il canale `upstream` installa
  build ufficiali non pinnate nel manifest dell'app.

---

## [0.2.10] — 2026-12-05

**Barra statistiche compatta nella parte alta, totali globali e interfaccia più
densa. Corregge la 0.2.9 (import mancante che impediva l'avvio dei nodi).**

- **Totali globali della flotta** (`hub.py`, `cluster_totals`): `/api/status`
  espone `totals` con RAM libera/totale, VRAM libera/totale, **media aritmetica
  degli RTT** fra i nodi misurati, nodi online/totali, job attivi e modelli.
  Sono somme sui soli nodi online con dati reali; i campi non misurati restano
  `null` (niente numeri inventati).
- **Barra statistica compatta** (`ui/index.html`, `ui/views.js`,
  `ui/app.js`, `ui/app.css`): in alto, su ogni pagina, una fila di chip
  `NODI · JOB · MODELLI · RAM · VRAM · LATENZA` con i totali globali (tooltip
  esplicativo per ogni voce). Si adatta alla larghezza: su schermi stretti le
  voci secondarie si nascondono e la barra si ritira.
- **Interfaccia più compatta** (`ui/app.css`): spaziature, padding, tipografia,
  tabelle, card, passi e barra laterale ridotti (~20-25% in meno di altezza
  verticale) senza togliere contenuti.
- **Correzione 0.2.9**: `hardware.py` allineato a `node_agent.py`
  (`_manifest_network`), che nella 0.2.9 mancava e faceva uscire i nodi
  all'avvio con `ImportError`.
- **Distribuzione**: la 0.2.10 è pubblicata dall'hub del PC e installata su PC,
  VM e box (`/opt/meshai` dentro il chroot via adb root), con i tre hub in
  failover (PC `priority=200` attivo, VM 150, box 80 in riserva).
- **Nota operativa**: una sola istanza per macchina può ricevere i beacon UDP
  8792; dove girano hub e nodo insieme l'unità `meshai-node` parte **dopo**
  `meshai-hub` (`After=meshai-hub.service`), altrimenti l'hub resta in solo
  invio e non vede la LAN (elezione del ruolo senza peer).

---

## [0.2.9] — 2026-12-05

**Failover fra hub: un hub attivo e uno di riserva nella stessa LAN.**

- **`failover.py` (nuovo)**: elezione deterministica dell'hub attivo —
  vince la `priority` più alta, a parità il `node_id` più piccolo. Nessun
  consenso distribuito: ogni hub calcola la stessa classifica dagli annunci di
  disponibilità. Isteresi: il primary cede il ruolo solo se un hub migliore è
  vivo da `stable_s`; lo standby subentra se il primary sparisce da `absent_s`
  (al primo avvio basta `startup_grace_s`, così una LAN con un solo hub è
  operativa subito).
- **Annuncio del ruolo** (`hub.py`): ogni hub pubblica `failover: {enabled,
  priority, state, epoch, since_s}` nel proprio annuncio; `/api/status` espone
  `failover` (ruolo, priorità, hub visti). Un hub di versione precedente, senza
  blocco `failover`, vale `legacy_peer_priority` (default 200): resta l'hub
  attivo finché è vivo.
- **Subentro e adozione nodi** (`hub.py`): quando un hub diventa primary invita
  subito i nodi visti in LAN a riportarsi su di sé (`auto_pair_from_availability`).
- **Nodo che cambia hub** (`node_agent.py`): dopo `node_switch_s` di heartbeat
  falliti il nodo cerca il miglior hub attivo (scoperta UDP + `failover.hub_urls`
  via HTTP) e si autentica in automatico; quando torna un hub migliore ci
  rientra (`switch_back`, mai con un job in corso). `/node/health` espone
  `failover` (hub attuale/precedente, cambi, hub di riserva).
- **Config `[failover]`** (`config.py`): `enabled`, `priority`, `absent_s`,
  `stable_s`, `startup_grace_s`, `node_switch_s`, `switch_back`,
  `legacy_peer_priority`, `hub_urls`.
- **Correzioni emerse dal test live**: il nodo aspetta che lo standby sia
  promosso prima di cercare un altro hub (`absent_s + ttl`), rileva la caduta
  con timeout d'heartbeat breve (conto dall'inizio del tentativo) e si
  riaccoppia da solo se l'hub storico non riconosce più la PSK ruotata
  (`_recover_pairing`, `auto-local`).
- **Test**: `tests/test_failover.py` (8 test, logica pura senza rete).

---

## [0.2.5] — 2026-12-05

**Autenticazione automatica in locale, codice solo per il collegamento remoto.**

- **Autenticazione automatica all'avvio** (`node_agent.py`, `pairing.py`,
  `localnet.py`): un nodo MeshAI che parte senza codice usa l'hub già noto
  (config/stato) oppure lo scopre con il beacon di disponibilità e si fa
  autenticare **subito**, senza codice; se l'hub non è ancora acceso ritenta in
  background finché non lo trova. L'hub a sua volta, appena la rete di
  disponibilità rileva un nodo MeshAI della LAN non accoppiato, gli chiede di
  collegarsi e lo registra `online` e **approvato** (nessun intervento manuale).
  La GUI Home lo dichiara («Autenticazione automatica attiva») e la pagina Nodi
  mostra la modalità di ciascun nodo.
- **Il codice a 8 cifre resta solo per i collegamenti remoti** (web, Internet,
  VPN): la nuova procedura distingue locale/remoto da loopback, stessa /24
  dell'hub e `pairing.extra_local_cidrs`. Da fuori rete serve il codice
  (TTL configurabile, monouso, tentativi limitati), la verifica dell'**impronta**
  dell'hub, il confronto della **SAS** di 6 cifre e l'**approvazione esplicita**
  del proprietario: un nodo remoto resta `pending` e non riceve job finché non
  viene approvato. La SAS del nodo in attesa è mostrata nella pagina Nodi e nel
  pannello «Collega nodo».
- **Nuova sezione `[pairing]`** in `config.py`/`config.toml`: `auto_local`
  (default `true`), `code_ttl_s` (300), `max_attempts` (5),
  `require_approval_remote` (default `true`) e `extra_local_cidrs` (reti da
  considerare locali per scelta esplicita).
- **API**: `GET /api/pairing`, `POST /api/nodes/auto-pair`,
  `POST /api/nodes/auto-pair/available`, `POST /api/pairing/send`;
  `/api/status` espone il modello di pairing, `/api/nodes` la modalità e la SAS
  dei nodi in attesa; il control plane `POST /cp/node/hello` accetta `auto: true`
  **solo** da client locali (`E_PAIR_LOCAL_ONLY` altrove) e risponde
  `E_PAIR_CODE_REQUIRED` a un remoto senza codice.
- **CLI**: `meshai pair --hub <url>` senza codice prova l'autenticazione
  automatica locale e spiega cosa fare per il remoto; `meshai node` stampa
  l'esito dell'autenticazione automatica all'avvio. `meshai status` mostra la
  modalità di accoppiamento.
- **Rifinitura di auth e verifica** (trovata durante la verifica live): il beacon
  può arrivare da un'interfaccia **virtuale** (Hyper-V/WSL), quindi l'hub ora usa
  l'indirizzo che il nodo dichiara in `network.private_ip` e accetta il peer se
  **almeno uno** tra sorgente e annunciato è locale; prima l'auto-auth dal beacon
  veniva scartata e il nodo restava non accoppiato. Inoltre un nodo **revocato**
  non viene più riattivato dall'autenticazione automatica (nuovo errore
  `E_PAIR_REVOKED`, evento `node_auto_pair_denied`): serve un nuovo codice del
  proprietario, che riporta il nodo in `pending` e richiede una **nuova
  approvazione**. Sul lato nodo, se l'hub revoca il pairing la PSK viene
  dimenticata e l'errore reale è mostrato (niente heartbeat eterno verso un hub
  che lo rifiuta); l'invio del codice al nodo include l'impronta dell'hub
  (anti-MITM).
- **Diagnostica e CLI**: `MESHAI_LOG_LEVEL=DEBUG` per la diagnosi di
  pairing/scoperta (log del motivo per cui un peer non viene auto-accoppiato); la
  CLI riporta il **dettaglio** del server negli errori (es. release non più
  recente), non solo il messaggio generico del codice.
- **GUI**: pannello «Collega nodo» a due procedure (locale automatica con
  scansione/in rete, remota con codice, QR, impronta e SAS), testi Home/Nodi
  aggiornati in italiano e inglese.
- **Test**: **248 verdi** (164 unit, 59 integrazione, 21 sicurezza, 4 e2e), tra
  cui auto-auth locale immediata, auto-pair con sorgente da interfaccia virtuale,
  rifiuto dell'auto-auth da remoto, nodo revocato non riattivabile in automatico
  e dimenticanza della PSK revocata.
- **Verifiche live 0.2.5**: nodo nuovo autenticato in **1,2 s** senza codice;
  revoca verificata sul nodo reale; GUI via CDP **22/22** controlli PASS con il
  controllo T4e ora indipendente dalla versione del TVBox; smoke E2E reale verde.
  Evidenze in `docs/evidence/` (`auto_auth_2026-12-05.txt`,
  `cdp_ui_check_2026-12-05.txt`, `pytest_2026-12-05.txt`,
  `smoke_local_2026-12-05.txt`).
- Nota: la 0.2.4 è stata una build interna per il nodo TVBox, **non pubblicata**
  sull'hub; la release pubblicata dopo la 0.2.3 è questa 0.2.5.

## [0.2.3] — 2026-12-05

- **Copia locale della release sempre sul PC**: ogni release pubblicata viene
  copiata in `<data>/release-copies/<versione>/` con artefatto, `release.json` e
  `SHA256SUMS.txt`, più `release-copies/latest/` sempre allineata all'ultima
  release. `ReleaseStore.sync_copies()` rigenera le copie all'avvio dell'hub, così
  il PC ha sempre il pacchetto a disposizione per reinstallazioni e ridistribuzione
  in LAN. Vista/CLI espongono `copies_dir` e `pc_copies`.
- Corretto l'allineamento di `latest/`: la sincronizzazione scriveva le versioni
  in ordine e lasciava in `latest/` la release più vecchia.
- **Nome del nodo nella barra superiore** della GUI (`#node-name`, es.
  «nodo locale: hub (DESKTOP-…»), aggiornato ad ogni poll.
- Chiusura automatica del ciclo di aggiornamento dopo il riavvio: con
  `status=installed` e versione in esecuzione uguale a quella installata, lo
  stato diventa `applied` e `restart_required` torna `false`.
- Test: **219 verdi** (147 unit, 50 integrazione, 18 sicurezza, 4 e2e).

## [0.2.2] — 2026-12-05

- **ID univoci degli hub nella rete di disponibilità**: ogni hub usava
  `local-hub` e si scambiava per sé stesso, quindi due hub della stessa LAN non si
  vedevano; ora l'id è `local-hub-<hostname>` e l'annuncio release arriva anche
  tra hub diversi.
- Verifica reale **PC ↔ TVBox**: il TVBox è stato aggiornato da 0.1.2 a 0.2.x via
  ADB/chroot, poi il suo nodo ha ricevuto la release dal suo hub e l'ha messa in
  staging automaticamente (`updates.mode=stage`), applicata con
  `meshai update apply` e attivata con il riavvio dei servizi.
- Verifica UI via **CDP** estesa a 22 controlli PASS (aggiunto nome nodo in barra
  superiore e release annunciata).

## [0.2.1] — 2026-12-05

**Release in LAN con aggiornamento automatico dei nodi.**

- `meshai/updates.py`: archivio delle release pubblicate dall'hub (`<data>/releases`
  + manifest JSON con **sha256** e dimensione), confronto versioni semantiche,
  `update_notice` per i nodi, download con verifica sha256, staging, applicazione
  wheel via `pip --no-index` e `restart_required`; `unpublish`.
- Annuncio a **tutti gli hub collegati in rete locale**: la release corrente
  viaggia nel beacon della rete di disponibilità (campo `release`); subito dopo
  la pubblicazione l'hub invia il beacon aggiornato e registra l'evento.
- Nuovi endpoint: `GET /api/releases`, `POST /api/releases/publish`,
  `GET /api/releases/artifact/<nome>`, `DELETE /api/releases/<versione>`;
  sul control plane LAN `GET /cp/releases` e `/cp/releases/artifact/<nome>`.
- Heartbeat hub→nodo con campo `update` (versione corrente, ultima, canale,
  note, sha256 e URL LAN dell'artefatto): il nodo scarica e verifica da solo
  (`updates.mode = stage`, default) o installa (`install`); lo stato è esposto
  in `/node/health`, `/node/update` e `meshai update status|apply`.
- Config `[updates]`: `mode`, `check_on_heartbeat`, `require_sha256`,
  `restart_when_idle`. Un artefatto non verificato non viene mai applicato.
- GUI: avviso «Nuova release X disponibile» in Home e tag versione/release nella
  rete di disponibilità; CLI `meshai release publish|list|unpublish`.
- **Rete di disponibilità**: `meshai/availability.py` con beacon UDP (porta 8792,
  intervallo 5 s, TTL 20 s), tabella peer, seed dopo la scansione LAN via
  `/node/availability` e `/cp/availability`, aggiornamenti ai nodi via heartbeat;
  pagina Rete con sezione dedicata (peer, nodi, risorse, visto N s fa).
- **Installazione**: `meshai/platform/shortcuts.py` con icona `.ico` generata,
  scorciatoia desktop (`.lnk`/`.desktop`/`.command`) e fallback Startup su
  Windows; `meshai install|uninstall`; l'installer Windows crea icona desktop e
  avvio automatico dell'hub **di default**; avvio senza console con
  `pythonw`/Task Scheduler o cartella Startup.
- Verifica UI via **CDP** (`scripts/cdp_ui_check.mjs`): 21 controlli PASS su hub,
  nodi (PC + tvbox), scansione, disponibilità, collegamento diretto PC→tvbox e
  annuncio release; transcript e screenshot in `docs/evidence/`.
- Test: **215 verdi** (143 unit, 50 integrazione, 18 sicurezza, 4 e2e).

## [Non rilasciato]

### Aggiunto e verificato (Parte I — Core LAN)

**Fondamenta e avvio**

- `pyproject.toml`: package `meshai` `0.2.5`, `requires-python >= 3.11`, licenza
  MIT, dipendenze (`fastapi>=0.110,<0.116`, `uvicorn`, `httpx`, `pydantic>=2`,
  `psutil`, `cryptography`, `qrcode`), extra `discovery` (`zeroconf`) e `dev`
  (`pytest`, `pytest-asyncio`, `build`, `pyinstaller`, `playwright`), entry point
  `meshai = "meshai.cli.main:main"`, configurazione pytest (`asyncio_mode`,
  `testpaths`, marker `slow`).
- `meshai/__init__.py`: `__version__ = "0.2.5"`, `PROTOCOL_VERSION = 1`,
  `APP_NAME`, `APP_ID`.
- `meshai/__main__.py`: `python -m meshai start|node|version|…` funziona dai
  sorgenti, senza installare il comando.
- `meshai/errors.py`: **43 codici `E_*`** con testo italiano e inglese, rimedio
  copiabile per lingua, `http_status`, `retryable`; `MeshError` serializzabile
  nello stile OpenAI.
- `meshai/paths.py`: percorsi per Windows/Linux/macOS (config, dati, modelli,
  log, cache, report, engine, DB, segreti, stato nodo), override `MESHAI_HOME`,
  `MESHAI_CONFIG`, `MESHAI_MODELS`, scritture atomiche con permessi `0600`.
- `meshai/config.py`: schema TOML validato (`app`, `network`, `engine`,
  `storage`, `sharing`, `pairing`, `federation`), default, backup `config.bak-<ts>`,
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
- `meshai/pairing.py`: **autenticazione automatica in locale** senza codice
  (nodo approvato subito), codice di 8 cifre + QR solo per il **remoto**
  (TTL 300 s, massimo 5 tentativi), PSK per coppia salvata cifrata, SAS di 6
  cifre, approvazione, revoca non aggirabile, autenticazione con confronto a
  tempo costante; `meshai/localnet.py` decide locale/remoto (loopback, /24,
  `pairing.extra_local_cidrs`).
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

**Scansione della rete locale**

- `meshai/lanscan.py`: scansione **solo locale** della sottorete privata
  principale (o dei CIDR indicati); sonde TCP concorrenti sulle porte MeshAI
  (`node_port`, `control_port`) per misurare la latenza e riconoscere gli host
  dagli endpoint pubblici `/node/health` e `/cp/health`; `ping` ICMP di sistema
  solo per gli host senza evidenza TCP; MAC dalla tabella ARP e nome host best
  effort; **ordinamento per velocità decrescente** (latenza crescente, host non
  raggiungibili in fondo). Nessun traffico fuori dalla LAN, proxy di ambiente
  ignorati, misure mai inventate (`null` se non leggibili).
- `HubServices.scan_network`: arricchisce gli host con `known_node` (manifest
  CPU/GPU/RAM dei nodi già accoppiati) e registra l'evento `network_scan`.
- `POST /api/network/scan`: validazione dei parametri (`cidrs`, `timeout_ms`,
  `concurrency`, `icmp`, `resolve_names`, `max_hosts`), errori `E_VALIDATION`.
- GUI: nuova pagina **Rete** (10ª) con riepilogo, reti scansionate e tabella
  ordinata per velocità (latenza, barra di velocità, MeshAI hub/nodo, hardware,
  stato; toggle per gli host non raggiungibili), i18n it/en.
- CLI: `meshai scan [--cidr …] [--all] [--no-icmp] [--json]`.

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
  health), `/api` (status, onboarding, federation, pairing, nodes, network/scan,
  availability, releases, models, plan, jobs, bench, metrics, diag, events,
  reports, settings, logs, system), `/cp` (health, pairing, heartbeat,
  availability, releases).
- `meshai/cli/main.py`: comandi `version`, `start`, `node`, `pair`, `status`,
  `models`, `plan`, `chat`, `jobs`, `bench`, `diag`, `scan`, `release`,
  `update`, `install`, `uninstall`, `service`.
- `meshai/ui/`: 10 pagine (Home, Nodi, Rete, Modelli, Chat, Job, Misure, Impostazioni,
  Diagnosi, Federazione), i18n `it.json`/`en.json`, tema chiaro/scuro, nessuna
  risorsa esterna. Verificata in browser headless (Microsoft Edge) con screenshot
  in `docs/evidence/`: `home.png`, `nodes.png`, `jobs.png`, `metrics.png`,
  `settings.png`, `diag.png`.

**Test ed evidenze**

- `tests/` presente e verde: **248 test** con
  `.venv\Scripts\python.exe -m pytest tests -q` → `248 passed`
  (Windows, Python 3.13.2, motore mock). Ripartizione: **164 unit**, **58
  integrazione**, **21 sicurezza**, **4 e2e**.
- E2E reale: `scripts/smoke_local.py` avvia due processi MeshAI veri (hub + nodo,
  home temporanee, porte 18788/18789/18790), verifica l'**autenticazione
  automatica locale senza codice** (nodo `auto-local`, già approvato, SAS
  mostrata), heartbeat, job con modello demo, chat non-stream e SSE, stop,
  report, eventi, diagnosi e controllo dei processi orfani → `SMOKE OK`.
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
| **M7** — UI completa, i18n, accessibilità | tutte le pagine §10.1, flusso guidato, errori con rimedio, it/en, tray, impostazioni | **Completata la UI (10 pagine) e i18n it/en**, verificata in browser headless con screenshot. **Tray non implementato** |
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
