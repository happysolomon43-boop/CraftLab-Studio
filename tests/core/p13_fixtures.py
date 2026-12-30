"""Synthetic wire-bundle fixtures for ``P13`` tests (invented content only; no media from any real source)."""

from __future__ import annotations

import hashlib
import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

from production_engine.runtime import package_store
from studio_core import wire

FPS = (24000, 1001)
FRAMES = 48
ENGINE_SHA = "e" * 64
BLENDER_DIGEST = "b" * 64 + ":5.3.1"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _jbytes(doc: Any) -> bytes:
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")


def write_take(path: Path, seconds: float = 0.25, rate: int = 48000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / rate))) for i in range(n)))


def intent(i: int, *, fate: str = "native", priority: str = "must", frame: int = 5, kind: str = "music_drop") -> dict[str, Any]:
    return {
        "id": f"I{i:03d}",
        "kind": kind,
        "from_ref": f"C{i:02d}",
        "sample": (frame * 48000 * FPS[1]) // FPS[0],
        "frame": frame,
        "end_sample": None,
        "end_frame": None,
        "priority": priority,
        "fate": fate,
        "target": "studio_contracts/audio_cues.json#/dropout_events/0/at_sample",
        "value": 1,
        "asset_path": None,
        "fallback": None,
        "check": {"signal": "music_stem_drop", "tol_ms": 42},
    }


def build_bundle(
    dest: Path,
    *,
    purpose: str = "episode",
    take_rate: int = 48000,
    intents: list[dict[str, Any]] | None = None,
    samples_delta: int = 0,
    protocol: str | None = None,
    engine_sha: str = ENGINE_SHA,
    extra_files: dict[str, bytes] | None = None,
    publish: bool = True,
) -> Path:
    """Publish a minimal-yet-complete synthetic bundle to ``dest`` and return it."""
    stage = dest.with_name(dest.name + "_stage")
    files: dict[str, bytes] = {}
    take = stage / "stems" / "L001.wav"
    write_take(take, rate=take_rate)
    files["stems/L001.wav"] = take.read_bytes()
    files["intent_ledger.json"] = _jbytes(
        {
            "schema": wire.INTENT_LEDGER_SCHEMA,
            "episode": "ep_test",
            "read": "sha256:" + "1" * 64,
            "intents": intents if intents is not None else [intent(1)],
        }
    )
    lock_protocol = protocol or wire.protocol_lock_sha256()
    files["studio_lock.json"] = _jbytes(
        {
            "schema": wire.STUDIO_LOCK_SCHEMA,
            "studio_commit": "test",
            "engine_subtree_sha256": engine_sha,
            "protocol": lock_protocol,
            "blender_digest": BLENDER_DIGEST,
            "capability_report": None,
            "lab_remeasured_probes": None,
            "frame_offset": 240,
            "engines": ["BLENDER_EEVEE", "CYCLES"],
            "enums": {"move": ["hold", "push"]},
            "verb_durations": {"chr_a": {"open": {"base_ms": 900, "reach_ms": 600, "walk_ms_per_m": 800}}},
            "features": {"audio.linked_stems": "honored"},
            "studio_releases": {},
        }
    )
    files["show_view.json"] = _jbytes({"show": "invented_show", "heights_m": {"chr_a": 1.7}})
    files["master.json"] = _jbytes({"note": "direction"})
    for rel, data in (extra_files or {}).items():
        files[rel] = data
    roles = {
        "stems/L001.wav": ("take_stem", None),
        "intent_ledger.json": ("intent_ledger", None),
        "studio_lock.json": ("studio_lock", None),
        "show_view.json": ("show_view", None),
        "master.json": ("direction", None),
    }
    manifest_files = []
    for rel, data in sorted(files.items()):
        role, kind = roles.get(rel, ("informational", "extra"))
        manifest_files.append({"path": rel, "sha256": _sha(data), "role": role, "kind": kind})
    manifest = {
        "schema": wire.BUNDLE_SCHEMA,
        "purpose": purpose,
        "protocol": lock_protocol,
        "read": "sha256:" + "1" * 64,
        "studio_lock": "sha256:" + _sha(files["studio_lock.json"]),
        "show_view": "sha256:" + _sha(files["show_view.json"]),
        "fps": list(FPS),
        "frames": FRAMES,
        "samples": wire.samples_for(FRAMES, FPS) + samples_delta,
        "resolution": [1080, 1920],
        "refs_a": [],
        "files": manifest_files,
    }
    pkg = dict(files)
    pkg["manifest.json"] = _jbytes(manifest)
    if publish:
        package_store.publish_package(dest, pkg)
    else:
        for rel, data in pkg.items():
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    return dest


def validate_kwargs(engine_sha: str = ENGINE_SHA) -> dict[str, Any]:
    return {"engine_subtree_fn": lambda: engine_sha, "blender_digest_fn": lambda: BLENDER_DIGEST}
