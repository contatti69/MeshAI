# Packaging MeshAI

Guida breve agli artefatti e ai comandi di build. Riferimenti: cap. 14
(multipiattaforma), 15 (packaging e release), 17.2 (test obbligatori).

> **Stato reale (release 0.4.0)**: la build dell'**eseguibile unico**
> (`packaging/pyinstaller/portable.spec`) è stata **eseguita e verificata** su
> questo ambiente (Windows 10, Python 3.13.2): `dist/MeshAI.exe` avvia l'hub,
> serve la GUI e riporta `/api/status` con il motore attivo. Le build one-folder
> hub/nodo, l'installer Inno Setup firmato, `.deb`/`.dmg`/AppImage **non** sono
> state eseguite qui: per quelli i passi sotto restano il contratto di build.

## Artefatti per sistema (cap. 15.1)

| OS | Artefatto | Come si crea |
|---|---|---|
| Windows | `dist/MeshAI-<ver>-setup.exe` | Inno Setup su `packaging/windows/installer.iss` |
| Windows | `dist/MeshAI-<ver>-windows-x64-portable.zip` | `packaging/windows/portable.ps1` |
| Windows | `dist/MeshAI-<ver>-windows-x64-standalone.exe` | `scripts/build_all.ps1` (spec `packaging/pyinstaller/portable.spec`) |
| Linux | `dist/meshai_<ver>_amd64.deb` | `packaging/linux/deb/build_deb.sh` |
| Linux | `dist/MeshAI-<ver>-linux-x64.tar.gz` | `scripts/build_all.sh` |
| Linux | `dist/MeshAI-<ver>-linux-x64-standalone` | `scripts/build_all.sh` (stessa spec) |
| Linux | `dist/MeshAI-<ver>-x86_64.AppImage` | ricetta in `packaging/linux/appimage.yml` (manuale) |
| macOS | `dist/MeshAI-<ver>-arm64.dmg` | `packaging/macos/build_dmg.sh` |
| macOS | `dist/MeshAI-<ver>-macos-arm64-standalone` | `scripts/build_all.sh` (stessa spec) |
| tutti | `dist/SHA256SUMS` | `build_all.ps1` / `build_all.sh` / job release |

I pesi dei modelli **non** sono nei pacchetti: si scaricano al primo avvio con
verifica `sha256` (cap. 15.1). Gli engine pack (CUDA/Vulkan/Metal) sono
opzionali e dichiarati.

## Due varianti della release (auto installante · manuale)

| Variante | Artefatto | Come si installa |
|---|---|---|
| **auto installante** | `meshai-<ver>-py3-none-any.whl` (+ `setup.exe` quando prodotto) | l'hub la pubblica in LAN e i nodi la scaricano/verificano/applicano da soli (`meshai release publish`, `updates.mode`) |
| **manuale** | `MeshAI-<ver>-<piattaforma>-standalone[.exe]` | si copia dove si vuole e si lancia: nessun Python, nessuna cartella `_internal`, nessun admin |

L'eseguibile unico è prodotto da `packaging/pyinstaller/portable.spec`
(PyInstaller **one-file**, `console=True`) e contiene interprete, dipendenze, GUI
e manifest; i modelli e l'engine pack restano scaricati al primo avvio con
verifica `sha256`, come per ogni altra variante. È **polimorfo**: senza argomenti
avvia l'hub (GUI nel browser), con `node` il nodo, con un sottocomando la CLI.
Le due varianti convivono nella stessa release: la copia locale sul PC
(`release-copies/<versione>/` e `latest/`) contiene entrambe. Si pubblicano
insieme con:

```powershell
meshai release publish 0.4.0 `
  --artifact dist\meshai-0.4.0-py3-none-any.whl `
  --manual   dist\MeshAI-0.4.0-windows-x64-standalone.exe `
  --channel patch --notes "…"
```

Il manifest (`release.json`) registra `manual_name`, `manual_sha256`,
`manual_size_bytes` e `manual_kind`; la variante manuale **non** entra
nell'aggiornamento automatico dei nodi. L'API accetta lo stesso dato in
`manual_path` su `POST /api/releases/publish`.

## Prerequisiti

- Python 3.11+ con le dipendenze di sviluppo: `pip install -e ".[dev]"`
  (include `pyinstaller`).
- Windows: [Inno Setup 6](https://jrsoftware.org/isinfo.php) per il setup `.exe`
  (PowerShell 5.1+ per gli altri script).
- Linux: `dpkg-dev` per il `.deb`; `libfuse2` per eseguire l'AppImage.
- macOS: strumenti di sistema (`hdiutil`, `codesign`); Xcode Command Line Tools
  se si firma.

## Build rapida

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File scripts\build_all.ps1
python -m PyInstaller --clean --noconfirm packaging\pyinstaller\portable.spec
powershell -ExecutionPolicy Bypass -File packaging\windows\portable.ps1
& "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\windows\installer.iss
```

```bash
# Linux
bash scripts/build_all.sh
bash packaging/linux/deb/build_deb.sh
```

