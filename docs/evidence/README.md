# Evidenze (snapshot 2026-12-04)

Questa cartella contiene le evidenze raccolte **in questo ambiente** (Windows 11,
Python 3.13.2, motore simulato `mock`): non sono prove su hardware reale né su più
macchine, e non sostituiscono la matrice T1–T6 di `docs/TESTING.md`.

| File | Cosa mostra |
|---|---|
| `home.png` | Home con i 4 passi reali (stato hub, motore simulato dichiarato) |
| `nodes.png` | Pagina Nodi con hardware rilevato del nodo locale (GPU/VRAM/RAM) |
| `models.png` | Catalogo curato, licenze, tab Installati, avviso motore simulato |
| `jobs.png` | Job con stato, topologia e stop |
| `metrics.png` | Benchmark registrati (tok/s del motore simulato) |
| `settings.png` | Impostazioni con porte, margine VRAM, percorsi reali |
| `diag.png` | Diagnosi con semafori e rimedi copiabili |
| `smoke_local_2026-12-04.txt` | Output dello smoke E2E reale (hub+nodo, pairing, job, chat, stop, nessun orfano) |
| `pytest_2026-12-04.txt` | Output della suite pytest completa (157 test verdi) |
| `cli_demo_2026-12-04.txt` | Sequenza di comandi CLI reali (status, models, plan, chat, jobs, bench, diag) |

## Come riprodurre

```bash
python -m pytest tests -q                        # 157 test
python scripts/smoke_local.py                    # smoke E2E reale (~20 s)
python scripts/release_check.py                  # controllo pacchetto
```

Screenshot generati con Microsoft Edge headless
(`msedge --headless=new --screenshot=... --virtual-time-budget=7000`), nessuna
risorsa esterna caricata. Le misure riportate hanno `source=simulated`: non sono
tok/s di un modello reale (nessun engine pack installato in questo ambiente).
