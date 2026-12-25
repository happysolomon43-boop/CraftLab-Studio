# Native visual fabrication

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

Design the visible **information and physical form** of a story-bearing surface together. A sign with the correct dimensions but the wrong lettering, a photograph represented by a blue rectangle, or an empty illuminated screen is not a faithful substitute for meaningful content. The ordinary managed prop registry can hold geometry, named surface materials, exact authored graphics and local resource dependencies as a single immutable asset. The same prop works in script and reference scene plans, named beat placements and declarative sets/worlds. No separate compositing renderer or external image service is required.

## Design and evidence

Read the location brief and T12 design route in the Showrunner Protocol. Identify what must be recognizable, what must be readable at the intended screen size, and which graphics are contextual only. Copy supplied legible text exactly, including line breaks when important; distinguish observed reference content from inferred or designed decoration. Do not invent documentary events, quotations, authorizations, logos or image provenance. Use the rights-approved resources available for the production. For a picture of the cast, design and render the actual registered identities and wardrobe with the native photograph recipe. For a supplied picture retain its source and rights instead. Distinguish rendered illustration from documentary evidence. When an interface changes, design its states and their timing with the action, not just the device silhouette.

### Content design register

Use T13 (Showrunner §9.7/§16) to record what a carrier communicates, whether the viewer must read or recognize it, the exact source-supported words or actual photographic identity, the physical surface, layout/scale, frame window and interaction. Focal information receives an exact assertion and actual readable-window review. Contextual identity receives coherent visual design and set-wide picture review. Ambient surface treatment need not invent meaningful words or images. An original illustrated photograph is not proof of an actual historical event. For a reused foundation, make the missing story-specific artwork and fit it to the appropriate carrier instead of replacing the content with color. In a new creative score each placed authored text/image carrier (beat prop or named architectural mount) needs a matching content assertion in its scene; a display has complete state coverage. The compiler cannot infer whether the agent forgot a source fact; reconcile T13 before binding.

## Commands

From the Studio root, in an isolated authoring workspace:

```sh
python production_studio.py visual fabricate-art examples/fabrication/event_artwork.json visual_work/lyra_art
python production_studio.py visual fabricate-prop examples/fabrication/event_poster.json
python production_studio.py visual fabrication-inspect lyra_poster_v1 --replay
python production_studio.py visual fabricate-prop examples/fabrication/letter.json
python production_studio.py visual fabrication-inspect daniel_letter_v1 --replay
python production_studio.py visual fabricate-prop examples/fabrication/message_phone.json
python production_studio.py visual fabrication-inspect message_phone_v1 --replay
python production_studio.py visual fabrication-frame examples/fabrication/field_console.json display 12 visual_work/console_frame
python production_studio.py visual fabricate-prop examples/fabrication/field_console.json
python production_studio.py visual fabrication-tracks field_console_v1
python production_studio.py visual fabrication-inspect field_console_v1 --replay
python production_studio.py visual photograph examples/fabrication/family_portrait.json --validate-only
python production_studio.py visual photograph examples/fabrication/family_portrait.json
python production_studio.py visual photograph-inspect family_portrait_v1
```

The example names are not preinstalled. Choose new names and revisions to publish variants. `fabricate-art` produces a fresh output directory with PNGs, a composition report and the original resource snapshot; it does not register a prop. `fabricate-prop` creates a rigid, textured managed mesh with named material slots, optical properties and evaluated display schedules where authored. `fabrication-inspect` verifies the immutable registry entry and returns the complete surface/lettering/imagery evidence. `--replay` regenerates the composition, mesh and atlas from the published resource snapshot and compares the recorded evidence and decoded texture pixels. Reproducibility is for a compatible Pillow/FreeType and compression environment; a different renderer build may produce different pixels. No command here grants rendered acceptance.

## Artwork recipe

Schema `studio-fabrication/v1`. Top-level `resources` and `artworks` maps use lowercase identifiers. Resource values contain `kind` (`font` or `image`), `license`, `source`, `author`, and exactly one of `path` (relative to recipe directory, no traversal) or `studio_font` (fonts only: `fredoka`, `montserrat_800`, `montserrat_900`) or `photograph` plus `revision` (registered image only; see below). The bundled fonts retain their existing SIL Open Font License terms. For other fonts and images supply authorized local resources. No network fetching, executable SVG, HTML or arbitrary Python. Single-frame PNG, JPEG and WebP images are supported. Resources are snapshotted with SHA-256 hashes; no hidden default font or silent resource substitution.

