# Roblox Reference Studio — Cinematic Rendering and Visual Quality

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

> Look, lens and light are designed under `Showrunner_Protocol.md`: the Look Sheet and Light Script (§10), camera optics and smoothing (§7.10), and, for reference/hybrid projects, surface, light and camera matching (§15.6–15.8). Fill a Look Sheet for every beat before you write `cinematic.json`; distinguish deliberate inherited values from undecided ones. Use the actual published cast, props, sets and their performance envelopes (Protocol §8–9) as the subject of look, lens and light.

Cinematic rendering is configured per project. Without `cinematic.json`, the studio uses its standard rendering settings.

## 1. Acceptance

Run actual Blender smoke renders and inspect them on the intended hardware. Numerical tests and FFmpeg audits do not establish visual acceptance.

## 2. Prerequisites

- Python 3.10+ (3.11/3.12 preferred for optional upstream REA packages).
- Existing `requirements.txt` and `requirements_reference.txt`; no new mandatory network service or paid model.
- FFmpeg and FFprobe on PATH.
- Blender **5.2 or later** is required. Install a compatible release locally; `settings.json` or the `BLENDER` environment variable can identify its executable. The bundled 5.2.5 source is not an executable; see [Native authoring](NATIVE_AUTHORING.md) for the pinned source, local application setup and `python production_studio.py blender-source`. Native acceptance requires verification on the configured supported executable.
- For EEVEE, a suitable graphics device/driver. For Cycles, a supported GPU or CPU. Memory requirements and render speed depend on scene complexity. No GPU benchmark was run here.

```sh
python setup_check.py
python -m pip install -r requirements_reference.txt
python production_studio.py verify doctor
python cinematic.py doctor
python -m unittest discover -s tests_cinematic -v
python -m unittest discover -s tests_reference -v
```

## 3. Start a production

