# Evidenze (snapshot 2026-12-05)

Questa cartella contiene le evidenze raccolte **in questo ambiente** (Windows 11,
Python 3.13.2, motore simulato `mock`): non sono prove su hardware reale né su più
macchine, e non sostituiscono la matrice T1–T6 di `docs/TESTING.md`.

| File | Cosa mostra |
|---|---|
| `home.png` | Home con i 4 passi reali (stato hub, motore simulato dichiarato) |
| `nodes.png` | Pagina Nodi con hardware rilevato del nodo locale (GPU/VRAM/RAM) |
| `network.png` | Pagina Rete: scansione LAN reale (host vivi, MeshAI hub/nodo, latenze ordinate per velocità) |
| `cdp_rete.png` | Pagina Rete via CDP: scansione, rete di disponibilità e risorse dei peer |
| `cdp_nodi.png` | Pagina Nodi via CDP: risorse del PC e del tvbox |
| `cdp_home.png` | Home via CDP: barra superiore con il nome del nodo locale |
| `cdp_release.png` | Home via CDP con l'annuncio di una nuova release disponibile (esempio 0.2.1) |
| `jobs.png` | Job con stato, topologia e stop |
| `metrics.png` | Benchmark registrati (tok/s del motore simulato) |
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
| `agent_2026-12-05.png` | Pagina Agente: chat agentica con passi, card dei tool, risposta finale (motore mock dichiarato) |
| `settings_engine_2026-12-05.png` | Impostazioni 0.3.0: motore (auto-install, update check, canale, variante), stato del motore, repository, limite spazio |
| `engine_install_2026-12-05.txt` | Verifica live: hash degli asset, installazione reale del pack Vulkan, primo avvio con passaggio mock→llamacpp, aggiornamento b12000→b12977, estrazione da Hugging Face |
| `pytest_2026-12-05_0.3.0.txt` | Output della suite pytest della 0.3.0 (290 test verdi) |
| `cli_demo_2026-12-04.txt` | Sequenza di comandi CLI reali (status, models, plan, chat, jobs, bench, diag) |

## Come riprodurre

```bash
python -m pytest tests                           # 290 test
node scripts/cdp_ui_check.mjs --tvbox 192.168.1.74   # UI via CDP (22 controlli)
python scripts/smoke_local.py                    # smoke E2E reale (~20 s)
python scripts/release_check.py                  # controllo pacchetto
```

Gli screenshot della 0.3.0 sono stati generati con Playwright + Microsoft Edge
headless su un hub isolato (`MESHAI_HOME` temporaneo, motore mock, repository
reali); nessuna risorsa esterna è caricata dalle pagine.

Screenshot generati con Microsoft Edge headless
(`msedge --headless=new --screenshot=... --virtual-time-budget=25000`),
nessuna risorsa esterna caricata. `network.png` è stato catturato con l'hub
reale in esecuzione: la pagina Rete esegue la scansione da sola al primo
accesso, quindi lo screenshot mostra latenze e host misurati davvero. Le misure riportate hanno `source=simulated`: non sono
tok/s di un modello reale (nessun engine pack installato in questo ambiente).
