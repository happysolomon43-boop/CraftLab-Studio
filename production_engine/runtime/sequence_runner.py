"""Crash-resumable, relocatable ``ShotRenderBundle`` packaging, execution, EXR->Rec.709 encode, and ``RemoteGPUTransport``.

Layer 2-3 module: imports stdlib and ``studio_core`` (plus ``blender_runtime`` / ``project_state``) only.
Zero upward imports of ``cinematic_engine``, ``director_engine``, ``vfx_engine``, ``audio_tools``,
``roblox_adapter``, or ``bounce``.
"""

from __future__ import annotations

import dataclasses
from fractions import Fraction
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
from typing import Any, Callable, Protocol, Sequence, runtime_checkable

import blender_runtime
from production_engine import project_state
from studio_core.io import (
    IntegrityError,
    PathSafetyError,
    ffprobe_json,
    read_json_strict,
    sha256_file,
    video_stream,
    write_json_atomic,
)
from studio_core.types import need, parse_fps

BUNDLE_MANIFEST_SCHEMA = "bundle-manifest/v1"
RESUME_SCHEMA = "bundle-resume/v1"
DIAG_CAMERA_PREFIX = "CAM_DIAG_"
EXR_MAGIC = b"\x76\x2f\x31\x01"

_CODE_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_WORKER = _CODE_ROOT / "blender" / "studio_bundle_worker.py"
RENDER_WORKER = _CODE_ROOT / "blender" / "studio_scene_render_worker.py"


# ---------------------------------------------------------------------------
# Determinism, Digest & Camera Hygiene Helpers
# ---------------------------------------------------------------------------


