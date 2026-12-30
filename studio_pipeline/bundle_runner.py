"""Headless two-phase bundle execution: ``verify -> build -> previs -> wait_go -> render -> assemble -> publish``.

One chain of digests: ``build.json`` pins the bundle, ``previs.json`` pins the build, the owner's go
pins the previs, and ``receipt.json`` pins all three. Every step is idempotent: a relaunch with the
same ``--run`` reuses published packages and live chunks instead of rebuilding them.

Final frames are rendered in tar-packed chunks fenced by epoch (``chunk_ledger``, ``job_state``), watched
by a heartbeat supervisor, proven at session seams, and degraded down a fixed ladder when the GPU runs out.
"""
from __future__ import annotations

import builtins
import contextlib
import getpass
import io
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from audio_tools import linked_master as LM
from motion_engine import choreography
from production_engine import handoff_intake
from production_engine.runtime import chunk_ledger as CL
from production_engine.runtime import heartbeat as HB
from production_engine.runtime import job_state, package_store
from studio_core import wire
from studio_core.io import (GateFailureError, IntegrityError, ResourceLimitError, SchemaError, StudioError,
                            read_json_strict, safe_file, sha256_file, studio_root, write_json_atomic)
from studio_core.types import need
from studio_pipeline import bundle_plan, channel_a, masters as show_masters, releases as studio_releases
from studio_pipeline.backends import BlenderBackend, ShotBackend, frame_name
from studio_registry.executors import resolve_blanks

JOB_SCHEMA = "studio-job/v1"
BUILD_SCHEMA = "studio-build/v1"
PREVIS_SCHEMA = "studio-previs/v1"
CONTROL_DIR = ("01_Handoff_Inbox", "_control")
OUTBOX_DIR = "02_Studio_Outbox"
DEFAULT_WATCH = ("file:/content/go.json",)
CHUNK_FORMATS = ("png8", "png16")
EXIT_OK, EXIT_STOPPED = 0, 3


class Stopped(Exception):
    """The owner or the lab asked this run to halt."""

    def __init__(self, record: dict[str, Any]):
        super().__init__(record.get("reason", "stopped"))
        self.record = record


@contextlib.contextmanager
def headless() -> Iterator[None]:
    """Nothing may wait for a person: any prompt fails the run."""
    def prompt(*_a: Any, **_k: Any) -> str:
        raise GateFailureError("a step tried to prompt for input in a headless run", code="ERR_INTERACTIVE_PROMPT")

    saved = builtins.input, getpass.getpass, sys.stdin
    builtins.input, getpass.getpass, sys.stdin = prompt, prompt, io.StringIO("")
    try:
        yield
    finally:
        builtins.input, getpass.getpass, sys.stdin = saved


@contextlib.contextmanager
def sandbox(job_dir: Path) -> Iterator[None]:
    """Per-job HOME, temp, Blender config and cache; shared reference discovery is off."""
    dirs = {"HOME": "home", "TMPDIR": "tmp", "BLENDER_USER_CONFIG": "blender_config",
            "XDG_CACHE_HOME": "cache", "STUDIO_CACHE_DIR": "cache"}
    values = {key: str(job_dir / name) for key, name in dirs.items()}
    values["STUDIO_BUNDLE_MODE"] = "1"
    for name in set(dirs.values()):
        (job_dir / name).mkdir(parents=True, exist_ok=True)
    saved = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, value, sort_keys=True)


def _bytes(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=1) + "\n").encode("utf-8")


