"""Explicit expressive voice direction on isolated, authorized speech stems.
DSP changes pitch, dynamics and spectral balance; emotion is an authored choice.
"""
from pathlib import Path
import math, subprocess, tempfile
import numpy as np
import soundfile as sf
from reference_engine.common import digest

PRESETS={
    'neutral':(0.,0.,0.), 'joyful':(2.,2.,2.), 'sad':(-2.,-3.,-3.),
    'angry':(1.,3.,3.), 'fearful':(3.,-1.,1.), 'calm':(-1.,-2.,-2.),
    'urgent':(1.5,2.5,2.), 'tender':(-1.,-2.,-1.)
}

# P12 expressive vocal acting registers: DSP chains (FFmpeg filter strings) + provider-native mappings
VOCAL_REGISTERS = {
    'deadpan': {
        'dsp_filters': ('acompressor=threshold=-20dB:ratio=3:attack=10:release=140', 'treble=g=-1.5:f=3200'),
        'elevenlabs': {'stability': 0.85, 'style': 0.05},
        'edge_ssml': {'rate': '-2%', 'pitch': '-2Hz'},
    },
    'manic': {
        'dsp_filters': ('rubberband=tempo=1:pitch=1.059463:formant=preserved', 'treble=g=2.5:f=3000', 'acompressor=threshold=-22dB:ratio=4:attack=5:release=90'),
        'elevenlabs': {'stability': 0.22, 'style': 0.82},
        'edge_ssml': {'rate': '+14%', 'pitch': '+10Hz'},
    },
    'theatrical_villain': {
        'dsp_filters': ('rubberband=tempo=1:pitch=0.943874:formant=preserved', 'equalizer=f=180:width_type=o:width=1.2:g=3.0', 'aecho=0.8:0.6:35:0.18'),
        'elevenlabs': {'stability': 0.42, 'style': 0.72},
        'edge_ssml': {'rate': '-8%', 'pitch': '-10Hz'},
    },
    'raspy_defensive': {
        'dsp_filters': ('highpass=f=180', 'equalizer=f=1850:width_type=o:width=1.0:g=3.0', 'acompressor=threshold=-18dB:ratio=3.5:attack=6:release=100'),
        'elevenlabs': {'stability': 0.35, 'style': 0.58},
        'edge_ssml': {'rate': '+6%', 'pitch': '+3Hz'},
    },
    'whisper': {
        'dsp_filters': ('highpass=f=240', 'acompressor=threshold=-28dB:ratio=5:attack=4:release=80', 'treble=g=4.0:f=5000', 'volume=-3.5dB'),
        'elevenlabs': {'stability': 0.62, 'style': 0.35},
        'edge_ssml': {'rate': '-10%', 'pitch': '-4Hz'},
    },
    'unhinged_shout': {
        'dsp_filters': ('equalizer=f=2400:width_type=o:width=1.2:g=4.0', 'volume=3.5dB', 'alimiter=limit=0.89:attack=2:release=40', 'aecho=0.8:0.5:22:0.14'),
        'elevenlabs': {'stability': 0.18, 'style': 0.92},
        'edge_ssml': {'rate': '+16%', 'pitch': '+14Hz'},
    },
    'polite_menace': {
        'dsp_filters': ('acompressor=threshold=-22dB:ratio=3:attack=8:release=130', 'equalizer=f=320:width_type=o:width=1.0:g=2.0', 'treble=g=1.5:f=4200'),
        'elevenlabs': {'stability': 0.75, 'style': 0.40},
        'edge_ssml': {'rate': '-6%', 'pitch': '-5Hz'},
    },
    'exhausted_foil': {
        'dsp_filters': ('rubberband=tempo=1:pitch=0.971532:formant=preserved', 'treble=g=-2.5:f=3000', 'volume=-1.5dB'),
        'elevenlabs': {'stability': 0.68, 'style': 0.25},
        'edge_ssml': {'rate': '-10%', 'pitch': '-6Hz'},
    },
    'sarcastic': {
        'dsp_filters': ('equalizer=f=1200:width_type=o:width=1.0:g=2.0', 'treble=g=1.5:f=3600', 'acompressor=threshold=-20dB:ratio=2.5:attack=10:release=120'),
        'elevenlabs': {'stability': 0.48, 'style': 0.62},
        'edge_ssml': {'rate': '-4%', 'pitch': '+2Hz'},
    },
}


def provider_params(vocal_register, provider='elevenlabs'):
    """Return provider-native synthesis parameters for an expressive vocal acting register."""
    if vocal_register not in VOCAL_REGISTERS:
        raise ValueError(f'Unknown vocal_register {vocal_register!r}; expected one of {tuple(VOCAL_REGISTERS)}')
    reg = VOCAL_REGISTERS[vocal_register]
    if provider == 'elevenlabs':
        return dict(reg['elevenlabs'])
    if provider == 'edge':
        return dict(reg['edge_ssml'])
    return {}


