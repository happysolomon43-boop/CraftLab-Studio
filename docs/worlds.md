# World Building & Environment Construction (`W0–W6`)

*Migrated from `Showrunner_Protocol.md` §9.1/§9.7 and `ENVIRONMENT_ATELIER.md`.*

A location is a constructed performance space, not a palette of boxes. Design it to survive every intended camera angle, reverse angle, and actor route—not a single favorable still.

## 1. Two World-Building Paths

### Path A — Original / Adapted World (8 Decisions)
1. Narrative mood and physical function (what changes if the action moved next door?).
2. Real-world metric scale envelope, ceiling/horizon, and coordinate lock (`RH_Z_UP_METRES`).
3. Primary circulation lanes and sightlines.
4. Hero focal anchor and foreground/midground/background depth layering.
5. Architectural kit and modularity.
6. Ground/terrain transitions and drainage logic.
7. Lighting motivation and time-of-day key sources.
8. Narrative wear and signage carriers (`K17`).

### Path B — Reference Reconstruction (8 Steps)
1. Camera FoV and horizon solve from source frames.
2. Ground plane and metric anchor scale (tag `inferred` with uncertainty).
3. Coarse structural planes (`W1`).
4. Landmark occlusion matching against source observations.
5. Modular kit extraction.
6. Unseen-side completion explicitly tagged `inferred` or `authored` (never claimed `observed`).
7. PBR or stylized material and light calibration.
8. Parity overlay check at representative reference frames.

## 2. Layered World Ladder (`W0–W6`)

| Tier | Name | Required Output & Gate |
|---|---|---|
| `W0` | Site Envelope | Bounds, horizon, coordinate lock (`RH_Z_UP_METRES`), zone graph |
| `W1` | Spatial Blockout | Playable greybox, sightlines, reachability/navmesh, camera clearance |
| `W2` | Terrain & Architecture | Structural shell, real partitioned walls, framed apertures, trims, glazing |
| `W3` | Hero & Secondary Anchors | Linked `native_master` focal props & landmarks snapped to contact |
| `W4` | Grounded Dressing | Deterministic seeded placement via the 6 `W4` grammars below |
| `W5` | Lighting & Atmosphere | Motivated key/fill/rim, practicals, volumetrics, colour pipeline |
| `W6` | Residency-Ready Scene | Instancing verified, caches current, `Zone Residency` active |

## 3. Six `W4` Placement Grammars

1. **Edge-hugging:** Props align naturally along walls, curbs, and architectural boundaries.
2. **Activity cluster:** Functional groups arranged around focal nodes (desk + chair + lamp + mug).
3. **Clearance corridor:** Keep navmesh lanes, doorways, and camera paths strictly obstacle-free.
4. **Gravity-settled scatter:** Raycast + tilt-limit + Poisson spacing with deterministic seed.
5. **Support-surface layering:** Hierarchical parent-child contact on tables, counters, and shelves (no floating `> 2 mm`).
6. **Wear / accumulation gradient:** Density and grime rise naturally near corners, seams, and traffic edges.

## 4. Zone Residency (Memory-Safe Large Worlds)

When scenes exceed active host budgets (`production_engine/runtime/resource_broker.py`):
- **`active`** — full linked geometry, materials, and active simulation.
- **`proxy`** — decimated/bbox stand-in for parallax, shadows, or reflections.
- **`unloaded`** — excluded from the shot `.blend` bundle until needed by camera frustum.

## 5. Architectural Recipe Discipline (`kind: architecture`)

- **Partition walls around real apertures** (doors, passages, windows)—never paint flat rectangles on solid slabs.
- **Separate static scenery from animated actors/props:** hinged animated doors and changing displays live as named beat-level instances carrying `StateDelta`, never hidden behind duplicate static walls.
- **Mount artwork cleanly:** outward face normals (`-Y` local front), clearance past baseboards/panels, declared support tops for `support_mount`.
- **Route & clearance checks:** verify actor paths across the *dressed* world (not empty shell alone), subtracting actual frame widths and swung door leaves.
- **Multi-view reconstruction hygiene:** `tools world-reconstruct` requires real camera translation on a static textured shot (3–12 decoded frames, static ROI excluding moving actors). Planar projection, relief interpolation, absolute span, and back-face thickness remain `inferred` / `authored`. Choose one candidate per overlapping surface—never stack duplicates.
- **Reuse & versioning:** One published immutable set per location (`<project>_<location>_vN`). Shot variation goes into beat props, `StateDelta`, lighting, and camera—never near-duplicate sets.

## 6. Common World Failure Signatures

- Same generic box room regardless of source -> write Set Dossier & plan view first.
- Every wall one flat hex -> add tonal patches, wainscot, trims, and material roughness variance.
- Props floating or mis-scaled -> anchor origins at base contact (`z=0`) and verify against cast dimensions.
- Camera-side wall blocking view -> author a cutaway plane or open camera approach.
- Light entering from the wrong side -> match practicals and shadows to source direction.
