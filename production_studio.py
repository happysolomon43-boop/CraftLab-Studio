#!/usr/bin/env python3
"""Unified 12-verb production controller CLI for CraftLab Studio."""
from __future__ import annotations

import argparse
import ctypes.util
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from typing import Any, Sequence

from studio_core.io import (
    GateFailureError,
    PathSafetyError,
    ResourceLimitError,
    SchemaError,
    StudioError,
    SubprocessFailureError,
    read_json_strict,
    run_checked,
    studio_root,
    write_json_atomic,
)

ROOT = studio_root()
CLI_SCHEMA = "studio-cli/v1"
CORE_MODULES = (
    ("numpy", "numpy"),
    ("scipy", "scipy"),
    ("PIL", "Pillow"),
    ("cv2", "opencv-python-headless"),
    ("soundfile", "soundfile"),
    ("skimage", "scikit-image"),
    ("yaml", "PyYAML"),
    ("shapely", "Shapely"),
    ("cairocffi", "cairocffi"),
    ("fontTools", "fonttools"),
)


def _emit(
    *,
    ok: bool,
    verb: str,
    data: Any = None,
    warnings: list[str] | None = None,
    error: dict[str, Any] | None = None,
    json_mode: bool = False,
) -> None:
    if json_mode:
        envelope = {
            "ok": ok,
            "verb": verb,
            "schema": CLI_SCHEMA,
            "data": data,
            "warnings": warnings or [],
            "error": error,
        }
        print(json.dumps(envelope, indent=2, ensure_ascii=False))
    elif not ok and error:
        print(f"ERROR [{error.get('code', 'ERROR')}]: {error.get('message', '')}", file=sys.stderr)
    elif data is not None:
        print(json.dumps(data, indent=2, ensure_ascii=False))


def _extract_json_flag(argv: Sequence[str]) -> tuple[bool, list[str]]:
    json_mode = False
    cleaned: list[str] = []
    after_dd = False
    for tok in argv:
        if tok == "--" and not after_dd:
            after_dd = True
            cleaned.append(tok)
            continue
        if not after_dd and tok == "--json":
            json_mode = True
            continue
        cleaned.append(tok)
    return json_mode, cleaned


def _resolve_project(name_or_path: str) -> Path:
    candidate = Path(name_or_path)
    if candidate.is_dir():
        return candidate.resolve()
    projects_root = (ROOT / "projects").resolve()
    proj_cand = (projects_root / name_or_path).resolve()
    if proj_cand.is_relative_to(projects_root) and proj_cand.is_dir():
        return proj_cand
    from reference_engine.common import project

    p = project(name_or_path)
    if p.is_dir():
        return p.resolve()
    from production_engine import workspace

    w = workspace.project_dir(name_or_path)
    if w.is_dir():
        return w.resolve()
    raise SchemaError(f"Project not found: {name_or_path}")


