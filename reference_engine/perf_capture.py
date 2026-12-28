"""Optional species-agnostic performance-capture hook (perf-capture/v1).

Consolidates legacy rigging_engine/{detection,association,monocular,automatic,refine}.py
behind a single time-locked schema supporting arbitrary user/rig-defined ``keypoint_names``
(quadruped, prop, mechanical, humanoid — zero hardcoded COCO-17 or ankle requirements).

Always imported lazily behind ``has_perf_capture_backend()`` so P04+ never depend on
human pose estimators or GPU weights.
"""

from __future__ import annotations

import copy
import functools
import importlib.util
import math
from pathlib import Path
from typing import Any, Callable

from studio_core.io import SchemaError
from studio_core.types import EpistemicTag

PERF_CAPTURE_SCHEMA = "perf-capture/v1"
VALID_EPISTEMIC_TAGS = frozenset(t.value for t in EpistemicTag)


def has_perf_capture_backend(model_path: str | None = None) -> bool:
    """Return True only when an explicit detector backend or model file is available."""
    if model_path and Path(model_path).is_file():
        return True
    for mod in ("mediapipe", "mmpose", "ultralytics", "onnxruntime"):
        if importlib.util.find_spec(mod) is not None:
            return True
    return False


def _validate_keypoint_tuple(name: str, val: Any, *, frame_idx: int) -> list[Any]:
    if not isinstance(val, (list, tuple)) or len(val) != 5:
        raise SchemaError(f"Keypoint {name!r} at frame {frame_idx} must be [x, y, z_or_null, conf, epistemic_tag]")
    x, y, z, conf, tag = val
    if not (isinstance(x, (int, float)) and math.isfinite(x) and isinstance(y, (int, float)) and math.isfinite(y)):
        raise SchemaError(f"Keypoint {name!r} at frame {frame_idx} x/y must be finite numbers")
    if z is not None and not (isinstance(z, (int, float)) and math.isfinite(z)):
        raise SchemaError(f"Keypoint {name!r} at frame {frame_idx} z must be finite or null")
    if not (isinstance(conf, (int, float)) and math.isfinite(conf) and 0.0 <= float(conf) <= 1.0):
        raise SchemaError(f"Keypoint {name!r} at frame {frame_idx} confidence must be in [0, 1], got {conf!r}")
    if not isinstance(tag, str) or tag not in VALID_EPISTEMIC_TAGS:
        raise SchemaError(f"Keypoint {name!r} at frame {frame_idx} invalid epistemic_tag: {tag!r}")
    return [float(x), float(y), (float(z) if z is not None else None), float(conf), tag]


