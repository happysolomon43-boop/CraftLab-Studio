# Implementation Progress

> **Tracker rule:** Keep this file clean and concise: update the **Resume Pointer**, **Phase & Milestone Status**, and add **one verified row per phase or major milestone** (not fragmented micro-checkpoints). Never leave orphaned rows below the checksums section.

## Resume Pointer

- **Last Completed:** `P10.2` — `vfx_engine/caches.py` (Blender paths not yet run live)
- **Next Active:** `P10.3` — `vfx_engine/builders.py`
- **Active Sub-Step:** `P10` in progress
- **Open Blockers:** Blender-facing `P10` code needs a live `5.3.1` run (no `bpy` in the authoring environment)
- **Last Updated (UTC):** 2026-12-28

---

## Phase & Milestone Status (`P01–P12` + `M1`)

Status values: `todo` · `in_progress` · `done` · `blocked`

| ID | Phase / Milestone | Status | Exit Verification / Artifact | Key Note (1 line) | Updated (UTC) |
| --- | --- | --- | --- | --- | --- |
| `P01` | RC2 Foundation, Decoupling, Broker, CLI & Manuals | `done` | `setup_check` `READY (full)`; `verify doctor --json` `egl_available=true`, Blender `5.3.1`; `verify regression`: `core` `270` (`2` skip) + `docs_contracts` `9`; `scan-leaks rrs` `0` hits | Live Blender `5.3.1` verification complete | 2026-12-25 |
| `P02` | Scene Compiler, Master-Linked Shots & `roblox_adapter/` | `done` | 8 suites `1,108` pass / `20` skip / `0` fail; live 720f link/NLA/swap/abort/render OK; 4 §5 CLI renders pure JSON OK | Live Blender `5.3.1` verification complete | 2026-12-25 |
| `M1` | **Early Proof Film** (`8–12 s` shared-world proxy scene) | `done` | `projects/m1_proof/m1_proxy.mp4` + `DEFECTS.md` | Shared-world reverse angle + prop/door state | 2026-12-26 |
| `P03` | Full-Res Intake, `rea-video` Pruning & 4-Value Masks | `done` | `test_intake_observations` `19/19`; COLMAP/metric-scale hardening (`0023–0024`) verified | `mask_0_64_128_255` + `ObservationSet` | 2026-12-28 |
| `P04` | Creative Director, `ProductionBreakdown` & `studio_registry/` | `done` | `test_p04*`+`layer_dag`+`creative` green; projected & occluded screen weight, sealed breakdowns & style refusal (`0017–0022`) | Full-chain audit complete | 2026-12-28 |
| `P05` | Sandboxed `bpy`, `S0–S5` Sculpt, Donor Repair & UV Bake | `done` | 8 suites green; live `bpy` `5.3.1`: `74/74` P05 tests OK; `scan-leaks rrs` `0` hits; Forma retired | Landlock ABI 0 on host VM | 2026-12-27 |
| `P06` | Hard-Surface, 3-Tier Props, Garments & Stylized Mediums | `done` | 8 suites green (`tests/assets` `582/73s`); `P06` targeted `59/59`; `test_layer_dag` `8/8`; `scan-leaks rrs` `0` hits | Hard-surface, tier gate, pattern drape & PBR wiring | 2026-12-28 |
| `P07` | Layered World Building (`W0–W6`), Path B & `StateDelta` | `done` | `blender_world_smoke.py` `23/23` (live Blender `5.3.1`); `P07`+`physics` `177/177`; `test_layer_dag` `8/8`; `scan-leaks rrs` `0` hits | Metric worlds, `StateDelta` & `roblox_adapter/stages/` | 2026-12-28 |
| `P08` | Anatomical 3D/`planar_2d` Faces, Grooming & `look_engine/` | `done` | `blender_p08_audit.py` `64/64` (live Blender `5.3.1`); `face-build` `17/17`; `rig-face-base` `28` tracks; `check_single_owner` `0`; `test_look_*` `35/35` | Bespoke hair/brows on owner base mesh scoped out | 2026-12-28 |
| `P09` | Universal Rigging, IK/Contact, Acting & Adapter Isolation | `done` | Live Blender `5.3.1`: rig/acting/state/handoff `81/81`, metric `16/16`, patches `14–16` `8/8`; `core` `363` (`3` skip), `docs_contracts` `10`, `editorial_audio` `117`, `worlds_look` `377` (`4` skip), `rig_motion_fx` `177` (`26` bpy skip, verified live), `roblox_adapter/tests` `70`; `check_single_owner` `0`; `scan-leaks rrs` `0` hits / `3,062` files | Adapter features require `STUDIO_ADAPTERS=roblox_adapter`; ready for `P10` | 2026-12-28 |
| `P10` | Composable VFX (`vfx_engine/`), Caches & EXR AOVs | `in_progress` | — | Optional `M1` VFX refresh after exit | — |
| `P11` | Cinematography, `edl.py`, Streaming Audio & Render Bundles | `todo` | — | `-14 LUFS`, 0-sample PCM drift | — |
| `P12` | Smart Verify, Critique Packet, Slices & Paired Release | `todo` | — | 6 slices, 8 negative controls, `Latest`/`RRS` parity | — |