def frame_seed(shot_seed: int, global_frame: int) -> int:
    """Deterministic per-frame RNG seed derived from ``(shot_seed, global_frame)``."""
    digest = hashlib.sha256(f"{int(shot_seed)}:{int(global_frame)}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def _require_production_camera(camera_ref: str) -> str:
    need(isinstance(camera_ref, str) and bool(camera_ref.strip()), "camera_ref must be a non-empty string")
    if camera_ref.startswith(DIAG_CAMERA_PREFIX):
        raise ValueError(f"Diagnostic camera {camera_ref!r} ({DIAG_CAMERA_PREFIX}*) is forbidden for master ShotRenderBundle")
    return camera_ref


def _check_rel_path_safe(raw: str, label: str = "path") -> str:
    need(isinstance(raw, str) and bool(raw.strip()), f"{label} must be a non-empty relative path", exc=PathSafetyError)
    need("\x00" not in raw, f"{label} contains NUL byte", exc=PathSafetyError)
    norm = raw.replace("\\", "/")
    need(not norm.startswith("/") and not (len(norm) >= 2 and norm[1] == ":"), f"{label} must be relative: {raw!r}", exc=PathSafetyError)
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    need(".." not in parts, f"{label} must not escape with '..': {raw!r}", exc=PathSafetyError)
    return "/".join(parts)


def compute_blender_digest(blender_exe: Path | str | None = None) -> tuple[str, str]:
    """Return ``(blender_digest, blender_version_string)`` where digest = ``sha256(exe):version``."""
    exe = Path(blender_exe) if blender_exe else Path(blender_runtime.executable_identity(shutil.which("blender") or "")["executable"])
    ident = blender_runtime.executable_identity(exe)
    ver_str = ".".join(str(x) for x in ident["version"])
    exe_sha = sha256_file(ident["executable"])
    return f"{exe_sha}:{ver_str}", ver_str


ENGINE_SUBTREE_DIRS = (
    "studio_core",
    "studio_registry",
    "studio_pipeline",
    "production_engine",
    "director_engine",
    "reference_engine",
    "motion_engine",
    "audio_tools",
    "vfx_engine",
    "look_engine",
    "cinematic_engine",
    "rigging_engine",
    "physics_engine",
    "world_engine",
    "visual_asset_engine",
    "fabrication_engine",
    "character_engine",
    "blender",
)
ENGINE_SUBTREE_FILES = ("blender_runtime.py", "production_studio.py")


def compute_engine_subtree_sha256(root: Path | str | None = None) -> str:
    """Digest of every engine ``.py`` / ``.lock`` file (tests and caches excluded) for the Studio Lock.

    ``sha256`` over sorted ``"<relpath>\\0<file_sha256>\\n"`` lines so it is identical across clones,
    Colab sessions, and edition builds that carry the same engine code.
    """
    base = Path(root) if root is not None else _CODE_ROOT
    lines: list[str] = []
    for top in ENGINE_SUBTREE_DIRS:
        d = base / top
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            rel_parts = p.relative_to(base).parts
            if not p.is_file() or p.suffix not in (".py", ".lock"):
                continue
            if any(part in ("__pycache__", "tests") or part.startswith("test_") for part in rel_parts):
                continue
            lines.append(f"{p.relative_to(base).as_posix()}\0{sha256_file(p)}\n")
    for name in ENGINE_SUBTREE_FILES:
        p = base / name
        if p.is_file():
            lines.append(f"{name}\0{sha256_file(p)}\n")
    return hashlib.sha256("".join(sorted(lines)).encode("utf-8")).hexdigest()


def compute_input_manifest_sha256(canonical_inputs: dict[str, Any]) -> str:
    raw = json.dumps(canonical_inputs, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_idempotency_key(shot_id: str, frame_start: int, frame_end: int, input_manifest_sha256: str) -> str:
    return hashlib.sha256(f"{shot_id}:{frame_start}:{frame_end}:{input_manifest_sha256}".encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Pure-Python OpenEXR Header Validator
# ---------------------------------------------------------------------------


def parse_exr_header(path: Path | str) -> dict[str, Any]:
    """Parse OpenEXR magic, version, ``dataWindow``, and ``channels`` header attributes."""
    p = Path(path)
    data = p.read_bytes()
    need(len(data) >= 8 and data[:4] == EXR_MAGIC, f"Invalid OpenEXR magic bytes in {p}", exc=IntegrityError)
    version = struct.unpack_from("<I", data, 4)[0]
    pos = 8
    attrs: dict[str, Any] = {}
    channels: list[str] = []
    data_window: tuple[int, int, int, int] | None = None
    while pos < len(data):
        name_end = data.find(b"\x00", pos)
        need(name_end >= 0, f"Truncated EXR attribute name in {p}", exc=IntegrityError)
        if name_end == pos:
            pos += 1
            break
        attr_name = data[pos:name_end].decode("ascii", errors="replace")
        pos = name_end + 1
        type_end = data.find(b"\x00", pos)
        need(type_end >= 0, f"Truncated EXR attribute type in {p}", exc=IntegrityError)
        attr_type = data[pos:type_end].decode("ascii", errors="replace")
        pos = type_end + 1
        need(pos + 4 <= len(data), f"Truncated EXR attribute size in {p}", exc=IntegrityError)
        size = struct.unpack_from("<I", data, pos)[0]
        pos += 4
        need(pos + size <= len(data), f"Truncated EXR attribute payload in {p}", exc=IntegrityError)
        payload = data[pos : pos + size]
        pos += size
        if attr_name == "channels" and attr_type == "chlist":
            cpos = 0
            while cpos < len(payload):
                cend = payload.find(b"\x00", cpos)
                if cend <= cpos:
                    break
                channels.append(payload[cpos:cend].decode("ascii", errors="replace"))
                cpos = cend + 1 + 16
        elif attr_name == "dataWindow" and attr_type == "box2i" and size == 16:
            data_window = struct.unpack("<iiii", payload)
        attrs[attr_name] = {"type": attr_type, "size": size}

    need(data_window is not None, f"EXR missing dataWindow: {p}", exc=IntegrityError)
    x_min, y_min, x_max, y_max = data_window
    width = x_max - x_min + 1
    height = y_max - y_min + 1
    need(width > 0 and height > 0, f"Invalid EXR dimensions {width}x{height}: {p}", exc=IntegrityError)
    return {
        "version": version,
        "width": width,
        "height": height,
        "data_window": list(data_window),
        "channels": channels,
        "header_end": pos,
        "file_bytes": len(data),
    }


def validate_exr_frame(
    path: Path | str,
    *,
    expected_size: Sequence[int] | None = None,
    required_channels: Sequence[str] = (),
    check_finite: bool = False,
) -> dict[str, Any]:
    """Validate EXR header magic, resolution, required channels, and optional finite-pixel check."""
    p = Path(path)
    need(p.is_file() and p.stat().st_size > 0, f"EXR frame missing or empty: {p}", exc=IntegrityError)
    hdr = parse_exr_header(p)
    if expected_size is not None:
        ew, eh = int(expected_size[0]), int(expected_size[1])
        need(
            (hdr["width"], hdr["height"]) == (ew, eh),
            f"EXR resolution mismatch in {p}: got {hdr['width']}x{hdr['height']}, expected {ew}x{eh}",
            exc=IntegrityError,
        )
    missing_ch = [ch for ch in required_channels if ch not in hdr["channels"]]
    need(not missing_ch, f"EXR missing required channels {missing_ch} in {p}", exc=IntegrityError)
    if check_finite:
        # Optional pixel check using OpenCV if compiled with OpenEXR support
        try:
            import cv2
            import numpy as np

            os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR", "1")
            img = cv2.imread(str(p), cv2.IMREAD_UNCHANGED)
            if img is not None:
                need(bool(np.isfinite(img).all()), f"EXR contains NaN/Inf pixels: {p}", exc=IntegrityError)
        except ImportError:
            pass
    return hdr


# ---------------------------------------------------------------------------
# ShotRenderBundle Packaging & Relocation Verification
# ---------------------------------------------------------------------------


def package_shot_bundle(
    bundle_dir: Path | str,
    *,
    shot_id: str,
    source_blend: Path | str,
    frame_start: int,
    frame_end: int,
    fps: Any,
    resolution: Sequence[int],
    camera_ref: str,
    render_profile: dict[str, Any],
    caches: dict[str, Sequence[Path | str]] | None = None,
    vfx_graph_sha256: str | None = None,
    edl_slice: dict[str, Any] | None = None,
    shot_seed: int = 0,
    blender_exe: Path | str | None = None,
) -> dict[str, Any]:
    """Package a self-contained, relative-path ``ShotRenderBundle`` with pinned input manifest digest."""
    _require_production_camera(camera_ref)
    need(type(frame_start) is int and type(frame_end) is int and 0 <= frame_start < frame_end, "Invalid half-open [frame_start, frame_end)")
    fps_val = parse_fps(fps)
    res = [int(resolution[0]), int(resolution[1])]
    need(res[0] > 0 and res[1] > 0, f"Invalid resolution: {res}")

    src_blend = Path(source_blend).resolve(strict=True)
    bdir = Path(bundle_dir).resolve()
    (bdir / "caches").mkdir(parents=True, exist_ok=True)
    (bdir / "masters" / "exr").mkdir(parents=True, exist_ok=True)

    # Copy caches into caches/<node_id>/ and collect relative paths + SHA-256 digests
    cache_digests: dict[str, str] = {}
    for node_id, files in sorted((caches or {}).items()):
        ndir = bdir / "caches" / node_id
        ndir.mkdir(parents=True, exist_ok=True)
        for fp in files:
            src_f = Path(fp).resolve(strict=True)
            dst_f = ndir / src_f.name
            shutil.copy2(src_f, dst_f)
            rel = dst_f.relative_to(bdir).as_posix()
            cache_digests[rel] = sha256_file(dst_f)

    dst_blend = bdir / "shot.blend"
    shutil.copy2(src_blend, dst_blend)

    # Run Blender make_paths_relative() + datablock audit via run_managed()
    blender_digest, blender_ver = compute_blender_digest(blender_exe)
    exe_path = blender_runtime.executable_identity(blender_exe or shutil.which("blender") or "")["executable"]
    audit_job_path = bdir / ".bundle_audit_job.json"
    audit_receipt_path = bdir / ".bundle_audit_receipt.json"
    write_json_atomic(
        audit_job_path,
        {
            "mode": "relativize_and_audit",
            "blend_path": str(dst_blend),
            "out_blend": str(dst_blend),
            "bundle_root": str(bdir),
            "make_relative": True,
        },
        sort_keys=True,
    )
    try:
        blender_runtime.run_managed(
            BUNDLE_WORKER,
            [str(audit_job_path), str(audit_receipt_path)],
            project_dir=bdir,
            job_id=f"bundle_audit_{shot_id}",
            executable=exe_path,
            cwd=_CODE_ROOT,
            log_path=bdir / ".bundle_audit.log",
        )
        audit_receipt = read_json_strict(audit_receipt_path)
    finally:
        audit_job_path.unlink(missing_ok=True)
        audit_receipt_path.unlink(missing_ok=True)
        (bdir / ".bundle_audit.log").unlink(missing_ok=True)

    blend_sha = sha256_file(dst_blend)
    canonical_inputs: dict[str, Any] = {
        "blend_file": "shot.blend",
        "blend_sha256": blend_sha,
        "blender_digest": blender_digest,
        "caches": dict(sorted(cache_digests.items())),
        "camera_ref": camera_ref,
        "edl_slice": edl_slice,
        "fps": fps_val.as_str(),
        "frame_end": frame_end,
        "frame_start": frame_start,
        "render_profile": dict(render_profile),
        "resolution": res,
        "shot_id": shot_id,
        "shot_seed": int(shot_seed),
        "vfx_graph_sha256": vfx_graph_sha256,
    }
    input_sha = compute_input_manifest_sha256(canonical_inputs)
    idem_key = compute_idempotency_key(shot_id, frame_start, frame_end, input_sha)
    manifest = {
        "schema": BUNDLE_MANIFEST_SCHEMA,
        "shot_id": shot_id,
        "frame_start": frame_start,
        "frame_end": frame_end,
        "fps": fps_val.as_str(),
        "resolution": res,
        "camera_ref": camera_ref,
        "render_profile": dict(render_profile),
        "blend_file": "shot.blend",
        "blend_sha256": blend_sha,
        "blender_digest": blender_digest,
        "blender_version": blender_ver,
        "caches": dict(sorted(cache_digests.items())),
        "vfx_graph_sha256": vfx_graph_sha256,
        "edl_slice": edl_slice,
        "shot_seed": int(shot_seed),
        "input_manifest_sha256": input_sha,
        "idempotency_key": idem_key,
        "path_audit_checked": audit_receipt["audit"]["checked_count"],
    }
    write_json_atomic(bdir / "manifest.json", manifest, sort_keys=True)
    if not (bdir / "resume.json").is_file():
        write_json_atomic(
            bdir / "resume.json",
            {"schema": RESUME_SCHEMA, "idempotency_key": idem_key, "frames": {}},
            sort_keys=True,
        )
    return manifest


def verify_bundle_relocatable(
    bundle_dir: Path | str,
    *,
    blender_exe: Path | str | None = None,
    run_blender_audit: bool = True,
) -> dict[str, Any]:
    """Fail closed on symlinks, absolute/escaping paths, or digest mismatches inside a ShotRenderBundle."""
    bdir = Path(bundle_dir).resolve(strict=True)
    for p in bdir.rglob("*"):
        need(not p.is_symlink(), f"Symlink forbidden inside ShotRenderBundle: {p}", exc=PathSafetyError)

    manifest = read_json_strict(bdir / "manifest.json")
    need(manifest.get("schema") == BUNDLE_MANIFEST_SCHEMA, f"Unsupported bundle manifest schema: {manifest.get('schema')!r}")
    _require_production_camera(manifest["camera_ref"])
    blend_rel = _check_rel_path_safe(manifest["blend_file"], "blend_file")
    blend_path = bdir / blend_rel
    need(blend_path.is_file(), f"Missing bundle blend: {blend_path}", exc=PathSafetyError)
    actual_blend_sha = sha256_file(blend_path)
    need(actual_blend_sha == manifest["blend_sha256"], "shot.blend SHA-256 mismatch", exc=IntegrityError)

    recomputed_caches: dict[str, str] = {}
    for rel, expected_sha in sorted((manifest.get("caches") or {}).items()):
        safe_rel = _check_rel_path_safe(rel, "cache path")
        cf = bdir / safe_rel
        need(cf.is_file(), f"Missing bundle cache: {safe_rel}", exc=PathSafetyError)
        actual_sha = sha256_file(cf)
        need(actual_sha == expected_sha, f"Bundle cache SHA-256 mismatch: {safe_rel}", exc=IntegrityError)
        recomputed_caches[safe_rel] = actual_sha

    canonical_inputs = {
        "blend_file": blend_rel,
        "blend_sha256": actual_blend_sha,
        "blender_digest": manifest["blender_digest"],
        "caches": recomputed_caches,
        "camera_ref": manifest["camera_ref"],
        "edl_slice": manifest.get("edl_slice"),
        "fps": manifest["fps"],
        "frame_end": manifest["frame_end"],
        "frame_start": manifest["frame_start"],
        "render_profile": manifest["render_profile"],
        "resolution": manifest["resolution"],
        "shot_id": manifest["shot_id"],
        "shot_seed": manifest["shot_seed"],
        "vfx_graph_sha256": manifest.get("vfx_graph_sha256"),
    }
    input_sha = compute_input_manifest_sha256(canonical_inputs)
    idem_key = compute_idempotency_key(manifest["shot_id"], manifest["frame_start"], manifest["frame_end"], input_sha)
    need(input_sha == manifest["input_manifest_sha256"], "input_manifest_sha256 mismatch", exc=IntegrityError)
    need(idem_key == manifest["idempotency_key"], "idempotency_key mismatch", exc=IntegrityError)

    audit_info = None
    if run_blender_audit:
        exe_path = blender_runtime.executable_identity(blender_exe or shutil.which("blender") or "")["executable"]
        audit_job_path = bdir / ".verify_audit_job.json"
        audit_receipt_path = bdir / ".verify_audit_receipt.json"
        write_json_atomic(
            audit_job_path,
            {
                "mode": "relativize_and_audit",
                "blend_path": str(blend_path),
                "bundle_root": str(bdir),
                "make_relative": False,
            },
            sort_keys=True,
        )
        try:
            blender_runtime.run_managed(
                BUNDLE_WORKER,
                [str(audit_job_path), str(audit_receipt_path)],
                project_dir=bdir,
                job_id=f"bundle_verify_{manifest['shot_id']}",
                executable=exe_path,
                cwd=_CODE_ROOT,
                log_path=bdir / ".verify_audit.log",
            )
            audit_info = read_json_strict(audit_receipt_path)["audit"]
        finally:
            audit_job_path.unlink(missing_ok=True)
            audit_receipt_path.unlink(missing_ok=True)
            (bdir / ".verify_audit.log").unlink(missing_ok=True)

    return {
        "ok": True,
        "shot_id": manifest["shot_id"],
        "input_manifest_sha256": input_sha,
        "idempotency_key": idem_key,
        "absolute_or_escaping_paths": 0,
        "blender_audit": audit_info,
    }


# ---------------------------------------------------------------------------
# Atomic Kill-and-Resume Execution State Machine
# ---------------------------------------------------------------------------


def _validate_done_frames(
    bdir: Path,
    manifest: dict[str, Any],
    resume_doc: dict[str, Any],
) -> tuple[dict[int, dict[str, Any]], int]:
    exr_dir = bdir / "masters" / "exr"
    # Clean any stale temp files left by a previous SIGKILL
    if exr_dir.is_dir():
        for tmp in exr_dir.glob("*.tmp.*"):
            tmp.unlink(missing_ok=True)
    valid: dict[int, dict[str, Any]] = {}
    frames_map = resume_doc.get("frames") or {}
    f0, f1 = int(manifest["frame_start"]), int(manifest["frame_end"])
    for fr in range(f0, f1):
        rec = frames_map.get(str(fr))
        if not isinstance(rec, dict) or rec.get("state") != "done":
            continue
        fname = rec.get("file")
        if not fname:
            continue
        fp = exr_dir / fname
        if not fp.is_file():
            continue
        if sha256_file(fp) != rec.get("sha256"):
            continue
        valid[fr] = rec
    return valid, (f1 - f0)


def run_shot_bundle(
    bundle_dir: Path | str,
    *,
    blender_exe: Path | str | None = None,
    preroll_frames: int = 0,
    enable_aovs: bool = True,
    allow_cpu_fallback: bool = True,
    device_preference: Sequence[str] | None = None,
    timeout_s: float = 1800.0,
    cache_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Execute a ``ShotRenderBundle`` resuming atomically at the first non-``done`` frame."""
    bdir = Path(bundle_dir).resolve(strict=True)
    manifest = read_json_strict(bdir / "manifest.json")
    need(manifest.get("schema") == BUNDLE_MANIFEST_SCHEMA, f"Unsupported bundle manifest schema: {manifest.get('schema')!r}")
    _require_production_camera(manifest["camera_ref"])

    resume_path = bdir / "resume.json"
    resume_doc = read_json_strict(resume_path) if resume_path.is_file() else {
        "schema": RESUME_SCHEMA,
        "idempotency_key": manifest["idempotency_key"],
        "frames": {},
    }
    valid_done, total_frames = _validate_done_frames(bdir, manifest, resume_doc)
    f0, f1 = int(manifest["frame_start"]), int(manifest["frame_end"])
    remaining = [fr for fr in range(f0, f1) if fr not in valid_done]

    exr_dir = bdir / "masters" / "exr"
    exr_dir.mkdir(parents=True, exist_ok=True)
    pattern = f"{manifest['shot_id']}_%04d.exr"

    if remaining:
        first_missing = remaining[0]
        skip_list = [fr for fr in range(first_missing, f1) if fr in valid_done]
        prof = dict(manifest["render_profile"])
        exe_path = blender_runtime.executable_identity(blender_exe or shutil.which("blender") or "")["executable"]
        job_path = bdir / ".render_job.json"
        receipt_path = bdir / ".render_receipt.json"
        job = {
            "schema": "scene-render-job/v1",
            "blend_path": str(bdir / manifest["blend_file"]),
            "blend_sha256": manifest["blend_sha256"],
            "engine": prof.get("engine", "CYCLES"),
            "samples": int(prof.get("samples", 8)),
            "denoiser": str(prof.get("denoiser", "NONE")),
            "device_preference": list(device_preference or prof.get("device_preference") or ["CPU"]),
            "allow_cpu_fallback": bool(allow_cpu_fallback),
            "color": prof.get("color") or {"view_transform": "AgX", "look": "None", "exposure": 0.0},
            "format": {"width": manifest["resolution"][0], "height": manifest["resolution"][1]},
            "camera_id": manifest["camera_ref"],
            "tier": "production_native",
            "master_export": True,
            "output_format": prof.get("output_format", "OPEN_EXR_MULTILAYER"),
            "exr_depth": str(prof.get("exr_depth", "16")),
            "exr_codec": str(prof.get("exr_codec", "ZIP")),
            "enable_aovs": bool(enable_aovs),
            "out_dir": str(exr_dir),
            "file_pattern": pattern,
            "frames": [first_missing, f1],
            "skip_frames": skip_list,
            "preroll_frames": int(preroll_frames),
            "shot_seed": int(manifest.get("shot_seed", 0)),
            "resume_path": str(resume_path),
        }
        write_json_atomic(job_path, job, sort_keys=True)
        try:
            blender_runtime.run_managed(
                RENDER_WORKER,
                [str(job_path), str(receipt_path)],
                project_dir=bdir,
                job_id=f"bundle_render_{manifest['shot_id']}",
                executable=exe_path,
                timeout_s=timeout_s,
                log_path=bdir / ".render.log",
                cache_dir=cache_dir,
            )
            receipt = read_json_strict(receipt_path)
        finally:
            job_path.unlink(missing_ok=True)
            receipt_path.unlink(missing_ok=True)
    else:
        receipt = {"frames_written": [], "sha256_manifest": {}}

    # Final verification of all frames in [frame_start, frame_end)
    final_resume = read_json_strict(resume_path)
    out_format = str(manifest["render_profile"].get("output_format", "OPEN_EXR_MULTILAYER")).upper()
    frame_shas: dict[str, str] = {}
    for fr in range(f0, f1):
        rec = (final_resume.get("frames") or {}).get(str(fr))
        need(isinstance(rec, dict) and rec.get("state") == "done", f"Incomplete frame {fr} after bundle render")
        fp = exr_dir / rec["file"]
        need(fp.is_file() and sha256_file(fp) == rec["sha256"], f"Frame {fr} digest mismatch after render", exc=IntegrityError)
        if out_format == "OPEN_EXR_MULTILAYER":
            validate_exr_frame(fp, expected_size=manifest["resolution"])
        frame_shas[str(fr)] = rec["sha256"]

    return {
        "schema": "bundle-run-result/v1",
        "shot_id": manifest["shot_id"],
        "idempotency_key": manifest["idempotency_key"],
        "input_manifest_sha256": manifest["input_manifest_sha256"],
        "total_frames": total_frames,
        "reused_frames": len(valid_done),
        "rendered_frames": len(remaining),
        "frame_sha256": frame_shas,
        "receipt": receipt,
    }


def verify_split_equivalence(
    continuous_frames: Sequence[Any],
    split_frames: Sequence[Any],
    *,
    taa_or_blur: bool = False,
    preroll_frames: int = 0,
) -> dict[str, Any]:
    """Compare shot-split vs continuous frame arrays: MAE <= 1e-4 (deterministic) or <= 0.015 (TAA/blur)."""
    import numpy as np

    need(len(continuous_frames) == len(split_frames) and len(continuous_frames) > 0, "Frame counts must match and be non-empty")
    if taa_or_blur:
        need(preroll_frames >= 2, "TAA/motion-blur split equivalence requires >= 2 discarded preroll frames")
        tol = 0.015
    else:
        tol = 1e-4
    max_mae = 0.0
    for a, b in zip(continuous_frames, split_frames):
        arr_a = np.asarray(a, dtype=np.float64)
        arr_b = np.asarray(b, dtype=np.float64)
        need(arr_a.shape == arr_b.shape, f"Shape mismatch: {arr_a.shape} != {arr_b.shape}")
        mae = float(np.mean(np.abs(arr_a - arr_b)))
        if mae > max_mae:
            max_mae = mae
    passed = max_mae <= tol
    return {"passed": passed, "max_mae": max_mae, "tolerance": tol, "taa_or_blur": taa_or_blur}


# ---------------------------------------------------------------------------
# Linear EXR -> AgX sRGB -> Rec.709 MP4 Encode
# ---------------------------------------------------------------------------


def encode_exr_sequence_to_mp4(
    exr_files: Sequence[Path | str],
    output_mp4: Path | str,
    *,
    fps: Any = 24,
    start_frame: int = 0,
    audio_wav: Path | str | None = None,
    view_transform: str = "AgX",
    look: str = "None",
    exposure: float = 0.0,
    blender_exe: Path | str | None = None,
) -> dict[str, Any]:
    """Convert linear EXRs via Blender AgX+sRGB and encode BT.709 H.264 MP4 with optional 48 kHz audio."""
    need(bool(exr_files), "exr_files must be non-empty")
    fps_val = parse_fps(fps)
    out = Path(output_mp4).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    exe_path = blender_runtime.executable_identity(blender_exe or shutil.which("blender") or "")["executable"]

    with tempfile.TemporaryDirectory(prefix="exr_srgb_", dir=out.parent) as tmp:
        tmp_dir = Path(tmp)
        png_dir = tmp_dir / "srgb"
        job_path = tmp_dir / "conv_job.json"
        rec_path = tmp_dir / "conv_receipt.json"
        write_json_atomic(
            job_path,
            {
                "mode": "exr_to_srgb_png",
                "exr_files": [str(Path(p).resolve(strict=True)) for p in exr_files],
                "out_dir": str(png_dir),
                "view_transform": view_transform,
                "look": look,
                "exposure": float(exposure),
            },
            sort_keys=True,
        )
        blender_runtime.run_managed(
            BUNDLE_WORKER,
            [str(job_path), str(rec_path)],
            project_dir=out.parent,
            job_id="exr_to_srgb",
            executable=exe_path,
            cwd=_CODE_ROOT,
            log_path=tmp_dir / "conv.log",
        )
        cmd: list[str] = [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-framerate", fps_val.as_str(),
            "-start_number", "0",
            "-i", str(png_dir / "frame_%06d.png"),
        ]
        if audio_wav is not None:
            cmd += ["-i", str(Path(audio_wav).resolve(strict=True))]
        cmd += [
            "-vf", "scale=out_color_matrix=bt709",
            "-r", fps_val.as_str(),
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-movflags", "+faststart",
        ]
        if audio_wav is not None:
            cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest"]
        cmd.append(str(out))
        subprocess.run(cmd, check=True, capture_output=True)

    info = ffprobe_json(out)
    vstream = video_stream(info)
    need(vstream is not None, f"Encoded MP4 missing video stream: {out}")
    need(vstream.get("color_space") == "bt709", f"Expected bt709 color_space, got {vstream.get('color_space')!r}")
    need(vstream.get("color_primaries") == "bt709", f"Expected bt709 color_primaries, got {vstream.get('color_primaries')!r}")
    need(vstream.get("color_transfer") == "bt709", f"Expected bt709 color_transfer, got {vstream.get('color_transfer')!r}")

    dur_delta_frames = 0.0
    if audio_wav is not None:
        from studio_core.io import audio_stream as find_audio_stream

        astream = find_audio_stream(info)
        need(astream is not None, "Muxed MP4 missing audio stream")
        vdur = float(vstream.get("duration") or info["format"].get("duration") or 0.0)
        adur = float(astream.get("duration") or info["format"].get("duration") or 0.0)
        dur_delta_frames = abs(vdur - adur) * fps_val.to_float()
        need(dur_delta_frames <= 0.5, f"A/V duration delta {dur_delta_frames:.3f} frames exceeds 0.5 frame limit")

    return {
        "schema": "exr-mp4-encode/v1",
        "output_mp4": str(out),
        "sha256": sha256_file(out),
        "frames": int(vstream.get("nb_frames") or 0),
        "fps": fps_val.as_str(),
        "color_space": vstream.get("color_space"),
        "color_primaries": vstream.get("color_primaries"),
        "color_transfer": vstream.get("color_transfer"),
        "av_duration_delta_frames": round(dur_delta_frames, 4),
    }


# ---------------------------------------------------------------------------
# RemoteGPUTransport Protocol & ProjectSnapshot Reconciliation
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class JobStatus:
    job_id: str
    idempotency_key: str
    state: str  # "pending" | "running" | "completed" | "failed"
    message: str = ""
    outputs: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "idempotency_key": self.idempotency_key,
            "state": self.state,
            "message": self.message,
            "outputs": list(self.outputs),
        }


@runtime_checkable
class RemoteGPUTransport(Protocol):
    def upload_bundle(self, bundle_dir: Path, idempotency_key: str) -> str: ...
    def status(self, job_id: str) -> JobStatus: ...
    def download_outputs(self, job_id: str, dest_dir: Path) -> list[Path]: ...
    def reconcile(self, idempotency_key: str) -> JobStatus | None: ...


def submit_or_reconcile_remote(
    project_dir: Path | str,
    bundle_dir: Path | str,
    transport: RemoteGPUTransport,
    *,
    dest_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Reconcile ``ProjectSnapshot.pending_remote_jobs[]`` before uploading to prevent duplicate GPU spend."""
    proj = Path(project_dir).resolve()
    bdir = Path(bundle_dir).resolve(strict=True)
    manifest = read_json_strict(bdir / "manifest.json")
    idem_key = manifest["idempotency_key"]
    snap = project_state.load_snapshot(proj)

    existing_status = transport.reconcile(idem_key)
    uploaded = False
    if existing_status is None:
        job_id = transport.upload_bundle(bdir, idem_key)
        uploaded = True
        st = transport.status(job_id)
    else:
        job_id = existing_status.job_id
        st = existing_status

    downloaded: list[str] = []
    if st.state == "completed":
        out_dest = Path(dest_dir).resolve() if dest_dir else (bdir / "masters")
        paths = transport.download_outputs(job_id, out_dest)
        downloaded = [str(p) for p in paths]
        snap.pending_remote_jobs = [j for j in snap.pending_remote_jobs if j.get("idempotency_key") != idem_key]
    else:
        updated_list = [j for j in snap.pending_remote_jobs if j.get("idempotency_key") != idem_key]
        updated_list.append(st.to_dict())
        snap.pending_remote_jobs = updated_list

    project_state.save_snapshot(proj, snap)
    return {
        "job_id": job_id,
        "idempotency_key": idem_key,
        "uploaded": uploaded,
        "status": st.to_dict(),
        "downloaded": downloaded,
        "pending_remote_jobs": len(snap.pending_remote_jobs),
    }
