"""A renderable synthetic bundle plus a Pillow backend, so the whole runner is exercised without Blender.

Invented content only.
"""
from __future__ import annotations

import io
import json
import math
import wave
from pathlib import Path
from typing import Any

from PIL import Image

from production_engine.runtime import package_store
from studio_core import wire
from studio_pipeline.backends import frame_name
from tests.core import p13_fixtures as F

SR = 48_000
FPS = (24, 1)
FRAMES = 96                      # 4 s
SAMPLES = 192_000
SIZE = (320, 180)
CUT = 48
COLOURS = {"sh_a": (170, 60, 40), "sh_b": (40, 80, 180)}


def wav_bytes(seconds: float, freq: float, amp: float = 0.3, syllables: bool = False) -> bytes:
    n = int(seconds * SR)
    frames = bytearray()
    for i in range(n):
        env = 0.55 + 0.45 * math.sin(2 * math.pi * 4 * i / SR) if syllables else 1.0
        env *= min(1.0, i / 480, (n - i) / 480)
        frames += int(32767 * amp * env * math.sin(2 * math.pi * freq * i / SR)).to_bytes(2, "little", signed=True)
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(bytes(frames))
    return out.getvalue()


def _j(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True).encode("utf-8")


def _intent(iid: str, kind: str, target: str, sample: int, *, fate: str = "native", priority: str = "must",
            asset: str | None = None, fallback: Any = None) -> dict[str, Any]:
    return {"id": iid, "kind": kind, "from_ref": None, "sample": sample, "frame": sample * FPS[0] // (SR * FPS[1]),
            "end_sample": None, "end_frame": None, "priority": priority, "fate": fate, "target": target,
            "value": None, "asset_path": asset, "fallback": fallback, "check": {"signal": kind, "tol_ms": 2}}


def contracts() -> dict[str, Any]:
    cameras = [{"id": "CAM_PROD_main", "location": [0, -6, 1.5], "lens": 50}]
    return {
        "studio_contracts/audio_cues.json": {
            "schema": "studio-audio-cues/v1",
            "takes": [{"id": "line_1", "path": "stems/L001.wav"}],
            "cues": [{"id": "bed", "bus": "music", "asset": "assets/bed.wav", "gain_db": -6},
                     {"id": "knock", "bus": "foley", "asset": "assets/knock.wav"}],
            "dropout_events": [{"at_sample": 144_000, "end_sample": 148_800, "fade_ms": 5}],
            "ducking": {"duck_db": -9},
        },
        "studio_contracts/shots.json": {
            "schema": "studio-shots/v1",
            "shots": [
                {"id": "sh_a", "start_frame": 0, "end_frame": CUT, "engine": "EEVEE", "samples": 8,
                 "cameras": cameras},
                {"id": "sh_b", "start_frame": CUT, "end_frame": FRAMES, "engine": "CYCLES", "samples": 16,
                 "cameras": cameras, "true_freeze": True, "heaviest_frame": 60},
            ],
        },
        "studio_contracts/still.json": {
            "still": {"source_frame": 60, "overlay_text": "THE LAST LANTERN", "zone": "bottom", "scale": 0.8}},
    }


def intents() -> list[dict[str, Any]]:
    audio, shots = "studio_contracts/audio_cues.json#", "studio_contracts/shots.json#"
    return [
        _intent("I001", "shot", f"{shots}/shots/0", 0),
        _intent("I002", "dialogue_take", f"{audio}/takes/0", 24_000),
        _intent("I003", "sound_cue", f"{audio}/cues/0", 0),
        _intent("I004", "sound_cue", f"{audio}/cues/1", 96_000, fate="native"),
        _intent("I005", "shot", f"{shots}/shots/1", CUT * 2000),
        _intent("I006", "music_drop", f"{audio}/dropout_events/0", 144_000),
        _intent("I007", "still_spec", "studio_contracts/still.json#/still", 0),
    ]


