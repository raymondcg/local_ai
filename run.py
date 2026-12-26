"""Portable launcher for running upstream Basalt with Qwen4-35B-A3B on Windows."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

ROOT = Path(__file__).resolve().parent
CONFIGS_DIR = ROOT / "configs"
MODELS_DIR = ROOT / "models"
RUNTIME_DIR = ROOT / ".runtime"
BASALT_DIR = RUNTIME_DIR / "basalt"
STATE_FILE = RUNTIME_DIR / "state.json"
CACHE_DIR = ROOT / ".cache"
TMP_DIR = CACHE_DIR / "tmp"
TOOLS_DIR = ROOT / ".tools"
VERSIONS_FILE = ROOT / "versions.json"
DOTENV_FILE = ROOT / ".env"
LOCAL_ENV_FILE = ROOT / "local.env"
LOGS_DIR = ROOT / "logs"
SERVE_PID_FILE = RUNTIME_DIR / "serve.pid"
API_KEY_FILE = RUNTIME_DIR / "basalt.api-key"
SERVE_LATEST_LOG = LOGS_DIR / "serve-latest.log"
ENGINE_LOG_PREFIX = "[server] engine log:"
SKIP_COMPOSE_ENV = "LOCAL_AI_SKIP_COMPOSE"
NGROK_CONTAINER = "local-ai-ngrok"
PROM_CONTAINER = "local-ai-prometheus-agent"
COMPOSE_LOAD_TIMEOUT_SEC = 600
COMPOSE_PLATFORM = "linux/amd64"
COMPOSE_ARCH = "amd64"

DESKTOP_VRAM_THRESHOLD_MIB = 24576
REQUIRED_CUBLAS_DLLS = ("cublas64_13.dll", "cublasLt64_13.dll")
USER_AGENT = "local-ai-basalt-launcher/1.0"


class MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _load_env_file(path: Path, *, override: bool = False) -> None:
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip().lstrip("\ufeff").rstrip("\r")
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        if override or key not in os.environ:
            os.environ[key] = value


def load_local_env() -> None:
    # Shared secrets live in .env (with Pi compose vars). Optional per-machine
    # overrides (e.g. BASALT_PROFILE) go in local.env and win on conflict.
    _load_env_file(DOTENV_FILE)
    _load_env_file(LOCAL_ENV_FILE, override=True)


def load_versions() -> dict[str, Any]:
    return json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))


def find_uv() -> str:
    env_uv = os.environ.get("LOCAL_AI_UV")
    if env_uv and Path(env_uv).is_file():
        return env_uv
    local_uv = TOOLS_DIR / "uv" / "uv.exe"
    if local_uv.is_file():
        return str(local_uv)
    which_uv = shutil.which("uv")
    if which_uv:
        return which_uv
    sys.exit("Error: uv.exe not found. Run this tool via .\\start.ps1.")


def find_python() -> str:
    env_py = os.environ.get("LOCAL_AI_PYTHON")
    if env_py and Path(env_py).is_file():
        return env_py
    local_py = TOOLS_DIR / "python" / "python.exe"
    if local_py.is_file():
        return str(local_py)
    return sys.executable


def basalt_exe_path() -> Path:
    return BASALT_DIR / "bin" / "basalt.exe"


def smart_app_control_enforcing() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\CI\Policy",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")
            return int(value) == 1
    except OSError:
        return False


def is_app_control_block(exc: BaseException) -> bool:
    return os.name == "nt" and getattr(exc, "winerror", None) == 4551


def app_control_blocked_message(exe: Path, exc: BaseException) -> str:
    lines = [
        f"Windows Application Control blocked {exe}.",
        str(exc),
    ]
    if smart_app_control_enforcing():
        lines.append(
            "Smart App Control is On. Unsigned Basalt builds without Microsoft reputation cannot start."
        )
    lines.append(
        "Use a Basalt Windows release that Smart App Control will load "
        f"(pinned {VERSIONS_FILE.name} basalt_version), or turn Smart App Control Off."
    )
    lines.append(
        "Event Viewer: Applications and Services Logs > Microsoft > Windows > "
        "CodeIntegrity > Operational, event 3077."
    )
    return "\n".join(lines)


def detect_gpu() -> tuple[str, int, str] | None:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return None
    try:
        out = subprocess.check_output(
            [smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not out:
        return None
    first = out.splitlines()[0]
    parts = [p.strip() for p in first.split(",")]
    if len(parts) < 3:
        return None
    try:
        vram_mib = int(float(parts[1]))
    except ValueError:
        return None
    return parts[0], vram_mib, parts[2]


def detect_ram_gib() -> float | None:
    if os.name != "nt":
        return None
    try:
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.ullTotalPhys / (1024**3)
    except (AttributeError, OSError):
        return None
    return None


def list_profiles() -> list[str]:
    if not CONFIGS_DIR.is_dir():
        return []
    return sorted(p.stem for p in CONFIGS_DIR.glob("*.json"))


def load_profile_config(profile: str) -> tuple[Path, dict[str, Any]]:
    cfg_path = CONFIGS_DIR / f"{profile}.json"
    if not cfg_path.is_file():
        available = ", ".join(list_profiles()) or "(none)"
        sys.exit(f"Error: unknown profile '{profile}'. Available profiles: {available}")
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"Error: invalid JSON in {cfg_path}: {exc}")
    return cfg_path, data


def resolve_profile(explicit: str | None) -> tuple[str, str]:
    if explicit:
        return explicit, "CLI flag"
    env_profile = os.environ.get("BASALT_PROFILE", "").strip()
    if env_profile:
        return env_profile, "BASALT_PROFILE"
    gpu = detect_gpu()
    if gpu is not None:
        _, vram_mib, _ = gpu
        picked = "desktop" if vram_mib >= DESKTOP_VRAM_THRESHOLD_MIB else "laptop"
        return picked, f"auto ({vram_mib} MiB VRAM)"
    return "laptop", "fallback (no GPU detected)"


def get_profile_model_path(cfg_path: Path, data: dict[str, Any]) -> Path:
    models = data.get("models")
    if not isinstance(models, list) or not models or "model" not in models[0]:
        sys.exit(f"Error: {cfg_path} must define models[0].model")
    raw = Path(models[0]["model"])
    if raw.is_absolute():
        return raw
    return (cfg_path.parent / raw).resolve()


def find_pack_by_filename(versions: dict[str, Any], filename: str) -> tuple[str, dict[str, Any]] | None:
    for key, info in versions.get("packs", {}).items():
        if info.get("filename") == filename:
            return key, info
    return None


def is_setup_current(versions: dict[str, Any], target_version: str | None = None) -> bool:
    expected_version = target_version or versions["basalt_version"]
    if not STATE_FILE.is_file() or not basalt_exe_path().is_file():
        return False
    if not (BASALT_DIR / ".venv").is_dir():
        return False
    for dll in REQUIRED_CUBLAS_DLLS:
        if not (BASALT_DIR / "bin" / dll).is_file():
            return False
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    return (
        state.get("basalt_version") == expected_version
        and state.get("cublas_spec") == versions["cublas_spec"]
        and state.get("python_version") == versions["python_version"]
    )


def download_file(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl:
        result = subprocess.run(
            [curl, "-fSL", "--progress-bar", "-A", USER_AGENT, "-o", str(part), url]
        )
        if result.returncode != 0:
            part.unlink(missing_ok=True)
            sys.exit(f"Error: curl failed ({result.returncode}) downloading {url}")
        part.replace(dest)
        return

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, part.open("wb") as out:
            total_hdr = resp.headers.get("Content-Length")
            total = int(total_hdr) if total_hdr and total_hdr.isdigit() else 0
            downloaded = 0
            last_pct = -1
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = int(downloaded * 100 / total)
                    if pct >= last_pct + 10 or pct == 100:
                        print(f"  {pct:3d}% ({downloaded / (1024**2):.1f} / {total / (1024**2):.1f} MiB)")
                        last_pct = pct
    except urllib.error.HTTPError as exc:
        part.unlink(missing_ok=True)
        sys.exit(f"Error: HTTP {exc.code} downloading {url}: {exc.reason}")
    except urllib.error.URLError as exc:
        part.unlink(missing_ok=True)
        sys.exit(f"Error: failed to download {url}: {exc.reason}")
    part.replace(dest)


def fetch_json(url: str) -> dict[str, Any]:
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if curl:
        result = subprocess.run(
            [
                curl,
                "-fsSL",
                "-A",
                USER_AGENT,
                "-H",
                "Accept: application/vnd.github+json",
                url,
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            sys.exit(f"Error: failed to fetch {url}: {result.stderr.strip()}")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            sys.exit(f"Error: invalid JSON from {url}: {exc}")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError) as exc:
        sys.exit(f"Error: failed to fetch {url}: {exc}")


def run_checked(cmd: list[str], cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    result = subprocess.run(cmd, cwd=cwd, env=env)
    if result.returncode != 0:
        sys.exit(f"Error: command failed with exit code {result.returncode}: {' '.join(cmd)}")


def install_cublas(uv: str, versions: dict[str, Any]) -> None:
    stage = TMP_DIR / "cublas-stage"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)

    spec = versions["cublas_spec"]
    py_exe = find_python()
    print(f"[setup] Fetching CUDA 13 cuBLAS DLLs via {spec}...")
    try:
        run_checked(
            [
                uv,
                "pip",
                "install",
                "--python",
                py_exe,
                "--target",
                str(stage),
                spec,
            ]
        )
        preferred_dir = stage / "nvidia" / "cu13" / "bin" / "x86_64"
        bin_dir = BASALT_DIR / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        for dll in REQUIRED_CUBLAS_DLLS:
            candidate = preferred_dir / dll
            if not candidate.is_file():
                matches = list(stage.rglob(dll))
                if not matches:
                    sys.exit(f"Error: {dll} not found inside {spec} wheel.")
                candidate = matches[0]
            shutil.copy2(candidate, bin_dir / dll)
            print(f"[setup] Copied {dll} -> {bin_dir / dll}")
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def run_setup(
    versions: dict[str, Any],
    *,
    force: bool = False,
    basalt_version: str | None = None,
    run_doctor: bool = True,
) -> int:
    uv = find_uv()
    target_ver = basalt_version or versions["basalt_version"]
    if not force and is_setup_current(versions, target_ver):
        print(f"[setup] Basalt {target_ver} and cuBLAS DLLs are already installed at {BASALT_DIR}")
        return run_basalt_doctor() if run_doctor else 0

    repo = versions["basalt_repo"]
    archive_name = f"basalt-{target_ver}-windows-x64.zip"
    url = f"https://github.com/{repo}/releases/download/{target_ver}/{archive_name}"
    zip_path = TMP_DIR / archive_name
    extract_dir = TMP_DIR / "basalt-extract"

    print(f"[setup] Downloading Basalt {target_ver} ({archive_name})...")
    download_file(url, zip_path)

    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    print(f"[setup] Extracting {archive_name}...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)

    matches = list(extract_dir.rglob("basalt.exe"))
    exe_match = next((m for m in matches if m.parent.name.lower() == "bin"), None)
    if exe_match is None:
        sys.exit(f"Error: bin/basalt.exe not found inside {archive_name}.")
    extracted_root = exe_match.parent.parent

    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    backup_dir = RUNTIME_DIR / "basalt.old"
    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    if BASALT_DIR.exists():
        BASALT_DIR.rename(backup_dir)
    try:
        shutil.move(str(extracted_root), str(BASALT_DIR))
    except Exception:
        if backup_dir.exists() and not BASALT_DIR.exists():
            backup_dir.rename(BASALT_DIR)
        raise
    finally:
        shutil.rmtree(backup_dir, ignore_errors=True)
        shutil.rmtree(extract_dir, ignore_errors=True)
        zip_path.unlink(missing_ok=True)

    if (BASALT_DIR / "pyproject.toml").is_file():
        print("[setup] Syncing Basalt Python server environment (.venv)...")
        run_checked([uv, "sync", "--python", find_python()], cwd=BASALT_DIR)
    else:
        print("[setup] Warning: pyproject.toml not found in Basalt archive; skipping uv sync.")

    install_cublas(uv, versions)

    state = {
        "basalt_version": target_ver,
        "cublas_spec": versions["cublas_spec"],
        "python_version": versions["python_version"],
    }
    STATE_FILE.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    print(f"[setup] Basalt {target_ver} ready at {BASALT_DIR}")

    if run_doctor:
        return run_basalt_doctor()
    return 0


def run_basalt_doctor() -> int:
    exe = basalt_exe_path()
    if not exe.is_file():
        print("[doctor] Basalt is not installed yet. Run: .\\start.ps1 setup")
        return 1
    print(f"[doctor] Running {exe.name} doctor...")
    try:
        return subprocess.run([str(exe), "doctor"], cwd=BASALT_DIR).returncode
    except OSError as exc:
        if is_app_control_block(exc):
            print(app_control_blocked_message(exe, exc), file=sys.stderr)
            return 1
        raise


def verify_sha256(path: Path, expected: str) -> None:
    print(f"[download] Verifying SHA-256 of {path.name}...")
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(8 * 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    actual = digest.hexdigest().lower()
    if actual != expected.lower():
        sys.exit(f"Error: SHA-256 mismatch for {path.name}\n  expected: {expected}\n  actual:   {actual}")
    print(f"[download] SHA-256 verified: {actual}")


def ensure_hf_token_usable() -> None:
    """Fail fast with a clear message when HF_TOKEN is set but rejected by Hugging Face."""
    token = (os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or "").strip()
    if not token:
        return
    # huggingface-hub also reads HUGGING_FACE_HUB_TOKEN
    os.environ.setdefault("HF_TOKEN", token)
    os.environ.setdefault("HUGGING_FACE_HUB_TOKEN", token)
    req = urllib.request.Request(
        "https://huggingface.co/api/whoami-v2",
        headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            if getattr(resp, "status", 200) >= 400:
                raise urllib.error.HTTPError(
                    req.full_url, resp.status, "whoami failed", resp.headers, None
                )
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            sys.exit(
                "Error: HF_TOKEN in .env is invalid or expired (Hugging Face returned "
                f"{exc.code}). Create a new token at https://huggingface.co/settings/tokens "
                "and update HF_TOKEN in .env (do not commit .env)."
            )
        sys.exit(f"Error: Hugging Face auth check failed HTTP {exc.code}: {exc.reason}")
    except urllib.error.URLError as exc:
        sys.exit(f"Error: could not reach Hugging Face to validate HF_TOKEN: {exc.reason}")


def download_pack(versions: dict[str, Any], pack_key: str, *, force: bool = False, verify: bool = False) -> Path:
    packs = versions.get("packs", {})
    if pack_key not in packs:
        available = ", ".join(packs.keys()) or "(none)"
        sys.exit(f"Error: unknown pack '{pack_key}'. Available packs: {available}")
    info = packs[pack_key]
    filename = info["filename"]
    repo = info["repo"]
    size_gb = float(info.get("size_gb", 0))
    dest = MODELS_DIR / filename
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    ensure_hf_token_usable()

    if dest.is_file() and not force:
        actual_gb = dest.stat().st_size / (1024**3)
        print(f"[download] Already present: {dest} ({actual_gb:.2f} GiB)")
        if verify and info.get("sha256"):
            verify_sha256(dest, info["sha256"])
        elif verify:
            print(f"[download] No pinned SHA-256 for '{pack_key}'; skipping hash check.")
        return dest

    free_gb = shutil.disk_usage(MODELS_DIR).free / 1e9
    needed_gb = size_gb + 2.0
    if size_gb > 0 and free_gb < needed_gb:
        sys.exit(
            f"Error: insufficient disk space in {MODELS_DIR} "
            f"({free_gb:.1f} GB free, need ~{needed_gb:.1f} GB)."
        )

    uv = find_uv()
    print(f"[download] Downloading {filename} (~{size_gb:.1f} GB) from {repo}...")
    cmd = [
        uv,
        "tool",
        "run",
        "--python",
        find_python(),
        "--from",
        "huggingface-hub",
        "hf",
        "download",
        repo,
        filename,
        "--local-dir",
        str(MODELS_DIR),
    ]
    if force:
        cmd.append("--force-download")
    run_checked(cmd)

    if not dest.is_file():
        sys.exit(f"Error: expected downloaded file at {dest}, but it was not found.")
    if verify and info.get("sha256"):
        verify_sha256(dest, info["sha256"])
    print(f"[download] Saved {dest}")
    return dest


def cmd_setup(args: argparse.Namespace, versions: dict[str, Any]) -> int:
    rc = run_setup(versions, force=args.force, basalt_version=args.basalt_version, run_doctor=not args.no_doctor)
    if rc == 0 and args.with_model:
        profile, _ = resolve_profile(args.profile)
        cfg_path, data = load_profile_config(profile)
        model_path = get_profile_model_path(cfg_path, data)
        pack = find_pack_by_filename(versions, model_path.name)
        if pack is None:
            sys.exit(f"Error: model '{model_path.name}' from profile '{profile}' is not in versions.json.")
        download_pack(versions, pack[0], verify=args.verify)
    return rc


def cmd_download(args: argparse.Namespace, versions: dict[str, Any]) -> int:
    if args.pack:
        download_pack(versions, args.pack, force=args.force, verify=args.verify)
        return 0
    profile, reason = resolve_profile(args.profile)
    cfg_path, data = load_profile_config(profile)
    model_path = get_profile_model_path(cfg_path, data)
    pack = find_pack_by_filename(versions, model_path.name)
    if pack is None:
        sys.exit(
            f"Error: model '{model_path.name}' from profile '{profile}' is not registered in versions.json."
        )
    print(f"[download] Using profile '{profile}' ({reason}) -> pack '{pack[0]}'")
    download_pack(versions, pack[0], force=args.force, verify=args.verify)
    return 0


def extra_flag(extra: list[str], name: str, default: str) -> str:
    if name in extra:
        idx = extra.index(name)
        if idx + 1 < len(extra):
            return extra[idx + 1]
    prefix = f"{name}="
    for item in extra:
        if item.startswith(prefix):
            return item.split("=", 1)[1]
    return default


def extra_has_flag(extra: list[str], name: str) -> bool:
    prefix = f"{name}="
    return any(item == name or item.startswith(prefix) for item in extra)


def redact_cli_args(args: list[str]) -> list[str]:
    redacted: list[str] = []
    skip_next = False
    for item in args:
        if skip_next:
            redacted.append("***")
            skip_next = False
            continue
        if item in ("--api-key", "--api-key-file"):
            redacted.append(item)
            skip_next = True
            continue
        if item.startswith("--api-key="):
            redacted.append("--api-key=***")
            continue
        if item.startswith("--api-key-file="):
            redacted.append("--api-key-file=***")
            continue
        redacted.append(item)
    return redacted


def write_api_key_file(key: str) -> Path:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    API_KEY_FILE.write_text(key + "\n", encoding="utf-8")
    try:
        os.chmod(API_KEY_FILE, 0o600)
    except OSError:
        pass
    return API_KEY_FILE


def prepare_serve_extra(extra: list[str]) -> tuple[list[str], bool]:
    cleaned = list(extra)
    if cleaned and cleaned[0] == "--":
        cleaned = cleaned[1:]
    has_cli_key = extra_has_flag(cleaned, "--api-key") or extra_has_flag(cleaned, "--api-key-file")
    env_key = os.environ.get("BASALT_API_KEY", "").strip()
    api_key_on = has_cli_key or bool(env_key)
    if not has_cli_key and env_key:
        cleaned.extend(["--api-key-file", str(write_api_key_file(env_key))])
    host = extra_flag(cleaned, "--host", "")
    if api_key_on and not extra_has_flag(cleaned, "--host"):
        # Podman ngrok/agent on Windows reach the host via host.docker.internal, which
        # cannot connect to a process bound only to 127.0.0.1.
        cleaned.extend(["--host", "0.0.0.0"])
        host = "0.0.0.0"
    if host in ("0.0.0.0", "::") and not api_key_on:
        sys.exit("Error: refusing to bind a non-loopback host without BASALT_API_KEY or --api-key.")
    return cleaned, api_key_on


def resolve_listen(data: dict[str, Any], extra: list[str]) -> tuple[str, int]:
    server = data.get("server", {})
    host = extra_flag(extra, "--host", str(server.get("host", "127.0.0.1")))
    port = int(extra_flag(extra, "--port", str(server.get("port", 8080))))
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    return probe_host, port


def pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_serve_pid() -> int | None:
    if not SERVE_PID_FILE.is_file():
        return None
    try:
        return int(SERVE_PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None


def write_serve_pid(pid: int) -> None:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    SERVE_PID_FILE.write_text(str(pid) + "\n", encoding="utf-8")


def clear_serve_pid() -> None:
    try:
        SERVE_PID_FILE.unlink(missing_ok=True)
    except TypeError:
        if SERVE_PID_FILE.exists():
            SERVE_PID_FILE.unlink()


def fetch_health(host: str, port: int, timeout: float = 3.0) -> dict[str, Any] | None:
    url = f"http://{host}:{port}/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError, ValueError):
        return None


def health_ok(host: str, port: int) -> bool:
    data = fetch_health(host, port)
    return bool(data) and data.get("status") == "ok"


def health_loaded(host: str, port: int) -> bool:
    data = fetch_health(host, port)
    return bool(data) and bool(data.get("loaded"))


def open_serve_logs() -> tuple[Path, TextIO, TextIO]:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = LOGS_DIR / f"serve-{stamp}.log"
    run_log = path.open("w", encoding="utf-8", newline="\n")
    latest = SERVE_LATEST_LOG.open("w", encoding="utf-8", newline="\n")
    return path, run_log, latest


class ServeLogger:
    def __init__(self, echo: bool) -> None:
        self.path, self.run_log, self.latest = open_serve_logs()
        self.echo = echo
        self.engine_log: str | None = None

    def emit(self, line: str, *, newline: bool = True) -> None:
        text = line if line.endswith("\n") or not newline else line + "\n"
        if self.echo:
            sys.stdout.write(text)
            sys.stdout.flush()
        self.run_log.write(text)
        self.latest.write(text)
        self.run_log.flush()
        self.latest.flush()
        stripped = line.strip()
        if ENGINE_LOG_PREFIX in stripped:
            recorded = stripped.split(ENGINE_LOG_PREFIX, 1)[1].strip()
            if recorded and recorded != self.engine_log:
                self.engine_log = recorded
                note = f"[serve] recorded engine log: {recorded}"
                self.emit(note)

    def close(self) -> None:
        self.run_log.close()
        self.latest.close()


def stop_pid_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(20):
        if not pid_is_alive(pid):
            return
        time.sleep(0.25)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def existing_serve_blocks_start(host: str, port: int) -> str | None:
    pid = read_serve_pid()
    if pid == os.getpid():
        return None
    if pid is None:
        if health_ok(host, port):
            return f"Basalt already answers /health on {host}:{port}; stop that process before starting another."
        return None
    alive = pid_is_alive(pid)
    healthy = health_ok(host, port)
    if alive and healthy:
        return f"Basalt is already running (pid {pid}) and /health is OK. Stop it with .\\start.ps1 serve-stop."
    if alive and not healthy:
        return f"Basalt pid {pid} is still running but /health is not ready. Wait or run .\\start.ps1 serve-stop."
    clear_serve_pid()
    return None


def cmd_serve(args: argparse.Namespace, extra_args: list[str], versions: dict[str, Any]) -> int:
    if args.detach and not args.plan:
        return cmd_serve_detach(args, extra_args)

    if not is_setup_current(versions):
        print("[serve] Runtime missing or outdated; running setup first...")
        rc = run_setup(versions, run_doctor=False)
        if rc != 0:
            return rc

    profile, reason = resolve_profile(args.profile)
    cfg_path, data = load_profile_config(profile)
    model_path = get_profile_model_path(cfg_path, data)

    if not model_path.is_file():
        if args.no_download:
            sys.exit(
                f"Error: model file not found at {model_path}.\n"
                f"Download it first with: .\\start.ps1 download --profile {profile}"
            )
        pack = find_pack_by_filename(versions, model_path.name)
        if pack is None:
            sys.exit(
                f"Error: model file not found at {model_path} and not listed in versions.json.\n"
                "Place the file there manually or add it to versions.json."
            )
        print(f"[serve] Model not found locally; downloading pack '{pack[0]}' for profile '{profile}'...")
        download_pack(versions, pack[0])

    cleaned_extra, api_key_on = prepare_serve_extra(extra_args)
    probe_host, port = resolve_listen(data, cleaned_extra)
    if not args.plan:
        blocked = existing_serve_blocks_start(probe_host, port)
        if blocked:
            if health_loaded(probe_host, port):
                print(f"[serve] {blocked}")
                sys.exit(0 if notify_compose_if_serve_already_up() == 0 else 1)
            print(f"Error: {blocked}", file=sys.stderr)
            notify_compose_if_serve_already_up()
            sys.exit(1)

    exe = basalt_exe_path()
    cmd = [str(exe), "serve", "--config", str(cfg_path)]
    if args.plan:
        cmd.append("--gpu-plan")
    cmd.extend(cleaned_extra)

    logger = ServeLogger(echo=True)
    try:
        logger.emit(f"[serve] log file: {logger.path}")
        logger.emit(f"[serve] Profile: {profile} ({reason})")
        logger.emit(f"[serve] Config:  {cfg_path}")
        logger.emit(f"[serve] Model:   {model_path}")
        logger.emit(f"[serve] api-key={'on' if api_key_on else 'off'}")
        if cleaned_extra:
            logger.emit(f"[serve] Extra:   {' '.join(redact_cli_args(cleaned_extra))}")
        if not args.plan:
            logger.emit(
                f"[serve] Endpoint: http://{probe_host}:{port} (health: http://{probe_host}:{port}/health)"
            )
            write_serve_pid(os.getpid())

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=BASALT_DIR,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except OSError as exc:
            if is_app_control_block(exc):
                for line in app_control_blocked_message(exe, exc).splitlines():
                    logger.emit(f"[serve] {line}")
            else:
                logger.emit(f"[serve] failed to start Basalt: {exc}")
            return 1

        compose_stop = threading.Event()
        compose_thread: threading.Thread | None = None
        if not args.plan and os.environ.get(SKIP_COMPOSE_ENV, "").strip() != "1":
            compose_thread = threading.Thread(
                target=start_compose_when_loaded,
                args=(probe_host, port, compose_stop),
                daemon=True,
            )
            compose_thread.start()

        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                logger.emit(line.rstrip("\r\n"))
            return proc.wait()
        except KeyboardInterrupt:
            stop_pid_tree(proc.pid)
            return 130
        finally:
            compose_stop.set()
            if proc.poll() is None:
                stop_pid_tree(proc.pid)
            if compose_thread is not None:
                compose_thread.join(timeout=120)
            if not args.plan:
                stop_local_ai_compose()
                clear_serve_pid()
    finally:
        logger.close()


def cmd_serve_detach(args: argparse.Namespace, extra_args: list[str]) -> int:
    profile, _ = resolve_profile(args.profile)
    cfg_path, data = load_profile_config(profile)
    cleaned_extra, _ = prepare_serve_extra(extra_args)
    probe_host, port = resolve_listen(data, cleaned_extra)
    blocked = existing_serve_blocks_start(probe_host, port)
    if blocked:
        if health_loaded(probe_host, port):
            print(f"[serve] {blocked}")
            sys.exit(0 if notify_compose_if_serve_already_up() == 0 else 1)
        print(f"Error: {blocked}", file=sys.stderr)
        notify_compose_if_serve_already_up()
        sys.exit(1)

    child_argv = [find_python(), "-u", str(ROOT / "run.py"), "serve"]
    if args.profile:
        child_argv.extend(["--profile", args.profile])
    if args.no_download:
        child_argv.append("--no-download")
    forwarded = list(extra_args)
    if forwarded and forwarded[0] == "--":
        forwarded = forwarded[1:]
    if forwarded:
        child_argv.append("--")
        child_argv.extend(forwarded)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    child_env = os.environ.copy()
    child_env[SKIP_COMPOSE_ENV] = "1"
    creationflags = 0
    popen_kwargs: dict[str, Any] = {
        "cwd": str(ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": child_env,
    }
    if os.name == "nt":
        creationflags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_GROUP | NO_WINDOW
        popen_kwargs["creationflags"] = creationflags
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(child_argv, **popen_kwargs)
    write_serve_pid(proc.pid)
    print(f"[serve] detached pid {proc.pid}")
    print("[serve] waiting for /health loaded=true ...")
    deadline = time.time() + 600
    while time.time() < deadline:
        if not pid_is_alive(proc.pid):
            print("[serve] detached process exited before the model loaded. Check logs/serve-latest.log")
            clear_serve_pid()
            return 1
        if health_loaded(probe_host, port):
            print(f"[serve] loaded at http://{probe_host}:{port}/health")
            print("[serve] you can close this terminal. Stop with .\\start.ps1 serve-stop")
            print("[serve] logs: .\\start.ps1 serve-logs")
            start_compose_for_serve()
            return 0
        time.sleep(1)
    print("[serve] timed out waiting for loaded /health. Process is still running; check serve-status / serve-logs.")
    print("[serve] compose stack was not started because the model is not loaded yet.")
    print("[serve] after /health reports loaded=true, run .\\start.ps1 ngrok-up")
    return 1


def cmd_serve_status(_args: argparse.Namespace) -> int:
    pid = read_serve_pid()
    profile, _ = resolve_profile(None)
    _cfg, data = load_profile_config(profile)
    host, port = resolve_listen(data, [])
    alive = pid is not None and pid_is_alive(pid)
    if pid is not None and not alive:
        clear_serve_pid()
        pid = None
    health = fetch_health(host, port)
    print(f"pid:     {pid if pid is not None else '(none)'}")
    print(f"alive:   {alive}")
    if health:
        print(f"health:  status={health.get('status')} loaded={health.get('loaded')}")
    else:
        print("health:  unreachable")
    print(f"compose: {describe_compose_stack()}")
    print(f"log:     {SERVE_LATEST_LOG if SERVE_LATEST_LOG.is_file() else '(none)'}")
    basalt_ok = bool(alive and health and health.get("loaded"))
    if basalt_ok and not compose_stack_ready():
        print("[serve] compose stack is not running. Start it with .\\start.ps1 serve or .\\start.ps1 ngrok-up.")
    return 0 if basalt_ok else 1


def cmd_serve_stop(_args: argparse.Namespace) -> int:
    pid = read_serve_pid()
    if pid is None:
        print("[serve] no PID file; Basalt is not tracked")
    elif pid_is_alive(pid):
        print(f"[serve] stopping pid {pid}")
        stop_pid_tree(pid)
        clear_serve_pid()
        print("[serve] stopped")
    else:
        print(f"[serve] pid {pid} is stale")
        clear_serve_pid()
        print("[serve] stopped")
    return stop_local_ai_compose()


def cmd_serve_logs(_args: argparse.Namespace) -> int:
    if not SERVE_LATEST_LOG.is_file():
        print("[serve] no logs/serve-latest.log yet")
        return 1
    print(f"[serve] following {SERVE_LATEST_LOG} (Ctrl+C to stop)")
    try:
        with SERVE_LATEST_LOG.open("r", encoding="utf-8", errors="replace") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - 8192)
            handle.seek(start)
            if start:
                handle.readline()
            sys.stdout.write(handle.read())
            sys.stdout.flush()
            while True:
                line = handle.readline()
                if line:
                    sys.stdout.write(line)
                    sys.stdout.flush()
                else:
                    time.sleep(0.25)
    except KeyboardInterrupt:
        return 0


def cmd_doctor(args: argparse.Namespace, versions: dict[str, Any]) -> int:
    gpu = detect_gpu()
    ram = detect_ram_gib()
    profile, reason = resolve_profile(args.profile)
    print("Host environment:")
    if gpu:
        print(f"  GPU:     {gpu[0]} ({gpu[1]} MiB VRAM, driver {gpu[2]})")
    else:
        print("  GPU:     not detected (nvidia-smi unavailable)")
    print(f"  RAM:     {ram:.1f} GiB" if ram is not None else "  RAM:     unknown")
    print(f"  Profile: {profile} ({reason})")
    print(f"  uv:      {find_uv()}")
    print(f"  Pinned:  Basalt {versions['basalt_version']}, {versions['cublas_spec']}")
    if STATE_FILE.is_file():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        print(f"  State:   Basalt {state.get('basalt_version')}, {state.get('cublas_spec')}")
    else:
        print("  State:   not installed")
    print("Models:")
    for key, info in versions.get("packs", {}).items():
        path = MODELS_DIR / info["filename"]
        status = f"installed ({path.stat().st_size / (1024**3):.2f} GiB)" if path.is_file() else "missing"
        print(f"  {key:10s} {info['filename']} [{status}]")
    print()
    return run_basalt_doctor()


def cmd_profiles(_args: argparse.Namespace, versions: dict[str, Any]) -> int:
    default_profile, reason = resolve_profile(None)
    print(f"Default profile: {default_profile} ({reason})\n")
    for name in list_profiles():
        cfg_path, data = load_profile_config(name)
        entry = data["models"][0]
        model_path = get_profile_model_path(cfg_path, data)
        marker = "*" if name == default_profile else " "
        state = "installed" if model_path.is_file() else "missing"
        pack = find_pack_by_filename(versions, model_path.name)
        pack_label = pack[0] if pack else model_path.name
        kv_res = entry.get("kv-resident", 0)
        kv_res_str = f", kv-resident={kv_res}" if kv_res else ""
        print(
            f"{marker} {name:20s} pack={pack_label:9s} [{state:9s}] "
            f"ctx={entry.get('max-context')} kv={entry.get('kv')}{kv_res_str} "
            f"ple-io={entry.get('ple-io')} slots={entry.get('max-running', 1)}"
        )
    print("\nOverride with: .\\start.ps1 serve --profile <name>  (or set BASALT_PROFILE)")
    return 0


def cmd_upgrade(args: argparse.Namespace, versions: dict[str, Any]) -> int:
    target = args.basalt_version
    if args.latest:
        repo = versions["basalt_repo"]
        url = f"https://api.github.com/repos/{repo}/releases/latest"
        print(f"[upgrade] Checking latest release from {url}...")
        release = fetch_json(url)
        target = release.get("tag_name")
        if not target:
            sys.exit("Error: GitHub response did not include tag_name.")
        print(f"[upgrade] Latest release is {target}")
    elif not target:
        target = versions["basalt_version"]

    rc = run_setup(versions, force=True, basalt_version=target, run_doctor=True)
    if rc == 0 and target != versions["basalt_version"]:
        print(f"\nNote: versions.json is still pinned to {versions['basalt_version']}.")
        print(f"Update 'basalt_version' to '{target}' in versions.json to keep this version across machines.")
    return rc


def cmd_clean(args: argparse.Namespace, _versions: dict[str, Any]) -> int:
    targets: list[Path] = []
    if args.all:
        targets.extend([CACHE_DIR, RUNTIME_DIR])
    else:
        targets.append(CACHE_DIR)
        if args.runtime:
            targets.append(RUNTIME_DIR)
    if args.include_models:
        targets.append(MODELS_DIR)
    if args.tools:
        targets.append(TOOLS_DIR)

    for target in targets:
        if target.exists():
            print(f"[clean] Removing {target}...")
            try:
                shutil.rmtree(target)
            except OSError as exc:
                print(f"[clean] Warning: could not fully remove {target}: {exc}")
        else:
            print(f"[clean] Already absent: {target}")
    return 0


NGROK_POLICY_FILE = RUNTIME_DIR / "ngrok-policy.yaml"
PROM_AGENT_FILE = RUNTIME_DIR / "prometheus-agent.yml"
COMPOSE_FILE = ROOT / "docker-compose.yml"


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"Error: {name} is required in gitignored .env (see .env.example).")
    return value


def render_ngrok_policy(api_key: str) -> Path:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    body = f"""# Generated by start.ps1 ngrok-up. Do not commit.
on_http_request:
  - expressions:
      - req.url.path.startsWith('/metrics') || req.url.path.startsWith('/api/logs') || req.url.path == '/slots' || req.url.path == '/props' || req.url.path.startsWith('/api/state')
    actions:
      - type: deny
        config:
          status_code: 404
  - expressions:
      - "!hasReqHeader('Authorization') || getReqHeader('Authorization')[0] != 'Bearer {api_key.replace("'", "")}'"
    actions:
      - type: deny
        config:
          status_code: 401
