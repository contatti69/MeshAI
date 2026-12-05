# Parte II — Federazione P2P: dichiarata, **non implementata**

**Stato**: **non implementata · spenta di default · nessuna esposizione a
Internet**. Nel repository non esiste `meshai/federation/` né alcuna rotta
`/api/fed/*`. La modalità è prevista dal flag `[federation] enabled = false`
(spec §11.2) e risponde `E_FEDERATION_DISABLED` (403) quando richiesta.

Questo documento è **informativo**: descrive che cosa prevede la Parte II della
specifica (capitoli 18–26) per non confonderla con ciò che esiste. Non è una
guida all'uso, perché non c'è nulla da usare.

---

## 1. Cosa aggiunge la federazione

Oltre alla modalità `lan` (hub + nodi fidati nella stessa rete), la Parte II
aggiunge un **sistema di reclutamento remoto via web**: un *owner* pubblica un
obiettivo, candidati da altre reti installano l'app, superano una prova di
capacità, vengono ammessi e lavorano **peer-to-peer** su quell'obiettivo con
verifica dei risultati e reputazione.

| | Modalità `lan` (Parte I) | Modalità `federation` (Parte II) |
|---|---|---|
| Rete | LAN/VPN fidata | Internet + candidati sconosciuti |
| Fiducia | nodi accoppiati dal proprietario | identità, reputazione, verifiche |
| Modello singolo distribuito | PP/TP in tempo reale | **solo replica-pool**, mai sharding in tempo reale |
| Carico tipico | inferenza interattiva | batch, eval, embedding, replica-pool |
| Coordinamento | hub centralizzato | P2P, con l'owner come bootstrap e verificatore |
| Requisito di rete | 1–10 GbE, RTT basso | Internet basta: il tempo per compito non è interattivo |

## 2. Regole trasversali RT1–RT8 (valgono anche qui)

| # | Regola | Applicazione nella federazione |
|---|---|---|
| **RT1** | Località e privacy | nessuna telemetria, nessun account, nessun dato personale raccolto dal portale |
| **RT2** | Esposizione esplicita e reversibile | attivazione opt-in con avviso su cosa è esposto; spegnimento in un click: porte chiuse, chiavi invalidate, dati intatti |
| **RT3** | Solo crediti interni | nessun denaro, wallet o pagamento reale: solo crediti e reputazione dichiarati |
| **RT4** | Onestà sulla distribuzione | niente sharding in tempo reale su Internet; solo batch o replica-pool; PP/TP restano in LAN fidata |
| **RT5** | Misurare, non dichiarare | compiti/s, latenza, scarti, repliche: misurati e registrati; `null` con motivo se non misurabili |
| **RT6** | Reti fidate | il data plane RPC non entra in federazione; il portale e i relay non inoltrano mai RPC |
| **RT7** | Traccia persistente | ogni evento (claim, risultato, verifica, revoca) firmato e persistito con provenienza |
| **RT8** | Non-regressione | la federazione non modifica la Parte I; a modalità spenta l'app non contatta il web |

## 3. Elementi previsti dalla specifica

- **Portale self-hosted** (porta 8791, solo in `federation`, dietro TLS):
  obiettivo, regole, statistiche pubbliche, pagina «partecipa» con download per
  i 3 OS. Nessun account, nessun analytics.
- **Goal Manifest firmato** (Ed25519): obiettivo, modelli e hash, compiti,
  criteri di verifica, privacy, licenze, scadenza, crediti interni, policy di
  ammissione.
- **Candidatura**: manifest della macchina + prova di capacità + accettazione
  delle regole e delle licenze; ammissione automatica (criteri dichiarati) o
  manuale; revoca immediata con motivo.
- **Rete P2P**: identità Ed25519, messaggi firmati con nonce/timestamp, gossip e
  DHT minima, relay self-hosted cifrato per i peer dietro NAT, leave ordinato.
- **Decomposizione batch**: dataset → task atomici idempotenti, lease con TTL,
  retry su altri peer, aggregazione con provenienza.
- **Verifica**: hash deterministico, ridondanza N-of-M o audit a campione;
  quarantena degli outlier; dispute con evidenze.
- **Reputazione e crediti**: ledger per obiettivo, eventi firmati, ricostruibile
  dal DB; nessun valore monetario.
- **Privacy modes**: `open`, `sharded-private` (ogni peer vede solo il proprio
  shard), `no_store` (solo RAM), cifratura per task, retention dichiarata.
- **Tipi di obiettivo**: `batch`, `replica-pool`, `eval` (`collection` come
  possibile estensione).

## 4. Milestone F0–F6 (dichiarate)

| Milestone | Contenuto |
|---|---|
| **F0** | spike P2P e NAT, bloccante: confronto `py-libp2p` vs `aioquic` + JSON firmato; verifica su 2 macchine LAN + 1 remota; decisione documentata |
| **F1** | Goal Manifest + portale + candidature con prova di capacità e ammissione |
| **F2** | rete P2P: identità, gossip, DHT minima, heartbeat, leave, revoca, relay cifrato, mappa rete |
| **F3** | batch federation MVP: task, lease/claim, verifica, aggregazione, report (3 peer, uno fuori LAN) |
| **F4** | verifica e reputazione: audit, quarantena, dispute, ledger, crediti, ban list |
| **F5** | replica-pool: router, N-of-M, session affinity, latenza misurata |
| **F6** | hardening, legalità, portale HTTPS, soak, `docs/FEDERATION.md`, matrice in `docs/TESTING.md` |

Nessuna di queste è avviata. Non esistono `federation/goal.py`, `portal.py`,
`candidate.py`, `reputation.py`, `p2p/*`, `tasks.py`, `verify.py`.

## 5. Perché non c'è esposizione a Internet oggi

- La modalità `lan` (default) non contatta Internet e non apre porte verso
  l'esterno: nessun UPnP, nessun port forwarding automatico, nessun relay cloud.
- Il portale (8791) è **spento** e non esiste come codice.
- Il data plane RPC **non è mai** federato: il portale e i relay non inoltrano
  RPC, e `rpc-server` non deve essere raggiungibile da Internet.
- La federazione richiede la DoD della Parte I: identità, pairing, DB, API, UI ed
  engine devono essere stabili e testati prima di aggiungere capacità P2P. Oggi
  la Parte I è completa lato codice e test (**248 test verdi**), ma mancano
  spike M2, build di release e matrice cross-OS.

## 6. Cosa servirebbe per iniziare (e cosa non basta)

Servono, in ordine: Parte I rilasciata (build e spike incluse); spike F0 con
esito misurato; scelta dello stack P2P; schema firmato del Goal Manifest;
portale self-hosted con HTTPS; test E2E con 3 peer di cui uno fuori LAN;
documentazione `docs/FEDERATION.md` e matrice aggiornata.

Non basta: aggiungere rotte `/api/fed/*`, un flag `enabled = true`, o un
prototipo di gossip. La federazione introduce un modello di minaccia diverso
(rete aperta: sybil, risultati falsi, freeloading, abuso del portale) e richiede
le relative mitigazioni e test prima di essere dichiarata disponibile.

## 7. Riferimenti

- Specifica di progetto, capitoli 18–26 (federazione), §27.1 (milestone F0–F6),
  §23 (sicurezza, privacy, legalità), §29.1 (rischi).
- [`ROADMAP.md`](ROADMAP.md) — milestone dichiarate.
- [`SECURITY.md`](SECURITY.md) — modello di fiducia della Parte I e rischio
  residuo del data plane.
