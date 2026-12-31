# Asset Construction, Props & World-Information Carriers (`docs/craft/ASSETS.md`)

Owns `lanes/assets/` (`studio/assets/`). Consult `studio.py asset` tool cards (`docs/system/TOOLS.md`) before picking a build route. Every constructed solid, prop, or graphic carrier meets metric, topological, and continuity rules before becoming an immutable master.

## 1. `S0–S5` Asset Readiness Ladder

Every asset advances monotonically before publication into `Studio/03_Library/` or `Studio/04_Show_Masters/`:
- **`S0` Design Brief:** references, metric dimensions (`m`), expected Screen Weight (`SW`), prop tier, epistemic tags (`observed|stated|inferred|authored`), license, hardest camera/contact pose.
- **`S1` Blockout:** primary proportions, silhouette turntables, clearances, contact marks tested against actors and set.
- **`S2` Unified Form:** watertight or intentionally layered topology, outward normals, applied `(1,1,1)` scale, logical contact/hinge pivot.
- **`S3` Deform / Articulation:** edge loops or distinct moving parts with validated pivot/axis/limits, non-overlapping `UVMap`, texel density, normal/AO bakes where applicable.
- **`S4` Look-Dev:** shader stack matching active `mediums/<pack>/pack.json`, wear masks, exact world-information carriers mounted.
- **`S5` Master Locked:** turnaround + stress test verified, published immutably with SHA-256 digest.

## 2. Three-Tier Props & Auto-Promotion (`SW` Rules)

`SW` is the prop's projected **vertical** fraction of frame height (`0.0–1.0`). Framing sets the default; story overrides it:

| Tier | Default `SW` | Minimum Standard | Auto-Promotion / Override |
| --- | --- | --- | --- |
| **Ambient** (`background`) | `< 0.08` | `S1–S2` clean silhouette, shared trim/atlas, instanced | Promote to Supporting at `SW ≥ 0.08` or `min_cam_dist_m ≤ 10.0` |
| **Supporting** (`secondary`) | `0.08 – < 0.25` | `S3–S4` beveled edges, dedicated UV region, contact verified | Promote to Hero at `SW ≥ 0.25`, `min_cam_dist_m ≤ 2.5`, grip/operation, care `A`, or close-read content |
| **Hero** (`hero`) | `≥ 0.25` *(or override)* | Full `S5` master, readable carrier, close-up verified | Never demote once locked without explicit rationale |

## 3. Assembled Shapes 7-Point Check (`ERR_GEOMETRY_QC`)

1. Clean positive metric scale (`scale = (1, 1, 1)` applied).
2. Consistent outward face normals.
3. Zero unintended floating gaps `> 2 mm` at contact joints.
4. Zero unintended interpenetration.
5. Intentional edge thickness (`Solidify` / bevel) on silhouettes—no razor-sharp un-beveled edges.
6. Origin pivot placed at logical contact base (`z = 0`) or hinge axis.
7. Named collections and non-overlapping `UVMap` (unless exempted by active medium pack).

## 4. Route Selection Matrix

Specify requirements before searching; reject incompatible routes (rights, consumer, units/axes, topology, anchors, budget) before judging aesthetics:
- **Reuse (`A0`):** Library item (`Studio/03_Library/`) matching silhouette, scale, surface, and interaction range. Verify exact digest.
- **External Candidate (`A0e`):** Authorized local metadata search → byte-capped fetch → geometry/rights inspection → local publication. Never bind a remote file ID directly.
- **Hard-Surface / Procedural (`A1` / `A3a`):** Measured BMesh/bevel/weighted-normal assemblies.
- **Rigid Sculpt / Local Edit (`A3b`):** Deterministic brush/voxel remesh retaining editable source; verify nonzero displacement and UV continuity.
- **Mechanical Assembly (`A3c`):** Separate moving components with validated hinge/slide pivots, axes, and limits; never fuse door leaves to frames.
- **Fabricated Graphic Surface (`A3g`):** Exact typography, authorized artwork, or staged cast photo mapped onto a physical carrier.
- **Reconstruction / Import (`A4` / `A5`):** Multi-view calibrated geometry or donor repair (non-manifold edges, inverted normals, missing backs, scale). Tag unseen closure `inferred` or `authored`.

## 5. World-Information Carriers

Separate **carrier**, **information**, and **use** (a sign ≠ its board, a phone ≠ its screen state):
- Preserve exact observed words, case, line breaks, and authorized imagery; mark illegible source text uncertain rather than inventing facts.
- Author changing displays on canonical half-open intervals `[start_frame, end_frame)` and verify frames immediately before and after every change.
- Protect readable content intervals from optical edits, retimes, glare, and occlusion.

## 6. Immutable Masters & Publication

Published revisions are **immutable**. When fixing an asset, publish a new revision digest, explicitly re-bind consuming shots, and keep `native_master`, `production_native`, and disposable `export/LOD` derivatives separated. Library items entering `Studio/03_Library/` must carry zero show content (no cast geometry, names, text, voice, or creator reference; verified by `studio.py release scan-leaks`).

## 7. CLI Entrypoints

- `studio.py asset {list,register,build,inspect,turnaround,master}`
- `studio.py release scan-leaks`
