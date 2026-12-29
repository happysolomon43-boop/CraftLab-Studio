"""Evidence-based foreground extraction and calibrated silhouette visual hulls."""
from pathlib import Path
import math, tempfile, os
import numpy as np
import cv2
from PIL import Image
from reference_engine.common import digest, write
from studio_core.io import write_json_atomic


def foreground(source,output,tolerance=30):
    """Background-colour initialization from border; GrabCut refines ambiguous pixels.
    Assumes an approximately uniform border/background. Returns an RGBA cutout.
    """
    if type(tolerance) not in (int,float) or not 1<=tolerance<=120:raise ValueError('Invalid background tolerance')
    from .images import load_image
    im=np.asarray(load_image(source));h,w=im.shape[:2]
    if min(h,w)<16:raise ValueError('Image too small')
    lab=cv2.cvtColor(im[:,:,:3],cv2.COLOR_RGB2LAB).astype(float)
    border=np.concatenate([lab[:2].reshape(-1,3),lab[-2:].reshape(-1,3),lab[:,:2].reshape(-1,3),lab[:,-2:].reshape(-1,3)])
    bg=np.median(border,axis=0);distance=np.linalg.norm(lab-bg,axis=2)
    if np.percentile(np.linalg.norm(border-bg,axis=1),90)>tolerance:raise ValueError('Background border is not uniform; use a manual mask')
    m=np.full((h,w),cv2.GC_PR_BGD,np.uint8);m[distance>tolerance]=cv2.GC_PR_FGD;m[distance>2*tolerance]=cv2.GC_FGD
    m[[0,-1],:]=cv2.GC_BGD;m[:,[0,-1]]=cv2.GC_BGD;m[im[:,:,3]==0]=cv2.GC_BGD
    if not np.any(m==cv2.GC_FGD):raise ValueError('No reliable foreground seed; use a reviewed mask')
    cv2.grabCut(cv2.cvtColor(im,cv2.COLOR_RGBA2BGR),m,None,np.zeros((1,65)),np.zeros((1,65)),5,cv2.GC_INIT_WITH_MASK)
    alpha=np.where((m==cv2.GC_FGD)|(m==cv2.GC_PR_FGD),im[:,:,3],0).astype(np.uint8)
    if not np.any(alpha):raise ValueError('No foreground recovered')
    result=im.copy();result[:,:,3]=alpha;out=Path(output)
    if out.exists() or out.suffix.lower()!='.png':raise ValueError('Choose unused PNG output')
    out.parent.mkdir(parents=True,exist_ok=True);Image.fromarray(result).save(out)
    return {'output':str(out),'source_sha256':digest(source),'foreground_fraction':float(np.count_nonzero(alpha)/alpha.size),'requires_review':True}


def hull(recipe,base,output):
    """Intersect calibrated binary silhouettes in a bounded voxel grid. OBJ is Z-up.
    This reconstructs the visual hull, not concave/occluded surface detail or texture.
    """
    from rigging_engine.solve import array
    lo=array(recipe['min'],(3,),'bounds min');hi=array(recipe['max'],(3,),'bounds max');n=recipe.get('resolution',32)
    if np.any(hi<=lo) or type(n) is not int or not 8<=n<=64:raise ValueError('Invalid hull bounds/resolution')
    views=recipe['views']
    if not isinstance(views,list) or not 2<=len(views)<=16:raise ValueError('Need 2..16 calibrated silhouettes')
    step=(hi-lo)/n;indices=np.indices((n,n,n)).reshape(3,-1).T;points=lo+(indices+.5)*step;keep=np.ones(len(points),bool);hashes=[]
    base=Path(base).resolve()
    for v in views:
        path=(base/v['mask']).resolve()
        if not path.is_relative_to(base):raise ValueError('Mask escapes recipe directory')
        with Image.open(path) as im:
            if max(im.size)>8192:raise ValueError('Mask too large')
            mask=np.asarray(im.getchannel('A') if 'A' in im.getbands() else im.convert('L'))>127
        h,w=mask.shape;P=array(v['projection'],(3,4),'camera matrix');q=np.c_[points,np.ones(len(points))]@P.T
        front=q[:,2]>1e-8;xy=np.zeros((len(q),2));xy[front]=q[front,:2]/q[front,2:];xy=np.floor(xy+.5).astype(int);x,y=xy.T
        valid=front&(x>=0)&(x<w)&(y>=0)&(y<h);inside=np.zeros(len(points),bool);inside[valid]=mask[y[valid],x[valid]];keep&=inside;hashes.append(digest(path))
    occupancy=keep.reshape(n,n,n)
    if not keep.any():raise ValueError('No common silhouette volume; inspect calibration')
    out,vertices,faces=write_occupancy(occupancy,lo,hi,output)
    return {'output':str(out),'mesh_sha256':digest(out),'mask_sha256':hashes,'occupied_voxels':int(keep.sum()),'vertices':len(vertices),'triangles':len(faces),'requires_review':True,'limits':'Silhouette visual hull; no invisible concavities or recovered UV texture.'}


