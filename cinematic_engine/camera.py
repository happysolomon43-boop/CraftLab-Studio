"""Metric bounds-aware cinematography, unified filmback math, splines, spring-dampers, and 180-deg rule.

Pure Python (no mandatory Blender import) for deterministic planning and unit testing;
Blender-backed helpers accept ``cam_obj`` and ``scene`` directly.
"""
from __future__ import annotations

from copy import deepcopy
import math
from typing import Any, Sequence

SENSOR_PRESETS: dict[str, tuple[float, float]] = {
    "full_frame": (36.0, 24.0),
    "super35": (24.89, 18.66),
}
VALID_SENSOR_FITS = ("AUTO", "HORIZONTAL", "VERTICAL")
VALID_LANDMARKS = ("head", "eyes", "chest", "feet")
VALID_WAIVER_CUT_KINDS = ("neutral_bridge", "on_screen_move", "whip_pan")
DIAG_CAMERA_PREFIX = "CAM_DIAG_"
PROD_CAMERA_PREFIX = "CAM_PROD_"

_INTENT_LENS_FF: dict[str, float] = {
    "establishing": 24.0,
    "wide": 28.0,
    "environment": 24.0,
    "two_shot": 35.0,
    "medium": 50.0,
    "dialogue": 50.0,
    "ots": 65.0,
    "close": 85.0,
    "portrait": 85.0,
    "xclose": 105.0,
    "detail": 100.0,
    "telephoto": 135.0,
}


def sub(a: Sequence[float], b: Sequence[float]) -> tuple[float, ...]:
    return tuple(x - y for x, y in zip(a, b))


def add(a: Sequence[float], b: Sequence[float]) -> tuple[float, ...]:
    return tuple(x + y for x, y in zip(a, b))


def scale(v: Sequence[float], s: float) -> tuple[float, ...]:
    return tuple(x * s for x in v)


def length(v: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in v))


def cross(a: Sequence[float], b: Sequence[float]) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def unit(v: Sequence[float]) -> tuple[float, ...]:
    n = length(v)
    if n < 1e-8:
        raise ValueError("Camera and target coincide")
    return tuple(x / n for x in v)


# ---------------------------------------------------------------------------
# Collection / Camera Role Hygiene
# ---------------------------------------------------------------------------


def classify_camera_role(name: str) -> str:
    """Classify camera datablock/object name as 'diagnostic', 'production', or 'other'."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Camera name must be a non-empty string")
    if name.startswith(DIAG_CAMERA_PREFIX):
        return "diagnostic"
    if name.startswith(PROD_CAMERA_PREFIX):
        return "production"
    return "other"


def require_production_camera(name: str) -> str:
    """Fail closed when a diagnostic camera (CAM_DIAG_*) is referenced for final master export."""
    role = classify_camera_role(name)
    if role == "diagnostic":
        raise ValueError(f"Diagnostic camera {name!r} ({DIAG_CAMERA_PREFIX}*) is forbidden for final master export")
    return name


# ---------------------------------------------------------------------------
# Unified Filmback Math
# ---------------------------------------------------------------------------


def _resolve_sensor(c: dict[str, Any] | None = None) -> tuple[float, float, str]:
    if not c:
        return SENSOR_PRESETS["full_frame"][0], SENSOR_PRESETS["full_frame"][1], "AUTO"
    preset = c.get("sensor_preset", "full_frame")
    sw = c.get("sensor_width_mm")
    sh = c.get("sensor_height_mm")
    if sw is None or sh is None:
        if preset in SENSOR_PRESETS:
            psw, psh = SENSOR_PRESETS[preset]
            sw = psw if sw is None else sw
            sh = psh if sh is None else sh
        else:
            sw = 36.0 if sw is None else sw
            sh = 24.0 if sh is None else sh
    fit = str(c.get("sensor_fit", "AUTO")).upper()
    return float(sw), float(sh), fit


def compute_fov_deg(
    focal_mm: float,
    sensor_w_mm: float = 36.0,
    sensor_h_mm: float = 24.0,
    aspect: float = 16.0 / 9.0,
    sensor_fit: str = "AUTO",
) -> tuple[float, float]:
    """Return exact (fov_h_deg, fov_v_deg) matching Blender's sensor fit semantics."""
    fit = str(sensor_fit).upper()
    if fit not in VALID_SENSOR_FITS:
        raise ValueError(f"sensor_fit must be one of {VALID_SENSOR_FITS}, got {sensor_fit!r}")
    for name, val in (
        ("focal_mm", focal_mm),
        ("sensor_w_mm", sensor_w_mm),
        ("sensor_h_mm", sensor_h_mm),
        ("aspect", aspect),
    ):
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0.0:
            raise ValueError(f"{name} must be finite and positive, got {val!r}")
    use_h = (fit == "HORIZONTAL") or (fit == "AUTO" and aspect >= 1.0)
    w_eff = sensor_w_mm if use_h else sensor_h_mm * aspect
    h_eff = (sensor_w_mm / aspect) if use_h else sensor_h_mm
    return (
        math.degrees(2.0 * math.atan(w_eff / (2.0 * focal_mm))),
        math.degrees(2.0 * math.atan(h_eff / (2.0 * focal_mm))),
    )


