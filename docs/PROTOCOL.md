# Protocollo di MeshAI

**Versione protocollo**: `PROTOCOL_VERSION = 1` (`meshai/__init__.py`, presente)
**Ambito**: Parte I — Core LAN (hub ↔ nodi, client ↔ hub)
**Snapshot**: 2026-12-05

Stato reale, per non confondere il contratto con l'implementazione:

| Elemento | Stato |
|---|---|
| Client del control plane (`transport.py`) | **presente** |
| Server HTTP del nodo (`node_agent.py`) | **presente** — `/node/*` serviti dal nodo |
| Control plane dell'hub (`api/control.py`) | **presente** — `/cp/health`, `/cp/node/hello`, `/cp/node/heartbeat`, `/cp/node/manifest`, `/cp/availability`, `/cp/releases` (+ artefatto) sulla porta 8789 |
| API `/v1` (`api/openai.py`) | **presente** — models, chat/completions (SSE), completions, embeddings, health |
| API `/api` (`api/internal.py`) | **presente** — status, pairing, nodes, network/scan, availability, releases, models, plan, jobs, bench, metrics, diag, events, reports, settings, logs, system |
| Pairing (`pairing.py`) | **presente** ed esposto via HTTP |
| Formato degli errori (`errors.py`) | **presente e usato** |
| Versione protocollo | **presente** (costante `1`) |
| GUI (`ui/`) | **presente e verificata** — `index.html`, `app.css`, `app.js`, `core.js`, `views.js`, `i18n/it.json`, `i18n/en.json`; 10 pagine caricate in browser headless |
| Test del protocollo | **presenti e verdi** — 59 test di integrazione e 21 di sicurezza (auth/auto-auth, pairing locale e remoto, heartbeat, revoca, disponibilità, release/update, path traversal) |

---

## 1. Tre piani distinti

| Piano | Trasporto | Porta default | Cosa trasporta |
|---|---|---|---|
| **Control plane** | HTTP/JSON + `Authorization: Bearer <PSK>` | 8789 (hub), 8790 (nodo) | registrazione, heartbeat, manifest, prepare/ready, stop, lease, errori |
| **Data plane** | llama.cpp RPC (ggml) | 50052–50099 | attivazioni tra stage |
| **Client plane** | HTTP `/v1`, `/api` + SSE | 8788 (solo loopback) | chat, modelli, job, misure, impostazioni |

Invarianti: il control plane **non** trasporta inferenza; il data plane **non**
è raggiungibile dal client; il client plane **non** è esposto in LAN (il
validator di config rifiuta host non loopback per `gui_host`).

## 2. Versionamento e compatibilità

- `PROTOCOL_VERSION = 1` viaggia in `hello` e nel manifest (`protocol`).
- Protocollo o `engine.build_id` diversi → rifiuto con messaggio e rimedio;
  il codice disponibile in `errors.py` è `E_BUILD_MISMATCH` (409), rimedio
  «installa lo stesso engine pack».
- Nessun aggiornamento automatico dei nodi: l'app dice «aggiorna il nodo».
- Ogni modifica incompatibile dei messaggi incrementa `PROTOCOL_VERSION` e va
  dichiarata nelle note di rilascio (app ↔ protocollo ↔ build del motore).

## 3. Formato degli errori (presente)

Tutti gli errori passano da `meshai/errors.py`; le risposte remote vengono
riconvertite in `MeshError` da `transport.error_from_response` senza perdere il
rimedio. Serializzazione reale (`MeshError.to_dict()`):

```json
{
  "error": {
    "message": "Nodo non raggiungibile: heartbeat scaduto.",
    "type": "meshai_error",
    "code": "E_NODE_LOST",
    "remediation": "Verifica che il nodo sia acceso e sulla stessa rete; poi riavvia il job.",
    "retryable": false
  }
}
```

Compatibile con lo stile OpenAI (`error.message`, `error.type`, `error.code`),
così un client OpenAI esistente mostra un messaggio utile.

### 3.1 Codici implementati (43)

