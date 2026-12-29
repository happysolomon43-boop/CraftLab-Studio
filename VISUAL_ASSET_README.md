# CraftLab Studio — Visual Asset Reconstruction and Supplied 3D Characters

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The visual asset engine serves script, reference and hybrid productions. It provides a local, evidence-guided image-to-UV workflow and an explicit rigid R6 model adaptation workflow. The agent must inspect actual image evidence, author surface correspondences, select or create compatible geometry, and inspect actual renders. The software does **not** infer complete 3D geometry, unseen garment surfaces or a rig from one photograph. No network/API is required for the local tools.

Start in the extracted `Roblox_Reference_Studio` folder. Use the existing dependency installation and `python production_studio.py verify doctor`. Every command below is available as `python visual_asset_studio.py ...`. Use Python 3.11/3.12, existing numpy/Pillow/OpenCV dependencies, FFmpeg for video-frame intake, and Blender 5.2 or later for render acceptance and optional model extraction. No new mandatory paid tools.

## External asset sources

The external source catalog is separate from installed production assets. Google Drive folder metadata is indexed recursively without requesting model bytes. Register a folder once, refresh its metadata with explicit network authorization, then search locally by file and directory names. File size, version, format and download permission are reported when available. A search result is a candidate, not proof of quality, compatibility or rights.

Use a Google Cloud project with the Drive API enabled and `STUDIO_DRIVE_API_KEY` in the production process environment for publicly accessible folders; for restricted folders provide `STUDIO_DRIVE_ACCESS_TOKEN` with the Drive read-only scope and permission to the folder. Tokens expire; obtain a fresh token using your authorized OAuth client. Never put credentials in Studio archives, recipes or chat. The ChatGPT Google Drive connection is separate from these production-machine credentials.

Example with an authorized shared folder (verify contents and licensing before use):

```sh
python3 visual_asset_studio.py external-register <source_name> 'https://drive.google.com/drive/folders/<FOLDER_ID>'
python3 visual_asset_studio.py external-index <source_name> --allow-external
python3 visual_asset_studio.py external-search <source_name> 'chair' --kind model
python3 visual_asset_studio.py external-fetch <source_name> FILE_ID --max-bytes 50000000 --allow-external
```

Use the real ID reported by search, not the placeholder. An explicit byte budget applies to one selected file; a cached verified revision requires no network. Files larger than the budget, files with unknown size or blocked downloads, stale metadata, truncated transfers and checksum mismatches fail closed. A collection of archives may require downloading an entire selected archive; its individual internal members cannot be searched or downloaded by Drive file ID. Google Workspace files and shortcuts are skipped. No automatic thumbnail or model downloads occur during indexing, searches or creative context. API metadata calls still use a small amount of network data, and Drive permissions and quotas apply.

The catalog and immutable revision cache default to `~/.cache/craftlab_studio/external_assets (with transparent fallback to legacy ~/.cache/roblox_reference_studio/external_assets)` outside the Studio. Set `STUDIO_EXTERNAL_ASSETS_DIR` to a persistent external directory on the production machine. No raw cache is included in a Studio workspace snapshot or release. Preserve any approved source revision needed for later editing. Actual used geometry and textures are copied into the native managed registries before production, so published assets do not depend on a live Drive link.

Inspect a fetched model via `visual inspect-model PATH` or the existing Blender inspection and extraction tools. Fetch required textures explicitly; remote sidecar references are not automatically resolved. For a reviewed triangulated single-material OBJ with an optional cached compatible texture, publish using:

```sh
python3 visual_asset_studio.py external-publish-prop <source_name> FILE_ID chair_v1 --license 'ACTUAL LICENSE TERMS' --author 'ACTUAL AUTHOR' --texture-id TEXTURE_FILE_ID
```

