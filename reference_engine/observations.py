"""Calibrated ObservationSet (observation-set/v1), vanishing-line intrinsics, and diagnostic cameras.

Diagnostic cameras always carry the ``CAM_DIAG_*`` prefix and ``locked: True`` so they remain
strictly separated from authored ``CAM_PROD_*`` cameras in SceneRevision.
"""

from __future__ import annotations

import math
from pathlib import Path
import tempfile
from typing import Any

import cv2
import numpy as np
from PIL import Image

from reference_engine.intake import validate_crop_transform
from studio_core.io import (
    IntegrityError,
    SchemaError,
    read_json_strict,
    sha256_file,
    write_json_atomic,
)
from studio_core.types import EpistemicTag, parse_fps

OBSERVATION_SCHEMA = "observation-set/v1"
DIAG_CAMERA_PREFIX = "CAM_DIAG_"
PROD_CAMERA_PREFIX = "CAM_PROD_"
VALID_EPISTEMIC_TAGS = frozenset(t.value for t in EpistemicTag)
MASK_ENCODING = "mask_0_64_128_255"


def _check_epistemic_tag(tag: Any, *, field: str) -> str:
    if not isinstance(tag, str) or tag not in VALID_EPISTEMIC_TAGS:
        raise SchemaError(
            f"Invalid EpistemicTag for {field}: {tag!r} (allowed: {sorted(VALID_EPISTEMIC_TAGS)})"
        )
    return tag


def _default_intrinsics(width: int, height: int, *, fov_deg: float = 50.0, sensor_width_mm: float = 36.0) -> dict[str, Any]:
    fx = float(width) / (2.0 * math.tan(math.radians(fov_deg) / 2.0))
    return {
        "fx": round(fx, 4),
        "fy": round(fx, 4),
        "cx": round(width * 0.5, 4),
        "cy": round(height * 0.5, 4),
        "width": int(width),
        "height": int(height),
        "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
        "sensor_width_mm": float(sensor_width_mm),
        "pixel_aspect": 1.0,
    }


def _line_intersection(l1: np.ndarray, l2: np.ndarray) -> np.ndarray | None:
    p = np.cross(l1, l2)
    if abs(float(p[2])) < 1e-8:
        return None
    return np.array([p[0] / p[2], p[1] / p[2]], dtype=np.float64)


def _ransac_vanishing_point(lines_hom: np.ndarray, *, rng: np.random.Generator, iters: int = 80, tol_px: float = 6.0) -> tuple[np.ndarray | None, np.ndarray]:
    n = len(lines_hom)
    if n < 2:
        return None, np.zeros(n, dtype=bool)
    norms = np.linalg.norm(lines_hom[:, :2], axis=1)
    norms = np.where(norms < 1e-9, 1.0, norms)
    best_vp = None
    best_inliers = np.zeros(n, dtype=bool)
    for _ in range(iters):
        i, j = rng.choice(n, size=2, replace=False)
        vp = _line_intersection(lines_hom[i], lines_hom[j])
        if vp is None or not np.isfinite(vp).all():
            continue
        vh = np.array([vp[0], vp[1], 1.0], dtype=np.float64)
        dist = np.abs(lines_hom @ vh) / norms
        inl = dist <= tol_px
        if int(inl.sum()) > int(best_inliers.sum()):
            best_inliers = inl
            best_vp = vp
    return best_vp, best_inliers


