# Private Starter Rig integration

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

This is an opt-in visible-character backend for the existing native production system. It does not replace the native R6/managed character library, procedural identity generation, motion layers, world engine, dialogue clock, coordinator, or review gates. No story template or content-pattern change is involved.

## Packaging and permissions

- `Roblox_Reference_Studio_Latest.zip` is a **private, personal production installation** containing the user's seven original Starter Rig Blender files and 382 original HD face PNGs. Do not redistribute, sell, publish to GitHub, or include this archive in a public application distribution. The supplied rig README permits personal and commercial use and restricts redistribution/resale; the separate face collection's rights have not been independently established. The actual source README text and source SHA-256 values are retained in the private manifest.
- `Roblox_Reference_Studio_RRS.zip` contains the same integration code, native production assets and tests but excludes `assets/private_starter` entirely. Install authorized local packs with the command below. This exclusion addresses the supplied Starter Rig and face collections only; it is not a blanket redistribution clearance for all other assets.
- No third-party add-on code is installed or executed. Blender invocations use `--disable-autoexec`; original constraints and valid Blender drivers are retained rather than enabling arbitrary source scripts. Unsupported external dependencies or invalid evaluated drivers fail explicitly. Keep the private library out of source control and any distributable runtime or project archive.

## Installed rig identities

The IDs `blocky`, `robloxian_2`, `boy`, `girl`, `man`, `woman`, `superhero` refer to the supplied original Blender files, not substitute meshes. Each has a verified source hash, expected collection and armature identity. Every source file contains the six named primary bone channels (`Lowertorso`, `Head`, `Upperarm.L/R`, `Upperleg.L/R`) and matching pose channels, according to the offline binary record inspection. That inspection does not evaluate constraints, deformation, animation, or visibility. The adapter handles variant-specific switch names: Blocky leg settings, Foot Settings in 2.0/Boy/Girl/Superhero, and full Left/Right Arm/Leg Settings in Man/Woman. Toe IK is explicitly inspected on the six non-Blocky rigs.

Optional extra FK controls are considered only when present and measured responsive, including upper torso, lower arms/legs, hands, feet, toes and source-specific finger/thumb channels. All three rotation axes must respond and sampled visible geometry must move before a control is accepted. Source IK/FK drivers are retained; playback uses calibrated FK. Arbitrary IK goal control, independent per-finger axis-limited drivers, true hand/foot contact, and unrestricted full-skeleton retargeting are not certified. 

## Install and inspect

Run from the extracted studio root. Use actual supplied ZIP paths. In the private edition skip installation because the assets are already installed.

```sh
python production_studio.py tools starter-install "/path/to/Roblox Starter Rigs v1.2.zip" "/path/to/Roblox HD Faces.zip" --private-use
python production_studio.py tools starter-audit
python production_studio.py tools starter-catalog --output ../starter_catalog.json
python production_studio.py tools starter-face-sheets ../private_face_review
```

The audit verifies each stored original hash. The catalog lists all face IDs and unreviewed filename suggestions; these suggestions are not image-based emotional classifications. The review sheets show the real images and have a numbered index mapping each tile to the stable ID and original hash. Keep these sheets private, too. A private installation is not automatically a calibrated animation library.

## Calibrate a new or changed rig using Blender

Install a compatible Blender version and configure the executable using the existing studio setup. Run `starter-probe` separately for each of the seven IDs, choosing a new output path:

```sh
python production_studio.py tools starter-probe blocky ../blocky_probe.json
```

The probe appends the source collection in an empty Blender scene, inspects visible meshes and image nodes, removes source animation actions, preserves control constraints, tests both values of the identified limb/toe settings, rejects residual active IK or invalid drivers, measures neutral mesh bounds, samples local rotations about all three axes, and measures corresponding evaluated mesh motion. A probe that fails is diagnostic evidence, not a valid profile. It does not silently choose an arbitrary FK polarity. Review the original rig's actual neutral pose, forward direction, materials and image node paths in Blender before preparing the profile. Only a human/authorized visual reviewer can approve the calibration. The numeric probe does not decide which face node is semantically correct.

The review JSON has these fields (the example is deliberately **not an approval**):

```json
{
  "reviewed": false,
  "notes": "",
  "forward_yaw_degrees": null,
  "face_target": null,
  "expressions": {}
}
```

