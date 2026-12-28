# Advanced authoring and reconstruction

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

All commands run inside the isolated runtime. Use `python studio_tools.py --help` for the unified CLI. Assets are versioned and hash-bound; changes require the normal review and production verification. Work only with authorized source material. Neural weights, prepared rigs and prepared simulation files are external inputs, not bundled dependencies.

## Direction and continuity

The local director recognizes a bounded vocabulary of actions and locations, preserves prior same-set actor marks and excludes simple negated or quoted actions. The optional authorized multimodal endpoint receives up to 24 reference evidence images, the plan and inventory. Its proposal is validated against the native action and camera contract; it cannot change narration, reference boundaries or approvals. `tools continuity PROJECT REPORT.json` reports same-set placement jumps, wardrobe changes, overlap, tight group framing and out-of-stage actors. Reports are evidence, not automatic correction or visual approval.

## Articulated characters and facial shapes

1. Prepare a trusted Blender file containing one self-contained collection of meshes, empties and an explicitly named armature. Pack image textures. Remove constraints, object drivers and shape drivers. Geometry must be skinned, scaled for the native world, and use an origin compatible with the native actor's torso-height root. Classic proxy bounds still control framing and contact calculations.
2. Generate a `skeletal-action/v1` document using `tools retarget LANDMARKS.json RIG.json ACTION.json`. The bone graph must be parent-first and match the source rig's local rest rotation matrices; every frame must include every mapped bone, with normalized WXYZ quaternions. Times are seconds, increasing from zero, and the action must cover the entire beat. Finger bones are supported when explicitly mapped and included in the source armature; automatic finger tracking is not supplied. A skeleton and proximity-weighted skin can be built from a named rest-landmark graph as described below.
3. Optionally supply `shape_tracks` in the action: `[{"object":"Face","shape":"Smile","keys":[[0,0],[0.5,1],[1,0]]}]`. Each existing named shape key receives values in 0–1, starting at time zero. Source shape animation is cleared. This is authored facial performance, not inferred facial muscle motion.
4. `python studio_tools.py register-rig actor_v1 model.blend action.json --collection Character --armature Armature --license TERMS --author NAME --source ORIGIN`
5. `python studio_tools.py apply-rig PROJECT 0 hero actor_v1 --scale 1`

The beat's `articulated` mapping uses `{"hero":{"asset":"actor_v1","scale":1}}`. The native renderer installs the registered rig under the native actor's root and hides the classic visible proxy. Native face, held-prop and advanced body overlays that conflict with that mapping are rejected. A rig action is beat-local, not automatically retargeted across multiple scenes. Inspect real Blender skinning, root alignment, shape timing and object visibility before acceptance.

## Motion evidence

- `tools tracked-pose VIDEO MODEL.onnx TRACKS.json OUTPUT.json`: explicit role-to-track mapping, each role containing samples with `source_frame`, normalized `[x,y,w,h]` box, and optional `status:"lost"`. An evidence-track report with role, source SHA-256 and samples is also accepted. Lost samples remain missing. The local model must follow the same MoveNet output and input contract as `tools pose`. Model-specific layout/normalization options are available.
- `tools monocular RECIPE.json LANDMARKS.json`: calibrated 3×3 `intrinsics`, 3×3 camera-to-world `camera_rotation`, `camera_center`, named `root`, `bones` entries `{a,b,length}` and timed frames with `root_depth` and `joints` mapping names to `[pixel_x,pixel_y,confidence]`. Supply consistent length units and Z-up world coordinates. The estimator fits ray depths to bone constraints and rejects inconsistent frames. Root depth is authored, not observed; occluded or ambiguous motion is not recovered uniquely.
- `tools refine-motion LANDMARKS.json CONTACTS.json OUTPUT.json`: contacts are a list of `{joint,start,end,anchor:[x,y,z]}`. Whole-skeleton translation preserves bone lengths while reducing authored planted-foot drift; contradictory anchors are refused. `--maximum` bounds translation.
- `tools motion-evidence LANDMARKS.json REPORT.json`: measured planar speed and joint-position gesture evidence, not general action or emotion recognition.
- Existing `tools apply-motion` consumes complete compatible world landmarks for native classic rigs; `tools retarget` consumes compatible landmarks for mapped articulated rigs. Review all inference and contact edits.

## Physical motion and simulations

Use native beat `physics` entries alongside existing effects and prop paths.

