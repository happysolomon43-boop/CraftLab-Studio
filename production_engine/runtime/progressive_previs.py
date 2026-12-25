"""Deterministic, explicitly provisional 3-D blocking animatic in the film clock.

Temporary proxy interface retained for P02 Blender EEVEE Next rewrite.
Decoupled from retired progressive_design.py.
"""

from __future__ import annotations

import bisect
import math
import shutil
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw

from studio_core.io import read_json_strict, run_checked, safe_file, sha256_file, write_json_atomic
from studio_core.types import need

SIZE = (360, 640)
COLORS = {
    "set": (75, 93, 111),
    "prop": (219, 159, 76),
    "character": (83, 179, 170),
    "articulated_rig": (137, 126, 202),
    "effect": (111, 158, 216),
}
CORNERS = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (0, 1)]
EDGES = [(i, j) for i, a in enumerate(CORNERS) for j, b in enumerate(CORNERS) if j > i and sum(x != y for x, y in zip(a, b)) == 1]
FACES = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))


def lerp(keys, frame):
    i = max(0, bisect.bisect_right([k["frame"] for k in keys], frame) - 1)
    a = keys[i]
    if i == len(keys) - 1:
        return {k: v for k, v in a.items() if k != "frame"}
    b = keys[i + 1]
    t = max(0, min(1, (frame - a["frame"]) / (b["frame"] - a["frame"])))
    return {
        k: [x + (y - x) * t for x, y in zip(v, b[k])] if isinstance(v, list) else v + (b[k] - v) * t
        for k, v in a.items()
        if k != "frame"
    }


def sub(a, b):
    return [x - y for x, y in zip(a, b)]


def dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def unit(a):
    n = math.sqrt(dot(a, a))
    need(n > 1e-8, "Degenerate camera interpolation")
    return [x / n for x in a]


def camera_space(cam):
    f = unit(sub(cam["target"], cam["eye"]))
    up = [0, 0, 1] if abs(f[2]) < 0.999 else [0, 1, 0]
    r = unit(cross(f, up))
    u = cross(r, f)
    scale = SIZE[1] / (2 * math.tan(math.radians(cam["fov"] / 2)))

    def project(p):
        q = sub(p, cam["eye"])
        z = dot(q, f)
        if z <= 0.02:
            return None, z
        return (SIZE[0] / 2 + scale * dot(q, r) / z, SIZE[1] / 2 - scale * dot(q, u) / z), z

    return project


def box(instance, f):
    pos = lerp(instance["keys"], f)["position"]
    size = instance["size"]
    return pos, [[pos[i] + v[i] * size[i] for i in range(3)] for v in CORNERS]


def aabb_distance(a, b):
    alo, ahi = a
    blo, bhi = b
    return math.sqrt(sum(max(0, alo[i] - bhi[i], blo[i] - ahi[i]) ** 2 for i in range(3)))


def bounds(points):
    return [[min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)]]


def interface_values(d):
    by = {r["id"]: r for r in d["instances"]}
    results = {}
    for r in d["interfaces"]:
        if r["kind"] in ("mesh_surface_distance", "mesh_clearance"):
            results[r["id"]] = {
                "kind": r["kind"],
                "interval": r["interval"],
                "minimum": None,
                "maximum": None,
                "samples": 0,
                "passed": False,
                "status": "deferred_native_geometry",
            }
            continue
        vals = []
        for f in range(*r["interval"]):
            a, ac = box(by[r["a"]], f)
            b, bc = box(by[r["b"]], f)
            vals.append(math.dist(a, b) if r["kind"] == "root_distance" else aabb_distance(bounds(ac), bounds(bc)))
        lo, hi = min(vals), max(vals)
        results[r["id"]] = {
            "kind": r["kind"],
            "interval": r["interval"],
            "minimum": lo,
            "maximum": hi,
            "samples": len(vals),
            "passed": lo + 1e-8 >= r["minimum"] and hi - 1e-8 <= r["maximum"],
        }
    return results


def safe_label(value, limit=56):
    return str(value)[:limit].encode("ascii", "replace").decode("ascii")