def validate_perf_capture(doc: dict[str, Any]) -> dict[str, Any]:
    """Strictly validate a species-agnostic perf-capture/v1 document."""
    if not isinstance(doc, dict) or doc.get("schema") != PERF_CAPTURE_SCHEMA:
        raise SchemaError(f"Expected schema {PERF_CAPTURE_SCHEMA!r}")
    if doc.get("status") == "skipped":
        return copy.deepcopy(doc)

    subject_id = doc.get("subject_id")
    if not isinstance(subject_id, str) or not subject_id.strip():
        raise SchemaError("perf_capture.subject_id must be a non-empty string")

    kp_names = doc.get("keypoint_names")
    if not isinstance(kp_names, list) or not kp_names or any(not isinstance(n, str) or not n for n in kp_names):
        raise SchemaError("perf_capture.keypoint_names must be a non-empty list of strings")
    if len(set(kp_names)) != len(kp_names):
        raise SchemaError("perf_capture.keypoint_names must not contain duplicates")
    kp_set = set(kp_names)

    bone_graph = doc.get("bone_graph") or []
    if not isinstance(bone_graph, list):
        raise SchemaError("perf_capture.bone_graph must be a list of [a, b] pairs")
    clean_edges: list[list[str]] = []
    for edge in bone_graph:
        if not isinstance(edge, (list, tuple)) or len(edge) != 2:
            raise SchemaError(f"Invalid bone_graph edge: {edge!r}")
        a, b = str(edge[0]), str(edge[1])
        if a not in kp_set or b not in kp_set or a == b:
            raise SchemaError(f"bone_graph edge [{a!r}, {b!r}] references unknown or identical keypoints")
        clean_edges.append([a, b])

    raw_frames = doc.get("frames")
    if not isinstance(raw_frames, list):
        raise SchemaError("perf_capture.frames must be a list")
    clean_frames: list[dict[str, Any]] = []
    prev_pts: float | None = None
    prev_idx = -1
    for f in raw_frames:
        if not isinstance(f, dict):
            raise SchemaError("Each perf_capture frame entry must be a dict")
        idx = f.get("frame_idx")
        pts_num = f.get("pts_num")
        pts_den = f.get("pts_den")
        if type(idx) is not int or idx <= prev_idx:
            raise SchemaError(f"Non-monotonic frame_idx: {idx!r}")
        if type(pts_num) is not int or type(pts_den) is not int or pts_den <= 0:
            raise SchemaError(f"Invalid rational PTS for frame {idx}: {pts_num}/{pts_den}")
        pts_val = pts_num / pts_den
        if prev_pts is not None and pts_val <= prev_pts:
            raise SchemaError(f"Non-monotonic PTS in perf_capture at frame {idx}")
        prev_pts = pts_val
        prev_idx = idx

        kps_raw = f.get("keypoints") or {}
        if not isinstance(kps_raw, dict):
            raise SchemaError(f"Frame {idx} keypoints must be a dict")
        kps_clean: dict[str, list[Any]] = {}
        for kname, kval in kps_raw.items():
            if kname not in kp_set:
                raise SchemaError(f"Frame {idx} has unknown keypoint {kname!r}")
            kps_clean[kname] = _validate_keypoint_tuple(kname, kval, frame_idx=idx)
        clean_frames.append(
            {
                "frame_idx": idx,
                "pts_num": pts_num,
                "pts_den": pts_den,
                "keypoints": kps_clean,
            }
        )

    return {
        "schema": PERF_CAPTURE_SCHEMA,
        "subject_id": subject_id,
        "keypoint_names": list(kp_names),
        "bone_graph": clean_edges,
        "frames": clean_frames,
    }


def parse_perf_capture(doc: dict[str, Any]) -> dict[str, Any]:
    """Validate and return a perf-capture/v1 document."""
    return validate_perf_capture(doc)


def fill_occluded_spans(doc: dict[str, Any], *, max_gap_frames: int = 8) -> dict[str, Any]:
    """Linearly interpolate missing interior keypoint spans up to ``max_gap_frames``.

    Every filled sample is strictly tagged ``conf=0.0`` and ``epistemic_tag="inferred"``
    so occluded spans never masquerade as observed tracks.
    """
    parsed = validate_perf_capture(doc)
    if parsed.get("status") == "skipped":
        return parsed
    frames = parsed["frames"]
    if len(frames) < 3 or max_gap_frames < 1:
        return parsed

    for kp_name in parsed["keypoint_names"]:
        present = [i for i, f in enumerate(frames) if kp_name in f["keypoints"]]
        for left_i, right_i in zip(present, present[1:]):
            gap = right_i - left_i - 1
            if gap <= 0 or gap > max_gap_frames:
                continue
            kl = frames[left_i]["keypoints"][kp_name]
            kr = frames[right_i]["keypoints"][kp_name]
            for step in range(1, gap + 1):
                alpha = step / float(gap + 1)
                x = kl[0] + alpha * (kr[0] - kl[0])
                y = kl[1] + alpha * (kr[1] - kl[1])
                if kl[2] is not None and kr[2] is not None:
                    z: float | None = kl[2] + alpha * (kr[2] - kl[2])
                else:
                    z = None
                frames[left_i + step]["keypoints"][kp_name] = [
                    x,
                    y,
                    z,
                    0.0,
                    EpistemicTag.INFERRED.value,
                ]
    return validate_perf_capture(parsed)