```bash
# macOS
bash scripts/build_all.sh --no-archive
bash packaging/macos/build_dmg.sh --no-sign
```

`build_all` produce i due bundle PyInstaller one-folder (`dist/MeshAI-Hub`,
`dist/MeshAI-Node`), l'eseguibile unico `dist/MeshAI-<ver>-<piattaforma>-standalone`
(one-file, variante manuale), gli archivi e i checksum. Gli installer leggono solo
da `dist/`.

## Struttura

```
packaging/
├── pyinstaller/   hub.spec · node.spec        bundle one-folder
│                  portable.spec               eseguibile unico (one-file)
├── windows/       installer.iss · portable.ps1 · service.ps1
├── linux/         meshai.desktop · meshai-{hub,node}.service
│                  appimage.yml · deb/{DEBIAN/control,build_deb.sh}
├── macos/         Info.plist · net.meshai.node.plist · build_dmg.sh · entitlements.plist
└── assets/        (opzionale) meshai.ico / meshai.icns / meshai.png
```

Le icone sono opzionali: se `packaging/assets/` manca, la build usa le icone
dell'eseguibile e gli script saltano i riferimenti con un avviso.

## Servizi di sistema (cap. 11.3)

| OS | Meccanismo | Comando/script | Nome unità/task |
|---|---|---|---|
| Windows | Task Scheduler all'accesso | `packaging/windows/service.ps1 install -Role node` | `MeshAI-node` |
| Linux | systemd --user | unit `meshai-{hub,node}.service`, generata da `meshai service install` | `meshai-node.service` |
| macOS | launchd (LaunchAgent) | `net.meshai.node.plist` in `~/Library/LaunchAgents` | `net.meshai.node` |

I nomi coincidono con quelli generati da `meshai/platform/services.py`: installer,
disinstaller e comando `meshai service` lavorano sulla stessa unità. Le unit/plist
di questo repository sono i **template impacchettati**: il comando
`meshai service install` scrive la versione definitiva con il percorso reale
dell'eseguibile.

## Controlli prima della release (cap. 15.2 / 17.2)

```bash
python scripts/release_check.py          # segreti, percorsi assoluti, file vietati, versione
python scripts/release_check.py --json   # stesso esito, per la CI
```

Exit 0 = pulito, 1 = problemi, 2 = errore d'uso. Le cartelle `.git`, `.venv`,
`build`, `dist`, `node_modules`, `__pycache__` sono escluse.

## Soak test (cap. 17.1)

```bash
meshai start --no-browser &        # hub locale su 127.0.0.1:8788
python scripts/soak.py --hours 1 --nodes 2
```

`soak.py` fa entrare e uscire nodi finti con lo stesso percorso di un nodo
reale: `POST /api/pairing/code` → `POST /cp/node/hello` (control plane, porta
8789) → `POST /api/nodes/{id}/approve`, heartbeat autenticati, poi
`POST /api/nodes/{id}/revoke` per l'uscita. Degrada con messaggi chiari: exit 2
se il hub non è raggiungibile, 3 se il control plane non lo è (`--dry-run`
monitora il hub senza creare nodi).

## Firma e avvisi

- Build Windows non firmata: SmartScreen chiede conferma al primo avvio
  (documentare, cap. 14.2).
- macOS: `.dmg` non notarizzato → Gatekeeper blocca; per le build di sviluppo
  `xattr -d com.apple.quarantine MeshAI.app` (solo build locali). La firma usa
  `packaging/macos/entitlements.plist`.
- Linux AppImage: serve `libfuse2`; in alternativa `--appimage-extract`.

## CI/CD

- `.github/workflows/ci.yml`: matrice 3 OS × Python 3.11/3.12, `compileall`,
  pytest unit/integration/security, `release_check.py`, `meshai diag --json`,
  smoke build PyInstaller.
- `.github/workflows/e2e.yml`: notturno, hub + 2 nodi mock su Ubuntu.
- `.github/workflows/release.yml`: tag `v*` → build 3 OS, `SHA256SUMS`, bozza di
  release (pubblicazione manuale).

Nessun segreto nei workflow: solo il `GITHUB_TOKEN` implicito nel job di release.

## Icona desktop, avvio automatico e release

- **Installer Windows** (`windows/installer.iss`): l'icona sul desktop e l'avvio
  automatico dell'hub all'accesso sono **selezionati di default** (`[Tasks]
  desktopicon` e `autostart` senza `Flags: unchecked`); il task viene registrato
  con `scripts/service.ps1 install -Role hub`.
- **Sorgenti / portable**: `meshai install` crea icona desktop e avvio automatico
  senza admin; `meshai install --no-desktop` / `--no-autostart` per scegliere.
- **Release in LAN**: `meshai release publish <versione> --artifact <wheel>`
  pubblica l'artefatto nell'hub; gli altri hub della LAN la vedono nel beacon e i
  nodi la scaricano/verificano in automatico (`[updates] mode`). Sul PC resta
  sempre una copia in `<data>/release-copies/<versione>/` e `latest/`.

