# Cinematography, Camera & Editorial Direction

*Migrated from `Showrunner_Protocol.md` §7 (The Loom) and `EDITORIAL.md`.*

Read alongside [CINEMATIC_ATELIER.md](../CINEMATIC_ATELIER.md). Every camera choice and edit directs audience attention, space, timing, and emotion. Do not inherit legacy portrait (`9:16`) or hardcoded `30 fps` defaults unless the commission calls for them.

## 1. Sequence Design Before Camera Path

Place protected cuts, speech anchors, entrances, contacts, exits, and reveals on the canonical 0-based `[start, end)` clock first. Subtract travel, obstruction, focus pull, settling, and reading time to find the *usable* viewing window.

Compare structures before authoring keys:
- **Sustained view:** Verifies an uninterrupted physical action or spatial cause.
- **Moving camera:** Transfers attention continuously as access changes.
- **Hard cut:** Compares distant conditions, scales, or reactions instantaneously.
- **Parallel action / montage:** Builds deadlines or compresses repetition while agreeing on clocks.

## 2. Energy Curve (`E0–E4`) `[C]`

Assign camera energy independently of narrative heat (ranges assume `30 fps` helper rates; convert to production rational FPS):

| Level | Feel | Framing & Move | Typical Duration | Smoothing |
|---|---|---|---|---|
| `E0` | Stillness, space | `hold` or drift `<= 0.03%/fr`, wide/medium | `5–9 s` | `8–12 fr` |
| `E1` | Attention, intimacy | Slow `push`, close | `4–7 s` | `6–10 fr` |
| `E2` | Engagement, travel | `follow`, gentle `orbit`, two-shot | `3–6 s` | `6–10 fr` |
| `E3` | Tension | Dolly-biased push, lower height | `1.8–3.5 s` | `3–5 fr` |
| `E4` | Peak, impact | Short shots, sharpest moves (`punch`/`kick` only if motivated) | `0.8–2 s` | `0–2 fr` |

## 3. Shot Intent Card

```text
id · beat · energy · purpose[S] · observable[S] · requires[S]
cut ground (G1–G5) · axis side · screen direction · handoff in/out
camera: on, size, move, height, az, side, top_y, amount, drift, decay, dolly, follow, lead
optics: focal_length (or fov), focus_mode/actor/keys, aperture, smooth_frames, collision
proof frames: start+1 · middle · end-1 (all within [start, end))
```

Write `observable` in verifiable pixels (*"Actor's right hand closes on the brass handle at frame 42"*), never abstract intent (*"shows tension"*).

## 4. Cut Court (`G1–G5`)

Every authored cut must cite one admissible ground in `transition.reason`:

- **G1 Information** — reveals something required that the current frame cannot hold.
- **G2 Geography** — jumps place, time, or scale that a camera path cannot traverse.
- **G3 Emotion** — reaction, withheld response, or dramatic contrast (`reaction_cut`).
- **G4 Rhythm link** — action, gaze, object match, or deliberate compression (`match_cut`, `motivated_cut`).
- **G5 Health** — camera would be blocked, clip geometry, or lose critical readability (never use a cut to hide broken modeling/contact; repair the defect upstream first!).

Cut craft `[C]`:
- For conventional continuity, change azimuth `>= 30°` or change shot size by `>= 1` step on the same subject.
- Cut on action, pause, anticipation, or breath rather than arbitrary timer intervals.
- **Preserve the 180° axis and screen direction:** log the axis side per scene. For left-to-right continuous travel, exit frame-right and enter frame-left. For a single actor crossing a doorway to a prop, keep both cameras on the same side of the doorway-to-prop line (hinge jambs naturally mirror across the threshold plane while prop-vs-door screen order stays intact). Break axis only intentionally through movement, neutral bridge, or dramatic contrast.
- **Reverse angles share world state:** every cut looking back across the space reads the same master-linked world and `StateDelta` (e.g., an opened door or moved prop stays open/moved).

## 5. Motion Budget & Parameter Cookbook `[C]`

Formulas (per `30 fps` helper frame; convert decay to production FPS via `decay_fps = decay_30 ** (30 / fps)`):
- Opening speed `v0 [%/fr] = 100 * amount * (1 - decay)`
- Frames to 85% ease-out `≈ ln(0.15) / ln(decay)` (`0.85 -> 12 fr`, `0.93 -> 26 fr`)
- Prefer `dolly` (`0.6–0.9`) over pure lens zoom so parallax carries depth.
- Framing parameters: `top_y` is normalized vertical screen fraction from top (not a world Y-up axis); `az = 0°` faces the subject's front (`-Y` local); `side` is horizontal offset fraction.

| Intent | Size | Height | Move | Notes |
|---|---|---|---|---|
| Establish | wide | high/chest | `orbit` (`8–14°`) | `decay ~0.93`, `dolly 0.7`, `4–7 s` |
| Listen / attend | close | chest | `push` (`0.05–0.09`) | `decay ~0.93`, `dolly 0.6`, `3.5–6 s` |
| Peak stillness | xclose/close | chest | `hold` or slow `push` | `aperture f/2–2.8`, focus on eyes, `>= 4 s` |
| Follow walk | medium | chest | `hold` + `follow` | `lead 0.10–0.14` |
| Reveal | med -> wide | chest | `pull` (`0.10–0.18`) | Start hides reveal; `dolly 0.8` |
| Two-shot | medium | chest | `hold` / slow `push` | `on: [a, b]`, check eyelines & side staging |

