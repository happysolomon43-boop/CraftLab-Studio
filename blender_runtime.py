"""Shared Blender runtime contract, host capability probe, and broker-managed launcher."""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Sequence, Callable
import uuid
import zipfile

from studio_core.io import (
    ResourceLimitError,
    SubprocessFailureError,
    read_json_strict,
    sha256_file,
    studio_root,
    write_json_atomic,
)

ROOT = studio_root()
MINIMUM = (5, 0, 0)
PINNED = (5, 2, 5)
SOURCE = ROOT / "vendor/blender_source/blender-5.2.5.zip"
SOURCE_SHA256 = "0205bcafc6e53a3c5df0ef245f8241bd577c4d74e85186a7aa74dbda76295d65"

_SECRET_PREFIXES = (
    "OPENAI_",
    "ANTHROPIC_",
    "GEMINI_",
    "GOOGLE_",
    "ELEVENLABS_",
    "ROBLOX_",
    "STUDIO_DRIVE_",
    "RENDER_API_KEY",
    "AWS_",
    "HF_TOKEN",
    "HUGGINGFACE_",
)
_SECRET_SUBSTRINGS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _cache_dir(cache_dir: Path | str | None = None) -> Path:
    if cache_dir is not None:
        return Path(cache_dir)
    env_dir = os.environ.get("STUDIO_CACHE_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return ROOT / "assets" / "cache"


def _sanitized_env(base_env: dict[str, str] | None = None, *, allow_network: bool = False) -> dict[str, str]:
    src = dict(base_env if base_env is not None else os.environ)
    if not allow_network:
        for key in list(src):
            upper = key.upper()
            if upper.startswith(_SECRET_PREFIXES) or any(tok in upper for tok in _SECRET_SUBSTRINGS):
                src.pop(key, None)
    src["PYTHONNOUSERSITE"] = "1"
    src.setdefault("STUDIO_FABRICATION_PYTHON", sys.executable)
    return src


def require_version(version: Sequence[int]) -> tuple[int, ...]:
    v = tuple(int(x) for x in version)
    if v < MINIMUM:
        raise ValueError(f"Blender {v} is unsupported; minimum is 5.0.0")
    return v


def executable_identity(executable: Path | str) -> dict[str, Any]:
    p = Path(executable).resolve(strict=True)
    proc = subprocess.run([str(p), "--version"], capture_output=True, text=True, timeout=30, check=True)
    match = re.search(r"^Blender\s+(\d+)\.(\d+)\.(\d+)", proc.stdout, re.M)
    if not match:
        raise ValueError("Could not identify Blender executable: " + str(p))
    return {"executable": str(p), "version": list(require_version(map(int, match.groups())))}


def application_candidates() -> list[str]:
    base = ROOT / "vendor/blender_runtime"
    return [
        str(base / x)
        for x in ("blender", "blender.exe", "Blender.app/Contents/MacOS/Blender", "bin/blender", "bin/blender.exe")
    ]


def source_info() -> dict[str, Any]:
    """Return pinned source archive metadata, or graceful externalized status when absent."""
    if not SOURCE.is_file():
        return {
            "source": str(SOURCE.relative_to(ROOT)) if SOURCE.is_relative_to(ROOT) else str(SOURCE),
            "present": False,
            "externalized": True,
            "minimum_version": list(MINIMUM),
            "pinned_version": list(PINNED),
            "runtime_compiled": False,
        }
    with SOURCE.open("rb") as f:
        actual = hashlib.file_digest(f, "sha256").hexdigest()
    if actual != SOURCE_SHA256:
        raise ValueError("Pinned Blender source archive changed")
    with zipfile.ZipFile(SOURCE) as z:
        header = z.read("blender-5.2.5/source/blender/blenkernel/BKE_blender_version.h").decode()
        if not re.search(r"^#define BLENDER_VERSION 502$", header, re.M) or not re.search(
            r"^#define BLENDER_VERSION_PATCH 5$", header, re.M
        ):
            raise ValueError("Unexpected Blender source version")
        return {
            "source": str(SOURCE.relative_to(ROOT)),
            "present": True,
            "externalized": False,
            "sha256": actual,
            "version": list(PINNED),
            "entries": len(z.infolist()),
            "runtime_compiled": False,
        }


def _probe_driver_version() -> str:
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0].strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return "none"


