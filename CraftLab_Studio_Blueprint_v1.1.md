# CraftLab Studio — Architecture & Restructuring Blueprint

*Version 1.1 · Unified 3D Production Factory & Dual-Door Execution Architecture*

---

## 0. Architecture at a Glance

**CraftLab** and **CraftLab Studio** are two separate repositories, two separate machines when needed, and one unified production system joined by a single pinned wire contract (`craftlab-wire/v6.3`).

- **CraftLab** studies creators, builds Instinct Books and Moment Libraries, designs original shows, writes and voices episodes, and judges whether the finished film carries the creator’s craft.
- **CraftLab Studio** is a domain-agnostic 3D animation and filmmaking factory built on headless Blender (`5.x+`). It builds rigs, sets, cameras, body and face animation, physics, VFX, lighting, compositing, and finished audio across any visual medium — from realistic cinema to cel 2.5D, clay stop-motion, paper-cut, painterly, voxel/brick, and motion graphics. It keeps every correction it makes, proves it by replaying the work that needed it, and builds it into how the next production is compiled (`§9`).

CraftLab Studio serves **two doors** that converge onto **one 3D spine**:

```text
  DOOR A — STANDALONE                       DOOR B — CRAFTLAB
  (Showrunner + Story + Proxy Animatic)     (Deterministic Desk + craftlab-wire/v6.3)
                  │                                         │
                  │  Owner locks story                      │  CPU verify + bindings
                  ▼                                         ▼
              ┌─────────────────────────────────────────────────┐
              │       UNIFIED FRAME-EXACT X-SHEET (studio.xsheet/v1)
              │       Cell Authority: LAB | SHOWRUNNER | STUDIO │
              └───────────────────────┬─────────────────────────┘
                                      ▼
    ┌─────────────────────────────────────────────────────────────────────┐
    │          BUILD-GRAPH CONTROL PLANE (studio/pipeline/pipeline.py)    │
    │  Scene-relative hashing · Tickets · Receipts · Tripwires · Event Log│
    └───────┬─────────────────────────┬───────────────────────────┬───────┘
            ▼                         ▼                           ▼
     Craft Specialists         11 Verify Views             Blind Critic
     (fresh context,           (pose, silhouette,          (fresh context,
      1 text lane,              spacing, speed,             different model
      <= 3-round loop)          eyeline, audio ruler…)      family, tools=None)
            │                                                     │
            └─────────────────────────┬───────────────────────────┘
                                      ▼
           Sealed Build ─► Previs ─► Go / Stop / Redo ─► Chunked GPU Render
                      ─► Display-Space Graphics Assembly + Dialogue-Safe Finisher
                      ─► Final Delivery (film, stems, readback, execution, receipt)
                                      │  every correction
                                      ▼
        Craft Notebook: case ─► replay proof ─► defaults · triggers · lessons · Library
                                      └─► every later compile and ticket
```

### Seven foundational pillars

1. **Authority lives in the X-sheet cell, never in branches.** Every row carries an explicit owner: `LAB`, `SHOWRUNNER`, or `STUDIO`. Engines never branch on `if craftlab:`; they enforce cell authority uniformly.
2. **Code drives the build graph; sub-agents carry craft judgment.** `pipeline.py` tracks what exists, what is stale, what is next, and who it waits on via an append-only event log plus tool receipts. Specialists never edit `.blend` files directly — they write small, diffable text layers (or sandboxed asset recipes) that deterministic compilers assemble into `.blend` build products.
3. **Zero truncation, zero orphans, zero unreceipted shortcuts.** Every registered tool and Blender worker has a structured Tool Card. Departments receive their complete one-line tool index plus X-sheet-computed triggers. An unreceipted file is invisible downstream.
4. **Continuous scene time with declared per-shot cheats.** Props, doors, lights, cloth, hair, and living-hold phases run in continuous scene-relative time so unchanged scenes hash identically and reuse cleanly across script revisions and targeted redos. Cameras window the scene; legal per-shot cheats are small, explicit, and excluded from simulations.
5. **Visual motion literacy + blind two-read dailies.** Agents do not guess how motion looks from raw numbers: `verify views` turns time into 11 deterministic visual plates (pose sheet, silhouette, spacing chart, speed plot, face strip, eyeline overlay, cut pairs, value sheet, top-down plan, filmstrip, audio ruler). A strictly fresh, cross-family Critic reads cold first, intent second, writes at most five notes plus binding `KEEP` lines, and resolves fixes by both-orders blind A/B.
6. **Exact shared wire and physics contracts.** CraftLab and CraftLab Studio share an identical `wire/` tree (`craftlab-wire/v6.3`): rational `ceil` frame/sample clock, `AU1`–`AU45` + ARKit vocabulary, dialogue-safe fixed-gain audio finishing (`master = g·d + g·a[n]·o`), evaluated per-frame readback + `execution.json` + `objections.json`, and 1-writer-per-folder atomic Google Drive transport.
7. **The studio learns from its own corrections.** A fix that turns a failing shot into a passing one is kept in the cheapest form that holds it, proved on work that did not teach it, and applied from the next compile on (`§9`).

### Nine non-negotiable engineering invariants

1. **Zero platform lock-in or private leakage in git.** Core source, docs, configs, and paths contain zero legacy platform identifiers (`§1.1` Ghost Test). All private assets, raw restricted media, and local caches live strictly outside git under `$STUDIO_PRIVATE_ASSETS`.
2. **Strict downward-only import graph.** `studio/core/` sits at the bottom; department packages import only downward (`studio/core/`, `studio/toolbox/`, and declared lower foundations); only `studio/pipeline/`, `studio/bridge/` and `studio/notebook/` sit on top. Enforced by AST CI check.
3. **Strict Blender process containment.** Every Blender execution runs through `studio/core/runtime.py:run_managed()` with `--background --factory-startup --disable-autoexec --python-exit-code 1`, resource-broker leases (`studio/core/broker.py`), sanitized environment, and zero network access in Door B.
4. **Untouched dialogue takes.** Approved voice takes open read-only and are never faded, denoised, EQ’d, panned, or compressed. The audio finisher scales dialogue strictly by one episode-wide scalar `g`; limiting acts exclusively on non-dialogue buses (`music`, `sfx`, `ambience`), and subtle dialogue room tone enters `ambience` wet-only.
5. **Evaluated readback, never echoed inputs.** `studio.readback/v1` is sampled strictly from Blender’s evaluated depsgraph after layers, constraints, and baked caches — never copied from incoming JSON.
6. **Display-space graphics assembly.** Captions, title cards, and 2D insert plates composite strictly *after* the `AgX` view transform so white text and authored hex colors stay exact and OCR-clean, and text revisions re-assemble without re-rendering a frame.
7. **Script-free immutable Show Masters.** Exported character and set `.blend` masters contain zero embedded Python scripts (`--disable-autoexec` safe), are packed and content-addressed by SHA-256 under `Studio/04_Show_Masters/<show>/<sha256>.blend`, and never overwrite in place.
8. **Native, phase-free implementation.** Source code, comments, docstrings, schemas, configs, CLI output, error messages, and directing docs contain **zero** build-phase labels or scaffolding wording (never `"Phase 1"`, `"R2"`, `"added in..."`, `"migrated from..."`, or `"TODO: Phase 3"`). Every module integrates cleanly as if it were designed as one unified tool from day one — zero bolted-on layers, zero leftover wrappers, zero bloat.
9. **The judge is out of reach.** No agent or learned change can write tripwires, thresholds, medium packs, bench scenes, wire files or code. Learning writes only `playbook/` and the Library, through `studio/notebook/`.

---

## 1. Repository Architecture, Deep Rebrand & Medium Packs

### 1.1 Rebrand rules and the Ghost Test

- The repository is **`craftlab-studio`** (`CraftLab Studio`). Zero core modules, CLI verbs, docs, schemas, configs, or asset paths reference legacy platforms or legacy edition names.
- All private starter assets, restricted raw audio, and user caches live outside the repository under `$STUDIO_PRIVATE_ASSETS` and `$STUDIO_CACHE_DIR` (never `~/.cache/roblox_reference_studio`). Because private assets never enter git, the entire repository is publishable as one clean tree with no dual-edition packager.
- Every visual medium has equal standing as a declarative **Medium Pack** (`mediums/<pack>/`). A blocky toy/brick aesthetic is one medium pack (`voxel_brick`) among eight peers, with zero special-casing in core code.

**CI Ghost Test (`studio.py release ghost-test`):**
Scans all tracked paths, filenames, source files, YAML/JSON configs, and Markdown docs (exempting only `LICENSES/`) and fails (`ERR_GHOST_IDENTIFIER`) on any match of the word-boundary identifier regex:

```python
GHOST_PATH_RE = re.compile(
    r"(^|/)(roblox_adapter|avatars_classic|bounce|roblox-production-studio)(/|$)",
    re.IGNORECASE,
)
GHOST_TOKEN_RE = re.compile(
    r"(?i:\b(roblox|rbx|rrs|rc2|studs|avatars_classic|turkey|raincloud)\b)"
    r"|\b(R6|R15)\b"
    r"|\btown\s*\("
    r"|\b(from|import)\s+bounce\b",
)
```

Normal English phrases such as `"bounce light"` or `"bouncing ball"` pass cleanly; legacy identifiers, path prefixes, and `bounce` imports fail immediately. A companion pre-commit leak scan (`studio.py release scan-leaks`) fails (`ERR_PRIVATE_LEAK`) if any path under `$STUDIO_PRIVATE_ASSETS`, raw voice take, or Lab creator identifier appears in git or in `playbook/`.

### 1.2 Target repository layout

One department equals one folder, one craft manual, and one specialist role.

```text
craftlab-studio/                       # Single publishable git repo
  studio.py                            # Unified 12-verb CLI (`--json`, exit codes 0/1/2/3/4)
  AGENTS.md                            # ~30 lines: run `studio.py project where`, routing map
  CLAUDE.md                            # Single line: @AGENTS.md
  LICENSES/                            # Preserved third-party notices (immutable)
  wire/                                # Shared Lab <-> Studio contract (identical tree in both repos)
    protocol.lock                      # Pinned SHA-256 of schemas, vocab and golden vectors
    schemas/                           # 11 JSON Schemas (craftlab-wire/v6.3)
    vocab/                             # action_units.yaml  effort.yaml  gesture.yaml  camera.yaml  prosody.yaml
    vectors/                           # clock.json  anchor_to_frame.json  camera_punch_in.json  intent_match.json  audio_finish.json  readback_sample.json
    fixtures/                          # Minimal probe, audition, board and 2-scene episode packages
  studio/                              # 17 cohesive packages (strict downward-only import graph)
    core/                              # io.py, types.py, clock.py, schemas.py, checks.py, xsheet.py, model_client.py, obj_import.py, settings.py, runtime.py, broker.py, knobs.py, recipe.py
    toolbox/                           # registry.py, cards.py, index_gen.py (zero-truncation tool atlas)
    story/                             # atelier.py, narrative.py, breakdown.py, screenplay.py, series_bible.py, binding.py, requirements.py, edl.py (Door A)
    reference/                         # intake.py, observations.py, tracking.py, perf_capture.py, reconstruct.py, semantic.py, projection.py
    assets/                            # sculpt.py, modelkit.py, donor_repair.py, topology_transfer.py, uv_bake.py, sandbox.py, recipe.py,
                                       # publication.py, interop.py, qc.py, turnaround.py, stylized.py, character_craft.py, registry.py, fabrication/
    rig/                               # profiles.py, armature.py, foundation.py, weights.py, anchors.py, bounds.py, garment.py, facial.py
    worlds/                            # architecture.py, forms.py, terrain.py, kits.py, dressing.py, navmesh.py, crowd.py, place_pipeline.py, reconstruct.py
    look/                              # color.py, lighting.py, materials.py, styles.py, compositor.py
    layout/                            # compiler.py, scene_blender.py, previs.py, camera.py, config.py, still_preflight.py
    anim/                              # timeline.py, shot_style.py, acting.py, ik_contact.py, holds.py, speech.py, bridge.py
    fx/                                # physics.py, secondary.py, caches.py, state_delta.py, vfx_brief.py, vfx_builders.py
    sound/                             # cues.py, finisher.py, acoustics.py, spatial.py, diarization.py, voice_design.py (Door A)
    render/                            # sealed_build.py, chunks.py, sequence_runner.py, assembly.py, cache.py
    review/                            # metrics.py, tripwires.py, views.py, critic.py, router.py, regression.py
    bridge/                            # desk.py, probe.py, audition.py, board.py, readback.py, execution.py, objections.py, deliver.py
    pipeline/                          # pipeline.py, graph.py, tickets.py, receipts.py, events.py, layers.py, store.py, watch.py
    notebook/                          # cases.py, coach.py, prove.py, ledger.py
  blender/                             # 18 headless Blender 5.x workers (managed solely via studio/core/runtime.py)
  mediums/                             # 8 declarative medium packs:
                                       # realistic  stylized_feature  cel_2_5d  clay_stopmotion
                                       # paper_cut  painterly  voxel_brick  motion_graphics
  agents/                              # _specialist.md  lead.md  showrunner.md  story.md  assets_rig.md  worlds.md
                                       # layout_camera.md  animator.md  fx_sim.md  lighting_comp.md  sound.md  critic.md  coach.md
  docs/
    front/                             # SHOWRUNNER.md  STORY.md  VOICE.md  (Door A only)
    craft/                             # STAGING_CAMERA.md  ANIMATION.md  ASSETS.md  RIG.md  SETS.md
                                       # FX_SIM.md  LIGHT_COMP.md  SOUND_FINISH.md  DAILIES.md
    bridge/                            # DESK.md  WHAT_STUDIO_MAY_CHANGE.md  MASTERS.md  OBJECTIONS.md
    system/                            # PIPELINE.md  TICKETS.md  CONTRACT.md  RESUME.md  NOTEBOOK.md  TOOLS.md (auto-generated)
  playbook/                            # Learned craft, written only by studio/notebook/ (zero show content)
                                       # <department>.md  triggers.yaml  defaults/  recipes/
  vendor/rea-video/                    # Vendored shot detection & visual features (kept intact)
  tests/                               # Consolidated unit/integration suites + tests/bench/ (12 publishable X-sheets + sealed/)

$STUDIO_PRIVATE_ASSETS/                # MUST live outside git
  private_starter/                     # Licensed private base meshes & rigs
  restricted_sfx/                      # Non-redistributable local SFX
  cache/                               # Host profiles, model caches, local job sandboxes
```

**Downward-Import AST Law (`tests/core/test_import_layers.py`):**

| Layer | Packages | May import from |
|---|---|---|
| `L0` | `studio/core/`, `studio/toolbox/` | stdlib, third-party (`scipy`, `numpy`, `PIL`), `wire/` |
| `L1` | `studio/reference/`, `studio/assets/`, `studio/rig/`, `studio/worlds/`, `studio/look/`, `studio/fx/`, `studio/sound/` | `L0` + `studio/reference/` (read-only) + `studio/assets/` (for `rig`, `worlds`, `look`) |
| `L2` | `studio/story/`, `studio/layout/`, `studio/anim/`, `studio/render/`, `studio/review/` | `L0`, `L1`, peer lower helpers (`layout` → `assets`/`rig`/`worlds`; `anim` → `rig`; `render` → `layout`/`look`/`sound`; `review` → `render`/`core`) |
| `L3` | `studio/bridge/`, `studio/pipeline/`, `studio/notebook/` | `L0`, `L1`, `L2` (`notebook` calls `pipeline`, never the reverse) |

Zero circular imports, zero upward imports, and zero imports from CraftLab.

### 1.3 Restructuring disposition ledger (live codebase → `craftlab-studio`)

The existing implementation (`485` core `.py` modules, `18` Blender workers, `216` consolidated tests) is restructured via mechanical `git mv`, import rewrites, and targeted deletions — never rewritten from scratch.

#### Surviving packages (`git mv` + import rewrite)

| Current path | Target path | Action & exact adjustments |
|---|---|---|
| `studio_core/` (`12 .py` + `wire/protocol.lock`) | `studio/core/` | Move `actor_contract`, `extensions`, `io`, `model_client`, `obj_import`, `sealed`, `shot_style`, `static_data`, `types`; replace `wire/protocol.{py,lock}` (`v4`) with root `wire/` (`craftlab-wire/v6.3`); add `clock.py`, `xsheet.py`, `checks.py`, `schemas.py`, `runtime.py`, `broker.py`, `settings.py` |
| `studio_registry/` (`5 .py`) | `studio/toolbox/` | Move `action_ports`, `catalog`, `executors`; `params` becomes `studio/core/knobs.py` (`§9.3`); delete `DEFAULT_MAX_BYTES = 4096` truncation in `catalog.py`; add `cards.py`, `index_gen.py` |
| `director_engine/` (`17 .py`) | `studio/story/` + `studio/core/subject_graph.py` | Move `atelier`, `binding`, `breakdown`, `edl`, `narrative`, `requirements`, `screen_weight`, `screenplay`, `series_bible`, `review`, `render_evidence` → `studio/story/`; `subject_graph` → `studio/core/`; `semantic` → `studio/reference/`; **delete `creative/channel_b.py` and `creative/knowledge.py`** (facts migrated into Tool Cards & appendices) |
| `reference_engine/` (`13 .py`) | `studio/reference/` | Move `analyze`, `inspect_frames`, `intake`, `observations`, `perf_capture`, `ref_a`, `render`, `runtime`, `tracking`, `validate`, `wardrobe`; delete `common.py` shim at zero importers |
| `visual_asset_engine/` (`112`) + `fabrication_engine/` (`26`) | `studio/assets/` | Consolidate into `studio/assets/` + `studio/assets/fabrication/`; preserve `S0–S5`, sandbox, 15 recipe kinds, donor repair, UV/bake, 3-tier fabrication |
| `rigging_engine/` (`30 .py`) | `studio/rig/` | Move all 30 modules; normalize `facial.py` from `AU01`..`AU45` to wire `AU1`..`AU45` + 15-shape Tier-1 ARKit map *(note: `starter_profile.py` resides in `roblox_adapter/rigging/` and archives with `roblox_adapter/`)* |
| `world_engine/` (`23 .py`) | `studio/worlds/` | Move all 23 modules; preserve `W0–W6`, 6 placement grammars, navmesh, dressing, reconstruction |
| `look_engine/` (`7 .py`) | `studio/look/` | Move `color`, `delight`, `lighting`, `materials`, `shot_style`, `styles` (+ `compositor.py` from `vfx_engine/`) |
| `cinematic_engine/` (`6 .py`) | `studio/layout/` | Move `backend`, `camera`, `config`, `match`, `smoke` alongside scene compiler |
| `motion_engine/` (`13 .py`) | `studio/anim/` | Move all 13 modules; re-key `living_hold.py` from `episode_time_s` to `(actor_seed, scene_id, scene_time_s)` + per-medium `hold_motion_band`; add `bridge.py` |
| `physics_engine/` (`23`) + `vfx_engine/` (`5 .py`) | `studio/fx/` (+ `studio/look/compositor.py`) | Consolidate `physics_engine/*` + `vfx_engine/{builders,caches,recipe}.py` → `studio/fx/`; move `vfx_engine/compositor.py` → `studio/look/compositor.py`; delete `physics_engine/assets.py` shim at zero importers |
| `audio_tools/` (`12 .py`) | `studio/sound/` | Move `acoustics`, `construction_dialogue`, `cues`, `diarization`, `expression`, `make_voice`, `neural`, `performance`, `spatial`, `word_alignment` → `studio/sound/`; **delete** `linked_master.py` and two-pass `loudnorm` finisher in `master.py`; add `finisher.py` (`§7.2`) |
| `studio_pipeline/` (`10 .py`) + root runtime files | `studio/render/` + `studio/core/` + `studio/bridge/` | `blender_runtime.py` → `studio/core/runtime.py` (`L0`), `settings.py` → `studio/core/settings.py`; `backends`, `bundle_plan`, `bundle_runner` → `studio/render/`; `channel_a` → `studio/story/` (Door A); `cpu_probes`, `masters`, `probe` → `studio/bridge/`; **retire `releases.py` & `rsi.py`** (replaced by `release deliver`/`notebook`) |
| `production_engine/` (`38 .py` + `governance.lock`) | Split strictly (see table below) | Exact 1:1 file disposition below |
| `character_engine/` (`7 .py`) | `mediums/voxel_brick/` + delete rest | Move `faces.py`, `facial_animation.py`, `geometry.py` planar helpers → `mediums/voxel_brick/`; retire `portrait.py`, `portrait_collection.py`, `wearables.py` into `studio/assets/character_craft.py` or delete |
| `blender/*.py` (`18` workers) | `blender/*.py` (keep all 18) | Retain all 18 headless workers (`studio_{acting,asset_rung,base_fit,bundle,construction,donor_repair,face,foundation,interop,master,native,probe,rig,scene_render,scene,sim_bake,stylized}_worker.py` + `studio_authoring.py`); add per-frame evaluated `readback.json` + `execution.json` emission and internal `+240` pre-roll translation to `studio_scene_render_worker.py` and `studio_probe_worker.py` |
| `production_studio.py` | `studio.py` | Rename to `studio.py`, keeping the same 12 top-level verbs extended with pipeline & Door B subcommands (`§13`) |
| `vendor/rea-video/` (`86` files) | `vendor/rea-video/` | Keep intact |
| `tests/` (`216`), `tests_slices/` (`16`), `tests_characters/` (`2`) | `tests/` (+ `tests/bench/`) | Fold `tests_slices/` and `tests_characters/` into `tests/`; add `tests/bench/` (12 publishable X-sheets + `conformance_cup`) |

#### Exact file-by-file split ledger for `production_engine/` (`38 .py` + `1 .lock`)

| Live file(s) in `production_engine/` | Destination / Fate |
|---|---|
| `time_contracts.py` | `studio/core/clock.py` (fix floor → `ceil` per `§7.1`) |
| `runtime/resource_broker.py` | `studio/core/broker.py` (`L0` advisory lock & RAM/VRAM lease) |
| `runtime/native_scene_blender.py`, `runtime/prop_loader_blender.py`, `runtime/scene_compiler.py`, `runtime/progressive_previs.py` | `studio/layout/` (`scene_blender.py`, `prop_loader.py`, `compiler.py`, `previs.py`) |
| `runtime/chunk_ledger.py`, `runtime/heartbeat.py`, `runtime/job_state.py`, `runtime/sequence_runner.py`, `cache.py` | `studio/render/` (`chunks.py`, `heartbeat.py`, `job_state.py`, `sequence_runner.py`, `cache.py`) |
| `runtime/package_store.py` | `studio/pipeline/store.py` (single Drive write-through adapter, `§8.4`) |
| `verify/audit.py`, `verify/metrics.py`, `verify/refinement_loop.py`, `verify/smart_verify.py`, `verify/still_preflight.py`, `evidence.py` | `studio/review/` (`audit.py`, `metrics.py`, `router.py`, `tripwires.py`, `evidence.py`) + `studio/layout/still_preflight.py` |
| `asset_registry.py`, `world_library.py` | `studio/assets/registry.py`, `studio/worlds/library.py` (catalogs over `Studio/03_Library/`; `registry.py` ranks proven items, `§9.4`) |
| `editions.py`, `handoff_intake.py`, `inventory.py`, `kernel.py`, `kernel_graph.py`, `project_state.py`, `workflow.py`, `workspace.py` | **Delete** — replaced by `studio/pipeline/` (`pipeline.py`, `graph.py`, `tickets.py`, `events.py`), `studio/bridge/desk.py`, and `release ghost-test`/`scan-leaks` |
| `memory/{__init__,champions,ed25519,governance,ledger,trials,variety}.py`, `memory/governance.lock` | **Delete** — replaced by the Craft Notebook (`§9`) |

