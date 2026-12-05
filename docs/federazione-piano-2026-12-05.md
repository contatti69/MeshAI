# Piano federazione hub↔hub (MeshAI Parte II)

Data: 2026-12-05 · Stato: **pianificata, non implementata** · Release corrente: 0.2.5

## 1. Perché

Oggi ogni nodo si accoppia a **un solo hub**. Il TVBox è hub del cluster locale
(hub locale + nodo del box + nodo del PC), ma il hub del PC è un cluster separato:
i due hub non si vedono. Per avere **una vista unica** dei nodi di più hub serve
la federazione hub↔hub (Parte II), che in 0.1.x non esiste:

- `GET /api/federation` → `{"enabled": false, "implemented": false, "note": "La
  federazione (Parte II del progetto) non e' implementata in questa release"}`;
- qualsiasi `/api/federation/*` → `E_FEDERATION_DISABLED`
  (`meshai/api/internal.py`);
- `[federation]` in `config.py` esiste già come **config spenta**:
  `enabled`, `portal_enabled`, `portal_host/port`, `mode` (batch/replica-pool/
  eval/collection), `require_https`, `max_peers`, `per_ip_max`, `relay`,
  `sybil_challenge`, `verification`, `replicas`, `no_money`.

Vincolo di sicurezza da rispettare (cap. 4.1): GUI sempre su loopback, niente
bind generico di default. In 0.1.2 è stato introdotto l'**opt-in esplicito**
`network.allow_generic_bind` per il solo control plane (nodi remoti); lo stesso
modello si applica ai peer federati.

## 2. Obiettivo (P1, federazione minima utile)

1. Due hub si **accoppiano fra loro** con codice effimero + PSK (come hub↔nodo),
   con SAS 6 cifre per conferma visiva.
2. Ogni hub espone al peer il **catalogo dei propri nodi** (read-only): id, nome,
   versione, stato, capacità dichiarate (modelli/VRAM), endpoint RPC.
3. La pagina **Nodi** di un hub mostra in un'unica tabella i nodi locali + i nodi
   dei peer approvati, con badge del peer e stato di sincronizzazione.
4. Il control plane di federazione usa HTTP(S) su `/cp/federation/*`
   (firma PSK, replay-protection, timeout brevi); nessuna chiamata in uscita se
   `federation.enabled = false` o peer non approvato.

## 3. Modello dati (SQLite, riusa `db.py`/`registry.py`)

| Tabella | Colonne principali |
|---|---|
| `federation_peers` | id, name, url, fingerprint, psk_hex (in `node_secrets`), status (pending/online/offline/revoked), approved_at, last_seen, version |
| `federation_catalog` | peer_id, node_id, snapshot_json, updated_at, ttl_s |
| `federation_events` | evento (peer_paired, peer_approved, catalog_sync, peer_lost), payload, ts |

Riutilizzo: `pairing.py` per codice/PSK/SAS, `secrets.py` per PSK cifrate,
`watchdog.py` per il timeout peer (soglia `node_timeout_s`), `logging_setup.py`
per l'audit.

## 4. API (superficie nuova)

Hub GUI/API (`meshai/api/internal.py`, protetta come le altre):

| Metodo | Endpoint | Descrizione |
|---|---|---|
| POST | `/api/federation/pairing/code` | genera codice per accoppiare un hub peer |
| POST | `/api/federation/peers/hello` | handshake peer in arrivo (codice + fingerprint) |
| POST | `/api/federation/peers/{id}/approve` | approva peer (SAS match) |
| POST | `/api/federation/peers/{id}/revoke` | revoca peer |
| GET | `/api/federation/peers` | elenco peer e stato |
| GET | `/api/federation/nodes` | catalogo aggregato locali + peer |

Control plane peer (HTTP JSON, PSK):

| Metodo | Endpoint | Descrizione |
|---|---|---|
| GET | `/cp/federation/health` | versione, ruolo, fingerprint (per reachability check) |
| POST | `/cp/federation/hello` | accoppiamento con codice (PSK consegnata solo dopo approvazione) |
| POST | `/cp/federation/heartbeat` | liveness + versione |
| GET | `/cp/federation/catalog` | snapshot nodi del peer (firmato PSK) |

## 5. UI

- Sezione **Federazione** (già presente nel menu laterale): lista peer
  (nome/URL/stato/last seen), pulsante *Accoppia hub peer* (codice + SAS),
  *Revoca*; toggle `federation.enabled` (opt-in esplicito).
- Pagina **Nodi**: tabella unificata con colonna *Origine* (`locale` oppure nome
  peer) e badge `peer`; i nodi remoti sono **read-only** finché non arrivano i
  job offload (P2).
- Impostazioni → Rete: mostra `allow_generic_bind` e il warning se il control
  plane è esposto (tailnet).

## 6. Sicurezza

- Peer accoppiato = PSK lunga generata come per i nodi; rotazione PSK su revoca.
- `federation.require_https = true` di default: in LAN/tailnet accetta HTTP solo
  con `require_https = false` esplicito (come oggi per il data plane).
- Rate limit: `max_peers`, `per_ip_max`; `sybil_challenge` con challenge TOTP-like
  se `low/medium`; `verification` = hash/redundant/audit.
- Nessun automatismo prima dell'approvazione umana; log eventi in audit DB.
- Il bind resta opt-in (`allow_generic_bind`), GUI sempre loopback.

## 7. Fasi

| Fase | Contenuto | Stima |
|---|---|---|
| **P1a** | pairing peer + heartbeat + salute peer | 0,5-1 g |
| **P1b** | catalogo nodi read-only + pagina Nodi aggregata | 1 g |
| **P1c** | pagina Federazione completa + test unit/integration (due hub in test) | 1 g |
| **P2** | offload job/scheduling su nodi federati (opt-in per peer, sovranità) | 2-3 g |
| **P3** | portale federato / metadati / repliche (config già presente) | da definire |

## 8. Test e criteri di accettazione

- Unit: codice/PSK/SAS peer, `federation_catalog` TTL, approvazione/revoca.
- Integration: due istanze hub in pytest (porte libere), pairing completo,
  catalogo visibile da entrambi, revoca che interrompe la sync.
- Sicurezza: senza approvazione nessun dato scambiato; `enabled=false` → nessuna
  connessione in uscita; `E_FEDERATION_DISABLED` solo se `enabled=false`.
- Nessuna regressione sui 248 test attuali.

## 9. Stato attuale sul TVBox

- Hub TVBox 0.2.4 (build interna): control plane `0.0.0.0:8789` (opt-in), GUI loopback:
  LAN `http://192.168.1.74:8788/`, tailnet `http://100.98.87.29:18788/`.
- Nodi online: `hub (localhost)`, `nodo-linux` (box), `nodo-windows` (PC).
- Hub PC 0.2.5 separato: la federazione hub↔hub è il lavoro descritto sopra.
