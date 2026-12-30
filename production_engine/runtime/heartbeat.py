"""Out-of-Blender supervisor: ``studio-heartbeat/v1`` every 30 s and a progress-based stall watchdog.

``progress_seq`` only moves when the watched job produces something new, so a live but wedged Blender
is told apart from a slow one.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from studio_core.io import write_json_atomic

SCHEMA = "studio-heartbeat/v1"
INTERVAL_S = 30.0
STALL_FLOOR_S = 600.0
STALL_CODE = "ERR_STALLED"


def stall_after(t_frame_s: float) -> float:
    return max(10.0 * float(t_frame_s), STALL_FLOOR_S)


def child_rss_mb(root: int | None = None) -> int:
    """Resident memory of every descendant of ``root`` (Linux ``/proc``; 0 elsewhere)."""
    proc = Path("/proc")
    if not proc.is_dir():
        return 0
    parents: dict[int, list[int]] = {}
    rss: dict[int, int] = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fields = dict(line.split(":", 1) for line in (entry / "status").read_text().splitlines() if ":" in line)
        except OSError:
            continue
        pid = int(entry.name)
        parents.setdefault(int(fields.get("PPid", "0").strip()), []).append(pid)
        rss[pid] = int(fields.get("VmRSS", "0 kB").split()[0])
    total, queue = 0, list(parents.get(root or os.getpid(), []))
    while queue:
        pid = queue.pop()
        total += rss.get(pid, 0)
        queue += parents.get(pid, [])
    return total // 1024


def gpu_memory_mb() -> int:
    tool = shutil.which("nvidia-smi")
    if not tool:
        return 0
    try:
        out = subprocess.run([tool, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        return max((int(v) for v in out.stdout.split()), default=0) if out.returncode == 0 else 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0


class Heartbeat:
    def __init__(self, path: Path | str, *, session: str, epoch: int, interval_s: float = INTERVAL_S,
                 clock: Callable[[], float] = time.monotonic, vram_probe: Callable[[], int] = gpu_memory_mb,
                 rss_probe: Callable[[], int] = child_rss_mb):
        self.path, self.session, self.epoch, self.interval_s = Path(path), session, epoch, interval_s
        self.clock, self.vram_probe, self.rss_probe = clock, vram_probe, rss_probe
        self.seq = self.progress_seq = 0
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._phase, self._shot = "verify", None
        self._progress: Callable[[], Any] | None = None
        self._limit: float | None = None
        self._seen: Any = None
        self._changed = clock()

    def task(self, phase: str, shot: str | None = None, *, progress: Callable[[], Any] | None = None,
             stall_after_s: float | None = None) -> None:
        with self._lock:
            self._phase, self._shot, self._progress, self._limit = phase, shot, progress, stall_after_s
            self._seen = progress() if progress else None
            self._changed = self.clock()
            self.progress_seq += 1

    def _sample(self) -> None:
        if self._progress is None:
            return
        value = self._progress()
        if value != self._seen:
            self._seen, self._changed = value, self.clock()
            self.progress_seq += 1

    def stall_reason(self) -> str | None:
        """Polled by the process supervisor while a job runs."""
        with self._lock:
            self._sample()
            if self._limit is None or self.clock() - self._changed <= self._limit:
                return None
            return f"{STALL_CODE}: no progress on {self._shot} for more than {int(self._limit)} s"

    def beat(self) -> dict[str, Any]:
        with self._lock:
            self._sample()
            self.seq += 1
            record = {"schema": SCHEMA, "session": self.session, "epoch": self.epoch, "seq": self.seq,
                      "progress_seq": self.progress_seq, "phase": self._phase, "shot": self._shot,
                      "vram_mb": self.vram_probe(), "rss_mb": self.rss_probe(),
                      "updated_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
            try:
                write_json_atomic(self.path, record, sort_keys=True)
            except OSError:
                pass                              # a flaky Drive mount must not kill the render
            return record

    def __enter__(self) -> "Heartbeat":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.beat()

        def loop() -> None:
            while not self._stop.wait(self.interval_s):
                self.beat()

        self._thread = threading.Thread(target=loop, name="studio-heartbeat", daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5.0)
        self.task("stopped")
        self.beat()