def mediapipe_pose_backend(source: str, subject_id: str, keypoint_names: list[str], *,
                           model_path: str) -> dict[str, Any]:
    """Human pose capture with a local MediaPipe ``.task`` model. Non-humans need their own backend_fn."""
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    index = {point.name.lower(): int(point) for point in vision.PoseLandmark}
    unknown = sorted(set(keypoint_names) - set(index))
    if unknown:
        raise SchemaError(f"MediaPipe pose has no keypoints named {unknown}")
    options = vision.PoseLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model_path)),
                                           running_mode=vision.RunningMode.VIDEO)
    video = cv2.VideoCapture(str(source))
    frames, frame_idx, last_ms = [], 0, -1
    try:
        with vision.PoseLandmarker.create_from_options(options) as detector:
            while True:
                stamp = video.get(cv2.CAP_PROP_POS_MSEC)
                ok, bgr = video.read()
                if not ok:
                    break
                last_ms = max(last_ms + 1, round(stamp))       # MediaPipe needs increasing milliseconds
                height, width = bgr.shape[:2]
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
                found = detector.detect_for_video(image, last_ms).pose_landmarks
                points = {}
                if found:
                    for name in keypoint_names:
                        lm = found[0][index[name]]
                        points[name] = [lm.x * width, lm.y * height, None,
                                        min(1.0, max(0.0, float(lm.visibility))), EpistemicTag.INFERRED.value]
                frames.append({"frame_idx": frame_idx, "pts_num": last_ms, "pts_den": 1000, "keypoints": points})
                frame_idx += 1
    finally:
        video.release()
    return {"frames": frames}


def capture_performance(
    source: str | Path,
    subject_id: str,
    keypoint_names: list[str],
    bone_graph: list[list[str]] | None = None,
    *,
    model_path: str | None = None,
    backend_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run optional performance capture or skip cleanly when backend weights are absent."""
    if not keypoint_names:
        raise SchemaError("keypoint_names must be non-empty")
    if (backend_fn is None and model_path and str(model_path).endswith(".task") and Path(model_path).is_file()
            and importlib.util.find_spec("mediapipe") is not None):
        backend_fn = functools.partial(mediapipe_pose_backend, model_path=model_path)
    if backend_fn is not None:
        raw = backend_fn(str(source), subject_id, list(keypoint_names))
        if isinstance(raw, dict):
            raw.setdefault("schema", PERF_CAPTURE_SCHEMA)
            raw.setdefault("subject_id", str(subject_id))
            raw.setdefault("keypoint_names", list(keypoint_names))
            raw.setdefault("bone_graph", [list(e) for e in (bone_graph or [])])
            return validate_perf_capture(raw)
    if not has_perf_capture_backend(model_path):
        return {
            "schema": PERF_CAPTURE_SCHEMA,
            "status": "skipped",
            "reason": "perf_capture_unavailable",
            "capability": "needs a MediaPipe .task model_path (humans) or backend_fn",
            "subject_id": str(subject_id),
            "keypoint_names": list(keypoint_names),
            "bone_graph": [list(e) for e in (bone_graph or [])],
            "frames": [],
        }
    return {
        "schema": PERF_CAPTURE_SCHEMA,
        "status": "skipped",
        "reason": "perf_capture_weights_not_configured",
        "capability": "needs a MediaPipe .task model_path (humans) or backend_fn",
        "subject_id": str(subject_id),
        "keypoint_names": list(keypoint_names),
        "bone_graph": [list(e) for e in (bone_graph or [])],
        "frames": [],
    }


__all__ = [
    "PERF_CAPTURE_SCHEMA",
    "has_perf_capture_backend",
    "validate_perf_capture",
    "parse_perf_capture",
    "fill_occluded_spans",
    "capture_performance",
]
