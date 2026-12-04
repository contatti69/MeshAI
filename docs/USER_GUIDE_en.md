# MeshAI User Guide (English)

**Version**: 0.1.0 · **Language**: English (Italian: [`USER_GUIDE_it.md`](USER_GUIDE_it.md))

> ✅ **Actual state.** Part I — Core LAN is complete at code and test level:
> hub, API, control plane, node agent, CLI, a 9-page GUI and **157 passing
> tests**. You can start MeshAI from source, pair a second PC, create a job and
> use chat.
>
> ⚠️ **What is not verified yet.** The M2 spike on real hardware has not been
> run: without an installed **engine pack** the engine is `mock` (simulated,
> `source=simulated`) and chat answers with the `demo-simulato` model. No real
> tok/s is promised. Federation (Part II) is not implemented and the T1–T6
> two-machine matrix has not been executed.
> Current state: [`../README.md`](../README.md) → "Project status".

---

## 1. What MeshAI is

MeshAI turns the computers on your local network into one AI:

- one PC is the **hub** and serves a local web page (`http://127.0.0.1:8788/`);
- the other PCs join as **nodes** and contribute CPU, RAM and GPU;
- a GGUF model that does not fit on one machine can be split across nodes
  (pipeline parallel), or run on a single PC (single) when it fits;
- you use the chat or the API as if the model ran on one computer.

No accounts, no subscriptions, no cloud. After downloading models, MeshAI works
without an Internet connection.

## 2. Requirements

| Item | Minimum | Recommended |
|---|---|---|
| OS | Windows 10/11, Linux x64, macOS 13+ | Windows 11, recent Linux, macOS on Apple Silicon |
| Python (source install) | 3.11 | 3.13.2 was the verified environment |
| RAM | 8 GB | 16 GB or more |
| Free disk | 10 GB | 50 GB+ (GGUF files are large) |
| Network | wired or stable Wi-Fi LAN | 1 GbE Ethernet between hub and nodes |

Network rules for distribution: pipeline parallel needs ~1 GbE and RTT < 10 ms
on the LAN. On slow Wi-Fi, distributing may be **slower** than single-node: the
app tells you with a measured result, not a promise.

## 3. Installation

Per-OS instructions:

- [INSTALL_WINDOWS.md](INSTALL_WINDOWS.md)
- [INSTALL_LINUX.md](INSTALL_LINUX.md)
- [INSTALL_MACOS.md](INSTALL_MACOS.md)

Today the only verified installation is **from source**:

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

Per-OS installers are planned and scripted in `packaging/`, but **no build was
produced or signed** in this environment.

## 4. First start

1. start MeshAI:

   ```powershell
   meshai start
   # or from source, without installing the command:
   python -m meshai start
   ```

2. the browser opens `http://127.0.0.1:8788/`;
3. Home shows the hub status, a "simulated engine active" warning when relevant,
   "No node connected", an **8-digit pairing code** and a QR, plus the guided
   4 steps: *Connect a computer → Choose a model → Chat → Diagnostics*.

Useful options: `--port 8788`, `--no-browser`, `--home <folder>`.
The GUI listens on `127.0.0.1` **only**: it is not reachable from other PCs and
must not be exposed on the LAN. To use it from another device, use your own VPN
or your own reverse proxy.

Verified Home example (screenshot in [`evidence/home.png`](evidence/home.png)):

```text
MeshAI 0.1.0 · hub running
Warning: simulated engine active (no real model)
1. Connect a computer  → Generate pairing code
2. Choose a model      → Installed models: 1
3. Chat                → Open chat
4. Diagnostics         → Run diagnostics
```

## 5. Pairing a second computer

1. on the hub: Home → "Connect a computer": the 8-digit code appears (valid for
   **5 minutes**) together with the QR;
2. on the other PC start the **headless node** (it has no GUI of its own),
   passing the hub address and optionally the code:

   ```powershell
   meshai node --hub http://192.168.1.10:8789
   # or explicit pairing, then start the node:
   meshai pair --code 12345678 --hub http://192.168.1.10:8789
   meshai node
   ```

3. the hub lists the node as **pending**; check that both PCs show the same
   **SAS** (6-digit code) and click **Approve**;
4. the node turns **online** with OS, GPU, VRAM/RAM, measured network and state.

