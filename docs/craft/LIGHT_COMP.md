# Lighting, Materials, Color & Compositing (`docs/craft/LIGHT_COMP.md`)

Owns `lanes/look/<scene>/` YAML layers (`studio/look/`). Light directs attention, models form, and carries time-of-day motivation *before* any color grade or compositor polish is applied.

## 1. Lighting Craft & Light Arc

- **Light Arc:** map each scene's `motivation → contrast (low|medium|high) → temperature (cool|neutral|warm) → saturation`. Hold continuous light state across cuts in the same space/time (`ERR_LIGHT_CONTINUITY`).
- **Light the distinction:** identify the contour, glance, glass highlight, or contact shadow the viewer must read. Test at the darkest planned exposure and in motion before grading.
- **Practicals first:** motivate every supplemental light by a visible or implied source (window, lamp, screen, fire). Use key (direction/shape), fill (contrast ratio), and rim (separation).
- **Group light and shadow masses** to isolate the focal subject, calm competing highlights, and preserve readable skin/face values.
- **Animated light tracks:** frame-locked keys for passing daylight, candle/fire flicker (`±8–15%` every `3–5 fr`), screen glow keyed on interaction, and moving practicals.
- **Motion blur:** `0.2–0.35` where cinematic blur fits; `0` when sharp-edged graphics, stepped mediums, or decal faces must stay crisp.

## 2. Materials, Color Pipeline & Render Engine

- **Color management:** default to **`AgX`** (`ACEScg` or `sRGB_unlit` only when the active `mediums/<pack>/pack.json` requires it). Fix light upstream—never fake mood with heavy global LUT/exposure hacks.
- **Principled BSDF starting ranges:**
  - `glass`: roughness `0.05–0.12`
  - `wood`: roughness `0.55–0.70`
  - `metal`: metallic `0.8–1.0`, roughness `0.25–0.40`
  - `concrete`: roughness `0.80–0.90`
  - `wet`: roughness `0.15–0.30`
  - `fabric`: roughness `0.80–0.95`
- **Inspect runtime materials**, not donor previews; verify UV seams, tiling, and texture dependencies after geometry changes.
- **HDRI / volumetrics:** external `.hdr`/`.exr` maps must be authorized, local, and hash-pinned; bound local volumetric haze (`volume_bounds`) so distant sky/key lights are not extinguished.
- **Blender 5.x engine identifier:** use **`BLENDER_EEVEE`** (never `BLENDER_EEVEE_NEXT`, which raises `TypeError` on Blender 5.x) or `CYCLES`, and always read `scene.render.engine` back into receipts.

## 3. Display-Space Graphics Assembly (`studio/render/assembly.py`)

Captions, title cards, and inserted 2D plates composite in **display space post-`AgX`** so exact hex colors are preserved (`ΔE == 0`). Text-only revisions skip 3D rendering completely and re-run `studio.py render assemble`.

## 4. Render Ladder, Memory & OOM Recovery

- **Managed execution:** all Blender calls run through `studio/core/runtime.py` (`run_managed()`) and `studio/core/broker.py` (`75%` soft / `85%` hard memory ceilings, `flock` limits, `.quarantine/<job_id>/`).
- **Previs vs. final:** previs renders strictly from `sealed_build`. Final GPU chunks use `clamp(floor(600 / t_frame), 1, 240)` frames packed into `chunks/<chunk_id>.tar` with cross-chunk seam continuity (`void_e ≤ 0.02`).
- **Five-step OOM ladder** logged in `receipt.json`; exhausted ladders halt with `ERR_RENDER_OOM`.
- **Medium coherence:** keep palette anchors consistent across locations and judge stylized outlines/stepping at delivery resolution and motion speed.

## 5. Inspection Plates & CLI Entrypoints

Inspect `value_sheet` and `filmstrip` via `studio.py verify views`:
- `studio.py render {previs,still,shot,sequence,batch,seal,chunks,assemble}`
- `studio.py verify views`
