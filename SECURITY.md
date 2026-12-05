# Sicurezza di MeshAI

**Versione documento**: 0.2.5 · **Ambito**: Parte I — Core LAN
(mode `lan`, hub + nodi nella stessa rete locale)
**Stato**: documento di progetto aggiornato allo stato reale. La **Parte I —
Core LAN è completa lato codice e test**: pairing (**auto-auth locale**, codice
effimero solo per il remoto, PSK, SAS, revoca), cifratura delle PSK a riposo,
controllo dei percorsi, server HTTP di hub e nodo, API, data plane orchestrato e
**21 test di sicurezza verdi**.
**Non** sono stati eseguiti: spike M2, data plane con `rpc-server` reale, TLS,
revisione di sicurezza indipendente. **Nessuna revisione di sicurezza
indipendente è stata eseguita.**

La versione estesa, con dettagli su pairing, PSK e data plane, è in
[`docs/SECURITY.md`](docs/SECURITY.md).

---

## 1. Modello di fiducia

- La **rete locale è semi-fidata**. Tutto passa da pairing e token; l'app non
  ascolta mai su Internet.
- Default: **bind `127.0.0.1`**. La LAN si apre solo con una scelta esplicita
  dell'utente e un avviso; nessun UPnP, nessun port forwarding automatico,
  nessun relay cloud.
- L'**auto-auth locale** considera fidata la LAN privata: chiunque sia nella
  stessa /24 può registrarsi come nodo senza codice. È una scelta di progetto
  (RT6) documentata e reversibile (auto-auth disattivabile, bind loopback, revoca).
- Il **pairing è l'unica porta d'ingresso**: un nodo accoppiato e approvato è
  fidato e può servire inferenza; la revoca è immediata e chiude l'accesso.
- **In locale l'autenticazione è automatica** (loopback o stessa /24 dell'hub,
  RT6): il nodo riceve la PSK senza codice. Il **codice a 8 cifre** serve solo ai
  collegamenti **remoti** (web/Internet/VPN), con impronta, SAS e approvazione.
  Si disattiva con `pairing.auto_local = false`; un nodo revocato non torna
  online da solo (`E_PAIR_REVOKED`).
- Un nodo **pending** (in attesa di approvazione) non riceve lavoro.
- Per nodi fuori dalla LAN fiduciaria si usa una **VPN dell'utente**
  (WireGuard/SSH/stunnel): l'app non fornisce relay.
- La modalità `federation` (Parte II) **non è implementata** e resta spenta di
  default: in modalità `lan` l'app non contatta Internet.

## 2. Minacce e mitigazioni (spec §13.2)

| Minaccia | Mitigazione implementata | Stato |
|---|---|---|
| Nodo non autorizzato in LAN | dal remoto: codice effimero (8 cifre, TTL 300 s) + PSK per coppia, approvazione esplicita, limite tentativi (`E_PAIR_ATTEMPTS`, 429), scadenza (`E_PAIR_EXPIRED`, 410); in locale auto-auth solo da loopback/stessa /24 (`E_PAIR_LOCAL_ONLY`) | **implementato e testato** (unit, integrazione, security) |
| Sniffing/alterazione del control plane | HTTP locale + PSK su ogni richiesta (`Authorization: Bearer`) con confronto a tempo costante; **HMAC sui messaggi non implementato**; TLS opzionale previsto per v1 | **parziale**: PSK sì, riservatezza/HMAC no |
| `rpc-server` senza autenticazione | bind solo sull'interfaccia privata, firewall attivo, pairing, niente Internet; avviso in UI e rischio residuo documentato (sotto) | **orchestrazione pronta, mai eseguita con binari reali** |
| Prompt o dati personali che finiscono sui nodi | i nodi **non loggano prompt**: solo metriche aggregate (`ms`, `tokens`, `vram_peak`); policy privacy del job (`local`/`lan`/`any`) applicata dal planner | **implementato e testato** (planner: privacy `local` esclude i remoti) |
| Segreti nei log o nei file | redazione nei log, PSK mai in chiaro nei log, file segreti `0600`, cifratura Fernet delle PSK | **implementato e testato** (redazione, roundtrip) |
| Abuso di risorse | quote per nodo (VRAM/RAM/minuti), slot massimi, preemption negata di default (`E_QUOTA`, `E_SOVEREIGNTY`); **rate limit non implementato**, `E_RATE_LIMITED` è solo un codice | **parziale**: sovranità sì, quote/rate limit no |
| Processi o porte orfani | lease con TTL, riconciliazione all'avvio, cleanup di soli PID/porte tracciati (mai `pkill` generico) | **implementato e testato** (integrazione + smoke) |
| Supply chain (binari del motore) | engine pack con `sha256` (`E_CHECKSUM_MISMATCH`, `E_CHECKSUM_UNAVAILABLE`), verifica prima dell'esecuzione, release con `SHA256SUMS` previsto, nessun aggiornamento silenzioso | **implementato e testato** lato pack; nessuna build di release |
| Modello dannoso o licenza violata | licenza mostrata e accettata prima del download, fonti ufficiali, nessun eseguibile scaricato oltre ai binari pinned dell'app | **implementato e testato** (licenza obbligatoria) |

## 3. Rischio residuo dichiarato: `rpc-server` in chiaro sulla LAN

