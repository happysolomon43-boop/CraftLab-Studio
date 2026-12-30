"""Shot backends for the bundle runner. The runner orchestrates; a backend builds and renders shots.

``BlenderBackend`` is the production path: the P02 scene compiler and the managed scene/render
workers. Canonical episode frames map to scene frames ``b = f + K`` only inside the ``.blend``; every
file name, seed and receipt stays canonical.
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Protocol

import blender_runtime
from production_engine.runtime import scene_compiler as sc
from studio_core.io import (GateFailureError, StudioError, read_json_strict, safe_file, sha256_file,
                            write_json_atomic)
from studio_core.types import need

ROOT = Path(__file__).resolve().parents[1]
SCENE_WORKER = ROOT / "blender" / "studio_scene_worker.py"
RENDER_WORKER = ROOT / "blender" / "studio_scene_render_worker.py"
BAKE_WORKER = ROOT / "blender" / "studio_sim_bake_worker.py"
ACTING_WORKER = ROOT / "blender" / "studio_acting_worker.py"
MASTER_WORKER = ROOT / "blender" / "studio_master_worker.py"
ACTING_JOB_SCHEMA = "studio-acting-job/v1"
BAKE_JOB_SCHEMA = "studio-sim-bake-job/v1"
SIM_PREROLL = 240
LOG_TAIL_BYTES = 8000
QUALITIES = ("previs", "final")


def shot_seed(bundle_ref: str, shot_id: str) -> int:
    """``uint31(sha256(bundle | shot))``: the same noise in every session that renders this shot."""
    digest = hashlib.sha256(f"{bundle_ref}|{shot_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


def freeze_spans(shot: dict[str, Any]) -> list[list[int]]:
    """Merged ``[start, end)`` windows where the picture is meant to be locked."""
    if shot["true_freeze"]:
        return [[shot["start_frame"], shot["end_frame"]]]
    holds = (shot.get("acting") or {}).get("holds", ())
    out: list[list[int]] = []
    for start, end in sorted((h["start_frame"], h["end_frame"]) for h in holds if h.get("true_freeze")):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def frame_name(frame: int) -> str:
    return f"frame_{frame:06d}.png"


class ShotBackend(Protocol):
    name: str
    net_isolation: str

    def build(self, shot: dict[str, Any], *, bundle_dir: Path, build_dir: Path, fps: tuple[int, int],
              resolution: tuple[int, int], frame_offset: int, bundle_ref: str) -> dict[str, Any]:
        """Stage the shot into ``build_dir``; the record is JSON and uses paths relative to it."""

    def render(self, record: dict[str, Any], *, build_dir: Path, frames: tuple[int, int], out_dir: Path,
               resolution: tuple[int, int], quality: str, overrides: dict[str, Any] | None = None,
               cancel_check: Callable[[], str | None] | None = None) -> dict[str, Any]:
        """Write canonical ``frame_%06d.png`` for ``[start, end)``; return engine/device evidence.

        ``overrides`` are OOM-ladder settings; ``cancel_check`` returns a reason to kill the job.
        """

    def verify(self, record: dict[str, Any], *, build_dir: Path) -> tuple[bool, Any]:
        """Re-open what was built and measure it."""


def _camera_placed(matrix: Any, wanted: list[float] | None, tolerance_m: float = 1e-4) -> bool:
    if wanted is None:
        return True
    return matrix is not None and all(abs(matrix[row][3] - wanted[row]) <= tolerance_m for row in range(3))


def _even(value: int) -> int:
    return max(2, value - value % 2)


class BlenderBackend:
    name = "blender"

    def __init__(self, work_dir: Path | str, *, netns: bool | None = None,
                 run_managed: Callable[..., dict[str, Any]] | None = None, timeout_s: float = 6 * 3600.0):
        self.work = Path(work_dir).resolve()
        self.run_managed = run_managed or blender_runtime.run_managed
        self.netns = self._netns_available() if netns is None else netns
        # Without namespaces the sanitized environment (no credentials, no autoexec) is what remains.
        self.net_isolation = "netns" if self.netns else "audit_hook"
        self.timeout_s = timeout_s

    @staticmethod
    def _netns_available() -> bool:
        if not sys.platform.startswith("linux") or not shutil.which("unshare"):
            return False
        import subprocess

        try:
            return subprocess.run([shutil.which("unshare"), "-r", "-n", "--", "true"],
                                  capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def _run(self, worker: Path, job: dict[str, Any], stem: Path, job_id: str,
             cancel_check: Callable[[], str | None] | None = None) -> dict[str, Any]:
        job_path = stem.parent / f"{stem.name}.job.json"             # with_suffix would eat ".build"
        receipt_path = stem.parent / f"{stem.name}.receipt.json"
        job_path.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(job_path, job, sort_keys=True)
        receipt_path.unlink(missing_ok=True)
        # A log file, never a pipe: nobody drains a pipe while the worker runs, so a long render would hang.
        log = stem.parent / f"{stem.name}.log"
        options: dict[str, Any] = {"cancel_check": cancel_check} if cancel_check else {}
        try:
            self.run_managed(worker, [job_path, receipt_path], project_dir=self.work / "managed", job_id=job_id,
                             timeout_s=self.timeout_s, log_path=log, netns=self.netns, **options)
        except StudioError as exc:
            if log.is_file():
                with open(log, "rb") as fh:
                    fh.seek(max(0, log.stat().st_size - LOG_TAIL_BYTES))
                    exc.details["log_tail"] = fh.read().decode("utf-8", errors="replace")
                if "ERR_UNBAKED_SIM" in exc.details["log_tail"]:
                    raise GateFailureError(f"{job_id}: a simulation is not baked", code="ERR_UNBAKED_SIM",
                                           details=exc.details) from exc
            raise
        need(receipt_path.is_file(), f"{worker.name} exited without a receipt ({job_id})", exc=GateFailureError)
        return read_json_strict(receipt_path)

    # ---- build ---------------------------------------------------------------------------------
    def build(self, shot, *, bundle_dir, build_dir, fps, resolution, frame_offset, bundle_ref):
        build_dir = Path(build_dir).resolve()
        sid = shot["id"]

        def stage(asset: dict[str, str], folder: str, suffix: str) -> Path:
            """Copy a digest-pinned bundle asset into the package so links survive relocation."""
            target = build_dir / folder / f"{asset['sha256']}{suffix}"
            if not target.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(safe_file(bundle_dir, asset["path"]), target)
            need(sha256_file(target) == asset["sha256"], f"staged asset changed: {asset['path']}",
                 exc=GateFailureError)
            return target

        masters = [{"subject_id": m["subject_id"], "collection": f"MASTER_{m['subject_id']}",
                    "blend_path": str(stage(m, "masters", ".blend")), "sha256": m["sha256"]}
                   for m in shot["masters"]]
        world = None
        if shot["world"] is not None:
            world = {"collection": shot["world"]["collection"], "sha256": shot["world"]["sha256"],
                     "blend_path": str(stage(shot["world"], "masters", ".blend"))}
        cameras = []
        for index, cam in enumerate(shot["cameras"]):
            spec = {k: v for k, v in cam.items() if k != "track"}
            spec.setdefault("active", index == 0)
            if cam.get("track") is not None:
                doc = read_json_strict(safe_file(bundle_dir, cam["track"]["path"]))
                keys = doc.get("frames") if isinstance(doc, dict) else doc
                need(isinstance(keys, list) and all(isinstance(k, dict) and "frame" in k for k in keys),
                     f"{sid}: camera track needs a list of keyed frames", exc=GateFailureError)
                track = build_dir / "tracks" / f"{sid}_{index}.json"
                write_json_atomic(track, {"frames": [{**k, "frame": int(k["frame"]) + frame_offset} for k in keys]},
                                  sort_keys=True)
                spec["track_ref"] = str(track)
            cameras.append(spec)

        engine = "CYCLES" if shot["engine"] == "CYCLES" else "BLENDER_EEVEE_NEXT"
        project = self.work / "project"
        project.mkdir(parents=True, exist_ok=True)
        shots_dir = build_dir / "shots"
        shots_dir.mkdir(parents=True, exist_ok=True)
        revision = sc.compile_scene_revision(
            project, sid, tier="production_native", fps=f"{fps[0]}/{fps[1]}",
            format_spec={"width": resolution[0], "height": resolution[1]},
            frame_range=[frame_offset + shot["start_frame"], frame_offset + shot["end_frame"]],
            masters=masters, world=world, cameras=cameras,
            render_settings={"engine": engine, "samples": shot["samples"],
                             "denoiser": "OIDN" if engine == "CYCLES" else "NONE", "allow_cpu_fallback": True},
            out_path=shots_dir / f"{sid}.revision.json")
        blend = shots_dir / f"{sid}.blend"
        job = sc.build_scene_job(revision, revision_path=shots_dir / f"{sid}.revision.json",
                                 out_blend_path=blend, rel_base_dir=shots_dir)
        receipt = self._run(SCENE_WORKER, job, shots_dir / f"{sid}.build", f"bundle_build_{sid}")
        sc.validate_build_receipt(receipt, expected_masters=[m["subject_id"] for m in masters], world=world)
        need(blend.is_file() and sha256_file(blend) == receipt["out_blend_sha256"],
             f"{sid}: saved scene differs from the build receipt", exc=GateFailureError)
        # Acting is keyed before the bake so that cloth and hair follow it. It also audits masters for scripts.
        acting = shot.get("acting") or {"step": 1, "holds": [], "direction": [], "actions": []}
        scene_sha, acted = receipt["out_blend_sha256"], None
        if masters or world or acting.get("carry"):
            acted = self._run(ACTING_WORKER, {"schema": ACTING_JOB_SCHEMA, "blend_path": str(blend), "shot": sid,
                                              "blend_sha256": scene_sha, "fps": list(fps),
                                              "frame_offset": frame_offset, "start_frame": shot["start_frame"],
                                              "end_frame": shot["end_frame"], **acting},
                              shots_dir / f"{sid}.acting", f"bundle_acting_{sid}")
            scene_sha = acted["out_blend_sha256"]
            need(sha256_file(blend) == scene_sha, f"{sid}: scene differs from the acting receipt",
                 exc=GateFailureError)
        baked = self._run(BAKE_WORKER, {"schema": BAKE_JOB_SCHEMA, "blend_path": str(blend), "shot": sid,
                                        "blend_sha256": scene_sha, "bundle_ref": bundle_ref,
                                        "preroll": SIM_PREROLL},
                          shots_dir / f"{sid}.bake", f"bundle_bake_{sid}")
        need(sha256_file(blend) == baked["out_blend_sha256"], f"{sid}: scene differs from the bake receipt",
             exc=GateFailureError)
        return {
            "id": sid, "start_frame": shot["start_frame"], "end_frame": shot["end_frame"],
            "blend": f"shots/{sid}.blend", "blend_sha256": baked["out_blend_sha256"], "sims": baked["baked"],
            "receipt": f"shots/{sid}.build.receipt.json", "engine": engine, "samples": shot["samples"],
            "camera_id": next(c["id"] for c in cameras if c["active"]), "frame_offset": frame_offset,
            # Where a track-less camera must stand; the verifier measures the saved scene against it.
            "camera_location": next((c.get("location") for c in cameras
                                     if c["active"] and not c.get("track_ref")), None),
            "seed": shot_seed(bundle_ref, sid), "true_freeze": shot["true_freeze"],
            "freeze_spans": freeze_spans(shot),
            "heaviest_frame": shot["heaviest_frame"], "fps": list(fps),
            "color": dict(revision.color),
            **({} if acted is None else {"acting": {k: acted[k] for k in ("actions", "hold_regions",
                                                                         "objects", "not_applied")}}),
        }

    # ---- show masters --------------------------------------------------------------------------
    def pack_master(self, source: Path, sha256: str, out_dir: Path) -> dict[str, Any]:
        job = {"schema": "show-master-job/v1", "blend_path": str(source), "blend_sha256": sha256,
               "out_dir": str(Path(out_dir).resolve())}
        stem = self.work / "jobs" / f"master_{sha256[:16]}"
        receipt = self._run(MASTER_WORKER, job, stem, f"bundle_master_{sha256[:16]}")
        packed = Path(out_dir).resolve() / f"{receipt['sha256']}.blend"
        need(packed.is_file() and sha256_file(packed) == receipt["sha256"],
             "packed show master differs from its receipt", exc=GateFailureError)
        return receipt

    # ---- render --------------------------------------------------------------------------------
    def render(self, record, *, build_dir, frames, out_dir, resolution, quality, overrides=None,
               cancel_check=None):
        need(quality in QUALITIES, f"quality is one of {QUALITIES}")
        start, end = frames
        need(record["start_frame"] <= start < end <= record["end_frame"], "render range outside the shot",
             exc=GateFailureError)
        out_dir = Path(out_dir).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        final = quality == "final"
        cycles = record["engine"] == "CYCLES"
        job = {
            "schema": sc.SCENE_RENDER_JOB_SCHEMA,
            "blend_path": str(Path(build_dir).resolve() / record["blend"]),
            "blend_sha256": record["blend_sha256"],
            "frames": [start, end], "fps_rational": f"{record['fps'][0]}/{record['fps'][1]}",
            "format": {"width": _even(resolution[0]), "height": _even(resolution[1])},
            "camera_id": record["camera_id"], "out_dir": str(out_dir), "file_pattern": "frame_%06d.png",
            "engine": record["engine"], "device_preference": ["OPTIX", "CUDA", "HIP", "METAL", "ONEAPI", "CPU"],
            "allow_cpu_fallback": True,
            "samples": record["samples"] if final else max(1, min(record["samples"], 8)),
            "denoiser": "OIDN" if cycles else "NONE", "color": record["color"],
            "frame_offset": record["frame_offset"], "shot_seed": record["seed"],
            "true_freeze": record["true_freeze"], "freeze_seed_frame": record["start_frame"],
            "freeze_spans": record.get("freeze_spans", []),
            "require_baked_sims": True,
            **({"channel_a": record["channel_a"]} if record.get("channel_a") else {}),
            **({"finish": record["finish"]} if record.get("finish") else {}),
        }
        overrides = dict(overrides or {})
        if overrides.pop("device", None) == "CPU":
            job["device_preference"] = ["CPU"]
        job.update(overrides)                                      # tile_size, persistent_data, ...
        stem = self.work / "jobs" / f"{record['id']}_{quality}_{start:06d}"   # never inside a package
        receipt = self._run(RENDER_WORKER, job, stem, f"bundle_{quality}_{record['id']}_{start}", cancel_check)
        sc.validate_render_receipt(receipt, expected_frames=(start, end))
        for frame in range(start, end):
            path = out_dir / frame_name(frame)
            need(path.is_file() and sha256_file(path) == receipt["sha256_manifest"].get(path.name),
                 f"{record['id']}: frame {frame} is missing or differs from the receipt", exc=GateFailureError)
        return {"engine": receipt["actual_engine"], "device": receipt["actual_device"],
                "warnings": list(receipt.get("warnings", []))}

    def verify(self, record, *, build_dir):
        build_dir = Path(build_dir)
        receipt = read_json_strict(build_dir / record["receipt"])
        want = [record["frame_offset"] + record["start_frame"], record["frame_offset"] + record["end_frame"]]
        measured = {"frame_range": receipt.get("frame_range"), "expected": want,
                    "camera_bound": receipt.get("camera_matrix") is not None,
                    "camera_placed": _camera_placed(receipt.get("camera_matrix"), record.get("camera_location")),
                    "blend_sha256_ok": sha256_file(build_dir / record["blend"]) == record["blend_sha256"]}
        ok = (measured["frame_range"] == want and measured["camera_bound"] and measured["camera_placed"]
              and measured["blend_sha256_ok"])
        return ok, measured
