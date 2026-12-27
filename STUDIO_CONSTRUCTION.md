# Studio construction

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The Studio construction engine operates inside the governed production workflow with one clock, one kernel and one publication authority. Construction produces candidates; verified intrinsic craftsmanship and subsequent integration are mandatory for adoption.

## Commands and contracts

From the Studio root, use `python production_studio.py asset build -- --help` and `python production_studio.py asset build -- catalog [technique]`. The catalogue has 104 specialist entries and resolves dependencies/review obligations; these are not 104 autonomous algorithms. `examples/construction/{assembly,gallery}` provide self-contained construction input and kernel contract fixtures. Prepare the project and register its production design using [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). The example kernel contracts are internal fixtures, not alternative film entry points. Place the construction inputs inside the project, map them to the registered subject and requirements, and complete the engineering gate before production manufacturing. After Previsualize, `construction trial PROJECT REQUEST STAGE RUN --generation N --route construct --hypothesis "specific design question"` executes an isolated trial; `--route adapt --donor ASSET.json` consumes exact registered donor geometry. `construction inspect-trial PROJECT SUBJECT RUN` returns verified evidence. `construction inspect-reuse PROJECT SUBJECT RUN ASSET.json --generation N` renders the exact reuse revision. Trials cannot publish or advance maturity. After engineering, `construction adopt-trial PROJECT SUBJECT TRIAL RUN --generation N` transfers a reviewed winning trial into normal construction candidates, subject to all compiled craftsmanship checks. Diagnostic commands include:

```text
python production_studio.py asset build -- validate <project> construction_request.json
python production_studio.py asset build -- build <project> construction_request.json final candidate_1
python production_studio.py asset build -- inspect <project> <subject> candidate_1
python production_studio.py asset build -- review-input <project> <subject> candidate_1 <review.json>
python production_studio.py asset build -- package <project> <subject> candidate_1 <fresh-external.zip>
python production_studio.py asset build -- bridge <project> <subject> candidate_1 stud_revision <rights.json>
```

`validate` checks source bytes, kernel authority, mandatory local-to-kernel requirement mapping, section/technique dependencies and exact clock interval. `build` uses the specified diagnostic stage (`structure`, `detail`, `surface`, `performance`, `final`); these are construction execution depths, not a second production lifecycle. The service does not advance M0–M7 or mark requirements verified. Out-of-order diagnostic builds are allowed; mandatory progression and evidence adoption are enforced by the craftsmanship and production gates. Existing source paths must be local, relative to the spec, nonsymlink files. Use `studio-construction-spec/v1`. Candidate execution and review records belong to the controller, not to the input specification. The `craft-scene/1` scene recipe is a supported construction input format. Explicit authorization `--allow-trusted-scripts` is required to run a spec allowing custom Python. Trusted code is not sandboxed. Do not run untrusted scripts or checkpoints.

The request declares `schema`, kernel `subject`, `specification`, explicit metre-to-stud `coordinates`, `clock`, and `requirement_map`. All mandatory local requirements must map to mandatory requirements of that subject; observed/stated source hashes and bases must correspond. Additional unmapped kernel requirements are reported, never waived. `clock.mode=diagnostic` provides no production interval. `clock.mode=production` uses a zero-based `start_frame` with exactly matching rational canonical frame rate and an inclusive local frame span mapped to a half-open production interval. This is timing compatibility, not proof of production performance or actual source audio use. Optional local `transcribe` requires registered local audio, explicit trusted checkpoint authorization and installed dependencies; it creates draft evidence, not approved dialogue or automatic lip sync.

## Edited foundations in managed scenes

A `mesh` component may specify `foundation: "edit.json"` instead of inline `vertices`/`faces`. The compiler executes the foundation recipe (see [Native authoring](NATIVE_AUTHORING.md)); the native worker builds its evaluated triangles and UVs without adding a bevel modifier. Register the recipe's exact bytes, inspection and rights in the source ledger. A derived asset also supplies `foundation_source`, a ledger-bound donor file consumed exactly by the recipe base: portable geometry JSON, a supported sculpt-rig receipt or native-edit record, or native R6 `avatar.json` with `foundation_part` and explicit `foundation_metres_per_stud`. For an adaptation trial the donor bytes must match a registered revision. For advanced native topology reconstruction, authored rig binding and garment baking, use the separate source-bound native authoring commands in [Native authoring](NATIVE_AUTHORING.md). Preserve their actual candidate geometry, receipts and rights; explicitly register/adopt through a compatible native representation, rather than substituting primitive proxy geometry or treating a standalone operation as a production gate. Do not use R6 metadata as if it described a calibrated Starter body. Declare the `sculpting` technique. Retained skin/shape attributes require the component's rig to declare `foundation_skin: true`; author the actual bone positions and motion, use an empty `regions` array, and provide a shape-key schedule with empty `deltas` for each transferred shape. The compiler injects evaluated weights and deltas and rejects unbound replacements. Skinned foundations must share an untransformed coordinate space with the rig. Verify rest and sampled posed deformation before adoption.

For an authored garment mesh, specify `surface_fit: "fit.json"` and `surface_body: "body_component"` rather than inline geometry. The body must be a preceding mesh, in the same untransformed coordinate space, and its evaluated geometry must equal the fitting input exactly. Register the fit recipe as a source. This provides rest-surface fitting only; garment skinning and posed contact/clearance remain separate obligations. The native worker records evaluated geometry and UV correspondence before and after save/reopen; the service checks the receipts against the compiled inputs. Only the existing construction review, publication and production gates authorize adoption.

## Native operations and limitations