Questo rischio è **accettato consapevolmente** per il MVP e deve restare visibile
all'utente.

- `llama.cpp rpc-server` **non ha autenticazione propria** e trasmette le
  attivazioni (e quindi indirettamente il contenuto del prompt) **in chiaro**.
- È ammesso **solo** in modalità `lan`, su rete privata fidata (LAN domestica,
  ufficio controllato o VPN), con bind sull'interfaccia privata e firewall attivo.
- Al primo avvio la UI mostra un avviso inevitabile: *«i dati del prompt
  viaggiano non cifrati tra i tuoi PC; usare solo reti fidate»*.
- Fuori dalla LAN fiduciaria (Wi-Fi pubblico, reti ospiti, azienda non
  controllata, nodi remoti) il **tunnel è obbligatorio**:
  `rpc_transport = "tunnel"` e `require_tunnel_off_lan = true` (default).
  Se hub e nodo dichiarano politiche diverse, il piano è rifiutato con
  `E_RPC_POLICY` (409).
- **Mai** `rpc-server` raggiungibile da Internet. Il data plane non appartiene
  alla federazione e il portale federato non inoltra RPC.
- Raccomandazione: usare un tunnel anche in casa se il Wi-Fi è condiviso o la
  rete non è sotto il proprio controllo.

Conseguenza pratica: chi può sniffare la LAN può leggere il traffico di
inferenza. Non esiste, in questa versione, cifratura end-to-end del data plane.

## 4. Dati personali

**Nessun dato personale viene raccolto da MeshAI.**

- Nessun account, nessuna registrazione, nessuna email obbligatoria.
- Nessuna telemetria, nessun analytics, nessun crash report automatico.
- Il database SQLite, i log e i report restano sul computer dell'utente,
  esportabili e cancellabili (RT7: traccia locale, non raccolta centrally).
- I log non contengono prompt; i report esportabili non contengono dati
  personali e i percorsi con nome utente vanno redatti prima della condivisione.

## 5. Segnalare una vulnerabilità

- **Non** aprire una issue pubblica con i dettagli dello sfruttamento.
- Apri una segnalazione **privata** al maintainer del repository (issue privata
  o canale di sicurezza del repository stesso). Non è richiesto alcun servizio
  cloud di terzi: il progetto è offline-first anche nella gestione dei report.
- Includi: versione (`meshai version`), sistema operativo, modalità (`lan`),
  passi per riprodurre, impatto stimato, eventuale proof of concept.
- **Non** includere: chiavi PSK reali, prompt con dati personali, modelli GGUF,
  log con percorsi contenenti il tuo nome utente.
- Risposta attesa: conferma di ricezione, valutazione, correzione e nota nel
  `CHANGELOG.md`. Non esiste un programma di bug bounty e non vengono offerti
  compensi economici (RT3).

## 6. Versioni supportate

| Versione | Supporto sicurezza |
|---|---|
| 0.1.x (Parte I, Core LAN) | Sì, best effort — nessuna garanzia, nessuna release pubblica |

Non esistono al momento versioni con supporto a lungo termine.

## 7. Test di sicurezza: cosa esiste davvero (spec §13.4)

`tests/security/test_security.py` contiene **21 test verdi**. Copertura reale:

| # | Test richiesto | Stato |
|---|---|---|
| 1 | pairing errato e bloccato dopo N tentativi | **coperto** (`test_cp_codice_errato`, `test_cp_tentativi_limitati`, unit pairing) |
| 2 | token assente o errato → `E_AUTH` (401) | **coperto** (nodo 401, control plane autenticato) |
| 3 | GUI solo loopback | **coperto** (`test_api_hub_solo_loopback`, validatore config) |
| 4 | payload enorme rifiutato | **parziale**: JSON malformato coperto; limite di dimensione non implementato |
| 5 | path traversal nei nomi/percorsi dei modelli | **coperto** (import e slug modello) |
| 6 | revoca del nodo durante un job | **parziale**: revoca e heartbeat coperti; revoca a job attivo non testata end-to-end |
| 7 | `rpc-server` in ascolto solo sull'interfaccia prevista | **non coperto**: richiede binari reali (spike M2) |
| 8 | nessun segreto nei log | **coperto** (redazione in `test_misc.py`) |
| 9 | config con bind pubblico rifiutata | **coperto** (`0.0.0.0` vietato, GUI loopback obbligatoria) |
| 10 | `E_FEDERATION_DISABLED` | **coperto** (`test_federazione_disattivata`) |
| 11 | auto-auth locale accettata / remota rifiutata / disattivabile / revoca non aggirabile | **coperto** (`test_auto_auth_locale_disattivabile`, `test_nodo_rifiuta_auto_pair_da_remoto`, `test_nodo_revocato_non_si_riautentica_in_automatico`, `test_nodo_dimentica_la_psk_quando_revocato`) |

Finché la copertura non è completa (punti 4, 6, 7) e non c'è una revisione
indipendente, **non** si può parlare di versione «hardened».

## 8. Cosa MeshAI non fa (per scelta)

- Non apre porte su Internet in modalità `lan`.
- Non installa regole di firewall automaticamente: mostra istruzioni e chiede
  consenso.
- Non scarica o esegue script remoti; nessun auto-update silenzioso.
- Non espone una shell generica sui nodi: solo i verbi del protocollo.
- Non gestisce denaro, wallet o criptovalute.
