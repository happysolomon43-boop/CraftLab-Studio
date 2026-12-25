# Environment Atelier — architectural construction and spatial identity

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

A location is a constructed performance space, not a palette of blocks. Read the [Showrunner Protocol](Showrunner_Protocol.md) §§9 and 15, [Native visual fabrication](VISUAL_FABRICATION.md), and the source brief before choosing a construction route. Build distinctive structures, functional openings, fitted fixtures, actual materials and the graphic content the location communicates. Reuse reviewed native or acquired components when they earn the design; construct or adapt the rest. An authored world should survive the intended camera coverage, not merely one favorable still.

## 1. Design the space before selecting geometry

- Separate source observation, scale estimates and authored choices. Establish the place's purpose, recognizable structural proportions, period, palette, finishes and significant lettering or imagery. In a reconstruction, do not turn guessed content into observed fact.
- Establish actor heights, widths, contact marks, door clearances, support surfaces, camera approaches and practical-light positions in studs. Partition the floor into useful zones with clear circulation. Design the structural shell, then fit the larger assemblies, then the story-bearing objects and their surfaces. Keep deliberately empty space empty.
- Compare existing and cached geometry, authorized indexed candidates, native construction, Forma/sculpt and fabricated surfaces. Search cannot manufacture a particular event's identity or a particular letter. Compose those resources from the actual story; use registered cast photographs where relevant. Make complex profiles, furniture, ornament and nonrectangular parts with the managed geometry tools, then place their exact revisions.
- Decide whether a door, device or object is architectural scenery or an individually animated object. Static geometry belongs in the set; moving props, changing displays and timed attachments belong in the beat with a named instance. Do not hide a duplicate static version behind the moving one.

## 2. Architectural recipe

`tools world` publishes `kind: architecture` through the ordinary native set registry. `tools world-inspect --recipe` compiles and inspects without publishing. No code is executed from a recipe. All positions are native studs, X/Y horizontal, Z up, angles in degrees; a managed asset's base origin is centered horizontally and grounded at its lowest point. Use explicit finite dimensions. The construction envelope spans at most 160 studs per axis, with geometry from −1 to 40 vertically. A recipe has at most 2,048 emitted objects, 64 walls, 128 fixtures, 256 placed assets, 32 zones, 64 point lights and 16 route checks; stricter per-field and navigation budgets are validated in `world_engine/architecture.py`.

```sh
python production_studio.py tools world-inspect --recipe examples/world/event_venue.json --output venue_geometry.json
python production_studio.py tools world examples/world/event_venue.json --output venue_geometry.json
python production_studio.py tools world-inspect --set lyra_event_venue_v1 --output venue_evidence.json
```

Use a fresh published set name; publication never overwrites a set. The `_night` suffix is reserved for native look aliases; use the `look` field. The `world-inspect` output for a recipe is the complete declarative set; the output for an installed set includes its validated evidence and metadata hash. The exact production revision comes from `tools creative-context` or `director_engine.creative.requirements.revision('set', ID)`, not the metadata hash alone.

Required fields: `name`, `kind: "architecture"`, `use` (the location brief), `bounds: [xmin,ymin,xmax,ymax]`, `materials`, `floor`, `walls`. Optional: `look` (`day`, `night`, `hall`, `hall_night`, `room`, `dusk`, `aerial`, `interior`), `surface` (native ground/foley category), `zones`, `fixtures`, `assets`, `lights`, `routes`, `ceiling`. Every material and physical component is named. Unknown fields fail validation. All identifiers are lowercase, with letters, digits and underscores; allow room for generated component suffixes.

### Finishes and floors

`materials` maps finish IDs to `{color, roughness?, metallic?, transmission?, ior?, emission?, bump?, scale?}`. Use opaque `#RRGGBB`; metallic, transmission and roughness range 0–1; IOR 1–2.5; emission 0–5; procedural bump distance 0–0.2; scale 0.1–200. Do not combine metallic and transmission. Use physically coherent values and justify the appearance under the actual lighting. The native renderer assigns these finishes and uses Blender Principled materials; automatic name-based cinematic upgrades do not overwrite them. Explicit cinematic material rules still operate deliberately; inspect the resolved picture. Authored bump is a procedural surface detail, not displacement geometry. Glass is a real transmissive panel; renderer/backend quality and reflections require inspection.

