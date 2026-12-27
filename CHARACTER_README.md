# Roblox Reference Studio — Character Identity and Wardrobe

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

Managed character identities and wardrobe integrate with the native animation and cinematic rendering systems. Script, reference and hybrid production support managed character identities and classic bundled avatars. Managed identities are opt-in; classic avatars use their compatible geometry and facial controls. Procedural assets require no cloud service or paid dependency.

## Start here

Open the project folder in Codex, Antigravity or Claude Code. Read `AGENTS.md`, `CINEMATIC_README.md` and the production-specific skill. The character CLI uses the existing Python dependencies (Pillow and NumPy). Blender is required for rendered previews and final acceptance.

Two built, reusable demonstration assets are included:

- `cinema_hero_v1`: custom R6 body proportions, braid mesh, orange hair, green trousers with stripes, expressive face and fabric maps.
- `cinema_hero_v1_winter`: the same identity with a jacket, scarf, glasses and alternate clothes. These are illustrative procedural models, not an exact reference reconstruction.

```
python character_studio.py list
python character_studio.py inspect cinema_hero_v1_winter
python character_studio.py sheet cinema_hero_v1 character_assets.png
python character_studio.py preview cinema_hero_v1
python character_studio.py smoke
```

`sheet` is an actual 2D UV/face asset inspection sheet, **not** a rendered 3D character. `preview` calls the native Blender character lineup renderer. `smoke` runs both managed assets through the native cinematic renderer in a disposable acceptance fixture; review the rendered frames before approval. Actual 3D preview requires Blender. See `ACCEPTANCE.md`.

## Identity versus wardrobe

A canonical identity is `<identity>_v<version>`; an outfit is `<identity>_v<version>_<outfit_name>`. Build recipes using `python character_studio.py build path/to/recipe.json`. See `examples/characters/identity.json` and `outfit.json`. The examples are already built; use new identity names if you want to execute the example recipes again. All output assets live under `assets/avatars_classic` where both original production paths discover them. Native cast selection uses the asset directory name. Do not edit built managed assets in place; change your recipe and build a new version. Recipes, provenance hashes and per-file manifests are stored alongside the asset. Version changes are deliberate identity changes, not ordinary outfit swaps. Keep a backup of the source reference images and recipes separately. The package records file names and hashes of optional reference images, not the actual private images.

Identity recipe fields:

- `kind: "identity"`, `identity`, optional integer `version` (default 1), `base` (bundled classic R6 asset), `description`, `references` (local source-image file paths).
- `proportions`: `height`, `width`, `depth`, `head`, `arm_width`, `leg_width`, `torso_length`, `arm_length`, `leg_length`. Each defaults to 1; height is .65–1.5, others .65–1.35. These are actual mesh/joint changes, not the old metadata-only height. Author child/adult or body-width variations through these parameters. Pose/camera bounds use the new geometry. Some existing interaction motions still use standard R6 assumptions; inspect pose fit, hands, seats, beds and footwear. No claim of R15 or articulated elbow/knee compatibility.
- `head_sculpt`: optional native head shape with signed `jaw`, `cheeks`, `temples` and `face_depth` controls in −1 to 1, each defaulting to zero within the object. The existing head UVs, neck pivot and facial timeline remain in place. The same shape transformation fits head-mounted hair and accessories, including wardrobe changes. Use side and three-quarter views to judge silhouette and closeups to check eyewear, hairline and expression. Nonzero sculpt controls need the native R6 foundation. When requesting a Starter foundation, choose native deliberately or explicitly permit the existing native fallback.
- `skin`: CSS RGB colour (supply matching outfit/atlas/templates at the same time). `keep_base_accessories`: explicit boolean, defaults false. Preserved donor attachments become identity features.
- `hair`: a list of rigid head attachments. Procedural types: `short`, `bob`, `long`, `ponytail`, `braids`, `afro`, `curly`, `bun`, `side_swept`. Use one or more components, distinct colours, scale/offset or a licensed custom mesh. Procedural hair is deliberately stylized and may need adjustment for close reference matching; no hair physics yet.
- `identity_accessories`: non-changing attachment list for defining character features. `accessories`: outfit-specific attachments. Procedural glasses use the layered face’s eye spacing. Curly and afro crowns retain face clearance and rear volume. Procedural accessory types: `glasses`, `mask`, `cap`, `hat`, `backpack`, `belt`, `watch`, `earrings`, `handbag`.
- `face`: a custom layered facial design with `ink`, `iris`, `eye_spacing`, `eye_size`, `mouth_width`, `brows`, `lashes`, `freckles`, `auto_blink`. Numeric proportions are .7–1.3. Or use `face_decal` (square static decal) instead of layered face generation. An unchanged bundled static face can also be retained. Legacy/native emotion swaps on static faces remain available and can replace the default decal; use a layered design to preserve custom facial identity during expression changes.
- `outfit`, `atlas`, or `templates`: choose at most one. `outfit` uses the native paint recipe (`top`, `bottom`, styles/colours/pattern, badge, stripes, shoes). `atlas` is a full R6 UV atlas, 1024×512, 2048×1024 or 4096×2048. `templates` accepts 585×559 `shirt` and/or `pants` and calls the native compositor; **requires the native Roblox compositing meshes** (not available here). Offline procedural painting and full atlases do not require Roblox installation. `texture_scale` 1, 2 or 4 controls generated atlas size. Scale 4 needs more memory.
- `overlays`: optional list of `{ "image": "badge.png", "box": [x,y,width,height] }` in actual atlas pixel coordinates. Use for supplied decals, patterns, and logos. Inspect mapping in Blender; a photo of a garment is not automatically UV-unwrapped by the engine.
- `fabric`: optional roughness/normal map generation (`roughness`, `strength`, `mask`, `normal`, `roughness_map`). Map dimensions must match the atlas. Explicit garment mask is preferred; fallback colour separation approximates garment areas. R6 clothing atlas roughness and normal maps are loaded into the native Blender body shader. Procedural fine-grain texture is not a physical cloth simulation. Externally prepared PBR maps are supported.
- `clothing`: rigid layered garment attachments. Types: `jacket`, `hoodie`, `coat`, `uniform`, `apron`, `armour`, `dress`, `skirt`, `traditional`, `scarf`, `shoes`, `boots`. These are basic reusable modular meshes, not exact tailored garments. Torso-bound skirts/dresses/coats may intersect the legs during poses. Procedural secondary hair and clothing motion is handled by the physics engine.

