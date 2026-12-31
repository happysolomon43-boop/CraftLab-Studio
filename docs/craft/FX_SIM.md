# Visual Effects & Physics Simulation (`docs/craft/FX_SIM.md`)

Owns `lanes/fx/<scene>/` YAML layers and briefs (`studio/fx/`). Effects are authored declaratively from physical, mathematical, and shading primitives—never hardcoded element presets.

## 1. Zero-Preset Composable Brief (`vfx-brief/v1`)

Every brief binds:
- Emitter socket/object and collision targets (pinned by SHA-256 digest).
- Numeric driver curves and deterministic `seed` (unseeded randomness is rejected).
- Canonical half-open `time_span` (`start_frame`, `end_frame`, rational `fps`).
- `light_role` (whether the effect casts practical illumination onto surrounding geometry).
- `state_delta_out` (persistent residue such as wetness, scorch, wear, or debris visible in reverse angles and later shots).

## 2. Six-Phase Choreography & Ten-Layer Stack

Map normalized lifetime `t ∈ [0, 1]` across six phases (unused phases may have `duration = 0`):

`anticipation → ignition_onset → peak → sustain → decay → residual`

Compose only needed layers from the ten-layer stack:
1. Emitter / source geometry
2. Kinematic velocity / force field
3. Volumetric / density solver
4. Secondary carrier particles / ribbons
5. Rigid / soft debris response
6. Contact decal / surface film
7. Emission & spectral illumination
8. Refractive / distortion field
9. Atmospheric scatter / depth integration
10. Compositor optical finish (motion vectors, bloom, polish)

## 3. Six Universal Primitives

- **`volume_plume`** — OpenVDB/Mantaflow grid advection (density, temperature/scalar, buoyancy, vorticity, dissipation).
- **`ribbon_trail`** — swept curve/geometry trail driven by socket history, taper, UV scroll, and fade.
- **`particle_spray`** — seeded ballistic/field points with size/alpha/spin curves and collision bounce/stick.
- **`surface_film`** — procedural shader or dynamic-paint overlay (wetness, roughness delta, wear, scorch).
- **`field_distortion`** — refractive/displacement volume or normal offset driven by wave equations.
- **`rigid_debris`** — instanced shards coupled to `StateDelta` (never mutating source masters).

## 4. Solver Limits & Known Risks

Compare controlled keyframe motion against simulation on the hardest interval before caching:
- **Weather particles:** bounded regions only; particles ignore roofs/walls/characters unless collided or masked—inspect indoor/outdoor boundaries.
- **Secondary hair/cloth:** pinned component regions; extreme fast snaps can tunnel without substeps.
- **Rigid / convex bodies:** discrete collision can miss thin fast gates; increase substeps or author exact contact motion where timing matters.
- **Soft body / cloth / liquid:** stylized preview fallback (`≤ 1,200` particles) is **not** hero fluid proof.
- **Fracture:** pre-partitioned chunks; inspect silhouette before impact so seams do not telegraph early.

## 5. Hash-Pinned Caches & Zero Live Solvers (`ERR_FX_CACHE`)

`author brief → run solver with pre-roll → bake .abc/.vdb on canonical clock → register SHA-256 → verify → bind to shot`

- **All physics/VFX caches run in continuous scene time with internal pre-roll (`+240` frames when needed)** and bake to `.abc` or `.vdb` recorded in `studio.vfx-cache/v1`.
- **Zero live unbaked solvers may remain at `sealed_build` (`ERR_FX_CACHE`).**
- Never reuse a cache solely by filename—verify input hash, collider hashes, seed, and rational FPS.
- An effect spanning multiple cuts shares one canonical instance ID and clock so phase stays continuous across cuts.

## 6. Readability & CLI Entrypoints

- Tie onset to a specific event frame and align foley cues.
- Never obscure critical faces or readable text carriers at peak opacity.
- Verify `0` `NaN`/`Inf` pixels and visible volume domain bounding boxes.
- `studio.py physics {bake,verify,smoke}`
