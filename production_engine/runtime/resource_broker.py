"""Cgroup-aware memory lease broker, flock concurrency guard, and process-group supervisor."""

from __future__ import annotations

import dataclasses
import fcntl
import os
import shutil
import signal
import subprocess
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Callable

from studio_core.io import (
    ResourceLimitError,
    SubprocessFailureError,
    copy_chunked,
    read_json_strict,
    studio_root,
    write_json_atomic,
)
from studio_core.types import EpistemicTag

_CGROUP_V1_SENTINEL = 1 << 60
_GIB = 1024 ** 3


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _proc_start_ticks(pid: int) -> int | None:
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        raw = stat_path.read_text(encoding="utf-8")
    except OSError:
        return None
    rparen = raw.rfind(")")
    if rparen < 0:
        return None
    rest = raw[rparen + 2 :].split()
    if len(rest) < 20:
        return None
    try:
        return int(rest[19])  # field 22 (1-indexed), after comm + state(idx 0)
    except ValueError:
        return None


def _pid_matches(pid: int, expected_ticks: int | None) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    if expected_ticks is not None:
        actual = _proc_start_ticks(pid)
        if actual is None or actual != expected_ticks:
            return False
    return True


def _process_group_rss_bytes(pgid: int) -> int:
    """Sum RSS of all processes currently in process group ``pgid`` via /proc."""
    total = 0
    proc_dir = Path("/proc")
    if not proc_dir.is_dir():
        return 0
    for entry in proc_dir.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            pid = int(entry.name)
            if os.getpgid(pid) != pgid:
                continue
            status = (entry / "status").read_text(encoding="utf-8")
        except OSError:
            continue
        for line in status.splitlines():
            if line.startswith("VmRSS:"):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    total += int(parts[1]) * 1024
                break
    return total


@dataclasses.dataclass(frozen=True)
class HostMemoryProbe:
    source: str
    limit_bytes: int
    current_bytes: int
    epistemic_tag: str = EpistemicTag.OBSERVED.value


def probe_memory(
    *,
    cgroup_root: Path | str = "/sys/fs/cgroup",
    meminfo_path: Path | str = "/proc/meminfo",
) -> HostMemoryProbe:
    """Probe effective memory limit & usage: cgroup v2 -> cgroup v1 -> /proc/meminfo -> fallback."""
    cg = Path(cgroup_root)

    # 1. cgroup v2
    v2_max = cg / "memory.max"
    v2_cur = cg / "memory.current"
    if v2_max.is_file() and v2_cur.is_file():
        try:
            raw_max = v2_max.read_text(encoding="utf-8").strip()
            raw_cur = v2_cur.read_text(encoding="utf-8").strip()
            if raw_max != "max":
                lim = int(raw_max)
                cur = int(raw_cur)
                if 0 < lim < _CGROUP_V1_SENTINEL:
                    return HostMemoryProbe(source="cgroup_v2", limit_bytes=lim, current_bytes=max(0, cur))
        except (OSError, ValueError):
            pass

    # 2. cgroup v1
    v1_lim = cg / "memory" / "memory.limit_in_bytes"
    v1_use = cg / "memory" / "memory.usage_in_bytes"
    if v1_lim.is_file() and v1_use.is_file():
        try:
            lim = int(v1_lim.read_text(encoding="utf-8").strip())
            use = int(v1_use.read_text(encoding="utf-8").strip())
            if 0 < lim < _CGROUP_V1_SENTINEL:
                return HostMemoryProbe(source="cgroup_v1", limit_bytes=lim, current_bytes=max(0, use))
        except (OSError, ValueError):
            pass

    # 3. /proc/meminfo
    mi = Path(meminfo_path)
    if mi.is_file():
        try:
            vals: dict[str, int] = {}
            for line in mi.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    vals[parts[0].rstrip(":")] = int(parts[1]) * 1024
            total = vals.get("MemTotal", 0)
            avail = vals.get("MemAvailable", vals.get("MemFree", 0))
            if total > 0:
                return HostMemoryProbe(
                    source="proc_meminfo",
                    limit_bytes=total,
                    current_bytes=max(0, total - avail),
                )
        except OSError:
            pass

    # 4. Non-Linux / conservative fallback
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        psize = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and psize > 0:
            return HostMemoryProbe(
                source="sysconf",
                limit_bytes=int(pages * psize),
                current_bytes=0,
                epistemic_tag=EpistemicTag.INFERRED.value,
            )
    except (ValueError, OSError, AttributeError):
        pass

    return HostMemoryProbe(
        source="fallback_4gib",
        limit_bytes=4 * _GIB,
        current_bytes=0,
        epistemic_tag=EpistemicTag.INFERRED.value,
    )