def style(emotion,intensity):
    if emotion not in PRESETS or type(intensity) not in (int,float) or not math.isfinite(intensity) or not 0<=intensity<=1:raise ValueError('Invalid expressive voice style')
    pitch,gain,treble=(x*intensity for x in PRESETS[emotion]);return {'emotion':emotion,'intensity':intensity,'semitones':pitch,'gain_db':gain,'treble_db':treble}


def _ffmpeg_filter_chunk(x, rate, filters):
    with tempfile.TemporaryDirectory() as d:
        a = Path(d) / "in.wav"
        b = Path(d) / "out.wav"
        sf.write(a, x, rate, subtype="FLOAT")
        proc = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-i", str(a), "-af", ",".join(filters), "-ar", str(rate), "-ac", "1", "-c:a", "pcm_f32le", str(b)],
            capture_output=True,
        )
        if proc.returncode:
            raise ValueError("Expressive audio requires working FFmpeg filters including rubberband when pitch changes: " + proc.stderr.decode(errors="replace")[-400:])
        y, sr = sf.read(b, dtype="float32")
    if sr != rate or not np.isfinite(y).all() or abs(len(y) - len(x)) > max(1, round(0.08 * rate)):
        raise ValueError("Expressive processing exceeded clock drift tolerance")
    return y