def build_bundle(dest: Path, *, docs: dict[str, Any] | None = None, rows: list[dict[str, Any]] | None = None,
                 engine_sha: str = F.ENGINE_SHA, extra_assets: dict[str, bytes] | None = None,
                 extra_takes: dict[str, bytes] | None = None, frames: int = FRAMES, samples: int = SAMPLES,
                 size: tuple[int, int] = SIZE, purpose: str = "episode", view: dict[str, Any] | None = None,
                 refs_a: list[dict[str, str]] | None = None,
                 releases: dict[str, str] | None = None) -> Path:
    lock_protocol = wire.protocol_lock_sha256()
    files: dict[str, tuple[str, bytes]] = {
        "stems/L001.wav": ("take_stem", wav_bytes(1.5, 190, 0.4, syllables=True)),
        "assets/bed.wav": ("baked_asset", wav_bytes(4.0, 262, 0.2)),
        "assets/knock.wav": ("baked_asset", wav_bytes(0.2, 900, 0.4)),
        "show_view.json": ("show_view", _j({"show": "invented_show", **(view or {})})),
        "studio_lock.json": ("studio_lock", _j({
            "schema": wire.STUDIO_LOCK_SCHEMA, "studio_commit": "test", "engine_subtree_sha256": engine_sha,
            "protocol": lock_protocol, "blender_digest": F.BLENDER_DIGEST, "capability_report": None,
            "lab_remeasured_probes": None, "frame_offset": 240, "engines": ["BLENDER_EEVEE", "CYCLES"],
            "enums": {}, "verb_durations": {}, "features": {}, "studio_releases": releases or {}})),
        "intent_ledger.json": ("intent_ledger", _j({
            "schema": wire.INTENT_LEDGER_SCHEMA, "episode": "ep_test", "read": "sha256:" + "1" * 64,
            "intents": rows if rows is not None else intents()})),
    }
    for name, doc in (docs if docs is not None else contracts()).items():
        files[name] = ("contract", _j(doc))
    for name, data in (extra_assets or {}).items():
        files[name] = ("baked_asset", data)
    for name, data in (extra_takes or {}).items():
        files[name] = ("take_stem", data)
    listing = [{"path": rel, "sha256": F._sha(data), "role": role, "kind": None}
               for rel, (role, data) in sorted(files.items())]
    by_path = {e["path"]: e["sha256"] for e in listing}
    manifest = {
        "schema": wire.BUNDLE_SCHEMA, "purpose": purpose, "protocol": lock_protocol, "read": "sha256:" + "1" * 64,
        "studio_lock": "sha256:" + by_path["studio_lock.json"], "show_view": "sha256:" + by_path["show_view.json"],
        "fps": list(FPS), "frames": frames, "samples": samples, "resolution": list(size), "refs_a": refs_a or [],
        "files": listing,
    }
    package = {rel: data for rel, (_role, data) in files.items()}
    package["manifest.json"] = _j(manifest)
    package_store.publish_package(dest, package)
    return dest


class PillowBackend:
    """Flat colour plates with a frame-position bar; counts calls so reuse can be asserted."""

    name = "pillow-test"
    net_isolation = "audit_hook"

    def __init__(self, fail_on_shot: str | None = None):
        self.builds: list[str] = []
        self.renders: list[tuple[str, str, int, int]] = []
        self.fail_on_shot = fail_on_shot

    def build(self, shot, *, bundle_dir, build_dir, fps, resolution, frame_offset, bundle_ref):
        self.builds.append(shot["id"])
        path = Path(build_dir) / "shots" / f"{shot['id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {"id": shot["id"], "start_frame": shot["start_frame"], "end_frame": shot["end_frame"],
                  "heaviest_frame": shot["heaviest_frame"], "engine": shot["engine"],
                  "true_freeze": shot["true_freeze"]}
        path.write_text(json.dumps(record))
        return record

    def render(self, record, *, build_dir, frames, out_dir, resolution, quality, overrides=None,
               cancel_check=None):
        if quality == "final" and self.fail_on_shot == record["id"] and frames[1] - frames[0] > 1:
            raise RuntimeError("simulated GPU session death")
        self.renders.append((record["id"], quality, frames[0], frames[1]))
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        w, h = resolution
        for f in range(*frames):
            image = Image.new("RGB", (w, h), COLOURS[record["id"]])
            x = int((w - 8) * f / FRAMES)
            image.paste((230, 230, 230), (x, h // 3, x + 8, h // 3 + 8))
            image.save(Path(out_dir) / frame_name(f))
        return {"engine": record["engine"], "device": "CPU", "warnings": []}

    def verify(self, record, *, build_dir):
        saved = json.loads((Path(build_dir) / "shots" / f"{record['id']}.json").read_text())
        return saved["start_frame"] == record["start_frame"], {"start_frame": saved["start_frame"]}


def run_options(root: Path, backend: Any, **extra: Any) -> dict[str, Any]:
    return {"run_id": "run_01", "jobs_root": root / "jobs", "backend": backend, "go_timeout": 0,
            "go_watch": (f"file:{root / 'control' / 'go.json'}",), "engine_subtree_fn": lambda: F.ENGINE_SHA,
            "blender_digest_fn": lambda: F.BLENDER_DIGEST, **extra}


def write_go(root: Path, result: dict[str, Any], **override: Any) -> Path:
    doc = {"schema": wire.GO_SCHEMA, "bundle": result["bundle"], "run": result["run"], "previs": result["previs"],
           "decision": "go", "by": "owner", **override}
    path = root / "control" / "go.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc))
    return path