CYCLES_DEVICE_ORDER = ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI", "CPU")


def probe_host_profile(
    executable: Path | str,
    *,
    cache_dir: Path | str | None = None,
    driver_version: str | None = None,
) -> dict[str, Any]:
    """Probe Blender version and Cycles/GPU/EGL capabilities, caching by (exe_sha256, driver_version)."""
    exe = Path(executable).resolve(strict=True)
    exe_sha = sha256_file(exe)
    driver = driver_version if driver_version is not None else _probe_driver_version()
    cache_path = _cache_dir(cache_dir) / "host_profile.json"
    if cache_path.is_file():
        try:
            cached = read_json_strict(cache_path)
            if (
                isinstance(cached, dict)
                and cached.get("schema") == "host-profile/v1"
                and cached.get("probe_rev") == 2
                and cached.get("blender_exe_sha256") == exe_sha
                and cached.get("driver_version") == driver
            ):
                return cached
        except (OSError, ValueError):
            pass

    ident = executable_identity(exe)
    devices: list[str] = ["CPU"]
    egl_available = False
    egl_error: str | None = None
    probe_expr = (
        "import json,os\n"
        "found=[]\n"
        "try:\n"
        " import bpy\n"
        " prefs=bpy.context.preferences.addons.get('cycles')\n"
        " if prefs:\n"
        "  cp=prefs.preferences\n"
        "  for kind in ('OPTIX','CUDA','HIP','METAL','ONEAPI'):\n"
        "   try:\n"
        "    cp.compute_device_type=kind;cp.get_devices()\n"
        "    if any(d.type==kind for d in cp.devices): found.append(kind)\n"
        "   except Exception: pass\n"
        "except Exception: pass\n"
        "found.append('CPU')\n"
        "egl=False; egl_err=None\n"
        "try:\n"
        " import gpu\n"
        " if hasattr(gpu, 'init'): gpu.init()\n"
        " off=gpu.types.GPUOffScreen(16,16)\n"
        " off.free()\n"
        " egl=True\n"
        "except Exception as exc:\n"
        " egl_err=str(exc)\n"
        " print_obj={'devices':found,'egl_available':egl,'egl_error':egl_err}\n"
        "else:\n"
        " print_obj={'devices':found,'egl_available':egl,'egl_error':None}\n"
        "print('STUDIO_HOST_PROBE=' + json.dumps(print_obj))\n"
    )
    try:
        proc = subprocess.run(
            [str(exe), "--background", "--factory-startup", "--disable-autoexec", "--python-expr", probe_expr],
            capture_output=True,
            text=True,
            timeout=30,
            env=_sanitized_env(allow_network=False),
        )
        m = re.search(r"STUDIO_HOST_PROBE=(\{.*\})", proc.stdout)
        if m:
            import json

            parsed = json.loads(m.group(1))
            if isinstance(parsed.get("devices"), list) and parsed["devices"]:
                ordered = [d for d in CYCLES_DEVICE_ORDER if d in parsed["devices"]]
                if "CPU" not in ordered:
                    ordered.append("CPU")
                devices = ordered
            egl_available = bool(parsed.get("egl_available", False))
            egl_error = parsed.get("egl_error")
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        egl_error = str(exc)

    profile = {
        "schema": "host-profile/v1",
        "probe_rev": 2,
        "executable": str(exe),
        "blender_exe_sha256": exe_sha,
        "version": ident["version"],
        "driver_version": driver,
        "devices": devices,
        "egl_available": egl_available,
        "egl_error": egl_error,
        "probed_utc": _utc_now(),
    }
    write_json_atomic(cache_path, profile, sort_keys=True)
    return profile