def _ffmpeg_filters(ffmpeg_bin: str | None) -> dict[str, bool]:
    if not ffmpeg_bin:
        return {"loudnorm": False, "ebur128": False, "rubberband": False, "libx264": False}
    out = {"loudnorm": False, "ebur128": False, "rubberband": False, "libx264": False}
    try:
        fp = subprocess.run([ffmpeg_bin, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15)
        text = fp.stdout
        for key in ("loudnorm", "ebur128", "rubberband"):
            out[key] = f" {key} " in text
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        ep = subprocess.run([ffmpeg_bin, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15)
        out["libx264"] = "libx264" in ep.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _run_doctor(*, offline_core: bool = False) -> tuple[bool, dict[str, Any], list[str]]:
    import settings
    from blender_runtime import probe_host_profile, source_info

    warnings: list[str] = []
    py_ok = sys.version_info >= (3, 12)
    modules = {pip_name: importlib.util.find_spec(mod) is not None for mod, pip_name in CORE_MODULES}
    cairo_lib = ctypes.util.find_library("cairo")
    ffmpeg_bin = shutil.which("ffmpeg")
    ffprobe_bin = shutil.which("ffprobe")
    filters = _ffmpeg_filters(ffmpeg_bin)
    blender = settings.blender_exe(required=False)
    host_profile = None
    if blender:
        try:
            host_profile = probe_host_profile(blender)
        except Exception as exc:
            warnings.append(f"Blender host profile probe failed: {exc}")
    else:
        warnings.append("Blender 5.x+ unavailable on this host; native 3D render gates require Blender.")

    from visual_asset_engine.construction import isolation

    builder_sandbox = isolation.probe()
    if not builder_sandbox["enforced"]:
        warnings.append(
            f"Custom builder OS sandbox unavailable ({builder_sandbox['reason']}); "
            "custom recipes need --allow-trusted-scripts on this host."
        )

    core_ok = (
        py_ok
        and all(modules.values())
        and bool(cairo_lib)
        and bool(ffmpeg_bin)
        and bool(ffprobe_bin)
        and filters["loudnorm"]
        and filters["ebur128"]
        and filters["libx264"]
    )
    if not filters["rubberband"]:
        warnings.append("FFmpeg rubberband filter absent (optional time-stretch filter).")

    data = {
        "python": sys.version.split()[0],
        "python_ok": py_ok,
        "modules": modules,
        "libcairo2": cairo_lib,
        "ffmpeg": ffmpeg_bin,
        "ffprobe": ffprobe_bin,
        "ffmpeg_filters": filters,
        "blender": blender,
        "blender_available": bool(blender),
        "host_profile": host_profile,
        "blender_source": source_info(),
        "builder_sandbox": builder_sandbox,
        "sandbox_net_isolation": builder_sandbox["sandbox_net_isolation"],
        "offline_core_ok": core_ok,
        "mode": "offline-core" if offline_core else "full",
    }
    ok = core_ok if offline_core else (core_ok and bool(blender))
    return ok, data, warnings


def _delegate_py(script: str, args: Sequence[str]) -> dict[str, Any]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / script), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SubprocessFailureError(
            f"Delegated command failed: {script} {' '.join(args)}",
            details={"returncode": proc.returncode, "stderr": proc.stderr[-2000:], "stdout": proc.stdout[-2000:]},
        )
    text = proc.stdout.strip()
    if text:
        try:
            return {"output": json.loads(text), "stderr": proc.stderr.strip()}
        except json.JSONDecodeError:
            return {"output": text, "stderr": proc.stderr.strip()}
    return {"output": "", "stderr": proc.stderr.strip()}


def _physics_bake(args: argparse.Namespace) -> dict[str, Any]:
    from physics_engine import vfx_bake

    if args.hash_colliders:
        if not args.blend:
            raise SchemaError("--hash-colliders reads objects from --blend")
        return vfx_bake.collider_hashes(args.hash_colliders, blend=args.blend, root=ROOT)
    if args.score:
        if not (args.context and args.effect):
            raise SchemaError("--score needs --context and --effect")
        from director_engine.creative.atelier import bake_request

        document = read_json_strict(args.score)
        entry, fps = bake_request(document, read_json_strict(args.context), args.effect)
        if args.shot is None:
            args.shot = str(next(r for r in document["vfx_briefs"] if r["brief_id"] == args.effect)["shot_id"])
    else:
        if not args.fps:
            raise SchemaError("--entry needs --fps")
        from vfx_engine.recipe import scene_effect

        document = read_json_strict(args.entry)
        entry, fps = scene_effect(document), args.fps
    result = vfx_bake.run_bake(entry, fps, root=ROOT, out=args.out, blend=args.blend,
                               domains=vfx_bake.parse_domains(args.domain), rebake=args.rebake,
                               delta_root=args.delta_root, shot_id=args.shot)
    if args.write:
        if args.score:
            row = next(r for r in document["vfx_briefs"] if r["brief_id"] == args.effect)
            path = args.score
        else:
            row, path = document, args.entry
        row["caches"] = result["caches"]
        write_json_atomic(path, document)
        result["written_to"] = str(path)
    return result


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="production_studio.py",
        description="Unified 12-verb Studio controller (all verbs accept --json).",
    )
    ap.add_argument("--json", action="store_true", help="Emit studio-cli/v1 JSON envelope on stdout.")
    sub = ap.add_subparsers(dest="verb", required=True)

    # 1. project
    vp = sub.add_parser("project", help="Project lifecycle, snapshots, resume, migration, archive.")
    ps = vp.add_subparsers(dest="action", required=True)
    p = ps.add_parser("new", help="Create a new project workspace.")
    p.add_argument("name")
    p.add_argument("--mode", choices=("reference", "script", "hybrid", "series"), default="script")
    p.add_argument("--source", default=None)
    p.add_argument("--handoff", default=None, help="Vendor-agnostic studio-handoff/v1 bundle directory (stops at G1 Scope Lock).")
    p.add_argument("--reference")
    p.add_argument("--full", action="store_true")
    p.add_argument("--vlm", action="store_true")
    p.add_argument("--cuts")
    p = ps.add_parser("resume", help="Resume project from ProjectSnapshot.")
    p.add_argument("project")
    p = ps.add_parser("migrate", help="Non-mutating RC2 project migration to project-snapshot/v1.")
    p.add_argument("src")
    p.add_argument("dst")
    p = ps.add_parser("status", help="Inspect project workflow and snapshot status.")
    p.add_argument("project")
    p = ps.add_parser("archive", help="Archive a project directory to a tar.gz bundle.")
    p.add_argument("project")
    p.add_argument("output")

    p = ps.add_parser("memory", help="Studio memory and Studio-RSI: evidence, wave packs, blind duels, champions.")
    p.add_argument("operation", choices=("ingest", "status", "export", "import", "keygen", "baseline", "triage",
                                         "duel", "pick", "trial", "promote", "rollback"))
    p.add_argument("path", nargs="?",
                   help="ingest: evidence.jsonl|feedback.json; export: folder; import: pack; keygen: key file; "
                        "baseline: reel.json; duel: duel.json; pick: picks.json; promote: continuity.json; "
                        "rollback: release sha256 or v0")
    p.add_argument("--root", default=None, help="Memory folder (default: ./studio_memory).")
    p.add_argument("--scope", default=None, help="medium/show/department/engine")
    p.add_argument("--key", default=None, help="Owner private key file (baseline, promote, rollback).")
    p.add_argument("--out", default=None, help="duel: new folder for the blind kit.")
    p.add_argument("--request", default=None, help="triage: a symptom the owner asks to work on now.")

    # 2. intake
    vi = sub.add_parser("intake", help="Source intake, frame extraction, tracking, observations.")
    isub = vi.add_subparsers(dest="action", required=True)
    p = isub.add_parser("analyze", help="Analyze source media or existing project and build full-res intake evidence.")
    p.add_argument("target", help="Source media file (with --project) or existing project name/path.")
    p.add_argument("--project", help="New project name under projects/ when analyzing a source media file.")
    p.add_argument("--full", action="store_true", help="Run offline rea_video decompose (--no-vlm --no-stems --no-ocr).")
    p.add_argument("--vlm", action="store_true", help="Run VLM-enabled rea_video decompose (requires STUDIO_ALLOW_EGRESS=1).")
    p.add_argument("--fps", help="Optional rational output FPS (e.g. 24000/1001, 24, 30).")
    p.add_argument("--cuts", help="Optional JSON file with reviewed source-frame cut indices.")
    p.add_argument("--transcribe", action="store_true", help="Require word alignment (needs --transcript and a model).")
    p.add_argument("--transcript", help="UTF-8 text file with the words spoken in the source.")
    p.add_argument("--whisper-model", help="Local Faster Whisper model directory.")
    p = isub.add_parser("frames", help="Inspect frame count/stream metadata of a source video.")
    p.add_argument("media")
    p = isub.add_parser("track", help="Track a role bounding box in a shot.")
    p.add_argument("project")
    p.add_argument("shot")
    p.add_argument("role")
    p.add_argument("--box", nargs=4, type=float, required=True)
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p = isub.add_parser("observe", help="Build or load validated observation-set/v1 bundle for a project.")
    p.add_argument("project")
    p.add_argument("--colmap", action="store_true", help="Solve cameras with PyCOLMAP.")
    p.add_argument("--baseline-m", type=float, help="Real distance between the first two cameras, to set scale.")
    p.add_argument("--landmarks", help="JSON of moving-actor landmarks to triangulate.")

    # 3. plan
    vpl = sub.add_parser("plan", help="Plan initialization, validation, beats, shots, disk budget.")
    plsub = vpl.add_subparsers(dest="action", required=True)
    p = plsub.add_parser("init", help="Initialize plan metadata via workflow.gate_plan.")
    p.add_argument("project")
    p = plsub.add_parser("validate", help="Validate project structure and plan.")
    p.add_argument("project")
    p = plsub.add_parser("beats", help="List beats in plan.json or reference_plan.json.")
    p.add_argument("project")
    p = plsub.add_parser("shots", help="List shots across beats.")
    p.add_argument("project")
    p = plsub.add_parser("budget", help="Estimate project render disk budget.")
    p.add_argument("project")
    p.add_argument("--frames", type=int, required=True)
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)

    # 4. asset
    va = sub.add_parser("asset", help="Asset inventory, CAS registry, construction build, inspect, turnaround.")
    asub = va.add_subparsers(dest="action", required=True)
    p = asub.add_parser("list", help="List registered and discovered assets.")
    p.add_argument("--query", default="")
    p = asub.add_parser("search", help="Search asset inventory.")
    p.add_argument("query")
    p = asub.add_parser("register", help="Register an asset file into CAS asset_registry.")
    p.add_argument("asset_id")
    p.add_argument("path")
    p.add_argument("--revision", default="v1")
    p.add_argument("--license", dest="source_license", default="CC0-1.0")
    p.add_argument("--producer", default="cli")
    p = asub.add_parser("build", help="Delegate to visual_asset_engine.construction.service.")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p = asub.add_parser("inspect", help="Inspect asset metadata via CAS registry or visual_asset_studio.")
    p.add_argument("asset_id")
    p = asub.add_parser("turnaround", help="Render multi-angle turnaround (requires Blender).")
    p.add_argument("asset")
    p.add_argument("output")
    p.add_argument("--cpu", action="store_true")

    # 5. world
    vw = sub.add_parser("world", help="World build, dressing, inspection, and export via studio_tools.")
    wsub = vw.add_subparsers(dest="action", required=True)
    for act in ("build", "dress", "inspect", "export", "reconstruct"):
        p = wsub.add_parser(act, help=f"World {act} operation.")
        p.add_argument("args", nargs=argparse.REMAINDER)

    # 6. character
    vc = sub.add_parser("character", help="Character inspect, face list, bind, smoke.")
    csub = vc.add_subparsers(dest="action", required=True)
    for act in ("inspect", "face", "bind", "smoke"):
        p = csub.add_parser(act, help=f"Character {act} operation.")
        p.add_argument("args", nargs=argparse.REMAINDER)

    # 7. motion
    vm = sub.add_parser("motion", help="Motion compile, retarget, solve, smoke.")
    msub = vm.add_subparsers(dest="action", required=True)
    for act in ("compile", "retarget", "solve", "smoke"):
        p = msub.add_parser(act, help=f"Motion {act} operation.")
        p.add_argument("args", nargs=argparse.REMAINDER)

    # 8. physics
    vph = sub.add_parser("physics", help="Effect-cache bake and verify, smoke.")
    phsub = vph.add_subparsers(dest="action", required=True)
    p = phsub.add_parser("bake", help="Bake and pin the simulated layers of one vfx brief (requires Blender).")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--score", help="Authored creative score holding the brief (needs --context and --effect).")
    source.add_argument("--entry", help="A placed effect {brief, caches, cadence} as JSON (needs --fps).")
    source.add_argument("--hash-colliders", nargs="+", metavar="OBJECT", help="Print anchors.colliders hashes.")
    p.add_argument("--context", help="JSON written by `studio_tools.py creative-context`.")
    p.add_argument("--effect", help="brief_id inside --score.")
    p.add_argument("--fps", help="Film frame rate for --entry, e.g. 24 or 24000/1001.")
    p.add_argument("--blend", help="The shot's set, with targets, colliders and fluid domains.")
    p.add_argument("--domain", action="append", metavar="NODE=OBJECT", help="Fluid domain of a solver layer.")
    p.add_argument("--out", help="Cache directory inside the studio (default vfx_caches/<id>-<graph>).")
    p.add_argument("--delta-root", help="Project folder that receives the brief's state_delta_out.")
    p.add_argument("--shot", help="Source shot id of the state delta (taken from the brief with --score).")
    p.add_argument("--rebake", action="store_true", help="Replace stale caches instead of refusing them.")
    p.add_argument("--write", action="store_true", help="Record the cache paths on the brief in --score/--entry.")
    p = phsub.add_parser("verify", help="Fail closed unless pinned caches are present and unchanged.")
    p.add_argument("manifests", nargs="+", help="vfx-cache/v1 manifest.json files.")
    p = phsub.add_parser("pin-sequence", help="Binary playback copy of a registered mesh sequence (requires Blender).")
    p.add_argument("asset", help="Simulation library ID.")
    p = phsub.add_parser("smoke", help="Physics smoke operation.")
    p.add_argument("args", nargs=argparse.REMAINDER)

    # 9. render
    vr = sub.add_parser("render", help="Proxy previs, preflight stills, shot, sequence, batch.")
    rsub = vr.add_subparsers(dest="action", required=True)
    p = rsub.add_parser("previs", help="Render proxy previsualization animatic via SceneCompiler.")
    p.add_argument("project")
    p.add_argument("output", nargs="?", default=None)
    p.add_argument("--fps", type=str, default=None)
    p.add_argument("--format", dest="format_spec", type=str, default=None)
    p.add_argument("--silent", action="store_true")
    p.add_argument("--shot", type=str, default="sh010")
    p.add_argument("--frames", type=str, default=None)
    p.add_argument("--samples", type=int, default=8)
    p.add_argument("--engine", type=str, default="BLENDER_EEVEE_NEXT")
    p.add_argument("--allow-cpu-fallback", action="store_true")
    p = rsub.add_parser("still", help="Render diagnostic preflight stills (requires Blender).")
    p.add_argument("project")
    p.add_argument("output")
    p.add_argument("--quality", choices=("preview", "final"), default="preview")
    p.add_argument("--budget", type=int, default=12)
    p = rsub.add_parser("shot", help="Compile/render a shot via SceneCompiler or evaluate gate_render.")
    p.add_argument("project")
    p.add_argument("shot_id", nargs="?", default=None)
    p.add_argument("--tier", choices=("proxy", "production_native"), default=None)
    p.add_argument("--format", dest="format_spec", type=str, default=None)
    p.add_argument("--fps", type=str, default=None)
    p.add_argument("--engine", type=str, default=None)
    p.add_argument("--samples", type=int, default=None)
    p.add_argument("--quality", choices=("preview", "final"), default="preview")
    p.add_argument("--silent", action="store_true")
    p.add_argument("--frames", type=str, default=None)
    p.add_argument("--allow-cpu-fallback", action="store_true")
    p = rsub.add_parser("sequence", help="Render sequence via SceneCompiler or legacy batch.")
    p.add_argument("project")
    p.add_argument("--format", dest="format_spec", type=str, default=None)
    p.add_argument("--fps", type=str, default=None)
    p.add_argument("--tier", choices=("proxy", "production_native"), default="production_native")
    p.add_argument("--engine", type=str, default=None)
    p.add_argument("--samples", type=int, default=None)
    p.add_argument("--quality", choices=("preview", "final"), default="preview")
    p.add_argument("--jobs", type=int, default=None)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--silent", action="store_true")
    p.add_argument("--frames", type=str, default=None)
    p.add_argument("--allow-cpu-fallback", action="store_true")
    p.add_argument("--bundle", type=str, default=None, help="Execute a packaged ShotRenderBundle directory.")
    p = rsub.add_parser("bundle", help="Two-phase headless run of a sealed wire bundle (previs, owner go, final).")
    p.add_argument("bundle", help="Bundle directory, or the package sha256 of a bundle in the inbox.")
    p.add_argument("--run", required=True, help="Run name; relaunching with the same name resumes.")
    p.add_argument("--epoch", type=int, default=1)
    p.add_argument("--store", choices=("local", "drive"), default="local")
    p.add_argument("--store-root", default=None)
    p.add_argument("--jobs-root", default=None)
    p.add_argument("--memory-root", default=None, help="Studio memory holding the pinned releases.")
    p.add_argument("--go-watch", default="file:/content/go.json", help="Comma list of file:<path> and/or drive.")
    p.add_argument("--go-timeout", type=float, default=1200.0)
    p.add_argument("--chunk-format", choices=("png8", "png16", "exr16"), default="png8")
    p.add_argument("--allow-texture-clamp", action="store_true",
                   help="Permit the 2048px texture rung of the out-of-memory ladder (flagged for owner review).")
    p.add_argument("--headless", action="store_true", help="Accepted for scripts; bundle runs are always headless.")
    p = rsub.add_parser("batch", help="Render multiple projects.")
    p.add_argument("quality", choices=("preview", "final"))
    p.add_argument("names", nargs="+")
    p.add_argument("--jobs", type=int, default=None)
    p.add_argument("--resume", action="store_true")

    # 10. audio
    vau = sub.add_parser("audio", help="Voice synthesis, alignment, mixing, and PCM/sync checks.")
    ausub = vau.add_subparsers(dest="action", required=True)
    p = ausub.add_parser("voice", help="Generate narration (blocked in reference mode).")
    p.add_argument("project")
    p.add_argument("--target", type=float, required=True)
    p = ausub.add_parser("align", help="Audio align operation.")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p = ausub.add_parser("mix", help="Master audio-cues/v1 via audio_tools.master or delegate to studio_tools.py.")
    p.add_argument("--cues", type=str, default=None)
    p.add_argument("--out", type=str, default=None)
    p.add_argument("--base-dir", type=str, default=".")
    p.add_argument("--linked-gain", action="store_true",
                   help="Bundle mastering: --cues is a studio-linked-mix/v1 spec and --out a directory.")
    p.add_argument("args", nargs=argparse.REMAINDER)
    p = ausub.add_parser("check", help="Verify decoded PCM rate/channels/drift of a media file.")
    p.add_argument("media")
    p.add_argument("--rate", type=int, default=48000)
    p.add_argument("--channels", type=int, default=2)
    p.add_argument("--tolerance", type=int, default=0)

    # 11. verify
    vv = sub.add_parser("verify", help="Preflight, audit, regression, doctor, smoke, capabilities, benchmark.")
    vsub = vv.add_subparsers(dest="action", required=True)
    p = vsub.add_parser("preflight", help="Run still preflight checks (requires Blender).")
    p.add_argument("project")
    p.add_argument("output")
    p.add_argument("--quality", choices=("preview", "final"), default="preview")
    p.add_argument("--budget", type=int, default=12)
    p = vsub.add_parser("audit", help="Verify video/audio stream metadata of a rendered film.")
    p.add_argument("project")
    p.add_argument("--quality", choices=("preview", "final"), default="final")
    p = vsub.add_parser("regression", help="Run isolated unittest suites against a frozen Studio archive.")
    p.add_argument("archive", nargs="?", default=None)
    p.add_argument("--archive", dest="archive_opt", default=None)
    p.add_argument("--suite", action="append", default=[])
    p.add_argument("--output")
    p.add_argument("--timeout", type=int, default=600)
    p = vsub.add_parser("doctor", help="Check Python, core deps, libcairo2, FFmpeg filters, and Blender.")
    p.add_argument("--offline-core", action="store_true", help="Pass when offline core deps are healthy even if Blender is absent.")
    p = vsub.add_parser("smoke", help="Run native Blender smoke suites or targeted offline smoke checks (--only intake).")
    p.add_argument("--only", choices=("intake",), help="Run a single targeted smoke check without Blender.")
    p = vsub.add_parser("capabilities", help="Inspect the capability catalog, or L2-probe the host and publish a studio-capability/v1 package.")
    p.add_argument("subop", nargs="?", default="catalog")
    p.add_argument("--probe-cpu", action="store_true", help="Run the CPU (no Blender) contract probe suite.")
    p.add_argument("--probe-markers", action="store_true", help="Render the 160x90 {0,1,F-1} Blender marker probe at b = f + K.")
    p.add_argument("--out-package", default=None, help="Directory for the published capability package (COMPLETE.json last).")
    p.add_argument("--probe-frames", type=int, default=48, help="Canonical frame count F for the marker probe.")
    p.add_argument("--frame-offset", type=int, default=240, help="Internal Blender pre-roll offset K.")
    p = vsub.add_parser("benchmark", help="Run or verify native fabrication diagnostic benchmark.")
    p.add_argument("operation", choices=("run", "verify"))
    p.add_argument("output")
    p = vsub.add_parser("release-parity", help="Verify byte-for-byte SHA-256 parity and leak hygiene between Latest and RRS editions.")
    p.add_argument("--latest", required=True)
    p.add_argument("--rrs", required=True)

    # 12. release
    vrel = sub.add_parser("release", help="Release gate approval, packaging, leak scanning, edition builds.")
    relsub = vrel.add_subparsers(dest="action", required=True)
    p = relsub.add_parser("approve", help="Evaluate workflow.gate_release for a project.")
    p.add_argument("project")
    p = relsub.add_parser("package", help="Package edition archive and SHA-256 manifest after leak scan.")
    p.add_argument("--bucket", choices=("latest", "rrs", "public"), required=True)
    p.add_argument("--output-dir", required=True)
    p.add_argument("--archive", action="store_true")
    p.add_argument("--materialize", action="store_true")
    p = relsub.add_parser("scan-leaks", help="Scan edition bucket or path for private leaks (exit 3 on hit).")
    p.add_argument("--bucket", choices=("latest", "rrs", "public"), default="rrs")
    p.add_argument("--path", action="append", default=[])
    p = relsub.add_parser("edition", help="Emit edition manifest and run private-leak scan.")
    p.add_argument("--bucket", choices=("latest", "rrs", "public"), required=True)
    p.add_argument("--output-dir")
    p.add_argument("--archive", action="store_true")
    p.add_argument("--materialize", action="store_true")

    from production_engine import inventory

    inventory.discover_adapters()
    for cmd_name in sorted(inventory.ADAPTER_REGISTRY.get_cli_commands()):
        ap_cmd = sub.add_parser(cmd_name, help=f"Adapter command: {cmd_name}.")
        ap_cmd.set_defaults(action=cmd_name, _adapter_cmd=cmd_name)
        ap_cmd.add_argument("args", nargs=argparse.REMAINDER)

    return ap


