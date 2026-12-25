# Verification and acceptance

Acceptance has three layers, and none substitutes for another:

1. **Build verification**: the studio's code and tools work on a given machine (recorded below; repeat it on yours).
2. **Production acceptance**: a specific film satisfies all eight registered production passes, its quality floors (§13.1) and, for reference/hybrid, its replication target (§15.9).
3. **Artistic approval**: a human decision about the finished film. Nothing in this file certifies it.

Numerical diagnostics, synthetic fixtures and process exit codes never replace inspecting the actual rendered picture and hearing the actual sound. Design comparison and T12/T11 evidence are Protocol review obligations; typed bindings and revision checks are executable contracts. Passing either class does not certify the other.

## Verification scope

Run the checks below on the actual configured production host. Supported Blender 5.2+ and FFmpeg/FFprobe are required. Native construction, material/rig interoperability and final-film acceptance require real native execution; offline tests and simulated receipts are not substitutes. Latest and RRS use the same governing workflow; only use installed, authorized assets. RRS does not include the private Starter sources. Calibrate supplied rigs with the actual renderer before relying on them. Prior test and source inventories belong in the external verification audit and do not grant current production approval.

## Verifying a new build or machine

Use a clean isolated workspace.

1. Install the declared dependencies, provision a Blender **5.2 or later** executable (the bundled 5.2.5 source is not one; see `NATIVE_AUTHORING.md` and `python production_studio.py blender-source`), and run `python production_studio.py doctor`, which reports the real version.
2. Run each `tests_*` directory separately: `python -m unittest discover -s tests_<n> -v`. Do not run fixture-writing suites concurrently in a shared studio.
3. For actual rendering run, as appropriate: `python production_studio.py smoke`, `python cinematic.py smoke` (`--cpu` forces Cycles CPU and is not evidence that EEVEE/GPU works), `python character_studio.py smoke`, `python motion_studio.py smoke`, `python physics_studio.py smoke`, `python production_studio.py visual smoke`.
4. **Inspect the actual results**: open the rendered PNGs and frame sequences, read the reports and logs. Exit code zero is not acceptance.
5. Validate the selected visible character foundation and actual evaluated mesh, rig calibration, wardrobe fit, face and articulation, contact, grounding and physical effects. For non-Starter articulated replacements verify their own skeleton and pose/shape action, not hidden native overlays; verify the native dog’s own controls where applicable.
6. Test script, reference and hybrid with actual Blender.
7. Check camera, staging, expressive performance, lighting, transitions, continuity, source timing, decoded reference soundtrack, visual/audio quality and synchronization.
8. Inspect continuous playback and listen to sound.
9. Verify preview approval, stale-approval rejection, completed-shot recovery, final verification and release.
10. For retiming, morphs, registered handles and audio bridges, inspect the whole edited interval.
11. Native authoring on the host: viewport and headless sculpt/remesh, reopening a saved editable source, evaluated creature deformation, hinge animation, camera visibility, traversable environments, anchored raincloud continuity across independently rendered shots, facial close-ups with moving eyes and mouth, 720×1280 preview and 1080×1920 final, required-feature render receipts, and live external asset retrieval with licence review.

**Authoring acceptance specimens (select those the host/production claims to support).** Use disposable trusted inputs and fresh published IDs. Keep command output, real geometry/manifest hashes, rendered evidence, and the actual failure/blocker when a specimen cannot run. The following are host acceptance exercises, not recorded passes:

- **Original rigid geometry:** choose a distinctive form, construct with Forma or the deterministic brush, record dimensions, normals/UVs and topology evidence; publish, stage, inspect multiple views at intended scale. Reopen editable Blender source for the native rigid edit, execute a real supported edit/remesh on the host, verify ordered topology and required UV data, publish a new revision. A topology change must not inherit stale index-addressed rig data.
- **Articulation and deformation:** for a hinged object use separate pieces, validate pivot/axis/limits and inspect closed/intermediate/open evaluated frames with a compatible character interaction. For a deforming rig validate the recipe then build and register with actual Blender; check weights, UVs, correctives, complete poses, attachments and actual evaluated action. Verify the visible replacement rather than the hidden proxy. `--validate-only` is insufficient.
- **World and effects:** construct a location that accommodates the cast, props, routes and camera; inspect floor support, clearances and occlusion in the published set. For a required raincloud, compare first/peak/last visible frames and phase across an independently rendered cut. For reference, verify the original decoded audio remains identical.
- **External donor:** with authorized metadata indexing and bounded fetch, record actual membership/version/checksum or available integrity evidence and rights, inspect cached geometry/dependencies, publish by the supported consumer path and stage it. Verify reuse from the published local bytes without re-fetching. Do not call the simulated-client tests live acceptance.
- **Revision and recovery:** bind an actual feature and inspect native receipts and encoded picture. Publish a new revision without changing the pinned dependency. Adopt a change in a valid unapproved scope or revised production/job, reject stale/incorrect bindings, renew bake and review; verify that approved direction cannot silently change. Force a controlled publication/worker failure and verify rollback without a ghost asset. Test actual cache reuse only when signatures allow it.

