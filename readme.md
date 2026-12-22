# local_ai (Basalt + Open WebUI + ngrok)

Run **Qwen4-35B-A3B** on a Windows laptop or desktop with native **[Basalt](https://github.com/jesdga95/basalt)**, and expose it to **Cursor** and a browser UI via a **Raspberry Pi** that hosts Open WebUI + ngrok.

```
Cursor ──HTTPS──► ngrok (Pi) ──LAN──► Basalt :8080 (laptop or desktop)
Browser ─────────► Open WebUI (Pi) ──LAN──► Basalt :8080
```

Switch which Windows machine is active by changing `BASALT_URL` in the Pi `.env`.

---

## TODO

* Task 1 — Persist serve logs to a file
	* Update E:\workspace\local_ai so every .\start.ps1 serve run writes operator logs to a file, not only the terminal.
	* In run.py cmd_serve, tee Basalt stdout/stderr to a rotating log under a gitignored folder such as logs/serve-YYYYMMDD-HHMMSS.log, and keep a logs/serve-latest.log pointer or copy.
	* Capture the same [server] lines now shown in the console, including s1 done request summaries (pp, tg, acc, dl, ttft, end). If Basalt only prints those when "request-lines": true, enable that in the profile configs.
	* Also record the existing engine log path ([server] engine log: ...) in the launcher log so later analysis can join console summaries with ~/.cache/basalt/<id>/engine.log.
	* Redact secrets: do not write --api-key values to the console or the log. Print api-key=on instead of the key.
	* Keep foreground serve echoing to the terminal. Document the log path in readme.md.
	* Verify by starting serve, sending one request, stopping, and confirming the request summary is in the log file with the API key absent.
* Task 2 — Run the server in the background without an open terminal
	* Add start/stop/status/logs commands so Basalt can keep serving after the PowerShell window closes.
	* Add .\start.ps1 serve --detach (or serve-bg) that launches the same Basalt command detached on Windows, writes PID to .runtime/serve.pid, and redirects stdout/stderr to the Task 1 log file.
	* Add .\start.ps1 serve-status, .\start.ps1 serve-stop, and .\start.ps1 serve-logs (follow the latest log). Status should check the PID and GET /health.
	* Refuse a second start if the PID is alive and health is OK. If the PID is stale, clear it and start.
	* Load BASALT_API_KEY from gitignored .env for LAN serve so the key does not need to be typed on the command line.
	* Update readme.md: wait for loaded//health, then the terminal can be closed; stop with serve-stop. Keep foreground serve as the default.
	* Verify: start detached, close the terminal, confirm /health and one chat completion still work, then stop cleanly and confirm the log file contains the request line.

## Architecture

| Role | Where | How |
| --- | --- | --- |
| Inference (Qwen / Basalt) | Laptop or desktop (Windows + NVIDIA) | `.\start.ps1` |
| Open WebUI + ngrok | Raspberry Pi (Docker) | `./start.sh` |

Profiles bind to `127.0.0.1` by default for local-only use; for the Pi you must serve on `0.0.0.0` with an `--api-key`.

---

## Part 1 — Windows: Basalt + Qwen4-35B-A3B

Self-contained, zero-install Windows x64 setup. Only the thin launcher scripts and JSON configs are tracked in git. Everything else—portable `uv.exe`, PSF-signed portable Python 3.12, the Basalt release binary and its `.venv`, CUDA 13 cuBLAS DLLs, Hugging Face caches, and `.basalt` model files—is downloaded locally inside this folder and gitignored.

### Tracked vs downloaded

**Tracked:** `.gitignore`, `versions.json`, `start.ps1`, `run.py`, `configs/*.json`, `docker-compose.yml`, `start.sh`, `.env.example`, this README.

**Downloaded / generated (gitignored):** `.tools/`, `.runtime/`, `.cache/`, `models/`, `local.env`, `.env`.

Copy `.env.example` → `.env` and set secrets: `HF_TOKEN` (Hugging Face), `NGROK_AUTHTOKEN` (ngrok dashboard), and `BASALT_API_KEY` (a shared secret **you invent** — see below). Optional per-machine overrides (e.g. `BASALT_PROFILE`) can go in gitignored `local.env`.

**To uninstall Windows runtime:** delete this folder (and optionally `%USERPROFILE%\.cache\basalt`). Nothing is added to `PATH`, the registry, or Program Files.

### Prerequisites (Windows)

- **OS:** Windows 10 1903+ or Windows 11 (x64)
- **GPU:** NVIDIA Blackwell (RTX 50-series, compute capability `sm_120`)
- **NVIDIA Driver:** R580 or newer (`nvidia-smi`)
- **Disk space:** ~40 GB free for one model pack + runtime/cache, or ~70 GB if keeping both `nvfp4` and `stq-16gb`

You do **not** need Python, `uv`, Docker, or the NVIDIA CUDA Toolkit on Windows for Basalt.

### First-time setup (laptop or desktop)

```powershell
cd D:\workspace\local_ai
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned   # once, if scripts are blocked
.\start.ps1 setup      # download Basalt binary, .venv, and cuBLAS DLLs
.\start.ps1 doctor     # check GPU/driver/runtime health
.\start.ps1 profiles   # list profiles and which model packs are installed
.\start.ps1 download   # download the model pack for the auto-selected profile
```

Or download a pack explicitly:

```powershell
.\start.ps1 download --pack nvfp4      # desktop / shared (~34.4 GB)
.\start.ps1 download --pack stq-16gb   # laptop 16 GB (~26.6 GB)
```

Preview VRAM/RAM placement, then start locally:

```powershell
.\start.ps1 serve --plan   # print VRAM/RAM placement and exit (no load)
.\start.ps1 serve          # start the local API (127.0.0.1)
```

Wait until the console prints `loaded`. Press `Ctrl+C` to stop.

### `BASALT_API_KEY` (shared secret)

`BASALT_API_KEY` is **not** a key from Basalt, Hugging Face, or ngrok. It is a password **you invent** so Open WebUI and Cursor can authenticate to your Basalt server.

1. **Create one** — any long random string, e.g. in PowerShell:
   ```powershell
   [guid]::NewGuid().ToString('N')
   ```
2. **Store it** in the repo-root `.env` (from `.env.example`):
   ```env
   BASALT_API_KEY=<your-secret>
   ```
   The Pi compose stack reads this as Open WebUI’s `OPENAI_API_KEY`.
3. **Pass the same value** when serving on the LAN (Windows does not auto-inject it; Basalt forbids putting `api-key` in JSON configs):
   ```powershell
   .\start.ps1 serve -- --host 0.0.0.0 --api-key <your-secret>
   ```
4. **Reuse it** in Cursor → Settings → Models → OpenAI API Key.

Use one shared value everywhere (Windows `--api-key`, Pi `.env`, Cursor).

### Serve for the Raspberry Pi (LAN)

Profiles keep `"host": "127.0.0.1"` for local-only use. When Open WebUI / ngrok on the Pi must reach this machine:

```powershell
.\start.ps1 serve -- --host 0.0.0.0 --api-key <your-BASALT_API_KEY>   # LAN listen + require API key
```

- Allow TCP **8080** from the Pi in Windows Firewall.
- `BASALT_API_KEY` in the Pi `.env` must match the `--api-key` above.
- Never expose `0.0.0.0` without `--api-key`.

### Daily Basalt commands

```powershell
.\start.ps1 serve                                         # start with auto profile (or BASALT_PROFILE)
.\start.ps1 serve --profile <selected profile from below> # start a specific profile
.\start.ps1 serve --no-download                           # fail if model missing (no auto-download)
.\start.ps1 serve --profile <selected profile from below> --plan  # VRAM/RAM plan only
.\start.ps1 serve -- --port 8090                          # override listen port
.\start.ps1 profiles                                      # list profiles / pack status
.\start.ps1 doctor                                        # host + basalt doctor
.\start.ps1 setup                                         # install/repair runtime if missing
.\start.ps1 setup --force                                 # reinstall Basalt + cuBLAS
.\start.ps1 upgrade --latest                              # upgrade to newest Basalt release
.\start.ps1 upgrade --basalt-version v0.9.1               # install a pinned Basalt tag
.\start.ps1 clean                                         # delete .cache/
.\start.ps1 clean --runtime                               # delete .cache/ + .runtime/
.\start.ps1 clean --include-models                        # also delete models/
```

### Profiles

All profiles expose model alias `qwen4` and `vision: "dynamic"`.

| Profile | Target hardware | Model pack | Context | KV cache | `kv-resident` | `ple-io` | Slots |
| --- | --- | --- | ---: | --- | ---: | --- | ---: |
| `desktop` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 262,144 (256K) | `int8` | full VRAM | `ram` | 1 |
| `desktop-1m` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 1,048,576 (1M) | `nvfp4` | full VRAM | `ram` | 1 |
| `desktop-multiagent` | RTX 5090 (32 GB) / 96 GB+ RAM | `nvfp4` (34.4 GB) | 262,144 (256K) | `int8` | pooled VRAM | `ram` | 4 |
| `laptop` | RTX 5080 Laptop (16 GB) / 32 GB RAM | `stq-16gb` (26.6 GB) | 131,072 (128K) | `nvfp4` | 32,768 | `direct` | 1 |
| `laptop-nvfp4` | RTX 5080 Laptop (16 GB) / 32 GB RAM | `nvfp4` (34.4 GB) | 131,072 (128K) | `nvfp4` | 20,480 | `direct` | 1 |

Profile selection (highest priority first):

1. `--profile <name>`
2. `BASALT_PROFILE` env or gitignored `local.env`
3. Auto via `nvidia-smi`: `>= 24 GiB` → `desktop`, else `laptop`

### Verify Basalt locally

```powershell
Invoke-RestMethod -Method Get -Uri 'http://127.0.0.1:8080/health'
```

OpenAI-compatible chat (localhost; use a placeholder key if no `--api-key`):

```powershell
$body = @{
    model    = 'qwen4'
    messages = @(@{ role = 'user'; content = 'Reply with exactly: Basalt is ready.' })
    max_tokens = 32
} | ConvertTo-Json -Depth 4

Invoke-RestMethod -Method Post `
    -Uri 'http://127.0.0.1:8080/v1/chat/completions' `
    -ContentType 'application/json' `
    -Body $body | ConvertTo-Json -Depth 6
```

### Copying models between desktop and laptop

Copy the `.basalt` file into `models\` on the other machine:

- Desktop: `Qwen4-35B-A3B-NVFP4.basalt` (`nvfp4`)
- One shared file for both: use `nvfp4` on the laptop with `--profile laptop-nvfp4`
- Confirm with `.\start.ps1 profiles` or `.\start.ps1 download --pack nvfp4 --verify`

---

## Part 2 — Raspberry Pi: Open WebUI + ngrok

### Prerequisites (Pi)

- Docker with Compose plugin (`docker compose`) or `docker-compose`
- This repo cloned (or synced) onto the Pi
- Network path from the Pi to the Windows machine on TCP 8080

### Configure `.env`

```bash
cp .env.example .env
```

Edit values:

```env
Openwebui_Port=3000
NGROK_AUTHTOKEN=<your ngrok authtoken>
NGROK_URL=https://professed-overfill-antsy.ngrok-free.dev
BASALT_URL=http://192.168.1.50:8080
BASALT_API_KEY=<shared secret you invent; must match Windows --api-key>
HF_TOKEN=<huggingface token for Windows model downloads>
```

`BASALT_API_KEY` is the shared secret from the section above — invent it once, put it here, and pass the same string as Basalt `--api-key` on Windows.

`HF_TOKEN` is used by `.\start.ps1 download` on Windows (`run.py` loads `.env`). The Pi compose stack ignores it.

`BASALT_URL` is the Windows host currently running Basalt (laptop **or** desktop). Change this one value to switch backends; then restart:

```bash
./start.sh restart
```

Open WebUI is configured with `ENABLE_PERSISTENT_CONFIG=false` so a new `BASALT_URL` / `BASALT_API_KEY` is picked up on container restart.

### Start / stop

```bash
chmod +x start.sh
./start.sh up        # default if you omit the command
./start.sh status
./start.sh logs
./start.sh logs ngrok
./start.sh down
```

- **Open WebUI:** `http://<pi-ip>:3000` (or `localhost:3000` on the Pi)
- **ngrok:** publishes `NGROK_URL` → `BASALT_URL`. Auth is Basalt’s `--api-key` / `BASALT_API_KEY` (not ngrok OAuth). Free-plan browsers may see the ngrok interstitial once.

### Security baseline

- Keep `NGROK_AUTHTOKEN` and `BASALT_API_KEY` only in gitignored `.env`.
- Always pair LAN/ngrok exposure with Basalt `--api-key`.
- Prefer a reserved ngrok domain and/or ngrok edge auth if you need tighter public access.

---

## Cursor configuration

1. Start Basalt on Windows with `--host 0.0.0.0 --api-key ...`.
2. Start the Pi stack (`./start.sh up`). Public URL is `NGROK_URL`.
3. In Cursor → Settings → Models:
   - Add model name `qwen4`
   - OpenAI API Key: the same value as `BASALT_API_KEY`
   - Override Base URL: `https://professed-overfill-antsy.ngrok-free.dev/v1`
   - Disable other models you do not want to use

---

## Open WebUI

Open WebUI talks to Basalt over the LAN (`OPENAI_API_BASE_URL=${BASALT_URL}/v1`). It does not go through ngrok. After Basalt is loaded, use model `qwen4` in the UI.

---

## Upgrading and maintenance

**Basalt (Windows):**

```powershell
.\start.ps1 upgrade --latest
# or pin in versions.json then serve/setup on each machine after git pull
.\start.ps1 clean                 # .cache/
.\start.ps1 clean --runtime       # .cache/ + .runtime/
.\start.ps1 clean --include-models
```

**Pi stack:** `./start.sh down` / `./start.sh up`, or `docker compose pull && ./start.sh up` to refresh images.

---

## Troubleshooting

### Windows / Basalt

- **Scripts disabled:** `powershell -ExecutionPolicy Bypass -File .\start.ps1 setup`, or `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- **Missing cuBLAS DLLs:** `.\start.ps1 setup --force`.
- **Outdated driver:** update to R580+, then `.\start.ps1 doctor`.
- **Out of VRAM (16 GB laptop):** prefer `laptop` / `stq-16gb`; try `--drafter mtp`; lower `max-context` or `kv-resident` (min `20480`); raise `vram-reserve-mib`.
- **Commit charge / pin memory:** keep laptop profiles on `"ple-io": "direct"`, close heavy apps, or grow the page file.
- **TDR during long prefills:** raise `TdrDelay` under `HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers` and reboot.
- **HF download interrupted:** re-run `.\start.ps1 download`. Set `HF_TOKEN` in gitignored `.env` (see `.env.example`); or set `$env:HF_TOKEN` for the current shell only.

### Pi / compose / LAN

- **Open WebUI cannot reach models:** confirm Basalt is listening on `0.0.0.0:8080`, `BASALT_URL` is correct from the Pi (`curl "$BASALT_URL/health"`), and `BASALT_API_KEY` matches `--api-key`.
- **ngrok unhealthy / no public URL:** check `NGROK_AUTHTOKEN` and `./start.sh logs ngrok`.
- **Switch laptop ↔ desktop:** update `BASALT_URL` in `.env`, ensure that machine is serving with the shared API key, then `./start.sh restart`.
