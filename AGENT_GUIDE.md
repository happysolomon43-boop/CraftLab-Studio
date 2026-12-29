# Agent Guide

*Repository map, unified CLI, layer invariants, runtime safety, and verification commands for agents operating CraftLab Studio.*

Pair this technical guide with [SHOWRUNNER.md](SHOWRUNNER.md) for creative craft and [docs/architecture.md](docs/architecture.md) for system contracts.

## 1. Repository Map

| Path | Layer / Role |
|---|---|
| `studio_core/{io,types,model_client}.py` | **L0** — Stdlib-only strict JSON, atomic FS, SHA-256, `safe_file`, `RationalFPS`, `EpistemicTag`, egress-gated HTTP client. Zero `*_engine` or third-party imports. |
| `production_engine/` | **L2** — `time_contracts.py` (0-based `[start, end)`), `asset_registry.py` (CAS under `assets/registry/`), `project_state.py` (`project-snapshot/v1`), `workflow.py` (4 gates + `flock`, audio-optional), `cache.py` (stat-keyed `<50 ms`), `workspace.py`, `inventory.py` (`ADAPTER_REGISTRY` + `discover_adapters()`), `editions.py` (3-bucket classifier + leak scanner). |
| `production_engine/runtime/` | **L2–L3** — `resource_broker.py` (cgroup v2/v1 + meminfo 75/85/70% lease broker + `os.killpg` + `.quarantine/`), `scene_compiler.py` (`scene-revision/v1`), `native_scene_blender.py`, `progressive_previs.py` (EEVEE Next proxy animatic). |
| `production_engine/verify/` | **L2** — `audit.py` (media stream verification), `still_preflight.py` (representative stills & cut-boundary sheets via `run_managed()`), `metrics.py` (objective diagnostic metrics), `smart_verify.py` (stage×tier matrix, Dual-Channel Reference Guidance, critique packet denylist, review gate), `refinement_loop.py` (8-domain root-cause classifier, TRF solver, 2-strike rollback, Two-Speed Reinforcement). |
| `reference_engine/` | **L4** — Reference intake, tracking (`tracking.py`), adapter-neutral `ScenePlan` (`runtime.py`), render helpers, thin façade `common.py`. |
| `director_engine/` | **L5** — Creative score contracts (`creative/model_contract.md`), semantic/editorial modules. |
| `visual_asset_engine/`, `fabrication_engine/` | **L6** — Asset construction, surface/graphic fabrication, photography, sculpting, turnaround, modeling smoke. |
| `world_engine/`, `cinematic_engine/` | **L7** — Architecture recipes, dressing, multi-format lighting/grade/camera configs (up to `7680x4320`). |
| `character_engine/`, `rigging_engine/`, `motion_engine/`, `physics_engine/` | **L8** — Cast identities, Starter rig calibration, rational `timeline.py` (`ScalarTrack`/`Vec3Track`/`QuatTrack`, hemisphere-aligned `slerp`), kinematics, clips, rigid/weather/cache physics. |
| `audio_tools/` | **L9** — Speech synthesis/alignment/dialogue/mix helpers (optional providers loaded lazily). |
| `blender_runtime.py`, `settings.py`, `blender/` | External Blender `5.0+` discovery, `probe_host_profile()` (EGL + Cycles device order), `negotiate_render_backend()`, `run_managed()`, and headless workers (`studio_scene_worker.py`, `studio_scene_render_worker.py`, `studio_foundation_worker.py`). |
| `roblox_adapter/` | Optional domain adapter (disabled by default; enabled via `STUDIO_ADAPTERS=roblox_adapter`). Isolates `rbx/`, `blender/{props,rbx_import}.py`, `tools/`, `avatars/`, `avatars_classic/`, `build_avatar.py`, and `new_character.py`. |
| `.skills/` | Canonical single skill directory (10 skills). `.agent/skills.json`, `.agents/skills.json`, `.claude/skills.json` are non-symlink JSON adapters referencing `../.skills`. |
| `docs/` | 12 specialist craft & engineering manuals routed from `SHOWRUNNER.md`. |
| `tests/`, `tests_slices/` | 6 consolidated unittest suites (`core`, `assets`, `worlds_look`, `rig_motion_fx`, `editorial_audio`, `docs_contracts`), `regression_runner.py`, plus 6 unseen vertical slices and 8 negative controls in `tests_slices/`. (Adapter parity suites live in `roblox_adapter/tests/`.) |
| `LICENSES/` | Immutable third-party license/attribution notices (`SculptGL-MIT.txt`, `creative.md`, `Beta-Blox-MIT.md`). |

