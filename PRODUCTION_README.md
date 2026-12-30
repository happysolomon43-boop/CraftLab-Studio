# CraftLab Studio — Production Orchestration

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The unified production entry point is `production_studio.py`. It is an **agent-directed 3D production workflow**, not a trained video-to-video conversion model. The agent must inspect references, choose/author assets, plan actions, verify audio and actually inspect previews. No final visual quality claim is made by a successful numerical check.

## Start

Use `production_studio.py project new --help`, then [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). All three source modes have identical governance, preserving their distinct source/clock policies. The kernel compiles the design and requires actual evidence for every stage. `status` and `advance` are authoritative.

## Evidence and intentional reconstruction

Reference preparation writes the existing timeline and evidence, plus `production_evidence/evidence.json` containing measured colour distributions, apparent motion, additional cut candidates and 100 ms mixed-audio RMS windows. RMS times are relative to the start of the decoded audio, not an aligned transcript; use the source stream offset when aligning it to picture. Candidate sheets show the two adjacent frames around each suggested cut. The score is a review-priority heuristic, not a cut probability. Review all overview and shot sheets. Correct real missed cuts via a new project and `--cuts reviewed_cuts.json` (the complete sorted source-frame cut list, not only additions). A reference plan has one authored beat per reviewed source shot. Preserve source output-frame bounds. Authorized visual recutting can add internal cuts and editorial windows under `EDITORIAL.md`. See `REFERENCE_README.md` and cinematic, character, motion and physics documentation for the native scene schema, reusable assets, motion and physics.

```sh
python production_studio.py asset list --query shelter
python production_studio.py asset list --query jacket
python production_studio.py evidence episode01
python production_studio.py intake track episode01 shot_001 hero --box 0.2 0.15 0.5 0.7 --start 12 --end 40
```

`track` uses a reviewer-supplied normalized `[x,y,width,height]` box at the selected starting frame, not automatic actor discovery. Optional start/end are absolute source-frame indices, end exclusive, within one detected/reviewed shot. Use actual observed box coordinates, not the illustrative numbers above. The output is a 2D optical-flow track; it stops tracking after loss, cannot infer 3D positions or guarantee identity, and must be checked/re-anchored on occlusion or drift. The inventory searches installed characters, sets, native props and registered premium assets. It does not download external assets or guarantee aesthetic suitability. Use versioned managed characters/wardrobes for continuity, and obtain appropriate licences for all external assets/audio.

Use `cinematic.py configure`, `character_studio.py`, `motion_studio.py`, `physics_studio.py`, and their guides as needed, then compile the source-bound creative score with `tools creative-context`, `bindings PROJECT` and `apply PROJECT SCORE.json`. See `CINEMATIC_ATELIER.md` and `EDITORIAL.md`. Reference-based work should prioritize the observed scene, camera, outfit, action and light; do not automatically add genre effects or change the audio. For script mode use the established cinematic grading presets and explicit scene direction. Never invent observations if the agent cannot view images.

## Reference evidence ledger

During Integrate, after exact bindings and `apply PROJECT SCORE.json`, generate `python production_studio.py template PROJECT direction` into a fresh JSON file. For reference mode, this contains `timeline_observation` and `source_review`, the actual source evidence ledger. Review each cut candidate and every observation category (characters, wardrobe, environment, action, camera, lighting, audio); record evidence paths, confidence and treatment of uncertainty. Correct genuine missed cuts before locking source authority; a changed source requires a new production. Register the completed outer review using `review-direction PROJECT REVIEW.json --generation N`. Do not manufacture approval-looking files or modify the source clock. In script/hybrid preserve exact original normalized narration, prepared word timings and hybrid visual reference; review the actual direction per beat.

## Production gates

Understand source and clock; review full proxy animatic; engineer subject interfaces; enroll and fulfill construction obligations; adopt pinned revisions; apply exact bindings, rehearse and inspect native preview; independently elevate the candidate; render and inspect final output; register release. Use `template PROJECT understanding|previs|direction|preview|critique|final` with the matching evidence operation. See [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md) for exact inputs and options.

## Acceptance boundaries

Native authoring, calibrated motion and physical simulation operate under their documented capability contracts. Source understanding, creative judgment, arbitrary rig calibration and real visual quality require actual evidence and review. Optional external models and real Blender/device compatibility must be validated locally. Numerical bakes, FFmpeg audits and renderer test doubles do not establish artistic or physical accuracy. See `ACCEPTANCE.md`.

## Visual asset preparation

