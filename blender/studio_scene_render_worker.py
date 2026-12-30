"""Headless Blender Cycles / EEVEE Next shot render worker with atomic PNG/EXR writes and per-frame resume.

Invoked strictly via blender_runtime.run_managed():
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_scene_render_worker.py -- <job.json> <receipt.json>
"""

from __future__ import annotations

import hashlib
import os
import resource
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio_core.io import EGLUnavailableError, read_json_strict, sha256_file, write_json_atomic
from look_engine.color import apply_color_management
from studio_core.types import need
from studio_core.shot_style import check_block, held_frame
from look_engine.shot_style import apply_to_scene

SCENE_RENDER_RECEIPT_SCHEMA = "scene-render-receipt/v1"
DIAG_CAMERA_PREFIX = "CAM_DIAG_"


def frame_seed(shot_seed: int, global_frame: int) -> int:
    """Deterministic per-frame seed matching sequence_runner: uint31 from SHA-256(shot_seed:global_frame)."""
    digest = hashlib.sha256(f"{int(shot_seed)}:{int(global_frame)}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def _atomic_frame_path(out_dir: Path, pattern: str, frame: int) -> tuple[Path, Path]:
    final = out_dir / (pattern % frame)
    tmp = final.with_name(final.stem + ".tmp" + final.suffix)
    return tmp, final


def _fsync_and_replace(tmp_path: Path, final_path: Path) -> None:
    with open(tmp_path, "rb") as fh:
        os.fsync(fh.fileno())
    os.replace(tmp_path, final_path)


def query_engine_enums(bpy_mod: Any) -> list[str]:
    """Engine identifiers read directly from the running binary's RNA (never a hard-coded list)."""
    prop = bpy_mod.types.RenderSettings.bl_rna.properties["engine"]
    return [item.identifier for item in prop.enum_items]


def _set_eevee_engine(bpy_mod: Any, scene: Any) -> str:
    """Select the EEVEE enum this binary actually offers and return ``scene.render.engine`` read back."""
    available = query_engine_enums(bpy_mod)
    candidates = [e for e in available if e.startswith("BLENDER_EEVEE")]
    ver = tuple(getattr(bpy_mod.app, "version", (5, 0, 0)))
    pref = ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") if ver >= (5, 0, 0) else ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")
    ordered = [e for e in pref if e in candidates] + [e for e in candidates if e not in pref]
    last_exc: Exception | None = None
    for cand in ordered:
        try:
            scene.render.engine = cand
            return str(scene.render.engine)
        except (TypeError, ValueError) as exc:
            last_exc = exc
    raise RuntimeError(f"No compatible EEVEE render engine enum found (available={available}): {last_exc}")


def _apply_resource_settings(scene: Any, job: dict[str, Any], engine: str) -> None:
    """OOM-ladder rungs and chunk bit depth. Applied after the defaults so they win."""
    if job.get("color_depth"):
        scene.render.image_settings.color_mode = "RGB"
        scene.render.image_settings.color_depth = str(job["color_depth"])
    if "persistent_data" in job:
        scene.render.use_persistent_data = bool(job["persistent_data"])
    if engine != "CYCLES":
        return
    if job.get("tile_size"):
        scene.cycles.use_auto_tile = True
        scene.cycles.tile_size = int(job["tile_size"])
    if job.get("texture_limit"):
        scene.render.use_simplify = True
        scene.cycles.texture_limit_render = str(job["texture_limit"])