def _parse_frames_arg(raw: str | None) -> list[int] | None:
    if raw is None:
        return None
    text = raw.strip()
    if ":" in text:
        parts = text.split(":")
        if len(parts) != 2:
            raise SchemaError(f"Invalid --frames interval {raw!r}; expected N or start:end")
        lo, hi = int(parts[0]), int(parts[1])
        return [lo, hi]
    return [0, int(text)]


def _memory(args: argparse.Namespace) -> dict[str, Any]:
    from production_engine.memory.ledger import Ledger

    ledger = Ledger(args.root or ROOT / "studio_memory")
    op = args.operation
    if op == "status":
        return ledger.status()
    if op not in ("trial", "triage") and not args.path:
        raise SchemaError(f"project memory {op} needs a path")
    if op == "export":
        return {"pack": str(ledger.export_pack(args.path))}
    if op in ("ingest", "import"):
        source = Path(args.path)
        if not source.is_file():
            raise SchemaError(f"no such file: {source}")
        if op == "import":
            return {"added": ledger.import_pack(source)}
        if source.suffix == ".jsonl":
            return {"evidence_rows": ledger.ingest_evidence(source)}
        return {"feedback_items": ledger.ingest_feedback(source)}
    return _rsi(args, ledger)


def _rsi(args: argparse.Namespace, ledger: Any) -> dict[str, Any]:
    from production_engine.memory import champions

    op = args.operation
    if op == "keygen":
        return {"owner_public_key": champions.keygen(args.path),
                "next": "commit governance.lock and back up the key file"}
    office = champions.Office(ledger)
    parts = (args.scope or "").split("/")
    if len(parts) != 4 or not all(parts):
        raise SchemaError(f"project memory {op} needs --scope medium/show/department/engine")
    scope = dict(zip(("medium", "show", "department", "engine"), parts))
    if op in ("baseline", "promote", "rollback") and not args.key:
        raise SchemaError(f"project memory {op} needs --key <owner key file>")
    from studio_core.io import read_json_strict
    from studio_pipeline import rsi

    if op == "triage":
        return rsi.triage(ledger, scope, owner_request=args.request, office=office)
    if op == "trial":
        return office.evaluate(scope)
    if op == "rollback":
        sha = None if args.path == "v0" else args.path
        return {"event": office.rollback(scope, champions.load_key(args.key), sha)}
    source = Path(args.path).resolve()
    if op == "baseline":
        reel = rsi.reel_from(source.parent, read_json_strict(source), scope["department"])
        return {"event": office.baseline(scope, champions.load_key(args.key), reel)}
    if op == "promote":
        return {"event": office.promote(scope, champions.load_key(args.key), continuity=read_json_strict(source))}
    if op == "pick":
        return rsi.record_picks(office, scope, source)
    if not args.out:
        raise SchemaError("project memory duel needs --out <new folder>")
    if read_json_strict(source).get("scope") != scope:
        raise SchemaError("--scope differs from the duel manifest's scope")
    return rsi.open_duel(office, source, args.out)


