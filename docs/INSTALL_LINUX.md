# Installazione su Linux

**Sistemi**: Linux x64 (e ARM64 solo CPU) · **Versione**: 0.4.0 · **Python richiesto**: 3.11+
(solo per i sorgenti e la wheel; l'eseguibile unico non richiede Python)

> **Stato**: installazione **dai sorgenti verificata** (l'ambiente di verifica
> dei test è Windows; questo documento è la guida per Linux). `meshai` e
> `python -m meshai` **funzionano**. Gli AppImage/`.deb`/tar.gz sono script
> presenti in `packaging/`, ma **nessuna build è stata prodotta o firmata** qui.
> La variante manuale (`*-standalone`) è costruita da `scripts/build_all.sh` ed è
> verificata solo su Windows. Suite: `.venv/bin/python -m pytest tests -q` →
> 293 test. Stato aggiornato: [`../README.md`](../README.md).

---

## 1. Prerequisiti

| Voce | Richiesto |
|---|---|
| Distribuzione | qualunque con glibc recente (Ubuntu 22.04+, Debian 12+, Fedora 39+, Arch) |
| Python | 3.11+ con `venv` e `pip` |
| Spazio libero | ≥ 10 GB in `~/.local/share/meshai/models` |
| Rete | LAN, Ethernet consigliata tra hub e nodi |
| Permessi | utente normale; **nessun** `sudo` per l'uso |

Pacchetti di sistema tipici:

```bash
# Debian / Ubuntu
sudo apt install python3 python3-venv python3-pip

# Fedora
sudo dnf install python3 python3-pip

# Arch
sudo pacman -S python python-pip
```

Per l'AppImage (quando esisterà) serve **FUSE 2**:

```bash
# Ubuntu 22.04+ / Debian 12+
sudo apt install libfuse2
# Fedora
sudo dnf install fuse-libs
```

Non serve Node.js, non serve un database server, non serve Docker.

## 2. Installazione dai sorgenti (consigliata in questa fase)

```bash
cd /path/to/MeshAI
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Verifica:

```bash
python -m meshai version
python -c "import meshai; print(meshai.__version__, meshai.PROTOCOL_VERSION)"
python -c "from meshai.errors import all_error_codes; print(len(list(all_error_codes())))"
```

Suite di test (dalla radice del repo, con il venv attivo):

```bash
.venv/bin/python -m pytest tests -q     # 248 test (ambiente di verifica: Windows)
```

Primo avvio:

```bash
meshai start
# oppure senza launcher installato:
python -m meshai start
```

Il browser si apre su `http://127.0.0.1:8788/` (in un server senza ambiente
grafico usa `--no-browser` e apri l'URL da un altro PC **via VPN**, non
esponendo la porta).

Nodo su un secondo PC:

```bash
meshai node --hub http://192.168.1.10:8789
# oppure
meshai pair --code 12345678 --hub http://192.168.1.10:8789 && meshai node
```

All'avvio l'hub scarica, verifica con `sha256` e attiva da solo l'engine pack
pinnato per la tua piattaforma. Senza pack il motore è **non disponibile**
(`source="missing-pack"`) e i job falliscono con `E_BACKEND_UNAVAILABLE`: non ci
sono risposte simulate né un modello demo.

## 3. Installazione dal pacchetto (script presenti, nessuna build eseguita)

| Artefatto | Uso |
|---|---|
| `MeshAI-0.4.0-linux-x64-standalone` | **variante manuale**: un solo eseguibile con tutto incluso (Python, dipendenze, GUI), nessuna installazione, nessun Python richiesto |
| `MeshAI-0.4.0-x86_64.AppImage` | portable, nessuna installazione (richiede `libfuse2`) |
| `meshai_0.4.0_amd64.deb` | installazione con desktop entry |
| `MeshAI-0.4.0-linux-x86_64.tar.gz` | estrazione manuale |

L'eseguibile unico è prodotto da `bash scripts/build_all.sh` (spec
`packaging/pyinstaller/portable.spec`) ed è la variante **manuale** della release;
la wheel è la variante **auto installante** (la pubblica l'hub e i nodi la
applicano da soli). In questo ambiente la build è stata verificata solo su
Windows: su Linux i comandi sopra restano il contratto di build.

Con AppImage senza FUSE:

```bash
./MeshAI-0.4.0-x86_64.AppImage --appimage-extract-and-run
```

## 4. Percorsi (XDG)

| Dato | Percorso |
|---|---|
| Config | `~/.config/meshai/config.toml` |
| Dati, DB, segreti | `~/.local/share/meshai/` (`meshai.db`, `secret.key`, `node_state.json`) |
| Modelli | `~/.local/share/meshai/models` (configurabile) |
| Log | `~/.local/state/meshai/logs` |
| Cache | `~/.cache/meshai` |
| Report | `~/.local/share/meshai/reports` |
| Engine pack | `~/.local/share/meshai/engine/<build>/` |