def calibrate_single_frame(
    image_or_path: Path | str | np.ndarray,
    *,
    camera_id: str = "CAM_DIAG_00",
    prior_fov_deg: float = 50.0,
    sensor_width_mm: float = 36.0,
    min_lines_per_dir: int = 4,
) -> dict[str, Any]:
    """Estimate pinhole intrinsics K via LSD segments + orthogonal vanishing-point clusters.

    Falls back explicitly to ``calibration_method='fallback_prior'`` when fewer than 2
    orthogonal vanishing directions are recovered. Always tagged ``epistemic_tag='inferred'``.
    """
    if not camera_id.startswith(DIAG_CAMERA_PREFIX):
        raise SchemaError(f"Diagnostic camera id must start with {DIAG_CAMERA_PREFIX!r}: {camera_id!r}")
    if isinstance(image_or_path, (str, Path)):
        with Image.open(image_or_path) as im:
            gray = np.asarray(im.convert("L"), dtype=np.uint8)
    else:
        arr = np.asarray(image_or_path)
        gray = cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY) if arr.ndim == 3 else arr.astype(np.uint8)
    h, w = gray.shape[:2]
    cx, cy = w * 0.5, h * 0.5

    lsd = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    detected = lsd.detect(gray)[0]
    segs = detected.reshape(-1, 4) if detected is not None else np.zeros((0, 4), dtype=np.float32)

    lines_hom: list[np.ndarray] = []
    angles: list[float] = []
    min_len = max(12.0, 0.04 * max(w, h))
    for x1, y1, x2, y2 in segs:
        dx, dy = float(x2 - x1), float(y2 - y1)
        length = math.hypot(dx, dy)
        if length < min_len:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        p1 = np.array([x1, y1, 1.0], dtype=np.float64)
        p2 = np.array([x2, y2, 1.0], dtype=np.float64)
        lh = np.cross(p1, p2)
        if np.linalg.norm(lh[:2]) > 1e-9:
            lines_hom.append(lh)
            angles.append(ang)

    method = "fallback_prior"
    intrinsics = _default_intrinsics(w, h, fov_deg=prior_fov_deg, sensor_width_mm=sensor_width_mm)
    reproj_err = None
    vps_found: list[np.ndarray] = []

    if len(lines_hom) >= 2 * min_lines_per_dir:
        lh_arr = np.asarray(lines_hom, dtype=np.float64)
        ang_arr = np.asarray(angles, dtype=np.float64)
        rng = np.random.default_rng(0)

        def _refine_vp(subset: np.ndarray) -> np.ndarray | None:
            norms = np.linalg.norm(subset[:, :2], axis=1, keepdims=True)
            norms = np.where(norms < 1e-9, 1.0, norms)
            normalized = subset / norms
            _, _, vt = np.linalg.svd(normalized)
            sol = vt[-1]
            if abs(float(sol[2])) < 1e-8:
                return None
            vp_ref = np.array([sol[0] / sol[2], sol[1] / sol[2]], dtype=np.float64)
            return vp_ref if np.isfinite(vp_ref).all() else None

        vp1, inl1 = _ransac_vanishing_point(lh_arr, rng=rng)
        if vp1 is not None and int(inl1.sum()) >= min_lines_per_dir:
            vp1_ref = _refine_vp(lh_arr[inl1])
            if vp1_ref is not None:
                vp1 = vp1_ref
            rem = lh_arr[~inl1]
            rem_ang = ang_arr[~inl1]
            if len(rem) >= min_lines_per_dir:
                vp2, inl2 = _ransac_vanishing_point(rem, rng=rng)
                if vp2 is not None and int(inl2.sum()) >= min_lines_per_dir:
                    vp2_ref = _refine_vp(rem[inl2])
                    if vp2_ref is not None:
                        vp2 = vp2_ref
                    # Ensure dominant cluster orientations are meaningfully distinct (>= 15 deg).
                    a1 = float(np.median(ang_arr[inl1]))
                    a2 = float(np.median(rem_ang[inl2]))
                    ang_diff = abs(a1 - a2) % 180.0
                    ang_diff = min(ang_diff, 180.0 - ang_diff)
                    d1 = vp1 - np.array([cx, cy])
                    d2 = vp2 - np.array([cx, cy])
                    dot = float(np.dot(d1, d2))
                    # Orthogonal finite vanishing points have negative dot product around principal point.
                    f_sq = -dot
                    if ang_diff >= 15.0 and (0.2 * max(w, h)) ** 2 <= f_sq <= (5.0 * max(w, h)) ** 2:
                        f = math.sqrt(f_sq)
                        fov_deg = 2.0 * math.degrees(math.atan(w / (2.0 * f)))
                        if 15.0 <= fov_deg <= 125.0:
                            intrinsics = {
                                "fx": round(f, 4),
                                "fy": round(f, 4),
                                "cx": round(cx, 4),
                                "cy": round(cy, 4),
                                "width": int(w),
                                "height": int(h),
                                "dist_coeffs": [0.0, 0.0, 0.0, 0.0, 0.0],
                                "sensor_width_mm": float(sensor_width_mm),
                                "pixel_aspect": 1.0,
                            }
                            method = "vanishing_lines"
                            vps_found = [vp1, vp2]
                            d_all = []
                            for vp, subset in ((vp1, lh_arr[inl1]), (vp2, rem[inl2])):
                                vh = np.array([vp[0], vp[1], 1.0])
                                norms = np.linalg.norm(subset[:, :2], axis=1)
                                d_all.extend((np.abs(subset @ vh) / norms).tolist())
                            reproj_err = round(float(np.median(d_all)), 4)

    return {
        "id": camera_id,
        "kind": "diagnostic",
        "locked": True,
        "calibration_method": method,
        "intrinsics": intrinsics,
        "extrinsics_c2w": [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        "vanishing_points": [vp.tolist() for vp in vps_found],
        "reproj_error_px": reproj_err,
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }


def make_normalized_depth_candidate(depth_array: np.ndarray, out_npz: Path | str) -> dict[str, Any]:
    """Store an affine-normalized [0, 1] float16 monocular depth candidate tagged 'inferred'."""
    d = np.asarray(depth_array, dtype=np.float32)
    if d.ndim != 2 or not np.isfinite(d).all():
        raise SchemaError("Depth map must be a finite 2D array")
    lo, hi = float(d.min()), float(d.max())
    if hi - lo > 1e-8:
        norm = (d - lo) / (hi - lo)
    else:
        norm = np.zeros_like(d)
    out = Path(out_npz)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, depth=norm.astype(np.float16))
    return {
        "path": str(out),
        "sha256": sha256_file(out),
        "dtype": "float16",
        "range": [0.0, 1.0],
        "size": [int(d.shape[1]), int(d.shape[0])],
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }


def intrinsics_matrix(intrinsics: dict[str, Any]) -> np.ndarray:
    """Build 3x3 pinhole matrix K from intrinsics dict."""
    return np.array(
        [
            [float(intrinsics["fx"]), 0.0, float(intrinsics["cx"])],
            [0.0, float(intrinsics["fy"]), float(intrinsics["cy"])],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def solve_multiview_cameras(
    pts_view0: np.ndarray,
    pts_view1: np.ndarray,
    intrinsics: dict[str, Any],
    *,
    frame_width: int | None = None,
    camera_prefix: str = DIAG_CAMERA_PREFIX,
) -> dict[str, Any]:
    """Recover relative pose via Essential Matrix + triangulate 3D points with reprojection error."""
    p0 = np.asarray(pts_view0, dtype=np.float64)
    p1 = np.asarray(pts_view1, dtype=np.float64)
    if p0.shape != p1.shape or p0.ndim != 2 or p0.shape[1] != 2 or len(p0) < 8:
        raise SchemaError("Multiview pose recovery requires >= 8 matched (N, 2) correspondences")
    k = intrinsics_matrix(intrinsics)
    w = int(frame_width or intrinsics["width"])

    e_mat, e_mask = cv2.findEssentialMat(p0, p1, k, method=cv2.RANSAC, prob=0.999, threshold=1.0)
    if e_mat is None or e_mask is None:
        raise IntegrityError("Essential matrix estimation failed")
    if e_mat.shape != (3, 3):
        e_mat = e_mat[:3, :3]
    inlier_count, r_mat, t_vec, pose_mask = cv2.recoverPose(e_mat, p0, p1, k, mask=e_mask.copy())
    if inlier_count < 5:
        raise IntegrityError(f"Insufficient pose inliers: {inlier_count}")

    proj0 = k @ np.hstack([np.eye(3), np.zeros((3, 1))])
    proj1 = k @ np.hstack([r_mat, t_vec])
    pts4 = cv2.triangulatePoints(proj0, proj1, p0.T, p1.T)
    pts3 = (pts4[:3] / pts4[3:4]).T

    # Reprojection errors in both views across pose inliers with positive depth in both cameras.
    keep = pose_mask.ravel().astype(bool)
    z0 = pts3[:, 2]
    p3_cam1 = (pts3 @ r_mat.T) + t_vec.ravel()
    z1 = p3_cam1[:, 2]
    keep = keep & np.isfinite(pts3).all(axis=1) & (z0 > 1e-4) & (z1 > 1e-4)
    if int(keep.sum()) < 5:
        raise IntegrityError("Insufficient cheiral (positive-depth) triangulated inliers")
    errs: list[float] = []
    for proj, obs in ((proj0, p0), (proj1, p1)):
        hom = np.hstack([pts3[keep], np.ones((int(keep.sum()), 1))])
        rep = hom @ proj.T
        rep_xy = rep[:, :2] / rep[:, 2:3]
        errs.extend(np.linalg.norm(rep_xy - obs[keep], axis=1).tolist())

    median_err = float(np.median(errs)) if errs else float("inf")
    max_err = float(np.max(errs)) if errs else float("inf")
    max_err_pct = 100.0 * max_err / max(1, w)

    # Convert extrinsics world->cam to c2w 4x4.
    c2w_0 = np.eye(4, dtype=np.float64)
    c2w_1 = np.eye(4, dtype=np.float64)
    c2w_1[:3, :3] = r_mat.T
    c2w_1[:3, 3] = -(r_mat.T @ t_vec.ravel())

    cam0 = {
        "id": f"{camera_prefix}00",
        "kind": "diagnostic",
        "locked": True,
        "calibration_method": "multiview_essential",
        "intrinsics": dict(intrinsics),
        "extrinsics_c2w": c2w_0.tolist(),
        "reproj_error_px": round(median_err, 5),
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }
    cam1 = {
        "id": f"{camera_prefix}01",
        "kind": "diagnostic",
        "locked": True,
        "calibration_method": "multiview_essential",
        "intrinsics": dict(intrinsics),
        "extrinsics_c2w": c2w_1.tolist(),
        "reproj_error_px": round(median_err, 5),
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }
    return {
        "cameras": [cam0, cam1],
        "points_3d": pts3.tolist(),
        "inliers": int(keep.sum()),
        "inlier_mask": keep.tolist(),
        "median_reproj_error_px": round(median_err, 5),
        "max_reproj_error_px": round(max_err, 5),
        "max_reproj_error_pct_width": round(max_err_pct, 5),
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }


def solve_pnp_camera(
    points_3d: np.ndarray,
    points_2d: np.ndarray,
    intrinsics: dict[str, Any],
    *,
    camera_id: str = "CAM_DIAG_PNP_00",
    reproj_threshold_px: float = 2.0,
) -> dict[str, Any]:
    """Recover a locked diagnostic CAM_DIAG_* pose from 3D-2D correspondences via solvePnPRansac."""
    if not camera_id.startswith(DIAG_CAMERA_PREFIX):
        raise SchemaError(f"Diagnostic camera id must start with {DIAG_CAMERA_PREFIX!r}: {camera_id!r}")
    p3 = np.asarray(points_3d, dtype=np.float64)
    p2 = np.asarray(points_2d, dtype=np.float64)
    if p3.ndim != 2 or p3.shape[1] != 3 or p2.ndim != 2 or p2.shape[1] != 2 or len(p3) != len(p2) or len(p3) < 6:
        raise SchemaError("solve_pnp_camera requires >= 6 matched (N, 3) and (N, 2) correspondences")
    k = intrinsics_matrix(intrinsics)
    dist = np.asarray(intrinsics.get("dist_coeffs", [0.0, 0.0, 0.0, 0.0, 0.0]), dtype=np.float64)
    ok, rvec, tvec, inliers = cv2.solvePnPRansac(
        p3,
        p2,
        k,
        dist,
        flags=cv2.SOLVEPNP_ITERATIVE,
        reprojectionError=float(reproj_threshold_px),
        confidence=0.999,
        iterationsCount=200,
    )
    if not ok or inliers is None or len(inliers) < 4:
        raise IntegrityError("solvePnPRansac failed to recover a consistent pose")
    r_mat, _ = cv2.Rodrigues(rvec)
    c2w = np.eye(4, dtype=np.float64)
    c2w[:3, :3] = r_mat.T
    c2w[:3, 3] = -(r_mat.T @ tvec.ravel())
    inl_idx = inliers.ravel()
    proj, _ = cv2.projectPoints(p3[inl_idx], rvec, tvec, k, dist)
    errs = np.linalg.norm(proj.reshape(-1, 2) - p2[inl_idx], axis=1)
    med_err = float(np.median(errs))
    return {
        "id": camera_id,
        "kind": "diagnostic",
        "locked": True,
        "calibration_method": "solve_pnp_ransac",
        "intrinsics": dict(intrinsics),
        "extrinsics_c2w": c2w.tolist(),
        "inliers": int(len(inl_idx)),
        "reproj_error_px": round(med_err, 5),
        "epistemic_tag": EpistemicTag.INFERRED.value,
    }


def pose_conditioned_triangulation(
    observations_2d: list[np.ndarray],
    proj_world_list: list[np.ndarray],
    actor_local_to_world: list[np.ndarray],
) -> tuple[np.ndarray, float]:
    """Triangulate a static body-local landmark across frames of a moving actor.

    Transforms each camera projection ``P_i`` into the actor's root-relative local frame
    via ``P_local_i = P_world_i @ T_local_to_world_i`` before linear DLT triangulation.
    """
    m = len(observations_2d)
    if m < 2 or len(proj_world_list) != m or len(actor_local_to_world) != m:
        raise SchemaError("Need >= 2 matching observations, projection matrices, and actor poses")
    a_rows = []
    p_locals = []
    for uv, p_w, t_l2w in zip(observations_2d, proj_world_list, actor_local_to_world):
        u, v = float(uv[0]), float(uv[1])
        p_l = np.asarray(p_w, dtype=np.float64) @ np.asarray(t_l2w, dtype=np.float64)
        p_locals.append(p_l)
        a_rows.append(u * p_l[2] - p_l[0])
        a_rows.append(v * p_l[2] - p_l[1])
    _, _, vt = np.linalg.svd(np.asarray(a_rows, dtype=np.float64))
    x_hom = vt[-1]
    if abs(float(x_hom[3])) < 1e-12:
        raise IntegrityError("Degenerate pose-conditioned triangulation")
    x_hom = x_hom / x_hom[3]
    errs = []
    for uv, p_l in zip(observations_2d, p_locals):
        rep = p_l @ x_hom
        rep_uv = rep[:2] / rep[2]
        errs.append(float(np.linalg.norm(rep_uv - np.asarray(uv, dtype=np.float64))))
    return x_hom[:3], float(np.median(errs))


def run_colmap_optional(images_dir: Path | str, out_dir: Path | str) -> dict[str, Any]:
    """Sparse SfM through PyCOLMAP on one shared camera; skips cleanly when it is not installed."""
    try:
        import pycolmap
    except ImportError:
        return {"status": "skipped", "reason": "colmap_unavailable"}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            database = str(Path(tmp) / "database.db")
            pycolmap.extract_features(database, str(images_dir), camera_mode=pycolmap.CameraMode.SINGLE)
            pycolmap.match_exhaustive(database)
            maps = pycolmap.incremental_mapping(database, str(images_dir), str(Path(tmp) / "sparse"))
    except Exception as exc:
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}"}
    if not maps:
        return {"status": "error", "reason": "no_reconstruction"}
    best = max(maps.values(), key=lambda r: r.num_reg_images())
    cameras = []
    for n, image in enumerate(sorted((i for i in best.images.values() if i.has_pose), key=lambda i: i.name)):
        cam = best.cameras[image.camera_id]
        pose = image.cam_from_world()
        rot, t = np.asarray(pose.rotation.matrix()), np.asarray(pose.translation)
        c2w = np.eye(4)
        c2w[:3, :3], c2w[:3, 3] = rot.T, -rot.T @ t
        cameras.append({
            "id": f"{DIAG_CAMERA_PREFIX}{n:02d}", "kind": "diagnostic", "locked": True,
            "calibration_method": "colmap", "image": image.name, "extrinsics_c2w": c2w.tolist(),
            "intrinsics": {"fx": float(cam.focal_length_x), "fy": float(cam.focal_length_y),
                           "cx": float(cam.principal_point_x), "cy": float(cam.principal_point_y),
                           "width": int(cam.width), "height": int(cam.height)},
            "translation_scale": "arbitrary", "epistemic_tag": EpistemicTag.INFERRED.value,
        })
    return {"status": "ok", "cameras": cameras, "points": len(best.points3D)}


def triangulate_actor_landmarks(cameras: list[dict[str, Any]], landmarks: dict[str, Any]) -> list[dict[str, Any]]:
    """Locate fixed body-local landmarks on a moving actor.

    ``landmarks`` maps an id to rows of ``{frame_idx, uv, local_to_world}``. The actor poses
    must use the same world frame and scale as the cameras.
    """
    by_frame = {c["frame_idx"]: c for c in cameras if "frame_idx" in c and c.get("extrinsics_c2w") is not None}
    tracks = []
    for name, rows in landmarks.items():
        used = [r for r in rows if r["frame_idx"] in by_frame]
        if len(used) < 2:
            raise SchemaError(f"Landmark {name!r} needs observations in at least 2 solved camera frames")
        projections = [intrinsics_matrix(by_frame[r["frame_idx"]]["intrinsics"])
                       @ np.linalg.inv(np.asarray(by_frame[r["frame_idx"]]["extrinsics_c2w"]))[:3] for r in used]
        point, error = pose_conditioned_triangulation(
            [np.asarray(r["uv"], float) for r in used], projections, [r["local_to_world"] for r in used])
        tracks.append({"id": name, "frames": [r["frame_idx"] for r in used], "point_local": point.tolist(),
                       "reproj_error_px": round(error, 5), "epistemic_tag": EpistemicTag.INFERRED.value})
    return tracks


def match_correspondences(image0: Path, image1: Path, *, max_matches: int = 600) -> tuple[np.ndarray, np.ndarray]:
    """Mutual nearest-neighbour SIFT matches between two full-resolution frames."""
    sift = cv2.SIFT_create(nfeatures=4000)
    (k0, d0), (k1, d1) = (sift.detectAndCompute(cv2.imread(str(p), cv2.IMREAD_GRAYSCALE), None)
                          for p in (image0, image1))
    if d0 is None or d1 is None:
        return np.zeros((0, 2)), np.zeros((0, 2))
    matches = sorted(cv2.BFMatcher(cv2.NORM_L2, crossCheck=True).match(d0, d1), key=lambda m: m.distance)[:max_matches]
    return (np.array([k0[m.queryIdx].pt for m in matches]).reshape(-1, 2),
            np.array([k1[m.trainIdx].pt for m in matches]).reshape(-1, 2))


def solve_cameras_from_frames(paths: list[Path], intrinsics: dict[str, Any], *,
                              max_pairs: int = 24) -> tuple[dict[str, Any] | None, str]:
    """Find a frame pair with real parallax and recover both cameras. Returns (result, note)."""
    pairs = [(i, i + gap) for gap in (1, 2, 4) for i in range(len(paths) - gap)][:max_pairs]
    best, chosen = None, None
    for i, j in pairs:
        p0, p1 = match_correspondences(paths[i], paths[j])
        if len(p0) < 30:
            continue
        # A homography explaining nearly everything means no parallax (pure rotation or a flat view).
        _, h_in = cv2.findHomography(p0, p1, cv2.RANSAC, 2.0)
        if h_in is None or float(h_in.mean()) > 0.9:
            continue
        try:
            result = solve_multiview_cameras(p0, p1, intrinsics)
        except (IntegrityError, cv2.error):
            continue
        if result["median_reproj_error_px"] <= 1.5 and (best is None or result["inliers"] > best["inliers"]):
            best, chosen = result, (i, j)
    if best is None:
        return None, "no frame pair had enough matched parallax"
    best["frame_pair"] = list(chosen)
    return best, "multiview_essential"


def assert_diagnostic_cameras_isolated(diag_cameras: list[dict[str, Any]], prod_cameras: list[dict[str, Any]]) -> None:
    """Ensure diagnostic CAM_DIAG_* cameras never collide with or overwrite CAM_PROD_* cameras."""
    prod_ids = {str(c.get("id", "")) for c in prod_cameras}
    for cam in diag_cameras:
        cid = str(cam.get("id", ""))
        if not cid.startswith(DIAG_CAMERA_PREFIX):
            raise SchemaError(f"Diagnostic camera must start with {DIAG_CAMERA_PREFIX!r}: {cid!r}")
        if cam.get("kind") != "diagnostic" or cam.get("locked") is not True:
            raise SchemaError(f"Diagnostic camera {cid!r} must have kind='diagnostic' and locked=True")
        if cid in prod_ids:
            raise IntegrityError(f"Diagnostic camera {cid!r} collides with production camera id")


def _resolve_artifact(root: Path, rel: str) -> Path | None:
    """A project-relative file (video intake) or intake-relative file (still intake), never outside root."""
    root = Path(root).resolve()
    for base in (root, root / "intake"):
        path = (base / rel).resolve()
        if path.is_relative_to(root) and path.is_file():
            return path
    return None


def _is_sha256_hex(val: Any) -> bool:
    return isinstance(val, str) and len(val) == 64 and not (set(val) - set("0123456789abcdef"))


def _check_artifact(row: dict[str, Any], field: str, root: Path | None) -> Path | None:
    rel, digest = row.get("path"), row.get("sha256")
    if not isinstance(rel, str) or not rel:
        raise SchemaError(f"{field}.path is required")
    if not _is_sha256_hex(digest):
        raise SchemaError(f"{field}.sha256 must be a 64-character hex digest")
    if root is None:
        return None
    path = _resolve_artifact(root, rel)
    if path is None:
        raise IntegrityError(f"{field} file is missing or outside the project: {rel}")
    if sha256_file(path) != digest:
        raise IntegrityError(f"{field} SHA-256 mismatch: {rel}")
    return path


def _check_matrix(value: Any, shape: tuple[int, int], field: str) -> None:
    try:
        arr = np.asarray(value, dtype=float)
    except (TypeError, ValueError):
        raise SchemaError(f"{field} must be numeric") from None
    if arr.shape != shape or not np.isfinite(arr).all():
        raise SchemaError(f"{field} must be a finite {shape[0]}x{shape[1]} matrix")


def _check_track(track: dict[str, Any], idx: int, valid_frames: set[int]) -> None:
    tid = track.get("id")
    if not isinstance(tid, str) or not tid.strip():
        raise SchemaError(f"tracks[{idx}].id must be a non-empty string")
    frames = track.get("frames")
    if not isinstance(frames, list):
        raise SchemaError(f"tracks[{idx}].frames must be a list")
    if "point_local" in track:
        pt = track["point_local"]
        if not isinstance(pt, (list, tuple)) or len(pt) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in pt):
            raise SchemaError(f"tracks[{idx}].point_local must be 3 finite numbers")
    if "reproj_error_px" in track:
        err = track["reproj_error_px"]
        if type(err) not in (int, float) or not math.isfinite(err) or err < 0:
            raise SchemaError(f"tracks[{idx}].reproj_error_px must be finite and non-negative")
    seen_fidx: list[int] = []
    for fi, entry in enumerate(frames):
        if type(entry) is int:
            if entry < 0 or (valid_frames and entry not in valid_frames):
                raise IntegrityError(f"tracks[{idx}].frames[{fi}] invalid frame index {entry!r}")
            seen_fidx.append(entry)
        elif isinstance(entry, dict):
            fidx = entry.get("frame_idx")
            if type(fidx) is not int or fidx < 0 or (valid_frames and fidx not in valid_frames):
                raise IntegrityError(f"tracks[{idx}].frames[{fi}].frame_idx invalid: {fidx!r}")
            seen_fidx.append(fidx)
            for key in ("uv", "xy"):
                if key in entry:
                    coords = entry[key]
                    if not isinstance(coords, (list, tuple)) or len(coords) != 2 or not all(type(v) in (int, float) and math.isfinite(v) for v in coords):
                        raise SchemaError(f"tracks[{idx}].frames[{fi}].{key} must be 2 finite numbers")
            if "point" in entry:
                pt = entry["point"]
                if not isinstance(pt, (list, tuple)) or len(pt) != 3 or not all(type(v) in (int, float) and math.isfinite(v) for v in pt):
                    raise SchemaError(f"tracks[{idx}].frames[{fi}].point must be 3 finite numbers")
            if "confidence" in entry:
                conf = entry["confidence"]
                if type(conf) not in (int, float) or not math.isfinite(conf) or not (0.0 <= float(conf) <= 1.0):
                    raise SchemaError(f"tracks[{idx}].frames[{fi}].confidence must be in [0, 1]")
        else:
            raise SchemaError(f"tracks[{idx}].frames[{fi}] must be an int frame_idx or observation dict")
    if len(seen_fidx) != len(set(seen_fidx)):
        raise IntegrityError(f"tracks[{idx}].frames contains duplicate frame indices")