def frame_image(d, src, beat, shot, frame):
    cam = lerp(shot["camera"], frame)
    project = camera_space(cam)
    im = Image.new("RGB", SIZE, (22, 28, 37))
    draw = ImageDraw.Draw(im)
    subs = {r["id"]: r for r in d["subjects"]}
    geoms = []
    metrics = {}
    for x in d["instances"]:
        if not x["interval"][0] <= frame < x["interval"][1]:
            continue
        _, corners = box(x, frame)
        samples = [project(p) for p in corners]
        points = [p for p, z in samples if p is not None]
        depth = sum(z for p, z in samples) / len(samples)
        kind = subs[x["subject"]]["kind"]
        inside = sum(0 <= p[0] < SIZE[0] and 0 <= p[1] < SIZE[1] for p in points)
        area = 0.0
        if points:
            xs, ys = zip(*points)
            area = max(0, min(SIZE[0], max(xs)) - max(0, min(xs))) * max(0, min(SIZE[1], max(ys)) - max(0, min(ys))) / (SIZE[0] * SIZE[1])
        metrics[x["id"]] = {"projected_inside_corners": inside, "proxy_bbox_area_fraction": area, "behind_camera_corners": 8 - len(points)}
        geoms.append((depth, kind, x, samples))
    faces = []
    for depth, kind, x, samples in geoms:
        color = COLORS[kind]
        if kind != "set":
            for j, idx in enumerate(FACES):
                if all(samples[i][0] is not None for i in idx):
                    faces.append((sum(samples[i][1] for i in idx) / 4, [samples[i][0] for i in idx], tuple(int(v * (0.60 + 0.07 * j)) for v in color)))
        else:
            for i, j in EDGES:
                if samples[i][0] is not None and samples[j][0] is not None:
                    draw.line((samples[i][0], samples[j][0]), fill=color, width=2)
    for depth, coords, color in sorted(faces, key=lambda a: a[0], reverse=True):
        draw.polygon(coords, fill=color, outline=(24, 28, 35))
    for depth, kind, x, samples in sorted(geoms, key=lambda a: a[0], reverse=True):
        pts = [p for p, z in samples if p is not None]
        if not pts or kind == "set":
            continue
        px = sum(p[0] for p in pts) / len(pts)
        py = min(p[1] for p in pts) - 12
        if 0 <= px < SIZE[0] and 45 <= py < SIZE[1] - 80:
            draw.text((px, py), safe_label(x["instance"], 26), fill="white", anchor="mm")
    draw.rectangle((0, 0, SIZE[0], 39), fill=(12, 16, 23))
    draw.text((9, 7), "PREVIS / PROXY GEOMETRY", fill=(244, 194, 105))
    draw.text((9, 22), f"Beat {beat['index'] + 1}  {shot['id']}  Frame {frame}", fill="white")
    draw.rectangle((0, SIZE[1] - 65, SIZE[0], SIZE[1]), fill=(12, 16, 23))
    draw.text((9, SIZE[1] - 57), safe_label(beat["intent"]), fill="white")
    draw.text((9, SIZE[1] - 41), safe_label(shot["purpose"]), fill=(186, 207, 223))
    draw.text((9, SIZE[1] - 24), "Not final assets, lighting or performance", fill=(165, 174, 185))
    return im, metrics