- `rotating`: same named-prop body shape as `collisions`, with radius, mass, velocity, optional angular velocity and group gravity, floor, friction and restitution. Rotational inertia is spherical; contact impulses generate native position and quaternion tracks. It does not simulate arbitrary mesh collision shapes.
- `cloth`: e.g. `[{"name":"banner","origin":[0,0,5],"size":[2,3],"rows":5,"cols":5,"wind":[0,4,0]}]`. Pinned position-based sheet, structural/shear/bend constraints, floor and optional static or keyframed spheres and optional non-neighbor vertex self-contact. The native renderer updates mesh vertices for each frame. Not a continuous triangle-level garment/body or self-collision solver.
- `mesh_caches`: e.g. `[{"name":"water","asset":"water_v1","pos":[0,0,0],"scale":1,"color":[0.2,0.4,0.8],"roughness":0.2}]`. Register evaluated, triangulated Z-up mesh sequences; changing topology and empty frames are allowed. The cache must match the exact native beat frame rate and cover the beat. Rendering checks the manifest and each frame hash. Geometry uses a single authored material; it does not preserve source simulation materials or automatic physical shading.

For externally prepared Blender cloth, fluid, soft-body, rigid or destruction geometry:

```sh
python studio_tools.py export-simulation prepared.blend sequence_recipe.json exported_sequence
python studio_tools.py register-simulation water_v1 exported_sequence --license TERMS --author NAME --source ORIGIN
```

The recipe is `{"start":1,"end":60,"fps":30,"objects":["WaterSurface"]}`. The trusted Blender scene must already have the necessary simulation settings, caches and evaluated mesh objects; the exporter advances preceding frames and samples evaluated world-space triangles. It does not create or bake arbitrary Blender physics setups. The sequence has contiguous numbered JSON files and a `sequence.json` containing each SHA-256. Maximum 3600 frames, 150000 vertices and 300000 triangles per frame, 512 MiB sequence. Native acceptance requires comparing exported geometry against the source simulation and actually rendering it.

## Modular worlds and routes

For an identifiable built location, use the measured architecture contract in [Environment Atelier](docs/worlds.md): `kind: architecture` with named walls and actual apertures, floor courses and joints, material finishes, static door leaves, fitted fixtures, mounted graphic resources, functional zones and route checks. Compile with `tools world-inspect --recipe`, publish with `tools world`, and inspect the immutable result with `tools world-inspect --set`. Reuse Forma/Blender managed components for nonrectangular structures; keep moving doors and displays as named beat props. The following modular recipes serve simpler shells, terrain and layout work:

```json
{"name":"district_a","kind":"district","width":96,"depth":96,"seed":42,"road_width":8,"block_size":18,"density":0.85}
```

```json
{"name":"two_rooms","kind":"floorplan","width":32,"depth":24,"rooms":[{"name":"a","bounds":[-12,-8,0,8],"doors":[{"side":"east","center":0,"width":4}]},{"name":"b","bounds":[0,-8,12,8],"doors":[{"side":"west","center":0,"width":4}]}]}
```

```json
```

Layouts use explicit dimensions and deterministic geometry; floorplan shared doors must match and walls must align. Terrain uses stylized terraces rather than continuous heightfields. The ground-route tool is a bounded horizontal grid search against registered conservative rotated box and managed-prop footprints. Separate height and crowd scheduling tools are described below.

```sh
python studio_tools.py route two_rooms.json route.json --start -5 -3 --goal 5 3
python studio_tools.py apply-route PROJECT 0 hero route.json --gait walk
```

Use the same registered recipe and matching actor start placement. The application regenerates the route from registered geometry, rejects conflicting actor direction and fits movement to the beat only when the gait speed is within bounds. The actor position follows the route; gait animation remains stylized. Inspect turns, stride and contact visually.

## Surface and geometry reconstruction

`tools texture-atlas RECIPE.json OUTPUT_DIR` automatically generates independent triangle UV charts from a triangulated OBJ. The recipe includes `mesh` (relative path), optional `resolution` (128–4096), and `views` with `image`, 3×4 calibrated `projection`, and 3D camera `center`. It projects visible evidence using back-face and depth rejection, leaving unknown chart texels transparent. Outputs `mesh.obj`, `mesh.mtl`, `texture.png`, `report.json`. The optional `--register ID --license TERMS --author NAME --source ORIGIN` publishes the textured mesh through the native asset registry. UV seams, lighting baked into the source image, and unseen surfaces need review.

`tools image-mesh IMAGE MODEL.onnx BOUNDS.json MESH.obj --report REPORT.json`: explicitly supplied compatible model receives square RGB float NCHW input in 0–1 (default 224×224). Output is cubic XYZ occupancy (8–64 per axis), probability or `--logits`, threshold default .5. Bounds document specifies `min` and `max` coordinates. The voxel surface becomes a triangulated OBJ. This is a model adapter, not a bundled neural model or an arbitrary image-to-3D service. Inferred geometry and unseen textures are not exact reconstruction. Use existing foreground/wardrobe tools and authored masks for difficult garment segmentation and fitting; static capsule-based garment fitting and observed color measurement are available below; sampled garment/body mesh contact is supported below; general material recovery remains unsupported.

## Audio and speaker evidence

