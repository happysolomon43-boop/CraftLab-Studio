# Directing Contract, Working Records & Terminal Acceptance

*Migrated from `Showrunner_Protocol.md` §§16–17. Index alongside the authoritative [model_contract.md](../director_engine/creative/model_contract.md).*

## 1. Authoritative Score Contract: `model_contract.md`

Read [director_engine/creative/model_contract.md](../director_engine/creative/model_contract.md) (`311L`, Parts `0, A, D, E, F, App B`) whenever authoring or validating a creative score. It governs exact score serialization, epistemic tagging (`observed`, `stated`, `inferred`, `authored`), engine-agnostic direction rules, and information-ledger causality. Keep this immutable contract intact and paired with `director_engine/creative/atelier.py` (`cinematic-atelier/v2`, requiring `breakdown_sha256`, `style_profile_id`, `timebase_ref`, and `vfx_briefs`).

### Stage-Scoped Capability Registry Slot (`studio_registry/catalog.py`)

`atelier.model_score()` injects the deterministic `< 4,096`-byte stage-scoped registry payload between the markers below and fails closed if either marker is missing or the payload exceeds `4,096` UTF-8 bytes.

<!-- REGISTRY:BEGIN -->
{}
<!-- REGISTRY:END -->

## 2. Working Record Templates (T0–T13)

Working records guide planning and review without creating a second state machine; `project_snapshot.json` and `production_studio.py` gate outputs remain authoritative.

- **T0 Ground Truth Snapshot:** Edition (`latest`/`rrs`), Blender version/path (or absent), FFmpeg/FFprobe filters, Python version, GPU/CPU, `setup_check.py --offline-core` & `verify doctor` results, optional tools present, inventory counts, explicit blockers.
- **T1 Production Request:** Mode (`script|reference|hybrid|series`), source/reference paths, target length, format profile (aspect/resolution/FPS), tone/audience/visual identity, hero moments, must-have/must-not, authorized recut flag, rights/network authorizations, replication target (`recognizable|close|tight`), hardware limits, assumptions.
- **T2 Decision Ledger:** `beat | heat | signal | dept | applicability/depth | route decision | proof or waiver | DR id | status`. *(Keep editorial `H0–H3` heat labels in working records only—never inside `cinematic-atelier/v1` JSON per `model_contract.md`.)*
- **T3 Beat Card:** Beat index, heat, energy, beat-local half-open `[start, end)` frames (distinct from absolute requirement intervals), event, competing reading, decisive detail, who knows what when, physical/audible change, immediate consequence, intention (want/obstacle/tactic/tell), blocking, props, lighting, sound, FX.
- **`StateDelta` (`state-delta/v1`, shared across cuts):** `{source_shot_id, end_frame, fps_rational, transforms:[{entity_id, kind, pos_m, quat_wxyz, vel_mps, omega_rps, attached_to}], joints_and_doors:[{id, angle_rad, open_frac}], prop_states:[{id, state_tag, damaged_frac}], sim_residues:[{id, kind, artifact_uri, sha256}]}`.
- **T4 Loom Plan:** Scene energy path, axis side, screen direction, hit marks, structure choice (sustained view / moving path / cut / montage), per-shot camera params, Cut Court ground (`G1–G5`), handoff in/out, proof frames.
- **T5 Look Sheet:** Per-beat profile/backend, light rig/practicals/keys, HDRI/volume bounds, grade + adjustments, motion blur, focus/DOF/focal length, material rules, continuity note.
- **T6 Sonic Sheet:** Listener perspective, protected words, foreground vs. receding layers, cue owner, audible onset, voice stems, foley cues, ambience bed, silence windows, audio bridges (48 kHz samples), measured vs. heard review notes.
- **T7 Shot Review Subset:** Per-shot decision, exact inspected frames, visual observation from pixels, performance, continuity, heard sound with timecodes, required revision.
- **T8 Utilization / Delivery Report:** Registered capabilities summary, quality axis scores, selected asset routes and justifications, unresolved limits, unverified host/hardware items.
- **T9 Creative Score Skeleton:** `schema: "cinematic-atelier/v1"`, exact `source_token`, `approach`, `treatment`, `cast`, `dossiers`, `canon`, `initial_knowledge`, `initial_states`, `events`, `beats` (`intent`, `performance`, `native`, `shots`, `cinematic`), typed `requirements[]`, optional `timed_effects`, `sound_design`. Frame indices are 0-based integers; advanced native track times are seconds unless specified otherwise.
- **T10 Production State:** Derived from `production_studio.py project status PROJECT --json` and `project_snapshot.json` (never hand-edited to forge progress).
- **T11 Feature Register:** Mandatory feature rows `{id, description, kind, [start, end), instance, observable requirement, route, asset_id, exact revision SHA-256, rights, status}`.
- **T12 Design & Route Card:** Silhouette/proportions/materials, function/pivots/contacts, discovery across installed/external/authored options, rejected alternatives, DR id, rights decision, evaluated proof, published revision.
- **T13 Surface & Content Register:** Content ID, source frame/crop, epistemic tag, weight (`FOCAL|CONTEXTUAL|AMBIENT`), exact carrier & surface, verbatim text/typography/image identity, unknown/unreadable notes, canonical `[start, end)` state windows, legibility observations.

