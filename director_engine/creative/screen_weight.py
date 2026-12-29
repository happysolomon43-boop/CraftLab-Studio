"""Measured screen weight: proxy volumes from a SubjectGraph projected through each shot's camera.

``screen-views/v1`` states, per shot, the camera and where each asset stands::

    {"schema": "screen-views/v1", "frame_size": [1920, 1080],
     "assets": {"cup": {"subject_graph": "graphs/cup.json"}},
     "shots": {"0": {"camera": {"position_m": [0,-3,1], "target_m": [0,0,1], "fov_v_deg": 40},
                     "placements": {"cup": {"position_m": [0,0,0], "yaw_deg": 0, "scale": 1}}}}}

Each part's proxy is the box around its sockets grown by their radii. An asset
counts in a shot only where it is placed; anything behind the camera, outside
the frame or hidden behind something else counts as zero.

Occlusion is found by casting rays from the camera. Other assets block with
their proxies shrunk to 1/sqrt(2) about each centre (the square inside a round
part), so a loose proxy box does not hide more than the object would; mark
see-through or open-frame assets ``"occludes": false``. Set pieces that are not
assets (walls, counters) go in the shot as ``"occluders": [{"min_m": [...],
"max_m": [...]}]``, world axis-aligned and used at full size. Proxies are still
approximations of the real meshes, so this is an estimate, not a render.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from studio_core.io import read_json_strict
from studio_core.sealed import digest_of, verify_seal
from studio_core.types import finite, need, token

from .subject_graph import SubjectGraph, validate_subject_graph

VIEWS_SCHEMA = "screen-views/v1"
STATS_SCHEMA = "studio-animatic-stats/v1"
NEAR_M = 0.1
OCCLUDER_INSET = math.sqrt(0.5)
SAMPLE_COLUMNS, SAMPLE_ROWS = 64, 128      # spread over each asset's own outline, so small assets stay sharp
_EDGES = tuple((a, a | bit) for bit in (1, 2, 4) for a in range(8) if not a & bit)


def proxy_boxes(graph: SubjectGraph) -> list[tuple[tuple[float, ...], tuple[float, ...]]]:
    """One ``(low, high)`` box per part that has any physical extent, in subject space."""
    boxes = []
    for node in graph.nodes:
        spans = [[(s["matrix_4x4"][i][3] - s["radius_m"], s["matrix_4x4"][i][3] + s["radius_m"])
                  for i in range(3)] for s in node.sockets.values()]
        if not spans:
            continue
        low = tuple(min(span[i][0] for span in spans) for i in range(3))
        high = tuple(max(span[i][1] for span in spans) for i in range(3))
        if any(h > lo for lo, h in zip(low, high)):
            boxes.append((low, high))
    need(bool(boxes), f"SubjectGraph {graph.subject_id}: no socket gives any part an extent, nothing to measure")
    return boxes


def _vec(value: Any, label: str) -> tuple[float, float, float]:
    need(isinstance(value, (list, tuple)) and len(value) == 3 and all(finite(v) for v in value),
         f"{label} must be three finite numbers")
    return (float(value[0]), float(value[1]), float(value[2]))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    length = math.sqrt(_dot(a, a))
    need(length > 1e-9, "Camera position and target coincide")
    return (a[0] / length, a[1] / length, a[2] / length)


class _Camera:
    def __init__(self, spec: dict[str, Any], aspect: float):
        need(isinstance(spec, dict), "shot camera must be an object")
        self.position = _vec(spec.get("position_m"), "camera.position_m")
        forward = _unit(_sub(_vec(spec.get("target_m"), "camera.target_m"), self.position))
        up = (0.0, 0.0, 1.0) if abs(forward[2]) < 0.999 else (0.0, 1.0, 0.0)
        right = _unit(_cross(forward, up))
        self.basis = (right, _cross(right, forward), forward)
        if "fov_v_deg" in spec:
            need(finite(spec["fov_v_deg"]) and 1 <= spec["fov_v_deg"] <= 170, "camera.fov_v_deg: 1..170")
            self.tan_y = math.tan(math.radians(spec["fov_v_deg"]) / 2)
        else:
            focal, sensor = spec.get("focal_mm"), spec.get("sensor_mm", 36.0)
            need(finite(focal) and focal > 0 and finite(sensor) and sensor > 0,
                 "camera needs fov_v_deg, or focal_mm with sensor_mm")
            # The sensor covers the longer side of the frame, as Blender's automatic fit does.
            self.tan_y = sensor / (2 * focal) / max(aspect, 1.0)
        self.tan_x = self.tan_y * aspect

    def local(self, point):
        offset = _sub(point, self.position)
        return tuple(_dot(offset, axis) for axis in self.basis)


def _hull(points):
    points = sorted(set(points))
    if len(points) < 3:
        return points

    def turn(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    halves = []
    for sequence in (points, points[::-1]):
        chain: list = []
        for point in sequence:
            while len(chain) >= 2 and turn(chain[-2], chain[-1], point) <= 0:
                chain.pop()
            chain.append(point)
        halves += chain[:-1]
    return halves


def _clip_to_frame(polygon):
    """Sutherland-Hodgman against the ``[-1, 1]`` square, so off-screen corners cannot inflate the height."""
    for axis, limit, sign in ((0, -1.0, 1), (0, 1.0, -1), (1, -1.0, 1), (1, 1.0, -1)):
        out = []
        for i, current in enumerate(polygon):
            previous = polygon[i - 1]
            inside, was = sign * (current[axis] - limit) >= 0, sign * (previous[axis] - limit) >= 0
            if inside != was:
                t = (limit - previous[axis]) / (current[axis] - previous[axis])
                out.append(tuple(previous[k] + t * (current[k] - previous[k]) for k in range(2)))
            if inside:
                out.append(current)
        polygon = out
        if not polygon:
            return []
    return polygon


def project_asset(boxes, placement: dict[str, Any], camera: _Camera) -> tuple[list[float] | None, float]:
    """``(ndc_bbox or None, nearest distance in metres)`` of an asset's proxies in one shot."""
    position = _vec(placement.get("position_m"), "placement.position_m")
    yaw, scale = placement.get("yaw_deg", 0.0), placement.get("scale", 1.0)
    need(finite(yaw) and finite(scale) and scale > 0, "placement yaw_deg/scale")
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def world(p):
        x, y, z = p[0] * scale, p[1] * scale, p[2] * scale
        return (c * x - s * y + position[0], s * x + c * y + position[1], z + position[2])

    offset = _sub(camera.position, position)
    eye = ((c * offset[0] + s * offset[1]) / scale, (-s * offset[0] + c * offset[1]) / scale, offset[2] / scale)

    low_x = low_y = math.inf
    high_x = high_y = -math.inf
    nearest = math.inf
    for low, high in boxes:
        nearest = min(nearest, scale * math.sqrt(sum(max(low[i] - eye[i], 0, eye[i] - high[i]) ** 2
                                                     for i in range(3))))
        corners = [camera.local(world(tuple((high if i & (1 << k) else low)[k] for k in range(3))))
                   for i in range(8)]
        visible = [p for p in corners if p[2] >= NEAR_M]
        for a, b in _EDGES:                                   # an edge crossing the near plane is cut there
            p, q = corners[a], corners[b]
            if (p[2] >= NEAR_M) != (q[2] >= NEAR_M):
                t = (NEAR_M - p[2]) / (q[2] - p[2])
                visible.append(tuple(p[k] + t * (q[k] - p[k]) for k in range(3)))
        polygon = _clip_to_frame(_hull([(x / (z * camera.tan_x), y / (z * camera.tan_y)) for x, y, z in visible]))
        for x, y in polygon:
            low_x, high_x = min(low_x, x), max(high_x, x)
            low_y, high_y = min(low_y, y), max(high_y, y)
    bbox = None if high_y < low_y else [round(v, 6) for v in (low_x, low_y, high_x, high_y)]
    return bbox, round(nearest, 4)