The native worker constructs the declared components, executes applicable geometry/content/rig/motion assertions, saves an uncompressed packed Blender candidate, reopens it, compares evaluated receipts and renders named diagnostic views. Optional diagnostic sequence/movie and GLB outputs remain separate from final Studio rendering. It preserves stable part identities, logical component aliases and original source files. `construction_candidates/<subject>/<run>` contains immutable-by-workflow candidate files, original spec/request, input snapshot, fingerprints, receipts, review obligations and failure details. Failed execution is retained as failed, never accepted. `inspect` checks artifact integrity and current source/contract/toolkit fingerprints; it does not execute fresh Blender or certify artistic quality. `review-input` validates evidence citations and coverage, but returns review input only, not acceptance. Packaging labels the result unaccepted. A host process with unrestricted filesystem permissions can tamper with artifacts; these are workflow checks, not a security sandbox.

The native interoperability bridge accepts only a current successful final construction candidate with supported rigid meshes and material graphs, a one-frame timeline, no host, no rig, no curve/text/custom component, no dynamic states or unsupported modifiers/procedural materials. Native extraction rechecks the original mechanical evidence, removes only declared diagnostic cameras/lights, preserves every mapped subject component, then invokes the native capture transaction for explicit conversion into canonical stud space. The original metre-space `.blend` remains immutable-by-workflow. The bridge preserves a bounded set of source/receipt attachments. It is not full-scene/rigged conversion or final registry adoption. Bridge results are still candidates. Explicit rights fields (`source`, `license`, `author`) are required. The example's scale factor 2 is an authored fixture value, not a universal conversion.

## Construction disciplines and provenance

`visual_asset_engine/construction/knowledge/integration.json` maps 20 source modules to their Studio responsibilities and documents 104 techniques. Construction algorithms operate in the Studio construction/modeling/rigging/timing/audio namespaces. `service.py`, `specification.py`, `evidence.py` and the kernel govern candidate transactions; `native_host.py`/`settings.py`/`blender_runtime.py` provide the configured native runtime. The low-level helpers retain their actual limitations. In particular `verify_cuts.py` tests physical openings, cut geometry and cavities, not editorial cuts. `construction_portkit.py` is a lossy diagnostic plain-data port helper, not the canonical material-preserving bridge. The nine specialist handbooks define authoring, inspection and craftsmanship responsibilities. Source notices and upstream licenses are retained. No blanket clearance for third-party assets is implied.

## Verification

Run `python -m unittest discover -s tests_construction -v`. The source-derived and service tests are offline; service success tests use explicitly simulated receipts. The separate native class runs only with the configured supported Blender runtime. All native execution, arbitrary rig conversion, material fidelity, cross-engine visual review and actual production adoption require subsequent real-host verification. Do not claim native certification until the applicable real-host tests pass.


### Native collection donor adaptation

A measured `donor` accepts a reviewed local `.blend` collection with `finish: "preserve"` and `native` specifying the exact `collection`, `auxiliaries` source-to-destination armature/empty map, unique `anchor`, local `frames`, and source `sha256`. `parts` maps every geometry object. Fit axis, dimension, tolerance, position and rotation use a native parent transform while preserving local animation, supported nested material graphs, packed resources, skin weights and shape keys. Animated donors cover every local frame, up to 600. All dependencies and objects must be declared. Unsupported external references, drivers, constraints, nodes or modifiers fail closed under the existing native publication contract. Use a reviewed derivative when adaptation is needed.

Construction receipts compare original and fitted evaluated geometry, topology, material and animation signatures, fit residual and measured weighted deformation, then repeat the audit after reopening. This does not infer arbitrary rig compatibility, retargeting, cloth simulation or artistic acceptance.


### Rest-aware action transfer

Use `python visual_asset_studio.py retarget-action SOURCE TARGET MAPPING OUTPUT`
to derive an ordinary skeletal action and a source-bound receipt. Provide explicit
bone correspondences, rotation basis, local or global-delta transfer, unmatched
target rest policy and facial-track mappings or exclusions. Proper rotation
matrices, hierarchy order, quaternion sign continuity and exact shape-track
coverage are checked. For translated root motion, the source action must carry `root_motion` with an
explicit root bone, `space: "armature_rest_delta"` and one `[time, [x,y,z]]`
key per action frame, beginning at zero displacement. The mapping must declare
`root_motion: {"target_bone": "pelvis", "scale": 1.0}` (use the actual
target root and reviewed scale). The transfer applies the declared rotation
basis and scale to displacement, and the native adapter measures actual pose
head displacement on the action clock. Bound native assets require measured
animated bounds. The derivative does not establish reach, contact, automatic
skinning compatibility or native artistic approval. Inspect the
actual target armature, adapt weight and expression ownership as needed, and
rehearse in its production context.

### Direct construction of fabricated carriers

A construction scene component may use `kind: "fabrication"`, with a local
`recipe` path and explicit `metres_per_stud`. Register the recipe and every
local resource in the specification source ledger. The construction service
compiles the authored source without registering a donor prop, welds vertices
within each physical part, preserves triangle ownership and corner UVs, and
applies the exact packed artwork and named material surfaces in surface and
final candidates. The `fabrication` assertion binds the recipe fingerprint;
`fabrication_text` binds an artwork and text layer to its exact wording.
Reopened native geometry, placement, material ownership, shader inputs and
connected image bytes are checked against a fresh compile of the snapshot.

The complete local fixture is `examples/construction/fabricated_guide`.
Use its specification, construction request and scene with the existing
craftsmanship service. Its native regression exercises candidate construction
and publication without manually accepting any maturity or cinematic gate.
This route handles static carriers. Recipes with animated displays, physical
mechanisms, attachments, interaction or registered photographic dependencies
must use an appropriate existing production route; silent conversion to static
geometry is rejected. Readability and contextual artistic fitness still
require actual picture review.
