# Lighting, Rendering, Budgets & Sound Design

*Migrated from `Showrunner_Protocol.md` §§6, 10, 11, 14 and `SOUND_DESIGN.md`.*

## 1. Lighting Craft & Light Arc

Light directs attention, models form, and carries time-of-day motivation before any color grade is applied:

- **Light Arc:** Map each act's `motivation` -> `contrast` (`low|medium|high`) -> `temperature` (`cool|neutral|warm`) -> `saturation`. Hold consistent lighting across continuous space/time.
- **Light the distinction:** Identify the contour, glance, transparent glass highlight, or contact shadow the viewer must read. Test at the darkest planned exposure and through motion before grading.
- **Source logic & practicals first:** Every supplemental light is motivated by a visible or implied source (window, lamp, screen, fire). Use key (direction/shape), fill (contrast ratio), and rim (separation).
- **Color & contrast follow attention:** Group light and shadow masses to isolate the focal subject and calm competing highlights; preserve intended skin tone readability.
- **Animated light tracks:** Frame-locked keys for time passing through windows, candle/fire flicker (`±8–15%` every `3–5 fr`), screen glow keyed on interaction, moving practicals (headlights/torches).
- **Motion blur:** `0.2–0.35` smooths camera motion where cinematic blur fits; `0` when sharp-edged graphics or decal faces must stay crisp.

## 2. Materials & Color Pipeline

- **Color management:** Default to `AgX` (`ACEScg` or `sRGB_unlit` only when `StyleProfile` calls for it). Never fake lighting with heavy global LUT/exposure hacks—fix lights upstream.
- **Principled BSDF rules:** Assign roles explicitly (`glass`, `wood`, `metal`, `concrete`, `wet`, `fabric`, `plastic`). Glass roughness `0.05–0.12`; wood `0.55–0.70`; metal metallic `0.8–1.0` roughness `0.25–0.40`; concrete `0.80–0.90`; wet `0.15–0.30`; fabric `0.80–0.95`.
- **Inspect runtime materials**, not donor previews. Check UV seams, repeated tiling, and texture dependencies after geometry changes. Read render warnings for unmatched material rules.
- **HDRI / volumetrics:** External `.hdr`/`.exr` maps must be authorized, local, and hash-pinned; bound local volumetric haze explicitly (`volume_bounds`) so distant sky/key lights are not extinguished.

## 3. Render Profiles, Budgets & Recovery

- **Progressive ladder:**
  - `R0` Draft proxy animatic (fast timing/staging/continuity check; never final approval).
  - `R1` Asset/subject diagnostics (turntables, contact frames, clay/wire views).
  - `R2` Integration rehearsal & preflight stills (`production_studio.py render still ...`).
  - `R3` Native HD preview (`cinematic` EEVEE Next or `ultra` Cycles; inspect continuous motion & audio).
  - `R4` Final delivery render (multi-format target resolution; verify decode, loudness, sync, and AOVs).
- **Hardware honesty:** Start with `--jobs 1` on constrained hosts (`<= 8 GiB` enforced automatically by `ResourceBroker`). Run `production_studio.py plan budget` before expensive renders; estimate final time from measured per-frame preview time.
- **Managed execution:** All Blender renders run through `blender_runtime.run_managed()`, respecting `75%` soft / `85%` hard memory ceilings, `flock` concurrency limits, and `.quarantine/<job_id>/` cleanup on failure.
- **Recovery after interruption:** Read `project status` and `project_snapshot.json` first. Resume from validated shot/render digests; never delete or overwrite a verified master to retry one failed shot.

## 4. Sound Design Across Production

Direct sound by **what the audience must hear and whose auditory perspective governs the scene**—not by layer count:

- **Voice & dialogue:** Direct intention, addressee, phrasing, hesitation, and restraint *before* synthesis/recording. Finalize all edits, speed, pitch, and pauses **before** word/phoneme alignment. Keep voice identity consistent; never invent timestamps.
- **Foley, ambience & perspective:** Match contact sounds to physical material, force, scale, and distance. Align direct impacts to the exact contact frame; avoid doubled automatic + authored foley. Hold coherent room tone across cuts; deliberate silence is a powerful instrument when motivated.
- **Music:** Optional, defaults to `none`. When authorized, specify entry, motif, contrast, and exit so it serves story rather than wallpapering emotion.
- **J-cut / L-cut audio bridges:** Place integer `48 kHz` sample positions cleanly (`24 fps`: `2,000 samples/fr`; `30 fps`: `1,600 samples/fr`; `1 s = 48,000`). Keep required dialogue intelligible without aggressive crushing.
- **Reference mode rule:** The first source audio stream is **protected and hash-verified**. Listen and analyze only—never add narration, SFX, ambience, music, bridges, or caption overlays.

## 5. Loudness, Mastering & Audio Verification

- **Sample rate:** Canonical `48 kHz`, `float32`/PCM-24 master stems.
- **Delivery loudness targets:** `-14.0 ± 1.5 LUFS` integrated (web/streaming default) or `-24.0 ± 1.0 LUFS` (broadcast when requested); true peak `<= -1.0 dBTP`.
- **A/V sync:** Zero-sample drift target on decoded PCM checks (`tolerance <= 1` frame = `41.7 ms` at 24 fps max for visual alignment). Verify with `production_studio.py audio check MEDIA --rate 48000 --channels 2`.
- **Review honesty:** Measure read-only on the final encoded output; distinguish *measured* levels from *actually heard* listening notes. Never claim to have heard audio you could not listen to.
- **Bundle runs (two phases):** `production_studio.py render bundle <dir|sha256> --run NAME [--go-watch file:go.json,drive] [--go-timeout S]` publishes `build/` once and `previs/`, then waits for a `craftlab.go/v1` pinned to that previs; only then does it render and publish `final/`. No go before the timeout exits `0` in `WAITING_GO` (relaunch to resume); a matching `stop` exits `3`. Final frames are rendered in resumable `frames.tar` chunks (`png8` or `png16`; `exr16` is not implemented). Out-of-memory failures climb a fixed ladder logged in `receipt.json`; the 2048px texture rung needs `--allow-texture-clamp`.\n- **Bundle mastering (linked gain):** `production_studio.py audio mix --linked-gain --cues MIX.json --base-dir DIR --out OUT` renders six stems under one shared gain curve (`studio-linked-mix/v1`; `-14.0 ± 0.5 LUFS`, `<= -1.0 dBTP`, `sum(stems) == master`). Takes are read-only; a failing gate names the timestamp and loudest stem. Projects without a wire bundle keep the two-pass `loudnorm` path.
