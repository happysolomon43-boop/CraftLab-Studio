"""Verify output bytes, decode frames, validate reviews, and flag suspicious visual samples.

Layer-2 module: uses studio_core.io media probes (zero reference_engine upward imports).
Folds production_engine/review.py (review_template / review_validate).
"""

from __future__ import annotations

import math
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from studio_core.io import (
    audio_hash,
    audio_stream,
    ffprobe_json,
    read_json_strict,
    run_checked,
    sha256_file,
    stream_start,
    video_stream,
    write_json_atomic,
)
from studio_core.types import need, parse_fps

REVIEW_FIELDS = ("characters", "wardrobe", "environment", "action", "camera", "lighting", "audio")


def video_report(path: Path | str) -> dict[str, Any]:
    """Verify video container integrity by fully decoding every video/audio frame."""
    p = Path(path)
    source_hash = sha256_file(p)
    info = ffprobe_json(p)
    v = video_stream(info)
    a = audio_stream(info)
    counted = run_checked(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-count_frames",
            "-show_entries",
            "stream=nb_read_frames",
            "-of",
            "default=nw=1:nk=1",
            p,
        ],
        capture_output=True,
        text=True,
    ).stdout.strip()
    if not counted.isdigit():
        raise ValueError("Cannot count decoded frames")
    run_checked(
        ["ffmpeg", "-v", "error", "-xerror", "-i", p, "-map", "0:v:0", "-map", "0:a:0?", "-f", "null", "-"],
        capture_output=True,
    )
    if sha256_file(p) != source_hash:
        raise ValueError("Video changed during decode audit")
    return {
        "sha256": source_hash,
        "frames": int(counted),
        "fps": str(Fraction(v["avg_frame_rate"])),
        "size": [v["width"], v["height"]],
        "video_seconds": float(v.get("duration") or 0.0),
        "audio_present": a is not None,
        "decode_ok": True,
    }


def reference(
    d: Path | str,
    quality: str = "final",
    *,
    signature_fn: Callable[[Path], str] | None = None,
) -> dict[str, Any]:
    """Audit a rendered reference-mode video against its manifest and protected source."""
    proj = Path(d)
    m = read_json_strict(proj / "reference.json")
    r = read_json_strict(proj / f"{quality}_manifest.json")
    p = proj / ("preview.mp4" if quality == "preview" else "out.mp4")
    src = proj / m["reference"]
    need(sha256_file(src) == m["sha256"], "Reference changed")
    if signature_fn is not None:
        need(r["signature"] == signature_fn(proj), "Render manifest stale")
    need(r["output_sha256"] == sha256_file(p), "Output changed")
    fps_val = parse_fps(m.get("fps", 30))
    fps_float = fps_val.to_float()
    report = video_report(p)
    expected_fps_str = str(fps_val.num) if fps_val.den == 1 else fps_val.as_str()
    need(
        report["frames"] == m["total_frames"]
        and (report["fps"] == expected_fps_str or report["fps"] == fps_val.as_str())
        and report["size"] == list(map(int, r["resolution"].split("x"))),
        "Encoded timeline or size mismatch",
    )
    need(abs(report["video_seconds"] - m["total_frames"] / fps_float) <= 1.0 / fps_float + 1e-6, "Video duration mismatch")
    need(report["audio_present"] == m["has_audio"], "Audio presence mismatch")
    if m["has_audio"]:
        h = audio_hash(src)
        need(h == audio_hash(p) == r["audio"]["audio_hash"], "Audio samples changed")
        s, t = ffprobe_json(src), ffprobe_json(p)
        delta = abs(
            (stream_start(audio_stream(s)) - stream_start(video_stream(s)))
            - (stream_start(audio_stream(t)) - stream_start(video_stream(t)))
        )
        need(delta <= 1.0 / fps_float + 1e-6, "Audio offset exceeds one frame")
        report.update(audio_sha256=h, offset_error_seconds=delta)
    need(report["sha256"] == r["output_sha256"] and sha256_file(p) == report["sha256"], "Output changed during audit")
    report.update(quality=quality, visual_review="not inferred from decode checks")
    write_json_atomic(proj / f"{quality}_audit.json", report)
    return report


