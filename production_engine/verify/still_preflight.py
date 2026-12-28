"""Render representative native frames into separate, evidence-bound inspection artifacts."""

from __future__ import annotations

from studio_core import extensions
import importlib.util
import tempfile
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw, ImageOps

from studio_core.io import read_json_strict, sha256_file, studio_root, write_json_atomic
from .. import cache, workflow

ROOT = studio_root()
B = ROOT / "bounce"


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
    """Render sampled diagnostic stills using blender_runtime.run_managed and atomic bake.json."""
    import settings
    from blender_runtime import run_managed
    from cinematic_engine import config
    from cinematic_engine.preflight import sample_frames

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
                thumbw = 150
                thumbh = max(1, round(thumbw * size[1] / size[0]))
                sheet = Image.new("RGB", (cols * thumbw, ((len(indices) + cols - 1) // cols) * (thumbh + 24)), (25, 25, 25))
                draw = ImageDraw.Draw(sheet)
                for k, (j, row) in enumerate(zip(indices, sample["frames"])):
                    f = frames / f"{j + 1:04d}.png"
                    with Image.open(f) as im:
                        if im.size != tuple(size):
                            raise ValueError("Wrong still resolution")
                        thumb = ImageOps.contain(im.convert("RGB"), (thumbw, thumbh))
                        x = (k % cols) * thumbw
                        y = (k // cols) * (thumbh + 24)
                        sheet.paste(thumb, (x, y))
                        draw.text((x + 4, y + thumbh + 3), f"Frame {a + j}", fill="white")
                    row.update(global_frame=a + j, path=f.relative_to(work).as_posix(), sha256=sha256_file(f))
                sheet.save(sd / "contact_sheet.jpg", quality=92)
                rows.append(
                    {
                        "segment": ids[i],
                        **sample,
                        "bake_sha256": sha256_file(bake),
                        "renderer_report_sha256": sha256_file(rp),
                        "sheet": (sd / "contact_sheet.jpg").relative_to(work).as_posix(),
                        "sheet_sha256": sha256_file(sd / "contact_sheet.jpg"),
                    }
                )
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
                "requires_review": True,
                "limits": "Sampled stills are pre-post-processing native imagery; no motion or final visual acceptance.",
            }
            write_json_atomic(work / "report.json", report)
            if out.exists():
                raise ValueError("Still output appeared during render")
            work.rename(out)
    return report
