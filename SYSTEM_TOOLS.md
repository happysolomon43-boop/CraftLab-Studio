# Studio authoring and isolated production

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The authoring controller is available through `python production_studio.py tools --help`. It publishes native data contracts rather than a second independent rendering pipeline. Direction and asset generation remain review-gated; no tool marks a visual review as approved.

## Isolated runtime

Create one independent runtime per production when different jobs need to modify shared assets, settings, or set definitions. A runtime includes the renderer, local asset library and Python source, with independent file bytes (not symlinks/hard links). It excludes unrelated clips, transient caches, `keys.env`, `.env` and render output under `bounce/out`. A selected clip is copied completely, including its evidence and checkpoints; explicitly select its hybrid visual sibling as well. Global registered assets, including registered visual references, are copied; only share the runtime with people allowed to see those assets. Check `settings.json` for sensitive values before copying or sharing. Store keys in the environment or a separately configured `keys.env`.

```sh
python production_studio.py tools workspace ../episode_workspace
cd ../episode_workspace
python production_studio.py prepare script episode01 /absolute/path/to/script.txt
```

For an existing hybrid project:

```sh
python production_studio.py tools workspace ../episode_workspace --project episode01 --project episode01_visual
```

The workspace destination must be outside the source tree and must not exist. Publication is reserved and staged, checks all copied hashes against pre/post source inventories, rejects symlinks and fails if the selected project is active. Do not edit the source during copying. The workspace is not a sandbox for untrusted code; it is an independent data/runtime tree. Run all production and asset commands **inside the workspace**. Same-workspace projects still share the local asset registry; avoid simultaneous modifications to it during rendering. Copied evidence remains subject to current fingerprints and all registered acceptance checks. Copies do not automatically synchronize their changes back to the original. Select assets deliberately when publishing new versions.

Unified initialization reserves both hybrid names and removes its own incomplete new directories on failure. JSON writes use unique temporary files, fsync and atomic replacement. Declarative set publication reserves the set identity and commits the registration JSON last. Forced termination can still leave reservations; verify the owning process is dead before removing any lock. Keep shared registry writes isolated; low-level operations may not participate in every controller lock.

`settings.json` validates voice options, executable field and render jobs (integer 1–8). `voice.allow_fallback: false` prevents switching voice providers after failure; default `true` permits the configured fallback. The unified preview, final and batch commands derive default concurrency from `render_jobs`; an explicit `--jobs` overrides it. Use one job for memory-intensive cinematic rendering. Use explicit bounded concurrency for native rendering. Blender lookup accepts an executable path or PATH command and checks that it is executable. `doctor` and `smoke` remain required environment checks.

## Intelligent direction

Prepare a project with the regular unified CLI. Create a JSON cast mapping, e.g. `{"leo":"red","mia":"mia"}`, then:

```sh
python production_studio.py tools direct episode01 --cast cast.json
```

The offline planner uses bounded script rules for native location names, role mentions, simple actions and initial camera/staging choices. It keeps exact narration and inherits the previous scene location and roles where the text has no new recognized ones. It handles simple negation and quoted-action exclusions, but does not reliably understand arbitrary narrative semantics or complex motion. `director_draft.json` binds the proposal to the source plan hash and labels review as required. This command creates a draft only. Incorporate reviewed ideas into the registered production design and creative score; use `apply` with exact bindings. The plan validator refuses unknown assets, unplaced actors, unsupported actions/camera data and changed narration or reference frame boundaries. Only a deliberately narrow native action subset is accepted by the director; richer native actions can be authored after review.

A configured OpenAI-compatible chat-completions endpoint can supply richer semantic suggestions within that same strict output contract. For references, pass `--images` to include selected shot evidence frames (maximum 24 images). For hybrid projects, images are taken from the separate visual evidence project. The provider receives the script/plan and inventory and, if enabled, images. It cannot approve its own output. The model must return a JSON object in the message content. Model endpoints are user-supplied; no weights or credentials are included. HTTPS is required except for loopback HTTP. Redirects are refused. Do not use this path without permission to transmit the source material.

```sh
python production_studio.py tools direct episode02 --endpoint https://YOUR_HOST/v1/chat/completions --model YOUR_MODEL --key-env DIRECTOR_API_KEY --allow-external --images
```

The loopback HTTP interface is tested; a real external model's interpretation and image support require local acceptance. After applying a reference draft, regenerate the evidence review template and inspect all cuts and actual frames. No evidence observations or approvals are automatically certified.

## Motion reconstruction and skeletal rigging

All reconstructed world landmarks use a right-handed common coordinate system, X/Y horizontal, Z up, in studs. A native R6 actor faces +Y at yaw zero; anatomical left is negative X. For a separate armature action, supply landmark coordinates in the same armature-space basis as the authored rest matrices.

