# Composable Visual Effects & Physics (`vfx_engine/`)

*Migrated from `Showrunner_Protocol.md` §12 and aligned with the element-agnostic P10 VFX architecture.*

## 1. Zero-Preset Composable Mandate

Effects are authored declaratively via `vfx-brief/v1` and composed from general physical, mathematical, and shading primitives—never rigid hardcoded element presets. Every brief binds:
- Emitter socket/object and collision targets (with CAS hashes).
- Numeric driver curves and deterministic random `seed` (reject unseeded randomness).
- Canonical half-open `time_span` (`start_frame`, `end_frame`, rational `fps_num`/`fps_den`).
- `light_role` (whether the effect casts practical illumination onto surrounding geometry).
- `state_delta_out` (persistent residue such as wear, wetness, scorch, or debris visible in reverse angles and later shots).

## 2. Six-Phase Temporal Choreography

Map normalized lifetime `t ∈ [0, 1]` across six phases (any unused phase may have `duration = 0`):

`anticipation` -> `ignition_onset` -> `peak` -> `sustain` -> `decay` -> `residual`

## 3. Ten-Layer Composable Stack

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

## 4. Six Universal Capability Primitives

- **`volume_plume`** — OpenVDB/Mantaflow-compatible grid advection (density, temperature/scalar, buoyancy, vorticity, dissipation).
- **`ribbon_trail`** — swept curve/geometry trail driven by socket history, taper, UV scroll, and fade.
- **`particle_spray`** — seeded ballistic/field points with size/alpha/spin curves and collision bounce/stick.
- **`surface_film`** — procedural shader or dynamic-paint overlay (wetness, roughness delta, wear, scorch).
- **`field_distortion`** — refractive/displacement volume or normal offset driven by wave equations.
- **`rigid_debris`** — instanced shards coupled to `StateDelta` (never mutating source masters).

## 5. Solver Selection & Known Limits `[S]`

Compare controlled keyframe animation against physics simulation on the hardest interval before caching:

- **Weather particles:** bounded regions only; particles ignore roofs/walls/characters unless collided or masked—always check indoor/outdoor boundary stills.
- **Secondary hair/cloth:** pinned component regions; extreme fast snaps can tunnel without substeps.
- **Rigid / convex bodies:** discrete collision detection may miss very thin fast-moving gates; increase substeps or author exact contact motion where timing is critical.
- **Soft body / cloth / liquid:** stylized preview fallback (`<= 1,200` particles) is **not** hero fluid proof.
- **Fracture:** prepartitioned chunks; verify silhouette before impact so seams do not telegraph unintentionally.

## 6. Hash-Pinned Cache Pipeline

`author recipe -> run solver -> export cache on canonical clock -> register hash -> bind to shot -> preview -> inspect`

Bake with `production_studio.py physics bake` and check with `physics verify` (commands in [PHYSICS_README.md](../PHYSICS_README.md)).

Never reuse a simulation cache solely because its filename matches—verify input hash, collider hashes, seed, and rational FPS. When an effect spans multiple cuts, use one canonical instance ID and clock so phase stays continuous across shots.

## 7. FX Readability & Proof

- Tie onset to a specific event frame and match foley cues where audio is permitted.
- Keep opacity and particle density subordinate to story readability—never obscure critical faces or readable text at peak moments.
- Verify onset, peak, decay, indoor/outdoor boundaries, and persistent `residual` `StateDelta` in encoded playback.