def focal_mm_from_fov_deg(
    fov_deg: float,
    *,
    sensor_w_mm: float = 36.0,
    sensor_h_mm: float = 24.0,
    aspect: float = 16.0 / 9.0,
    sensor_fit: str = "AUTO",
    axis: str = "vertical",
) -> float:
    """Invert compute_fov_deg() for either 'horizontal' or 'vertical' FOV in degrees."""
    if not (0.1 < float(fov_deg) < 179.0):
        raise ValueError(f"fov_deg out of range: {fov_deg!r}")
    fit = str(sensor_fit).upper()
    if fit not in VALID_SENSOR_FITS:
        raise ValueError(f"sensor_fit must be one of {VALID_SENSOR_FITS}")
    if aspect <= 0.0 or sensor_w_mm <= 0.0 or sensor_h_mm <= 0.0:
        raise ValueError("sensor dimensions and aspect must be positive")
    use_h = (fit == "HORIZONTAL") or (fit == "AUTO" and aspect >= 1.0)
    span_mm = (sensor_w_mm if use_h else sensor_h_mm * aspect) if axis == "horizontal" else (
        (sensor_w_mm / aspect) if use_h else sensor_h_mm
    )
    if axis not in ("horizontal", "vertical"):
        raise ValueError(f"axis must be 'horizontal' or 'vertical', got {axis!r}")
    return span_mm / (2.0 * math.tan(math.radians(float(fov_deg)) / 2.0))


def view_frame_fov_deg(cam_obj: Any, scene: Any) -> tuple[float, float]:
    """Derive exact (fov_h_deg, fov_v_deg) directly from Blender's cam_obj.data.view_frame(scene=scene)."""
    corners = list(cam_obj.data.view_frame(scene=scene))
    if len(corners) != 4:
        raise ValueError(f"Expected 4 view_frame corners, got {len(corners)}")
    xs = [float(v[0]) for v in corners]
    ys = [float(v[1]) for v in corners]
    zs = [abs(float(v[2])) for v in corners]
    depth = sum(zs) / len(zs)
    if depth <= 1e-9:
        raise ValueError("Degenerate camera view_frame depth")
    span_x = max(xs) - min(xs)
    span_y = max(ys) - min(ys)
    return (
        math.degrees(2.0 * math.atan(span_x / (2.0 * depth))),
        math.degrees(2.0 * math.atan(span_y / (2.0 * depth))),
    )


def configure_blender_camera_sensor(
    cam_obj: Any,
    focal_mm: float,
    sensor_w_mm: float = 36.0,
    sensor_h_mm: float = 24.0,
    aspect: float = 16.0 / 9.0,
    sensor_fit: str = "AUTO",
) -> str:
    """Configure Blender camera sensor & lens so view_frame() matches compute_fov_deg() across portrait/landscape."""
    fit = str(sensor_fit).upper()
    if fit not in VALID_SENSOR_FITS:
        raise ValueError(f"sensor_fit must be one of {VALID_SENSOR_FITS}, got {sensor_fit!r}")
    cam_obj.data.lens = float(focal_mm)
    cam_obj.data.sensor_width = float(sensor_w_mm)
    cam_obj.data.sensor_height = float(sensor_h_mm)
    resolved_fit = ("HORIZONTAL" if aspect >= 1.0 else "VERTICAL") if fit == "AUTO" else fit
    cam_obj.data.sensor_fit = resolved_fit
    return resolved_fit


def choose_lens_mm(intent: str, sensor_preset: str = "full_frame") -> float:
    """Select an intent-appropriate focal length scaled to the active sensor preset."""
    if sensor_preset not in SENSOR_PRESETS:
        raise ValueError(f"Unknown sensor_preset {sensor_preset!r}; expected {tuple(SENSOR_PRESETS)}")
    key = str(intent).strip().lower()
    if key not in _INTENT_LENS_FF:
        raise ValueError(f"Unknown shot intent {intent!r}; expected one of {sorted(_INTENT_LENS_FF)}")
    base = _INTENT_LENS_FF[key]
    crop = SENSOR_PRESETS["full_frame"][0] / SENSOR_PRESETS[sensor_preset][0]
    return round(base / crop, 2)


# ---------------------------------------------------------------------------
# Cut-Aware Filtering & Preparation
# ---------------------------------------------------------------------------


def spans(frames: Sequence[dict[str, Any]]):
    a = 0
    for i in range(1, len(frames)):
        if frames[i].get("cut", 0) != frames[i - 1].get("cut", 0):
            yield a, i
            a = i
    if frames:
        yield a, len(frames)


def smooth(values: Sequence[float], radius: int) -> list[float]:
    if not radius or len(values) < 3:
        return list(values)
    result = list(values)
    for i in range(1, len(values) - 1):
        r = min(radius, i, len(values) - 1 - i)
        weights = [r + 1 - abs(j - i) for j in range(i - r, i + r + 1)]
        result[i] = sum(values[j] * w for j, w in zip(range(i - r, i + r + 1), weights)) / sum(weights)
    return result


def unwrap(angles: Sequence[float]) -> list[float]:
    out: list[float] = []
    for v in angles:
        out.append(v if not out else out[-1] + (v - out[-1] + 180.0) % 360.0 - 180.0)
    return out


