"""L9 capability probes: ``160x90`` Blender marker probe for the ``b = f + K`` frame map and RNA engine enums.

``honored`` requires L2 output measurement (rendered pixels), never mere acceptance of a field.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import blender_runtime
from studio_core.io import IntegrityError, StudioError, read_json_strict, write_json_atomic
from studio_core.types import need
from studio_core.wire import DEFAULT_FRAME_OFFSET

ROOT = Path(__file__).resolve().parents[1]
PROBE_WORKER = ROOT / "blender" / "studio_probe_worker.py"
PROBE_JOB_SCHEMA = "studio-probe-job/v1"
PROBE_RECEIPT_SCHEMA = "studio-probe-receipt/v1"
MARKER_SIZE = (160, 90)
_LABELS = {"R": (1.0, 0.0, 0.0), "G": (0.0, 1.0, 0.0), "B": (0.0, 0.0, 1.0)}


class FrameMapError(StudioError, ValueError):
    default_code = "ERR_FRAME_MAP"
    default_exit_code = 3


def marker_frames(frames: int) -> list[int]:
    need(frames >= 3, "Marker probe requires F >= 3")
    return sorted({0, 1, frames - 1})


def expected_labels(frames: int) -> dict[int, str]:
    """Canonical frame -> dominant color label shown by the marker scene (``R``, ``G``, ``B``, or ``N`` neutral)."""
    return {0: "R", 1: "G", frames - 1: "B"}


def classify_rgb(mean_rgb: tuple[float, float, float]) -> str:
    """Dominant-channel label (robust to AgX desaturation); ``N`` when channels are not clearly separated."""
    r, g, b = mean_rgb
    hi, mid = sorted((r, g, b), reverse=True)[:2]
    if hi < 12 or hi - mid < 20:
        return "N"
    return "RGB"[(r, g, b).index(hi)]


def measure_png_label(path: Path | str) -> tuple[str, tuple[float, float, float]]:
    from PIL import Image, ImageStat

    with Image.open(path) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        box = rgb.crop((w // 4, h // 4, 3 * w // 4, 3 * h // 4))
        r, g, b = ImageStat.Stat(box).mean
    mean = (float(r), float(g), float(b))
    return classify_rgb(mean), mean


def marker_probe(
    frames: int,
    out_dir: Path | str,
    *,
    frame_offset: int = DEFAULT_FRAME_OFFSET,
    engine: str = "EEVEE",
    render_shift: int = 0,
    timeout_s: float = 600.0,
    raise_on_fail: bool = True,
) -> dict[str, Any]:
    """Render the ``{0, 1, F-1}`` markers at ``b = f + K`` and measure them.

    ``render_shift`` (test hook) deliberately mis-maps the render by N frames; the probe must then fail with
    ``ERR_FRAME_MAP``. Returns a probe record usable as a ``studio-capability/v1`` probe entry.
    """
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    job = {
        "schema": PROBE_JOB_SCHEMA,
        "frames": int(frames),
        "frame_offset": int(frame_offset),
        "render_shift": int(render_shift),
        "size": list(MARKER_SIZE),
        "engine": engine,
        "out_dir": str(out),
    }
    job_path, receipt_path = out / "probe_job.json", out / "probe_receipt.json"
    write_json_atomic(job_path, job, sort_keys=True)
    receipt_path.unlink(missing_ok=True)
    blender_runtime.run_managed(
        PROBE_WORKER,
        [job_path, receipt_path],
        project_dir=out / "managed",
        job_id=f"probe_markers_{frames}_{frame_offset}_{render_shift}",
        timeout_s=timeout_s,
        capture_output=True,
    )
    rcpt = read_json_strict(receipt_path)
    need(rcpt.get("schema") == PROBE_RECEIPT_SCHEMA, "Bad probe receipt schema", exc=IntegrityError)
    pattern = "frame_{:06d}.png"
    want = expected_labels(frames)
    observed: dict[str, dict[str, Any]] = {}
    mismatched: list[int] = []
    for f in marker_frames(frames):
        png = out / "frames" / pattern.format(f)
        label, mean = measure_png_label(png)
        observed[str(f)] = {"label": label, "expected": want[f], "mean_rgb": [round(v, 2) for v in mean], "file": png.name}
        if label != want[f]:
            mismatched.append(f)
    engines = list(rcpt["engines"])
    engine_ok = rcpt["actual_engine"] in engines
    ok = not mismatched and engine_ok
    record = {
        "id": f"markers_{frames}_{frame_offset}",
        "feature": "frame_map.offset",
        "level": "L2",
        "status": "honored" if ok else "rejected",
        "measured": {
            "frame_offset": int(frame_offset),
            "frames": int(frames),
            "engines": engines,
            "actual_engine": rcpt["actual_engine"],
            "blender_version": rcpt["blender_version"],
            "markers": observed,
            "mismatched": mismatched,
        },
        "artifact": "frames",
        "artifact_sha256": None,
    }
    write_json_atomic(out / "marker_probe.json", record, sort_keys=True)
    if not ok and raise_on_fail:
        raise FrameMapError(
            f"Marker probe failed: mismatched canonical frames {mismatched}; engine_ok={engine_ok}",
            details={"mismatched": mismatched, "actual_engine": rcpt["actual_engine"], "engines": engines},
        )
    return record


def load_probe(path: Path | str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# CPU contract suite (no Blender) & capability package
# ---------------------------------------------------------------------------


def cpu_probes() -> list[dict[str, Any]]:
    """L2 measurements that need no Blender: protocol, clock, cadence, then the audio and contract suite."""
    from studio_core import wire
    from studio_pipeline import cpu_probes as suite

    out: list[dict[str, Any]] = []

    def rec(pid: str, feature: str, ok: bool, measured: Any) -> None:
        out.append(
            {
                "id": pid,
                "feature": feature,
                "level": "L2",
                "status": "honored" if ok else "rejected",
                "measured": measured,
                "artifact": None,
                "artifact_sha256": None,
            }
        )

    try:
        lock_sha = wire.verify_protocol_lock()
        rec("protocol_lock", "wire.protocol_lock", True, {"protocol": lock_sha})
    except StudioError as exc:
        rec("protocol_lock", "wire.protocol_lock", False, {"error": exc.code})
    clock_ok = wire.samples_for(1630, (24000, 1001)) == 3_263_260 and wire.samples_for(24, (24, 1)) == 48_000
    rec("clock_samples", "clock.samples_48k", clock_ok, {"F1630_24000_1001": wire.samples_for(1630, (24000, 1001))})
    from studio_core.shot_style import held_frame_anchored

    rec(
        "anchored_cadence",
        "shot.on_2s_contact_anchor",
        held_frame_anchored(7, [0, 7], 2) == 7 and held_frame_anchored(8, [0, 7], 2) == 7,
        {"contact_frame_shown": held_frame_anchored(7, [0, 7], 2)},
    )
    return out + suite.run()


_STATUS_RANK = {"honored": 0, "ignored": 1, "rejected": 2}


def build_capability_report(probes: list[dict[str, Any]], *, frame_offset: int, engines: list[str], blender_digest: str | None) -> dict[str, Any]:
    from production_engine.runtime.sequence_runner import compute_engine_subtree_sha256
    from studio_core import wire

    from studio_registry import action_ports, params

    features: dict[str, str] = {}
    for p in probes:
        # a feature is honored only if every probe of it passed; the worst outcome wins
        prev = features.get(p["feature"], "honored")
        features[p["feature"]] = max(prev, p["status"], key=_STATUS_RANK.__getitem__)
    doc = {
        "schema": wire.CAPABILITY_SCHEMA,
        "studio_commit": _studio_commit(),
        "engine_subtree_sha256": compute_engine_subtree_sha256(),
        "protocol": wire.protocol_lock_sha256(),
        "blender_digest": blender_digest,
        "frame_offset": int(frame_offset),
        "engines": list(engines),
        "enums": {"finish_parameters": sorted(n for n, s in params.PARAMETERS.items() if s.authority == "finish")},
        "t_min_table": action_ports.t_min_table(action_ports.DEFAULT_PORTS),
        "features": features,
        "probes": probes,
    }
    return wire.validate(wire.CAPABILITY_SCHEMA, doc)


def _studio_commit() -> str:
    import subprocess

    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, timeout=10)
        return res.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def run_capability_probes(
    out_package: Path | str,
    *,
    probe_cpu: bool = False,
    probe_markers: bool = False,
    frames: int = 48,
    frame_offset: int = DEFAULT_FRAME_OFFSET,
) -> dict[str, Any]:
    """Run the requested probe suites and publish a ``studio-capability/v1`` package (``COMPLETE.json`` last)."""
    from production_engine.runtime import package_store

    dest = Path(out_package).resolve()
    work = dest.with_name(dest.name + "_work")
    work.mkdir(parents=True, exist_ok=True)
    probes: list[dict[str, Any]] = []
    engines: list[str] = []
    blender_digest: str | None = None
    if probe_cpu:
        probes += cpu_probes()
    if probe_markers:
        rec = marker_probe(frames, work / "markers", frame_offset=frame_offset, raise_on_fail=False)
        engines = list(rec["measured"]["engines"])
        probes.append(rec)
        try:
            from production_engine.runtime.sequence_runner import compute_blender_digest

            blender_digest = compute_blender_digest()[0]
        except (OSError, ValueError, RuntimeError):
            blender_digest = None
    report = build_capability_report(probes, frame_offset=frame_offset, engines=engines, blender_digest=blender_digest)
    files: dict[str, Path | bytes] = {"capability.json": (json.dumps(report, sort_keys=True, indent=1) + "\n").encode("utf-8")}
    frames_dir = work / "markers" / "frames"
    if probe_markers and frames_dir.is_dir():
        for png in sorted(frames_dir.glob("*.png")):
            files[f"probe_frames/{png.name}"] = png
    doc = package_store.publish_package(dest, files)
    return {"package": str(dest), "package_ref": package_store.package_ref(doc), "features": report["features"], "probes": len(probes), "engines": engines}