def render(root, p, out):
    from studio_core.io import canonical_sha256
    from ..verify.audit import video_report

    root = Path(root)
    out = Path(out)
    d = p["design"]
    src = p["source"]
    fps = src["clock"]["fps"]
    total = src["clock"]["total_frames"]
    need(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg and FFprobe required")
    need(total * SIZE[0] * SIZE[1] <= 25_000_000_000, "Proxy render exceeds frame-pixel budget")
    shots = [(b, sh) for b in d["beats"] for sh in b["shots"]]
    samples = {}
    visibility = {x["id"]: {"frames": 0, "in_frame": 0, "max_proxy_area": 0.0} for x in d["instances"]}
    silent = out / "silent.mp4"
    log = out / "ffmpeg.log"
    sample_dir = out / "samples"
    sample_dir.mkdir(parents=True, exist_ok=True)
    args = [
        "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pixel_format", "rgb24",
        "-video_size", f"{SIZE[0]}x{SIZE[1]}", "-framerate", str(fps), "-i", "pipe:0",
        "-an", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", str(silent),
    ]
    with log.open("wb") as stderr:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr)
        try:
            for b, sh in shots:
                a, z = sh["interval"]
                wanted = {a, (a + z - 1) // 2, z - 1}
                for f in range(a, z):
                    im, metrics = frame_image(d, src, b, sh, f)
                    proc.stdin.write(im.tobytes())
                    for k, m in metrics.items():
                        v = visibility[k]
                        v["frames"] += 1
                        v["in_frame"] += int(m["proxy_bbox_area_fraction"] > 0)
                        v["max_proxy_area"] = max(v["max_proxy_area"], m["proxy_bbox_area_fraction"])
                    if f in wanted:
                        name = f"samples/frame_{f:07d}.png"
                        im.save(out / name)
                        samples[str(f)] = {"file": name, "sha256": sha256_file(out / name), "shot": sh["id"]}
            proc.stdin.close()
            need(proc.wait(timeout=120) == 0, "Proxy encoder failed; inspect ffmpeg.log")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
    target = out / "animatic.mp4"
    audio = src.get("audio")
    if audio and audio.get("present"):
        if audio["kind"] == "reference":
            from reference_engine.render import mux

            mux(silent, safe_file(root, audio["path"]), target)
        else:
            run_checked(
                ["ffmpeg", "-v", "error", "-y", "-i", silent, "-i", safe_file(root, audio["path"]), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-af", "apad", "-t", f"{total / fps:.12f}", target],
                capture_output=True,
            )
        silent.unlink()
    else:
        silent.replace(target)
    audit_rep = video_report(target)
    need(
        audit_rep["frames"] == total
        and audit_rep["fps"] == str(fps)
        and audit_rep["size"] == list(SIZE)
        and audit_rep["audio_present"] == bool(audio and audio.get("present")),
        "Encoded proxy animatic differs from production clock or audio presence",
    )
    result = {
        "schema": "studio-progressive-previs/v1",
        "design_sha256": canonical_sha256(d),
        "source_sha256": canonical_sha256(src),
        "video": audit_rep,
        "samples": samples,
        "visibility": visibility,
        "interfaces": interface_values(d),
        "limitations": "Planning proxies only (replaced by Blender EEVEE Next in P02).",
    }
    write_json_atomic(out / "report.json", result)
    return result


def verify(root, p, out, *, decode=False):
    from studio_core.io import canonical_sha256
    from ..verify.audit import video_report

    out = Path(out)
    r = read_json_strict(safe_file(out, "report.json"))
    d = p["design"]
    src = p["source"]
    need(
        r["schema"] == "studio-progressive-previs/v1"
        and r["design_sha256"] == canonical_sha256(d)
        and r["source_sha256"] == canonical_sha256(src),
        "Previsualization stale",
    )
    need(sha256_file(safe_file(out, "animatic.mp4")) == r["video"]["sha256"], "Animatic changed")
    need(
        r["video"]["frames"] == src["clock"]["total_frames"]
        and r["video"]["fps"] == str(src["clock"]["fps"])
        and r["video"]["size"] == list(SIZE)
        and r["video"]["audio_present"] == bool(src.get("audio", {}).get("present")),
        "Animatic clock changed",
    )
    expected = {str(f): sh["id"] for b in d["beats"] for sh in b["shots"] for f in {sh["interval"][0], (sum(sh["interval"]) - 1) // 2, sh["interval"][1] - 1}}
    need(set(r["samples"]) == set(expected), "Incomplete proxy review samples")
    for f, s in r["samples"].items():
        need(s["shot"] == expected[f] and sha256_file(safe_file(out, s["file"])) == s["sha256"], "Proxy sample changed")
    need(set(r["visibility"]) == {x["id"] for x in d["instances"]} and r["interfaces"] == interface_values(d), "Proxy coverage or engineering report changed")
    if decode:
        need(video_report(out / "animatic.mp4") == r["video"], "Animatic decode audit changed")
    return r