def write_occupancy(occupancy,lo,hi,output):
    """Publish a bounded cubic occupancy array as triangulated outward-facing OBJ."""
    occupancy=np.asarray(occupancy,dtype=bool);n=occupancy.shape[0];lo=np.asarray(lo,float);hi=np.asarray(hi,float)
    if occupancy.shape!=(n,n,n) or not 8<=n<=64 or not occupancy.any() or lo.shape!=(3,) or hi.shape!=(3,) or not np.isfinite(np.r_[lo,hi]).all() or np.any(hi<=lo):raise ValueError("Invalid occupancy volume")
    step=(hi-lo)/n
    # Exposed voxel faces only, outward winding. Shared vertices are deduplicated.
    faces=[];vertices=[];lookup={};directions=[((-1,0,0),[(0,0,0),(0,0,1),(0,1,1),(0,1,0)]),((1,0,0),[(1,0,0),(1,1,0),(1,1,1),(1,0,1)]),((0,-1,0),[(0,0,0),(1,0,0),(1,0,1),(0,0,1)]),((0,1,0),[(0,1,0),(0,1,1),(1,1,1),(1,1,0)]),((0,0,-1),[(0,0,0),(0,1,0),(1,1,0),(1,0,0)]),((0,0,1),[(0,0,1),(1,0,1),(1,1,1),(0,1,1)])]
    for i in np.argwhere(occupancy):
        for offset,corners in directions:
            j=i+offset
            if np.all((j>=0)&(j<n)) and occupancy[tuple(j)]:continue
            ids=[]
            for corner in corners:
                k=tuple(i+corner)
                if k not in lookup:lookup[k]=len(vertices)+1;vertices.append(lo+np.array(k)*step)
                ids.append(lookup[k])
            faces.extend([(ids[0],ids[1],ids[2]),(ids[0],ids[2],ids[3])])
    if len(faces)>60000:raise ValueError('Hull exceeds native import budget; lower resolution')
    out=Path(output)
    if out.exists() or out.suffix.lower()!='.obj':raise ValueError('Choose unused OBJ output')
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x',encoding='utf8') as f:
        for v in vertices:f.write('v '+' '.join(format(float(x),'.9g') for x in v)+'\n')
        for face in faces:f.write('f '+' '.join(map(str,face))+'\n')
    return out,vertices,faces


# ---- P03.3: 4-Value Mask Encoding, Surface Protection & SAM 2 IPC ----

MASK_BACKGROUND = 0
MASK_UNKNOWN = 64
MASK_OCCLUDED = 128
MASK_FOREGROUND = 255
VALID_MASK_VALUES = frozenset((MASK_BACKGROUND, MASK_UNKNOWN, MASK_OCCLUDED, MASK_FOREGROUND))
MASK_ENCODING = "mask_0_64_128_255"


def validate_mask4(mask_or_path):
    """Validate a single-channel uint8 mask contains strictly {0, 64, 128, 255}."""
    from studio_core.io import SchemaError

    if isinstance(mask_or_path, (str, os.PathLike)):
        p = Path(mask_or_path)
        with Image.open(p) as im:
            if im.mode != "L":
                raise SchemaError(f"4-value mask must be single-channel 'L' PNG, got mode {im.mode!r}: {p}")
            arr = np.asarray(im, dtype=np.uint8)
    else:
        arr = np.asarray(mask_or_path)
        if arr.ndim != 2 or arr.dtype != np.uint8:
            raise SchemaError(f"4-value mask must be 2D uint8 array, got shape={arr.shape} dtype={arr.dtype}")

    unique = set(int(v) for v in np.unique(arr))
    invalid = sorted(unique - VALID_MASK_VALUES)
    if invalid:
        raise SchemaError(
            f"Invalid values in {MASK_ENCODING} mask: {invalid} (allowed: {sorted(VALID_MASK_VALUES)})",
            details={"invalid_values": invalid, "encoding": MASK_ENCODING},
        )
    return arr