def _solid(boxes, placement: dict[str, Any], camera: _Camera):
    """``(ray origin, direction map, boxes)`` in the space the boxes are defined in."""
    position = _vec(placement.get("position_m", (0, 0, 0)), "placement.position_m")
    yaw, scale = placement.get("yaw_deg", 0.0), placement.get("scale", 1.0)
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))

    def into(v):
        return ((c * v[0] + s * v[1]) / scale, (-s * v[0] + c * v[1]) / scale, v[2] / scale)

    return into(_sub(camera.position, position)), into, boxes


def _depth(solid, ray) -> float:
    """Camera depth at which the ray first meets the solid, or infinity."""
    origin, into, boxes = solid
    direction = into(ray)
    best = math.inf
    for low, high in boxes:
        enter, leave = NEAR_M, best
        for i in range(3):
            if abs(direction[i]) < 1e-12:
                if not low[i] <= origin[i] <= high[i]:
                    break
                continue
            a, b = (low[i] - origin[i]) / direction[i], (high[i] - origin[i]) / direction[i]
            enter, leave = max(enter, min(a, b)), min(leave, max(a, b))
            if enter > leave:
                break
        else:
            best = enter
    return best


def _inset(boxes):
    out = []
    for low, high in boxes:
        centre = [(a + b) / 2 for a, b in zip(low, high)]
        half = [(b - a) / 2 * OCCLUDER_INSET for a, b in zip(low, high)]
        out.append((tuple(m - h for m, h in zip(centre, half)), tuple(m + h for m, h in zip(centre, half))))
    return out