### Decision Record Shorthand

```text
DR-<stage>-<n>: <choice> | because: <source/design evidence> | alternatives: <inspected route — reason> | proof: <artifact/frames or pending> | affected: <requirements/instances> | status: <open|resolved|blocked>
```

## 3. Terminal Acceptance Checklist (Before Release)

A preview, diagnostic render, or published standalone asset is **never** a released film. Before running `production_studio.py release package|edition`, confirm all applicable items honestly:

1. Exact commission scope and mode respected; script words, authorized cuts/audio, clock, identities, and rights unchanged.
2. Canonical half-open `[start, end)` clock and exact rational FPS verified across shots, displays, and audio.
3. Every cut carries a Cut Court ground (`G1–G5`) and respects continuity/screen direction (or motivates breaking it).
4. Actual encoded frames were visually inspected across shot openings, peaks, state changes, and transitions.
5. Actual encoded audio was checked for loudness, clipping, sample rate (`48 kHz`), sync drift, and intelligibility (reference audio verified untouched).
6. All 12 quality axes meet release floors (`>= 3`; H3 peaks `>= 4` on story-critical performance/camera/look axes).
7. Restraint pass completed; unmotivated flourishes and redundant layers removed.
8. Every mandatory feature is bound to an exact immutable published revision, named instance, and frame interval.
9. Visible human speaking faces use a compatible layered/articulated performance route; silent characters never mouth narration.
10. Every consequential prop/set choice has a documented route comparison (`reuse | acquire | adapt | compose | make`) and `S0–S5` / `W0–W6` evidence.
11. World-information carriers (`T13`) display exact supported text/imagery/states cleanly at delivery scale without clipping or glare.
12. Reconstructed or inferred geometry preserves explicit `observed | inferred | authored` tags and route clearance checks.
13. Reverse angles and subsequent cuts preserve physical `StateDelta` changes (opened doors, moved props, residue).
14. All 7 critic passes and open findings resolved cleanly (or escalated via 2-strike rule with signed disposition).
15. `verify doctor`, `verify audit`, and relevant test suites passed on the exact source commit.
16. `release scan-leaks --bucket rrs --json` returned exit `0` with `hits: []` before any redistributable build.
17. `LICENSES/SculptGL-MIT.txt` and `LICENSES/creative.md` retained verbatim; quarantined GPL/restricted items excluded from `RRS`.
18. Hardware-unavailable or unverified checks (e.g., headless host without Blender) are declared transparently—never hidden or fabricated.

## Effects in a creative score (`vfx_briefs`)

A brief states the intent: `brief_id`, `shot_id`, `span_frames` (half-open **film** frames that begin inside that shot), `physical_intent`, `target_bounds_m`, `style_profile_id`, `priority`. Without a `recipe` it is planning intent only: the report says `awaiting_recipe` and nothing is drawn.

With a `recipe` (`layers`, plus optional `light_role`, `forces`, `anchors`, `phases`, `loop`, `seed`, `scale_m`, `style_profile`, `omitted_layers`, `state_delta_out`) the Atelier compiles one `vfx-brief/v1` and places it on every beat it covers, so a cut keeps its phase. The shot's style sets the drawing cadence. Simulated layers (`volumetric`, `liquid`, `geonodes`, `destruction`) also need `caches`; see [vfx.md](vfx.md). A report row with `status: compiled` carries the `graph_sha256` and, for cache-free effects, the `revision` an effect requirement binds.
