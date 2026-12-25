# Implementation Progress

> **Tracker rule:** Update this file after **every major implementation** (not just at the end of a phase), and update the **Resume Pointer** immediately when switching tasks, pausing, or completing a phase/milestone. Keep entries short, factual, and command-verified.

## Resume Pointer

- **Last Completed:** `P02` MI-1 — Rational `timeline.py`, FPS lock removal, audio-optional clocks, multi-format profiles & headless GPU/EGL probe
- **Next Active:** `P02` — Scene Compiler, Master-Linked Shots, Rational Clock, Multi-Format & `roblox_adapter/`
- **Active Sub-Step:** `P02.1` (MI-2: `scene_compiler.py`, Blender workers, `progressive_previs.py` rewrite, `publication.py`)
- **Open Blockers:** None (`blender` 5.x+ absent on headless VM; native render gates unexecuted)
- **Last Updated (UTC):** 2026-12-25

---

## Phase & Milestone Status (`P01–P12` + `M1`)

Status values: `todo` · `in_progress` · `done` · `blocked`

| ID | Phase / Milestone | Status | Exit Verification / Artifact | Key Note (1 line) | Updated (UTC) |
| --- | --- | --- | --- | --- | --- |
| `P01` | RC2 Foundation, Decoupling, Broker, CLI & Manuals | `done` | `requirements.lock` (18 pkgs), `scan-leaks rrs` 0 hits / 3,730 files, frozen regression `252` (`2` skip) + `9` (`0` skip), `0 source_changes` | Non-Blender gates verified; Blender 5.x+ absent on VM | 2026-12-25 |
| `P02` | Scene Compiler, Master-Linked Shots & `roblox_adapter/` | `in_progress` | MI-1 verified (`core` 257/1 skip, `worlds_look` 146/2 skip, `test_facial_animation` 4/4, `editorial_audio` 128/128) | Rational `24000/1001` clock, multi-format, EGL probe landed | 2026-12-25 |
| `M1` | **Early Proof Film** (`8–12 s` shared-world proxy scene) | `todo` | `projects/m1_proof/m1_proxy.mp4` + `DEFECTS.md` | Reverse angle must preserve changed prop/door state | — |
| `P03` | Full-Res Intake, `rea-video` Pruning & 4-Value Masks | `todo` | — | `mask_0_64_128_255` + `ObservationSet` | — |
| `P04` | Creative Director, `ProductionBreakdown` & `studio_registry/` | `todo` | — | Harvest & delete `tool_selection` + `capability_utilization` | — |
| `P05` | Sandboxed `bpy`, `S0–S5` Sculpt, Donor Repair & UV Bake | `todo` | — | Retire `vendor/forma/` only after `bpy` parity | — |
| `P06` | Hard-Surface, 3-Tier Props, Garments & Stylized Mediums | `todo` | — | `SW` `0.08`/`0.25` default + story overrides | — |
| `P07` | Layered World Building (`W0–W6`), Path B & `StateDelta` | `todo` | — | Optional `M1` world refresh after exit | — |
| `P08` | Anatomical 3D/`planar_2d` Faces, Grooming & `look_engine/` | `todo` | — | Keep `world_engine/blender_backend.py` | — |
| `P09` | Universal Rigging, IK/Contact, Acting & Adapter Isolation | `todo` | — | Verify `P06.3` garment caps; delete `dog.py` | — |
| `P10` | Composable VFX (`vfx_engine/`), Caches & EXR AOVs | `todo` | — | Optional `M1` VFX refresh after exit | — |
| `P11` | Cinematography, `edl.py`, Streaming Audio & Render Bundles | `todo` | — | `-14 LUFS`, 0-sample PCM drift | — |
| `P12` | Smart Verify, Critique Packet, Slices & Paired Release | `todo` | — | 6 slices, 8 negative controls, `Latest`/`RRS` parity | — |

---

## Major Implementation Log

> Add one row immediately after completing **every major implementation** (for example: a new core module, a decoupling/caller migration batch, a CLI verb wiring, a manual transfer + directing check, a deleted bloat/test batch, a passing phase gate, or an `M1` render). Do **not** wait until the whole phase ends.