---

## Major Implementation Log

| Date (UTC) | Phase | Summary | Key Files / Modules | Verification Result | Open Notes |
| --- | --- | --- | --- | --- | --- |
| 2026-12-25 | Prep | Initialized separate-chat blueprint & tracking workflow | `IMPLEMENTATION_PROGRESS.md`, `START_IMPLEMENTATION_README.md` | Docs verified; studio code untouched | — |
| 2026-12-25 | `P01` | Core `studio_core/{io,types,model_client}`, `time_contracts`, `resource_broker`, decoupling (17 bloat modules retired), dynamic Blender `5.x+` `run_managed()`, 12-verb CLI, manuals split (`SHOWRUNNER.md`, `AGENT_GUIDE.md`, 12 `docs/*.md`), `.skills/` dedup, offline `wheelhouse/` & `requirements.lock`, `setup_check.py` | `studio_core/*`, `blender_runtime.py`, `production_studio.py`, `production_engine/*`, `SHOWRUNNER.md`, `AGENT_GUIDE.md`, `docs/*`, `.skills/*`, `tests/*` | `setup_check` `READY (full)`; `verify doctor --json` `ok:true` (Blender `5.3.1`); `verify regression`: `core` `270` (`2` skip) + `docs_contracts` `9`; `scan-leaks rrs` `0` hits / `3,740` files | — |
| 2026-12-25 | `P02` | `FORMAT_PROFILES`, `motion_engine/timeline.py`, `scene_compiler.py`, `studio_scene_{worker,render_worker}.py`, `progressive_previs.py` v2, `ADAPTER_REGISTRY` & `roblox_adapter/` boundary; retired `FPS = 30`, `progressive_native.py`, `find_models.py`, `Plan.__new__` | `studio_core/*`, `motion_engine/timeline.py`, `production_engine/runtime/*`, `blender/studio_scene_*`, `roblox_adapter/*`, `production_studio.py`, `tests/*` | 8 suites `1,108` pass / `20` skip / `0` fail; live 720f link/NLA/swap/abort/render OK; 4 §5 CLI renders pure JSON OK; `rg` anti-patterns `0` hits | — |
| 2026-12-26 | `M1` | Early Proof Film: 3 linked shots on shared world/timeline, reverse angle, door/bucket/paint residue | `projects/m1_proof/` | 264 frames (`11.011 s`), decode OK; door/bucket/paint state preserved across cuts | — |
| 2026-12-26 | `P03` | Pruned `vendor/rea-video/` (`80M -> 2.0M`), full-res intake, `mask_0_64_128_255`, `ObservationSet` (`observation-set/v1`), `perf_capture.py` (`perf-capture/v1`), VFR fixture | `vendor/rea-video/*`, `reference_engine/{intake,observations,perf_capture}.py`, `visual_asset_engine/{reconstruct,semantic}.py`, `tests/core/test_intake_observations.py` | `test_intake_observations` `19/19`; 3 §5 CLI cmds pure JSON OK; `--vlm` exit `2` egress gate; `scan-leaks rrs` `0` hits | — |
| 2026-12-26 | `P04` | `studio_registry/catalog.py`, `ProductionBreakdown`, `SubjectGraph`, `NarrativeGraph`, `Screenplay`, `SeriesBible`, `ReviewPacket`; migrated 30 callers from `contracts.py`; retired 7 legacy director modules; hardened validation | `studio_registry/*`, `director_engine/creative/*`, `studio_core/types.py`, `tests/core/test_p04_creative_and_registry.py` | `test_p04`+`layer_dag`+`creative` `77/77`; `docs_contracts` `9/9`; `editorial_audio` `117/117`; `scan-leaks rrs` `0` hits; `model_contract.md` intact (`311L`) | — |
| 2026-12-27 | `P05` | 3-layer builder sandbox, unified publication whitelist, `S0–S5` sculpt pipeline, Identity Bible, `donor_repair`, `topology_transfer`, `uv_bake`/`uv_pack`, swept `wearables.py`, `vendor/forma/` parity & retirement | `visual_asset_engine/*`, `rigging_engine/*`, `character_engine/*`, `roblox_adapter/creatures*`, `blender/studio_*_worker.py` | 8 suites green (`assets` `559` pass); live `bpy` `5.3.1`: `74/74` P05 tests OK; `scan-leaks rrs` `0` hits / `2,940` files | Host Landlock ABI 0 |
| 2026-12-28 | `P06` | `studio_core/obj_import.py`, hard-surface stack, `prop_tiers.py` budget/promotion gate, multi-panel garment drape (`pattern_drape.py`), PBR map validation, stylized builders (`studio_stylized_worker.py`) | `studio_core/obj_import.py`, `fabrication_engine/*`, `rigging_engine/{native_garment,pattern_drape}.py`, `visual_asset_engine/modeling/stylized_*` | 8 suites green (`assets` `582/73s`); `P06` targeted `59/59`; `test_layer_dag` `8/8`; `scan-leaks rrs` `0` hits / `2,998` files | Fabricated PBR map packaging pending |
| 2026-12-28 | `P07` | Metric `world-shell/v2`, multi-storey `navmesh.py`, `terrain_env.py` (`W0/W5/W6`), `kits_and_assembly.py` (`state-delta/v1`), metric `dressing.py`, `grounding.py`, Path B `place_*`, stud sets retired to `roblox_adapter/stages/` | `world_engine/*`, `studio_core/static_data.py`, `roblox_adapter/{stages,worlds}/*`, `tests/worlds_look/*` | Live `blender_world_smoke.py` `23/23`; `P07`+`physics` `177/177`; `test_layer_dag` `8/8`; `check_imports` `0`; `scan-leaks rrs` `0` hits | Real-footage Path B & multi-view `delight()` scoped out |
| 2026-12-28 | `P08` | Unified `look_engine/{color,lighting,materials,delight,styles}.py` (AgX-only, single sRGB/Kelvin owner, `tools.check_single_owner`), `face_mode` gate (`actor-control/v1`), 26-FACS anatomical faces (`face_geometry.py`), grooming (`groom_geometry.py`), `face-build/v1` & `rig-face-base` | `look_engine/*`, `studio_core/actor_contract.py`, `rigging_engine/{facial,p05_base}.py`, `visual_asset_engine/modeling/{face_geometry,groom_geometry,character_craft,face_job}.py`, `tools/check_single_owner.py`, `tests/worlds_look/blender_p08_audit.py` | Live Blender `5.3.1`: `blender_p08_audit.py` `64/64`, `face-build` `17/17`, `rig-face-base` `28` tracks; `check_single_owner` `0`; `test_look_*` `35/35`; `test_character_craft*` `33/33`; `scan-leaks rrs` `0` hits | Bespoke hair/brows on owner base mesh scoped out |
| 2026-12-28 | `P03`/`P04` | Reconciled audit fixes (`0017–0025`): sealed breakdowns, projected & occluded screen weight, renderer style refusal, COLMAP/actor-landmark/metric-scale hardening, `look_engine` leaf check | `director_engine/creative/*`, `look_engine/shot_style.py`, `reference_engine/{intake,observations,perf_capture}.py`, `tests/core/test_{intake_observations,p04_*}.py` | P03+P04+DAG `60` OK (`1` skip `pycolmap`); `test_look_*` `35/35` | — |
| 2026-12-28 | `P09` | Universal rigging (`rig-profile/v1`, 7 archetypes, GLB/FBX interop), generalized bounds/6-DOF sockets, volume-preserving skinning + PSD correctives, IK/terrain foot-lock/gaits/retargeting, `acting-stack/v1` (8 quaternion layers, rational cadence, prop handoff), metric SI physics + `physics_engine/handoff.py` + `alembic_cache.py`, `state-delta/v1` across cuts, full `roblox_adapter/` isolation (`motion_engine/dog.py` retired); patches `14–16` (in-place retarget travel, face/gaze bake, garment cadence); fixed `test_rig_bounds.py` (`run_managed()`), `test_cache_and_workspace.py` (`STUDIO_ADAPTERS`), and `native_garment.py` (`world_space_alembic` fail-closed default `False`) | `rigging_engine/{profiles,weights,ik_contact,bounds,anchors,native_armature,native_garment,foundation_native}.py`, `motion_engine/{acting,plugins}.py`, `physics_engine/{metric,state_delta,handoff,alembic_cache,cloth,convex,softbody,secondary,mesh_contact,liquid,native_relations}.py`, `studio_core/{types,extensions}.py`, `roblox_adapter/*`, `tests/rig_motion_fx/*`, `tests/core/test_cache_and_workspace.py` | `verify doctor --json` `ok:true` (Blender `5.3.1`, `egl_available=true`, `ffmpeg`+4 filters, 10/10 core deps); isolation import PASS; live Blender `5.3.1`: `test_rig_*`/`test_acting_*`/`test_state_delta`/`test_release_handoff` **`81/81`** (`0` skip), `test_metric_*` **`16/16`**, patches `14–16` **`8/8`**; baseline suites: `core` **`363`** (`3` skip), `docs_contracts` **`10/10`**, `editorial_audio` **`117/117`**, `worlds_look` **`377`** (`4` skip, incl. fixed `test_native_wardrobe_cache_registered_actor`), `rig_motion_fx` **`177`** (`26` bpy skip, verified live), `roblox_adapter/tests` **`70/70`**; `check_single_owner` `0`; `scan-leaks rrs` `0` hits / `3,062` files | `tests/assets` 350+ pass (`0` fail) before 10m CPU timeout on `gallery` Cycles render (stopped per owner request); `raincloud`/`effects` retire in `P10` |
| 2026-12-28 | `P10` | `P10.1`: `vfx-brief/v1` -> deterministic `vfx-graph/v1` (six phases, ten layer slots, derived seeds, dependency order), `envelope()` moved with both callers rewired; render cache now hashes `vfx_engine/` and `look_engine/`. The outstanding `P09` audit fixes were run under Blender first | `vfx_engine/{__init__,recipe}.py`, `physics_engine/secondary.py`, `roblox_adapter/rigging/component_dynamics.py`, `production_engine/cache.py`, `tests/rig_motion_fx/test_vfx_recipe.py` | `P09` audit tests `8/8` under `bpy` `5.3.1`; recipe, cache and layer-DAG tests PASS; spring-track output byte-identical | `look_engine/` was not in the cache inputs before this |
| 2026-12-29 | `P10` | `P10.2`: `vfx-cache/v1` manifests pinning per-frame `.vdb`/`.abc` (file `sha256` + decoded `data_sha256`), fail-closed `verify_cache`, `scalar-track/v1` energy curves, mesh-residue hand-off to `state-delta/v1`, Mantaflow / simulation-stepping `bake_and_pin` | `vfx_engine/caches.py`, `tests/rig_motion_fx/{test_vfx_caches.py,fixtures/sample_cache/}`, `.gitattributes` | `test_vfx_caches`+`test_vfx_recipe`+`test_layer_dag` `31/31` (no `bpy`); §5 `verify_cache` command PASS | `bake_and_pin`, `.vdb`/`.abc` decoding and `hash_colliders` NOT yet run under Blender |