Omit `--texture-id` for reviewed untextured assets. Rights and author must describe the actual asset; a shared link or free download is not a license. The existing prop registry validates mesh and texture and stores file ID, remote revision and SHA-256 in provenance. Multi-material models, `.blend`, rigged characters and complete sets still require the existing inspected conversion, character/rig registration or world publication paths. Do not automatically execute scripts or load untrusted Blender files with auto-execution enabled. Archive contents must be inspected separately before extraction. Review actual camera placement and performance before production acceptance.

## 1. Register a reference collection

Accept PNG/JPEG/WebP; maximum image dimension 8192, maximum 40 MP, 1–64 images per set. Original bytes and EXIF-normalized PNGs are copied locally under `assets/visual_references/<name>/` with SHA-256 hashes, source/licence records, view labels and approximate visible pixel palettes. Use only authorized inputs. Use a new name/version rather than overwriting an existing reference set. Inputs are local and private unless you explicitly share the project folder. Do not distribute private references in public archives.

Provide a reference recipe, for example:

```json
{"name":"hero_wardrobe_v1","description":"Custom outfit","license":"User-owned or authorized design; record actual terms","source":"User-provided AI fashion design","images":[{"id":"front","file":"outfit_front.png","view":"front","notes":"Front of garment"},{"id":"back","file":"outfit_back.png","view":"back","notes":"Back of garment"}]}
```

Paths are relative to the recipe file (or explicit local absolute paths). `view`: front/back/left/right/top/bottom/detail/unknown. Use separate full-body views and close-ups of patterns, footwear, jewellery, bags, hair and buttons. Label unknown/occluded details instead of guessing; provide additional pictures if essential. Prefer orthographic/neutral lighting, consistent views and unobstructed surfaces.

```sh
python visual_asset_studio.py register-images references.json
python visual_asset_studio.py image-sheet hero_wardrobe_v1 inspection.png
python visual_asset_studio.py capture source.mp4 42 frame42.png
python visual_asset_studio.py mask frame42.png mask42.png --rect 20 30 180 320
```

`capture` uses the zero-based decoded source frame index, not a 30 FPS output frame index. `mask` is a GrabCut proposal initialized by an explicit pixel rectangle strictly inside the source image; inspect and correct it. Use a same-size grayscale mask (white = keep, black = exclude) for the registered normalized image. GrabCut is not semantic segmentation. It may fail on complex backgrounds and should not be used blindly. Whole-image palettes may include background; projected crop palettes better characterize the selected region.

## 2. Reconstruct an outfit from images using actual UV coordinates

First select or create a canonical managed R6 identity using `character_studio.py`. The tool preserves the identity while changing its wardrobe. A projection recipe defines the corresponding source quadrilateral for each target body surface. Choose an actual garment region (not a photograph of the whole character including the background). Separate torso, sleeves and leg sections. Source points are pixel coordinates after EXIF normalization, ordered top-left, top-right, bottom-right, bottom-left (convex clockwise). Target sides refer to Roblox axes: front -Z, back +Z, left -X, right +X, top +Y, bottom -Y. The image is viewed from that side; the tool projects source pixels onto UV triangles via normalized local geometry and barycentric coordinates. Use a mask to exclude hair, props, hands, background and occluded areas. Do not assert unseen views are reconstructed. A shared source patch may be deliberately reused for an unseen surface only when explicitly marked approximate.

```json
{"reference_set":"hero_wardrobe_v1","identity_asset":"cinema_hero_v1","outfit_name":"reference_jacket_v1","description":"Reviewed design","patches":[{"image":"front","part":"Torso","surface":"front","quad":[[40,30],[240,30],[240,310],[40,310]],"notes":"Visible jacket front; badge and trim are observed.","size":[512,512]}],"clothing":[{"kind":"jacket","color":"#263544"}],"fabric":{"roughness":0.78,"strength":0.2}}
```