Lens starting ranges (24 mm vertical sensor equiv.): wide `18–24 mm` (`f/8–11`), medium `35–50 mm` (`f/4–5.6`), close `65–85 mm` (`f/2.8–4`), xclose `85–105 mm` (`f/2–2.8`). Choose `focal_length` OR `fov`, never both. Keep `collision: dolly` enabled where walls/props threaten camera clearance (`max_dolly_fraction <= 0.35`).

## 6. Transition Ladder (Lowest Rung First)

1. **No edit** — continuous camera path.
2. **Hard cut** — `cut`, `match_cut`, `reaction_cut`, `motivated_cut` (first shot starts with `cut`).
3. **`dissolve`** — passage of time/place (`12–24 fr` at 24 fps).
4. **`fade_black` / `fade_white`** — chapter/emotional break (`18–36 fr`; script/hybrid only).
5. **`wipe_left|right|up|down|radial`** — graphic geography rhyme (`10–16 fr`).
6. **`morph`** — signature moment with 1–24 reviewed XY landmark pairs.

Overlaps (`dissolve`, `wipe_*`, `morph`) require `resample: "stretch"` or separately rendered `handles` (`outgoing`/`incoming`). Never overlap exact-content reading intervals, lip-sync peaks, or precisely timed impacts with optical edits or `retimes`. In **faithful reference mode**, source cut boundaries and first audio stream are protected unless explicit user recut authorization is recorded.

## 7. Audio Bridges & Retimes (Script / Hybrid Only)

- **J-cut / L-cut bridges (`audio_bridges`):** exact integer `48 kHz` samples (`start_sample`, `source_start_sample`, `samples`, `gain`, `fade_in`, `fade_out`, `pan`, `reason`). Pre-lap incoming room tone `0.5–1.0 s` (`12–24 fr` at 24 fps) or post-lap `0.25–0.5 s` (`6–12 fr`).
- **Visual `retimes`:** non-overlapping shot-local windows (max `240 fr`), strictly increasing `[output_offset, source_offset]` keys, `allow_retiming: true`, preserving duration and canonical audio. Never use retimes to hide weak pacing or broken contact.
- **Edit review protocol:** inspect `cut-3` through `cut+12` (or full optical window ±6 frames) with sound, checking velocity handoff, screen direction, lighting continuity, and `StateDelta` persistence.
- **Protected content:** never cut away from, dissolve over, or retime required readable signage/screen intervals; verify the last frame before and first frame after every state change.

## 8. Camera Fault Diagnosis

- **Lurch on open:** lower `amount`, raise `decay`, increase `smooth_frames`.
- **Zoomy / flat motion:** raise `dolly` share.
- **Subject drifts out of frame:** enable `follow`, tune `lead` and `frame_margin`.
- **Camera inside wall/prop:** check `collision: dolly`, shift `az`/height, or adjust blocking marks.
- **Jump-cut feel:** increase angle delta (`>= 30°`) or shot size step, or sustain one view.
- **Floaty focus:** set `focus_mode: actor` with `focus_smooth_frames: 12–24`.

## 6. Worked Example: Designing a Shot Before Picking a Camera

> **Relay-race test (`§7.2`):** At a relay pass, the baton exchanges cleanly while the outgoing runner's foot crosses the boundary line. A camera that tracks the baton *conceals* the infringement. A locked side framing holds both hands and feet in one uninterrupted frame so the audience verifies the rule break directly.

Always mark the exact frame where the viewer must **find, compare, anticipate, recognize, or reconsider** an element before choosing a camera path:
- **Sustained view:** lets the viewer verify an uninterrupted act (staging shifts attention without cutting).
- **Moving view:** transfers attention continuously as physical access, sightlines, or revelation change.
- **Hard cut:** compares separated conditions, spaces, or reactions instantaneously.

## 7. Cut Craft, Motion Formulas & Continuity Checks `[C]`

- **Opening velocity & ease-out (rational-clock normalized):** `v0 [%/fr] = 100 × amount × (1 − decay)`; frames to 85% settle `≈ ln(0.15) / ln(decay)` (`0.85 → 12 fr`, `0.93 → 26 fr` at 30-fps baseline—scale proportionally for the active project's rational FPS).
- **Scale change sanity:** `total_scale ≈ amount + (drift / 100) × fps × seconds`. Lower `amount`, raise `decay` (`0.90–0.95`), or shift weight into `dolly` (`0.6–0.9`) when a move feels lurchy or flat.
- **Continuity delta:** For conventional cuts on the same subject, aim for `>= 30°` azimuth change or `>= 1` shot-size step; deliberate jump cuts must record an explicit narrative ground.
- **Pacing diagnostic (never a blind rejection):** `> 3` cuts / `10 s` at `E0–E2` or `> 5` cuts / `10 s` at `E3–E4` warrants checking for needless fragmentation.
- **Reverse-angle continuity:** A cut back across a room must inherit the exact `StateDelta` (open doors, moved props, light toggles, wear, VFX residues) from the shared world—never re-stage a separate look-alike set per shot.