- `tools speaker-match RECIPE.json REPORT.json`: `enrolled` maps candidate labels to lists of authorized isolated audio paths relative to the recipe; `segments` lists isolated comparison stems. Spectral-envelope distances and confidence margins rank candidates, with an unknown result when the configured thresholds fail. This is not verified biometric identity; unsupervised candidate speaker clustering is available separately.
- `tools separate-stereo INPUT.wav OUTPUT_DIR`: two-channel instantaneous independent-component analysis. Two separated PCM-24 stems and the report are produced. Source order, polarity and scale are ambiguous. Duplicate channels and insufficient source rank are rejected. Not a mono separation algorithm; a separately supplied compatible neural waveform model can be used by the mono separation tool.
- For a timed speech stem, `spatial:[[0,-1,0,0],[1,1,0,0]]` supplies local-time positions `[seconds,right,forward,up]` covering the stem. Equal-power stereo pan and inverse-distance gain vary over time. Do not also set static `pan`. The existing sample-clock dialogue, phoneme and reference audio safeguards remain authoritative.

## Semantic direction and evidence provenance

For an authorized reference/hybrid production, `tools semantic-evidence PROJECT --endpoint URL --model MODEL --allow-external [--key-env NAME]` sends selected shot samples to the configured multimodal provider. The report contains per-shot setting, provisional subject labels and visible appearance/expression, action candidates, camera description and explicit uncertainties. Shot IDs and schema are validated, and each source image and reference metadata are hash-bound. A later `tools direct PROJECT --endpoint ... --model ... --allow-external --images` supplies this report as unapproved context and refuses stale evidence. No model confidence score is a calibrated probability; no report approves a plan or claims a person's private mental state. Review complex semantics, subject continuity and actual rendering independently.

## Skeleton construction, garment preparation and facial animation

`tools skin-weights RECIPE.json WEIGHTS.json [--influences 4]` accepts `vertices` in XYZ Z-up and parent-first `bones` with `name`, optional `parent`, `head`, `tail`. Inverse-distance-to-segment weights are normalized and limited to the nearest configured number of bones. `tools build-rig RECIPE.json CHARACTER.blend RIG.json` accepts an indexed triangulated mesh plus named joint landmarks and a parent-first bone graph, for example:

```json
{"vertices":[[0,0,0],[0.1,0,0],[0,0.1,0]],"faces":[[0,1,2]],"joints":{"hip":[0,0,0],"chest":[0,0,1]},"bones":[{"name":"torso","from":"hip","to":"chest","radius":0.2}]}
```

The Blender builder creates a `Character` collection containing `Armature` and a weighted `Body` mesh, and exports its actual rest rotation matrices as the retargeting rig. Use compatible world scale, root origin and geometry. It requires Blender and authored landmarks/topology, not automatic anatomy inference from an arbitrary model; it creates geometry and skin weights, not UVs, textures or shape keys. Review deformations, weight leakage and orientation. Use `tools retarget` followed by `tools register-rig` and `tools apply-rig` to incorporate the result.

`tools fit-garment RECIPE.json FITTED.json REPORT.json --clearance .025 --maximum .5` uses the same mesh/joint graph with at least one authored bone `radius` as a capsule body proxy. It pushes penetrating vertices outside the expanded capsules, rejects excessive displacement and audits triangle edge midpoints and centroids. Its fitted recipe can be built into a rig using the same joint graph. This is static rest-pose clearance correction, not dynamic garment draping, exact mesh collision, self-intersection elimination or automatic matching to an unseen body.

`tools rig-phonemes ACTION.json PHONEMES.json MAPPING.json OUTPUT.json --object Face [--transition .045]` generates continuous facial shape-key instructions for an existing skeletal action. The phoneme list follows the original dialogue schedule. The mapping is a JSON object such as `{"a":{"MouthOpen":1},"m":{"LipsClosed":1},"rest":{}}`; the mesh object and shape names must actually exist in the rig. Unmapped active visemes and duplicate authored tracks are rejected. The output is a validated action suitable for registration. This automates mapped speech shapes, not arbitrary facial-muscle reconstruction.

`tools rig-face ACTION.json PERFORMANCE.json MESH.json OUTPUT.json` bakes a `face-performance/v1` direction into an action: coarticulated visemes (bilabials always close), FACS expressions, gaze with eyes leading the head, seeded saccades and blinks, and the vocal channels `pant`, `bark`, `growl`, `roar`, `hiss`, `chirp`, `snarl`, `sigh`, `gasp`. `MESH.json` is `{"object":"Face","shapes":[...ARKit shape keys on the mesh...],"bone_channels":[]}`; list `jaw`, `lids` or `tongue` in `bone_channels` only when the mesh moves them with `DEF_*` bones, which must then be in the action rig. A control the mesh cannot perform is an error.

`tools face-build JOB.json OUTDIR` builds an anatomical head in managed Blender, grooms it, runs the anatomy, FACS and root-binding audits, and writes `face.blend` plus `face_report.json` (a failed audit saves no blend). `JOB.json` is `{"schema":"face-build/v1","face":{},"grooms":[{"region":"scalp"},{"region":"brow_L"},{"region":"brow_R"}],"locks":[],"cards":[]}`.