Use the [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Cinematic settings are developed from previsualization and actual geometry/performance. Any changed production input requires affected evidence to be regenerated. Native preview, elevation, final rendering and release are controlled by the registered production.

## 4. Profiles

| Profile | Renderer and sampling | Use |
|---|---|---|
| `standard` | standard EEVEE settings and sampling under the production controller; stock-Roblox look unless explicitly overridden | authentic stock-Roblox thesis |
| `cinematic` | EEVEE, 32 preview / 96 final samples, ray tracing and soft-shadow settings, AgX by default, balanced grade, limited automatic semantic material upgrades, subtle motion blur (0.25 frame), scene lighting preserved unless changed | default for quality productions |
| `ultra` | Cycles for **both preview and final** (48 / 128 samples), adaptive sampling, denoising, physical light transport and transmission; using the same backend for both reduces one source of appearance differences; CPU fallback is logged; explicit `device: gpu` in Cycles fails if no compatible device is found | hero shots or full film when hardware time allows |

Sample counts are proposed starting points, not measured quality or speed guarantees. All three default to 720×1280 preview (1080×1920 preview is supported) / 1080×1920 final. Choose these two preview sizes under the Protocol. The low-level config schema accepts even 9:16 dimensions from 90×160 through 2160×3840, but `production_resolution` raises smaller preview widths to 720, caps widths above 1080 at 1080, permits valid intermediate HD preview sizes, and fixes final at 1080×1920 regardless of `final_resolution`. Production/release checks compare with that resolved policy; small diagnostic/test renders are not production outputs. Reference stays 30 fps; script/hybrid retains the native 24 fps clock. Higher allowed preview dimensions increase resource consumption. `view_transform` can explicitly request Standard, AgX or Filmic if provided by the installed Blender build. Use `backend: cycles, device: cpu` for a CPU-only machine (slower). An explicit backend can override the profile defaults; `device: cpu` and EEVEE are incompatible. EEVEE uses the system graphics backend; it is not a Cycles compute-device selection.

## 5. Configuration contract

`version: 1`, `defaults` and `shots`. A reference uses keys such as `shot_001`; a script production uses its zero-based segment index as a JSON string, e.g. `"0"`. Invalid shot IDs are rejected. Overrides merge nested objects; arrays replace inherited arrays. Resolution overrides are global only. See `examples/cinematic/cinematic.example.json`. The strict validator rejects unknown settings, invalid types, non-finite values, out-of-range values and missing external assets. Relative assets must stay under the workspace. No code from a JSON config is executed.

The complete allowed field definitions and bounds live in `cinematic_engine/config.py`; inspect the resolved result using `cinematic.py inspect`. For example:

```json
{
  "version": 1,
  "defaults": {"profile": "cinematic", "grade": "balanced"},
  "shots": {
    "shot_001": {
      "grade": "emotional",
      "lighting": {"rig": "portrait", "strength": 0.7},
      "camera": {"focus_mode": "actor", "focus_actor": "hero", "focus_offset": [0,0,4.5], "aperture": 3.5, "focus_smooth_frames": 3},
      "materials": {"rules": [{"match": "*glass*", "kind": "glass", "roughness": 0.08}]}
    }
  }
}
```

Only use actor names present in the actual shot, and name matching rules to materials that exist. This example is for illustration, not a ready-made plan for an arbitrary input.

## 6. Lighting and materials

**Lighting.** The lighting module retains native scene day/night/interior look selection. `sun_multiplier`, `ambient_multiplier` and `softness` tune existing lights. `rig` can be `none`, `portrait`, `soft`, `dramatic`, or `rim`; supplemental area lights are anchored to the first camera target. `strength` scales rig power. Custom `lights` list supports `area`, `point` and `spot` with position, target (except point), power, RGB hex color and size; optional `keys` contain zero-based local frame indices greater than zero and changed `position`, `target`, `power`, `color`, or `size`. The base light is at frame zero; interpolation is smooth and keys outside the shot fail. Lights are authored intentionally; this is not automatic physical light reconstruction from source footage.

Optional `hdri` is a local `.hdr` or `.exr` path under the project, with `hdri_strength` and rotation. It replaces environment lighting while preserving the built-in sky for camera rays. `volume_density` and explicit `volume_bounds` (center and size) create a local bounded atmospheric volume. Procedural weather and secondary dynamics are provided by the physics engine.

**Materials.** The material module uses Blender Principled BSDF. Explicit `materials.rules` match material names using globs (first match wins), with kinds `water`, `glass`, `metal`, `fabric`, `wood`, `concrete`, `wet`, `plastic`. Rule fields: `match`, `kind`, `color` (hex), `roughness`, `metallic`, `bump` (strength/distance), `scale` (procedural), `normal` (map path), `roughness_map` (map path). Existing albedo/face textures are retained unless an explicit color replacement is requested. Automatic matching uses limited, known name tokens (not a learned classifier); disable with `auto: false`. `material_name` can be assigned to reference set box/plane objects or story box props to target a specific rule. Existing sets remain unchanged if no rule matches. Unmatched explicit rules are recorded in render warnings; read them. Water has a static procedural ripple normal, not a dynamic fluid simulation. EEVEE transmission/reflections are approximate and view-dependent; Cycles is the intended higher-quality option. Texture maps and HDRIs must be provided separately if desired; no new external assets were bundled.

**Surface craft at the consumer.** Inspect authored or adapted geometry under a neutral practical light before the story grade. At intended camera distance check seams, stretched UVs, normals, material naming, meaningful roughness/specular response and texture scale; for a moving component inspect the closed, intermediate and open states. A polished highlight can reveal a faceted sculpt or discontinuity; fix the actual mesh/surface at P5/P6 and publish a new revision when necessary. Preserve the original UV/index contract or rebuild affected data after topology changes. The native rigid editing adapter does not translate arbitrary Blender node trees. A cached model, external material library or HDRI is not automatically usable: inspect the actual import, rights, dependency files and supported material path; keep them local and within the workspace. Name rules against actual loaded materials, then inspect rule-match warnings and the picture. Do not invent procedural texture fields or use global saturation to replace missing authored detail.

Fabricated graphic surfaces use their authored atlas and named material slots (`VISUAL_FABRICATION.md`). The material engine skips automatic semantic upgrades for those materials and rejects an explicit color override that would erase their artwork. Static emissive surfaces retain their authored emission input. Inspect the print/display under actual shot lighting and grading, including glare, projected text size and occlusion; loaded-content fingerprints are not legibility evidence.

A fabricated surface has explicit authored material slots. Preserve its mapped graphic content, including registered photographic imagery and emissive display state textures. Check glare, exposure, viewing angle and apparent type size in the actual shot; a correct atlas or emission value is not readable picture evidence. Inspect a changing surface before and after its state boundary and across cuts.

**Architectural finishes.** Environment Atelier sets use named Principled finishes with authored roughness, metallic, transmission, IOR, emission and procedural bump. Automatic semantic material rules preserve those explicit choices; explicit rules can deliberately change them. A glazed aperture is a physical pane within a measured frame, not a blue solid wall; inspect light transport, glare and glass behavior on the selected backend. Printed or photographic wall mounts retain their authored texture. Check the actual stage approaches, fixture clearance and artwork readability with cast and camera, rather than accepting an empty-set beauty shot.

### Direct light and colour

Decide what the viewer must see and what can remain in shadow. Group dark, middle and light values in a grayscale preview; place the strongest useful contrast at the intended focus, reduce competing highlights, and separate important silhouettes without flattening every surface. Shape readable faces and required graphics with motivated key/fill/separation; use partial shadow deliberately, never to hide an unmet requirement. Compare at actual framing and exposure.

Plan a coherent colour script: establish location palette and recurring accents, identify any narrative turning point that warrants a departure, and preserve identity/material continuity. Warmth can threaten and coolness can soothe; hue alone does not determine emotion. Keep constant natural light when acting carries the arc. Change local source direction, intensity, softness or colour before piling on global grade effects. Compare a neutral or restrained treatment against an expressive one where the choice matters. Use the documented light keys and grade parameters, not invented controls. Review adjacent shots and actual encoded skin, graphics, silhouettes and contrast.

## 7. Camera and grade

- Native camera movements (push, track, orbit, pan, tilt, dolly, follow, overhead and over-the-shoulder staging) remain available. Reference camera orbit-channel keys retain their original time. Explicit focal length uses a 24 mm vertical sensor.
- `smooth_frames` (0–15) is an opt-in symmetric filter within individual cuts. First/last key positions and cut boundaries stay intact; body animation and audio clocks are untouched.
- `focus_mode`: `native`, `off`, `target`, `actor`, `point`, or `keys`; `focus_keys` are local zero-based frames, positive focus distance, optional aperture; `focus_smooth_frames` 0–30. Actor focus uses a configurable `focus_offset` from the baked root, not an automatic eye-tracker. Focus projection, smoothing and independent aperture tracks run on the baked timeline. The focus actor must be visible at all relevant frames. Camera interpolation uses quaternion sign continuity, constant interpolation across hard cuts, and a start-of-frame shutter where supported. Full optical/render behavior still needs visual testing.
- `frame_subjects`, `frame_margin` and `max_reframe_degrees` provide an optional anchor-based framing diagnostic and bounded aim correction. Reframing is disabled unless a positive limit is set; it is not a full mesh/silhouette/frustum guarantee and is not used to correct lens-shifted shots automatically.
- `collision: legacy` keeps existing scene cutaway/occluder logic. `warn` records static registered occluder hits without changing camera position; `dolly` permits a bounded correction toward the target (`collision_margin`, `max_dolly_fraction`). It does not solve arbitrary mesh, animated geometry or full camera-body collisions. Native per-shot hiding remains in place. Always review for occlusion and continuity.
- Grades: `neutral`, `balanced`, `emotional`, `horror`, `action`, `comedy`. `grade_adjust` can specify exposure, saturation, contrast, warmth, bloom and vignette. The compositor applies subtle linear-space grade and Blender display transform; a separate deterministic vignette pass is applied once. Adjust for lighting rather than stacking global effects. Scene exposure is inherited from the native look.
- For a reference project with a completed current cinematic preview, `python production_studio.py propose-grade my_video` compares measured brightness, contrast spread, saturation and warm/cool balance using corresponding evidence frames and the verified encoded preview. It writes `cinematic.proposed.json` and `cinematic_grade_report.json`; review and manually adopt appropriate settings into `cinematic.json`, then regenerate and approve a new preview. The corrections are deliberately bounded, not proof of perceptual fidelity or matching original colors. Semantic relighting, genre direction and scene reconstruction require authored production direction.

**Camera at the manufactured scale.** For each principal pose, contact or joint motion, check the actual visible rig/prop envelope, not only its rest-state bounds. Inspect the planned path, floor/ceiling, foreground and doorway clearance at camera height; include the travel of lids, doors, arms and accessories. A custom articulated replacement may extend beyond the native actor’s proxy bounds and focus anchor. Measure its actual anchor/pose and inspect focus and screen occupancy; choose supported focus points/keys where the native target is unsuitable. The occluder and framing diagnostics are bounded advisories, not full evaluated-mesh collision or visibility tests. If the set does not allow the planned move, repair its layout, blocking or route under Protocol §9 and §7; do not hide a defective model with a crop. Preserve the reference clock and cut policy.

## 8. Directing with `cinematic.json` (starting values are craft defaults to tune by inspection)

| Intent | Settings |
|---|---|
| Calm, readable camera (E0–E2) | `smooth_frames` 6–10; `focus_smooth_frames` 12–24 for focus pulls; `collision: dolly` with `max_dolly_fraction` ≤0.35, `collision_margin` ~0.5 |
| Tense or impact shot | `smooth_frames` 0–5; shallower aperture; `dramatic` rig |
| Intimate close-up | `focus_mode: actor`, aperture ~2.8–4, `portrait` rig, face stays sharp |
| Steady framing without lurching | `frame_margin` 0.08–0.12, `max_reframe_degrees` 3–6 |
| Time passing in a shot | `lights[].keys` on `power` and `color`; matching grade change in the next beat |
| Reference look match | sample source frame colours → `lighting.lights` with source-side direction → `grade_adjust` → first cinematic preview → `match-grade` → adopt by hand |
| Wet, glass, metal surfaces | `materials.rules` globs with `kind` plus `roughness`/`metallic`; compare before/after stills |

Reference replication of places and props follows Protocol §15; this file supplies the light, material and camera levers it names. Never use a higher profile or resolution to hide weak acting, composition, set dressing or assets. Reference replication is graded with the Similarity Scorecard (§15.9), not by resolution.

**Look proof for authored assets.** Make a neutral inspection view and a story-lit staged still at the intended camera scale for uncertain hero designs. Compare viable routes by actual material/shape readability, not sample count. Review each mandatory asset’s revision and render receipts beside the encoded picture; a correct load record cannot prove a readable face, a believable fabric or a successful interaction. If a change affects geometry, rig, UVs, dependencies or material identity, preserve the old publication, adopt the replacement through Protocol §9.6, refresh context and bake, and repeat affected look and motion checks. Light-only changes still require the appropriate new preview/approval; never carry approval over a changed candidate.

## 9. Actual Blender acceptance gate

Run this on the intended production computer, before using advanced rendering features:

```sh
python cinematic.py doctor
python cinematic.py smoke
```

The smoke harness builds a small native Roblox scene with a bundled avatar, camera move, named glass/water props, and cinematic lighting. It invokes **actual Blender** for two frames per profile and stage (preview/final, six jobs), verifies the frame sequence, dimensions and material rule matches, and writes `bounce/out/cinematic_smoke/smoke_report.json`, PNG files and render logs. On a CPU-only machine `python cinematic.py smoke --cpu` tests all profiles with forced Cycles CPU; that is not evidence that the default EEVEE/GPU modes work. You can limit profiles with repeatable `--profile cinematic` etc. The harness uses small resolution/low samples for functional checks, not final visual quality. A crash, missing dependency, missing frame, incompatible shader or unexpected result must be fixed before accepting the feature.

Then use a short real original script and a short authorized reference video. Render native standard, cinematic and ultra previews; inspect actual motion, colors, lighting, skin, textures, glass/water, reflections, shadows, focus pulls and camera cuts. Test one indoor and one outdoor scene, one dark scene, an HDRI if using it, animated lights, and one moving-camera sequence. Verify character continuity and that reference scene durations, frame count and soundtrack remain unchanged. Approve only after comparing the actual preview, then render the final output and inspect again. A successful Python test or renderer report alone is not visual acceptance. Test full resolution on production hardware and measure time/memory before batch rendering.

## 10. Out of scope (other subsystems)

Character geometry, motion and environmental effects are authored through the Studio’s native workshop and are documented in their respective subsystem guides. The renderer does not itself implement autonomous visual direction or general simulation. The cinematic engine also does not certify exact recovered 3D camera or geometry, arbitrary collision-free framing, perfectly matching colors, or fully automatic exposure on arbitrary scripts. Verify actual rendering on the intended device.

## 11. Character engine compatibility

Managed character geometry is used for actor bounds and ground contact; default actor focus uses the posed head anchor when available. Explicit non-default relative focus offsets retain their original semantics. Read `CHARACTER_README.md`, `CHARACTER_ATELIER.md` and `NATIVE_AUTHORING.md` for recipes, wardrobe, articulation and required Blender acceptance. Native layered facial controls and calibrated Starter paths differ from independently registered articulated replacements: the visible replacement uses its own evaluated geometry/action, and native overlays cannot be assumed. Verify the eyes, gaze, mouth, face readability and actual pose/shape motion in the encoded HD window when the role calls for them. A face texture hash is not by itself a facial performance review.

## Content-bearing surfaces

Required content is bound to the named material slot and actual atlas fingerprint at native frame write. Inspect actual full-resolution encoded samples and continuous footage for illumination, glare, occlusion, focus, perspective and legibility. The receipt does not certify the visible text or image; complete the content observations before approval.

### Photograph, graphic and display look

Treat printed artwork as a material surface in the actual scene: choose lighting, lens, surface roughness, screen emission, viewing angle, contrast and focus around the intended content window. Native fabricated surfaces retain authored texture associations; do not erase them with an automatic color override. Inspect the full-resolution source-bound words/image and actual encoded picture before approving. A bright display can wash out through emission, glare or grade even when the correct state is loaded. Correct light/material/optic settings at their owning stage; if the underlying image is wrong, correct the fabrication and adopt its revision. On reconstructed architecture, review actual floor alignment, aperture and silhouette at the production camera rather than trusting sparse point support.