def transform(x, rate, spec, *, chunk_seconds=60.0):
    """Apply explicit prosody settings without changing the production sample clock (chunked, no 600 s cap)."""
    if not isinstance(spec, dict) or set(spec) - {"emotion", "intensity", "vocal_register"}:
        raise ValueError("Invalid expressive stem specification")
    cfg = style(spec["emotion"], spec.get("intensity", 1.0))
    vocal_reg = spec.get("vocal_register")
    if vocal_reg is not None:
        if vocal_reg not in VOCAL_REGISTERS:
            raise ValueError(f"Unknown vocal_register {vocal_reg!r}")
        cfg["vocal_register"] = vocal_reg
    x = np.asarray(x, dtype=np.float32)
    if x.ndim != 1 or len(x) == 0 or not np.isfinite(x).all() or type(rate) is not int or not 8000 <= rate <= 96000:
        raise ValueError("Invalid expressive audio")
    if vocal_reg is None and not any(cfg[k] for k in ("semitones", "gain_db", "treble_db")):
        return x.copy(), cfg
    ratio = 2 ** (cfg["semitones"] / 12)
    filters = []
    if cfg["semitones"]:
        filters.append(f"rubberband=tempo=1:pitch={ratio:.10f}:formant=preserved")
    if cfg["treble_db"]:
        filters.append(f"treble=g={cfg['treble_db']:.6f}:f=2800")
    if cfg["gain_db"]:
        filters.append(f"volume={cfg['gain_db']:.6f}dB")
    if vocal_reg is not None:
        filters.extend(VOCAL_REGISTERS[vocal_reg]["dsp_filters"])

    max_chunk = max(rate, int(round(chunk_seconds * rate)))
    if len(x) <= max_chunk:
        y = _ffmpeg_filter_chunk(x, rate, filters)
        cfg["filter_samples"] = len(y)
        cfg["source_samples"] = len(x)
        cfg["clock_adjustment_samples"] = len(x) - len(y)
        y = np.pad(y, (0, max(0, len(x) - len(y))))[: len(x)]
    else:
        # Chunked overlap-add crossfade for arbitrarily long stems
        xfade = max(256, min(round(0.25 * rate), max_chunk // 8))
        out = np.zeros(len(x), dtype=np.float32)
        pos = 0
        while pos < len(x):
            end = min(len(x), pos + max_chunk)
            lo = max(0, pos - xfade)
            seg = _ffmpeg_filter_chunk(x[lo:end], rate, filters)
            need_len = end - lo
            seg = np.pad(seg, (0, max(0, need_len - len(seg))))[:need_len]
            if pos == 0:
                out[:end] = seg
            else:
                fade_w = np.linspace(0.0, 1.0, pos - lo, dtype=np.float32)
                out[lo:pos] = out[lo:pos] * (1.0 - fade_w) + seg[: pos - lo] * fade_w
                out[pos:end] = seg[pos - lo :]
            pos = end
        y = out
        cfg["filter_samples"] = len(y)
        cfg["source_samples"] = len(x)
        cfg["clock_adjustment_samples"] = 0
        cfg["chunk_seconds"] = chunk_seconds
    peak = float(np.max(abs(y)))
    factor = min(1.0, 0.98 / max(peak, 1e-9))
    cfg["peak_gain_applied"] = factor
    return (y * factor).astype(np.float32), cfg


def file(source, output, spec):
    source = Path(source).resolve()
    output = Path(output).resolve()
    if output == source or output.exists() or output.suffix.lower() != ".wav":
        raise ValueError("Choose unused WAV output")
    signature = digest(source)
    with sf.SoundFile(source) as f:
        if f.channels != 1 or f.frames <= 0:
            raise ValueError("Supply isolated mono speech stem")
        x = f.read(dtype="float32")
        rate = f.samplerate
    y, report = transform(x, rate, spec)
    if digest(source) != signature:
        raise ValueError("Speech source changed during processing")
    output.parent.mkdir(parents=True, exist_ok=True)
    sf.write(output, y, rate, subtype="PCM_24")
    return {
        "schema": "expressive-stem/v1",
        "source_sha256": signature,
        "audio_sha256": digest(output),
        "sample_rate": rate,
        "samples": len(y),
        "style": report,
        "requires_review": True,
        "limits": "Authored prosody DSP, not neural emotion recognition or guaranteed expressive acting; listen and recheck alignment.",
    }


def synthesize(spec, output):
    """Generate an explicitly directed speech stem, then apply bounded prosody.

    Existing neural providers are opt-in; local eSpeak provides an optional
    offline baseline, not natural neural acting. Alignment must follow synthesis.
    """
    from . import make_voice
    import shutil

    allowed = {"text", "provider", "voice", "emotion", "intensity", "vocal_register", "speed", "allow_external", "lang", "idempotency_key", "spend_cap", "consent_ref"}
    if not isinstance(spec, dict) or set(spec) - allowed:
        raise ValueError("Invalid speech recipe")
    vocal_reg = spec.get("vocal_register")
    if vocal_reg is not None and vocal_reg not in VOCAL_REGISTERS:
        raise ValueError(f"Unknown vocal_register {vocal_reg!r}")
    text = spec["text"]
    provider = spec.get("provider", "espeak")
    cfg = style(spec["emotion"], spec.get("intensity", 1.0))
    speed = spec.get("speed", 1.0)
    if not isinstance(text, str) or not 0 < len(text.strip()) <= 3000 or type(speed) not in (int, float) or not 0.7 <= speed <= 1.2 or type(spec.get("allow_external", False)) is not bool:
        raise ValueError("Invalid speech text, speed or authorization")
    voice = spec.get("voice", "en-us" if provider == "espeak" else make_voice.DEFAULT_VOICE.get(provider, ""))
    if not isinstance(voice, str) or not voice or len(voice) > 120 or not all(c.isalnum() or c in "_-+" for c in voice):
        raise ValueError("Invalid voice identifier")
    output = Path(output).resolve()
    if output.exists() or output.suffix.lower() != ".wav":
        raise ValueError("Choose unused WAV output")
    if provider in ("edge", "elevenlabs") and not spec.get("allow_external", False):
        raise ValueError("External speech synthesis requires explicit authorization")
    if provider == "kokoro" and not make_voice.kokoro_ready():
        raise ValueError("Install local Kokoro weights before expressive synthesis; no implicit downloads")
    with tempfile.TemporaryDirectory() as d:
        if provider == "espeak":
            espeak_bin = shutil.which("espeak-ng") or shutil.which("espeak")
            if not espeak_bin:
                raise ValueError("Install eSpeak or select a configured neural provider")
            raw = Path(d) / "speech.wav"
            subprocess.run([espeak_bin, "-v", voice, "-s", str(round(175 * speed)), "-w", str(raw), "--stdin"], input=text.encode(), check=True, capture_output=True)
        elif provider == "kokoro":
            raw = make_voice.kokoro(text, voice, speed, d, lang=spec.get("lang"))
        elif provider == "elevenlabs":
            raw = make_voice.elevenlabs(
                text,
                voice,
                speed,
                d,
                lang=spec.get("lang"),
                vocal_register=vocal_reg,
                idempotency_key=spec.get("idempotency_key"),
                spend_cap=spec.get("spend_cap"),
                consent_ref=spec.get("consent_ref"),
                allow_external=spec.get("allow_external", False),
            )
        elif provider == "edge":
            raw = make_voice.edge(text, voice, speed, d, lang=spec.get("lang"), vocal_register=vocal_reg, allow_external=spec.get("allow_external", False))
        else:
            raise ValueError("Unknown expressive synthesis provider")
        decoded = Path(d) / "decoded.wav"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(raw), "-ar", "48000", "-ac", "1", "-c:a", "pcm_f32le", str(decoded)], check=True, capture_output=True)
        x, rate = sf.read(decoded, dtype="float32")
        t_spec = {"emotion": cfg["emotion"], "intensity": cfg["intensity"]}
        if vocal_reg is not None:
            t_spec["vocal_register"] = vocal_reg
        y, applied = transform(x, rate, t_spec)
    output.parent.mkdir(parents=True, exist_ok=True)
    sf.write(output, y, rate, subtype="PCM_24")
    import hashlib

    return {
        "schema": "expressive-synthesis/v1",
        "text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "provider": provider,
        "voice": voice,
        "speed": speed,
        "sample_rate": rate,
        "samples": len(y),
        "audio_sha256": digest(output),
        "style": applied,
        "requires_review": True,
        "alignment_required": True,
        "limits": "Provider speech with explicit authored DSP prosody; not native emotional neural conditioning. No silent provider fallback.",
    }
