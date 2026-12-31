# Studio Architecture & Pipeline (`docs/system/PIPELINE.md`)

CraftLab Studio runs **one unified 3D execution spine** serving two doors:
- **Door A (Standalone):** full creative production (`Showrunner` + `Story` + voice/align + 3D spine → `Approved`).
- **Door B (CraftLab Desk):** receives locked `craftlab-wire/v6.3` packages (`W1–W13`) in an isolated sandbox with `(S)` tools unregistered → `Delivered`.

Both doors converge on the exact same `studio.xsheet/v1` (`I1`) and build-graph pipeline (`studio/pipeline/`).

## 1. Strict Downward-Only Import Graph (`17` Packages)

Lower layers never import higher layers:

| Layer | Packages | Responsibility |
| --- | --- | --- |
| **`L0`** | `studio/core/` | Stdlib + core contracts: `io.py`, `types.py`, `clock.py` (`ceil`), `schemas.py`, `checks.py`, `xsheet.py`, `model_client.py`, `obj_import.py`, `settings.py`, `runtime.py` (`run_managed()`), `broker.py`, `knobs.py`, `recipe.py` |
| **`L1`** | `studio/toolbox/`, `studio/reference/`, `studio/assets/`, `studio/rig/`, `studio/worlds/`, `studio/look/`, `studio/layout/`, `studio/anim/`, `studio/fx/`, `studio/sound/`, `studio/story/` | Domain builders, zero-truncation tool cards + AST `trigger_expr`, text-layer compilers, audio finisher (`finisher.py`), performance bridge (`bridge.py`) |
| **`L2`** | `studio/render/`, `studio/review/` | `sealed_build.py`, `chunks.py`, `sequence_runner.py`, `assembly.py` (post-`AgX` display-space comp), `cache.py`; `metrics.py`, `tripwires.py`, `views.py` (`11` plates), `critic.py`, `router.py`, `regression.py` |
| **`L3`** | `studio/bridge/`, `studio/pipeline/`, `studio/notebook/` | Door B Desk & wire delivery; build graph, tickets, receipts, events, leases, watch; Craft Notebook (`notebook` calls `pipeline`, never reverse) |

Zero Python cross-imports exist with CraftLab. All Blender 5.x execution (`18` workers in `blender/studio_*.py`) flows strictly through `studio/core/runtime.py` (`run_managed()`), using `BLENDER_EEVEE` (never `BLENDER_EEVEE_NEXT`) or `CYCLES`.

## 2. Canonical Coordinates, Clock & Storage

- **World coordinates:** right-handed Cartesian, `1.0 unit = 1.0 m`, `+Z` up, local front `-Y`.
- **Rational clock (`studio/core/clock.py`):** 0-based half-open intervals `[start_frame, end_frame)`, `48 kHz` audio, exact rational FPS (`"24000/1001"`, `"24/1"`, `"30/1"`), **`ceil` frame rounding**.
- **Scene-relative hashing:** build-graph digests and living holds (`(actor_seed, scene_id, scene_time_s)`) are keyed per scene with whole-frame scene origins, so editing Scene 1 never invalidates Scenes 2–5.
- **Asset lineage:** immutable `native_master` `.blend` (`Studio/04_Show_Masters/` or `Studio/03_Library/`) → `production_native` shot scene linking masters + `StateDelta` → disposable `export/LOD`.
- **Private assets:** avatars, caches, and private starter packs stay outside git under `$STUDIO_PRIVATE_ASSETS`. Zero edition buckets (`rrs`/`latest` retired); `release scan-leaks` guards every publication.

## 3. Resource Broker & Quarantine (`studio/core/broker.py`)

Probes host memory in strict order:
1. cgroup v2 (`memory.max`, `memory.current`)
2. cgroup v1 (`memory.limit_in_bytes`, `memory.usage_in_bytes`, ignoring sentinel `≥ 1 << 60`)
3. `/proc/meminfo` (`MemTotal`, `MemAvailable`)
4. `os.sysconf` / conservative `4 GiB` fallback

Hosts `≤ 8 GiB` enforce `max_workers = 1`. Soft ceiling `75%`, hard kill ceiling `85%` (`SIGTERM → 3 s → SIGKILL`, exit code `4`), hysteresis unlock after `≤ 70%` for `5.0 s`. Failed outputs quarantine under `.quarantine/<job_id>/`.

## 4. Event-Sourced State & Leases (`studio/pipeline/`)

- No hand-edited snapshot JSON is authoritative. `studio.py project where` replays `events/` + receipts + `lease.json` (`lease_ttl_s: 180`), syncs `Studio/07_Productions/<prod_id>/`, checks Drive markers, and prints the exact next ticket or owner pause.
- Mutating operations acquire OS-level `fcntl.flock` locks.

## 5. Unified 12-Verb CLI (`studio.py`)

Every verb supports `--json` returning `{ok, verb, schema: "studio-cli/v1", data, warnings, error}` and strict exit codes: **`0`** success / pause, **`1`** runtime/infra/Drive fault, **`2`** CLI/schema/syntax error, **`3`** tripwire/gate `Stop`, **`4`** OOM/timeout/budget exceeded.

| # | Verb | Subcommands |
| --- | --- | --- |
| `1` | `project` | `new`, `where`, `next`, `submit`, `decide`, `note`, `options`, `resume`, `watch`, `status`, `archive` |
| `2` | `intake` | `analyze`, `frames`, `track`, `observe`, `package`, `probe` |
| `3` | `plan` | `init`, `validate`, `beats`, `shots`, `xsheet`, `budget` |
| `4` | `asset` | `list`, `register`, `build`, `inspect`, `turnaround`, `master` |
| `5` | `world` | `build`, `dress`, `inspect`, `export` |
| `6` | `character` | `inspect`, `face`, `bind`, `rom`, `smoke` |
| `7` | `motion` | `compile`, `retarget`, `solve`, `smoke` |
| `8` | `physics` | `bake`, `verify`, `smoke` |
| `9` | `render` | `previs`, `still`, `shot`, `sequence`, `batch`, `seal`, `chunks`, `assemble` |
| `10` | `audio` | `voice`, `align`, `finish`, `check` |
| `11` | `verify` | `views`, `preflight`, `audit`, `capabilities`, `conformance`, `regression`, `doctor`, `smoke`, `benchmark` |
| `12` | `release` | `approve`, `deliver`, `package`, `scan-leaks`, `ghost-test`, `notebook` *(`--report`, `--run`, `--why`, `--revert`)* |