For the reusable female base use `tools rig-face-base ACTION.json PERFORMANCE.json OUTPUT.json` instead: it drives the 52 ARKit shapes on `Face` and `Head` and turns `head_joint`; register the result with the base's rig.

## Automatic tracking, contact candidates and uncertainty

- `tools detect-tracks VIDEO DETECTOR.onnx TRACKS.json [--size 640 --stride 1 --max-frames 1800 --threshold .5 --person-class 0]`: requires an explicit local ONNX detector accepting resized RGB float NCHW input in 0–1 and producing post-NMS `[x1,y1,x2,y2,confidence,class]` rows in normalized coordinates. It associates candidates by gated geometric distance and one-to-one matching; ambiguous and missing detections remain lost. IDs are provisional, not verified identities; crossing, occlusion and re-entry require review. Output feeds `tools tracked-pose` directly. Models with raw detection tensors require a compatible wrapper; no weights are bundled.
- `tools repair-landmarks WORLD.json REPAIRED.json --max-gap .2`: only fills bounded internal gaps between observed world points. Each inferred sample records its interpolation method and supporting times; long and edge gaps remain missing. This does not establish bone-length or occlusion accuracy.
- `tools auto-contact WORLD.json CORRECTED.json [--floor 0 --height .15 --speed .3 --minimum .18 --maximum .6]`: detects low-height, low-speed ankle intervals and applies the existing whole-skeleton translation correction. Conflicting feet or excessive movement are rejected; the original measurements and resulting contact evidence require review. The corrected document feeds `apply-motion` or `retarget`.

## Cloth colliders and world movement

A cloth recipe can specify `self_collision_distance` (default zero, bounded to 75% of rest grid spacing). The solver resolves nearby non-neighbor vertex contacts using a spatial index. A sphere can include `keys:[[0,x,y,z],[duration,x,y,z]]`, beginning at its declared center and covering the complete simulation. These colliders are interpolated at physics substeps. The result is native animated cloth, with bounded point-level contact; it is not guaranteed continuous collision against moving triangle surfaces or arbitrary garment self-intersections. Real rendering acceptance remains required.

`tools route` and `tools apply-route` plan flat ground routes over legacy stud sets. Metric worlds (metres, Z up) route through `world_engine.navmesh` and `world_engine.layout`, which handle slopes, stairs, doors and storeys.

`tools crowd-route WORLD.json CROWD.json SCHEDULE.json --duration 8` schedules planar paths for 1–16 explicitly listed actors. The specification includes `actors`, each `{ "actor":"hero", "start":[-5,0], "goal":[5,0], "speed":3, "gait":"walk" }`, and optional `step`, `delay_step`, `clearance`, `separation`. It finds routes against the same ground obstacle grid and tests continuous pairwise minimum center distances along piecewise-linear movement, including stationary waiting and arrival. If necessary it staggers departures; unsatisfiable schedules are refused. `tools apply-crowd PROJECT BEAT SCHEDULE.json` regenerates the schedule from the registered world and native clock, checks all placed actors and rejects conflicting authored tracks before installing root/gait tracks. It is a prioritized scheduler, not online crowd replanning or body-surface collision.

## Semantic asset masks, texture repair and material evidence

`tools semantic-mask IMAGE MODEL.onnx LABELS.json MASK.png --class shirt [--class jacket] [--size 512 --minimum .6]` runs an explicit RGB float NCHW model returning class logits `[1,C,H,W]` or `[C,H,W]`, with an ordered list of unique class labels. Selected high-confidence pixels become alpha coverage. Supply an appropriate pretrained segmentation model and correct labels; model validity and real-image accuracy require acceptance. Use the extracted component with existing image/wardrobe preparation tools.

`tools repair-texture TEXTURE.png REPAIRED.png INFERRED.png --maximum-fraction .05` fills small enclosed fully transparent regions using local image inpainting. It excludes exterior-connected unknown regions, bounds total area, and emits a separate inferred-pixel mask. Unknown detail is not recovered as fact. `tools material-evidence IMAGE REPORT.json` measures observed sRGB and linear color distributions over opaque samples. Uncalibrated image brightness includes lighting; metallic and roughness remain explicitly unknown. No operation overwrites an existing image.

## Speech separation, speaker candidates and room response

`tools diarize INPUT.wav REPORT.json --speakers 2 [--window 1 --hop .5]` groups active mono windows by spectral-envelope features using agglomerative clustering. It requires an authored number of speakers, returns provisional window labels and a cluster-distance margin, and does not claim identity, exact boundaries or separation of overlap. Review windows before assigning stems to actors.

`tools separate-mono INPUT.wav MODEL.onnx OUTPUT_DIR [--rate 16000 --window 32000 --sources 2]` requires a model accepting `(1,1,T)` mono float waveform windows and emitting `(1,S,T)` or `(S,T)` source waveforms of the same length. It performs overlapping-window reconstruction and overlap-based source permutation alignment, preserves the sample clock and records model/input/output hashes. Source order through silence is uncertain. Listen and check source leakage; actual model weights and provider-specific preprocessing are not bundled.

