#!/usr/bin/env python3
"""Offline environment readiness check for CraftLab Studio.

    python3 setup_check.py                # Full check (requires Blender 5.x+)
    python3 setup_check.py --offline-core # Core offline deps only (Blender optional)
    python3 setup_check.py --json         # Machine-readable JSON report

This script never accesses the network, never installs packages automatically,
and never creates or copies settings.json / keys.env.
"""
from __future__ import annotations

import argparse
import ctypes.util
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CORE_PACKAGES = (
    ("numpy", "numpy", "numeric arrays and math"),
    ("scipy", "scipy", "signal processing and simulation"),
    ("PIL", "Pillow", "image decoding and authoring"),
    ("cv2", "opencv-python-headless", "video frame processing"),
    ("soundfile", "soundfile", "PCM audio IO"),
    ("skimage", "scikit-image", "surface reconstruction"),
    ("yaml", "PyYAML", "structured recipes"),
    ("shapely", "Shapely", "2D planar geometry"),
    ("cairocffi", "cairocffi", "vector typography and rasterization"),
    ("fontTools", "fonttools", "font inspection and shaping metrics"),
)


def _ffmpeg_filters(ffmpeg_bin: str | None) -> dict[str, bool]:
    out = {"loudnorm": False, "ebur128": False, "rubberband": False, "libx264": False}
    if not ffmpeg_bin:
        return out
    try:
        fp = subprocess.run([ffmpeg_bin, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15)
        for key in ("loudnorm", "ebur128", "rubberband"):
            out[key] = f" {key} " in fp.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        ep = subprocess.run([ffmpeg_bin, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15)
        out["libx264"] = "libx264" in ep.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def run_check(*, offline_core: bool = False) -> dict[str, object]:
    problems: list[str] = []
    warnings: list[str] = []

    py_ok = sys.version_info >= (3, 12)
    if not py_ok:
        problems.append(f"Python {sys.version_info[0]}.{sys.version_info[1]} is unsupported (need >= 3.12).")

    packages: dict[str, bool] = {}
    for mod, pip_name, why in CORE_PACKAGES:
        try:
            importlib.import_module(mod)
            packages[pip_name] = True
        except Exception as exc:
            packages[pip_name] = False
            problems.append(
                f"Missing core Python package '{pip_name}' ({why}): {exc}. "
                "Install offline via: python3 dependency_lock.py install --wheelhouse wheelhouse --lock requirements.lock"
            )

    cairo_lib = ctypes.util.find_library("cairo")
    if not cairo_lib:
        problems.append("Missing native shared library 'libcairo2' required by cairocffi.")

    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    if not ffmpeg_bin or not ffprobe_bin:
        problems.append("Missing ffmpeg and/or ffprobe on PATH.")
    filters = _ffmpeg_filters(ffmpeg_bin)
    for req_feat in ("loudnorm", "ebur128", "libx264"):
        if ffmpeg_bin and not filters[req_feat]:
            problems.append(f"FFmpeg is missing required feature '{req_feat}'.")
    if ffmpeg_bin and not filters["rubberband"]:
        warnings.append("FFmpeg 'rubberband' filter absent (optional time-stretch filter).")

    blender_exe = None
    blender_version = None
    try:
        import settings
        from blender_runtime import executable_identity

        blender_exe = settings.blender_exe(required=False)
        if blender_exe:
            blender_version = executable_identity(blender_exe)["version"]
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        warnings.append(f"Blender probe failed: {exc}")

    if not blender_exe:
        msg = "Blender 5.x+ unavailable on this host; native 3D render gates require Blender."
        if offline_core:
            warnings.append(msg)
        else:
            problems.append(msg)

    return {
        "ok": len(problems) == 0,
        "mode": "offline-core" if offline_core else "full",
        "python": sys.version.split()[0],
        "python_ok": py_ok,
        "packages": packages,
        "libcairo2": cairo_lib,
        "ffmpeg": ffmpeg_bin,
        "ffprobe": ffprobe_bin,
        "ffmpeg_filters": filters,
        "blender": blender_exe,
        "blender_version": blender_version,
        "problems": problems,
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline-core", action="store_true", help="Pass when offline core dependencies are healthy even without Blender.")
    ap.add_argument("--json", action="store_true", help="Emit JSON report on stdout.")
    args = ap.parse_args(argv)
    report = run_check(offline_core=args.offline_core)

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        from studio_core import STUDIO_BRAND_NAME
        print(f"Checking environment for {STUDIO_BRAND_NAME}...\n")
        print(f"  [{'OK' if report['python_ok'] else 'MISSING':7s}] Python {report['python']} (requires >= 3.12)")
        missing_pkgs = [k for k, ok in report["packages"].items() if not ok]
        if missing_pkgs:
            print(f"  [MISSING] Core packages missing: {', '.join(missing_pkgs)}")
        else:
            print(f"  [OK     ] Core packages ({len(report['packages'])}/{len(report['packages'])})")
        print(f"  [{'OK' if report['libcairo2'] else 'MISSING':7s}] libcairo2 ({report['libcairo2'] or 'not found'})")
        ff_ok = bool(report["ffmpeg"] and report["ffprobe"])
        print(f"  [{'OK' if ff_ok else 'MISSING':7s}] ffmpeg/ffprobe ({report['ffmpeg'] or 'not found'})")
        if report["blender"]:
            ver = ".".join(map(str, report["blender_version"] or ()))
            print(f"  [OK     ] Blender {ver} ({report['blender']})")
        else:
            tag = "WARN" if args.offline_core else "MISSING"
            print(f"  [{tag:7s}] Blender 5.x+ unavailable")
        for w in report["warnings"]:
            print(f"  [NOTE   ] {w}")
        for p in report["problems"]:
            print(f"  [ERROR  ] {p}")
        print()
        if report["ok"]:
            print("READY (" + report["mode"] + "). Controller: python3 production_studio.py --help")
        else:
            print(f"NOT READY: {len(report['problems'])} issue(s) found.")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
