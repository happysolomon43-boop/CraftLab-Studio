# Sound Design & Dialogue-Safe Audio Finisher (`docs/craft/SOUND_FINISH.md`)

Owns `lanes/sound/` YAML layers (`studio/sound/`). Direct sound by **what the audience must hear and whose auditory perspective governs the scene**—not by layer count.

## 1. Dramatic Sound Rules

- **Foley, ambience & perspective:** match contact sounds to physical material, force, scale, and distance. Align direct impacts to the exact contact frame; never double automatic and authored foley. Hold coherent room tone across cuts; deliberate silence is a strong instrument when motivated.
- **Music:** optional (defaults to `none`). When used, specify entry, motif, contrast, and exit so it serves story rather than wallpapering emotion.
- **J-cut / L-cut bridges:** place on exact integer `48 kHz` samples (`24/1 fps` = `2,000 samples/fr`; `30/1 fps` = `1,600 samples/fr`; `24000/1001 fps` = `2,002 samples/fr`).
- **Four canonical stems:** `dialogue`, `music`, `sfx`, `ambience` (`float32` at `48 kHz`, exact `timeline.samples`).

## 2. Dialogue-Safe Audio Finisher (`studio/sound/finisher.py`)

Dialogue is **never compressed, ducked, EQ-pumped, or run through `loudnorm`**:

```text
master[n] = g * d[n] + g * a[n] * o[n]
stems     = { g*d,  g*a*music,  g*a*sfx,  g*a*ambience }
```

where `g > 0` is a single episode-wide scalar and `a[n] ∈ [0, 1]` is a smooth look-ahead gain envelope acting **strictly on non-dialogue buses** (`o = music + sfx + ambience`).

1. **Exact `4×` per-sample bound `r[n]`:** upsample `d` and `o` by `4×` (polyphase FIR, zero-phase). With ceiling `C = 10^(-1.5/20)` (`-1.5 dBTP`):
   - Compute `max_d = float(np.max(np.abs(d_4x)))`.
   - Set `g_max = 16.0` if `max_d < 1e-12` (silent/wordless episode), else `g_max = C / max_d` (so `B = C / g ≥ max(|d_4x|)` guarantees a feasible `a ∈ [0, 1]`).
   - For each channel `c ∈ {L, R}` and oversampled index `k`: if `|d_c[k] + o_c[k]| ≤ B` or `|o_c[k]| < 1e-12`, set `r_c[k] = 1`; else `r_c[k] = max(0, (B - sgn(o_c[k]) * d_c[k]) / |o_c[k]|)`.
   - Take `r[n] = min_{c, j∈[0..3]} r_c[4n + j]`.
2. **Guaranteed-safe SciPy smoothing (`W = 3841` ≈ `80 ms` at `48 kHz`):**
   ```python
   from scipy.ndimage import minimum_filter1d, uniform_filter1d
   m = minimum_filter1d(r, size=3841, mode="nearest")
   a = uniform_filter1d(m, size=3841, mode="nearest")
   ```
   Because `n` sits inside every minimum window centered at `j` averaged into `a[n]`, `a[n] ≤ r[n]` identically everywhere—zero overshoots, zero C code.
3. **30-step BS.1770-4 bisection for `g`:** when `max_d ≥ 1e-12`, measure dialogue-only loudness at `g_max` (`o = 0`); if it still falls short of `-14.0 LUFS`, emit a `blocker` in `objections.json` naming the exact peak timestamps (never compress dialogue). Otherwise bisect `g ∈ [1e-3, min(16.0, g_max)]` to hit **`-14.0 ± 0.5 LUFS`** (`±0.05 LU` tolerance).
4. **Post-apply verification:**
   - Flag any span where `-20 * log10(a[n]) > 8.0 dB` with timestamps and loudest non-dialogue stem.
   - Re-measure `4×` true peak; micro-trim `g` uniformly if needed so delivered `master.wav` is **`≤ -1.0 dBTP`**.
   - Assert stem-sum residual `max(abs(master - Σ stems)) ≤ 2e-6` (`r ≥ 0.99`, `ERR_STEM_RESIDUAL`).
   - Assert untouched dialogue `max(abs(dialogue_stem / g - placed_takes)) ≤ 1e-5` (exempting declared bleep mute spans, `ERR_VOICE_ALTERED`).
   - Record `audio_gain_g = g` in `receipt.json` (`W12`).

## 3. Post-Pitch SFX Transient Sync & Mux Correlation

- For pitched SFX (`pitch_st` semitones, `ρ = 2^(pitch_st / 12)`), compute `sync' = round(sync_sample / ρ)` and place at `start = anchor_sample - sync'`. All cue filters run zero-phase (`sosfiltfilt`). If `start < 0`, head-trim the leading tail—never slide the transient off its contact frame.
- Export `float32` stems and `24-bit` `master.wav` at exact `timeline.samples`, mux `film.mp4` with explicit BT.709 tags, then decode and cross-correlate: lag `≤ 48` samples (`ERR_AV_SYNC`).

## 4. CLI Entrypoints

- `studio.py audio finish` / `studio.py audio check`
- `studio.py verify views` (`audio_ruler`)