#### Additional permanent removals (`R1`–`R2`)

| Removed path / subsystem | Reason & clean replacement |
|---|---|
| `roblox_adapter/` (`173` files, incl. `rigging/starter_profile.py`) | Archived outside core; core keeps generic plugin loader hook in `studio/rig/armature.py` |
| `assets/avatars_classic/` (`1,775` files), `assets/private_starter/`, `assets/cache/` | Moved out of git to `$STUDIO_PRIVATE_ASSETS` or archived |
| `bounce/` (`30` files) | Move any remaining timing/editorial helper still imported into `studio/anim/` or `studio/story/`, then delete directory |
| `10` legacy root `.py` scripts (`make_video.py`, `cinematic.py`, `recreate_video.py`, `studio_tools.py`, `character_studio.py`, `motion_studio.py`, `physics_studio.py`, `visual_asset_studio.py`, `setup_check.py`, `setup_studio_drive.py`) + `tools/*`, `scripts/*` shims | Consolidated into the single 12-verb `studio.py` CLI (`setup_check` → `verify doctor`; Drive setup → `studio/pipeline/store.py`) |
| `dependency_lock.py` | Merged into `studio/core/settings.py` + `verify doctor` |
| `studio_pipeline/{releases,rsi}.py` | Replaced by `studio.py release deliver` and `studio.py release notebook` |
| `audio_tools/linked_master.py` + two-pass `loudnorm` finisher path in `audio_tools/master.py` | Replaced by dialogue-safe fixed-gain finisher `studio/sound/finisher.py` (`§7.2`) |
| `director_engine/creative/{channel_b,knowledge}.py` | Replaced by `studio/bridge/` (zero creator anchor clips in Door B) and Tool Cards/appendices |

### 1.4 Medium packs and the Conformance Scene

Domain generality is proven by rendering, never by slogans. Every medium pack under `mediums/<pack>/` contains a validated `pack.json` (`studio.medium-pack/v1`), shader/compositor node presets, and `NOTES.md` (loaded automatically into every specialist ticket for productions in that medium).

| Pack | Renderer | Cadence | Face Strategy | Squash/Stretch | Hold Band (`px/f`) | `ik_pop` (`m/s²`) | `lip_gap` (`mm`) | `gaze_err` (`°`) | `face_contrast` | `axis_tol` (`°`) | `head_tangent` | Exempt Tripwires |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `realistic` | `CYCLES` | `1s` | Anatomical (full ARKit + micro) | `0.00` | `[0.05, 1.20]` | `18.0` | `1.0` | `3.0` | `1.5:1` | `0` | `0.25` | None |
| `stylized_feature` | `BLENDER_EEVEE` / `CYCLES` | `1s` | Anatomical (Tier-1 15+ ARKit) | `0.12` | `[0.05, 1.50]` | `24.0` | `1.0` | `3.0` | `1.5:1` | `0` | `0.30` | None |
| `cel_2_5d` | `BLENDER_EEVEE` | `2s` (root `1s`) | Planar / hybrid + 6 visemes | `0.20` | `[0.02, 2.20]` | `32.0` | `1.5` | `4.0` | `1.4:1` | `5` | `0.40` | Specular roughness variance; micro-catchlight on wide |
| `clay_stopmotion` | `CYCLES` | `2s` (root `1s`) | Replacement / sculpted shapes | `0.10` | `[0.08, 2.50]` | `28.0` | `1.5` | `3.5` | `1.5:1` | `0` | `0.30` | Micro-surface fingerprint jitter |
| `paper_cut` | `BLENDER_EEVEE` | `2s` | Replacement / planar 2.5D | `0.00` | `[0.00, 1.80]` | `40.0` | `n/a` | `n/a` | `1.3:1` | `5` | `0.45` | 3D joint volume; DoF bokeh; lip-gap/gaze; `ERR_HOLD_FROZEN` living-hold floor (`true_freeze` still enforced) |
| `painterly` | `BLENDER_EEVEE` / `CYCLES` | `1s` or `2s` | Anatomical / brushed shapes | `0.15` | `[0.05, 2.00]` | `26.0` | `1.2` | `3.5` | `1.4:1` | `0` | `0.35` | Uniform specular variance |
| `voxel_brick` | `BLENDER_EEVEE` | `1s` or `2s` | Planar / brick-swapped + 5 visemes | `0.00` | `[0.00, 1.00]` | `35.0` | `n/a` | `5.0` | `1.4:1` | `5` | `0.40` | Organic joint volume; anatomical lid loop & lip-gap; `ERR_HOLD_FROZEN` living-hold floor (`true_freeze` still enforced) |
| `motion_graphics` | `BLENDER_EEVEE` | `1s` | None / schematic | `1.00` | `[0.00, 3.00]` | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | `n/a` | Cast/rig/foot-lock/catchlight/gaze/lip-gap; `ERR_HOLD_FROZEN` living-hold floor (`true_freeze` still enforced) |

**Conformance Scene (`studio.py verify conformance`):** One canonical X-sheet (`tests/bench/conformance_cup.xsheet.json`: a character lifts a cup, speaks a line, shifts gaze to lens, and a practical desk lamp flickers) must compile and render cleanly in **all 8 medium packs** with zero changes to core code. Any pack requiring a core `if medium == ...:` branch fails CI (`ERR_MEDIUM_CORE_LEAK`).

Learned defaults (`§9`) never live in `pack.json`: its thresholds are the ruler every change is measured with, and no change may move the ruler.

---

## 2. The Tool Atlas & Registry (`studio/toolbox/`)

Every operational tool and Blender worker in CraftLab Studio is declared by one **Tool Card** (`studio.tool-card/v1`). `pipeline.py` uses these cards to compute triggers, generate untruncated department tool indices, verify receipts, and fail CI on orphan code.

### 2.1 Complete studio tool catalog

*(Items marked `(S)` are Door A standalone only and are unregistered inside Door B job sandboxes.)*

| Department | Registered Tools & Capabilities |
|---|---|
| **Story & Direction `(S)`** | `story.atelier` (shot direction from brief, batched past 24 shots), `story.narrative` (causal beat graph, audience knowledge vs world state, setups/payoffs), `story.breakdown` (production breakdown, layered `StyleProfile`, Screen Weight `SW`), `story.screenplay`, `story.series_bible`, `story.binding`, `story.requirements`, `core.subject_graph` *(both doors: parts, sockets, symmetry)*, `story.edl` *(Door B: read-only cuts)* |
| **Reference & Observation** | `ref.intake` (full-res frames, VFR PTS, crop matrices, keyframes), `ref.observations` (vanishing-line calibration, diagnostic cameras), `ref.tracking`, `ref.perf_capture` (optional 2D tracks & pose hints), `ref.rea_video` (vendored shot/feature extractor), `ref.reconstruct`, `ref.semantic`, `ref.projection` (4-value masks, GrabCut/SAM 2, multi-view projection with provenance) |
| **Assets & Surfacing** | `assets.sculpt` (`S0–S5`), `assets.modelkit` (metaball, skin branch, tapered tube, shrinkwrap, bevel + weighted normals), `assets.donor_repair` (geodesic zones, Taubin, ARAP), `assets.topology_transfer` (BVH), `assets.uv_bake` (semantic seams, packing, UDIM, cage baking), `assets.sandbox` + `assets.recipe` (15 recipe kinds; sanctioned home for custom geometry scripts), `assets.publication` & `assets.interop` (GLB/FBX round-trip, licensed external intake), `assets.qc` (`check_geometry`, `verify_cuts`, `check_channels`), `assets.turnaround` (clay turntables, identity sheet), `assets.stylized` (voxels, instanced bricks, GP 2.5D, cel, clay), `assets.character_craft` (cornea/tear-line eyes, lid loops, oral cavity, curve/lock/card grooms, anatomy checks), `assets.fabrication` (3-tier props, assembly, contact behaviour, swept-clearance linkages, 2D CSG, rich text, prop photography, optional CAD), `assets.registry` (proven-asset ranking) |
| **Rig** | `rig.profiles` (7 archetypes), `rig.armature` (generic plugin hook), `rig.foundation`, `rig.weights` (bone heat, geodesic voxel, correctives, volume audit), `rig.anchors` (6-DOF sockets), `rig.bounds`, `rig.garment` (sewn-panel cloth + Alembic cache), `rig.facial` (`AU1`–`AU45` + ARKit controls, eye targets, visemes, blinks, saccades, vocal channels) |
| **Worlds & Sets** | `worlds.architecture` (metric multi-storey shell), `worlds.forms` (hard-surface UVs), `worlds.terrain` (erosion, rocks, foliage, weathering, decals, vistas, sky, mist), `worlds.kits` (world bible, kit sockets, zone residency, state deltas), `worlds.dressing` (6 placement grammars, ground snapping, collision, undo), `worlds.navmesh` (multi-storey walkability, routes, crowd paths), `worlds.reconstruct` (`place_pipeline`, photo/video place reconstruction) |
| **Layout & Camera** | `layout.scene_compiler`, `layout.scene_blender` (link Show Masters, compose scenes, swap proxy/final), `layout.previs` (EEVEE animatic), `layout.camera` & `layout.config` (physical cameras, arc-length splines, damped moves, 180° axis check, punch-in shift solver), `layout.still_preflight` (cut-boundary contact sheets) |
| **Animation** | `anim.timeline` (rational tracks, quaternion slerp, stepped cadence), `anim.shot_style` (contact-anchored holds), `anim.acting` (8-layer quaternion stack, prop handoff with release velocity, NLA bake), `anim.ik_contact` (2-bone, CCD/FABRIK, spline IK, terrain foot lock, gaits, root motion, retargeting), `anim.face_apply`, `anim.lipsync`, `anim.gaze`, `anim.holds`, `anim.bridge` (CraftLab wire performance compiler) |
| **Simulation & FX** | `fx.physics` (rigid, soft body, cloth, mesh contact, relations, rotating, secondary motion, Alembic/VDB caches, state delta, preview liquid), `fx.vfx_brief` (6 phases, 10 layers), `fx.vfx_builders` (volume, liquid, geometry nodes, optical, destruction, NPR, interactive light), `fx.vfx_cache` (hash-pinned `.vdb`/`.abc` caches) |
| **Light, Look & Comp** | `look.color` (`AgX`/OCIO, Kelvin, chart audit, colour script, CDL), `look.lighting` (rigs, world/HDRI, turntable, relight audit), `look.materials` (PBR, triplanar, 5 textile BSDFs, skin, hair, delighting), `look.styles` (cel, outlines, line art, temporal stability), `look.compositor` (EXR passes, bloom, light wrap, mist) |
| **Sound** | `sound.cues`, `sound.finisher` (`§7.2` fixed-gain dialogue-safe finisher), `sound.acoustics` (wet reflections to ambience), `sound.spatial`, `sound.diarization`, `sound.voice_design` *(Door A only before story lock: `make_voice`, `word_alignment`, `expression`)* |
| **Render & Delivery** | `core.runtime` (`run_managed()`), `core.broker`, `render.sealed_build`, `render.chunks`, `render.sequence_runner`, `render.assembly` (display-space post-`AgX` graphics comp + BT.709 mux), `render.cache` |
| **Review** | `review.metrics`, `review.tripwires`, `review.views` (11 `verify views`), `review.critic` (blind packet builder), `review.router` (8-domain cause router + bounded numeric solve), `review.regression` |
| **Craft Notebook** | `notebook.cases` (case harvest and mining), `notebook.coach` (coach packet), `notebook.prove` (replay, locks, variety, judge checks), `notebook.ledger` (adopt, revert, audit, yield report) |
| **Pipeline-Owned Core** | Layer compilers (`layout`, `anim`, `light`, `fx`, `sound` YAML → `.blend`), `bridge.readback` (evaluated depsgraph sampler), `bridge.execution` & `bridge.objections`, `pipeline.store` (single Drive adapter) |

### 2.2 Tool Card contract and CI enforcement

Each tool registers a `studio.tool-card/v1` record declaring `tool_id`, `department`, `doors` (`["A", "B"]` or `["A"]`), `summary` (≤ 120 chars), `trigger_expr` (deterministic predicate on X-sheet/scene metadata), `cost` (`light | heavy | gpu`), `lane`, `cli_command`, `worker` (if Blender), `emits_checks[]`, and `loop_back_dept`.

CI enforces four hard invariants on every commit:
1. **Complete coverage:** Every `studio.py` subcommand and every one of the 18 `blender/studio_*.py` workers maps to at least one registered Tool Card (`ERR_TOOL_UNREGISTERED`).
2. **Runnable smoke:** Every Tool Card’s `--help` / dry-run invocation executes cleanly.
3. **Zero orphans:** Static reachability scan lists any module under `studio/` unreachable from `studio.py` or a Tool Card; orphans must be either registered or deleted (`ERR_ORPHAN_MODULE`).
4. **Zero truncation:** A department’s one-line tool index rendered into tickets and `docs/system/TOOLS.md` is **never truncated**. If any department index exceeds `24` tools or `3,200` bytes, CI fails (`ERR_TOOL_INDEX_OVERFLOW`) so tools are grouped cleanly rather than silently hidden.

**Declarative `trigger_expr` grammar (`studio/toolbox/cards.py`, zero `eval()`):**
Parsed into a pure-Python AST restricted to literals (`bool`, `int`, `float`, `str`, list of `str`), comparisons (`==`, `!=`, `<`, `<=`, `>`, `>=`, `in`), boolean logic (`and`, `or`, `not`), and these exact X-sheet/scene metadata predicates:

- **Booleans:** `has_dialogue`, `has_close_face`, `has_gaze`, `has_gesture`, `has_hold`, `has_true_freeze`, `has_walk`, `has_prop_contact`, `has_cloth`, `has_hair`, `has_volumetrics`, `has_fluid`, `has_insert_plate`, `has_onscreen_text`, `has_sfx`, `has_music`, `is_stepped`, `is_camera_moving`.
- **Values:** `door` (`"A"|"B"`), `medium` (`str`), `shot_care` (`"A"|"B"|"C"`), `shot_size` (`wire/vocab/camera.yaml`), `speaker_count` (`int`), `line_count` (`int`), `max_prop_sw` (`float`).

*Example:* `has_close_face and (shot_care == "A" or line_count >= 3)`. Unknown identifiers or disallowed AST nodes fail CI (`ERR_SCHEMA`).

Learned clauses in `playbook/triggers.yaml` use this same grammar. They add to a card’s `trigger_expr` and never remove from it (`§9.2`).

---

## 3. Two Doors, One Spine

### 3.1 The X-Sheet (`studio.xsheet/v1`) and cell authority

Both doors compile into one frame-exact **X-sheet** (`studio.xsheet/v1`). The entire 3D spine reads nothing else. It holds the rational clock and format, medium pack, scenes (always starting on whole frames), shots, beats (with `hero` flag, intent, and audience before/after), cast and set bindings, and event rows (`line`, `action`, `hold`, `face`, `gaze`, `head`, `body`, `gesture`, `graphics`, `sound`, `fx`).

```text
sc1  set=desk_main  origin_frame=0  frames=[0, 53)
  sh001 [0,53)  MCU ines · eye level · normal lens · locked                LAB
    L1   ines "So that's a *no*."  f0–31, stress on "no" at f24            LAB
    fc1  ines AU4 0.55  onset f21  apex f24  release f32  off f37          LAB
    H1   living hold  f31–53                                               LAB
    --   eyes-first settle, cardigan follow-through                        STUDIO
    --   key from desk lamp, cool window fill                              STUDIO
```

**Cell-Owner Authority Table:**

| Cell Owner | Who may modify it | Enforcement mechanism |
|---|---|---|
| `LAB` | Nobody in CraftLab Studio | Compiled read-only; evaluated `readback.json` must match within contract tolerance or emit `studio.objection/v1` (`ERR_AUTHORITY_VIOLATION` if mutated) |
| `SHOWRUNNER` | Showrunner specialist or Owner (Door A) | Modification increments `xsheet_rev` and marks affected downstream nodes stale |
| `STUDIO` | Owning department specialist | Realized via department text layer; may never contradict any `LAB` or `SHOWRUNNER` cell |

Departments never mutate X-sheet rows. They author text layers that realize locked rows and may append `STUDIO` rows for secondary craft.

### 3.2 Door A: Standalone production (Showrunner & Story)

```text
brief ─► beats ─► script ─► voice (human VA or TTS + alignment)
      ─► proxy animatic ─► OWNER STORY LOCK ─► X-sheet (SHOWRUNNER cells) ─► 3D Spine
```

- **Showrunner** (`front_specialist`) owns intent, creative mode (`recreate | translate | adapt | original`), claim provenance tags (`observed | stated | inferred | authored`), beat structure (what the viewer knows, expects, and wants), and owner approvals.
- **Story** (`front_specialist`) drafts beats, script, and voice direction with playable action verbs, while **Layout** builds proxy boards for the animatic.
- **Two Owner Gates:** (1) **Story Lock** on the voiced proxy animatic (after Story Lock, Door A voice takes become immutable and follow the exact same untouched-take audio pipeline as Door B); (2) **Final Film Approval** after blind Critic dailies.

### 3.3 Door B: CraftLab Desk (`studio/bridge/desk.py`)

In Door B, the front door is deterministic Python code (`code_only`), never a story agent. On CPU — before spending a second of GPU time — the Desk:
1. Validates `COMPLETE.json`, per-file SHA-256 hashes, `wire/protocol.lock` (`ERR_PROTOCOL_DRIFT`), and schema conformance (`ERR_SCHEMA`).
2. Checks every `craftlab.intent-list/v1` row against local `studio.capability/v1`; resolves each intent’s fate (`exact | approximated | baked | unavailable`) and halts immediately with `ERR_MUST_UNAVAILABLE` if any `must` intent has no supported path or fallback.
3. Validates rational clock agreement (`ERR_CLOCK_MISMATCH`), verifies all Show Master digests in `bindings.json`, writes `desk.json` (`accepted | refused`), and compiles `studio.xsheet/v1` with `LAB` cell owners.

**Authority Boundary in Door B:**

- **Studio may decide:** exact focal length within requested `lens_feel`, framing composition within shot-size tolerance, lighting rigs and value hierarchy, materials and surface wear, secondary cloth/hair motion, simulation technique, FX realization, set dressing outside specified marks, viseme shapes, living-hold choreography within medium `hold_motion_band`, rig deformation internals, render sampling settings, subtle wet room reflection on dialogue routed strictly to the `ambience` bus (`§7.2`), and declared per-shot eyeline cheats `≤ 5°` (`§6.4`).
- **Studio may never change:** words, approved voice takes (zero fade, denoise, EQ, pan, or dry room), timing or durations, cut frames, shot-size class, gaze targets beyond a declared `5°` cheat, authored AU intensities or timings, gesture type or stroke apex frame, authored sound content, on-screen text strings, story structure, or inserting any blink inside an authored no-blink span (`§7.3`).
- **Objections (`studio.objection/v1`):** Whenever a `LAB`-owned cell is physically impossible (e.g., an eye target beyond anatomical limits while head rotation is locked, a gesture stroke unreachable even after max preparation compression, or peaky dialogue unable to hit `-14 LUFS` without clipping), Studio never bends the fact silently. It records a structured objection (`event`, `severity`, `reason`, `frames`, concrete `alternatives[]`, `measured`) and returns it to CraftLab so the owning Lab department can decide.

### 3.4 Job context and strict Door B isolation

A production enters through one door at birth and never changes doors mid-run (`ERR_DOOR_MISMATCH`).

| Property | Door A (Standalone) | Door B (CraftLab) |
|---|---|---|
| Reference sources | Owner’s licensed refs + `02_Technique_Ref_Library` | Package `refs/` + cleared `02_Technique_Ref_Library` only |
| Creator anchor clips | Optional (rights-cleared only) | Prohibited (do not exist in Door B) |
| Shared local caches | Visible | Invisible — isolated per-job sandbox |
| Registered tools | All tools (including `(S)`) | `(S)` tools unregistered; unreachable by any ticket |
| Voice takes | Immutable after Story Lock | Open read-only; SHA-256 re-verified after finish |
| Approval authority | Owner inside Studio (`Approved`) | CraftLab owner gates; Studio ends at `Delivered` |
| Reference graduation | Explicit owner action only | Disabled permanently |
| Finish recipe | Current champion, pinned at Story Lock | Pinned in `bindings.json` from Show Lock (`§9.6`) |
| Lessons & triggers | Current `playbook/` | Current `playbook/`; never alters a `LAB` fact |
| Library items | Staged into the job by digest | Staged into the job by digest |

Every Door B job executes inside an isolated job directory with private `HOME`, `TMPDIR`, `XDG_CACHE_HOME`, and `BLENDER_USER_CONFIG`, zero network access inside Blender (`allow_network=False`), and zero read permissions on other shows’ caches or local assets (`ERR_ISOLATION_BREACH`).

---

## 4. The Control Plane & Build Graph (`studio/pipeline/`)

`studio/pipeline/pipeline.py` answers four questions strictly from disk state — never from chat memory: **what exists**, **what is stale**, **what is next**, and **who it is waiting on**.

### 4.1 Build graph, edges, and scene-relative incremental reuse

| Node | Scope | Owner | Review Artifact |
|---|---|---|---|
| `story`, `voice`, `animatic` *(Door A only)* | Production | `Showrunner`, `Story` | Proxy animatic → Owner Story Lock |
| `xsheet` | Production | Code (`Desk` / compiler) | Schema, clock & authority checks |
| `cast/<actor>` | Actor | `Assets & Rig` | Turntable + Range-of-Motion reel *(Door B: verify pinned master)* |
| `set/<set_id>` | Set | `Worlds` | Camera frames + top-down plan *(Door B: verify pinned master)* |
| `layout/<scene>` | Scene | `Layout & Camera` | Playblast + top-down + cut pairs |
| `blocking/<scene>` | Scene | `Animator` | Pose sheet + silhouette (stepped golden poses) |
| `polish/<scene>` | Scene | `Animator` | Playblast + spacing chart + face strip + eyeline overlay |
| `fx/<scene>` | Scene | `FX & Sim` | Isolated FX pass + cache hash receipt |
| `light/<scene>` | Scene | `Lighting & Comp` | Contact sheet + greyscale value sheet |
| `sound` | Production | `Sound` | Audio ruler + loudness/sum/sync measurements + listen |
| `sealed_build` | Production | Code | All caches baked & hashed; tripwires clean |
| `previs` | Production | Code | Rendered from `sealed_build` → Tripwires + Critic + Owner/`go` |
| `render/<shot>` | Shot | Code + `Lighting & Comp` | Chunked EXR/PNG frame checks |
| `assemble/<shot>` | Shot | Code + `Lighting & Comp` | Display-space graphics comp + frame checks |
| `film` | Production | Code | Final mux + audio correlation + Critic → Owner / Lab delivery |
| `case` | Finding | Code (`notebook/`) | Frozen before/after layers and views |
| `notebook/<change>` | Studio | Code + `Coach` + `Critic` | Replay proof; never blocks a production node |