def negotiate_render_backend(
    engine: str,
    *,
    host_profile: dict[str, Any] | None = None,
    executable: Path | str | None = None,
    cache_dir: Path | str | None = None,
    device_preference: Sequence[str] | None = None,
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    """Select verified render engine/device without silent engine or CPU downgrades."""
    from studio_core.io import EGLUnavailableError

    eng_norm = str(engine).strip().upper()
    if eng_norm in ("EEVEE", "EEVEE_NEXT", "BLENDER_EEVEE_NEXT"):
        actual_engine = "BLENDER_EEVEE_NEXT"
    elif eng_norm == "CYCLES":
        actual_engine = "CYCLES"
    else:
        raise ValueError(f"Unsupported render engine: {engine!r}")

    if host_profile is None:
        if executable is None:
            import settings

            executable = settings.blender_exe(required=True)
        host_profile = probe_host_profile(executable, cache_dir=cache_dir)

    warnings: list[str] = []
    if actual_engine == "BLENDER_EEVEE_NEXT":
        if not host_profile.get("egl_available", False):
            reason = host_profile.get("egl_error") or "headless EGL context unavailable"
            raise EGLUnavailableError(
                f"EEVEE Next requires a verified EGL context ({reason}); refusing silent engine swap to Cycles",
                details={"engine": actual_engine, "egl_error": reason},
            )
        return {"actual_engine": actual_engine, "actual_device": "GPU_EGL", "warnings": warnings}

    available = [str(d).upper() for d in host_profile.get("devices", ["CPU"])]
    order = [str(d).upper() for d in (device_preference or CYCLES_DEVICE_ORDER)]
    for cand in order:
        if cand in available:
            if cand == "CPU" and order and order[0] != "CPU":
                if not allow_cpu_fallback:
                    raise RuntimeError(
                        f"No preferred Cycles GPU device available (requested={order}, available={available}); "
                        "pass allow_cpu_fallback=True to render on CPU."
                    )
                warnings.append("Falling back to Cycles CPU; no verified GPU device available.")
            return {"actual_engine": actual_engine, "actual_device": cand, "warnings": warnings}
    raise RuntimeError(f"No matching Cycles device (requested={order}, available={available})")


def extract_source(destination: Path | str) -> str:
    info = source_info()
    if not info.get("present"):
        raise FileNotFoundError(f"Externalized Blender source archive not present: {SOURCE}")
    dest = Path(destination).resolve()
    if dest.exists():
        raise ValueError("Source extraction destination must not exist")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "source"
        stage.mkdir()
        with zipfile.ZipFile(SOURCE) as z:
            for member in z.infolist():
                if not (stage / member.filename).resolve().is_relative_to(stage):
                    raise ValueError("Unsafe source archive path")
            z.extractall(stage)
        os.rename(stage, dest)
    return str(dest / "blender-5.2.5")


def build_plan(workspace: Path | str, destination: Path | str | None = None) -> dict[str, Any]:
    """Return a source build plan; no compiler or executable is run here."""
    info = source_info()
    if not info.get("present"):
        raise FileNotFoundError(f"Externalized Blender source archive not present: {SOURCE}")
    w = Path(workspace).resolve()
    dest = Path(destination).resolve() if destination else ROOT / "vendor/blender_runtime"
    src = w / "source" / "blender-5.2.5"
    build = w / "build"
    if dest == w or dest.is_relative_to(w / "source") or dest.is_relative_to(build):
        raise ValueError("Build/install paths must be separate")
    return {
        "source_version": list(PINNED),
        "source_sha256": SOURCE_SHA256,
        "extract_to": str(w / "source"),
        "build_directory": str(build),
        "install_directory": str(dest),
        "commands": [
            [
                "cmake",
                "-S",
                str(src),
                "-B",
                str(build),
                "-DCMAKE_BUILD_TYPE=Release",
                "-DWITH_INSTALL_PORTABLE=ON",
                "-DWITH_PYTHON_INSTALL=ON",
                "-DCMAKE_INSTALL_PREFIX=" + str(dest),
            ],
            ["cmake", "--build", str(build), "--config", "Release"],
            ["cmake", "--install", str(build), "--config", "Release", "--prefix", str(dest)],
        ],
        "prerequisites": "Provision platform compiler, CMake, and Blender 5.x dependency libraries first.",
    }


def install_distribution(directory: Path | str) -> dict[str, Any]:
    """Install a locally supplied complete Blender 5.x+ distribution atomically."""
    import shutil
    from production_engine.workspace import reservation

    src = Path(directory).resolve(strict=True)
    dest = ROOT / "vendor/blender_runtime"
    if not src.is_dir() or src == dest or dest.is_relative_to(src):
        raise ValueError("Supply an unpacked Blender application distribution")
    choices = ("blender", "blender.exe", "Blender.app/Contents/MacOS/Blender", "bin/blender", "bin/blender.exe")
    found = [x for x in choices if (src / x).is_file()]
    if len(found) != 1:
        raise ValueError("Distribution must contain one recognized application binary")
    for p in src.rglob("*"):
        if p.is_symlink() and not p.resolve().is_relative_to(src):
            raise ValueError("Distribution contains external symbolic links")
    ident = executable_identity(src / found[0])
    version = list(require_version(ident["version"]))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with reservation(dest.parent / ".blender_runtime.lock"):
        if dest.exists():
            raise ValueError("Blender runtime already exists; do not replace it silently")
        with tempfile.TemporaryDirectory(prefix=".blender-runtime-", dir=dest.parent) as t:
            stage = Path(t) / "app"
            shutil.copytree(src, stage, symlinks=True)
            staged_ident = executable_identity(stage / found[0])
            staged_ver = list(require_version(staged_ident["version"]))
            if staged_ver != version:
                raise ValueError("Staged distribution version changed")
            binary_sha = sha256_file(stage / found[0])
            write_json_atomic(
                stage / "studio_runtime_receipt.json",
                {
                    "version": staged_ver,
                    "binary": found[0],
                    "binary_sha256": binary_sha,
                    "source": "local user-supplied distribution; official provenance not independently established",
                },
            )
            os.rename(stage, dest)
    return {"version": version, "executable": str(dest / found[0]), "binary_sha256": binary_sha}


def _claim_slot_fd(fd: int) -> bool:
    if os.name == "nt":
        import msvcrt

        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl

    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _acquire_worker_slot(stack: ExitStack, wait: float) -> int:
    workers = int(os.environ.get("STUDIO_NATIVE_WORKERS", "1"))
    if not 1 <= workers <= 8 or not 0 < wait <= 86400:
        raise ValueError("Native worker limit must be 1..8 and queue wait 0..86400 seconds")
    uid = str(os.getuid()) if hasattr(os, "getuid") else hashlib.sha256(str(Path.home()).encode()).hexdigest()[:16]
    base = Path(tempfile.gettempdir()) / ("studio-native-workers-" + uid)
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink() or not base.is_dir() or (hasattr(os, "getuid") and base.stat().st_uid != os.getuid()):
        raise ValueError("Unsafe native worker lock directory")
    slots: list[int] = []
    for i in range(workers):
        path = base / f"worker-{i}.lock"
        if path.is_symlink():
            raise ValueError("Linked native worker lock refused")
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()):
            raise ValueError("Unsafe native worker lock file")
        if info.st_size == 0:
            os.write(fd, b"\0")
        slots.append(fd)
    deadline = time.monotonic() + wait
    while True:
        for fd in slots:
            if _claim_slot_fd(fd):
                return fd
        if time.monotonic() >= deadline:
            raise TimeoutError("Native worker queue timeout; no worker slot became available")
        time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))