def _require_baked_sims(scene: Any) -> None:
    """A live solver depends on evaluation history, so a resumed chunk would not match its neighbours."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:
        sys.path.append(here)
    from studio_sim_bake_worker import find_sims

    live = [s["node"] for s in find_sims(scene) if not s["baked"]]
    need(not live, f"ERR_UNBAKED_SIM: live solvers at render time: {live}")


def _update_resume_file(resume_path: Path, frame: int, final_path: Path, frame_sha: str, size_bytes: int) -> None:
    doc = read_json_strict(resume_path) if resume_path.is_file() else {"schema": "bundle-resume/v1", "frames": {}}
    frames_map = dict(doc.get("frames") or {})
    frames_map[str(frame)] = {
        "state": "done",
        "file": final_path.name,
        "sha256": frame_sha,
        "bytes": size_bytes,
    }
    doc["frames"] = frames_map
    write_json_atomic(resume_path, doc, sort_keys=True)


def render_job_with_bpy(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Open pinned .blend, enforce engine/device/OCIO color, render frames atomically, emit receipt."""
    from blender_runtime import CYCLES_DEVICE_ORDER, require_version

    require_version(bpy_mod.app.version)
    t0 = time.monotonic()
    warnings: list[str] = []
    blend_path = Path(job["blend_path"]).resolve(strict=True)
    need(sha256_file(blend_path) == job["blend_sha256"], f"Scene .blend digest mismatch: {blend_path}")

    bpy_mod.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
    scene = bpy_mod.context.scene

    requested_engine = str(job.get("engine", "BLENDER_EEVEE_NEXT")).upper()
    if requested_engine in ("EEVEE", "EEVEE_NEXT", "BLENDER_EEVEE_NEXT"):
        actual_engine = _set_eevee_engine(bpy_mod, scene)  # read back from scene.render.engine
        actual_device = "GPU_EGL"
        # Verify EGL context explicitly; never silently fall back to Cycles.
        try:
            import gpu

            if hasattr(gpu, "init"):
                gpu.init()
            off = gpu.types.GPUOffScreen(16, 16)
            off.free()
        except Exception as exc:
            raise EGLUnavailableError(
                f"Headless EGL context unavailable for EEVEE Next: {exc}",
                details={"engine": actual_engine},
            ) from exc
    elif requested_engine == "CYCLES":
        scene.render.engine = "CYCLES"
        actual_engine = str(scene.render.engine)
        pref = list(job.get("device_preference") or CYCLES_DEVICE_ORDER)
        allow_cpu = bool(job.get("allow_cpu_fallback", False))
        selected = None
        prefs = bpy_mod.context.preferences.addons.get("cycles")
        if prefs:
            cp = prefs.preferences
            for kind in pref:
                if kind == "CPU":
                    continue
                try:
                    cp.compute_device_type = kind
                    if hasattr(cp, "refresh_devices"):
                        cp.refresh_devices()
                    cp.get_devices()
                    if any(d.type == kind for d in cp.devices):
                        for d in cp.devices:
                            d.use = d.type == kind
                        selected = kind
                        scene.cycles.device = "GPU"
                        break
                except Exception:
                    continue
        if selected is None:
            if "CPU" not in pref or (pref[0] != "CPU" and not allow_cpu):
                raise RuntimeError(f"No preferred Cycles GPU device available: {pref}")
            selected = "CPU"
            scene.cycles.device = "CPU"
        actual_device = selected
        if selected != "CPU" and hasattr(scene.render, "use_persistent_data"):
            scene.render.use_persistent_data = True
        scene.cycles.samples = int(job.get("samples", 32))
        denoiser = str(job.get("denoiser", "NONE")).upper()
        scene.cycles.use_denoising = denoiser != "NONE"
        if denoiser in ("OIDN", "OPTIX"):
            if denoiser == "OPTIX" and os.name == "posix" and not os.path.exists("/usr/share/nvidia/nvoptix.bin"):
                warnings.append(
                    "OPTIX denoiser unavailable (/usr/share/nvidia/nvoptix.bin missing); falling back to OPENIMAGEDENOISE."
                )
                denoiser = "OIDN"
            has_oidn = True
            if denoiser == "OIDN":
                try:
                    import _cycles

                    has_oidn = bool(getattr(_cycles, "with_openimagedenoise", True))
                except ImportError:
                    has_oidn = True
            if denoiser == "OIDN" and not has_oidn:
                scene.cycles.use_denoising = False
                warnings.append("OpenImageDenoise unavailable in this Blender build; denoising disabled.")
            else:
                try:
                    scene.cycles.denoiser = "OPENIMAGEDENOISE" if denoiser == "OIDN" else "OPTIX"
                    if denoiser == "OIDN" and hasattr(scene.cycles, "denoising_use_gpu"):
                        scene.cycles.denoising_use_gpu = selected != "CPU"
                except (TypeError, ValueError) as exc:
                    scene.cycles.use_denoising = False
                    warnings.append(f"Cycles denoiser {denoiser} unavailable; denoising disabled: {exc}")
    else:
        raise ValueError(f"Unsupported engine: {requested_engine!r}")

    if actual_engine.startswith("BLENDER_EEVEE") and hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(job.get("samples", 16))

    color = job.get("color") or {}
    view = str(color.get("view_transform") or "AgX")
    apply_color_management(
        scene,
        view_transform=view,
        look=str(color.get("look") or "None"),
        exposure=float(color.get("exposure", 0.0)),
        allow_standard_2d=view == "Standard",
    )

    fmt = job.get("format") or {}
    if "width" in fmt and "height" in fmt:
        scene.render.resolution_x = int(fmt["width"])
        scene.render.resolution_y = int(fmt["height"])
        scene.render.resolution_percentage = 100

    cam_id = job.get("camera_id")
    if cam_id:
        cam_obj = bpy_mod.data.objects.get(cam_id)
        need(cam_obj is not None, f"Requested camera not found in scene: {cam_id!r}")
        scene.camera = cam_obj
    active_cam = getattr(scene, "camera", None)
    if (
        active_cam is not None
        and active_cam.name.startswith(DIAG_CAMERA_PREFIX)
        and not job.get("allow_diagnostic_camera", False)
        and (job.get("tier") == "production_native" or job.get("master_export", False))
    ):
        raise ValueError(f"Diagnostic camera {active_cam.name!r} forbidden for master export")

    style = job.get("style")
    applied = apply_to_scene(bpy_mod, scene, check_block(style)) if style else None
    step = applied["exposure_step"] if applied else 1

    output_format = str(job.get("output_format") or "PNG").upper()
    aov_info = None
    if output_format == "OPEN_EXR_MULTILAYER":
        exr_depth = str(job.get("exr_depth") or "16")
        exr_codec = str(job.get("exr_codec") or "ZIP")
        if job.get("enable_aovs", True):
            from vfx_engine.compositor import enable_aov_passes

            aov_info = enable_aov_passes(scene, exr_profile={"color_depth": exr_depth, "codec": exr_codec})
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "MULTI_LAYER_IMAGE"
        scene.render.image_settings.file_format = "OPEN_EXR_MULTILAYER"
        scene.render.image_settings.color_depth = exr_depth
        scene.render.image_settings.exr_codec = exr_codec
        scene.render.use_file_extension = False
        default_pattern = "frame_%04d.exr"
    elif output_format == "PNG":
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        default_pattern = "frame_%06d.png"
    else:
        raise ValueError(f"Unsupported output_format: {output_format!r}")
    _apply_resource_settings(scene, job, actual_engine)
    if job.get("require_baked_sims"):
        _require_baked_sims(scene)

    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(job.get("file_pattern") or default_pattern)
    start, end = job["frames"]
    # Canonical episode frame f in [start, end) maps to scene frame b = f + K inside the .blend only;
    # output names, resume keys, and seeds always use the canonical frame f.
    frame_offset = int(job.get("frame_offset") or 0)
    need(frame_offset >= 0, "frame_offset must be >= 0")
    true_freeze = bool(job.get("true_freeze", False))
    shot_seed = job.get("shot_seed")
    # The hold's seed comes from the shot's first frame, not this job's, or each chunk would differ.
    freeze_seed_frame = int(job.get("freeze_seed_frame", start))
    preroll_frames = int(job.get("preroll_frames") or 0)
    resume_path = Path(job["resume_path"]).resolve() if job.get("resume_path") else None
    skip_frames = {int(f) for f in job.get("skip_frames", ())}

    # Optional preroll evaluation (discarded) to warm TAA/motion-blur/sim state for split shots
    if preroll_frames > 0:
        for pf in range(max(0, start - preroll_frames), start):
            scene.frame_set(frame_offset + held_frame(pf, style["hold_anchor"] if style else pf, step))

    frames_written: list[str] = []
    sha256_manifest: dict[str, str] = {}
    for frame in range(start, end):
        if frame in skip_frames:
            continue
        tmp_path, final_path = _atomic_frame_path(out_dir, pattern, frame)
        scene.frame_set(frame_offset + held_frame(frame, style["hold_anchor"] if style else frame, step))
        if shot_seed is not None and actual_engine == "CYCLES":
            # true_freeze: one static seed for the whole hold so render noise cannot fake motion
            scene.cycles.seed = frame_seed(int(shot_seed), int(freeze_seed_frame if true_freeze else frame))
        scene.render.filepath = str(tmp_path)
        try:
            bpy_mod.ops.render.render(write_still=True)
            need(tmp_path.is_file(), f"Render worker did not emit frame {frame}")
            _fsync_and_replace(tmp_path, final_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        fsha = sha256_file(final_path)
        fbytes = final_path.stat().st_size
        if resume_path is not None:
            _update_resume_file(resume_path, int(frame), final_path, fsha, fbytes)
        frames_written.append(final_path.name)
        sha256_manifest[final_path.name] = fsha

    peak_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    return {
        "schema": SCENE_RENDER_RECEIPT_SCHEMA,
        "actual_engine": actual_engine,
        "available_engines": query_engine_enums(bpy_mod),
        "frame_offset": frame_offset,
        "true_freeze": true_freeze,
        "actual_device": actual_device,
        "view_transform": scene.view_settings.view_transform,
        "output_format": output_format,
        **({"aov_passes": aov_info} if aov_info is not None else {}),
        "style": applied,
        "frames_written": frames_written,
        "sha256_manifest": sha256_manifest,
        "peak_rss_bytes": peak_rss,
        "elapsed_s": round(time.monotonic() - t0, 4),
        "warnings": warnings,
    }


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    if "--" not in raw:
        raise SystemExit("Usage: studio_scene_render_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    need(job.get("schema") == "scene-render-job/v1", f"Unsupported render job schema: {job.get('schema')!r}")
    import bpy

    receipt = render_job_with_bpy(bpy, job)
    write_json_atomic(receipt_path, receipt, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
