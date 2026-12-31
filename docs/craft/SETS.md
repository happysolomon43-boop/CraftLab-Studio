# Sets, Architecture & World Building (`docs/craft/SETS.md`)

Owns `lanes/worlds/<set>/` (`studio/worlds/`). A set is a constructed performance space built to survive every camera angle, reverse angle, and actor route—not a single favorable still or a palette of boxes.

## 1. Two World-Building Paths

### Path A — Original / Adapted World
1. Narrative mood and physical function (what changes if the action moved next door?).
2. Real-world metric scale envelope, ceiling/horizon, and coordinate lock (`1.0 unit = 1.0 m`, `+Z` up, front `-Y`).
3. Primary circulation lanes and sightlines.
4. Hero focal anchor and FG/MG/BG depth layering.
5. Modular architectural kit.
6. Ground/terrain transitions and drainage logic.
7. Lighting motivation and time-of-day key sources.
8. Narrative wear and world-information carriers.

### Path B — Reference Reconstruction
1. Camera FoV and horizon solve from source frames (`0`-based decoded indices).
2. Ground plane and metric anchor scale (tag `inferred` with uncertainty).
3. Coarse structural planes (`W1`).
4. Landmark occlusion matching against source observations.
5. Modular kit extraction.
6. Unseen-side completion explicitly tagged `inferred` or `authored` (never claimed `observed`).
7. Material and light calibration matching the active medium pack.
8. Parity overlay check at representative reference frames.

## 2. Layered World Ladder (`W0–W6`)

| Tier | Name | Required Output & Gate |
| --- | --- | --- |
| `W0` | Site Envelope | Bounds, horizon, coordinate lock (`+Z` up, metric), zone graph |
| `W1` | Spatial Blockout | Playable greybox, sightlines, navmesh reachability, camera clearance |
| `W2` | Terrain & Architecture | Structural shell, real partitioned walls, framed apertures, trims, glazing |
| `W3` | Hero & Secondary Anchors | Linked master focal props and landmarks snapped to contact |
| `W4` | Grounded Dressing | Deterministic seeded placement via the 6 `W4` grammars |
| `W5` | Lighting & Atmosphere | Motivated key/fill/rim, practicals, bounded volumetrics |
| `W6` | Residency-Ready Scene | Instancing verified, caches current, Zone Residency active |

## 3. Six `W4` Placement Grammars

1. **Edge-hugging:** align props along walls, curbs, and architectural boundaries.
2. **Activity cluster:** functional groups around focal nodes (desk + chair + lamp + mug).
3. **Clearance corridor:** keep navmesh lanes, doorways, and camera paths obstacle-free.
4. **Gravity-settled scatter:** raycast + tilt-limit + Poisson spacing with deterministic seed.
5. **Support-surface layering:** hierarchical parent-child contact on tables/counters/shelves (zero floating `> 2 mm`).
6. **Wear / accumulation gradient:** density and grime rise near corners, seams, and traffic edges.

## 4. Zone Residency & Architectural Discipline (`ERR_SET_INTEGRITY`)

- When scenes exceed active memory budgets (`studio/core/broker.py`), mark zones **`active`** (full geometry/materials/sim), **`proxy`** (decimated stand-in for parallax/shadows), or **`unloaded`** (excluded until needed).
- **Partition walls around real apertures** (doors, windows, passages)—never paint flat rectangles onto solid slabs.
- **Separate static scenery from animated actors/props:** hinged doors and changing displays live as named instances carrying `StateDelta`, never fused behind duplicate static walls.
- **Verify routes across the *dressed* world**, subtracting real frame widths and swung door leaves.
- **One immutable set per location** (`Studio/04_Show_Masters/<show>/<sha256>.blend` or versioned library asset). Shot variation belongs in beat props, `StateDelta`, light, and camera—never duplicate look-alike sets.
- **Common failures:** generic box room → build plan-view first; flat single-hex walls → add tonal/roughness variance and trims; camera-side wall blocking view → author a cutaway plane; light entering from wrong side → align practicals to shadows.

## 5. CLI Entrypoints

- `studio.py world {build,dress,inspect,export}`
- `studio.py verify views` (`top_down_plan`, `value_sheet`)