def run_managed(
    script: Path | str,
    args: Sequence[Any] = (),
    *,
    project_dir: Path | str | None = None,
    job_id: str | None = None,
    est_bytes: int = 512 * 1024 * 1024,
    timeout_s: float = 1800.0,
    allow_network: bool = False,
    executable: Path | str | None = None,
    blend_file: Path | str | None = None,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    log_path: Path | str | None = None,
    extra_blender_args: Sequence[str] = (),
    capture_output: bool = False,
    scratch_dir: Path | str | None = None,
    cache_dir: Path | str | None = None,
    cgroup_root: Path | str = "/sys/fs/cgroup",
    netns: bool = False,
    cancel_check: Callable[[], str | None] | None = None,
) -> dict[str, Any]:
    """Run a headless Blender script under flock slot, sanitized env, and ResourceBroker supervision."""
    import settings
    from production_engine.runtime.resource_broker import ResourceBroker

    exe = Path(executable).resolve(strict=True) if executable is not None else Path(settings.blender_exe(required=True))
    jid = job_id or f"blender_{uuid.uuid4().hex[:12]}"
    proj = Path(project_dir).resolve() if project_dir is not None else (_cache_dir(cache_dir) / "managed_jobs" / jid)
    proj.mkdir(parents=True, exist_ok=True)
    cmd: list[str] = [
        str(exe),
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        *[str(x) for x in extra_blender_args],
    ]
    if blend_file is not None:
        cmd.append(str(Path(blend_file).resolve(strict=True)))
    cmd += ["--python", str(Path(script).resolve(strict=True)), "--", *[str(a) for a in args]]
    if netns:                                   # no network namespace access: fail closed, never silently online
        unshare = shutil.which("unshare")
        if not unshare:
            raise RuntimeError("netns isolation requested but 'unshare' is not available")
        cmd = [unshare, "-r", "-n", "--", *cmd]

    run_env = _sanitized_env(env, allow_network=allow_network)
    broker = ResourceBroker(cache_dir=_cache_dir(cache_dir), cgroup_root=cgroup_root, poll_interval_s=0.5)
    wait = float(os.environ.get("STUDIO_NATIVE_WAIT_SECONDS", "3600"))
    with ExitStack() as stack:
        _acquire_worker_slot(stack, wait)
        res = broker.run_subprocess(
            cmd,
            project_dir=proj,
            job_id=jid,
            est_bytes=est_bytes,
            timeout_s=timeout_s,
            env=run_env,
            cwd=cwd or ROOT,
            stdout_path=log_path,
            capture_output=capture_output,
            scratch_dir=scratch_dir,
            cancel_check=cancel_check,
        )
    receipt: dict[str, Any] = {
        "ok": True,
        "job_id": jid,
        "executable": str(exe),
        "command": cmd,
        "returncode": res["returncode"],
        "elapsed_s": res["elapsed_s"],
        "log_path": str(log_path) if log_path is not None else None,
    }
    if capture_output:
        receipt["stdout"] = res["stdout"]
        receipt["stderr"] = res["stderr"]
    return receipt