An outfit recipe uses `kind: "outfit"`, the canonical `identity` and `version`, `outfit_name`, and outfit-only fields (`description`, `references`, `outfit`/`atlas`/`templates`, `texture_scale`, `overlays`, `fabric`, `clothing`, `accessories`). Each outfit begins from the canonical asset; non-identity clothing/accessories are rebuilt. If no new body texture is supplied, the canonical body's texture is retained. Identity geometry, facial textures, hair and identity accessories are checked against the canonical hash. Arbitrary edits are rejected; do not rewrite manifests to hide modifications.

## Attachment geometry and external models

A component accepts exactly one of:

- `{"kind":"braids","color":"#d36b28"}`: a procedural type supported by the component category.
- `{"from":"ben","id":119537025570923,"color":"#a95f35"}`: reuse one accessory from an unscaled bundled donor. A tint modifies the material, not the original file.
- `{"mesh":"fitted_hat.json","part":"Head","color":"#778899","texture":"hat.png"}`: use a prepared local mesh.

All can specify `name`, `scale` (.3–2), and `offset` (three Roblox local-space coordinates). Meshes are authored in standard part-local coordinates, then scaled to the managed identity. Hair must attach to `Head`. A component's texture uses its own mesh UV, not the body atlas. The mesh format is `verts`, `normals`, `uvs` (one per vertex), `faces` (triangle indices). Blender coordinates convert to Roblox coordinates via `(x,z,-y)`.

```
python character_studio.py mesh fitted_hat.obj fitted_hat.json --axes blender
```

Triangulate the OBJ before exporting, apply transforms, and center/fit it relative to the appropriate R6 part. UV seams and split normals are retained; missing normals are computed per face. One rigid attachment and one optional supplied texture per component; this is not a general multi-material GLTF or skinned FBX importer. Complex outfits can be split into rigid attachments to several parts. Only use assets you are entitled to use. Author exact custom items in Blender or import licensed meshes; automated generation cannot guarantee appearance fidelity.

## Both production modes

**Script-to-video:** use `cast: {"hero":"cinema_hero_v1"}` in the native plan. On a beat, add `"outfit_assets":{"hero":"cinema_hero_v1_winter"}`. The canonical identity is checked. All native actions and camera systems remain available. Use `facial` as below; time anchors may be numeric seconds or native word anchors like `w2`.

