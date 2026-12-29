"""Canonical audio cue compiler (``audio-cues/v1``).

Compiles VO/dialogue stems, metric contact foley, ``vfx_engine`` Layer-10 cues
scaled by ``PhaseEnvelope`` / ``ScalarTrack``, J/L audio bridges, room IR specs,
configurable sidechain ducking, deliberate silence spans, mandatory
``voice_consent_manifest``, and SRT/WebVTT captions.

Zero import-time side effects. Zero upward imports of ``visual_asset_engine``,
``roblox_adapter``, or ``bounce``. No marimba auto-bed.
"""

from __future__ import annotations

from fractions import Fraction
import math
from typing import Any, Sequence

from production_engine.time_contracts import TimebaseContract, exact_audio_samples
from studio_core.types import fields, ident, integer, need, nonempty_text, number, parse_fps

SCHEMA = "audio-cues/v1"
SR = 48000
VALID_SOURCE_TYPES = ("synthetic", "recorded")
DEFAULT_SIDECHAIN_DUCKING: dict[str, float] = {
    "attack_ms": 15.0,
    "release_ms": 220.0,
    "depth_db": -12.0,
    "threshold_db": -28.0,
}
SFX_CATEGORIES = (
    "diegetic_foley",
    "offscreen_storytelling",
    "transition_punctuation",
    "comic_sting",
    "censor_bleep",
    "ambient_room_tone",
)
NON_DIEGETIC_SFX_CATEGORIES = frozenset(
    {"transition_punctuation", "comic_sting", "censor_bleep"}
)
CONTRAST_MODES = ("congruent", "ironic_counterpoint", "subversive_calm")
VOCAL_REGISTERS = (
    "deadpan",
    "manic",
    "theatrical_villain",
    "raspy_defensive",
    "whisper",
    "unhinged_shout",
    "polite_menace",
    "exhausted_foil",
    "sarcastic",
)
VOCAL_FX_KINDS = ("gasp", "sigh", "cackle", "scoff", "laugh", "scream", "stammer", "pant")
VOCAL_FX_TO_FACIAL_CHANNEL: dict[str, str] = {
    "gasp": "gasp",
    "sigh": "sigh",
    "pant": "pant",
    "cackle": "bark",
    "scoff": "hiss",
    "laugh": "chirp",
    "scream": "roar",
    "stammer": "snarl",
}
PROCEDURAL_STING_KINDS = ("censor_bleep", "vhs_static", "tape_stop", "whip", "siren", "room_tone")


def map_vocal_fx_to_facial(kind: str) -> str:
    """Resolve a ``vocal_fx`` kind to its canonical ``rigging_engine.facial.VOCAL_CHANNELS`` channel."""
    from rigging_engine.facial import VOCAL_CHANNELS

    need(kind in VOCAL_FX_KINDS or kind in VOCAL_CHANNELS, f"Unsupported vocal_fx kind: {kind!r}")
    mapped = VOCAL_FX_TO_FACIAL_CHANNEL.get(kind, kind)
    need(mapped in VOCAL_CHANNELS, f"Facial vocal channel {mapped!r} not in VOCAL_CHANNELS")
    return mapped