`floor: {material, surface?}` is a continuous plane. For laid stone, tiles or plank-like rectangular courses use `pattern: "grid"` or `"running_bond"`, `tile_size: [width,depth]`, and `joint: {material,width}`. The compiler clips pieces to the floor bounds, leaves measured joints and keeps all flooring on the ground plane (small visual offsets). These are not uneven terrain or steps. `zones` entries `{id,bounds,use,floor}` are nonoverlapping functional areas inside the location; the floor finish and optional native contact surface are independent. `ceiling: {height,thickness,material}` is optional; it is real geometry, so include it only if the intended camera and lighting can work inside the room.

### Walls, openings, frames and glazing

A wall `{id,start:[x,y],end:[x,y],height,thickness,material}` follows a nonzero measured straight segment at any horizontal angle. Local along-wall coordinates run from start to end; left is the +90° normal, right the −90° normal. Angled junctions are checked against the wall footprints; overlapping parallel spans or junctions crossing an aperture are rejected. The compiler partitions the solid wall around actual openings, not painted rectangles.

`openings` contains `{id,kind,center,width,bottom,height,frame?,glazing?,leaf?}`. `kind` is `door`, `passage` or `window`. `center` is measured from the wall start. Door/passages begin at zero; windows have a positive sill. Horizontal spans cannot overlap, even if vertically separated. `frame: {material,width,depth}` constructs jambs/header and a window sill. The reported `clear_span` subtracts the actual frame dimensions, not a nominal width. `glazing` (windows only) uses `{material,thickness,mullions?,mullion_material?,mullion_width?}`; the finish must transmit light. Mullions divide the pane at measured intervals. A `leaf` on a door is `{material,thickness,hinge:"start"|"end",angle,gap?,handle?}` with −90…90° static rotation about the specified jamb; optional `handle: {material,height}`. Author a sufficient gap for its thickness. `clear_span` describes the framed aperture, not the remaining clearance past a swung leaf. Verify the actual route with the leaf and handles in place. This is static geometry, not animated door articulation; for animated doors manufacture a separately bound managed prop.

Optional `baseboard`, `cornice` and `panel` are bands `{material,height,depth,side:"left"|"right"|"both"}`; `panel` additionally accepts `bottom`. Bands are split at apertures they intersect. They are solid trim, not textures; do not fill a doorway with continuous trim. Use measured profiles and native triangle forms for irregular architectural solids; compatible managed meshes remain appropriate for detailed ornament, curved surfaces, sculpted capitals or reusable components.

### Fixtures and supports

`fixtures` entries `{id,origin:[x,y,z],yaw?,components}` assemble locally dimensioned parts. Every component is `{id,center:[x,y,z],size:[w,d,h],material,yaw?,bevel?,support?}`. The fixture yaw rotates the local center; the component yaw is relative to the fixture. Bevel must fit the smallest component dimension. `support: true` declares its horizontal top face as a mount target. Build the actual frame, legs, rails, shelves, fascia, countertop, hardware or stage pieces; do not use an opaque solid box in place of an open structure. Use explicit part dimensions and meaningful support relationships. General nonrectangular assemblies use separately published managed geometry.

### Managed assets and architectural graphics

Every `assets` row has `{id,prop,revision,scale?,required_capabilities?}` and exactly one placement route:

- `pos:[x,y,z]`, optional `yaw`, for ordinary static managed components; place and inspect their actual dimensions. The base position is not the geometric center.
- `wall_mount: {wall,side,center,bottom,gap?,surface?}` for an outward-facing asset, with yaw determined by the wall side. The managed asset's local front is −Y; `surface` names its published artwork surface, mandatory when `mapped_graphic_surface` is required. The compiler checks artwork and outward triangle normals, wall extent, openings, trim/fixture intersections and other mounted asset footprints. If the graphic sits over a panel, author a sufficient gap or an appropriate backing. Never mirror a poster to solve an orientation error.
- `support_mount: {fixture,component,offset:[x,y]}`, optional `yaw` relative to the support component. The asset's actual scaled footprint must fit on the declared top; its base is placed at the measured height. The compiler checks conservative box/asset intersection. A tilted or curved support needs a separately authored, inspected placement; no automatic surface fitting or contact solver is implied.

