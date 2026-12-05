# Installazione su macOS

**Sistemi**: macOS 13 (Ventura) o superiore · **Architetture**: arm64 (Apple
Silicon) e Intel (best effort) · **Versione**: 0.4.0 · **Python richiesto**: 3.11+
(solo per i sorgenti e la wheel; l'eseguibile unico non richiede Python)

> **Stato**: installazione **dai sorgenti** descritta per macOS; l'ambiente di
> verifica dei test è Windows. `meshai` e `python -m meshai` **funzionano**.
> `.dmg`/`.app` sono script e template in `packaging/macos/`, ma **nessuna build
> è stata prodotta o notarizzata** qui. La variante manuale (`*-standalone`) è
> costruita da `scripts/build_all.sh` ed è verificata solo su Windows. Nessuna
> cella Metal è confermata.
> Stato aggiornato: [`../README.md`](../README.md).

---

## 1. Prerequisiti

| Voce | Richiesto |
|---|---|
| macOS | 13 Ventura o superiore |
| Python | 3.11+ (Python di sistema **non** basta: installa una versione recente) |
| Spazio libero | ≥ 10 GB in `~/MeshAI/models` |
| Rete | LAN, Ethernet o Wi-Fi stabile |
| Permessi | «Accesso alla rete locale» (dialogo di sistema) |

Python consigliato:

```bash
# Homebrew
brew install python@3.12

# oppure pyenv
brew install pyenv && pyenv install 3.12.4
```

Verifica:

```bash
python3 --version   # deve essere >= 3.11
```

Su Apple Silicon **non** usare Python x86 sotto Rosetta per il nodo: mescola
architetture e peggiora prestazioni e diagnostica. Il pacchetto distribuito sarà
arm64 nativo.

## 2. Installazione dai sorgenti (consigliata in questa fase)

```bash
cd /path/to/MeshAI
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Verifica (funziona già oggi):

```bash
python -m meshai version
python -c "import meshai; print(meshai.__version__, meshai.PROTOCOL_VERSION)"
python -c "from meshai.errors import all_error_codes; print(len(list(all_error_codes())))"
```

Suite di test (dalla radice del repo, venv attivo):

```bash
.venv/bin/python -m pytest tests -q     # ambiente di verifica: Windows
```

Primo avvio:

```bash
meshai start
# oppure senza launcher installato:
python -m meshai start
```

Il browser si apre su `http://127.0.0.1:8788/` (opzioni `--port`, `--no-browser`,
`--home <cartella>`). La GUI resta su loopback: non è raggiungibile dagli altri
Mac.

Nodo su un secondo Mac:

```bash
meshai node --hub http://192.168.1.10:8789
# oppure
meshai pair --code 12345678 --hub http://192.168.1.10:8789 && meshai node
```

All'avvio l'hub scarica, verifica con `sha256` e attiva da solo l'engine pack
pinnato per macOS. Senza pack il motore è **non disponibile**
(`source="missing-pack"`) e i job falliscono con `E_BACKEND_UNAVAILABLE`: non ci
sono risposte simulate né un modello demo.

## 3. Installazione dal pacchetto (template presenti, nessuna build eseguita)

| Artefatto | Note |
|---|---|
| `MeshAI-0.4.0-macos-arm64-standalone` | **variante manuale**: un solo eseguibile con tutto incluso (Python, dipendenze, GUI), nessuna installazione |
| `MeshAI-0.4.0-arm64.dmg` | contiene `MeshAI.app` (launcher che apre il browser) |
| `MeshAI.app` | minima 13; WebView nativa in v1, browser di sistema nel MVP |

Lo script `packaging/macos/build_dmg.sh` e i template (`Info.plist`,
`entitlements.plist`, `net.meshai.node.plist`) esistono, ma **nessun pacchetto è
stato prodotto** e **non c'è notarizzazione**: la firma è prevista per v1.
L'eseguibile unico è prodotto da `bash scripts/build_all.sh` (spec
`packaging/pyinstaller/portable.spec`); in questo ambiente la build è stata
verificata solo su Windows.

## 4. Gatekeeper e permessi (leggere prima di aprire l'app)

Una build **non firmata** viene bloccata da Gatekeeper («impossibile aprire
perché proviene da uno sviluppatore non identificato»). Le opzioni legittime:

1. **build locale dai sorgenti** (consigliata in questa fase);
2. tasto destro sull'app → **Apri** → conferma (una volta sola);
3. per una build di **sviluppo** scaricata, rimuovere l'attributo di quarantena:

```bash
xattr -d com.apple.quarantine /Applications/MeshAI.app
```

Attenzione: il comando 3 va usato **solo** su build che hai compilato o di cui
hai verificato lo `sha256`. Non disattivare Gatekeeper a livello di sistema e non
usare `spctl --master-disable`.

Altri permessi:

- **Accesso alla rete locale**: al primo avvio macOS chiede se l'app può
  accettare connessioni in ingresso. Accetta solo se hai scelto di usare la
  modalità LAN; altrimenti rifiuta e resta su single-node.
- **Full Disk Access**: non necessario.
- **Keychain**: **non usato**. Le PSK sono cifrate con Fernet nel DB e la chiave
  locale sta in `<data_dir>/secret.key` con permessi `0600`; nessun segreto è in
  chiaro nella config o nei log.

## 5. Percorsi

