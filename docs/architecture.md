# Architecture & Execution Contracts

*Migrated from `Showrunner_Protocol.md` §§0–2 and updated for the P01 modular architecture.*

See [SHOWRUNNER.md](../SHOWRUNNER.md) for resident craft laws and [AGENT_GUIDE.md](../AGENT_GUIDE.md) for CLI syntax and verification commands.

## 1. Authority & Two-Scale Progression

- **User authority:** Story, authorized source media, rights, taste, external-service authorizations, and final acceptance criteria.
- **Studio authority:** Contracts, schemas, CAS hashes, and registered gate checks govern what can execute and advance. Working notes and checklists never override actual controller status or genuine media evidence.
- **Two scales kept in view:**
  1. **Film scale (8 stages):** Understand -> Previsualize -> Engineer -> Manufacture -> Integrate -> Realize -> Elevate -> Accept.
  2. **Subject scale (intrinsic to cinematic):** `S0` Design Brief -> `S1` Blockout -> `S2` Unified Form -> `S3` Deform/Articulation -> `S4` Look-Dev -> `S5` Master Locked (CAS committed). Integration verifies context and cinematic fulfillment.

## 2. Layered Dependency DAG

Lower layers must never import higher layers:

- **L0 `studio_core/`** — Stdlib only (`io.py`, `types.py`, `model_client.py`). Single source for strict JSON, atomic temp+fsync+replace writes, SHA-256 streaming digests, symlink-safe `safe_file()`, `MetreBounds`, `RationalFPS`, `EpistemicTag`, `AssetRevision`, and egress-gated `request_model()`.
- **L1 `assets/registry/`** — Immutable content-addressed blobs and revision index metadata (`asset-revision/v1`), accessed via `production_engine/asset_registry.py`.
- **L2 `production_engine/`** — `time_contracts.py` (half-open `[start, end)` rational clock), `asset_registry.py` (immutable CAS store), `project_state.py` (`project-snapshot/v1`), `workflow.py` (4-gate contract + `flock`, audio-optional), `cache.py` (stat-keyed `<50 ms`), `workspace.py` (`STUDIO_PROJECTS_ROOT`), `inventory.py` (read-only query + `ADAPTER_REGISTRY` / `discover_adapters()`), `editions.py` (3-bucket classifier + leak scanner).
- **L2–L3 `production_engine/runtime/` & `production_engine/verify/`** — `resource_broker.py`, `scene_compiler.py` (`scene-revision/v1`), `native_scene_blender.py`, `progressive_previs.py` (EEVEE Next proxy animatic), `verify/audit.py`, `verify/still_preflight.py`.
- **L4 `reference_engine/`** — Reference intake, tracking (`tracking.py`), adapter-neutral `ScenePlan` (`runtime.py`), render helpers.
- **L5 `director_engine/`** — Creative score contract (`model_contract.md`), editorial, semantic & continuity modules.
- **L6 `visual_asset_engine/`, `fabrication_engine/`** — Asset manufacture, sculpting, graphics fabrication, staged photography.
- **L7 `world_engine/`, `cinematic_engine/`** — Architecture recipes, dressing, multi-format lighting/camera/grade configs (up to `7680x4320`).
- **L8 `character_engine/`, `rigging_engine/`, `motion_engine/`, `physics_engine/`** — Identities, rigs, rational `timeline.py`, acting/motion tracks, physics simulations.
- **Optional `roblox_adapter/`** — Disabled by default in pure RRS mode (`STUDIO_ADAPTERS=roblox_adapter` opt-in). Core modules never import `roblox_adapter/`, `rbx`, or `bounce/tools/plan_story.py`.
- **L9 `audio_tools/`** — Speech synthesis, alignment, dialogue stems, mixing.

## 3. Canonical Data & World Conventions

- **World coordinates:** Right-handed Cartesian, `1.0 unit = 1.0 m`, `+Z` up, default object front `-Y` (camera rests looking `+Y`). Platform units (e.g., Roblox studs at `0.28 m`) convert strictly at adapter boundaries.
- **Timebase:** 0-based half-open integer frame intervals `[start, end)` (`frame_count = end - start`), exact rational FPS strings (`"24000/1001"`, `"24/1"`, `"30/1"`), and `48 kHz` audio sample rate.
  - Sample arithmetic: `24000/1001` = `2,002 samples/frame` (`192 fr = 8.008 s = 384,384 samples`); `24/1` = `2,000 samples/frame` (`192 fr = 8.000 s = 384,000 samples`); `30/1` = `1,600 samples/frame`; `1 s = 48,000 samples`.
