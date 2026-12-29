"""Objective diagnostic metrics for Stage 1–4 verification (Layer 2).

Metrics are diagnostic leads alongside visual/audio critique packets — never
auto-approving art solely from scalar thresholds, and never rejecting
intentional stylized deviations permitted by ``StyleProfile``.
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree
from skimage.metrics import structural_similarity

from studio_core.io import SchemaError
from studio_core.obj_import import load_obj_mesh
from studio_core.types import finite, need

MASK4_VALUES = (0, 64, 128, 255)


def _as_mask_array(mask: Any, label: str) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim == 3 and arr.shape[2] == 1:
        arr = arr[:, :, 0]
    need(arr.ndim == 2 and arr.size > 0, f"{label} must be a non-empty 2D array", exc=SchemaError)
    return arr


def _validate_gt_mask4(gt: np.ndarray) -> np.ndarray:
    if gt.dtype == np.bool_:
        out = np.where(gt, 255, 0).astype(np.uint8)
        return out
    need(np.issubdtype(gt.dtype, np.integer) or np.all(np.isfinite(gt)), "gt_mask must be finite integer values", exc=SchemaError)
    uniq = set(int(v) for v in np.unique(gt))
    invalid = uniq - set(MASK4_VALUES)
    need(not invalid, f"gt_mask contains invalid mask_0_64_128_255 values: {sorted(invalid)}", exc=SchemaError)
    return gt.astype(np.uint8)


def silhouette_iou_dice(pred_mask: Any, gt_mask: Any) -> dict[str, Any]:
    """Compute IoU & Dice against a 4-value ``mask_0_64_128_255`` ground-truth mask.

    Known background (``0``) stays inside ``valid`` so an all-white mask fails
    instead of scoring ``1.00``. Unknown (``64``) and occluded (``128``) pixels
    are excluded. Returns ``status='empty_support'`` with ``None`` scores when
    support is empty (never ``0.0``).
    """
    pred_raw = _as_mask_array(pred_mask, "pred_mask")
    gt_raw = _as_mask_array(gt_mask, "gt_mask")
    need(pred_raw.shape == gt_raw.shape, f"Mask shape mismatch: {pred_raw.shape} vs {gt_raw.shape}", exc=SchemaError)
    gt = _validate_gt_mask4(gt_raw)
    if pred_raw.dtype == np.bool_:
        pred = np.where(pred_raw, 255, 0).astype(np.uint8)
    else:
        need(np.all(np.isfinite(pred_raw)), "pred_mask must be finite", exc=SchemaError)
        pred = pred_raw

    valid = ~np.isin(gt, (64, 128))
    gt_fg = (gt == 255) & valid
    pred_fg = (pred > 127) & valid
    valid_n = int(valid.sum())
    gt_n = int(gt_fg.sum())
    pred_n = int(pred_fg.sum())
    union_n = int((gt_fg | pred_fg).sum())
    if valid_n == 0 or union_n == 0:
        return {
            "status": "empty_support",
            "iou": None,
            "dice": None,
            "valid_pixels": valid_n,
            "gt_fg_pixels": gt_n,
            "pred_fg_pixels": pred_n,
        }
    inter_n = int((gt_fg & pred_fg).sum())
    return {
        "status": "ok",
        "iou": float(inter_n / union_n),
        "dice": float((2.0 * inter_n) / (gt_n + pred_n)),
        "valid_pixels": valid_n,
        "gt_fg_pixels": gt_n,
        "pred_fg_pixels": pred_n,
    }


def boundary_f_score(pred_mask: Any, gt_mask: Any, bbox_diag_px: float) -> dict[str, Any]:
    """Boundary F-score using 3x3 elliptical morphological gradient and ``tau = max(1, 0.01*diag)``.

    Unknown (``64``) and occluded (``128``) pixels are excluded while known
    background (``0``) remains active.
    """
    pred_raw = _as_mask_array(pred_mask, "pred_mask")
    gt_raw = _as_mask_array(gt_mask, "gt_mask")
    need(pred_raw.shape == gt_raw.shape, f"Mask shape mismatch: {pred_raw.shape} vs {gt_raw.shape}", exc=SchemaError)
    need(finite(bbox_diag_px) and float(bbox_diag_px) > 0.0, "bbox_diag_px must be finite and > 0", exc=SchemaError)

    gt = _validate_gt_mask4(gt_raw)
    pred = np.where(pred_raw, 255, 0).astype(np.uint8) if pred_raw.dtype == np.bool_ else pred_raw
    need(np.all(np.isfinite(pred)), "pred_mask must be finite", exc=SchemaError)

    valid = ~np.isin(gt, (64, 128))
    gt_fg = ((gt == 255) & valid).astype(np.uint8)
    pred_fg = ((pred > 127) & valid).astype(np.uint8)

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    b_gt = ((cv2.dilate(gt_fg, kernel) - cv2.erode(gt_fg, kernel)) > 0) & valid
    b_pred = ((cv2.dilate(pred_fg, kernel) - cv2.erode(pred_fg, kernel)) > 0) & valid
    tau = max(1.0, 0.01 * float(bbox_diag_px))

    if int(valid.sum()) == 0 or int(b_gt.sum()) == 0:
        return {
            "status": "empty_support",
            "f1": None,
            "precision": None,
            "recall": None,
            "tau_px": float(tau),
            "gt_boundary_pixels": int(b_gt.sum()),
            "pred_boundary_pixels": int(b_pred.sum()),
        }
    if int(b_pred.sum()) == 0:
        return {
            "status": "ok",
            "f1": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "tau_px": float(tau),
            "gt_boundary_pixels": int(b_gt.sum()),
            "pred_boundary_pixels": 0,
        }

    dist_to_gt = distance_transform_edt(~b_gt)
    dist_to_pred = distance_transform_edt(~b_pred)
    precision = float(np.mean(dist_to_gt[b_pred] <= tau))
    recall = float(np.mean(dist_to_pred[b_gt] <= tau))
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0.0 else 0.0
    return {
        "status": "ok",
        "f1": float(f1),
        "precision": precision,
        "recall": recall,
        "tau_px": float(tau),
        "gt_boundary_pixels": int(b_gt.sum()),
        "pred_boundary_pixels": int(b_pred.sum()),
    }


def _coerce_landmarks(pred_xy: Any, gt_xy: Any) -> tuple[np.ndarray, np.ndarray, list[str]]:
    if isinstance(pred_xy, dict) and isinstance(gt_xy, dict):
        need(set(pred_xy.keys()) == set(gt_xy.keys()), "Landmark dicts must contain identical keys", exc=SchemaError)
        names = sorted(gt_xy.keys())
        p_arr = np.asarray([pred_xy[k] for k in names], dtype=np.float64)
        g_arr = np.asarray([gt_xy[k] for k in names], dtype=np.float64)
    else:
        need(not isinstance(pred_xy, dict) and not isinstance(gt_xy, dict), "pred_xy and gt_xy must both be dicts or both arrays", exc=SchemaError)
        p_arr = np.asarray(pred_xy, dtype=np.float64)
        g_arr = np.asarray(gt_xy, dtype=np.float64)
        names = [str(i) for i in range(len(g_arr))]
    need(p_arr.ndim == 2 and g_arr.ndim == 2 and p_arr.shape == g_arr.shape and p_arr.shape[1] == 2,
         f"Landmarks must have matching (N, 2) shape, got {p_arr.shape} vs {g_arr.shape}", exc=SchemaError)
    need(p_arr.shape[0] >= 2, "At least 2 landmarks are required", exc=SchemaError)
    need(np.all(np.isfinite(p_arr)) and np.all(np.isfinite(g_arr)), "Landmarks must be finite", exc=SchemaError)
    return p_arr, g_arr, names


def landmark_nme(
    pred_xy: Any,
    gt_xy: Any,
    *,
    mode: str = "bbox",
    bbox_diag_px: float | None = None,
    inter_ocular_px: float | None = None,
    orientation_pair: tuple[int | str, int | str] = (0, 1),
) -> dict[str, Any]:
    """Normalized mean error + signed orientation delta + chirality flip check.

    In ``mode='face'``, explicit positive ``inter_ocular_px`` is mandatory.
    """
    need(mode in ("bbox", "face"), f"Unsupported landmark_nme mode: {mode!r}", exc=SchemaError)
    pred, gt, names = _coerce_landmarks(pred_xy, gt_xy)

    if mode == "face":
        need(inter_ocular_px is not None and finite(inter_ocular_px) and float(inter_ocular_px) > 0.0,
             "mode='face' requires explicit positive finite inter_ocular_px", exc=SchemaError)
        norm_dist = float(inter_ocular_px)
    else:
        if bbox_diag_px is not None:
            need(finite(bbox_diag_px) and float(bbox_diag_px) > 0.0,
                 "bbox_diag_px must be finite and > 0", exc=SchemaError)
            norm_dist = float(bbox_diag_px)
        else:
            span = gt.max(axis=0) - gt.min(axis=0)
            norm_dist = float(np.linalg.norm(span))
            need(norm_dist > 0.0, "Degenerate ground-truth landmarks have zero bounding-box diagonal", exc=SchemaError)

    dists = np.linalg.norm(pred - gt, axis=1)
    nme = float(np.mean(dists) / norm_dist)
    max_err_norm = float(np.max(dists) / norm_dist)

    i_raw, j_raw = orientation_pair
    i = names.index(i_raw) if isinstance(i_raw, str) else int(i_raw)
    j = names.index(j_raw) if isinstance(j_raw, str) else int(j_raw)
    need(0 <= i < len(gt) and 0 <= j < len(gt) and i != j, "Invalid orientation_pair", exc=SchemaError)

    u = gt[j] - gt[i]
    v = pred[j] - pred[i]
    if float(np.linalg.norm(u)) <= 1e-12 or float(np.linalg.norm(v)) <= 1e-12:
        delta_theta_rad = 0.0
    else:
        cross = float(u[0] * v[1] - u[1] * v[0])
        dot = float(u[0] * v[0] + u[1] * v[1])
        delta_theta_rad = float(math.atan2(cross, dot))

    chirality_flipped = False
    if len(gt) >= 3:
        gt_c = gt - gt.mean(axis=0)
        pred_c = pred - pred.mean(axis=0)
        # Rank-2 non-collinear check before declaring reflection chirality.
        if np.linalg.matrix_rank(gt_c, tol=1e-6) >= 2 and np.linalg.matrix_rank(pred_c, tol=1e-6) >= 2:
            cov = gt_c.T @ pred_c
            u_svd, _, vt_svd = np.linalg.svd(cov)
            chirality_flipped = bool(np.linalg.det(u_svd @ vt_svd) < 0.0)

    return {
        "status": "ok",
        "mode": mode,
        "norm_dist_px": norm_dist,
        "nme": nme,
        "max_err_norm": max_err_norm,
        "delta_theta_rad": delta_theta_rad,
        "delta_theta_deg": float(math.degrees(delta_theta_rad)),
        "chirality_flipped": chirality_flipped,
        "landmark_count": int(len(gt)),
    }


def _load_mesh(mesh: Any, label: str) -> tuple[np.ndarray, np.ndarray]:
    if isinstance(mesh, (str, Path)):
        doc = load_obj_mesh(Path(mesh), axis_map="identity")
        verts = np.asarray(doc["verts"], dtype=np.float64)
        faces = np.asarray(doc["faces"], dtype=np.int64)
    elif isinstance(mesh, dict):
        v_raw = mesh["verts"] if "verts" in mesh else mesh.get("vertices")
        f_raw = mesh.get("faces")
        need(v_raw is not None and f_raw is not None, f"{label} dict must contain verts/vertices and faces", exc=SchemaError)
        verts = np.asarray(v_raw, dtype=np.float64)
        faces = np.asarray(f_raw, dtype=np.int64)
    elif isinstance(mesh, (tuple, list)) and len(mesh) == 2:
        verts = np.asarray(mesh[0], dtype=np.float64)
        faces = np.asarray(mesh[1], dtype=np.int64)
    else:
        raise SchemaError(f"Unsupported mesh input for {label}: {type(mesh).__name__}")
    need(verts.ndim == 2 and verts.shape[1] == 3 and len(verts) >= 3, f"{label} vertices must be (V, 3) with V>=3", exc=SchemaError)
    need(faces.ndim == 2 and faces.shape[1] == 3 and len(faces) >= 1, f"{label} faces must be (F, 3) with F>=1", exc=SchemaError)
    need(np.all(np.isfinite(verts)), f"{label} vertices must be finite", exc=SchemaError)
    need(int(faces.min()) >= 0 and int(faces.max()) < len(verts), f"{label} face indices out of range", exc=SchemaError)
    return verts, faces


def _sample_mesh_surface(verts: np.ndarray, faces: np.ndarray, n_samples: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    v0 = verts[faces[:, 0]]
    v1 = verts[faces[:, 1]]
    v2 = verts[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    double_area = np.linalg.norm(cross, axis=1)
    total = float(double_area.sum())
    need(total > 1e-18, "Mesh has zero total surface area", exc=SchemaError)
    probs = double_area / total
    tri_normals = np.zeros_like(cross)
    nz = double_area > 1e-18
    tri_normals[nz] = cross[nz] / double_area[nz, None]
    tri_idx = rng.choice(len(faces), size=n_samples, replace=True, p=probs)
    r1 = np.sqrt(rng.random(n_samples))
    r2 = rng.random(n_samples)
    w0 = (1.0 - r1)[:, None]
    w1 = (r1 * (1.0 - r2))[:, None]
    w2 = (r1 * r2)[:, None]
    pts = w0 * v0[tri_idx] + w1 * v1[tri_idx] + w2 * v2[tri_idx]
    return pts, tri_normals[tri_idx]


def _umeyama_fit(src: np.ndarray, dst: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """Compute similarity transform ``s * R @ src + t ~ dst`` with ``det(R) = +1``."""
    mu_s = src.mean(axis=0)
    mu_d = dst.mean(axis=0)
    s_c = src - mu_s
    d_c = dst - mu_d
    var_s = float(np.mean(np.sum(s_c * s_c, axis=1)))
    if var_s <= 1e-18:
        return 1.0, np.eye(3, dtype=np.float64), mu_d - mu_s
    cov = (d_c.T @ s_c) / float(len(src))
    u, singular, vt = np.linalg.svd(cov)
    sign_vec = np.ones(3, dtype=np.float64)
    if np.linalg.det(u @ vt) < 0.0:
        sign_vec[2] = -1.0
    rot = u @ np.diag(sign_vec) @ vt
    scale = float(np.sum(singular * sign_vec) / var_s)
    trans = mu_d - scale * (rot @ mu_s)
    return scale, rot, trans


def surface_chamfer_hausdorff(
    mesh_a: Any,
    mesh_b: Any,
    *,
    n_samples: int = 10_000,
    seed: int = 0,
    compute_umeyama: bool = True,
) -> dict[str, Any]:
    """Seeded area-weighted bidirectional Chamfer/Hausdorff distances (m) and normal angle (deg).

    Optional Umeyama similarity fit is reported separately under ``umeyama_aligned``
    so scale drift is never hidden behind aligned distances.
    """
    need(type(n_samples) is int and n_samples >= 16, "n_samples must be an int >= 16", exc=SchemaError)
    verts_a, faces_a = _load_mesh(mesh_a, "mesh_a")
    verts_b, faces_b = _load_mesh(mesh_b, "mesh_b")
    rng = np.random.default_rng(int(seed))
    pts_a, nrm_a = _sample_mesh_surface(verts_a, faces_a, n_samples, rng)
    pts_b, nrm_b = _sample_mesh_surface(verts_b, faces_b, n_samples, rng)

    tree_a = cKDTree(pts_a)
    tree_b = cKDTree(pts_b)
    d_ab, idx_ab = tree_b.query(pts_a)
    d_ba, idx_ba = tree_a.query(pts_b)

    chamfer_m = float(0.5 * (np.mean(d_ab) + np.mean(d_ba)))
    all_d = np.concatenate([d_ab, d_ba])
    h95_m = float(np.percentile(all_d, 95))
    h100_m = float(np.max(all_d))

    dots_ab = np.clip(np.abs(np.sum(nrm_a * nrm_b[idx_ab], axis=1)), 0.0, 1.0)
    dots_ba = np.clip(np.abs(np.sum(nrm_b * nrm_a[idx_ba], axis=1)), 0.0, 1.0)
    ang_deg = np.degrees(np.arccos(np.concatenate([dots_ab, dots_ba])))
    median_normal_deg = float(np.median(ang_deg))

    result: dict[str, Any] = {
        "status": "ok",
        "n_samples": n_samples,
        "seed": int(seed),
        "chamfer_m": chamfer_m,
        "hausdorff_95_m": h95_m,
        "hausdorff_100_m": h100_m,
        "median_normal_deg": median_normal_deg,
        "umeyama_aligned": None,
    }
    if compute_umeyama:
        # Estimate similarity (R, t, s) via centroid/RMS scale initialization + 5-step ICP
        # so global scale drift (e.g. 2x mesh) is recovered cleanly without altering raw metrics.
        mu_a = pts_a.mean(axis=0)
        mu_b = pts_b.mean(axis=0)
        rms_a = float(np.sqrt(np.mean(np.sum((pts_a - mu_a) ** 2, axis=1))))
        rms_b = float(np.sqrt(np.mean(np.sum((pts_b - mu_b) ** 2, axis=1))))
        scale = (rms_b / rms_a) if rms_a > 1e-12 else 1.0
        rot = np.eye(3, dtype=np.float64)
        trans = mu_b - scale * mu_a
        pts_a_aligned = (scale * (pts_a @ rot.T)) + trans
        for _ in range(5):
            _, nn_idx = tree_b.query(pts_a_aligned)
            scale, rot, trans = _umeyama_fit(pts_a, pts_b[nn_idx])
            pts_a_aligned = (scale * (pts_a @ rot.T)) + trans
        d_ab_u, _ = tree_b.query(pts_a_aligned)
        d_ba_u, _ = cKDTree(pts_a_aligned).query(pts_b)
        result["umeyama_aligned"] = {
            "scale": float(scale),
            "scale_drift_ratio": float(abs(scale - 1.0)),
            "rotation_3x3": rot.tolist(),
            "translation_m": trans.tolist(),
            "chamfer_m": float(0.5 * (np.mean(d_ab_u) + np.mean(d_ba_u))),
            "hausdorff_95_m": float(np.percentile(np.concatenate([d_ab_u, d_ba_u]), 95)),
        }
    return result


def _optional_lpips() -> dict[str, Any]:
    if importlib.util.find_spec("lpips") is None:
        return {"status": "optional_unavailable", "value": None}
    return {"status": "available_not_computed", "value": None}


def masked_ssim(img_a: Any, img_b: Any, mask: Any = None) -> dict[str, Any]:
    """Masked crop SSIM with ``crop_too_small`` safety when ``min_side < 3``."""
    a = np.asarray(img_a, dtype=np.float64)
    b = np.asarray(img_b, dtype=np.float64)
    need(a.shape == b.shape and a.ndim in (2, 3), f"Image shapes must match (2D/3D), got {a.shape} vs {b.shape}", exc=SchemaError)
    need(np.all(np.isfinite(a)) and np.all(np.isfinite(b)), "Images must be finite", exc=SchemaError)

    if mask is None:
        m_bool = np.ones(a.shape[:2], dtype=bool)
    else:
        m_raw = _as_mask_array(mask, "mask")
        need(m_raw.shape == a.shape[:2], f"Mask shape {m_raw.shape} does not match image {a.shape[:2]}", exc=SchemaError)
        m_bool = m_raw > 0

    ys, xs = np.nonzero(m_bool)
    if len(ys) == 0:
        return {"status": "empty_support", "ssim": None, "min_side": 0, "lpips": _optional_lpips()}

    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    crop_a = a[y0:y1, x0:x1]
    crop_b = b[y0:y1, x0:x1]
    crop_m = m_bool[y0:y1, x0:x1]
    min_side = min(crop_a.shape[0], crop_a.shape[1])
    if min_side < 3:
        return {"status": "crop_too_small", "ssim": None, "min_side": int(min_side), "lpips": _optional_lpips()}

    win_size = min(7, min_side if min_side % 2 == 1 else min_side - 1)
    max_val = max(float(a.max()), float(b.max()))
    min_val = min(float(a.min()), float(b.min()))
    if min_val >= 0.0 and max_val <= 1.0:
        data_range = 1.0
    elif min_val >= 0.0 and max_val <= 255.0:
        data_range = 255.0
    else:
        data_range = max(1e-6, max_val - min_val)

    channel_axis = -1 if crop_a.ndim == 3 else None
    _, ssim_map = structural_similarity(
        crop_a,
        crop_b,
        win_size=win_size,
        data_range=data_range,
        channel_axis=channel_axis,
        full=True,
    )
    if ssim_map.ndim == 3:
        ssim_2d = ssim_map.mean(axis=2)
    else:
        ssim_2d = ssim_map
    return {
        "status": "ok",
        "ssim": float(np.mean(ssim_2d[crop_m])),
        "min_side": int(min_side),
        "win_size": int(win_size),
        "crop_bbox_yxhw": [y0, x0, y1 - y0, x1 - x0],
        "lpips": _optional_lpips(),
    }


def rig_contact_metrics(
    rig_report: dict[str, Any],
    stride_m: float,
    limb_m: float,
    *,
    mode: str = "test",
) -> dict[str, Any]:
    """Validate rig weight sums, stance-foot drift, hover/penetration, bend ratio & eye visibility."""
    need(isinstance(rig_report, dict), "rig_report must be a dict", exc=SchemaError)
    need(mode in ("test", "export"), f"Invalid mode: {mode!r}", exc=SchemaError)
    need(finite(stride_m) and float(stride_m) > 0.0, "stride_m must be finite and > 0", exc=SchemaError)
    need(finite(limb_m) and float(limb_m) > 0.0, "limb_m must be finite and > 0", exc=SchemaError)

    weight_tol = 1e-3 if mode == "test" else 1e-5
    drift_tol_m = min(0.005, 0.01 * float(stride_m))
    contact_tol_m = 0.005 * float(limb_m)

    checks: dict[str, bool] = {}
    failures: list[str] = []

    if "weight_sum_err" in rig_report:
        val = float(rig_report["weight_sum_err"])
        ok = math.isfinite(val) and abs(val) <= weight_tol
        checks["weight_sum"] = ok
        if not ok:
            failures.append(f"weight_sum_err={val:.3e} exceeds {weight_tol:.1e}")
    if "foot_drift_m" in rig_report:
        val = float(rig_report["foot_drift_m"])
        ok = math.isfinite(val) and val < 0.005 and val <= 0.01 * float(stride_m)
        checks["foot_drift"] = ok
        if not ok:
            failures.append(f"foot_drift_m={val:.4f} exceeds min(0.005, 0.01*stride={0.01 * float(stride_m):.4f})")
    if "hover_m" in rig_report:
        val = float(rig_report["hover_m"])
        ok = math.isfinite(val) and val <= contact_tol_m
        checks["hover"] = ok
        if not ok:
            failures.append(f"hover_m={val:.4f} exceeds 0.5% limb ({contact_tol_m:.4f})")
    if "penetration_m" in rig_report:
        val = float(rig_report["penetration_m"])
        ok = math.isfinite(val) and val <= contact_tol_m
        checks["penetration"] = ok
        if not ok:
            failures.append(f"penetration_m={val:.4f} exceeds 0.5% limb ({contact_tol_m:.4f})")
    if "min_bend_ratio" in rig_report:
        val = float(rig_report["min_bend_ratio"])
        ok = math.isfinite(val) and val >= 0.72
        checks["bend_ratio"] = ok
        if not ok:
            failures.append(f"min_bend_ratio={val:.3f} below 0.72")
    if "eye_occluded" in rig_report:
        ok = rig_report["eye_occluded"] is False
        checks["eye_visibility"] = ok
        if not ok:
            failures.append("eyeball is occluded")

    need(bool(checks), "rig_report must include at least one measurable field", exc=SchemaError)
    return {
        "status": "ok",
        "passed": len(failures) == 0,
        "mode": mode,
        "tolerances": {
            "weight_sum_tol": weight_tol,
            "foot_drift_max_m": drift_tol_m,
            "hover_penetration_max_m": contact_tol_m,
            "min_bend_ratio": 0.72,
        },
        "checks": checks,
        "failures": failures,
    }


def check_non_primitive_organic(
    vertices: Any,
    faces: Any,
    *,
    min_vertices: int = 128,
    min_primitive_residual: float = 0.04,
) -> dict[str, Any]:
    """Reject raw box/cube or pure ellipsoid/sphere proxies impersonating sculpted organic heroes."""
    verts, tris = _load_mesh((vertices, faces), "organic_mesh")
    v_count = int(len(verts))
    centered = verts - verts.mean(axis=0)
    lo = verts.min(axis=0)
    hi = verts.max(axis=0)
    span = hi - lo
    diag = float(np.linalg.norm(span))
    need(diag > 1e-9, "Degenerate zero-size mesh", exc=SchemaError)

    # Normalized distance to best-fit axis-aligned ellipsoid.
    semi = np.maximum(span * 0.5, 1e-6)
    ellip_r = np.linalg.norm(centered / semi, axis=1)
    ellipsoid_residual = float(np.std(ellip_r))

    # Normalized distance to axis-aligned bounding box shell.
    d_lo = np.abs(verts - lo)
    d_hi = np.abs(hi - verts)
    d_box = np.min(np.concatenate([d_lo, d_hi], axis=1), axis=1) / diag
    box_residual = float(np.mean(d_box))

    reasons: list[str] = []
    if v_count < min_vertices:
        reasons.append(f"vertex_count={v_count} < {min_vertices} (raw primitive density)")
    if ellipsoid_residual < min_primitive_residual:
        reasons.append(f"ellipsoid_residual={ellipsoid_residual:.4f} < {min_primitive_residual:.4f} (unsculpted sphere/ellipsoid)")
    if box_residual < min_primitive_residual * 0.5:
        reasons.append(f"box_residual={box_residual:.4f} < {min_primitive_residual * 0.5:.4f} (raw box/cube shell)")
    return {
        "status": "ok",
        "passed": len(reasons) == 0,
        "vertex_count": v_count,
        "face_count": int(len(tris)),
        "ellipsoid_residual": ellipsoid_residual,
        "box_residual": box_residual,
        "reasons": reasons,
    }


def detect_baked_albedo_lighting(
    albedo_rgb: Any,
    *,
    max_grad_corr: float = 0.65,
    max_luma_span: float = 0.35,
) -> dict[str, Any]:
    """Detect baked frontal/directional light falloff across an albedo texture."""
    arr = np.asarray(albedo_rgb, dtype=np.float64)
    need(arr.ndim in (2, 3) and arr.shape[0] >= 4 and arr.shape[1] >= 4, "albedo_rgb must be >= 4x4 image", exc=SchemaError)
    need(np.all(np.isfinite(arr)), "albedo_rgb must be finite", exc=SchemaError)
    if arr.max() > 1.0:
        arr = arr / 255.0
    if arr.ndim == 3:
        luma = 0.2126 * arr[:, :, 0] + 0.7152 * arr[:, :, 1] + 0.0722 * arr[:, :, 2]
    else:
        luma = arr

    h, w = luma.shape
    yy, xx = np.mgrid[0:h, 0:w]
    xn = (xx / max(w - 1, 1)) - 0.5
    yn = (yy / max(h - 1, 1)) - 0.5
    rad = np.sqrt(xn * xn + yn * yn)
    y_flat = luma.ravel()
    y_var = float(np.var(y_flat))
    span = float(np.percentile(y_flat, 95) - np.percentile(y_flat, 5))

    if y_var <= 1e-8:
        return {"status": "ok", "baked_lighting_detected": False, "linear_r2": 0.0, "radial_r2": 0.0, "luma_span": span}

    # Linear ramp fit (directional key baked across texture)
    design = np.column_stack([np.ones(h * w), xn.ravel(), yn.ravel()])
    beta, _, _, _ = np.linalg.lstsq(design, y_flat, rcond=None)
    pred = design @ beta
    linear_r2 = float(max(0.0, 1.0 - np.var(y_flat - pred) / y_var))

    # Radial hotspot fit (frontal flash / spotlight baked into albedo)
    r_design = np.column_stack([np.ones(h * w), rad.ravel()])
    r_beta, _, _, _ = np.linalg.lstsq(r_design, y_flat, rcond=None)
    r_pred = r_design @ r_beta
    radial_r2 = float(max(0.0, 1.0 - np.var(y_flat - r_pred) / y_var))

    max_r2 = max(linear_r2, radial_r2)
    detected = bool(max_r2 >= max_grad_corr and span >= max_luma_span)
    return {
        "status": "ok",
        "baked_lighting_detected": detected,
        "linear_r2": linear_r2,
        "radial_r2": radial_r2,
        "luma_span": span,
    }
