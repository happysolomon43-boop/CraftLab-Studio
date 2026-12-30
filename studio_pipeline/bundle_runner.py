"""Headless two-phase bundle execution: ``verify -> build -> previs -> wait_go -> render -> assemble -> publish``.

One chain of digests: ``build.json`` pins the bundle, ``previs.json`` pins the build, the owner's go
pins the previs, and ``receipt.json`` pins all three. Every step is idempotent: a relaunch with the
same ``--run`` reuses published packages and verified frames instead of rebuilding them.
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
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from audio_tools import linked_master as LM
from production_engine import handoff_intake
from production_engine.runtime import package_store
from studio_core import wire
from studio_core.io import (GateFailureError, IntegrityError, SchemaError, StudioError, read_json_strict, safe_file,
                            sha256_file, studio_root, write_json_atomic)
from studio_core.types import need
from studio_pipeline import bundle_plan
from studio_pipeline.backends import BlenderBackend, ShotBackend, frame_name
from studio_registry.executors import resolve_blanks

JOB_SCHEMA = "studio-job/v1"
BUILD_SCHEMA = "studio-build/v1"
PREVIS_SCHEMA = "studio-previs/v1"
CONTROL_DIR = ("01_Handoff_Inbox", "_control")
OUTBOX_DIR = "02_Studio_Outbox"
DEFAULT_WATCH = ("file:/content/go.json",)
CHUNK_FORMATS = ("png8",)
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
                 blender_digest_fn: Callable[[], str] | None = None, ffmpeg: str = "ffmpeg"):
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
    def _documents(self) -> dict[str, Any]:
        view_path = next(rel for rel, e in self.bundle["files"].items() if e["role"] == "show_view")
        view = read_json_strict(safe_file(self.bundle_dir, view_path))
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
        plan, registry, ledger = bundle_plan.plan_bundle(self.bundle, self._documents())   # nets 1 and 2
        stage = self.work / "build_stage"
        shutil.rmtree(stage, ignore_errors=True)
        audio = stage / "audio"
        audio.mkdir(parents=True)
        mix = plan.mix_spec()
        _write(audio / "mix.json", mix)
        LM.render_linked_master(mix, self.bundle_dir, audio, ffmpeg=self.ffmpeg)
        frame_offset = self.bundle["frame_offset"]
        resolution = self.bundle["manifest"]["resolution"]
        records = []
        for shot in plan.shots:
            self.check_stop()
            records.append(self.backend.build(shot, bundle_dir=self.bundle_dir, build_dir=stage, fps=plan.fps,
                                              resolution=(resolution[0], resolution[1]),
                                              frame_offset=frame_offset, bundle_ref=self.bundle_ref))
        by_id = {r["id"]: r for r in records}
        still = self._build_still(plan.still, records, stage, (resolution[0], resolution[1]))

        plan.audio_dir = audio
        plan.verify_shot = lambda sid: self.backend.verify(by_id[sid], build_dir=stage)
        plan.verify_still = lambda result: self._verify_still(stage, (resolution[0], resolution[1]))
        ledger = registry.verify(self.bundle["intent_ledger"]["intents"], ledger, plan)     # net 3
        ledger["authority"], ledger["gates"] = "bundle", {
            "ST-G1": "bundle", "ST-G2": "bundle", "ST-G3": "bundle", "ST-G4": "deferred_to_producer"}
        _write(stage / "execution_ledger.json", ledger)
        _write(stage / "capability_gaps.json", {"gaps": ledger["capability_gaps"]})
        record = {"schema": BUILD_SCHEMA, **pins, "fps": list(plan.fps), "frames": plan.frames,
                  "samples": plan.samples, "resolution": list(resolution), "frame_offset": frame_offset,
                  "shots": records, "cuts": plan.cuts(), "still": still}
        _write(stage / "build.json", record)
        doc = package_store.publish_package(self.packages / "build", _tree(stage))
        shutil.rmtree(stage, ignore_errors=True)
        return record, package_store.package_ref(doc), self.packages / "build"

    def _build_still(self, spec: dict[str, Any] | None, records: list[dict], stage: Path,
                     resolution: tuple[int, int]) -> dict[str, Any]:
        """The promised thumbnail: one final-quality frame, cropped and captioned as ``still_spec`` says."""
        from PIL import Image, ImageDraw, ImageFont

        spec = spec or {"source_frame": self.bundle["frames"] // 2, "overlay_text": "", "zone": "bottom", "scale": 1.0}
        frame = spec["source_frame"]
        record = next(r for r in records if r["start_frame"] <= frame < r["end_frame"])
        source_dir = self.work / "still_source" / "frames"
        shutil.rmtree(source_dir.parent, ignore_errors=True)
        self.backend.render(record, build_dir=stage, frames=(frame, frame + 1), out_dir=source_dir,
                            resolution=resolution, quality="final")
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
        return spec

    @staticmethod
    def _verify_still(stage: Path, resolution: tuple[int, int]) -> tuple[bool, Any]:
        from PIL import Image, ImageChops

        with Image.open(stage / "still.png") as still, Image.open(stage / "still_base.png") as base:
            box = ImageChops.difference(still.convert("RGB"), base.convert("RGB")).getbbox()
            measured = {"size": list(still.size), "overlay_bbox": list(box) if box else None}
            return tuple(still.size) == tuple(resolution), measured

    # ---- previs ----------------------------------------------------------------------------------
    def previs(self, build: dict, build_ref: str, build_dir: Path) -> tuple[dict[str, Any], str]:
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
        for record in build["shots"]:
            self.check_stop()
            self.backend.render(record, build_dir=build_dir, frames=(record["start_frame"], record["end_frame"]),
                                out_dir=frames_dir, resolution=_half(resolution), quality="previs")
            heavy = record["heaviest_frame"]
            started = self.clock()
            self.backend.render(record, build_dir=build_dir, frames=(heavy, heavy + 1),
                                out_dir=probe_dir / record["id"], resolution=tuple(resolution), quality="final")
            timing[record["id"]] = round(max(self.clock() - started, 0.001), 3)
        master = build_dir / "audio" / "master.wav"
        fps = tuple(build["fps"])
        film = LM.mux_film(frames_dir, master, stage / "previs.mp4", fps=fps, frames=build["frames"],
                           ffmpeg=self.ffmpeg)
        parity = LM.verify_av_parity(film, frames_dir, master, fps=fps, frames=build["frames"],
                                     cuts=build["cuts"], ffmpeg=self.ffmpeg)
        need(parity["ok"], f"previs failed A/V parity: {parity}", exc=GateFailureError)
        record = {"schema": PREVIS_SCHEMA, "bundle": self.bundle_ref, "build": build_ref, "t_frame_s": timing,
                  "av_parity": parity}
        _write(stage / "previs.json", record)
        doc = package_store.publish_package(self.packages / "previs", _tree(stage))
        return record, package_store.package_ref(doc)

    # ---- render ----------------------------------------------------------------------------------
    def render(self, build: dict, build_ref: str, build_dir: Path) -> tuple[Path, list[str], dict[str, float]]:
        """Final frames per shot. A finished shot is reused only if every frame still hashes the same."""
        out = self.work / "final_frames"
        devices: list[str] = []
        elapsed: dict[str, float] = {}
        for record in build["shots"]:
            self.check_stop()
            sid, span = record["id"], (record["start_frame"], record["end_frame"])
            shot_dir = self.work / "render" / sid / "frames"
            marker = shot_dir.parent / "done.json"
            done = read_json_strict(marker) if marker.is_file() else None
            intact = (done is not None and done.get("build") == build_ref
                      and all((shot_dir / n).is_file() and sha256_file(shot_dir / n) == s
                              for n, s in done["frames"].items())
                      and len(done["frames"]) == span[1] - span[0])
            if not intact:
                shutil.rmtree(shot_dir.parent, ignore_errors=True)
                started = self.clock()
                info = self.backend.render(record, build_dir=build_dir, frames=span, out_dir=shot_dir,
                                           resolution=tuple(build["resolution"]), quality="final")
                done = {"build": build_ref, "device": info["device"],
                        "elapsed_s": round(self.clock() - started, 3),
                        "frames": {frame_name(f): sha256_file(shot_dir / frame_name(f)) for f in range(*span)}}
                _write(marker, done)
            devices.append(done["device"])
            elapsed[sid] = done["elapsed_s"]
            for f in range(*span):
                _link(shot_dir / frame_name(f), out / frame_name(f))
        return out, devices, elapsed

    # ---- assemble + publish ------------------------------------------------------------------------
    def publish(self, build: dict, build_ref: str, build_dir: Path, previs: dict, previs_ref: str,
                go_sha: str, frames_dir: Path, devices: list[str], elapsed: dict[str, float]) -> str:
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
            "t_frame_s": previs["t_frame_s"], "shot_render_s": elapsed, "devices": sorted(set(devices))})
        _write(stage / "studio" / "hold_regions.json", {"regions": []})
        (stage / "studio" / "evidence.jsonl").write_text(
            "".join(json.dumps({"intent": r["id"], "kind": r["kind"], "status": r["status"],
                                "verified": r["verified"], "measured": r.get("measured")}, sort_keys=True) + "\n"
                    for r in ledger["rows"]), encoding="utf-8")
        lock = self.bundle["studio_lock"]
        receipt = {
            "schema": wire.RECEIPT_SCHEMA, "bundle": self.bundle_ref, "run": self.run,
            "studio_commit": lock["studio_commit"], "engine_subtree_sha256": self.engine_sha,
            "path": "kit_proof" if self.bundle["purpose"] == "kit_proof" else "handoff",
            "device": "+".join(sorted(set(devices))), "blender": lock["blender_digest"],
            "capability": lock["capability_report"], "build": build_ref, "previs": previs_ref,
            "go": f"sha256:{go_sha}", "frame_offset": build["frame_offset"], "frames": frames,
            "samples": build["samples"], "releases": lock["studio_releases"], "masters": {},
            "epochs": sorted({h["epoch"] for h in self.state["history"]}),
            "net_isolation": self.backend.net_isolation, "workspace_isolation": "sandbox_allowlist",
            "degradations": [], "gaps_hit": [g["id"] for g in ledger["capability_gaps"]],
            "files": [{"path": rel, "sha256": sha256_file(path)} for rel, path in _tree(stage).items()],
        }
        wire.validate(wire.RECEIPT_SCHEMA, receipt)
        _write(stage / "receipt.json", receipt)
        doc = package_store.publish_package(self.packages / "final", _tree(stage))
        shutil.rmtree(stage, ignore_errors=True)
        return package_store.package_ref(doc)

    # ---- the run -------------------------------------------------------------------------------------
    def execute(self) -> dict[str, Any]:
        wire.install_import_blocker()
        self.job.mkdir(parents=True, exist_ok=True)
        with headless(), sandbox(self.job), LM.take_guard():
            if self.backend is None:
                self.backend = BlenderBackend(self.work)
            self.verify_bundle()
            self._open(self.bundle_ref)
            try:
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
        frames_dir, devices, elapsed = self.render(build, build_ref, build_dir)
        self.check_stop()                                             # stop still prevents the final film
        self._save("assemble", "RUNNING")
        final_ref = self.publish(build, build_ref, build_dir, previs, previs_ref, found[1],
                                 frames_dir, devices, elapsed)
        self._save("publish", "DONE", final=final_ref)
        return self._result("DONE", EXIT_OK, build=build_ref, previs=previs_ref, final=final_ref)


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
