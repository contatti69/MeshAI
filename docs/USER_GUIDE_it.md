# Guida utente MeshAI (italiano)

**Versione**: 0.2.5 · **Lingua**: italiano (inglese: [`USER_GUIDE_en.md`](USER_GUIDE_en.md))

> ✅ **Stato reale.** La **Parte I — Core LAN** è completa lato codice e test:
> hub, API, control plane, agente nodo, CLI, GUI con 10 pagine e **248 test
> verdi**. Puoi avviare MeshAI dai sorgenti, accoppiare un secondo PC, creare un
> job e usare la chat.
>
> ⚠️ **Cosa non è ancora verificato.** La **matrice T1–T6 su due macchine** non è
> stata eseguita: l'inferenza reale è stata verificata **in single-node** su questa
> macchina (llama.cpp con engine pack verificato e un GGUF vero: 48 tok/s
> misurati), il pipeline parallel tra due PC no. Il motore è **solo llama.cpp**:
> senza un **engine pack** installato il motore risulta **non disponibile**
> (`source="missing-pack"`), i job falliscono con `E_BACKEND_UNAVAILABLE` e la
> Home/Diagnosi spiegano il rimedio — **non esistono risposte simulate né un
> modello demo**. La federazione (Parte II) non è implementata.
> Stato aggiornato: [`../README.md`](../README.md) → «Stato reale del progetto».

---

## 1. Che cos'è MeshAI

MeshAI unisce i computer della tua rete locale in un'unica AI:

- un PC fa da **hub** e mostra una pagina web locale (`http://127.0.0.1:8788/`);
- gli altri PC si collegano come **nodi** e mettono a disposizione CPU, RAM e GPU;
- un modello GGUF troppo grande per una sola macchina può essere diviso tra i
  nodi (pipeline parallel), oppure girare su un solo PC (single) quando ci sta;
- tu usi la chat o l'API come se il modello fosse su un solo computer.

Non servono account, abbonamenti o servizi cloud. Dopo il download dei modelli
MeshAI funziona anche senza Internet.

## 2. Requisiti

| Voce | Minimo | Consigliato |
|---|---|---|
| Sistema | Windows 10/11, Linux x64, macOS 13+ | Windows 11, Linux recente, macOS su Apple Silicon |
| Python (dai sorgenti) | 3.11 | 3.13.2 (ambiente di verifica della suite) |
| RAM | 8 GB | 16 GB o più |
| Disco libero | 10 GB | 50 GB+ (i modelli GGUF sono grandi) |
| Rete | LAN con cavo o Wi-Fi stabile | cavo Ethernet 1 GbE tra hub e nodi |

Requisiti di rete per il distribuito: pipeline parallel richiede ~1 GbE e RTT
< 10 ms in LAN. Con Wi-Fi lento il distribuito può essere **più lento** del
single: l'app te lo dice con una misura, non con una promessa.

## 3. Installazione

I comandi completi per sistema sono in:

- [INSTALL_WINDOWS.md](INSTALL_WINDOWS.md)
- [INSTALL_LINUX.md](INSTALL_LINUX.md)
- [INSTALL_MACOS.md](INSTALL_MACOS.md)

Oggi l'unica installazione verificata è **dai sorgenti**:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

```bash
# Linux / macOS
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Gli installer per i tre sistemi sono previsti e impacchettati come script
(`packaging/`), ma **nessuna build è stata prodotta o firmata** in questo
ambiente.

## 4. Primo avvio

1. avvia MeshAI:

   ```powershell
   meshai start
   # oppure dai sorgenti, senza installare il comando:
   python -m meshai start
   ```

2. si apre il browser su `http://127.0.0.1:8788/`;
3. la Home mostra: stato dell'hub, **stato del motore** (riquadro verde
   «llama.cpp <build> attivo», oppure «Motore llama.cpp non installato» con il
   pulsante *Installa motore*), **«Autenticazione automatica attiva»** (i nodi
   dello stesso PC o della LAN si collegano da soli, senza codice), l'eventuale
   **codice di accoppiamento di 8 cifre** con QR **solo per i collegamenti
   remoti**, e i 4 passi del flusso guidato: *Collega i tuoi computer → Scegli un
   modello → Chatta → Diagnosi*.

