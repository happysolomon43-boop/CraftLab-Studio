# Visual Styles, Stylized Mediums & Motion Profiles

*Migrated from `Showrunner_Protocol.md` §10 (profiles) and `bounce/STYLE.md`.*

The Studio is medium-agnostic: choose the visual medium and motion profile to serve the commission, never by accident or leftover legacy defaults.

## 1. Style Profile (`style-profile/v1`)

Declare the medium explicitly so downstream look-dev and verification apply the right standards:

| Medium | Shading Model | Outline Mode | Stepping FPS | Color Space | Typical `exempt_checks` |
|---|---|---|---|---|---|
| `photoreal` | `pbr_metallic` | `none` | `24000/1001` or `24` | `AgX` / `ACEScg` | `[]` |
| `stylized_3d` | `pbr_metallic` or hybrid | `none` / subtle hull | `24` | `AgX` | `[]` or micro-normal |
| `cel_toon` | `stepped_toon` | `inverted_hull` / `freestyle` / `grease_pencil` | `12` (on-twos) or `24` | `sRGB_unlit` / `AgX` | `[pbr_roughness_variance, micro_normal_detail]` |
| `clay` | `sss_clay` | `none` | `12` | `AgX` | `[pbr_metallic_spec]` |
| `painterly` | `painterly_card` | `grease_pencil` / `none` | `12` or `24` | `AgX` / `sRGB_unlit` | `[pbr_roughness_variance]` |
| `paper_cut` | layered card / matte | `none` | `12` | `sRGB_unlit` / `AgX` | `[manifold_thickness]` |
| `low_poly_voxel` | flat/faceted PBR | `none` | `24` | `AgX` | `[subdiv_curvature]` |

**Exemption rule:** `StyleProfile.exempt_checks` never waives contact accuracy (`<= 2 mm` gap), metric scale, readability of world-information carriers, or continuity across cuts.

## 2. Optional Expressive Spring Profile (`Bounce` — Roblox / Stylized Comedy)

Use this high-energy profile **only** when the commission asks for punchy Roblox/cartoon spring timing—never as the universal Studio default.

- **Core idea:** Pose-to-pose, very fast travel (`1.5–3` ref fr at `30 fps`), landing on a damped spring (`7–20%` overshoot, 1 undershoot, settled in `3–6` fr), followed by a crisp near-still hold (`3–7` fr) before the next snap.
- **Overlap offsets (`30 fps` ref frames):** face swap `1 fr` before body -> torso -> head (`+1 fr`) -> arms (`+1 fr`) -> 2nd arm (`+0.5–1 fr`) -> carried prop (`+1.5–2 fr`).
- **Spring classes (`Actor.spring`):**
  - `light` (`6.5 Hz`, `ζ=0.70`, kick `1.0`) — secondary moves, small drops.
  - `std` (`6 Hz`, `ζ=0.45`, kick `0`) — default limb pose snaps (~15% overshoot).
  - `pop` (`3.2 Hz`, `ζ=0.55`, kick `1.8`) — energetic pop-ups, thrown gestures, drop-sits.
  - `heavy` (`2.2 Hz`, `ζ=1.28`, kick `4.55`) — slow weighty wind-ups, zero rebound.
- **Camera feel (in Bounce style):** starts moving at full speed, eases out exponentially (`×0.85/fr`), drifts slowly (`0.2–0.5%/fr`), hard cuts (`0.5–1.8 s`), `motion_blur: 0` so sharp edges and face decals stay crisp.
- **Reminder:** Convert `30 fps` reference frame counts cleanly to the project's rational FPS when authoring in another timebase.

## 3. Keeping One Cohesive Medium

- Do not mix photoreal scanned textures with unlit flat cel props in the same frame unless the narrative explicitly contrasts mediums.
- Hold palette anchors (`palette_anchors_hex`) across locations and lighting states; shift value/temperature for emotional arcs rather than randomly changing hues.
- Always judge stylized lookdev at delivery resolution and motion speed—some toon outlines or stepping cadences shimmer on slow sub-pixel pans.