| Dato | Percorso |
|---|---|
| Config | `~/Library/Application Support/MeshAI/config.toml` |
| Dati, DB, segreti | `~/Library/Application Support/MeshAI/` |
| Modelli | `~/MeshAI/models` (configurabile) |
| Log | `~/Library/Logs/MeshAI/` |
| Cache | `~/Library/Caches/MeshAI/` |
| Report | `~/Library/Application Support/MeshAI/reports/` |
| Engine pack | `~/Library/Application Support/MeshAI/engine/<build>/` |

Override:

```bash
export MESHAI_HOME="$HOME/meshai-demo"
export MESHAI_MODELS="$HOME/Modelli/meshai"
export MESHAI_CONFIG="$HOME/.config/meshai/config.toml"
```

## 6. Firewall

Il firewall di macOS (Impostazioni → Rete → Firewall) può chiedere se consentire
connessioni in ingresso per Python o per MeshAI: consenti **solo** su reti
private/fidate. Non esiste un comando supportato per aggiungere regole MeshAI
automaticamente: l'app mostra istruzioni e non tocca il firewall.

Se usi Little Snitch o simili: consentire le connessioni in ingresso su 8789 e
50052–50099 solo verso la subnet locale; la porta 8788 deve restare locale.

## 7. Servizio di sistema (comando implementato, non verificato qui)

`launchd` con `~/Library/LaunchAgents/net.meshai.<ruolo>.plist`.

```bash
meshai service install --role node
launchctl list | grep meshai
meshai service uninstall
```

Regole: log su file, stop pulito, nessun doppio avvio (lock/PID),
disinstallazione che rimuove il plist ma non i dati. Il plist è generato dal
codice; l'installazione reale del servizio non è stata provata in questo
ambiente.

## 8. GPU

| Caso | Supporto previsto |
|---|---|
| Apple Silicon (M1–M4) | **Metal**, abilitato solo se la spike lo conferma (⚠️ non confermato) |
| GPU AMD/Intel su Intel Mac | Metal via llama.cpp, best effort |
| Solo CPU | sì, sempre disponibile |

**Metal non è verificato**: la spike M2 non è stata eseguita. Fino a conferma,
considera il Mac come nodo **CPU**: partecipa a PP come stage CPU o esegue
single-node. Non aspettarti prestazioni GPU su questa versione.

## 9. Limitazioni note su macOS

- Firma e notarizzazione assenti: Gatekeeper blocca la build distribuita finché
  non viene firmata (v1).
- «Accesso alla rete locale»: se lo neghi, il nodo non è raggiungibile in LAN.
- Rosetta: solo per binari x86 di terze parti; distribuire arm64 nativo.
- Tray: **non implementato** (c'è solo il flag `app.tray`); si usa la GUI nel
  browser.
- Nessuna installazione o aggiornamento silenzioso.

## 10. Disinstallazione

**Dagli installer** (quando saranno prodotti): trascina `MeshAI.app` nel Cestino,
dopo `meshai service uninstall`. I dati restano: rimuovi
`~/Library/Application Support/MeshAI`, `~/Library/Logs/MeshAI`,
`~/Library/Caches/MeshAI`, `~/MeshAI/models` solo se lo vuoi.

Dai sorgenti: `deactivate` ed elimina `.venv/`.

## 11. Problemi comuni

| Sintomo | Causa probabile | Rimedio |
|---|---|---|
| «sviluppatore non identificato» | build non firmata | build locale, tasto destro → Apri, o `xattr -d` (solo build verificata) |
| `meshai: comando non trovato` | venv non attivo | `source .venv/bin/activate` |
| `E_NODE_OFFLINE` da `meshai diag` | hub non attivo | avvia `meshai start` e riprova |
| Nodo non raggiungibile | permesso «rete locale» negato | Impostazioni → Privacy → Accesso rete locale |
| `E_AUTH` | pairing incompleto | rifai `meshai pair` |
| CPU al 100% con risposta lenta | Metal non attivo / modello troppo grande | usa un modello più piccolo, riduci ctx, o distribuisci su un nodo GPU |
| `E_PORT_IN_USE` | porta occupata | `lsof -iTCP:8788 -sTCP:LISTEN` |
| `E_VRAM_INSUFFICIENT` | memoria unificata insufficiente | riduci ctx/layer o single-node |
| Venv con Python sbagliato | `python3` è la versione di sistema | `brew install python@3.12` e ricrea il venv |
| «LLAMA.CPP DA INSTALLARE» o `E_BACKEND_UNAVAILABLE` | nessun engine pack installato o download non riuscito | lascia completare l'installazione automatica all'avvio, oppure premi *Installa motore* in Home (sha256 verificato) |

Log: `~/Library/Logs/MeshAI/`. Diagnosi: `meshai diag`.

## Avvio automatico e icona sul desktop

```bash
meshai install     # avvio automatico all'accesso + icona sul desktop
meshai install --start
meshai uninstall
```

Su Windows crea il task `MeshAI-hub` (o, se `schtasks` è bloccato dai criteri,
una scorciatoia nella cartella Startup) e un'icona `.lnk` sul desktop con icona
generata dall'app; MeshAI parte senza console. L'installer Windows seleziona di
default entrambe le voci. Su Linux/macOS crea `meshai.desktop` / `MeshAI.command`.
La release corrente (`0.2.5`) include `meshai release publish|list|unpublish` e
`meshai update status|apply` per gli aggiornamenti automatici dei nodi in LAN.