In alto, su ogni pagina, il badge del motore dice a colpo d'occhio lo stato:
`LLAMA.CPP · <build>` (attivo), `LLAMA.CPP DA INSTALLARE` (pack assente) o
`LLAMA.CPP INSTALLAZIONE <n>%` (download in corso). Anche `meshai start` stampa
la riga del motore all'avvio, e l'hub la scrive nel log.

Opzioni utili: `--port 8788`, `--no-browser`, `--home <cartella>`.
La GUI ascolta **solo** su `127.0.0.1`: non è raggiungibile dagli altri PC e non
va esposta in LAN. Per usarla da un altro dispositivo serve una tua VPN o un tuo
reverse proxy.

Esempio di Home con il motore attivo (screenshot in
[`evidence/home_engine_active_2026-12-05.png`](evidence/home_engine_active_2026-12-05.png)):

```text
MeshAI · hub attivo
motore: llama.cpp b12977 attivo
1. Collega i tuoi computer → in locale: autenticazione automatica
                            (codice solo per il remoto)
2. Scegli un modello    → Modelli installati: 1
3. Chatta               → Apri la chat
4. Diagnosi             → Esegui diagnostica
```

## 5. Collegare un secondo computer (automatico in locale)

**Nella stessa LAN (o sullo stesso PC) non serve alcun codice.** Avvia MeshAI sui
due computer e il nodo viene autenticato **automaticamente**, già approvato:

```powershell
# sul secondo PC: nessun codice, nessun indirizzo da ricordare
meshai node
# → autenticazione automatica riuscita: nodo <id> su http://192.168.1.10:8789
```

1. l'hub rileva il nodo MeshAI dalla rete di disponibilità (beacon UDP) oppure
   dalla scansione della pagina **Rete**, e gli consegna subito la PSK;
2. il nodo compare nella pagina **Nodi** come **online e approvato**, con OS, GPU,
   VRAM/RAM, rete misurata e stato. La Home mostra «Autenticazione automatica
   attiva» e il pannello **Collega nodo** elenca i nodi rilevati;
3. se l'hub non è ancora acceso, il nodo continua a cercarlo e si autentica da
   solo appena lo trova (nessun intervento manuale).

Se vuoi vedere la conferma visiva, la **SAS** di 6 cifre è mostrata nella home
del nodo (`/node/health` e pagina del nodo) e il pannello «Collega nodo» con il
pulsante **Collega senza codice** permette di forzare il collegamento.

### Collegamento REMOTO (web, Internet, VPN)

Da fuori rete serve invece il **codice a 8 cifre**: è l'unico caso in cui il
codice viene usato.

1. sull'hub, Home → «Genera codice per un nodo remoto»: compare il codice
   (valido **5 minuti**, monouso) e il QR con l'impronta dell'hub;
2. sull'altro PC avvia il nodo con l'indirizzo dell'hub e il codice:

   ```powershell
   meshai node --hub http://203.0.113.10:8789 --code 12345678
   # oppure: meshai pair --hub http://203.0.113.10:8789 --code 12345678
   ```

3. l'hub mostra il nodo remoto come **in attesa**; controlla che i due PC
   mostrino la stessa **SAS** (6 cifre) e premi **Approva**: finché non approvi,
   il nodo remoto **non riceve lavoro**;
4. approvato, il nodo passa a **online**.

Regole utili:

- approva solo nodi che stai guardando fisicamente o che stai collegando tu;
- **Revoca** toglie l'accesso subito e invalida la chiave del nodo;
- un nodo revocato **non torna online da solo**: serve un nuovo codice e una
  nuova approvazione (`E_PAIR_REVOKED`);
- niente account, niente password: in locale la fiducia è la LAN privata, per il
  remoto il codice effimero + la PSK + la SAS.

Se il codice scade, generane un altro dalla Home. Il flusso locale automatico è
verificato dallo smoke E2E reale; le procedure remote sono coperte dai test di
integrazione e sicurezza (non su due PC fisici).