def prepare(frames: Sequence[dict[str, Any]], c: dict[str, Any], *, aspect: float = 16.0 / 9.0) -> list[dict[str, Any]]:
    result = deepcopy(list(frames))
    sw, sh, fit = _resolve_sensor(c)
    for a, z in spans(result):
        fs = result[a:z]
        r = c["smooth_frames"]
        if r:
            for key in ("pos", "target"):
                axes = [smooth([f["cam"][key][j] for f in fs], r) for j in range(3)]
                for i, f in enumerate(fs):
                    f["cam"][key] = [ax[i] for ax in axes]
            for k in ("fov", "roll", "sx", "sy"):
                vals = [f["cam"][k] for f in fs]
                vals = unwrap(vals) if k == "roll" else vals
                for f, v in zip(fs, smooth(vals, r)):
                    f["cam"][k] = v
        for f in fs:
            cam = f["cam"]
            unit(sub(cam["target"], cam["pos"]))
            if c["focal_length"] is not None:
                fov_h, fov_v = compute_fov_deg(c["focal_length"], sw, sh, aspect, fit)
                cam["fov"] = fov_v
                cam["fov_h"] = fov_h
            if not 0.37 <= cam["fov"] <= 172.8:
                raise ValueError("Invalid camera field of view")
    return result


def interpolate(keys: Sequence[dict[str, Any]], frame: int, field: str, default: float) -> float:
    if frame <= keys[0]["frame"]:
        return keys[0].get(field, default)
    for l, r in zip(keys, keys[1:]):
        if frame <= r["frame"]:
            u = (frame - l["frame"]) / (r["frame"] - l["frame"])
            u = u * u * (3.0 - 2.0 * u)
            v = l.get(field, default)
            return v + (r.get(field, v) - v) * u
    return keys[-1].get(field, default)


# ---------------------------------------------------------------------------
# Metric World Bounds & Landmarks
# ---------------------------------------------------------------------------


def _offset_tuple(offset: Sequence[float] | None) -> tuple[float, float, float]:
    if offset is None:
        return (0.0, 0.0, 0.0)
    if len(offset) != 3:
        raise ValueError("focus offset must be a 3-element metric vector")
    return (float(offset[0]), float(offset[1]), float(offset[2]))


def actor_anchor(
    state: dict[str, Any],
    offset: Sequence[float] | None = None,
    *,
    landmark: str | None = None,
) -> list[float]:
    """Resolve an actor's metric focus/framing anchor from landmarks, bounds_m, head_world, or loc."""
    off = _offset_tuple(offset)
    if landmark is not None and landmark not in VALID_LANDMARKS:
        raise ValueError(f"Unknown landmark {landmark!r}; expected one of {VALID_LANDMARKS}")
    lm = state.get("landmarks")
    if isinstance(lm, dict):
        if landmark is not None:
            if landmark in lm:
                return [float(x) + y for x, y in zip(lm[landmark], off)]
        else:
            for key in ("eyes", "head", "chest", "feet"):
                if key in lm:
                    return [float(x) + y for x, y in zip(lm[key], off)]
    bounds = state.get("bounds_m")
    if isinstance(bounds, dict):
        if "center_m" in bounds and "ext_m" in bounds:
            cx, cy, cz = (float(v) for v in bounds["center_m"])
            ez = float(bounds["ext_m"][2])
        elif "min_m" in bounds and "max_m" in bounds:
            lo, hi = bounds["min_m"], bounds["max_m"]
            cx = 0.5 * (float(lo[0]) + float(hi[0]))
            cy = 0.5 * (float(lo[1]) + float(hi[1]))
            cz = 0.5 * (float(lo[2]) + float(hi[2]))
            ez = 0.5 * (float(hi[2]) - float(lo[2]))
        else:
            raise ValueError("bounds_m must provide either (min_m, max_m) or (center_m, ext_m)")
        if landmark == "feet":
            anchor = (cx, cy, cz - ez)
        elif landmark == "chest":
            anchor = (cx, cy, cz + 0.3 * ez)
        elif landmark in ("head", "eyes"):
            anchor = (cx, cy, cz + 0.78 * ez)
        else:
            anchor = (cx, cy, cz + 0.75 * ez)
        return [anchor[i] + off[i] for i in range(3)]
    if off == (0.0, 0.0, 0.0) and "head_world" in state:
        return state["head_world"]
    return [float(x) + y for x, y in zip(state["loc"], off)]


def obb_corners(bounds_m: dict[str, Any]) -> list[tuple[float, float, float]]:
    """Return the 8 metric 3D corners of an AABB ({min_m, max_m}) or OBB ({center_m, ext_m, [axes]})."""
    if "center_m" in bounds_m and "ext_m" in bounds_m:
        center = tuple(float(v) for v in bounds_m["center_m"])
        ext = tuple(float(v) for v in bounds_m["ext_m"])
        if len(center) != 3 or len(ext) != 3 or any(e < 0.0 for e in ext):
            raise ValueError("Invalid OBB center_m/ext_m")
        raw_axes = bounds_m.get("axes")
        if raw_axes is None:
            ax = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        else:
            if len(raw_axes) != 3 or any(len(r) != 3 for r in raw_axes):
                raise ValueError("OBB axes must be a 3x3 basis")
            ax = tuple(unit(tuple(float(v) for v in r)) for r in raw_axes)  # type: ignore[assignment]
        corners: list[tuple[float, float, float]] = []
        for sx in (-1.0, 1.0):
            for sy in (-1.0, 1.0):
                for sz in (-1.0, 1.0):
                    p = (
                        center[0] + sx * ext[0] * ax[0][0] + sy * ext[1] * ax[1][0] + sz * ext[2] * ax[2][0],
                        center[1] + sx * ext[0] * ax[0][1] + sy * ext[1] * ax[1][1] + sz * ext[2] * ax[2][1],
                        center[2] + sx * ext[0] * ax[0][2] + sy * ext[1] * ax[1][2] + sz * ext[2] * ax[2][2],
                    )
                    corners.append(p)
        return corners
    if "min_m" in bounds_m and "max_m" in bounds_m:
        lo = tuple(float(v) for v in bounds_m["min_m"])
        hi = tuple(float(v) for v in bounds_m["max_m"])
        if len(lo) != 3 or len(hi) != 3 or any(a > b for a, b in zip(lo, hi)):
            raise ValueError("Invalid AABB min_m/max_m")
        return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    raise ValueError("bounds_m must specify (min_m, max_m) or (center_m, ext_m)")


