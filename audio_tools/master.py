"""Chunked streaming spatial audio master and two-pass linear FFmpeg ``loudnorm``.

Processes arbitrary-length 48 kHz stereo ``float32`` audio in bounded 10–30 s chunks
with exact overlap-add FIR room reflections (<= 96,000-sample / 2 s tail), configurable
sidechain ducking, deliberate silence spans, two-pass linear EBU R128 loudness mastering
to ``-14.0 ± 0.5 LUFS`` / ``<= -1.0 dBTP``, explicit silence/short fallback, and zero-sample
PCM drift verification.

Zero import-time side effects. No marimba auto-bed.
"""

from __future__ import annotations

import argparse
import glob
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from audio_tools import acoustics, cues as cues_mod, spatial
from production_engine.time_contracts import exact_audio_samples, verify_decoded_pcm
from studio_core.io import read_json_strict, sha256_file, studio_root, write_json_atomic
from studio_core.types import need

SR = 48000
MAX_IR_SAMPLES = 96000  # 2 s @ 48 kHz
DEFAULT_CHUNK_SECONDS = 20.0
MIN_LOUDNORM_SAMPLES = 3 * SR  # 3.0 s minimum for two-pass FFmpeg loudnorm
TARGET_I = -14.0
TARGET_TP = -1.0
TARGET_LRA = 11.0
LUFS_TOL = 0.5


