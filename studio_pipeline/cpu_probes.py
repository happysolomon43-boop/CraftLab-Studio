"""L2 capability measurements that need no Blender.

Each probe feeds invented material through the production code path and measures
the output. ``honored``: measured and passed. ``rejected``: measured and failed.
``ignored``: this machine cannot measure it (missing tool), so nothing is claimed.
"""
from __future__ import annotations

import hashlib
import math
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from studio_core import wire
from studio_core.io import GateFailureError, SchemaError, StudioError

FPS = (24, 1)
FRAMES = 96                                   # 4 s: long enough for gated loudness
SR = wire.SAMPLE_RATE


class Unavailable(RuntimeError):
    """The measurement cannot be made here."""


def _need_audio(*, ffmpeg: bool = False):
    try:
        import numpy as np
        import soundfile as sf

        from audio_tools import linked_master as LM
    except ImportError as exc:
        raise Unavailable(f"audio stack missing: {exc}") from exc
    if ffmpeg and not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        raise Unavailable("ffmpeg/ffprobe not installed")
    return np, sf, LM


def _source(base: Path, sf: Any, name: str, data: Any) -> dict[str, str]:
    path = base / name
    sf.write(str(path), data, SR, subtype="PCM_24")
    return {"path": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def _mix(LM: Any, **parts: Any) -> dict[str, Any]:
    return {"schema": LM.SCHEMA_MIX, "fps": list(FPS), "frames": FRAMES, "takes": [], "cues": [], **parts}


def _tone(np: Any, hz: float, seconds: float, amp: float) -> Any:
    t = np.arange(int(seconds * SR)) / SR
    x = amp * np.sin(2 * np.pi * hz * t)
    ramp = 480
    x[:ramp] *= np.linspace(0, 1, ramp)
    x[-ramp:] *= np.linspace(1, 0, ramp)
    return x


# ---- the probes ---------------------------------------------------------------------------------
def cue_onset(work: Path) -> tuple[bool, Any]:
    np, sf, LM = _need_audio()
    click = np.zeros(64)
    click[0] = 0.5
    at = 12_345
    spec = _mix(LM, cues=[{"id": "c", "bus": "foley", **_source(work, sf, "click.wav", click), "start_sample": at}])
    buses, _, _ = LM.build_buses(spec, work)
    onset = int(np.flatnonzero(np.abs(buses["foley"][:, 0]) > 1e-4)[0])
    return onset == at, {"requested_sample": at, "measured_sample": onset}


def dropout(work: Path) -> tuple[bool, Any]:
    np, sf, LM = _need_audio()
    start, end = SR, SR + 480                                             # a 10 ms hard drop
    spec = _mix(LM, cues=[{"id": "bed", "bus": "music", **_source(work, sf, "bed.wav", _tone(np, 220, 4, 0.3)),
                           "start_sample": 0}], dropouts=[{"start_sample": start, "end_sample": end, "fade_ms": 5}])
    music = LM.build_buses(spec, work)[0]["music"][:, 0]
    inside = float(np.max(np.abs(music[start:end])))
    around = float(np.max(np.abs(music[start - 2000:start - 300])))
    return inside == 0.0 and around > 0.2, {"window_ms": 10, "peak_inside": inside, "peak_before": round(around, 4)}


def bleep(work: Path) -> tuple[bool, Any]:
    np, sf, LM = _need_audio()
    take = _source(work, sf, "take.wav", _tone(np, 310, 2, 0.4))
    window = (SR, SR + SR // 2)
    spec = _mix(LM, takes=[{"id": "t", **take, "start_sample": SR // 2}],
                bleeps=[{"start_sample": window[0], "end_sample": window[1]}])
    got = LM.build_buses(spec, work)[0]["dialogue"][window[0]:window[1], 0]
    spectrum = np.abs(np.fft.rfft(got * np.hanning(len(got))))
    peak = float(np.argmax(spectrum) * SR / len(got))
    return abs(peak - 1000.0) <= 5.0, {"dominant_hz": round(peak, 2)}


def ducking(work: Path) -> tuple[bool, Any]:
    np, sf, LM = _need_audio()
    bed = _source(work, sf, "bed.wav", _tone(np, 220, 4, 0.3))
    take = _source(work, sf, "take.wav", _tone(np, 440, 1, 0.3))
    spec = _mix(LM, takes=[{"id": "t", **take, "start_sample": 2 * SR}],
                cues=[{"id": "bed", "bus": "music", **bed, "start_sample": 0}],
                ducking={"duck_db": -9, "attack_ms": 30, "release_ms": 200})
    music = LM.build_buses(spec, work)[0]["music"][:, 0]
    rms = lambda a, b: math.sqrt(float(np.mean(music[a:b] ** 2)))                              # noqa: E731
    depth = 20 * math.log10(rms(int(2.2 * SR), int(2.8 * SR)) / rms(int(0.5 * SR), int(1.5 * SR)))
    return abs(depth + 9.0) <= 0.1, {"requested_db": -9.0, "measured_db": round(depth, 3)}


def linked_master(work: Path) -> dict[str, tuple[bool, Any]]:
    """One real render answers three features: stem additivity, delivery loudness and A/V parity."""
    np, sf, LM = _need_audio(ffmpeg=True)
    from PIL import Image

    voice = _tone(np, 190, 2.5, 0.4) * (0.55 + 0.45 * np.sin(2 * np.pi * 4 * np.arange(int(2.5 * SR)) / SR))
    spec = _mix(LM, takes=[{"id": "t", **_source(work, sf, "voice.wav", voice), "start_sample": SR // 2}],
                cues=[{"id": "bed", "bus": "music", **_source(work, sf, "bed.wav", _tone(np, 262, 4, 0.2)),
                       "start_sample": 0}], ducking={"duck_db": -9})
    out = work / "master"
    report = LM.render_linked_master(spec, work, out)          # raises unless every audio gate passes
    check = report["verification"]
    frames = work / "frames"
    frames.mkdir()
    cut = FRAMES // 2
    for i in range(FRAMES):
        Image.new("RGB", (64, 36), (180, 60, 40) if i < cut else (40, 90, 180)).save(frames / f"frame_{i:06d}.png")
    film = LM.mux_film(frames, out / "master.wav", work / "film.mp4", fps=FPS, frames=FRAMES)
    parity = LM.verify_av_parity(film, frames, out / "master.wav", fps=FPS, frames=FRAMES, cuts=[cut])
    return {
        "audio.linked_stems": (check["pcm_residual"] <= LM.PCM_RESIDUAL and check["take_residual"] <= LM.TAKE_RESIDUAL,
                               {k: check[k] for k in ("float_residual", "pcm_residual", "take_residual")}),
        "audio.loudness": (abs(check["lufs"] + 14.0) <= 0.5 and check["true_peak_dbtp"] <= LM.MAX_DBTP,
                           {"lufs": check["lufs"], "true_peak_dbtp": check["true_peak_dbtp"]}),
        "av.parity": (parity["ok"] and abs(parity["lag_samples"]) <= LM.MAX_LAG,
                      {k: parity[k] for k in ("lag_samples", "frames_decoded", "decoded_true_peak_dbtp", "ok")}),
    }


def t_min(work: Path) -> tuple[bool, Any]:
    from studio_registry import action_ports as A

    door = A.find_port(A.DEFAULT_PORTS, "humanoid", "open")
    floor = A.t_min_ms(door)
    A.plan_contact(door, 0, floor * 48 + 48, fps=FPS)
    try:
        A.plan_contact(door, 0, floor * 48 - 480, fps=FPS)
    except A.ActionInfeasibleError:
        return True, {"t_min_ms": floor, "short_window_refused": True}
    return False, {"t_min_ms": floor, "short_window_refused": False}


def coverage(work: Path) -> tuple[bool, Any]:
    """Positive and negative contract validation through the wire schemas and the three nets."""
    from studio_registry import executors as E

    documents = {"c.json": {"row": {"at": 1, "gain": 2}}}
    row = {"id": "i", "kind": "k", "fate": "native", "priority": "must", "target": "c.json#/row/at", "fallback": None}

    def outcome(read_all: bool, kind: str = "k") -> str:
        def execute(intent, contracts, context):
            node = contracts.read("c.json#/row")
            return {"v": node["at"] + (node["gain"] if read_all else 0)}

        registry = E.ExecutorRegistry()
        registry.register("k", execute, lambda *a: (True, None))
        try:
            registry.dispatch([{**row, "kind": kind}], E.Contracts(documents))
        except GateFailureError as exc:
            return exc.code
        return "ok"

    good = {"schema": wire.STOP_SCHEMA, "bundle": "sha256:" + "0" * 64, "run": "r", "reason": "x", "by": "owner"}
    wire.validate(wire.STOP_SCHEMA, good)
    try:
        wire.validate(wire.STOP_SCHEMA, {**good, "extra": 1})
        closed = False
    except SchemaError:
        closed = True
    results = {"complete": outcome(True), "unread": outcome(False), "unknown": outcome(True, "other"),
               "schema_closed": closed}
    expected = {"complete": "ok", "unread": "ERR_UNCONSUMED_FIELD", "unknown": "ERR_UNKNOWN_INTENT",
                "schema_closed": True}
    return results == expected, results


_SINGLE: tuple[tuple[str, str, Callable[[Path], tuple[bool, Any]]], ...] = (
    ("cue_onset", "audio.cue_onset", cue_onset), ("dropout", "audio.dropout", dropout),
    ("bleep", "audio.bleep", bleep), ("ducking", "audio.ducking", ducking),
    ("action_t_min", "action.t_min", t_min), ("intent_coverage", "intent.coverage", coverage),
)


def _record(pid: str, feature: str, status: str, measured: Any) -> dict[str, Any]:
    return {"id": pid, "feature": feature, "level": "L2" if status != "ignored" else "L0", "status": status,
            "measured": measured, "artifact": None, "artifact_sha256": None}


def run() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    failures = (StudioError, ValueError, KeyError, IndexError, OSError, ArithmeticError)
    for pid, feature, probe in _SINGLE:
        with tempfile.TemporaryDirectory() as temp:
            try:
                ok, measured = probe(Path(temp))
                out.append(_record(pid, feature, "honored" if ok else "rejected", measured))
            except Unavailable as exc:
                out.append(_record(pid, feature, "ignored", {"reason": str(exc)}))
            except failures as exc:
                out.append(_record(pid, feature, "rejected", {"error": f"{type(exc).__name__}: {exc}"[:400]}))
    names = ("audio.linked_stems", "audio.loudness", "av.parity")
    with tempfile.TemporaryDirectory() as temp:
        try:
            results = linked_master(Path(temp))
            out += [_record(n.replace(".", "_"), n, "honored" if results[n][0] else "rejected", results[n][1])
                    for n in names]
        except Unavailable as exc:
            out += [_record(n.replace(".", "_"), n, "ignored", {"reason": str(exc)}) for n in names]
        except failures as exc:
            detail = {"error": f"{type(exc).__name__}: {exc}"[:400]}
            out += [_record(n.replace(".", "_"), n, "rejected", detail) for n in names]
    return out