def _cam_basis(cam: dict[str, Any]) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float, ...]]:
    direction = unit(sub(cam["target"], cam["pos"]))
    axis = cross(direction, (0.0, 0.0, 1.0))
    if length(axis) < 1e-6:
        axis = (1.0, 0.0, 0.0)
    right = unit(axis)
    up = unit(cross(right, direction))
    roll = math.radians(cam.get("roll", 0.0))
    cr, sr = math.cos(roll), math.sin(roll)
    right_r = tuple(cr * x + sr * y for x, y in zip(right, up))
    up_r = tuple(-sr * x + cr * y for x, y in zip(right, up))
    return direction, right_r, up_r


def _project_point(
    pt: Sequence[float],
    cam: dict[str, Any],
    direction: Sequence[float],
    right: Sequence[float],
    up: Sequence[float],
    tan_h_x: float,
    tan_h_y: float,
    aspect: float,
) -> tuple[float | None, float | None, float]:
    v = sub(pt, cam["pos"])
    depth = dot(v, direction)
    if depth <= 0.01:
        return None, None, depth
    sx = float(cam.get("sx", 0.0))
    sy = float(cam.get("sy", 0.0))
    ndc_x = dot(v, right) / (depth * tan_h_x) - 2.0 * sx / aspect
    ndc_y = dot(v, up) / (depth * tan_h_y) - 2.0 * sy
    return ndc_x, ndc_y, depth


def verify_bounds_framing(
    cam: dict[str, Any],
    bounds_m: dict[str, Any],
    *,
    aspect: float = 16.0 / 9.0,
    frame_margin: float = 0.08,
    sensor_w_mm: float = 36.0,
    sensor_h_mm: float = 24.0,
    sensor_fit: str = "AUTO",
    focal_mm: float | None = None,
    landmarks: dict[str, Sequence[float]] | None = None,
) -> dict[str, Any]:
    """Project all 8 OBB/AABB corners and verify clearance >= frame_margin plus headroom/lead room."""
    if not (0.0 <= frame_margin < 0.5):
        raise ValueError(f"frame_margin must be in [0, 0.5), got {frame_margin!r}")
    if focal_mm is not None:
        fov_h, fov_v = compute_fov_deg(focal_mm, sensor_w_mm, sensor_h_mm, aspect, sensor_fit)
    elif "fov_h" in cam and "fov" in cam:
        fov_h, fov_v = float(cam["fov_h"]), float(cam["fov"])
    else:
        fov_v = float(cam["fov"])
        tan_y = math.tan(math.radians(fov_v) / 2.0)
        fov_h = math.degrees(2.0 * math.atan(tan_y * aspect))
    tan_hx = math.tan(math.radians(fov_h) / 2.0)
    tan_hy = math.tan(math.radians(fov_v) / 2.0)
    direction, right, up = _cam_basis(cam)
    limit = 1.0 - 2.0 * frame_margin
    corners = obb_corners(bounds_m)
    projected = []
    outside_corners = []
    for idx, pt in enumerate(corners):
        nx, ny, depth = _project_point(pt, cam, direction, right, up, tan_hx, tan_hy, aspect)
        ok = nx is not None and ny is not None and abs(nx) <= limit and abs(ny) <= limit
        projected.append({"index": idx, "ndc_x": nx, "ndc_y": ny, "depth_m": depth, "inside": ok})
        if not ok:
            outside_corners.append(idx)
    valid = [p for p in projected if p["ndc_x"] is not None and p["ndc_y"] is not None]
    headroom = None
    lead_room = None
    if valid:
        max_y = max(p["ndc_y"] for p in valid)
        min_x = min(p["ndc_x"] for p in valid)
        max_x = max(p["ndc_x"] for p in valid)
        headroom = round((1.0 - max_y) * 0.5, 6)
        lead_room = round(min((1.0 + min_x) * 0.5, (1.0 - max_x) * 0.5), 6)
    lm_proj: dict[str, dict[str, Any]] = {}
    if isinstance(landmarks, dict):
        for k, pt in landmarks.items():
            nx, ny, depth = _project_point(pt, cam, direction, right, up, tan_hx, tan_hy, aspect)
            lm_proj[k] = {"ndc_x": nx, "ndc_y": ny, "depth_m": depth}
    return {
        "passed": len(outside_corners) == 0,
        "frame_margin": frame_margin,
        "fov_h_deg": round(fov_h, 6),
        "fov_v_deg": round(fov_v, 6),
        "corners": projected,
        "outside_corners": outside_corners,
        "headroom": headroom,
        "lead_room": lead_room,
        "landmarks": lm_proj,
    }