Mount checks use conservative axis-aligned world envelopes after rotation; intentional intersections and irregular shapes may need explicit positions and picture review. Arbitrary direct asset positions are bounded, not certified physically supported or collision-free. Dynamic display assets must remain beat props with canonical `display_tracks`, not static embedded set assets. Every asset revision is validated against the actual managed registry, including fabrication and photograph dependencies. An external file ID, thumbnail or unreviewed model cannot satisfy this contract.

`lights` entries `{id,pos,color,energy,radius}` use native point lights; position must be inside the stage. Build visible fixture geometry with appropriate emission/finishes where a practical is visible. A light source and a luminaire are different objects.

### Route inspection and production binding

`routes` entries `{id,start:[x,y],goal:[x,y],clearance,step?}` inspect the fully dressed geometry using the existing ground-route solver. Start and goal must be distinct exact grid points; `step` is 0.1–2 studs, clearance 0.1–4. Route failure blocks publication. The solver uses conservative rotated bounds and a fixed ground-level body-clearance model (obstacles spanning about 0.25–5.5 studs); it does not certify a particular articulated rig, stairs, dynamic contact, slopes, or camera sweeps. Measured actor/prop dimensions and continuous picture review remain necessary.

The published JSON holds the authored recipe, named geometry, materials, opening spans, support/mount evidence, functional zones, route results, and asset revision dependencies. The Python consumer is generated by the native set builder and loads that declarative record; no recipe code is executed. `world-inspect --set` recompiles and verifies the record and its local dependencies. New compatible set capabilities include `authored_architecture`, `structural_openings` (when present), and `architectural_graphic_mounts` (verified mounted graphics). Bind the actual set ID and its revision to the canonical frame interval in `requirements[]`. Bind exact embedded artwork with a named mount and surface in a set requirement’s `content` assertions. Individually moving or interacting assets remain named beat props. The Blender report `architecture_loaded` records named instantiated components and the geometry fingerprint, and managed prop receipts record asset/surface identity. A receipt is not actual picture acceptance.

### Reconstruction from local moving footage

Use this route when a static, textured architectural region is seen across a single source shot with genuine camera translation. It estimates feature associations, camera poses and visible mesh candidates without supplied projection matrices or hand-entered correspondences/topology. It is a local OpenCV/SciPy computation, not a network model or a dense scene generator. Start with the source's actual decoded-frame clock (zero-based; do not substitute the output clock). Choose 3–12 overlapping frames and a meaningful span in studs, estimated from a recognizable scale anchor.

```sh
python production_studio.py tools world-reconstruct source.mp4 evidence/location01 --start 120 --end 180 --step 15 --span-studs 18 --material wall
```

`--end` is exclusive. Sample at most 12 frames inside one shot (window ≤3600 decoded frames); long edge is limited to 1600 pixels for matching, and original-to-sampled pixel scale is recorded. Optional `--roi X Y W H` restricts matching to a normalized static rectangle across all views; omit moving actors and reflections where possible. Optional `--focal-px` supplies a known focal length in original image pixels. Without it a bounded focal search estimates a candidate under a fixed-focal, centered-principal-point, square-pixel model; lens distortion and gravity are not estimated. `--thickness` is authored shell closure in studs (default .12), not a measured back face. `--material` names a finish already intended for the destination palette.

The evidence directory contains the resized decoded sampled frames, feature-match overlays and `reconstruction.json`, with camera projections, held-out additional-view checks, at least three-view point support, per-point reprojection and parallax, local coordinate transform, planar fits and nonplanar relief candidates. `evidence_manifest.json` hashes the report and image files. Mutual descriptor matches, robust epipolar fitting, cheirality, minimum parallax, nonlocalized feature support and additional-view checks reject unsuitable geometry. Stationary/pure rotation, strongly planar-only, blurred, repetitive, changing-focal or insufficiently overlapping footage may fail or yield only points. Sparse topology interpolates only bounded neighboring support; relief triangles require consistent orientation across three common views and reject large image/world edges and depth discontinuities. Planar projection, relief interpolation, absolute span and shell thickness remain **estimated/authored**, not directly observed. Multiple candidates may describe the same visible surface; choose one route, do not stack them. No inference about unseen rooms, absolute physical dimensions, occluded openings or documentary text is implied.