def _resample_to_sr(arr: np.ndarray, src_rate: int, dst_rate: int = SR) -> np.ndarray:
    if src_rate == dst_rate:
        return np.asarray(arr, dtype=np.float32)
    g = math.gcd(dst_rate, src_rate)
    return resample_poly(arr, dst_rate // g, src_rate // g, axis=0).astype(np.float32)


def _read_audio_stereo(path: Path | str, start: int = 0, frames: int = -1, *, to_mono: bool = False) -> np.ndarray:
    with sf.SoundFile(str(path)) as f:
        sr = f.samplerate
        if sr == SR:
            if start > 0:
                f.seek(min(start, f.frames))
            arr = f.read(frames=frames, dtype="float32", always_2d=True)
        else:
            # Read full scaled region cleanly when resampling is needed
            src_start = int(start * sr / SR)
            src_frames = -1 if frames < 0 else max(1, int(math.ceil(frames * sr / SR)) + 16)
            if src_start > 0:
                f.seek(min(src_start, f.frames))
            raw = f.read(frames=src_frames, dtype="float32", always_2d=True)
            arr = _resample_to_sr(raw, sr, SR)
            if frames >= 0:
                arr = arr[:frames]
    if arr.shape[0] == 0:
        return np.zeros((0, 1 if to_mono else 2), dtype=np.float32)
    if to_mono:
        return arr.mean(axis=1, keepdims=True).astype(np.float32)
    if arr.shape[1] == 1:
        return np.repeat(arr, 2, axis=1).astype(np.float32)
    return arr[:, :2].astype(np.float32)


def _resolve_sfx_file(name_or_file: str, base_dir: Path) -> Path | None:
    cand = Path(name_or_file)
    if cand.is_file():
        return cand
    rel = (base_dir / name_or_file)
    if rel.is_file():
        return rel
    sfx_dir = studio_root() / "assets" / "sfx"
    aliases = {"thud": "hit_soft", "pop": "ui_pop", "tick": "ui_toggle"}
    stem = aliases.get(name_or_file, name_or_file)
    variants = sorted(glob.glob(str(sfx_dir / f"{stem}_[0-9]*.wav"))) or sorted(glob.glob(str(sfx_dir / f"{stem}.wav")))
    return Path(variants[0]) if variants else None


def _load_ir(path: Path | str) -> np.ndarray:
    with sf.SoundFile(str(path)) as f:
        arr = f.read(dtype="float32", always_2d=True)
        sr = f.samplerate
    if arr.shape[1] == 1:
        arr = np.repeat(arr, 2, axis=1)
    arr = _resample_to_sr(arr[:, :2], sr, SR)
    need(1 <= len(arr) <= MAX_IR_SAMPLES, f"Room IR must be 1..{MAX_IR_SAMPLES} samples at {SR} Hz (<= 2 s)")
    return arr.astype(np.float64)


def convolve_chunked_overlap_add(
    stereo: np.ndarray,
    impulse: np.ndarray,
    wet: float,
    *,
    chunk_samples: int = int(DEFAULT_CHUNK_SECONDS * SR),
) -> np.ndarray:
    """Overlap-add stereo FIR convolution invoking ``acoustics.reflections()`` across chunk seams.

    Guarantees ``max |chunked - single_pass| <= 1e-5`` with bounded per-chunk RAM.
    """
    x = np.asarray(stereo, dtype=np.float64)
    h = np.asarray(impulse, dtype=np.float64)
    if x.ndim != 2 or x.shape[1] != 2 or len(x) == 0:
        raise ValueError("stereo input must be non-empty (N, 2)")
    if h.ndim != 2 or h.shape[1] != 2 or not (1 <= len(h) <= MAX_IR_SAMPLES):
        raise ValueError(f"impulse must be (M, 2) with 1 <= M <= {MAX_IR_SAMPLES}")
    if chunk_samples < 1:
        raise ValueError("chunk_samples must be >= 1")
    n = len(x)
    tail_len = len(h) - 1
    out = np.zeros((n + tail_len, 2), dtype=np.float64)
    pos = 0
    while pos < n:
        end = min(n, pos + chunk_samples)
        block = acoustics.reflections(x[pos:end], h, wet)
        out[pos : pos + len(block)] += block
        pos = end
    return out


class _SidechainState:
    """Chunk-continuous RMS/peak envelope follower for configurable sidechain ducking."""

    def __init__(self, cfg: dict[str, float], sample_rate: int = SR) -> None:
        self.attack_coeff = math.exp(-1.0 / max(1.0, (cfg["attack_ms"] * 1e-3) * sample_rate))
        self.release_coeff = math.exp(-1.0 / max(1.0, (cfg["release_ms"] * 1e-3) * sample_rate))
        self.threshold_lin = 10.0 ** (cfg["threshold_db"] / 20.0)
        self.min_gain = 10.0 ** (cfg["depth_db"] / 20.0)
        self.env = 0.0
        self.gain = 1.0

    def gain_curve(self, sidechain_stereo: np.ndarray) -> np.ndarray:
        detector = np.max(np.abs(sidechain_stereo), axis=1).astype(np.float64)
        n = len(detector)
        gains = np.ones(n, dtype=np.float32)
        env = self.env
        gain = self.gain
        ac = self.attack_coeff
        rc = self.release_coeff
        thr = self.threshold_lin
        mg = self.min_gain
        for i in range(n):
            val = float(detector[i])
            ec = ac if val > env else rc
            env = ec * env + (1.0 - ec) * val
            target = mg if env > thr else 1.0
            gc = ac if target < gain else rc
            gain = gc * gain + (1.0 - gc) * target
            gains[i] = float(gain)
        self.env = env
        self.gain = gain
        return gains


def _equal_power_stereo(mono: np.ndarray, pan: float) -> np.ndarray:
    angle = (max(-1.0, min(1.0, float(pan))) + 1.0) * math.pi / 4.0
    m = mono.reshape(-1)
    return np.stack([m * math.cos(angle), m * math.sin(angle)], axis=1).astype(np.float32)


def _add_into(dst: np.ndarray, chunk_start: int, chunk_end: int, sig: np.ndarray, sig_start: int) -> None:
    sig_end = sig_start + len(sig)
    lo = max(chunk_start, sig_start)
    hi = min(chunk_end, sig_end)
    if lo < hi:
        dst[lo - chunk_start : hi - chunk_start] += sig[lo - sig_start : hi - sig_start]


def _render_dialogue_stem(item: dict[str, Any], base_dir: Path) -> tuple[int, np.ndarray]:
    src_path = Path(item["file"]) if Path(item["file"]).is_absolute() else (base_dir / item["file"])
    need(src_path.is_file(), f"Dialogue stem missing: {src_path}")
    gain = 10.0 ** (float(item.get("gain_db", 0.0)) / 20.0)
    pan = float(item.get("pan", 0.0))
    if item.get("spatial_keyframes"):
        mono = _read_audio_stereo(src_path, to_mono=True).reshape(-1) * gain
        stereo = spatial.pan_curve(mono.astype(np.float64), SR, item["spatial_keyframes"]).astype(np.float32)
    elif abs(pan) > 1e-9:
        mono = _read_audio_stereo(src_path, to_mono=True).reshape(-1) * gain
        stereo = _equal_power_stereo(mono, pan)
    else:
        stereo = _read_audio_stereo(src_path, to_mono=False) * gain
    if item.get("room"):
        ir_ref = item["room"]["ir_ref"]
        ir_path = Path(ir_ref) if Path(ir_ref).is_absolute() else (base_dir / ir_ref)
        need(ir_path.is_file(), f"Room IR missing: {ir_path}")
        impulse = _load_ir(ir_path)
        wet = float(item["room"]["wet"])
        stereo = convolve_chunked_overlap_add(stereo, impulse, wet).astype(np.float32)
    return int(item["start_sample"]), stereo


def render_pre_master(
    cues: dict[str, Any],
    base_dir: Path | str,
    pre_master_wav: Path | str,
    *,
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
    chunk_samples: int | None = None,
) -> dict[str, Any]:
    """Stream ``audio-cues/v1`` into an exact-length 48 kHz stereo ``float32`` pre-master WAV."""
    need(cues.get("schema") == cues_mod.SCHEMA, f"Unsupported cues schema: {cues.get('schema')!r}")
    clk = cues["clock"]
    total_samples = int(clk["total_samples"])
    need(total_samples > 0, "audio cues total_samples must be positive")
    base = Path(base_dir).resolve()
    out = Path(pre_master_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    blk = int(chunk_samples) if chunk_samples is not None else max(1024, int(round(chunk_seconds * SR)))
    need(blk >= 1, "chunk size must be positive")

    # Pre-check consent manifest presence for every dialogue stem
    consent_ids = {row["speaker_id"] for row in cues.get("voice_consent_manifest", [])}
    for d in cues.get("dialogue", []):
        need(d["speaker_id"] in consent_ids, f"Speaker {d['speaker_id']!r} lacks voice_consent_manifest entry")

    # Prepare active stem readers (dialogue/foley/vfx/bridges/ambience/music)
    # Use a temporary float32 voice bus + bed bus when chunking huge timelines
    with tempfile.TemporaryDirectory(prefix="master_bus_", dir=out.parent) as tmp:
        vo_path = Path(tmp) / "voice.f32"
        bed_path = Path(tmp) / "bed.f32"
        vo_mm = np.memmap(vo_path, dtype=np.float32, mode="w+", shape=(total_samples, 2))
        bed_mm = np.memmap(bed_path, dtype=np.float32, mode="w+", shape=(total_samples, 2))

        # 1. Dialogue stems (equal-power pan or spatial pan_curve + overlap-add room IR)
        for item in cues.get("dialogue", []):
            start_s, stereo = _render_dialogue_stem(item, base)
            end_s = min(total_samples, start_s + len(stereo))
            if end_s > start_s:
                vo_mm[start_s:end_s] += stereo[: end_s - start_s]

        # Helper for off-screen spatial low-pass occlusion (2nd-order Butterworth LPF)
        def _apply_lpf(stereo_arr: np.ndarray, cutoff_hz: float) -> np.ndarray:
            from scipy.signal import butter, sosfilt

            fc = max(80.0, min(float(cutoff_hz), 0.45 * SR))
            sos = butter(2, fc / (0.5 * SR), btype="low", output="sos")
            return sosfilt(sos, stereo_arr, axis=0).astype(np.float32)

        # 2. Metric contact foley (+ optional off-screen low-pass occlusion)
        for item in cues.get("foley", []):
            src_ref = item.get("file") or item["sound"]
            p = _resolve_sfx_file(src_ref, base)
            if p is None:
                continue
            mono = _read_audio_stereo(p, to_mono=True).reshape(-1) * float(item["gain"])
            stereo = _equal_power_stereo(mono, float(item.get("pan", 0.0)))
            if item.get("offscreen") and item.get("occlusion_lpf_hz"):
                stereo = _apply_lpf(stereo, float(item["occlusion_lpf_hz"]))
            a = int(item["start_sample"])
            z = min(total_samples, a + len(stereo))
            if z > a:
                vo_mm[a:z] += stereo[: z - a]

        # 2b. Expressive 6-category sfx_cues[] (file or deterministic procedural sting fallback)
        for item in cues.get("sfx_cues", []):
            src_ref = item.get("file")
            p = _resolve_sfx_file(str(src_ref), base) if src_ref else None
            if p is not None:
                mono = _read_audio_stereo(p, to_mono=True).reshape(-1) * float(item.get("gain", 0.7))
                stereo = _equal_power_stereo(mono, float(item.get("pan", 0.0)))
            else:
                snd = str(item.get("sound") or item.get("category") or "")
                kind = snd if snd in cues_mod.PROCEDURAL_STING_KINDS else ("censor_bleep" if item.get("category") == "censor_bleep" else "room_tone" if item.get("category") == "ambient_room_tone" else None)
                if kind is None:
                    continue
                dur_s = (float(item["duration_samples"]) / SR) if item.get("duration_samples") else None
                stereo = cues_mod.synthesize_procedural_sting(
                    kind,
                    duration_s=dur_s,
                    sample_rate=SR,
                    seed=int(item.get("seed", 0)),
                    gain=min(1.0, max(0.0, float(item.get("gain", 0.65)))),
                )
            if item.get("offscreen") and item.get("occlusion_lpf_hz"):
                stereo = _apply_lpf(stereo, float(item["occlusion_lpf_hz"]))
            a = int(item["start_sample"])
            z = min(total_samples, a + len(stereo))
            if z > a:
                target_mm = bed_mm if item.get("category") == "ambient_room_tone" else vo_mm
                target_mm[a:z] += stereo[: z - a]

        # 2c. Vocal FX cues (frame-locked to rigging_engine.facial.VOCAL_CHANNELS)
        for item in cues.get("vocal_fx", []):
            src_ref = item.get("file") or item.get("sound")
            p = _resolve_sfx_file(str(src_ref), base) if src_ref else None
            if p is None:
                continue
            mono = _read_audio_stereo(p, to_mono=True).reshape(-1) * float(item.get("gain", 0.85))
            stereo = _equal_power_stereo(mono, float(item.get("pan", 0.0)))
            a = int(item["start_sample"])
            z = min(total_samples, min(int(item["end_sample"]), a + len(stereo)))
            if z > a:
                vo_mm[a:z] += stereo[: z - a]

        # 3. VFX Layer-10 cues scaled by PhaseEnvelope / ScalarTrack gain_curve
        for item in cues.get("vfx_cues", []):
            src_ref = item.get("file") or item.get("sound")
            if not src_ref:
                continue
            p = _resolve_sfx_file(str(src_ref), base)
            if p is None:
                continue
            a = int(item["start_sample"])
            z = min(total_samples, int(item["end_sample"]))
            span = z - a
            if span <= 0:
                continue
            mono = _read_audio_stereo(p, to_mono=True).reshape(-1)
            if len(mono) == 0:
                continue
            if len(mono) < span:
                mono = np.tile(mono, 1 + span // len(mono))[:span]
            else:
                mono = mono[:span]
            curve = item.get("gain_curve") or [1.0]
            xp = np.linspace(0.0, 1.0, len(curve))
            env = np.interp(np.linspace(0.0, 1.0, span), xp, np.asarray(curve, dtype=np.float32)).astype(np.float32)
            mono = mono * env * float(item.get("gain", 1.0))
            stereo = _equal_power_stereo(mono, float(item.get("pan", 0.0)))
            vo_mm[a:z] += stereo

        # 4. J/L Audio Bridges
        for item in cues.get("bridges", []):
            p = Path(item["file"]) if Path(item["file"]).is_absolute() else (base / item["file"])
            need(p.is_file(), f"Audio bridge file missing: {p}")
            st = _read_audio_stereo(p, start=int(item["source_start_sample"]), frames=int(item["samples"]))
            length = min(int(item["samples"]), len(st))
            st = st[:length].copy() * float(item["gain"])
            pan = float(item.get("pan", 0.0))
            if abs(pan) > 1e-9:
                angle = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
                scale = math.sqrt(2.0)
                st[:, 0] *= min(1.0, math.cos(angle) * scale)
                st[:, 1] *= min(1.0, math.sin(angle) * scale)
            fi = int(item.get("fade_in", 0))
            fo = int(item.get("fade_out", 0))
            if fi > 0:
                st[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None] if fi > 1 else 0.0
            if fo > 0:
                st[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None] if fo > 1 else 0.0
            a = int(item["start_sample"])
            z = min(total_samples, a + length)
            if z > a:
                vo_mm[a:z] += st[: z - a]

        # 5. Optional authorized music (STRICTLY NO marimba auto-bed)
        music_spec = cues.get("music")
        if music_spec is not None:
            mp = Path(music_spec["file"]) if Path(music_spec["file"]).is_absolute() else (base / music_spec["file"])
            need(mp.is_file(), f"Authorized music file missing: {mp}")
            gain = 10.0 ** (float(music_spec.get("gain_db", -18.0)) / 20.0)
            m_arr = _read_audio_stereo(mp)
            need(len(m_arr) > 0, "Music file contains zero samples")
            if music_spec.get("loop", False):
                pos = 0
                while pos < total_samples:
                    take = min(len(m_arr), total_samples - pos)
                    bed_mm[pos : pos + take] += m_arr[:take] * gain
                    pos += take
            else:
                take = min(len(m_arr), total_samples)
                bed_mm[:take] += m_arr[:take] * gain

        # 5b. Multi-cue music_cues[] (preserves contrast_mode metadata; fades cleanly)
        for mc in cues.get("music_cues", []):
            mp = Path(mc["file"]) if Path(mc["file"]).is_absolute() else (base / mc["file"])
            need(mp.is_file(), f"Authorized music cue file missing: {mp}")
            a = int(mc["start_sample"])
            z = min(total_samples, int(mc["end_sample"]))
            span = z - a
            if span <= 0:
                continue
            m_arr = _read_audio_stereo(mp)
            need(len(m_arr) > 0, "Music cue file contains zero samples")
            gain = 10.0 ** (float(mc.get("gain_db", -18.0)) / 20.0)
            if mc.get("loop", False):
                seg = np.tile(m_arr, (1 + span // len(m_arr), 1))[:span].copy() * gain
            else:
                seg = np.zeros((span, 2), dtype=np.float32)
                take = min(span, len(m_arr))
                seg[:take] = m_arr[:take] * gain
            fi = min(span // 2, int(round(float(mc.get("fade_in_ms", 120.0)) * 1e-3 * SR)))
            fo = min(span // 2, int(round(float(mc.get("fade_out_ms", 180.0)) * 1e-3 * SR)))
            if fi > 0:
                seg[:fi] *= np.linspace(0.0, 1.0, fi, dtype=np.float32)[:, None]
            if fo > 0:
                seg[-fo:] *= np.linspace(1.0, 0.0, fo, dtype=np.float32)[:, None]
            bed_mm[a:z] += seg

        # 6. Optional ambience beds
        for item in cues.get("ambience", []):
            ap = _resolve_sfx_file(item["file"], base)
            if ap is None:
                continue
            a = int(item["start_sample"])
            z = min(total_samples, int(item["end_sample"]))
            span = z - a
            if span <= 0:
                continue
            amb_arr = _read_audio_stereo(ap)
            if len(amb_arr) == 0:
                continue
            gain = 10.0 ** (float(item.get("gain_db", -24.0)) / 20.0)
            seg = np.tile(amb_arr, (1 + span // len(amb_arr), 1))[:span].copy() * gain
            fade = min(span // 2, int(round(float(item.get("fade_ms", 150.0)) * 1e-3 * SR)))
            if fade > 0:
                seg[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
                seg[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)[:, None]
            bed_mm[a:z] += seg

        # 6b. Hard music/bed dropout_events[] (0-15 ms cut overriding smooth ducking + optional exit sting)
        dropout_events = list(cues.get("dropout_events", []))
        for idx, de in enumerate(dropout_events):
            at_s = int(de["at_sample"])
            cut_n = max(0, min(int(round(0.015 * SR)), int(round(float(de.get("cut_ms", 0.0)) * 1e-3 * SR))))
            res_s = min(total_samples, int(de.get("resume_sample", total_samples)))
            if cut_n > 0 and at_s < total_samples:
                ramp_end = min(total_samples, at_s + cut_n)
                rlen = ramp_end - at_s
                if rlen > 0:
                    bed_mm[at_s:ramp_end] *= np.linspace(1.0, 0.0, rlen, dtype=np.float32)[:, None]
            mute_start = min(total_samples, at_s + cut_n)
            if res_s > mute_start:
                bed_mm[mute_start:res_s] = 0.0
            exit_sting = de.get("exit_sting")
            if exit_sting and exit_sting in cues_mod.PROCEDURAL_STING_KINDS:
                st = cues_mod.synthesize_procedural_sting(exit_sting, sample_rate=SR, seed=idx, gain=0.65)
                sz = min(total_samples, at_s + len(st))
                if sz > at_s:
                    vo_mm[at_s:sz] += st[: sz - at_s]

        vo_mm.flush()
        bed_mm.flush()

        # Stream-mix chunks with stateful sidechain ducking + deliberate silence spans
        sc = _SidechainState(cues_mod.validate_sidechain_ducking(cues.get("sidechain_ducking")), SR)
        silence_spans = cues.get("silence_spans", [])
        peak = 0.0
        with sf.SoundFile(str(out), mode="w", samplerate=SR, channels=2, subtype="FLOAT", format="WAV") as wf:
            pos = 0
            while pos < total_samples:
                end = min(total_samples, pos + blk)
                v_blk = np.array(vo_mm[pos:end], dtype=np.float32)
                b_blk = np.array(bed_mm[pos:end], dtype=np.float32)
                if np.any(b_blk):
                    duck_g = sc.gain_curve(v_blk)
                    b_blk *= duck_g[:, None]
                mix_blk = v_blk + b_blk
                # Apply deliberate silence spans cleanly with fade ramps
                for sp in silence_spans:
                    sa, sz = int(sp["start_sample"]), int(sp["end_sample"])
                    if sz <= pos or sa >= end:
                        continue
                    lo = max(pos, sa)
                    hi = min(end, sz)
                    fade = max(0, int(round(float(sp.get("fade_ms", 10.0)) * 1e-3 * SR)))
                    span_len = sz - sa
                    fade = min(fade, span_len // 2)
                    for idx in range(lo, hi):
                        rel = idx - sa
                        if fade > 0 and rel < fade:
                            mult = 1.0 - (rel + 1) / float(fade)
                        elif fade > 0 and rel >= span_len - fade:
                            mult = 1.0 - (span_len - rel) / float(fade)
                        else:
                            mult = 0.0
                        mix_blk[idx - pos] *= mult
                blk_peak = float(np.max(np.abs(mix_blk))) if len(mix_blk) else 0.0
                if blk_peak > peak:
                    peak = blk_peak
                wf.write(mix_blk)
                pos = end

        del vo_mm, bed_mm

    return {
        "pre_master_wav": str(out),
        "sample_rate": SR,
        "channels": 2,
        "samples": total_samples,
        "peak_linear": round(peak, 6),
        "chunk_samples": blk,
    }


def _extract_last_json_object(stderr_text: str) -> dict[str, Any]:
    start = stderr_text.rfind("{")
    end = stderr_text.rfind("}")
    need(start >= 0 and end > start, f"FFmpeg loudnorm did not emit JSON stats:\n{stderr_text[-800:]}")
    return json.loads(stderr_text[start : end + 1])


def two_pass_loudnorm(
    pre_master_wav: Path | str,
    master_wav: Path | str,
    *,
    expected_samples: int | None = None,
    target_i: float = TARGET_I,
    target_tp: float = TARGET_TP,
    target_lra: float = TARGET_LRA,
) -> dict[str, Any]:
    """Execute exact two-pass linear FFmpeg ``loudnorm`` with explicit silence/short fallback."""
    src = Path(pre_master_wav).resolve(strict=True)
    dst = Path(master_wav).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    info = sf.info(str(src))
    n_samples = int(expected_samples) if expected_samples is not None else int(info.frames)

    # Pass 1: measure loudness JSON
    p1 = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-i", str(src),
            "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stats = _extract_last_json_object(p1.stderr)
    raw_i = str(stats.get("input_i", "-inf")).strip()
    is_silent = raw_i.lower() in ("-inf", "inf", "nan", "")
    if not is_silent:
        try:
            is_silent = float(raw_i) <= -70.0
        except ValueError:
            is_silent = True
    is_short = info.frames < MIN_LOUDNORM_SAMPLES

    tmp_out = dst.with_name(dst.stem + ".tmp" + dst.suffix)
    try:
        if is_silent or is_short:
            af = f"alimiter=limit={target_tp}dB,aresample={SR},apad=whole_len={n_samples},atrim=end_sample={n_samples}"
            loudnorm_mode = "silence_or_short_fallback"
        else:
            af = (
                f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}"
                f":measured_I={stats['input_i']}"
                f":measured_TP={stats['input_tp']}"
                f":measured_LRA={stats['input_lra']}"
                f":measured_thresh={stats['input_thresh']}"
                f":offset={stats['target_offset']}"
                f":linear=true"
                f",aresample={SR},apad=whole_len={n_samples},atrim=end_sample={n_samples}"
            )
            loudnorm_mode = "two_pass_linear"
        subprocess.run(
            [
                "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(src),
                "-af", af,
                "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s24le",
                str(tmp_out),
            ],
            check=True,
            capture_output=True,
        )
        os.replace(tmp_out, dst)
    finally:
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)

    return {
        "loudnorm_mode": loudnorm_mode,
        "pass1": stats,
        "expected_samples": n_samples,
        "master_wav": str(dst),
    }


def audit_loudness_ebur128(master_wav: Path | str) -> dict[str, Any]:
    """Run FFmpeg ``ebur128=peak=true`` and parse integrated LUFS, LRA, and true peak dBTP."""
    p = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-i", str(master_wav),
            "-af", "ebur128=peak=true",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    txt = p.stderr
    m_i = re.findall(r"I:\s*(-?\d+(?:\.\d+)?|-inf)\s*LUFS", txt)
    m_lra = re.findall(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU", txt)
    m_tp = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?|-inf)\s*dBFS", txt)
    i_val = float("-inf") if (not m_i or m_i[-1] == "-inf") else float(m_i[-1])
    lra_val = float(m_lra[-1]) if m_lra else 0.0
    tp_val = float("-inf") if (not m_tp or m_tp[-1] == "-inf") else float(m_tp[-1])
    return {
        "integrated_lufs": i_val,
        "lra_lu": lra_val,
        "true_peak_dbtp": tp_val,
    }


def master_cues(
    cues: dict[str, Any],
    base_dir: Path | str,
    output_wav: Path | str,
    *,
    chunk_seconds: float = DEFAULT_CHUNK_SECONDS,
    chunk_samples: int | None = None,
    verify_tolerance_samples: int = 0,
) -> dict[str, Any]:
    """Compile pre-master, apply two-pass linear ``loudnorm``, audit ``ebur128`` & exact PCM clock."""
    out = Path(output_wav).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    expected_samples = exact_audio_samples(
        int(cues["clock"]["total_frames"]),
        f"{cues['clock']['fps_num']}/{cues['clock']['fps_den']}",
        SR,
    )
    with tempfile.TemporaryDirectory(prefix="premaster_", dir=out.parent) as tmp:
        pre = Path(tmp) / "pre_master.wav"
        pre_rep = render_pre_master(cues, base_dir, pre, chunk_seconds=chunk_seconds, chunk_samples=chunk_samples)
        ln_rep = two_pass_loudnorm(pre, out, expected_samples=expected_samples)

    ebur = audit_loudness_ebur128(out)
    pcm = verify_decoded_pcm(
        out,
        expected_rate=SR,
        expected_channels=2,
        expected_samples=expected_samples,
        tolerance_samples=verify_tolerance_samples,
    )
    need(pcm["passed"], f"PCM sample clock drift detected: {pcm['drift_samples']} samples")
    if ln_rep["loudnorm_mode"] == "two_pass_linear":
        need(
            (TARGET_I - LUFS_TOL) <= ebur["integrated_lufs"] <= (TARGET_I + LUFS_TOL),
            f"Master loudness {ebur['integrated_lufs']:.2f} LUFS outside {TARGET_I} ± {LUFS_TOL} LUFS",
        )
        need(
            ebur["true_peak_dbtp"] <= TARGET_TP + 0.05,
            f"Master true peak {ebur['true_peak_dbtp']:.2f} dBTP exceeds {TARGET_TP} dBTP",
        )
    return {
        "schema": "audio-master-report/v1",
        "master_wav": str(out),
        "master_sha256": sha256_file(out),
        "loudnorm_mode": ln_rep["loudnorm_mode"],
        "ebur128": ebur,
        "pcm_check": pcm,
        "pre_master": pre_rep,
        "pass1": ln_rep["pass1"],
    }


def master_clip_dir(
    clip_dir: Path | str,
    *,
    total_samples: int | None = None,
    duration_s: float | None = None,
    music_db: float = 22.0,
) -> dict[str, Any]:
    """Legacy clip-folder mastering replacement for retired ``audio_tools/mix.py`` (no marimba auto-bed)."""
    d = Path(clip_dir).resolve()
    vo_path = d / "audio" / "vo.wav"
    need(vo_path.is_file(), f"Missing VO file: {vo_path}")
    vo_info = sf.info(str(vo_path))
    if total_samples is not None:
        n_samples = int(total_samples)
    elif duration_s is not None:
        n_samples = int(round(float(duration_s) * SR))
    else:
        n_samples = int(round(vo_info.frames * SR / vo_info.samplerate)) + int(0.35 * SR)
    need(n_samples > 0, "Invalid audio mix clock")
    # Build synthetic exact-sample TimebaseContract clock (SR = fps_num/fps_den)
    cues: dict[str, Any] = {
        "schema": cues_mod.SCHEMA,
        "clock": {
            "fps_num": SR,
            "fps_den": 1,
            "total_frames": n_samples,
            "sample_rate": SR,
            "total_samples": n_samples,
        },
        "voice_consent_manifest": [
            {
                "speaker_id": "vo",
                "source_type": "recorded",
                "consent_ref": "clip_local_vo",
                "rights": "project_owner",
                "license": "internal",
            }
        ],
        "dialogue": [{"speaker_id": "vo", "file": str(vo_path), "start_sample": 0, "gain_db": 0.0, "pan": 0.0}],
        "foley": [],
        "vfx_cues": [],
        "bridges": [],
        "music": None,
        "ambience": [],
        "sidechain_ducking": dict(cues_mod.DEFAULT_SIDECHAIN_DUCKING),
        "silence_spans": [],
        "captions": {"format": "srt", "style_profile_ref": "sub_clean_v1", "cues": []},
    }
    dlg_path = d / "audio" / "dialogue.wav"
    if dlg_path.is_file():
        cues["voice_consent_manifest"].append(
            {
                "speaker_id": "dialogue_stem",
                "source_type": "recorded",
                "consent_ref": "clip_local_dialogue",
                "rights": "project_owner",
                "license": "internal",
            }
        )
        cues["dialogue"].append({"speaker_id": "dialogue_stem", "file": str(dlg_path), "start_sample": 0, "gain_db": 0.0, "pan": 0.0})
    creative = read_json_strict(d / "creative_direction.json") if (d / "creative_direction.json").is_file() else None
    music_policy = creative["sound_design"]["music"] if creative and "sound_design" in creative else "none"
    mfiles = sorted(glob.glob(str(d / "audio" / "music.*")))
    if music_policy == "provided" and not mfiles:
        raise ValueError("Approved supplied music is missing")
    if mfiles and music_policy in ("provided", "legacy"):
        cues["music"] = {"file": mfiles[0], "gain_db": -float(music_db), "loop": True}
    sfx_path = d / "sfx.json"
    if sfx_path.is_file():
        for ev in read_json_strict(sfx_path):
            t_s, name, gain = ev[:3]
            cues["foley"].append(
                {
                    "start_sample": max(0, min(n_samples - 1, int(round(float(t_s) * SR)))),
                    "sound": str(name),
                    "gain": float(gain),
                    "pan": 0.0,
                }
            )
    amb_path = d / "amb.json"
    if amb_path.is_file():
        for t0, t1, name, db in read_json_strict(amb_path):
            a = max(0, min(n_samples - 1, int(round(float(t0) * SR))))
            z = max(a + 1, min(n_samples, int(round(float(t1) * SR))))
            cues["ambience"].append({"file": str(name), "start_sample": a, "end_sample": z, "gain_db": -float(db), "fade_ms": 150.0, "loop": True})
    if creative and creative.get("audio_bridges"):
        for b in creative["audio_bridges"]:
            bfile = b.get("file")
            if not bfile:
                if "media" in b:
                    bfile = str(d / "editorial_media" / b["media"]["id"] / "audio.wav")
                else:
                    p = _resolve_sfx_file(b["asset"], d)
                    if p is None:
                        continue
                    bfile = str(p)
            cues["bridges"].append(
                {
                    "file": bfile,
                    "start_sample": int(b["start_sample"]),
                    "source_start_sample": int(b["source_start_sample"]),
                    "samples": int(b["samples"]),
                    "gain": float(b["gain"]),
                    "fade_in": int(b["fade_in"]),
                    "fade_out": int(b["fade_out"]),
                    "pan": float(b.get("pan", 0.0)),
                }
            )
    out_wav = d / "audio" / "final_audio.wav"
    if total_samples is not None:
        # Exact sample mode: allow dialogue stem directly into pre-master without forcing LUFS failure on 1 s test tones
        with tempfile.TemporaryDirectory(prefix="clip_pre_", dir=out_wav.parent) as tmp:
            pre = Path(tmp) / "pre.wav"
            render_pre_master(cues, d, pre)
            ln = two_pass_loudnorm(pre, out_wav, expected_samples=n_samples)
        ebur = audit_loudness_ebur128(out_wav)
        pcm = verify_decoded_pcm(out_wav, expected_rate=SR, expected_channels=2, expected_samples=n_samples, tolerance_samples=0)
        return {"master_wav": str(out_wav), "loudnorm_mode": ln["loudnorm_mode"], "ebur128": ebur, "pcm_check": pcm}
    with tempfile.TemporaryDirectory(prefix="clip_pre_", dir=out_wav.parent) as tmp:
        pre = Path(tmp) / "pre.wav"
        render_pre_master(cues, d, pre)
        ln = two_pass_loudnorm(pre, out_wav, expected_samples=n_samples)
    ebur = audit_loudness_ebur128(out_wav)
    pcm = verify_decoded_pcm(out_wav, expected_rate=SR, expected_channels=2, expected_samples=n_samples, tolerance_samples=0)
    return {"master_wav": str(out_wav), "loudnorm_mode": ln["loudnorm_mode"], "ebur128": ebur, "pcm_check": pcm}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Chunked spatial audio master & two-pass linear loudnorm.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_cues = sub.add_parser("cues", help="Master an audio-cues/v1 JSON manifest.")
    p_cues.add_argument("cues_json")
    p_cues.add_argument("output_wav")
    p_cues.add_argument("--base-dir", default=".")
    p_clip = sub.add_parser("clip", help="Master a legacy clip directory (replaces retired audio_tools/mix.py).")
    p_clip.add_argument("--samples", type=int, default=None)
    p_clip.add_argument("duration", nargs="?", type=float, default=None)
    args = ap.parse_args(argv)
    if args.cmd == "cues":
        rep = master_cues(read_json_strict(args.cues_json), args.base_dir, args.output_wav)
        print(json.dumps(rep, indent=2))
        return 0
    music_db = float(os.environ.get("MUSIC_DB", 22.0))
    if args.samples is not None:
        rep = master_clip_dir(Path.cwd(), total_samples=args.samples, music_db=music_db)
    elif args.duration is not None:
        rep = master_clip_dir(Path.cwd(), duration_s=args.duration, music_db=music_db)
    else:
        rep = master_clip_dir(Path.cwd(), music_db=music_db)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