A dialogue stem may include `"room":{"file":"measured_ir.wav","wet":0.25}`. The response file is mono or stereo, at most two seconds, and is resampled to 48 kHz. The engine convolves the spatially positioned stem with the impulse response, retains direct-speech timing and records any response tail cut by the fixed production clock. This is measured-response stereo mixing rather than simulated three-dimensional acoustic propagation. Reference soundtracks are still immutable; only reviewed visual speech tracks can be attached to references.

## Segmented humanoid inference and pose-specific framing

`tools infer-rig MESH.json RIG_RECIPE.json REPORT.json` accepts an indexed triangle mesh with `vertices` and `faces` only. The geometry must contain exactly fifteen disconnected, internally welded, bilaterally symmetric rigid segments in a horizontal-arm upright T-pose (XYZ, Z up, +X anatomical right, +Y forward). The three central parts are lower torso, upper torso and head; each side contains upper/lower arm, hand, upper/lower leg and foot. Inference uses connected components, bounding boxes and adjacent seam positions. It rejects ambiguous or asymmetric layouts; it does not infer front orientation or joints inside arbitrary continuous geometry. The generated `rigid_parts` assignment gives every vertex exactly one unit-weight bone; all triangles must belong to a single segment. Pass the recipe directly to `build-rig`. A synthetic geometry example is in `examples/characters/segmented_t_pose.json`.

```sh
python studio_tools.py infer-rig examples/characters/segmented_t_pose.json segmented_rig.json segmented_review.json
python studio_tools.py build-rig segmented_rig.json character.blend skeleton.json
```

For a registered articulated rig, `tools measure-rig ASSET_ID BOUNDS.json --head-bone BONE [--fps 30]` opens a separate Blender process and uses the native articulated installer at unit scale on an identity root. It measures evaluated vertex extents and the explicit head-bone midpoint for each sampled action time. Output includes model/action hashes. Attach it using `tools apply-rig PROJECT BEAT ACTOR ASSET_ID --bounds BOUNDS.json [--scale 1]`. The native actor converts local envelopes and head anchors to world space and unions neighboring sample boxes between observations. Camera framing, cinematic focus anchors and actor-overlap diagnostics consume these values. The envelopes are approximate between samples; Use the optional `--ground-mesh` switch with `--bounds` to replace proxy vertical grounding with the scaled, interpolated minimum Z of the measured mesh while retaining the native `root.ground` blend and authored airborne motion. For explicit articulated limb targets and measured prop attachment, use the performance tools described below. Render the actual rig and compare measured bounds, scale and feet on the floor. Measurement itself requires Blender; numerical contract tests use explicitly synthetic envelopes.

## Generated volumetric and convex simulation meshes

The same exact-clock registered mesh cache accepts numerical simulations generated locally:

```sh
python studio_tools.py soft-body examples/simulation/soft_block.json soft_sequence
python studio_tools.py convex-bodies examples/simulation/convex_transfer.json collision_sequence
python studio_tools.py break-block examples/simulation/block_breakup.json breakup_sequence
python studio_tools.py register-simulation soft_block_v1 soft_sequence --license CC0-1.0 --author "Actual author" --source "Original geometry and simulation recipe"
```

The soft-body recipe specifies `vertices`, `tetrahedra` (zero-based indices), optional `pins`, `fps` (1–120), `frames` (2–3600), `substeps` and `iterations` (1–32), `gravity`, `floor`, `damping`, `edge_stiffness`, `volume_stiffness`, initial `velocity`, and optional static sphere `colliders` (`center`, `radius`). It calculates positive tetrahedral volumes, discards shared interior faces, rejects degenerate, duplicate and nonmanifold connectivity, integrates volume-weighted masses, and resolves edge-length, volume, floor and sphere constraints. Inversions, unresolved penetration and excessive calculation budgets are rejected. Supply a conforming, nonintersecting tetrahedral mesh; the validation is not an arbitrary volumetric-mesh intersection proof. Up to 2,048 vertices and 4,096 tetrahedra. There is no self-collision, fluid behavior or calibrated continuum material law.

The convex-body recipe has 1–12 `bodies` with local `vertices` (4–64 points), world-space center-of-mass `position`, optional `mass`, `velocity`, `angular_velocity` (radians/sec), WXYZ `quaternion`, and `fixed`. Convex hull construction discards interior points; uniform-density inertia is integrated over oriented hull tetrahedra. Global fields: `frames` (2–1800), `fps` (1–120), `substeps` (2–32), `iterations` (1–12), `gravity`, `floor`, `restitution`, `friction`. Hull face normals and edge-cross axes determine penetration; angular impulses use a representative contact point. Motion exceeding the bounded discrete timestep or residual-contact allowance is rejected. This supports genuine convex polyhedral contacts, not general concave collision, exact contact manifolds or continuous collision detection.

