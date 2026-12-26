# local_ai (Basalt + ngrok)

Run **Qwen4-35B-A3B** on a Windows laptop or desktop with native **[Basalt](https://github.com/jesdga95/basalt)**. The same Windows host runs the **ngrok** agent and a **Prometheus agent**. Open WebUI lives in the **local-ui** project and reaches Basalt through the reserved ngrok URL, so laptop ↔ desktop does not require changing Open WebUI.

```
Cursor / Open WebUI ──HTTPS──► ngrok (this Windows host) ──► Basalt :8080
Prometheus agent ──remote_write──► local-ui Prometheus
```

Profiles bind to `127.0.0.1` by default. When `BASALT_API_KEY` is set, serve also listens on `0.0.0.0` so Podman ngrok/agent can reach the host. Never expose a non-loopback bind without the API key.

---

## Architecture

| Role | Where | How |
| --- | --- | --- |
| Inference (Qwen / Basalt) | Laptop or desktop (Windows + NVIDIA) | `.\start.ps1 serve` or `serve --detach` |
| ngrok + Prometheus agent | Same Windows host (Podman) | started by `serve` after the model loads; `ngrok-up` restarts the stack |
| Open WebUI / Grafana | local-ui project | gateway `/chat/` and `/monitor/` |

---

## Part 1 — Windows: Basalt + Qwen4-35B-A3B

Self-contained, zero-install Windows x64 setup. Only the thin launcher scripts and JSON configs are tracked in git. Everything else—portable `uv.exe`, PSF-signed portable Python 3.12, the Basalt release binary and its `.venv`, CUDA 13 cuBLAS DLLs, Hugging Face caches, and `.basalt` model files—is downloaded locally inside this folder and gitignored.

### Tracked vs downloaded

**Tracked:** `.gitignore`, `versions.json`, `start.ps1`, `run.py`, `configs/*.json` profile configs, `docker-compose.yml`, `policy.yaml`, `.env.example`, this README.

**Downloaded / generated (gitignored):** `.tools/`, `.runtime/`, `.cache/`, `models/`, `logs/`, `local.env`, `.env`, and Basalt usage counters (`configs/*.totals.json`).

Copy `.env.example` → `.env` and set secrets: `HF_TOKEN`, `NGROK_AUTHTOKEN`, and `BASALT_API_KEY` (a shared secret **you invent**). Optional per-machine overrides (e.g. `BASALT_PROFILE`) can go in gitignored `local.env`.

**To uninstall Windows runtime:** delete this folder (and optionally `%USERPROFILE%\.cache\basalt`). Nothing is added to `PATH`, the registry, or Program Files.

### Prerequisites (Windows)

- **OS:** Windows 10 1903+ or Windows 11 (x64)
- **GPU:** NVIDIA Blackwell (RTX 50-series, compute capability `sm_120`)
- **NVIDIA Driver:** R580 or newer (`nvidia-smi`)
- **Disk space:** ~40 GB free for one model pack + runtime/cache, or ~70 GB if keeping both `nvfp4` and `stq-16gb`
- **Podman Desktop** for ngrok and the Prometheus agent (`podman machine`)

You do **not** need a system Python, `uv`, or the NVIDIA CUDA Toolkit for Basalt itself.

### First-time setup (laptop or desktop)

```powershell
cd D:\workspace\local_ai
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned   # once, if scripts are blocked
.\start.ps1 setup
.\start.ps1 doctor
.\start.ps1 profiles
.\start.ps1 download
```

Preview VRAM/RAM placement, then start locally:

```powershell
.\start.ps1 serve --plan
.\start.ps1 serve
```

Wait until `/health` reports `"loaded": true`. After the model is loaded, `serve` starts the ngrok / Prometheus agent compose stack. If that stack cannot start, `serve` prints why and keeps Basalt running locally. Foreground serve: `Ctrl+C` to stop Basalt and the compose stack.

### Background serve (close the terminal)

```powershell
.\start.ps1 serve --detach
# alias: .\start.ps1 serve-bg
```

Wait until the command prints that the model is loaded and the compose stack status, then close the PowerShell window. Basalt and the compose stack keep running.

```powershell
.\start.ps1 serve-status
.\start.ps1 serve-logs
.\start.ps1 serve-stop
```

`serve` starts Basalt, then the compose stack once `/health` is loaded. `serve-stop` stops Basalt and the local-ai compose stack (`ngrok`, Prometheus agent). If Basalt is already running, a second `serve` starts the compose stack when it is down, or reports that it is already up. A stale PID is cleared and serve starts again. `serve-status` prints PID, `/health`, and compose container state.

Every serve run writes `logs/serve-YYYYMMDD-HHMMSS.log` and refreshes `logs/serve-latest.log`. Request summaries (`[server] s1 done pp=...`) are included because profiles set `"request-lines": true`. The Basalt engine log path is recorded in the launcher log.

### `BASALT_API_KEY` (shared secret)

`BASALT_API_KEY` is a password **you invent** so Open WebUI, Cursor, and the ngrok policy can authenticate.

1. Create one, e.g. `[guid]::NewGuid().ToString('N')`
2. Store it in gitignored `.env`
3. Serve loads it automatically (`api-key=on` in the log; the key is never printed)
4. Reuse the same value in local-ui `.env` and Cursor

### Daily Basalt commands

```powershell
.\start.ps1 serve
.\start.ps1 serve --detach
.\start.ps1 serve-status
.\start.ps1 serve-logs
.\start.ps1 serve-stop
.\start.ps1 serve --profile desktop
.\start.ps1 serve --no-download
.\start.ps1 serve --plan
.\start.ps1 profiles
.\start.ps1 doctor
.\start.ps1 setup
.\start.ps1 setup --force
.\start.ps1 upgrade --latest
.\start.ps1 clean
```

### Profiles

All profiles expose model alias `qwen4`, `vision: "dynamic"`, and `"request-lines": true`.

| Profile | Target hardware | Model pack | Context | KV cache | `kv-resident` | `ple-io` | Slots |
| --- | --- | --- | ---: | --- | ---: | --- | ---: |
| `desktop` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 262,144 (256K) | `int8` | full VRAM | `ram` | 1 |
| `desktop-1m` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 1,048,576 (1M) | `nvfp4` | full VRAM | `ram` | 1 |
| `desktop-multiagent` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 262,144 (256K) | `int8` | pooled VRAM | `ram` | 4 |
| `laptop` | RTX 5080 Laptop (16 GB) / 32 GB RAM | `stq-16gb` (26.6 GB) | 131,072 (128K) | `nvfp4` | 32,768 | `direct` | 1 |
| `laptop-nvfp4` | RTX 5080 Laptop (16 GB) / 32 GB RAM | `nvfp4` (34.4 GB) | 131,072 (128K) | `nvfp4` | 20,480 | `direct` | 1 |

I accidentally typed "4 wait 1" for desktop-1m slots - fix that.

Profile selection: `--profile`, then `BASALT_PROFILE` / `local.env`, then `nvidia-smi` (`>= 24 GiB` → `desktop`, else `laptop`).

### Verify Basalt locally

```powershell
Invoke-RestMethod -Method Get -Uri 'http://127.0.0.1:8080/health'
```

```powershell
$body = @{
    model    = 'qwen4'
    messages = @(@{ role = 'user'; content = 'Reply with exactly: Basalt is ready.' })
    max_tokens = 32
} | ConvertTo-Json -Depth 4

Invoke-RestMethod -Method Post `
    -Uri 'http://127.0.0.1:8080/v1/chat/completions' `
    -ContentType 'application/json' `
    -Headers @{ Authorization = "Bearer $env:BASALT_API_KEY" } `
    -Body $body | ConvertTo-Json -Depth 6
```

Load `BASALT_API_KEY` from `.env` into the shell before the chat call. The serve log prints `api-key=on` and never the key itself.

---

## Part 2 — ngrok + metrics agent (same Windows host)

```powershell
.\start.ps1 serve --detach
.\start.ps1 ngrok-status
.\start.ps1 ngrok-up
.\start.ps1 ngrok-stop
```

`serve` / `serve --detach` starts the compose stack after the model is loaded. `ngrok-up` does the same without restarting Basalt: it starts the Podman machine if needed, pulls `linux/amd64` images, renders a gitignored traffic policy that requires `Authorization: Bearer <BASALT_API_KEY>`, hides `/metrics` on the public URL, and starts the Prometheus agent when `PROMETHEUS_REMOTE_WRITE_URL` is set. Compose pins `platform: linux/amd64` because this stack runs on Windows x64. That scrape is the default GPU collector: while serve is loaded, Basalt `/metrics` includes GPU memory, utilization, temperature, and power (`basalt_gpu_*`), and the agent ships those series with the rest of the `basalt` job.

If compose cannot start (missing `.env` values, Podman, or a container that exits), `serve` prints a notification and leaves Basalt running locally.

Switch laptop ↔ desktop: `serve-stop` on the old host, then `serve` on the new host. Open WebUI keeps `NGROK_URL`. `ngrok-stop` still stops only the compose stack.

### Security baseline

- Keep `NGROK_AUTHTOKEN` and `BASALT_API_KEY` only in gitignored `.env`.
- ngrok denies requests without the Bearer token before they reach Basalt.
- `/metrics` is scraped locally by the Prometheus agent (not published through ngrok).
- GPU memory, utilization, temperature, and power are sampled on this Windows host and exported as `basalt_gpu_*` on `/metrics`.

---

## Cursor configuration

1. Start Basalt with `serve --detach` (this also starts ngrok after the model loads).
2. In Cursor → Settings → Models:
   - Add model name `qwen4`
   - OpenAI API Key: `BASALT_API_KEY`
   - Override Base URL: `NGROK_URL` plus `/v1`
   - Disable other models you do not want to use

---

## Open WebUI

Open WebUI runs in the local-ui project and uses `OPENAI_API_BASE_URL=${NGROK_URL}/v1`. After Basalt is loaded, use model `qwen4`.

---

## Troubleshooting

- **Scripts disabled:** `powershell -ExecutionPolicy Bypass -File .\start.ps1 setup`
- **WinError 4551 / Application Control blocked `basalt.exe`:** Smart App Control is enforcing and the installed Basalt build cannot load. Run `.\start.ps1 setup` so the pinned release in `versions.json` is installed. Code Integrity event 3077 names the blocked file.
- **Missing cuBLAS DLLs:** `.\start.ps1 setup --force`
- **Out of VRAM (16 GB laptop):** prefer `laptop` / `stq-16gb`
- **Detached serve died:** `.\start.ps1 serve-logs` and `logs/serve-latest.log`. `serve-stop` still tears down leftover ngrok / Prometheus agent containers.
- **Compose stack did not start with serve:** read the `[serve] compose stack...` lines. Common causes are missing `NGROK_AUTHTOKEN` / `NGROK_URL` / `BASALT_API_KEY`, Podman not installed, or a container that exits immediately. Then run `.\start.ps1 ngrok-status`.
- **ngrok 401:** send `Authorization: Bearer <BASALT_API_KEY>`
- **ngrok cannot reach Basalt:** confirm serve is loaded and listening; Podman uses `host.docker.internal:8080`
- **Prometheus agent has no `basalt_*` series:** confirm `PROMETHEUS_REMOTE_WRITE_URL` and that local-ui Prometheus accepts remote_write on `:9090`. From the Windows Podman agent use `host.docker.internal` or the monitor Pi LAN IP, not `127.0.0.1`.
- **Grafana GPU panels are empty:** confirm serve is loaded, then check that local `/metrics` (Bearer `BASALT_API_KEY`) contains `basalt_gpu_utilization_ratio`, `basalt_gpu_temperature_celsius`, and `basalt_gpu_power_watts`.
