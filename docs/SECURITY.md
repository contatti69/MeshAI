# Sicurezza — versione estesa

Questo documento approfondisce il modello di fiducia, le proprietà del pairing e
il rischio residuo del data plane. La sintesi operativa e le modalità di
segnalazione sono in [`../SECURITY.md`](../SECURITY.md).

**Ambito**: Parte I — Core LAN, modalità `lan` (default). La federazione
(Parte II) non è implementata e non è descritta qui come funzionalità attiva.
**Stato**: aggiornato allo stato reale. La **Parte I è completa lato codice e
test**: pairing (`pairing.py`: **auto-auth locale**, codice effimero per il
remoto, PSK, SAS, approvazione, revoca; `localnet.py`: scelta locale/remoto),
cifratura delle PSK a riposo (`secrets.py`, Fernet), percorsi con scritture
atomiche, codici di errore, server HTTP di hub e nodo, API `/v1` e `/api`, data
plane orchestrato e **21 test di sicurezza verdi**. **Non** sono stati eseguiti:
spike M2, `rpc-server` con binari reali, TLS, revisione indipendente. Restano
aperti i punti elencati al §7.

---

## 1. Modello di fiducia, in chiaro

| Attore / contesto | Fiducia | Conseguenza |
|---|---|---|
| Utente del PC | piena | può avviare/fermare tutto, leggere DB e log, cancellare i dati |
| Hub | piena (è il coordinatore) | vede metadati dei job e detiene le misure |
| Nodo accoppiato **e approvato** | alta | riceve stage, esegue calcolo, riporta misure |
| Nodo MeshAI sulla stessa /24 dell'hub (auto-auth) | alta, per scelta RT6 | viene autenticato senza codice all'avvio; si disattiva con `pairing.auto_local = false` |
| Nodo **pending** | nessuna | non riceve lavoro; solo handshake |
| Altri host della LAN | nessuna | collegamento solo con codice a 8 cifre + approvazione |
| Internet | nessuna | in modalità `lan` l'app non apre porte e non contatta servizi |
| Rete locale | **semi-fidata** | può essere sniffata: il data plane è in chiaro (rischio residuo §4) |

Assunzioni esplicite:

1. la LAN è sotto il controllo dell'utente (casa, studio, ufficio controllato) o
   protetta da VPN;
2. il PC dell'utente non è compromesso (un host compromesso può leggere la PSK e
   i prompt: fuori perimetro);
3. i modelli e gli engine pack provengono dalle fonti dichiarate e sono
   verificati con `sha256`;
4. l'utente ha titolo per usare l'hardware su cui installa MeshAI;
5. la LAN è considerata **fidata** (RT6): l'auto-auth accetta i nodi MeshAI della
   stessa /24 senza codice. Chi non si fida della rete usa
   `control_host = "loopback"` o disattiva `pairing.auto_local`.

## 2. Superficie di attacco

| Superficie | Porta | Stato default | Protezione |
|---|---|---|---|
| GUI/API hub | 8788 | loopback | non esposta in LAN; nessun CDN, nessuna risorsa esterna |
| Control plane | 8789 | loopback; LAN solo in `lan` | PSK per coppia, approvazione, rate limit |
| HTTP nodo | 8790 | interfaccia privata | PSK, solo verbi del protocollo |
| Data plane RPC | 50052–50099 | interfaccia privata | nessuna auth nativa → rischio residuo §4 |
| Portale federazione | 8791 | **spento** | Parte II non implementata |

Non esiste alcun servizio in ascolto su Internet in modalità `lan`. Nessun
UPnP, nessun port forwarding automatico, nessun relay cloud.

## 3. Pairing: proprietà e limiti

Meccanismo implementato (spec §8.1) e coperto da test di unità, integrazione e
sicurezza:

- codice effimero di **8 cifre** (spazio 10⁸), TTL **300 s**, monouso;
- invio di `hello` con codice + nonce; risposta `paired` con PSK di 32 byte;
- **limite ai tentativi** per codice e per nodo (`E_PAIR_ATTEMPTS`, 429, attesa
  5 minuti), così un brute force online non è praticabile entro il TTL;
- **approvazione esplicita** dell'hub: un nodo `pending` non riceve job;
- **SAS** mostrata su entrambi i lati per una conferma umana (difesa contro un
  hub contraffatto sulla LAN);
- revoca immediata con invalidazione della PSK;
- nel DB i codici sono solo come `code_hash` (`pair_codes`), mai in chiaro.

