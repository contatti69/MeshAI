# MeshAI User Guide (English)

**Version**: 0.2.5 · **Language**: English (Italian: [`USER_GUIDE_it.md`](USER_GUIDE_it.md))

> ✅ **Actual state.** Part I — Core LAN is complete at code and test level:
> hub, API, control plane, node agent, CLI, a 10-page GUI and **248 passing
> tests**. You can start MeshAI from source, authenticate a second PC on the LAN
> without a code, create a job and use chat.
>
> ⚠️ **What is not verified yet.** The **T1–T6 two-machine matrix** has not been
> executed: real inference was verified **single-node** on this machine
> (`llama.cpp` with a verified engine pack and a real GGUF: 48 tok/s measured),
> pipeline parallel across two PCs was not. The engine is **`llama.cpp` only**:
> without an installed **engine pack** it is **unavailable**
> (`source="missing-pack"`), jobs fail with `E_BACKEND_UNAVAILABLE` and
> Home/Diagnostics explain the remedy — **there are no simulated answers and no
> demo model**. Federation (Part II) is not implemented.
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
3. Home shows the hub status, the **engine state** (green notice "llama.cpp
   <build> active", or "llama.cpp engine not installed" with the *Install engine*
   button), **"Automatic authentication is on"** (nodes on the same PC or LAN
   authenticate themselves, with no code), an **8-digit pairing code** with QR
   **only for remote connections**, plus the guided 4 steps:
   *Connect your computers → Choose a model → Chat → Diagnostics*.

On every page the engine badge shows the state at a glance: `LLAMA.CPP · <build>`
(active), `LLAMA.CPP NOT INSTALLED` (no pack) or `LLAMA.CPP INSTALLING <n>%`
(download in progress). `meshai start` also prints the engine line at startup and
the hub writes it to the log.

Useful options: `--port 8788`, `--no-browser`, `--home <folder>`.
The GUI listens on `127.0.0.1` **only**: it is not reachable from other PCs and
must not be exposed on the LAN. To use it from another device, use your own VPN
or your own reverse proxy.

Home example with the engine active (screenshot in
[`evidence/home_engine_active_2026-12-05.png`](evidence/home_engine_active_2026-12-05.png)):

```text
MeshAI · hub running
engine: llama.cpp b12977 active
1. Connect your computers → locally: automatic authentication
                             (code only for remote connections)
2. Choose a model      → Installed models: 1
3. Chat                → Open chat
4. Diagnostics         → Run diagnostics
```

## 5. Connecting a second computer (automatic on the LAN)

**On the same LAN (or the same PC) no code is needed.** Start MeshAI on both
computers and the node is authenticated **automatically**, already approved:

```powershell
# on the second PC: no code, no address to remember
meshai node
# → automatic authentication succeeded: node <id> on http://192.168.1.10:8789
```

1. the hub detects the MeshAI node through the availability network (UDP beacon)
   or the **Network** page scan, and hands it a PSK immediately;
2. the node appears on the **Nodes** page as **online and approved**, with OS,
   GPU, VRAM/RAM, measured network and state. Home shows "Automatic
   authentication is on" and the **Connect node** panel lists detected nodes;
3. if the hub is not up yet, the node keeps looking for it and authenticates by
   itself as soon as it appears (no manual step).

For visual confirmation the 6-digit **SAS** is shown on the node home
(`/node/health` and the node page); the **Connect with no code** button in the
panel can also force the link.

### REMOTE connection (web, Internet, VPN)

From outside the network you need the **8-digit code**: it is the only case where
a code is used.

1. on the hub: Home → "Generate a code for a remote node": the code appears
   (valid **5 minutes**, single use) with the QR and the hub fingerprint;
2. on the other PC start the node with the hub address and the code:

   ```powershell
   meshai node --hub http://203.0.113.10:8789 --code 12345678
   # or: meshai pair --hub http://203.0.113.10:8789 --code 12345678
   ```

3. the hub lists the remote node as **pending**; check that both PCs show the
   same **SAS** (6 digits) and click **Approve**: until you approve, the remote
   node **receives no work**;