def _check_audio(audio: Any, root: Path | None) -> None:
    if audio is None:
        return
    if not isinstance(audio, dict):
        raise SchemaError("ObservationSet.audio must be an object or null")
    if root is None:
        return
    rel = audio.get("path")
    if isinstance(rel, str) and rel:
        wav_path = _resolve_artifact(root, rel)
        if wav_path is None:
            raise IntegrityError(f"ObservationSet.audio file missing or outside project: {rel}")
        pcm_sha = audio.get("pcm_sha256") or audio.get("sha256")
        if pcm_sha is not None:
            if not _is_sha256_hex(pcm_sha):
                raise SchemaError("ObservationSet.audio.pcm_sha256 must be a 64-character hex digest")
            if sha256_file(wav_path) != pcm_sha:
                raise IntegrityError(f"ObservationSet.audio SHA-256 mismatch: {rel}")
    wa = audio.get("word_alignment")
    if isinstance(wa, dict) and wa.get("report"):
        rep_rel = str(wa["report"])
        rep_path = _resolve_artifact(root, f"intake/{rep_rel}") or _resolve_artifact(root, rep_rel)
        if rep_path is None:
            raise IntegrityError(f"ObservationSet.audio.word_alignment report missing: {rep_rel}")
        rep_sha = wa.get("report_sha256")
        if rep_sha is not None:
            if not _is_sha256_hex(rep_sha):
                raise SchemaError("word_alignment.report_sha256 must be a 64-character hex digest")
            if sha256_file(rep_path) != rep_sha:
                raise IntegrityError(f"word_alignment report SHA-256 mismatch: {rep_rel}")