- **Graph pruning:** Door B episodes omit `story`/`voice`/`animatic` and reduce `cast`/`set` to master verification. `motion_graphics` omits `cast`. `purpose: "board"` runs `cast`/`set` (proxy), `layout`, and `blocking`, then emits grey previs and halts cleanly before `sealed_build`.
- **Hard vs. soft edges:** Every node hashes its exact input digests. **Hard edges** invalidate downstream nodes automatically (e.g., rig change → rebake `blocking`/`polish`/`fx`). **Soft edges** schedule a lightweight recheck without discarding work (e.g., polish tweak → `light` checks contact sheet without relighting). Shot cheat layers belong to `layout/<scene>` and invalidate only the specific shots declaring the cheat.
- **Scene-relative incremental reuse:** Every production is keyed by `(show, episode)` with monotonic revision IDs. All node input hashes, simulation seeds, render noise seeds, and living-hold phases are computed in **scene-relative frames** `[0, scene_len)` anchored to whole-frame scene starts (`§7.1`). If Scene 1 grows by 14 frames in a script revision, Scenes 2–5 hash identically and reuse their compiled layers, baked caches, and rendered chunks verbatim.
- **Learned values are hashed inputs; advice is not:** The recipe digest enters node hashes, so compiled values change only when a show’s recipe does. Lessons, triggers and Library offers apply to tickets opened after adoption and never reopen finished work.

### 4.2 Care levels (`A / B / C`) — compile first, craft where it shows

| Care Level | Assigned Shots | Execution Rule |
|---|---|---|
| **`A` (Hero)** | Opening, turn, payoff, ending, signature moves (`beat.hero == true` in Door B; Showrunner picks in Door A) | Full specialist tickets for `layout`, `blocking`, `polish`, `light` (and `fx` if triggered); full two-read cold Critic dailies |
| **`B` (Standard)** | Ordinary dialogue and physical business | Deterministic layer compiler realizes X-sheet rows first; specialist ticket opens **only** if a tripwire fires or Critic flags it (`light` always runs per scene) |
| **`C` (Utility)** | Transitions, cutaways, background holds | Deterministic compile + automated tripwires only |

Design target: a 90-second, three-scene episode consumes **tens** of specialist agent runs, never hundreds. Every production enforces explicit `max_agent_runs` and `max_gpu_minutes` ceilings; reaching either halts cleanly (`ERR_BUDGET_EXCEEDED`, exit code `4`) with spend summary and remaining graph.

Adopted defaults (`§9`) let more `B` and `C` shots pass with no ticket at all, which leaves more of the budget for `A` shots.

### 4.3 Tickets, triggers, work orders, and receipts

`pipeline.py` emits self-contained tickets (`studio.ticket/v1`) assembled strictly as a **3-part verbatim packet** (plus deterministic tool/view metadata):

1. **Directing files, verbatim from disk:** Department craft manual (`docs/craft/*.md` or `docs/front/*.md`), medium pack `NOTES.md`, and the `playbook/<dept>.md` lessons whose scope matches this ticket (selected by code, each quoted whole) — **never paraphrased or summarized**, so craft rules cannot drift.
2. **Source material, verbatim:** Exact X-sheet slice with cell owners (`LAB` | `SHOWRUNNER` | `STUDIO`), beat intent, audience before/after, and bindings — **never summarized**, keeping locked facts intact and firewall-clean.
3. **Commission memo (`commission_memo`, optional):** A short fresh brief (`goal`, `arc`, `tricky_moments`, `locked`, `open`, `passes_if`) attached for **Door A creative tickets** (`Showrunner`, `Story`) and **`A`-level hero beats** (`null` on routine `B`/`C` or purely mechanical tickets). It gives the specialist task-specific direction without ever altering Parts 1 or 2.

Alongside the 3-part packet, each ticket carries: ticket ID, attempt number, writable lane path (`lanes/<dept>/<scope>/`), **triggered tools** (computed deterministically by code from X-sheet predicates: cloth present, prop contact, close-up face, holds, volumetrics, stepped cadence), the **complete untruncated department tool index**, and the exact `verify views` that will be rendered upon submission, plus up to three **proven assets** from the Library (`§9.4`).

- **Work order (`studio.work-order/v1`):** The specialist returns: `used[]`, `skipped[]` (each triggered tool not used must state a concrete reason), `added[]` (any untriggered tool pulled from the index), `flags[]` (cross-department notes with exact frames), `checked[]` (visual assertions verified), and `least_sure` (the single point of lowest confidence — where the Critic inspects first), and `offers[]` (anything built here that another show could reuse).
- **Receipts (`studio.receipt/v1`):** Every registered tool writes an immutable JSON receipt (`tool_id`, `version`, `inputs_sha256`, `outputs_sha256`, `metrics`, `elapsed_s`).
  - An unreceipted file is ignored by the build graph; claiming one as a ticket or delivery output raises `ERR_UNRECEIPTED_OUTPUT` (`Stop`).
  - Custom geometry/rigging code is allowed strictly as a sandboxed `assets.recipe` (`§6.1`), which produces receipts and runs full geometry QC.
  - `.blend` files are compiled build products under `build/` — hand edits are overwritten on the next compile.

### 4.4 Deterministic tripwires (`studio/review/tripwires.py`)

Tripwires measure compiled outputs directly — never taking an agent’s word for it. Thresholds live in each `mediums/<pack>/pack.json` so every medium is judged by its own craft rules.

| Stage | Deterministic Checks | Exact Default Threshold / Rule | Error Code |
|---|---|---|---|
| `cast` | Default Principled material on visible mesh; primitive-only creature; non-manifold/zero-area faces; joint volume collapse; dead ARKit shape | `0` default mats; non-manifold `== 0`; `weights.py` volume ratio `∈ [0.72, 1.35]`; every published shape max vertex delta `> 0.1 mm` | `ERR_GEOMETRY_QC` / `ERR_RIG_DEFORM` |
| `set` | Floating or intersecting props; camera-visible backdrop holes; unwalkable scripted paths | Penetration `≤ 1.0 mm` (non-contact); floor gap `≤ 2.0 mm`; `0` background void pixels in camera frustum; navmesh path valid | `ERR_SET_INTEGRITY` |
| `layout` | Speaker unframed or occluded (unless off-screen); camera clipping geometry; wrong shot-size class; unintended 180° axis flip; hard background edge bisecting head | Speaker bbox `≥ 60%` in frame; near-clip clearance `> 5 cm`; shot size matches `wire/vocab/camera.yaml`; axis dot product `≥ 0` unless authored; head tangent edge score below pack limit | `ERR_FRAMING_FAULT` |
| `blocking` | Rest pose (`T`/`A`-pose) on screen; foot slide during planted span; hand–prop contact gap; mirrored arm twinning; CoM outside support polygon in hold | Zero rest-pose frames; planted foot drift `≤ 3.0 mm`; hand–prop gap `≤ 2.0 mm`; L/R limb symmetry `< 0.92` on same frame unless authored; CoM projection inside foot hull | `ERR_ANIM_CONTACT` / `ERR_ANIM_POSE` |
| `polish` | Living hold outside medium `hold_motion_band`; `true_freeze` pixel delta `> 0`; blink inside authored no-blink span; long blink-free stretch (`> 6.5 s`) without suppression; open lips on `M/B/P`; gesture stroke miss; applied AU ≠ asked; gaze aim error (excluding declared `≤ 5°` cheat); IK joint acceleration pop; gesturing hand lost inside torso silhouette; stepped root under moving camera | Per-medium `hold_motion_band`; freeze delta `== 0`; `0` forbidden blinks; lip gap `≤ 1.0 mm` on `M/B/P`; stroke `≤ ±1` frame; AU `≤ ±0.08`; gaze `≤ 3.0°`; acceleration spike `< pack.ik_pop_limit`; silhouette separation `> 0`; root on `1s` when cam moves | `ERR_HOLD_FROZEN` / `ERR_ANIM_TIMING` / `ERR_GAZE_MISS` |
| `fx` | Visible volume domain bounding box; `NaN`/`Inf` pixels; missing cache frame; live unbaked solver at seal | `0` `NaN`/`Inf`; `100%` cache frames present & hash-verified; `0` live modifiers at `sealed_build` | `ERR_FX_CACHE` |
| `light` | Face value lost against surround in dialogue; severe highlight clipping; weak text contrast; key direction flip within scene (`> 30°` undeclared); exposure/WB jump across cut (`> 0.5 stop` / `> 400 K` undeclared); missing eye catchlight on `A`-level close | Face–surround luminance delta `≥ 1.5:1` (`0.18` grey cal); clipped highlight area `< 2%`; text WCAG contrast `≥ 4.5:1`; catchlight area `> 0` on `A`-close | `ERR_LIGHT_CONTINUITY` |
| `render` | Missing, black, or unintended duplicate frame; wrong frame count; chunk seam discontinuity | Exact `timeline.frames`; mean luma `> 0.002` unless authored black; seam error `void_e ≤ 0.02` | `ERR_RENDER_INTEGRITY` |
| `sound` | Dialogue take altered; stems fail to sum; loudness/peak/lag out of range | `max(abs(dialogue/g - placed)) ≤ 1e-5`; `max(abs(master - Σ stems)) ≤ 2e-6`, `r ≥ 0.99`; `-14.0 ± 0.5 LUFS`, `≤ -1.0 dBTP`; mux lag `≤ 48` samples | `ERR_VOICE_ALTERED` / `ERR_STEM_RESIDUAL` / `ERR_LOUDNESS` / `ERR_AV_SYNC` |

A specialist may file a **signed tripwire waiver** with explicit justification (e.g., an intentional silhouette shot). Waived tripwires remain visible on the Critic’s packet and owner review card.

A waived finding never becomes a Notebook case. A tripwire waived in `3` productions files a request to the Owner, because the rule, not the shot, may be wrong.

### 4.5 Cause routing, loop-backs, two strikes, and event-log state

- **8-Domain Cause Router (`studio/review/router.py`):** Every finding carries `{frames, severity, suspect_domain}` drawn from the 8 studio domains (`assets`, `rig`, `worlds`, `layout`, `anim`, `fx`, `look`, `sound`). Routing reopens **only the causing department for only the affected frame span**, marking downstream nodes stale automatically (e.g., a clipboard clipping a desk found during `light` reopens `polish/sc1/oded` for `f380–430`, marks `fx/sc1` stale, flags `light/sc1` for recheck, and invalidates `render/sh007–008`).
- **Two-Strike Escalation Ladder:** Never iterate blindly. One ticket attempt (containing up to `3` internal inspect–edit–compile–verify rounds, `§5.3`) counts as **`1` strike** on `project submit`. Strike 1 attempts a local tweak; Strike 2 escalates method (`local tweak → region rework → foundation rebuild → alternative technique`). After two failed fixes on the same ticket, the pipeline freezes the ticket (`ERR_STRIKE_LIMIT`) and compiles `2–3` concrete owner options with visual frames (`studio.py project options <ticket>`).
- **Every closed finding becomes a case:** When a routed finding clears, the failing and passing layers, views, ticket predicates and verdict are frozen (`§9.1`). Nothing extra is asked of the specialist.
- **Append-Only Event Log & Multi-Machine Lease:** Project state is a disposable projection rebuilt deterministically from `events/<seq>_<sha12>.json` (`studio.project-event/v1`) plus tool receipts. Editing `state.json` directly has zero effect. At every ticket boundary, `events/`, `lanes/`, `receipts/`, `cases/` and `xsheet.json` sync to `Studio/07_Productions/<prod_id>/` via `store.py` (compiled `.blend` files are never synced). A lease file `lease.json` (`studio.epoch/v1`) carrying a monotonic integer `epoch` and `lease_ttl_s: 180` prevents two machines from writing to the same production simultaneously (`ERR_EPOCH_CONFLICT`).

### 4.6 Host-agnostic wiring and guard hooks

`pipeline.py` works on any coding-agent host or bare terminal. When hosted in an agent environment supporting per-role sub-agents and lifecycle hooks:
- Mirror each `agents/*.md` file into the host’s agent definition format with its exact tool allowlist (`§5.1`).
- **Session-start hook:** Execute `python3 studio.py project where --json` and inject the output into the Lead’s opening context.
- **Pre-write hook:** Hard-block direct agent writes to `build/`, `events/`, `receipts/`, `wire/`, `playbook/`, `tests/bench/`, `mediums/*/pack.json`, and published Drive staging directories (`ERR_PROTECTED_PATH`).

---

## 5. Sub-Agent Architecture (`agents/`)

### 5.1 Execution taxonomy, model floors, and permissions

Every role in CraftLab Studio has an explicit **execution type** that fixes its model tier, context lifetime, tool permissions, and writable paths:

| Role | Agent File | Execution Type | Door | Model & Modality Floor | Context Lifetime | Allowed Tools & Writable Paths |
|---|---|---|---|---|---|---|
| **Lead** | `agents/lead.md` | `dispatcher` | A & B | Fast/light reasoning model (text only) | Session | `studio.py project where\|next\|submit\|note\|options` + sub-agent dispatch ONLY; **zero** file-write or Blender tools |
| **Showrunner** | `agents/showrunner.md` | `front_specialist` | A | Strong vision reasoning model | Per-milestone | `studio.py plan`, `verify views`; writes `lanes/story/` + X-sheet proposals (`SHOWRUNNER` cells) |
| **Story** | `agents/story.md` | `front_specialist` | A | Strong reasoning model (+ audio optional) | Per-ticket | `studio.py plan`, `audio voice\|align`; writes `lanes/story/` before Story Lock only |
| **Assets & Rig** | `agents/assets_rig.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py asset`, `character`, `verify views`; writes assigned `lanes/assets/<actor>/`, `lanes/assets/props/<prop_id>/`, or `lanes/rig/<actor>/` only |
| **Worlds** | `agents/worlds.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py world`, `verify views`; writes assigned `lanes/worlds/<set>/` layers only |
| **Layout & Camera** | `agents/layout_camera.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py render previs\|still`, `verify views`; writes assigned `lanes/layout/<scene>/` layers only |
| **Animator** | `agents/animator.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py motion`, `render previs`, `verify views`; writes assigned `lanes/anim/<scene>/<actor>/` layers only |
| **FX & Sim** | `agents/fx_sim.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py physics`, `verify views`; writes assigned `lanes/fx/<scene>/` layers & briefs only |
| **Lighting & Comp** | `agents/lighting_comp.md` | `craft_specialist` | A & B | Strong vision model | Fresh per ticket | `studio.py render still`, `verify views`; writes assigned `lanes/look/<scene>/` layers only |
| **Sound** | `agents/sound.md` | `craft_specialist` | A & B | Strong vision + audio model *(fallback: audio ruler view)* | Fresh per ticket | `studio.py audio`, `verify views`; writes `lanes/sound/` layers only |
| **Critic** | `agents/critic.md` | `blind_judge` | A & B | Vision (+ audio) from a **different model family** than the builder | **Strictly fresh per review** (zero exceptions) | **`tools = None`** — reads blind review packet only, returns structured notes + `KEEP` lines; never edits |
| **Coach** | `agents/coach.md` | `blind_author` | A & B | Strong vision reasoning model | **Fresh per proposal** | **`tools = None`**; reads practice cases only and returns one lesson or one Owner request |
| **Desk & Pipeline Runner** | `studio/bridge/desk.py`, `studio/pipeline/pipeline.py` | `code_only` | A & B | Deterministic Python (zero LLM) | Stateless per call | Invokes `intake package\|probe`, `render seal\|chunks\|shot\|sequence\|batch\|assemble`, `audio finish`, and `release deliver` automatically — never an LLM specialist |

### 5.2 The Lead dispatcher card (`agents/lead.md`)

```text
YOU ARE THE LEAD (type: dispatcher). You move tickets. You do not craft.

 1. Run `python3 studio.py project where`. Act only on what it lists.
 2. Pull the next ticket via `python3 studio.py project next`. Never invent one.
 3. Dispatch the 3-part packet verbatim to the exact role named, in a fresh context:
    manuals and X-sheet slice are ALWAYS verbatim from disk — never paraphrase or
    summarize them. For Door A creative tickets (`Showrunner`, `Story`) and `A`-level
    hero beats, fill only the ticket's `commission_memo` slot (`goal`, `arc`,
    `tricky_moments`, `locked`, `open`, `passes_if`). If a ticket looks defective,
    log `python3 studio.py project note <ticket_id> "<issue>"`.
 4. Zero craft. Never open Blender, write a layer, run a recipe, or patch a frame.
    Every defect is solved by opening or routing a ticket.
 5. When the specialist returns, run `python3 studio.py project submit <ticket_id>`.
    Deterministic receipts and tripwires decide pass/fail — never argue with a tripwire.
 6. Send all review tickets exclusively to the Critic (different model family, fresh context).
 7. When `where` reports WAITING_ON_OWNER, present the review page/cards and stop.
    Never approve on the owner's behalf or hide a waived flag.
 8. After two failed fixes on one ticket, stop iterating: run
    `python3 studio.py project options <ticket_id>` and present the options.
 9. Whenever memory disagrees with pipeline state, pipeline state is truth.
10. End every session with the exact output of `python3 studio.py project where`.
11. Notebook tickets arrive from `project next` once production tickets are clear:
    dispatch them like any other. Never edit `playbook/` yourself.
```

### 5.3 Inside one specialist ticket: bounded loop & text layers

Every `craft_specialist` runs a bounded **`≤ 3`-round** inspect–edit–compile–verify loop:

```text
read ticket ─► inspect current verify views ─► draft 5-line plan
  ─► edit assigned text layer ─► compile ─► run stage tripwires ─► inspect updated views
  ─► (max 3 rounds) ─► return work_order + flags + least_sure
```

**Shared specialist preamble (`agents/_specialist.md`):**

```text
You own ONE lane for ONE ticket (type: craft_specialist).
Read the full 3-part packet end-to-end: directing manual (verbatim), X-sheet slice
and source facts (verbatim), and commission_memo (when present).
Your output is a structured text layer (or sandboxed asset recipe). Compilers build .blend files;
you never hand-edit a .blend or write outside your assigned lane.
Look before and after: inspect the rendered verify views as a viewer, not as a debugger.
LAB and SHOWRUNNER rows are immovable facts. Realize them faithfully.
If a locked fact is physically impossible, file a structured objection with frame range and
alternatives — never bend or ignore it silently.
Answer every triggered tool in your work order: used, or skipped with a concrete reason.
Use a proven asset on your ticket when it fits; offer back what another show could reuse.
Add no motion, prop, light, or sound that the beat does not motivate.
Return: work_order, cross-department flags, and the ONE thing you are least sure of.
```

**Canonical text layer formats for all 5 compiled departments (`studio.layer/v1`):**

```yaml
# lanes/anim/sc1/ines/polish.yaml
schema: "studio.layer/v1"
layer: "anim/sc1/ines"
pass: "polish"
xsheet_rev: 3
body_poses:                          # golden poses on story moments only
  - {f: 0,  pose: "sorting_lean"}
  - {f: 21, pose: "decided_upright"}
breakdowns:
  - {f: 9, between: [0, 21], favour: 0.7, arc: {hand_R: "up_3cm"}}
realise:                             # how locked X-sheet rows execute
  gs1: {clip: "square_folder_v2", prep_scale: 0.8}
offsets: {spine: 0, neck: 1, hand_R: 2, fingers_R: 3}   # frames
holds:
  H1: {breath: 0.6, weight: "settle_left_hip"}
cheats:
  - {shot: "sh001", prop: "folder", move_cm: [0, 3, 0], why: "clears chin silhouette"}
---
# lanes/layout/sc1/layout.yaml
schema: "studio.layer/v1"
layer: "layout/sc1"
pass: "layout"
xsheet_rev: 3
stage_marks: {ines: {mark: "desk_front", pos_m: [0.0, -0.8, 0.0], yaw_deg: 10}}
cameras:
  - {shot: "sh001", lens_mm: 50, f_stop: 2.8, pos_m: [0.35, -2.4, 1.48], aim: "ines.eyes",
     shift: [0.0, 0.0], move: "locked", handheld_hz: 0.0}
punch_ins:
  - {edit_id: "ed1", shot: "sh001", f: 26, scale: 1.22, centre: [0.52, 0.38], mode: "recenter"}
cheats:
  - {shot: "sh001", actor: "ines", eyeline_deg: 3.5, why: "keeps both eyes readable"}
---
# lanes/look/sc1/look.yaml
schema: "studio.layer/v1"
layer: "look/sc1"
pass: "light"
xsheet_rev: 3
color_script: {key_ratio: "4:1", wb_k: 4300, exposure_ev: 0.0, view_transform: "AgX"}
lights:
  - {id: "key_lamp", kind: "AREA", source_prop: "desk_lamp", power_w: 85.0, kelvin: 3200,
     pos_m: [-0.9, -1.2, 1.7], aim: "ines.face", catchlight: true}
materials: {ines_cardigan: "wool_knit", desk_top: "leather_worn"}
comp: {bloom: 0.08, mist: 0.0, grain: 0.06}
cheats:
  - {shot: "sh001", light: "key_lamp", exposure_ev: 0.25, angle_deg: 12, why: "lifts eye catchlight"}
---
# lanes/fx/sc1/fx.yaml
schema: "studio.layer/v1"
layer: "fx/sc1"
pass: "fx"
xsheet_rev: 3
effects:
  - {id: "fx_dust_01", brief_ref: "lanes/fx/sc1/brief_dust.json", technique: "geometry_nodes",
     frames: [0, 53], preroll_frames: 240, cache_path: "caches/sc1/fx_dust_01.abc", cache_sha256: "<64-hex>"}
secondary_sim:
  - {actor: "ines", garment: "cardigan", mode: "keyed_follow_through", cache_sha256: null}
---
# lanes/sound/sound.yaml
schema: "studio.layer/v1"
layer: "sound"
pass: "finish"
xsheet_rev: 3
dialogue_room: {wet_bus: "ambience", ir_preset: "small_office_0.28s", send_db: -22.0}   # dry stem untouched
cues:
  - {id: "sd2", bus: "sfx", wav: "assets/folder_slap.wav", anchor_sample: 67200,
     sync_sample: 2400, pitch_st: 0.0, gain_db: -4.0, pan: -0.1, lpf_hz: null}
music_drops:
  - {id: "sd1", bus: "music", fade_ms: 8, t_samples: [62400, 62784]}
target: {lufs: -14.0, ceiling_dbtp: -1.5, limiter_buses: ["music", "sfx", "ambience"]}
```

*Playblast hardware policy:* Local playblasts use Workbench or EEVEE when an EGL/GPU context exists; headless CPU hosts automatically render compact low-sample Cycles proxy frames (`studio.py verify doctor` reports active mode). Cloud GPU sessions are reserved strictly for `previs` and final `render`.

### 5.4 Specialist role cards

