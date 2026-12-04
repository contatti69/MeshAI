# Protocollo di MeshAI

**Versione protocollo**: `PROTOCOL_VERSION = 1` (`meshai/__init__.py`, presente)
**Ambito**: Parte I — Core LAN (hub ↔ nodi, client ↔ hub)
**Snapshot**: 2026-12-04

Stato reale, per non confondere il contratto con l'implementazione:

| Elemento | Stato |
|---|---|
| Client del control plane (`transport.py`) | **presente** |
| Server HTTP del nodo (`node_agent.py`) | **presente** — `/node/*` serviti dal nodo |
| Control plane dell'hub (`api/control.py`) | **presente** — `/cp/health`, `/cp/node/hello`, `/cp/node/heartbeat`, `/cp/node/manifest` sulla porta 8789 |
| API `/v1` (`api/openai.py`) | **presente** — models, chat/completions (SSE), completions, embeddings, health |
| API `/api` (`api/internal.py`) | **presente** — status, pairing, nodes, models, plan, jobs, bench, metrics, diag, events, reports, settings, logs, system |
| Pairing (`pairing.py`) | **presente** ed esposto via HTTP |
| Formato degli errori (`errors.py`) | **presente e usato** |
| Versione protocollo | **presente** (costante `1`) |
| GUI (`ui/`) | **presente e verificata** — `index.html`, `app.css`, `app.js`, `core.js`, `views.js`, `i18n/it.json`, `i18n/en.json`; 9 pagine caricate in browser headless |
| Test del protocollo | **presenti e verdi** — 34 test di integrazione e 18 di sicurezza (auth, pairing, heartbeat, revoca, path traversal) |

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

### 3.1 Codici implementati (35)

| Codice | HTTP | Retry | Significato |
|---|---|---|---|
| `E_PAIR_INVALID` | 400 | | codice di accoppiamento non valido |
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

## 4. Pairing (implementato in `pairing.py` ed esposto via HTTP)

Costanti reali: `PAIR_CODE_TTL_S = 300`, `MAX_PAIR_ATTEMPTS = 5`,
`CODE_DIGITS = 8`.

L'intero flusso è esercitato dai test di unità, di integrazione e dallo smoke
E2E (codice, SAS, approvazione, heartbeat); su due macchine fisiche non è stato
eseguito.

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
   tentativi, scadenza → `E_PAIR_INVALID`, `E_PAIR_EXPIRED`,
   `E_PAIR_ATTEMPTS`.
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
   Un `pending` non riceve job (`E_NODE_NOT_APPROVED`).
7. `revoke()` imposta `revoked` ed **elimina la PSK** dal DB: il nodo non è più
   autenticabile. Stato nodo: `pending`, `online`, `offline`, `revoked`, `closed`
   (sovranità del proprietario).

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
| `POST /cp/node/hello` | nessuna (pairing) | `code`, `manifest`, `node_id`, `name` | `node_id`, `psk`, `sas`, `protocol`, `hub_url` |
| `POST /cp/node/heartbeat` | Bearer PSK | `node_id`, risorse libere, modelli in cache, uptime, load, stage attivi | conferma |
| `POST /cp/node/manifest` | Bearer PSK | `node_id` | conferma |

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
  "app_version": "0.1.0",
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
`engine-pack`, `simulated`, `unknown`). Valori non disponibili → `null`, mai `0`.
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
GET  /api/pairing/code → POST /api/pairing/code   codice TTL 300 s + QR
GET  /api/nodes                       nodi e stato
GET  /api/nodes/discover              mDNS (solo se abilitato)
POST /api/nodes/probe                 misura RTT/throughput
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
| Accesso ai nodi | PSK per coppia, `Bearer`, confronto a tempo costante, revoca immediata |
| Trasporto | HTTP in chiaro su rete locale; TLS opzionale in v1 |
| Data plane | RPC in chiaro solo in LAN fidata con avviso; tunnel fuori LAN |
| Internet | nessun servizio esposto in modalità `lan`; federazione spenta |
| Segreti | PSK solo cifrata nel DB o in file `0600`, mai in config o log |
| Abuso | rate limit, limite di payload, massimo 5 tentativi di pairing per codice |