Rules that matter:

- approve only nodes you are physically looking at;
- a pending node **receives no work**;
- **Revoke** removes access immediately and invalidates the node key;
- no account and no password: security is the ephemeral code plus the PSK.

If the code expires, generate a new one from Home. The flow is verified in
loopback by the E2E smoke, not on two physical PCs.

## 6. Choosing a model

1. **Models** page → curated catalog or **Import GGUF** for a file you already
   have;
2. before downloading you see **license**, size, required disk space and the
   memory estimate per node: `fits`, `does not fit (missing X GB)` or
   `not declared` (when GGUF metadata is missing);
3. downloads can be **paused** and **resumed**; the file is verified with
   `sha256` and a corrupted file is rejected;
4. models live in the folder configured in Settings (see the README for per-OS
   defaults), with a `.json` sidecar recording hash, source and license.

Practical advice: start with a 3B–8B model quantized as **Q4_K_M**. A model that
does not fit is exactly where MeshAI helps: the planner proposes a distributed
topology.

**Honest note**: without a verified **engine pack** (`llama-server`/`rpc-server`
binaries) in the `engine/` folder, MeshAI uses the `mock` engine and the
`demo-simulato` model. You can download and import GGUF files, but real inference
requires the engine pack; until then all metrics are simulated.

## 7. Chat

1. **Chat** page → pick a model → type;
2. the answer streams; **Stop** interrupts it and you can regenerate;
3. parameters: system prompt, temperature, top_p, max tokens, stop, seed;
4. the header shows **which topology** you are running on (single or PP, how
   many stages) and a link to the job details.

Chat uses the same engine as the API: if chat answers, `/v1` works too. With the
mock engine the answer is deterministic and marked `source=simulated`: it proves
the flow, not model quality.

From a terminal:

```powershell
meshai chat --model demo-simulato "Explain MeshAI in two sentences." --stream
```

## 8. Jobs and monitoring

**Jobs** page:

- active and past jobs with states (`planned`, `preparing`, `ready`, `running`,
  `stopping`, `stopped`, `completed`, `failed`);
- per stage and per node: assigned layers, device, tok/s, TTFT, VRAM/RAM, network;
- a "why this topology" button with per-node reasons;
- **degradation** clearly shown when the plan changes (e.g. a node dies and the
  job falls back to single-node);
- **Stop** (graceful) and **Kill** (forced): both release VRAM, processes and
  ports on every machine.

From a terminal:

```powershell
meshai jobs list
meshai jobs status <job-id>
meshai jobs stop <job-id>
```

## 9. Measurements and comparison

**Measurements** page:

- single-node baseline (when the model fits on one machine) and distributed run;
- `speedup = distributed tok/s / baseline tok/s`, only when a baseline exists;
- **CSV/JSON** export; history per model and topology;
- without a baseline the UI says **"not comparable"** instead of inventing a
  number;
- unmeasurable values stay `null` with a reason.

With the `mock` engine every metric is `source=simulated`: useful to verify the
pipeline, **not** performance. Remember: no speedup is guaranteed. Pipeline
parallel across two slow PCs on Wi-Fi can be slower than single-node.

## 10. Diagnostics

**Diagnostics** page with traffic lights and a copyable remedy for:

| Check | What a red light means | Typical remedy |
|---|---|---|
| Ports 8788/8789/8790 | another app holds the port | close it or change the port in Settings |
| Control plane | it is on `loopback`: no other PC can pair | set `control_host = lan` on a trusted network |
| Firewall | the node is unreachable on the LAN | allow Python/MeshAI on the private network |
| Pairing | missing or revoked PSK | pair again |
| Engine build | different `build_id` on hub and nodes | install the same engine pack |
| Measured network | high RTT or low bandwidth | use Ethernet, or stay single-node |
| VRAM/RAM | not enough memory for the model | lower ctx or layers on that node |
| Orphan processes | leftovers from a previous job | stop jobs and restart; the lease frees processes |

From a terminal:

```powershell
meshai diag          # exit code 0 healthy, 1 with a reason
meshai diag --json   # machine-readable output
```

**Note**: `meshai diag` calls the hub over HTTP at `127.0.0.1:8788`. If the hub
is not running it answers `E_NODE_OFFLINE`: start `meshai start` first.