`break-block` builds a rectangular block divided into 2–12 equal-volume convex fragments from `size`, `center`, `divisions`, `mass`, `speed`, `spin`, `seed` and simulation clock/settings. It begins from prepartitioned geometry with deterministic outward velocities and optional spin; it does not model material stress, crack propagation or impact-triggered fracture. These three tools produce an integrity-bound `sequence.json` and contiguous per-frame triangle geometry through the shared transactional publisher. Use `physics.mesh_caches` in a native beat, e.g. `{"mesh_caches":[{"name":"soft_block","asset":"soft_block_v1","pos":[0,0,0],"color":[0.2,0.55,0.8]}]}`. Match production FPS, duration and placement, and review actual rendered contact and surface appearance.

## Liquid simulation, impact breakup and cache placement

The bounded particle liquid solver integrates gravity and velocity, compression-only density constraints calibrated to a regular lattice, symmetric velocity smoothing, rectangular walls and up to eight static spheres. It extracts a triangulated nearest-particle implicit surface with scikit-image marching cubes, clipped to the domain and obstacle surfaces. Install scikit-image with the other system dependencies. The solver accepts 8–1,200 particles, 2–600 frames, 1–120 FPS, 2–16 substeps, 1–10 iterations and surface resolution 16–96, subject to computation and grid budgets. `domain` and `fill` are pairs of three-dimensional min/max corners, `spacing` sets the initial lattice, `gravity` and `velocity` are three-vectors, and `viscosity` controls numerical velocity smoothing rather than a calibrated fluid parameter. Particle count is conserved; the default `fixed_radius` surface may change substantially in volume. Optional `surface_volume_mode: "preserve_initial"` fits the implicit surface radius to the first reconstructed volume, within `surface_volume_tolerance` (0.001–0.05, default 0.005). The fit is bounded; an unreachable target fails rather than being silently accepted. This does not change particle dynamics or establish physical incompressibility. The supplied `liquid_volume_fit.json` demonstrates the opt-in mode. No two-way coupling, validated incompressible free-surface accuracy or continuous collision guarantee is claimed. Use short, controlled stylized liquid effects and inspect the actual result.

```bash
python studio_tools.py liquid examples/simulation/liquid_drop.json liquid_sequence
python studio_tools.py impact-break examples/simulation/impact_break.json impact_sequence
python studio_tools.py register-simulation liquid_drop_v1 liquid_sequence --license CC0-1.0 --author "Actual author" --source "Original simulation recipe"
python studio_tools.py apply-simulation PROJECT 0 examples/simulation/liquid_placement.json
```

`impact-break` computes the first vertical floor-impact time and normal kinetic energy from block size, initial center, downward speed, gravity and mass. If the energy meets `break_energy` within the output clock, the intact block transitions to a prepartitioned convex fragment sequence at the first output frame at or after impact. `fragment_energy_fraction` allocates a bounded fraction of impact energy to zero-net-momentum fragment velocities; restitution controls the common rebound velocity. Their combined energy budget cannot exceed the normal impact energy. Otherwise the block follows the intact convex solver. This is a stylized threshold-triggered breakup, not material stress or crack propagation.

`apply-simulation` accepts an existing registered cache ID, a unique scene object `name`, optional zero-based `start_frame`, placement and material settings. It validates source integrity, available frame range and exact native beat FPS; duplicate names, invalid material parameters or inadequate cache lengths are rejected before the plan is changed. Review is reset on success. A source range allows one continuous sequence to span consecutive shots without regenerating the physics. `transmission` is 0–1, `ior` 1–3, and `smooth` is boolean. These settings reach the Blender Principled shader and mesh polygon smoothing; inspect real transmission/refraction appearance in Blender. Existing opaque defaults are retained.

## Output integrity and sustained-static review

Standalone authoring commands require new, distinct output paths; explicitly remove or choose a new version rather than overwrite an existing asset or input. Project mutation commands still use the project lock and reset review as appropriate. Generated simulation sequences are staged and published atomically after frame validation and per-frame SHA-256 calculation. The production pixel audit additionally examines every decoded color thumbnail for intervals lasting at least 0.75 seconds with little variation from the first frame of the interval. It resets at every authored cut and records start/end frames and duration. Intentional held shots, still backgrounds and flat frames can be flagged; small motion can be missed at thumbnail scale. Inspect these intervals and record dispositions in the existing `flag_reviews` fields. The audit does not automatically reject legitimate stillness or grant visual approval.

## Acceptance

