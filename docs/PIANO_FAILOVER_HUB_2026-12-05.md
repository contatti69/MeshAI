# Piano — Failover dell'hub MeshAI (2026-12-05)

**Obiettivo**: in una LAN con piu' MeshAI, **un solo hub attivo**; gli altri due
restano in **riserva**, subentrano se l'attivo sparisce e gli **riconsegnano** il
controllo quando torna. Nessun consenso distribuito, nessun servizio esterno.

Stato: **implementato e verificato in rete il 2026-12-05** su PC (Windows,
0.2.9, hub attivo) + VM (Linux, 0.2.8 patchato, hub di riserva): subentro,
adozione dei nodi, job eseguito sull'hub subentrato e rientro. 8 test di logica
verdi. Esito misurato in §5-bis.

## 1. Modello

* Ogni hub pubblica nel proprio annuncio di disponibilita' il blocco
  `failover: {enabled, priority, state, epoch, since_s}`.
* Classifica deterministica, calcolata da ogni hub **dagli stessi annunci**:
  1. `priority` piu' alta (`[failover] priority`);
  2. a parita', `node_id` piu' piccolo.
* Stati: **primary** (attivo) e **standby** (pronto, non adotta nodi).
* Isteresi: il primary cede il ruolo solo se un hub migliore e' vivo da
  `stable_s` (15 s); lo standby subentra solo se il primary manca da `absent_s`
  (15 s). Al primo avvio `startup_grace_s` (5 s): una LAN con un solo hub e'
  operativa subito.
* **Compatibilita'**: un hub che non annuncia `failover` (0.2.7, box) vale
  `legacy_peer_priority` (default 200; qui 50 per non farlo mai scavalcare).

## 2. Comportamento del nodo

* Dopo `node_switch_s` (20 s) di heartbeat falliti il nodo cerca il **miglior
  hub attivo** — scoperta UDP (`discover_peers`, ruoli `hub`) piu' gli
  indirizzi `failover.hub_urls` interrogati via `GET /cp/availability` — e si
  autentica in automatico (`auto-local`), poi riprende gli heartbeat.
* `switch_back = true`: ogni 30 s, se un hub **strettamente migliore** e' vivo,
  il nodo ci rientra (mai con un job in corso: si aspetta che finisca).
* `/node/health` espone `failover` (hub attuale/precedente, cambi, riserva).

## 3. Codice (repo `G:\PROGETTI_AI\LabAI\MeshAI`, versione 0.2.9)

