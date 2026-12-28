# Roblox Reference Studio — Motion and Performance

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The **opt-in** R6 performance layer serves both native script and reference productions. The motion system works with cinematic rendering and managed character identities. Beats without a `motion` field use native animation. Motion is evaluated at the existing scene clock, after native springs and pose layers, before camera sampling and final bake. It does not generate additional reference soundtrack, retime source audio, change the frame count, alter the cast identity or infer actions from reference footage automatically.

## Entry points

```bash
python motion_studio.py list
python motion_studio.py inspect examples/motion/script --mode script --beat 0 --out verification/motion_script_demo --strict
python motion_studio.py phonemes examples/motion/phonemes.json mouth_keys.json --duration 1
python motion_studio.py audio-energy authorized_dialogue.wav energy.json --start 0 --end 5
python motion_studio.py inspect bounce/clips/my_clip --mode reference --beat 0 --out motion_inspection --strict
python -m unittest discover -s tests_motion -v
python motion_studio.py smoke
```

`inspect` writes the real native `bake.json` and motion report without Blender. Use `--strict` to reject residual failures. Script mode takes a native clip folder with `plan.json` and optional native timings; reference mode takes an existing reference clip. `smoke` needs Blender. The `examples/motion/scene.py` fixture can also be run by the native `bounce/run.py` renderer. It demonstrates the native motion contract. The included phoneme intervals are example timings, not measured speech. The existing project dependencies already include NumPy and SciPy; FFmpeg is required for energy analysis. Use actual Blender for rendered acceptance.

## Production integration

Add an optional `motion` object to a native script `plan.json` beat or reference `reference_plan.json` shot. It can contain `tracks`, `contacts`, `gaze`, `attachments`, `animals`, and `dialogue` (each is an array). All actor names must correspond to placed roles; props must be uniquely named. Use seconds **local to the beat** in reference mode; never use word anchors for references. In script mode `at`, `until` and trajectory `at` values may be native `wN`, `wN+offset` or numeric seconds from beat start. Dialogue `start` and `end` are always numeric **segment-local** seconds (after frame rounding). An invalid word anchor raises an error rather than falling back to the start. Every motion window must fit the segment duration. Reference mode retains the original 30 FPS timeline; native script mode uses its normal output FPS. CLI inspection defaults to 30 FPS for script inspection, so select the production's FPS if different.

Author new action keys on top of the native action library when suitable, but do not stack unrelated conflicting motions. Existing `do` verbs (walk, run, jump, fall, sit, sleep, lie, hold, give, ride, eat, etc.) still execute. `motion` modifies poses, not the scene clock. Reference `actor_keys` are native base-pose keys; opt-in motion tracks/constraints act afterward. Some native moves retain standard R6 assumptions; validate managed scaled characters and contact placements in Blender. Native camera staging and reference explicit cameras remain intact. A moving prop can require explicitly authored camera keys because native prop framing targets its initial position.

### Direct the actor

For each meaningful beat, identify what the actor knows, wants, fears losing, and does to influence the situation. Choose the observable tactic, not an emotion label. Block the strongest readable pose first; time recognition, decision, action and consequence only as present in the material. Let earlier events affect stance, gaze, distance and response latency in later beats. Do not reset emotion at a cut.

Subtext: for “I'm fine,” reassurance may sustain contact and open posture; concealed distress may arrest a gesture, delay the answer and avert gaze; irritation may shorten the reply and close the stance. Choose one coherent interpretation from the source. Direct listeners as actors: give them an attention target and a reason to respond, suppress a response or remain still. Avoid synchronized reactions unless shared anticipation explains them. Keep deliberate stillness; repair accidental freezes, not restraint.

### Individual movement vocabulary

Establish a characteristic neutral stance, initiation point, gait, gesture range, tempo and recovery from the actor's design and behavior. Vary these under pressure without losing identity. For the same walk, compare a purposeful direct stride with an interrupted cautious approach; change stride/timing, torso/head lead, arm swing and pause placement within real joint limits. Reuse clips as raw material, not identical performances. For an exhausted actor reduce energy and alter weight transfer; never manufacture fatigue by introducing foot slide.

Pose for the actual camera: line of action, balance over support, asymmetry when expressive, limb separation and readable negative space. Use anticipation to prepare a change, arcs and spacing to show force, overlap/follow-through to show inertia, secondary motion to support the primary action. Exaggerate only to clarify; keep hard contacts and source fidelity intact. Bounce timing is an optional expressive treatment; choose spring response and holds by character and event, convert reference-frame durations to actual output time, and avoid double easing. Compare playback, not isolated parameter values.