1. **Pose evidence**: `python production_studio.py tools pose source.mp4 model.onnx landmarks_2d.json --size 192 --layout nchw --normalization unit`. Supply a compatible single-person MoveNet-style ONNX model that accepts float RGB input of the specified dimensions/layout and produces 17 `[y,x,confidence]` output triples. Choose `--normalization raw` for float 0–255 input. `--stride` and `--max-frames` limit processing. Output is pixel coordinates and nominal-FPS timestamps, not world motion; use constant-frame-rate video. The actual ONNX model is optional and not bundled or acceptance-tested. Stylized characters may be poorly detected. Inspect confidence and identity; do not use 2D landmarks as 3D coordinates.
2. **Calibrated reconstruction**: `python production_studio.py tools triangulate multiview.json world_landmarks.json`. Recipe has `cameras` mapping IDs to 3×4 pixel projection matrices, `frames` with increasing `time` and `joints` mapping each joint to camera observations `[x,y,confidence]`, optional `min_confidence` (default .5) and `max_error` (default 3 pixels). Synchronize and undistort camera views before creating observations. Weighted DLT rejects insufficient views, degeneracy, negative depth and excessive reprojection error. Missing points are reported, not guessed.
3. **Native motion**: `python production_studio.py tools apply-motion episode02 0 hero world_landmarks.json`. Beat indexes are zero-based. Required joints are left/right shoulders, wrists, hips and ankles. Provide complete start/end samples at 0 and exactly the beat duration. The tool derives planar root translation and heading, and rigid limb directions using the selected character's actual rest endpoint geometry. Root height remains native ground behavior; elbows/knees and inferred axial twist are not reconstructed. Conflicting existing actor motion is rejected; output is a native `motion.tracks` entry and resets review. Missing joints require explicit correction.
4. **Articulated retargeting**: `python production_studio.py tools retarget world_landmarks.json rig.json action.json`. `rig.json` defines `bones` in parent-first order; each bone includes `name`, optional `parent`, `from`, `to`, and a proper 3×3 `rest_rotation` (column Y along the bone). Hierarchical quaternion deltas align rest directions to landmarks, preserving parent/child relationships and quaternion sign continuity. Missing parents propagate to children. Root translation, twist, skinning and constraints are not inferred. `rigging_engine.solve.two_bone_ik` also provides an explicit-pole analytic two-link solution with reachability feedback.
5. **Blender action export**: `python production_studio.py tools rig-action character.blend Armature action.json animated.blend --fps 30`. The explicit armature's parent graph and rest orientation must match. Existing animation on the named armature is cleared in the **new output file**, then the computed quaternion keys are installed. Source BLEND is unchanged. The external armature workflow supports explicitly mapped R15-style/custom skeletons, but native articulated characters may also be registered and bound to a staged classic proxy (see Advanced authoring). This requires a prepared compatible skinned rig and explicit action; it does not generate a rig automatically. Verify the exported action in actual Blender.

## Physical interaction

Use the existing beat `physics` object, adding `collisions` (list of groups). Each group has `bodies`, optional `gravity`, `floor`, `restitution`, `friction`. Bodies name existing stationary library props and provide `radius`, `mass`, `velocity`.

```json
{"collisions":[{"gravity":0,"restitution":1,"friction":0,"bodies":[{"prop":"cup_a","radius":0.5,"mass":1,"velocity":[4,0,0]},{"prop":"cup_b","radius":0.5,"mass":1,"velocity":[0,0,0]}]}]}
```

Place `cup_a` and `cup_b` in the beat's native `props` list with unique names and nonoverlapping proxy spheres. The solver runs deterministic substeps, resolves pair impulses using mass and restitution, corrects overlap, and clamps floor support. It emits native per-frame prop paths and a collision report. Named prop positions are bottom anchors; simulation uses their radius to convert to proxy centers. Maximum 32 bodies per group, radius at least .05 studs, velocity components at most 100 studs/s. Different collision groups do not interact. Conflicts with explicit prop paths, pickups, contacts and independent rigid motion are rejected. Select proxy radii to match the intended geometry. The original `collisions` mode is translation-only. For angular dynamics, pinned cloth and evaluated simulation sequences see [Advanced authoring](ADVANCED_AUTHORING.md).

## Procedural worlds

World recipes publish real reusable native sets. Use [Environment Atelier](ENVIRONMENT_ATELIER.md) for built locations: `kind: architecture`, measured wall openings, named finishes, fitted component assemblies, functional zones, published graphics and route evidence. `python production_studio.py tools world-inspect --recipe RECIPE.json` compiles without publication; `tools world-inspect --set ID` checks the published set. Simple seeded worlds remain useful when their actual shapes suit the location. Example `world.json`:

```json
{"name":"neighborhood_01","kind":"street","seed":42,"width":48,"depth":64,"density":0.8}
```

```sh
python production_studio.py tools world world.json --output generated_set.json
```

Basic types: room, corridor, street, forest, courtyard. Modular district, floorplan, terrain and ground routes are covered in [Advanced authoring](ADVANCED_AUTHORING.md). Width/depth 16–120 studs, density 0–1. The seeded builder assembles stylized ground, walls, facade bands, modular structures, lights, trees or street markings around a central stage. Its decorative window bands are not structural openings; use an architecture recipe whenever the opening, glazing or location-specific design matters. Native set publication installs geometry and metadata in `bounce/render/setlib/`; the next process can select the generated name in `plan.json` or `reference_plan.json`. Geometry is stylized and bounded. Additional modular layouts and ground navigation use explicit recipes. Verify the actual set render and staging, especially camera clearances and character navigation.

## Visual reconstruction

`python production_studio.py tools foreground input.png cutout.png --tolerance 30` initializes GrabCut from a relatively uniform image border and produces an RGBA cutout. A nonuniform border, absence of foreground seeds or no recovered foreground is a failure. Use reviewed masks and native region projection for challenging backgrounds.

`python production_studio.py tools hull hull.json hull.obj --report hull_report.json` intersects calibrated silhouettes in a bounded voxel volume and exports exposed faces as a triangulated OBJ in Blender Z-up coordinates. The recipe contains `min`, `max`, `resolution` (8–64 voxels per axis), and `views` (2–16 entries of `mask`, a relative image path, and 3×4 `projection`). Grayscale masks or alpha channels encode foreground above 127. The mesh can be registered in the native external asset library using `--register ID --license TERMS --author NAME --source ORIGIN`. The user must have appropriate rights. An accepted registered mesh is placed through the beat's `physics.assets` field. Voxel surface fidelity is finite; it does not recover invisible concavities, textures, clothes or semantic parts. Inspect and clean the mesh as needed. Existing UV projection and managed identity/wardrobe tools remain available.

## Native visual fabrication

Use the same visual command family for structured graphical layouts, exact content, native rigid assemblies, optical materials and canonical functional programs. `visual fabrication-frame RECIPE SURFACE FRAME OUTPUT` inspects the actual evaluated composition. `visual fabrication-tracks ASSET` returns its immutable display schedule for named beat placements. The authoring contract and complete instrument example are documented in `VISUAL_FABRICATION.md`.


`python production_studio.py visual fabricate-art RECIPE.json OUTPUT_DIR` composes licensed typography, graphics and imagery. `visual photograph RECIPE.json --validate-only` builds the native still without Blender; omit the flag to render and publish, then use `visual photograph-inspect ASSET` for the exact source dependencies and revision. `visual fabricate-prop RECIPE.json` maps graphics to named rigid surfaces, optional display states and measured attachment anchors; `visual fabrication-inspect ASSET --replay` verifies the retained resources, composed pixels and mapping. See [Native visual fabrication](VISUAL_FABRICATION.md) for exact recipes and placement, including canonical display timing. Prepare assets before coordinated sealing.

## Dialogue and audio performance

`python production_studio.py tools dialogue dialogue.json speech.wav speech_report.json` renders multiple explicitly timed speech stems on one 48 kHz sample clock. Each segment names an `actor`, relative `file`, `at` (seconds), optional `gain_db`, `pan` (-1 left to 1 right), and optional `phonemes` with source-local `start`, `end`, `phoneme` or explicit `viseme`. The recipe has `duration` (maximum 600 seconds) and `segments`. Stems can overlap for different speakers; overlapping same-speaker intervals are rejected. Output has stereo pan, resampling, short boundary fades and peak limiting. The report contains source and result hashes, sample positions, and absolute phoneme times. Input stems are not generated automatically.

For optional local PocketSphinx forced alignment, run `python production_studio.py tools align speech.wav transcript.txt alignment.json`. It decodes audio to 16 kHz and uses the installed decoder acoustic model/dictionary to align the supplied text before phoneme scheduling. Install PocketSphinx from requirements; validate recognition and pronunciation. The actual optional aligner was not exercised in the verification environment. Its output `phonemes` can be supplied to the corresponding dialogue segment.