def synthesize_procedural_sting(
    kind: str,
    *,
    duration_s: float | None = None,
    sample_rate: int = SR,
    seed: int = 0,
    gain: float = 0.65,
) -> "Any":
    """Deterministic RRS-safe procedural stereo SFX/sting generator (pure NumPy, float32 in [-1, 1])."""
    import numpy as np

    need(kind in PROCEDURAL_STING_KINDS, f"Unsupported procedural sting kind {kind!r}; expected {PROCEDURAL_STING_KINDS}")
    default_dur = {
        "censor_bleep": 0.25,
        "vhs_static": 0.45,
        "tape_stop": 0.55,
        "whip": 0.22,
        "siren": 0.85,
        "room_tone": 1.0,
    }
    dur = float(default_dur[kind] if duration_s is None else duration_s)
    need(math.isfinite(dur) and 0.01 <= dur <= 30.0, f"Invalid sting duration_s: {dur!r}")
    need(type(sample_rate) is int and 8000 <= sample_rate <= 96000, f"Invalid sample_rate: {sample_rate!r}")
    n = max(1, int(round(dur * sample_rate)))
    t = np.arange(n, dtype=np.float64) / float(sample_rate)
    rng = np.random.default_rng(int(seed))
    g = float(max(0.0, min(1.0, gain)))

    if kind == "censor_bleep":
        sig = np.sin(2.0 * np.pi * 1000.0 * t)
        edge = min(n // 4, max(1, int(round(0.004 * sample_rate))))
        env = np.ones(n, dtype=np.float64)
        env[:edge] = np.linspace(0.0, 1.0, edge)
        env[-edge:] = np.linspace(1.0, 0.0, edge)
        mono = sig * env * g
        return np.column_stack([mono, mono]).astype(np.float32)
    if kind == "vhs_static":
        noise = rng.normal(0.0, 0.45, n)
        # Mild hum + high-frequency crackle envelope
        hum = 0.08 * np.sin(2.0 * np.pi * 60.0 * t)
        env = np.ones(n, dtype=np.float64)
        edge = min(n // 4, max(1, int(round(0.01 * sample_rate))))
        env[:edge] = np.linspace(0.0, 1.0, edge)
        env[-edge:] = np.linspace(1.0, 0.0, edge)
        l = np.clip((noise + hum) * env * g, -0.98, 0.98)
        r = np.clip((rng.normal(0.0, 0.45, n) + hum) * env * g, -0.98, 0.98)
        return np.column_stack([l, r]).astype(np.float32)
    if kind == "tape_stop":
        # Pitch sweep exponentially down from 420 Hz -> 28 Hz with amplitude decay
        f0, f1 = 420.0, 28.0
        phase = 2.0 * np.pi * (f0 * dur / math.log(f1 / f0)) * ((f1 / f0) ** (t / dur) - 1.0)
        wave = np.sin(phase) + 0.25 * np.sin(2.0 * phase)
        env = np.clip(1.0 - (t / dur) ** 1.8, 0.0, 1.0)
        mono = np.clip(wave * env * 0.75 * g, -0.98, 0.98)
        return np.column_stack([mono, mono]).astype(np.float32)
    if kind == "whip":
        noise = rng.normal(0.0, 1.0, n)
        # Band-sweep modulation simulating whip whoosh + snap
        mod = np.sin(2.0 * np.pi * np.cumsum(300.0 + 2400.0 * (t / dur)) / sample_rate)
        env = np.sin(np.pi * np.clip(t / dur, 0.0, 1.0)) ** 2
        snap = 0.7 * np.exp(-((t - 0.82 * dur) ** 2) / max(1e-6, (0.015 * dur) ** 2))
        mono = np.clip((0.5 * noise * mod * env + snap * noise * 0.5) * g, -0.98, 0.98)
        pan = np.linspace(-0.7, 0.7, n)
        ang = (pan + 1.0) * math.pi / 4.0
        return np.column_stack([mono * np.cos(ang), mono * np.sin(ang)]).astype(np.float32)
    if kind == "siren":
        freq = 620.0 + 260.0 * np.sin(2.0 * np.pi * 1.8 * t)
        phase = 2.0 * np.pi * np.cumsum(freq) / sample_rate
        env = np.ones(n, dtype=np.float64)
        edge = min(n // 4, max(1, int(round(0.02 * sample_rate))))
        env[:edge] = np.linspace(0.0, 1.0, edge)
        env[-edge:] = np.linspace(1.0, 0.0, edge)
        mono = np.clip(np.sin(phase) * env * 0.7 * g, -0.98, 0.98)
        return np.column_stack([mono, mono]).astype(np.float32)
    # room_tone: subtle filtered stereo noise floor
    win = max(8, sample_rate // 1000)
    k = np.ones(win, dtype=np.float64) / float(win)
    rl = np.convolve(rng.normal(0.0, 0.025, n), k, mode="same") * g
    rr = np.convolve(rng.normal(0.0, 0.025, n), k, mode="same") * g
    return np.column_stack([rl, rr]).astype(np.float32)


def validate_sfx_restraint_budget(cfg: dict[str, Any] | None) -> dict[str, float] | None:
    """Validate optional ``sfx_restraint_budget``."""
    if cfg is None:
        return None
    fields(cfg, (), ("max_per_min", "max_non_diegetic_ratio"), label="sfx_restraint_budget")
    out: dict[str, float] = {}
    if "max_per_min" in cfg and cfg["max_per_min"] is not None:
        out["max_per_min"] = float(number(cfg["max_per_min"], 0.1, 600.0, "sfx_restraint_budget.max_per_min"))
    if "max_non_diegetic_ratio" in cfg and cfg["max_non_diegetic_ratio"] is not None:
        out["max_non_diegetic_ratio"] = float(
            number(cfg["max_non_diegetic_ratio"], 0.0, 1.0, "sfx_restraint_budget.max_non_diegetic_ratio")
        )
    return out


def audit_sfx_restraint_budget(
    sfx_cues: Sequence[dict[str, Any]],
    duration_s: float,
    budget: dict[str, Any] | None,
) -> dict[str, Any]:
    """Check SFX cue density & non-diegetic ratio against ``sfx_restraint_budget``."""
    parsed = validate_sfx_restraint_budget(budget)
    total = len(sfx_cues)
    non_diegetic = sum(1 for row in sfx_cues if row.get("category") in NON_DIEGETIC_SFX_CATEGORIES)
    dur_min = max(1e-6, float(duration_s) / 60.0)
    per_min = total / dur_min
    ratio = (non_diegetic / float(total)) if total else 0.0
    violations: list[str] = []
    if parsed is not None:
        if "max_per_min" in parsed and per_min > parsed["max_per_min"] + 1e-6:
            violations.append(f"sfx_per_min {per_min:.2f} exceeds budget {parsed['max_per_min']:.2f}")
        if "max_non_diegetic_ratio" in parsed and ratio > parsed["max_non_diegetic_ratio"] + 1e-6:
            violations.append(
                f"non_diegetic_ratio {ratio:.3f} exceeds budget {parsed['max_non_diegetic_ratio']:.3f}"
            )
    return {
        "passed": len(violations) == 0,
        "total_cues": total,
        "non_diegetic_cues": non_diegetic,
        "sfx_per_min": round(per_min, 3),
        "non_diegetic_ratio": round(ratio, 4),
        "budget": parsed,
        "violations": violations,
    }


def metric_distance_gain(
    distance_m: float,
    *,
    ref_dist_m: float = 2.5,
    floor_gain: float = 0.15,
) -> float:
    """Metric contact-foley attenuation: max(floor_gain, min(1.0, ref_dist_m / max(1e-3, distance_m)))."""
    if isinstance(distance_m, bool) or not math.isfinite(distance_m) or distance_m < 0.0:
        raise ValueError(f"distance_m must be finite and non-negative, got {distance_m!r}")
    if ref_dist_m <= 0.0 or not (0.0 <= floor_gain <= 1.0):
        raise ValueError("Invalid ref_dist_m or floor_gain")
    return max(float(floor_gain), min(1.0, float(ref_dist_m) / max(1e-3, float(distance_m))))


def validate_consent_manifest(manifest: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Validate ``voice_consent_manifest`` entries and index by ``speaker_id``."""
    need(isinstance(manifest, (list, tuple)), "voice_consent_manifest must be a list")
    indexed: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(manifest):
        fields(
            entry,
            ("speaker_id", "source_type", "consent_ref", "rights", "license"),
            label=f"voice_consent_manifest[{idx}]",
        )
        sid = nonempty_text(entry["speaker_id"], f"voice_consent_manifest[{idx}].speaker_id", limit=128)
        need(sid not in indexed, f"Duplicate speaker_id in voice_consent_manifest: {sid!r}")
        stype = entry["source_type"]
        need(stype in VALID_SOURCE_TYPES, f"source_type must be one of {VALID_SOURCE_TYPES}, got {stype!r}")
        consent_ref = nonempty_text(entry["consent_ref"], f"{sid}.consent_ref", limit=512)
        rights = nonempty_text(entry["rights"], f"{sid}.rights", limit=512)
        lic = nonempty_text(entry["license"], f"{sid}.license", limit=256)
        indexed[sid] = {
            "speaker_id": sid,
            "source_type": stype,
            "consent_ref": consent_ref,
            "rights": rights,
            "license": lic,
        }
    return indexed


def validate_sidechain_ducking(cfg: dict[str, Any] | None) -> dict[str, float]:
    """Validate configurable sidechain ducking envelope parameters."""
    raw = dict(DEFAULT_SIDECHAIN_DUCKING) if cfg is None else {**DEFAULT_SIDECHAIN_DUCKING, **cfg}
    fields(raw, ("attack_ms", "release_ms", "depth_db", "threshold_db"), label="sidechain_ducking")
    return {
        "attack_ms": float(number(raw["attack_ms"], 0.1, 2000.0, "sidechain_ducking.attack_ms")),
        "release_ms": float(number(raw["release_ms"], 1.0, 5000.0, "sidechain_ducking.release_ms")),
        "depth_db": float(number(raw["depth_db"], -60.0, 0.0, "sidechain_ducking.depth_db")),
        "threshold_db": float(number(raw["threshold_db"], -80.0, 0.0, "sidechain_ducking.threshold_db")),
    }


def _evaluate_scalar_track(track_spec: Any, frame: int) -> float:
    """Evaluate a serialized ``ScalarTrack`` (or dict with keys/samples) at an integer frame."""
    if track_spec is None:
        return 1.0
    if hasattr(track_spec, "sample"):
        return float(track_spec.sample(frame))
    if isinstance(track_spec, dict):
        if "keys" in track_spec and isinstance(track_spec["keys"], list) and track_spec["keys"]:
            keys = sorted(track_spec["keys"], key=lambda k: k[0] if isinstance(k, (list, tuple)) else k["frame"])
            pts = [
                (float(k[0]), float(k[1])) if isinstance(k, (list, tuple)) else (float(k["frame"]), float(k["value"]))
                for k in keys
            ]
            if frame <= pts[0][0]:
                return pts[0][1]
            if frame >= pts[-1][0]:
                return pts[-1][1]
            for (f0, v0), (f1, v1) in zip(pts, pts[1:]):
                if f0 <= frame <= f1:
                    if f1 <= f0:
                        return v1
                    u = (frame - f0) / (f1 - f0)
                    return v0 + (v1 - v0) * u
        if "values" in track_spec and isinstance(track_spec["values"], list) and track_spec["values"]:
            idx = max(0, min(len(track_spec["values"]) - 1, int(frame)))
            return float(track_spec["values"][idx])
    return 1.0


def compile_vfx_audio_cues(
    vfx_graph: dict[str, Any],
    clock: TimebaseContract | dict[str, Any],
    *,
    sfx_map: dict[str, str] | None = None,
    scalar_tracks: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Convert ``vfx-graph/v1`` Layer-10 ``audio_cues`` into sample-clocked ``audio-cues/v1`` entries.

    Each cue's amplitude envelope is derived from ``PhaseEnvelope`` (when present in
    ``vfx_graph["envelope"]``) multiplied by any caller-supplied ``ScalarTrack`` override.
    """
    from vfx_engine.recipe import PhaseEnvelope

    tb = clock if isinstance(clock, TimebaseContract) else TimebaseContract.from_dict(clock)
    total_samples = tb.audio_sample_count(SR)
    env_doc = vfx_graph.get("envelope")
    phase_env = PhaseEnvelope.from_dict(env_doc) if isinstance(env_doc, dict) else None
    raw_cues = vfx_graph.get("audio_cues") or []
    tracks = scalar_tracks or {}
    out: list[dict[str, Any]] = []
    for cue in raw_cues:
        cid = str(cue.get("id") or cue.get("node_id") or f"vfx_{len(out):03d}")
        sf = int(cue.get("start_frame", env_doc.get("start_frame", tb.start_frame) if isinstance(env_doc, dict) else tb.start_frame))
        ef = int(cue.get("end_frame", env_doc.get("end_frame", tb.end_frame) if isinstance(env_doc, dict) else tb.end_frame))
        sf = max(tb.start_frame, min(tb.end_frame - 1, sf))
        ef = max(sf + 1, min(tb.end_frame, ef))
        start_s = tb.frame_to_sample(sf - tb.start_frame, SR)
        end_s = min(total_samples, tb.frame_to_sample(ef - tb.start_frame, SR))
        base_gain = float(cue.get("gain", 1.0))
        track_ref = tracks.get(cid) or tracks.get(cue.get("node_id", "")) or cue.get("scalar_track")
        # Build per-frame envelope gain curve in [0, 1+] for smooth streaming gain application
        gain_curve: list[float] = []
        for fr in range(sf, ef):
            p_w = phase_env.intensity(fr) if phase_env is not None else 1.0
            t_w = _evaluate_scalar_track(track_ref, fr)
            gain_curve.append(round(max(0.0, base_gain * p_w * t_w), 6))
        dist_m = float(cue.get("distance_m", 0.0))
        att = metric_distance_gain(dist_m) if dist_m > 0.0 else 1.0
        sound_name = (sfx_map or {}).get(cid) or cue.get("sound") or cue.get("cue") or cue.get("driver") or cid
        out.append(
            {
                "id": cid,
                "node_id": cue.get("node_id"),
                "sound": str(sound_name),
                "file": cue.get("file"),
                "start_frame": sf,
                "end_frame": ef,
                "start_sample": start_s,
                "end_sample": end_s,
                "distance_m": dist_m,
                "gain": round(att, 6),
                "pan": float(cue.get("pan", 0.0)),
                "gain_curve": gain_curve,
                "source_vfx_graph_sha256": vfx_graph.get("graph_sha256"),
            }
        )
    return out


def _fmt_ts(seconds: float, sep: str) -> str:
    ms_total = max(0, round(float(seconds) * 1000.0))
    hh = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    mm = rem // 60_000
    rem %= 60_000
    ss = rem // 1000
    ms = rem % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d}{sep}{ms:03d}"


def export_captions(cues: Sequence[dict[str, Any]], fmt: str = "srt", *, fps: Any = None) -> str:
    """Export caption cues as SRT or WebVTT text (never burned-in single-word TikTok overlays)."""
    if fmt not in ("srt", "webvtt"):
        raise ValueError(f"Unsupported caption format {fmt!r}; expected 'srt' or 'webvtt'")
    fps_frac = parse_fps(fps).as_fraction() if fps is not None else None
    lines = ["WEBVTT\n"] if fmt == "webvtt" else []
    sep = "." if fmt == "webvtt" else ","
    for idx, cue in enumerate(cues, 1):
        if "start_sample" in cue and "end_sample" in cue:
            t0 = float(cue["start_sample"]) / SR
            t1 = float(cue["end_sample"]) / SR
        elif "start_s" in cue and "end_s" in cue:
            t0, t1 = float(cue["start_s"]), float(cue["end_s"])
        elif fps_frac is not None and "start_frame" in cue and "end_frame" in cue:
            t0 = float(Fraction(int(cue["start_frame"]), 1) / fps_frac)
            t1 = float(Fraction(int(cue["end_frame"]), 1) / fps_frac)
        else:
            raise ValueError("Caption cue requires start_sample/end_sample, start_s/end_s, or start_frame/end_frame+fps")
        body = str(cue["text"]).strip()
        if fmt == "srt":
            lines.append(f"{idx}\n{_fmt_ts(t0, sep)} --> {_fmt_ts(t1, sep)}\n{body}\n")
        else:
            lines.append(f"{_fmt_ts(t0, sep)} --> {_fmt_ts(t1, sep)}\n{body}\n")
    return "\n".join(lines)


def compile_cues(spec: dict[str, Any], clock: TimebaseContract | dict[str, Any]) -> dict[str, Any]:
    """Compile a canonical ``audio-cues/v1`` manifest bound to the single rational TimebaseContract."""
    need(isinstance(spec, dict), "audio cues spec must be an object")
    tb = clock if isinstance(clock, TimebaseContract) else TimebaseContract.from_dict(clock)
    sr = tb.sample_rate
    total_samples = exact_audio_samples(tb.total_frames, tb.fps_fraction(), sr)

    consent_map = validate_consent_manifest(spec.get("voice_consent_manifest", []))
    ducking = validate_sidechain_ducking(spec.get("sidechain_ducking"))
    restraint_budget = validate_sfx_restraint_budget(spec.get("sfx_restraint_budget"))

    dialogue_out: list[dict[str, Any]] = []
    for idx, d in enumerate(spec.get("dialogue", [])):
        fields(
            d,
            ("speaker_id", "file", "start_sample"),
            (
                "gain_db",
                "pan",
                "spatial_keyframes",
                "room",
                "duration_samples",
                "vocal_register",
                "energy_tier",
                "contrast_pair_ref",
                "pause_before_s",
                "pause_after_s",
            ),
            label=f"dialogue[{idx}]",
        )
        sid = d["speaker_id"]
        need(sid in consent_map, f"dialogue[{idx}] speaker {sid!r} missing from voice_consent_manifest")
        start_s = integer(d["start_sample"], 0, max(0, total_samples - 1), f"dialogue[{idx}].start_sample")
        gain_db = float(number(d.get("gain_db", 0.0), -60.0, 12.0, f"dialogue[{idx}].gain_db"))
        entry: dict[str, Any] = {
            "speaker_id": sid,
            "file": nonempty_text(d["file"], f"dialogue[{idx}].file", limit=1024),
            "start_sample": start_s,
            "gain_db": gain_db,
        }
        if "spatial_keyframes" in d and d["spatial_keyframes"] is not None:
            need("pan" not in d, f"dialogue[{idx}]: choose static pan or spatial_keyframes, not both")
            entry["spatial_keyframes"] = [list(row) for row in d["spatial_keyframes"]]
        else:
            entry["pan"] = float(number(d.get("pan", 0.0), -1.0, 1.0, f"dialogue[{idx}].pan"))
        if d.get("room") is not None:
            fields(d["room"], ("ir_ref", "wet"), label=f"dialogue[{idx}].room")
            entry["room"] = {
                "ir_ref": nonempty_text(d["room"]["ir_ref"], f"dialogue[{idx}].room.ir_ref", limit=1024),
                "wet": float(number(d["room"]["wet"], 0.0, 1.0, f"dialogue[{idx}].room.wet")),
            }
        if d.get("vocal_register") is not None:
            reg = str(d["vocal_register"])
            need(reg in VOCAL_REGISTERS, f"dialogue[{idx}].vocal_register must be one of {VOCAL_REGISTERS}")
            entry["vocal_register"] = reg
        if d.get("energy_tier") is not None:
            entry["energy_tier"] = nonempty_text(str(d["energy_tier"]), f"dialogue[{idx}].energy_tier", limit=64)
        if d.get("contrast_pair_ref") is not None:
            entry["contrast_pair_ref"] = nonempty_text(
                str(d["contrast_pair_ref"]), f"dialogue[{idx}].contrast_pair_ref", limit=128
            )
        if d.get("pause_before_s") is not None:
            entry["pause_before_s"] = float(number(d["pause_before_s"], 0.0, 60.0, f"dialogue[{idx}].pause_before_s"))
        if d.get("pause_after_s") is not None:
            entry["pause_after_s"] = float(number(d["pause_after_s"], 0.0, 60.0, f"dialogue[{idx}].pause_after_s"))
        dialogue_out.append(entry)

    foley_out: list[dict[str, Any]] = []
    for idx, f in enumerate(spec.get("foley", [])):
        fields(
            f,
            ("start_sample", "sound"),
            ("file", "distance_m", "ref_dist_m", "floor_gain", "gain", "pan", "surface", "offscreen", "occlusion_lpf_hz"),
            label=f"foley[{idx}]",
        )
        start_s = integer(f["start_sample"], 0, max(0, total_samples - 1), f"foley[{idx}].start_sample")
        ref_d = float(number(f.get("ref_dist_m", 2.5), 0.01, 1000.0, f"foley[{idx}].ref_dist_m"))
        floor_g = float(number(f.get("floor_gain", 0.15), 0.0, 1.0, f"foley[{idx}].floor_gain"))
        base_g = float(number(f.get("gain", 1.0), 0.0, 4.0, f"foley[{idx}].gain"))
        if "distance_m" in f and f["distance_m"] is not None:
            dist_m = float(number(f["distance_m"], 0.0, 10_000.0, f"foley[{idx}].distance_m"))
            eff_g = base_g * metric_distance_gain(dist_m, ref_dist_m=ref_d, floor_gain=floor_g)
        else:
            dist_m = ref_d
            eff_g = base_g
        offscreen = bool(f.get("offscreen", False))
        need(isinstance(f.get("offscreen", False), bool), f"foley[{idx}].offscreen must be boolean")
        f_row: dict[str, Any] = {
            "start_sample": start_s,
            "sound": nonempty_text(f["sound"], f"foley[{idx}].sound", limit=128),
            "file": f.get("file"),
            "distance_m": dist_m,
            "ref_dist_m": ref_d,
            "floor_gain": floor_g,
            "gain": round(eff_g, 6),
            "pan": float(number(f.get("pan", 0.0), -1.0, 1.0, f"foley[{idx}].pan")),
            "surface": f.get("surface"),
            "offscreen": offscreen,
        }
        if f.get("occlusion_lpf_hz") is not None:
            f_row["occlusion_lpf_hz"] = float(
                number(f["occlusion_lpf_hz"], 100.0, 18000.0, f"foley[{idx}].occlusion_lpf_hz")
            )
        elif offscreen:
            f_row["occlusion_lpf_hz"] = 900.0
        foley_out.append(f_row)

    sfx_out: list[dict[str, Any]] = []
    for idx, sc in enumerate(spec.get("sfx_cues", [])):
        fields(
            sc,
            ("category", "motivation", "start_sample"),
            ("cue_id", "sound", "file", "duration_samples", "gain", "pan", "offscreen", "occlusion_lpf_hz", "seed"),
            label=f"sfx_cues[{idx}]",
        )
        cat = str(sc["category"])
        need(cat in SFX_CATEGORIES, f"sfx_cues[{idx}].category must be one of {SFX_CATEGORIES}")
        offscreen = bool(sc.get("offscreen", cat == "offscreen_storytelling"))
        need(isinstance(sc.get("offscreen", offscreen), bool), f"sfx_cues[{idx}].offscreen must be boolean")
        start_s = integer(sc["start_sample"], 0, max(0, total_samples - 1), f"sfx_cues[{idx}].start_sample")
        s_row: dict[str, Any] = {
            "cue_id": nonempty_text(str(sc.get("cue_id") or f"sfx_{idx:03d}"), f"sfx_cues[{idx}].cue_id", limit=128),
            "category": cat,
            "motivation": nonempty_text(sc["motivation"], f"sfx_cues[{idx}].motivation", limit=512),
            "start_sample": start_s,
            "sound": str(sc.get("sound") or ""),
            "file": sc.get("file"),
            "gain": float(number(sc.get("gain", 0.7), 0.0, 4.0, f"sfx_cues[{idx}].gain")),
            "pan": float(number(sc.get("pan", 0.0), -1.0, 1.0, f"sfx_cues[{idx}].pan")),
            "offscreen": offscreen,
            "seed": int(sc.get("seed", idx)),
        }
        if sc.get("duration_samples") is not None:
            s_row["duration_samples"] = integer(
                sc["duration_samples"], 1, total_samples, f"sfx_cues[{idx}].duration_samples"
            )
        if sc.get("occlusion_lpf_hz") is not None:
            s_row["occlusion_lpf_hz"] = float(
                number(sc["occlusion_lpf_hz"], 100.0, 18000.0, f"sfx_cues[{idx}].occlusion_lpf_hz")
            )
        elif offscreen:
            s_row["occlusion_lpf_hz"] = 900.0
        sfx_out.append(s_row)

    # Compile any VFX graphs passed directly under vfx_graphs, plus explicit vfx_cues
    vfx_cues_out: list[dict[str, Any]] = [dict(c) for c in spec.get("vfx_cues", [])]
    for g in spec.get("vfx_graphs", []):
        vfx_cues_out.extend(compile_vfx_audio_cues(g, tb, sfx_map=spec.get("vfx_sfx_map")))

    bridges_out: list[dict[str, Any]] = []
    for idx, b in enumerate(spec.get("bridges", [])):
        fields(
            b,
            ("file", "start_sample", "source_start_sample", "samples", "gain", "fade_in", "fade_out"),
            ("pan", "reason", "kind"),
            label=f"bridges[{idx}]",
        )
        start_s = integer(b["start_sample"], 0, max(0, total_samples - 1), f"bridges[{idx}].start_sample")
        length_s = integer(b["samples"], 1, max(1, total_samples - start_s), f"bridges[{idx}].samples")
        fi = integer(b["fade_in"], 0, length_s, f"bridges[{idx}].fade_in")
        fo = integer(b["fade_out"], 0, length_s, f"bridges[{idx}].fade_out")
        need(fi + fo <= length_s, f"bridges[{idx}] fade_in + fade_out exceeds bridge length")
        bridges_out.append(
            {
                "file": nonempty_text(b["file"], f"bridges[{idx}].file", limit=1024),
                "start_sample": start_s,
                "source_start_sample": integer(b["source_start_sample"], 0, sr * 36000, f"bridges[{idx}].source_start_sample"),
                "samples": length_s,
                "gain": float(number(b["gain"], 0.0, 2.0, f"bridges[{idx}].gain")),
                "fade_in": fi,
                "fade_out": fo,
                "pan": float(number(b.get("pan", 0.0), -1.0, 1.0, f"bridges[{idx}].pan")),
                "kind": b.get("kind", "j_l_bridge"),
                "reason": b.get("reason", ""),
            }
        )

    silence_out: list[dict[str, Any]] = []
    for idx, sp in enumerate(spec.get("silence_spans", [])):
        fields(sp, ("start_sample", "end_sample", "reason"), ("fade_ms",), label=f"silence_spans[{idx}]")
        a = integer(sp["start_sample"], 0, max(0, total_samples - 1), f"silence_spans[{idx}].start_sample")
        z = integer(sp["end_sample"], a + 1, total_samples, f"silence_spans[{idx}].end_sample")
        silence_out.append(
            {
                "start_sample": a,
                "end_sample": z,
                "reason": nonempty_text(sp["reason"], f"silence_spans[{idx}].reason", limit=512),
                "fade_ms": float(number(sp.get("fade_ms", 10.0), 0.0, 500.0, f"silence_spans[{idx}].fade_ms")),
            }
        )

    # Music is strictly optional and NEVER auto-synthesized (no marimba auto-bed).
    music = spec.get("music")
    if music is not None:
        fields(music, ("file",), ("gain_db", "loop", "room", "contrast_mode"), label="music")
        cm = str(music.get("contrast_mode", "congruent"))
        need(cm in CONTRAST_MODES, f"music.contrast_mode must be one of {CONTRAST_MODES}")
        music = {
            "file": nonempty_text(music["file"], "music.file", limit=1024),
            "gain_db": float(number(music.get("gain_db", -18.0), -60.0, 12.0, "music.gain_db")),
            "loop": bool(music.get("loop", False)),
            "contrast_mode": cm,
            **({"room": dict(music["room"])} if music.get("room") is not None else {}),
        }

    music_cues_out: list[dict[str, Any]] = []
    for idx, mc in enumerate(spec.get("music_cues", [])):
        fields(
            mc,
            ("cue_id", "file", "start_sample", "end_sample"),
            ("fade_in_ms", "fade_out_ms", "gain_db", "ducking_profile", "contrast_mode", "loop"),
            label=f"music_cues[{idx}]",
        )
        a = integer(mc["start_sample"], 0, max(0, total_samples - 1), f"music_cues[{idx}].start_sample")
        z = integer(mc["end_sample"], a + 1, total_samples, f"music_cues[{idx}].end_sample")
        cm = str(mc.get("contrast_mode", "congruent"))
        need(cm in CONTRAST_MODES, f"music_cues[{idx}].contrast_mode must be one of {CONTRAST_MODES}")
        dp = validate_sidechain_ducking(mc["ducking_profile"]) if mc.get("ducking_profile") is not None else None
        music_cues_out.append(
            {
                "cue_id": nonempty_text(mc["cue_id"], f"music_cues[{idx}].cue_id", limit=128),
                "file": nonempty_text(mc["file"], f"music_cues[{idx}].file", limit=1024),
                "start_sample": a,
                "end_sample": z,
                "fade_in_ms": float(number(mc.get("fade_in_ms", 120.0), 0.0, 10000.0, f"music_cues[{idx}].fade_in_ms")),
                "fade_out_ms": float(number(mc.get("fade_out_ms", 180.0), 0.0, 10000.0, f"music_cues[{idx}].fade_out_ms")),
                "gain_db": float(number(mc.get("gain_db", -18.0), -60.0, 12.0, f"music_cues[{idx}].gain_db")),
                "ducking_profile": dp,
                "contrast_mode": cm,
                "loop": bool(mc.get("loop", False)),
            }
        )

    dropout_out: list[dict[str, Any]] = []
    for idx, de in enumerate(spec.get("dropout_events", [])):
        fields(de, ("at_sample", "cut_ms"), ("exit_sting", "resume_sample", "reason"), label=f"dropout_events[{idx}]")
        at_s = integer(de["at_sample"], 0, max(0, total_samples - 1), f"dropout_events[{idx}].at_sample")
        cut_ms = float(number(de["cut_ms"], 0.0, 15.0, f"dropout_events[{idx}].cut_ms"))
        res_s = (
            integer(de["resume_sample"], at_s + 1, total_samples, f"dropout_events[{idx}].resume_sample")
            if de.get("resume_sample") is not None
            else total_samples
        )
        exit_sting = de.get("exit_sting")
        if exit_sting is not None:
            exit_sting = str(exit_sting)
            need(exit_sting in PROCEDURAL_STING_KINDS, f"dropout_events[{idx}].exit_sting must be one of {PROCEDURAL_STING_KINDS}")
        dropout_out.append(
            {
                "at_sample": at_s,
                "cut_ms": cut_ms,
                "resume_sample": res_s,
                "exit_sting": exit_sting,
                "reason": str(de.get("reason") or ""),
            }
        )

    vocal_fx_out: list[dict[str, Any]] = []
    for idx, vf in enumerate(spec.get("vocal_fx", [])):
        fields(
            vf,
            ("channel", "start_sample", "end_sample"),
            ("speaker_id", "file", "sound", "gain", "pan"),
            label=f"vocal_fx[{idx}]",
        )
        ch = str(vf["channel"])
        facial_ch = map_vocal_fx_to_facial(ch)
        a = integer(vf["start_sample"], 0, max(0, total_samples - 1), f"vocal_fx[{idx}].start_sample")
        z = integer(vf["end_sample"], a + 1, total_samples, f"vocal_fx[{idx}].end_sample")
        vocal_fx_out.append(
            {
                "channel": ch,
                "facial_vocal_channel": facial_ch,
                "speaker_id": vf.get("speaker_id"),
                "start_sample": a,
                "end_sample": z,
                "file": vf.get("file"),
                "sound": str(vf.get("sound") or ch),
                "gain": float(number(vf.get("gain", 0.85), 0.0, 4.0, f"vocal_fx[{idx}].gain")),
                "pan": float(number(vf.get("pan", 0.0), -1.0, 1.0, f"vocal_fx[{idx}].pan")),
            }
        )

    ambience_out: list[dict[str, Any]] = []
    for idx, am in enumerate(spec.get("ambience", [])):
        fields(am, ("file", "start_sample", "end_sample"), ("gain_db", "fade_ms", "loop"), label=f"ambience[{idx}]")
        a = integer(am["start_sample"], 0, max(0, total_samples - 1), f"ambience[{idx}].start_sample")
        z = integer(am["end_sample"], a + 1, total_samples, f"ambience[{idx}].end_sample")
        ambience_out.append(
            {
                "file": nonempty_text(am["file"], f"ambience[{idx}].file", limit=1024),
                "start_sample": a,
                "end_sample": z,
                "gain_db": float(number(am.get("gain_db", -24.0), -60.0, 12.0, f"ambience[{idx}].gain_db")),
                "fade_ms": float(number(am.get("fade_ms", 150.0), 0.0, 5000.0, f"ambience[{idx}].fade_ms")),
                "loop": bool(am.get("loop", True)),
            }
        )

    cap_spec = spec.get("captions") or {"format": "srt", "cues": []}
    fields(cap_spec, ("format", "cues"), ("style_profile_ref",), label="captions")
    need(cap_spec["format"] in ("srt", "webvtt"), f"Unsupported caption format: {cap_spec['format']!r}")

    out: dict[str, Any] = {
        "schema": SCHEMA,
        "clock": {
            "fps_num": tb.fps_num,
            "fps_den": tb.fps_den,
            "total_frames": tb.total_frames,
            "sample_rate": sr,
            "total_samples": total_samples,
        },
        "voice_consent_manifest": list(consent_map.values()),
        "dialogue": dialogue_out,
        "foley": foley_out,
        "vfx_cues": vfx_cues_out,
        "bridges": bridges_out,
        "music": music,
        "ambience": ambience_out,
        "sidechain_ducking": ducking,
        "silence_spans": silence_out,
        "captions": {
            "format": cap_spec["format"],
            "style_profile_ref": cap_spec.get("style_profile_ref", "sub_clean_v1"),
            "cues": [dict(c) for c in cap_spec["cues"]],
        },
    }
    if sfx_out:
        out["sfx_cues"] = sfx_out
    if restraint_budget is not None:
        out["sfx_restraint_budget"] = restraint_budget
    if music_cues_out:
        out["music_cues"] = music_cues_out
    if dropout_out:
        out["dropout_events"] = dropout_out
    if vocal_fx_out:
        out["vocal_fx"] = vocal_fx_out
    return out