def run_native(command: Sequence[Any], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    """Bound concurrent headless Blender processes with flock slot, broker lease, and pgid cleanup."""
    from production_engine.runtime.resource_broker import ResourceBroker, kill_process_group

    wait = float(os.environ.get("STUDIO_NATIVE_WAIT_SECONDS", "3600"))
    timeout = kwargs.pop("timeout", None)
    check = kwargs.pop("check", False)
    allow_network = kwargs.pop("allow_network", False)
    est_bytes = int(kwargs.pop("est_bytes", 512 * 1024 * 1024))
    env = _sanitized_env(kwargs.pop("env", None), allow_network=allow_network)
    cmd_list = [str(x) for x in command]
    job_id = f"native_{uuid.uuid4().hex[:12]}"
    proj = _cache_dir() / "managed_jobs"
    proj.mkdir(parents=True, exist_ok=True)
    broker = ResourceBroker()

    with ExitStack() as stack:
        fd = _acquire_worker_slot(stack, wait)
        if os.name != "nt":
            kwargs["pass_fds"] = tuple(set(kwargs.get("pass_fds", ())) | {fd})
        kwargs["env"] = env
        kwargs["start_new_session"] = os.name == "posix"
        with broker.acquire_lease(job_id, est_bytes, project_dir=proj, wait_s=min(60.0, wait)):
            proc = subprocess.Popen(cmd_list, **kwargs)
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_process_group(proc.pid)
                proc.wait(timeout=5.0)
                raise
            except BaseException:
                if proc.poll() is None:
                    kill_process_group(proc.pid)
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        pass
                raise
            result = subprocess.CompletedProcess(cmd_list, proc.returncode, stdout, stderr)
            if check and result.returncode != 0:
                raise subprocess.CalledProcessError(result.returncode, cmd_list, stdout, stderr)
            return result


__all__ = [
    "CYCLES_DEVICE_ORDER",
    "MINIMUM",
    "PINNED",
    "ROOT",
    "SOURCE",
    "SOURCE_SHA256",
    "application_candidates",
    "build_plan",
    "executable_identity",
    "extract_source",
    "install_distribution",
    "negotiate_render_backend",
    "probe_host_profile",
    "require_version",
    "run_managed",
    "run_native",
    "source_info",
]
