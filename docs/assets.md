# Asset Construction, Props & World-Information Carriers

*Migrated from `Showrunner_Protocol.md` §9 (Stagecraft & Construction), `handbook/*.md`, and `VISUAL_FABRICATION.md` guidance.*

Use this manual during **Engineer** and **Manufacture**. For the 104 granular construction techniques and provenance citations, consult the preserved [TECHNIQUE_ATLAS.md](../visual_asset_engine/construction/knowledge/handbook/TECHNIQUE_ATLAS.md) and [SOURCE_PROVENANCE.md](../visual_asset_engine/construction/knowledge/provenance/SOURCE_PROVENANCE.md).

## 1. `S0–S5` Asset Readiness Ladder

Every constructed or adapted asset advances monotonically through six readiness stages before locking in CAS (`production_engine/asset_registry.py`):

- **`S0` Design Brief:** Source references, metric dimensions (`m`), expected Screen Weight (`SW`), prop tier, epistemic tags (`observed|stated|inferred|authored`), rights/license, and hardest camera/contact pose.
- **`S1` Blockout:** Primary proportions, silhouette turntables, clearances, and contact marks tested against actors and set.
- **`S2` Unified Form:** Clean, watertight or intentionally layered topology, outward face normals, applied `(1,1,1)` scale, logical contact/hinge pivot.
- **`S3` Deform / Articulation:** Edge loops or distinct moving components with validated pivot/axis/limits, non-overlapping `UVMap`, texel density, normal/AO bakes where applicable.
- **`S4` Look-Dev:** PBR Principled shader stack or declared `StyleProfile` shaders, wear/accumulation masks, exact world-information carriers mounted.
- **`S5` Master Locked:** Turnaround + pose/interaction stress test verified, committed immutably to `assets/registry/` with SHA-256 revision fingerprint.

## 2. Three-Tier Props & Auto-Promotion (`SW` Rules)

**Framing sets the default; story overrides it.** `SW` is the prop's projected **vertical** fraction of frame height (`0.0–1.0`).

| Tier | Default `SW` | Minimum Craft Standard | Auto-Promotion / Override Rule |
|---|---|---|---|
| **Ambient** (`BACKGROUND`) | `< 0.08` | `S1–S2` clean silhouette, shared trim/atlas, instanced | Promote to Supporting at `SW >= 0.08` or `min_cam_dist_m <= 10.0`. |
| **Supporting** (`MIDGROUND`) | `0.08 – < 0.25` | `S3–S4` beveled edges, dedicated UV region, contact verified | Promote to Hero at `SW >= 0.25`, `min_cam_dist_m <= 2.5`, grip/operation, `H2`/`H3`, or close-read content. |
| **Hero** (`HERO_INTERACTIVE`) | `>= 0.25` *(or override)* | Full `S5` master, readable content carrier, close-up verified | Never demote once locked without explicit `tier_override` + rationale. |

## 3. Assembled Shapes 7-Point Check

Every constructed solid/assembly passes:
1. Positive, clean metric scale (`scale = (1,1,1)` applied).
2. Consistent outward face normals.
3. Zero unintended floating gaps `> 2 mm` at contact joints.
4. Zero unintended interpenetration.
5. Intentional physical edge thickness (`Solidify` / bevel) on silhouettes—avoid razor-sharp un-beveled edges.
6. Origin pivot placed at logical contact base or hinge axis.
7. Named collections and non-overlapping `UVMap` (unless exempted by `StyleProfile`).

## 4. Route Selection Matrix (Design Trial)

Always **specify before searching**, then reject incompatible routes (rights, consumer, units/axes, topology, anchors, budget) before judging aesthetics:

- **Reuse (`A0`):** Installed or CAS-registered asset matches silhouette, scale, surface, and interaction range. Inspect exact revision; never assume fit from a catalog label.
- **External Candidate (`A0e`):** Authorized local metadata search -> bounded byte-capped fetch -> geometry/rights inspection -> local publication. Never bind a remote file ID directly.
- **Hard-Surface / Procedural (`A1` / `A3a`):** Measured BMesh/bevel/weighted-normal assemblies (or optional quarantined Forma on `latest` until P05 parity).
- **Rigid Sculpt / Local Edit (`A3b`):** Deterministic brush strokes or voxel remesh with editable source retained; verify nonzero displacement and UV continuity.
- **Mechanical Assembly (`A3c`):** Separate moving components with validated hinge/slide pivots, axes, and limits; never fuse moving leaves to frames.
- **Deforming Rig (`A3d`):** Full mesh, UVs, skeleton, normalized weights, corrective shapes, and complete beat-spanning action.
- **Fabricated Graphic Surface (`A3g`):** Exact typography, authorized artwork, or staged cast photograph mapped onto a physical carrier.
- **Reconstruction / Import (`A4` / `A5`):** Multi-view calibrated geometry or donor repair (fix non-manifold edges, inverted normals, missing backs, scale). Mark unseen closure `inferred` or `authored`.

## 5. World-Information Carriers (`K17` / `T13`)

Separate **carrier**, **information**, and **use**:
- A sign is not its board; a photograph is not its frame; a phone is not its screen state.
- Preserve exact observed words, case, line breaks, and authorized imagery; mark illegible source text uncertain rather than inventing facts.
- For changing displays/screens, author canonical half-open state intervals `[start, end)` and verify the last frame before and first frame after every transition.
- Protect readable content intervals from optical edits, retimes, glare, and occlusion. Verify legibility in actual delivery-resolution frames.
- When staging a photograph featuring recurring cast, render the registered identities in a native photographic scene rather than using an unrelated placeholder.

## 6. Immutable Publications & Revisions

Published revisions are **immutable**. When repairing an asset:
1. Build and validate under a new revision ID (`_v2`, `_v3`, ...).
2. Never overwrite previous CAS blobs or published library files.
3. Explicitly re-bind consuming shots and renew affected rehearsal/preview evidence.
4. Keep `native_master`, `production_native`, and disposable `export/LOD` derivatives cleanly separated.

*(Note: `vendor/forma/` is quarantined optional GPL-3.0 code excluded from `RRS` editions.)*