Use the `motion.tracks`, `gaze`, `contacts`, `attachments`, native action and compatible facial paths below where they serve the intention. For custom visible rigs, direct their registered action/shape controls. Review listener and speaker together, including pose before and after the exchange; verify required contacts throughout their active windows. See [Contact Craft](CONTACT_CRAFT.md) and [Portrait Composer](PORTRAIT_COMPOSER.md).

### 1. Motion clips and blending

The library has 16 named pose clips: `breathe`, `talk`, `wave`, `walk`, `run`, `reach`, `hug`, `handshake`, `recoil`, `sit`, `sleep`, `pet`, `kneel_approx`, `crawl_approx`, `jump_pose`, `startle`. These are procedural R6 pose templates, not motion-capture performances. Walk/run loops are in-place: use native travel actions or authored root keys to move the body. `jump_pose` poses the body but does not generate a ballistic root trajectory; use the native `jump` or an explicit timed root path. Kneeling/crawling are stylized approximations due to rigid R6 limbs. An existing native action can be the better choice for actual travel, seats, stairs, beds, falls or vehicles. Do not claim contact realism from a pose name alone.

Example track:

```json
{"actor":"hero","clip":"talk","at":0.2,"until":1.5,"weight":0.8,"fade_in":0.15,"fade_out":0.2,"mode":"override","priority":10}
```

`weight` is 0–1; `fade_in` and `fade_out` are seconds, must fit the window, and use a smooth envelope. `mode` is `override` (only the specified channels) or `additive`. Tracks apply in ascending `priority` (-100..100); equal priorities preserve author order. `interpolation` is `smooth` or `linear`. Set `loop:true` and `cycles` for repeatable clips with matching endpoints. A cycle may be fractional; sampled end phase is preserved. Avoid zero fades unless an intentional abrupt change is desired. At a beat boundary, continuation needs deliberate matching pose/position or a cut. No cross-beat blending changes a reference cut.

Custom motion data uses `keys` instead of `clip`. Keys use normalized `u` in [0,1] with exactly matching channel sets; initial and terminal keys required. Supports all native R6 semantic channels and paired shorthand, including root position and yaw, torso, head, arms and legs. Root `ground` is 0..1 and cannot be additive. Example:

```json
{"actor":"hero","at":0,"until":2,"fade_in":0,"fade_out":0,"keys":[{"u":0,"pose":{"root.x":0,"root.y":0,"root.yaw":0}},{"u":1,"pose":{"root.x":0,"root.y":4,"root.yaw":0}}],"interpolation":"linear"}
```

This also provides a bounded import format for externally authored R6 motion clips. It is **not** a general FBX retargeter or automatic motion capture. Sampled Euler orientations are unwrapped to nearby equivalent branches within each beat to reduce artificial rotations between frames. Maximum sampled joint-channel step is included as a diagnostic, not a guarantee of natural movement.

### 2. Contact solving, foot locks and coordinated interactions

R6 has one rigid segment per arm/leg. The solver uses forward kinematics, actual managed mesh bounds/pivots, torso and root orientation, and the minimum rotation of the limb endpoint toward an authored target. It cannot create an elbow or knee or change limb length. Unreachable, competing or geometrically incompatible targets are not silently stretched. The endpoint is the center of the distal face of the R6 limb box, not an articulated finger/palm.

```json
{"actor":"hero","limb":"right_hand","target":[1,1.58,3.5],"at":0.3,"until":1.2,"fade_in":0.15,"fade_out":0.15,"tolerance":0.25,"limit":120,"joint_limits":{"swing":[-20,140]}}
```

Target forms:

- `[x,y,z]`: fixed world-space location in Blender-axis studs.
- `{"actor":"friend","point":"head","offset":[0,0,-0.3]}`: target another actor's base pose plus its clip layer; `point` can also be `root`, `left_hand`, `right_hand`, `left_foot`, `right_foot`. Contact/gaze modifications of the target actor are intentionally not recursed; to coordinate both actors' hands, author a **shared** target trajectory instead.
- `{"prop":"door","local_offset":[2.8,0,2.5]}`: named prop's authored path, scale and yaw/pitch, with a part-local offset. An optional `offset` is additional world-space translation. Native `door_leaf` has its hinge at its root; animate its native prop path yaw to swing the door, and use a reviewed handle coordinate. Do not invent a handle location from its name.
- `{"keys":[{"at":0,"pos":[1,1,3]},{"at":1,"pos":[1,2,3]}],"interpolation":"smooth"}`: explicit world-space target trajectory. Use this for contact points obtained from reviewed external tracking or a synchronized gesture.