def _visibility(bbox, target, blockers, camera: _Camera) -> tuple[float, float]:
    """``(share of the outline height still seen, share of the asset's area still seen)``."""
    right, up, forward = camera.basis
    x0, y0, x1, y1 = bbox
    covered, seen = [], []
    total = visible = 0
    for row in range(SAMPLE_ROWS):
        y = (y0 + (y1 - y0) * (row + 0.5) / SAMPLE_ROWS) * camera.tan_y
        for column in range(SAMPLE_COLUMNS):
            x = (x0 + (x1 - x0) * (column + 0.5) / SAMPLE_COLUMNS) * camera.tan_x
            ray = tuple(forward[i] + x * right[i] + y * up[i] for i in range(3))
            depth = _depth(target, ray)
            if depth == math.inf:
                continue
            total += 1
            covered.append(row)
            if all(_depth(blocker, ray) >= depth - 1e-6 for blocker in blockers):
                visible += 1
                seen.append(row)
    if not total or not visible:
        return (1.0, 1.0) if not total else (0.0, 0.0)      # thinner than the sampling: nothing can be claimed hidden
    return (seen[-1] - seen[0] + 1) / (covered[-1] - covered[0] + 1), visible / total


def measure(views: dict[str, Any], root: Path | str) -> dict[str, Any]:
    """``studio-animatic-stats/v1`` for every asset in ``screen-views/v1``; graphs are read and validated."""
    need(isinstance(views, dict) and views.get("schema") == VIEWS_SCHEMA, f"Expected schema {VIEWS_SCHEMA}")
    size = views.get("frame_size", [1920, 1080])
    need(len(size) == 2 and all(type(v) is int and v > 0 for v in size), "frame_size: [width, height]")
    assets, shots = views.get("assets"), views.get("shots")
    need(isinstance(assets, dict) and assets and isinstance(shots, dict) and shots,
         "screen views need assets and shots")
    root = Path(root).resolve()
    boxes, graphs, graph_paths, outline = {}, {}, {}, []
    for asset_id, row in sorted(assets.items()):
        rel = str(row.get("subject_graph", ""))
        path = (root / rel).resolve()
        need(path.is_relative_to(root) and path.is_file(), f"{asset_id}: subject_graph file is missing")
        graph = validate_subject_graph(read_json_strict(path))
        boxes[asset_id], graphs[asset_id], graph_paths[asset_id] = proxy_boxes(graph), graph.sha256(), rel
        outline.append({"asset_id": asset_id,
                        **{k: row[k] for k in ("tier", "hero_tier", "start_frame", "end_frame", "shot_ids", "style")
                           if k in row}})
    proxy_bboxes: dict[str, dict[str, Any]] = {asset_id: {} for asset_id in boxes}
    summary = {asset_id: {"sw": 0.0, "min_cam_dist_m": None} for asset_id in boxes}
    for shot_id, shot in sorted(shots.items()):
        camera = _Camera(shot.get("camera"), size[0] / size[1])
        placed = shot.get("placements") or {}
        projected, blocking = {}, {}
        for asset_id, placement in sorted(placed.items()):
            need(asset_id in boxes, f"shot {shot_id} places unknown asset {asset_id}")
            projected[asset_id] = project_asset(boxes[asset_id], placement, camera)
            occludes = assets[asset_id].get("occludes", True)
            need(type(occludes) is bool, f"{asset_id}: occludes must be true or false")
            if occludes and projected[asset_id][0] is not None:
                blocking[asset_id] = _solid(_inset(boxes[asset_id]), placement, camera)
        scenery = []
        for index, row in enumerate(shot.get("occluders") or ()):
            low = _vec(row.get("min_m"), f"shot {shot_id} occluder {index} min_m")
            high = _vec(row.get("max_m"), f"shot {shot_id} occluder {index} max_m")
            need(all(a <= b for a, b in zip(low, high)), f"shot {shot_id} occluder {index}: min_m exceeds max_m")
            scenery.append(_solid([(low, high)], {}, camera))
        for asset_id, (bbox, distance) in projected.items():
            if bbox is None:
                continue
            full = max(0.0, min(1.0, (bbox[3] - bbox[1]) / 2))
            # Only things whose outline overlaps this one can hide it.
            blockers = scenery + [solid for other, solid in blocking.items() if other != asset_id
                                  and projected[other][0][0] < bbox[2] and projected[other][0][2] > bbox[0]
                                  and projected[other][0][1] < bbox[3] and projected[other][0][3] > bbox[1]]
            tall, area = (1.0, 1.0) if not blockers else _visibility(
                bbox, _solid(boxes[asset_id], placed[asset_id], camera), blockers, camera)
            if area == 0.0:
                continue
            height = full * tall
            proxy_bboxes[asset_id][str(shot_id)] = {"frame_w": size[0], "frame_h": size[1], "ndc_bbox": bbox,
                                                    "height_frac": round(height, 6), "min_cam_dist_m": distance,
                                                    "unoccluded_height_frac": round(full, 6),
                                                    "visible_fraction": round(area, 4)}
            row = summary[asset_id]
            row["sw"] = max(row["sw"], round(height, 6))
            row["min_cam_dist_m"] = distance if row["min_cam_dist_m"] is None \
                else min(row["min_cam_dist_m"], distance)
    doc = {"schema": STATS_SCHEMA, "sw_source": "animatic_proxy", "frame_size": list(size),
           "proxy_bboxes": proxy_bboxes, "assets": summary, "assets_outline": outline,
           "subject_graph_sha256": graphs, "subject_graph_paths": graph_paths,
           "source_views_sha256": token(views),
           "shot_ids": sorted(map(str, shots))}
    doc["sha256"] = digest_of(doc)
    return doc