| Date (UTC) | Phase | Major Implementation | Files / Modules Changed | Verification Run & Result | Follow-Up / Open Issues |
| --- | --- | --- | --- | --- | --- |
| 2026-12-25 | Prep | Initialized separate-chat workflow (`IMPLEMENTATION_PROGRESS.md`, `START_IMPLEMENTATION_README.md`) | Drive `Application Blueprints/` | Docs uploaded & verified; studio code untouched | Start `P01` in next chat |
| 2026-12-25 | `P01` | Pre-Step 0 + MI-1: core offline deps, deleted `requirements_reference.txt`, added `studio_core/{io,types,model_client}.py`, rewired Layer-0 callers | `requirements*.txt`, `.gitignore`, `studio_core/*.py`, `reference_engine/{common,render}.py`, `director_engine/{semantic,planner}.py`, `director_engine/creative/{atelier,review}.py`, `audio_tools/construction_dialogue.py`, `blender/studio_foundation_worker.py`, `tests/core/test_studio_core.py` | `python3 -m unittest discover -s tests/core -p "test_studio_core.py" -v` → PASS (`14/14`); `ffmpeg 6.1.1` + 10 core deps OK | `blender` absent on headless VM |
| 2026-12-25 | `P01` | MI-2: `time_contracts.py` + 10-site half-open `[start, end)` migration, `asset_registry.py` + CAS sync (`3` assets), `project_state.py`, `resource_broker.py`, `cache`/`workspace`/`inventory` fixes | `production_engine/{time_contracts,asset_registry,project_state,cache,workspace,inventory}.py`, `production_engine/runtime/resource_broker.py`, `physics_engine/assets.py`, `visual_asset_engine/construction/*.py`, `rigging_engine/construction.py`, `assets/registry/*`, `tests/core/test_*.py` | `python3 -m unittest discover -s tests/core -v` → PASS (`29/29`, warm cache `<50ms`, cgroup 85% kill+quarantine exit 4, flock SIGKILL auto-release) | Start MI-3 decoupling |
| 2026-12-25 | `P01` | MI-3: decoupled callers, moved `verify/{audit,still_preflight}.py`, `runtime/progressive_previs.py`, `reference_engine/tracking.py`, `tests/regression_runner.py`, atomic `bake.json` writes (12 sites incl. `anim.save`), deferred `capability_utilization.py` runtime paths to P04, retired 17 bloat/folded modules | `production_engine/{workflow,kernel,progressive_native,capability_utilization}.py`, `production_engine/verify/*`, `production_engine/runtime/progressive_previs.py`, `reference_engine/{tracking,render}.py`, `tests/regression_runner.py`, 11 `bake.json` sites, 17 deleted `production_engine/*.py` | AST scan: `0` retired imports; smoke-import `137/137` non-Blender/non-CLI modules (`9` `bpy`/`bmesh`, `3` legacy `audio_tools` scripts expected); `tests/core` PASS (`29/29`) | Start MI-4 managed Blender & 12-verb CLI |
| 2026-12-25 | `P01` | MI-4: dynamic Blender `5.x+` + `probe_host_profile` + `run_managed()`/`run_native()`, hardened `settings.blender_exe()`, migrated 11+ raw Blender bypasses, `starter_profile.py` `1e-3` tolerance (kept `1e-8` clock), `production_engine/editions.py` 3-bucket classifier & leak scanner, canonical 12-verb `production_studio.py` CLI, `studio_tools.py` `__main__` & legacy CLI deprecation notices | `blender_runtime.py`, `settings.py`, `rigging_engine/starter_profile.py`, `production_engine/editions.py`, `production_studio.py`, `studio_tools.py`, `cinematic.py`, `cinematic_engine/smoke.py`, `character_engine/inspection.py`, `visual_asset_engine/models.py`, `bounce/tools/{thumb,model_preview}.py`, legacy CLI shims, `tests/core/test_{blender_runtime_and_settings,cli_and_editions}.py` | `tests/core` PASS (`37/37`); `verify doctor --offline-core --json` exit `0`; `release scan-leaks` caught `6` real hits (exit `3`: `Showrunner_Protocol.md`, `TUTORIAL.md`, `VISUAL_ASSET_README.md`, `setup_studio_drive.py`) | Start MI-5 manuals split, `.skills/`, tests consolidation; scrub remaining leaks |
| 2026-12-25 | `P01` | MI-5: manuals split (`SHOWRUNNER.md`, `AGENT_GUIDE.md`, 12 `docs/*.md`), directing-comprehension check PASSED + 5 polish fixes, `.skills/` dedup + JSON adapters, retired 10 root manuals + 6 bloat test suites + `test_acceptance.py`, scrubbed `TUTORIAL.md`/`VISUAL_ASSET_README.md`, consolidated 28 `tests_*` into `tests/{core,assets,worlds_look,rig_motion_fx,editorial_audio,docs_contracts}`, fixed `cache.py:253` upward import, `render.py` `hashlib`, externalized `workspace.py` flock dir, `FrameClock.to_dict()` in `recipe.py`/`service.py`, `bridge.py` half-open check, `host.py` `__main__`, `physics_engine/assets.py` inventory provider, `verify regression --archive` flag | `SHOWRUNNER.md`, `AGENT_GUIDE.md`, `docs/*.md`, `.skills/*`, `.{agent,agents,claude}/skills.json`, `AGENTS.md`, `CLAUDE.md`, `TUTORIAL.md`, `VISUAL_ASSET_README.md`, `production_engine/{cache,workspace}.py`, `reference_engine/render.py`, `physics_engine/assets.py`, `visual_asset_engine/construction/{recipe,service,bridge}.py`, `visual_asset_engine/interoperability/host.py`, `production_studio.py`, `tests/*` | Directing check: PASS (2-shot workshop reverse angle, `[0,96)`/`[96,192)`, `24/1`, `StateDelta`, 0 broken links). 8 suites: `core` 248/249 (1 skip), `docs_contracts` 9/9, `rig_motion_fx` 73/73, `worlds_look` 144/146 (2 skips), `editorial_audio` 128/128, `assets` 367/391 (24 skips), `tests_contact_craft` 41/41, `tests_starter` 26/26 (total 1,036 pass, 27 skip, 0 fail/err; skips=absent Blender/zip/Rust/private starter/eSpeak) | Start MI-6 offline wheelhouse, `setup_check.py`, `setup_studio_drive.py` scrub & P01 exit checks |
| 2026-12-25 | `P01` | MI-6: deleted `examples/demo/demo_preview.mp4`, downloaded offline `wheelhouse/` (gitignored), generated/verified SHA-256 `requirements.lock` (18 pkgs/18 hashes), rewrote `dependency_lock.py` (strict `--no-index --require-hashes`), rewrote `setup_check.py` (Py `>=3.12`, 10 core deps, `libcairo2`, FFmpeg filters, `--offline-core`/`--json`, no auto-installs/personal-file copies), scrubbed `setup_studio_drive.py` (fail-closed exit `2`), fixed `verify regression` `run_regression` import/timeout/`all_suites_passed`, added 3 tests in `test_cli_and_editions.py` | `examples/demo/demo_preview.mp4` (deleted), `requirements.lock`, `dependency_lock.py`, `setup_check.py`, `setup_studio_drive.py`, `production_studio.py`, `tests/core/test_cli_and_editions.py` | `docs_contracts` 9/9; `test_cli_and_editions` 7/7; `dependency_lock.py verify` OK (18/18); `setup_check.py --offline-core` exit `0` (full exit `1`: Blender absent); `verify doctor --offline-core --json` exit `0` (full exit `1`: `offline_core_ok=true, blender=false`); `scan-leaks --bucket rrs` exit `0` (`3,730` files, `0` hits); neg control exit `3` (`1` hit); synthetic RC2 migration OK (`project-snapshot/v1`, `24/1`, `estimated->inferred`, `source_unmodified=true`); §5.3 & immutable SHA-256 OK; frozen `verify regression` on `0662fc4` (`rc2_p01.tar.gz`) exit `0` (`tests/core` 252, 2 skip [eSpeak + gitignored `wheelhouse/`], 61.01s, `source_changes=[]`; `tests/docs_contracts` 9, 0 skip, 7.351s, `source_changes=[]`) | `blender` 5.x+ absent on headless VM; ready for `P02` |
| 2026-12-25 | `P02` | MI-1 (`P02.2`+`P02.3`): Layer-0 `FORMAT_PROFILES`, `parse_resolution`, `resolve_format_profile`, `EGLUnavailableError`; created `motion_engine/timeline.py` (`ScalarTrack`, `Vec3Track`, `QuatTrack`, hemisphere-aligned `slerp`, exact `Fraction` `step_quantize`); deleted `FPS = 30` & relaxed `(24, 30)` int locks across `reference_engine/*`, `director_engine/*`, `cinematic_engine/preflight.py`, `production_engine/evidence.py`, `studio_tools.py`; added audio-optional clocks & `gate_render` PCM check in `workflow.py`/`atelier.py`; multi-format profiles up to `7680x4320` in `cinematic_engine/config.py` + dynamic `aspect_for()` in `bounce`; Cycles ordered device & EGL context probe + `negotiate_render_backend()` in `blender_runtime.py`; derived `plan budget` dims | `studio_core/{__init__,io,types}.py`, `motion_engine/timeline.py`, `reference_engine/{common,analyze,render,validate,runtime}.py`, `director_engine/{planner.py,creative/{contracts,atelier,editorial,media,audio_edit,requirements}.py}`, `cinematic_engine/{config,preflight}.py`, `production_engine/{workflow,evidence}.py`, `blender_runtime.py`, `studio_tools.py`, `production_studio.py`, `bounce/{camera/shots,tools/shot_check}.py`, `tests/core/{test_timeline,test_technical}.py`, `tests/worlds_look/test_cinematic.py`, `tests/assets/test_facial_animation.py`, `tests/editorial_audio/test_integration.py` | `tests/core` 257 (1 skip, OK); `tests/worlds_look` 146 (2 skips, OK); `tests/assets/test_facial_animation.py` 4/4 OK; `tests/editorial_audio` 128/128 OK | Start MI-2 `scene_compiler.py`, Blender workers, `progressive_previs.py` rewrite, `publication.py` |

