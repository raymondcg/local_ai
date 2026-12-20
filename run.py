"""Portable launcher for running upstream Basalt with Qwen4-35B-A3B on Windows."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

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
    return subprocess.run([str(exe), "doctor"], cwd=BASALT_DIR).returncode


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


def cmd_serve(args: argparse.Namespace, extra_args: list[str], versions: dict[str, Any]) -> int:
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

    cleaned_extra = list(extra_args)
    if cleaned_extra and cleaned_extra[0] == "--":
        cleaned_extra = cleaned_extra[1:]

    exe = basalt_exe_path()
    cmd = [str(exe), "serve", "--config", str(cfg_path)]
    if args.plan:
        cmd.append("--gpu-plan")
    cmd.extend(cleaned_extra)

    print(f"[serve] Profile: {profile} ({reason})")
    print(f"[serve] Config:  {cfg_path}")
    print(f"[serve] Model:   {model_path}")
    if cleaned_extra:
        print(f"[serve] Extra:   {' '.join(cleaned_extra)}")
    if not args.plan:
        server = data.get("server", {})
        host = server.get("host", "127.0.0.1")
        port = server.get("port", 8080)
        print(f"[serve] Endpoint: http://{host}:{port} (health: http://{host}:{port}/health)")

    try:
        return subprocess.call(cmd, cwd=BASALT_DIR)
    except KeyboardInterrupt:
        return 130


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=".\\start.ps1",
        description="Portable Windows launcher for Basalt + Qwen4-35B-A3B.",
    )
    sub = parser.add_subparsers(dest="command")

    p_setup = sub.add_parser("setup", help="Download Basalt, sync its .venv, and install cuBLAS 13 DLLs.")
    p_setup.add_argument("--force", action="store_true", help="Re-download and reinstall even if up to date.")
    p_setup.add_argument("--basalt-version", help="Override Basalt release tag from versions.json (e.g. v0.9.0).")
    p_setup.add_argument("--no-doctor", action="store_true", help="Skip running basalt doctor after setup.")
    p_setup.add_argument("--with-model", action="store_true", help="Also download the profile's model pack.")
    p_setup.add_argument("--profile", help="Profile to use with --with-model.")
    p_setup.add_argument("--verify", action="store_true", help="Verify SHA-256 when downloading with --with-model.")

    p_dl = sub.add_parser("download", help="Download a .basalt model pack into models/ (resumable).")
    p_dl.add_argument("--profile", help="Download the pack referenced by this profile.")
    p_dl.add_argument("--pack", help="Download a specific pack key from versions.json (e.g. nvfp4, stq-16gb).")
    p_dl.add_argument("--force", action="store_true", help="Force re-download even if the file exists.")
    p_dl.add_argument("--verify", action="store_true", help="Verify SHA-256 after download (if pinned).")

    p_serve = sub.add_parser("serve", help="Start basalt serve for the selected (or auto-detected) profile.")
    p_serve.add_argument("--profile", help="Profile name from configs/ (default: BASALT_PROFILE or auto).")
    p_serve.add_argument("--plan", action="store_true", help="Print Basalt's --gpu-plan and exit without loading.")
    p_serve.add_argument("--no-download", action="store_true", help="Fail instead of downloading a missing model.")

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

    return parser


def main(argv: list[str] | None = None) -> int:
    load_local_env()
    versions = load_versions()
    parser = build_parser()
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    if not raw_argv:
        parser.print_help()
        return 0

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

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