**Reference-video recreation:** use the existing `production_studio.py project new PROJECT --mode reference --source SOURCE`, review the reference frames, author the scene plan with `cast`, and add wardrobe entries under each character record, e.g. `"wardrobe":{"winter":"cinema_hero_v1_winter"}`. At the relevant shot use `"wardrobe":{"hero":"winter"}`. Use numeric seconds within the exact shot clock. `reference_engine.validate` checks the identity and all managed asset files; signatures cover nested facial files and the character engine. Changing an asset invalidates approval. No extra audio is added by character engine.

For reference-driven characters, the coding agent should inspect reference evidence, inventory recurring characters, identify clothing/hairstyles/accessories from multiple views, author a versioned recipe and record the evidence paths. Build the identity once, inspect the asset sheet and actual Blender lineup, then create variants. Do not treat hidden/off-camera details as known. The procedural builder is deterministic, but interpretation of the footage and asset matching are agent-directed, not automatic photogrammetry or appearance inference.

## Facial performance and dialogue

Generated facial designs retain the same eye style, iris, spacing, eyebrows, freckles and mouth width across moods. Layered eye and mouth decals are independent. Sixteen named states: neutral, happy, grin, joy, sad, angry, fear, shock, confused, disgust, pain, cry, smug, sleep, worried, blank. Common native aliases map to these states. Five expression-strength levels, three horizontal gaze positions, and three blink levels are baked from authored numeric transitions. Auto blinking is deterministic and uses the global timeline so the same identity does not restart its blink pattern every cut. An explicit blink track overrides auto blinking for that beat. Seven mouth/viseme states plus rest: `a,e,o,u,m,f,l,rest`.

Example beat field (seconds local to the beat; combine fields at the same timestamp):

```json
{"facial":{"hero":[{"at":0,"emotion":"neutral","strength":0.5,"gaze":0,"blink":0,"viseme":"rest"},{"at":0.3,"emotion":"worried","strength":1,"gaze":-1,"viseme":"a"},{"at":0.5,"blink":1,"viseme":"m"},{"at":0.6,"blink":0,"viseme":"rest"}]}}
```

To create an approximate English spelling-based mouth schedule from reviewed, isolated actor dialogue word timings:

```
python character_studio.py visemes words.json mouth_keys.json --duration 3.0
```

`words.json` is a list of `{ "word":"hello", "start":0.1, "end":0.6 }`. The generated keys can be merged into the actor's facial track. This is not real phoneme forced alignment, speaker recognition or automatic lip-sync from audio. Explicit phoneme-derived viseme times can be authored directly for better results. Review mouth timing against the recording. Automatic phoneme recognition and speaker diarization are not implemented. Facial controls are texture-based, not shape-key or geometric facial rigging. Interpolated strength/gaze/blink are discretized; emotion and viseme selections are discrete. The combination keeps classic Roblox faces and avoids implying continuous anatomical deformation.

## Acceptance and safety

```
python -m unittest discover -s tests_characters -v
python -m unittest discover -s tests_cinematic -v
python -m unittest discover -s tests_reference -v
python cinematic.py smoke
python character_studio.py smoke
```

The `inspect` command reports possible rest-pose attached-mesh overlap by AABB vertex inclusion. Intended scalp/hat contact may trigger warnings; animated limb/garment collision, accurate triangle intersections and fit need actual Blender preview review. Do not mark those warnings as solved without inspection. The character system does not provide general skeletal IK or physical simulation. Review wardrobe, attachment fit, skin matching, pose contact, facial appearance, camera focus and scene continuity in actual renders. The included regression encoding test uses stand-in frames, not a Blender visual render. Preserve original audio rights and the reference clock. Do not overwrite original upstream source or existing user assets.

### Facial artwork and performance
Use [Portrait Composer](PORTRAIT_COMPOSER.md) to select a reviewed HD artwork, prepare a managed identity, and author emotion, strength, gaze, blink and speech with the existing facial timeline. Search the complete personal collection using `python character_studio.py face-list`; select only prepared faces and verify independent-control capabilities.

### Cast images as production resources

For in-world portraits, family/team pictures and promotional artwork, render the actual registered identities with `visual photograph` (see `VISUAL_FABRICATION.md`). Record the depicted role-to-identity mapping, wardrobe and source/rights in T13. The resulting photograph is a content resource with its own revision; it is not a native facial decal or an unrelated stock substitute. Inspect the picture before using it on a published surface and bind required image identity where the story needs it.
