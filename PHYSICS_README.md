# Roblox Reference Studio — Environmental Effects, Secondary Motion and Premium Assets

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The physics engine supports a shared opt-in `physics` block to native script beats and reference shots; it is evaluated at the existing frame clock, after the motion bake, without changing characters' root pose, camera keys, frame count or audio. Picture effects are `vfx-brief/v1` recipes built by `vfx_engine/`; the existing set library remains available. No automatic change of scene mood or soundtrack is made. This is a deterministic procedural implementation, not full physical simulation or a complete asset downloader.

## Commands

```bash
python physics_studio.py list
python physics_studio.py inspect bounce/clips/my_clip --mode reference --beat 0 --out verification/my_physics
python physics_studio.py inspect bounce/clips/my_clip --mode script --beat 0 --fps 24 --out verification/my_physics
python -m unittest discover -s tests_physics -v
python physics_studio.py smoke
python physics_studio.py smoke --cpu
```

`inspect` writes the real native `bake.json` and `physics_report.json`; these are deterministic baked tracks, not finished images. The smoke command requires actual Blender (the same configured version as cinematic engine). Use `--cpu` to request Cycles CPU. It renders the integrated 36-frame demonstration: a drawn burst and its shadow-casting light, wind on hair, a prop release and an imported mesh. It verifies frame count, dimensions, renderer report, and PNG integrity; visual approval is still required. The smoke fixture is not a recreation of the user's earlier video. The cinematic, character and motion acceptance suites also remain necessary.

## Effect caches (volume, liquid, particle and destruction layers)

A creative score cannot compile while a simulated layer has no pinned cache. Bake it, add the printed `caches` to the brief (or pass `--write`), then compile:

```bash
python3 studio_tools.py creative-context <project> context.json
python3 production_studio.py physics bake --context context.json --score score.json --effect <brief_id> --blend set.blend --write
python3 production_studio.py physics verify vfx_caches/<brief_id>-<graph>/<layer>/manifest.json
```

- `--blend` is the shot's set. It is needed for destruction targets, colliders and fluid domains.
- Volume and liquid layers are baked from a Mantaflow domain authored in that file: `--domain layer_1_liquid=<object>`. This needs the Blender application.
- `--hash-colliders <object>... --blend set.blend` prints the hashes for `anchors.colliders`.
- An unchanged cache is reused. A damaged file, a changed recipe, collider, broken object, domain or Blender minor version is refused; `--rebake` replaces it.
- A destruction brief with `state_delta_out` also writes the resting debris as `state-delta/v1` into `--delta-root <project folder>`. A broken object tagged `studio_entity_id` is listed as removed for the next shot.
- `--entry entry.json --fps 24` bakes a placed effect taken from a plan beat.
- Caches live under `vfx_caches/` (untracked) and must stay inside the studio.
- Solver acceptance on a new machine or Blender version: `blender -b --factory-startup --python-exit-code 1 --python scripts/verify_mantaflow_bake.py` bakes, reuses and plays back one gas and one liquid domain, and prints `MANTAFLOW_OK`.
- Registered mesh sequences (`mesh_caches`): run `python3 production_studio.py physics pin-sequence <asset>` once. Playback then streams a hash-pinned `.abc`; unpinned sequences still play from their legacy JSON frames.

## Authoring

Use the optional `physics` object directly inside a native `plan.json` beat or a `reference_plan.json` shot. Numeric seconds are **scene-local, after native beat frame rounding**; do not use word anchors here. `at` is inclusive, `until` is exclusive. Omit either for the beginning/end of that beat. Rigid release `at` is rounded **up** to the next frame to avoid releasing early. Coordinates use the renderer's Blender studs: X/Y horizontal, Z vertical, not raw Roblox coordinates. Each scene is independently reproducible. Across cuts, deliberately author matched seeds, positions, initial states and colors if continuity is important; no automatic cross-beat simulation state exists. This block is optional.

Example:

```json
{
  "vfx": [
    {"brief": {
      "schema": "vfx-brief/v1", "id": "floor_burst",
      "driver": "a floor impact throwing streaks and light", "style_profile": "stylized_npr",
      "scale_m": 1.0, "seed": 29,
      "time_span": {"start_frame": 0, "end_frame": 36, "fps_num": 30, "fps_den": 1},
      "phases": {"bounds": [3, 9, 15, 24, 30, 33]},
      "light_role": {"casts_shadows": true, "peak_kelvin_or_rgb": {"kelvin": 4200}, "spill_radius_m": 8, "exposure_ev": 1.0},
      "layers": {
        "3": {"builder": "npr", "scale_m": 1.0, "speed_mps": 1.5,
              "params": {"mode": "burst", "origin_m": [2, 3, 0.4], "radius_m": 1.2, "strokes": 16}},
        "6": {"builder": "light", "scale_m": 0.3, "params": {"origin_m": [2, 3, 1.0]}}
      }
    }}
  ],
  "wind": [{"wind": [1, 0, 0]}],
  "secondary": [
    {"actor":"hero","component":"p2_hair_00_00","amplitude":0.18,"stiffness":70,"damping":12,"anchor":0.25}
  ],
  "rigid": [{"prop":"cup","at":0.6,"velocity":[2,0,1],"floor":0,"gravity":9.81,"restitution":0.25,"friction":0.45}],
  "assets": [{"asset":"planter_v1","name":"planter","pos":[5,-1,0],"yaw":0,"scale":1,"color":[0.32,0.19,0.12]}]
}
```

