# Animation, Acting Stack & Performance Craft (`docs/craft/ANIMATION.md`)

Owns `lanes/anim/<scene>/<actor>/` YAML layers (`studio/anim/`). Never edit `.blend` files directly. Motion serves thought, weight, contact, and listener reaction—purposeful stillness beats aimless idle wobble.

## 1. Eight-Layer Acting Stack (Priority Order)

Build performance top-down per beat; higher priority layers override lower ones deterministically:
1. **`L1` Intention:** want, obstacle, tactic, observable tell.
2. **`L2` Posture & weight:** spine lean, shoulder tension, stance, center of mass.
3. **`L3` Primary action:** verbs timed on exact audio/frame anchors.
4. **`L4` Motion layer:** blended locomotion and gesture clips with clean fades.
5. **`L5` Face:** canonical `AU1`..`AU45` (no zero-padding), `15`-shape Tier-1 ARKit core, blink, gaze, visemes.
6. **`L6` Attention:** motivated gaze target with anatomical eye→head→torso lag and turn/nod limits.
7. **`L7` Contact:** hands, feet, and props locked with spring-free windows during grip, seat, or plant.
8. **`L8` Life & secondary:** restrained alive hold, breath, hair/garment lag, wind response.

*(No-blink suppression masks suppress automatic blinks during wide-eye/shock/focus beats.)*

## 2. Scene-Relative Living Holds

`studio/anim/holds.py` keys every living hold to `(actor_seed, scene_id, scene_time_s)`—**never** global episode time—so editing Scene 1 never invalidates Scenes 2–5. Each medium pack defines its `hold_motion_band` (`min_px_f`, `max_px_f`):
- Dead/frozen props or unconscious actors have zero idle drift (`true_freeze`).
- Living characters stay inside `hold_motion_band` (`living`), triggering `ERR_HOLD_FROZEN` if completely static or exceeding the upper band.

## 3. Timing, Overlap & Curve Craft

- **Restrained vs. expressive:** Match settle time, overshoot, and contrast to the active `mediums/<pack>/NOTES.md` profile (tragedy ≠ slapstick).
- **Avoid double motion:** Never stack overshoot on both manual keys and damped springs (`nospring` during exact contacts, seats, grips, and stops).
- **Overlap offsets (`30 fps` reference units; convert to production rational FPS):**
  - Eyes lead head (`2–4 fr`) → head leads torso (`~1 fr`) → torso leads arms (`~1 fr`) → carried prop lags (`1.5–2 fr`).
- **Reaction chain:** Second actor reacts after a believable recognition/resistance latency—never instantaneously synchronous unless comedic unison is intended.
- **Weight:** Every pickup/release dips the center of mass slightly (`~0.06–0.1 m` fast in, slower recovery).
- **Foot lock & stride:** Align locomotion cycles to ground contact frames; flag foot slide `> 0.03 m/frame` during plant (`ERR_ANIM_CONTACT`).
- **Contact tolerance:** Zero unintended gaps `> 2 mm` or sink `> 3 mm` at every grip, release, seat, and plant frame.
- **Analytic curve solver:** Door B curves honor `t_10_90_ms` transitions, Laban effort reshaping, and Kendon gesture phases (`preparation`, `stroke`, `hold`, `retraction`).

## 4. Facial Performance & Lip-Sync

- **Visible speaking faces** use prepared layered faces (independent eyes, blink, gaze, mouth/visemes) or explicit `AU1`..`AU45` / ARKit blendshape tracks.
- **One speaker, one clock:** Drive visemes exclusively from finalized `48 kHz` aligned phoneme intervals on the speaking actor. Silent listeners never mouth narration.
- **Expression follows shifts in thought**, not every word. Inspect `M/B/P` closures, open vowels, and word onsets in playback.
- **Decal faces:** Keep principal readable performance within `|az| ≤ 60°` (`> 80°` hides decals).

## 5. Continuity & Door B Bridge (`studio/anim/bridge.py`)

- Action spans cover the full half-open shot interval `[start_frame, end_frame)`.
- Prop ownership, hand attachment, seated/standing state, and `StateDelta` persist into reverse angles.
- Unsupported FACS AUs or Kendon phases compile cleanly to Tier-1 fallbacks reported in `studio.execution/v1` (`exact|approximated|baked|unavailable|dropped`); physically impossible eye limits emit `studio.objection/v1`.

## 6. Inspection Plates & CLI Entrypoints

Inspect `pose_sheet`, `silhouette`, `spacing_chart`, `speed_plot`, `face_strip`, and `eyeline_overlay` via `studio.py verify views`:
- `studio.py motion {compile,retarget,solve,smoke}`
- `studio.py render previs`
- `studio.py verify views`