| Codice | HTTP | Retry | Significato |
|---|---|---|---|
| `E_PAIR_INVALID` | 400 | | codice di accoppiamento non valido |
| `E_PAIR_CODE_REQUIRED` | 400 | | collegamento remoto senza codice |
| `E_PAIR_LOCAL_ONLY` | 403 | | auto-auth richiesta da un client non locale |
| `E_PAIR_FINGERPRINT` | 403 | | impronta dell'hub diversa da quella attesa |
| `E_PAIR_ALREADY` | 409 | | nodo già accoppiato a un hub |
| `E_PAIR_REVOKED` | 403 | | nodo revocato: l'auto-auth non lo riattiva |
| `E_PAIR_EXPIRED` | 410 | | codice scaduto (TTL 300 s) |
| `E_PAIR_ATTEMPTS` | 429 | | troppi tentativi (max 5) |
| `E_AUTH` | 401 | | PSK assente o non valida |
| `E_NODE_NOT_APPROVED` | 403 | | nodo in attesa di approvazione |
| `E_NODE_NOT_FOUND` | 404 | | nodo sconosciuto |
| `E_NODE_LOST` | 503 | | heartbeat scaduto |
| `E_NODE_OFFLINE` | 503 | | nodo non raggiungibile |
| `E_HUB_OFFLINE` | 503 | | hub non raggiungibile (usato dalla CLI) |
| `E_TIMEOUT` | 504 | sì | operazione scaduta |
| `E_VRAM_INSUFFICIENT` | 507 | | VRAM/RAM insufficiente per lo stage |
| `E_MODEL_META_MISSING` | 422 | | metadati GGUF mancanti: stima impossibile |
| `E_CAPACITY_UNKNOWN` | 422 | | memoria disponibile del nodo non dichiarata |
| `E_MODEL_NOT_FOUND` | 404 | | modello inesistente |
| `E_MODEL_NOT_INSTALLED` | 409 | | modello non installato |
| `E_MODEL_FILE_MISSING` | 409 | | file del modello assente su disco |
| `E_CHECKSUM_MISMATCH` | 422 | | `sha256` non corrispondente |
| `E_CHECKSUM_UNAVAILABLE` | 409 | | checksum non disponibile: download rifiutato |
| `E_DOWNLOAD_FAILED` | 502 | sì | download fallito (riprende) |
| `E_DISK_SPACE` | 507 | | spazio insufficiente |
| `E_NOT_IMPLEMENTED` | 501 | | funzione non disponibile in questa versione |
| `E_FEDERATION_DISABLED` | 403 | | federazione spenta (Parte II) |
| `E_RELEASE_INVALID` | 422 | | release non valida (versione/artefatto) |
| `E_RELEASE_NOT_FOUND` | 404 | | release o artefatto non trovato |
| `E_UPDATE_FAILED` | 500 | sì | aggiornamento del nodo fallito |
| `E_QUOTA` | 429 | | quota del nodo esaurita |
| `E_SOVEREIGNTY` | 403 | | nodo chiuso, non accetta job |
| `E_RPC_POLICY` | 409 | | politiche `rpc_transport` incompatibili |
| `E_BUILD_MISMATCH` | 409 | | build del motore diversa |
| `E_BACKEND_UNAVAILABLE` | 503 | | motore non disponibile |
| `E_PORT_IN_USE` | 409 | | porta già in uso |
| `E_JOB_STATE` | 409 | | transizione di stato non valida |
| `E_JOB_NOT_FOUND` | 404 | | job inesistente |
| `E_PLAN_FAILED` | 409 | | nessuna topologia valida |
| `E_VALIDATION` | 422 | | configurazione o richiesta non valida |
| `E_UNSUPPORTED` | 404 | | richiesta non supportata |
| `E_RATE_LIMITED` | 429 | | troppe richieste |
| `E_INTERNAL` | 500 | | errore interno |

Nota: la spec §8.3 cita `E_OOM`, che **non** è definito; il caso memoria esaurita
è coperto da `E_VRAM_INSUFFICIENT` (507). Invece `E_CAPACITY_UNKNOWN` (422) è un
codice **aggiunto** rispetto alla spec, usato dal planner quando il nodo non
dichiara la memoria libera.

## 4. Pairing: automatico in locale, codice per il remoto

Costanti reali: `PAIR_CODE_TTL_S = 300` (default), `MAX_PAIR_ATTEMPTS = 5`,
`CODE_DIGITS = 8`; sovrascrivibili in `[pairing]` (`code_ttl_s`, `max_attempts`).
La scelta della procedura è in `meshai/localnet.py`: loopback → locale; stessa
/24 degli indirizzi dell'hub → locale; reti in `pairing.extra_local_cidrs` →
locali; tutto il resto → **remoto**.