def kill_process_group(pgid: int, grace_s: float = 3.0) -> None:
    """Terminate an entire process group: SIGTERM, wait grace_s, then SIGKILL."""
    if os.name != "posix":
        try:
            os.kill(pgid, signal.SIGTERM)
        except OSError:
            pass
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return


def _write_quarantine(
    project_dir: Path,
    job_id: str,
    *,
    scratch_dir: Path | None,
    error_code: str,
    exit_code: int,
    reason: str,
    peak_bytes: int,
    limit_bytes: int,
) -> Path:
    qdir = project_dir / ".quarantine" / job_id
    qdir.mkdir(parents=True, exist_ok=True)
    if scratch_dir is not None and scratch_dir.is_dir():
        dest_scratch = qdir / "scratch"
        if dest_scratch.exists():
            shutil.rmtree(dest_scratch)
        shutil.move(str(scratch_dir), str(dest_scratch))
    write_json_atomic(
        qdir / "failure.json",
        {
            "job_id": job_id,
            "error_code": error_code,
            "exit_code": exit_code,
            "reason": reason,
            "peak_bytes": peak_bytes,
            "limit_bytes": limit_bytes,
            "utc": _utc_now(),
        },
        sort_keys=True,
    )
    return qdir


class ResourceBroker:
    """Memory-aware lease broker enforcing soft/hard ceilings and hysteresis cooldown."""

    def __init__(
        self,
        cache_dir: Path | str | None = None,
        *,
        cgroup_root: Path | str = "/sys/fs/cgroup",
        meminfo_path: Path | str = "/proc/meminfo",
        soft_fraction: float = 0.75,
        hard_fraction: float = 0.85,
        cooldown_fraction: float = 0.70,
        cooldown_seconds: float = 5.0,
        poll_interval_s: float = 0.5,
        grace_s: float = 3.0,
    ) -> None:
        base_cache = Path(cache_dir) if cache_dir is not None else (studio_root() / "assets" / "cache")
        self.broker_dir = base_cache / "broker"
        self.lock_path = self.broker_dir / "leases.lock"
        self.table_path = self.broker_dir / "leases.json"
        self.cgroup_root = Path(cgroup_root)
        self.meminfo_path = Path(meminfo_path)
        self.soft_fraction = soft_fraction
        self.hard_fraction = hard_fraction
        self.cooldown_fraction = cooldown_fraction
        self.cooldown_seconds = cooldown_seconds
        self.poll_interval_s = poll_interval_s
        self.grace_s = grace_s
        self._last_high_water: float | None = None

    def probe(self) -> HostMemoryProbe:
        return probe_memory(cgroup_root=self.cgroup_root, meminfo_path=self.meminfo_path)

    def max_workers(self, probe: HostMemoryProbe | None = None) -> int:
        p = probe or self.probe()
        if p.limit_bytes <= 8 * _GIB:
            return 1
        return max(1, min(8, os.cpu_count() or 1))

    def _with_table_lock(self):
        self.broker_dir.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return fh

    def _load_table_locked(self) -> dict[str, Any]:
        if not self.table_path.is_file():
            return {"leases": {}}
        try:
            doc = read_json_strict(self.table_path)
            if isinstance(doc, dict) and isinstance(doc.get("leases"), dict):
                return doc
        except Exception:
            pass
        return {"leases": {}}

    def _reap_stale_locked(self, doc: dict[str, Any]) -> bool:
        changed = False
        leases = doc["leases"]
        for job_id in list(leases):
            row = leases[job_id]
            pid = int(row.get("pid", 0))
            ticks = row.get("start_time_ticks")
            if not _pid_matches(pid, ticks):
                leases.pop(job_id, None)
                changed = True
        return changed

    @contextmanager
    def acquire_lease(
        self,
        job_id: str,
        est_bytes: int,
        *,
        project_dir: Path | str,
        wait_s: float = 30.0,
        worker_pid: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Acquire a memory & worker-count lease, reaping stale PIDs automatically."""
        deadline = time.monotonic() + max(0.0, wait_s)
        owner_pid = worker_pid if worker_pid is not None else os.getpid()
        quarantine_dir = str(Path(project_dir) / ".quarantine" / job_id)
        record: dict[str, Any] | None = None

        while True:
            probe = self.probe()
            now = time.monotonic()
            ratio = probe.current_bytes / max(1, probe.limit_bytes)
            if ratio >= self.hard_fraction:
                self._last_high_water = now
            fh = self._with_table_lock()
            try:
                doc = self._load_table_locked()
                if self._reap_stale_locked(doc):
                    write_json_atomic(self.table_path, doc, sort_keys=True)
                leases = doc["leases"]
                used_est = sum(int(r.get("est_bytes", 0)) for r in leases.values())
                soft_limit = int(probe.limit_bytes * self.soft_fraction)
                cooling = (
                    self._last_high_water is not None
                    and (ratio > self.cooldown_fraction or (now - self._last_high_water) < self.cooldown_seconds)
                )
                if (
                    not cooling
                    and len(leases) < self.max_workers(probe)
                    and (used_est + est_bytes <= soft_limit or not leases)
                    and ratio < self.hard_fraction
                ):
                    record = {
                        "pid": owner_pid,
                        "start_time_ticks": _proc_start_ticks(owner_pid),
                        "job_id": job_id,
                        "est_bytes": int(est_bytes),
                        "quarantine_dir": quarantine_dir,
                        "acquired_utc": _utc_now(),
                    }
                    leases[job_id] = record
                    write_json_atomic(self.table_path, doc, sort_keys=True)
                    break
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()

            if time.monotonic() >= deadline:
                raise ResourceLimitError(
                    f"Broker lease timeout for {job_id} (mem ratio={ratio:.2f}, limit={probe.limit_bytes})",
                    details={"job_id": job_id, "ratio": ratio, "limit_bytes": probe.limit_bytes},
                )
            time.sleep(min(self.poll_interval_s, max(0.02, deadline - time.monotonic())))

        try:
            yield record
        finally:
            fh = self._with_table_lock()
            try:
                doc = self._load_table_locked()
                if job_id in doc["leases"]:
                    doc["leases"].pop(job_id, None)
                    write_json_atomic(self.table_path, doc, sort_keys=True)
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                fh.close()

    def run_subprocess(
        self,
        cmd: list[Any] | tuple[Any, ...],
        *,
        project_dir: Path | str,
        job_id: str,
        est_bytes: int,
        timeout_s: float = 1800.0,
        env: dict[str, str] | None = None,
        cwd: Path | str | None = None,
        stdout_path: Path | str | None = None,
        capture_output: bool = False,
        scratch_dir: Path | str | None = None,
        outputs_map: dict[Path | str, Path | str] | None = None,
        cancel_check: Callable[[], str | None] | None = None,
    ) -> dict[str, Any]:
        """Run a child command in its own process group under broker memory/timeout supervision."""
        proj = Path(project_dir).resolve()
        scratch = Path(scratch_dir).resolve() if scratch_dir is not None else None
        log_fh = None
        stdout_arg: Any = subprocess.PIPE if capture_output else None
        stderr_arg: Any = subprocess.PIPE if capture_output else None
        if stdout_path is not None:
            log_p = Path(stdout_path)
            log_p.parent.mkdir(parents=True, exist_ok=True)
            log_fh = log_p.open("wb")
            stdout_arg = log_fh
            stderr_arg = subprocess.STDOUT

        start_time = time.monotonic()
        peak_bytes = 0
        probe = self.probe()
        hard_limit = int(probe.limit_bytes * self.hard_fraction)

        try:
            with self.acquire_lease(job_id, est_bytes, project_dir=proj, wait_s=min(60.0, timeout_s)):
                proc = subprocess.Popen(
                    [str(x) for x in cmd],
                    cwd=str(cwd) if cwd is not None else None,
                    env=env,
                    stdout=stdout_arg,
                    stderr=stderr_arg,
                    start_new_session=(os.name == "posix"),
                    text=capture_output,
                )
                try:
                    while proc.poll() is None:
                        elapsed = time.monotonic() - start_time
                        probe = self.probe()
                        hard_limit = int(probe.limit_bytes * self.hard_fraction)
                        pg_rss = _process_group_rss_bytes(proc.pid) if os.name == "posix" else 0
                        effective_cur = max(probe.current_bytes, pg_rss)
                        peak_bytes = max(peak_bytes, effective_cur)
                        if effective_cur >= hard_limit:
                            self._last_high_water = time.monotonic()
                            kill_process_group(proc.pid, grace_s=self.grace_s)
                            proc.wait(timeout=5.0)
                            qdir = _write_quarantine(
                                proj,
                                job_id,
                                scratch_dir=scratch,
                                error_code="OOM_HARD_CEILING",
                                exit_code=4,
                                reason=f"Memory usage {effective_cur} >= hard ceiling {hard_limit} (limit {probe.limit_bytes})",
                                peak_bytes=peak_bytes,
                                limit_bytes=probe.limit_bytes,
                            )
                            raise ResourceLimitError(
                                f"Job {job_id} killed: exceeded 85% memory ceiling",
                                details={"job_id": job_id, "quarantine_dir": str(qdir), "peak_bytes": peak_bytes},
                            )
                        if elapsed >= timeout_s:
                            kill_process_group(proc.pid, grace_s=self.grace_s)
                            proc.wait(timeout=5.0)
                            qdir = _write_quarantine(
                                proj,
                                job_id,
                                scratch_dir=scratch,
                                error_code="TIMEOUT",
                                exit_code=4,
                                reason=f"Job exceeded timeout_s={timeout_s}",
                                peak_bytes=peak_bytes,
                                limit_bytes=probe.limit_bytes,
                            )
                            raise ResourceLimitError(
                                f"Job {job_id} killed: timeout after {timeout_s}s",
                                details={"job_id": job_id, "quarantine_dir": str(qdir), "elapsed_s": elapsed},
                            )
                        reason = cancel_check() if cancel_check is not None else None
                        if reason:                      # the caller's watchdog; not a crash, so no quarantine
                            kill_process_group(proc.pid, grace_s=self.grace_s)
                            proc.wait(timeout=5.0)
                            raise ResourceLimitError(f"Job {job_id} cancelled: {reason}",
                                                     details={"job_id": job_id, "cancelled": reason})
                        time.sleep(self.poll_interval_s)

                    out_text, err_text = proc.communicate() if capture_output else ("", "")
                    rc = proc.returncode
                except BaseException:
                    if proc.poll() is None:
                        kill_process_group(proc.pid, grace_s=self.grace_s)
                        try:
                            proc.wait(timeout=5.0)
                        except subprocess.TimeoutExpired:
                            pass
                    raise
        finally:
            if log_fh is not None:
                log_fh.close()

        elapsed = time.monotonic() - start_time
        if rc != 0:
            qdir = _write_quarantine(
                proj,
                job_id,
                scratch_dir=scratch,
                error_code="SUBPROCESS_FAILED",
                exit_code=rc,
                reason=f"Child exited with return code {rc}",
                peak_bytes=peak_bytes,
                limit_bytes=probe.limit_bytes,
            )
            raise SubprocessFailureError(
                f"Job {job_id} failed with return code {rc}",
                details={
                    "job_id": job_id,
                    "returncode": rc,
                    "quarantine_dir": str(qdir),
                    "stderr": (err_text or "")[-2000:],
                },
            )

        copied: dict[str, dict[str, Any]] = {}
        if outputs_map:
            for src_item, dst_item in outputs_map.items():
                digest, size = copy_chunked(src_item, dst_item)
                copied[str(dst_item)] = {"sha256": digest, "size_bytes": size}

        return {
            "ok": True,
            "job_id": job_id,
            "returncode": rc,
            "elapsed_s": round(elapsed, 4),
            "peak_bytes": peak_bytes,
            "limit_bytes": probe.limit_bytes,
            "stdout": out_text or "",
            "stderr": err_text or "",
            "outputs": copied,
        }
