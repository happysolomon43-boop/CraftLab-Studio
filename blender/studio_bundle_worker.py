"""Headless Blender worker for ShotRenderBundle relative-path packaging, path audits, and AgX sRGB EXR conversion.

Invoked strictly via ``blender_runtime.run_managed()``:
    blender --background --factory-startup --disable-autoexec --python-exit-code 1 \
        --python blender/studio_bundle_worker.py -- <job.json> <receipt.json>

Modes:
  - ``relativize_and_audit``: opens ``blend_path``, optionally runs ``bpy.ops.file.make_paths_relative()``,
    saves ``out_blend`` (when requested), walks ``bpy.data.{images,libraries,cache_files,volumes,sounds,movieclips}``,
    and fails closed on any non-packed absolute or ``..``-escaping path.
  - ``exr_to_srgb_png``: converts a list of linear EXR files through Blender's AgX + sRGB view transform
    into 8-bit sRGB PNG frames for Rec.709 H.264 MP4 encoding.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from look_engine.color import apply_color_management
from studio_core.io import PathSafetyError, read_json_strict, sha256_file, write_json_atomic
from studio_core.types import need

_COLLECTION_ATTRS = ("images", "libraries", "cache_files", "volumes", "sounds", "movieclips")


def _is_packed(datablock: Any) -> bool:
    if getattr(datablock, "packed_file", None) is not None:
        return True
    packed_files = getattr(datablock, "packed_files", None)
    if packed_files and len(packed_files) > 0:
        return True
    return False


def _is_relative_safe(raw_path: str, blend_dir: Path, bundle_root: Path) -> tuple[bool, str]:
    if not raw_path or not raw_path.strip():
        return True, "empty"
    if "\x00" in raw_path:
        return False, "nul_byte"
    if raw_path.startswith("//"):
        rel = raw_path[2:].replace("\\", "/")
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if ".." in parts:
            return False, "escaping_dotdot"
        resolved = (blend_dir / rel).resolve()
        if not resolved.is_relative_to(bundle_root):
            return False, "escapes_bundle_root"
        return True, "ok_relative"
    # Non '//' path: check if absolute or escaping
    p = Path(raw_path)
    if p.is_absolute() or raw_path.startswith("/") or (len(raw_path) >= 2 and raw_path[1] == ":"):
        return False, "absolute_path"
    parts = [pt for pt in raw_path.replace("\\", "/").split("/") if pt not in ("", ".")]
    if ".." in parts:
        return False, "escaping_dotdot"
    resolved = (blend_dir / raw_path).resolve()
    if not resolved.is_relative_to(bundle_root):
        return False, "escapes_bundle_root"
    return True, "ok_relative"


def audit_datablock_paths(bpy_mod: Any, blend_path: Path, bundle_root: Path) -> dict[str, Any]:
    """Walk images, libraries, cache_files, volumes, sounds, and movieclips; report violations."""
    blend_dir = blend_path.resolve().parent
    b_root = bundle_root.resolve()
    violations: list[dict[str, str]] = []
    checked: list[dict[str, str]] = []
    for attr in _COLLECTION_ATTRS:
        coll = getattr(bpy_mod.data, attr, ())
        for db in coll:
            raw = str(getattr(db, "filepath", "") or "")
            if not raw:
                continue
            if _is_packed(db):
                checked.append({"collection": attr, "name": db.name, "filepath": raw, "status": "packed"})
                continue
            # Generated images / blank internal datablocks carry no external file
            if attr == "images" and getattr(db, "source", "") == "GENERATED":
                continue
            ok, reason = _is_relative_safe(raw, blend_dir, b_root)
            checked.append({"collection": attr, "name": db.name, "filepath": raw, "status": "ok" if ok else reason})
            if not ok:
                violations.append({"collection": attr, "name": db.name, "filepath": raw, "reason": reason})
    return {
        "checked_count": len(checked),
        "checked": checked,
        "violations": violations,
        "ok": len(violations) == 0,
    }


def _run_relativize_and_audit(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    blend_path = Path(job["blend_path"]).resolve(strict=True)
    bundle_root = Path(job["bundle_root"]).resolve()
    out_blend = Path(job["out_blend"]).resolve() if job.get("out_blend") else None
    make_relative = bool(job.get("make_relative", True))
    bpy_mod.ops.wm.open_mainfile(filepath=str(blend_path), load_ui=False, use_scripts=False)
    if make_relative:
        # First save into target path if copying, then make paths relative to target bundle dir.
        if out_blend is not None and out_blend != blend_path:
            out_blend.parent.mkdir(parents=True, exist_ok=True)
            bpy_mod.ops.wm.save_as_mainfile(filepath=str(out_blend), compress=False, relative_remap=True)
            bpy_mod.ops.wm.open_mainfile(filepath=str(out_blend), load_ui=False, use_scripts=False)
            blend_path = out_blend
        try:
            bpy_mod.ops.file.make_paths_relative()
        except RuntimeError:
            pass
        if out_blend is not None:
            tmp = out_blend.with_name(out_blend.stem + ".tmp" + out_blend.suffix)
            try:
                bpy_mod.ops.wm.save_as_mainfile(filepath=str(tmp), compress=False, relative_remap=True)
                os.replace(tmp, out_blend)
            finally:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)
            blend_path = out_blend
    audit = audit_datablock_paths(bpy_mod, blend_path, bundle_root)
    if not audit["ok"]:
        raise PathSafetyError(
            f"Bundle path audit failed with {len(audit['violations'])} violation(s): {audit['violations']}",
            details=audit,
        )
    return {
        "schema": "bundle-path-audit/v1",
        "blend_path": str(blend_path),
        "blend_sha256": sha256_file(blend_path),
        "blender_version": bpy_mod.app.version_string,
        "audit": audit,
    }


def _run_exr_to_srgb_png(bpy_mod: Any, job: dict[str, Any]) -> dict[str, Any]:
    """Convert linear EXR images through AgX + sRGB view transform to 8-bit PNGs."""
    exr_files = [Path(p).resolve(strict=True) for p in job["exr_files"]]
    out_dir = Path(job["out_dir"]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    look = str(job.get("look") or "None")
    exposure = float(job.get("exposure", 0.0))
    view_transform = str(job.get("view_transform") or "AgX")

    scene = bpy_mod.context.scene
    apply_color_management(
        scene,
        view_transform=view_transform,
        look=look,
        exposure=exposure,
        allow_standard_2d=(view_transform == "Standard"),
    )
    scene.display_settings.display_device = "sRGB"
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"

    written: list[dict[str, str]] = []
    for idx, exr_path in enumerate(exr_files):
        img = bpy_mod.data.images.load(str(exr_path), check_existing=False)
        try:
            img.colorspace_settings.name = "Linear Rec.709" if "Linear Rec.709" in [
                e.identifier for e in img.colorspace_settings.bl_rna.properties["name"].enum_items
            ] else "Non-Color"
        except Exception:
            pass
        dst = out_dir / f"frame_{idx:06d}.png"
        tmp = dst.with_name(dst.stem + ".tmp.png")
        try:
            img.save_render(filepath=str(tmp), scene=scene)
            os.replace(tmp, dst)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
            bpy_mod.data.images.remove(img)
        written.append({"src": str(exr_path), "dst": str(dst), "sha256": sha256_file(dst)})
    return {
        "schema": "exr-to-srgb-receipt/v1",
        "view_transform": scene.view_settings.view_transform,
        "look": scene.view_settings.look,
        "exposure": float(scene.view_settings.exposure),
        "count": len(written),
        "frames": written,
    }


def main(argv: list[str] | None = None) -> int:
    raw = sys.argv if argv is None else argv
    if "--" not in raw:
        raise SystemExit("Usage: studio_bundle_worker.py -- <job.json> <receipt.json>")
    job_path, receipt_path = raw[raw.index("--") + 1 : raw.index("--") + 3]
    job = read_json_strict(job_path)
    mode = job.get("mode", "relativize_and_audit")
    import bpy

    if mode == "relativize_and_audit":
        receipt = _run_relativize_and_audit(bpy, job)
    elif mode == "exr_to_srgb_png":
        receipt = _run_exr_to_srgb_png(bpy, job)
    else:
        raise ValueError(f"Unsupported studio_bundle_worker mode: {mode!r}")
    write_json_atomic(receipt_path, receipt, sort_keys=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