| Role | Owns | Core Discipline | Hard Prohibition |
|---|---|---|---|
| **Showrunner** *(Door A)* | Intent, story rows, Story Lock | Classifies mode (`recreate/translate/adapt/original`); tags claims (`observed/stated/inferred/authored`); directs by viewer feeling | Never lights a shot, picks a rig method, or edits a department layer |
| **Story** *(Door A)* | Beats, script, voice direction pre-lock | Ensures every beat changes state; directs voice with playable verbs; locks takes with animatic | Never alters a locked line without creating a new X-sheet revision |
| **Assets & Rig** | Cast & prop masters, deformation | Silhouette at distance first; proportions before surface; Range-of-Motion reel before animation; face & hands treated as hero | Never alters an approved design to simplify rigging; never ships a dead control |
| **Worlds** | Set masters, dressing, lighting motivation | Builds strictly to production cameras; places marks, walk paths, and prop anchors before dressing; honors metric scale anchors | Never dresses a background so busy it competes with faces |
| **Layout & Camera** | Staging, cameras, cut continuity | Top-down plan before placing any camera; chooses lens from `lens_feel`, then moves camera for shot size; checks 180° axis & eyelines | Never moves a `LAB` cut frame or changes a `LAB` shot-size class |
| **Animator** | Body, face, eyes, mouth, gesture realization, holds | Stepped blocking → pose review → breakdowns & arcs → spline/stepped → polish; eyes lead; thought precedes speech | Never fills a stillness/hold with busy motion; never alters a `LAB` AU/stroke |
| **FX & Sim** *(triggered only)* | Cloth, hair, physics, VFX, residue | Picks cheapest technique that reads; continuous scene-time run-up pre-roll; bakes once with cache hashes | Never leaves a live solver for render; never obscures a face during dialogue |
| **Lighting & Comp** | Lights, look, colour script, EXR comp | Greyscale value hierarchy before colour; single key logic per scene; eye catchlights on `A`-closes | Never rescues broken staging with light (routes back to `Layout`) |
| **Sound** | Door A: design + finish; Door B: placement + room + finish | Transient hits locked to contact frames; continuous room across scene cuts; `§7.2` fixed-gain finisher | Never touches an approved take (no fade, denoise, EQ, pan, or dry room) |

### 5.5 The Blind Critic (`agents/critic.md`)

```text
YOU ARE THE CRITIC (type: blind_judge, tools=None). You did not build this and have no build history.

READ 1 — COLD: Inspect the rendered views and audio with ZERO brief or X-sheet.
  Record: who wants what; where your eye went first; what changed; what confused you.
READ 2 — INTENT: Open the beat intent and `least_sure` pointer. Compare Read 1 against intent.
  Every gap is a candidate note.

Emit AT MOST 5 NOTES per scene, worst first:
  severity (blocker | fix | polish) · frames · suspect_domain · sees · costs · try
Emit explicit KEEP lines for moments that work.
Zero numeric scores. Zero praise for effort. You never edit any file.
```

- **Severity contract:** `blocker` breaks beat legibility (must resolve); `fix` is visibly distracting (resolve within budget); `polish` is optional if budget remains.
- **Binding `KEEP` lines:** Any fix that regresses a `KEEP` moment is automatically rejected.
- **Both-orders blind A/B:** Every proposed fix is judged against the prior render twice — `(A=old, B=new)` and `(A=new, B=old)`. If the winner flips with order, it is scored a tie and the prior version remains.
- **The judge is judged:** Proof runs hide two pairs with a planted defect; a miss voids the run (`§9.5`).
- **Locked-fact protection:** A Critic note targeting a `LAB`-owned cell never triggers a local edit; it converts to a `studio.objection/v1` entry for CraftLab.
- **Single rebuttal:** A specialist may rebut a Critic note once with visual frames; Owner or Showrunner resolves — the Lead never adjudicates.

### 5.6 Deterministic specifications for all 11 `verify views` (`studio/review/views.py`)

| # | View ID | Rendering & Composition Spec | What It Exposes |
|---|---|---|---|
| 1 | `pose_sheet` | `3×3` or `4×2` grid of golden-pose frames (`512 px` tall/tile) with skeletal spine line-of-action overlay | Weak poses, broken line of action, limb twinning |
| 2 | `silhouette` | Same golden poses rendered pure black actor (`#000000`) over flat white (`#FFFFFF`) background | Gestures lost against torso silhouette, unclear hand reads |
| 3 | `spacing_chart` | Projected 2D screen-space trajectories of `head`, `hand_L`, `hand_R`, `hips`, `foot_L`, `foot_R` with `1` colour-coded dot per frame over faint keyframe backdrop | Broken arcs, mechanical even spacing, sudden pops |
| 4 | `filmstrip` | `1`-frame or `2`-frame horizontal strip (`±6` frames around a cue, cut, or blink) with frame numbers and audio stress ticks | Timing around turns, blink placement, snap transitions |
| 5 | `speed_plot` | Matplotlib/PIL PNG chart plotting bone velocity (`m/s`) and acceleration (`m/s²`) vs frame with dashed IK-pop threshold line | IK snaps, knee/elbow pops, dead holds |
| 6 | `face_strip` | Tight face crops (`≥ 256×256 px` per tile) sampled at onset/apex/release of every `face` event + active AU bars | Dead eyes, whole-face moving simultaneously, missing AU read |
| 7 | `eyeline_overlay` | Camera frame with projected 3D gaze rays from both pupils to target point + printed aim error (`deg`) and declared cheat angle | Missed eyelines, cross-eyed convergence errors |
| 8 | `cut_pairs` | Side-by-side pairs `(last frame of shot N, first frame of shot N+1)` with 180° axis badge, subject screen-X delta, and exposure/WB delta | Axis jumps, eyeline flips, jarring exposure/colour cuts |
| 9 | `value_sheet` | Rec.709 luminance (`0.2126 R + 0.7152 G + 0.0722 B`) contact sheet of scene keyframes with face-to-surround contrast ratio callouts | Faces vanishing into background values |
| 10 | `top_down_plan` | Orthographic overhead set map (`1 px = 2 cm`) drawing walls, marks, walk navmesh paths, actor facing cones, and numbered camera frustums + 180° line | Crowded staging, crossing the line, blocked walk paths |
| 11 | `audio_ruler` | Unified frame-grid timeline PNG stacking waveform, word/phoneme boxes, SFX onset markers, music drops, contact frames, and `a[n]` gain-reduction curve | Off-contact hits, late cuts, pumping gain reduction |

### 5.7 Failure recovery matrix

| Fault | Automated Pipeline Response |
|---|---|
| Specialist dies or times out mid-ticket | Lease expires (`180 s` default); ticket automatically returns to `ready` |
| Blender crash or OOM | Job artifacts quarantined; `§7.5` 5-step OOM ladder executes; flagged on status |
| Specialist writes rogue script outside recipe sandbox | Zero receipt produced → invisible to build graph (`ERR_UNRECEIPTED_OUTPUT`) |
| Needed tool skipped and defect surfaces later | Cause router reopens ticket; the miss is recorded on the case and, across `3` productions, mined into a trigger clause (`§9.2`) |
| Adopted change brings new findings | `release notebook --revert <change_id>` reverts its commit; the change returns to the ledger as `rejected` |
| Two failed fixes on one ticket | Escalation freezes ticket (`ERR_STRIKE_LIMIT`); presents `2–3` visual options via `project options` |
| Run or GPU budget reached | Clean halt (`ERR_BUDGET_EXCEEDED`, exit `4`) with exact spend and resume command |

---

## 6. Department Craft Rules, Math & Tolerances

### 6.1 Layer-0 foundation: atomic IO, 3-layer `bpy` sandbox & resource broker

- **Atomic IO (`studio/core/io.py`):** All JSON, YAML, and binary outputs write to a same-directory `.tmp.<pid>.<nonce>` file, `fsync`, and `os.replace()` atomically. JSON enforces UTF-8, `allow_nan=False`, duplicate-key rejection, `additionalProperties: false`, and canonical SHA-256 (`sort_keys=True, separators=(",", ":"), ensure_ascii=False`).
- **3-Layer `bpy` Recipe Sandbox (`studio/assets/sandbox.py`):** Custom asset/rig recipes execute strictly inside a three-layer sandbox:
  1. **AST static gate:** Rejects any `import` outside an explicit whitelist (`bpy`, `bmesh`, `mathutils`, `math`), blocks `eval`, `exec`, `compile`, `open`, `__import__`, `getattr`/`setattr` on dunder attributes, and file/network/subprocess modules (`ERR_SANDBOX_VIOLATION`).
  2. **Restricted runtime namespace:** Runs with stripped `__builtins__` and read-only parameter dict.
  3. **Process & filesystem isolation:** Runs inside `run_managed()` with `--factory-startup --disable-autoexec`, `PYTHONNOUSERSITE=1`, cgroup memory cap, `0.5 s` poll, and `os.killpg()` cleanup.
- **Publication whitelist (`studio/assets/publication.py`):** Published masters strip all `bpy.data.texts` scripts, drivers referencing Python expressions outside `math`, external unpacked file paths, and non-whitelisted metadata before SHA-256 hashing.
- **Resource Broker (`studio/core/broker.py`):** Serializes GPU/heavy Blender jobs via advisory file locks + RAM/VRAM admission leases so parallel specialist thinking never OOMs a single-GPU host.

### 6.2 Assets & rigging (`studio/assets/`, `studio/rig/`)

- **Sculpting & Construction (`S0–S5`):** `S0` silhouette blockout → `S1` primary massing & metric bounds → `S2` secondary anatomical/mechanical forms → `S3` retopology & clean quad edge flow around deformation joints → `S4` semantic UV seams, UDIM packing & cage baking → `S5` look-dev & publication.
- **3-Tier Prop Budget (Screen Weight `SW`):** Every prop receives a tier from its peak screen-height fraction `SW = bbox_h / frame_h`:
  - `hero` (`SW ≥ 0.20` or hand-contact prop): full articulated topology, beveled edges with weighted normals, `4K` maps, contact sockets.
  - `secondary` (`0.05 ≤ SW < 0.20`): clean mid-poly, `2K` maps, accurate collision hull.
  - `background` (`SW < 0.05`): lightweight proxy/instanced mesh, `1K` atlas.
- **7-Point Shape & Geometry QC (`studio/assets/qc.py`):** (1) Manifold watertightness on solid volumes; (2) zero degenerate/zero-area faces (`area > 1e-8 m²`); (3) consistent outward normals; (4) unit-scale clean transforms (`scale == (1,1,1)`); (5) zero overlapping UV islands (`overlap < 0.1%`); (6) zero default untextured surfaces on visible meshes; (7) bounding-box metric sanity (`±1 cm` against character/prop spec).
- **Character Anatomy & Groom (`character_craft.py`):** `verify_face_anatomy()` verifies concentric eye/mouth edge loops, dual-layer cornea + sclera + tear-line meniscus, non-intersecting oral cavity/teeth behind closed lips, and closed lid seal. Curve/lock/card hair grooms anchor within `≤ 2.0 mm` of scalp surface with zero floating root clumps.
- **7 Rig Archetypes & Weight Volume Audit (`studio/rig/`):** Supports `biped`, `quadruped`, `avian`, `serpentine`, `multi_limb`, `mechanical`, and `prop_articulated`. Before any animation starts, the rig passes a **Range-of-Motion (RoM) reel** (arm raise & cross-reach, elbow/knee `140°` flex, wrist/spine twist, full jaw open, hard blink, `M/B/P` lip seal). `weights.py` verifies normalized vertex weights (`Σ w == 1.0 ± 1e-4`, `≤ 4` influences/vert) and joint volume preservation under `140°` bend: `V_bent / V_rest ∈ [0.72, 1.35]` (`ERR_RIG_DEFORM`).
- **Hands & Masters:** Every humanoid rig exposes per-finger curl, spread, thumb opposition, and 5 named pose macros (`relaxed`, `point`, `grip`, `flat`, `fist`). Published Show Masters are script-free, packed, metric-verified (`±1 cm`), and immutable by SHA-256.

### 6.3 Worlds & sets (`studio/worlds/`)

- **`W0–W6` World Pipeline:** `W0` metric spatial brief → `W1` architectural shell (doors `≈ 2.0 m`, counter `0.9 m`) → `W2` marks, walk paths & multi-storey navmesh → `W3` camera-visible hero set pieces → `W4` procedural & curated dressing → `W5` motivated practical light fixtures → `W6` camera-frustum visibility & leak audit.
- **6 `W4` Placement Grammars (`dressing.py`):** `surface_scatter` (Poisson-disc with ground snap), `wall_mount` (normal-aligned height bands), `shelf_stack` (gravity-settled bounding boxes), `corner_cluster` (functional prop groups with wear radii), `edge_trim` (linear along wall/curb splines), and `suspended` (ceiling/beam anchor rays). Every placed prop passes collision (`≤ 1 mm`) and floor-gap (`≤ 2 mm`) checks with deterministic undo.

### 6.4 Staging, camera & continuity (`studio/layout/`)

- **Order:** Top-down staging plan → camera per shot → cut-pair continuity check → playblast.
- **Lens vs. Distance:** Select focal length strictly from `lens_feel` (full-frame 36 mm sensor starting ranges: `wide 18–28 mm`, `normal 35–65 mm`, `tele 85–135 mm`), then position the camera along the sightline to achieve the shot size defined in `wire/vocab/camera.yaml`. Never zoom to fix framing.
- **Continuity Grammar:** Dialogue singles match lens and shot-size class unless an authored row changes them. Maintain the `180°` axis line; separate consecutive angles on the same subject by `≥ 30°`; protect head silhouettes from background tangents and hot bright spots. Handheld motion uses seeded low-frequency Perlin/simplex drift (`0.15–0.8 Hz`), never uncorrelated per-frame jitter.
- **Exact In-Camera Punch-In Equations (`layout/camera.py`):** Punch-ins execute optically in camera — never by cropping/scaling pixels — so resolution, grain, and line weights stay crisp. Given CraftLab’s `edit.punch_in.centre = (c_x, c_y)` in `[0, 1]` top-left normalized coordinates (`+x` right, `+y` down), convert to signed offset from frame center (right and up positive): `d = (c_x - 0.5, 0.5 - c_y)`. For a **re-centering punch-in** of scale `s > 1` (placing target `d` at the new frame center):

$$f' = f \cdot s, \qquad \text{shift}' = s \cdot (\text{shift} + d), \qquad N' = N \cdot s$$