def save_mask4(mask, output):
    """Validate and save a lossless single-channel 'L' PNG 4-value mask with stats."""
    arr = validate_mask4(mask)
    out = Path(output)
    if out.suffix.lower() != ".png":
        raise ValueError("4-value mask output must be a lossless .png file")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.name}.{os.getpid()}.tmp.png")
    try:
        Image.fromarray(arr, mode="L").save(tmp, format="PNG")
        os.replace(tmp, out)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    total = float(arr.size) if arr.size else 1.0
    return {
        "path": str(out),
        "sha256": digest(out),
        "encoding": MASK_ENCODING,
        "size": [int(arr.shape[1]), int(arr.shape[0])],
        "coverage_background": float(np.count_nonzero(arr == MASK_BACKGROUND) / total),
        "coverage_unknown": float(np.count_nonzero(arr == MASK_UNKNOWN) / total),
        "coverage_occluded": float(np.count_nonzero(arr == MASK_OCCLUDED) / total),
        "coverage_visible": float(np.count_nonzero(arr == MASK_FOREGROUND) / total),
    }


def mask4_iou(pred_mask, gt_mask):
    """Compute foreground IoU using 4-value semantics.

    Known background (0) in GT counts toward the union (false positives are penalized).
    Unknown (64) and occluded/ambiguous (128) pixels in GT are excluded from scoring.
    """
    pred = validate_mask4(pred_mask)
    gt = validate_mask4(gt_mask)
    if pred.shape != gt.shape:
        raise ValueError(f"Mask shape mismatch: pred={pred.shape} vs gt={gt.shape}")
    scored = (gt == MASK_BACKGROUND) | (gt == MASK_FOREGROUND)
    # Also exclude pixels the predictor explicitly marks unknown (64) only if GT is not known bg/fg?
    # Keep GT known background/foreground strictly scored so predicting 64 cannot cheat IoU.
    pred_fg = (pred == MASK_FOREGROUND) & scored
    gt_fg = (gt == MASK_FOREGROUND) & scored
    intersection = int(np.count_nonzero(pred_fg & gt_fg))
    union = int(np.count_nonzero(pred_fg | gt_fg))
    fp_on_bg = int(np.count_nonzero((pred == MASK_FOREGROUND) & (gt == MASK_BACKGROUND)))
    fn_on_fg = int(np.count_nonzero((pred != MASK_FOREGROUND) & (gt == MASK_FOREGROUND)))
    ignored = int(np.count_nonzero(~scored))
    iou = float(intersection / union) if union > 0 else (1.0 if int(np.count_nonzero(gt_fg)) == 0 else 0.0)
    pred_pos = intersection + fp_on_bg
    gt_pos = intersection + fn_on_fg
    precision = float(intersection / pred_pos) if pred_pos > 0 else (1.0 if gt_pos == 0 else 0.0)
    recall = float(intersection / gt_pos) if gt_pos > 0 else (1.0 if pred_pos == 0 else 0.0)
    dice = float(2 * intersection / (pred_pos + gt_pos)) if (pred_pos + gt_pos) > 0 else (1.0 if gt_pos == 0 else 0.0)
    return {
        "iou": iou,
        "dice": dice,
        "precision": precision,
        "recall": recall,
        "intersection": intersection,
        "union": union,
        "false_positives_on_known_bg": fp_on_bg,
        "false_negatives_on_known_fg": fn_on_fg,
        "ignored_unknown_or_occluded": ignored,
        "encoding": MASK_ENCODING,
    }