## 6. Scegliere un modello

1. pagina **Modelli** → catalogo curato oppure **Importa GGUF** per un file già
   scaricato;
2. prima del download vedi **licenza**, dimensione, spazio richiesto e stima di
   memoria per ogni nodo: `entra`, `non entra (manca X GB)` o
   `non dichiarato` (quando i metadati GGUF mancano);
3. il download si può **mettere in pausa** e **riprendere**; alla fine viene
   verificato lo `sha256` e il file corrotto viene rifiutato;
4. i modelli stanno nella cartella indicata in Impostazioni (default per sistema:
   vedi README), con un file `.json` accanto che registra hash, fonte e licenza.

Consiglio pratico: inizia con un modello 3B–8B quantizzato **Q4_K_M**. Un modello
che «non entra» è il caso in cui MeshAI serve davvero: il planner proporrà una
topologia distribuita.

**Attenzione onesta**: senza un **engine pack** verificato (binari
`llama-server`/`rpc-server`) il motore **non è disponibile** (`source="missing-pack"`)
e i job falliscono con `E_BACKEND_UNAVAILABLE`. All'avvio l'hub scarica, verifica
con `sha256` e attiva da solo il pacchetto pinnato per la tua piattaforma: puoi
anche premere *Installa motore* in Home. **Non** esistono risposte simulate né un
modello demo da usare in attesa: puoi scaricare e importare GGUF, ma l'inferenza
reale richiede il motore. I modelli con architetture diverse da `llama` (Qwen,
Gemma, Phi…) usano il prefisso della propria architettura nei metadati GGUF e
vengono riletti all'avvio se importati con una versione precedente: senza questo
il planner rifiutava il job con `E_MODEL_META_MISSING`.

## 7. Chat

1. pagina **Chatta** → scegli il modello → scrivi;
2. la risposta arriva **in streaming**; puoi fermarla con **Stop** e rigenerarla;
3. parametri: system prompt, temperatura, top_p, max token, stop, seed;
4. in alto vedi **su quale topologia** stai girando (single o PP, quanti stage) e
   il pulsante per aprire il dettaglio del job.

La chat usa lo stesso motore dell'API: se la chat risponde, anche `/v1` funziona.
Se il motore non è installato la chat si ferma con `E_BACKEND_UNAVAILABLE` e la
Home/Diagnosi spiegano il rimedio: MeshAI non inventa una risposta.

Da terminale puoi fare la stessa prova (l'id è quello mostrato da
`meshai models list`):

```powershell
meshai chat --model <id-modello> "Spiega in due frasi cos'e' MeshAI." --stream
```

## 8. Job e monitor

Pagina **Job**:

- job attivi e storici con stato (`planned`, `preparing`, `ready`, `running`,
  `stopping`, `stopped`, `completed`, `failed`);
- per ogni stage e nodo: layer assegnati, device, tok/s, TTFT, VRAM/RAM, rete;
- pulsante «perché questa topologia» con i motivi per ogni nodo;
- **degrado** ben visibile se il piano cambia (es. un nodo cade e si passa a
  single-node);
- **Stop** (chiusura ordinata) e **Kill** (forzata): entrambi liberano VRAM,
  processi e porte su tutte le macchine.

Da terminale:

```powershell
meshai jobs list
meshai jobs status <job-id>
meshai jobs stop <job-id>
```

## 9. Misure e confronto

Pagina **Misure**:

- baseline single-node (se il modello entra in una macchina) e misura distribuita;
- `speedup = tok/s distribuito / tok/s baseline`, solo se esiste la baseline;
- export **CSV/JSON**; storico per modello e topologia;
- se la baseline non esiste, la UI scrive **«non confrontabile»** invece di
  inventare un numero;
- i valori non misurabili restano `null` con il motivo.