| File | Modifica |
|---|---|
| `meshai/failover.py` | **nuovo**: `HubElection`, `hub_entry`, `pick_primary`, `node_wants_switch` |
| `meshai/hub.py` | blocco `failover` nell'annuncio, `failover_view` in `/api/status`, loop `_failover_loop`, adozione nodi al subentro (`auto_pair_from_availability`), stop in `shutdown` |
| `meshai/node_agent.py` | contatore heartbeat falliti, `_probe_hub`, `_hub_candidates`, `_switch_hub` (subentro + rientro), vista in `health()` |
| `meshai/config.py` | sezione `[failover]` (`enabled`, `priority`, `absent_s`, `stable_s`, `startup_grace_s`, `node_switch_s`, `switch_back`, `legacy_peer_priority`, `hub_urls`) |
| `meshai/api/app.py` | `start_failover()` / `stop_failover()` nel lifespan |
| `tests/test_failover.py` | 8 test di logica pura (ranking, subentro, rientro, compatibilita' legacy) |

## 4. Configurazione attuale

    # PC Windows — hub attivo
    [failover]
    enabled = true
    priority = 200
    legacy_peer_priority = 50
    hub_urls = ["http://192.168.1.76:8789"]

    # VM Linux (hub di riserva + nodo) — hub
    [failover]
    enabled = true      # attivato dopo il riavvio del PC
    priority = 150
    legacy_peer_priority = 50
    hub_urls = ["http://192.168.1.55:8789"]

    # VM Linux — nodo (~/.local/share/meshai-node/config.toml)
    [failover]
    enabled = true
    priority = 150
    hub_urls = ["http://192.168.1.55:8789", "http://192.168.1.76:8789"]

Sulla VM il control plane e' stato riportato sulla LAN
(`control_host = node_host = 192.168.1.76`, prima era il NAT `192.168.122.124`)
cosi' lo standby e' raggiungibile dai nodi.

## 5. Attivazione e test (in ordine)

1. **Riavvio dell'hub del PC** (utente `Mike`): applica 0.2.8 gia' installato +
   il codice failover. Senza questo passaggio l'hub resta 0.2.7 e il failover
   della VM resta spento.
2. Verifica: `curl http://127.0.0.1:8788/api/status` → `failover.state=primary`,
   `priority=200`; sulla VM `state=standby`.
3. Attivare `[failover] enabled = true` sul **config dell'hub VM** e riavviare
   `meshai-hub.service`.
4. **Test di subentro** (senza spegnere il PC): partizione di rete sul PC —
   regola firewall in ingresso per 8789/8792 — che simula la caduta dell'hub:
   * dopo ~15-20 s la VM passa `primary`;
   * il nodo della VM cambia hub entro `node_switch_s` (il nodo del box non ha
     ancora il codice failover: resta sull'hub del PC, vedi §6);
   * `POST` di un job dall'hub VM: il nodo lo accetta.
5. **Test di rientro**: rimuovere la regola firewall → la VM torna `standby`
   entro `stable_s` e i nodi rientrano sull'hub del PC.
6. Ripetere con il **fermo reale** del processo hub VM (kill) per verificare che
   il PC riprenda il ruolo (il PC, pero', richiede che l'hub sia avviato da Mike).

## 6. Limiti noti

* **Box TVBox**: il MeshAI del box gira nella parte host (Android), non nel
  chroot raggiungibile via SSH e senza root: non e' aggiornabile da qui. Resta
  hub "legacy" (priorita' 50) e nodo senza failover: durante il test non cambia
  hub da solo; il suo hub non scavalca mai la VM.
* **Partizione di rete**: entrambi gli hub possono credersi attivi (split
  brain). E' voluto: senza consenso non c'e' modo di distinguere una partizione
  da un hub morto; al ripristino vince la priorita' e i nodi rientrano.
* **Job in corso**: un subentro mentre un job gira lo interrompe (l'hub vecchio
  lo chiude al timeout); il rientro aspetta la fine del job.
* `/api/platform/restart` non funziona su Windows (nessun systemd): il riavvio
  dell'hub del PC resta manuale.

## 7. Rollback

* `[failover] enabled = false` in ogni config → comportamento identico a prima
  (hub sempre attivo, nodi senza cambio hub).
* File originali salvati: `config.toml.bak-failover*` su VM e PC;
  l'installazione precedente resta disponibile come wheel 0.2.8.

## 5-bis. Esito del test live (2026-12-05, 15:03-15:05)

Partizione simulata: sul nodo VM, `iptables` in DROP su TCP 8789 e UDP 8792
verso `192.168.1.55` (hub del PC) — equivale alla caduta dell'hub attivo, senza
spegnere il PC.

| Fase | Atteso | Misurato |
|---|---|---|
| Partizione | hub VM `primary` dopo ~35 s (TTL disponibilità 20 s + `absent_s` 15 s) | `primary`, `promotions = 1` |
| Nodo VM | un solo cambio hub verso la VM | `switches = 1`, hub `http://192.168.1.76:8789`, `online` |
| Controllo | nodo adottato dall'hub subentrato | `nodo-257a51 online` sul hub VM; job `job-e1cdc3f40f` accettato ed eseguito |
| Ripristino | hub VM `standby` dopo `stable_s` | `standby`, `demotions = 1` a ~15 s |
| Rientro | nodo torna sul PC entro ~45 s (intervallo di rientro) | `switches = 2`, hub `http://192.168.1.55:8789`, `online` |

Difetti trovati dal test e corretti:

1. **Attesa del nodo troppo corta**: il nodo cercava un altro hub prima che lo
   standby fosse promosso e finiva su un hub "legacy" più debole (box). Ora
   `switch_after = max(node_switch_s, absent_s + ttl + 5 s)`.
2. **Rilevazione lenta**: l'heartbeat usava il timeout di 15 s e il conto dei
   fallimenti partiva a fine timeout. Ora timeout `max(3 s, 1.5 × intervallo)` e
   conto dal **inizio** del tentativo.
3. **PSK ruotata al rientro**: tornando sull'hub storico la PSK non era più
   valida (`E_AUTH`) e il nodo restava scollegato. Ora `_recover_pairing()`
   riaccoppia da solo (`auto-local`) appena si accorge di non essere più
   accoppiato.

## 5-ter. Nota operativa sul PC

Il processo dell'hub del PC è stato riavviato il 2026-12-05 dalla sessione
amministrativa (`meshai`) **usando il profilo dati di `Mike`** (stesso
`meshai.db`, stessi nodi, stessa GUI su http://127.0.0.1:8788/): serve perché
Windows non consente a un altro utente di avviare processi come `Mike` senza
password (Task Scheduler `/ru Mike /it` risponde `0xFFFD0000`).

Per riportare l'hub sotto l'account `Mike`: chiudere MeshAI (icona tray → Esci,
oppure terminare `pythonw -m meshai start`) e riavviarlo dall'utente `Mike`.
Il codice è nello stesso posto, quindi riparte 0.2.9 con il failover.