def _half(resolution: Sequence[int]) -> tuple[int, int]:
    return tuple(max(2, (int(v) // 2) - (int(v) // 2) % 2) for v in resolution)  # type: ignore[return-value]


def _link(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.unlink(missing_ok=True)
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)


def _tree(root: Path, prefix: str = "") -> dict[str, Path]:
    return {f"{prefix}{p.relative_to(root).as_posix()}": p for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != package_store.COMPLETE_NAME and not p.name.endswith(".part")}


class BundleRun:
    def __init__(self, bundle_dir: Path | str, *, run_id: str, epoch: int = 1, jobs_root: Path | str | None = None,
                 store: str = "local", store_root: Path | str | None = None,
                 go_watch: Sequence[str] = DEFAULT_WATCH, go_timeout: float = 1200.0, chunk_format: str = "png8",
                 backend: ShotBackend | None = None, poll_s: float = 5.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 engine_subtree_fn: Callable[[], str] | None = None,
                 blender_digest_fn: Callable[[], str] | None = None, ffmpeg: str = "ffmpeg",
                 allow_texture_clamp: bool = False, heartbeat_interval_s: float = HB.INTERVAL_S,
                 disk_usage: Callable[[str], Any] = shutil.disk_usage,
                 memory_root: Path | str | None = None, governance_lock: Path | str | None = None):
        need(bool(run_id) and all(c.isalnum() or c in "._-" for c in run_id) and not run_id.startswith("."),
             f"--run must be a plain name: {run_id!r}", exc=SchemaError)
        need(isinstance(epoch, int) and epoch >= 1, "--epoch is a positive integer", exc=SchemaError)
        need(chunk_format in CHUNK_FORMATS, f"--chunk-format supports {CHUNK_FORMATS}", exc=SchemaError)
        need(go_timeout >= 0, "--go-timeout must not be negative", exc=SchemaError)
        self.bundle_dir = Path(bundle_dir).resolve()
        self.run, self.epoch, self.chunk_format = run_id, epoch, chunk_format
        self.job = Path(jobs_root or studio_root() / "jobs").resolve() / run_id
        self.work = self.job / "work"
        self.store = store
        if store == "drive":
            self.drive: Path | None = package_store.store_root("drive", store_root)
            self.outbox = self.drive / OUTBOX_DIR
        else:
            need(store == "local", "--store is local or drive", exc=SchemaError)
            env = os.environ.get("STUDIO_DRIVE_ROOT", "").strip()
            self.drive = Path(env) if env else None
            self.outbox = Path(store_root).resolve() if store_root else self.job / "packages"
        self.watch = self._watch_sources(go_watch)
        self.go_timeout, self.poll_s, self.clock, self.sleep = float(go_timeout), float(poll_s), clock, sleep
        self.backend = backend
        self.engine_fn, self.blender_fn, self.ffmpeg = engine_subtree_fn, blender_digest_fn, ffmpeg
        self.state: dict[str, Any] = {}
        self.session = uuid.uuid4().hex
        self.allow_texture_clamp, self.heartbeat_interval_s = bool(allow_texture_clamp), heartbeat_interval_s
        self.disk_usage = disk_usage
        self.memory_root = Path(memory_root or studio_root() / "studio_memory").resolve()
        self.governance_lock = governance_lock
        self.heartbeat: HB.Heartbeat | None = None

    # ---- job state -------------------------------------------------------------------------------
    def _watch_sources(self, sources: Sequence[str]) -> list[tuple[str, Path | None]]:
        out: list[tuple[str, Path | None]] = []
        for source in sources:
            if source == "drive":
                need(self.drive is not None, "--go-watch drive needs STUDIO_DRIVE_ROOT", exc=SchemaError)
                out.append(("drive", None))
            else:
                need(source.startswith("file:") and len(source) > 5, f"unknown go source {source!r}", exc=SchemaError)
                out.append(("file", Path(source[5:]).expanduser()))
        need(bool(out), "--go-watch needs at least one source", exc=SchemaError)
        return out

    def _save(self, phase: str, state: str, **extra: Any) -> None:
        self.state.update(phase=phase, state=state, epoch=self.epoch, **extra)
        entry = {"phase": phase, "state": state, "epoch": self.epoch}
        history = self.state.setdefault("history", [])
        if not history or history[-1] != entry:
            history.append(entry)
        _write(self.job / "job.json", self.state)

    def _open(self, bundle_ref: str) -> None:
        path = self.job / "job.json"
        self.state = read_json_strict(path) if path.is_file() else {
            "schema": JOB_SCHEMA, "run": self.run, "bundle": bundle_ref, "history": []}
        if self.state.get("bundle") != bundle_ref:
            raise GateFailureError(f"run {self.run!r} belongs to another bundle", code="ERR_RUN_CONFLICT")
        if self.epoch < int(self.state.get("epoch", 1)):
            raise GateFailureError(f"epoch {self.epoch} is older than the run's epoch {self.state['epoch']}",
                                   code="ERR_FENCED")

    def _publish(self, name: str, stage: Path) -> str:
        job_state.check_fence(self.packages, self.epoch, self.session)
        doc = package_store.publish_package(self.packages / name, _tree(stage))
        shutil.rmtree(stage, ignore_errors=True)
        return package_store.package_ref(doc)

    # ---- supervised rendering ---------------------------------------------------------------------
    def _render(self, record: dict, *, build_dir: Path, frames: tuple[int, int], out_dir: Path,
                resolution: tuple[int, int], quality: str, overrides: dict[str, Any], phase: str,
                t_frame: float | None) -> dict[str, Any]:
        """One backend job under the stall watchdog: a wedged process is restarted once."""
        for attempt in (0, 1):
            for frame in range(*frames):
                (out_dir / frame_name(frame)).unlink(missing_ok=True)
            options: dict[str, Any] = {}
            if overrides:
                options["overrides"] = overrides
            if self.heartbeat is not None:
                limit = None if t_frame is None else HB.stall_after(t_frame)
                self.heartbeat.task(phase, record["id"], stall_after_s=limit, progress=lambda: sum(
                    (out_dir / frame_name(f)).is_file() for f in range(*frames)))
                options["cancel_check"] = self.heartbeat.stall_reason
            try:
                return self.backend.render(record, build_dir=build_dir, frames=frames, out_dir=out_dir,
                                           resolution=resolution, quality=quality, **options)
            except ResourceLimitError as exc:
                if not str((exc.details or {}).get("cancelled", "")).startswith(HB.STALL_CODE):
                    raise
                if attempt:
                    raise GateFailureError(f"{record['id']}: render stalled twice", code=HB.STALL_CODE,
                                           details=exc.details) from exc
        raise AssertionError("unreachable")                                    # pragma: no cover

    def _escalate(self, record: dict, step: int, rows: list[dict], exc: BaseException) -> int:
        """Climb one rung after an out-of-memory failure, or stop with a declared gap."""
        step = CL.next_step(step, record["engine"], allow_texture_clamp=self.allow_texture_clamp)
        rows.append(CL.degradation(record["id"], step, str(exc)))
        if step == CL.GAP_STEP:
            self.state["degradations"] = rows
            raise GateFailureError(f"{record['id']}: out of memory with every permitted setting",
                                   code="ERR_VRAM_EXCEEDED", details={"degradations": rows}) from exc
        return step

    # ---- control files ----------------------------------------------------------------------------
    def _control_paths(self, kind: str) -> list[Path]:
        paths = []
        for source, path in self.watch:
            if source == "drive":
                paths.append(self.drive.joinpath(*CONTROL_DIR, self.bundle_hex, f"{kind}_{self.run}.json"))
            elif kind == "go":
                paths.append(path)
            else:
                paths += [path.parent / f"stop_{self.run}.json", path.parent / "stop.json"]
        return paths

    def _control(self, kind: str, schema: str) -> Iterator[tuple[Path, dict[str, Any], str]]:
        for path in self._control_paths(kind):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                raw_sha = sha256_file(path)
                doc = wire.validate(schema, read_json_strict(path))
            except (StudioError, OSError, ValueError):
                continue                                      # partially synced or malformed: look again later
            yield path, doc, raw_sha

    def check_stop(self) -> None:
        for path, doc, _sha in self._control("stop", wire.STOP_SCHEMA):
            if doc["bundle"] == self.bundle_ref and doc["run"] == self.run:
                raise Stopped({"reason": doc["reason"], "by": doc["by"], "path": str(path)})

    def find_go(self, previs_ref: str) -> tuple[dict[str, Any], str] | None:
        for path, doc, sha in self._control("go", wire.GO_SCHEMA):
            want = {"bundle": self.bundle_ref, "run": self.run, "previs": previs_ref, "decision": "go"}
            wrong = sorted(k for k, v in want.items() if doc[k] != v)
            if not wrong:
                return doc, sha
            note = {"file": str(path), "sha256": sha, "mismatched": wrong}
            if note not in self.state.setdefault("ignored_go", []):
                self.state["ignored_go"].append(note)
        return None

    def wait_go(self, previs_ref: str) -> tuple[dict[str, Any], str] | None:
        deadline = self.clock() + self.go_timeout
        while True:
            self.check_stop()
            found = self.find_go(previs_ref)
            if found is not None:
                return found
            if self.clock() >= deadline:
                return None
            self.sleep(min(self.poll_s, max(deadline - self.clock(), 0.0)))

    # ---- verify ----------------------------------------------------------------------------------
    def verify_bundle(self) -> dict[str, Any]:
        from production_engine.runtime.sequence_runner import compute_engine_subtree_sha256

        self.engine_sha = (self.engine_fn or compute_engine_subtree_sha256)()
        bundle = handoff_intake.validate_wire_bundle(
            self.bundle_dir, engine_subtree_fn=lambda: self.engine_sha, blender_digest_fn=self.blender_fn)
        self.bundle, self.bundle_ref = bundle, bundle["bundle_ref"]
        self.bundle_hex = self.bundle_ref.split(":", 1)[1]
        self.packages = self.outbox / self.bundle_hex / self.run
        return bundle

    def _existing(self, name: str, record_name: str, pins: dict[str, str]) -> tuple[dict, str] | None:
        """A published package that pins exactly ``pins``; anything else at that path is a conflict."""
        folder = self.packages / name
        complete = package_store.open_package(folder)
        if complete is None:
            return None
        record = read_json_strict(folder / record_name)
        wrong = sorted(k for k, v in pins.items() if record.get(k) != v)
        if wrong:
            raise IntegrityError(f"published {name}/ belongs to different inputs ({wrong}); use a new --run",
                                 code="ERR_PACKAGE_CONFLICT")
        return record, package_store.package_ref(complete)

    # ---- build -----------------------------------------------------------------------------------
    def _show_view(self) -> Any:
        path = next(rel for rel, e in self.bundle["files"].items() if e["role"] == "show_view")
        return read_json_strict(safe_file(self.bundle_dir, path))

    def _documents(self) -> dict[str, Any]:
        view = self._show_view()
        manifest = self.bundle["manifest"]
        context = {"source_token": manifest["read"], "breakdown_sha256": manifest["read"].split(":", 1)[1],
                   "style_profile_id": view.get("style_profile_id") if isinstance(view, dict) else None,
                   "timebase_ref": f"{manifest['fps'][0]}/{manifest['fps'][1]}"}
        return {rel: resolve_blanks(read_json_strict(safe_file(self.bundle_dir, rel)), context)
                for rel, e in sorted(self.bundle["files"].items()) if e["role"] == "contract"}

    def build(self) -> tuple[dict[str, Any], str, Path]:
        pins = {"bundle": self.bundle_ref, "engine_subtree_sha256": self.engine_sha}
        found = self._existing("build", "build.json", pins)
        if found is not None:
            return found[0], found[1], self.packages / "build"
        pins_of_style = channel_a.confirmed(self._show_view())
        plan, registry, ledger = bundle_plan.plan_bundle(self.bundle, self._documents(),     # nets 1 and 2
                                                         pins=pins_of_style)
        releases = studio_releases.load(self.bundle["studio_lock"]["studio_releases"], self._show_view(),
                                        self.memory_root, lock_path=self.governance_lock)
        releases.check_engines(plan.shots)
        release_gaps = releases.apply_acting(plan.shots)
        stage = self.work / "build_stage"
        shutil.rmtree(stage, ignore_errors=True)
        audio = stage / "audio"
        audio.mkdir(parents=True)
        mix = releases.apply_mix(plan.mix_spec())
        _write(audio / "mix.json", mix)
        LM.render_linked_master(mix, self.bundle_dir, audio, ffmpeg=self.ffmpeg)
        frame_offset = self.bundle["frame_offset"]
        resolution = self.bundle["manifest"]["resolution"]
        pins_of_masters = show_masters.pin(self.bundle_dir, plan.shots)
        records = []
        for shot in plan.shots:
            self.check_stop()
            records.append(self.backend.build(shot, bundle_dir=self.bundle_dir, build_dir=stage, fps=plan.fps,
                                              resolution=(resolution[0], resolution[1]),
                                              frame_offset=frame_offset, bundle_ref=self.bundle_ref))
            directed = shot.get("acting") or {}
            if any(directed.get(k) for k in ("holds", "direction", "actions", "carry")) and "acting" not in records[-1]:
                raise GateFailureError(f"{shot['id']}: this backend cannot key the directed acting "
                                       "(it needs a show master and an acting pass)", code="ERR_CAPABILITY")
        show_masters.check(self.bundle_dir, pins_of_masters)
        ca_overrides = channel_a.style_overrides(pins_of_style)
        if ca_overrides:
            for rec in records:
                rec["channel_a"] = dict(ca_overrides)
        releases.apply_records(records)                               # before the still and previs read them
        by_id = {r["id"]: r for r in records}
        still = self._build_still(plan.still, records, stage, (resolution[0], resolution[1]))

        plan.audio_dir = audio
        plan.verify_shot = lambda sid: self.backend.verify(by_id[sid], build_dir=stage)
        plan.verify_still = lambda result: self._verify_still(stage, (resolution[0], resolution[1]))
        solved = {a["id"]: a["metrics"] for r in records for a in r.get("acting", {}).get("actions", [])}

        def verify_action(action_id: str) -> tuple[bool, Any]:
            metrics = solved.get(action_id)
            ok = metrics is not None and max(metrics["max_gap_m"],
                                             metrics.get("measured_max_gap_m", 0.0)) <= metrics["limit_m"] + 1e-9
            return ok, metrics or {"missing": action_id}

        plan.verify_action = verify_action
        ledger = registry.verify(self.bundle["intent_ledger"]["intents"], ledger, plan)     # net 3
        ledger["capability_gaps"] += [
            {"id": f"acting:{r['id']}:{n['subject']}:{n['what']}", "reason": n["why"]}
            for r in records for n in r.get("acting", {}).get("not_applied", [])]
        ledger["capability_gaps"] += channel_a.gaps(pins_of_style) + release_gaps
        ledger["parameters"] = channel_a.ledger_rows(pins_of_style, plan.shots) + releases.ledger_rows()
        ledger["authority"], ledger["gates"] = "bundle", {
            "ST-G1": "bundle", "ST-G2": "bundle", "ST-G3": "bundle", "ST-G4": "deferred_to_producer"}
        _write(stage / "execution_ledger.json", ledger)
        if self.bundle["purpose"] == "kit_proof" and self.bundle["manifest"]["refs_a"]:
            profiles = channel_a.measure(self.bundle_dir, self.bundle, ffmpeg=self.ffmpeg,
                                         ffprobe=_ffprobe_beside(self.ffmpeg))
            by_digest = {e["sha256"]: rel for rel, e in sorted(self.bundle["files"].items())}
            turntables: list[dict[str, Any]] = []
            for row in self.bundle["manifest"]["refs_a"]:
                if row["sha256"] not in by_digest:
                    continue
                ref_path = safe_file(self.bundle_dir, by_digest[row["sha256"]])
                out_png = stage / "turntables" / f"{row['id']}_ab.png"
                out_mp4 = stage / "turntables" / f"{row['id']}_ab.mp4"
                tt = channel_a.build_ab_turntable(
                    ref_path, stage / "still_base.png", out_png, out_mp4=out_mp4,
                    label_a=f"A: {row['id']}", label_b="B: STUDIO", fps=plan.fps, ffmpeg=self.ffmpeg,
                )
                turntables.append({"id": row["id"],
                                   "sheet": f"turntables/{row['id']}_ab.png",
                                   **({"video": f"turntables/{row['id']}_ab.mp4"} if "video" in tt else {}),
                                   "size": tt["size"]})
            _write(stage / "ref_a_profiles.json", {"profiles": profiles, "proposed_pins": channel_a.propose(profiles),
                                                   "turntables": turntables, "confirmed": False})
        if self.bundle["purpose"] == "kit_proof":
            self._pack_show_masters(plan.shots, stage)
        _write(stage / "capability_gaps.json", {"gaps": ledger["capability_gaps"]})
        deltas = []
        for shot in plan.shots:
            pairs = [(a["plan"], a) for a in (shot.get("acting") or {}).get("actions", [])]
            if pairs:
                delta = choreography.state_delta(pairs, shot_id=shot["id"], end_frame=shot["end_frame"],
                                                 fps=plan.fps)
                choreography.verify_state_delta(delta, pairs, fps=plan.fps)
                deltas.append(delta)
        _write(stage / "state_deltas.json", {"deltas": deltas})
        _write(stage / "hold_regions.json", {"regions": [
            row for r in records for row in r.get("acting", {}).get("hold_regions", [])]})
        record = {"schema": BUILD_SCHEMA, **pins, "fps": list(plan.fps), "frames": plan.frames,
                  "samples": plan.samples, "resolution": list(resolution), "frame_offset": frame_offset,
                  "shots": records, "cuts": plan.cuts(), "still": still,
                  "masters": pins_of_masters}
        _write(stage / "build.json", record)
        ref = self._publish("build", stage)
        return record, ref, self.packages / "build"

    def _pack_show_masters(self, shots: list[dict[str, Any]], stage: Path) -> None:
        if not any(s.get("masters") or s.get("world") for s in shots):
            return
        pack_one = getattr(self.backend, "pack_master", None)
        if pack_one is None:
            raise GateFailureError("this backend cannot pack show masters", code="ERR_CAPABILITY")
        packed = show_masters.pack_show(self.bundle_dir, shots, self._show_view(), stage, pack_one)
        _write(stage / "masters.json", packed["manifest"])
        _write(stage / "masters_report.json", {"masters": packed["notes"]})

    def _build_still(self, spec: dict[str, Any] | None, records: list[dict], stage: Path,
                     resolution: tuple[int, int]) -> dict[str, Any]:
        """The promised thumbnail: one final-quality frame, cropped and captioned as ``still_spec`` says."""
        from PIL import Image, ImageDraw, ImageFont

        spec = spec or {"source_frame": self.bundle["frames"] // 2, "overlay_text": "", "zone": "bottom", "scale": 1.0}
        frame = spec["source_frame"]
        record = next(r for r in records if r["start_frame"] <= frame < r["end_frame"])
        source_dir = self.work / "still_source" / "frames"
        shutil.rmtree(source_dir.parent, ignore_errors=True)
        step, rows = 0, []
        while True:
            try:
                self._render(record, build_dir=stage, frames=(frame, frame + 1), out_dir=source_dir,
                             resolution=resolution, quality="final", overrides=CL.step_overrides(step),
                             phase="build", t_frame=None)
                break
            except Exception as exc:                           # noqa: BLE001 - only OOM is handled
                if not CL.is_oom(exc):
                    raise
                step = self._escalate(record, step, rows, exc)
        with Image.open(source_dir / frame_name(frame)) as source:
            image = source.convert("RGB")
        width, height = image.size
        cw, ch = int(round(width * spec["scale"])), int(round(height * spec["scale"]))
        left, top = (width - cw) // 2, (height - ch) // 2
        image = image.crop((left, top, left + cw, top + ch)).resize(resolution, Image.LANCZOS)
        image.save(stage / "still_base.png")
        if spec["overlay_text"]:
            draw = ImageDraw.Draw(image)
            size = max(12, resolution[1] // 14)
            limit = int(resolution[0] * 0.9)
            font = ImageFont.load_default(size=size)
            while size > 10 and draw.textlength(spec["overlay_text"], font=font) > limit:
                size -= 2
                font = ImageFont.load_default(size=size)
            x = (resolution[0] - draw.textlength(spec["overlay_text"], font=font)) / 2
            y = {"top": resolution[1] * 0.08, "center": (resolution[1] - size) / 2,
                 "bottom": resolution[1] * 0.92 - size}[spec["zone"]]
            draw.text((x, y), spec["overlay_text"], font=font, fill=(255, 255, 255),
                      stroke_width=max(1, size // 12), stroke_fill=(0, 0, 0))
        image.save(stage / "still.png")
        return {**spec, "degradations": rows} if rows else spec

    @staticmethod
    def _verify_still(stage: Path, resolution: tuple[int, int]) -> tuple[bool, Any]:
        from PIL import Image, ImageChops

        with Image.open(stage / "still.png") as still, Image.open(stage / "still_base.png") as base:
            box = ImageChops.difference(still.convert("RGB"), base.convert("RGB")).getbbox()
            measured = {"size": list(still.size), "overlay_bbox": list(box) if box else None}
            return tuple(still.size) == tuple(resolution), measured

    # ---- previs ----------------------------------------------------------------------------------
    def previs(self, build: dict, build_ref: str, build_dir: Path) -> tuple[dict[str, Any], str]:
        show_masters.check(self.bundle_dir, build.get("masters", {}))
        found = self._existing("previs", "previs.json", {"bundle": self.bundle_ref, "build": build_ref})
        if found is not None:
            return found
        stage = self.work / "previs_stage"
        shutil.rmtree(stage, ignore_errors=True)
        frames_dir = self.work / "previs_frames"
        shutil.rmtree(frames_dir, ignore_errors=True)
        probe_dir = stage / "probe_frames"
        resolution = build["resolution"]
        timing: dict[str, float] = {}
        calibration: dict[str, Any] = {}
        ladder: dict[str, Any] = {}
        calib_dir = self.work / "calibration"
        shutil.rmtree(calib_dir, ignore_errors=True)
        for record in build["shots"]:
            self.check_stop()
            self.backend.render(record, build_dir=build_dir, frames=(record["start_frame"], record["end_frame"]),
                                out_dir=frames_dir, resolution=_half(resolution), quality="previs")
            heavy = record["heaviest_frame"]
            step, rows = 0, []
            while True:
                probe = {"build_dir": build_dir, "frames": (heavy, heavy + 1), "resolution": tuple(resolution),
                         "quality": "final", "overrides": self._overrides(step), "phase": "previs",
                         "t_frame": None}
                try:
                    started = self.clock()
                    self._render(record, out_dir=probe_dir / record["id"], **probe)
                    timing[record["id"]] = round(max(self.clock() - started, 0.001), 3)
                    self._render(record, out_dir=calib_dir / record["id"], **probe)
                    break
                except Exception as exc:                       # noqa: BLE001 - only OOM is handled
                    if not CL.is_oom(exc):
                        raise
                    step = self._escalate(record, step, rows, exc)
            calibration[record["id"]] = CL.seam_delta(probe_dir / record["id"] / frame_name(heavy),
                                                      calib_dir / record["id"] / frame_name(heavy))
            ladder[record["id"]] = {"step": step, "degradations": rows}
        master = build_dir / "audio" / "master.wav"
        fps = tuple(build["fps"])
        film = LM.mux_film(frames_dir, master, stage / "previs.mp4", fps=fps, frames=build["frames"],
                           ffmpeg=self.ffmpeg)
        parity = LM.verify_av_parity(film, frames_dir, master, fps=fps, frames=build["frames"],
                                     cuts=build["cuts"], ffmpeg=self.ffmpeg)
        need(parity["ok"], f"previs failed A/V parity: {parity}", exc=GateFailureError)
        record = {"schema": PREVIS_SCHEMA, "bundle": self.bundle_ref, "build": build_ref, "t_frame_s": timing,
                  "calibration": calibration, "ladder": ladder, "av_parity": parity}
        _write(stage / "previs.json", record)
        return record, self._publish("previs", stage)

    # ---- render ----------------------------------------------------------------------------------
    def _overrides(self, step: int) -> dict[str, Any]:
        out = CL.step_overrides(step)
        if self.chunk_format == "png16":
            out["color_depth"] = "16"
        return out

    def _settings(self, build: dict, record: dict, step: int) -> dict[str, Any]:
        """Everything that changes pixels for a given build; part of every chunk's fingerprint."""
        return {"resolution": list(build["resolution"]), "engine": record.get("engine"),
                "samples": record.get("samples"), "format": self.chunk_format, "overrides": CL.step_overrides(step)}

    def _seam_breaks(self, record: dict, build: dict, build_dir: Path, shot_dir: Path, live: dict,
                     step: int, calibration: dict | None, t_frame: float) -> dict[str, Any] | None:
        """Re-render the last frame of each chunk another session made and compare."""
        probe_dir = shot_dir.parent / "seam"
        for span, chunk in sorted(live.items()):
            if chunk.session == self.session:
                continue
            frame = span[1] - 1
            self._render(record, build_dir=build_dir, frames=(frame, frame + 1), out_dir=probe_dir,
                         resolution=tuple(build["resolution"]), quality="final", overrides=self._overrides(step),
                         phase="seam", t_frame=t_frame)
            measured = CL.seam_delta(shot_dir / frame_name(frame), probe_dir / frame_name(frame))
            if not CL.seam_ok(measured, calibration):
                return {"frame": frame, "epoch": chunk.epoch, **measured}
        return None

    def _finish_shot(self, record: dict, build: dict, build_ref: str, build_dir: Path, previs: dict) -> dict:
        sid, span = record["id"], (record["start_frame"], record["end_frame"])
        t_frame = float(previs["t_frame_s"].get(sid, 1.0))
        calibration = previs.get("calibration", {}).get(sid)
        shot_root = self.packages / "chunks" / sid
        spans = CL.partition(*span, t_frame)
        saved = CL.load_ladder(shot_root, build_ref) or previs.get("ladder", {}).get(sid) or {}
        step, rows = int(saved.get("step", 0)), list(saved.get("degradations", []))
        shot_dir = self.work / "render" / sid / "frames"
        shutil.rmtree(shot_dir.parent, ignore_errors=True)
        shot_dir.mkdir(parents=True)
        rendered_s, clean = 0.0, False
        while True:
            self.check_stop()
            fingerprint = CL.content_fp(build_ref, sid, self._settings(build, record, step))
            live = CL.live_chunks(shot_root, spans, fingerprint)
            try:
                for chunk in live.values():
                    CL.unpack(chunk, shot_dir)
                broken = None if clean else self._seam_breaks(
                    record, build, build_dir, shot_dir, live, step, calibration, t_frame)
                if broken is not None:
                    # Persisted before re-rendering, so a second crash cannot revive the rejected chunks.
                    foreign: dict[int, set[str]] = {}
                    for chunk in live.values():
                        if chunk.session != self.session:
                            foreign.setdefault(chunk.epoch, set()).add(chunk.session)
                    for epoch, sessions in foreign.items():
                        CL.write_void(shot_root, epoch, sessions, "seam_mismatch", broken)
                    continue
                clean = True                  # surviving chunks are proven; later loops add only our own
                for part in spans:
                    if part in live:
                        continue
                    self.check_stop()
                    job_state.check_fence(self.packages, self.epoch, self.session)
                    started = self.clock()
                    info = self._render(record, build_dir=build_dir, frames=part, out_dir=shot_dir,
                                        resolution=tuple(build["resolution"]), quality="final",
                                        overrides=self._overrides(step), phase="render", t_frame=t_frame)
                    seconds = round(self.clock() - started, 3)
                    rendered_s += seconds
                    job_state.check_fence(self.packages, self.epoch, self.session)
                    live[part] = CL.publish_chunk(
                        shot_root, part, epoch=self.epoch, session=self.session, fingerprint=fingerprint,
                        frames_dir=shot_dir, staging=self.work / "chunk_stage",
                        evidence={"device": info["device"], "elapsed_s": seconds, "step": step})
                break
            except Exception as exc:                           # noqa: BLE001 - only OOM is handled
                if not CL.is_oom(exc):
                    raise
                before = CL.step_overrides(step)
                step = self._escalate(record, step, rows, exc)
                CL.save_ladder(shot_root, build_ref, step, rows)
                if CL.step_overrides(step) != before:
                    clean = False             # new settings: re-prove whatever matches them
        chunks = list(live.values())
        return {"frames_dir": shot_dir, "devices": [c.meta["device"] for c in chunks], "elapsed_s": rendered_s,
                "epochs": {c.epoch for c in chunks}, "chunks": len(chunks), "degradations": rows}

    def render(self, build: dict, build_ref: str, build_dir: Path, previs: dict) -> tuple[Path, dict[str, Any]]:
        """Every shot, chunk by chunk. A live chunk is never rendered again."""
        out = self.work / "final_frames"
        shutil.rmtree(out, ignore_errors=True)
        summary: dict[str, Any] = {"devices": [], "elapsed_s": {}, "epochs": set(), "chunks": {},
                                   "degradations": []}
        for record in build["shots"]:
            done = self._finish_shot(record, build, build_ref, build_dir, previs)
            summary["devices"] += done["devices"]
            summary["elapsed_s"][record["id"]] = round(done["elapsed_s"], 3)
            summary["chunks"][record["id"]] = done["chunks"]
            summary["epochs"] |= done["epochs"]
            summary["degradations"] += done["degradations"]
            for f in range(record["start_frame"], record["end_frame"]):
                _link(done["frames_dir"] / frame_name(f), out / frame_name(f))
        return out, summary

    # ---- assemble + publish ------------------------------------------------------------------------
    def publish(self, build: dict, build_ref: str, build_dir: Path, previs: dict, previs_ref: str,
                go_sha: str, frames_dir: Path, rendered: dict[str, Any]) -> str:
        fps, frames = tuple(build["fps"]), build["frames"]
        stage = self.work / "final_stage"
        shutil.rmtree(stage, ignore_errors=True)
        (stage / "studio").mkdir(parents=True)
        master = build_dir / "audio" / "master.wav"
        film = LM.mux_film(frames_dir, master, stage / "film.mp4", fps=fps, frames=frames, ffmpeg=self.ffmpeg)
        parity = LM.verify_av_parity(film, frames_dir, master, fps=fps, frames=frames, cuts=build["cuts"],
                                     ffmpeg=self.ffmpeg)
        if not parity["ok"]:
            raise GateFailureError(f"film failed A/V parity: {parity}", code="ERR_AV_PARITY", details=parity)
        _write(stage / "av_parity.json", parity)
        for source, target in [(master, "master.wav"), (build_dir / "still.png", "still.png"),
                               (build_dir / "execution_ledger.json", "execution_ledger.json"),
                               (build_dir / "capability_gaps.json", "capability_gaps.json"),
                               (build_dir / "audio" / "studio" / "master_gain.f32", "studio/master_gain.f32")]:
            shutil.copyfile(source, stage / target)
        for name in LM.BUSES:
            (stage / "stems").mkdir(exist_ok=True)
            shutil.copyfile(build_dir / "audio" / "stems" / f"{name}.wav", stage / "stems" / f"{name}.wav")
        intents = self.bundle["intent_ledger"]["intents"]
        ledger = read_json_strict(build_dir / "execution_ledger.json")
        _write(stage / "studio" / "beat_timing_report.json", {
            "fps": list(fps), "frames": frames, "samples": build["samples"],
            "beats": [{k: i[k] for k in ("id", "kind", "from_ref", "sample", "frame")} for i in intents]})
        _write(stage / "studio" / "studio_postmortem.json", {
            "t_frame_s": previs["t_frame_s"], "shot_render_s": rendered["elapsed_s"],
            "chunks": rendered["chunks"], "devices": sorted(set(rendered["devices"]))})
        shutil.copyfile(build_dir / "hold_regions.json", stage / "studio" / "hold_regions.json")
        shutil.copyfile(build_dir / "state_deltas.json", stage / "studio" / "state_deltas.json")
        if (build_dir / "ref_a_profiles.json").is_file():
            shutil.copyfile(build_dir / "ref_a_profiles.json", stage / "studio" / "ref_a_profiles.json")
        if (build_dir / "turntables").is_dir():
            shutil.copytree(build_dir / "turntables", stage / "studio" / "turntables")
        if (build_dir / "masters.json").is_file():
            packed = read_json_strict(build_dir / "masters.json")
            (stage / "masters").mkdir()
            for row in packed["masters"]:
                shutil.copyfile(build_dir / row["path"], stage / row["path"])
            show_masters.verify_show(stage, packed)                    # names and digests, after the copy
            shutil.copyfile(build_dir / "masters.json", stage / "masters.json")
            shutil.copyfile(build_dir / "masters_report.json", stage / "studio" / "masters_report.json")
        (stage / "studio" / "evidence.jsonl").write_text(
            "".join(json.dumps({"intent": r["id"], "kind": r["kind"], "status": r["status"],
                                "verified": r["verified"], "measured": r.get("measured")}, sort_keys=True) + "\n"
                    for r in ledger["rows"]), encoding="utf-8")
        lock = self.bundle["studio_lock"]
        receipt = {
            "schema": wire.RECEIPT_SCHEMA, "bundle": self.bundle_ref, "run": self.run,
            "studio_commit": lock["studio_commit"], "engine_subtree_sha256": self.engine_sha,
            "path": "kit_proof" if self.bundle["purpose"] == "kit_proof" else "handoff",
            "device": "+".join(sorted(set(rendered["devices"]))), "blender": lock["blender_digest"],
            "capability": lock["capability_report"], "build": build_ref, "previs": previs_ref,
            "go": f"sha256:{go_sha}", "frame_offset": build["frame_offset"], "frames": frames,
            "samples": build["samples"], "releases": lock["studio_releases"],
            "masters": show_masters.check(self.bundle_dir, build.get("masters", {})),
            "epochs": sorted({h["epoch"] for h in self.state["history"]} | rendered["epochs"]),
            "net_isolation": self.backend.net_isolation, "workspace_isolation": "sandbox_allowlist",
            "degradations": build["still"].get("degradations", []) + rendered["degradations"],
            "gaps_hit": [g["id"] for g in ledger["capability_gaps"]],
            "files": [{"path": rel, "sha256": sha256_file(path)} for rel, path in _tree(stage).items()],
        }
        wire.validate(wire.RECEIPT_SCHEMA, receipt)
        _write(stage / "receipt.json", receipt)
        return self._publish("final", stage)

    # ---- the run -------------------------------------------------------------------------------------
    def execute(self) -> dict[str, Any]:
        wire.install_import_blocker()
        self.job.mkdir(parents=True, exist_ok=True)
        with headless(), sandbox(self.job), LM.take_guard():
            if self.backend is None:
                self.backend = BlenderBackend(self.work)
            self.verify_bundle()
            self._open(self.bundle_ref)
            job_state.claim_epoch(self.packages, self.epoch, self.session)
            self.heartbeat = HB.Heartbeat(self.packages / "heartbeat.json", session=self.session,
                                          epoch=self.epoch, interval_s=self.heartbeat_interval_s)
            try:
                with self.heartbeat:
                    return self._phases()
            except Stopped as stop:
                self._save(self.state.get("phase", "verify"), "STOPPED", stop=stop.record)
                return self._result("STOPPED", EXIT_STOPPED, stop=stop.record)
            except StudioError as exc:
                self._save(self.state.get("phase", "verify"), "FAILED", error={"code": exc.code, "message": str(exc)})
                raise

    def _result(self, state: str, exit_code: int, **extra: Any) -> dict[str, Any]:
        return {"ok": exit_code == 0, "state": state, "exit_code": exit_code, "run": self.run,
                "bundle": self.bundle_ref, "job_dir": str(self.job), "packages": str(self.packages), **extra}

    def _phases(self) -> dict[str, Any]:
        self._save("verify", "RUNNING")
        self.check_stop()
        done = package_store.open_package(self.packages / "final")
        if done is not None:
            receipt = read_json_strict(self.packages / "final" / "receipt.json")
            if receipt["bundle"] != self.bundle_ref or receipt["engine_subtree_sha256"] != self.engine_sha:
                raise IntegrityError("published final/ belongs to different inputs; use a new --run",
                                     code="ERR_PACKAGE_CONFLICT")
            self._save("publish", "DONE")
            return self._result("DONE", EXIT_OK, final=package_store.package_ref(done))
        manifest = self.bundle["manifest"]
        CL.check_disk(self.job, self.bundle["frames"], *manifest["resolution"],
                      bytes_per_channel=2 if self.chunk_format == "png16" else 1, disk_usage=self.disk_usage)
        self._save("build", "RUNNING")
        build, build_ref, build_dir = self.build()
        self._save("previs", "RUNNING", build=build_ref)
        previs, previs_ref = self.previs(build, build_ref, build_dir)
        self._save("wait_go", "WAITING_GO", previs=previs_ref)
        found = self.wait_go(previs_ref)
        if found is None:
            _write(self.job / "job.json", self.state)
            return self._result("WAITING_GO", EXIT_OK, build=build_ref, previs=previs_ref)
        self._save("render", "RENDERING", go=f"sha256:{found[1]}")
        frames_dir, rendered = self.render(build, build_ref, build_dir, previs)
        self.check_stop()                                             # stop still prevents the final film
        self._save("assemble", "RUNNING")
        final_ref = self.publish(build, build_ref, build_dir, previs, previs_ref, found[1],
                                 frames_dir, rendered)
        self._save("publish", "DONE", final=final_ref)
        return self._result("DONE", EXIT_OK, build=build_ref, previs=previs_ref, final=final_ref)


def _ffprobe_beside(ffmpeg: str) -> str:
    """The ``ffprobe`` shipped with the chosen ``ffmpeg``, so both come from one build."""
    path = Path(ffmpeg)
    return str(path.with_name(path.name.replace("ffmpeg", "ffprobe")))


def run_bundle(bundle_dir: Path | str, **options: Any) -> dict[str, Any]:
    return BundleRun(bundle_dir, **options).execute()


def resolve_bundle(value: str, *, store: str = "local", store_root: Path | str | None = None) -> Path:
    """``<bundle_sha_or_dir>``: a directory, or a package digest to look up in the inbox."""
    path = Path(value)
    if path.is_dir():
        return path.resolve()
    digest = value.split(":", 1)[-1].lower()
    need(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest),
         f"not a bundle directory or sha256: {value!r}", exc=SchemaError)
    if store == "drive":
        folder = package_store.store_root("drive", store_root) / CONTROL_DIR[0] / digest
    else:
        folder = Path(store_root or studio_root() / "jobs" / "inbox") / digest
    complete = package_store.open_package(folder)
    need(complete is not None, f"no complete bundle {digest} in {folder.parent}", exc=SchemaError)
    need(complete["package_sha256"] == digest, "inbox folder name differs from the package digest",
         exc=IntegrityError)
    return folder


def accept_bundle(validated: dict[str, Any], *, project_dir: Any = None, **options: Any) -> dict[str, Any]:
    """Downward registration target for ``handoff_intake.intake``."""
    options.setdefault("run_id", f"run_{validated['manifest_sha256'][:12]}")
    return run_bundle(validated["bundle_dir"], **options)


handoff_intake.register_bundle_acceptor(accept_bundle)