Run the preserved rendering harnesses and the end-to-end tests in [Verification and Acceptance](docs/directing_contract.md). Also render an actual compatible articulated rig with an authored facial shape, a rotating prop with a known contact case, pinned cloth with motion, and a registered changing-topology evaluated simulation. Verify native renderer reports, actual skin, timing, contact, geometry and texture appearance. Render the modular world and route; inspect staging and camera clearance. Check calibrated atlas coverage and appearance on the actual mesh. Run the supplied pose/occupancy models on authorized evaluation inputs and independently inspect their outputs. Listen to spatial dialogue and separated stems, checking synchronization and artifacts. No automatic numerical pass substitutes for these visual, model and listening checks.

Verify the real configured detector, semantic mask and separation models against representative authorized inputs; compare automatic contacts and repaired landmarks to known ground truth. Render a generated skinned rig and its fitted garment, mapped speech shapes, moving cloth colliders, a height route and crowd crossing. Listen to candidate separated speakers and room-response mixing. All these paths retain human/agent review requirements; no numerical test establishes visual or semantic accuracy.

Also measure and render the inferred fifteen-part rig, compare sampled bounds to rendered geometry, inspect the generated soft-body and convex cache sequences including floor impact and block breakup, and verify that an intentional static shot can be documented in the approval/release ledger. Numerical verification does not certify actual rendered simulation appearance.

Render the generated liquid and threshold-triggered impact sequences and inspect their material and timing. Compare the measured articulated minimum against the actual ground contact and verify authored airborne root motion is unchanged. See [Verification and Acceptance](docs/directing_contract.md).


## Articulated interactions, mesh contact and expressive direction

### Articulated endpoints and prop attachment

`tools articulated-contact LANDMARKS.json CONTACTS.json RIG.json ACTION.json REPORT.json` solves two-bone limb chains on the supplied increasing world-landmark clock and retargets the corrected directions to consecutive mapped armature bones. A contact specifies `root`, `joint`, `end`, `start`, `end_time`, two positive `lengths`, a world-space `pole`, and `targets` as `[seconds,x,y,z]` keys spanning the interval; optional `blend` ramps into/out of the target and `tolerance` (recipe level) bounds endpoint error. Conflicting chains, unreachable targets and incompatible mappings are rejected. The authored lengths and coordinate basis must match the target rig, actor placement and scale. Root translation, twist, finger grasp and automatic target recognition are not inferred. See the three `examples/performance/reach_*.json` inputs. Register the resulting action with a compatible prepared Blender model.

`tools measure-rig ASSET BOUNDS.json --head-bone HEAD --anchor hand:HAND_BONE:tail` measures a registered action in Blender at its local unit-scale root. Multiple explicit `NAME:BONE:head|tail` anchors are accepted. Apply with `tools apply-rig PROJECT BEAT ACTOR ASSET --bounds BOUNDS.json --attachments ATTACHMENTS.json`; attachment JSON is a list, for example `[{"prop":"cup","anchor":"hand","offset":[0,0,0],"yaw":0}]`. The named library prop must exist and have no competing path. The baker follows the measured bone endpoint over the whole beat and transforms it with the native actor root, scale, yaw and grounding. Offsets are in actor-root units; yaw is relative to actor root, not wrist orientation. Actor must remain visible. Release, bone-local orientation and grip geometry are not implied. The bounds/action/model binding and actual Blender measurement remain mandatory.

### Mesh contact and garment sequences

`tools fit-garment-sequence RECIPE.json OUTPUT_DIR` consumes an exact `frames` and `fps` clock and a `poses` list of `{garment,body}` indexed meshes (`vertices`, `triangles`). The garment topology must remain stable; each body is a closed, outward-oriented triangle surface. Optional `clearance`, `maximum`, `max_stretch` bound sampled clearance, displacement and relative edge change. Signed distance uses closest triangle features and solid-angle winding, including concave surfaces. Vertices are corrected then edge midpoints and face centers audited. Incomplete fits are rejected. The sequence is directly registerable with the existing simulation-cache workflow. `examples/performance/garment_poses.json` is a minimal numerical example; for production supply evaluated body/garment poses on a common world-space clock. This is sampled geometric fitting, not a skinned garment or continuous cloth drape solver. The cached surface uses the cache material, not automatic original UV preservation.

For cloth, `mesh_colliders` may contain `{"asset":"registered_body","start_frame":0,"clearance":0.025}`. A registered evaluated mesh sequence with stable indexed topology and matching FPS is required. It is interpolated at four physics substeps per frame; point clearance is checked after competing constraints. Pinned intersections and unresolved contacts fail. For rotating props, `static_meshes` accepts `{"asset":"registered_solid","frame":0,"pos":[0,0,0],"scale":1,"yaw":0}`. Mesh surfaces are sampled against rotating spherical bodies with a bounded discrete travel distance, contact normal, restitution and friction. Keep the visual environment/cache placement consistent with the collider transform. Neither pathway is general moving concave rigid-body collision or continuous triangle collision; mesh quality, collision budgets and actual visual acceptance matter.

### Expressive dialogue