Use actual placed role and accessory IDs from `assets/avatars_classic/<avatar>/avatar.json`. Use an existing uniquely named native `lib` prop for a rigid track. The example needs a beat longer than 0.6 s and is not a complete story. `examples/physics/shelter_set_recipe.json` is an original reusable kennel corridor already published as `shelter_corridor_v1` in the native set library. Build other modular sets with the original `recreate_video.py set` interface and the existing declarative set builder. The included planter is a simple original solid geometry example, not a detailed commercial model. Use the existing cinematic engine materials for wet surfaces, glass, water, metals, fabrics and lighting; author them on the affected objects only. Reference mode must never add new sounds unless the user requests a different audio mode.

## 1. Picture effects and wind

`physics.vfx` is a list of at most 16 placed effects, each `{brief, caches, segment_start_frame, cadence}`. The former `physics.effects` list of named weather and burst presets is refused with a message naming the replacement.

- `brief` is a `vfx-brief/v1` recipe: a freeform physical `driver`, a six-phase envelope and up to ten layers, each naming a builder (`volumetric`, `liquid`, `geonodes`, `optical`, `destruction`, `npr`, `light`, `compositor`, `audio_cue`). There are no element presets. See [docs/vfx.md](docs/vfx.md).
- `time_span` is on the film clock. `segment_start_frame` is the film frame where this shot segment starts, so an effect keeps its phase across a cut. Every shot that shows one effect uses the same brief and caches.
- `caches` maps a simulated layer id such as `layer_1_volumetric` to a pinned `vfx-cache/v1` manifest, relative to the studio root. Volume, liquid, particle and destruction layers cannot render without one; a missing, altered or stale cache stops the bake and the render.
- `cadence` is `on-1s`, `on-2s` or `on-3s`.
- Lengths named `*_m` are renderer scene units.
- An emitter anchor may name a cast role, which then follows that actor.

This render path has its own compositor, so a brief with compositing layers is refused here instead of being flattened.

`physics.wind` moves secondary tracks only and needs at least one: `{wind: [x, y, z], at, until, fade_in, fade_out, intensity}`. Forces that move simulated matter belong in the brief's `forces`.

## 2. Dynamic hair and garment secondary motion

Only managed character engine `hair` and `clothing` accessory meshes are supported. Select each component by its **exact ID**, not its visible name. The system samples root acceleration and part angular motion, applies a damped spring at a fixed substep rate, adds optional timed and local wind, then writes per-frame signed X/Y displacements to four Blender shape keys. A vertex weight grows quadratically from the pinned top toward the free tip. The weight is capped near the parent part's AABB so the deformation does not introduce new parent-part vertex penetrations in the numeric model. The report includes `movable_vertices`, `max_displacement`, and any frames where further guard reduction was needed. The face and canonical outfit mesh on disk are not edited. The model resets at camera cuts and when the actor becomes invisible, and the active interval has configurable fade-in/out.

Controls: `stiffness` 1–400, `damping` .1–80, `amplitude` 0–1.5 studs per axis, `response` 0–4, `anchor` 0–.95 pinned fraction, `wind` vector, `at`, `until`, `fade_in`, `fade_out`. Inspect the shape keys and contact clearances on ponytails, braids, scarves, skirt and coat tails. Only downward-hanging, top-attached components should use this default weight model. Do not use it blindly for short hair, rigid hats, tight sleeves or garments requiring different pins. Existing body intersections, collisions with other body parts, hair/cloth self-collisions, body-to-garment collisions during complex actions, draping, multi-bone dynamics and Blender cloth FEM are **not solved**. This is useful secondary motion, not a full cloth solver. Cross-shot simulation state requires explicit authored ranges and compatible cache placement.

## 3. Prop physics

The `rigid` array accepts one record per named native library prop. It simulates translation only with deterministic substeps, an explicit support plane, gravity, floor bounce and friction. Optional `bounds:[minX,minY,maxX,maxY]` constrain the prop origin; inset these limits by the reviewed footprint to account for mesh width. `floor` is the desired origin height at contact (use the authored base/pivot of the prop). The engine does not infer support surfaces from render geometry. It preserves the authored orientation. The prop can begin from an upright motion engine hand-release or a path that has ended at the release time. Hand-oriented quaternion release, contacts/gaze depending on the prop after release, conflicting authored paths and overlapping attachments are rejected. Use a separate authored target path if the actor must follow the prop after release. Review origin/scale/yaw/initial velocity explicitly. The simulation does not implement multi-body collisions, tumbling, angular impulses, object breakage, or automatic impact effects; author a `destruction` or particle layer for a desired impact. It does not automatically transfer from one shot to the next. This is not Blender Bullet rigid-body simulation.