Con un motore reale e un modello GGUF le misure sono `source=measured`: su questa
macchina, in single-node con Qwen2.5-3B-Instruct Q4_K_M, sono stati misurati
**48 tok/s**. Se il motore non c'è o una misura non è disponibile il valore resta
`null`/assente, mai inventato. Ricorda: nessun guadagno è garantito. Un PP tra due
PC lenti con Wi-Fi può essere più lento del single, e il distribuito non è ancora
stato misurato.

## 10. Diagnosi

Pagina **Diagnosi** con semafori e rimedio copiabile per:

| Controllo | Cosa significa se è rosso | Rimedio tipico |
|---|---|---|
| Porte 8788/8789/8790 | un'altra app occupa la porta | chiudi l'app o cambia porta in Impostazioni |
| Control plane | è su `loopback`: nessun altro PC può accoppiarsi | imposta `control_host = lan` su rete fidata |
| Firewall | il nodo non è raggiungibile in LAN | consenti Python/MeshAI sulla rete privata |
| Accoppiamento | PSK assente o nodo revocato | in locale riavvia il nodo (auto-auth); per il remoto genera un codice e approva |
| Build del motore | `build_id` diverso tra hub e nodi | installa lo stesso engine pack |
| Rete misurata | RTT alto o banda bassa | cavo Ethernet, o usa single-node |
| VRAM/RAM | memoria insufficiente per il modello | riduci ctx o layer sul nodo |
| Processi orfani | residui di un job precedente | ferma i job e riavvia; il lease libera i processi |

Da terminale:

```powershell
meshai diag          # exit code 0 sano, 1 con motivo
meshai diag --json   # output per automazione
```

**Nota**: `meshai diag` interroga l'hub via HTTP su `127.0.0.1:8788`. Se l'hub
non è attivo risponde `E_NODE_OFFLINE`: avvia prima `meshai start`.

## 11. Impostazioni

| Impostazione | Default | Note |
|---|---|---|
| Porta GUI | 8788 | richiede riavvio |
| Cartella modelli | quella di sistema | configurabile |
| Margine VRAM | 0.15 | più margine = più prudente |
| Contesto (ctx) | 8192 | più ctx = più memoria |
| Timeout operazioni | predefinito | alzalo su reti lente |
| Lingua | italiano | inglese completo |
| Avvio all'accesso | spento | servizio di sistema |
| Scoperta mDNS | spenta | opzionale, mai obbligatoria |
| Tunnel RPC obbligatorio fuori LAN | attivo | non disattivare su reti non fidate |

Ogni modifica è validata prima di essere salvata; «Ripristina default» rimette i
valori iniziali e viene creato un backup `config.bak-<data>`.

## 12. Errori comuni e rimedio

Tutti gli errori hanno un **codice stabile** e un rimedio copiabile.