`python production_studio.py tools apply-dialogue episode02 speech_report.json` applies beat-local phoneme tracks to placed managed layered-face characters, without modifying soundtrack. In script/hybrid mode, add `--audio speech.wav` to add the exact hash-matched stereo dialogue layer to the native narration mix; reference mode explicitly refuses audio replacement and keeps original soundtrack integrity. The report duration must match the production frame clock within one frame. Existing same-role dialogue tracks conflict rather than silently overwrite. The native mixer reads the optional stereo layer, mixes it with existing narration/music/SFX and masters the result through FFmpeg. Existing narration remains authoritative. Multi-stem assembly and alignment-assisted facial performance are supplemented by time-varying stereo, enrolled speaker candidates and two-source stereo separation in [Advanced authoring](ADVANCED_AUTHORING.md). These are not general diarization, mono separation, voice cloning or neural emotion inference.

## Required acceptance

Run the original acceptance harnesses in `ACCEPTANCE.md`. In addition, exercise the actual external model on authorized footage, verify the supplied ONNX model's preprocessing and outputs, inspect multiview calibration, render the exported armature action in Blender, render a native reconstructed-motion shot, inspect collision and generated-world renders, inspect silhouette mesh placement, and listen to the mixed dialogue and inspect facial timings. The system tests cover local computations and native baking, not those real-world visual or external-model requirements.

## Additional authoring interfaces

Use [Advanced authoring and reconstruction](ADVANCED_AUTHORING.md) for semantic evidence, generated skeletons and skin weights, garment fitting, articulated phoneme animation, automatic track association and foot-contact candidates, cloth colliders, height and crowd paths, model-specific segmentation and mono separation, texture repair, material evidence and room-response mixing. Run `python production_studio.py tools --help` for the complete command list. All generated data remains review-gated.

### Character Atelier

`tools rig-anatomy RIG REVIEW.json` registers reviewed source-bound material, UV and attachment mappings. `tools atelier-inspect ASSET` inspects the chosen foundation, components, and source bindings of a managed character. Use `character_studio.py build RECIPE.json` with `atelier` intent and the usual cast IDs, not a second placement operation. See [Character Atelier](CHARACTER_ATELIER.md) for the contracts and remaining Blender acceptance.

## Cinematic Atelier

For ordinary creative direction, follow `CINEMATIC_ATELIER.md`. The production controller and coordinator support `direction.kind: creative`, source-bound creative scores, source-preserving scene grouping, exact internal cut timing, motivated sound and optical edit finishing, and rendered creative review in addition to technical review. The legacy town-story profile is opt-in only. Apply the native capability and review requirements for the registered design.

## Construction and exact content inspection

The `tools world` and `tools world-inspect` commands accept the measured `forms` and constrained `dressing` recipe fields documented in `ENVIRONMENT_ATELIER.md`. `inventory --query` exposes artwork layers, state and architecture evidence; use the actual revision descriptor and exact `content` assertions from `VISUAL_FABRICATION.md`. The native renderer and creative review enforce the material/frame receipts and actual review coverage.

### Architectural video reconstruction and fitting

`tools world-reconstruct VIDEO EVIDENCE --start A --end B --step N --span-studs S [--focal-px F --roi X Y W H --thickness T --material FINISH]` estimates static scene feature correspondences, camera poses and visible surface candidates with local OpenCV/SciPy. Use decoded frames from one translating shot. `tools world-fit RECIPE EVIDENCE OUTPUT --patch ID [--patch ID ...] --rotation RX RY RZ --translation X Y Z --scale S --review "actual reviewed alignment" [--source VIDEO]` verifies source/evidence, applies a uniform 3D transform, and checks the architecture recipe including routes. It is not a render, automatic approval or dense reconstruction. The report distinguishes estimated topology/scale and authored closure; see `ENVIRONMENT_ATELIER.md` for exact limits.

### Native worker capacity

Headless Blender work shares a local worker pool across Studio workspaces. The default is one native worker to avoid overlapping memory-intensive renders and authoring operations. On a host with sufficient memory, set `STUDIO_NATIVE_WORKERS` to the same integer (1–8) for every Studio process. `--jobs` controls shot scheduling within that capacity. `STUDIO_NATIVE_WAIT_SECONDS` sets the queue budget independently of an operation’s execution timeout. Inspect memory availability before increasing concurrency. Interactive Blender sessions and independently launched applications consume resources outside the pool.


### Frozen regression

`python production_studio.py regression ARCHIVE OUTPUT` discovers every test
suite in the exact Studio ZIP. Each suite runs in a separate fresh extraction.
Repeat `--suite tests_NAME` for a focused selection; `--timeout` bounds each
suite in seconds. The report retains archive and runtime fingerprints, test
counts, skipped tests, log hashes, completion and archived source/document
integrity. A selected subset is not comprehensive regression. Tests with
failures, skips, timeouts or source changes do not qualify for comprehensive
certification. No regression report grants production acceptance.