`limb` is `left_hand`, `right_hand`, `left_foot`, `right_foot`. `limit` caps angular adjustment per semantic channel; optional `joint_limits` sets per-channel bounds (`swing`, `raise`, `twist`) in degrees. `root_shift` is 0–2 studs, allowed only for a foot. It applies a bounded horizontal correction toward the specified planted point; simultaneous corrections are averaged. It does not alter the clock or automatically change vertical floor elevation. Preserve seat/step height with native placement or explicit root height. Multiple overlapping contacts on the same limb are rejected. Author approach, contact, release, and body stance explicitly for hugs, handshakes, holding hands, passing objects, pushing/pulling, petting and other interactions. Shared reachable target paths synchronize limbs without recursive constraints. A simple direct handshake is numerically tested; arbitrary two-body choreography and collision-free interactions are not guaranteed.

All full-weight contact samples are checked after constraints against actual final numeric pose. Tolerance violations produce a diagnostic and fail strict inspection. Partial-weight transitions are reported separately. Full-weight constraints too short to occupy a rendered frame are flagged. Reference validation combines motion diagnostics with native camera and collision checks. Reference mode permits only the existing explicit, evidence-based `qc_waivers` process; do not waive a real error to obtain an export. Native `make_video.py check` reports motion failures; native `bounce/run.py` blocks final rendering with unresolved motion residuals. Preview rendering can still be used for diagnosis. Existing checks are AABB-based and do not certify mesh intersections, full collision avoidance or finger contact.

### 3. Gaze and grip

`gaze` uses the same target forms and blend envelope, plus optional `turn_limit` (0–180 degrees) and `nod_limit` (0–90). Head rotation follows the target direction with limits; eye gaze and facial tracks remain independent. Use it for conversations, pet interactions, object attention and reaction timing.

`attachments` picks up a uniquely named stationary native library prop, follows a hand and holds the release position for the rest of that beat. `offset` is world-space; `grip_offset` is in the limb's local axes, relative to the distal endpoint. Default `orientation:"upright"` keeps an upright prop with actor yaw plus optional `yaw`; `orientation:"hand"` follows the limb's full orientation with an optional local XYZ Euler `rotation` in degrees. Blender receives a normalized, sign-continuous quaternion path for hand-oriented props. Example:

```json
{"actor":"hero","limb":"right_hand","prop":"cup","at":0.4,"until":1.4,"grip_offset":[0,0,-0.1],"orientation":"hand","rotation":[0,0,90],"tolerance":0.2}
```

Position snap at pickup is measured and flagged if it exceeds tolerance. Place the prop at the reviewed grip pose before pickup; orientation changes at pickup are not automatically smoothed, so align the initial orientation. For a phone or any content-bearing device, manufacture the actual managed prop with measured attachment anchors (`VISUAL_FABRICATION.md`), bind the named prop with `attachments`, and author the grip/interaction pose. Its `display_tracks` uses canonical frames, independent of the local attachment time. Align the measured prop offset and orientation; the anchor registry is not an automatic grasp solver. Simple supported hand items and explicit native prop paths remain available for other object travel. Current attachment system supports one pickup/release per named library prop per beat; no automatic hand-off or rigid-body throw after release. For subsequent beats, carry forward the released pose explicitly. A target that refers to an attached prop in the same beat is rejected to avoid dependency loops; use the hand or independent trajectory. Ensure prop visibility during the intended interval. Verify actual grip fit in rendered frames.

### 4. Articulated Roblox dog

Use the native `turkeys` creature list and a dog style. The dog performance is a Roblox-adapter creature provider (`roblox_adapter/creature_motion.py`); story tools load it automatically, and a core-only process refuses animal tracks rather than rendering a frozen dog. Motion engine binds eight independently animated joint pivots (four rigid legs, head, two ears, tail) plus a body pivot. The optional articulated rig retains the original native dog geometry at rest, supports the existing coat/marking/collar palette, and does not alter the native unanimated dog. A basic contact-grounding calculation uses the actual rigid leg, paw and body boxes. It is not full four-legged IK or precise terrain collision. The dog root path remains authored; use native `walk` waypoints or reference `reference_path` with the exact time/position/yaw/height. Animated native dogs no longer receive the old turkey waddle bob/rock. Explicit reference paths are preserved, including authored pitch and height. A `jump` clip lifts the dog body; avoid double-counting the lift in its root path. Gait speed and displacement must be coordinated manually to avoid foot sliding. Dog scratching/barking are stylized pose actions, not collision-aware scratching or jaw articulation.