def rasterize_polygon_mask(size, polygons, *, base_mask=None, value=MASK_FOREGROUND):
    """Rasterize authored polygon/stroke coordinates into a 4-value mask."""
    from studio_core.io import SchemaError

    if value not in VALID_MASK_VALUES:
        raise SchemaError(f"Invalid mask fill value: {value}")
    w, h = int(size[0]), int(size[1])
    if base_mask is not None:
        arr = validate_mask4(base_mask).copy()
        if arr.shape != (h, w):
            raise ValueError(f"base_mask shape {arr.shape} does not match ({h}, {w})")
    else:
        arr = np.full((h, w), MASK_BACKGROUND, dtype=np.uint8)
    for poly in polygons:
        if isinstance(poly, dict) and poly.get("type") in ("Polygon", "MultiPolygon"):
            gtype = poly["type"]
            coords = poly.get("coordinates") or []
            rings_groups = [coords] if gtype == "Polygon" else coords
            for rings in rings_groups:
                if not rings:
                    continue
                outer = np.asarray(rings[0], dtype=np.int32).reshape(-1, 1, 2)
                if len(outer) >= 3:
                    cv2.fillPoly(arr, [outer], int(value))
                for hole in rings[1:]:
                    hpts = np.asarray(hole, dtype=np.int32).reshape(-1, 1, 2)
                    if len(hpts) >= 3:
                        cv2.fillPoly(arr, [hpts], int(MASK_BACKGROUND))
            continue
        pts = np.asarray(poly, dtype=np.int32).reshape(-1, 1, 2)
        if len(pts) >= 3:
            cv2.fillPoly(arr, [pts], int(value))
        elif len(pts) == 2:
            cv2.line(arr, tuple(pts[0, 0]), tuple(pts[1, 0]), int(value), thickness=2)
    return validate_mask4(arr)


def build_protected_mask(image_or_arr, mask4=None, *, thin_px=3, low_contrast_thresh=18.0):
    """Detect protected regions: thin strokes (<= thin_px), low-contrast markings, interior holes, border contacts."""
    if isinstance(image_or_arr, (str, os.PathLike)):
        with Image.open(image_or_arr) as im:
            rgba = np.asarray(im.convert("RGBA"))
    else:
        arr = np.asarray(image_or_arr)
        if arr.ndim == 2:
            rgba = np.dstack([arr, arr, arr, np.full_like(arr, 255)])
        elif arr.shape[2] == 3:
            rgba = np.dstack([arr, np.full(arr.shape[:2], 255, dtype=np.uint8)])
        else:
            rgba = arr
    h, w = rgba.shape[:2]
    gray = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2GRAY)
    protected = np.zeros((h, w), dtype=np.uint8)
    reasons = []

    # 1. Border contact pixels (1 px frame boundary).
    protected[[0, h - 1], :] = 1
    protected[:, [0, w - 1]] = 1
    reasons.append("frame_border_contact")

    # 2. Thin structural boundaries via distance transform (<= thin_px stroke width).
    edges = cv2.Canny(gray, 50, 150)
    if np.any(edges):
        dist = cv2.distanceTransform((edges > 0).astype(np.uint8), cv2.DIST_L2, 3)
        thin = (edges > 0) & (dist <= float(thin_px))
        if np.any(thin):
            protected[thin] = 1
            reasons.append(f"thin_boundary_{int(thin_px)}px")

    # 3. Low-contrast surface/coat markings (non-trivial local contrast below threshold).
    blur = cv2.GaussianBlur(gray.astype(np.float32), (5, 5), 1.0)
    local_diff = np.abs(gray.astype(np.float32) - blur)
    low_contrast = (local_diff >= 3.0) & (local_diff <= float(low_contrast_thresh))
    if np.any(low_contrast):
        protected[low_contrast] = 1
        reasons.append("low_contrast_coat")

    # 4. Interior transparent holes.
    holes = (rgba[:, :, 3] == 0).astype(np.uint8)
    if np.any(holes):
        n_cc, lab, stats, _ = cv2.connectedComponentsWithStats(holes, 8)
        found_hole = False
        for i in range(1, n_cc):
            x, y, bw, bh, _ = stats[i]
            if x > 0 and y > 0 and x + bw < w and y + bh < h:
                protected[lab == i] = 1
                found_hole = True
        if found_hole:
            reasons.append("interior_hole")

    if mask4 is not None:
        m = validate_mask4(mask4)
        occ = m == MASK_OCCLUDED
        if np.any(occ):
            protected[occ] = 1
            reasons.append("occluded_boundary")

    return protected, reasons