## 11. Settings

| Setting | Default | Notes |
|---|---|---|
| GUI port | 8788 | requires restart |
| Models folder | system default | configurable |
| VRAM margin | 0.15 | more margin = more cautious |
| Context (ctx) | 8192 | more ctx = more memory |
| Operation timeout | default | raise it on slow networks |
| Language | Italian | English complete |
| Start at login | off | system service |
| mDNS discovery | off | optional, never required |
| Require RPC tunnel off-LAN | on | do not disable on untrusted networks |

Changes are validated before saving; "Restore defaults" resets everything and a
`config.bak-<date>` backup is created first.

## 12. Common errors and remedies

Every error has a stable code and a copyable remedy.

| Code | What you see | What to do |
|---|---|---|
| `E_PAIR_INVALID` | "Invalid pairing code" | re-check the 8 digits shown by the hub |
| `E_PAIR_EXPIRED` | "Pairing code expired" | generate a new code from Home |
| `E_PAIR_ATTEMPTS` | "Too many pairing attempts" | wait 5 minutes or restart MeshAI on the hub |
| `E_AUTH` | "Missing or invalid node authentication" | pair the node again |
| `E_NODE_NOT_APPROVED` | "Node is not approved by the hub yet" | approve it from the Nodes page |
| `E_NODE_LOST` | "Node unreachable: heartbeat timed out" | check the node is on and on the same network, then restart the job |
| `E_NODE_OFFLINE` | "hub unreachable" (CLI) | run `meshai start` or check the port |
| `E_TIMEOUT` | "Operation timed out" | increase the timeout in Settings or retry |
| `E_VRAM_INSUFFICIENT` | "Not enough VRAM/RAM on the node for the stage" | lower ctx or layers, or use single-node |
| `E_MODEL_META_MISSING` | "Missing GGUF metadata" | re-import the GGUF or download from the catalog |
| `E_CHECKSUM_MISMATCH` | "File sha256 checksum mismatch" | delete the partial file and download again |
| `E_DISK_SPACE` | "Not enough disk space" | free space or change the models folder |
| `E_BUILD_MISMATCH` | "Engine build mismatch" | install the same engine pack on every node |
| `E_RPC_POLICY` | "Incompatible RPC data-plane policy" | align `rpc_transport` on hub and nodes |
| `E_PORT_IN_USE` | "Port already in use" | change the port or free it |
| `E_SOVEREIGNTY` | "The node is closed" | ask the owner to reopen it |
| `E_BACKEND_UNAVAILABLE` | "Inference backend not available" | install an engine pack from Diagnostics |
| `E_QUOTA` | "Node quota exhausted" | quotas are not enforced yet: planned for M9 |
| `E_FEDERATION_DISABLED` | "Federation mode is disabled" | it is Part II, off by design: not needed for LAN |
| `E_NOT_IMPLEMENTED` | "Feature not available in this version" | see `docs/ROADMAP.md` |
| `E_INTERNAL` | "MeshAI internal error" | open Settings → Logs and retry; attach the code |

## 13. Privacy: what leaves your computer

- **Nothing**: in `lan` mode MeshAI does not contact the Internet, sends no
  telemetry and creates no account.
- Model downloads happen only when you ask, with the license shown first.
- DB, logs and reports stay on your PC and can be exported or deleted.
- Declared caveat: prompt data travels **unencrypted** between your PCs during
  distributed inference. That is acceptable on a trusted LAN; on shared Wi-Fi use
  a tunnel (Settings → `rpc_transport = tunnel`).
  Details: [`../SECURITY.md`](../SECURITY.md).

## 14. Uninstalling

**From source**: deactivate the venv and delete `.venv/`. User data stays in the
README paths; remove it only if you want to.

**From installers** (when produced): the uninstaller removes the program and
services but **not** your data (DB, logs, models) without explicit confirmation.
To remove everything: "delete my data" option, or delete the folders listed in
the README.

## 15. Where to get help

- Project status and limitations: [`../README.md`](../README.md)
- Tests, real results and limits: [`TESTING.md`](TESTING.md)
- Architecture and ports: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- Protocol and error codes: [`PROTOCOL.md`](PROTOCOL.md)
- Security: [`../SECURITY.md`](../SECURITY.md)