`tools expressive-stem AUDIO.wav RECIPE.json OUTPUT.wav REPORT.json` applies an explicit style to an isolated mono stem. A recipe is `{"emotion":"joyful","intensity":0.7}`. Supported styles: neutral, joyful, sad, angry, fearful, calm, urgent, tender. The processor applies bounded pitch, treble and gain and retains the original sample count; pitch changes require the optional FFmpeg `rubberband` filter. Check `ffmpeg -filters` before use. The existing `tools dialogue` mixer accepts the same `expression` object on a segment and preserves its sample-clock placement and supplied phoneme times. Listen and recheck phoneme alignment; exact sample count does not establish phoneme fidelity.

`tools speak RECIPE.json OUTPUT.wav REPORT.json` generates a 48 kHz mono speech stem with the existing neural provider or optional local eSpeak. See `examples/performance/joyful_speech.json`. Set `provider` to `espeak`, `kokoro`, `edge` or `elevenlabs`, with explicit voice, emotion, intensity and optional speed (.7–1.2). Local Kokoro requires preinstalled model weights; online providers require `allow_external:true`. No implicit model download or provider fallback occurs. These styles are explicit DSP prosody over synthesized speech, not native emotion-conditioned neural synthesis. Align the generated speech before attaching facial phonemes. Reference soundtrack replacement remains prohibited.

### Reference interpretation and direction

`tools reference-brief PROJECT OUTPUT.json` produces hash-bound local evidence for up to 240 shots. It measures per-sample color/luma/contrast, apparent image-plane similarity from ORB correspondences with RANSAC, residual error and spatial support, and appearance changes across cuts. Unsupported motion is explicitly flagged. Apparent motion is not 3D camera pose or identity. The multimodal director consumes these measurements automatically and verifies the evidence after provider execution. It uses up to 24 images allocated across all requested shots (maximum 24 shots per direction request). For longer productions, use the local brief and partition reviewed direction. The semantic evidence command analyzes up to 120 shots in groups of eight, with up to three samples per shot and a bounded prior provisional-role ledger. Subject labels are provisional; duplicate labels within one shot are rejected, and uncertain continuity requires review. The local script director proposes visible facial expressions only for explicitly named actors with direct expression verbs; a solitary expression may receive a restrained close push-in. All proposals remain review-gated; no semantic output can grant approval.

## Measured construction and dressing

Use the `forms` and `dressing` contracts in `ENVIRONMENT_ATELIER.md` to compile angled architectural structure, measured extrusions, explicit closed meshes, automatically estimated local video surface candidates or calibrated multi-view correspondences and constraint-checked placements of reviewed props. Curves may use sampled profiles, authored meshes or reviewed nonplanar relief candidates; inferred topology and hidden closure are explicitly distinguished from observed features. Use exact `content` for story-bearing surfaces and inspect the actual published geometry and picture.

### Local architectural surface extraction

`tools world-reconstruct` uses local static translated views to estimate feature matches, camera models and supported planar/nonplanar mesh candidates; `tools world-fit` validates a reviewed candidate alignment into the existing architectural recipe. Use the calibrated `multiview` path for supplied precision observations. Preserve report/source hashes and explicit scale and closure uncertainty. Do not force a reconstructed patch across an opening or unsupported gap. Compose it with real fixtures, finishes, graphic mounts and constrained dressing; validate routes before publication. See [Environment Atelier](docs/worlds.md) for complete commands and input bounds.

## Anatomical faces and grooming

`visual_asset_engine/modeling/character_craft.py` builds real 3D faces (`face_mode` `anatomical_3d` or `hybrid_2d_3d`) and their hair inside Blender.

```python
from visual_asset_engine.modeling import character_craft as craft, groom_geometry as groom

face = craft.build_face({'iris_color': '#4d7386', 'proportions': {'nose_length': 0.024}})
report = craft.verify_face_anatomy(face.skin, face.eye_objects(), face.oral_objects(), face.rig)
assert report.passed, report.failures

scalp = craft.build_scalp(face)                      # also 'brow_L', 'brow_R'
hair = craft.build_curves_groom(scalp, {'length_m': 0.085}, seed=3, head=face.head)
paths = groom.styled_paths(face.head, 4, length=0.08, seed=11)
craft.build_bezier_locks(scalp, [{'name': f'lock_{i}', 'points': p} for i, p in enumerate(paths)])
assert craft.verify_groom_binding(scalp, hair, face.rig).passed
```

- Pose with `craft.set_pose()`; get FACS shapes and bones from `craft.control_pose(face.skin, {'AU12': 0.8})`. Bake performances with `bone_channels=craft.BONE_CHANNELS`.
- Judge the renders as well as the audits: the audits measure anatomy and binding, not likeness or appeal.
- The analytic head has no ears. Supply `head_mesh` (a closed head) to `build_face` for a sculpted likeness.
- Not yet publishable as a native subject: the gaze constraints, hidden scalp patches and some face shader nodes are outside the publication rules.

Live gate: `blender --background --python tests/worlds_look/blender_p08_audit.py -- --out /tmp/p08_audit`
