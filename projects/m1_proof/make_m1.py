#!/usr/bin/env python3
"""Rebuild the M1 Early Proof Film: masters -> 3 linked shots -> m1_proxy.mp4."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

import blender_runtime
from production_engine import time_contracts
from production_engine.verify.audit import video_report
from studio_core.types import parse_fps


def render():
    blender_runtime.run_managed(HERE / "build_masters.py", [str(HERE)], project_dir=HERE, job_id="m1_masters")
    out = subprocess.run(
        [sys.executable, str(ROOT / "production_studio.py"), "render", "sequence", str(HERE),
         "--tier", "proxy", "--samples", "4", "--format", "640x360", "--silent", "--json"],
        cwd=ROOT, capture_output=True, text=True,
    )
    if out.returncode:
        sys.exit(out.stdout + out.stderr)


def main():
    if "--assemble-only" not in sys.argv:
        render()
    shots = json.loads((HERE / "project_snapshot.json").read_text())["shots"]
    frames = HERE / "frames"
    shutil.rmtree(frames, ignore_errors=True)
    frames.mkdir()
    for sid, shot in shots.items():
        for f in range(*shot["frame_range"]):
            shutil.copyfile(HERE / "shots" / sid / "frames_proxy" / f"frame_{f:06d}.png", frames / f"frame_{f:06d}.png")
    end = max(s["frame_range"][1] for s in shots.values())
    clock = time_contracts.FrameClock(fps=parse_fps("24000/1001"), start=0, end=end, audio=None)
    target = HERE / "m1_proxy.mp4"
    target.unlink(missing_ok=True)
    time_contracts.encode_movie(clock, frames, HERE, target)
    print(json.dumps(video_report(target), indent=2))


if __name__ == "__main__":
    main()
