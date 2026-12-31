# Dailies, Visual Plates, Blind Critic & Repair (`docs/craft/DAILIES.md`)

Owns `studio/review/` (`metrics.py`, `tripwires.py`, `views.py`, `critic.py`, `router.py`, `regression.py`). Automated validators prove structure, hashes, and tolerances—**never** artistic quality. Every craft judgment runs blind over real rendered visual and audio evidence.

## 1. Eleven `verify views` Plates

Agents inspect motion and craft through `11` rendered diagnostic plates (`studio.py verify views`):
1. **`pose_sheet`** — `3×3` or `4×2` golden-pose grid (`512 px` tall/tile) with spine line-of-action overlay.
2. **`silhouette`** — high-contrast silhouette readability and limb separation.
3. **`spacing_chart`** — onion-skin / keyframe spacing arcs for ease-in/out and pops.
4. **`speed_plot`** — velocity magnitude curve over scene frames (flags pops, spikes, frozen holds).
5. **`face_strip`** — cropped face close-up sequence across dialogue/expression beats.
6. **`eyeline_overlay`** — projected gaze rays and listener target intersections.
7. **`cut_pairs`** — outgoing `cut-1` and incoming `cut+0` side-by-side continuity check.
8. **`value_sheet`** — grayscale luminance check for figure-ground separation and focal hierarchy.
9. **`top_down_plan`** — overhead room plan showing marks, camera frustums, doors, and axis side.
10. **`filmstrip`** — sequential rhythm strip across the shot interval.
11. **`audio_ruler`** — waveform + word/phoneme markers + impact transients aligned on integer frames.

## 2. Deterministic Tripwires (First Gate, Before Critic)

Tripwires read exact thresholds from the active `mediums/<pack>/pack.json`:
- **Framing:** `ERR_FRAMING_FAULT` (headroom, clipped subjects, occluded faces, text contrast `< 4.5:1`).
- **Animation:** `ERR_ANIM_CONTACT` (gap `> 2 mm`, sink `> 3 mm`, foot slide `> 0.03 m/fr`), `ERR_ANIM_POSE`, `ERR_ANIM_TIMING`, `ERR_GAZE_MISS`, `ERR_HOLD_FROZEN`.
- **FX / Look:** `ERR_FX_CACHE` (missing/unhashed cache or live solver at seal, `NaN`/`Inf` pixels), `ERR_LIGHT_CONTINUITY`.
- **Audio:** `ERR_VOICE_ALTERED` (`> 1e-5`), `ERR_STEM_RESIDUAL` (`> 2e-6` or `r < 0.99`), `ERR_LOUDNESS` (outside `-14.0 ± 0.5 LUFS` or `> -1.0 dBTP`), `ERR_AV_SYNC` (`> 48` samples).

A waived finding never becomes a Craft Notebook case. A tripwire waived in `3` productions files a request to the Owner.

## 3. Blind Two-Read Critic (`agents/critic.md`, `studio/review/critic.py`)

- **Strictly fresh context per review**, **different model family** from the builder, **`tools = None`**.
- **Two-read blind packet:** receives only the rendered `verify views` plates, audio excerpts/ruler, objective shot predicates, and neutral defect questions. Zero builder notes, rationales, confidence claims, attempt history, or self-scores ever enter the packet.
- **Structured output:**
  - `KEEP` lines naming what already works best (protected against downstream regression).
  - Timestamped findings (`blocker` or `fix`) citing exact frames and observable pixels.
  - On A/B comparisons, a change earns `+1` **only** if the Critic prefers it in **both orders** (`A/B` and `B/A`).
- **Canary calibration:** Craft Notebook proof runs hide `2` planted-defect pairs; missing either voids the run (`ERR_JUDGE_UNRELIABLE`).

## 4. Eight-Domain Cause Router & Two-Strike Escalation

Route every defect to the earliest responsible department—never mask upstream flaws downstream:
- Generic room / missing geography → `worlds` (`SETS.md`)
- Floating / clipped / mis-scaled prop → `assets` (`ASSETS.md`)
- Bad bend / joint spike / weight clip → `rig` (`RIG.md`)
- Foot slide / mistimed beat / dead hold → `anim` (`ANIMATION.md`)
- Axis flip / wall clip / lurching camera → `layout` (`STAGING_CAMERA.md`)
- Flat light / wrong shadow / grade hack → `look` (`LIGHT_COMP.md`)
- Missing residue / unbaked solver / haze wall → `fx` (`FX_SIM.md`)
- Buried voice / off-frame impact / sync drift → `sound` (`SOUND_FINISH.md`)

**`1 attempt = 1 strike`** (up to `3` internal inspect–edit–compile–verify rounds per attempt):
- **Strike 1:** local tweak.
- **Strike 2:** escalate method (`local tweak → region rework → foundation rebuild → alternative technique`).
- **After 2 failed fixes:** ticket freezes (`ERR_STRIKE_LIMIT`) and compiles `2–3` concrete visual options via `studio.py project options <ticket>`.

## 5. CLI Entrypoints

- `studio.py verify {views,preflight,audit}`
- `studio.py project {options,decide,note}`
