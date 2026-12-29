"""Model-specific mono waveform separation with streaming overlap-add and explicit sample clock (no 300 s cap)."""
from pathlib import Path
import math
import tempfile
import numpy as np
import cv2
import soundfile as sf
from scipy.optimize import linear_sum_assignment
from scipy.signal import resample_poly
from reference_engine.common import digest, write


def _match_order(previous, y, hop):
    if previous is None:
        return y
    a = previous[:, hop:]
    b = y[:, :hop]
    den = np.linalg.norm(a, axis=1)[:, None] * np.linalg.norm(b, axis=1)[None, :]
    scores = a @ b.T / np.maximum(den, 1e-8)
    if np.any(den.max(axis=1) < 1e-8) or np.any(den.max(axis=0) < 1e-8):
        return y
    rows, cols = linear_sum_assignment(-scores)
    return y[cols[np.argsort(rows)]]


def separate(x, model, window, sources=2):
    """Callable receives a float32 (1,1,T) waveform and returns (1,S,T) or (S,T)."""
    x = np.asarray(x, np.float32)
    if (
        x.ndim != 1
        or not len(x)
        or not np.isfinite(x).all()
        or type(window) is not int
        or not 1024 <= window <= 262144
        or window % 2
        or type(sources) is not int
        or not 2 <= sources <= 8
    ):
        raise ValueError("Invalid separation clock or source count")
    hop = window // 2
    pad = np.pad(x, (hop, window))
    out = np.zeros((sources, len(pad)), np.float32)
    norm = np.zeros(len(pad), np.float32)
    w = np.hanning(window + 2)[1:-1].astype(np.float32)
    previous = None
    for i in range(0, len(pad) - window + 1, hop):
        y = np.asarray(model(pad[i : i + window][None, None, :]), np.float32)
        if y.shape == (1, sources, window):
            y = y[0]
        if y.shape != (sources, window) or not np.isfinite(y).all():
            raise ValueError("Model must return finite source waveforms matching window")
        y = _match_order(previous, y, hop)
        out[:, i : i + window] += y * w
        norm[i : i + window] += w
        previous = y
    result = out[:, hop : hop + len(x)] / np.maximum(norm[hop : hop + len(x)], 1e-8)
    if not np.isfinite(result).all():
        raise ValueError("Nonfinite separated audio")
    return result


def infer(audio, model, output, rate=16000, window=32000, sources=2):
    """Stream-separate arbitrarily long mono/stereo audio using disk-backed overlap-add buffers."""
    if type(rate) is not int or not 8000 <= rate <= 48000:
        raise ValueError("Invalid model sample rate")
    if type(window) is not int or not 1024 <= window <= 262144 or window % 2 or type(sources) is not int or not 2 <= sources <= 8:
        raise ValueError("Invalid separation clock or source count")
    out = Path(output)
    if out.exists():
        raise ValueError("Choose unused separation directory")

    net = cv2.dnn.readNetFromONNX(str(model))

    def predict(a):
        net.setInput(a)
        return net.forward()

    hop = window // 2
    hann = np.hanning(window + 2)[1:-1].astype(np.float32)
    with sf.SoundFile(audio) as f:
        old = f.samplerate
        g = math.gcd(old, rate)
        up, down = rate // g, old // g
        out.mkdir(parents=True)
        with tempfile.TemporaryDirectory(prefix="neural_sep_", dir=out) as tmp:
            # First accumulate into disk-backed memmaps with overlap-add streaming
            raw_path = Path(tmp) / "resampled.f32"
            total_in = 0
            # Estimate output sample count cleanly by streaming resample blocks
            chunks = []
            read_n = max(old * 10, window * 4)
            with open(raw_path, "wb") as rf:
                while True:
                    blk = f.read(frames=read_n, dtype="float32", always_2d=True)
                    if len(blk) == 0:
                        break
                    mono = blk.mean(axis=1)
                    if not np.isfinite(mono).all():
                        raise ValueError("Nonfinite input audio")
                    xr = resample_poly(mono, up, down).astype(np.float32) if old != rate else mono
                    rf.write(xr.tobytes())
                    total_in += len(xr)
            if total_in == 0:
                raise ValueError("Empty input audio")
            in_mm = np.memmap(raw_path, dtype=np.float32, mode="r", shape=(total_in,))
            pad_len = total_in + hop + window
            out_mm = np.memmap(Path(tmp) / "sep.f32", dtype=np.float32, mode="w+", shape=(sources, pad_len))
            norm_mm = np.memmap(Path(tmp) / "norm.f32", dtype=np.float32, mode="w+", shape=(pad_len,))
            previous = None
            for i in range(0, pad_len - window + 1, hop):
                win_buf = np.zeros(window, dtype=np.float32)
                src_a = i - hop
                src_b = src_a + window
                lo = max(0, src_a)
                hi = min(total_in, src_b)
                if lo < hi:
                    win_buf[lo - src_a : hi - src_a] = in_mm[lo:hi]
                y = np.asarray(predict(win_buf[None, None, :]), np.float32)
                if y.shape == (1, sources, window):
                    y = y[0]
                if y.shape != (sources, window) or not np.isfinite(y).all():
                    raise ValueError("Model must return finite source waveforms matching window")
                y = _match_order(previous, y, hop)
                out_mm[:, i : i + window] += y * hann
                norm_mm[i : i + window] += hann
                previous = y
            out_mm.flush()
            norm_mm.flush()
            del in_mm

            peak = 0.0
            step = max(rate * 10, 65536)
            for pos in range(0, total_in, step):
                end = min(total_in, pos + step)
                den = np.maximum(norm_mm[hop + pos : hop + end], 1e-8)
                seg = out_mm[:, hop + pos : hop + end] / den[None, :]
                if not np.isfinite(seg).all():
                    raise ValueError("Nonfinite separated audio")
                bp = float(np.max(np.abs(seg)))
                if bp > peak:
                    peak = bp
            gain = min(1.0, 0.99 / max(peak, 1e-9))
            files = []
            for s_idx in range(sources):
                p = out / f"source_{s_idx + 1}.wav"
                with sf.SoundFile(str(p), mode="w", samplerate=rate, channels=1, subtype="PCM_24", format="WAV") as wf:
                    for pos in range(0, total_in, step):
                        end = min(total_in, pos + step)
                        den = np.maximum(norm_mm[hop + pos : hop + end], 1e-8)
                        wf.write((out_mm[s_idx, hop + pos : hop + end] / den) * gain)
                files.append({"file": p.name, "sha256": digest(p)})
            del out_mm, norm_mm

    result = {
        "schema": "neural-separation/v1",
        "input_sha256": digest(audio),
        "model_sha256": digest(model),
        "sample_rate": rate,
        "samples": total_in,
        "gain": gain,
        "sources": files,
        "requires_review": True,
        "limits": "External model-specific waveform contract. Source order across silence and ambiguous overlaps is uncertain; listen before use.",
    }
    write(out / "report.json", result)
    return result