Synthetic render fixtures and numerical diagnostics are not finished-film acceptance; optional provider inference and platform/device compatibility require their own checks. Never substitute fabricated calibration, a test double or a sparse contact sheet for actual production evidence.

## Architectural construction verification

`python -m unittest discover -s tests_environment -v` exercises deterministic architectural compilation, aperture and trim geometry, actual ground routes, static door states, material contracts, fabricated wall mounts, support fit, immutable native set publication, exact prop dependencies, typed set requirements and simulated component-load evidence. Use the actual accepted Blender host to review glass, authored finishes, fixture appearance, artwork orientation and readability, cast clearance and camera coverage. A successful geometric inspection is not rendered acceptance. For a story-bearing built location, preserve its design evidence, reviewed content, mounted revisions and the actual rendered view; a generic substitute is a failed design even if it passes the clock and geometry validators.

## Production acceptance (per film)

Use [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Confirm current source authority and coverage, actual reviewed previsualization, engineering specifications and mandatory intrinsic craftsmanship, exact revision adoption, evaluated scene rehearsal, reviewed native preview, creative elevation with all seven critics and the resolved frontier, then final rendering and separate final review. `status` must show the appropriate current gates. `verify PROJECT --quality final`, `review-final PROJECT REVIEW.json --generation N` and `release PROJECT --generation N` operate on the exact registered final candidate. Inspect actual encoded playback and listen to the sound; verify every required information window and high-consequence beat. Release requires all mandatory obligations; recorded blockers never substitute for fulfillment. Preserve the accepted revision and original source. The minimum quality policy is specified in Showrunner Protocol §13.1, and actual creative judgment remains required.

## Reference and hybrid: replication acceptance

For every location and hero prop (Protocol §15):

- Set Dossier exists, every element tagged observed / estimated / authored.
- Render stills at the source timestamps, side by side with the source frames, scored M1–M8 (layout, proportion, prop recall, palette, light, depth, atmosphere, camera framing).
- Scores meet the chosen target: **recognizable** mean ≥2.5, none <2 · **close** mean ≥3.0, none <2, M1/M3/M5 ≥3 · **tight** mean ≥3.5, none <3 (high-screen-weight shots meet the next tier up).
- The final report lists what could not be replicated and how it was approximated. A claim of exact reproduction is a failed acceptance.

## What this file does not certify

GPU and cross-platform behaviour, Blender 5.2+ runtime behaviour not yet exercised on the host, optional provider inference, live external-library access, rights and licences, and the artistic merit of a production film. State each as unverified in the final report unless you tested it.

## Exact environmental content and reconstruction

The environment regression suite exercises constrained dressing, angled walls, measured profiles/meshes, calibrated multi-view triangulation, exact required text, image/photograph identity, canonical display timing, frame-write material receipts and content-review coverage. Inspect actual native Blender output and the encoded picture for readable, outward-facing graphics, correct character imagery and state continuity, along with real geometry, routes and camera clearance. Every required content window needs accepted `content_reviews` observations against the full-resolution samples and continuous playback. Calibration, hidden geometry, appearance and factual truth are not established by synthetic tests.

## Architectural reconstruction and content coverage checks

```sh
python -m unittest discover -s tests_environment -v
python -m unittest discover -s tests_fabrication -v
```

The local reconstruction fixtures decode a synthetic translated shot and exercise automatic feature matching, provisional focal selection, additional-view camera estimation, bounded surface topology, source/evidence hashes and fitting into the architecture recipe. Nonplanar relief and gap separation are tested numerically. Stationary/blank/insufficient views, modified evidence and an invalid fit are rejected. These fixtures establish algorithm and contract execution only, not accuracy on arbitrary footage, dense topology, real camera calibration or actual rendered quality. Test representative real source shots on the production host; inspect sampled views, source correspondence, reprojection and parallax, scale/alignment, supported mesh regions and closure before fitting. Run actual Blender render acceptance for the published environment and its mounted content.

For each production, reconcile T13 with the source and planned scenes before Integrate. All authored text/image instances and architectural mounts have exact content assertions in their scenes; all dynamic states cover visible frame intervals. During Realize and Accept inspect full-resolution required samples and encoded action/state windows, including before/after changes and cut boundaries; check the same recurring character's photographic identity, actual carrier geometry, mount direction, glare, contrast and readability. Record deliberate uncertainty, authored closure and contextual decisions; correct the cause and re-bind/review. No numerical pass establishes aesthetic quality or semantic completeness.