## 2. Unified 12-Verb CLI (`production_studio.py`)

Pass `--json` before or after any verb to receive the structured envelope:
`{"ok": bool, "verb": str, "schema": "studio-cli/v1", "data": ..., "warnings": [...], "error": ...}`

Exit codes: `0` ok · `1` runtime error · `2` usage/schema/path error · `3` gate or leak-scan failure · `4` OOM/timeout kill.

| Verb | Subcommands |
|---|---|
| `project` | `new`, `resume`, `migrate`, `status`, `archive` |
| `intake` | `analyze`, `frames`, `track`, `observe` |
| `plan` | `init`, `validate`, `beats`, `shots`, `budget` |
| `asset` | `list`, `search`, `register`, `build`, `inspect`, `turnaround` |
| `world` | `build`, `dress`, `inspect`, `export` |
| `character` | `inspect`, `face`, `bind`, `smoke` |
| `motion` | `compile`, `retarget`, `solve`, `smoke` |
| `physics` | `bake`, `verify`, `smoke` |
| `render` | `previs`, `still`, `shot`, `sequence`, `batch` |
| `audio` | `voice`, `align`, `mix`, `check` |
| `verify` | `preflight`, `audit`, `regression`, `doctor`, `smoke`, `capabilities`, `benchmark`, `release-parity` |
| `release` | `approve`, `package`, `scan-leaks`, `edition` |

Legacy root CLIs (`studio_tools.py`, `visual_asset_studio.py`, `make_video.py`, `cinematic.py`, `character_studio.py`, `motion_studio.py`, `physics_studio.py`, `recreate_video.py`) emit a stderr deprecation notice and remain forwarding shims until P12.

## 3. Runtime Safety, Sandbox & Resource Broker

- **Never spawn raw Blender subprocesses.** Always route headless Blender execution through `blender_runtime.run_managed(...)` (or `run_native(...)` for legacy callers), which enforces `flock` worker slots, `ResourceBroker` memory leases, sanitized env (`PYTHONNOUSERSITE=1`, secret/API keys stripped unless `allow_network=True`), `--background --factory-startup --disable-autoexec --python-exit-code 1`, process-group reaping (`os.killpg`), and `.quarantine/<job_id>/failure.json`.
- **Memory ceilings:** `75%` soft budget ceiling, `85%` hard kill ceiling (exit `4`), `70%` / `5 s` hysteresis cooldown. Constrained hosts (`<= 8 GiB`) enforce `max_workers = 1`.
- **Strict JSON & atomic writes:** Use `studio_core.io.read_json_strict()` (rejects duplicate keys, `NaN`/`Infinity`, oversized inputs) and `write_json_atomic()` (temp + fsync + `os.replace`) for all manifests, snapshots, and `bake.json` files.
- **No symlinks in workspaces/skills:** `production_engine.workspace.reservation()` and `safe_file()` reject symlinks; keep `.agent/.agents/.claude/skills.json` as plain JSON files.
- **Network egress:** Default offline. `studio_core.model_client.request_model()` blocks plaintext non-loopback URLs, redirects, and unconsented egress (`allow_egress=True` or `STUDIO_ALLOW_EGRESS=1` required).
- **Private boundaries:** Never commit `settings.json`, `keys.env`, `wheelhouse/`, `.quarantine/`, personal Drive URLs, or private source identifiers. Run `production_studio.py release scan-leaks --bucket rrs --json` before packaging.

## 4. Layer DAG & Edit Invariants