Override:

```bash
export MESHAI_HOME="$HOME/meshai-demo"     # tutto in una cartella
export MESHAI_MODELS="/mnt/dati/modelli"   # solo i modelli
export MESHAI_CONFIG="$HOME/.config/meshai/config.toml"
```

## 5. Firewall

`ufw`:

```bash
sudo ufw allow 8789/tcp comment "MeshAI control plane"
sudo ufw allow 50052:50099/tcp comment "MeshAI RPC"
# MAI: ufw allow 8788/tcp   (la GUI resta su loopback)
```

`firewalld`:

```bash
sudo firewall-cmd --permanent --add-port=8789/tcp
sudo firewall-cmd --permanent --add-port=50052-50099/tcp
sudo firewall-cmd --reload
```

Limita le regole all'interfaccia o alla zona della LAN quando puoi
(`--zone=internal`, `ufw allow in on eth0`). Non fare port forwarding sul router
e non usare UPnP.

## 6. Servizio di sistema (comando implementato, non verificato qui)

`systemd --user`, unit in `~/.config/systemd/user/meshai-<ruolo>.service`,
`WantedBy=default.target`, log su file.

```bash
meshai service install --role node
systemctl --user status meshai-node.service
meshai service uninstall
```

Per mantenere il servizio attivo anche senza login: `loginctl enable-linger $USER`
(scelta dell'utente, documentata perché ha effetti sul sistema). L'unità è
generata dal codice; l'installazione reale del servizio non è stata provata in
questo ambiente.

## 7. GPU

| Vendor | Supporto previsto | Note |
|---|---|---|
| NVIDIA | CUDA | NVML per il rilevamento; driver proprietario |
| AMD | Vulkan / `rocm-smi` best effort | dipende dalla build pinnata |
| Intel | Vulkan best effort | non garantito |
| Solo CPU | sì | fallback sempre disponibile |
| ARM64 | **solo CPU** | niente CUDA nel MVP |

Permessi: se il motore non vede la GPU, aggiungi l'utente ai gruppi
`video`/`render` e rientra nella sessione:

```bash
sudo usermod -aG video,render "$USER"
```

Nessuna combinazione è confermata: la **spike M2 non è stata eseguita**.

## 8. Limitazioni note su Linux

- Nessun `sudo` richiesto per l'app; le uniche azioni privilegiate sono le regole
  di firewall, che restano manuali.
- AppImage richiede FUSE 2 (`libfuse2`); senza, usa `--appimage-extract-and-run`
  o il `.tar.gz`.
- Tray: su Wayland/GNOME l'icona può non essere supportata; **il tray non è
  implementato** (solo il flag `app.tray` in config). Si usa la GUI nel browser.
- Con ambiente grafico assente (server headless) usa `--no-browser` e raggiungi
  la GUI via VPN dell'utente: **non** esporre 8788 sulla LAN.
- `pkill` non è mai usato: la pulizia riguarda solo PID e porte tracciati
  dall'app.

## 9. Disinstallazione

**Dagli installer** (quando saranno prodotti): `meshai service uninstall`, poi
rimozione del pacchetto (`sudo apt remove meshai` o cancellazione
dell'AppImage). I dati restano in `~/.config/meshai`, `~/.local/share/meshai`,
`~/.local/state/meshai`, `~/.cache/meshai`: rimuovili solo se vuoi (o usa
«cancella i miei dati»).

Dai sorgenti: disattiva il venv ed elimina `.venv/`.

## 10. Problemi comuni

| Sintomo | Causa probabile | Rimedio |
|---|---|---|
| `meshai: comando non trovato` | venv non attivo | `source .venv/bin/activate` |
| `ensurepip is not available` | manca `python3-venv` | `sudo apt install python3-venv` |
| `E_NODE_OFFLINE` da `meshai diag` | hub non attivo | avvia `meshai start` e riprova |
| `E_PORT_IN_USE` | porta occupata | `ss -ltnp \| grep 8788` |
| Nodo non visibile | firewall o subnet diverse | verifica le regole e `ip route` |
| `E_AUTH` | pairing incompleto o PSK revocata | rifai `meshai pair` |
| GPU non rilevata | permessi o driver | gruppi `video`/`render`, riavvia la sessione |
| AppImage non parte | manca FUSE 2 | `libfuse2` o `--appimage-extract-and-run` |
| `E_VRAM_INSUFFICIENT` | stage troppo grande | riduci ctx/layer o single-node |
| «LLAMA.CPP DA INSTALLARE» o `E_BACKEND_UNAVAILABLE` | nessun engine pack installato o download non riuscito | lascia completare l'installazione automatica all'avvio, oppure premi *Installa motore* in Home (sha256 verificato) |

Log: `~/.local/state/meshai/logs`. Diagnosi: `meshai diag`.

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