def _dispatch(args: argparse.Namespace) -> tuple[bool, Any, list[str]]:
    verb, act = args.verb, args.action
    warnings: list[str] = []

    adapter_cmd = getattr(args, "_adapter_cmd", None)
    if adapter_cmd:
        from production_engine import inventory

        fn = inventory.ADAPTER_REGISTRY.get_cli_commands().get(adapter_cmd)
        if fn is None:
            raise SchemaError(f"Adapter command unavailable: {adapter_cmd}")
        rest = args.args[1:] if args.args[:1] == ["--"] else args.args
        return True, fn(rest), warnings

    if verb == "project" and act == "memory":
        return True, _memory(args), warnings

    if verb == "project":
        from production_engine import project_state, workflow

        if act == "new":
            if not args.handoff and not args.source:
                raise SchemaError("project new requires --source (or --handoff <bundle_dir>)")
            res = str(
                workflow.initialize(
                    args.name,
                    args.mode,
                    args.source,
                    args.reference,
                    args.full,
                    args.vlm,
                    args.cuts,
                    handoff_dir=args.handoff,
                )
            )
            return True, {"project": res}, warnings
        if act == "resume":
            d = _resolve_project(args.project)
            return True, project_state.resume_project(d), warnings
        if act == "migrate":
            src = Path(args.src).resolve()
            dst = Path(args.dst).resolve()
            if not src.is_dir():
                raise SchemaError(f"Source project directory does not exist: {src}")
            return True, project_state.migrate_rc2_project(src, dst), warnings
        if act == "status":
            d = _resolve_project(args.project)
            data = {"workflow": workflow.status(d)}
            if (d / "project_snapshot.json").is_file():
                data["snapshot"] = project_state.load_snapshot(d).to_dict()
            return True, data, warnings
        if act == "archive":
            d = _resolve_project(args.project)
            out = Path(args.output).resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=out.parent, prefix=".archive-", suffix=".tar.gz", delete=False) as tf:
                tmp = Path(tf.name)
            try:
                with tarfile.open(tmp, "w:gz") as tar:
                    tar.add(d, arcname=d.name)
                os.replace(tmp, out)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            return True, {"archive": str(out), "size_bytes": out.stat().st_size}, warnings

    if verb == "intake":
        from production_engine import evidence, workflow

        if act == "analyze":
            if args.project:
                from reference_engine.intake import analyze as intake_analyze

                src_path = Path(args.target).resolve(strict=True)
                d = intake_analyze(
                    src_path,
                    args.project,
                    full=bool(args.full),
                    vlm=bool(args.vlm),
                    cuts=args.cuts,
                    fps=args.fps,
                    project_root=ROOT / "projects",
                    transcribe=bool(args.transcribe),
                    transcript=Path(args.transcript).read_text(encoding="utf-8") if args.transcript else None,
                    model_dir=args.whisper_model,
                )
                with workflow.lock(d):
                    e = evidence.build(d)
                manifest = read_json_strict(d / "intake" / "intake_manifest.json")
                return (
                    True,
                    {
                        "project_dir": str(d),
                        "manifest": str(d / "intake" / "intake_manifest.json"),
                        "is_vfr": manifest["is_vfr"],
                        "fps": manifest["fps"],
                        "frames": len(manifest["frames"]),
                        "shots": len(e["shots"]),
                        "candidate_cuts": len(e["candidate_cuts"]),
                        "rea_decompose": manifest.get("rea_decompose"),
                    },
                    warnings,
                )
            d = _resolve_project(args.target)
            with workflow.lock(d):
                e = evidence.build(d)
            return True, {"shots": len(e["shots"]), "candidate_cuts": len(e["candidate_cuts"]), "path": str(d / "production_evidence/evidence.json")}, warnings
        if act == "frames":
            from studio_core.io import ffprobe_json

            return True, ffprobe_json(Path(args.media).resolve(strict=True)), warnings
        if act == "track":
            from reference_engine.tracking import build

            d = _resolve_project(args.project)
            with workflow.lock(d):
                return True, {"track_file": str(build(d, args.shot, args.role, args.box, args.start, args.end))}, warnings
        if act == "observe":
            from reference_engine.observations import build_observation_set, validate_observation_set

            d = _resolve_project(args.project)
            obs_path = d / "intake" / "observation_set.json"
            if (d / "intake" / "intake_manifest.json").is_file() or (d / "reference.json").is_file():
                doc = build_observation_set(d, write_file=True, use_colmap=args.colmap, baseline_m=args.baseline_m,
                                            landmarks=read_json_strict(args.landmarks) if args.landmarks else None)
                return True, validate_observation_set(doc, root=d), warnings
            if obs_path.is_file():
                return True, validate_observation_set(read_json_strict(obs_path), root=d), warnings
            ep = d / "production_evidence/evidence.json"
            if ep.is_file():
                return True, read_json_strict(ep), warnings
            raise SchemaError(f"Intake manifest/evidence missing in {d}; run `intake analyze` first")

    if verb == "plan":
        from production_engine import workflow

        d = _resolve_project(args.project)
        if act == "init":
            return True, workflow.gate_plan(d), warnings
        if act == "validate":
            return True, workflow.validate(d), warnings
        if act in ("beats", "shots"):
            plan_file = d / ("reference_plan.json" if (d / "reference_plan.json").is_file() else "plan.json")
            if not plan_file.is_file():
                raise SchemaError(f"No plan.json or reference_plan.json in {d}")
            doc = read_json_strict(plan_file)
            beats = doc.get("beats", [])
            if act == "beats":
                return True, {"source": plan_file.name, "beats": beats}, warnings
            shots = []
            for idx, b in enumerate(beats):
                shots.append({"beat": idx, "shot_id": b.get("shot_id", f"s{idx:03d}"), "keys": sorted(b.keys())})
            return True, {"source": plan_file.name, "shots": shots}, warnings
        if act == "budget":
            w, h = args.width, args.height
            if w is None or h is None:
                snap_file = d / "project_snapshot.json"
                if snap_file.is_file():
                    fp = read_json_strict(snap_file).get("format_profile") or {}
                    w = w or int(fp.get("width", 1920))
                    h = h or int(fp.get("height", 1080))
                elif (d / "cinematic.json").is_file():
                    from cinematic_engine import config as cine_config

                    rw, rh = map(int, cine_config.production_resolution(cine_config.load(d / "cinematic.json"), "final").split("x"))
                    w = w or rw
                    h = h or rh
                else:
                    w = w or 1920
                    h = h or 1080
            return True, workflow.disk_budget(d, args.frames, w, h), warnings

    if verb == "asset":
        from production_engine import inventory
        from production_engine.asset_registry import AssetRegistry

        if act == "list":
            return True, inventory.catalog(args.query), warnings
        if act == "search":
            return True, inventory.catalog(args.query), warnings
        if act == "register":
            reg = AssetRegistry()
            src = Path(args.path).resolve(strict=True)
            rec = reg.register_file(
                args.asset_id,
                src,
                revision_id=args.revision,
                source_license=args.source_license,
                producer_id=args.producer,
            )
            return True, rec, warnings
        if act == "build":
            from visual_asset_engine.construction.service import main as construction_main

            rest = args.args[1:] if args.args[:1] == ["--"] else args.args
            rc = construction_main(rest)
            return rc == 0, {"returncode": rc}, warnings
        if act == "inspect":
            reg = AssetRegistry()
            rec = reg.get(args.asset_id)
            if rec is not None:
                return True, rec, warnings
            return True, inventory.catalog(args.asset_id), warnings
        if act == "turnaround":
            from visual_asset_engine.turnaround import render

            out = render(args.asset, args.output, args.cpu)
            return True, {"output": str(out)}, warnings

    if verb == "world":
        rest = args.args[1:] if args.args[:1] == ["--"] else args.args
        if act == "reconstruct":
            return True, _delegate_py("studio_tools.py", ["place-reconstruct", *rest]), warnings
        return True, _delegate_py("studio_tools.py", rest or [act]), warnings

    if verb == "character":
        rest = args.args[1:] if args.args[:1] == ["--"] else args.args
        if act == "smoke":
            return True, _delegate_py("character_studio.py", ["smoke", *rest]), warnings
        if act == "face":
            return True, _delegate_py("character_studio.py", ["face-list", *rest]), warnings
        if act == "inspect":
            return True, _delegate_py("character_studio.py", ["inspect", *rest]), warnings
        return True, _delegate_py("studio_tools.py", rest or ["starter-catalog"]), warnings

    if verb == "motion":
        rest = args.args[1:] if args.args[:1] == ["--"] else args.args
        if act == "smoke":
            return True, _delegate_py("motion_studio.py", ["smoke", *rest]), warnings
        return True, _delegate_py("motion_studio.py", rest or ["list"]), warnings

    if verb == "physics":
        if act == "bake":
            return True, _physics_bake(args), warnings
        if act == "verify":
            from vfx_engine.caches import verify_cache

            return True, {"caches": [{"manifest": m, **verify_cache(m)} for m in args.manifests]}, warnings
        if act == "pin-sequence":
            from physics_engine import vfx_bake

            return True, vfx_bake.pin_sequence(args.asset, root=ROOT), warnings
        rest = args.args[1:] if args.args[:1] == ["--"] else args.args
        return True, _delegate_py("physics_studio.py", ["smoke", *rest]), warnings

    if verb == "render" and act == "bundle":
        from studio_pipeline import bundle_runner

        result = bundle_runner.run_bundle(
            bundle_runner.resolve_bundle(args.bundle, store=args.store, store_root=args.store_root),
            run_id=args.run, epoch=args.epoch, store=args.store, store_root=args.store_root,
            jobs_root=args.jobs_root, chunk_format=args.chunk_format, go_timeout=args.go_timeout, memory_root=args.memory_root,
            allow_texture_clamp=args.allow_texture_clamp,
            go_watch=tuple(s for s in (part.strip() for part in args.go_watch.split(",")) if s),
        )
        if result["state"] == "STOPPED":
            raise GateFailureError("run stopped by request", code="ERR_STOPPED", details=result)
        return result["ok"], result, warnings

    if verb == "render":
        from production_engine import workflow

        if act == "previs":
            from production_engine.runtime import progressive_previs

            from world_engine import shot_world

            d = _resolve_project(args.project)
            return True, progressive_previs.render(
                d,
                args.output,
                world=shot_world.for_shot(d, args.shot),
                fps=args.fps,
                format_spec=args.format_spec,
                silent=args.silent,
                shot_id=args.shot,
                frame_range=_parse_frames_arg(args.frames),
                samples=args.samples,
                engine=args.engine,
                allow_cpu_fallback=args.allow_cpu_fallback,
            ), warnings
        if act == "still":
            from production_engine.verify import still_preflight

            d = _resolve_project(args.project)
            return True, still_preflight.render(d, args.output, args.quality, args.budget), warnings
        if act == "shot":
            d = _resolve_project(args.project)
            compiler_mode = bool(
                args.shot_id
                or args.tier
                or args.format_spec
                or args.fps
                or args.engine
                or args.samples is not None
                or args.frames
            )
            if compiler_mode:
                from production_engine.runtime import native_scene_blender, scene_compiler
                from world_engine import shot_world

                shot_id = args.shot_id or "sh010"
                tier = args.tier or ("proxy" if args.quality == "preview" else "production_native")
                req_frames = _parse_frames_arg(args.frames)
                snap = read_json_strict(d / "project_snapshot.json") if (d / "project_snapshot.json").is_file() else {}
                snap_shot = (snap.get("shots") or {}).get(shot_id) or {}
                compile_frames = None if "frame_range" in snap_shot else req_frames
                rs = {
                    "engine": args.engine or "BLENDER_EEVEE_NEXT",
                    "samples": args.samples if args.samples is not None else (8 if tier == "proxy" else 32),
                    "denoiser": "NONE",
                    "chunk_frames": scene_compiler.DEFAULT_CHUNK_FRAMES,
                    "allow_cpu_fallback": args.allow_cpu_fallback,
                }
                audio_cfg = None if args.silent else None
                shot_dir = d / "shots" / shot_id
                rev_path = shot_dir / f"scene_revision_{tier}.json"
                rev = scene_compiler.compile_scene_revision(
                    d,
                    shot_id,
                    tier=tier,
                    fps=args.fps,
                    format_spec=args.format_spec,
                    frame_range=compile_frames,
                    world=shot_world.for_shot(d, shot_id),
                    audio=audio_cfg,
                    render_settings=rs,
                    out_path=rev_path,
                )
                build_res = native_scene_blender.build_scene(d, rev)
                render_res = native_scene_blender.render_scene(
                    d,
                    rev,
                    build_res["blend_path"],
                    frame_range=req_frames,
                    allow_cpu_fallback=args.allow_cpu_fallback,
                )
                return True, {"revision": rev.to_dict(), "build": build_res, "render": render_res}, warnings
            res = workflow.gate_render(d, args.quality)
            ok = res.get("status") in ("passed", "pass")
            if not ok:
                raise GateFailureError(f"Render gate failed for {d.name}", details=res)
            return True, res, warnings
        if act == "sequence":
            if args.bundle:
                from production_engine.runtime.sequence_runner import run_shot_bundle

                res = run_shot_bundle(
                    Path(args.bundle).resolve(strict=True),
                    allow_cpu_fallback=args.allow_cpu_fallback,
                )
                return True, res, warnings
            import settings

            d = _resolve_project(args.project)
            has_legacy_plan = (d / "reference_plan.json").is_file() or (d / "plan.json").is_file()
            compiler_mode = bool(
                args.format_spec
                or args.fps
                or args.engine
                or args.samples is not None
                or args.silent
                or args.frames
                or args.allow_cpu_fallback
                or ((d / "project_snapshot.json").is_file() and not has_legacy_plan)
            )
            if compiler_mode:
                from production_engine.runtime import native_scene_blender, scene_compiler
                from world_engine import shot_world

                snap = read_json_strict(d / "project_snapshot.json") if (d / "project_snapshot.json").is_file() else {}
                shot_ids = list((snap.get("shots") or {}).keys()) or ["sh010"]
                tier = args.tier or "production_native"
                req_frames = _parse_frames_arg(args.frames)
                results = []
                for sid in shot_ids:
                    snap_shot = (snap.get("shots") or {}).get(sid) or {}
                    compile_frames = None if "frame_range" in snap_shot else req_frames
                    rs = {
                        "engine": args.engine or "BLENDER_EEVEE_NEXT",
                        "samples": args.samples if args.samples is not None else (8 if tier == "proxy" else 32),
                        "denoiser": "NONE",
                        "chunk_frames": scene_compiler.DEFAULT_CHUNK_FRAMES,
                        "allow_cpu_fallback": args.allow_cpu_fallback,
                    }
                    rev_path = d / "shots" / sid / f"scene_revision_{tier}.json"
                    rev = scene_compiler.compile_scene_revision(
                        d,
                        sid,
                        tier=tier,
                        fps=args.fps,
                        format_spec=args.format_spec,
                        frame_range=compile_frames,
                        world=shot_world.for_shot(d, sid),
                        audio=None if args.silent else None,
                        render_settings=rs,
                        out_path=rev_path,
                    )
                    build_res = native_scene_blender.build_scene(d, rev)
                    render_res = native_scene_blender.render_scene(
                        d,
                        rev,
                        build_res["blend_path"],
                        frame_range=req_frames,
                        allow_cpu_fallback=args.allow_cpu_fallback,
                    )
                    results.append({"shot_id": sid, "revision": rev.to_dict(), "build": build_res, "render": render_res})
                return True, {"project": str(d), "shots": results}, warnings
            jobs = args.jobs if args.jobs is not None else settings.load()["render_jobs"]
            return True, workflow.batch([args.project], args.quality, jobs, args.resume), warnings
        if act == "batch":
            import settings

            jobs = args.jobs if args.jobs is not None else settings.load()["render_jobs"]
            return True, workflow.batch(args.names, args.quality, jobs, args.resume), warnings

    if verb == "audio":
        if act == "voice":
            from production_engine import kernel, workflow

            d = _resolve_project(args.project)
            if workflow.mode(d) == "reference":
                raise GateFailureError("Do not retime source audio in reference mode")
            if kernel.enrolled(d):
                raise GateFailureError("Narration is protected after design enrollment")
            if not 0 < args.target < 3600:
                raise SchemaError("Target duration must be positive and under one hour")
            with workflow.lock(d):
                run_checked([sys.executable, str(ROOT / "make_video.py"), "voice", args.project, "--target", str(args.target)], cwd=ROOT)
            return True, {"status": "prepared", "project": str(d)}, warnings
        if act == "mix" and args.linked_gain:
            if not args.cues or not args.out:
                raise SchemaError("--linked-gain needs --cues <studio-linked-mix/v1> and --out <dir>")
            from audio_tools.linked_master import master_from_file

            return True, master_from_file(args.cues, args.base_dir, args.out), warnings
        if act == "mix" and args.cues:
            if not args.out:
                raise SchemaError("--out is required when --cues is specified")
            from audio_tools.master import master_cues

            return True, master_cues(read_json_strict(args.cues), args.base_dir, args.out), warnings
        if act in ("align", "mix"):
            rest = args.args[1:] if args.args[:1] == ["--"] else args.args
            return True, _delegate_py("studio_tools.py", rest or ["tool-catalog"]), warnings
        if act == "check":
            from production_engine.time_contracts import verify_decoded_pcm

            return True, verify_decoded_pcm(Path(args.media).resolve(strict=True), args.rate, args.channels, tolerance_samples=args.tolerance), warnings

    if verb == "verify":
        if act == "doctor":
            return _run_doctor(offline_core=args.offline_core)
        if act == "preflight":
            from production_engine.verify import still_preflight

            d = _resolve_project(args.project)
            return True, still_preflight.render(d, args.output, args.quality, args.budget), warnings
        if act == "audit":
            from production_engine import workflow

            d = _resolve_project(args.project)
            return True, workflow.verify(d, args.quality), warnings
        if act == "regression":
            from production_engine import editions
            from tests.regression_runner import run as run_regression

            archive_arg = args.archive_opt or args.archive
            if archive_arg:
                arch_p = Path(archive_arg).resolve()
                if not arch_p.is_file():
                    raise PathSafetyError(f"Regression archive not found: {arch_p}")
                suites = args.suite or ["tests/core", "tests/docs_contracts"]
                res = run_regression(
                    arch_p,
                    output=Path(args.output).resolve() if args.output else None,
                    suites=suites,
                    timeout=int(args.timeout),
                )
            else:
                with tempfile.TemporaryDirectory(prefix="studio-regression-src-") as td:
                    arch_p = Path(td) / "studio_working_tree.tar.gz"
                    files = editions.iter_bucket_files(ROOT, "latest")
                    with tarfile.open(arch_p, "w:gz") as tar:
                        for rel, fp in files:
                            tar.add(fp, arcname=rel, recursive=False)
                    suites = args.suite or ["tests/core", "tests/docs_contracts", "tests_slices"]
                    res = run_regression(
                        arch_p,
                        output=Path(args.output).resolve() if args.output else None,
                        suites=suites,
                        timeout=int(args.timeout),
                    )
            return bool(res.get("all_suites_passed", False)), res, warnings
        if act == "release-parity":
            from production_engine import editions

            res = editions.verify_release_parity(args.latest, args.rrs)
            return True, res, warnings
        if act == "smoke":
            if getattr(args, "only", None) == "intake":
                import time
                import numpy as np
                from PIL import Image
                from reference_engine.intake import (
                    analyze_still,
                    build_crop_transform,
                    map_points,
                    validate_crop_transform,
                )
                from reference_engine.observations import build_observation_set, validate_observation_set
                from reference_engine.perf_capture import capture_performance
                from visual_asset_engine.reconstruct import mask4_iou, validate_mask4

                t0 = time.monotonic()
                with tempfile.TemporaryDirectory(prefix="intake_smoke_") as td:
                    tp = Path(td)
                    still_p = tp / "still.png"
                    Image.new("RGB", (160, 90), (40, 80, 120)).save(still_p)
                    man = analyze_still(still_p, tp / "intake", crop_box=(10, 5, 110, 85), dst_size=(200, 160))
                    ct = validate_crop_transform(man["crop_transform"])
                    pts = np.array([[10.0, 5.0], [60.0, 45.0], [109.0, 84.0]])
                    rt = map_points(ct["dst_to_src"], map_points(ct["src_to_dst"], pts))
                    max_rt_err = float(np.max(np.abs(rt - pts)))
                    m = np.zeros((16, 16), dtype=np.uint8)
                    m[4:12, 4:12] = 255
                    m[0:2, 0:2] = 64
                    m[2:4, 2:4] = 128
                    validate_mask4(m)
                    iou = mask4_iou(m, m)["iou"]
                    perf = capture_performance(str(still_p), "prop_01", ["base", "tip"])
                    obs = build_observation_set(tp, write_file=True)
                    validate_observation_set(obs, root=tp)
                    from reference_engine.intake import analyze as video_intake

                    proj = video_intake(ROOT / "fixtures" / "vfr_clip.mp4", "smoke_video", project_root=tp)
                    video_obs = build_observation_set(proj)
                    validate_observation_set(video_obs, root=proj)
                elapsed = round(time.monotonic() - t0, 4)
                return (
                    True,
                    {
                        "only": "intake",
                        "elapsed_s": elapsed,
                        "crop_roundtrip_max_px": max_rt_err,
                        "mask4_self_iou": iou,
                        "perf_capture_status": perf.get("status"),
                        "observation_schema": obs["schema"],
                        "video_frames_validated": len(video_obs["frames"]),
                        "diag_cameras": [c["id"] for c in obs["cameras"]],
                    },
                    warnings,
                )
            import settings

            if not settings.blender_exe(required=False):
                raise RuntimeError("Blender unavailable; no actual acceptance renders run")
            outputs = {}
            for cli in ("cinematic.py", "character_studio.py", "motion_studio.py", "physics_studio.py", "visual_asset_studio.py"):
                outputs[cli] = _delegate_py(cli, ["smoke"])
            return True, outputs, ["Inspect actual renders; smoke is not final visual acceptance."]
        if act == "capabilities" and (args.probe_cpu or args.probe_markers):
            need_pkg = args.out_package
            if not need_pkg:
                raise SchemaError("--out-package is required with --probe-cpu/--probe-markers")
            from studio_pipeline import probe as _probe

            res = _probe.run_capability_probes(
                need_pkg,
                probe_cpu=args.probe_cpu,
                probe_markers=args.probe_markers,
                frames=args.probe_frames,
                frame_offset=args.frame_offset,
            )
            return True, res, warnings
        if act == "capabilities":
            from studio_registry.catalog import capability_catalog

            return True, capability_catalog(), warnings
        if act == "benchmark":
            from fabrication_engine import benchmark

            return True, getattr(benchmark, args.operation)(args.output), warnings

    if verb == "release":
        if act == "approve":
            from production_engine import workflow

            d = _resolve_project(args.project)
            res = workflow.gate_release(d)
            if res.get("status") not in ("passed", "pass"):
                raise GateFailureError(f"Release gate failed for {d.name}", details=res)
            return True, res, warnings
        if act == "scan-leaks":
            from production_engine import editions

            explicit = [Path(p).resolve() for p in args.path] if args.path else None
            res = editions.scan_leaks(ROOT, args.bucket, paths=explicit)
            if not res["ok"]:
                raise GateFailureError(
                    f"Private-leak scan failed for bucket '{args.bucket}' ({len(res['hits'])} hit(s))",
                    details=res,
                )
            return True, res, warnings
        if act in ("package", "edition"):
            from production_engine import editions

            res = editions.package_edition(
                ROOT,
                args.bucket,
                output_dir=args.output_dir,
                write_archive=args.archive,
                materialize=bool(getattr(args, "materialize", False)),
            )
            return True, res, warnings

    raise SchemaError(f"Unknown command: {verb} {act}")


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    json_mode, cleaned = _extract_json_flag(raw)
    parser = _build_parser()
    try:
        args = parser.parse_args(cleaned)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 2
        if json_mode and code != 0:
            _emit(
                ok=False,
                verb=" ".join(cleaned[:2]) if cleaned else "cli",
                error={"code": "USAGE_ERROR", "message": "Invalid CLI arguments", "details": {}},
                json_mode=True,
            )
        return code

    verb_label = f"{args.verb} {args.action}"
    try:
        ok, data, warnings = _dispatch(args)
        _emit(ok=ok, verb=verb_label, data=data, warnings=warnings, json_mode=json_mode)
        return 0 if ok else 1
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        if code == 0:
            return 0
        msg = str(exc.code) if isinstance(exc.code, str) and exc.code else f"Exited with code {code}"
        if json_mode:
            _emit(ok=False, verb=verb_label, error={"code": "SYSTEM_EXIT", "message": msg, "details": {}}, json_mode=True)
        elif isinstance(exc.code, str) and exc.code:
            print(exc.code, file=sys.stderr)
        return code
    except GateFailureError as exc:
        _emit(ok=False, verb=verb_label, error={"code": exc.code, "message": str(exc), "details": exc.details}, json_mode=json_mode)
        return 3
    except ResourceLimitError as exc:
        _emit(ok=False, verb=verb_label, error={"code": exc.code, "message": str(exc), "details": exc.details}, json_mode=json_mode)
        return 4
    except (SchemaError, PathSafetyError) as exc:
        _emit(ok=False, verb=verb_label, error={"code": exc.code, "message": str(exc), "details": exc.details}, json_mode=json_mode)
        return 2
    except StudioError as exc:
        _emit(ok=False, verb=verb_label, error={"code": exc.code, "message": str(exc), "details": exc.details}, json_mode=json_mode)
        return exc.exit_code or 1
    except (ValueError, OSError, KeyError, RuntimeError, TypeError, ImportError, IndexError, subprocess.CalledProcessError) as exc:
        _emit(ok=False, verb=verb_label, error={"code": type(exc).__name__, "message": str(exc), "details": {}}, json_mode=json_mode)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