def _check_perf_capture_ref(ref: Any, root: Path | None) -> None:
    if ref is None:
        return
    if isinstance(ref, str):
        if not ref.strip():
            raise SchemaError("ObservationSet.perf_capture_ref must be non-empty when provided")
        if root is not None:
            path = _resolve_artifact(root, ref)
            if path is None:
                raise IntegrityError(f"perf_capture_ref file missing or outside project: {ref}")
            from .perf_capture import validate_perf_capture

            validate_perf_capture(read_json_strict(path))
    elif isinstance(ref, dict):
        path = _check_artifact(ref, "perf_capture_ref", root)
        if path is not None:
            from .perf_capture import validate_perf_capture

            validate_perf_capture(read_json_strict(path))
    else:
        raise SchemaError("ObservationSet.perf_capture_ref must be a path string, {path, sha256} object, or null")


def _check_records(doc: dict[str, Any], root: Path | None) -> None:
    for key in ("frames", "masks", "cameras", "depth_maps", "tracks"):
        if not isinstance(doc[key], list) or not all(isinstance(r, dict) for r in doc[key]):
            raise SchemaError(f"ObservationSet.{key} must be a list of objects")
    indices = [f.get("frame_idx") for f in doc["frames"]]
    if any(type(i) is not int or i < 0 for i in indices) or indices != sorted(set(indices)):
        raise IntegrityError("Frame indices must be unique, non-negative and increasing")
    valid_frames = set(indices)
    for n, frame in enumerate(doc["frames"]):
        _check_artifact(frame, f"frames[{n}]", root)
    for n, mask in enumerate(doc["masks"]):
        if mask.get("frame_idx") not in valid_frames:
            raise IntegrityError(f"masks[{n}] refers to an unknown frame")
        if not mask.get("subject_id"):
            raise SchemaError(f"masks[{n}].subject_id is required")
        mask_path = _check_artifact(mask, f"masks[{n}]", root)
        if mask_path is not None:
            from visual_asset_engine.reconstruct import validate_mask4

            validate_mask4(mask_path)
    ids = [c.get("id") for c in doc["cameras"]]
    if len(ids) != len(set(ids)):
        raise IntegrityError("Camera ids must be unique")
    for n, cam in enumerate(doc["cameras"]):
        intr = cam.get("intrinsics")
        if not isinstance(intr, dict):
            raise SchemaError(f"cameras[{n}].intrinsics is required")
        values = [intr.get(k) for k in ("fx", "fy", "cx", "cy")]
        if not all(type(v) in (int, float) and math.isfinite(v) for v in values) or min(values[:2]) <= 0:
            raise SchemaError(f"cameras[{n}].intrinsics must be finite with positive focal lengths")
        if cam.get("extrinsics_c2w") is not None:
            _check_matrix(cam["extrinsics_c2w"], (4, 4), f"cameras[{n}].extrinsics_c2w")
    for n, depth in enumerate(doc["depth_maps"]):
        _check_artifact(depth, f"depth_maps[{n}]", root)
    track_ids: set[str] = set()
    for n, track in enumerate(doc["tracks"]):
        _check_track(track, n, valid_frames)
        tid = track["id"]
        if tid in track_ids:
            raise IntegrityError(f"Duplicate track id: {tid!r}")
        track_ids.add(tid)
    _check_audio(doc.get("audio"), root)
    _check_perf_capture_ref(doc.get("perf_capture_ref"), root)
    if root is not None:
        # Independently verify source media SHA-256 when source file resides in the project.
        src_sha = doc.get("source_sha256")
        for manifest_rel, key_name in (("intake/intake_manifest.json", "source"), ("reference.json", "reference")):
            mp = root / manifest_rel
            if mp.is_file():
                try:
                    mdir = read_json_strict(mp)
                    srel = mdir.get(key_name)
                    if isinstance(srel, str) and srel:
                        spath = _resolve_artifact(root, srel)
                        if spath is not None and sha256_file(spath) != src_sha:
                            raise IntegrityError(f"ObservationSet.source_sha256 mismatch against {srel}")
                except SchemaError:
                    pass
                break