Coordinates above are examples, not applicable to arbitrary images. Allowed target parts: Torso, Left Arm, Right Arm, Left Leg, Right Leg. Up to 30 unique part/surface patches. Optional `mask` per patch is relative to recipe. Optional `clothing`, `accessories`, `fabric` use the established character recipe schema; `mesh` means existing native JSON attachment, not raw OBJ (use component conversion). For texture-based garments, omit opaque 3D overlays that would hide the projected pattern. Head/face identity is not changed through wardrobe projection. For complex face/hair changes create a new identity, not an outfit.

```sh
python visual_asset_studio.py project-outfit outfit_reference.json visual_work/outfit_v1
python visual_asset_studio.py publish-outfit visual_work/outfit_v1/outfit.json
python visual_asset_studio.py turnaround cinema_hero_v1_reference_jacket_v1 visual_work/turnaround_v1
```

`project-outfit` creates an actual body PNG, rectified input patches, a native `outfit.json`, a projection report and a dependency seal. It begins from the canonical atlas. It retains all unmapped and masked texels; it does **not** automatically synthesize the back of a garment. The report gives mapped part/surface, coverage fraction, number of texels, local palette, evidence and missing surfaces. Inspect the generated atlas and crop patches; review seam transitions, baked lighting and missing sides. Generate a new workspace to correct issues. `publish-outfit` checks the hashes of the generated atlas/recipe/report/patches, source images/masks, components, reference manifest and canonical identity before passing the recipe to the existing immutable wardrobe library. The seal detects ordinary accidental changes, not a malicious party who can rewrite both files and hashes. Preserve the work directory for provenance. Its local dependency paths are intentionally bound to the current workspace; regenerate projection if moved. Native `character_studio.py build` remains available for deliberately authored recipes, but does not enforce this separate projection seal.

The projection is orthographic approximate UV resampling, not image-to-3D reconstruction or texture inpainting. Strong perspective, wrinkles, cast shadows, color grading, curved garment surfaces, occlusion and rounded/beveled corners can produce visible distortion. Source-image shading can remain baked into textures. Use manual cleanup or procedural/artist-authored texture maps when needed. Existing canonical atlas colors remain on unmapped sides. For premium production author all important visible sides and inspect the actual rendered character; the 2D sheet is not a 3D render. Fabric maps follow the existing character engine tools, and the agent should use an explicit garment mask or authored normal/roughness maps where the default mask is inadequate.

## 3. Reconstruct individual accessories, hair and 3D clothes

Register detail images with the same intake system. An explicit component recipe selects a procedural type, native donor or custom triangulated OBJ attachment. Example:

```json
{"reference_set":"hero_wardrobe_v1","image":"front","quad":[[40,30],[240,30],[240,310],[40,310]],"category":"accessory","component":{"kind":"handbag","name":"hero_bag"},"mode":"color","notes":"Use closest procedural shape; dominant crop color is sampled; geometry is an approximation."}
```

```sh
python visual_asset_studio.py build-component bag_reference.json visual_work/bag
```

Categories: `hair`, `clothing`, `accessory`, `identity`. Procedural choices are in `CHARACTER_README.md`. The tool measures a crop's palette and assigns the dominant colour (or reviewed explicit color). `mode: texture` rectifies the crop and saves a flattened RGB texture with transparent pixels filled by a selected base colour. Use `color` for geometry whose simple UV layout cannot reproduce a complex image. A procedural garment can repeat the same texture on several panels; this is not a full unwrapping or an automatically fitted replica. The output contains `component.json` (a native recipe fragment), `component_report.json`, `reference_patch.png` and when applicable `texture.png` or `mesh.json`. Merge the fragment into a managed identity/outfit recipe, keeping relative paths rooted at its output folder or converting to explicit local absolute paths. Hair belongs to a canonical identity, not an outfit variant. For a mesh attachment use `component: {"mesh":"fitted.obj","axes":"blender","part":"Head","name":"custom_hat"}`; supply local, already-fitted geometry, or use the character tools to adjust scale/offset and inspect it. New mesh geometry must be authored or provided; image projection does not invent a three-dimensional handbag, gown, hair mesh or custom shoe. Compatible PBR textures and 3D shapes remain supported by the existing wardrobe subsystem. Use registered premium props for furniture and other static objects (`physics_studio.py register`); the reference image store can document their appearance. Visual asset engine does not implement general image-to-3D environment or furniture generation.