Inspect actual sampled images, match overlays, error distribution, relative proportions, candidate support, gaps and uncertainty. Establish ground, orientation and scale against the Set Dossier. Fit selected candidate IDs into a `kind: architecture` recipe with the required bounds, materials, floor and walls (`walls: []` is valid when fitted forms supply the structure), using a measured alignment (rotation in XYZ degrees, translation in studio studs, positive uniform scale). The following numbers are an example, not a calibration for arbitrary footage:

```sh
python production_studio.py tools world-fit location.json evidence/location01 fitted_location.json --patch view_patch_00 --rotation 0 0 0 --translation 0 0 5 --scale 1 --review "Reviewed matched points, wall span and floor anchor; closure is estimated."
python production_studio.py tools world-inspect --recipe fitted_location.json
python production_studio.py tools world fitted_location.json
```

Use repeated `--patch` arguments for distinct candidates. `world-fit` verifies source and evidence bytes (use `--source` if the original file moved), refuses overlapping support selections, preserves report/source hashes and alignment in form evidence, and checks the actual geometry, materials and routes before writing a new recipe. It never approves a picture or modifies the source. Choose actual patch IDs from the report; if only points survive, use their proportions to design supported profiles/meshes, real openings and fixtures. If evidence fails, use an inspected donor, measured architectural recipe, native geometry or deliberate authored approximation. Keep the source cut/audio clock intact. Render at the intended camera and compare source frames before acceptance.

### Measured irregular forms and calibrated reconstruction

`forms` is a list of up to 64 independently named closed solids. Each has `id`, `kind`, `material` and `evidence` (1–32 rows `{source,confidence,description}`, confidence `observed|estimated|authored`). Use one construction route:

- `kind: "profile"`: `profile` is an ordered simple XZ contour of 3–128 points, `origin` is XYZ, `depth` extrudes along local Y, and `yaw` rotates the extrusion about Z. Concave outlines are triangulated; crossing edges, repeated/collinear points and degenerate solids are rejected. Sample a curve into an appropriate measured outline rather than building a stack of unrelated boxes.
- `kind: "mesh"`: `vertices` (XYZ in studio studs) and `triangles` (zero-based triplets) describe a closed, consistently outward-wound surface. The compiler checks vertex indices, nondegenerate faces, matching directed edges and positive enclosed volume. It does not certify arbitrary triangle self-intersection or structural strength. Inspect the actual shape. Use separate components for disjoint structures and intentionally hollow spaces.
- `kind: "multiview"`: provide `cameras` (2–16 named `{source,projection}` records with reviewed, calibrated 3×4 perspective projections in the final studio coordinate system); `vertices` (4–1024 ordered records) and `triangles`. An observed point is `{id,observations:{view:[x_px,y_px,confidence],...}}`; an occluded closure point is `{id,point:[x,y,z],confidence:"estimated"|"authored",reason}`. Optional `max_error_px` (0.05–10, default 2), `min_confidence` (0.1–1, default 0.6) and `min_angle_deg` (0.5–30, default 2) bound weighted triangulation. At least three reconstructed vertices, each with two confident distinct views, must survive rank, depth, reprojection and parallax checks. Supply topology deliberately; do not infer invisible surfaces or camera calibration from the existence of optical flow. Inspect the recorded per-point errors and closure rationale.

For example a stepped surround uses `{"id":"surround","kind":"profile","material":"frame","profile":[[0,0],[3,0],[3,2],[2,3],[1,3],[0,2]],"origin":[-8,4,0],"depth":0.4,"yaw":20,"evidence":[{"source":"source frame 12","confidence":"estimated","description":"Measured visible outline, estimated depth"}]}`. These are native mesh objects with the authored material finish. Route checks use conservative bounds for irregular meshes; if an open arch needs traversable interior, construct it from several solids around the actual aperture. Camera sweeps and contact remain separate picture checks.

### Evidence-directed dressing