**Autenticazione automatica locale (0.2.5).** Un nodo MeshAI che parte senza
codice viene autenticato subito se il collegamento arriva da loopback, dalla
stessa /24 dell'hub o da una rete in `pairing.extra_local_cidrs`: riceve una PSK
propria, è registrato `online` e approvato, ed è revocabile come gli altri. Il
codice resta **solo** per il remoto (Internet/VPN/altra LAN), dove servono
impronta, SAS e approvazione. La revoca è definitiva per l'auto-auth: un nodo
revocato non torna online da solo (`E_PAIR_REVOKED`), un nuovo codice lo riporta
in `pending` e richiede una nuova approvazione. L'auto-auth si disattiva con
`pairing.auto_local = false` (il codice torna necessario ovunque).

Cosa il pairing **non** fa:

- non autentica l'utente (non ci sono account, per scelta: RT1);
- non protegge da un attaccante che vede la LAN **dopo** il pairing: la PSK
  viaggia in chiaro se TLS è spento, quindi chi sniffa può riusarla finché non
  viene revocata;
- non impedisce a un nodo già approvato di comportarsi male (es. riportare
  metriche false): le verifiche di integrità dei risultati appartengono alla
  federazione, non alla LAN.

Mitigazioni raccomandate per l'utente: approvare solo nodi che si stanno
guardando fisicamente, revocare i nodi che non si usano più, non accoppiare PC
su reti condivise (bar, hotel, coworking).

## 4. Rischio residuo accettato: RPC in chiaro

`llama.cpp rpc-server` non ha autenticazione e trasmette attivazioni in chiaro.
Non viene reimplementato (RT: non riscrivere il data plane): viene **isolato e
dichiarato**.

| Domanda | Risposta |
|---|---|
| Cosa può vedere chi sniffa? | il traffico di attivazioni del modello e, indirettamente, informazione sul prompt; i token generati viaggiano tra nodi e hub |
| Quando è ammesso? | solo in modalità `lan`, su rete privata fidata, con bind sull'interfaccia privata, firewall attivo e avviso in UI al primo avvio |
| Fuori dalla LAN fidata? | tunnel obbligatorio (`rpc_transport = "tunnel"`, `require_tunnel_off_lan = true` di default) con WireGuard, SSH o stunnel |
| È raggiungibile da Internet? | **no**, per progetto: nessun port forwarding automatico, nessun relay; la federazione non inoltra RPC |
| Come si accorge l'utente di una configurazione incoerente? | il piano è rifiutato con `E_RPC_POLICY` (409): le due parti devono dichiarare la stessa politica |
| Esiste una cifratura end-to-end del data plane? | **no**, in questa versione. È un limite dichiarato, non un bug nascosto |

Raccomandazione: usare un tunnel anche in casa se il Wi-Fi è condiviso o se alla
rete sono collegati dispositivi non propri (IoT, ospiti, vicini).

## 5. Minacce, mitigazioni e stato

| # | Minaccia | Mitigazione implementata | Codice/errore | Stato |
|---|---|---|---|---|
| 1 | Nodo non autorizzato in LAN | auto-auth **solo** da loopback/LAN (RT6); dal remoto codice effimero + PSK + approvazione + try limit + scadenza + SAS | `E_PAIR_LOCAL_ONLY`, `E_PAIR_CODE_REQUIRED`, `E_PAIR_INVALID`, `E_PAIR_EXPIRED`, `E_PAIR_ATTEMPTS`, `E_NODE_NOT_APPROVED` | **fatto e testato** (M1 + 0.2.5) |
| 2 | Sniffing/alterazione del control plane | PSK su ogni richiesta con confronto a tempo costante; **HMAC non implementato**; TLS opzionale in v1 | `E_AUTH` | **parziale** (M1; TLS/M9) |
| 3 | `rpc-server` senza auth | bind privato, firewall, avviso UI, tunnel fuori LAN, policy dichiarata | `E_RPC_POLICY` | **codice pronto, non eseguito con binari reali** (M2/M4) |
| 4 | Prompt/PII che finiscono sui nodi | i nodi non loggano prompt; log solo metriche; privacy del job `local`/`lan`/`any` | — | **fatto e testato** (M4/M5) |
| 5 | Segreti nei log/file | redazione, file `0600`, PSK mai in configurazione né nei log, Fernet nel DB | — | **fatto e testato** (M1) |
| 6 | Abuso di risorse | sovranità del nodo; **quote/slot/preemption non applicati**, rate limit non implementato | `E_QUOTA`, `E_SOVEREIGNTY` | **parziale** (M5/M9) |
| 7 | Processi/porte orfani | lease TTL, riconciliazione, cleanup dei soli PID tracciati | `E_TIMEOUT` | **fatto e testato** (M5) |
| 8 | Supply chain (binari) | engine pack con `sha256` verificato prima dell'esecuzione | `E_CHECKSUM_MISMATCH`, `E_CHECKSUM_UNAVAILABLE`, `E_BUILD_MISMATCH` | **fatto e testato** lato pack (M3/M8) |
| 9 | Modello dannoso o licenza violata | licenza mostrata e accettata prima del download, fonti ufficiali, nessun eseguibile extra | — | **fatto e testato** (M3) |
| 10 | Porta occupata / servizio su porta sbagliata | nessun avvio silenzioso, bind esplicito, `E_PORT_IN_USE` | `E_PORT_IN_USE` | **fatto e testato** (M0) |
| 11 | Path traversal nei nomi dei modelli | validazione dei nomi e confinamento nella cartella modelli | `E_VALIDATION` | **fatto e testato** (M3) |
| 12 | Payload enorme / JSON malevolo | JSON malformato rifiutato; **limite di dimensione non implementato** | `E_VALIDATION` | **parziale** (M1) |
| 13 | Revoca durante un job | revoca e heartbeat testati; revoca a job attivo non provata end-to-end | `E_NODE_LOST`, `E_JOB_STATE` | **parziale** (M5) |
| 14 | Nodo revocato che si riautentica da solo | l'auto-auth rifiuta i revocati (`E_PAIR_REVOKED`, evento `node_auto_pair_denied`); il nuovo codice richiede approvazione; il nodo dimentica la PSK revocata | `E_PAIR_REVOKED` | **fatto e testato** (0.2.5) |

