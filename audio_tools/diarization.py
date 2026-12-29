"""Streaming unsupervised speaker-turn candidates from active mono audio windows (no 600 s cap)."""
import math
import numpy as np
from scipy.cluster.hierarchy import linkage, fcluster
from scipy.signal import resample_poly
from .spatial import features
from reference_engine.common import digest

MAX_LINKAGE_WINDOWS = 2000


def _cluster_samples(samples, times, speakers):
    if len(samples) < speakers:
        raise ValueError("Insufficient active windows")
    a = np.array(samples)
    a = (a - a.mean(axis=0)) / np.maximum(a.std(axis=0), 0.1)
    if speakers == 1:
        labels = np.ones(len(a), int)
        centers = {1: a.mean(axis=0)}
    elif len(a) <= MAX_LINKAGE_WINDOWS:
        labels = fcluster(linkage(a, method="ward"), speakers, criterion="maxclust")
        if len(set(labels)) != speakers:
            raise ValueError("Requested speaker clusters not distinguishable")
        centers = {int(k): a[labels == k].mean(axis=0) for k in set(labels)}
    else:
        # Subsample evenly spaced representative windows for bounded-memory Ward linkage, then assign all.
        idx = np.linspace(0, len(a) - 1, MAX_LINKAGE_WINDOWS, dtype=int)
        sub_labels = fcluster(linkage(a[idx], method="ward"), speakers, criterion="maxclust")
        if len(set(sub_labels)) != speakers:
            raise ValueError("Requested speaker clusters not distinguishable")
        centers = {int(k): a[idx[sub_labels == k]].mean(axis=0) for k in set(sub_labels)}
        keys = sorted(centers)
        cmat = np.stack([centers[k] for k in keys])
        dists = np.linalg.norm(a[:, None, :] - cmat[None, :, :], axis=2)
        labels = np.array([keys[j] for j in np.argmin(dists, axis=1)], int)
    mapping = {}
    out = []
    for i, (l, (start, end)) in enumerate(zip(labels, times)):
        li = int(l)
        if li not in mapping:
            mapping[li] = f"speaker_{len(mapping) + 1}"
        distances = sorted(float(np.linalg.norm(a[i] - v)) for v in centers.values())
        margin = None if len(distances) == 1 else distances[1] - distances[0]
        out.append({"start": start, "end": end, "candidate": mapping[li], "cluster_margin": margin})
    return {
        "schema": "speaker-window-candidates/v1",
        "windows": out,
        "requested_speakers": speakers,
        "requires_review": True,
        "limits": "Unsupervised acoustic clustering of possibly overlapping windows, not validated identity, overlap separation or exact turn boundaries.",
    }


def diarize(x, rate, speakers, window=1.0, hop=0.5, energy_floor=0.01):
    x = np.asarray(x, float)
    if (
        x.ndim != 1
        or not np.isfinite(x).all()
        or not 8000 <= rate <= 192000
        or type(speakers) is not int
        or not 1 <= speakers <= 8
        or not 0.5 <= window <= 3
        or not 0.1 <= hop <= window
        or not 0 < energy_floor < 1
    ):
        raise ValueError("Invalid diarization input")
    g = math.gcd(rate, 16000)
    x = resample_poly(x, 16000 // g, rate // g)
    rate = 16000
    n = round(window * rate)
    step = round(hop * rate)
    peak = np.max(abs(x)) if len(x) else 0
    if peak <= 1e-9:
        raise ValueError("Silent audio")
    samples = []
    times = []
    for i in range(0, len(x) - n + 1, step):
        q = x[i : i + n]
        if np.sqrt(np.mean(q * q)) < peak * energy_floor:
            continue
        try:
            f = features(q, rate)
        except ValueError:
            continue
        samples.append(f)
        times.append((i / rate, (i + n) / rate))
    return _cluster_samples(samples, times, speakers)


def file(path, speakers, window=1.0, hop=0.5, energy_floor=0.01, chunk_seconds=60.0):
    """Stream-read audio in bounded chunks (supports > 600 s files)."""
    import soundfile as sf

    if (
        type(speakers) is not int
        or not 1 <= speakers <= 8
        or not 0.5 <= window <= 3
        or not 0.1 <= hop <= window
        or not 0 < energy_floor < 1
    ):
        raise ValueError("Invalid diarization input")
    target_rate = 16000
    win_n = round(window * target_rate)
    step_n = round(hop * target_rate)
    # First streaming pass: find global peak amplitude
    peak = 0.0
    with sf.SoundFile(path) as f:
        rate = f.samplerate
        if not 8000 <= rate <= 192000:
            raise ValueError("Invalid diarization sample rate")
        read_chunk = max(rate, int(round(chunk_seconds * rate)))
        while True:
            blk = f.read(frames=read_chunk, dtype="float64", always_2d=True)
            if len(blk) == 0:
                break
            mono = blk.mean(axis=1)
            if not np.isfinite(mono).all():
                raise ValueError("Nonfinite audio sample")
            bp = float(np.max(np.abs(mono)))
            if bp > peak:
                peak = bp
    if peak <= 1e-9:
        raise ValueError("Silent audio")

    # Second streaming pass: extract window features with overlap
    samples = []
    times = []
    g = math.gcd(rate, target_rate)
    up, down = target_rate // g, rate // g
    rem = np.zeros(0, dtype=np.float64)
    offset_samples_16k = 0
    with sf.SoundFile(path) as f:
        read_chunk = max(rate, int(round(chunk_seconds * rate)))
        while True:
            blk = f.read(frames=read_chunk, dtype="float64", always_2d=True)
            if len(blk) == 0:
                break
            mono = blk.mean(axis=1)
            x16 = resample_poly(mono, up, down) if rate != target_rate else mono
            buf = np.concatenate([rem, x16])
            consumed = 0
            while consumed + win_n <= len(buf):
                q = buf[consumed : consumed + win_n]
                if np.sqrt(np.mean(q * q)) >= peak * energy_floor:
                    try:
                        feat = features(q, target_rate)
                        t0 = (offset_samples_16k + consumed) / target_rate
                        samples.append(feat)
                        times.append((t0, t0 + window))
                    except ValueError:
                        pass
                consumed += step_n
            rem = buf[consumed:]
            offset_samples_16k += consumed
    res = _cluster_samples(samples, times, speakers)
    res["audio_sha256"] = digest(path)
    return res