```json
{"animal":"rusty","action":"walk","at":0,"until":1.5,"cycles":3,"fade_in":0.1,"fade_out":0.1}
```

Actions: `idle`, `walk`, `run`, `sit`, `lie`, `jump`, `scratch`, `bark`, `look`, `wag`. Other native insects and creatures use native controls. Dog animation is sampled at the chosen output FPS, serialized to `dog_pose` and read directly by the Blender prop renderer. Verify actual Blender animation and fit.

### 5. Dialogue and audio-driven cues

character engine's layered facial textures and explicit emotion tracks remain available. Motion engine can merge **reviewed per-actor phoneme intervals** with existing emotion/blink/gaze keys. `motion.dialogue` expects `{"actor":"hero","phonemes":[{"start":0.1,"end":0.2,"phoneme":"M"}]}`. Use ARPAbet with optional lexical stress (e.g. `AY1`), supported IPA single phonemes, or provide explicit `viseme` instead of `phoneme`. Unknown or overlapping intervals are rejected. Gaps close the mouth. The 8 existing viseme states are used; alignments are not altered or inferred. Managed layered-face assets are required, and a competing explicit facial viseme track is rejected. Multiple speakers can each have their own aligned track, but a mixed soundtrack is not automatically separated or diarized. Use reviewed external phoneme alignment or existing native word-time approximations as appropriate.

`audio-energy` extracts a requested authorized audio interval using FFmpeg without changing the source. It outputs a per-frame RMS envelope and simple active/rest mouth candidate keys, with one-frame noise suppression. This is a coarse timing aid only. It does not identify speech in a mixed soundtrack, distinguish speakers, identify phonemes, or guarantee lip sync. Use isolated dialogue and review; prefer true phoneme alignment for finished lip-sync. `motion_studio.py phonemes` converts reviewed alignment to mouth keys. The reference render pipeline still preserves the authorized original audio samples and does not mix in new voices or effects. Do not use `vo_prep.py` retiming for reference-audio preservation.

## Acceptance checklist

1. Run cinematic and character acceptance commands and `python motion_studio.py smoke` on a Blender-enabled computer.
2. Inspect the actual 36 frames from the motion engine acceptance fixture: R6 grip, facial changes, gaze, dog resting geometry, articulated legs/tail/ears, correct grounding and camera. These are test frames, not a finished film.
3. Run a native script clip and a real reference recreation; author scene-specific motion and ensure the frame count and soundtrack match the reference. Run `motion_studio.py inspect ... --strict` and native checks. Review actual preview before final render.
4. Check foot sliding, ground contact on stairs/furniture, hand fit, body/garment intersections, camera occlusion, grip rotation, facial timing, dog gait and release continuity. Automated residual checks and mocked construction tests do not prove visual quality.
5. Review reference rights before using its soundtrack and story. Preserve existing user assets and identity manifests.

See `ACCEPTANCE.md` for local acceptance. The standard R6 motion layer does not supply geometry-based facial rigs, R15 elbows/knees, full-body multi-contact optimization, automatic motion capture/FBX retargeting, arbitrary animal rigs, automatic phoneme inference or diarization, mesh-level collision guarantees, or completed Blender visual acceptance. Separately authored native rigs may expose reviewed skeletal/shape actions; use their actual registered controls, not R6 proxy channels (see `NATIVE_AUTHORING.md` and `STUDIO_CONSTRUCTION.md`). Procedural hair/clothing dynamics and environmental effects are described in `PHYSICS_README.md`. Reference analysis and production review are described in `PRODUCTION_README.md`; fully automatic staging is not implemented.

## Reconstructed motion

The integrated authoring controller can compile complete calibrated world landmarks into native R6 tracks and calculate explicit external armature actions. See [motion reconstruction and skeletal rigging](SYSTEM_TOOLS.md#motion-reconstruction-and-skeletal-rigging). Optional model inference and Blender export require local acceptance.

### Functional objects and changing information

A held fabricated phone or document needs the actual registered prop and supported attachment, measured hand/anchor orientation, gaze/contact behavior and canonical display states when applicable. Do not use a symbolic implicit phone action to stand in for a required device. Author state changes separately from physical action, match their T13 intervals to the production clock, and inspect grip, contact, readability, state changes and cuts on actual encoded footage. The native schedule does not infer touchscreen gestures or automatically solve grasp.