| Codice | Cosa vedi | Cosa fare |
|---|---|---|
| `E_PAIR_INVALID` | «Codice di accoppiamento non valido» | ricontrolla le 8 cifre mostrate dall'hub |
| `E_PAIR_EXPIRED` | «Codice scaduto» | genera un nuovo codice dalla Home |
| `E_PAIR_ATTEMPTS` | «Troppi tentativi» | attendi 5 minuti o riavvia MeshAI sull'hub |
| `E_PAIR_CODE_REQUIRED` | «Per un collegamento remoto serve il codice» | genera un codice dalla Home e usa `meshai pair --code` |
| `E_PAIR_LOCAL_ONLY` | «L'autenticazione automatica è riservata ai locali» | da fuori rete usa il codice |
| `E_PAIR_REVOKED` | «Nodo revocato» | serve un nuovo codice del proprietario e la sua approvazione |
| `E_AUTH` | «Autenticazione del nodo non valida» | rifai il pairing del nodo |
| `E_NODE_NOT_APPROVED` | «Il nodo non è ancora approvato» | approva il nodo dalla pagina Nodi |
| `E_NODE_LOST` | «Nodo non raggiungibile: heartbeat scaduto» | verifica che il nodo sia acceso e sulla stessa rete, poi riavvia il job |
| `E_NODE_OFFLINE` | «hub non raggiungibile» (CLI) | avvia `meshai start` o controlla la porta |
| `E_TIMEOUT` | «Operazione scaduta» | aumenta il timeout in Impostazioni o riprova |
| `E_VRAM_INSUFFICIENT` | «VRAM/RAM insufficiente per lo stage» | riduci ctx o layer sul nodo, oppure usa single-node |
| `E_MODEL_META_MISSING` | «Metadati GGUF mancanti» | reimporta il GGUF o scarica dal catalogo |
| `E_CHECKSUM_MISMATCH` | «Checksum sha256 non corrispondente» | elimina il file parziale e riscarica |
| `E_DISK_SPACE` | «Spazio su disco insufficiente» | libera spazio o cambia cartella modelli |
| `E_BUILD_MISMATCH` | «Build del motore diversa» | installa lo stesso engine pack su tutti i nodi |
| `E_RPC_POLICY` | «Politica del data plane non compatibile» | allinea `rpc_transport` su hub e nodi |
| `E_PORT_IN_USE` | «Porta già in uso» | cambia porta o liberala |
| `E_SOVEREIGNTY` | «Il nodo è chiuso» | chiedi al proprietario di riaprirlo |
| `E_BACKEND_UNAVAILABLE` | «Motore non disponibile» | installa un engine pack dalla Diagnosi |
| `E_QUOTA` | «Quota del nodo esaurita» | la quota non è ancora applicata: è prevista per M9 |
| `E_FEDERATION_DISABLED` | «La federazione è disattivata» | è la Parte II, spenta per progetto: non serve per la LAN |
| `E_NOT_IMPLEMENTED` | «Funzionalità non disponibile in questa versione» | controlla `docs/ROADMAP.md` |
| `E_INTERNAL` | «Errore interno» | apri Impostazioni → Log e riprova; allega il codice |

## 13. Scansione della rete locale

La pagina **Rete** cerca tutti i dispositivi della tua LAN, verifica **se hanno
MeshAI attivo** e misura la latenza di ognuno. La tabella è **ordinata per
velocità decrescente**: la prima riga è la connessione più veloce.

1. Apri **Rete** dal menu: la scansione parte da sola (puoi ripeterla con
   **Scansiona la rete**).
2. Ogni riga mostra IP, nome host (se risolvibile), MAC, latenza misurata con
   TCP verso le porte MeshAI (8789/8790) oppure con `ping` ICMP se l'host non ha
   MeshAI, ruolo (`hub`/`nodo`) e versione di MeshAI; per i nodi già accoppiati
   anche CPU, GPU e RAM dal manifest.
3. Gli host non raggiungibili sono nascosti: il pulsante **Mostra N non
   raggiungibili** li elenca in fondo.
4. Da terminale: `meshai scan`, `meshai scan --all`, `meshai scan --cidr
   192.168.1.0/24 --json`.

La scansione non esce dalla LAN: nessun contatto con Internet, nessuna
telemetria. Se hai più sottoreti (es. Wi-Fi + Ethernet + VPN), per impostazione
predefinita viene scansionata solo quella dell'interfaccia usata per la LAN
principale; le altre si possono indicare con `--cidr`.

## 14. Privacy: cosa esce dal tuo computer

- **Niente**: in modalità `lan` MeshAI non contatta Internet, non invia
  telemetria, non crea account.
- La **scansione della LAN** contatta solo gli indirizzi privati della tua
  rete (porte MeshAI e, dove serve, ping): nessun DNS esterno, nessun
  contatto con Internet.
- I download dei modelli avvengono solo su tua azione, con licenza mostrata.
- DB, log e report restano sul tuo PC ed è possibile esportarli o cancellarli.
- Attenzione dichiarata: i dati del prompt viaggiano **non cifrati** tra i tuoi
  PC durante l'inferenza distribuita. Va bene su una LAN fidata; su Wi-Fi
  condiviso usa un tunnel (Impostazioni → `rpc_transport = tunnel`).
  Dettagli: [`../SECURITY.md`](../SECURITY.md).

## 15. Disinstallazione

**Dai sorgenti**: disattiva il venv ed elimina `.venv/`. I dati utente restano
nei percorsi del README; cancellali solo se lo vuoi.