def focus(frames: Sequence[dict[str, Any]], c: dict[str, Any]):
    if c["focus_mode"] == "off" or (c["focus_mode"] == "native" and not c["focus_smooth_frames"]):
        return [None] * len(frames)
    if c["focus_mode"] == "keys" and c["focus_keys"][-1]["frame"] >= len(frames):
        raise ValueError("Focus key lies outside the baked shot")
    dist = []
    mode = c["focus_mode"]
    landmark = c.get("focus_landmark")
    for i, f in enumerate(frames):
        cam = f["cam"]
        direction = unit(sub(cam["target"], cam["pos"]))
        ap = c["aperture"]
        if mode == "keys":
            d = interpolate(c["focus_keys"], i, "distance", 1.0)
            apertures = [{"frame": 0, "aperture": c["focus_keys"][0].get("aperture", ap or 4.0)}] + [
                k for k in c["focus_keys"][1:] if "aperture" in k
            ]
            ap = interpolate(apertures, i, "aperture", ap or 4.0)
        else:
            p = cam["target"]
            if mode == "point":
                p = c["focus_point"]
            elif mode == "actor":
                a = f["actors"].get(c["focus_actor"])
                if not a or not a.get("vis", True):
                    raise ValueError(f"Focus actor absent/hidden at frame {i}: {c['focus_actor']}")
                p = actor_anchor(a, c["focus_offset"], landmark=landmark)
            d = sum(x * y for x, y in zip(sub(p, cam["pos"]), direction))
            if d <= 0.01:
                raise ValueError(f"Focus plane behind camera at frame {i}")
        dist.append([d, ap])
    for a, z in spans(frames):
        for j, d in enumerate(smooth([x[0] for x in dist[a:z]], c["focus_smooth_frames"]), a):
            dist[j][0] = d
    return dist


def plan_focus_pull(
    cam_pos: Sequence[float],
    start_target_m: Sequence[float],
    end_target_m: Sequence[float],
    total_frames: int,
    *,
    start_frame: int = 0,
    end_frame: int | None = None,
    aperture: float = 2.8,
) -> list[dict[str, Any]]:
    """Generate motivated smoothstep focus keys racking between two metric world points."""
    if total_frames < 1:
        raise ValueError("total_frames must be >= 1")
    ef = total_frames - 1 if end_frame is None else end_frame
    if not (0 <= start_frame <= ef < total_frames):
        raise ValueError("Invalid focus pull frame window")
    d0 = max(0.05, length(sub(start_target_m, cam_pos)))
    d1 = max(0.05, length(sub(end_target_m, cam_pos)))
    keys = [{"frame": 0, "distance": round(d0, 6), "aperture": float(aperture)}]
    if start_frame > 0:
        keys.append({"frame": start_frame, "distance": round(d0, 6), "aperture": float(aperture)})
    if ef > start_frame:
        keys.append({"frame": ef, "distance": round(d1, 6), "aperture": float(aperture)})
    return keys


def operator_drift(
    t_s: float,
    *,
    amp_m: float = 0.015,
    amp_roll_deg: float = 0.15,
    freq_hz: float = 0.22,
    phase: float = 0.0,
) -> dict[str, Any]:
    """Subtle deterministic continuous-time handheld/operator breathing offset in metres and degrees."""
    w = 2.0 * math.pi * float(freq_hz)
    return {
        "offset_m": (
            amp_m * math.sin(w * t_s + phase),
            amp_m * 0.5 * math.sin(w * 0.73 * t_s + phase + 1.1),
            amp_m * 0.8 * math.cos(w * 0.57 * t_s + phase + 0.4),
        ),
        "roll_deg": amp_roll_deg * math.sin(w * 0.41 * t_s + phase + 2.0),
    }


def box_entry(origin: Sequence[float], destination: Sequence[float], lo: Sequence[float], hi: Sequence[float]):
    """Segment slab intersection; return first fraction, not distance."""
    t0, t1 = 0.0, 1.0
    for a, b, l, h in zip(origin, destination, lo, hi):
        d = b - a
        if abs(d) < 1e-10:
            if not l <= a <= h:
                return None
        else:
            x, y = sorted(((l - a) / d, (h - a) / d))
            t0 = max(t0, x)
            t1 = min(t1, y)
            if t0 > t1:
                return None
    return t0


def collision_adjust(frames: Sequence[dict[str, Any]], boxes, c: dict[str, Any]) -> list[dict[str, Any]]:
    """Only registered static occluders; bounded dolly toward target, never changes cut clock."""
    reports = []
    if c["collision"] == "legacy":
        return reports
    for i, f in enumerate(frames):
        cam = f["cam"]
        o = cam["target"]
        p = cam["pos"]
        d = length(sub(p, o))
        hits = []
        for name, lo, hi in boxes:
            t = box_entry(o, p, lo, hi)
            if t is not None and t * d > 1.2:
                hits.append((t, name))
        if not hits:
            continue
        t, name = min(hits)
        factor = t - c["collision_margin"] / d
        fixed = False
        if c["collision"] == "dolly" and factor > 0 and 1.0 - factor <= c["max_dolly_fraction"]:
            cam["pos"] = [x + (y - x) * factor for x, y in zip(o, p)]
            fixed = True
        reports.append(
            dict(
                frame=i,
                object=name,
                corrected=fixed,
                original_distance=d,
                corrected_distance=d * factor if fixed else d,
            )
        )
    return reports