def validate_observation_set(doc: dict[str, Any], root: Path | str | None = None) -> dict[str, Any]:
    """Strictly validate an observation-set/v1 document. With ``root``, every record, file and hash too."""
    if not isinstance(doc, dict):
        raise SchemaError("ObservationSet must be a dict")
    if doc.get("schema") != OBSERVATION_SCHEMA:
        raise SchemaError(f"Expected schema {OBSERVATION_SCHEMA!r}, got {doc.get('schema')!r}")
    for key in (
        "project_id",
        "source_sha256",
        "fps",
        "is_vfr",
        "vfr_pts",
        "exif_applied",
        "crop_transform",
        "frames",
        "masks",
        "cameras",
        "depth_maps",
        "tracks",
        "audio",
        "perf_capture_ref",
        "field_tags",
    ):
        if key not in doc:
            raise SchemaError(f"ObservationSet missing required field: {key!r}")

    if not _is_sha256_hex(doc["source_sha256"]):
        raise SchemaError("ObservationSet.source_sha256 must be a 64-character lowercase hex digest")

    parse_fps(doc["fps"])
    validate_crop_transform(doc["crop_transform"])
    if type(doc["exif_applied"]) is not int or doc["exif_applied"] not in range(1, 9):
        raise SchemaError(f"Invalid exif_applied: {doc['exif_applied']!r}")

    # Validate vfr_pts rows are 5-element integer tuples with strictly increasing frame_idx, monotonic PTS, positive durations.
    vfr_rows = doc["vfr_pts"]
    if not isinstance(vfr_rows, list):
        raise SchemaError("ObservationSet.vfr_pts must be a list")
    prev_pts: float | None = None
    prev_fidx: int | None = None
    vfr_frame_indices: set[int] = set()
    for row_i, row in enumerate(vfr_rows):
        if not isinstance(row, list) or len(row) != 5 or any(type(x) is not int for x in row):
            raise SchemaError(
                f"ObservationSet.vfr_pts[{row_i}] must be 5 ints [frame_idx, pts_num, pts_den, dur_num, dur_den]"
            )
        f_idx, p_num, p_den, d_num, d_den = row
        if f_idx < 0 or (prev_fidx is not None and f_idx <= prev_fidx):
            raise IntegrityError(f"ObservationSet.vfr_pts frame_idx non-increasing or negative at row {row_i}")
        if p_den <= 0 or d_den <= 0 or d_num <= 0:
            raise SchemaError(f"ObservationSet.vfr_pts[{row_i}] has non-positive denominator or duration")
        pts_val = p_num / p_den
        if prev_pts is not None and pts_val <= prev_pts:
            raise IntegrityError(f"ObservationSet.vfr_pts non-monotonic at row {row_i}")
        prev_fidx = f_idx
        prev_pts = pts_val
        vfr_frame_indices.add(f_idx)

    if vfr_frame_indices and isinstance(doc.get("frames"), list):
        for n, frame in enumerate(doc["frames"]):
            if isinstance(frame, dict) and type(frame.get("frame_idx")) is int:
                if frame["frame_idx"] not in vfr_frame_indices:
                    raise IntegrityError(f"frames[{n}].frame_idx {frame['frame_idx']} missing from vfr_pts")

    # Validate field_tags cover core keys with valid EpistemicTag (reject legacy "estimated").
    ftags = doc["field_tags"]
    if not isinstance(ftags, dict) or not ftags:
        raise SchemaError("ObservationSet.field_tags must be a non-empty dict")
    # With ``root`` this is the full evidence check; without it, hand-authored sets keep the basic contract.
    required = ("source_sha256", "vfr_pts", "cameras")
    if root is not None:
        required += ("fps", "is_vfr", "exif_applied", "crop_transform", "frames", "masks", "depth_maps",
                     "tracks", "audio", "perf_capture_ref")
    for req_tag in required:
        if req_tag not in ftags:
            raise SchemaError(f"ObservationSet.field_tags missing required key: {req_tag!r}")
    for k, v in ftags.items():
        _check_epistemic_tag(v, field=f"field_tags.{k}")

    if root is not None:
        _check_records(doc, Path(root))

    # Validate masks.
    for m in doc["masks"]:
        if m.get("encoding") != MASK_ENCODING:
            raise SchemaError(f"Mask encoding must be {MASK_ENCODING!r}, got {m.get('encoding')!r}")
        _check_epistemic_tag(m.get("epistemic_tag"), field=f"masks[{m.get('frame_idx')}].epistemic_tag")

    # Validate diagnostic cameras.
    assert_diagnostic_cameras_isolated(doc["cameras"], [])
    for c in doc["cameras"]:
        _check_epistemic_tag(c.get("epistemic_tag"), field=f"cameras[{c.get('id')}].epistemic_tag")

    # Validate depth maps.
    for dm in doc["depth_maps"]:
        _check_epistemic_tag(dm.get("epistemic_tag"), field="depth_maps[].epistemic_tag")

    # Reject any nested legacy "estimated" epistemic_tag anywhere in the bundle.
    def _scan(obj: Any, path: str) -> None:
        if isinstance(obj, dict):
            if "epistemic_tag" in obj:
                _check_epistemic_tag(obj["epistemic_tag"], field=f"{path}.epistemic_tag")
            for k, v in obj.items():
                _scan(v, f"{path}.{k}")
        elif isinstance(obj, list):
            for idx, v in enumerate(obj):
                _scan(v, f"{path}[{idx}]")

    _scan(doc, "observation_set")
    return doc