L'intero flusso è esercitato dai test di unità, di integrazione e dallo smoke E2E
(che verifica l'auto-auth locale con processi reali); su due macchine fisiche non
è stato eseguito.

**A. Locale (default): nessun codice.**

1. il nodo all'avvio usa l'hub noto (stato/`--hub`) oppure lo scopre con
   `discover_peers` (beacon UDP) e chiama `POST /cp/node/hello` con
   `{"auto": true, "node_id", "name", "manifest"}`;
2. il control plane legge l'IP del client: se è locale e `pairing.auto_local` è
   attivo genera una **PSK di 32 byte** e registra il nodo `online` e **approvato**
   (evento `node_auto_paired`); altrimenti risponde `E_PAIR_LOCAL_ONLY` (403) o
   `E_PAIR_CODE_REQUIRED` (400);
3. anche l'hub, appena la rete di disponibilità vede un nodo LAN non accoppiato,
   gli chiede `POST /node/pair {"auto": true, "hub_url"}`; il nodo verifica che il
   chiamante sia locale, chiama l'hub e viene autenticato. Se il nodo era stato
   **revocato**, l'hub rifiuta con `E_PAIR_REVOKED` (403);
4. il nodo conserva PSK/hub in `node_state.json` (`0600`), mostra il proprio
   `pairing_mode = "auto-local"` e inizia l'heartbeat.

**B. Remota: codice a 8 cifre.**

1. L'hub genera un codice di 8 cifre e un URI QR:
   ```text
   meshai://pair?host=<ip>&port=8789&code=<8-cifre>&fp=<fingerprint>
   ```
   Il QR è renderizzato in **SVG** (`qrcode`, nessuna risorsa esterna); se la
   dipendenza manca degrada a `None` senza bloccare il pairing.
2. Nel DB il codice sta **solo** come `code_hash` (SHA-256 di `meshai-pair|<code>`)
   con `expires_at`, `used`, `attempts`; i codici scaduti/usi vengono ripuliti.
3. Il nodo invia `POST /cp/node/hello` con il codice, la propria identità e un
   manifest (opzionale). L'hub verifica nell'ordine: formato, hash, `used`,
   tentativi, scadenza → `E_PAIR_INVALID`, `E_PAIR_EXPIRED`, `E_PAIR_ATTEMPTS`.
4. L'hub genera una **PSK di 32 byte** (CSPRNG), la salva **cifrata con Fernet**
   in `node_secrets`, e risponde:
   ```json
   {"node_id": "nodo-7f3a", "psk": "<32 byte hex>", "sas": "483920",
    "hub_name": "MeshAI hub", "protocol": 1, "hub_url": "http://192.168.1.10:8789"}
   ```
5. La **SAS** sono **6 cifre** derivate dalla PSK
   (`HMAC-SHA256(psk, "meshai-sas-v1")` mod 10⁶): confronto visivo tra le due
   macchine. Se non coincide, l'utente annulla e revoca.
6. Il nodo resta `pending`; `approve()` lo porta a `online` con `approved_at`.
   Un `pending` non riceve job (`E_NODE_NOT_APPROVED`). La SAS del pending è
   esposta in `GET /api/nodes` per la verifica del proprietario.
7. `revoke()` imposta `revoked` ed **elimina la PSK** dal DB: il nodo non è più
   autenticabile. Stato nodo: `pending`, `online`, `offline`, `revoked`, `closed`
   (sovranità del proprietario).
8. Se un nodo revocato viene ri-collegato **con un codice**, l'hub lo riporta in
   `pending` e richiede una **nuova approvazione** (`reapproval_required`), anche
   con `require_approval_remote = false`. Sul nodo, se l'hub risponde
   `E_AUTH`/`E_NODE_NOT_FOUND` all'heartbeat (revoca o hub reinizializzato), la
   PSK viene dimenticata e l'errore reale è mostrato.

Autenticazione successiva al pairing: `Authorization: Bearer <PSK hex>` con
confronto a tempo costante (`hmac.compare_digest`); la PSK è salvata cifrata
(Fernet) nell'hub e in chiaro `0600` sul nodo.

## 5. Endpoint del control plane (implementati su hub e nodo)

Gli endpoint sono implementati e in ascolto sui processi reali; i test li
esercitano con client ASGI in-process e nodi finti, lo smoke con processi veri
in loopback. Non c'è ancora una verifica su due macchine fisiche.

### 5.1 Hub → nodo (nodo HTTP, porta 8790)

| Metodo e path | Auth | Corpo | Risposta |
|---|---|---|---|
| `GET /node/health` | **nessuna** | — | stato sintetico; usata anche per il probe RTT |
| `GET /node/manifest` | Bearer PSK | — | manifest aggiornato |
| `POST /node/prepare` | Bearer PSK | `job_id`, stage, modello, endpoint RPC, timeout | `ready_ms`, porte, memoria dopo il load |
| `POST /node/stop` | Bearer PSK | `{job_id, force}` | esito chiusura |
| `POST /node/release` | Bearer PSK | `{job_id}` | prenotazioni rilasciate |
| `POST /node/lease` | Bearer PSK | `{job_id, lease_s}` | rinnovo TTL |
| `GET /node/metrics` | Bearer PSK | — | misure aggregate (`ms`, `tokens`, `vram_peak`) |
| `GET /node/probe?bytes=` | Bearer PSK | — | stream di byte per misurare il throughput (default 1 MiB) |
| `GET /node/availability` | **nessuna** | — | annuncio di disponibilità (risorse/stato) + peer uditi; nessun segreto |
| `GET /node/update` | **nessuna** | — | stato aggiornamenti (versione corrente, staging, riavvio) |
| `POST /node/update` | Bearer PSK | `{action: apply|check}` | applica l'aggiornamento in staging |

Note di progetto:

- `health` è l'unico endpoint **senza** PSK: serve a liveness e misura RTT e non
  espone dati sensibili. Va tenuto così solo se resta senza payload informativo.
- Timeout: connect 5 s, read/write configurabili; `prepare` fino a 120 s,
  `stop` 15 s, `lease`/`release` 10 s.
- Errori HTTP ≥ 400 → `MeshError` con lo stesso codice; timeout dopo 2 tentativi
  → `E_TIMEOUT`; errore di trasporto → `E_NODE_OFFLINE`.

### 5.2 Nodo → hub (control plane dell'hub, porta 8789)

| Metodo e path | Auth | Corpo | Risposta |
|---|---|---|---|
| `POST /cp/node/hello` | nessuna (pairing) | `auto` (locale) o `code` (remoto), `manifest`, `node_id`, `name` | `node_id`, `psk`, `sas`, `protocol`, `hub_url`, `mode`, `approved` |
| `POST /cp/node/heartbeat` | Bearer PSK | `node_id`, risorse libere, `app_version`, uptime, load, stage attivi | `status`, `approved`, `availability`, `update` (release + URL artefatto LAN) |
| `POST /cp/node/manifest` | Bearer PSK | `node_id` | conferma |
| `GET /cp/availability` | nessuna | — | annuncio di disponibilità dell'hub (via beacon o probe HTTP) |
| `GET /cp/releases` | nessuna | — | ultima release pubblicata e versione dell'hub |
| `GET /cp/releases/artifact/<nome>` | nessuna | — | artefatto della release servito in LAN (sha256 nel manifest) |

Heartbeat ogni **5 s** (`heartbeat_interval_s`); caduta rilevata entro
`node_timeout_s = 15 s` (soglia §16: ≤ 30 s). Il watchdog e la riconciliazione
sono coperti da test di integrazione; la soglia reale non è misurata su hardware.

## 6. Messaggi del control plane (semantica, spec §8.3)

| Messaggio | Direzione | Contenuto |
|---|---|---|
| `hello` | nodo→hub | versione protocollo, OS/arch, codice di pairing, nonce, manifest iniziale |
| `paired` | hub→nodo | PSK, `node_id`, scadenza, SAS |
| `manifest` | nodo→hub | capability completa (schema §7) |
| `heartbeat` | nodo→hub | risorse libere, modelli in cache, uptime, load — ogni 5 s |
| `prepare` | hub→nodo | shard plan, model manifest, sorgente pesi, `sha256`, porte RPC |
| `ready` | nodo→hub | `sha256` verificato, porte, memoria dopo il load, `ready_ms` |
| `stop` / `kill` / `release` | hub→nodo | chiusura ordinata / forzata / rilascio |
| `lease` | hub→nodo | rinnovo TTL del job |
| `error` | entrambi | `code`, `message`, `remediation`, `retryable` |

Il nodo **non riporta mai prompt o token**: solo misure aggregate. Il control
plane rifiuta payload oltre il limite e `job_id` sconosciuti (`E_JOB_STATE`,
`E_JOB_NOT_FOUND`), senza parsing illimitato.

## 7. Manifest del nodo (schema reale, `models.NodeManifest`)

```json
{
  "protocol": 1,
  "app_version": "0.2.5",
  "node_id": "nodo-7f3a",
  "name": "desktop-win",
  "os": "windows", "arch": "x86_64", "os_version": "11 23H2",
  "cpu": {"model": "Ryzen 7", "cores": 8, "threads": 16,
          "ram_total_gb": 32, "ram_free_gb": 21, "source": "psutil"},
  "gpus": [{"vendor": "nvidia", "name": "RTX 3060", "vram_total_gb": 12,
            "vram_free_gb": 11, "driver": "5xx", "device": "cuda:0",
            "source": "nvml"}],
  "disk": {"models_free_gb": 220, "source": "shutil"},
  "network": {"iface": "Wi-Fi", "private_ip": "192.168.1.20",
              "rtt_ms": 3, "mbps": 940, "source": "measured"},
  "engine": {"id": "llamacpp", "version": "b4xxx", "build_id": "<sha256-8>",
             "devices": ["cpu", "cuda"], "rpc_base_port": 50052,
             "available": true, "source": "engine-pack"},
  "models_cached": [{"id": "llama-3.2-3b-q4", "sha256": "…", "bytes": 2010000000}],
  "limits": {"vram_max_gb": 10, "ram_max_gb": 20,
             "windows": ["20:00-24:00"], "max_slots": 1},
  "sovereignty": "open",
  "rpc_transport": "clear",
  "http_port": 8790,
  "score_hint": 1200.0,
  "generated_at": "2026-12-04T20:10:00+00:00"
}
```

Ogni numero ha una `source` (`measured`, `nvml`, `psutil`, `gguf:metadata`,
`estimate`, `engine-pack`, `missing-pack`, `unknown`). Valori non disponibili →
`null`, mai `0`. `engine.source = "missing-pack"` significa che l'engine pack
llama.cpp non è installato: `available` è `false` e i job rispondono
`E_BACKEND_UNAVAILABLE` (non esiste un motore simulato che produca risposte).
`sovereignty = "closed"` esclude il nodo dai job (`E_SOVEREIGNTY`).

## 8. Data plane: llama.cpp RPC

```bash
# nodo: rpc-server avviato dall'agente (o dal supervisore)
rpc-server --host 192.168.1.20 --port 50052 -d CUDA0
# hub: llama-server streama i tensori ai nodi
llama-server --model model-q4.gguf --rpc 192.168.1.20:50052 \
             --tensor-split 0.5,0.5 -ngl 999 -c 8192
```

- Porta base **50052**, una per stage nell'intervallo configurato
  (`rpc_base_port` + `rpc_port_count`, default 48 → 50052–50099).
- L'hub alloca le porte e le comunica col `prepare`; il nodo avvia
  `rpc-server` sul device assegnato.
- I nodi non hanno bisogno del GGUF: l'hub streama i tensori e verifica il
  `sha256` una volta sola.
- Stesso `engine.build_id`; disallineamento → `E_BUILD_MISMATCH`.
- `rpc_transport`: `clear` (solo LAN fidata con avviso) o `tunnel`
  (WireGuard/SSH/stunnel). Fuori LAN `require_tunnel_off_lan = true` rende il
  tunnel obbligatorio; politiche divergenti → `E_RPC_POLICY` (409).
- Mai `rpc-server` raggiungibile da Internet; il portale federato non inoltra RPC.
- I flag reali vanno confermati con la build pinnata (spike M2, non eseguita).

## 9. API client dell'hub (implementate in `api/`)

Le rotte esistono in `meshai/api/` (router `/v1` e `/api`, `control.py` per
`/cp`). Sono verificate dai test di integrazione (client ASGI in-process: status,
chat SSE e non-stream, errori OpenAI, job, settings, diag) e dallo smoke E2E con
processi reali. **Non** sono state provate con un client OpenAI esterno o con un
modello reale: qui è documentato il contratto implementato.

```http
GET /v1/models
→ {"object":"list","data":[{"id":"meshai/llama-3.2-3b-q4","object":"model",
   "meta":{"strategy":"pp","nodes":2,"ctx":8192}}]}

POST /v1/chat/completions
{"model":"meshai/llama-3.2-3b-q4","messages":[{"role":"user","content":"…"}],
 "stream":true,"temperature":0.7,"max_tokens":512}
→ stream: data: {"choices":[{"delta":{"content":"…"}}]} … data: [DONE]
→ non-stream: {"choices":[…],"usage":{…},"meshai":{"job_id":"…","tok_s":…}}
```

Altre rotte `/v1` presenti: `GET /v1/models/{id}`, `POST /v1/completions`,
`POST /v1/embeddings`, `GET /v1/health`.

Rotte `/api` presenti:

```text
GET  /api/status                      versione, ruolo, feature flag
POST /api/onboarding/ack              avviso data plane/LAN accettato
GET  /api/federation                  stato (spenta: Parte II)
GET  /api/pairing/code → POST /api/pairing/code   codice TTL 300 s + QR (solo remoto)
GET  /api/pairing                     modello di pairing (auto_local, TTL, tentativi)
POST /api/pairing/send                invia codice+impronta a un nodo remoto
POST /api/nodes/auto-pair             collega un nodo locale rilevato (senza codice)
POST /api/nodes/auto-pair/available   prova tutti i nodi locali della rete di disponibilità
GET  /api/nodes                       nodi e stato
GET  /api/nodes/discover              mDNS (solo se abilitato)
POST /api/nodes/probe                 misura RTT/throughput
POST /api/network/scan                scansione LAN: host vivi, MeshAI attivo, latenza
                                      (ordinata per velocità decrescente; cidrs opzionali)
GET  /api/availability                rete di disponibilità (self, peer, nodi, risorse)
GET  /api/releases                    release pubblicate e stato aggiornamenti
POST /api/releases/publish            pubblica una release e la annuncia in LAN
GET  /api/releases/artifact/{nome}    artefatto della release (GUI locale)
DELETE /api/releases/{versione}       ritira una release (non più annunciata)
GET  /api/nodes/{id}; POST /api/nodes/{id}/approve|revoke|name|sovereignty
GET  /api/models                      catalogo e installati
GET  /api/models/{id}; POST /api/models/{id}/accept-license|download|cancel|verify
GET  /api/models/{id}/download        stato del download
GET  /api/models/{id}/fit             stima memoria per nodo
POST /api/models/import               import di un GGUF locale
POST /api/plan                        dry-run topologia + motivi
GET/POST /api/jobs; GET /api/jobs/{id}
POST /api/jobs/{id}/stop|kill
GET  /api/jobs/{id}/events|metrics|report
POST /api/bench; GET /api/metrics
GET  /api/diag; GET /api/events; GET /api/reports
GET/POST /api/settings; POST /api/settings/reset
GET  /api/logs/tail; GET /api/system
```

- `id` del modello **virtuale** (`meshai/<model-id>`): il client non sa quanti
  nodi servono la richiesta.
- Chiave locale opzionale per `/v1` (`network.api_key`, vuoto = nessuna).
- Errori nello stile OpenAI con `code` `E_*` (sezione 3); handler globale per
  `MeshError` e per gli errori non gestiti (`E_INTERNAL`, 500).
- Header di sicurezza (`X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`, `Cross-Origin-Opener-Policy`).
- Solo loopback: per usare l'API da un altro dispositivo serve una scelta
  esplicita dell'utente (VPN o proxy suo), non un bind in LAN.

## 10. Riepilogo sicurezza del protocollo

| Aspetto | Decisione |
|---|---|
| Accesso ai nodi | auto-auth solo da loopback/LAN (PSK per coppia), codice per il remoto, `Bearer` a tempo costante, revoca immediata e non aggirabile |
| Trasporto | HTTP in chiaro su rete locale; TLS opzionale in v1 |
| Data plane | RPC in chiaro solo in LAN fidata con avviso; tunnel fuori LAN |
| Internet | nessun servizio esposto in modalità `lan`; federazione spenta |
| Segreti | PSK solo cifrata nel DB o in file `0600`, mai in config o log |
| Abuso | massimo 5 tentativi di pairing per codice, monouso, TTL 300 s; limite di payload/rate limit non implementati (dichiarato) |