4. once approved, the node turns **online**.

Rules that matter:

- approve only nodes you are physically looking at or connecting yourself;
- **Revoke** removes access immediately and invalidates the node key;
- a revoked node **never comes back by itself**: it needs a new code and a new
  approval (`E_PAIR_REVOKED`);
- no account, no password: locally the trust anchor is the private LAN; for
  remote connections it is the ephemeral code + PSK + SAS.

If the code expires, generate a new one from Home. The local automatic flow is
verified by the real E2E smoke; the remote procedures are covered by integration
and security tests (not on two physical PCs).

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
binaries) the engine is **unavailable** (`source="missing-pack"`) and jobs fail
with `E_BACKEND_UNAVAILABLE`. At startup the hub downloads, verifies with
`sha256` and activates on its own the pack pinned for your platform; you can also
press *Install engine* on Home. **There are no simulated answers and no demo
model** to wait it out: you can download and import GGUF files, but real
inference requires the engine. Models with architectures other than `llama`
(Qwen, Gemma, Phi…) store metadata under their own architecture prefix and are
re-read at startup if they were imported by an older version; without that the
planner refused the job with `E_MODEL_META_MISSING`.

## 7. Chat

1. **Chat** page → pick a model → type;
2. the answer streams; **Stop** interrupts it and you can regenerate;
3. parameters: system prompt, temperature, top_p, max tokens, stop, seed;
4. the header shows **which topology** you are running on (single or PP, how
   many stages) and a link to the job details.

Chat uses the same engine as the API: if chat answers, `/v1` works too. If the
engine is not installed the chat stops with `E_BACKEND_UNAVAILABLE` and
Home/Diagnostics explain the remedy: MeshAI never invents an answer.

From a terminal (the id is the one shown by `meshai models list`):