---

## Optional `M1` Proof Film Refreshes

| Trigger | Output Path | What Improved / Still Broken | Date (UTC) |
| --- | --- | --- | --- |
| After `P02` (required) | `projects/m1_proof/m1_proxy.mp4` | Baseline shared-world + reverse-angle + effect proof | done 2026-12-26 |
| After `P07` (optional) | `projects/m1_proof/m1_p07_world.mp4` | Real layered `W0–W6` world | — |
| After `P10` (optional) | `projects/m1_proof/m1_p10_vfx.mp4` | Real composable `vfx_engine/` | — |

---

## Known Baseline Checksums (Immutable Drive Backups)

- `Current System/Roblox_Reference_Studio_Latest_RC2.zip` (Drive ID `1Hbwe4aSmDDUNfn1Yv4BoOv-GrXV7iEss`): `325,524,953` B · SHA-256 `922ff39dcb043e9fe4b85a8f2381fa51015c4adfe6c52b09a390bc830355af21`
- `Redistributable System/Roblox_Reference_Studio_RRS_RC2.zip` (Drive ID `1jsK5Ks_s5K0aa1BuME6S3Jr8pQE4QTeC`): `300,135,939` B · SHA-256 `f509788b602f87bcb96c4406fe067c2a5a848960754e452d68208467753bc097`
- Inside both ZIPs:
  - `Showrunner_Protocol.md`: `1,460L`, `240,064` B, SHA-256 `8dfb95cb8d9ead12fa9bb3afe0644ef3826d39d3a5e2b51e0acec75a46cb2318`
  - `CINEMATIC_ATELIER.md`: `577L`, `71,221` B, SHA-256 `25411861a87d26fa9bb3afe0644ef3826d3a7ab137159969b5586080e38`
  - `director_engine/creative/model_contract.md`: `311L`, `39,181` B, SHA-256 `53868e1160607768f26b736d7434b5b32006fedbf65cd4f7c1fa58d9038da615`