After inspecting real Blender results, set `reviewed` true, document the evidence, specify the measured source-to-native yaw in degrees, and optionally choose the exact `face_target` object, material slot number and nested node-name list from `image_nodes`. A non-null face target requires an explicit reviewed `neutral` face ID. Map other native moods and `viseme:a`, `viseme:e`, `viseme:o`, `viseme:u`, `viseme:m`, `viseme:f`, `viseme:l` as needed. The values are real catalog IDs, not filenames or arbitrary texture indexes. Missing authored mapped moods or visemes are rejected instead of pretending the required performance is present. Whole-face texture swapping is discrete, not a deformable independent eye, mouth and brow rig; independent gaze, blink, strength and emotion/viseme layering are not reproduced by this backend. If no appropriate mouth textures exist, keep the existing native layered face or use another verified facial system rather than approving an inaccurate map.

```sh
python production_studio.py tools starter-profile blocky ../blocky_probe.json ../blocky_review.json
```

This publishes a local source-bound profile. Review each rig independently. Profile registration does not grant any visual production approval. Recalibrate after changing the source asset or moving to a Blender version without matching verified evidence; preserve the previous profile separately before installing a reviewed replacement. Existing cached renders and review signatures depend on the installed asset/profile bytes.

## Native production use

Native cast entries remain real registered classic/managed character IDs for staging, collision proxies and camera framing. A Starter Rig placement replaces the visible mesh for that actor only. The source rig retains its own appearance; the hidden proxy's clothes, hair and accessories are not automatically transferred. The native generator remains available in the same scene and across the same production.

For a persistent cast assignment, create a local JSON file containing role-to-rig IDs, e.g. `{"hero":"blocky","parent":"woman"}` (roles must exist in the production plan). Then:

```sh
python production_studio.py tools starter-cast my_project ../starter_cast.json
```

This validates all placed beats in memory, binds the selected rig to each placed instance of that role, preserves the authoritative clock and other actors, and atomically publishes the plan with affected visual reviews invalidated. The same mapping may be declared as `starter_cast` in a coordinator recipe; it executes after native clock/motion/routes and before dialogue and quality review. A role may instead use per-beat `starter_rigs` entries (`beat`, `actor`, `starter`, optional `scale`, `controls`, `face_keys`). Do not combine persistent and per-beat rig selections for the same actor or another articulated override. The inventory exposes `starter_rig` entries with calibration status; an external agent can select a reviewed rig through these typed tools. Raw automatic vision does not yet independently choose or calibrate Starter Rigs.

For one beat, create a placement JSON `{"starter":"blocky","scale":1.0}` and run:

```sh
python production_studio.py tools starter-apply my_project 0 hero ../placement.json
```

`scale` is relative to the hidden native proxy height and bounded to 0.5–2.0. Optional `controls` is a mapping from reviewed extra bone names to `[beat-local seconds, [w,x,y,z]]` unit quaternion keys. Optional `face_keys` is an explicit list of `[beat-local seconds, face_id]` keys. Both start at zero and must stay within the exact beat clock. An explicit whole-face track cannot coexist with semantic facial tracks. Native primary motion and root translation/yaw remain authoritative; native gestures, travel and authored compatible motion tracks are baked on the same clock. The renderer conjugates native Euler rotations into the reviewed neutral bone axes and keeps quaternion signs continuous, interpolates extra keys, and normalizes the source visible mesh to the native proxy height. Each actor gets its own rig and face material instance. Native pose/face timing is not reinterpreted or retimed from audio.

The renderer evaluates the actual visible mesh minimum each canonical frame and applies bounded vertical grounding using native ground-weight and authored root height. This is **not** horizontal foot-lock/IK, hand attachment or body-collision accuracy. The pre-render camera and contact diagnostics still use the proxy. Direct proxy held-object, contact/attachment or component secondary-physics operations targeting Starter Rig geometry are rejected. The existing native actors keep those capabilities. Review clothing, framing, floor contact and dialogue after real rendering. The renderer reports exact source/profile/face hashes, frame coverage and measured ground corrections; native preview/final/still operations reject missing starter renderer evidence.

## Calibration and acceptance

Latest includes private control profiles for all seven bundled Starter Rigs, measured and rendered with Blender 4.3.2 and 5.0.0 on Linux. Blender 5.0.0 uses version-specific probe evidence while keeping the same rig, control profile, and Rig Anatomy mapping. Direct Starter placement supports the measured body controls and retains the original face and materials. Latest also includes matching Rig Anatomy profiles and measured wardrobe maps for Character Atelier. Blender verified texture transfer, layered face replacement, and rigid head attachments for every bundled rig. Grip and sole placement is a separate Contact Craft calibration. RRS users can calibrate a licensed local copy using the steps above. Keep private source assets and derivatives within their authorized terms.