def export_diag_cameras(obs_doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Return locked CAM_DIAG_* cameras strictly isolated from CAM_PROD_*."""
    validate_observation_set(obs_doc)
    return [dict(c) for c in obs_doc["cameras"]]


def build_observation_set(
    project_dir: Path | str,
    *,
    masks: list[dict[str, Any]] | None = None,
    cameras: list[dict[str, Any]] | None = None,
    depth_maps: list[dict[str, Any]] | None = None,
    tracks: list[dict[str, Any]] | None = None,
    perf_capture_ref: str | None = None,
    write_file: bool = True,
    use_colmap: bool = False,
    baseline_m: float | None = None,
    landmarks: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble and validate an observation-set/v1 bundle from a project's intake outputs."""
    proj = Path(project_dir).resolve()
    manifest_path = proj / "intake" / "intake_manifest.json"
    if manifest_path.is_file():
        manifest = read_json_strict(manifest_path)
    elif (proj / "reference.json").is_file():
        ref = read_json_strict(proj / "reference.json")
        manifest = {
            "project_id": proj.name,
            "source_sha256": ref["sha256"],
            "fps": str(ref.get("fps", "24/1")),
            "is_vfr": bool(ref.get("is_vfr", False)),
            "vfr_pts": ref.get("vfr_pts", []),
            "exif_applied": 1,
            "crop_transform": ref["crop_transform"],
            "frames": [
                {
                    "frame_idx": e["source_frame"],
                    "path": e["path"],
                    "sha256": sha256_file(proj / e["path"]),
                    "reason": "shot_evidence",
                }
                for s in ref.get("shots", [])
                for e in s.get("evidence", [])
                if (proj / e["path"]).is_file()
            ],
            "audio": None,
        }
    else:
        raise SchemaError(f"Missing intake_manifest.json or reference.json in {proj}")

    cam_list = list(cameras) if cameras is not None else []
    if not cam_list and manifest.get("frames"):
        rel_f = str(manifest["frames"][0]["path"])
        first_frame = proj / rel_f
        if not first_frame.is_file():
            first_frame = proj / "intake" / rel_f
        if first_frame.is_file():
            cam_list = [calibrate_single_frame(first_frame, camera_id=f"{DIAG_CAMERA_PREFIX}00")]
            paths = [_resolve_artifact(proj, str(f["path"])) for f in manifest["frames"]]
            if len(paths) > 1 and all(paths):
                solved, _ = solve_cameras_from_frames(paths, cam_list[0]["intrinsics"])
                if solved is not None:
                    cam_list = solved["cameras"]
                    for cam, k in zip(cam_list, solved["frame_pair"]):
                        cam["frame_idx"] = int(manifest["frames"][k]["frame_idx"])
                        cam["translation_scale"] = "arbitrary"

    if use_colmap and cameras is None:
        by_name = {Path(str(f["path"])).name: f for f in manifest["frames"]}
        with tempfile.TemporaryDirectory() as work:
            images = Path(work) / "images"
            images.mkdir()
            for name, f in by_name.items():
                (images / name).write_bytes(_resolve_artifact(proj, str(f["path"])).read_bytes())
            result = run_colmap_optional(images, Path(work) / "out")
        if result["status"] != "ok" or len(result["cameras"]) < 2:
            raise IntegrityError(f"COLMAP was requested but failed: {result.get('reason', 'fewer than 2 cameras')}")
        cam_list = result["cameras"]
        for cam in cam_list:
            cam["frame_idx"] = int(by_name[cam.pop("image")]["frame_idx"])

    if baseline_m is not None:
        solved = [c for c in cam_list if c.get("extrinsics_c2w") is not None]
        if len(solved) < 2 or not baseline_m > 0:
            raise SchemaError("baseline_m must be positive and needs two solved cameras")
        poses = np.array([c["extrinsics_c2w"] for c in solved])
        scale = baseline_m / np.linalg.norm(poses[1, :3, 3] - poses[0, :3, 3])
        poses[:, :3, 3] = poses[0, :3, 3] + (poses[:, :3, 3] - poses[0, :3, 3]) * scale
        for cam, pose in zip(solved, poses):
            cam["extrinsics_c2w"], cam["translation_scale"] = pose.tolist(), "metres"
    if landmarks:
        tracks = [*(tracks or []), *triangulate_actor_landmarks(cam_list, landmarks)]

    doc = {
        "schema": OBSERVATION_SCHEMA,
        "project_id": str(manifest.get("project_id", proj.name)),
        "source_sha256": str(manifest["source_sha256"]),
        "fps": parse_fps(manifest.get("fps", "24/1")).as_str(),
        "is_vfr": bool(manifest.get("is_vfr", False)),
        "vfr_pts": manifest.get("vfr_pts", []),
        "exif_applied": int(manifest.get("exif_applied", 1)),
        "crop_transform": manifest["crop_transform"],
        "frames": [
            {
                "frame_idx": int(f["frame_idx"]),
                "path": str(f["path"]),
                "sha256": str(f["sha256"]),
                "reason": str(f.get("reason", "keyframe")),
            }
            for f in manifest.get("frames", [])
        ],
        "masks": list(masks or []),
        "cameras": cam_list,
        "depth_maps": list(depth_maps or []),
        "tracks": list(tracks or []),
        "audio": manifest.get("audio"),
        "perf_capture_ref": perf_capture_ref,
        "field_tags": {
            "source_sha256": EpistemicTag.OBSERVED.value,
            "fps": EpistemicTag.OBSERVED.value,
            "is_vfr": EpistemicTag.OBSERVED.value,
            "vfr_pts": EpistemicTag.OBSERVED.value,
            "exif_applied": EpistemicTag.OBSERVED.value,
            "crop_transform": EpistemicTag.OBSERVED.value,
            "frames": EpistemicTag.OBSERVED.value,
            "masks": EpistemicTag.INFERRED.value,
            "cameras": EpistemicTag.INFERRED.value,
            "depth_maps": EpistemicTag.INFERRED.value,
            "tracks": EpistemicTag.INFERRED.value,
            "audio": EpistemicTag.OBSERVED.value,
            "perf_capture_ref": EpistemicTag.INFERRED.value,
        },
    }
    validate_observation_set(doc, root=proj)
    if write_file:
        out_path = proj / "intake" / "observation_set.json"
        write_json_atomic(out_path, doc)
    return doc


__all__ = [
    "OBSERVATION_SCHEMA",
    "DIAG_CAMERA_PREFIX",
    "PROD_CAMERA_PREFIX",
    "calibrate_single_frame",
    "make_normalized_depth_candidate",
    "intrinsics_matrix",
    "solve_multiview_cameras",
    "solve_pnp_camera",
    "pose_conditioned_triangulation",
    "run_colmap_optional",
    "match_correspondences",
    "solve_cameras_from_frames",
    "triangulate_actor_landmarks",
    "assert_diagnostic_cameras_isolated",
    "validate_observation_set",
    "export_diag_cameras",
    "build_observation_set",
]
