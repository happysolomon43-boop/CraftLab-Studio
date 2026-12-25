# Rigging, Cast Forge & Performance Craft

*Migrated from `Showrunner_Protocol.md` §8 and `bounce/BOUNCE_ANIMATION_GUIDE.md`.*

## 1. Cast Forge: Design the Actor Before Choosing a Rig

1. **Brief from dossier:** Define silhouette, proportions, age/status cues, palette, posture, wardrobe, signature tell, and required motion/contact/facial range. Keep `observed` reference facts distinct from `authored` choices.
2. **Select the consumer first:**
   - **Standard/stylized humanoid:** biped FK/IK rig with volume-audited skinning, clean joint limits, and contact anchors (`foot_L_sole`, `foot_R_sole`, `hand_R_grip`).
   - **Creature / quadruped / nonstandard anatomy:** species-appropriate articulated skeleton and pose/action tracks; never borrow human or dog channels blindly.
   - **Roblox / R6 compatibility:** isolated inside `roblox_adapter/` (relocating in P09); rigid 6-part imports (`visual import-character`) keep static head textures and cannot masquerade as independently animated layered faces.
3. **Identity & wardrobe continuity:** Use one logical identity across variants (`hero_v1`, `hero_v1_coat`, `hero_v1_night`). Variants change clothing or state, never identity. Record `identity_revision` and wardrobe lock in the `SubjectGraph`.
4. **Fit & deformation trials:** Inspect front, profile, back, and extreme poses at intended camera distance. Check ground sole clearance, garment overlap, shoulder/hip volume preservation, and attachment anchors before locking the master.

## 2. Facial Performance & Lip-Sync

- **Visible speaking faces** require either a prepared layered face (independent eyes, blink, gaze, mouth/visemes) or explicit rig shape/FACS action tracks (`AU01`, `AU04`, `AU06`, `AU12`, `AU25`, `AU45` etc.).
- **One speaker, one clock:** Drive visemes exclusively from finalized aligned speech/phoneme intervals on the speaking actor. Silent listeners hold motivated non-speaking gaze, blink, and subtle mouth tension—never mouth narration.
- **Expression changes follow shifts in thought**, not every word. Inspect M/B/P closures, open vowels, and word onsets in encoded video playback.
- **Side/back views:** On decal-based faces, keep principal readable performance within `|az| <= 60°` (`> 80°` hides decals). Use backs deliberately for withheld emotion and state it in `observable`.

## 3. Blocking & Spatial Agency

- Place every actor with dramatic intent: status (dominance/framing), distance (intimacy), and facing (attention).
- Route entrances and exits via obstacle-aware paths (`tools route` / navmesh)—never teleport mid-shot.
- Maintain clearance around furniture, door swings, and swept moving props. If a hand cannot reach a handle or a body clips a frame, fix the rig/prop/mark upstream—never conceal it with a camera angle.
- Direct every **listener's task**: watch, resist, anticipate, avoid, or conceal. Purposeful stillness beats aimless idle wobble.
- **Prove agency in rehearsal:** show the obstacle, the available choice, and the physical cost.

## 4. Eight-Layer Acting Stack

Build performance top-down per beat:

1. **L1 Intention:** want, obstacle, tactic, observable tell.
2. **L2 Posture & weight:** spine lean, shoulder tension, stance, center of mass.
3. **L3 Primary action:** verbs timed on exact audio/frame anchors.
4. **L4 Motion layer:** blended locomotion/gesture clips with clean fades.
5. **L5 Face:** emotion, strength ramp, blink, gaze, visemes/shape keys.
6. **L6 Attention:** motivated gaze target with anatomical turn/nod limits.
7. **L7 Contact:** hands, feet, props locked with spring-free windows during grip/plant.
8. **L8 Life & secondary:** restrained alive hold, hair/garment lag, wind response.

## 5. Timing Craft `[C]`

- **Restrained vs. expressive:** Match settle time, overshoot, and contrast to genre and tone (tragedy != slapstick).
- **Avoid double motion:** Never stack overshoot on both manual keys and damped springs (`nospring` during exact contacts, seats, grips, and stops).
- **Anticipation & overlap:** Eyes lead head (`2–4` ref fr), head leads torso (`~1 fr`), torso leads arms (`~1 fr`), carried prop lags (`1.5–2 fr`). Convert timing cleanly from reference units to the production's exact rational FPS.
- **Reaction chain:** Second actor's head/gesture responds after a believable recognition/resistance latency (not instantly synchronous unless comedic unison is intended).
- **Foot lock & stride:** Align locomotion cycles to real ground contact frames. Flag foot slide exceeding `0.03 m/frame` during plant.
- **Holds & weight:** Every load pickup/release dips the center of mass slightly (`~0.06–0.1` units fast in, slower recovery). Dead/frozen props or unconscious actors have zero idle drift.

*(For the optional high-energy Bounce spring profile, see [docs/mediums.md](mediums.md).)*

## 6. Rigging & Performance Proof

- Verify rig action covers the full half-open shot interval `[start, end)`.
- Inspect contact stills at every grip, release, seat, and plant frame (zero unintended gaps `> 2 mm` or sink `> 3 mm`).
- Run `production_studio.py motion inspect ...` / `motion smoke` (when Blender is installed) and review encoded playback for pops, gimbal flips, foot sliding, or occluded faces.
- Check continuity across cuts: prop ownership, hand attachment, seated/standing state, and `StateDelta` persist into reverse angles.
