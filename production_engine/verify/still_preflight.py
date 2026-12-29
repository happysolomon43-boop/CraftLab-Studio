"""Render representative native frames and aspect-preserving Cut-Boundary Continuity Sheets.

Folds ``cinematic_engine/preflight.py`` (``sample_frames``, ``image_dependencies``) into
Layer-2 verification. Zero upward imports of ``cinematic_engine`` at module import time.
"""

from __future__ import annotations

from fractions import Fraction
import importlib.util
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, ImageDraw, ImageOps

from studio_core import extensions
from studio_core.io import read_json_strict, sha256_file, studio_root, write_json_atomic
from studio_core.types import parse_fps
from .. import cache, workflow

ROOT = studio_root()
B = ROOT / "bounce"

CUT_BOUNDARY_SHEET_SCHEMA = "cut-boundary-sheet/v1"


def sample_frames(bake: dict[str, Any], budget: int = 12) -> dict[str, Any]:
    """Zero-based local frames. Every cut gets first/middle/last, optional events
    are prioritized, and omissions are disclosed. Does not interpolate across cuts.
    """
    frames = bake["frames"]
    fps = bake["fps"]
    n = len(frames)
    try:
        fps_val = parse_fps(fps)
    except ValueError as exc:
        raise ValueError("Invalid still sampling budget or bake clock") from exc
    fps_f = fps_val.to_float()
    if type(budget) is not int or not 3 <= budget <= 120 or not n:
        raise ValueError("Invalid still sampling budget or bake clock")
    starts = [0] + [i for i in range(1, n) if frames[i].get("cut", 0) != frames[i - 1].get("cut", 0)]
    mandatory: set[int] = set()
    reasons: dict[int, set[str]] = {}

    def add(i: int, why: str) -> None:
        if 0 <= i < n:
            reasons.setdefault(i, set()).add(why)

    for a, z in zip(starts, starts[1:] + [n]):
        for i, why in ((a, "cut_start"), ((a + z - 1) // 2, "cut_middle"), (z - 1, "cut_end")):
            mandatory.add(i)
            add(i, why)
    if len(mandatory) > budget:
        raise ValueError("Still budget too small for all cut start/middle/end frames")
    for e in bake.get("effects", []):
        t = e.get("t")
        if type(t) in (float, int) and math.isfinite(t) and 0 <= t < n / fps_f:
            i = min(n - 1, round(t * fps_f))
            add(i, "effect:" + str(e.get("kind", "unknown")))
            add(i - 1, "before_effect")
            add(i + 1, "after_effect")
    for i in range(1, n):
        a, b = frames[i - 1].get("actors", {}), frames[i].get("actors", {})
        if set(a) != set(b) or any(
            a[k].get("face") != b[k].get("face") or a[k].get("vis", True) != b[k].get("vis", True)
            for k in set(a) & set(b)
        ):
            add(i, "face_or_visibility_change")
            add(i - 1, "before_change")
    for i in range(0, n, 6):
        add(i, "interval_sample")
    # Events first. Then cover large gaps rather than sampling only the opening.
    selected = set(mandatory)
    while len(selected) < min(budget, len(reasons)):
        candidates = set(reasons) - selected
        i = max(
            candidates,
            key=lambda k: (any(r != "interval_sample" for r in reasons[k]), min(abs(k - j) for j in selected), -k),
        )
        selected.add(i)
    return {
        "frames": [{"frame": i, "reasons": sorted(reasons[i])} for i in sorted(selected)],
        "omitted_candidates": sorted(set(reasons) - selected),
        "total_frames": n,
        "fps": fps,
    }


def image_dependencies(images: Sequence[Any], abspath: Callable[..., str]) -> dict[str, Any]:
    """Check used external Blender image datablocks (not rendered pixel colours).

    Generated/packed images are not external dependencies. Sequences and movies
    need separate frame-range verification and are reported, not certified.
    """
    rows = []
    for im in images:
        if not getattr(im, "users", 0) or im.source not in ("FILE", "TILED", "SEQUENCE", "MOVIE"):
            continue
        packed = list(getattr(im, "packed_files", []) or [])
        if im.source == "TILED":
            tiles = [int(t.number) for t in im.tiles]
            if packed and len(packed) >= len(tiles) > 0:
                rows.append({"name": im.name, "status": "packed", "paths": []})
                continue
            p = abspath(im.filepath, library=im.library)
            paths = [
                p.replace("<UDIM>", str(t)).replace("<UVTILE>", f"u{(t - 1001) % 10 + 1}_v{(t - 1001) // 10 + 1}")
                for t in tiles
            ]
            if not paths or ("<UDIM>" not in p and "<UVTILE>" not in p):
                rows.append({"name": im.name, "status": "unverified_tiles", "paths": paths})
                continue
        else:
            if getattr(im, "packed_file", None) and im.source == "FILE":
                rows.append({"name": im.name, "status": "packed", "paths": []})
                continue
            paths = [abspath(im.filepath, library=im.library)] if im.filepath else []
        missing = [p for p in paths if not Path(p).is_file()]
        status = (
            "missing"
            if missing or not paths
            else "sequence_or_movie_unverified"
            if im.source in ("SEQUENCE", "MOVIE")
            else "present"
        )
        rows.append({"name": im.name, "status": status, "paths": paths, "missing": missing})
    return {
        "images": rows,
        "missing": [x["name"] for x in rows if x["status"] == "missing"],
        "unverified": [
            x["name"] for x in rows if x["status"].startswith("unverified") or x["status"].endswith("unverified")
        ],
    }


def compute_tile_size(width: int, height: int, max_tile_edge: int = 480) -> tuple[int, int]:
    """Scale (width, height) uniformly preserving exact W/H aspect ratio within max_tile_edge."""
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        raise ValueError(f"Invalid frame dimensions: {width}x{height}")
    if type(max_tile_edge) is not int or max_tile_edge < 16:
        raise ValueError(f"max_tile_edge must be >= 16, got {max_tile_edge!r}")
    scale = float(max_tile_edge) / float(max(width, height))
    return (max(1, round(width * scale)), max(1, round(height * scale)))


def _format_tc(frame: int, fps: Any) -> str:
    fps_frac = parse_fps(fps).as_fraction()
    sec_total = Fraction(frame, 1) / fps_frac
    whole = int(sec_total)
    rem_frames = int((sec_total - whole) * fps_frac)
    hh = whole // 3600
    mm = (whole % 3600) // 60
    ss = whole % 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{rem_frames:02d}"


def _open_rgb(source: Path | str | Image.Image) -> Image.Image:
    if isinstance(source, Image.Image):
        return source.convert("RGB").copy()
    with Image.open(source) as im:
        return im.convert("RGB").copy()


def render_cut_boundary_sheet(
    cut_pairs: Sequence[dict[str, Any]],
    output_path: Path | str,
    *,
    max_tile_edge: int = 480,
    fps: Any = 24,
) -> dict[str, Any]:
    """Build aspect-preserving side-by-side [Shot N last | Shot N+1 first] Cut-Boundary Continuity Sheets.

    Each entry in ``cut_pairs`` carries:
      - ``cut_id`` (str)
      - ``frame_a`` (int), ``frame_b`` (int)
      - ``image_a`` (Path|str|PIL.Image), ``image_b`` (Path|str|PIL.Image)
      - optional ``tc_in``, ``tc_out``, ``transition`` (default ``'cut'``),
        ``delta_ev`` (default ``'n/a'``), ``delta_axis_deg`` (default ``'n/a'``),
        ``state_delta_status`` (default ``'n/a'``)
    """
    if not cut_pairs:
        raise ValueError("cut_pairs must be non-empty")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    header_h = 28
    gap = 4
    pad = 8

    rows_meta = []
    loaded_pairs = []
    first_size = None
    for idx, pair in enumerate(cut_pairs):
        im_a = _open_rgb(pair["image_a"])
        im_b = _open_rgb(pair["image_b"])
        if first_size is None:
            first_size = im_a.size
        tile_w, tile_h = compute_tile_size(im_a.size[0], im_a.size[1], max_tile_edge=max_tile_edge)
        tile_a = im_a.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        tile_b = im_b.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        cut_id = str(pair.get("cut_id") or f"cut_{idx:03d}")
        fa = int(pair.get("frame_a", 0))
        fb = int(pair.get("frame_b", fa + 1))
        tc_in = str(pair.get("tc_in") or _format_tc(fa, fps))
        tc_out = str(pair.get("tc_out") or _format_tc(fb, fps))
        transition = str(pair.get("transition") or "cut")
        delta_ev = pair.get("delta_ev", "n/a")
        delta_axis = pair.get("delta_axis_deg", "n/a")
        sd_status = str(pair.get("state_delta_status") or "n/a")
        ev_str = f"{float(delta_ev):+.2f}" if isinstance(delta_ev, (int, float)) else str(delta_ev)
        ax_str = f"{float(delta_axis):.1f}" if isinstance(delta_axis, (int, float)) else str(delta_axis)
        header = (
            f"{cut_id} | frame_{fa} -> frame_{fb} | {tc_in} / {tc_out} | "
            f"{transition} | \u0394EV {ev_str} | \u0394axis\u00b0 {ax_str} | StateDelta {sd_status}"
        )
        loaded_pairs.append((tile_a, tile_b, tile_w, tile_h, header))
        rows_meta.append(
            {
                "cut_id": cut_id,
                "frame_a": fa,
                "frame_b": fb,
                "tc_in": tc_in,
                "tc_out": tc_out,
                "transition": transition,
                "delta_ev": delta_ev,
                "delta_axis_deg": delta_axis,
                "state_delta_status": sd_status,
                "source_size_a": list(im_a.size),
                "source_size_b": list(im_b.size),
                "tile_size": [tile_w, tile_h],
                "aspect_ratio": round(im_a.size[0] / im_a.size[1], 6),
                "tile_aspect_ratio": round(tile_w / tile_h, 6),
            }
        )

    sheet_w = max(tw * 2 + gap + pad * 2 for _, _, tw, _, _ in loaded_pairs)
    row_heights = [header_h + th + pad for _, _, _, th, _ in loaded_pairs]
    sheet_h = pad + sum(row_heights)
    sheet = Image.new("RGB", (sheet_w, sheet_h), (22, 24, 28))
    draw = ImageDraw.Draw(sheet)

    y = pad
    for (tile_a, tile_b, tw, th, header), rh in zip(loaded_pairs, row_heights):
        draw.rectangle((pad, y, sheet_w - pad, y + header_h - 2), fill=(36, 40, 48))
        draw.text((pad + 6, y + 7), header, fill=(240, 242, 245))
        x_left = pad + (sheet_w - pad * 2 - (tw * 2 + gap)) // 2
        sheet.paste(tile_a, (x_left, y + header_h))
        sheet.paste(tile_b, (x_left + tw + gap, y + header_h))
        y += rh

    tmp_path = out.with_name(out.stem + ".tmp" + out.suffix)
    try:
        fmt = "PNG" if out.suffix.lower() == ".png" else "JPEG"
        save_kw = {"quality": 92} if fmt == "JPEG" else {}
        sheet.save(tmp_path, format=fmt, **save_kw)
        os.replace(tmp_path, out)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    return {
        "schema": CUT_BOUNDARY_SHEET_SCHEMA,
        "sheet_path": str(out),
        "sheet_sha256": sha256_file(out),
        "sheet_size": [sheet_w, sheet_h],
        "source_size": list(first_size) if first_size else None,
        "tile_size": rows_meta[0]["tile_size"],
        "aspect_ratio": rows_meta[0]["aspect_ratio"],
        "max_tile_edge": max_tile_edge,
        "pairs": rows_meta,
    }


def _load_story_module(project_path: Path) -> Any:
    story_py = project_path / "story.py"
    if not story_py.is_file():
        raise ValueError(f"Missing story.py in script project: {project_path}")
    spec = importlib.util.spec_from_file_location("studio_preflight_story", story_py)
    if spec is None or spec.loader is None:
        raise ValueError(f"Cannot load story module from {story_py}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def render(
    d: Path | str,
    output: Path | str,
    quality: str = "preview",
    budget: int = 12,
    *,
    story_loader: Callable[[Path], Any] | None = None,
) -> dict[str, Any]:
    """Render sampled diagnostic stills and cut-boundary continuity sheets via run_managed."""
    import settings
    from blender_runtime import run_managed
    from cinematic_engine import config

    proj = Path(d).resolve()
    out = Path(output).resolve()
    if out.exists() or out.is_relative_to(proj) or quality not in ("preview", "final") or type(budget) is not int or not 3 <= budget <= 120:
        raise ValueError("Choose unused output outside the project and valid still settings")
    exe = settings.blender_exe(required=False)
    if not exe:
        raise ValueError("Blender unavailable; no stills rendered")

    with workflow.lock(proj):
        mode = workflow.mode(proj)
        workflow.validate(proj)
        if mode == "reference":
            from reference_engine.runtime import load_clip
            from reference_engine.render import signature

            fps, segments, frames_of, build = load_clip(proj)
            ids = [b["shot_id"] for b in read_json_strict(proj / "reference_plan.json")["beats"]]
            base_samples = 16 if quality == "preview" else 64
        else:
            loader = story_loader or _load_story_module
            story = loader(proj)
            fps, segments, frames_of, build = story.FPS, story.SEGMENTS, story.frames_of, story.build
            ids = list(range(len(segments)))
            base_samples = 8 if quality == "preview" else 24
            signature = workflow.script_signature

        initial = signature(proj)
        identity = cache.renderer_identity(exe)
        res = config.production_resolution(config.load(proj / "cinematic.json"), quality)
        if len(segments) * budget > 2400:
            raise ValueError("Reduce still budget or partition production (2400 frame maximum)")

        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".still-preflight-", dir=out.parent) as tmp:
            work = Path(tmp) / "result"
            work.mkdir()
            rows = []
            cut_pairs: list[dict[str, Any]] = []
            prev_last: tuple[str, int, Path] | None = None
            for i, (_, t0, t1, *_) in enumerate(segments):
                a, z = frames_of(t0, t1)
                data = build(i).bake(fps)
                if len(data["frames"]) != z - a:
                    raise ValueError("Preflight bake clock mismatch")
                data["cinematic"] = config.load(proj / "cinematic.json", ids[i])
                sample = sample_frames(data, budget)
                sd = work / f"segment_{i:04d}"
                sd.mkdir()
                bake = sd / "bake.json"
                if any({"starter", "atelier_avatar"} & set(row) for row in data.get("articulated", {}).values()):
                    extensions.attrs("atelier", "prepare_portraits")(data, bake)
                else:
                    from character_engine.facial_animation import prepare_native

                    prepare_native(data, bake)
                    data.pop("atelier_portraits", None)
                write_json_atomic(bake, data)
                frames = sd / "frames"
                frames.mkdir()
                indices = [x["frame"] for x in sample["frames"]]
                args = [
                    str(bake),
                    str(frames),
                    "--res",
                    res,
                    "--samples",
                    str(base_samples),
                    "--quality",
                    quality,
                    "--still-frames",
                    ",".join(map(str, indices)),
                ]
                if mode != "reference":
                    args += ["--blur", "0"]
                run_managed(
                    ROOT / "roblox_adapter" / "render" / "blender_render.py",
                    args,
                    project_dir=proj,
                    job_id=f"still_preflight_seg_{i:04d}",
                    executable=exe,
                    cwd=ROOT,
                    log_path=sd / "render.log",
                )
                rp = sd / "cinematic_render_report.json"
                r = read_json_strict(rp)
                size = list(map(int, res.split("x")))
                job = config.plan(data["cinematic"], quality, base_samples, 0.5 if mode == "reference" else 0.0)
                if (
                    r.get("still_frames") != indices
                    or r.get("resolution") != size
                    or r.get("fps") != fps
                    or r.get("quality") != quality
                    or r.get("backend") != job["backend"]
                    or r.get("samples") != job["samples"]
                    or r.get("profile") != data["cinematic"]["profile"]
                    or r.get("image_dependencies", {}).get("missing") != []
                ):
                    raise ValueError("Incomplete or inconsistent still renderer evidence")
                extensions.verify_rig_evidence(data, r)
                from director_engine.creative.requirements import verify_render

                verify_render(data, r)
                expected = {f"{j + 1:04d}.png" for j in indices}
                if {p.name for p in frames.iterdir()} != expected:
                    raise ValueError("Still frame set differs from requested frames")
                cols = min(4, len(indices))
                tile_w, tile_h = compute_tile_size(size[0], size[1], max_tile_edge=320)
                sheet = Image.new(
                    "RGB",
                    (cols * tile_w, ((len(indices) + cols - 1) // cols) * (tile_h + 24)),
                    (25, 25, 25),
                )
                draw = ImageDraw.Draw(sheet)
                for k, (j, row) in enumerate(zip(indices, sample["frames"])):
                    f = frames / f"{j + 1:04d}.png"
                    with Image.open(f) as im:
                        if im.size != tuple(size):
                            raise ValueError("Wrong still resolution")
                        thumb = ImageOps.contain(im.convert("RGB"), (tile_w, tile_h))
                        x = (k % cols) * tile_w
                        y = (k // cols) * (tile_h + 24)
                        sheet.paste(thumb, (x + (tile_w - thumb.width) // 2, y))
                        draw.text((x + 4, y + tile_h + 3), f"Frame {a + j}", fill="white")
                    row.update(global_frame=a + j, path=f.relative_to(work).as_posix(), sha256=sha256_file(f))
                sheet.save(sd / "contact_sheet.jpg", quality=92)
                # Collect cross-segment and intra-segment cut boundaries for continuity sheet
                if prev_last is not None and indices:
                    prev_seg_id, prev_f, prev_img = prev_last
                    cut_pairs.append(
                        {
                            "cut_id": f"{prev_seg_id}->{ids[i]}",
                            "frame_a": prev_f,
                            "frame_b": a + indices[0],
                            "image_a": prev_img,
                            "image_b": frames / f"{indices[0] + 1:04d}.png",
                            "transition": "cut",
                            "state_delta_status": "unchecked",
                        }
                    )
                frame_list = data["frames"]
                idx_set = set(indices)
                for local_j in range(1, len(frame_list)):
                    if frame_list[local_j].get("cut", 0) != frame_list[local_j - 1].get("cut", 0):
                        if (local_j - 1) in idx_set and local_j in idx_set:
                            cut_pairs.append(
                                {
                                    "cut_id": f"{ids[i]}_c{local_j}",
                                    "frame_a": a + local_j - 1,
                                    "frame_b": a + local_j,
                                    "image_a": frames / f"{local_j:04d}.png",
                                    "image_b": frames / f"{local_j + 1:04d}.png",
                                    "transition": "cut",
                                    "state_delta_status": "unchecked",
                                }
                            )
                if indices:
                    prev_last = (str(ids[i]), a + indices[-1], frames / f"{indices[-1] + 1:04d}.png")
                rows.append(
                    {
                        "segment": ids[i],
                        **sample,
                        "bake_sha256": sha256_file(bake),
                        "renderer_report_sha256": sha256_file(rp),
                        "sheet": (sd / "contact_sheet.jpg").relative_to(work).as_posix(),
                        "sheet_sha256": sha256_file(sd / "contact_sheet.jpg"),
                        "tile_size": [tile_w, tile_h],
                    }
                )
            boundary_sheet_meta = None
            if cut_pairs:
                boundary_sheet_meta = render_cut_boundary_sheet(
                    cut_pairs, work / "cut_boundary_sheet.jpg", max_tile_edge=480, fps=fps
                )
                boundary_sheet_meta["sheet_path"] = "cut_boundary_sheet.jpg"
            if signature(proj) != initial or cache.renderer_identity(exe) != identity:
                raise ValueError("Production inputs changed during still rendering")
            report = {
                "schema": "native-still-preflight/v1",
                "quality": quality,
                "fps": fps,
                "resolution": res,
                "source_signature": initial,
                "renderer": identity,
                "segments": rows,
                **({"cut_boundary_sheet": boundary_sheet_meta} if boundary_sheet_meta else {}),
                "requires_review": True,
                "limits": "Sampled stills are pre-post-processing native imagery; no motion or final visual acceptance.",
            }
            write_json_atomic(work / "report.json", report)
            if out.exists():
                raise ValueError("Still output appeared during render")
            work.rename(out)
    return report
