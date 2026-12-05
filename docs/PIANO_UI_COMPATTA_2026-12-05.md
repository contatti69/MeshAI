# Piano — Barra statistiche globale e interfaccia compatta (0.2.10)

**Obiettivo**: nella parte alta del GUI (sempre visibile, ogni pagina) una
**barra statistica compatta** con i numeri della flotta — nodi, job, modelli,
**RAM**, **VRAM** e **media matematica della latenza** fra tutti i nodi — e
un'interfaccia più densa, con meno spazio sprecato.

## Cosa è stato fatto

### Backend — totali globali (`meshai/hub.py`)

Nuovo metodo `HubServices.cluster_totals()`, esposto in `/api/status` come
`totals`:

| Campo | Significato |
|---|---|
| `nodes_online` / `nodes_total` | nodi online e accoppiati |
| `nodes_with_gpu` | nodi online con almeno una GPU |
| `ram_free_gb` / `ram_total_gb` | somma RAM libera/totale dei nodi **online** |
| `vram_free_gb` / `vram_total_gb` | somma VRAM libera/totale delle GPU dei nodi online |
| `rtt_avg_ms` / `rtt_samples` | **media aritmetica** degli RTT misurati dal probe |
| `jobs_active`, `models_installed` | job in corso e modelli installati |

Regola: si sommano solo **dati reali** dei nodi online (manifest/heartbeat);
i campi non misurati restano `null` — nessun valore inventato (RT5).

### Frontend — barra compatta (`ui/index.html`, `ui/views.js`, `ui/app.js`, `ui/app.css`)

* `#topbar-stats` nella testata, riempita da `renderStatsStrip(state)` a ogni
  aggiornamento (poll 4 s): chip `NODI 3/5 · JOB 0 · MODELLI 2 · RAM 281.1/303.0 GB
  · VRAM 104.8/109.5 GB · LATENZA 34.8 ms`, ognuna con tooltip che spiega il dato.
* Layout responsive: sotto 1100 px sparisce "MODELLI", sotto 960 px sparisce
  "JOB", sotto 820 px la barra si ritira (le stesse informazioni restano nelle
  pagine).
* Chiavi i18n `stats.*` in italiano e inglese.

### Compattazione generale (`ui/app.css`)

Valori ridotti (~20-25% di altezza verticale): base 15→14 px con interlinea
1.45, sidebar 232→196 px, padding topbar/`#view`/footer, card `.65/.75rem`,
sezioni `.8rem`, passi `.55rem`, tabelle `.28/.4rem`, pulsanti `.32/.65rem`,
notice/empty/toast/modal, raggio 12→10 px. Nessun contenuto rimosso.

## Verifica

* `/api/status` → `totals` corretti su hub PC (`RAM 281.0/302.96 GB`,
  `VRAM 104.78/109.5 GB`, `RTT media 38.62 ms` su 2 campioni) e su hub VM.
* GUI renderizzata con Chrome headless (1280×760) su Home e Nodi: barra
  presente in alto in ogni pagina, valori coerenti con i nodi online; nessuna
  sovrapposizione o taglio.

## Distribuzione (0.2.9 → 0.2.10)

La 0.2.9 non era distribuibile: il wheel importava `_manifest_network` da
`hardware.py` dove la funzione mancava (nodi in `ImportError` all'avvio). La
**0.2.10** allinea i due file e porta anche barra e compattazione.

* Wheel costruito dal repo (`pyproject.toml` e `meshai/__init__.py` a 0.2.10):
  `dist/meshai-0.2.10-py3-none-any.whl` (250 KB).
* Pubblicato sull'hub del PC (`POST /api/releases/publish`) → annunciato a 7
  peer; `GET /api/releases` → `latest=0.2.10`.
* Installato su **PC** (repo + venv), **VM** (`meshai-hub`, `meshai-node`) e
  **box** (`/opt/meshai` dentro il chroot, via `adb root` su
  `192.168.1.74:5555`, poi riavvio di hub e nodo con
  `/data/linux/meshai-hub.sh` e `meshai-node.sh`).
* Stato finale: PC hub `0.2.10` primary/200, VM hub `0.2.10` standby/150, box
  hub `0.2.10` standby/80; nodi tutti `0.2.10`, 3 online su 5 (gli offline sono
  record storici).

## Note operative

* **UDP 8792**: una sola istanza per macchina riceve i beacon. Dove hub e nodo
  convivono, l'unità `meshai-node` ha `After=meshai-hub.service`; se il nodo
  parte prima, l'hub resta in "solo invio" e non vede la LAN (l'elezione del
  ruolo resterebbe senza peer → hub che si crede attivo). Sul box l'ordine è
  garantito da `/data/linux/start.sh` (hub poi nodo).
* **Aggiornamento del box**: il MeshAI del box gira nel chroot
  `/data/local/ubuntu` (venv `/opt/meshai/venv`, home hub `/opt/meshai/hub-home`,
  home nodo `/opt/meshai/home`). Non è visibile via SSH, ma `adb root`
  (`/tmp/platform-tools/adb -s 192.168.1.74:5555`) permette installazione e
  riavvio.