def framing(frames: Sequence[dict[str, Any]], c: dict[str, Any], aspect: float) -> list[dict[str, Any]]:
    """Bounds-aware optical-axis correction projecting 8 OBB corners when bounds_m is supplied."""
    if not c["frame_subjects"]:
        return []
    result = []
    landmark = c.get("focus_landmark")
    sw, sh, fit = _resolve_sensor(c)
    for i, fr in enumerate(frames):
        cam = fr["cam"]
        direction, right, up = _cam_basis(cam)
        if c.get("focal_length") is not None:
            fov_h, fov_v = compute_fov_deg(c["focal_length"], sw, sh, aspect, fit)
        elif "fov_h" in cam:
            fov_h, fov_v = float(cam["fov_h"]), float(cam["fov"])
        else:
            fov_v = float(cam["fov"])
            fov_h = math.degrees(2.0 * math.atan(math.tan(math.radians(fov_v) / 2.0) * aspect))
        tan_hx = math.tan(math.radians(fov_h) / 2.0)
        tan_hy = math.tan(math.radians(fov_v) / 2.0)
        limit = 1.0 - 2.0 * c["frame_margin"]

        def evaluate(d, r, u):
            projected = []
            for name in c["frame_subjects"]:
                state = fr["actors"].get(name)
                if not state or not state.get("vis", True):
                    raise ValueError(f"Framing actor absent/hidden at frame {i}: {name}")
                anchor = actor_anchor(state, c["focus_offset"], landmark=landmark)
                if isinstance(state.get("bounds_m"), dict):
                    corners = obb_corners(state["bounds_m"])
                    all_ok = True
                    any_behind = False
                    for pt in corners:
                        nx, ny, depth = _project_point(pt, cam, d, r, u, tan_hx, tan_hy, aspect)
                        if depth <= 0.01 or nx is None or ny is None:
                            any_behind = True
                            all_ok = False
                        elif max(abs(nx), abs(ny)) > limit:
                            all_ok = False
                    projected.append((name, None if any_behind else (0.0 if all_ok else 1.0), 0.0, anchor, all_ok))
                else:
                    nx, ny, depth = _project_point(anchor, cam, d, r, u, tan_hx, tan_hy, aspect)
                    ok = nx is not None and ny is not None and max(abs(nx), abs(ny)) <= limit
                    projected.append((name, nx, ny, anchor, ok))
            return projected

        points = evaluate(direction, right, up)
        outside = [p[0] for p in points if not p[4]]
        if not outside:
            continue
        rec: dict[str, Any] = {"frame": i, "outside": outside, "reframed": False, "degrees": 0.0}
        if c["max_reframe_degrees"] > 0 and all(p[1] is not None for p in points):
            center = [sum(p[3][j] for p in points) / len(points) for j in range(3)]
            wanted = unit(sub(center, cam["pos"]))
            angle = math.degrees(math.acos(max(-1.0, min(1.0, dot(direction, wanted)))))
            if 0.0 < angle <= c["max_reframe_degrees"] and abs(cam.get("sx", 0.0)) < 1e-8 and abs(cam.get("sy", 0.0)) < 1e-8:
                roll = math.radians(cam.get("roll", 0.0))
                nr = unit(cross(wanted, (0.0, 0.0, 1.0))) if length(cross(wanted, (0.0, 0.0, 1.0))) > 1e-6 else right
                nu = unit(cross(nr, wanted))
                nr = tuple(math.cos(roll) * x + math.sin(roll) * y for x, y in zip(nr, nu))
                nu = tuple(-math.sin(roll) * x + math.cos(roll) * y for x, y in zip(nr, nu))
                after = evaluate(wanted, nr, nu)
                remaining = [p[0] for p in after if not p[4]]
                if len(remaining) < len(outside):
                    distance = length(sub(cam["target"], cam["pos"]))
                    cam["target"] = [x + y * distance for x, y in zip(cam["pos"], wanted)]
                    rec.update(reframed=True, degrees=angle, remaining=remaining)
        result.append(rec)
    return result


# ---------------------------------------------------------------------------
# Arc-Length Splines & Continuous-Time Critically Damped Spring-Damper
# ---------------------------------------------------------------------------


def eval_cubic_bezier(
    p0: Sequence[float],
    p1: Sequence[float],
    p2: Sequence[float],
    p3: Sequence[float],
    u: float,
) -> tuple[float, float, float]:
    t = max(0.0, min(1.0, float(u)))
    omt = 1.0 - t
    b0 = omt * omt * omt
    b1 = 3.0 * omt * omt * t
    b2 = 3.0 * omt * t * t
    b3 = t * t * t
    return tuple(b0 * p0[j] + b1 * p1[j] + b2 * p2[j] + b3 * p3[j] for j in range(3))  # type: ignore[return-value]