**Dagli installer** (quando saranno prodotti): il disinstallatore rimuove
programma e servizi ma **non** i dati (DB, log, modelli) senza una tua conferma
esplicita. Per rimuovere tutto: opzione «cancella i miei dati» oppure elimina a
mano le cartelle indicate nel README.

## 16. Dove chiedere aiuto

- Stato del progetto e limitazioni: [`../README.md`](../README.md)
- Test, esiti reali e limiti: [`TESTING.md`](TESTING.md)
- Architettura e porte: [`ARCHITECTURE.md`](ARCHITECTURE.md)

## 17. Rete di disponibilità

La pagina **Rete** mostra anche la sezione **Rete di disponibilità**: ogni
istanza MeshAI annuncia in LAN le proprie risorse (CPU/RAM/GPU, motore, job
attivi, versione) e riceve quelle degli altri peer. Non servono accoppiamenti:
la rete si forma da sola con un beacon UDP sulla porta 8792 (intervallo 5 s, i
peer non aggiornati spariscono dopo 20 s). Dopo la scansione, i peer MeshAI
trovati entrano automaticamente nella rete di disponibilità.

- «Peer sulla rete» = istanze sentite in LAN; «Nodi accoppiati» = nodi registrati
  nell'hub, con stato e risorse dal manifest.
- L'hub usa la rete di disponibilità anche per **autenticare da solo** i nodi
  MeshAI della LAN non ancora accoppiati: è il meccanismo dell'autenticazione
  automatica (senza codice); la pagina Home lo dichiara.
- Ogni nodo accoppiato riceve l'aggiornamento delle risorse disponibili e
  raggiungibili nella risposta dell'heartbeat.
- Si spegne con `network.availability = false` in Impostazioni (riavvio
  richiesto). Nessun prompt, nessun segreto: solo hardware e stato.
- La barra superiore mostra sempre il **nome del nodo locale** (es.
  «nodo locale: hub (DESKTOP-…»).

## 18. Aggiornamenti automatici e release in LAN

Quando l'hub pubblica una nuova release o patch, **tutti gli hub collegati in
rete locale la vedono** (annuncio nel beacon di disponibilità) e i **nodi
accoppiati** ricevono l'avviso nell'heartbeat.

1. L'amministratore pubblica la release sull'hub:
   `meshai release publish 0.2.5 --artifact dist\meshai-0.2.5-py3-none-any.whl --channel patch --notes "…"`.
2. La Home mostra «Nuova release X disponibile»; `meshai release list` mostra
   versione, canale, sha256 e stato.
3. Con `updates.mode = stage` (default) ogni nodo **scarica e verifica
   automaticamente** l'artefatto dalla LAN (`sha256` obbligatorio) e lo mette in
   staging; con `updates.mode = install` lo installa e segnala che serve un
   riavvio. `meshai update status` e `meshai update apply` completano a mano.
4. Un artefatto non verificato non viene mai applicato. `meshai release unpublish
   <versione>` ritira una release.
5. Sul PC resta **sempre una copia** della release in
   `%LOCALAPPDATA%\MeshAI\release-copies\<versione>\` e in `latest\`
   (artefatto + `SHA256SUMS.txt` + `release.json`): è il pacchetto da
   reinstallare o ridistribuire in LAN.

## 19. Avvio automatico e icona sul desktop

```bash
meshai install        # avvio automatico all'accesso + icona sul desktop
meshai uninstall      # rimuove avvio e icona (dati e modelli restano)
```

Su Windows l'avvio automatico è un task all'accesso (Task Scheduler) e, se i
criteri aziendali lo bloccano, una scorciatoia nella cartella Startup del
profilo: in entrambi i casi MeshAI parte senza console. L'icona sul desktop
apre l'hub nel browser. L'installer Windows crea icona e avvio automatico
**di default**; su Linux/macOS si crea `.desktop`/`MeshAI.command`.

- Protocollo ed errori: [`PROTOCOL.md`](PROTOCOL.md)
- Sicurezza: [`../SECURITY.md`](../SECURITY.md)