Each artwork has `size: [width,height]`, `background: '#RRGGBB'` or `'#RRGGBBAA'`, and either an ordered `layers` list or a structured `layout`. `category` is optional. Coordinates are pixels from the top-left. Rectangles are `[x,y,width,height]`. Layers have unique `id` and are composited in listed order. Use the following strict layer contracts (all other fields rejected):

- `text`: `bounds`, `text`, `font` (resource ID), `font_size`, `color`; optional `align` (left/center/right), `valign` (top/center/bottom), `line_spacing`, `tracking`, `stroke_width`, `stroke_color`, `axes` (all variable font axis values in the font's order), `direction` (ltr/rtl), `language`. Explicit newlines are preserved. Set `wrap: "word"` for measured word wrapping without changing the authored content. No silent shrinking or cropping. Natural font kerning/shaping is retained by default. Custom tracking is limited to simple ASCII; directional/language-specific shaping requires Pillow RAQM and an appropriate font. Missing glyphs detected by the font fallback-mask check are rejected; still inspect complex scripts and font coverage. Overflows, fully transparent text, clipped text and later layers obscuring authored ink are rejected. The contrast/occlusion checks are conservative pixel diagnostics, not OCR or proof of projected legibility.
- `rectangle`: `bounds`, `fill`; optional `outline`, `width`, `radius`.
- `ellipse`: `bounds`, `fill`; optional `outline`, `width`.
- `polygon`: `points` (array of in-canvas XY pairs), `fill`.
- `path`: `points`, `fill`, optional `width` (open polyline with rounded joins; author sampled curves explicitly).
- `gradient`: `bounds`, `from`, `to`, `axis` (x/y), linear RGBA interpolation.
- `image`: `bounds`, `resource`, `fit` (contain/cover/stretch), optional `crop` (source pixel bounds), `radius` (rounded mask).

All layers may have `clip` (rectangular canvas mask), `opacity` (0–1), and `shadow: {offset:[dx,dy], blur, color}` (integer offsets, Gaussian blur). Use independent layers for arbitrary typography, graphic hierarchies, icons and layout. Reuse a shared recipe design and its licensed resources across related objects, but publish every distinct physical asset under its own immutable ID. A poster and ticket can use the same authored palette and motifs without sharing a misleading asset name.

Bounds: canvas dimensions 16–4096, aggregate 16,777,216 artwork pixels, up to 64 artworks/resources, 256 layers per artwork with bounded pixel work, 48 MB total resource bytes. Input images max 8192 in either dimension and 16,777,216 pixels. No vector editing UI, font downloading, automatic typography imitation or free-form shader graphs.

## Structured graphical design

Use a layout where content relationships matter more than absolute pixel positions. The complete `examples/fabrication/field_console.json` describes a reusable instrument interface with nested layouts, a local component instance, tokens, a curved vector trace and canonical data-driven motion. Direct layers and structured layouts share the same compositor, exact content checks and immutable publication.

A layout node has `id` and `kind`. Containers are `row`, `column`, `grid` and `group`:

- `row` and `column` distribute available space along their main axis. A child may specify a fixed integer `extent` or a positive `weight` for the remaining space. Fixed extents and weighted allocations must fit; allocation closes to exact pixels.
- `grid` uses integer `columns` and equal-weight rows and columns. `group` uses local child `bounds` for authored placement within its content rectangle.
- Containers support integer `padding` (one value or top/right/bottom/left), `gap`, a background, `opacity` and rectangular `clip`. Bounds remain inside the parent; authored lettering cannot be clipped or obscured. Node identifiers must be unique after component expansion.
- A `component` node names a registered template in the artwork's `components` map. Its expanded layers receive an instance-name prefix. An optional `data` object supplies local binding overrides. Recursive components and unbounded expansion are rejected.
- `tokens` hold reusable design values; `data` holds values for content or properties. Use `{"token":"accent"}` or `{"data":"record.status"}` as an authored property value. These are declarative lookups, not expressions, scripts or arbitrary object access.

A `vector` leaf accepts `commands`, `fill`, optional `closed`, `width` and `samples`. Coordinates are normalized to its allocated rectangle. One contour begins with `["M",[x,y]]`; append `L`, quadratic `Q` or cubic `C` commands with their respective endpoints/control points. An open contour renders as a stroke; a closed contour renders as a filled polygon. Multiple contours can be authored as distinct leaves. Sampling is bounded. `gradient_stops` accepts `bounds`, ordered `[offset,color]` pairs covering 0–1 and `axis` (`x`, `y` or `radial`). Use the actual image at delivery scale to evaluate fine type, curved strokes and contrast.

Use measured typography, sufficient space for the wording and a coherent visual hierarchy. The available font shaping, alignment, multiline spacing and optional word wrapping retain the exact text in the content report. Complex editorial typography, arbitrary vector boolean operations and nonrectangular group masks require additional authored geometry or raster resources; do not claim they are provided by these contracts.

## Cast-consistent in-world photography

A photograph is a native one-frame scene, with a chosen cast, place, wardrobe, expressions, pose, camera and light. It is a prepared resource for the story world, not an alternate production mode or automatic evidence of an event. Use a family portrait, team picture or publicity still only when the depiction is supported by the source or expressly designed as fiction. The identity is not inferred from a face name: choose the exact registered classic character or compatible Character Atelier identity used in the film. For a different outfit select an identity-consistent registered wardrobe variant. Do not relabel another actor as the same person.

Use `examples/fabrication/family_portrait.json` as the complete `studio-photograph/v1` recipe. The required fields are `schema`, `asset`, `logical_id`, `revision`, `license`, `author`, `source`, `cast`, `set`, `camera`, `resolution`. The optional `cinematic` object uses the ordinary cinematic configuration. Use `asset` equal to `<logical_id>_v<revision>`; `set` is an installed set. The cast mapping contains 1–32 named roles with `identity`, `place:[x,y,yaw]`, optional `wardrobe` (registered character ID), `pose` (native channel/value map excluding root X/Y/yaw), and `facial` (a single supported state, without `at`). The camera requires `tx,ty,tz,dist,az,el,fov`; resolution is `[width,height]`, each dimension at least 128 and at most 4096, at most 4,194,304 pixels. Compose the photograph for its eventual physical print or display aspect. The native renderer provides the character, set, camera and lighting; stills use zero motion blur. Publish external texture maps in the managed geometry first, not through arbitrary photograph-local paths. This contract does not substitute a custom articulated replacement for its native proxy.

`visual photograph RECIPE --validate-only` builds the real one-frame native scene and reports its dependencies without invoking Blender or publishing an image. Without that flag it requires the configured supported Blender executable, renders the native still and publishes a new immutable photograph under `assets/fabricated_photographs/<asset>/`. The publication retains image, source recipe, native bake, renderer report and manifest with character, wardrobe and set revision fingerprints. Missing prerequisites or render evidence stop publication. `visual photograph-inspect ID` verifies the stored publication and returns the image hash and exact revision. The rendered still must be visually inspected before it is used: verify identity, expressions, pose, props, appearance, framing and intended depiction. A valid manifest is not artistic approval.

To place that picture in a poster, book, frame, badge or screen, declare a resource in a fabrication recipe as follows (replace `REVISION` and rights values with the actual values returned by `photograph-inspect`):

```json
{"kind":"image","photograph":"family_portrait_v1","revision":"REVISION","license":"ACTUAL LICENSE","author":"ACTUAL AUTHOR","source":"ACTUAL SOURCE"}
```

Use the resource ID in an ordinary `image` layer. The composition snapshots the registered PNG and binds its immutable image and source revisions. A missing or altered picture, changed source character/wardrobe/set dependency or mismatching rights declaration blocks consumption. To change an appearance intentionally, publish a new photograph and consuming physical asset, and explicitly adopt them in the production. Never rewrite a prior publication. The original photo and its consuming asset may have different declared authors and rights; record both accurately.

## Physical recipe

A prop recipe includes the same `schema`, `resources`, `artworks`, plus `asset`, `logical_id`, `revision` (integer 1–999999), `license`, `source`, `author`, `category`, `surfaces`, `components`; optional `displays`, `programs`, `assembly`, `information`, `art_direction` and `attachment` define visual states, canonical behavior, physical relations, content provenance, artistic intent and measured attachment capability. `asset` is exactly `<logical_id>_v<revision>`. Supply actual rights declarations for the manufactured geometry and design; source resource rights are recorded separately. Each named surface uses exactly one of `artwork` (artwork ID) or `color` (opaque hex), with optional `roughness` (0–1, default .65), `metallic` (0–1, default 0), and `emission` (0–5, default 0). Authored optical properties include `ior` (1–3), `transmission`, `coat`, `coat_roughness` and `anisotropy` (0–1). These map to the native Principled shader. Printed surfaces are opaque; composite transparent graphic layers onto an opaque background for a physical prop. Emission is a static shader property, not an animation or a guarantee of lighting contribution.

A `box` component contains `id`, `kind`, `center`, `size`, `surfaces` (all six keys `front`, `back`, `left`, `right`, `top`, `bottom` mapped to surface IDs), optional `yaw` in degrees. Studio Blender XYZ, Z up, studs; front faces negative Y, rear positive Y. Front art reads left to right when viewed from the front. A `mesh` component contains `id`, `kind`, `vertices` (XYZ), `uvs` (one top-left normalized UV pair per vertex, 0–1), `triangles` (zero-based index triples), `surfaces` (one surface ID per triangle). Split vertices explicitly where UV seams differ. Use reviewed donor geometry converted to this explicit rigid mesh contract or design original geometry. Complex donor materials, rigging, shape keys and arbitrary OBJ/GLB material conversion are not automatically translated. Inspect winding, UV fit, physical size, surface aspect, component clearance and visible finish; UV mapping is not automatic unwrapping or distortion repair. Components may be combined to model page edges, frames, backing boards, panels, bezels, packaging and other static assemblies. All surfaces/artworks must be physically mapped; degenerate mapped UV triangles and degenerate geometry fail. Up to 128 named surfaces, 256 components and 60,000 triangles total. A bounded atlas with eight-pixel replicated borders prevents ordinary edge filtering from directly sampling adjacent tiles; distant mip filtering still requires picture review. Registry normalization centers X/Y bounds and places lowest Z at zero.

Publication retains `mesh.json`, `texture.png`, `fabrication_source.obj`, `fabrication_recipe.json`, `fabrication_inputs.zip`, `fabrication_evidence.json`, and `manifest.json`. The report maps component faces to named materials, triangles and atlas tiles, and records exact text, image resource fingerprints and composite pixel hashes. The renderer verifies mapped UVs and assigns named material slots to the actual loaded mesh. Explicit cinematic color replacement on a fabricated artwork material is rejected; automatic semantic material guesses are skipped on these surfaces. Explicit material changes and grade/lighting still need visual review.

### Physical assemblies and protected information

`rounded_panel` describes a closed rectangular extrusion with rounded corners: `id`, `kind`, `center`, `size` (XYZ, studs), `radius`, `surfaces` (`front`, `back`, `edge`), optional corner `segments` and `yaw`. The shared construction geometry toolkit supplies outward-wound cap and edge triangles with their local surface UVs. Choose the appropriate physical thickness and separately model meaningful structural, display and optical components.

`native_surface` accepts a rigid portable mesh produced by `visual native-foundation-portable` from an inspected native mesh. Supply `id`, `kind`, `portable` (the exported JSON object), `surface`, `studs_per_unit`, `offset` and optional `yaw`. The geometry and attribute fingerprints are checked, Blender UVs are converted to the artwork coordinate system and the mesh is assembled with the other named surfaces. The original source and inspection fingerprints remain in the recipe. This is a rigid, single-surface bridge; split donors into meaningful reviewed parts as needed. Skin weights, shape keys and complex shader graphs belong to their own native publication routes. A portable input fingerprint alone is not proof that an asset was genuinely inspected; retain the source and actual inspection evidence.

An optional `assembly` declares `unit: "stud"`, a `parts` map covering every component (each has `role` and `purpose`), and `relations`. Relations name `id`, `kind`, `a`, `b`, `tolerance`, with `distance` for `clearance`, `axis` for `aligned`, or `axis` and `side` for `mount`. `support` needs no additional parameters. These are measured analytic bounding-box constraints from the shared construction geometry toolkit; they do not prove physical mesh contacts or mechanism operation.

An optional `information` declares `purpose`, `sources` and `protected_content`. A source has `description`, `basis` (`observed`, `stated`, `estimated`, `authored`) and an optional resource ID. Protected content entries name `artwork`, `layer`, exact `text` and `source_ids`. The wording is verified in each reachable program composition as well as in the publication report. An optional `art_direction` contains the production's seven complete protected artistic dimensions. Its exact fingerprint must match the registered direction when adopted through the production's reuse route. These contracts do not replace T12 route comparisons, T13 information design or native artistic review.

Optical surfaces use explicit authored shader values. Separate physical surfaces when the design requires layered optics, structural support and emissive artwork. The material loader does not infer a complex material graph or simulate every physical coating. Native view tests remain mandatory.

## Functional display surfaces and hand interaction

A phone, monitor, departure board or other changing display is built from actual physical components, with a separately named artwork-bearing surface. Use `examples/fabrication/message_phone.json`: it specifies the body, display, material properties and two composed messaging states. `displays` maps each surface ID to `initial` and `states`, where the latter maps named state IDs to artwork IDs. The initial artwork must also be the surface's base artwork. Each state must be a distinct visible composition on the same canvas dimensions. Manually authored states allow up to eight displays and 64 states total, 2–32 states per surface; functional programs have their own bounded state count. All displays remain subject to the atlas pixel budget. Publication creates an independent immutable atlas for each surface/state without changing the geometry, UV layout or other surface pixels. Emission belongs to the actual screen material. Use named artwork states for intentionally discrete content changes, or a functional program for interpolated, data-bound compositions evaluated at every canonical frame. Neither route executes a live application or recognizes touch automatically.

A named beat prop with `display_tracks` has one canonical schedule throughout the film. Keys are `[absolute_integer_frame,state_id]`, **not beat-local seconds**; the first key is frame zero, later keys strictly increase, and all frames lie within the established total frame count. Include every declared display surface. Each occurrence of the same named instance must carry the same asset and full schedule. Independent instances can have independent schedules even when they share one published asset. For a 72-frame film, after publishing the example phone:

```json
{"name":"hero_phone","prop":"message_phone_v1","pos":[0,0,0],"display_tracks":{"screen":[[0,"typing"],[30,"received"],[56,"typing"]]}}
```

The example position is only a placement placeholder for authoring; calculate the actual initial pose from the intended grip. Each baked segment inherits the state active at its first frame; the runtime selects the exact published atlas at each frame, independent of rendering order. Static set placements use static artwork; changing displays belong to timed scene props. A functional program belongs to a named beat prop with its full protected schedule. The timing is not restarted at a cut.

### Canonical functional programs

A `programs` map associates a named artwork-bearing surface with a declarative program. The surface must have a unique structured artwork foundation and cannot also be owned by `displays`. Use `frames` and `fps` (24 or 30) matching the canonical production clock, `initial` scalar data, named `states` (data patches), `initial_state`, ordered `events`, explicit `transitions` and numeric `tracks`.

- An event contains `frame`, `event` and optional `set` data patch. A transition contains `from`, `event`, `to` and optional `set`. Invalid transitions and ambiguous state/event pairs are rejected. State entry, transition and event patches execute in that order and persist until changed.
- A track defines `keys: [[frame,value],...]`, `interpolation` (`step`, `linear`, `ease_in`, `ease_out`, `smoothstep`) and optional `round` (decimal precision 0–6). Tracks must begin at zero and have one writer per property. Use `round: 0` for integer pixel dimensions.
- The evaluator reconstructs the data state from the canonical frame and registered event history. Rendering order, cuts and random access do not change the result. Compositions are evaluated on each frame; identical expanded specifications share a display state. Published state atlases and schedules remain immutable.
- `fabrication-frame` inspects the evaluated state and its actual composed pixels without publishing. `fabrication-tracks` returns the exact program keys for the published asset. Copy them into the named prop's `display_tracks`. Both the full production schedule and each baked segment are checked against the program. A programmed carrier cannot be silently retimed or placed as an unscheduled beat prop.

A program selects `delivery: "stream"` or `delivery: "atlas"`. Both use the same deterministic canonical state machine. Stream delivery verifies each composition before publication and retains its composition, resource, pixel and PNG fingerprints, rather than storing a whole-object atlas for every state. The native renderer generates only the required independent surface image, with its own UV mapping. The program supports up to 4,096 frames, without the compact atlas route's 256-composition ceiling. Aggregate preflight pixel work is bounded to 1,073,741,824 pixels; decoded active texture pixels are bounded by `STUDIO_FABRICATION_TEXTURE_PIXELS` (default 16,777,216). Content-addressed per-bake image caches recover missing or corrupt images using immutable resources and protect actively loaded images from eviction. The native launcher supplies the Studio host Python for rasterization. This is deterministic render-time composition, not a live external application or unlimited simulation.

`compound_vector` combines closed normalized Bézier contours with ordered `union`, `difference`, `intersection` or `xor` operands. Supply `bounds`, `fill`, and `operands` containing `operation` and `commands`; the first operation is `union`. Optional `samples` and `antialias` control bounded curve sampling and raster quality. Holes remain transparent; invalid or empty results fail explicitly. Text layers may use `flow` with `columns`, `gutter`, `paragraph_spacing`, `first_line_indent`, `justify`, `widow_lines` and `orphan_lines`. Measured font ink and line boxes preserve exact wording, balance columns and reject overflow. Gap justification supports simple Latin text; shaped scripts use ordinary alignment. Arbitrary rich-text runs and automatic font substitution are not supplied.

### Functional controls and mechanisms

The optional `interaction` contract declares `controls` by name with a published `mapping` (`component:side`), normalized top-left `region: [u,v,width,height]` and world-stud `tolerance`. Its `events` name `id`, `control`, `actor`, `contact`, canonical `frame`, `response_surface`, `response_event` and integer frame `delay`. The response must be authored at exactly contact plus delay. Both frames must belong to the visible named prop placement. Author the actor contact through Contact Craft. The native renderer projects its measured full-weight anchor onto actual evaluated world-space triangles and checks the barycentric UV, control region and distance. An absent contact, wrong control or excessive distance fails verification.

The optional `mechanisms` map declares `hinge` and `slider` actuators with `component`, `kind`, normalized `axis`, authored XYZ-stud `pivot`, `limits` (degrees or studs), `program` (surface ID), and numeric `field`. One actuator owns each component. Native shape-key bases give the exact rigid transform at canonical frames, preserving topology and UVs. Native geometry witnesses and maximum residual are verified against the intended transform. Use physical clearance checks and inspect playback; arbitrary linkages, forces, collision-free travel and exact subframe rotation are not inferred.

`examples/fabrication/instrument_console.json` demonstrates independent streamed artwork and an actuated hinge together. Publish, inspect and review its native picture with the existing production workflow.

The optional `attachment` object has `anchors` mapping measured names to XYZ stud coordinates **after registry normalization**. An asset with valid anchors declares `attachment` capability. Use the existing `motion.attachments` contract for a named prop: actor, limb, prop, `at`, `until`, `orientation`, `grip_offset`/`offset` and optional `rotation` as documented in `MOTION_README.md`. Pose the hand and device, measure the initial placement and grip offsets, and align the display with the hand. Attachment times are beat-local; display keys remain canonical. Render the grip, any authored tap pose, sightline and state change over the same interval. Measured prop anchors are metadata, not automatic grasp or touch solving. For a calibrated contact solve use only its supported rig/target contract. A new creative score must use a managed fabricated phone with a named attachment and authored pose for held screens, not the stock `hold` phone; author a registered graphic photograph rather than selecting a symbolic shelf photograph.

## Use in the production

A published asset is an ordinary installed managed prop:

```json
{"prop":"lyra_poster_v1","name":"event_sign","pos":[3,0,0],"yaw":0,"scale":1}
```

Use a `library` object in a custom set or an `assets` placement in a world recipe for static architectural graphics. A named beat prop is required for an individual mandatory prop binding. For a reference set with inaccurate stock decorations, construct a suitable replacement declarative set or choose a foundation without conflicting placeholders, then place the actual authored asset. Do not overlap a new design over a visibly wrong stock image. Choose or build a set whose actual furnishings support the design; a graphic surface with the wrong content cannot satisfy the brief. There is no global mutation of existing stock sets. A set's revision includes its managed dependencies; a set placement is not an individually bound beat prop.

Refresh `tools creative-context` after publication. `inventory --query` exposes fabricated text, surface metadata, display states, photograph dependencies and revision descriptors. Use `tools tool-catalog`/`tools match-tools` with `fabrication`, `photography` or `display`. Bind actual returned capabilities in typed `requirements[]`: `mapped_graphic_surface`, `static_graphic_content`, `authored_typography`, `authored_surface_imagery`, `identity_bound_imagery` (registered photograph), `dynamic_display` and `functional_visual_state` (published display states), plus `attachment` where registered. A mandatory dynamic capability requires an explicit schedule for the bound instance. The revision seals authored pixels; use exact `content` assertions as specified below to bind the required words, image resource or state to a named surface and canonical interval. Rigid attachment does not imply articulated hinges or a calibrated hand-contact solve.

The loaded-surface report records actual managed object IDs, revisions, content fingerprints and surface IDs. `fabricated_display_states` additionally records the named instances, their revision, each surface’s atlas hashes and applied states at canonical frame indices; the required-feature verifier checks the scheduled states. Applied-state receipts are renderer observations, not evidence that the camera saw the display. It is not proof of camera readability. Inspect the composed image and atlas, staged stills at intended camera distance, and the encoded shot. Look for mirrored text, wrong aspect, illegible scale, occlusion, incorrect orientation, missing texture, glare, contrast and material/lighting conflicts. Check the entire interval over which content matters. Repair in the owner recipe/geometry/material/camera, publish a new immutable ID, adopt through the production's supported revision/review path. Cache dependencies include the fabrication code and published assets. A coordinated job can publish ordered `fabrications` (photograph, prop or world); use the actual known revisions in sealed dependent recipes, or publish and inspect an upstream resource before sealing its consumer.

For static environmental graphics, the [Environment Atelier](ENVIRONMENT_ATELIER.md) binds published props by exact revision to named wall or support mounts. Graphic wall mounting checks the named outward artwork surface, aperture overlap, orientation and conservative construction fit. This is a physical placement contract, not a screen-space overlay. Use beat props for individually timed or moving graphic assets; do not mount changing display assets into static set geometry.

## Exact content and encoded review

A typed creative requirement with content-specific capabilities must include `content` (1–32 surface assertions). For a prop, use its named beat instance; for a static architectural graphic use a set requirement with its named `mount`. Every assertion names a `surface` and at least one of `text`, `images` or `pixel_sha256`. `text` maps authored layer IDs to exact strings (including line breaks); `images` maps authored image layer IDs to `{sha256}` or `{photograph,revision,cast?}` (optionally both). `cast` is the complete photograph role-to-identity map; the registered photograph dependency includes the actual wardrobe and character revisions. `pixel_sha256` checks the actual composed artwork fingerprint. Prepared displays require a `state` active throughout the canonical interval. Streamed surfaces check exact text, image or pixel assertions at every covered frame, with an optional state restriction. One surface assertion per mount/surface per requirement; use separate intervals for different states. The values must come from the actual inspected resource and source brief, not a guessed hash.

Example content fragment on a typed phone requirement covering the received-message interval:

```json
{"content":[{"surface":"screen","state":"received","text":{"message":"Don't come home\ntonight."}}]}
```

An environmental set requirement may instead include `{"content":[{"mount":"event_identity","surface":"print","text":{"name":"LYRA"}}]}`. For an exact image, supply the registered image resource hash or a photograph ID and its real manifest revision. A known depiction does not establish that a factual event occurred. For each scheduled display in a creative score, bind exact content assertions for every displayed surface in every scene containing the schedule; split requirement intervals at state changes. Incomplete or contradictory coverage fails compilation. Retime, optical transition and replacement windows may not overlap an exact-content interval: author the required state on the native canonical clock and edit outside it.

At each required frame write, the renderer checks the named instantiated mesh, its immutable revision, assigned material slot, direct image node and actual atlas file fingerprint. `required_content_loaded` records the required surface and exact covered frames; missing or changed records fail manifest verification. These records prove the selected input texture and mesh/material association, not unobstructed rendered pixels. Creative review extracts full native output resolution first/middle/last frames of each required shot interval; complete every `content_reviews` row with those actual frame references and a real observation of the depicted information, orientation, legibility, glare, obstruction and timing. Review continuous playback as well. Never approve from the atlas, render receipts or sparse samples alone.

## Verification

```sh
python -m unittest discover -s tests_fabrication -v
```

These tests exercise actual Pillow composition, immutable registry publication, replay, mapped geometry, native planning, independent display timing and photographic native bakes/dependency contracts. Synthetic photograph and Blender-adapter fixtures are not real rendered imagery. On the configured host, inspect a mapped poster and letter; render and review a registered cast photograph; manufacture a frame or promotional prop containing it; render an attached phone through the state change and a cut. Check text/identity, material appearance, grip, actual screen content and encoded continuity at intended scale. Use the ordinary preview/review/verify/release sequence. Never substitute successful validation or a receipt for picture and sound acceptance.


### Production-bound functional carriers

The managed carrier revision remains immutable. The production controller compiles `carrier_contracts` for advanced reused carriers at design enrollment or amendment, pins the content digest and canonical schedule, requires the actual `streamed_surface`, `canonical_mechanism` or `surface_control` capability as applicable, and checks exact information assertions before engineering. Every programmed surface needs protected T13 contextual review covering its visible instance interval. A contact event needs the exact enrolled actor/carrier interface, not an unrelated interaction requirement. Rehearsal rejects a missing schedule or missing full-weight authored Contact Craft sample. Native preview and final receipt replay uses the registered rehearsal bytes and verifies display, contact and mechanism evidence throughout each canonical beat. Elevation and final acceptance inherit those current fingerprints. No diagnostic grants a production gate.

Existing ordinary fabricated props and manually scheduled displays remain supported. To derive a streamed revision from a prepared functional asset:

    python production_studio.py visual fabrication-migrate ASSET NEW_REVISION

The command retains the old publication, reconstructs the new one from the packed input snapshot, verifies the geometry, atlas, rights and exact evaluated artwork/content at every canonical frame, and retains the parent asset and recipe fingerprints in the derivative. Select the new revision through ordinary design revision, never by editing a previous registry entry. Existing projects using advanced functional assets must renew affected production evidence when enrolling the protected carrier obligations. Add the applicable capability tags and T13 study, retain all previous exact assertions, and use `revise` with the current generation. Remove any stale generated `carrier_contracts` snapshot from the authored amendment so the controller can compile its new exact snapshot. Released projects remain immutable.

Run the isolated native diagnostic suite with:

    python production_studio.py fabrication-benchmark run OUTPUT_DIRECTORY
    python production_studio.py fabrication-benchmark verify OUTPUT_DIRECTORY

It constructs an original instrument with an evaluated armature-operated control and a canonical hinge response, a bound editorial carrier and a wayfinding panel. It checks actual native frame receipts, physical assembly, exact content, encoded portrait playback and asset revisions. Diagnostic output is not a registered eight-stage production or a universal artistic quality certificate.


### Rich multilingual composition

A text layer may declare `rich` with ordered `runs`, optional `columns`,
`gutter`, `indent`, `spacing`, `justify`, `direction`, `wrap`, `widow` and
`orphan`. The concatenated run text must equal the protected `text` verbatim.
Runs support explicit font resource IDs, size, color, italic, underline, strike,
rise, tracking, language and bounded OpenType feature switches. Native
Pango/Cairo shaping uses a private Fontconfig resource set; absent glyphs or
overflow fail rather than substituting unregistered fonts or shrinking text.
Install the native Pango, Pangocairo, PangoFT2, Fontconfig and GObject libraries
alongside the host Python dependencies. Font coverage and resource hashes remain
part of publication replay. Rich layouts are bounded to 256 runs and 12 columns.

### Linked physical mechanisms

A carrier may declare `mechanism_system` alongside its named mechanisms.
Specify `substeps` (2–32 per canonical frame), `parents` (child to parent),
`couplings` (driver, ratio, offset), `servos` (mass, stiffness, damping,
initial_velocity), `clearances` (id, a, b, distance) and
`max_interpolation_error`. Dependency cycles, conflicting authored targets,
out-of-limit motion and uncertified swept clearance fail closed. The native
adapter interpolates affine component transforms at substeps and measures
evaluated geometry. The conservative swept AABB test covers only the declared
forbidden pairs, for this actual interpolation. Open-tree linkages and
effective spring-damper response do not imply arbitrary rigid-body contact,
closed-loop mechanism solving or collision impulses.

`examples/fabrication/linked_console.json` is an original linked-carrier
diagnostic. Its native worker records evaluated canonical and substep
geometry separately from the rendered endpoint images. It grants no production
approval.

### Planar source comparison

An observed T13 surface study may include `source.comparison` with four
ordered visible landmark names in `corners` (top left, top right, bottom right,
bottom left), a bounded rectification `size`, `minimum_ssim` and
`maximum_mean_delta_e`. The thresholds belong to the protected source study.
Actual registered source and candidate crops are rectified using the named
correspondences and compared by structural similarity and mean CIE Lab
Delta E 1976. This is a measurement of visible planar correspondence, not
general reconstruction or an artistic verdict. Do not impose photometric
identity on a deliberately stylized design without a source-grounded reason.

### Native construction from authored recipes

Static authored carriers can be used directly in the craftsmanship construction
scene as `kind: "fabrication"` with a local `recipe` and explicit
`metres_per_stud`. Register the recipe and its resources in the specification
source ledger and use the normal construction candidate and native publication
contracts. See `STUDIO_CONSTRUCTION.md` and
`examples/construction/fabricated_guide`. This route does not silently discard
dynamic surface schedules, mechanisms, attachments or interaction.


### Measured editorial spacing and travel stops

Rich editorial text may declare `justify_limit` (proportional natural line advance expansion in [0,1]) with `justify: true`. Actual shaped line advances determine whether the entire text uses justification or consistent ragged alignment. No words or styles are altered. `column_order: "rtl"` places the first shaped column at the right of the available column region without reordering protected text.

A `mechanism_system.contact_stops` mapping identifies declared clearance IDs and specifies `restitution` in [0,1]. Contact-limited systems have one independent dynamic servo and dependent coupled joints. When a proposed native substep would violate a stop's swept clearance, conservative bisection determines a clearance-certified endpoint and the authored coefficient reverses the servo velocity in joint space. The receipt records sample, clearance IDs, fraction, joint position and incoming/outgoing velocity. Unconfigured clearance violations still fail. This is a bounded geared servo-stop model, not arbitrary rigid-body collision or friction/manifold simulation. See `examples/fabrication/stopped_console.json`.
