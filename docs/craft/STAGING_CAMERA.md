# Staging, Camera & Editorial Craft (`docs/craft/STAGING_CAMERA.md`)

Owns `lanes/layout/<scene>/` YAML layers (`studio/layout/`). Never edit `.blend` files directly. Every camera move, framing, and cut directs viewer attention, space, timing, and emotion—never hide broken modeling or contact behind a camera angle or cut.

## 1. Sequence Design Before Camera Path

Place protected cuts, speech anchors, entrances, contacts, exits, and reveals on the canonical 0-based half-open `[start_frame, end_frame)` clock first. Subtract travel, obstruction, focus pull, settling, and reading time to find the *usable* viewing window.

- **Sustained view:** lets the viewer verify an uninterrupted physical action (e.g., both hands and feet in one frame during a rule break).
- **Moving camera:** transfers attention continuously as access, sightlines, or revelation change.
- **Hard cut:** compares separated conditions, spaces, or reactions instantaneously.
- **Parallel action / montage:** builds deadlines or compresses repetition on matching clocks.

## 2. Energy Curve (`E0–E4`)

Assign camera energy independently of narrative heat (duration and smoothing values scale proportionally from `30 fps` reference units to the active rational FPS):

| Level | Feel | Framing & Move | Typical Duration | Smoothing |
| --- | --- | --- | --- | --- |
| `E0` | Stillness, space | `hold` or drift `≤ 0.03%/fr`, wide/medium | `5–9 s` | `8–12 fr` |
| `E1` | Attention, intimacy | Slow `push`, close | `4–7 s` | `6–10 fr` |
| `E2` | Engagement, travel | `follow`, gentle `orbit`, two-shot | `3–6 s` | `6–10 fr` |
| `E3` | Tension | Dolly-biased push, lower height | `1.8–3.5 s` | `3–5 fr` |
| `E4` | Peak, impact | Short shots, sharpest moves (`punch`/`kick` only if motivated) | `0.8–2 s` | `0–2 fr` |

## 3. Cut Court (`G1–G5`) & Continuity

Every authored cut cites one admissible ground in `transition.reason`:
- **`G1` Information:** reveals something required that the current frame cannot hold.
- **`G2` Geography:** jumps place, time, or scale a camera path cannot traverse.
- **`G3` Emotion:** reaction, withheld response, or dramatic contrast (`reaction_cut`).
- **`G4` Rhythm link:** action, gaze, object match, or deliberate compression (`match_cut`, `motivated_cut`).
- **`G5` Health:** camera would clip geometry or lose readability (repair upstream defects first!).

Continuity discipline:
- Change azimuth `≥ 30°` or shot size by `≥ 1` step on the same subject for conventional cuts.
- **Preserve the 180° axis and screen direction:** log axis side per scene. Exit frame-right → enter frame-left. Break axis only intentionally through movement, neutral bridge, or dramatic contrast.
- **Reverse angles share one world:** every cut back across a room reads the same master-linked world and `StateDelta`.
- **Optical punch-in re-centering:** with scale `s` and normalized crop center `(c_x, c_y)`, `d = (c_x - 0.5, 0.5 - c_y)` and `shift' = s * (shift + d)` (verified against `wire/vectors/camera_punch_in.json`).

## 4. Motion Formulas & Lens Starting Ranges

- Opening speed: `v0 [%/fr] = 100 × amount × (1 - decay)` (`decay_fps = decay_30 ** (30 / fps)`).
- Frames to 85% ease-out: `≈ ln(0.15) / ln(decay)` (`0.85 → 12 fr`, `0.93 → 26 fr` at `30 fps`).
- Prefer `dolly` (`0.6–0.9`) over pure zoom so parallax carries depth.
- `top_y` is normalized vertical screen fraction from top; `az = 0°` faces local `-Y` (front).
- Lenses (`24 mm` vertical sensor equiv.): wide `18–24 mm` (`f/8–11`), medium `35–50 mm` (`f/4–5.6`), close `65–85 mm` (`f/2.8–4`), xclose `85–105 mm` (`f/2–2.8`). Set `focal_length` OR `fov`, never both.
- Enable `collision: dolly` near walls/props (`max_dolly_fraction ≤ 0.35`).
- Pacing diagnostic (lead, not blind rejection): `> 3` cuts / `10 s` at `E0–E2` or `> 5` cuts / `10 s` at `E3–E4` warrants checking for needless fragmentation.

## 5. Transition Ladder (Lowest Rung First)

1. No edit (continuous path)
2. Hard cut (`cut`, `match_cut`, `reaction_cut`, `motivated_cut`)
3. `dissolve` (`12–24 fr` at `24 fps`; requires handles or stretch)
4. `fade_black` / `fade_white` (`18–36 fr`; Door A only)
5. `wipe_left|right|up|down|radial` (`10–16 fr`)
6. `morph` (1–24 reviewed landmark pairs)

Never overlap readable content intervals, lip-sync peaks, or timed impacts with optical edits or `retimes`. In Door B, locked cuts and frames come from `LAB` X-sheet cells.

## 6. Inspection Plates & Fault Diagnosis

Inspect `top_down_plan`, `cut_pairs`, `filmstrip`, and `eyeline_overlay` via `studio.py verify views`:
- **Lurch on open:** lower `amount`, raise `decay`, increase `smooth_frames`.
- **Zoomy / flat motion:** raise `dolly` share.
- **Subject drifts out of frame:** enable `follow`, tune `lead` and `frame_margin`.
- **Camera inside wall/prop:** check `collision: dolly`, shift `az`/height, or adjust blocking marks.
- **Jump-cut feel:** increase angle delta (`≥ 30°`) or shot-size step, or sustain one view.
- **Floaty focus:** set `focus_mode: actor`, `focus_smooth_frames: 12–24`.

## 7. CLI Entrypoints

- `studio.py render previs` / `studio.py render still`
- `studio.py verify views`