def verify_animatic_stats(
    stats: dict[str, Any],
    root: Path | str,
    *,
    views: dict[str, Any] | None = None,
    clock: dict[str, Any] | None = None,
    require_seal: bool = True,
) -> dict[str, Any]:
    """Verify sealed ``studio-animatic-stats/v1`` provenance against live files and clock."""
    need(isinstance(stats, dict) and stats.get("schema") == STATS_SCHEMA,
         f"Expected schema {STATS_SCHEMA}")
    if require_seal or "sha256" in stats:
        verify_seal(stats, "animatic_stats")

    root = Path(root).resolve()
    graphs = stats.get("subject_graph_sha256")
    paths = stats.get("subject_graph_paths")
    need(isinstance(graphs, dict) and isinstance(paths, dict) and set(graphs) == set(paths),
         "animatic_stats must bind subject_graph_sha256 and subject_graph_paths for every asset")
    for asset_id, expected_sha in sorted(graphs.items()):
        rel = str(paths.get(asset_id) or "")
        need(bool(rel), f"{asset_id}: missing subject_graph path in animatic_stats")
        path = (root / rel).resolve()
        need(path.is_relative_to(root) and path.is_file(),
             f"{asset_id}: subject_graph file is missing or outside project root ({rel})")
        current_sha = validate_subject_graph(read_json_strict(path)).sha256()
        need(current_sha == expected_sha,
             f"{asset_id}: subject_graph changed since animatic_stats was measured; rebuild breakdown")

    if views is not None:
        need(isinstance(views, dict) and views.get("schema") == VIEWS_SCHEMA,
             f"Expected schema {VIEWS_SCHEMA}")
        expected_views_sha = stats.get("source_views_sha256")
        need(isinstance(expected_views_sha, str) and expected_views_sha == token(views),
             "animatic_stats source_views_sha256 does not match screen_views.json; rebuild breakdown")
        views_assets = views.get("assets") or {}
        need(set(views_assets) == set(graphs),
             "animatic_stats assets do not match screen_views.json assets")
        for asset_id, row in sorted(views_assets.items()):
            need(str(row.get("subject_graph", "")) == str(paths.get(asset_id, "")),
                 f"{asset_id}: screen_views.json subject_graph path differs from animatic_stats")

    if clock is not None:
        clock_shots = {str(s["shot_id"]) for s in clock.get("segments") or ()}
        measured_shots = set(map(str, stats.get("shot_ids") or ()))
        need(measured_shots <= clock_shots,
             "Screen views name shots the production does not have")
        if views is not None:
            view_shots = set(map(str, (views.get("shots") or {}).keys()))
            need(view_shots == measured_shots,
                 "animatic_stats shot_ids do not match screen_views.json shots")
    return stats