---

## Optional `M1` Proof Film Refreshes

| Trigger | Output Path | What Improved / Still Broken | Date (UTC) |
| --- | --- | --- | --- |
| After `P02` (required) | `projects/m1_proof/m1_proxy.mp4` | Baseline shared-world + reverse-angle + effect proof | — |
| After `P07` (optional) | `projects/m1_proof/m1_p07_world.mp4` | Real layered `W0–W6` world | — |
| After `P10` (optional) | `projects/m1_proof/m1_p10_vfx.mp4` | Real composable `vfx_engine/` | — |

---

## Known Baseline Checksums (Immutable Drive Backups)

- `Current System/Roblox_Reference_Studio_Latest_RC2.zip` (Drive ID `1Hbwe4aSmDDUNfn1Yv4BoOv-GrXV7iEss`): `325,524,953` B · SHA-256 `922ff39dcb043e9fe4b85a8f2381fa51015c4adfe6c52b09a390bc830355af21`
- `Redistributable System/Roblox_Reference_Studio_RRS_RC2.zip` (Drive ID `1jsK5Ks_s5K0aa1BuME6S3Jr8pQE4QTeC`): `300,135,939` B · SHA-256 `f509788b602f87bcb96c4406fe067c2a5a848960754e452d68208467753bc097`
- Inside both ZIPs:
  - `Showrunner_Protocol.md`: `1,460L`, `240,064` B, SHA-256 `8dfb95cb8d9ead12fa9bb3afe0644ef3826d39d3a5e2b51e0acec75a46cb2318`
  - `CINEMATIC_ATELIER.md`: `577L`, `71,221` B, SHA-256 `25411861a87d26fa239e30d3a6b03efff80eca53a7ab137159969b5586080e38`
  - `director_engine/creative/model_contract.md`: `311L`, `39,181` B, SHA-256 `53868e1160607768f26b736d7434b5b32006fedbf65cd4f7c1fa58d9038da615`