def eval_catmull_rom(points: Sequence[Sequence[float]], u: float) -> tuple[float, float, float]:
    """Evaluate a uniform centripetal-padded Catmull-Rom spline over 3D control points for u in [0, 1]."""
    n = len(points)
    if n < 2:
        raise ValueError("Catmull-Rom spline requires at least 2 points")
    t = max(0.0, min(1.0, float(u)))
    scaled = t * (n - 1)
    seg = min(n - 2, int(math.floor(scaled)))
    s = scaled - seg
    p1 = tuple(float(v) for v in points[seg])
    p2 = tuple(float(v) for v in points[seg + 1])
    p0 = tuple(float(v) for v in points[seg - 1]) if seg > 0 else tuple(2.0 * p1[j] - p2[j] for j in range(3))
    p3 = tuple(float(v) for v in points[seg + 2]) if seg + 2 < n else tuple(2.0 * p2[j] - p1[j] for j in range(3))
    s2 = s * s
    s3 = s2 * s
    return tuple(
        0.5
        * (
            (2.0 * p1[j])
            + (-p0[j] + p2[j]) * s
            + (2.0 * p0[j] - 5.0 * p1[j] + 4.0 * p2[j] - p3[j]) * s2
            + (-p0[j] + 3.0 * p1[j] - 3.0 * p2[j] + p3[j]) * s3
        )
        for j in range(3)
    )  # type: ignore[return-value]


class ArcLengthSpline:
    """Arc-length parameterized Catmull-Rom or cubic Bezier camera dolly spline in metres."""

    def __init__(
        self,
        points: Sequence[Sequence[float]],
        *,
        kind: str = "catmull_rom",
        samples_per_seg: int = 32,
    ) -> None:
        if kind not in ("catmull_rom", "bezier"):
            raise ValueError(f"Unsupported spline kind {kind!r}; expected 'catmull_rom' or 'bezier'")
        if kind == "bezier" and len(points) != 4:
            raise ValueError("Cubic Bezier spline requires exactly 4 control points")
        if kind == "catmull_rom" and len(points) < 2:
            raise ValueError("Catmull-Rom spline requires at least 2 control points")
        if samples_per_seg < 4:
            raise ValueError("samples_per_seg must be >= 4")
        self.points = [tuple(float(v) for v in p) for p in points]
        self.kind = kind
        n_segs = 1 if kind == "bezier" else len(self.points) - 1
        total_samples = n_segs * samples_per_seg
        self._us = [i / total_samples for i in range(total_samples + 1)]
        self._pts = [self._eval_raw(u) for u in self._us]
        self._cum = [0.0]
        for a, b in zip(self._pts, self._pts[1:]):
            self._cum.append(self._cum[-1] + length(sub(b, a)))
        self.total_length_m = self._cum[-1]

    def _eval_raw(self, u: float) -> tuple[float, float, float]:
        if self.kind == "bezier":
            return eval_cubic_bezier(self.points[0], self.points[1], self.points[2], self.points[3], u)
        return eval_catmull_rom(self.points, u)

    def sample_at_distance(self, s_m: float) -> tuple[float, float, float]:
        if self.total_length_m <= 1e-12:
            return self._pts[0]
        s = max(0.0, min(self.total_length_m, float(s_m)))
        lo, hi = 0, len(self._cum) - 1
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if self._cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        seg_len = self._cum[hi] - self._cum[lo]
        t = 0.0 if seg_len <= 1e-12 else (s - self._cum[lo]) / seg_len
        u = self._us[lo] + t * (self._us[hi] - self._us[lo])
        return self._eval_raw(u)

    def sample_at_fraction(self, u: float) -> tuple[float, float, float]:
        f = max(0.0, min(1.0, float(u)))
        return self.sample_at_distance(f * self.total_length_m)


class SpringDamper:
    """Frame-rate-invariant continuous-time damped harmonic oscillator (seconds, metres).

    Uses exact analytical integration parameterized by settling time ``T_s`` (``omega_n = 2*pi / T_s``)
    and damping ratio ``zeta`` (``1.0`` = critically damped, ``<1`` = underdamped, ``>1`` = overdamped).
    """

    def __init__(self, settling_time_s: float, damping_ratio: float = 1.0) -> None:
        if not math.isfinite(settling_time_s) or settling_time_s <= 0.0:
            raise ValueError(f"settling_time_s must be positive, got {settling_time_s!r}")
        if not math.isfinite(damping_ratio) or damping_ratio <= 0.0:
            raise ValueError(f"damping_ratio must be positive, got {damping_ratio!r}")
        self.settling_time_s = float(settling_time_s)
        self.damping_ratio = float(damping_ratio)
        self.omega_n = (2.0 * math.pi) / self.settling_time_s

    def step(self, pos: float, vel: float, target: float, dt_s: float) -> tuple[float, float]:
        if dt_s < 0.0 or not math.isfinite(dt_s):
            raise ValueError(f"dt_s must be finite and non-negative, got {dt_s!r}")
        if dt_s == 0.0:
            return float(pos), float(vel)
        x0 = float(pos) - float(target)
        v0 = float(vel)
        wn = self.omega_n
        zeta = self.damping_ratio
        if abs(zeta - 1.0) < 1e-6:
            e = math.exp(-wn * dt_s)
            c = v0 + wn * x0
            x = (x0 + c * dt_s) * e
            v = (c - wn * (x0 + c * dt_s)) * e
        elif zeta < 1.0:
            wd = wn * math.sqrt(1.0 - zeta * zeta)
            e = math.exp(-zeta * wn * dt_s)
            cos_t = math.cos(wd * dt_s)
            sin_t = math.sin(wd * dt_s)
            b = (v0 + zeta * wn * x0) / wd
            x = e * (x0 * cos_t + b * sin_t)
            v = e * (
                (b * wd - zeta * wn * x0) * cos_t - (x0 * wd + zeta * wn * b) * sin_t
            )
        else:
            s = math.sqrt(zeta * zeta - 1.0)
            r1 = -wn * (zeta - s)
            r2 = -wn * (zeta + s)
            c1 = (v0 - r2 * x0) / (r1 - r2)
            c2 = x0 - c1
            e1 = math.exp(r1 * dt_s)
            e2 = math.exp(r2 * dt_s)
            x = c1 * e1 + c2 * e2
            v = c1 * r1 * e1 + c2 * r2 * e2
        return float(target) + x, v

    def step_vec(
        self,
        pos: Sequence[float],
        vel: Sequence[float],
        target: Sequence[float],
        dt_s: float,
    ) -> tuple[tuple[float, ...], tuple[float, ...]]:
        res = [self.step(p, v, t, dt_s) for p, v, t in zip(pos, vel, target)]
        return tuple(r[0] for r in res), tuple(r[1] for r in res)


