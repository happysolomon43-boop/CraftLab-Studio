"""Headless Blender Cycles / EEVEE Next shot render worker with atomic PNG writes.

Invoked strictly via blender_runtime.run_managed():
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_scene_render_worker.py -- <job.json> <receipt.json>
"""

from __future__ import annotations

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


def _atomic_frame_path(out_dir: Path, pattern: str, frame: int) -> tuple[Path, Path]:
    final = out_dir / (pattern % frame)
    tmp = final.with_name(final.stem + ".tmp" + final.suffix)
    return tmp, final


def _set_eevee_engine(bpy_mod: Any, scene: Any) -> None:
    ver = tuple(getattr(bpy_mod.app, "version", (5, 0, 0)))
    candidates = ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT") if ver >= (5, 0, 0) else ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")
    last_exc: Exception | None = None
    for cand in candidates:
        try:
            scene.render.engine = cand
            return
        except (TypeError, ValueError) as exc:
            last_exc = exc
    raise RuntimeError(f"No compatible EEVEE render engine enum found ({candidates}): {last_exc}")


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
        actual_engine = "BLENDER_EEVEE_NEXT"
        _set_eevee_engine(bpy_mod, scene)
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
        actual_engine = "CYCLES"
        scene.render.engine = actual_engine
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
        scene.cycles.samples = int(job.get("samples", 32))
        denoiser = str(job.get("denoiser", "NONE")).upper()
        scene.cycles.use_denoising = denoiser != "NONE"
        if denoiser in ("OIDN", "OPTIX"):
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
                except (TypeError, ValueError) as exc:
                    scene.cycles.use_denoising = False
                    warnings.append(f"Cycles denoiser {denoiser} unavailable; denoising disabled: {exc}")
    else:
        raise ValueError(f"Unsupported engine: {requested_engine!r}")

    if actual_engine == "BLENDER_EEVEE_NEXT" and hasattr(scene, "eevee"):
        scene.eevee.taa_render_samples = int(job.get("samples", 16))

    color = job.get("color") or {}
    view = str(color.get("view_transform") or "AgX")
    apply_color_management(scene, view_transform=view, look=str(color.get("look") or "None"),
                           exposure=float(color.get("exposure", 0.0)), allow_standard_2d=view == "Standard")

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

    style = job.get("style")
    applied = apply_to_scene(bpy_mod, scene, check_block(style)) if style else None
    step = applied["exposure_step"] if applied else 1

    scene.render.image_settings.file_format = "PNG"
    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = str(job.get("file_pattern") or "frame_%06d.png")
    start, end = job["frames"]
    frames_written: list[str] = []
    sha256_manifest: dict[str, str] = {}
    for frame in range(start, end):
        tmp_path, final_path = _atomic_frame_path(out_dir, pattern, frame)
        scene.frame_set(held_frame(frame, style["hold_anchor"] if style else frame, step))
        scene.render.filepath = str(tmp_path)
        try:
            bpy_mod.ops.render.render(write_still=True)
            need(tmp_path.is_file(), f"Render worker did not emit frame {frame}")
            os.replace(tmp_path, final_path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        frames_written.append(final_path.name)
        sha256_manifest[final_path.name] = sha256_file(final_path)

    peak_rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) * 1024
    return {
        "schema": SCENE_RENDER_RECEIPT_SCHEMA,
        "actual_engine": actual_engine,
        "actual_device": actual_device,
        "view_transform": scene.view_settings.view_transform,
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