def run_sam2_subprocess(
    frames_dir,
    frame_indices,
    prompts,
    out_masks_dir,
    *,
    worker_module=None,
    timeout_s=120.0,
    memory_budget_bytes=None,
):
    """Run optional SAM 2 segmentation strictly in an isolated subprocess under resource_broker.

    Never imports torch/sam2 in-process. Returns ``status='skipped'`` when unavailable.
    """
    import importlib.util
    import sys
    import time
    from studio_core.io import write_json_atomic, read_json_strict

    out_dir = Path(out_masks_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    mod = worker_module or os.environ.get("STUDIO_SAM2_WORKER_MODULE")
    if not mod or importlib.util.find_spec(mod.split(".")[0]) is None:
        return {
            "schema": "sam2-mask-receipt/v1",
            "status": "skipped",
            "reason": "sam2_unavailable",
            "masks": [],
        }

    job_dir = out_dir / ".sam2_job"
    job_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = job_dir / "manifest.json"
    prompts_path = job_dir / "prompts.json"
    frame_hashes: dict[str, str] = {}
    fdir = Path(frames_dir)
    for fi in frame_indices:
        cand = fdir / f"frame_{int(fi):06d}.png"
        if cand.is_file():
            frame_hashes[str(int(fi))] = digest(cand)
    manifest = {
        "schema": "sam2-mask-job/v1",
        "frames_dir": str(frames_dir),
        "frame_indices": [int(i) for i in frame_indices],
        "frame_sha256": frame_hashes,
        "prompts": list(prompts),
        "out_masks_dir": str(out_dir),
        "encoding": MASK_ENCODING,
        "timeout_s": float(timeout_s),
    }
    write_json_atomic(prompts_path, {"prompts": list(prompts)})
    prompt_sha = digest(prompts_path)
    manifest["prompt_sha256"] = prompt_sha
    write_json_atomic(manifest_path, manifest)

    from production_engine.runtime.resource_broker import ResourceBroker
    from studio_core.io import ResourceLimitError, SubprocessFailureError

    broker = ResourceBroker()
    est_bytes = int(memory_budget_bytes) if memory_budget_bytes is not None else 512 * 1024 * 1024
    cmd = [
        sys.executable,
        "-m",
        mod,
        "--input-manifest",
        str(manifest_path),
        "--prompts-json",
        str(prompts_path),
        "--out-masks-dir",
        str(out_dir),
        "--timeout-s",
        str(float(timeout_s)),
    ]
    t0 = time.monotonic()
    try:
        proc_res = broker.run_subprocess(
            cmd,
            project_dir=out_dir,
            job_id=f"sam2_{os.getpid()}",
            est_bytes=est_bytes,
            timeout_s=float(timeout_s),
            capture_output=True,
        )
    except (ResourceLimitError, SubprocessFailureError) as exc:
        return {
            "schema": "sam2-mask-receipt/v1",
            "status": "error",
            "reason": str(exc)[:400],
            "masks": [],
            "elapsed_s": round(time.monotonic() - t0, 4),
        }
    elapsed = round(time.monotonic() - t0, 4)
    if proc_res.get("returncode", 0) != 0:
        return {
            "schema": "sam2-mask-receipt/v1",
            "status": "error",
            "reason": str(proc_res.get("stderr") or proc_res.get("stdout") or f"exit {proc_res.get('returncode')}")[:400],
            "masks": [],
            "elapsed_s": elapsed,
        }
    receipt_path = out_dir / "sam2_receipt.json"
    if not receipt_path.is_file():
        return {
            "schema": "sam2-mask-receipt/v1",
            "status": "error",
            "reason": "missing_sam2_receipt",
            "masks": [],
            "elapsed_s": elapsed,
        }
    receipt = read_json_strict(receipt_path)
    return validate_sam2_receipt(
        receipt,
        root=out_dir,
        expected_prompt_sha256=prompt_sha,
        expected_frame_sha256=frame_hashes or None,
    )


def validate_sam2_receipt(
    receipt,
    root=None,
    *,
    expected_prompt_sha256=None,
    expected_frame_sha256=None,
):
    """Strictly validate a sam2-mask-receipt/v1 payload and every referenced 4-value mask PNG."""
    from studio_core.io import SchemaError, IntegrityError

    if not isinstance(receipt, dict):
        raise SchemaError("SAM 2 receipt must be a dict")
    if receipt.get("schema") != "sam2-mask-receipt/v1":
        raise SchemaError(f"Expected schema 'sam2-mask-receipt/v1', got {receipt.get('schema')!r}")
    status = receipt.get("status")
    if status not in ("ok", "skipped", "error"):
        raise SchemaError(f"Invalid sam2 receipt status: {status!r}")
    masks = receipt.get("masks")
    if not isinstance(masks, list):
        raise SchemaError("SAM 2 receipt 'masks' must be a list")
    if status == "ok":
        if expected_prompt_sha256 is not None and receipt.get("prompt_sha256") != expected_prompt_sha256:
            raise IntegrityError("SAM 2 receipt prompt_sha256 mismatch or missing")
        for entry in masks:
            if not isinstance(entry, dict) or "path" not in entry:
                raise SchemaError(f"Invalid SAM 2 mask entry: {entry!r}")
            mp = Path(entry["path"])
            sha = entry.get("sha256")
            if not isinstance(sha, str) or len(sha) != 64:
                raise SchemaError(f"SAM 2 mask entry needs a SHA-256: {mp}")
            fidx = entry.get("frame_idx")
            if type(fidx) is not int:
                raise SchemaError(f"SAM 2 mask entry needs an integer frame_idx: {mp}")
            if "subject_id" in entry and (not isinstance(entry["subject_id"], str) or not entry["subject_id"].strip()):
                raise SchemaError(f"SAM 2 mask entry has invalid subject_id: {mp}")
            if expected_frame_sha256 is not None and str(fidx) in expected_frame_sha256:
                got_fsha = entry.get("source_image_sha256") or entry.get("frame_sha256")
                if got_fsha != expected_frame_sha256[str(fidx)]:
                    raise IntegrityError(f"SAM 2 mask entry source frame hash mismatch for frame {fidx}")
            if expected_prompt_sha256 is not None and "prompt_sha256" in entry:
                if entry["prompt_sha256"] != expected_prompt_sha256:
                    raise IntegrityError(f"SAM 2 mask entry prompt_sha256 mismatch for frame {fidx}")
            if mp.is_symlink() or (root is not None and not mp.resolve().is_relative_to(Path(root).resolve())):
                raise IntegrityError(f"SAM 2 mask path is unsafe: {mp}")
            if not mp.is_file():
                raise IntegrityError(f"SAM 2 mask file missing: {mp}")
            validate_mask4(mp)
            if sha != digest(mp):
                raise IntegrityError(f"SAM 2 mask SHA-256 mismatch for {mp}")
    return receipt


def segment_subject_mask4(
    image_path,
    output_path,
    *,
    bbox_xyxy=None,
    authored_polygons=None,
    use_sam2=False,
    sam2_worker_module=None,
    subject_id="subject",
    frame_idx=0,
    timeout_s=120.0,
):
    """Priority chain: (1) RGBA alpha, (2) authored polygons, (3) GrabCut, (4) optional SAM 2."""
    from studio_core.types import EpistemicTag

    src = Path(image_path).resolve(strict=True)
    with Image.open(src) as im:
        has_alpha = "A" in im.getbands()
        rgba = np.asarray(im.convert("RGBA"))
    h, w = rgba.shape[:2]
    method = None
    mask = None
    epistemic = EpistemicTag.INFERRED.value

    # Priority 1: source alpha matte pass-through.
    if has_alpha:
        alpha = rgba[:, :, 3]
        if int(alpha.min()) < 250 and int(alpha.max()) > 5:
            mask = np.full((h, w), MASK_OCCLUDED, dtype=np.uint8)
            mask[alpha <= 16] = MASK_BACKGROUND
            mask[alpha >= 240] = MASK_FOREGROUND
            method = "alpha_passthrough"
            epistemic = EpistemicTag.OBSERVED.value

    # Priority 2: authored polygon overrides.
    if mask is None and authored_polygons:
        mask = rasterize_polygon_mask((w, h), authored_polygons, value=MASK_FOREGROUND)
        method = "authored_polygons"
        epistemic = EpistemicTag.AUTHORED.value

    # Priority 4 (opt-in before GrabCut fallback if requested explicitly).
    sam2_status = None
    if mask is None and use_sam2:
        receipt = run_sam2_subprocess(
            src.parent,
            [frame_idx],
            [{"subject_id": subject_id, "frame_idx": frame_idx, "bbox_xyxy": bbox_xyxy}],
            Path(output_path).parent / "sam2",
            worker_module=sam2_worker_module,
            timeout_s=timeout_s,
        )
        sam2_status = receipt.get("status")
        if sam2_status == "ok":
            matched = [
                entry
                for entry in receipt.get("masks", [])
                if entry.get("frame_idx") == int(frame_idx) and entry.get("subject_id") == subject_id
            ]
            if not matched:
                from studio_core.io import IntegrityError

                raise IntegrityError(
                    f"SAM 2 receipt returned no mask matching subject_id={subject_id!r}, frame_idx={frame_idx}"
                )
            mask = validate_mask4(Path(matched[0]["path"]))
            method = "sam2_subprocess"

    # Priority 3: deterministic GrabCut fallback.
    if mask is None:
        rgb_bgr = cv2.cvtColor(rgba[:, :, :3], cv2.COLOR_RGB2BGR)
        gc_mask = np.zeros((h, w), np.uint8)
        bgd = np.zeros((1, 65), np.float64)
        fgd = np.zeros((1, 65), np.float64)
        if bbox_xyxy is not None:
            x0, y0, x1, y1 = [int(round(v)) for v in bbox_xyxy]
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(w - 1, x1), min(h - 1, y1)
            rect = (x0, y0, max(1, x1 - x0), max(1, y1 - y0))
            cv2.grabCut(rgb_bgr, gc_mask, rect, bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)
        else:
            pad_x, pad_y = max(1, w // 10), max(1, h // 10)
            rect = (pad_x, pad_y, max(1, w - 2 * pad_x), max(1, h - 2 * pad_y))
            cv2.grabCut(rgb_bgr, gc_mask, rect, bgd, fgd, 5, cv2.GC_INIT_WITH_RECT)
        mask = np.full((h, w), MASK_BACKGROUND, dtype=np.uint8)
        mask[gc_mask == cv2.GC_FGD] = MASK_FOREGROUND
        mask[gc_mask == cv2.GC_PR_FGD] = MASK_FOREGROUND
        mask[gc_mask == cv2.GC_PR_BGD] = MASK_OCCLUDED
        method = "grabcut"

    saved = save_mask4(mask, output_path)
    # Enclosed transparent holes are what repair() exists to fill, so they are not protected themselves.
    # Their colour is filled first so a hole's rim is not mistaken for a marking.
    holes = (rgba[:, :, 3] == 0).astype(np.uint8)
    probe = rgba.copy()
    probe[:, :, :3] = cv2.inpaint(np.ascontiguousarray(rgba[:, :, :3]), holes, 3, cv2.INPAINT_TELEA)
    probe[:, :, 3] = 255
    protected, protected_reasons = build_protected_mask(probe, mask4=mask)
    protected[holes > 0] = 0
    # Kept beside the source with a SHA-256 binding manifest so semantic.repair() rejects stale sidecars.
    protected_path = src.with_name(src.stem + ".protected.png")
    Image.fromarray((np.asarray(protected) > 0).astype(np.uint8) * 255).save(protected_path)
    protected_meta_path = src.with_name(src.stem + ".protected.json")
    write_json_atomic(
        protected_meta_path,
        {
            "schema": "protected-mask-sidecar/v1",
            "source_sha256": digest(src),
            "mask_sha256": digest(protected_path),
            "shape": [int(h), int(w)],
        },
        sort_keys=True,
    )
    saved.update(
        {
            "method": method,
            "sam2_status": sam2_status,
            "protected_regions": protected_reasons,
            "protected_mask": str(protected_path),
            "protected_meta": str(protected_meta_path),
            "epistemic_tag": epistemic,
        }
    )
    return saved