"""
    NGROK_POLICY_FILE.write_text(body, encoding="utf-8")
    return NGROK_POLICY_FILE


def render_prometheus_agent(remote_write_url: str, port: int) -> Path:
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    body = f"""global:
  scrape_interval: 15s
  external_labels:
    job: basalt
    host: windows-basalt

scrape_configs:
  - job_name: basalt
    metrics_path: /metrics
    params:
      format: [prometheus]
    bearer_token_file: /etc/prometheus/basalt.api-key
    static_configs:
      - targets:
          - host.docker.internal:{port}

remote_write:
  - url: {remote_write_url}
    queue_config:
      capacity: 10000
      max_samples_per_send: 1000
      batch_send_deadline: 5s
"""
    PROM_AGENT_FILE.write_text(body, encoding="utf-8")
    return PROM_AGENT_FILE


def ensure_podman() -> str:
    podman = shutil.which("podman")
    if not podman:
        sys.exit("Error: podman was not found on PATH. Install Podman Desktop and retry.")
    if os.name == "nt":
        try:
            listed = subprocess.check_output(
                [podman, "machine", "list", "--format", "json"],
                text=True,
                stderr=subprocess.STDOUT,
            )
            machines = json.loads(listed) if listed.strip() else []
        except (OSError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
            sys.exit(f"Error: could not list Podman machines: {exc}")
        running = False
        if isinstance(machines, list):
            running = any(bool(item.get("Running")) for item in machines if isinstance(item, dict))
        if not machines:
            sys.exit("Error: no Podman machine found. Create one with: podman machine init")
        if not running:
            print("[ngrok] Starting Podman machine...")
            rc = subprocess.call([podman, "machine", "start"])
            if rc != 0:
                sys.exit(f"Error: podman machine start failed ({rc}).")
    return podman


def compose_cmd(podman: str, *args: str) -> list[str]:
    return [podman, "compose", "-f", str(COMPOSE_FILE), *args]


def compose_env_missing() -> list[str]:
    return [
        name
        for name in ("NGROK_AUTHTOKEN", "NGROK_URL", "BASALT_API_KEY")
        if not (os.environ.get(name) or "").strip()
    ]


def prometheus_agent_requested() -> bool:
    return bool(os.environ.get("PROMETHEUS_REMOTE_WRITE_URL", "").strip())


def image_architecture(podman: str, image: str) -> str | None:
    for candidate in (image, f"docker.io/{image}" if not image.startswith("docker.io/") else image):
        try:
            arch = subprocess.check_output(
                [podman, "image", "inspect", candidate, "--format", "{{.Architecture}}"],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            continue
        if arch:
            return arch
    return None


def ensure_amd64_image(podman: str, image: str, container: str, prefix: str) -> None:
    current = image_architecture(podman, image)
    if current == COMPOSE_ARCH:
        return
    if current:
        print(f"{prefix} {image} is {current}; pulling {COMPOSE_PLATFORM} for this Windows host...")
    else:
        print(f"{prefix} pulling {image} for {COMPOSE_PLATFORM}...")
    rc = subprocess.call([podman, "pull", f"--platform={COMPOSE_PLATFORM}", image])
    if rc != 0:
        print(f"{prefix} warning: failed to pull {image} for {COMPOSE_PLATFORM} ({rc})")
        return
    subprocess.call(
        [podman, "rm", "-f", container],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def container_running(podman: str, name: str) -> bool:
    try:
        state = subprocess.check_output(
            [podman, "inspect", name, "--format", "{{.State.Running}}"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip().lower()
    except (OSError, subprocess.CalledProcessError):
        return False
    return state == "true"


def container_log_tail(podman: str, name: str, lines: int = 8) -> str:
    try:
        out = subprocess.check_output(
            [podman, "logs", "--tail", str(lines), name],
            text=True,
            stderr=subprocess.STDOUT,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        return str(exc)
    return out.strip()


def expected_compose_containers() -> list[str]:
    names = [NGROK_CONTAINER]
    if prometheus_agent_requested():
        names.append(PROM_CONTAINER)
    return names


def describe_compose_stack() -> str:
    podman = shutil.which("podman")
    if not podman:
        return "podman not found"
    if os.name == "nt" and not podman_machine_running(podman):
        return "down (Podman machine is not running)"
    parts: list[str] = []
    for name in expected_compose_containers():
        parts.append(f"{name}={'up' if container_running(podman, name) else 'down'}")
    return ", ".join(parts) if parts else "down"


def compose_stack_ready() -> bool:
    podman = shutil.which("podman")
    if not podman:
        return False
    if os.name == "nt" and not podman_machine_running(podman):
        return False
    return all(container_running(podman, name) for name in expected_compose_containers())


def verify_compose_services(podman: str, prefix: str) -> int:
    time.sleep(2)
    failed = False
    for name in expected_compose_containers():
        if container_running(podman, name):
            print(f"{prefix} {name} is running")
            continue
        failed = True
        print(f"{prefix} {name} is not running")
        tail = container_log_tail(podman, name)
        if tail:
            print(tail)
    return 1 if failed else 0


def bring_up_local_ai_compose(*, prefix: str, warn_if_unloaded: bool) -> int:
    token = require_env("NGROK_AUTHTOKEN")
    url = require_env("NGROK_URL")
    api_key = require_env("BASALT_API_KEY")
    port = int(os.environ.get("BASALT_PORT", "8080") or "8080")
    write_api_key_file(api_key)
    render_ngrok_policy(api_key)
    remote = os.environ.get("PROMETHEUS_REMOTE_WRITE_URL", "").strip()
    services = ["ngrok"]
    if remote:
        render_prometheus_agent(remote, port)
        services.append("prometheus-agent")
    else:
        print(f"{prefix} PROMETHEUS_REMOTE_WRITE_URL is blank; starting ngrok only.")
    os.environ["NGROK_AUTHTOKEN"] = token
    os.environ["NGROK_URL"] = url
    podman = ensure_podman()
    ensure_amd64_image(podman, "ngrok/ngrok:latest", NGROK_CONTAINER, prefix)
    if remote:
        ensure_amd64_image(podman, "prom/prometheus:v2.55.1", PROM_CONTAINER, prefix)
    health = fetch_health("127.0.0.1", port)
    if warn_if_unloaded and (not health or not health.get("loaded")):
        print(f"{prefix} warning: Basalt /health is not loaded yet. Start serve first.")
    cmd = compose_cmd(podman, "up", "-d", *services)
    print(f"{prefix} " + " ".join(cmd))
    rc = subprocess.call(cmd, cwd=ROOT)
    if rc != 0:
        return rc
    print(f"{prefix} public URL: {url}")
    print(f"{prefix} auth: Authorization Bearer (BASALT_API_KEY). Unauthenticated requests get 401.")
    if remote:
        print(f"{prefix} Prometheus agent remote_write -> {remote}")
    return verify_compose_services(podman, prefix)


def start_compose_for_serve() -> int:
    missing = compose_env_missing()
    if missing:
        print("[serve] compose stack was not started: missing " + ", ".join(missing) + " in gitignored .env.")
        print("[serve] Basalt is serving locally. Set those values, then run .\\start.ps1 ngrok-up.")
        return 1
    if not shutil.which("podman"):
        print("[serve] compose stack was not started: podman was not found on PATH.")
        print("[serve] Install Podman Desktop, then run .\\start.ps1 ngrok-up.")
        return 1
    print("[serve] starting compose stack (ngrok, Prometheus agent)...")
    try:
        rc = bring_up_local_ai_compose(prefix="[serve]", warn_if_unloaded=False)
    except SystemExit as exc:
        print(f"[serve] compose stack was not started: {exc}")
        print("[serve] Basalt is serving locally. Fix Podman / .env, then run .\\start.ps1 ngrok-up.")
        return 1
    if rc != 0:
        print("[serve] compose stack did not start cleanly. Basalt is still serving locally.")
        print("[serve] check .\\start.ps1 ngrok-status and retry .\\start.ps1 ngrok-up.")
    return rc


def start_compose_when_loaded(host: str, port: int, stop_event: threading.Event) -> None:
    deadline = time.time() + COMPOSE_LOAD_TIMEOUT_SEC
    while time.time() < deadline and not stop_event.is_set():
        if health_loaded(host, port):
            if not stop_event.is_set():
                start_compose_for_serve()
            return
        stop_event.wait(1)
    if not stop_event.is_set():
        print("[serve] compose stack was not started: Basalt /health did not report loaded=true in time.")
        print("[serve] after the model loads, run .\\start.ps1 ngrok-up")


def notify_compose_if_serve_already_up() -> int:
    status = describe_compose_stack()
    if compose_stack_ready():
        print(f"[serve] compose stack is already running ({status}).")
        return 0
    print(f"[serve] compose stack is not running ({status}).")
    print("[serve] starting it now because Basalt is already serving...")
    return start_compose_for_serve()


def cmd_ngrok_up(_args: argparse.Namespace) -> int:
    return bring_up_local_ai_compose(prefix="[ngrok]", warn_if_unloaded=True)


def podman_machine_running(podman: str) -> bool:
    if os.name != "nt":
        return True
    try:
        listed = subprocess.check_output(
            [podman, "machine", "list", "--format", "json"],
            text=True,
            stderr=subprocess.STDOUT,
        )
        machines = json.loads(listed) if listed.strip() else []
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        return False
    if not isinstance(machines, list):
        return False
    return any(bool(item.get("Running")) for item in machines if isinstance(item, dict))


def stop_local_ai_compose() -> int:
    podman = shutil.which("podman")
    if not podman:
        print("[serve] podman was not found; skipping local-ai compose stop")
        return 0
    if not podman_machine_running(podman):
        print("[serve] Podman machine is not running; local-ai compose is already down")
        return 0
    print("[serve] stopping local-ai compose (ngrok, prometheus-agent)")
    rc = subprocess.call(compose_cmd(podman, "down"), cwd=ROOT)
    if rc != 0:
        print(f"[serve] local-ai compose down failed ({rc})")
    return rc


def cmd_ngrok_stop(_args: argparse.Namespace) -> int:
    return stop_local_ai_compose()


def cmd_ngrok_status(_args: argparse.Namespace) -> int:
    podman = ensure_podman()
    return subprocess.call(compose_cmd(podman, "ps"), cwd=ROOT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=".\\start.ps1",
        description="Portable Windows launcher for Basalt + Qwen4-35B-A3B.",
    )
    sub = parser.add_subparsers(dest="command")

    p_setup = sub.add_parser("setup", help="Download Basalt, sync its .venv, and install cuBLAS 13 DLLs.")
    p_setup.add_argument("--force", action="store_true", help="Re-download and reinstall even if up to date.")
    p_setup.add_argument("--basalt-version", help="Override Basalt release tag from versions.json (e.g. v0.11.0).")
    p_setup.add_argument("--no-doctor", action="store_true", help="Skip running basalt doctor after setup.")
    p_setup.add_argument("--with-model", action="store_true", help="Also download the profile's model pack.")
    p_setup.add_argument("--profile", help="Profile to use with --with-model.")
    p_setup.add_argument("--verify", action="store_true", help="Verify SHA-256 when downloading with --with-model.")

    p_dl = sub.add_parser("download", help="Download a .basalt model pack into models/ (resumable).")
    p_dl.add_argument("--profile", help="Download the pack referenced by this profile.")
    p_dl.add_argument("--pack", help="Download a specific pack key from versions.json (e.g. nvfp4, stq-16gb).")
    p_dl.add_argument("--force", action="store_true", help="Force re-download even if the file exists.")
    p_dl.add_argument("--verify", action="store_true", help="Verify SHA-256 after download (if pinned).")

    p_serve = sub.add_parser(
        "serve",
        help="Start Basalt and, after the model is loaded, the ngrok / Prometheus agent compose stack.",
    )
    p_serve.add_argument("--profile", help="Profile name from configs/ (default: BASALT_PROFILE or auto).")
    p_serve.add_argument("--plan", action="store_true", help="Print Basalt's --gpu-plan and exit without loading.")
    p_serve.add_argument("--no-download", action="store_true", help="Fail instead of downloading a missing model.")
    p_serve.add_argument("--detach", action="store_true", help="Start Basalt in the background and return after /health is loaded.")

    sub.add_parser("serve-bg", help="Alias for serve --detach.")
    sub.add_parser("serve-status", help="Show serve PID, GET /health, and compose stack status.")
    sub.add_parser("serve-stop", help="Stop Basalt serve and the local-ai ngrok / Prometheus agent compose stack.")
    sub.add_parser("serve-logs", help="Follow logs/serve-latest.log.")

    p_doc = sub.add_parser("doctor", help="Show host info, model status, and run basalt doctor.")
    p_doc.add_argument("--profile", help="Profile to display.")

    sub.add_parser("profiles", help="List available profiles and whether their model packs are installed.")

    p_up = sub.add_parser("upgrade", help="Reinstall or upgrade Basalt and cuBLAS DLLs.")
    p_up.add_argument("--basalt-version", help="Install a specific release tag (e.g. v0.9.1).")
    p_up.add_argument("--latest", action="store_true", help="Query GitHub for the latest Basalt release.")

    p_clean = sub.add_parser("clean", help="Remove local caches (and optionally runtime/models).")
    p_clean.add_argument("--runtime", action="store_true", help="Also remove .runtime/ (Basalt + .venv).")
    p_clean.add_argument("--all", action="store_true", help="Remove .cache/ and .runtime/ (keeps models/).")
    p_clean.add_argument("--include-models", action="store_true", help="Also delete models/ (26-34 GB files!).")
    p_clean.add_argument("--tools", action="store_true", help="Also remove .tools/ (portable uv.exe).")

    sub.add_parser("ngrok-up", help="Start Podman machine if needed, then ngrok and the Prometheus agent.")
    sub.add_parser("ngrok-stop", help="Stop the Windows ngrok / Prometheus agent compose stack.")
    sub.add_parser("ngrok-status", help="Show ngrok / Prometheus agent compose status.")

    return parser


def main(argv: list[str] | None = None) -> int:
    load_local_env()
    versions = load_versions()
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if not raw_argv:
        parser.print_help()
        return 0

    if raw_argv[0] == "serve-bg":
        raw_argv = ["serve", "--detach", *raw_argv[1:]]

    if raw_argv[0] == "serve":
        args, extra = parser.parse_known_args(raw_argv)
        return cmd_serve(args, extra, versions)

    args = parser.parse_args(raw_argv)
    if args.command == "setup":
        return cmd_setup(args, versions)
    if args.command == "download":
        return cmd_download(args, versions)
    if args.command == "doctor":
        return cmd_doctor(args, versions)
    if args.command == "profiles":
        return cmd_profiles(args, versions)
    if args.command == "upgrade":
        return cmd_upgrade(args, versions)
    if args.command == "clean":
        return cmd_clean(args, versions)
    if args.command == "serve-status":
        return cmd_serve_status(args)
    if args.command == "serve-stop":
        return cmd_serve_stop(args)
    if args.command == "serve-logs":
        return cmd_serve_logs(args)
    if args.command == "ngrok-up":
        return cmd_ngrok_up(args)
    if args.command == "ngrok-stop":
        return cmd_ngrok_stop(args)
    if args.command == "ngrok-status":
        return cmd_ngrok_status(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
