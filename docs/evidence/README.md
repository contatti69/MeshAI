# Evidenze (snapshot 2026-12-05)

Questa cartella contiene le evidenze raccolte **in questo ambiente** (Windows 11,
Python 3.13.2): non sono prove su più macchine e non sostituiscono la matrice
T1–T6 di `docs/TESTING.md`. **Parte di queste evidenze risale alle versioni con
il motore simulato (`mock`), che nella versione non rilasciata è stato
rimosso**: gli screenshot e i log restano come documentazione storica e dicono il
vero del periodo in cui sono stati raccolti. Oggi MeshAI usa solo llama.cpp da un
engine pack verificato e non esistono risposte simulate né un modello demo; la
prova di inferenza reale è lo smoke `--live` (48 tok/s `measured` con
Qwen2.5-3B-Instruct Q4_K_M su GTX 1060 6 GB).

| File | Cosa mostra |
|---|---|
| `home.png` | Home con i 4 passi reali (stato hub, versione con motore simulato: oggi il motore simulato non esiste più) |
| `nodes.png` | Pagina Nodi con hardware rilevato del nodo locale (GPU/VRAM/RAM) |
| `network.png` | Pagina Rete: scansione LAN reale (host vivi, MeshAI hub/nodo, latenze ordinate per velocità) |
| `cdp_rete.png` | Pagina Rete via CDP: scansione, rete di disponibilità e risorse dei peer |
| `cdp_nodi.png` | Pagina Nodi via CDP: risorse del PC e del tvbox |
| `cdp_home.png` | Home via CDP: barra superiore con il nome del nodo locale |
| `cdp_release.png` | Home via CDP con l'annuncio di una nuova release disponibile (esempio 0.2.1) |
| `jobs.png` | Job con stato, topologia e stop |
| `metrics.png` | Benchmark registrati (tok/s della versione con motore simulato: non sono prestazioni e oggi non sarebbero riproducibili) |
| `settings.png` | Impostazioni con porte, margine VRAM, percorsi reali |
| `diag.png` | Diagnosi con semafori e rimedi copiabili |
| `smoke_local_2026-12-04.txt` | Output dello smoke E2E reale (hub+nodo, pairing, job, chat, stop, nessun orfano) |
| `smoke_local_2026-12-05.txt` | Smoke E2E reale rieseguito dopo l'autenticazione automatica locale (nodo senza codice) |
| `pytest_2026-12-04.txt` | Output della suite pytest completa (157 test verdi) |
| `pytest_2026-12-05.txt` | Output della suite pytest completa (248 test verdi) |
| `auto_auth_2026-12-05.txt` | Verifica live: nodo nuovo autenticato **automaticamente** dall'hub senza codice (beacon) + revoca che il nodo non può aggirare |
| `cdp_ui_check_2026-12-05.txt` | Verifica UI via Chrome DevTools Protocol: 22/22 controlli PASS (hub, nome nodo, nodi, scansione, disponibilità, PC↔tvbox, release) |
| `home_firstrun_2026-12-05.png` | Home 0.3.0 al primo avvio: conferma cartella/limite, motore non installato, categoria GPU base, repository (204 file) |
| `models_repos_2026-12-05.png` | Modelli → Repository: file GGUF con quantizzazione, licenza, **tok/s stimati** e filtro per categoria hardware |
| `models_recommend_2026-12-05.png` | Modelli → Consigliati: suggerimenti per categoria hardware ordinati per tok/s stimati |
| `agent_2026-12-05.png` | Pagina Agente: chat agentica con passi, card dei tool, risposta finale (screenshot della versione con motore simulato, oggi rimosso) |
| `settings_engine_2026-12-05.png` | Impostazioni 0.3.0: motore (auto-install, update check, canale, variante), stato del motore, repository, limite spazio |
| `engine_install_2026-12-05.txt` | Verifica live: hash degli asset, installazione reale del pack Vulkan al primo avvio (nella 0.3.0 il motore di partenza era ancora quello simulato: oggi non esiste più), aggiornamento b12000→b12977, estrazione da Hugging Face |
| `engine_activation_2026-12-05.txt` | Verifica live della versione senza motore simulato: record `demo-simulato` ripulito, metadati `qwen2`/`gemma2` riletti all'avvio, log e `/api/status` con `checked_at`, inferenza reale (39 tok/s via API, 49,7 via CLI), smoke `--live` (48 tok/s) e default, 291 test verdi |
| `home_engine_active_2026-12-05.png` | Home con il motore attivo: riquadro verde «llama.cpp b12977 attivo» e badge `LLAMA.CPP · b12977-win-x64-vulkan` nella barra |
| `pytest_2026-12-05_0.3.0.txt` | Output della suite pytest della 0.3.0 (290 test verdi) |
| `pytest_2026-12-05_0.4.0.txt` | Output della suite pytest della 0.4.0 (**293 test verdi**) |
| `standalone_2026-12-05.txt` | **Variante manuale**: build one-file (`portable.spec`), `MeshAI.exe version`, hub da un solo file con GUI e `/api/status`, pubblicazione di una release con wheel + eseguibile unico, nessun processo residuo |
| `cli_demo_2026-12-04.txt` | Sequenza di comandi CLI reali (status, models, plan, chat, jobs, bench, diag), raccolta quando il motore simulato esisteva ancora |

## Come riprodurre

```bash
python -m pytest tests                           # 293 test
node scripts/cdp_ui_check.mjs --tvbox 192.168.1.74   # UI via CDP (22 controlli)
python scripts/smoke_local.py                    # smoke E2E di default (~20 s, nessun motore)
python scripts/smoke_local.py --live             # inferenza reale (engine pack + GGUF)
python scripts/release_check.py                  # controllo pacchetto
python -m PyInstaller --clean --noconfirm packaging/pyinstaller/portable.spec  # eseguibile unico
```

Gli screenshot della 0.3.0 sono stati generati con Playwright + Microsoft Edge
headless su un hub isolato (`MESHAI_HOME` temporaneo, repository reali; il motore
di allora era quello simulato, oggi rimosso); nessuna risorsa esterna è caricata
dalle pagine.

Screenshot generati con Microsoft Edge headless
(`msedge --headless=new --screenshot=... --virtual-time-budget=25000`),
nessuna risorsa esterna caricata. `network.png` è stato catturato con l'hub
reale in esecuzione: la pagina Rete esegue la scansione da sola al primo
accesso, quindi lo screenshot mostra latenze e host misurati davvero. Le misure
di quella versione hanno `source=simulated` e **non** sono tok/s di un modello
reale; oggi il motore simulato non esiste: la misura reale è quella dello smoke
`--live` (48 tok/s, `source=measured`).