Use `python visual_asset_studio.py --help` and read `VISUAL_ASSET_README.md`. Register AI-generated fashion images or selected video frames, project reviewed surface patches to actual character UVs, generate component recipes, or adapt an explicitly mapped six-part 3D character. Published assets use the existing managed identity registry, so all three production modes select them through their normal cast/wardrobe plans. The optional Blender model extraction and actual turnaround must be tested in Blender; imported arbitrary skinned rigs are not supported. `smoke` includes the visual asset engine acceptance harness. Reference approvals/cache include the new code and local reference assets conservatively. Do not enable external transmission or publish private reference images.

Use [Environment Atelier](docs/worlds.md) for built locations requiring specific architectural identity. Publish the measured structure, named material palette, fixtures and validated artwork mounts through `tools world`; keep timed device content and animated props at beat level. The set revision binds embedded managed dependencies, and `architecture_loaded` verifies instantiated named components for a required architectural set. Review the actual encoded environment, including meaningful surface content and interaction; neither set membership nor load receipts prove that a particular detail is visible.

## Independent authoring and production

Use `python studio_tools.py workspace` to create independent asset/code trees for unrelated concurrent jobs. The base runtime remains a shared library within one workspace. The unified controller also exposes review-gated direction, motion reconstruction, world and audio authoring through `tools`. See [SYSTEM_TOOLS.md](SYSTEM_TOOLS.md).

## Review-bound grade correction

For an already verified reference preview using a cinematic profile, use `python production_studio.py propose-grade PROJECT --shot shot_001` (repeat `--shot` to select more, or omit to select all). Inspect `cinematic_grade_report.json` and `cinematic.proposed.json`; `cinematic_grade_binding.json` binds them to the preview and current inputs. Explicitly run `python production_studio.py apply-grade PROJECT` only after inspecting the candidate. The application rejects stale or altered inputs and changes outside the selected grade channels. A changed configuration invalidates existing preview approval and requires another render and review. This is bounded statistical colour correction, not autonomous semantic or visual correction.

## Dependency scheduling

The production kernel schedules typed obligations and invalidates dependent evidence. [Coordination](docs/architecture.md) describes the shared scheduler. No separate recipe has production acceptance authority.

## Creative direction and editorial review

Use the score workflow in `CINEMATIC_ATELIER.md` and the editing contracts in `EDITORIAL.md`. For preview and final review, generate the current controller template and fill its actual shot, requirement, instance, content-window and flag coverage fields. The native creative report in `creative_review/<quality>/report.json` supplies supporting shot IDs and evidence, not an independent approval. Record specific observations about performance, continuity and sound, and resolve required revisions. Inspect continuous playback and listen to audio; contact sheets alone cannot establish temporal performance or sound. Keep the ordinary source evidence, beat/shot and technical flag reviews as well. A revised score requires a fresh candidate and review.

## Required content review

Typed `requirements[]` may bind exact authored content on a named surface or architectural mount. Scheduled display intervals require complete visible coverage. Review the native frame-write receipt and the actual full-resolution `content_reviews` samples for every required window; inspect continuous playback and reject wrong text, identity, timing, glare, occlusion or illegibility. A valid texture hash is not picture acceptance. See `VISUAL_FABRICATION.md`.

### Content-bearing production dependencies

T13 is the agent's per-scene surface/content register; T11 supplies the executable `requirements[].content` assertions. New creative compilation rejects placed authored text/image props and named architectural mounts lacking an exact assertion in that scene; display tracks require complete visible state coverage. Use the actual instance or mount, surface, text/image fingerprint or photograph revision/role map and state when applicable. Use a source-bound architecture recipe for graphics embedded in a set, not a direct anonymous primitive placement. Protect exact content windows from incompatible optical edits/retimes/replacements. At preview and final, inspect required full-resolution samples and actual encoded content/action windows; a native material receipt is not readability. Revised artwork, photo, geometry or fit requires new publication, adoption and renewed evidence. See Protocol §9.7 and `VISUAL_FABRICATION.md`.

## Studio releases in bundle runs

A Studio Lock may pin proven `finish` changes in `studio_releases`, keyed by department. The bundle run reads each
`studio-release/v1` blob from studio memory (`--memory-root`, default `./studio_memory`) before building anything, and stops
unless the digest matches, the owner signed it as champion, and its medium and show match `show_view` (which must name both).
Picture and motion changes apply only to shots rendered on the proven engine. Render hooks exist for
`audio.music_duck_db`, `audio.duck_release_ms`, `motion.breath_amp` and `compensation.exposure_ev`; any other changed
parameter fails with `ERR_CAPABILITY`. Bundle runs never graduate house anchors.