- **Three-tier asset lineage:** `native_master` (immutable full-detail editable `.blend`) -> `production_native` (shot scene linking masters + `StateDelta`, avoiding duplicated heavy meshes) -> `export/LOD` (disposable derivatives).
- **Epistemic tags:** `observed`, `stated`, `inferred` (migrated from RC2 `"estimated"`), and `authored`.

## 4. Content-Addressed Asset Registry & Inventory Split

- **`production_engine/asset_registry.py`** owns immutable CAS blob storage (`assets/registry/objects/sha256/<ab>/<64-hex>`) and atomic `assets/registry/index.json` mapping `asset_id` -> revision metadata, tags, license, epistemic tag, and provenance.
- **`production_engine/inventory.py`** owns read-only discovery across installed libraries, registry records, and registered providers without upward engine imports.
- **`physics_engine/assets.py`** delegates through a read-through façade (`STUDIO_STRICT_REGISTRY=1` toggle) during migration.

## 5. Four-Gate Pipeline & Concurrency

`production_engine/workflow.py` exposes four clean gates returning `{gate, status, evidence_sha256, defects}`:

1. `gate_intake` — verifies source metadata, rights, and hash binding.
2. `gate_plan` — verifies plan schema, clock, and asset references.
3. `gate_render` — verifies preflight/encoded video/audio outputs and worker permits.
4. `gate_release` — verifies final review, edition leak scan, and release readiness.

All mutating operations acquire OS-level `fcntl.flock` locks (auto-released by the kernel on `SIGKILL`) so dead locks never strand a workspace.

## 6. Portable Resume & Non-Mutating RC2 Migration

- Every project stores `<project>/project_snapshot.json` (`schema: "project-snapshot/v1"`) capturing `active_fps`, `format_profile`, pinned `masters`, `shots`, `open_defects`, `failed_attempts`, and `pending_remote_jobs`.
- `production_studio.py project resume PROJECT` validates asset/shot digests, clears stale leases, and surfaces open defects and pending jobs.
- `production_studio.py project migrate SRC DST` copies `SRC` to `DST` (never modifying `SRC`), converts clocks to half-open `[start, end)`, maps `"estimated"` -> `"inferred"`, records legacy file hashes under `provenance.migrated_from`, and writes `DST/project_snapshot.json`.

## 7. Resource Broker & Quarantine

`production_engine/runtime/resource_broker.py` probes memory in strict order:
1. cgroup v2 (`memory.max`, `memory.current`)
2. cgroup v1 (`memory.limit_in_bytes`, `memory.usage_in_bytes`, ignoring sentinel `>= 1 << 60`)
3. `/proc/meminfo` (`MemTotal`, `MemAvailable`)
4. `os.sysconf` / conservative `4 GiB` fallback (`epistemic_tag: "inferred"`)

Hosts with `<= 8 GiB` enforce `max_workers = 1`. Soft ceiling is `75%`, hard kill ceiling is `85%` (`SIGTERM` -> `3 s` grace -> `SIGKILL` via `os.killpg`, exit code `4`), and hysteresis unlocks new leases only after usage remains `<= 70%` for `5.0 s`. Failed/OOM/timed-out scratch outputs move to `<project>/.quarantine/<job_id>/` alongside `failure.json`.

## 8. Three-Bucket Editions & Quarantine

`production_engine/editions.py` classifies files into:
- **`rrs`** — redistributable core, tests, lockfile, `LICENSES/SculptGL-MIT.txt`, `LICENSES/creative.md`, CC0 Kenney SFX WAVs.
- **`latest`** — everything in `rrs` plus quarantined optional `vendor/forma/` (GPL-3.0) and BigSoundBank raw WAVs (royalty-free for local commercial use, excluded from raw redistribution).
- **`private_excluded`** — `.git/`, `wheelhouse/`, `.quarantine/`, `keys.env`, `settings.json`, `assets/cache/`, `private_starter`, `vendor/blender_source/`, `vendor/blender_runtime/`, `__pycache__/`, planning/tracker docs, and demo preview video.

The leak scanner aborts packaging with exit code `3` on any hit.