## 4. Import a user-provided 3D character model

**Animation-ready model requirement:** the engine is R6 with six independently rigid meshes (Torso, Head, Left Arm, Right Arm, Left Leg, Right Leg). Models may use custom shapes, textures and additional attached meshes. A source model with a single skinned mesh, R15, Mixamo, humanoid or nonhuman skeleton is not automatically retargeted. Separate/remesh/rig it into the R6 topology using explicit Blender work, or use it as a reference for a new native R6 identity. This engine does not execute arbitrary rig animations, preserve shape keys or automatically reweight imported meshes. Source animations, armatures, constraints and complex shaders are not transferred. Do not rename incompatible geometry and claim it is ready.

### Supported inputs

- Six distinct triangulated OBJ meshes with supplied UV texture or explicit color: offline, directly tested.
- A single triangulated OBJ with six named object or group sections: offline split, directly tested. Source face indices are preserved (including relative indices).
- GLB/glTF 2.0: offline metadata inventory (nodes, skins, animations), tested with a synthetic GLB. Actual model extraction needs Blender.
- FBX, GLB, glTF, OBJ, BLEND: optional Blender inventory and explicitly selected rest-mesh extraction; code supplied but unverified without Blender. Use trusted local files only. For glTF provide external buffers/textures in the expected locations; FBX/BLEND may have separate textures. Blender bridge uses factory startup and disables auto-execution; this is not a sandbox for untrusted files. Treat any complex source materials/texture dependencies as unresolved until checked. Bake a single opaque texture per rigid part or specify an actual reviewed flat color. Material baking itself is not automated by this tool.

```sh
python visual_asset_studio.py inspect-model hero.glb
python visual_asset_studio.py blender-inspect hero.glb visual_work/model_inventory
python visual_asset_studio.py extract-model hero.glb part_mapping.json visual_work/model_parts
# Offline alternative for named OBJ pieces:
python visual_asset_studio.py split-obj hero.obj part_mapping.json visual_work/model_parts --selector object --axes blender
```

`part_mapping.json` must map exactly six distinct mesh names, e.g. `{"Torso":"Body","Head":"Head","Left Arm":"Arm_L","Right Arm":"Arm_R","Left Leg":"Leg_L","Right Leg":"Leg_R"}`. Inspect actual object names first. Extraction produces OBJ geometry and inventory, not an animated character. It exports evaluated rest mesh positions in world-space, triangulates, preserves active UV per corner and transformed normals, and reverses winding for mirrored transforms. Provide reviewed material textures/colors and pivots in the next step. Complex multi-material or alpha materials need external baking/adjustments. For a one-piece rig, explicitly separate geometry first. Separate hair, hats or garments can be exported as additional fitted OBJ attachments and registered in the model recipe.

### Build the animation-compatible identity

`import-character` consumes a reviewed local recipe. See `examples/visual_assets/import_character.json` for a real complete six-part source model with textures and pivots. Choose an unused identity and version; exactly six meshes, each with one opaque texture or flat RGB color. `axes: blender` converts (X,Y,Z) to (X,Z,-Y); `axes: roblox` uses source coordinates directly. Orient source model to face Roblox -Z / Blender +Y first. Per-body part UVs must be in [0,1] with nondegenerate textured triangles. Source texture can have overlapping islands for rendering, but overlap blocks the photo-projection path. Models are bounded by the existing native mesh safety limits; large source-world coordinates should be normalized before import.

Fitting modes:

- `uniform` (default): fit each part into native R6 rest bounds using one scale per part, preserve that part's aspect ratio but may change relative body proportions. May create joint gaps if geometry differs; inspect actual fit.
- `stretch`: fit each part's bounding box independently to the native part dimensions; may visibly distort geometry.
- `local`: retain supplied part-local coordinates and native pivots; optionally specify both `center` and `pivot` (Roblox rest coordinates relative to torso) on each part. Torso center/pivot must be [0,0,0]. Use only carefully prepared meshes.
- `shared`: preserve relative source geometry proportions using one global uniform `scale` and `origin` (source torso center) after axis conversion. Each non-torso part supplies its actual source-space `pivot`; optional `center` supplies an alternate source center, otherwise use its bounding-box center. Coordinates are in Roblox space after conversion and before global scale/origin transform. Source model must already face -Z. This mode is preferred for a genuinely compatible six-part model whose proportions you want to preserve. It computes actual mesh bounds and root height. Inspect pivot connectivity and ground contact in motion.

Optional `attachments` array records `name`, `category` (`hair`, `identity`, `clothing`, `accessory`), `part`, `mesh`, `axes`, `space` (`local` = already in attached part's local coordinates in target units; `shared` = source-world coordinates with the same global shared fit), and exactly one `texture` or `color`. Hair attaches to Head. The native library protects hair/identity geometry. Wardrobe variants replace non-identity clothing/accessories by design; explicitly include desired ones when authoring a variant. Clothing built into the body mesh cannot be removed simply by switching textures. External character facial textures stay static and are protected from legacy face swaps. Managed layered face tracks cannot be applied without a separate adapted facial system.

```sh
python visual_asset_studio.py import-character model_recipe.json
python character_studio.py inspect my_character_v1
python visual_asset_studio.py turnaround my_character_v1 visual_work/model_turnaround
```

The imported model becomes a normal managed identity in `assets/avatars_classic/<identity>_v<version>/`, including `avatar.json`, body atlas, protected static head texture, import report, original recipe and integrity manifest. Source model input file hashes and license/source declaration are recorded; keep the original source separately. It can be selected in the native `cast` and reference `cast`, baked with R6 motion, camera and ground-contact systems, and reused across productions. The direct import path was tested with actual six-part OBJ geometry, texture packing and native/reference scene baking. The source model's original skeleton is not used.

Body textures are repacked into a five-part 2048x1024 atlas; the head has its own static texture. Because this differs from the native Roblox UV layout, the native painted wardrobe/templates are explicitly rejected for imported models. Supply an authored full atlas or overlays; visual asset engine image projection is allowed only after a conservative full body UV audit (up to 20,000 body triangles, rejects degenerate or texel-interior overlaps). This detects raster-scale overlaps, not all subpixel or geometric UV defects. Flat-color parts have constant UVs and must be properly unwrapped/textured before projection. Do not use default procedural garment sizing for nonstandard bodies without adjustment; imported custom geometry may need bespoke fitting. No automatic whole-body collision test or generalized 3D rig retargeter is claimed.

## 5. Inspection and correction

```sh
python visual_asset_studio.py turnaround my_character_v1 visual_work/turnaround
python visual_asset_studio.py compare reference_crop.png render_crop.png visual_work/color_check.json
python visual_asset_studio.py smoke
```

Turnaround renders four actual 270x480 Blender frames (front/left/back/right) through the existing cinematic renderer, with bounds-based framing. It generates a contact sheet and SHA-256 report; the visual-review state remains pending. Optional `--cpu` uses Cycles CPU. `compare` measures aligned visible-pixel CIE Lab Delta E 76 and crop palettes. Supply corresponding crops with comparable lighting/scale/view; this is a colour diagnostic, not semantic or geometric similarity. Inspect silhouette, material appearance, fit, pivot contact, outfit coverage, accessories, back/side details and animated clothing before approving a production. Production preview/final reviews and original audio gates remain mandatory. `visual smoke` builds two original synthetic fixtures and renders both through Blender; it fails explicitly if Blender is unavailable. `production_studio.py verify smoke` includes it after the other acceptance harnesses. No test-double frame can certify visual quality.

## 6. Reproducible bundled examples and tests

`examples/visual_assets/` contains original synthetic garment panels, valid reference/UV projection recipes and a complete compatible OBJ character with six separate pieces and textures. They are demonstration inputs, not real reference footage. `generate_fixtures.py` reproduces them. Run from project root:

```sh
python visual_asset_studio.py register-images examples/visual_assets/register_images.json
python visual_asset_studio.py project-outfit examples/visual_assets/project_outfit.json visual_work/example_outfit
python visual_asset_studio.py publish-outfit visual_work/example_outfit/outfit.json
python visual_asset_studio.py import-character examples/visual_assets/import_character.json
python visual_asset_studio.py turnaround visual_assets_example_model_v1 visual_work/example_model_render
python -m unittest discover -s tests_visual -v
```

Use new IDs/output paths for later versions. Generate UV atlases, import and projection reports and inspection sheets locally. See `ACCEPTANCE.md` for rendered acceptance. The supplied model is intentionally simple, not an example of verified top-tier visual quality.

## Automatic foreground and silhouette geometry

The authoring controller supports uniform-background foreground extraction and bounded calibrated silhouette visual hulls. See [visual reconstruction](SYSTEM_TOOLS.md#visual-reconstruction). Neither is a general neural image-to-3D generator.

## Procedural geometry

Procedural solids are built in Blender. There is no separate geometry kernel to compile.

- [Native construction](STUDIO_CONSTRUCTION.md): declarative component recipes and sandboxed `bpy` builders (boolean, lathe, profile extrusion and swept tubes through `construction_modelkit`), published as native assets.
- `python visual_asset_studio.py sculpt-assembly RECIPE`: named components with explicit mesh geometry and declared joints, published as an immutable GLB prop in the ordinary registry.

Retain the original recipe and use a new asset ID for each revision. Supply reviewed rights, source and author metadata. Inspect the published geometry and any articulation before relying on it.

### Placement, interaction and articulation

The same ordinary beat-level `props` field accepts a registered asset, for example `{"prop":"cabinet_body_v1","name":"cabinet","pos":[2,0,0],"yaw":0,"scale":1}`. Native object movement, camera targeting and supported show/hide operations use the ordinary prop path. Reusable set objects can reference the same asset with `kind: library`; a declarative world recipe can include `assets` placements. The ground-route planner uses conservative rotated footprint bounds, not a general mesh navigation surface.

The optional recipe `behavior` contains `capabilities`, `anchors` and `joints`. Anchors are normalized, ground-relative studio coordinates in studs (X right, Y forward, Z up), before instance scale and yaw. A named `seat` anchor supplies a stationary seating location; a motion target may use `{"prop":"cabinet","anchor":"handle"}`. For hand attachment, opt in with `attachment` and author/inspect the grip. The other supported opt-ins are `rigid_translation`, `spherical_collision` and `spherical_rotation`; the last two are bounded sphere approximations, not arbitrary mesh collision. Do not enable physical behavior simply because an asset is visually similar to an existing prop.

For independently articulated components, each joint names one unique GLB leaf mesh node and records `pivot` (local studs), unit `axis` and `limits` (degrees, including zero). In a beat prop, `components: {"hinge": [[0,0],[0.8,85]]}` animates a declared `hinge` in beat-local seconds and degrees. Declare and validate joints on the registered asset; a fused mesh is not an articulated assembly. Inspect actual fit and contact, and never treat authoring permission or successful geometry validation as interaction approval.

Character component recipes can use `geometry_asset` in place of a supplied mesh, with an explicit R6 body part, color and fitting parameters. They preserve source geometry provenance and follow the existing identity and wardrobe review process. This is rigid component reuse, not automatic full-body rigging or deformable clothing reconstruction.

## Donor intake

Freeze a reviewed local `.glb` or `.blend` before repairing or fitting it. The donor is copied once, is immutable under its asset ID, and records its rights, source and SHA-256. Intake does not approve the geometry.

```sh
python visual_asset_studio.py donor-intake chair.glb chair_v1 --license CC0-1.0 --author "Name" --source "Where it came from" --sha256 HASH_OF_REVIEWED_FILE
python visual_asset_studio.py donor-verify chair_v1
```

Repair a frozen donor with a reviewed recipe. The donor is never written; the result is a new `.blend` candidate plus a `.receipt.json`.

```bash
python visual_asset_studio.py donor-repair chair_v1 repair.json out/chair_repaired.blend
```

```json
{"schema": "studio-donor-repair/v1", "donor_sha256": "HASH_OF_REVIEWED_FILE", "object": "Seat",
 "operations": [
   {"op": "taubin", "seeds": [{"point": [0.0, 0.0, 0.45]}], "core_radius": 0.05, "feather_width": 0.05},
   {"op": "arap", "handles": [{"vertex": 812, "target": [0.0, 0.02, 0.5]}], "core_radius": 0.1, "feather_width": 0.1}
 ]}
```

Points, targets and radii are in the object's local space (Z up, also for imported GLB). `taubin` smooths and keeps UV seams and open borders fixed; `arap` pulls handles to targets while keeping local shape. Everything outside the zones keeps its coordinates and UVs exactly. Custom normals are stored exactly on unskinned meshes (`free_float`); skinned meshes use Blender's deforming encoding (`fan_space`), which is accurate to about 0.001. Meshes with shape keys and `.blend` donors with unpacked textures are refused.


## Authored graphic surfaces

Use [Native visual fabrication](VISUAL_FABRICATION.md) to compose exact licensed text, fonts, artwork and local or registered cast imagery, map it to named rigid surfaces and publish an immutable textured prop. `visual photograph` renders a registered cast still; `visual photograph-inspect` verifies its source revisions. `visual fabricate-art` produces artwork and evidence; `visual fabricate-prop` publishes the physical asset, including optional independent display states and measured attachment anchors; `visual fabrication-inspect --replay` verifies retained content and mapping. Place static surfaces in sets or beats, and place individually timed displays as named beat props with canonical `display_tracks`.

## Native sculpting and articulated authoring

Use [Native mesh and articulated asset authoring](NATIVE_AUTHORING.md) for signed mesh strokes, native Blender edits, sculpted hinge assemblies and explicit skinned-mesh authoring through the existing registries. These are separate from automatic transfer of imported rigs. Verify actual Blender output before accepting native geometry and performance.

### Content-bearing resources and environmental reconstruction

Use external geometry as a possible foundation, not as the source of arbitrary story-specific lettering or imagery. Compose original surface artwork, actual cast-consistent photographs and display states through `VISUAL_FABRICATION.md`; compare donor geometry against the intended surface, material slots, UVs, interaction and camera. For static translating reference footage, `ENVIRONMENT_ATELIER.md` documents local feature/camera estimation, planar and nonplanar surface candidates, verified fitting and constrained dressing. Source metadata and reconstruction candidates are not installed assets. Publish compatible local geometry and its content before binding the exact revision, instance/mount and interval; inspect the actual picture.

## Base-mesh fitting (P05.3)

Fits an owner-approved base to target proportions. Topology, UVs, weights, ARKit shape keys and the rig are kept; the base file is checked by SHA-256 and never written.

```
python3 visual_asset_studio.py base-fit roblox_female_base_rigged.blend fit.json courier_body.blend
```

`fit.json`: `{"schema":"studio-base-fit/v1","base_id":"female_r1","height_m":1.72,"measurements":{"hip_height_m":0.86,"waist_width_m":0.24},"ratios":{"head":0.85}}`

- `measurements` (metres): `head_height_m`, `hip_height_m`, `torso_length_m`, `arm_length_m`, `shoulder_span_m`, `chest_width_m`, `waist_width_m`, `hip_width_m`. Each is met within 2 mm or the fit is refused.
- `ratios` (0.75–1.35): the parameters behind those, plus `arm_girth`, `leg_girth`, `hand`, `foot`, `depth`. Do not give a ratio and a measurement for the same thing.
- A receipt `<output>.fit.json` records the solved ratios, measurements, hashes and seam gaps. Folded triangles, floating feet, wrong height or an opened joint reject the output.
- Extra meshes in the file are listed as `unfitted_meshes`. Continue with `asset-scaffold` and `asset-rung`.

## Asset rungs S0–S5

Each rung is recorded in `<asset_dir>/rung_manifest.json`, one step at a time. The command produces the evidence itself from the `.blend` (geometry check, clay views, UV audit, Identity Bible sheet, pose clearance); it does not accept report files. Failed gates exit with code 3 and do not advance.

```
python3 visual_asset_studio.py asset-scaffold model.blend hero hero_filed.blend
python3 visual_asset_studio.py sculpt-brush hero_filed.blend strokes.json hero_v2.blend
python3 visual_asset_studio.py asset-rung assets/hero hero S0 --subject-graph graph.json --brief brief.json
python3 visual_asset_studio.py asset-rung assets/hero hero S1 --subject-graph graph.json --blend hero_v2.blend
```

- `asset-scaffold` files loose objects under `MASTER_<id>` (`REF`, `BODY`, `WARDROBE`, `HAIR`, `RIG`, `EXPORT`).
- `strokes.json`: `{"schema":"studio-sculpt-strokes/v1","strokes":[{"object":"torso","kind":"inflate","center":[0,0,1],"radius":0.2,"strength":0.01}]}`. Kinds: `grab` (needs `delta`), `inflate`, `crease`, `smooth`. Coordinates are object-local.
- `brief.json` (S0): `{"schema":"studio-asset-brief/v1","description":"a lanky courier in a rain cape","height_m":1.78}`. Later rungs reuse the accepted copy; the blockout height must stay within 15% of it.
- An object belongs to the SubjectGraph part named by its `studio_part_id` property, else by its own name. S1 needs every `organic_skin`/`deforming_hero` part; from S2 every non-volume part must exist and every visible object must belong to one.
- S3 adds the UV audit and a topology audit: skin, deforming and garment surfaces are meshes with at least 90% quads, no n-gons and marked seams.
- S4 adds the hair/wardrobe fit report (no sinking into or floating off the body), Cycles normal/AO/albedo/roughness bakes (`--bake-resolution`, default 1024), and the Identity Bible sheet. `--bake-from LOW=HIGH` bakes a low mesh from a hidden high sculpt and adds displacement. `--detail <object>` (repeatable) frames the close-up; otherwise the top quarter is framed. Shape keys named `expr_<name>` become the expression strip.
- S5 needs `--poses poses.json`: `{"schema":"studio-rung-poses/v1","poses":[{"name":"bend","bones":{"chest":[30,0,0]}}]}` (degrees). A pose fails if it does not deform the mesh, makes separate parts newly intersect, or folds more than 1% of a mesh's triangles through itself.

## Phase 6 options and commands

- Recipe component `"hardsurface": {"bevel_m": 0.002, "solidify_m": 0.004, "mirror_axis": [true,false,false]}` applies the mirror, solidify, bevel, weighted-normal order. It replaces `bevel` and `modifiers`.
- Recipe component `"tier": "HERO_INTERACTIVE"` makes the final stage require watertight geometry. Channel and intended-opening checks still come from the policy.
- Recipe material `"style": "cel" | "watercolor" | "clay"` (not with `image`).
- `visual_asset_studio.py garment-drape job.json` runs the pattern drape (`pattern, source_blend, colliders, first, last, output`).
- `visual_asset_studio.py stylized-build spec.json out.blend` with `{"schema":"studio-stylized/v1","kind":"voxels"|"bricks"|"lines",...}`.
