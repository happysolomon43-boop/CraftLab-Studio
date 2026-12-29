"""Unified, local, review-gated production controller for references and scripts.

Folds acceptance worker permits (PERMIT, ENV, runtime_identity, worker_permit, require_worker)
and exposes the clean 4-gate API (gate_intake, gate_plan, gate_render, gate_release).
"""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import shutil
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterator

from reference_engine.common import B, ROOT, digest, identifier, project, read, run, write
from studio_core.io import canonical_sha256, read_json_strict, sha256_file, write_json_atomic
from . import cache, evidence, kernel
from .verify import audit

PERMIT = "native_render_permit.json"
ENV = "STUDIO_NATIVE_RENDER_TOKEN"


def need(ok: Any, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


@contextmanager
def lock(d: Path | str) -> Iterator[Path]:
    """Acquire an exclusive flock-backed lock under ``.production_lock`` with owner.json."""
    proj = Path(d)
    p = proj / ".production_lock"
    p.mkdir(parents=True, exist_ok=True)
    flock_path = p / ".flock"
    fd = os.open(flock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(
                f"Project locked: {p}. Remove only after confirming no active production process."
            ) from exc
        write_json_atomic(p / "owner.json", {"pid": os.getpid(), "started_unix": time.time()})
        yield p
    finally:
        owner = p / "owner.json"
        if owner.exists():
            owner.unlink(missing_ok=True)
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def runtime_identity() -> Any:
    import settings

    exe = settings.blender_exe(required=False)
    need(exe is not None, "Blender unavailable; no native render authorized")
    return cache.renderer_identity(exe)


@contextmanager
def worker_permit(root: Path | str, quality: str, s: dict[str, Any]) -> Iterator[str]:
    """Transient process-bound authorization token for native render workers."""
    proj = Path(root)
    need(quality in ("preview", "final"), "Invalid render quality")
    lock_dir = proj / ".production_lock"
    owner = kernel.read(kernel.safe_file(lock_dir, "owner.json"))
    need(owner["pid"] == os.getpid(), "Native rendering requires the controller lock")
    p = lock_dir / PERMIT
    need(not p.exists() and not p.is_symlink(), "Native worker already authorized")
    token = secrets.token_hex(32)
    doc = {
        "token": token,
        "project": str(proj.resolve()),
        "quality": quality,
        "generation": s["generation"],
        "contract_sha256": s["contract_sha256"],
        "pid": os.getpid(),
    }
    write_json_atomic(p, doc)
    try:
        yield token
    finally:
        p.unlink(missing_ok=True)


def require_worker(root: Path | str, quality: str, token: str | None, *, child: bool = False) -> bool:
    """Validate transient worker permit issued by the active controller transaction."""
    proj = Path(root)
    lock_dir = proj / ".production_lock"
    need(isinstance(token, str) and len(token) == 64, "Native render worker requires controller authorization")
    r = kernel.read(kernel.safe_file(lock_dir, PERMIT))
    o = kernel.read(kernel.safe_file(lock_dir, "owner.json"))
    s, _ = kernel.load(proj)
    expected_pid = os.getppid() if child else os.getpid()
    need(
        r
        == {
            "token": token,
            "project": str(proj.resolve()),
            "quality": quality,
            "generation": s["generation"],
            "contract_sha256": s["contract_sha256"],
            "pid": expected_pid,
        }
        and o["pid"] == r["pid"],
        "Native render permit is stale or belongs to another transaction",
    )
    return True


def initialize(name, mode, source=None, reference=None, full=False, vlm=False, cuts=None, *, handoff_dir=None):
    from .workspace import reservation

    d = project(name)
    names = [identifier(name)]
    if mode == "hybrid":
        names.append(identifier(name + "_visual"))
    with ExitStack() as stack:
        for n in sorted(names):
            stack.enter_context(reservation(d.parent / (".initialize_" + n)))
        paths = [project(n) for n in names]
        need(not any(p.exists() for p in paths), "Project or hybrid visual project already exists")
        try:
            if handoff_dir is not None:
                return _initialize(name, mode, source, reference, full, vlm, cuts, handoff_dir=handoff_dir)
            return _initialize(name, mode, source, reference, full, vlm, cuts)
        except BaseException:
            for p in paths:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
            raise


def _initialize(name, mode, source=None, reference=None, full=False, vlm=False, cuts=None, *, handoff_dir=None):
    d = project(name)
    need(not d.exists(), "Project exists; choose a new name")
    need(mode in ("reference", "script", "hybrid", "series"), "Invalid production mode")
    if handoff_dir is not None:
        from .handoff_intake import stage_handoff_bundle

        stage_handoff_bundle(handoff_dir, d, mode=mode)
        return d
    need(source is not None, "Source path is required when --handoff is not supplied")
    source = Path(source).resolve(strict=True)
    need((reference is not None) == (mode == "hybrid"), "Hybrid requires a separate visual reference; other modes do not")
    need(not (full or vlm or cuts) or mode not in ("script", "series"), "Analysis options require a reference video")
    if vlm and os.environ.get("STUDIO_ALLOW_EGRESS") != "1":
        from studio_core.io import ExternalAccessError

        raise ExternalAccessError("VLM analysis requires explicit STUDIO_ALLOW_EGRESS=1")
    if mode == "reference":
        from reference_engine.analyze import analyze

        analyze(source, name, full, vlm, cuts)
        evidence.build(d)
        write(d / "production.json", {"schema": 1, "mode": mode, "source_sha256": digest(source)})
        audit.review_template(d)
    else:
        script = source.read_text(encoding="utf-8-sig")
        need(bool(script.strip()), "Script is empty")
        if mode == "hybrid":
            refname = identifier(name + "_visual")
            from reference_engine.analyze import analyze

            analyze(reference, refname, full, vlm, cuts)
            evidence.build(project(refname))
        run([sys.executable, ROOT / "make_video.py", "new", name, "--script", source], cwd=ROOT)
        shutil.copyfile(source, d / "original_script.txt")
        (d / "script.txt").write_text(" ".join(script.split()), encoding="utf8")
        p = read(d / "plan.json")
        if " ".join(" ".join(b["text"].split()) for b in p["beats"]) != " ".join(script.split()):
            p["beats"] = [{"text": " ".join(script.split()), "set": "baseplate", "place": {}, "do": []}]
            write(d / "plan.json", p)
        cfg = {"schema": 1, "mode": mode, "source_sha256": digest(d / "original_script.txt")}
        if mode == "hybrid":
            cfg["visual_project"] = refname
            cfg["visual_sha256"] = read(project(refname) / "reference.json")["sha256"]
        write(d / "production.json", cfg)
    return d


def mode(d):
    d = Path(d)
    if (d / "production.json").is_file():
        doc = read(d / "production.json")
        need(doc.get("schema") == 1 and doc.get("mode") in ("reference", "script", "hybrid", "series"), "Invalid production metadata")
        return doc["mode"]
    if (d / "reference.json").is_file():
        return "reference"
    if (d / "script.txt").is_file():
        return "script"
    raise ValueError("Not a recognized project")


def _project_audio_mode(d: Path, plan_doc: dict[str, Any] | None = None) -> str:
    """Resolve project audio mode: 'silent', 'music_only', or 'dialogue' (legacy default)."""
    if (d / "production.json").is_file():
        cfg = read(d / "production.json")
        if cfg.get("audio_mode") in ("silent", "music_only", "dialogue"):
            return cfg["audio_mode"]
    if plan_doc is None and (d / "plan.json").is_file():
        plan_doc = read(d / "plan.json")
    if isinstance(plan_doc, dict):
        if plan_doc.get("audio_mode") in ("silent", "music_only", "dialogue"):
            return plan_doc["audio_mode"]
        if plan_doc.get("audio") is None and (
            "duration_frames" in plan_doc
            or any("start_frame" in b and "end_frame" in b for b in plan_doc.get("beats", ()))
        ):
            return "silent"
    if (d / "project_snapshot.json").is_file():
        snap = read(d / "project_snapshot.json")
        am = (snap.get("provenance") or {}).get("audio_mode")
        if am in ("silent", "music_only", "dialogue"):
            return am
    return "dialogue"


def _json_clock(d: Path, plan_doc: dict[str, Any] | None = None) -> tuple[Any, list[dict[str, Any]]] | None:
    """Compute (fps, segments) directly from plan.json or project_snapshot.json for audio-optional projects."""
    from studio_core.types import parse_fps

    if plan_doc is None and (d / "plan.json").is_file():
        plan_doc = read(d / "plan.json")
    snap = read(d / "project_snapshot.json") if (d / "project_snapshot.json").is_file() else None
    fps_raw = (plan_doc or {}).get("fps") or (snap or {}).get("active_fps") or 24
    fps_val = parse_fps(fps_raw)
    fps_out: int | str = fps_val.num if fps_val.den == 1 else fps_val.as_str()
    if isinstance(plan_doc, dict):
        beats = plan_doc.get("beats") or []
        if beats and all(type(b.get("start_frame")) is int and type(b.get("end_frame")) is int for b in beats):
            segs = [
                {"shot_id": b.get("shot_id", i), "start_frame": b["start_frame"], "end_frame": b["end_frame"]}
                for i, b in enumerate(beats)
            ]
            return fps_out, segs
        dur_frames = plan_doc.get("duration_frames")
        if type(dur_frames) is int and dur_frames > 0:
            if len(beats) <= 1:
                return fps_out, [{"shot_id": (beats[0].get("shot_id", 0) if beats else 0), "start_frame": 0, "end_frame": dur_frames}]
            base, rem = divmod(dur_frames, len(beats))
            segs = []
            cursor = 0
            for i, b in enumerate(beats):
                step = base + (1 if i < rem else 0)
                segs.append({"shot_id": b.get("shot_id", i), "start_frame": cursor, "end_frame": cursor + step})
                cursor += step
            return fps_out, segs
    if snap and isinstance(snap.get("shots"), dict) and snap["shots"]:
        segs = []
        for sid, meta in sorted(snap["shots"].items(), key=lambda kv: kv[1]["frame_range"][0]):
            sf, ef = meta["frame_range"]
            segs.append({"shot_id": sid, "start_frame": int(sf), "end_frame": int(ef)})
        return fps_out, segs
    return None


def script_check(d, run_native=True):
    d = Path(d)
    p = read(d / "plan.json")
    audio_mode = _project_audio_mode(d, p)
    has_vo = (d / "audio/vo.wav").is_file()
    script_file = d / "script.txt"
    if audio_mode in ("silent", "music_only") and not has_vo:
        need(bool(p.get("beats")), "Empty plan beats")
        jc = _json_clock(d, p)
        need(jc is not None, "Silent/music-only project requires duration_frames or beat [start_frame, end_frame) ranges")
        _, segs = jc
        need(segs and segs[0]["start_frame"] == 0 and all(s["start_frame"] < s["end_frame"] for s in segs) and all(x["end_frame"] == y["start_frame"] for x, y in zip(segs, segs[1:])), "Silent/music-only clock has gaps or empty beats")
        if (d / "production.json").exists() and (d / "original_script.txt").is_file():
            cfg = read(d / "production.json")
            need(digest(d / "original_script.txt") == cfg["source_sha256"], "Original script changed")
        return p
    script = " ".join(script_file.read_text(encoding="utf8").split())
    need(bool(script) and bool(p["beats"]), "Empty script or plan")
    if (d / "production.json").exists():
        cfg = read(d / "production.json")
        original = d / "original_script.txt"
        need(digest(original) == cfg["source_sha256"], "Original script changed")
        need(script == " ".join(original.read_text(encoding="utf-8-sig").split()), "Script differs from original")
        if cfg["mode"] == "hybrid":
            ref = project(cfg["visual_project"])
            m = read(ref / "reference.json")
            need(m["sha256"] == cfg["visual_sha256"] == digest(ref / m["reference"]), "Hybrid visual reference changed")
    need(" ".join(" ".join(b["text"].split()) for b in p["beats"]) == script, "Plan narration differs from script (including punctuation)")
    need(all(b["text"].strip() and b.get("set") and b.get("shots") and b.get("review", {}).get("visual") is True and str(b["review"].get("notes", "")).strip() for b in p["beats"]), "Each script beat needs explicit staging, camera and reviewed direction")
    for b in p["beats"]:
        need(isinstance(b.get("place"), dict) and ("do" in b or "motion" in b), "Each beat needs explicit placement and action")
    tm = read(d / "timings.json")
    need(has_vo, "Prepare narration first")
    words = tm["words"]
    times = tm["times"]
    need(len(words) == len(times) > 0 and all(isinstance(t, list) and len(t) == 2 and 0 <= t[0] <= t[1] <= tm["duration"] + 1e-6 for t in times) and all(x[0] <= y[0] for x, y in zip(times, times[1:])), "Invalid voice timing")
    need(words == script.split(), "Narration word timing does not match original script; inspect and correct alignment")
    if tm.get("alignment") == "final-word-alignment/v1" or (d / "word_alignment.json").exists():
        from audio_tools.word_alignment import native_timings

        need(tm == native_timings(read(d / "word_alignment.json"), d / "audio/vo.wav", script_file.read_text(encoding="utf8")), "Aligned narration evidence changed")
    if run_native:
        run([sys.executable, ROOT / "make_video.py", "check", str(d.resolve()), "--strict", "--general"], cwd=ROOT)
    return p


def script_signature(d):
    d = Path(d)
    files = [d / f for f in ("production.json", "original_script.txt", "script.txt", "plan.json", "story.py", "timings.json", "cinematic.json", "captions.json", "dialogue_performance.json", "word_alignment.json", "creative_direction.json", "editorial_policy.json")]
    files.extend(f for f in (d / "editorial_media").rglob("*") if f.is_file())
    files.extend(f for f in (d / "audio").glob("*") if f.name.startswith(("vo", "music", "dialogue")))
    if mode(d) == "hybrid":
        ref = project(read(d / "production.json")["visual_project"])
        files.extend([ref / "reference.json", ref / "production_evidence/evidence.json"])
        files.extend(f for folder in ("evidence", "overview", "production_evidence") for f in (ref / folder).rglob("*") if f.is_file())
    from cinematic_engine import config

    doc = config.load_document(d / "cinematic.json")
    for cfg in [config.resolve(doc.get("defaults", {}), override) for override in [{}] + list(doc.get("shots", {}).values())]:
        files.extend(cache.cinematic_inputs(cfg, resolver=config.asset_path))
    files.extend(cache.shared_inputs(read(d / "plan.json") if (d / "plan.json").is_file() else None))
    return cache.fingerprint(files)


def validate(d):
    d = Path(d)
    if kernel.enrolled(d):
        return kernel.status(d)
    return {"project": d.name, "mode": mode(d), "stage": "understand", "blocker": "Compile the production design before advancing", "release_authorized": False}


def _validate_native(d):
    if (d / "creative_direction.json").is_file():
        from director_engine.creative.atelier import verify as verify_creative

        verify_creative(d)
    if mode(d) == "reference":
        audit.review_validate(d)
        from reference_engine.validate import validate as native

        return native(d)
    p = script_check(d)
    return {"passed": True, "beats": len(p["beats"]), "signature": script_signature(d)}


def disk_budget(d, frames, width, height):
    need(frames > 0 and width > 0 and height > 0, "Invalid disk estimate")
    estimate = frames * width * height * 6
    free = shutil.disk_usage(d).free
    return {"uncompressed_estimate_bytes": estimate, "free_bytes": free, "warning": free < estimate}


def script_clock(d):
    d = Path(d)
    audio_mode = _project_audio_mode(d)
    if not (d / "story.py").is_file() or (audio_mode in ("silent", "music_only") and not (d / "audio/vo.wav").is_file() and not (d / "timings.json").is_file()):
        jc = _json_clock(d)
        if jc is not None:
            fps, segs = jc
            need(segs and segs[0]["start_frame"] == 0 and all(s["start_frame"] < s["end_frame"] for s in segs) and all(x["end_frame"] == y["start_frame"] for x, y in zip(segs, segs[1:])), "Script beat frame clock has gaps or empty beats")
            return fps, segs
    code = "import make_video,sys,json; s=make_video._story(sys.argv[1]); print(json.dumps([s.FPS,[list(s.frames_of(t0,t1)) for _,t0,t1,*_ in s.SEGMENTS]]))"
    fps, bounds = json.loads(run([sys.executable, "-c", code, str(d)], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()[-1])
    need(bounds and bounds[0][0] == 0 and all(a < z for a, z in bounds) and all(z == a for (_, z), (a, _) in zip(bounds, bounds[1:])), "Script beat frame clock has gaps or empty beats")
    return fps, [{"shot_id": i, "start_frame": a, "end_frame": z} for i, (a, z) in enumerate(bounds)]


def script_flags(d, quality, expected_sha256=None):
    fps, segs = script_clock(d)
    path = d / ("preview.mp4" if quality == "preview" else "out.mp4")
    return audit.visual_flags_for_video(path, segs, fps, d / f"script_{quality}_visual_flags.json", expected_sha256)


def render(d, quality, jobs=1, resume=False):
    d = Path(d)
    need(quality in ("preview", "final"), "Invalid quality")
    need(type(jobs) is int and 1 <= jobs <= 8, "Jobs must be 1..8")
    with lock(d):
        s, g = kernel.require_production(d)
        runtime = runtime_identity()
        _validate_native(d)
        m = mode(d)
        need(not (d / "release.json").exists(), "Released production is immutable; prepare a revised production")
        if m == "reference":
            from reference_engine.render import _render_native as native, signature as ref_signature

            with worker_permit(d, quality, s) as token:
                path = native(d, quality, jobs, resume=resume, _token=token)
            need(runtime == runtime_identity(), "Native runtime changed during execution")
            result = audit.reference(d, quality, signature_fn=ref_signature)
            flags = audit.visual_flags(d, quality, result["sha256"])
            if (d / "creative_direction.json").is_file():
                from director_engine.creative.review import capture

                capture(d, quality, d / "creative_review" / quality, _native_capture=True)
            return {"output": str(path), "audit": result, "visual_flags": len(flags)}

        need(not resume, "Shot-resume is currently reference-mode only")
        sig = script_signature(d)
        out = d / f".script_{quality}_candidate.mp4"
        out.unlink(missing_ok=True)
        (d / f"script_{quality}_manifest.json").unlink(missing_ok=True)
        from cinematic_engine import config

        cine_cfg = config.load(d / "cinematic.json")
        res = config.production_resolution(cine_cfg, quality)
        samples = 8 if quality == "preview" else 24
        with worker_permit(d, quality, s) as token:
            run([sys.executable, B / "tools/story_render.py", d, "--res", res, "--samples", samples, "--quality", quality, "--jobs", jobs, "--output", out], cwd=ROOT, env={**os.environ, ENV: token})
        need(runtime == runtime_identity(), "Native runtime changed during execution")
        need(sig == script_signature(d), "Script production inputs changed during rendering")
        path = d / ("preview.mp4" if quality == "preview" else "out.mp4")
        editorial = None
        if (d / "creative_direction.json").is_file():
            from director_engine.creative.atelier import verify as verify_creative
            from director_engine.creative.edl import finish

            creative = verify_creative(d)
            editorial = finish(out, creative["clock"], creative["transitions"], quality, d)
        report = audit.video_report(out)
        fps, segments = script_clock(d)
        frames = segments[-1]["end_frame"]
        from studio_core.types import parse_fps
        need(parse_fps(report["fps"]) == parse_fps(fps) and report["frames"] == frames, "Native encoded frame clock mismatch")
        expected = res
        expected_audio = _project_audio_mode(d) not in ("silent",) or (d / "audio/vo.wav").is_file()
        need(report["size"] == list(map(int, expected.split("x"))) and report["audio_present"] == expected_audio, "Native output resolution/audio mismatch")
        need(digest(out) == report["sha256"] and sig == script_signature(d), "Script output or inputs changed during audit")
        native_plan = read(d / "plan.json")
        feature_fields = {}
        if native_plan.get("requirement_bindings"):
            from director_engine.creative.render_evidence import verify_receipts

            reports = [read(d / "segs" / str(i) / "cinematic_render_report.json") for i in range(len(native_plan["beats"]))]
            feature_fields = {"cinematic_reports": reports, "feature_receipt_sha256": verify_receipts(native_plan, reports)}
        out.replace(path)
        write(d / f"script_{quality}_manifest.json", {**feature_fields, "signature": sig, "output_sha256": digest(path), "audit": report, "quality": quality, "visual_review": "pending", **({"editorial": editorial} if editorial else {})})
        if (d / "creative_direction.json").is_file():
            from director_engine.creative.review import capture

            capture(d, quality, d / "creative_review" / quality, _native_capture=True)
        flags = script_flags(d, quality, report["sha256"])
        return {"output": str(path), "audit": report, "visual_flags": len(flags)}


def approve(d, review_path):
    s, g = kernel.require_production(d)
    review = read(review_path) if not isinstance(review_path, dict) else review_path
    with lock(d):
        target = Path(d) / "production_approval.json"
        write_json_atomic(target, {"schema": "studio-approval/v1", "generation": s["generation"], "review": review})
        return {"approved": True, "path": str(target), "generation": s["generation"]}


def verify(d, quality="final"):
    s, g = kernel.require_production(d)
    need(quality in ("preview", "final"), "Invalid quality")
    return _verify_native(d, quality)


def _verify_native(d, quality):
    d = Path(d)
    creative = None
    if (d / "creative_direction.json").is_file():
        from director_engine.creative.atelier import verify as verify_creative

        creative = verify_creative(d)
    if mode(d) == "reference":
        from reference_engine.render import signature as ref_signature

        audit.review_validate(d)
        r = audit.reference(d, quality, signature_fn=ref_signature)
        if creative and creative["transitions"]:
            e = read(d / f"{quality}_manifest.json").get("editorial", {})
            need(e.get("output_sha256") == r["sha256"] and e.get("transitions") == creative["transitions"] and e.get("frames") == creative["clock"]["total_frames"], "Creative editorial evidence stale")
        return r
    script_check(d, run_native=False)
    m = read(d / f"script_{quality}_manifest.json")
    p = d / ("preview.mp4" if quality == "preview" else "out.mp4")
    need(m["signature"] == script_signature(d) and m["output_sha256"] == digest(p), "Script output or inputs changed")
    from director_engine.creative.render_evidence import manifest_digest

    manifest_digest(read(d / "plan.json"), m)
    r = audit.video_report(p)
    need(r == m["audit"], "Script output audit mismatch")
    from cinematic_engine import config

    need(r["size"] == list(map(int, config.production_resolution(config.load(d / "cinematic.json"), quality).split("x"))), "Production output is not the required HD resolution; re-render")
    if creative and creative["transitions"]:
        e = m.get("editorial", {})
        need(e.get("output_sha256") == r["sha256"] and e.get("transitions") == creative["transitions"] and e.get("frames") == creative["clock"]["total_frames"], "Creative editorial evidence stale")
        from studio_core.io import audio_hash

        need(e.get("audio_sha256") == audio_hash(p), "Creative editorial audio evidence changed")
    return r


def release(d, path=None):
    proj = Path(d)
    s, g = kernel.require_production(proj)
    view = kernel.status(proj)
    need(all(view["gates"].values()), "All production gates must pass before release")
    out_mp4 = proj / "out.mp4"
    need(out_mp4.is_file(), "Final output out.mp4 missing")
    out_sha = sha256_file(out_mp4)
    if path is not None:
        approve(proj, path)
    with lock(proj):
        target = proj / "release.json"
        need(not target.exists(), "Release record already exists")
        record = {
            "schema": "studio-production-release/v1",
            "contract_sha256": s["contract_sha256"],
            "output": "out.mp4",
            "output_sha256": out_sha,
            "generation": s["generation"],
            "accepted": True,
        }
        write_json_atomic(target, record)
        return {"path": str(target), "output": str(out_mp4), "sha256": out_sha, "accepted": True, "generation": s["generation"]}


def status(d):
    d = Path(d)
    if not kernel.enrolled(d):
        return {"project": d.name, "mode": mode(d), "stage": "understand", "release_authorized": False, "blocker": "Compile production design"}
    ks = kernel.status(d)
    return {"project": d.name, "mode": mode(d), "stage": "released" if ks["released"] else ks["current_pass"] or "release_ready", "kernel": ks}


def batch(names, quality, jobs=1, resume=False):
    need(bool(names) and len(set(names)) == len(names), "Batch needs unique project names")
    completed = []
    for name in names:
        d = project(name)
        need(d.is_dir(), f"Missing project: {name}")
        completed.append({"project": name, "result": render(d, quality, jobs, resume and mode(d) == "reference")})
    return completed


# ---- Clean 4-Gate Controller API ----

def _gate_result(gate: str, defects: list[dict[str, Any]], payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "gate": gate,
        "status": "passed" if not defects else "failed",
        "evidence_sha256": canonical_sha256(payload),
        "defects": defects,
    }


def gate_intake(project_dir: Path | str) -> dict[str, Any]:
    proj = Path(project_dir)
    defects: list[dict[str, Any]] = []
    info: dict[str, Any] = {"project": proj.name}
    if not proj.is_dir():
        defects.append({"code": "MISSING_PROJECT", "message": f"Project directory absent: {proj}"})
    else:
        has_prod = (proj / "production.json").is_file()
        has_ref = (proj / "reference.json").is_file()
        has_script = (proj / "script.txt").is_file()
        info.update(has_production_json=has_prod, has_reference=has_ref, has_script=has_script)
        if not (has_prod or has_ref or has_script):
            defects.append({"code": "NO_SOURCE", "message": "Missing production.json, reference.json, or script.txt"})
        if has_prod:
            doc = read_json_strict(proj / "production.json")
            info["production_sha256"] = sha256_file(proj / "production.json")
            if doc.get("mode") not in ("reference", "script", "hybrid"):
                defects.append({"code": "BAD_MODE", "message": f"Unsupported mode: {doc.get('mode')!r}"})
    return _gate_result("intake", defects, info)


def gate_plan(project_dir: Path | str) -> dict[str, Any]:
    proj = Path(project_dir)
    defects: list[dict[str, Any]] = []
    info: dict[str, Any] = {"project": proj.name}
    if kernel.enrolled(proj):
        st = kernel.status(proj)
        info["generation"] = st["generation"]
        info["gates"] = st["gates"]
        if st.get("authority_error"):
            defects.append({"code": "AUTHORITY_ERROR", "message": st["authority_error"]})
        elif not st["gates"].get("understand"):
            defects.append({"code": "PLAN_INCOMPLETE", "message": "Kernel understand gate not verified"})
    elif (proj / "project_snapshot.json").is_file():
        snap = read_json_strict(proj / "project_snapshot.json")
        info["snapshot_sha256"] = sha256_file(proj / "project_snapshot.json")
        if not snap.get("active_fps"):
            defects.append({"code": "NO_FPS", "message": "Snapshot missing active_fps"})
    else:
        defects.append({"code": "NO_PLAN", "message": "Neither enrolled kernel nor project_snapshot.json present"})
    return _gate_result("plan", defects, info)


def gate_render(
    project_dir: Path | str,
    quality: str | None = None,
    *,
    clock: Any = None,
    media_path: Path | str | None = None,
    verify_pcm: bool = False,
) -> dict[str, Any]:
    proj = Path(project_dir)
    defects: list[dict[str, Any]] = []
    info: dict[str, Any] = {"project": proj.name, "audio_present": False}
    if quality is not None:
        info["quality"] = quality
    if media_path is not None:
        media = Path(media_path)
    else:
        candidates = (proj / "preview.mp4", proj / "out.mp4") if quality == "preview" else (proj / "out.mp4", proj / "preview.mp4")
        media = next((p for p in candidates if p.is_file()), candidates[0])
    if not media.is_file():
        defects.append({"code": "NO_RENDER", "message": "No preview.mp4 or out.mp4 present"})
        return _gate_result("render", defects, info)

    info["media"] = media.name
    info["sha256"] = sha256_file(media)
    if clock is not None:
        expected_audio = bool(clock.has_audio) if hasattr(clock, "has_audio") else bool(clock.get("audio") is not None)
    else:
        amode = _project_audio_mode(proj)
        expected_audio = (amode != "silent") and (
            (proj / "audio/vo.wav").is_file() or (proj / "reference.json").is_file() or amode == "dialogue"
        )
        if amode == "dialogue" and not (proj / "audio/vo.wav").is_file() and not (proj / "reference.json").is_file():
            # Legacy bare directory fixture with only preview.mp4/out.mp4: do not invent an audio expectation.
            expected_audio = None

    if shutil.which("ffprobe"):
        try:
            rep = audit.video_report(media)
            info["audio_present"] = bool(rep["audio_present"])
            info["frames"] = rep["frames"]
            info["fps"] = rep["fps"]
            info["size"] = rep["size"]
            if expected_audio is not None and bool(rep["audio_present"]) != expected_audio:
                defects.append(
                    {
                        "code": "AUDIO_PRESENCE_MISMATCH",
                        "message": f"Expected audio_present={expected_audio}, got {rep['audio_present']}",
                    }
                )
            if verify_pcm and expected_audio:
                from studio_core.io import safe_file
                from .time_contracts import verify_decoded_pcm

                expected_samples = None
                if clock is not None and hasattr(clock, "frame_count") and hasattr(clock, "fps"):
                    fps_obj = clock.fps
                    fps_f = fps_obj.to_float() if hasattr(fps_obj, "to_float") else float(fps_obj)
                    expected_samples = round(clock.frame_count * 48000 / fps_f)
                audio_meta = (
                    clock.audio
                    if (clock is not None and hasattr(clock, "audio"))
                    else (clock.get("audio") if isinstance(clock, dict) else None)
                )
                audio_rel = audio_meta.get("path") if isinstance(audio_meta, dict) else None
                if media.suffix.lower() in (".wav", ".flac", ".aif", ".aiff"):
                    pcm = verify_decoded_pcm(media, expected_samples=expected_samples, tolerance_samples=0)
                    info["pcm"] = pcm
                    if not pcm.get("passed"):
                        defects.append(
                            {
                                "code": "PCM_DRIFT",
                                "message": f"Decoded PCM drift {pcm.get('drift_samples')} samples",
                            }
                        )
                elif audio_rel:
                    audio_src = safe_file(proj, audio_rel)
                    pcm_src = verify_decoded_pcm(audio_src, expected_samples=expected_samples, tolerance_samples=0)
                    pcm_mux = verify_decoded_pcm(media, tolerance_samples=2048)
                    info["pcm"] = {"source": pcm_src, "muxed": pcm_mux}
                    if not pcm_src.get("passed"):
                        defects.append(
                            {
                                "code": "PCM_DRIFT",
                                "message": f"Source PCM drift {pcm_src.get('drift_samples')} samples",
                            }
                        )
                    if not pcm_mux.get("passed"):
                        defects.append(
                            {
                                "code": "PCM_DRIFT",
                                "message": f"Muxed audio drift {pcm_mux.get('drift_samples')} samples",
                            }
                        )
                else:
                    pcm = verify_decoded_pcm(media, tolerance_samples=0)
                    info["pcm"] = pcm
                    if not pcm.get("passed"):
                        defects.append(
                            {
                                "code": "PCM_DRIFT",
                                "message": f"Decoded PCM drift {pcm.get('drift_samples')} samples",
                            }
                        )
        except Exception as exc:
            defects.append({"code": "MEDIA_AUDIT_ERROR", "message": str(exc)})
    result = _gate_result("render", defects, info)
    result["audio_present"] = info["audio_present"]
    return result


def gate_release(project_dir: Path | str) -> dict[str, Any]:
    proj = Path(project_dir)
    defects: list[dict[str, Any]] = []
    info: dict[str, Any] = {"project": proj.name}
    for sub in (gate_intake(proj), gate_plan(proj), gate_render(proj)):
        if sub["status"] != "passed":
            defects.append({"code": f"UPSTREAM_{sub['gate'].upper()}", "message": f"Gate {sub['gate']} failed"})
    rel = proj / "release.json"
    if rel.is_file():
        doc = read_json_strict(rel)
        info["release_sha256"] = sha256_file(rel)
        if not doc.get("accepted"):
            defects.append({"code": "NOT_ACCEPTED", "message": "release.json not marked accepted"})
    elif not defects:
        defects.append({"code": "NO_RELEASE_RECORD", "message": "Missing release.json"})
    return _gate_result("release", defects, info)