The semantic brief is authored by the agent from the source. `dressing` then solves selection and placement against the actual published components, dimensions, mounting targets and protected routes. Author each slot as `{id,purpose,evidence,required,candidates,placement}` with optional `clearance`, `required_capabilities` and exact static `content` assertions. Each ranked candidate is `{prop,revision,reason,scale?}`. Compare local installed/reviewed external and authored candidates first; the solver never downloads, creates unknown resources or invents evidence. A required slot cannot be silently dropped. Optional omissions are explicitly recorded.

`placement` chooses one of:

- `{region:[xmin,ymin,xmax,ymax],preferred:[x,y]?,step?,yaw?}` or `{zone:"zone_id",preferred:[x,y]?,step?,yaw?}` for deterministic ground placement. `step` is 0.25–8 studs, at most 4,096 grid points, nearest preferred point first; elevated objects use a support.
- `{mounts:[{wall_mount:{wall,side,center,bottom,gap?,surface?}}, {support_mount:{fixture,component,offset:[x,y]},yaw?}, ...]}` for reviewed alternative mounting locations. Each static graphic assertion on a wall mount refers to its outward surface.

`content` uses the surface assertion structure in `VISUAL_FABRICATION.md`, without `mount` or `state`. A slot may, for example, require `[{"surface":"print","text":{"name":"LYRA"}}]`. A candidate with different lettering is ineligible. The solver uses required slots first, preserves supplied candidate rank, tries bounded placements, checks conservative collision envelopes and protects every declared ground route. Up to 32 slots, 16 candidates each and 256 placement trials; the search may fail rather than place an inappropriate object. Narrow the region or revise the actual design if the search budget is exceeded. Review its `dressing.decisions` and exact candidate revision dependencies. No automatic grasp, visual semantic ranking or arbitrary hidden-space reconstruction is implied.

The set resolver advertises `measured_architectural_forms`, `calibrated_architectural_reconstruction` and `constraint_dressed_environment` when corresponding evidence exists. Capabilities certify the implemented construction contract, not source accuracy or cinematic quality.

## 3. A complete branded venue recipe

The supplied venue illustrates a ticket area, real lobby passage with jambs, functional zones, running-bond floor, carpet, structural wall trim, framed glazing, stage, stairs, counter, shelves and practicals. Its artwork is independently fabricated with the exact event identity. Nothing is hardcoded into the world generator.

```sh
python production_studio.py visual fabricate-prop examples/fabrication/event_poster.json
python examples/world/mount_event_artwork.py lyra_poster_v1 lyra_branded_venue_v1 branded_world.json
python production_studio.py tools world-inspect --recipe branded_world.json
python production_studio.py tools world branded_world.json
```

The example helper resolves the actual published manifest rather than using a guessed revision. If the poster is already published, reuse its reviewed immutable revision. For a production with a different event, author its actual artwork, materials, fixture dimensions and zones; the example is a construction exercise, not a universal event template. Incorporate only licensed source images and source-established names. A reference poster that is unreadable remains uncertain; do not invent its wording as observed evidence.

## 4. Picture and environment review

Inspect floor, structure, openings, mount orientation, actual material response and support at native scale. Render the hero and secondary approaches with the actual cast, not an empty set alone. Check framing, occlusion, silhouettes, scale, surface content, glare, print legibility at intended distance, physical interaction and repeated set continuity. Use the same production clock, camera/lighting configuration and HD preview/final gates. The [Reference guide](REFERENCE_README.md) and Protocol §15 govern fidelity judgments. A geometry hash, route, static mock renderer or authored text does not prove visual fidelity. If the design fails, change the owning structure, component, material or composition; publish a fresh set revision, regenerate affected routes, rebind and review. Never paint over missing construction in the final edit.

```sh
python -m unittest discover -s tests_environment -v
```

Offline tests exercise real recipe compilation, routes, native set/prop publication, exact dependencies and simulated loading receipts. Actual Blender glazing, evaluated fixture appearance, camera clearance and legibility require host render acceptance. The construction solver performs bounded placement, automatic local static-shot reconstruction and the explicit calibrated route where inputs exist; it does not infer semantic design, invisible geometry, arbitrary camera models or unrestricted navigation.