# ---------------------------------------------------------------------------
# 180-Degree Axis-of-Action Rule
# ---------------------------------------------------------------------------


def check_axis_of_action(
    p_a: Sequence[float],
    p_b: Sequence[float],
    cam_a_pos: Sequence[float],
    cam_b_pos: Sequence[float],
    *,
    axis_tol_deg: float = 12.0,
    crossing_waiver: dict[str, Any] | None = None,
    strict: bool = True,
) -> dict[str, Any]:
    """Verify two adjacent shots stay on the same side of the horizontal interaction axis (180-deg rule)."""
    if not (0.0 <= axis_tol_deg <= 90.0):
        raise ValueError(f"axis_tol_deg must be in [0, 90], got {axis_tol_deg!r}")
    waiver_valid = False
    if crossing_waiver is not None:
        if not isinstance(crossing_waiver, dict):
            raise ValueError("crossing_waiver must be an object with 'reason' and 'cut_kind'")
        reason = crossing_waiver.get("reason")
        cut_kind = crossing_waiver.get("cut_kind")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("crossing_waiver.reason must be a non-empty string")
        if cut_kind not in VALID_WAIVER_CUT_KINDS:
            raise ValueError(f"crossing_waiver.cut_kind must be one of {VALID_WAIVER_CUT_KINDS}, got {cut_kind!r}")
        waiver_valid = True

    ux, uy = float(p_b[0]) - float(p_a[0]), float(p_b[1]) - float(p_a[1])
    ulen = math.hypot(ux, uy)
    if ulen < 1e-6:
        return {
            "passed": True,
            "flipped": False,
            "delta_axis_deg": 0.0,
            "angle_a_deg": 0.0,
            "angle_b_deg": 0.0,
            "waived": waiver_valid,
            "reason": "degenerate_interaction_axis",
        }
    ux, uy = ux / ulen, uy / ulen
    mx, my = 0.5 * (float(p_a[0]) + float(p_b[0])), 0.5 * (float(p_a[1]) + float(p_b[1]))

    def _cam_vec(pos: Sequence[float]) -> tuple[float, float]:
        dx, dy = float(pos[0]) - mx, float(pos[1]) - my
        dlen = math.hypot(dx, dy)
        if dlen < 1e-6:
            return (0.0, 0.0)
        return (dx / dlen, dy / dlen)

    d1x, d1y = _cam_vec(cam_a_pos)
    d2x, d2y = _cam_vec(cam_b_pos)
    if (d1x == 0.0 and d1y == 0.0) or (d2x == 0.0 and d2y == 0.0):
        return {
            "passed": True,
            "flipped": False,
            "delta_axis_deg": 0.0,
            "angle_a_deg": 0.0,
            "angle_b_deg": 0.0,
            "waived": waiver_valid,
            "reason": "camera_on_midpoint",
        }

    # Signed perpendicular component: sin(angle) = u x d
    z1 = ux * d1y - uy * d1x
    z2 = ux * d2y - uy * d2x
    ang1 = math.degrees(math.asin(max(-1.0, min(1.0, z1))))
    ang2 = math.degrees(math.asin(max(-1.0, min(1.0, z2))))
    cos_12 = max(-1.0, min(1.0, d1x * d2x + d1y * d2y))
    delta_axis_deg = math.degrees(math.acos(cos_12))

    # Sign flip exceeding tolerance (either angle past axis_tol_deg or swing across axis > axis_tol_deg)
    flipped = (z1 * z2 < 0.0) and (max(abs(ang1), abs(ang2)) > axis_tol_deg or abs(ang1 - ang2) > axis_tol_deg)
    passed = (not flipped) or waiver_valid
    result = {
        "passed": passed,
        "flipped": flipped,
        "sign_a": 1 if z1 > 0 else (-1 if z1 < 0 else 0),
        "sign_b": 1 if z2 > 0 else (-1 if z2 < 0 else 0),
        "angle_a_deg": round(ang1, 4),
        "angle_b_deg": round(ang2, 4),
        "delta_axis_deg": round(delta_axis_deg, 4),
        "axis_tol_deg": axis_tol_deg,
        "waived": bool(flipped and waiver_valid),
        "crossing_waiver": dict(crossing_waiver) if waiver_valid else None,
    }
    if not passed and strict:
        raise ValueError(
            f"180-degree axis-of-action violation: sign flip ({ang1:.1f} deg -> {ang2:.1f} deg, "
            f"delta={delta_axis_deg:.1f} deg > tol={axis_tol_deg:.1f} deg) without crossing_waiver"
        )
    return result