```powershell
meshai chat --model <model-id> "Explain MeshAI in two sentences." --stream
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

With a real engine and a GGUF model metrics are `source=measured`: on this
machine, single-node with Qwen2.5-3B-Instruct Q4_K_M, **48 tok/s** were measured.
If the engine is missing or a value cannot be measured it stays `null`, never
invented. Remember: no speedup is guaranteed. Pipeline parallel across two slow
PCs on Wi-Fi can be slower than single-node, and the distributed setup has not
been measured yet.

## 10. Diagnostics

**Diagnostics** page with traffic lights and a copyable remedy for:

| Check | What a red light means | Typical remedy |
|---|---|---|
| Ports 8788/8789/8790 | another app holds the port | close it or change the port in Settings |
| Control plane | it is on `loopback`: no other PC can pair | set `control_host = lan` on a trusted network |
| Firewall | the node is unreachable on the LAN | allow Python/MeshAI on the private network |
| Pairing | missing PSK or revoked node | locally restart the node (auto-auth); for remote generate a code and approve |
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
| `E_PAIR_CODE_REQUIRED` | "A remote connection requires the 8-digit code" | generate a code from Home and use `meshai pair --code` |
| `E_PAIR_LOCAL_ONLY` | "Automatic authentication is limited to local connections" | from outside the network use the code |
| `E_PAIR_REVOKED` | "This node was revoked" | the owner must generate a new code and approve it |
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

## 13. Local network scan

The **Network** page finds every device on your LAN, checks **whether MeshAI is
running** on it and measures the latency to each one. The table is **sorted by
descending speed**: the first row is the fastest connection.

1. Open **Network** from the menu: the scan starts by itself (you can run it
   again with **Scan the network**).
2. Each row shows IP, host name (when resolvable), MAC, latency measured with
   TCP to the MeshAI ports (8789/8790) or with ICMP `ping` for hosts without
   MeshAI, the MeshAI role (`hub`/`node`) and version; for already-paired nodes
   also CPU, GPU and RAM from the manifest.
3. Unreachable hosts are hidden: the **Show N unreachable** button lists them at
   the bottom.
4. From the terminal: `meshai scan`, `meshai scan --all`, `meshai scan --cidr
   192.168.1.0/24 --json`.

The scan never leaves your LAN: no Internet access, no telemetry. If you have
several subnets (e.g. Wi-Fi + Ethernet + VPN), only the one used for the main LAN
is scanned by default; use `--cidr` for the others.

## 14. Privacy: what leaves your computer

- **Nothing**: in `lan` mode MeshAI does not contact the Internet, sends no
  telemetry and creates no account.
- The **LAN scan** only contacts the private addresses of your network
  (MeshAI ports and, where needed, ping): no external DNS, no Internet
  access.
- Model downloads happen only when you ask, with the license shown first.
- DB, logs and reports stay on your PC and can be exported or deleted.
- Declared caveat: prompt data travels **unencrypted** between your PCs during
  distributed inference. That is acceptable on a trusted LAN; on shared Wi-Fi use
  a tunnel (Settings → `rpc_transport = tunnel`).
  Details: [`../SECURITY.md`](../SECURITY.md).

## 15. Uninstalling

**From source**: deactivate the venv and delete `.venv/`. User data stays in the
README paths; remove it only if you want to.

**From installers** (when produced): the uninstaller removes the program and
services but **not** your data (DB, logs, models) without explicit confirmation.
To remove everything: "delete my data" option, or delete the folders listed in
the README.

## 16. Where to get help

- Project status and limitations: [`../README.md`](../README.md)
- Tests, real results and limits: [`TESTING.md`](TESTING.md)
- Architecture and ports: [`ARCHITECTURE.md`](ARCHITECTURE.md)

## 17. Availability network

The **Network** page also shows the **Availability network** section: every
MeshAI instance announces its resources on the LAN (CPU/RAM/GPU, engine, running
jobs, version) and receives those of the other peers. No pairing is needed: the
network forms by itself with a UDP beacon on port 8792 (5 s interval, peers
disappear after 20 s). After a scan, discovered MeshAI peers automatically join
the availability network.

- "Peers on the network" = instances heard on the LAN; "Paired nodes" = nodes
  registered in the hub with status and resources from the manifest.
- The hub also uses the availability network to **authenticate by itself** the
  MeshAI nodes on the LAN that are not paired yet: that is how automatic
  authentication works (no code); Home states it.
- Every paired node receives the availability update in the heartbeat response.
- Disable with `network.availability = false` (restart required). No prompts, no
  secrets: only hardware and status.
- The top bar always shows the **local node name** (e.g.
  "local node: hub (DESKTOP-…").

## 18. Automatic updates and LAN releases

When the hub publishes a new release or patch, **every hub on the local network
sees it** (announcement in the availability beacon) and **paired nodes** receive
the notice in the heartbeat.

1. The administrator publishes the release on the hub:
   `meshai release publish 0.2.5 --artifact dist\meshai-0.2.5-py3-none-any.whl --channel patch --notes "…"`.
2. Home shows "New release X available"; `meshai release list` shows version,
   channel, sha256 and status.
3. With `updates.mode = stage` (default) every node **automatically downloads and
   verifies** the artifact from the LAN (mandatory `sha256`) and stages it; with
   `updates.mode = install` it installs it and reports that a restart is needed.
   `meshai update status` and `meshai update apply` give manual control.
4. An unverified artifact is never applied. `meshai release unpublish <version>`
   withdraws a release.
5. The PC **always keeps a copy** of the release in
   `%LOCALAPPDATA%\MeshAI\release-copies\<version>\` and in `latest\`
   (artifact + `SHA256SUMS.txt` + `release.json`): the package to reinstall
   or redistribute on the LAN.

## 19. Autostart and desktop icon

```bash
meshai install        # autostart at logon + desktop icon
meshai uninstall      # removes both (data and models stay)
```

On Windows autostart is a logon task (Task Scheduler) and, if corporate policies
block it, a shortcut in the profile Startup folder: either way MeshAI starts
without a console. The desktop icon opens the hub in the browser. The Windows
installer creates the desktop icon and the hub autostart **by default**; on
Linux/macOS a `.desktop`/`MeshAI.command` entry is created.

- Protocol and error codes: [`PROTOCOL.md`](PROTOCOL.md)
- Security: [`../SECURITY.md`](../SECURITY.md)