## 6. Privacy

- **Nessuna telemetria, nessun analytics, nessun crash report automatico**
  (RT1). L'app non contatta servizi al primo avvio; il download dei modelli
  avviene solo su azione esplicita e con consenso alla licenza.
- **Nessun dato personale raccolto**: niente account, niente email obbligatoria,
  niente identificatori di dispositivo inviati altrove. `install_id` è locale,
  casuale, e serve solo al DB dell'utente.
- **Traccia locale (RT7)**: eventi, job, misure e report stanno nel DB SQLite
  dell'utente; sono esportabili e cancellabili («cancella i miei dati» = DB +
  log + config, con conferma).
- **Log**: JSON lines con `job_id`, `node_id`, `component`; redazione di token,
  PSK, email e percorsi con nome utente; rotazione per dimensione/giorni.
- **Prompt**: non vengono salvati nei log; i nodi ricevono solo ciò che serve al
  calcolo e riportano solo metriche.
- **Report esportabili**: nessun dato personale; percorsi redatti.

## 7. Test di sicurezza: stato reale (spec §13.4)

I **21 test** di `tests/security/test_security.py` sono verdi. Rispetto alla
lista della specifica:

1. pairing con codice errato, scaduto, troppi tentativi — **coperto**;
2. token assente/errato su control plane e `/v1` — **coperto** sul nodo e su
   `/cp`; l'API key locale di `/v1` è testata, l'assenza di token su `/v1`
   aperto è per progetto;
3. GUI mai su interfaccia non loopback; control plane non raggiungibile da
   Internet — **coperto** per config/bind; la verifica di esposizione reale su
   Internet non è automatizzabile qui;
4. payload enorme rifiutato e JSON malformato — **parziale**: JSON malformato
   coperto, limite di dimensione non implementato;
5. path traversal nei nomi/percorsi dei modelli — **coperto**;
6. revoca del nodo durante un job — **parziale**: revoca e heartbeat coperti,
   revoca a job attivo non provata end-to-end;
7. `rpc-server` in ascolto solo sull'interfaccia prevista — **non coperto**:
   richiede binari reali;
8. assenza di segreti nei log — **coperto** (redazione);
9. config con bind pubblico rifiutata — **coperto**;
10. `E_FEDERATION_DISABLED` — **coperto**;
11. auto-auth locale accettata, auto-auth remota rifiutata (`E_PAIR_LOCAL_ONLY`),
    auto-auth disattivabile (`E_PAIR_CODE_REQUIRED`), revoca non aggirabile
    (`E_PAIR_REVOKED`) e nodo che dimentica la PSK revocata — **coperto**.

I punti 4, 6, 7 restano aperti. Finché non sono chiusi e non c'è una revisione
indipendente, la versione non è «hardened».

## 8. Hardening previsto (v1)

- TLS opzionale sul control plane (certificato self-signed generato localmente).
- Rotazione della PSK senza rifare il pairing manuale.
- Verifica firma dei pacchetti di release (oltre al `sha256`).
- Limiti di risorsa per processo del motore (CPU/RAM) dove il sistema lo
  consente.
- Redazione automatica nei report esportati prima del salvataggio.
- Audit log immutabile delle azioni amministrative (approvazione/revoca).

## 9. Divulgazione responsabile

Segnala in privato al maintainer (vedi [`../SECURITY.md`](../SECURITY.md) §5).
Includi versione, OS, modalità, passi di riproduzione e impatto; non includere
PSK reali, prompt con dati personali o modelli. Non esiste bug bounty (RT3) e
non c'è alcun servizio cloud coinvolto nella segnalazione.