def visual_flags_for_video(
    path: Path | str,
    segments: list[dict[str, Any]],
    fps: float | int,
    output: Path | str,
    expected_sha256: str | None = None,
) -> list[dict[str, Any]]:
    import cv2
    import numpy as np

    fps_f = float(fps)
    if not math.isfinite(fps_f) or not 1 <= fps_f <= 240 or not segments:
        raise ValueError("Invalid visual review clock")
    end = 0
    wanted: dict[int, Any] = {}
    ranges: dict[int, tuple[int, Any]] = {}
    for s in segments:
        a, z = s["start_frame"], s["end_frame"]
        sid = s.get("shot_id", s.get("id"))
        if type(a) is not int or type(z) is not int or a != end or z <= a:
            raise ValueError("Visual review segments must be contiguous and nonempty")
        end = z
        ranges[a] = (z, sid)
        for f in sorted(set(range(a, z, max(1, int(fps_f) // 4))) | {z - 1}):
            wanted[f] = sid
    in_path = Path(path)
    out_path = Path(output)
    if in_path.resolve() == out_path.resolve() or (out_path.exists() and in_path.samefile(out_path)):
        raise ValueError("Visual report must not overwrite video")
    source_hash = sha256_file(in_path)
    if expected_sha256 is not None and source_hash != expected_sha256:
        raise ValueError("Visual review video differs from audited output")

    flags: dict[int, dict[str, Any]] = {}
    seen: set[int] = set()
    cap = cv2.VideoCapture(str(in_path))
    i = 0
    anchor = None
    run_start = 0
    sid = None
    extreme: dict[str, int] = {}
    previous = None
    older = None

    def add(frame: int, shot: Any, reason: str, **details: Any) -> None:
        row = flags.setdefault(frame, {"shot_id": shot, "frame": frame, "seconds": frame / fps_f, "reasons": []})
        if reason not in row["reasons"]:
            row["reasons"].append(reason)
        row.update(details)

    def close_run(stop: int) -> None:
        if anchor is not None and stop - run_start >= max(2, math.ceil(0.75 * fps_f)):
            add(
                run_start,
                sid,
                "sustained near-static image / possible frozen frame",
                static_end_frame=stop - 1,
                static_seconds=(stop - run_start) / fps_f,
            )

    def close_extreme(reason: str, stop: int) -> None:
        if reason in extreme:
            start = extreme.pop(reason)
            key = "black" if reason == "nearly black" else "white"
            add(start, sid, reason, **{key + "_end_frame": stop - 1, key + "_seconds": (stop - start) / fps_f})

    try:
        if not cap.isOpened():
            raise ValueError("Cannot decode output for pixel checks")
        while True:
            ok, im = cap.read()
            if not ok:
                break
            if i >= end:
                raise ValueError("Decoded visual review frame sequence exceeds clock")
            x = cv2.resize(im, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            if i in ranges:
                close_run(i)
                for reason in list(extreme):
                    close_extreme(reason, i)
                _, sid = ranges[i]
                anchor = x
                run_start = i
                previous = older = None
            elif float(np.mean(abs(x - anchor))) > 0.004 or float(np.max(abs(x - anchor))) > 0.04:
                close_run(i)
                anchor = x
                run_start = i
            gray = cv2.cvtColor(x, cv2.COLOR_BGR2GRAY)
            for reason, active in (("nearly black", (gray < 0.025).mean() > 0.95), ("nearly white", (gray > 0.975).mean() > 0.95)):
                if active:
                    extreme.setdefault(reason, i)
                else:
                    close_extreme(reason, i)
            if older is not None and previous is not None:
                if float(np.mean(abs(older - x))) < 0.035 and min(float(np.mean(abs(previous - older))), float(np.mean(abs(previous - x)))) > 0.18:
                    add(i - 1, sid, "isolated visual discontinuity / possible flash")
            older, previous = previous, x
            if i in wanted:
                seen.add(i)
                if float(gray.std()) < 0.035:
                    add(i, wanted[i], "low contrast / possible obstruction")
            i += 1
        close_run(i)
        for reason in list(extreme):
            close_extreme(reason, i)
    finally:
        cap.release()
    if seen != set(wanted) or i != end:
        raise ValueError("Decoded visual review frame sequence incomplete")
    if sha256_file(in_path) != source_hash:
        raise ValueError("Video changed during visual review")
    result = [flags[k] for k in sorted(flags)]
    write_json_atomic(
        out_path,
        {
            "output_sha256": source_hash,
            "flags": result,
            "decoded_frames": i,
            "static_min_seconds": 0.75,
            "extreme_frames_checked": i,
            "note": "Heuristic flags on encoded frames. Inspect flagged intervals; no semantic visual match claimed.",
        },
    )
    return result


def visual_flags(d: Path | str, quality: str = "preview", expected_sha256: str | None = None) -> list[dict[str, Any]]:
    proj = Path(d)
    m = read_json_strict(proj / "reference.json")
    fps_val = parse_fps(m.get("fps", 30)).to_float()
    path = proj / ("preview.mp4" if quality == "preview" else "out.mp4")
    return visual_flags_for_video(path, m["shots"], fps_val, proj / f"{quality}_visual_flags.json", expected_sha256)


# ---- Folded from production_engine/review.py ----

def review_template(d: Path | str) -> Path:
    proj = Path(d)
    m = read_json_strict(proj / "reference.json")
    e = proj / "production_evidence" / "evidence.json"
    if not e.is_file():
        raise ValueError("Build production evidence first")
    evidence = read_json_strict(e)
    if evidence["reference_sha256"] != sha256_file(proj / "reference.json"):
        raise ValueError("Evidence stale")
    doc = {
        "schema": "production-review/v1",
        "reference_sha256": sha256_file(proj / "reference.json"),
        "evidence_sha256": sha256_file(e),
        "plan_sha256": sha256_file(proj / "reference_plan.json"),
        "reviewer": "",
        "candidate_cuts": [
            {"source_frame": c["source_frame"], "decision": "pending", "notes": ""}
            for c in evidence["candidate_cuts"]
        ],
        "shots": [
            {
                "shot_id": s["id"],
                "observations": {
                    k: {"description": "", "confidence": "pending", "evidence": [], "approximation": ""}
                    for k in REVIEW_FIELDS
                },
            }
            for s in m["shots"]
        ],
    }
    path = proj / "production_review.template.json"
    write_json_atomic(path, doc)
    return path


def review_validate(d: Path | str, path: Path | str | None = None) -> dict[str, Any]:
    proj = Path(d)
    rpath = Path(path) if path else proj / "production_review.json"
    r = read_json_strict(rpath)
    m = read_json_strict(proj / "reference.json")
    e = proj / "production_evidence" / "evidence.json"
    ev = read_json_strict(e)
    need(r.get("schema") == "production-review/v1", "Invalid evidence review schema")
    need(
        r["reference_sha256"] == sha256_file(proj / "reference.json")
        and r["evidence_sha256"] == sha256_file(e)
        and r["plan_sha256"] == sha256_file(proj / "reference_plan.json"),
        "Evidence or plan review is stale",
    )
    need(
        ev["reference_sha256"] == r["reference_sha256"] and ev["source_sha256"] == m["sha256"],
        "Evidence does not match reference",
    )
    expected_images = {x["path"] for s in m["shots"] for x in s["evidence"]} | {
        p for c in ev["candidate_cuts"] for p in c["frames"]
    }
    need(set(ev["image_hashes"]) == expected_images, "Missing evidence image hashes")
    for p, h in ev["image_hashes"].items():
        f = (proj / p).resolve()
        need(f.is_relative_to(proj.resolve()) and sha256_file(f) == h, f"Evidence image changed: {p}")
    need(isinstance(r.get("reviewer"), str) and bool(r["reviewer"].strip()), "Identify actual reviewer")
    need(
        [x["source_frame"] for x in r["candidate_cuts"]] == [x["source_frame"] for x in ev["candidate_cuts"]],
        "Review every candidate cut",
    )
    for c in r["candidate_cuts"]:
        need(
            c["decision"] == "not_a_cut" and isinstance(c["notes"], str) and bool(c["notes"].strip()),
            "Unresolved candidate cut; if real, reanalyze with corrected cut list in a new project",
        )
    need([s["shot_id"] for s in r["shots"]] == [s["id"] for s in m["shots"]], "Review all shots in order")
    for s, original in zip(r["shots"], m["shots"]):
        allowed = {x["path"] for x in original["evidence"]}
        need(set(s["observations"]) == set(REVIEW_FIELDS), f"{s['shot_id']}: missing observation categories")
        for k, v in s["observations"].items():
            need(isinstance(v["description"], str) and bool(v["description"].strip()), f"{s['shot_id']}: missing {k} description")
            need(
                v["confidence"] in ("observed", "approximate", "unknown", "not_applicable"),
                f"{s['shot_id']}: unresolved {k}",
            )
            need(isinstance(v["evidence"], list) and set(v["evidence"]) <= allowed, f"{s['shot_id']}: invalid evidence paths")
            if v["confidence"] == "observed" and k != "audio":
                need(bool(v["evidence"]), f"{s['shot_id']}: observed {k} needs reference frame evidence")
            if v["confidence"] in ("approximate", "unknown"):
                need(isinstance(v["approximation"], str) and bool(v["approximation"].strip()), f"{s['shot_id']}: state treatment for {k}")
    return r


# Compatibility aliases matching old review.py names
template = review_template
validate = review_validate
FIELDS = REVIEW_FIELDS