- **Immutable files:** Do not alter `CINEMATIC_ATELIER.md`, `director_engine/creative/model_contract.md`, `LICENSES/*`, `visual_asset_engine/construction/knowledge/handbook/TECHNIQUE_ATLAS.md`, or `SOURCE_PROVENANCE.md`.
- **Zero upward inversions:** `studio_core` imports stdlib only. `production_engine` core modules (`time_contracts`, `asset_registry`, `project_state`, `cache`, `workspace`, `inventory`, `verify/audit`, `runtime/resource_broker`) do not import `reference_engine`, `director_engine`, or `bounce`.
- **Retired modules:** Do not re-introduce any of the 18 retired P01/P02 `production_engine` modules (`art_direction`, `coordination`, `coordination_worker`, `craftsmanship`, `design_exploration`, `design_selection`, `elevation`, `methodology`, `progressive`, `progressive_design`, `progressive_native`, `reference_landmarks`, `surface_comparison`, `surface_studies`, `visual_quality`, `construction_timing`, `acceptance`, `review`).
- **Adapter features:** Town, Starter, Atelier, contact-craft and R15 code lives in `roblox_adapter/`. Core asks for it through `studio_core/extensions.py` and fails closed; enable it with `STUDIO_ADAPTERS=roblox_adapter`.
- **Timing precision:** Use 0-based half-open `[start, end)` integer frame clocks. Preserve `1e-8` second timestamp epsilons in `roblox_adapter/rigging/starter_profile.py` keyframe lookup/validation.
- **Optional dependencies:** Keep `pocketsphinx`, `edge-tts`, `faster-whisper`, `kokoro-onnx`, and cloud APIs out of core `requirements.txt` and default `setup_check.py`.

## 5. Verification & Environment Commands

```bash
# Offline environment & stack checks
python3 setup_check.py --offline-core
python3 production_studio.py verify doctor --offline-core --json
python3 production_studio.py verify doctor --json           # full check (exits 1 if Blender absent)

# Offline wheelhouse installation (no PyPI)
python3 dependency_lock.py verify requirements.lock --wheelhouse wheelhouse
python3 dependency_lock.py install requirements.lock --wheelhouse wheelhouse

# Test suites
python3 -m unittest discover -s tests/core -v
python3 -m unittest discover -s tests/assets -v
python3 -m unittest discover -s tests/worlds_look -v
python3 -m unittest discover -s tests/rig_motion_fx -v
python3 -m unittest discover -s tests/editorial_audio -v
python3 -m unittest discover -s tests/docs_contracts -v
python3 -m unittest discover -s roblox_adapter/tests -v  # optional adapter parity

# Leak scan & frozen archive regression
python3 production_studio.py release scan-leaks --bucket rrs --json
python3 production_studio.py verify regression /tmp/archive.tar.gz --suite tests/core --suite tests/docs_contracts --json
```

When Blender is absent on a headless host, report Blender-dependent checks honestly as unavailable/skipped rather than mocking renders or claiming visual acceptance.

## Shared Google Drive Dual-Workspace (`CraftLab_Studio_Workspace/` ↔ `CraftLab_Workspace/`)

Clean, data-only Drive layout for companion handoffs and telemetry (zero raw creator corpora):

- `01_Handoff_Inbox/` — firewall-clean `studio-handoff/v1` bundles (`intent`, `screenplay`, optional `DIRECTORS_MASTER_SCRIPT.md`, `narrative_graph`, `series_bible`, `audio_cues`, `anchor_pack`)
- `02_Animation_Ref_Library/` — Channel A animation medium references synced to local gitignored `assets/cache/ref_library/`
- `03_Shared_Assets_And_Worlds/` — reusable approved assets and world kits
- `04_Active_Projects/` — active production workspaces
- `05_Renders_And_Reviews/` — `preview.mp4` / `out.mp4`, `review_record.json`, `beat_timing_report.json`, `studio_postmortem.json`, `reinforcement_ledger.jsonl`
- `06_Release_And_Memory/` — paired edition manifests, parity reports, and memory snapshots