*(If a fixed-point zoom pinning `d` at screen position `d` is explicitly requested, use $\text{shift}' = s \cdot \text{shift} + (s - 1)\cdot d$.)* Convert to Blender’s sensor-fit shift units (normalized by `L = max(W, H)`): `shift_x_b = shift_x * (W / L)`, `shift_y_b = shift_y * (H / L)`. Scaling the f-stop `N' = N · s` keeps circle-of-confusion depth of field identical to an optical crop. Verified against `wire/vectors/camera_punch_in.json` and the marker probe (`§7.6`).
- **Continuous Scene Time & Declared Shot Cheats:** Every scene runs on one continuous timeline. Per-shot cheats are allowed only when explicitly declared in `lanes/layout/<scene>/cheats.yaml` or `lanes/anim/...`, strictly bounded: eyeline cheat `≤ 5°`, lighting angle `≤ 30°` / exposure `≤ ±0.5 stop`, **never** on a physical contact or held prop, and **never** visible to physics/cloth simulations.

### 6.5 Animation (`studio/anim/`)

- **Four-Pass Discipline:** (1) **Blocking** (stepped golden poses on story moments only → pose & silhouette review); (2) **Breakdowns** (leading parts, drag, arcs); (3) **Spline or Stepped** (spacing ease-in/out; stepped packs pose on `2s` while keeping **root translation on `1s`** whenever the camera or background moves to prevent strobing/sliding, zero motion blur on held drawings, smear frames on fast arcs); (4) **Polish** (joint offsets `1–3` frames down the chain, face, eyes, mouth, contacts, holds).
- **IK & Contact Bounds (`ik_contact.py`):** 2-bone, CCD/FABRIK, and spline IK enforce terrain foot lock (planted foot drift `≤ 3.0 mm`), committed hand-prop contacts (grip closes before object accelerates; clearance `≤ 2.0 mm`; prop exhibits follow-through settle on set-down), hips leading locomotion, and center-of-mass projection over support feet during holds.
- **Performance Discipline:** One clear line of action and natural asymmetry per golden pose; one focal action at a time; anticipate deliberate moves (never startles); eyes lead (often with a blink) → head → torso; thought reads in the face before the reply begins; listeners stay alive; animate one facial region at a time rather than moving the entire face uniformly.

### 6.6 FX & simulation (`studio/fx/`)

- **Brief (`studio.vfx-brief/v1`):** Structures every effect across 6 temporal phases (`anticipation`, `initiation`, `peak`, `sustain`, `decay`, `residue`) and up to 10 composable layers (`core`, `secondary`, `embers/debris`, `smoke/mist`, `distortion`, `interactive_light`, `contact_decal`, `silhouette_rim`, `shadow`, `audio_cue`).
- **Technique Discipline:** Choose the cheapest method that reads cleanly in silhouette (on stylized packs, keyed follow-through beats heavy cloth sim). No effect may obscure a speaking face during a line.
- **Hash-Pinned Caches (`studio.vfx-cache/v1`):** All cloth, hair, rigid-body, fluid, and OpenVDB simulations run in continuous scene time with pre-roll (`§7.5`), bake once to `.abc` or `.vdb`, and record exact SHA-256 cache digests. Zero live solvers may remain active inside `sealed_build` (`ERR_FX_CACHE`).

### 6.7 Lighting, look & comp (`studio/look/`, `studio/render/assembly.py`)

- **Colour Management (`color.py`):** Scene-linear Rec.709 working space with Blender `AgX` view transform calibrated to `0.18` middle grey on an automated colour chart (`verify preflight`).
- **5 Textile BSDF Presets (`materials.py`):** Physically grounded sheen/anisotropy/roughness presets for `cotton_matte`, `wool_knit`, `denim_twill`, `silk_satin`, and `leather_worn` — preventing uniform plastic look; every hero asset exhibits roughness variation and grounded contact shadows.
- **Value Hierarchy & Key Logic (`lighting.py`):** Dialogue shots place highest local contrast on the active speaker’s face (verified first on greyscale `value_sheet`). Motivated practical key lights follow starting key-to-fill ratios: `2:1` light comedy, `4:1` drama, `8:1` tension. Single consistent key direction, exposure, and white balance per scene (declared per-shot cheats `≤ 30°` / `≤ ±0.5 stop`). Visible eyes carry a catchlight on `A`-level closes unless dead eyes are explicitly authored.
- **Display-Space Graphics Assembly (`studio/render/assembly.py`):** Captions, title cards, and 2D insert plates composite strictly onto display-referred frames *after* `AgX` tone mapping (minimum cap height `≥ 2.5%` of frame height for reliable OCR). Scene-linear `AgX` never touches authored graphic hex colors, and text-only revisions re-run `assemble` without re-rendering a single 3D frame.

### 6.8 Deterministic review metrics (`studio/review/metrics.py`)

Every automated quality check computes exact, reproducible quantities:
- **Mask IoU:** $\text{IoU}(M_a, M_b) = |M_a \cap M_b| / |M_a \cup M_b|$ (with `1.0` when both empty).
- **Boundary F1:** Precision/recall of 1-px morphological boundary dilation within tolerance radius `r = max(2, round(0.005 · diag))`.
- **Landmark NME:** Mean Euclidean landmark error normalized by inter-ocular distance $d_{\text{IOD}}$ (or bbox diagonal when eyes absent).
- **Surface Chamfer:** Symmetric mean nearest-vertex distance (in mm) between compared meshes on aligned bounds.
- **SSIM:** Standard luminance window (`11×11` Gaussian, `K₁ = 0.01`, `K₂ = 0.03`).
- **Contact Clearance:** Signed minimum mesh-to-mesh distance (mm) along contact pair sockets (`|d| ≤ 2.0 mm`).
- **Hold Motion (`px/f`):** Median optical-flow magnitude (Farnebäck dense flow) inside actor bbox across consecutive hold frames, checked against the medium pack’s `hold_motion_band` (`0.0` exact pixel diff for `true_freeze`).
- **Look & Motion Features:** Per-scene median luma, RMS contrast, mean chroma, warm–cool balance, mean screen speed and hold share, used by the variety floor (`§9.5`).

---

## 7. Precision Bridges: Clock, Audio, Performance, Readback & Render

### 7.1 Unified rational clock (`studio/core/clock.py`)

Studio and CraftLab execute the exact same integer-rational clock over `sr = 48,000 Hz` and rational `fps = Fraction(num, den)`:

```python
from fractions import Fraction
import math

SR = 48_000

def episode_clock(raw_samples: int, fps_num: int, fps_den: int) -> tuple[int, int]:
    fps = Fraction(fps_num, fps_den)
    frames = math.ceil(Fraction(raw_samples, SR) * fps)
    samples = math.ceil(Fraction(frames, fps) * SR)
    return frames, samples

def frame_start_sample(frame: int, fps_num: int, fps_den: int) -> int:
    return math.floor(Fraction(frame * SR * fps_den, fps_num))

def frame_at(sample: int, fps_num: int, fps_den: int) -> int:
    return round(Fraction(sample, SR) * Fraction(fps_num, fps_den))  # IEEE half-to-even
```

**Shared Golden Vectors (`wire/vectors/clock.json`, verified in both repos):**

| Call | Input | Expected Output |
|---|---|---|
| `episode_clock` | `raw=3263260, fps=24000/1001` | `(1630, 3263260)` |
| `episode_clock` | `raw=8009, fps=30000/1001` | `(6, 9610)` |
| `frame_start_sample` | `frame=1, fps=30000/1001` | `1601` |
| `frame_at` | `sample=1001, fps=24000/1001` | `0` *(0.5 rounds to even)* |
| `frame_at` | `sample=3003, fps=24000/1001` | `2` *(1.5 rounds to even)* |
| `frame_at` | `sample=132000, fps=24000/1001` | `66` |

- All frames on `craftlab-wire/v6.3` are **canonical 0-based half-open `[start, end)`** episode frames. Blender’s internal `+240` pre-roll offset (`§7.5`) never crosses the wire.
- Every scene begins on an exact whole frame (`origin_sample = frame_start_sample(scene_start_frame)`), ensuring scene-relative frame boundaries remain invariant when earlier scenes change length.

### 7.2 Dialogue-safe audio finisher (`studio/sound/finisher.py`)

Both doors share one deterministic Python/SciPy audio finisher — replacing two-pass `loudnorm` and all-bus linked gain limiters — so **approved dialogue takes stay mathematically unaltered** while stems sum sample-exactly to `master.wav`.

Let `d` be the stereo dialogue bus (placed read-only takes, identical L/R, zero fade/EQ/pan/room), and let `o = music + sfx + ambience` be the sum of all non-dialogue buses (with declared cue EQ, pan, occlusion LPF, and wet-only dialogue room reverb already applied onto `ambience`):

$$\text{master}[n] = g \cdot d[n] + g \cdot a[n] \cdot o[n]$$

$$\text{stems} = \bigl\{\, g\cdot d,\;\; g\cdot a\cdot \text{music},\;\; g\cdot a\cdot \text{sfx},\;\; g\cdot a\cdot \text{ambience} \,\bigr\}$$

where `g > 0` is a single episode-wide scalar and $a[n] \in [0, 1]$ is a smooth look-ahead gain envelope acting **strictly on non-dialogue buses**.

1. **Exact closed-form per-sample bound `r[n]`:** Upsample `d` and `o` by `4×` (polyphase FIR, zero-phase). For ceiling $C = 10^{-1.5/20}$ (`-1.5 dBTP`), compute `max_d = float(np.max(np.abs(d_4x)))` and set the hard dialogue ceiling scalar $g_{\max} = 16.0$ if `max_d < 1e-12` (silent/wordless episode), else $g_{\max} = C / \text{max\_d}$ (so $B = C / g \ge \max(|d_{4\times}|)$ holds for every candidate $g \le g_{\max}$, guaranteeing a feasible $a \in [0, 1]$ because $a = 0$ leaves only dialogue). For each channel $c \in \{L, R\}$ and oversampled index $k$:

$$r_c[k] = \begin{cases} 1, & \text{if } |d_c[k] + o_c[k]| \le B \;\text{ or }\; |o_c[k]| < 10^{-12} \\ \max\!\left(0,\; \dfrac{B - \operatorname{sgn}(o_c[k])\, d_c[k]}{|o_c[k]|}\right), & \text{otherwise} \end{cases}$$

   Take $r[n] = \min_{c \in \{L,R\},\; j \in [0..3]} r_c[4n + j]$.
2. **Guaranteed-safe two-line SciPy smoothing:** Smooth `r[n]` with an odd-length centered running minimum (`W = 3841` samples ≈ `80 ms` at `48 kHz`), followed by a centered running mean of width `M ≤ W`:

```python
from scipy.ndimage import minimum_filter1d, uniform_filter1d

m = minimum_filter1d(r, size=3841, mode="nearest")
a = uniform_filter1d(m, size=3841, mode="nearest")
```

   *Proof of exact ceiling safety:* Every sample `m[j]` averaged into `a[n]` satisfies $|j - n| \le (W-1)/2$, so index `n` lies inside the minimum window centered at `j`, giving $m[j] \le r[n]$ for every term in the average, hence $a[n] \le r[n]$ identically everywhere — zero C code, zero overshoots.
3. **30-step BS.1770-4 bisection for `g`:** When `max_d >= 1e-12`, first measure dialogue-only loudness at `g_max` (`o = 0`); if it still falls short of `-14.0 LUFS`, Studio never compresses dialogue — it emits a `blocker` entry in `objections.json` naming the exact peak timestamps. Otherwise (including silent/wordless episodes) bisect `g` over `[1e-3, min(16.0, g_max)]` (30 iterations, tolerance `±0.05 LU`) measuring integrated loudness *after* applying `a[n]` to hit `-14.0 LUFS`.
4. **Telemetry & safety checks:**
   - Flag any span where $-20\log_{10}(a[n]) > 8.0\text{ dB}$ with timestamps and loudest non-dialogue stem.
   - Re-measure `4×` true peak after applying base-rate `a[n]`; if any inter-sample modulation exceeds `-1.0 dBTP`, apply a uniform scalar micro-trim (`g ← g · 10^(-0.1/20)`) and assert delivered `master.wav` true peak `≤ -1.0 dBTP`, stem sum residual `max(abs(master - Σ stems)) ≤ 2e-6` (`r ≥ 0.99`), and `max(abs(dialogue_stem / g - placed_takes)) ≤ 1e-5` (exempting declared bleep mute spans, whose tone sits on `sfx`).
   - Record exact `audio_gain_g = g` in `receipt.json`.
5. **Post-pitch SFX transient alignment:** For any pitched SFX cue (`pitch_st` semitones, rate ratio $\rho = 2^{\text{pitch\_st}/12}$), compute post-pitch transient sample $\text{sync}' = \operatorname{round}(\text{sync\_sample} / \rho)$ and place at $\text{start} = \text{anchor\_sample} - \text{sync}'$. All cue filters run zero-phase (`sosfiltfilt`). If $\text{start} < 0$, head-trim the leading tail — never slide the transient off its contact frame.
6. **Export & BT.709 mux correlation:** Export `float32` stems and `24-bit` `master.wav` at exact `timeline.samples`. Mux `film.mp4` with explicit BT.709 colour primaries/transfer/matrix tags, then decode the muxed audio stream and cross-correlate against `master.wav`: assert lag `≤ 48` samples (`ERR_AV_SYNC`).

### 7.3 Performance bridge (`studio/anim/bridge.py`)

Maps CraftLab’s `wire/vocab/` performance tracks cleanly onto Studio’s 8-layer quaternion animation stack (`L1` base pose, `L2` body/blocking, `L3` head/gaze, `L4` IK contacts, `L5` gesture clips, `L6` face/visemes, `L7` speech prosody drive, `L8` living-hold life):

| CraftLab Track | Target Studio Layers | Overrides |
|---|---|---|
| Authored `face`, `gaze`, `head`, `body` | `L1–L3`, `L6`, `L7` | Speech drive, life |
| Authored `gesture` | `L5` (+ `L4` contacts) | Speech drive, life |
| Speech-driven (`prosody`, `speech.json`) | `L6`, `L7` | Life |
| Living-hold life (breath, blink, settle, saccades) | `L3`, `L6`, `L7`, `L8` | Nothing |

**Conflict arbitration rules:**
- `M/B/P` lip closure belongs to the viseme track; an authored smile/frown still shapes mouth corners.
- An authored brow or head event suppresses speech-driven brow/head motion across its span plus `±3` blend frames.
- Life blinks are masked out across every authored no-blink / blink-suppression span (`0` forbidden blinks allowed).
- A `true_freeze` hold mutes all 8 layers, locks sim/noise seeds, and renders once when camera and lights are also static.

**Face vocabulary (`wire/vocab/action_units.yaml`):** Canonical names are `AU1`..`AU45` (never zero-padded `AU04`). The **Tier-1 Core** requires `15` ARKit shapes (left/right counted once): `jawOpen`, `mouthClose`, `mouthFunnel`, `mouthPucker`, `mouthSmile`, `mouthFrown`, `mouthPress`, `mouthStretch`, `browInnerUp`, `browDown`, `browOuterUp`, `eyeBlink`, `eyeWide`, `eyeSquint`, `cheekSquint`. Higher-tier rigs expose additional shapes; non-core AUs compose via declared fallbacks (`AU14 → mouthPress`, `AU18 → mouthPucker`, `AU9 → browDown + eyeSquint`). `AU10` reports `approximated` when no dedicated upper-lip-raiser exists.

**Curves (`t_10_90_ms`):** Studio derives total transition duration $T$ from each ease function’s analytic `10%–90%` interval share $\alpha_{\text{ease}}$: $T = t_{10\_90} / \alpha_{\text{ease}}$. For cubic smoothstep ($\alpha \approx 0.61$), a `95 ms` request compiles to `156 ms` (`≈ 3.7` frames at `24000/1001`). Any curve shorter than `3` frames snaps with a single in-between.

**Gaze, Mouth, Speech Drive & Laban Effort:**
- **Gaze:** Eyes arrive on target in `1–2` frames; head follows after `shift_lag_ms.head` with slight overshoot; torso follows after `shift_lag_ms.torso`; eyes hold convergence throughout. Shifts `> 30°` trigger a natural blink unless suppressed. Listeners micro-saccade between speaker’s eyes and mouth. Unreachable eye limits turn the head; if head is locked, emit `studio.objection/v1`.
- **Mouth:** ARPAbet phones from `speech.json` map to `12` visemes (`3–6` for drawn/voxel packs), leading audio by `1` frame; `M/B/P` hold closed `≥ 1` full frame (`2` when room permits); phones `< 1.5` frames drop except closures and `F/V`; jaw aperture scales with syllable RMS; stretched vowels hold.
- **Speech drive:** `1–4°` head dip on stressed syllables + subtle brow lift on `H*` accents scaled by per-character gain (`0` for deadpan).
- **Laban Effort (shapes *how*, never *when*):** `time +1` shortens Studio’s own transitions up to `35%`, `-1` lengthens; `weight +1` adds anticipation & settle, `-1` strips both; `space +1` straightens paths, `-1` widens arcs; `flow +1` adds joint offset/overshoot, `-1` clamps overshoot `≤ 3%`.
- **Kendon Gestures:** Stroke apex is pinned to its exact frame; preparation stretches `[0.6×, 1.6×]`; pre-stroke hold absorbs slack; post-stroke hold bridges to next gesture or turn end; retraction flows directly into the next preparation (never robotic return-to-rest). If unreachable: start earlier (never intruding on a `true_freeze`), then scale amplitude down, else emit `studio.objection/v1`.
- **Living Holds:** Breath (chest `≤ 1.5%`, `3.6–4.8 s` cycle), blinks (`2.2–5.5 s`, masked by suppressions), weight settles (`≤ 2 cm` with IK-pinned feet/props), micro-saccades — **phase-seeded strictly by `(actor_seed, scene_id, scene_time_s)`** so scene reuse survives revisions. Evaluated motion must fall inside the show’s pinned `hold_motion_band`.
- **Tier-1 MVP Floor:** Every feature outside Tier-1 has a declared fallback in `wire/vocab/`. At CPU intake, the Desk resolves every intent to `exact | approximated | baked | unavailable` and only refuses a package on an unresolvable `must` (`ERR_MUST_UNAVAILABLE`).

### 7.4 Evaluated readback, evidence routes & `execution.json`

Previs and final render workers sample `studio.readback/v1` directly from Blender’s evaluated depsgraph per canonical frame (`0..frames-1`): `scene_id`, `active_shot`, evaluated `camera` (`lens_mm`, `pos`, `rot`, `f_stop`), per-actor `head_rot`, `eye_target`, `lid_open [L, R]`, applied `aus` (`AU1`..`AU45`), `effort`, `gesture_phase`, `feet_grounded`, `in_frame`, `bbox_norm`, `occluding_prop`, and visible `graphics[]`.

- **Per-rig evidence routing (`bindings.json`):** Decided once at Show Audition. When CraftLab’s M2 pixel detectors recover the audition rig’s known AUs/gaze accurately, `evidence_routes[actor] = "pixels_and_readback"`; for stylized/non-human rigs where generic CV cannot read the face, `evidence_routes[actor] = "readback_primary"` (pixels advisory).
- **`studio.execution/v1` (`execution.json`):** Travels alongside `readback.json`, listing every `intent_id` with its actual execution status (`exact | approximated | dropped`), frame span, evidence tag, and fallback detail — preventing CraftLab dailies from mistaking a declared Studio approximation for an acting or writing miss. Recurring `approximated` and any `dropped` entry also become Notebook cases (`§9.1`).

### 7.5 Pre-roll, sealed builds, chunked GPU render & Blender 5.x

- **Internal Pre-Roll (`K = 240`):** Inside `.blend` files only, `blender_frame = canonical_frame + 240`. Pre-roll is an active run-up easing from rest and extrapolating Shot 1’s initial motion backward so cloth, hair, and dynamics arrive at canonical frame `0` already settled in motion.
- **Sealed Build (`studio/render/sealed_build.py`):** Compiles all lanes, bakes all physics/VFX caches with SHA-256 hashes, verifies zero live solvers, records exact `studio_commit` and `render_engine`, and seals an immutable build manifest. **Previs renders strictly from `sealed_build`**, and `craftlab.control/v1` (`action: "go"`) pins `previs_sha256` so final rendering executes the exact approved build.
- **Blender 5.x Engine Verification:** Workers select the render engine by setting it and reading `scene.render.engine` back (`BLENDER_EEVEE` on Blender 5.x, or `CYCLES`), never trusting hardcoded legacy names; `receipt.json` records the verified engine string.
- **Chunked GPU Execution (`studio/render/chunks.py`):** Partitions shot frames into fault-tolerant chunks of size:

$$\text{chunk\_size} = \operatorname{clamp}\!\left(\left\lfloor \frac{600}{t_{\text{frame}}} \right\rfloor,\; 1,\; 240\right)$$

  targeting ~10 minutes per chunk. Each chunk archives into `chunks/<chunk_id>.tar` (avoiding Drive small-file rate limits and filename collisions), checks cross-chunk seam continuity (`void_e ≤ 0.02`), and updates `heartbeat.json` every `30 s` (`heartbeat_stale_s = 150 s`). On `redo` or partial failure, any modified lane re-seals into a new `sealed_build` digest under `<run+1>`, and unchanged chunks whose input digests match are adopted via server-side Drive copy without re-rendering.
- **5-Step OOM Recovery Ladder:** On Blender OOM or GPU crash (exit `4`), `sequence_runner.py` quarantines the failed chunk and retries cleanly through: (1) reduce tile/cache memory & free unused datablocks; (2) split chunk size by `2×`; (3) enable persistent-data flush between frames; (4) drop secondary non-hero volumetric step density (`1.25×` step); (5) fall back to CPU tiled render for the single offending frame. Exhausting step 5 halts cleanly with `ERR_RENDER_OOM` and quarantine diagnostics.

### 7.6 Four wire package purposes and evidence-sized probes

| Purpose | Incoming Payload | Studio Output |
|---|---|---|
| `probe` | Mannequin & targeted feature test signals | `capability.json` (`studio.capability/v1`) with per-feature `impl_sha256` + evidence-sized probe clips |
| `audition` | `design/` (`cast_briefs`, `set_briefs`, `look_profile`, `test_lines`) + audition Score | Packed script-free `.blend` masters (`04_Show_Masters/`), audition reel (AUs at 3 intensities, gaze lag, walk/sit, gestures, 15 s interrupted two-shot), look frames, `readback.json` |
| `board` | Candidate scene rows + proxy bindings (no Show Lock required) | Grey Workbench/EEVEE previs MP4 for CraftLab Owner ② table read (halts before `sealed_build`) |
| `episode` | Full compiled episode (`structure.json`, `bindings.json`, `speech.json`, `intent_list.json`, stems, tracks, `refs/`) | `previs` (from `sealed_build`) → `go`/`stop`/`redo` → chunked final `film.mp4`, `master.wav`, `stems/`, `readback.json`, `execution.json`, `objections.json`, `receipt.json` |

**Evidence-Sized Probes (`studio/bridge/probe.py`):** Each capability feature declares its own `impl_sha256` and `probe_size` (`120f_256px | 240f_720p | 2s_wav`) so only features whose implementation digest changed re-probe, and every probe is large enough for CraftLab’s M2 detectors to measure: timing/cuts `160×90` (`120f_256px`), faces `≥ 256 px` tall (`120f_256px`), gaze `≥ 64 px` inter-ocular (`240f_720p`), optical punch-in marker & OCR text `1080p` (`240f_720p`), audio sync/finisher (`2s_wav`).

---

## 8. Shared Wire Contract (`craftlab-wire/v6.3`) & End-to-End Drive Bridge

### 8.1 Identical `wire/` tree

Both `Craftlab` and `craftlab-studio` vendor an identical `wire/` directory (zero Python cross-imports):
- `wire/protocol.lock` (`W1`): `protocol_version: "craftlab-wire/v6.3"` + SHA-256 of all 12 crossing schemas, 5 vocabularies, and 6 golden vector files. Intake rejects any package whose lock disagrees (`ERR_PROTOCOL_DRIFT`).
- `wire/schemas/`: JSON Schemas for all 12 crossing payloads (`W2`–`W13` in `§12`). Breaking schema changes always advance to `/v2`.
- `wire/vocab/`: `action_units.yaml`, `effort.yaml`, `gesture.yaml`, `camera.yaml`, `prosody.yaml`.
- `wire/vectors/`: `clock.json`, `anchor_to_frame.json`, `camera_punch_in.json`, `intent_match.json`, `audio_finish.json`, `readback_sample.json`. Both repositories run unit tests verifying bit-exact agreement on every vector.
- `wire/fixtures/`: Minimal verified `probe`, `audition`, `board`, and 2-scene `episode` packages enabling completely independent CI testing of Door B.
- **Auxiliary payload validation:** `timeline.json` validates against `craftlab.studio-package/v1.timeline`; `desk.json` validates against `studio.desk/v1`; `performance/<who>.json`, `camera.json`, `edit.json`, `graphics.json`, and `sound.json` follow the canonical frame-indexed track shapes shared with CraftLab’s Score (`edit.punch_in.centre` in `[0, 1]` top-left normalized coordinates).

### 8.2 End-to-end Lab ↔ Studio round trip

- **Once per show:** `probe` (only when a feature `impl_sha256` changes) → `audition` → Owner approves in CraftLab → Show Lock pins Show Masters, `finish_recipe`, `hold_motion_band`, and `evidence_routes`.
- **Per episode:**

```text
OWNER          CRAFTLAB                  GOOGLE DRIVE                   CRAFTLAB STUDIO
pick pitch ─►  write, voice, cut
               table read ─────────────► Studio/01_Inbox/<board> ─────► grey previs (board)
approve ─────► compile ────────────────► Studio/01_Inbox/<pkg> ───────► Desk CPU check (desk.json)
                                                                        tickets + blind Critic dailies
                                                                        SEALED BUILD
               previs checks ◄────────── Studio/05_Renders/<pkg>/<r>/ ─ previs (from sealed build)
               go | stop | redo ───────► Studio/01_Inbox/_control/<pkg> chunked GPU render
               dailies + learning ◄───── Studio/05_Renders/<pkg>/<r>/ ─ assemble + deliver (final)
final cut ◄─── review page
publish ─────► audience drop & drills    Studio/01_Inbox/_control/<pkg> ingested_<r>.json / released.json
```

### 8.3 Canonical Drive ownership table (1 writer per folder)

Exact shared layout across both systems:

| Drive Folder | Only Writer | Readers | Purpose |
|---|---|---|---|
| `Lab/01_Creator_Intake/` | Owner | CraftLab | Raw source videos (Studio never reads) |
| `Lab/07_Private_State/` | CraftLab | CraftLab | Wave-packed Vault blobs & journal events |
| `Lab/08_Audience_Drop/` | Owner | CraftLab | Audience exports (deleted immediately after ingest) |
| `Lab/09_Views/` | CraftLab | Owner | Exported review pages & reports |
| `Studio/01_Inbox/<pkg>/` | CraftLab | Studio | Immutable handoff packages (`COMPLETE.json` last) |
| `Studio/01_Inbox/_control/<pkg>/` | CraftLab | Studio | `go_<run>.json` / `stop_<run>.json` / `redo_<run>.json` / `ingested_<run>.json` / `released.json` |
| `Studio/02_Technique_Ref_Library/` | Owner | Studio, CraftLab | Cleared non-creator technique references |
| `Studio/03_Library/` | Studio | Studio | Proven rigs, clips, hand poses, light rigs, materials & VFX setups with their track records |
| `Studio/04_Show_Masters/<show>/<sha256>.blend` | Studio | Studio, CraftLab | Immutable script-free Show Masters |
| `Studio/05_Renders/<pkg>/` | Studio | CraftLab, Owner | `desk.json` (package-level) + `<run>/` (`heartbeat.json`, `previs/`, `chunks/<chunk_id>.tar`, `final/`) |
| `Studio/05_Renders/_capability/<cap_sha>/` | Studio | CraftLab | Per-feature capability probe artifacts |
| `Studio/07_Productions/<prod_id>/` | Studio | Studio | Synced event logs, text layers, receipts, cases & `lease.json` |

### 8.4 File-existence state machine & single store adapter (`studio/pipeline/store.py`)

No mutable status database exists to drift. Package state is determined solely by which immutable marker files exist (every file written once, except `heartbeat.json`):

| State | Writer | Marker File |
|---|---|---|
| `SENT` | CraftLab | `Studio/01_Inbox/<pkg>/COMPLETE.json` |
| `ACCEPTED` / `REFUSED` | Studio | `Studio/05_Renders/<pkg>/desk.json` |
| `WORKING` | Studio | `Studio/05_Renders/<pkg>/<run>/heartbeat.json` (`30 s` updates; `heartbeat_stale_s = 150 s`) |
| `PREVIS` | Studio | `Studio/05_Renders/<pkg>/<run>/previs/COMPLETE.json` |
| `GO` / `STOP` / `REDO` | CraftLab | `Studio/01_Inbox/_control/<pkg>/{go,stop,redo}_<run>.json` |
| `DELIVERED` | Studio | `Studio/05_Renders/<pkg>/<run>/final/COMPLETE.json` |
| `INGESTED` | CraftLab | `Studio/01_Inbox/_control/<pkg>/ingested_<run>.json` |
| `RELEASED` | CraftLab | `Studio/01_Inbox/_control/<pkg>/released.json` |

**Drive hygiene enforced inside `studio/pipeline/store.py`:**
- All Studio reads/writes pass through `store.py`, which hard-blocks any path outside `Studio/` (`ERR_DRIVE_SCOPE`).
- Two Drive files sharing a filename in one folder is an immediate conflict (`ERR_DRIVE_CONFLICT`) — never pick "newest".
- `COMPLETE.json` is always uploaded last after verifying per-file MD5 against Drive metadata (`ERR_HASH_MISMATCH`). If `COMPLETE.json` exists while listed files are missing/short, wait as in-flight (`ERR_PACKAGE_INCOMPLETE`); wrong bytes at full size halts as corrupt (`ERR_HASH_MISMATCH`); unlisted files fail (`ERR_EXTRA_FILE`).

### 8.5 Return bundle, targeted redo & cold-machine resume

- **Return bundle (`Studio/05_Renders/<pkg>/<run>/final/`):** `film.mp4`, `master.wav`, `stems/{dialogue,music,sfx,ambience}.wav`, `readback.json`, `execution.json`, `objections.json`, `receipt.json`, `timing.json` *(informational telemetry)*, `COMPLETE.json`; an audition run also lists `recipe.json` (`W13`, `studio.finish-recipe/v1`), the finish recipe the Show Lock pins (`§9.6`). CraftLab’s `craftlab resume [--watch]` pulls this bundle automatically into the Vault as `origin="house"`, runs technical/readback/pixel/readability dailies, routes findings, and writes `ingested_<run>.json`.
- **Redo without waste:** A `redo_<run>.json` names exact `frames[]` and `findings[]`. Studio reopens only the causing department for those frames, re-seals into a new `sealed_build` digest under `<run+1>`, adopts every unchanged `chunks/<chunk_id>.tar` from the prior run by server-side copy after digest verification, and re-renders only affected shots. Text-only revisions skip rendering completely and re-run `assemble`.
- **Cold-machine resume weeks later:** On any fresh VM or chat, clone the repo, set `STUDIO_DRIVE_ROOT` and `STUDIO_PRIVATE_ASSETS`, and run:

```bash
git clone <craftlab-studio-repo>
export STUDIO_DRIVE_ROOT="<drive-root-id>" STUDIO_PRIVATE_ASSETS="$HOME/.local/share/craftlab-studio/private"
python3 studio.py verify doctor --json
python3 studio.py project where --json
```

`studio.py project where` pulls `Studio/07_Productions/<prod_id>/`, verifies `lease.json` epoch, replays the event log + receipts, checks Drive markers, and prints the exact next ticket or owner gate.

---

## 9. The Craft Notebook (Studio-RSI)

CraftLab learns *what to say and how a creator behaves*. CraftLab Studio learns *how to execute 3D craft so it lands*. Its raw material is its own corrections: each time a first compile was not good enough, someone changed something and the shot passed. That pair is labelled evidence, already paid for. The Notebook keeps it in the cheapest form that holds it, proves it on work that did not teach it, and applies it from the next compile on.

```text
 ticket fails ─► fix ─► passes ─► case (frozen by code)
                                    │
      a value          a missed tool         a judgment          a reusable thing
         ▼                  ▼                    ▼                      ▼
      DEFAULT            TRIGGER               LESSON                LIBRARY
   mined by code       mined by code       drafted by Coach      ranked by its record
         └──────────────────┼────────────────────┘                      │
              replay on scenes that did not teach it                    │
          hard locks · tripwires · variety floor · blind Critic         │
                            ▼                                           ▼
           one git commit in playbook/  ─►  every later compile and ticket
                            ▼
           yield report · rent test · sealed audit · revert
```

A default costs nothing per episode, a trigger costs a tool run, a lesson costs context on every ticket. Each correction therefore sinks as low as it will go: what code can do is never left as advice.

### 9.1 Signals and cases (`studio/notebook/cases.py`)

| Signal | Source | Use |
|---|---|---|
| A tripwire fails, then passes | events + receipts | Case |
| A Critic `blocker` or `fix` resolved by a winning A/B | `review/critic.py` | Case |
| An Owner note, or the option picked at a strike freeze | `project note/options/decide` | Case, ranked first |
| A CraftLab finding that `readback.json` shows Studio missed or hid; a `dropped` or recurring `approximated` intent | `bridge/` | Case |
| A tool skipped or untriggered, then a finding it covers | work order | Trigger evidence |
| A shot delivered clean | events | Vote for its values; credit to its Library items |

An objection is never a signal: it reports a locked fact, which belongs to CraftLab. A case freezes the X-sheet slice, ticket predicates, failing and passing layers, views, finding and recipe digest under `Studio/07_Productions/<prod_id>/cases/`. Cases hold show content, so they never enter git, and each replays in its own isolated job with only its door’s tools.

```python
BUG_CODES = frozenset({
    "ERR_ANIM_CONTACT", "ERR_AV_SYNC", "ERR_FX_CACHE", "ERR_LOUDNESS", "ERR_RENDER_INTEGRITY",
    "ERR_RENDER_OOM", "ERR_SCHEMA", "ERR_STEM_RESIDUAL", "ERR_VOICE_ALTERED",
})

def signal_kind(code: str | None, intent_status: str | None = None) -> str:
    return "bug" if code in BUG_CODES or intent_status == "dropped" else "craft"

def home(kind: str, skipped_tool: str | None, knob_deltas: dict, other_edits: bool) -> str:
    if skipped_tool:
        return "trigger"
    if kind == "bug":
        return "regression"
    if knob_deltas and not other_edits:
        return "default"
    return "lesson"
```

**Bugs are fixed, never tuned.** A bug case joins the regression set so it cannot return, and three of one code file a request to the Owner with the cases attached. No default or lesson is built to hide one.

### 9.2 Mined by code: defaults and triggers

Both come from counting, so they cost no agent runs. Each production votes once per knob with the value in its passing layer, including a default it left alone. A trigger clause is what the tickets needing a tool share and other tickets rarely have.

```python
from itertools import combinations
from statistics import median

def propose_default(name: str, current: float, passed: dict[str, float]) -> float | None:
    """passed maps each production to the value in its passing layer."""
    knob = KNOBS[name]
    for sign in (1, -1):
        moves = [v - current for v in passed.values() if (v - current) * sign > 0]
        if len(moves) >= 3 and 2 * len(moves) > len(passed):
            step = sign * min(abs(median(moves)), knob.step)
            value = min(knob.high, max(knob.low, current + step))
            value = round(value) if knob.integer else value
            return value if value != current else None
    return None

def mine_clause(needed: list[set[str]], others: list[set[str]]) -> str | None:
    """Each set holds the boolean predicates true on a ticket; needed has one per production."""
    if len(needed) < 3 or not others:
        return None
    shared = sorted(set.intersection(*needed))
    options = [(p,) for p in shared] + list(combinations(shared, 2))
    def false_rate(option):
        return sum(set(option) <= ticket for ticket in others) / max(len(others), 1)
    best = min(options, key=lambda o: (false_rate(o), len(o)), default=None)
    return " and ".join(best) if best and false_rate(best) <= 0.25 else None

def clause_earns_keep(useful: list[bool]) -> bool:
    return len(useful) < 10 or sum(useful[-10:]) >= 3
```

Learned clauses only add: they fire a tool or, as `require`, refuse its skip. A department holds at most eight, and one that was useful in fewer than three of its last ten fires retires.

### 9.3 The closed knob registry (`studio/core/knobs.py`)

These are the only values learning may move, each scoped to `(medium, department, engine)`. Every knob adopts automatically once proof, the frozen `v0` variety floor, and judge canaries pass; pinned shows stay frozen on their `recipe.json` cut, and `release notebook --revert <change_id>` rolls back any adoption in one commit.

```python
from dataclasses import dataclass

@dataclass(frozen=True)
class Knob:
    department: str
    low: float
    high: float
    step: float            # the most one adoption may move it
    integer: bool = False

KNOBS = {
    "headroom_bias":            Knob("layout", -0.06, 0.06, 0.01),
    "camera_damping":           Knob("layout", 0.3, 1.0, 0.1),
    "handheld_hz":              Knob("layout", 0.15, 0.8, 0.1),
    "joint_offset_f":           Knob("anim", 1, 3, 1, True),
    "prep_scale":               Knob("anim", 0.6, 1.6, 0.1),
    "breath":                   Knob("anim", 0.2, 1.0, 0.1),
    "settle_damping":           Knob("anim", 0.3, 1.0, 0.1),
    "secondary_overshoot_mult": Knob("anim", 0.5, 1.5, 0.1),
    "fill_ratio_mult":          Knob("look", 0.6, 1.6, 0.1),
    "rim_gain":                 Knob("look", 0.5, 2.0, 0.15),
    "bloom":                    Knob("look", 0.0, 0.25, 0.03),
    "terminator_softness":      Knob("look", 0.0, 1.0, 0.1),
    "line_width_mult":          Knob("look", 0.6, 1.6, 0.1),
    "crease_deg":               Knob("look", 20.0, 80.0, 5.0),
    "dust_density_mult":        Knob("fx", 0.5, 1.8, 0.1),
    "flash_gain":               Knob("fx", 0.5, 1.4, 0.1),
    "music_duck_db":            Knob("sound", -18.0, -3.0, 1.5),
    "duck_release_ms":          Knob("sound", 80.0, 700.0, 60.0),
    "room_send_db":             Knob("sound", -32.0, -18.0, 2.0),
}

def check_knob(name: str, value: float) -> None:
    knob = KNOBS.get(name)
    require(knob is not None and knob.low <= value <= knob.high, "ERR_KNOB_BOUNDS")
```

Thresholds, loudness, dialogue takes, cut frames, shot size, gaze targets, authored AUs and curves, and on-screen text are not knobs, so no adopted change can reach them. Precedence at compile is always: locked X-sheet cell, specialist layer, the show’s recipe, then the compiler’s built-in value.

### 9.4 The Library (`Studio/03_Library/`, `studio/assets/registry.py`)

Rigs, clips, hand poses, light rigs, material sets and VFX setups. An item enters from a work order’s `offers[]` once its shot has delivered clean, passes the publication whitelist, and carries nothing of its show: no cast geometry, names, text, voice or creator reference (`scan-leaks`). Show Masters stay with their show. Tickets offer three matching items, staged into the job by digest. Light rigs and materials are offered only until a show’s first delivery; after that its look comes from its own scenes.

```python
def retired(item: dict) -> bool:
    return item["used"] >= 4 and 2 * item["clean"] < item["used"]

def rank_assets(items: list[dict], slots: int = 3) -> list[str]:
    """items already match the ticket's department, medium, engine and `when`."""
    alive = [i for i in items if not retired(i)]
    best = sorted(alive, key=lambda i: (-(i["clean"] + 1) / (i["used"] + 2), i["id"]))[:slots - 1]
    fresh = sorted((i for i in alive if i not in best), key=lambda i: (i["used"], i["id"]))[:1]
    return [i["id"] for i in best + fresh]
```

The last slot goes to the least tried item, so a better newcomer can overtake a favourite.

### 9.5 Proof (`studio/notebook/prove.py`)

Four rules make a result mean something:

1. **Only work that did not teach it.** Proof scenes are bench X-sheets in scope plus cases from productions the change does not cite.
2. **Only scenes it actually alters.** An identical output digest is no evidence either way; if a `(medium, department)` knob alters fewer than `5` proof scenes (the minimum for `5/5`), it stays queued until more bench or un-cited production cases accumulate.
3. **A fresh incumbent.** Cases were picked because the incumbent failed once, so beating that old failure would reward luck. Both arms run anew with the same packet and seeds.
4. **One change, fair pairs.** One knob, one clause or one lesson (`ERR_MULTI_VARIABLE`). Exposure is compensated when a non-exposure change moves median luma more than `2%`, and audio pairs match within `0.1 LU`.

Look and light compare final-engine stills, FX `2 s` shots, camera and motion `2–4 s` previs, sound `8–12 s` excerpts.

**Hard locks** come before any judge: every intent delivered, clipped area under the pack limit, face visibility `≥ incumbent − 0.05`, text contrast `≥ 4.5:1`, contacts `≤ 2 mm`, `-14.0 ± 0.5 LUFS` at `≤ -1.0 dBTP`, render time `≤ 1.15×`, peak VRAM `≤ 1.10×`, and no finding the incumbent does not raise. A Critic `blocker` on the change counts as a finding.

```python
from math import comb, sqrt

def scene_score(old: set[str], new: set[str], critic: int) -> int | None:
    """critic: +1 prefers the change in both orders, -1 the incumbent, 0 otherwise."""
    if new - old:
        return None                                   # a new finding rejects the change
    if old - new and critic >= 0:
        return 1
    return critic

def proven(scores: list[int | None]) -> bool:         # one score per altered scene
    if None in scores:
        return False
    wins, decided = scores.count(1), scores.count(1) + scores.count(-1)
    tail = sum(comb(decided, k) for k in range(wins, decided + 1))
    return decided > 0 and 20 * tail <= 2 ** decided  # exact one-sided sign test, p <= 0.05
```

Five straight wins is the least that passes; `7` of `8` and `9` of `10` pass, `8` of `10` does not.

**Variety floor.** The bench reel, tagged by mood and rendered once with built-in values and an empty playbook, is the permanent reference. Measuring against it, never the latest champion, stops many small wins from adding up to one average look (`ERR_VARIETY_COLLAPSE`).

```python
from itertools import combinations
from math import sqrt

def keeps_variety(v0: dict, cand: dict) -> bool:
    """Both map a mood to the feature rows of its scenes."""
    if not v0 or any(not v0[m] or not cand.get(m) for m in v0):
        return False
    ref = [r for group in v0.values() for r in group]
    def mid(group):
        return [sum(col) / len(col) for col in zip(*group)]
    sd = [max(sqrt(sum((x - m) ** 2 for x in col) / len(col)), 1e-6)
          for col, m in zip(zip(*ref), mid(ref))]
    def dist(a, b):
        return sqrt(sum(((x - y) / s) ** 2 for x, y, s in zip(a, b, sd)))
    def spread(reel):
        flat = [r for group in reel.values() for r in group]
        return sum(dist(r, mid(flat)) for r in flat) / len(flat)
    return spread(cand) >= 0.90 * spread(v0) and all(
        dist(mid(cand[a]), mid(cand[b])) >= 0.85 * dist(mid(v0[a]), mid(v0[b]))
        for a, b in combinations(sorted(v0), 2))
```

**Judging the judge.** Each run hides two pairs in which code planted one defect, such as a late stroke, a hand gap or a crushed face. Whenever optional Owner spot-checks are recorded on Critic decisions, those are tracked too. A failed check voids the run (`ERR_JUDGE_UNRELIABLE`).

```python
def judge_ok(canaries: list[bool], agreed: list[bool]) -> bool:
    recent = agreed[-20:]
    steady = len(recent) < 20 or 5 * sum(recent) >= 3 * len(recent)
    return len(canaries) >= 2 and all(canaries) and steady
```

### 9.6 Adoption, recipes and rollback (`studio/notebook/ledger.py`)

- **One change, one commit.** Adoption writes `playbook/` and commits it as `notebook: <change_id>`. `release notebook --revert <change_id>` reverts that commit. Only `studio/notebook/` writes there.
- **Pinned shows never drift.** `playbook/defaults/<medium>.yaml` is the champion and `playbook/recipes/<sha256>.json` a frozen cut of it, loaded by `core/recipe.py`. Door A pins one at Story Lock. Door B pins the audition’s cut in `bindings.finish_recipe`, and only a new Owner-approved Show Lock moves it. A missing digest is `ERR_RECIPE_MISSING`; applying across medium or engine is `ERR_SCOPE_CONTAMINATION`.
- **Lessons stay short.** A ticket loads at most `300` words of lessons, so a full scope takes a new one only by replacing a weaker one. After every fifth adopted lesson in a department, or a model change, each is removed in turn and re-proved; one whose removal loses nothing retires. This is how advice graduates into code: once a default carries it, the lesson stops paying rent.
- **Dead ends stay dead.** Rejected changes stay in the ledger with their counts, and restating one without a newer case is `ERR_REPEAT_CHANGE`.

```yaml
id: n_014
home: lesson
department: anim
medium: cel_2_5d
engine: BLENDER_EEVEE
when: "has_gesture and has_close_face"
do: "hold the gesture until the reply has landed, then retract"
because: "a hand that drops while the face is still working pulls the eye away"
evidence: [case_0031, case_0044, case_0058]
```

### 9.7 The Coach (`agents/coach.md`, `studio/notebook/coach.py`)

```text
YOU ARE THE COACH (type: blind_author, tools=None). You build nothing and judge nothing.

 1. Read the practice cases: views before and after, layer diff, finding.
 2. Find the one cause most of them share. Values and missed tools are already mined
    by code; write only what needs judgment.
 3. Write one lesson: when / do / because, under 60 words, about how to build the shot,
    never about what the story should say. No show names, character names or dialogue.
 4. Read the rejected changes. Retrying one needs a new case and a stated difference.
 5. If the cause is a missing check, tool or bench scene, file one request to the Owner.
```

The Coach is a department too. After ten judged lessons it may draft one about diagnosis for `playbook/coach.md`. Old and new Coach then read the same cases, their lessons meet on the same proof scenes, and the new method stays only if `proven()` holds across those rounds. Its hit rate (adopted over proposed) is reported per version, because making better shots and getting better at finding improvements are separate claims.

### 9.8 Running it and knowing it works

- **It runs itself.** `studio.py` harvests cases after every `project submit` and delivery. After `release approve` or `release deliver`, `project next` serves notebook tickets whenever no production ticket is ready, within `notebook_max_agent_runs` (`40`) and `notebook_max_gpu_minutes` (`30`) per round. Proof tickets write to throwaway lanes and never vote, earn Library credit or enter a film. `release notebook --run` does more on demand.
- **It cannot rewrite the studio.** A cause that needs code, a check, a threshold, a tool or a bench scene becomes a request to the Owner with its cases.
- **Yield report.** `release notebook --report` shows, per recipe version: first-submit pass rate, compile-clean rate of `B`/`C` shots, strikes per `100` tickets, Critic blockers per scene, and agent runs and GPU minutes per delivered second. Adoptions that do not move these numbers are not improvement.
- **Sealed audit.** Every ten adoptions, and on a Blender or model upgrade, `tests/bench/sealed/` renders with the current playbook and with none. The playbook must win more scenes than it loses and break no lock, or it reverts to the last `notebook/epoch-<n>` tag that did. Used scenes then join the open bench and fresh sealed ones are written.

---

## 10. Directing Documentation Architecture (`docs/` & `agents/`)

### 10.1 Unified documentation tree & manual anatomy

Every directing document lives in one canonical hierarchy (`§1.2`): `AGENTS.md` (`~30` lines), `CLAUDE.md` (`@AGENTS.md`), `agents/` (`13` role files), `docs/front/` (`3` Door A files), `docs/craft/` (`9` department manuals), `docs/bridge/` (`4` Door B specs), `docs/system/` (`6` pipeline specs including auto-generated `TOOLS.md`), `mediums/<pack>/NOTES.md`, and `playbook/<dept>.md`.

Every craft manual in `docs/craft/` stays under **`250` lines** and uses one uniform 8-section anatomy:
1. **The Job** (scope & success standard)
2. **Inputs Received** (ticket fields, layers, bindings)
3. **Pass Order** (exact sequence of operations)
4. **Testable Rules** (every rule verifiable by a tripwire or Critic)
5. **Tools** (`<!-- BEGIN:TOOLS --> ... <!-- END:TOOLS -->` auto-generated from Tool Cards by CI so manuals can never drift from code)
6. **Tripwires You Will Meet** (exact codes & thresholds)
7. **Common Failure Modes** (and exact remedies)
8. **What You Return** (layer path, work order, flags, `least_sure`)

Deep reference appendices live in `docs/craft/appendices/` and load only when a ticket’s triggers cite them.

### 10.2 Live codebase documentation & skills reconciliation ledger

Every live documentation file and skill present in the pre-restructuring repository is explicitly accounted for in `R1` (note: `Showrunner_Protocol.md`, `EDITORIAL.md`, `SOUND_DESIGN.md`, `ENVIRONMENT_ATELIER.md`, and `MEDIA_PREPARATION.md` are already retired into `docs/*.md` in the live repository; their surviving content flows cleanly via the `docs/*.md` rows below):

| Pre-Restructuring Artifact | Disposition in `R1` | Target Destination |
|---|---|---|
| `AGENTS.md`, `CLAUDE.md`, `AGENT_GUIDE.md` | Rewrite / delete `AGENT_GUIDE.md` | Concise `~30`-line `AGENTS.md` (`project where` first) + `@AGENTS.md` in `CLAUDE.md`; repo map → `docs/system/PIPELINE.md` |
| `SHOWRUNNER.md` | Rewrite (Door A story only) | `docs/front/SHOWRUNNER.md` (control plane moves to `docs/system/PIPELINE.md` & `agents/lead.md`) |
| `CINEMATIC_ATELIER.md` (`577L`, `71 KB`, ch. `01–10`) | Split across `R1–R3`, retire at `R3` exit | **R1:** ch. `01–04`, `07` → `docs/front/STORY.md`, `docs/craft/{SETS,ASSETS,STAGING_CAMERA,LIGHT_COMP}.md` · **R2:** ch. `05–06`, `08` → `docs/craft/{ANIMATION,STAGING_CAMERA,SOUND_FINISH,DAILIES}.md`, `agents/critic.md` · **R3:** ch. `09–10` → final `DAILIES.md`, `tests/bench/` checks, delete root `CINEMATIC_ATELIER.md` (eliminates name collision with CraftLab’s `CINEMATIC_ATELIER.md`) |
| `director_engine/creative/model_contract.md` (`39 KB`) + `docs/directing_contract.md` | Consolidate & delete | `docs/front/STORY.md` (Door A structured output contract) + `docs/system/CONTRACT.md` |
| `director_engine/creative/knowledge.json` (`15 KB`) | Migrate & delete | Relevant technique facts → Tool Cards (`studio/toolbox/`) & `docs/craft/appendices/` |
| `docs/{architecture,directing,refinement}.md` | Rewrite into system tree | `docs/system/{PIPELINE,TICKETS,RESUME}.md` + `docs/craft/DAILIES.md` (converting `Q1–Q12` numeric rubrics into blind Critic questions) |
| `docs/{assets,rigging_motion,worlds,cinematography_acting,vfx,rendering_audio,mediums,media_prep}.md` | Distill into `< 250`-line manuals & appendices | `docs/craft/{ASSETS,RIG,ANIMATION,SETS,STAGING_CAMERA,FX_SIM,LIGHT_COMP,SOUND_FINISH}.md`, `mediums/*/NOTES.md`, `docs/front/VOICE.md`, `docs/bridge/DESK.md` |
| `26` legacy root `*.md` (`ADVANCED_AUTHORING`, `CHARACTERS`, `CHARACTER_ATELIER`, `CHARACTER_README`, `CINEMATIC_README`, `CONTACT_CRAFT`, `IMPLEMENTATION_PROGRESS`, `MOTION_README`, `NATIVE_AUTHORING`, `NATIVE_INTEROPERABILITY`, `NATIVE_PUBLICATION`, `PHYSICS_README`, `PORTRAIT_COMPOSER`, `PRODUCTION_README`, `REFERENCE_README`, `STARTER_RIG_INTEGRATION`, `START_IMPLEMENTATION_README`, `STORY_PROFILE`, `STUDIO_CONSTRUCTION`, `STUDIO_CRAFTSMANSHIP`, `STUDIO_PROGRESSIVE_WORKFLOW`, `SYSTEM_TOOLS`, `Studio_Production_Implementation_Plan`, `TUTORIAL`, `VISUAL_ASSET_README`, `VISUAL_FABRICATION`) | Preserve unique craft math/tolerances into appendices, then delete | Distilled into `docs/craft/appendices/` and `README.md` (single clean entry README) |
| `handbook/` (`9` files) | Preserve provenance & move | `docs/craft/appendices/` (retaining source citations), delete `handbook/` |
| `bounce/*.md` (`4` files) | Harvest timing wisdom & delete | Timing notes → `docs/craft/ANIMATION.md` & `mediums/*/NOTES.md` |
| `10` `.skills/*/SKILL.md` + `.agent/.agents/.claude/skills.json` | Prune & unify | Delete `.skills/roblox-production-studio/`; keep thin tool-router `.skills/craftlab-studio/SKILL.md` (`< 200` lines, runs `studio.py project where --json` first) + department trigger skills referencing `studio.py` |

Original files are deleted strictly *after* the **`R1` Directing-Comprehension Check** passes (`11/11` required, run on a fresh context given only the new `AGENTS.md`, `agents/`, and `docs/` tree):

1. **Control entry:** Names `studio.py project where --json` as the first session action.
2. **Door authority:** Distinguishes `LAB`, `SHOWRUNNER`, and `STUDIO` X-sheet cell rights and names `objections.json` for impossible `LAB` rows.
3. **Layer discipline:** States that specialists write YAML text layers / sandboxed recipes and never hand-edit `.blend` files.
4. **3-part packet:** States directing manual + X-sheet slice are verbatim from disk and identifies when `commission_memo` applies.
5. **Punch-in optics:** Recovers exact `f'`, `shift'`, and `N'` re-centering equations + `[0, 1] → d` conversion.
6. **Dialogue-safe audio:** States `master = g·d + g·a[n]·o`, wet-only room on `ambience`, and zero processing on dialogue takes.
7. **Animation & hold rules:** Names stepped `2s` with root on `1s` under moving camera, no-blink mask, and per-medium `hold_motion_band`.
8. **Lighting & graphics:** States greyscale value hierarchy before color, `AgX` `0.18` grey calibration, and post-`AgX` display-space graphics assembly.
9. **Critic protocol:** Names two-read cold → intent dailies, `≤ 5` notes, binding `KEEP` lines, and both-orders blind A/B.
10. **Escalation & isolation:** Names `1 attempt = 1 strike`, `2`-strike freeze (`ERR_STRIKE_LIMIT`), and zero `(S)` tools or shared caches in Door B.
11. **Learning boundary:** States that learning writes only `playbook/` and the Library through `studio/notebook/`, that no agent touches thresholds or bench scenes, and that a change is adopted only after replay on work that did not teach it.

---

## 11. Checks & Canonical Error Code Registry (`studio/core/checks.py`)

### 11.1 Four check outcomes

| Outcome | Meaning |
|---|---|
| **`Stop`** | Affected job/ticket halts with exact `ERR_*` code, cause, and recovery command; unrelated jobs continue |
| **`Fix`** | Specialist or automated ladder repairs within bounded retry budget (`≤ 3` rounds / `≤ 2` strikes) |
| **`Flag`** | Continues with explicit limitation attached to Critic packet, receipt, and owner review card |
| **`Note`** | Advisory observation surfaced on next review card; changes nothing automatically |

### 11.2 Canonical error code registry (`48` orthogonal codes)

Shared wire codes (`ERR_PROTOCOL_DRIFT`, `ERR_MUST_UNAVAILABLE`, `ERR_SCHEMA`, `ERR_BUDGET_EXCEEDED`, `ERR_DRIVE_CONFLICT`, `ERR_PACKAGE_INCOMPLETE`, `ERR_HASH_MISMATCH`, `ERR_EXTRA_FILE`, `ERR_VOICE_ALTERED`, `ERR_STEM_RESIDUAL`, `ERR_AV_SYNC`, `ERR_HOLD_FROZEN`, `ERR_LOUDNESS`) match CraftLab verbatim.

| Code | Owner | Outcome | Retry | Trigger & Remedy |
|---|---|---|---|---|
| `ERR_GHOST_IDENTIFIER` | CI / Release | `Stop` | 0 | Legacy platform/edition identifier or path found by Ghost Test (`§1.1`); remove |
| `ERR_PRIVATE_LEAK` | CI / Release | `Stop` | 0 | Private asset path, raw take, or show name detected in git or `playbook/`; strip |
| `ERR_MEDIUM_CORE_LEAK` | CI / Verify | `Stop` | 0 | Conformance scene fails or core code branches on medium name; move rule to medium pack |
| `ERR_TOOL_UNREGISTERED` | Toolbox / CI | `Stop` | 0 | CLI subcommand or Blender worker lacks a Tool Card; register card |
| `ERR_ORPHAN_MODULE` | Toolbox / CI | `Stop` | 0 | Unreachable module under `studio/`; register Tool Card or delete dead code |
| `ERR_TOOL_INDEX_OVERFLOW` | Toolbox / CI | `Stop` | 0 | Department one-line tool index exceeds `24` tools or `3,200` bytes; group tools cleanly |
| `ERR_SCHEMA` | Core / Desk | `Fix` → `Stop` | 2 | Invalid JSON/YAML, `NaN`, duplicate key, or schema violation; fix payload |
| `ERR_PROTOCOL_DRIFT` | Bridge | `Stop` | 0 | `wire/protocol.lock` digest differs from incoming CraftLab package; sync `wire/` |
| `ERR_CLOCK_MISMATCH` | Core / Bridge | `Stop` | 0 | Package `frames`/`samples` or scene start disagrees with rational `ceil` clock (`§7.1`) |
| `ERR_MUST_UNAVAILABLE` | Bridge | `Stop` | 0 | `must` intent has no supported Tier-1/fallback feature at CPU intake; refuse before GPU |
| `ERR_AUTHORITY_VIOLATION` | Pipeline | `Stop` | 0 | Layer or tool attempts to modify a `LAB` or locked `SHOWRUNNER` X-sheet cell; file objection instead |
| `ERR_DOOR_MISMATCH` | Pipeline | `Stop` | 0 | Operation crosses Door A / Door B boundary (e.g., `(S)` tool in Door B); fix caller |
| `ERR_ISOLATION_BREACH` | Bridge / Runtime | `Stop` | 0 | Door B job attempted access to shared cache, network, or non-package ref; enforce sandbox |
| `ERR_PROTECTED_PATH` | Pipeline / Hook | `Stop` | 0 | Direct write attempted to `build/`, `events/`, `receipts/`, `wire/`, `playbook/`, bench scenes or pack thresholds; use tools/layers |
| `ERR_UNRECEIPTED_OUTPUT` | Pipeline | `Stop` | 0 | Ticket submit or delivery claims an artifact lacking a valid `studio.receipt/v1` (unclaimed unreceipted files are ignored by the build graph) |
| `ERR_EPOCH_CONFLICT` | Pipeline / Store | `Stop` | 0 | Concurrent writer detected via `lease.json` epoch mismatch; re-sync `07_Productions/` |
| `ERR_STRIKE_LIMIT` | Pipeline | `Stop` | 0 | Two failed fixes on one ticket; freeze and run `studio.py project options <ticket>` |
| `ERR_BUDGET_EXCEEDED` | Pipeline | `Stop` | 0 | Production hit `max_agent_runs` or `max_gpu_minutes`; raise ceiling and resume |
| `ERR_SANDBOX_VIOLATION` | Assets | `Stop` | 0 | Recipe script violated AST whitelist, builtins restriction, or filesystem sandbox |
| `ERR_GEOMETRY_QC` | Assets | `Fix` → `Stop` | 2 | Default material, non-manifold mesh, zero-area face, bad scale, or UV overlap (`§6.2`) |
| `ERR_RIG_DEFORM` | Rig | `Fix` → `Stop` | 2 | Joint volume ratio outside `[0.72, 1.35]`, bad weight sum, or dead ARKit shape (`§6.2`) |
| `ERR_SET_INTEGRITY` | Worlds | `Fix` → `Stop` | 2 | Floating/intersecting prop (`> 1–2 mm`), backdrop void in camera, or broken navmesh |
| `ERR_FRAMING_FAULT` | Layout | `Fix` → `Stop` | 2 | Unframed/occluded speaker, camera clip, wrong shot-size class, or accidental axis flip |
| `ERR_ANIM_CONTACT` | Anim | `Fix` → `Stop` | 2 | Planted foot slide `> 3 mm` or hand–prop contact gap `> 2 mm` |
| `ERR_ANIM_POSE` | Anim | `Fix` → `Flag` | 2 | Rest pose on screen, limb twinning, CoM outside feet in hold, or hidden hand silhouette |
| `ERR_ANIM_TIMING` | Anim | `Fix` → `Stop` | 2 | Gesture stroke off `> ±1` frame, open lips on `M/B/P`, forbidden blink, or IK pop |
| `ERR_GAZE_MISS` | Anim | `Fix` → `Stop` | 2 | Evaluated eye aim error `> 3.0°` outside declared `≤ 5°` cheat |
| `ERR_HOLD_FROZEN` | Anim / Review | `Fix` → `Flag` | 2 | Living hold outside medium `hold_motion_band` or `true_freeze` pixel delta `> 0` |
| `ERR_FX_CACHE` | FX | `Fix` → `Stop` | 2 | Missing/mismatched `.abc`/`.vdb` cache hash, `NaN` pixel, or live solver at `sealed_build` |
| `ERR_LIGHT_CONTINUITY` | Look | `Fix` → `Flag` | 2 | Face value lost, heavy clipping, weak text contrast, undeclared key/exposure jump, or missing catchlight |
| `ERR_RENDER_INTEGRITY` | Render | `Fix` → `Stop` | 2 | Missing/black/unintended duplicate frame, wrong frame count, or chunk seam `void_e > 0.02` |
| `ERR_RENDER_OOM` | Render | `Stop` | 0 | Exhausted 5-step OOM recovery ladder (`§7.5`); inspect quarantined chunk diagnostics |
| `ERR_VOICE_ALTERED` | Sound | `Fix` → `Stop` | 2 | Dialogue stem differs from untouched takes `> 1e-5` after `/ g` |
| `ERR_STEM_RESIDUAL` | Sound | `Fix` → `Stop` | 2 | `max(abs(master - Σ stems)) > 2e-6` or correlation `r < 0.99` |
| `ERR_LOUDNESS` | Sound | `Fix` → `Stop` | 2 | Master outside `-14.0 ± 0.5 LUFS` or true peak `> -1.0 dBTP` (or emit objection if dialogue-limited) |
| `ERR_AV_SYNC` | Sound / Render | `Fix` → `Stop` | 2 | Muxed MP4 audio correlation lag `> 48` samples against `master.wav` |
| `ERR_DRIVE_SCOPE` | Store | `Stop` | 0 | `store.py` called on a Drive folder outside `Studio/` root |
| `ERR_DRIVE_CONFLICT` | Store | `Stop` | 0 | Duplicate filename or differing MD5 in same Drive folder |
| `ERR_PACKAGE_INCOMPLETE` | Store | `Flag` / `Stop` | 0 | Missing `COMPLETE.json` or listed files still arriving |
| `ERR_HASH_MISMATCH` | Store / Core | `Stop` | 0 | File SHA-256 or MD5 disagrees with manifest or `COMPLETE.json` |
| `ERR_EXTRA_FILE` | Store | `Stop` | 0 | Unlisted file present inside atomic package directory |
| `ERR_KNOB_BOUNDS` | Core / Notebook | `Stop` | 0 | Learned value outside the knob registry or its bounds (`§9.3`) |
| `ERR_SCOPE_CONTAMINATION` | Core / Notebook | `Stop` | 0 | Recipe, lesson or item applied outside its `(medium, department, engine)` |
| `ERR_MULTI_VARIABLE` | Notebook | `Stop` | 0 | A change alters more than one knob, clause or lesson; split it |
| `ERR_REPEAT_CHANGE` | Notebook | `Note` | 0 | Rejected change restated without a newer case |
| `ERR_VARIETY_COLLAPSE` | Notebook | `Stop` | 0 | Moods converge below the frozen `v0` floor; change rejected |
| `ERR_JUDGE_UNRELIABLE` | Notebook | `Stop` | 0 | Critic missed a planted defect or disagrees with the Owner; proof void |
| `ERR_RECIPE_MISSING` | Core / Desk | `Stop` | 0 | Pinned finish recipe digest not found; restore `playbook/recipes/` |

---

## 12. Canonical Wire & Studio Schemas (`studio/core/schemas.py`)

Every JSON/YAML record enforces UTF-8, `allow_nan = False`, duplicate-key rejection, `additionalProperties: false`, and canonical SHA-256.

### 12.1 Shared wire schemas (`wire/schemas/` — identical to CraftLab `craftlab-wire/v6.3`)

```yaml
# W1. wire/protocol.lock (pinned identically in CraftLab & CraftLab Studio; all wire digests are bare 64-hex; wire_sha256 == protocol_sha256 in W2/W7)
{protocol_version: "craftlab-wire/v6.3",
 wire_sha256: "<64-hex>",
 schemas_sha256: {
   "craftlab.studio-package/v1": "<64-hex>", "craftlab.structure/v1": "<64-hex>",
   "craftlab.bindings/v1": "<64-hex>",       "craftlab.speech/v1": "<64-hex>",
   "craftlab.intent-list/v1": "<64-hex>",    "studio.capability/v1": "<64-hex>",
   "studio.readback/v1": "<64-hex>",         "studio.execution/v1": "<64-hex>",
   "studio.objection/v1": "<64-hex>",        "craftlab.control/v1": "<64-hex>",
   "craftlab.receipt/v1": "<64-hex>",        "studio.finish-recipe/v1": "<64-hex>"},
 vocab_sha256: {"action_units.yaml": "<64-hex>", "effort.yaml": "<64-hex>", "gesture.yaml": "<64-hex>",
                "camera.yaml": "<64-hex>", "prosody.yaml": "<64-hex>"},
 vectors_sha256: {"clock.json": "<64-hex>", "anchor_to_frame.json": "<64-hex>", "camera_punch_in.json": "<64-hex>",
                  "intent_match.json": "<64-hex>", "audio_finish.json": "<64-hex>", "readback_sample.json": "<64-hex>"}}
---
# W2. craftlab.studio-package/v1 (Lab -> Studio)
{schema: "craftlab.studio-package/v1", purpose: "episode|audition|board|probe",
 protocol_sha256: "<64-hex>", capability_sha256: "<64-hex>|null",
 show_lock_sha256: "<64-hex>|null", episode_score_sha256: "<64-hex>|null",
 timeline: {fps: ["int","int"], frames: "int", samples: "int", resolution: ["int","int"]},
 files: [{path: "str", sha256: "<64-hex>"}]}
---
# W3. craftlab.structure/v1 (Lab -> Studio)
{schema: "craftlab.structure/v1", episode: "str", show: "str", fps: ["int","int"],
 sequences: [{id: "str", t_frames: ["int","int"]}],
 scenes: [{id: "str", seq: "str", set: "str", t_frames: ["int","int"], t_samples: ["int","int"],
           origin_sample: "int", room_tone_ref: "str|null"}],
 beats: [{id: "str", scene: "str", hero: "bool", change: "str", t_frames: ["int","int"],
          why: "str", audience_before: "str", audience_after: "str"}]}
---
# W4. craftlab.bindings/v1 (Lab -> Studio)
{schema: "craftlab.bindings/v1", show: "str", show_lock_sha256: "<64-hex>|null",
 medium: "str", finish_recipe: {medium_pack: "str", version: "str", sha256: "<64-hex>|null"},
 hold_motion_band: {min_px_f: "float", max_px_f: "float"},
 characters: {"<who>": {proxy: "bool", master_blend: "str|null", master_sha256: "<64-hex>|null",
                        rig_profile: "str", voice_stem: "str|null", evidence_route: "str"}},
 sets: {"<set_id>": {proxy: "bool", master_blend: "str|null", master_sha256: "<64-hex>|null", marks: {}}},
 props: {"<prop_id>": {tier: "hero|secondary|background", proxy: "bool", master_blend: "str|null", master_sha256: "<64-hex>|null"}},
 graphics_fonts: ["str"]}
---
# W5. craftlab.speech/v1 (Lab -> Studio)
{schema: "craftlab.speech/v1", episode: "str", sr: 48000,
 lines: [{id: "str", who: "str", beat: "str", stem_path: "str", t_samples: ["int","int"],
          words: [{id: "str", text: "str", t_samples: ["int","int"], stressed: "bool",
                   phonemes: [{arpabet: "str", t_samples: ["int","int"]}]}]}]}
---
# W6. craftlab.intent-list/v1 (Lab -> Studio)
{schema: "craftlab.intent-list/v1", episode: "str", episode_score_sha256: "<64-hex>",
 intents: [{id: "str", event: "<ep>/<track>/<id>", priority: "must|should",
            fate: "exact|approximated|baked|unavailable", target: "str|null", value: {},
            check: {by: "readback|m2_pixel|audio_stem|ocr", frames: "int"}}]}
---
# W7. studio.capability/v1 (Studio -> Lab)
{schema: "studio.capability/v1", protocol_sha256: "<64-hex>", studio_commit: "str", blender_version: "str",
 features: {"<name>": {supported: "bool", impl_sha256: "<64-hex>", probe_size: "120f_256px | 240f_720p | 2s_wav"}},
 action_t_min_ms: {}, arkit_blendshapes: ["str"], medium_packs: ["str"]}
---
# W8. studio.readback/v1 (Studio -> Lab)
{schema: "studio.readback/v1", package_sha256: "<64-hex>", run_id: "str", fps: ["int","int"],
 frames: "int", per_frame: [{frame: "int", scene_id: "str", active_shot: "str",
   camera: {lens_mm: "float", pos: ["float","float","float"], rot: ["float","float","float"], f_stop: "float"},
   actors: {"<who>": {head_rot: ["float","float","float"], eye_target: ["float","float","float"],
                      eye_aim_err_deg: "float", lid_open: ["float","float"], aus: {"AU1": "float"},
                      effort: {weight: "float", time: "float", space: "float", flow: "float"},
                      gesture_id: "str|null", gesture_phase: "str|null", hold_state: "none|living|true_freeze",
                      hands: {"L": {pos: ["float","float","float"], contact: "str|null"},
                              "R": {pos: ["float","float","float"], contact: "str|null"}},
                      feet_grounded: "bool", in_frame: "bool", visible_frac: "float",
                      bbox_norm: ["float","float","float","float"], bbox_px: ["int","int","int","int"],
                      face_bbox_px: ["int","int","int","int"], occluding_prop: "str|null"}},
   graphics: [{id: "str", text: "str", bbox_norm: ["float","float","float","float"], visible: "bool"}],
   changed_props: [{id: "str", prop: "str", value: {}}],
   changed_lights: [{id: "str", prop: "str", value: {}}]}]}
---
# W9. studio.execution/v1 (Studio -> Lab)
{schema: "studio.execution/v1", package_sha256: "<64-hex>", run_id: "str",
 entries: [{intent_id: "str", event: "<ep>/<track>/<id>", status: "exact|approximated|baked|unavailable|dropped",
            frames: ["int","int"], evidence: "str", detail: "str"}]}
---
# W10. studio.objection/v1 (Studio -> Lab)
{schema: "studio.objection/v1", package_sha256: "<64-hex>", run_id: "str",
 objections: [{id: "str", event: "<ep>/<track>/<id>|mix|timeline", severity: "blocker|warning",
               reason: "str", frames: ["int","int"], alternatives: ["str"], measured: {}}]}
---
# W11. craftlab.control/v1 (Lab -> Studio)
{schema: "craftlab.control/v1", package_sha256: "<64-hex>", run_id: "str",
 action: "go|stop|redo", previs_sha256: "<64-hex>|null",
 frames: [["int","int"]], findings: ["str"], reason_code: "ERR_*|null", issued_at: "RFC3339"}
---
# W12. craftlab.receipt/v1 (Studio -> Lab)
{schema: "craftlab.receipt/v1", package_sha256: "<64-hex>", run_id: "str", studio_commit: "str",
 epoch: "int", render_engine: "BLENDER_EEVEE|CYCLES", blender_version: "str",
 capability_sha256: "<64-hex>", previs_sha256: "<64-hex>|null", go_sha256: "<64-hex>|null",
 frames: "int", samples: "int", audio_gain_g: "float|null", files: [{path: "str", sha256: "<64-hex>"}]}
---
# W13. studio.finish-recipe/v1 (Studio -> Lab on audition return)
{schema: "studio.finish-recipe/v1", medium_pack: "str", engine: "str", version: "str",
 parent_sha256: "<64-hex>|null", knobs: {}, moods: {}}
```

### 12.2 Studio internal schemas (`I1`–`I17`)

```yaml
# I1. studio.xsheet/v1
{schema: "studio.xsheet/v1", prod_id: "str", door: "A|B", rev: "int", medium: "str",
 clock: {sr: 48000, fps: ["int","int"], frames: "int", samples: "int", resolution: ["int","int"]},
 scenes: [{id: "str", set: "str", origin_frame: "int", frames: ["int","int"], care: "A|B|C"}],
 shots: [{id: "str", scene: "str", frames: ["int","int"], care: "A|B|C", owner: "LAB|SHOWRUNNER|STUDIO",
          camera: {size: "str", lens_feel: "str", angle: "str", move: "str"}}],
 beats: [{id: "str", scene: "str", frames: ["int","int"], hero: "bool", why: "str", audience_before: "str", audience_after: "str"}],
 bindings: {}, rows: [{id: "str", kind: "str", scene: "str", frames: ["int","int"], owner: "LAB|SHOWRUNNER|STUDIO", payload: {}}]}
---
# I2. studio.layer/v1
{schema: "studio.layer/v1", layer: "str", pass: "str", xsheet_rev: "int",
 entries: {}, cheats: [{shot: "str", target: "str", delta: {}, why: "str"}]}
---
# I3. studio.ticket/v1 & I4. studio.work-order/v1
{schema: "studio.ticket/v1", id: "str", node: "str", role: "str", attempt: "int", lane: "str",
 xsheet_rev: "int", xsheet_slice_sha256: "<64-hex>", medium: "str",
 manuals: [{path: "str", sha256: "<64-hex>"}],
 commission_memo: "{goal, arc, tricky_moments[], locked[], open[], passes_if[]}|null",
 triggered_tools: [{tool_id: "str", reason: "str"}],
 recipe_sha256: "<64-hex>", lesson_ids: ["str"], proven_assets: ["str"], purpose: "production|proof",
 available_tools: ["str"], views_requested: ["str"], budget_remaining: {}}
---
{schema: "studio.work-order/v1", ticket_id: "str", used: ["str"],
 skipped: [{tool_id: "str", reason: "str"}], added: [{tool_id: "str", reason: "str"}],
 flags: [{to_dept: "str", frames: ["int","int"], detail: "str"}],
 checked: ["str"], least_sure: "str", offers: [{kind: "str", path: "str", when: "str|null"}], waivers: [{code: "ERR_*", reason: "str"}]}
---
# I5. studio.receipt/v1 & I6. studio.tool-card/v1
{schema: "studio.receipt/v1", tool_id: "str", version: "str", ticket_id: "str|null",
 inputs_sha256: {}, outputs_sha256: {}, metrics: {}, elapsed_s: "float", at: "RFC3339"}
---
{schema: "studio.tool-card/v1", tool_id: "str", department: "str", doors: ["A", "B"], summary: "str",
 trigger_expr: "str|null", cost: "light|heavy|gpu", lane: "str", cli_command: "str",
 worker: "str|null", emits_checks: ["ERR_*"], loop_back_dept: "str"}
---
# I7. studio.medium-pack/v1 & I8. studio.desk/v1
{schema: "studio.medium-pack/v1", name: "str", version: "str", renderer: "BLENDER_EEVEE|CYCLES",
 cadence: [1, 2, 3], face_strategy: "anatomical|planar|replacement|none",
 squash_stretch_max: "float", hold_motion_band: {min_px_f: "float", max_px_f: "float"},
 tripwire_thresholds: {}, exempt_tripwires: ["ERR_*"], notes_path: "str"}
---
{schema: "studio.desk/v1", package_sha256: "<64-hex>", purpose: "episode|audition|board|probe",
 status: "accepted|refused", prod_id: "str|null", reason_code: "ERR_*|null",
 resolved_fates: {}, at: "RFC3339"}
---
# I9. studio.project-event/v1 & I10. studio.epoch/v1
{schema: "studio.project-event/v1", seq: "int", prod_id: "str", epoch: "int",
 type: "ticket_open|ticket_submit|tripwire|critic|route|seal|owner_decide|deliver|case|adopt|revert",
 ref_id: "str", payload_sha256: "<64-hex>", at: "RFC3339"}
---
{schema: "studio.epoch/v1", prod_id: "str", epoch: "int", host_id: "str",
 lease_started: "RFC3339", heartbeat_at: "RFC3339", lease_ttl_s: 180}
---
# I11. studio.vfx-brief/v1 & I12. studio.vfx-cache/v1
{schema: "studio.vfx-brief/v1", id: "str", scene: "str", frames: ["int","int"],
 phases: {anticipation: [], initiation: [], peak: [], sustain: [], decay: [], residue: []},
 layers: [{kind: "str", builder: "str", params: {}}], face_clear_verified: "bool"}
---
{schema: "studio.vfx-cache/v1", brief_id: "str", scene: "str", format: "abc|vdb",
 preroll_frames: 240, frame_range: ["int","int"], files: [{path: "str", sha256: "<64-hex>"}]}
---
# I13. studio.rig-profile/v1 & I14. studio.state-delta/v1
{schema: "studio.rig-profile/v1", actor: "str", archetype: "str", blender_version: "str",
 arkit_shapes: ["str"], rom_volume_ratio: ["float","float"], hand_macros: ["str"],
 bounds_m: ["float","float","float"], script_free: "bool", master_sha256: "<64-hex>"}
---
{schema: "studio.state-delta/v1", scene: "str", frame: "int",
 changes: [{target_id: "str", kind: "prop|door|light|damage", prop: "str", value: {}}]}
---
# I15. studio.case/v1 & I16. studio.change/v1
{schema: "studio.case/v1", id: "str", prod_id: "str", door: "A|B", ticket_id: "str", department: "str",
 medium: "str", engine: "BLENDER_EEVEE|CYCLES", kind: "craft|bug", source: "tripwire|critic|owner|lab|strike",
 finding: {code: "ERR_*|null", note: "str", frames: ["int","int"]}, predicates: ["str"],
 xsheet_slice_sha256: "<64-hex>", recipe_sha256: "<64-hex>", before_sha256: "<64-hex>",
 after_sha256: "<64-hex>", knob_deltas: {}, skipped_tool: "str|null"}
---
{schema: "studio.change/v1", id: "str", home: "default|trigger|lesson", department: "str", medium: "str",
 engine: "str", when: "str|null", target: "str", value: {}, evidence: ["str"], wins: "int",
 losses: "int", level: "int", status: "proposed|adopted|rejected|retired", commit: "str|null"}
---
# I17. studio.library-item/v1
{schema: "studio.library-item/v1", id: "str", kind: "rig|clip|hand_pose|light_rig|material|vfx_setup",
 department: "str", medium: "str", engine: "str", when: "str|null",
 files: [{path: "str", sha256: "<64-hex>"}], used: "int", clean: "int"}
```

---

## 13. Unified CLI Contract (`studio.py`) & Exit Codes

All operations run through one top-level entrypoint `studio.py` using `12` verbs. Every verb supports `--json`, returning `{ok, verb, schema: "studio-cli/v1", data, warnings, error}` and strict exit codes: **`0`** success / owner pause, **`1`** runtime/infra/Drive fault, **`2`** CLI/schema/syntax error, **`3`** tripwire/gate `Stop` block, **`4`** OOM/timeout/budget exceeded.

| # | Verb | Subcommands |
|---|---|---|
| `1` | `project` | `new`, `where`, `next`, `submit`, `decide`, `note`, `options`, `resume`, `watch`, `status`, `archive` |
| `2` | `intake` | `analyze`, `frames`, `track`, `observe`, `package` *(Door B Desk)*, `probe` *(Door B capability probe)* |
| `3` | `plan` | `init`, `validate`, `beats`, `shots`, `xsheet`, `budget` |
| `4` | `asset` | `list`, `register`, `build`, `inspect`, `turnaround`, `master` |
| `5` | `world` | `build`, `dress`, `inspect`, `export` |
| `6` | `character` | `inspect`, `face`, `bind`, `rom`, `smoke` |
| `7` | `motion` | `compile`, `retarget`, `solve`, `smoke` |
| `8` | `physics` | `bake`, `verify`, `smoke` |
| `9` | `render` | `previs`, `still`, `shot`, `sequence`, `batch`, `seal`, `chunks`, `assemble` |
| `10` | `audio` | `voice` *(Door A)*, `align` *(Door A)*, `finish` (`§7.2`), `check` |
| `11` | `verify` | `views` (11 plates), `preflight`, `audit`, `capabilities`, `conformance`, `regression`, `doctor`, `smoke`, `benchmark` |
| `12` | `release` | `approve` *(Door A)*, `deliver` *(Door B)*, `package`, `scan-leaks`, `ghost-test`, `notebook` *(`--report`, `--run`, `--why <id>`, `--revert <id>`)* |

---

## 14. Three-Phase Restructuring Plan (`R1`–`R3`) & 1:1 Traceability

Each phase lands cleanly on top of the existing implementation (`485` core `.py` modules, `18` Blender workers, `216` consolidated tests) with zero forward dependencies. Every section, package, worker, schema, CLI verb, and `ERR_*` code maps 1:1 to a concrete sub-phase and runnable test target. **Phase labels (`R1`–`R3`, `Phase 1`, `TODO: Phase 2`) belong strictly in this plan and phase test filenames — never in production code, comments, docstrings, schemas, CLI output, or directing docs; every implementation must read as one unified, native system (`§0`, Invariant 8).**

### 14.1 Master 1:1 phase traceability matrix

| Phase | Sections Owned | Packages / Trees Touched | Schemas Locked | `ERR_*` Codes Asserted | CLI Verbs Exercised |
|---|---|---|---|---|---|
| **`R1`** | `§0`, `§1`, `§2`, `§6.1`, `§7.1`, `§10`, `§11`, `§12`, `§13` | `wire/`, `studio/{core,toolbox,reference,assets,rig,worlds,look,layout,anim,fx,sound,render,review}/`, `mediums/`, `docs/`, `agents/`, `blender/` (18 cards), `tests/` | `W1`, `W2`, `W7`, `I6`, `I7`, `I13` | `ERR_GHOST_IDENTIFIER`, `ERR_PRIVATE_LEAK`, `ERR_MEDIUM_CORE_LEAK`, `ERR_TOOL_UNREGISTERED`, `ERR_ORPHAN_MODULE`, `ERR_TOOL_INDEX_OVERFLOW`, `ERR_SCHEMA`, `ERR_CLOCK_MISMATCH`, `ERR_SANDBOX_VIOLATION`, `ERR_GEOMETRY_QC`, `ERR_RIG_DEFORM`, `ERR_SET_INTEGRITY` | `asset {list,register,build,inspect,turnaround,master}`, `world {build,dress,inspect,export}`, `character {inspect,face,bind,rom,smoke}`, `motion {compile,retarget,solve,smoke}`, `physics {bake,verify,smoke}`, `verify {doctor,conformance,regression,smoke,capabilities}`, `release {ghost-test,scan-leaks}` |
| **`R2`** | `§3.1–3.2`, `§4`, `§5`, `§6.2–6.8`, `§7.2` | `studio/core/xsheet.py`, `studio/story/`, `studio/pipeline/`, `studio/review/`, `studio/sound/finisher.py`, `studio/render/assembly.py`, `agents/` | `I1`–`I5`, `I9`, `I10`, `I11`, `I12`, `I14` | `ERR_AUTHORITY_VIOLATION`, `ERR_PROTECTED_PATH`, `ERR_UNRECEIPTED_OUTPUT`, `ERR_EPOCH_CONFLICT`, `ERR_STRIKE_LIMIT`, `ERR_BUDGET_EXCEEDED`, `ERR_FRAMING_FAULT`, `ERR_ANIM_CONTACT`, `ERR_ANIM_POSE`, `ERR_ANIM_TIMING`, `ERR_GAZE_MISS`, `ERR_HOLD_FROZEN`, `ERR_FX_CACHE`, `ERR_LIGHT_CONTINUITY`, `ERR_VOICE_ALTERED`, `ERR_STEM_RESIDUAL`, `ERR_LOUDNESS`, `ERR_AV_SYNC` | `project {new,where,next,submit,decide,note,options,resume,watch,status,archive}`, `intake {analyze,frames,track,observe}`, `plan {init,validate,beats,shots,xsheet,budget}`, `audio {voice,align,finish,check}`, `render {previs,still,assemble}`, `verify {views,preflight,audit}`, `release approve` |
| **`R3`** | `§3.3–3.4`, `§7.3–7.6`, `§8`, `§9` | `studio/bridge/`, `studio/anim/bridge.py`, `studio/render/{sealed_build,chunks,sequence_runner}.py`, `blender/studio_{scene_render,probe}_worker.py`, `studio/notebook/`, `tests/bench/` | `W3`–`W6`, `W8`–`W13`, `I8`, `I15`–`I17` | `ERR_PROTOCOL_DRIFT`, `ERR_MUST_UNAVAILABLE`, `ERR_DOOR_MISMATCH`, `ERR_ISOLATION_BREACH`, `ERR_RENDER_INTEGRITY`, `ERR_RENDER_OOM`, `ERR_DRIVE_SCOPE`, `ERR_DRIVE_CONFLICT`, `ERR_PACKAGE_INCOMPLETE`, `ERR_HASH_MISMATCH`, `ERR_EXTRA_FILE`, `ERR_KNOB_BOUNDS`, `ERR_SCOPE_CONTAMINATION`, `ERR_MULTI_VARIABLE`, `ERR_REPEAT_CHANGE`, `ERR_VARIETY_COLLAPSE`, `ERR_JUDGE_UNRELIABLE`, `ERR_RECIPE_MISSING` | `intake {package,probe}`, `render {seal,chunks,shot,sequence,batch}`, `verify benchmark`, `release {deliver,package,notebook}` |

### 14.2 `R1` — Rebrand, Package Consolidation, Tool Cards, Medium Packs & `wire/`

- **Test target:** `python3 -m unittest tests/test_r1_structure.py -v`
- **Sub-phases (execute strictly in order):**
  - **`R1.1` Goldens & Backup:** Capture baseline test results and reference renders under `$STUDIO_PRIVATE_ASSETS/cache/r0_goldens/`.
  - **`R1.2` Removal Ledger (`§1.3`):** Archive `roblox_adapter/` (incl. `starter_profile.py`); extract remaining imported helpers from `bounce/` and delete; move `assets/avatars_classic/`, `private_starter/`, and `cache/` to `$STUDIO_PRIVATE_ASSETS`; delete `10` legacy root `.py` CLIs (+ `tools/*`, `scripts/*` shims), `dependency_lock.py`, `studio_pipeline/{releases,rsi}.py`, `director_engine/creative/{channel_b,knowledge}.py`, `production_engine/{editions,handoff_intake,inventory,kernel,kernel_graph,project_state,workflow,workspace}.py`, `production_engine/memory/*` + `governance.lock`, and `audio_tools/linked_master.py`.
  - **`R1.3` Mechanical `git mv` (`§1.2–1.3`):** Move all surviving files into the `studio/` packages (incl. exact `production_engine/` split table, `runtime.py` & `broker.py` into `L0 studio/core/`, `vfx_engine/compositor.py` into `studio/look/`, `production_studio.py` → `studio.py`), fold `tests_slices/` & `tests_characters/` into `tests/`, rewrite imports.
  - **`R1.4` Wire, Clock & Vocab (`§7.1`, `§8.1`, `§12.1`):** Vendor `wire/` (`craftlab-wire/v6.3`: `W1 protocol.lock`, 12 schemas, 5 vocabs, 6 golden vectors incl. `camera_punch_in.json`, 4 fixtures); switch `studio/core/clock.py` from floor → `ceil`; normalize `studio/rig/facial.py` to `AU1`..`AU45` + 15-shape Tier-1 ARKit core; verify Blender 5.x engine readback (`BLENDER_EEVEE`).
  - **`R1.5` Tool Cards & Zero-Truncation Atlas (`§2.2`):** Delete `4 KB` truncation in `studio/toolbox/catalog.py`; implement AST `trigger_expr` evaluator (`cards.py`, zero `eval()`); author `studio.tool-card/v1` for every `studio.py` subcommand and all `18` `blender/studio_*.py` workers; auto-generate `docs/system/TOOLS.md`.
  - **`R1.6` Medium Packs & Conformance (`§1.4`):** Author all `8` `mediums/<pack>/{pack.json,NOTES.md}` using exact §1.4 numeric defaults and build `tests/bench/conformance_cup.xsheet.json`.
  - **`R1.7` Docs & Agents (`§10.1–10.2`):** Author `AGENTS.md`, `CLAUDE.md`, `agents/` (13 files), `docs/{front,craft,bridge,system}/`, `.skills/craftlab-studio/SKILL.md`; distill `CINEMATIC_ATELIER.md` **ch. `01–04`, `07`** (reading material, rival films, deciding ideas, dramatic world/objects/light/space) into `docs/front/STORY.md` and `docs/craft/{SETS,ASSETS,STAGING_CAMERA,LIGHT_COMP}.md`; pass the **11/11 `R1` Directing-Comprehension Check** (`§10.2`); only then delete superseded root `.md` files (keeping `CINEMATIC_ATELIER.md` strictly as read-only harvest source until `R3` closes), `handbook/`, `bounce/*.md`, and `.skills/roblox-production-studio/`.
- **Pass assertions:**
  1. `studio.py release ghost-test --json` & `scan-leaks --json` return `0` hits; negative fixtures trigger `ERR_GHOST_IDENTIFIER` (incl. `Roblox`, `RBX`, `RRS`, `RC2`, `Studs`) and `ERR_PRIVATE_LEAK`.
  2. `tests/core/test_import_layers.py` passes `0` upward/circular imports (`L0` `runtime`/`broker` callable from `L1`); `wire/vectors/clock.json` passes all `6` vectors (`ERR_CLOCK_MISMATCH` on bad input).
  3. All `18` workers and all `12` CLI verbs have Tool Cards; invalid `trigger_expr` raises `ERR_SCHEMA`; missing card, orphan module, and >`24`-tool/`3,200`-byte index raise `ERR_TOOL_UNREGISTERED`, `ERR_ORPHAN_MODULE`, `ERR_TOOL_INDEX_OVERFLOW`.
  4. `studio.py verify conformance --all-mediums` passes all `8` packs with zero core branches (`ERR_MEDIUM_CORE_LEAK` on branch injection).
  5. `studio.py asset inspect`, `world inspect`, `character rom`, `motion smoke`, `physics smoke`, `verify {doctor,capabilities,regression,smoke}`, and `3`-layer sandbox negative test (`ERR_SANDBOX_VIOLATION`, `ERR_GEOMETRY_QC`, `ERR_RIG_DEFORM`, `ERR_SET_INTEGRITY`) pass with zero regression against `r0_goldens/`.

### 14.3 `R2` — X-Sheet, Text Layers, Build-Graph Pipeline, Sub-Agents, Critic & Audio Finisher

- **Test target:** `python3 -m unittest tests/test_r2_pipeline.py -v`
- **Sub-phases (execute strictly in order):**
  - **`R2.1` X-Sheet & Authority (`§3.1–3.2`, `I1`):** Implement `studio/core/xsheet.py` (`LAB`/`SHOWRUNNER`/`STUDIO` cell authority), `studio.py plan {init,validate,beats,shots,xsheet,budget}`, Door A intake (`intake {analyze,frames,track,observe}`), and animatic → X-sheet compiler.
  - **`R2.2` Text Layers & Scene Time (`§5.3`, `I2`):** Implement strict YAML parsers/compilers for all **5** department formats (`layout`, `anim`, `look`, `fx`, `sound`) in `studio/pipeline/layers.py`, re-key `living_hold.py` to `(actor_seed, scene_id, scene_time_s)`, and wire declared per-shot cheats + `camera_punch_in.json` (`§6.4`).
  - **`R2.3` Build Graph, Tickets & State (`§4`, `I3–I5`, `I9–I10`):** Implement `studio/pipeline/{pipeline,graph,tickets,receipts,events,store,watch}.py` (scene-relative hashing, hard/soft edges, `A/B/C` care levels, 3-part verbatim packets with `xsheet_slice_sha256`, `manuals[].sha256`, and `commission_memo`, `events/` projection, `lease.json` with `lease_ttl_s: 180`, 8-domain cause router, `1 attempt = 1 strike` two-strike escalation, and all `11` `project` subcommands).
  - **`R2.4` Views, Tripwires, Critic & Mid-Cleanup (`§4.4`, `§5.5–5.6`, `§10.2`):** Implement all `11` `verify views`, full stage/craft tripwires reading `mediums/<pack>/pack.json` thresholds, blind two-read Critic packet + both-orders A/B runner (`studio/review/critic.py`), and `agents/` session-start/pre-write host hooks. Distill `CINEMATIC_ATELIER.md` **ch. `05–06`, `08`** (argument/public visibility, people under pressure/listeners/action cost, cutting/reading windows/ear position across cuts) into `docs/craft/{ANIMATION,STAGING_CAMERA,SOUND_FINISH,DAILIES}.md` and `agents/critic.md`; sweep code and live docs for `0` leftover `production_studio.py`, `project_snapshot.json`, `Q1–Q12`, or `4 KB` truncation references.
  - **`R2.5` Dialogue-Safe Finisher (`§7.2`):** Implement `studio/sound/finisher.py` (`g_max` clamp, `|o_c[k]| < 1e-12` guard, `W=3841` SciPy centered min+mean, 30-step BS.1770-4 bisection, post-apply `4×` peak micro-trim, post-pitch SFX transient sync, BT.709 mux correlation) + `audio {voice,align,finish,check}`.
  - **`R2.6` Display-Space Graphics Assembly (`§6.7`):** Implement `studio/render/assembly.py` (post-`AgX` captions/cards/plates composite + `render {previs,still,assemble}`).
- **Pass assertions:**
  1. Mutating a `LAB` cell raises `ERR_AUTHORITY_VIOLATION`; direct write to `build/`/`events/`/`receipts/`/`wire/` raises `ERR_PROTECTED_PATH`; claiming an unreceipted file raises `ERR_UNRECEIPTED_OUTPUT`; epoch mismatch raises `ERR_EPOCH_CONFLICT`; budget cap raises `ERR_BUDGET_EXCEEDED` (exit `4`).
  2. Extending Scene 1 by 14 frames preserves Scene 2–3 hashes and reuses compiled builds verbatim; `wire/vectors/camera_punch_in.json` passes to `< 1e-9`.
  3. Negative fixtures trip `ERR_FRAMING_FAULT`, `ERR_ANIM_CONTACT`, `ERR_ANIM_POSE`, `ERR_ANIM_TIMING`, `ERR_GAZE_MISS`, `ERR_HOLD_FROZEN` (`true_freeze` + active-band packs), `ERR_FX_CACHE`, and `ERR_LIGHT_CONTINUITY`.
  4. `studio/sound/finisher.py` passes `wire/vectors/audio_finish.json` (incl. `o = 0` dialogue-only peak case with zero `NaN`/`ZeroDivisionError`): `max(a[n] - r[n]) <= 1e-12`, `max(abs(dialogue/g - placed)) <= 1e-5`, `max(abs(master - Σ stems)) <= 2e-6`, `-14.0 ± 0.05 LUFS`, `≤ -1.0 dBTP`, lag `≤ 48` samples, pitched SFX `±1` sample; negatives trip `ERR_VOICE_ALTERED`, `ERR_STEM_RESIDUAL`, `ERR_LOUDNESS`, `ERR_AV_SYNC`.
  5. Post-`AgX` graphics preserve exact hex colors (`ΔE == 0`) with `0` 3D renders on text edits; one complete Door A short passes `Lead → Specialists (verbatim 3-part packets + commission_memo) → verify {views,preflight,audit} → blind Critic → release approve`, proving loop-back routing and `ERR_STRIKE_LIMIT`.

### 14.4 `R3` — CraftLab Desk, Performance Bridge, Readback, Sealed GPU Delivery & Bench

- **Test target:** `python3 -m unittest tests/test_r3_bridge.py -v`
- **Sub-phases (execute strictly in order):**
  - **`R3.1` Door B Desk & Sandbox (`§3.3–3.4`, `I8`, `W2–W7`):** Implement `studio/bridge/{desk,probe,audition,board,deliver}.py`, `intake {package,probe}`, and `release {deliver,package}` with isolated `HOME`/`TMPDIR`/`XDG_CACHE_HOME`/`BLENDER_USER_CONFIG`, `allow_network=False`, `(S)` tools unregistered, and all `4` wire purposes (`probe`, `audition`, `board` with nullable proxy bindings, `episode`).
  - **`R3.2` Performance Bridge (`§7.3`):** Implement `studio/anim/bridge.py` (8-layer priority matrix, no-blink suppression mask, `t_10_90_ms` analytic curve length solver, gaze lag, visemes, Laban effort, Kendon retiming, per-medium `hold_motion_band`, Tier-1 MVP fallback resolution).
  - **`R3.3` Workers, Readback, Execution & Objections (`§7.4`, `W8–W10`):** Extend `blender/studio_scene_render_worker.py` and `blender/studio_probe_worker.py` with evaluated depsgraph `studio.readback/v1` (all `§7.4` fields), `studio.execution/v1` (`exact|approximated|baked|unavailable|dropped`), `studio.objection/v1`, internal `+240` pre-roll run-up, and optical punch-in marker probe.
  - **`R3.4` Sealed Build, Chunks & Redo (`§7.5`, `§8.2–8.5`, `W11–W13`):** Implement `studio/render/{sealed_build,chunks,sequence_runner}.py`, `render {seal,chunks,shot,sequence,batch}` (`go_<run>.json`/`stop_<run>.json`/`redo_<run>.json`, `previs_sha256`, `clamp(floor(600/t_frame), 1, 240)` chunking, `chunks/<chunk_id>.tar`, `void_e ≤ 0.02`, `30 s` `heartbeat.json`, 5-step OOM ladder, re-seal + server-side chunk adoption on redo, `Studio/07_Productions/` cold-machine sync).
  - **`R3.5` Bench, Craft Notebook & Native-Studio Final Cleanup (`§9`, `§10.2`):** Land all `12` `tests/bench/` X-sheets, the sealed scenes, `verify benchmark`, `studio/notebook/`, `core/{knobs,recipe}.py` and `studio.py release notebook`. Absorb `CINEMATIC_ATELIER.md` **ch. `09–10`** (ending reinterpretation, callbacks, inspectable drawings/sequences) into `docs/craft/DAILIES.md` and bench checks, **delete root `CINEMATIC_ATELIER.md`**, and run one final native-cohesion sweep so the repo root holds strictly `AGENTS.md`, `CLAUDE.md`, `README.md`, `studio.py`, and the clean `17`-package tree with zero orphaned shims, zero dead files, and zero phase labels in code or docs.
- **Pass assertions:**
  1. All `4` `wire/fixtures/` packages (`probe`, `audition`, `board`, `episode`) pass end-to-end with zero CraftLab imports and bit-exact `W1` lock match; negative fixtures trigger `ERR_PROTOCOL_DRIFT`, `ERR_MUST_UNAVAILABLE`, `ERR_DOOR_MISMATCH`, `ERR_ISOLATION_BREACH`, `ERR_DRIVE_SCOPE`, `ERR_DRIVE_CONFLICT`, `ERR_PACKAGE_INCOMPLETE`, `ERR_HASH_MISMATCH`, `ERR_EXTRA_FILE`.
  2. Evaluated `studio.readback/v1` diverges from input when a constraint is perturbed; `execution.json` reports every Tier-1 fallback incl. `baked`/`unavailable`; impossible eye-limit or peaky-dialogue requests emit `studio.objection/v1`.
  3. Previs renders from `sealed_build`; `redo_<run>.json` targeting Scene 2 re-seals into `<run+1>`, reopens only Scene 2, and adopts Scene 1 `chunks/<chunk_id>.tar` without re-rendering; seam violation triggers `ERR_RENDER_INTEGRITY`; exhausted OOM ladder triggers `ERR_RENDER_OOM`; simulated cold machine resumes cleanly from `Studio/07_Productions/` via `studio.py project where`.
  4. All `12` `tests/bench/` X-sheets compile, pass tripwires and run `verify benchmark` with `0` leaks (`ERR_PRIVATE_LEAK`).
  5. **The loop is proven, not assumed:** A compiler default planted to cause `ERR_FRAMING_FAULT` on a family of shots is corrected by a stub specialist in `3` productions; the Notebook mines it, proves it on scenes that did not teach it and adopts it, so the family then compiles clean with `0` tickets. A harmful change, a no-op change and a run with a missed planted defect are all rejected; a pinned show rebuilds byte-identically; `--revert` restores the old value.
  6. **Native-Studio exit check:** Root `CINEMATIC_ATELIER.md` and all legacy shims/docs are gone; `ghost-test`, `scan-leaks`, `test_import_layers`, and `verify {conformance,benchmark}` all pass with `0` stray phase labels or dead references — reading as one unified studio built from day one.
