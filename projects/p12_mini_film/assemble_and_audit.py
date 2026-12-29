#!/usr/bin/env python3
"""Assemble P12.4 mini-film BT.709 MP4 + 48 kHz mastered audio (-14 LUFS) and run full verification."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from audio_tools import master
from production_engine import time_contracts
from production_engine.verify import audit, smart_verify, still_preflight
from studio_core.io import sha256_file, write_json_atomic


def synth_audio_stems(out_dir: Path) -> tuple[Path, Path]:
    rate = 48000
    n = rate * 6  # 144 frames at 24/1 fps = 6.0 s = 288,000 samples
    t = np.arange(n, dtype=np.float64) / float(rate)

    rng = np.random.default_rng(42)
    # Soft warm low room tone (filtered noise + faint 60 Hz lamp hum after click)
    noise = rng.normal(0.0, 0.015, n)
    kernel = np.ones(64) / 64.0
    room_l = np.convolve(noise, kernel, mode="same")
    room_r = np.convolve(rng.normal(0.0, 0.015, n), kernel, mode="same")
    # Gentle warm filament hum starting at frame 18 (0.75 s)
    hum_env = np.clip((t - 0.75) / 0.15, 0.0, 1.0)
    hum = 0.008 * hum_env * (np.sin(2 * np.pi * 60.0 * t) + 0.35 * np.sin(2 * np.pi * 120.0 * t))
    amb = np.column_stack([room_l + hum, room_r + hum]).astype(np.float32)
    amb_path = out_dir / "stem_room_tone.wav"
    sf.write(str(amb_path), amb, rate, subtype="FLOAT")

    # Crisp brass toggle click transient at 0.75 s (frame 18)
    click = np.zeros(n, dtype=np.float64)
    c_start = int(0.75 * rate)
    c_len = int(0.035 * rate)
    tc = np.arange(c_len, dtype=np.float64) / float(rate)
    burst = 0.65 * np.exp(-tc * 220.0) * (
        np.sin(2 * np.pi * 1850.0 * tc) + 0.6 * np.sin(2 * np.pi * 3420.0 * tc)
    )
    click[c_start : c_start + c_len] = burst
    # Secondary detent click 45 ms later
    c2 = c_start + int(0.045 * rate)
    click[c2 : c2 + c_len] += 0.35 * burst
    click_st = np.column_stack([click * 0.92, click * 1.0]).astype(np.float32)
    click_path = out_dir / "stem_lamp_click.wav"
    sf.write(str(click_path), click_st, rate, subtype="FLOAT")
    return amb_path, click_path


def main() -> None:
    frames_dir = HERE / "frames"
    work_dir = HERE / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    amb_path, click_path = synth_audio_stems(work_dir)

    audio_wav = HERE / "audio_master.wav"
    cues = {
        "schema": "audio-cues/v1",
        "clock": {
            "fps_num": 24,
            "fps_den": 1,
            "total_frames": 144,
            "total_samples": 288000,
        },
        "ambience": [
            {
                "file": amb_path.name,
                "start_sample": 0,
                "end_sample": 288000,
                "gain_db": 0.0,
                "fade_ms": 20.0,
            }
        ],
        "foley": [
            {
                "file": click_path.name,
                "gain": 1.0,
                "pan": 0.0,
                "start_sample": 0,
            }
        ],
    }
    m_res = master.master_cues(cues, work_dir, audio_wav, verify_tolerance_samples=0)
    pcm_res = time_contracts.verify_decoded_pcm(audio_wav, 48000, 2, expected_samples=288000, tolerance_samples=0)
    measured_lufs = float(m_res["ebur128"]["integrated_lufs"])

    # Encode 144 PNG frames (frame_0001..0144) + audio_master.wav -> BT.709 H.264 MP4
    import subprocess

    mp4_path = HERE / "p12_mini_film.mp4"
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-framerate", "24",
        "-start_number", "1",
        "-i", str(frames_dir / "frame_%04d.png"),
        "-i", str(audio_wav),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-shortest",
        str(mp4_path),
    ]
    subprocess.run(cmd, check=True)
    v_rep = audit.video_report(mp4_path)
    flags = audit.visual_flags_for_video(
        mp4_path,
        [
            {"shot_id": "sh010", "start_frame": 0, "end_frame": 72},
            {"shot_id": "sh020", "start_frame": 72, "end_frame": 144},
        ],
        24,
        HERE / "visual_flags.json",
        expected_sha256=v_rep["sha256"],
    )

    cut_sheet = HERE / "cut_boundary_sh010_sh020.jpg"
    still_preflight.render_cut_boundary_sheet(
        [
            {
                "cut_id": "sh010_to_sh020",
                "frame_a": 71,
                "frame_b": 72,
                "image_a": str(frames_dir / "frame_0072.png"),
                "image_b": str(frames_dir / "frame_0073.png"),
                "transition": "cut",
                "state_delta_status": "lit_warm",
            }
        ],
        cut_sheet,
        fps="24/1",
    )

    import shutil
    from production_engine.verify import refinement_loop

    stale_pkt = work_dir / "verify" / "packet_p12_mini_film"
    if stale_pkt.exists():
        shutil.rmtree(stale_pkt)

    pkt = smart_verify.build_critique_packet(
        work_dir,
        "p12_mini_film",
        stage="final_release",
        tier="hero",
        objective_spec={
            "project_id": "p12_mini_film",
            "aspect_ratio": "16:9",
            "resolution": [1280, 720],
            "fps_rational": "24/1",
            "frames": 144,
            "measured_lufs": measured_lufs,
            "pcm_drift_samples": int(pcm_res.get("drift_samples", 0)),
        },
        media_files={
            "renders/key_0001_twilight.png": frames_dir / "frame_0001.png",
            "renders/key_0019_lamp_on.png": frames_dir / "frame_0019.png",
            "renders/key_0072_sh010_end.png": frames_dir / "frame_0072.png",
            "renders/key_0073_sh020_start.png": frames_dir / "frame_0073.png",
            "renders/key_0144_end.png": frames_dir / "frame_0144.png",
            "cut_boundary_sheets/sh010_sh020.jpg": cut_sheet,
            "audio_clips/audio_master.wav": audio_wav,
        },
    )
    beat_timing_path = refinement_loop.export_beat_timing_report(
        HERE,
        shots=[
            {"shot_id": "sh010", "start_frame": 0, "end_frame": 72, "beat_function": "establish_lamp_click", "duration_s": 3.0},
            {"shot_id": "sh020", "start_frame": 72, "end_frame": 144, "beat_function": "warm_settle_closeup", "duration_s": 3.0},
        ],
        fps_rational="24/1",
        cut_offsets_frames=(0,),
        visual_refresh_median_s=3.0,
        lufs=measured_lufs,
        sfx_per_min=10.0,
    )
    summary = {
        "mp4_path": str(mp4_path),
        "playable_sha256": sha256_file(mp4_path),
        "video_report": v_rep,
        "audio_master": {
            "measured_lufs": measured_lufs,
            "true_peak_dbtp": float(m_res["ebur128"]["true_peak_dbtp"]),
            "loudnorm_mode": m_res["loudnorm_mode"],
            "pcm_passed": bool(pcm_res["passed"]),
            "pcm_drift_samples": int(pcm_res.get("drift_samples", 0)),
        },
        "visual_flags_count": len(flags),
        "critique_packet_dir": pkt["packet_dir"],
        "beat_timing_report": str(beat_timing_path),
    }
    write_json_atomic(HERE / "assembly_report.json", summary, sort_keys=True)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
