# Installazione su Windows

**Sistemi**: Windows 10/11 x64 · **Versione**: 0.4.0 · **Python richiesto**: 3.11+
(solo per l'installazione dai sorgenti e la variante wheel)

> **Stato**: installazione **dai sorgenti verificata** in questo ambiente
> (Windows 10, Python 3.13.2, venv). `meshai` e `python -m meshai` **funzionano**.
> La **variante manuale** (eseguibile unico `MeshAI-0.4.0-windows-x64-standalone.exe`)
> è stata **costruita e verificata** qui: avvio, GUI, `/api/status` e motore
> attivo. L'installer Inno Setup non è stato prodotto né firmato. La suite
> (293 test) gira con `.venv\Scripts\python.exe -m pytest tests -q`. Stato
> aggiornato: [`../README.md`](../README.md).

---

## 1. Prerequisiti

| Voce | Richiesto |
|---|---|
| Windows | 10 (21H2+) o 11, x64 |
| Python | 3.11 o superiore (64 bit) — serve solo per l'installazione dai sorgenti |
| Spazio libero | ≥ 10 GB (i modelli GGUF vanno in `%USERPROFILE%\MeshAI\models`) |
| Rete | rete privata (Ethernet consigliata tra hub e nodi) |
| Permessi | utente normale; **non** serve amministratore per l'uso, solo per una regola di firewall |

Verifica Python:

```powershell
python --version
py -3.12 --version
```

Se `python` non esiste, installa Python da python.org **spuntando «Add
python.exe to PATH»**. In alternativa `winget install Python.Python.3.12`.

> Non serve Node.js, non serve un database server, non serve Visual Studio.

## 2. Installazione dai sorgenti (consigliata in questa fase)

```powershell
cd G:\PROGETTI_AI\LabAI\MeshAI
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Se PowerShell blocca l'attivazione dello script:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

In `cmd.exe` l'attivazione è `.venv\Scripts\activate.bat`.

Verifica dell'installazione:

```powershell
python -m meshai version
python -c "import meshai; print(meshai.__version__, meshai.PROTOCOL_VERSION)"
python -c "from meshai.errors import all_error_codes; print(len(list(all_error_codes())))"
```

Suite di test (dalla radice del repo, con il venv attivo):

```powershell
.venv\Scripts\python.exe -m pytest tests -q     # 293 passed
```

Primo avvio:

```powershell
meshai start
# oppure, senza il launcher installato:
python -m meshai start
```

Si apre il browser su `http://127.0.0.1:8788/`. Opzioni: `--port 8788`,
`--no-browser`, `--home <cartella>`.

Avvio del nodo su un secondo PC:

```powershell
meshai node --hub http://192.168.1.10:8789
# oppure con il codice direttamente:
meshai pair --code 12345678 --hub http://192.168.1.10:8789
meshai node
```

Nota: all'avvio l'hub scarica, verifica con `sha256` ed **attiva da solo** l'engine
pack pinnato per la tua piattaforma (su questa macchina: pack Vulkan `b12977`).
Finché il pack manca il motore è dichiarato **non disponibile**
(`source="missing-pack"`) e i job falliscono con `E_BACKEND_UNAVAILABLE`: non ci
sono risposte simulate né un modello demo da usare in attesa. Lo stato è visibile
in Home (riquadro del motore) e nel badge della barra alta.

## 3. Installazione dal pacchetto

La release esiste in due varianti che convivono: **auto installante** (installer
o wheel applicata dai nodi in LAN) e **manuale** (un solo eseguibile che contiene
tutto).

### 3.1 Variante auto installante

| Artefatto | Uso |
|---|---|
| `MeshAI-0.4.0-setup.exe` (Inno Setup) | installazione classica, voce Start Menu, disinstaller |
| `meshai-0.4.0-py3-none-any.whl` | aggiornamento dei nodi in LAN: la wheel viene pubblicata dall'hub e applicata da sola (`updates.mode`) |

L'installer Inno Setup **non è ancora prodotto né firmato** in questo ambiente.
Finché non c'è firma del codice, SmartScreen può mostrare «Windows ha protetto
il PC»: è la situazione attesa per una build non firmata e va documentata, non
aggirata con istruzioni che disattivano la protezione.

### 3.2 Variante manuale — eseguibile unico (nessun Python richiesto)

Artefatto: **`MeshAI-0.4.0-windows-x64-standalone.exe`** (circa 23 MB). Contiene
interprete Python, dipendenze, GUI e manifest: **non** va installato e **non**
serve Python sul PC.

1. Copia l'eseguibile dove vuoi (per esempio `D:\MeshAI\MeshAI.exe`); non serve
   amministratore.
2. Doppio clic: si apre una finestra console con i log e il browser su
   `http://127.0.0.1:8788/`. Chiudi la finestra console per fermare MeshAI.
3. Per un secondo PC usa **lo stesso eseguibile** con il sottocomando nodo:

```powershell
MeshAI-0.4.0-windows-x64-standalone.exe node --hub http://192.168.1.10:8789
```

4. La CLI è nello stesso file: `... version`, `... diag`, `... models list`,
   `... release list`, `... install` (avvio automatico + icona desktop),
   `... uninstall`.

Note della variante manuale:

- I modelli GGUF e l'engine pack **non** sono nell'eseguibile: si scaricano al
  primo avvio con verifica `sha256` (come per ogni variante).
- Il primo avvio in assoluto può richiedere ~15 s (scansione antivirus del file
  nuovo); gli avvii successivi ~3-4 s perché il file si estrae in `%TEMP%`.
- La finestra console è voluta: mostra log e stato. Per un avvio silenzioso e
  l'integrazione con Start Menu usa la variante auto installante.
- Disinstallazione: elimina l'eseguibile; i dati restano nei percorsi del punto 4.

## 4. Percorsi usati (nessuna scrittura in `Program Files` a runtime)

| Dato | Percorso |
|---|---|
| Config | `%APPDATA%\MeshAI\config.toml` |
| Dati, DB, segreti | `%LOCALAPPDATA%\MeshAI\` (`meshai.db`, `secret.key`, `node_state.json`) |
| Modelli | `%USERPROFILE%\MeshAI\models` (configurabile) |
| Log | `%LOCALAPPDATA%\MeshAI\logs\` |
| Cache/temp | `%TEMP%\meshai` |
| Report | `%LOCALAPPDATA%\MeshAI\reports\` |
| Engine pack | `%LOCALAPPDATA%\MeshAI\engine\<build>\` |

Override utili (anche per isolare una demo):

```powershell
$env:MESHAI_HOME = "D:\meshai-demo"     # tutto in una cartella
$env:MESHAI_MODELS = "E:\modelli"       # solo i modelli
$env:MESHAI_CONFIG = "D:\conf\config.toml"
```

## 5. Firewall

Al primo avvio in modalità LAN Windows mostra la finestra «Consenti accesso»:
scegli **Reti private** e **non** le reti pubbliche. MeshAI non aggiunge regole
di firewall da solo: la scelta è tua.

Regola manuale, se serve (PowerShell **come amministratore**):

```powershell
New-NetFirewallRule -DisplayName "MeshAI control plane" -Direction Inbound `
  -Protocol TCP -LocalPort 8789 -Profile Private -Action Allow
New-NetFirewallRule -DisplayName "MeshAI RPC" -Direction Inbound `
  -Protocol TCP -LocalPort 50052-50099 -Profile Private -Action Allow
```

Solo per la rete privata: non creare regole per il profilo Pubblico, non fare
port forwarding sul router, non attivare UPnP. La GUI (8788) **non** va aperta
in LAN.

## 6. Servizio di sistema (comando implementato, non verificato qui)

Meccanismo: **Task Scheduler** all'accesso, con un task che avvia il nodo
(alternativa: servizio Windows in v1).

```powershell
meshai service install --role node
meshai service status
meshai service uninstall
```

Regole: nessun doppio avvio (lock file/PID), log su file, stop pulito,
disinstallazione che rimuove il task ma **non** i dati (solo `--purge` li
rimuove). Il comando `meshai service` è implementato; l'installazione reale del
servizio **non è stata verificata** in questo ambiente.

## 7. GPU

| Vendor | Supporto previsto | Note |
|---|---|---|
| NVIDIA | CUDA (engine pack dedicato) | rilevamento via NVML; driver aggiornato richiesto |
| AMD | Vulkan best effort | dipende dalla build pinnata; non garantito |
| Intel | Vulkan best effort | non garantito |
| Solo CPU | sì | sempre disponibile come fallback |

Nessuna cella è confermata: la **spike M2 non è stata eseguita**. Se la tua
combinazione non è nella matrice come «confermata», usa single-node su CPU
oppure attendi l'esito della spike.

## 8. Limitazioni note su Windows

- Nessun pacchetto firmato: SmartScreen e antivirus possono avvisare.
- Nessuna installazione o aggiornamento silenzioso.
- Processi figli del motore avviati senza finestra di console (`CREATE_NO_WINDOW`);
  se vedi una console comparire, è un difetto da segnalare.
- `taskkill` è usato **solo** sui PID tracciati dall'app, mai per nome.
- Percorsi lunghi: se la cartella modelli è molto profonda, abilita il supporto
  ai percorsi lunghi di Windows o usa un percorso corto (`D:\modelli`).
- Windows Defender può rallentare il primo caricamento dei GGUF: escludere la
  cartella modelli è una scelta dell'utente, non un'azione automatica dell'app.

## 9. Disinstallazione

**Dagli installer** (quando saranno prodotti): Impostazioni di Windows → App →
MeshAI → Disinstalla, oppure `meshai service uninstall` prima di rimuovere il
programma. **Variante manuale**: elimina l'eseguibile (e, se l'hai attivato,
`MeshAI.exe uninstall`). I dati restano: cancellali da `%LOCALAPPDATA%\MeshAI`,
`%APPDATA%\MeshAI` e `%USERPROFILE%\MeshAI\models` solo se lo vuoi.

Dai sorgenti: disattiva il venv ed elimina la cartella `.venv`; i dati utente
restano nei percorsi del punto 4.

## 10. Problemi comuni

| Sintomo | Causa probabile | Rimedio |
|---|---|---|
| `meshai: comando non trovato` | venv non attivo | riattiva `.venv\Scripts\Activate.ps1` |
| `python -m meshai` non parte | venv sbagliato o dipendenze mancanti | `pip install -e ".[dev]"` nel venv |
| Test falliscono con import error | dipendenze di test mancanti | `pip install -e ".[dev]"` |
| `E_NODE_OFFLINE` da `meshai diag` | hub non attivo | avvia `meshai start` e riprova |
| `E_PORT_IN_USE` | porta occupata | `netstat -ano \| findstr :8788`, chiudi l'app o cambia porta |
| Il nodo non compare sull'hub | firewall o reti diverse | controlla la regola privata e che i PC siano sulla stessa subnet |
| `E_AUTH` sul nodo | PSK revocata o pairing incompleto | rifai il pairing |
| `E_VRAM_INSUFFICIENT` | modello troppo grande per lo stage | riduci ctx/layer o usa single-node |
| L'antivirus blocca `rpc-server` | binario non firmato | verifica lo `sha256` dell'engine pack e consenti il file |
| «LLAMA.CPP DA INSTALLARE» o `E_BACKEND_UNAVAILABLE` | nessun engine pack installato o download non riuscito | lascia completare l'installazione automatica all'avvio, oppure premi *Installa motore* in Home (sha256 verificato) |

Log: `%LOCALAPPDATA%\MeshAI\logs\`. Diagnosi: `meshai diag`.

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
La release corrente (`0.4.0`) include `meshai release publish|list|unpublish` e
`meshai update status|apply` per gli aggiornamenti automatici dei nodi in LAN, e
l'eseguibile unico per l'installazione manuale (sezione 3.2).