## 4. Reusable licensed mesh library

Import triangulated static OBJ geometry in Blender XYZ (one material, optionally one texture) with:

```bash
python physics_studio.py register path/to/model.obj room_chair_v1 --license CC0-1.0 --source https://example.org/asset --author "Actual creator" --category furniture --scale 1 --texture path/to/albedo.png
```

The URL is an example: supply the real source, licence, and author. Use legally obtained local files. The registry converts mesh to native renderer geometry, recenters the horizontal bounds, makes the bottom the origin, applies the chosen unit scale, writes optional PNG albedo, stores a versioned manifest with measured bounds and file SHA-256 hashes, and refuses overwrites. A placement is an ordinary named baked prop (`kind:premium`) with AABB camera staging diagnostics; it is not currently a grip or rigid physics target. Use its exact registry ID in the `assets` array. The registry is local; no automatic website crawling, download, redistribution permission, or arbitrary executable `.blend` import. Poly Haven and ambientCG are possible sources of appropriately licensed textures and meshes, but none were downloaded or bundled. The existing cinematic material rules can use local texture maps separately. OBJ triangulation and texture UVs must be prepared before import. No automatic polygon reduction, multi-material/glTF/FBX conversion, general rigging or animation retargeting is claimed. Asset file modifications invalidate preview approval or fail integrity checks. Store user assets in a separate backed-up workspace, and use new version IDs for changes.

## 5. Acceptance and constraints

Run cinematic, character, motion and physics smoke commands in a Blender-enabled environment; inspect actual rendered frames and compare against reference or script requirements. Check effect onset, particle visibility, volume density, light exposure, free-strand motion, hair/cloth collisions, prop pivots and impacts, imported textures, floor clearance and camera composition. Review all reference shots and preserve authorized source audio. Re-render after changes. The renderer reports each effect it built with its revision; reference orchestration checks that report against the bake and includes registered model files and pinned cache manifests in its preview signature. Native `make_video.py check` bakes physics for staging diagnostics too. Caching is limited to reproducible authored bakes and persisted library assets, not a native Blender simulation cache manager. Use `ACCEPTANCE.md` for local rendering and review requirements.

## Multi-object collision proxies

The optional `physics.collisions` group compiles deterministic translation-only sphere interactions into native named library-prop paths. See [the collision recipe and constraints](SYSTEM_TOOLS.md#physical-interaction). It does not supply rotation or exact mesh collision.

## Generated simulation sequences

For tetrahedral soft bodies, convex polyhedral contact and controlled prepartitioned block breakup, use the generated mesh-cache workflow documented in [Advanced authoring](ADVANCED_AUTHORING.md#generated-volumetric-and-convex-simulation-meshes). These independent bounded solvers complement rather than replace native sphere/prop, secondary-motion and cloth tracks. A bounded particle liquid solver and energy-triggered rectangular block breakup use the same mesh-cache format; see [Liquid simulation, impact breakup and cache placement](ADVANCED_AUTHORING.md#liquid-simulation-impact-breakup-and-cache-placement). General concave collision, calibrated fluid dynamics and stress-driven crack propagation remain outside their scope.

## Metric clock and binary caches

Every solver steps in SI metres with `g = 9.80665 m/s²`, at most 1/240 s per step (`physics_engine/metric.py`). Frame rates may be integers or exact strings such as `"24000/1001"`. Cloth accepts `root_keys` (`[t, dx, dy, dz, yaw_deg]` for the pinned edge), `cadence` 1–3 and `initial_state` (the previous shot's `final_state`).

Inside Blender, `physics_engine.alembic_cache.export_alembic(bpy, name, "out.abc")` writes a registered mesh sequence to Alembic, reads it back, compares every vertex (≤ 0.1 mm) and returns a SHA-256 receipt. `receipt()` / `verify_receipt()` also bind externally baked `.vdb` volumes; this module does not write volumes.

## Release handoff (`physics_engine/handoff.py`)

`acting.ActingStack.evaluate()` records a release; physics owns the prop from that frame.

```python
tracks = handoff.resolve_releases(result, {"cup": {"vertices": hull_points_m, "mass": 0.3}}, floor=0.0)
handoff.bake_track(cup_object, tracks["cup"], start_frame=scene.frame_start)
```

Colliders are convex hulls in prop space; a released prop without one fails. After a cut, pass `state_delta.initial_conditions(delta)["cup"]` to `handoff.simulate_body()` to keep it flying. The solver limits in the convex section apply (one convex body plus fixed statics, no continuous collision detection).

