"""Frozen-archive regression runner (supports .zip and .tar.gz/.tgz/.tar).

Discovers both consolidated ``tests/<suite>`` and legacy ``tests_*`` suites,
isolates each suite in a fresh extracted temp tree, enforces ``os.killpg`` cleanup,
and checks that zero source/document bytes inside the extracted archive changed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

from studio_core.io import PathSafetyError, sha256_file, write_json_atomic
from studio_core.types import need


def _is_tar(path: Path) -> bool:
    name = path.name.lower()
    return name.endswith((".tar.gz", ".tgz", ".tar", ".tar.bz2", ".tar.xz"))


def _safe_member_name(name: str) -> None:
    p = Path(name)
    need(
        bool(name)
        and not p.is_absolute()
        and ".." not in p.parts
        and "\\" not in name
        and "\x00" not in name,
        f"Unsafe archive member: {name!r}",
        exc=PathSafetyError,
    )


def _discover_suites_from_names(names: list[str], prefix: str) -> list[str]:
    suites: set[str] = set()
    for n in names:
        if not n.startswith(prefix):
            continue
        rel = n[len(prefix):]
        parts = rel.split("/")
        fname = parts[-1]
        if not (fname.startswith("test") and fname.endswith(".py")):
            continue
        if len(parts) >= 2 and parts[0].startswith("tests_"):
            suites.add(parts[0])
        elif len(parts) >= 3 and parts[0] == "tests" and parts[1] != "__pycache__":
            suites.add(f"tests/{parts[1]}")
    return sorted(suites)


def inspect_archive(path: Path | str) -> tuple[str, list[str]]:
    """Validate archive integrity and return ``(root_prefix, sorted_suites)``."""
    p = Path(path)
    if _is_tar(p):
        with tarfile.open(p, "r:*") as tf:
            members = tf.getmembers()
            names = [m.name.lstrip("./") if m.name.startswith("./") else m.name for m in members]
            need(len(names) == len(set(names)), "Duplicate tar archive member")
            for m, clean in zip(members, names):
                if not clean:
                    continue
                _safe_member_name(clean)
                need(not m.issym() and not m.islnk(), f"Symlink/hardlink refused in archive: {clean}")
            matches = [n[:-len("production_studio.py")] for n in names if n.endswith("production_studio.py") and n.count("/") <= 1]
            need(len(matches) == 1, f"Expected one Studio root in archive, found {len(matches)}")
            prefix = matches[0]
            if prefix:
                need(all(not n or n.startswith(prefix) or n == prefix.rstrip("/") for n in names), "Mixed archive roots")
            suites = _discover_suites_from_names(names, prefix)
            need(bool(suites), "No regression suites found in archive")
            return prefix, suites

    with zipfile.ZipFile(p) as z:
        items = z.infolist()
        names = [i.filename for i in items]
        need(len(names) == len(set(names)) and z.testzip() is None, "Archive integrity failure")
        for i in items:
            _safe_member_name(i.filename)
            need((i.external_attr >> 16) & 0o170000 != 0o120000, f"Symlink refused in archive: {i.filename}")
        matches = [n[:-len("production_studio.py")] for n in names if n.endswith("production_studio.py") and n.count("/") <= 1]
        need(len(matches) == 1, f"Expected one Studio root in archive, found {len(matches)}")
        prefix = matches[0]
        if prefix:
            need(all(n.startswith(prefix) for n in names), "Mixed archive roots")
        suites = _discover_suites_from_names(names, prefix)
        need(bool(suites), "No regression suites found in archive")
        return prefix, suites


def _extract_and_source_hashes(archive: Path, tmp: Path) -> dict[str, bytes]:
    expected_code: dict[str, bytes] = {}
    if _is_tar(archive):
        with tarfile.open(archive, "r:*") as tf:
            for m in tf.getmembers():
                clean = m.name.lstrip("./") if m.name.startswith("./") else m.name
                if not clean:
                    continue
                _safe_member_name(clean)
                need(not m.issym() and not m.islnk(), f"Symlink refused in archive: {clean}")
                target = (tmp / clean).resolve()
                need(target.is_relative_to(tmp.resolve()), f"Archive path escapes temp dir: {clean}")
                if m.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fobj = tf.extractfile(m)
                    data = fobj.read() if fobj is not None else b""
                    target.write_bytes(data)
                    if Path(clean).suffix in (".py", ".md"):
                        expected_code[clean] = hashlib.sha256(data).digest()
        return expected_code

    with zipfile.ZipFile(archive) as z:
        z.extractall(tmp)
        for i in z.infolist():
            if not i.is_dir() and Path(i.filename).suffix in (".py", ".md"):
                expected_code[i.filename] = hashlib.sha256(z.read(i)).digest()
    return expected_code


def run(
    archive: Path | str,
    output: Path | str | None = None,
    suites: list[str] | None = None,
    timeout: int = 1800,
) -> dict[str, Any]:
    archive_path = Path(archive).resolve(strict=True)
    if output is None:
        out_dir = Path(tempfile.mkdtemp(prefix="studio-regression-"))
    else:
        out_dir = Path(output).resolve()
        need(not out_dir.exists(), "Choose a fresh regression output directory")
        out_dir.mkdir(parents=True)

    before = sha256_file(archive_path)
    prefix, all_suites = inspect_archive(archive_path)
    chosen = all_suites if not suites else list(suites)
    need(len(chosen) == len(set(chosen)) and set(chosen) <= set(all_suites), f"Unknown or repeated suite: {chosen}; available: {all_suites}")
    need(type(timeout) is int and 1 <= timeout <= 86400, "Suite timeout outside budget")

    results: list[dict[str, Any]] = []
    runtime: dict[str, Any] = {
        "python": sys.version.split()[0],
        "executable": str(Path(sys.executable).resolve()),
        "executable_sha256": sha256_file(Path(sys.executable).resolve()),
        "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"),
    }
    try:
        import settings
        from blender_runtime import executable_identity

        exe = settings.blender_exe(required=False)
        runtime["blender"] = executable_identity(exe) if exe else None
    except (OSError, ValueError):
        runtime["blender"] = None

    def write_report() -> dict[str, Any]:
        passed = (
            all(r["status"] == "passed" and not r["skipped"] for r in results)
            and len(results) == len(all_suites)
            and set(chosen) == set(all_suites)
        )
        state = {
            "schema": "studio-frozen-regression/v1",
            "archive_sha256": before,
            "archive_bytes": archive_path.stat().st_size,
            "runtime": runtime,
            "discovered_suites": all_suites,
            "selected_suites": chosen,
            "results": results,
            "complete": len(results) == len(chosen),
            "all_suites_passed": all(r["status"] == "passed" for r in results) and len(results) == len(chosen),
            "all_suites_passed_without_skips": passed,
            "production_approved": False,
        }
        write_json_atomic(out_dir / "report.json", state)
        return state

    for suite in chosen:
        start = time.monotonic()
        safe_log = suite.replace("/", "_") + ".log"
        log = out_dir / safe_log
        with tempfile.TemporaryDirectory(prefix="studio-frozen-suite-") as tmp:
            tmp_path = Path(tmp)
            expected_code = _extract_and_source_hashes(archive_path, tmp_path)
            tree = tmp_path / prefix if prefix else tmp_path
            child_env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            if runtime.get("blender"):
                child_env["BLENDER"] = runtime["blender"]["executable"]
            with log.open("wb") as f:
                cmd = [sys.executable, "-m", "unittest", "discover", "-s", suite, "-t", ".", "-p", "test*.py", "-v"]
                proc = subprocess.Popen(
                    cmd,
                    cwd=tree,
                    env=child_env,
                    stdout=f,
                    stderr=subprocess.STDOUT,
                    start_new_session=(os.name == "posix"),
                )
                timed = False
                try:
                    rc = proc.wait(timeout=timeout)
                except BaseException as exc:
                    timed = isinstance(exc, subprocess.TimeoutExpired)
                    if os.name == "posix":
                        os.killpg(proc.pid, signal.SIGTERM)
                    else:
                        proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        if os.name == "posix":
                            os.killpg(proc.pid, signal.SIGKILL)
                        else:
                            proc.kill()
                        proc.wait()
                    rc = proc.returncode
                    if not timed:
                        raise
            text = log.read_text(errors="replace")
            totals = re.findall(r"^Ran (\d+) tests? in ", text, re.M)
            count = int(totals[-1]) if totals else None
            footer = re.search(r"^(OK|FAILED)(?: \(([^)]*)\))?$", text, re.M)
            skipped = 0
            if footer and footer.group(2):
                v = re.search(r"skipped=(\d+)", footer.group(2))
                skipped = int(v.group(1)) if v else 0
            status = "timed_out" if timed else ("passed" if rc == 0 and count is not None and footer and footer.group(1) == "OK" else "failed")
            changed = []
            for rel_file, exp_hash in expected_code.items():
                fp = tmp_path / rel_file
                if not fp.is_file() or hashlib.sha256(fp.read_bytes()).digest() != exp_hash:
                    changed.append(rel_file)
            if changed:
                status = "source_changed"
            results.append(
                {
                    "suite": suite,
                    "status": status,
                    "exit_code": rc,
                    "test_count": count,
                    "skipped": skipped,
                    "duration_seconds": round(time.monotonic() - start, 3),
                    "log": log.name,
                    "log_sha256": sha256_file(log),
                    "source_changes": changed,
                }
            )
        need(sha256_file(archive_path) == before, "Frozen archive changed during testing")
        write_report()
    return write_report()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--archive", dest="archive_opt")
    p.add_argument("archive_pos", nargs="?")
    p.add_argument("--output", dest="output_opt")
    p.add_argument("output_pos", nargs="?")
    p.add_argument("--suite", action="append")
    p.add_argument("--timeout", type=int, default=1800)
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    archive = a.archive_opt or a.archive_pos
    if not archive:
        p.error("Provide --archive <path> or positional archive path")
    output = a.output_opt or a.output_pos
    r = run(archive, output, a.suite, a.timeout)
    print(json.dumps(r, indent=2))
    return 0 if r["complete"] and all(x["status"] == "passed" for x in r["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
