# Door B Desk, Wire Intake & Drive Bridge (`docs/bridge/DESK.md`)

**Door B only.** This manual defines how CraftLab Studio receives, validates, isolates, executes, and returns packages from CraftLab across the shared `craftlab-wire/v6.3` contract (`W1–W13`). Zero Python cross-imports exist between the two repositories.

## 1. Shared Drive Ownership (One Writer per Folder)

| Drive Folder | Single Writer | Readers | Purpose |
| --- | --- | --- | --- |
| `Studio/01_Inbox/<package_sha>/` | CraftLab | Studio Desk | Incoming packages (`manifest.json`, `structure.json`, `bindings.json`, `speech.json`, `intent_list.json`, stems, tracks, `refs/`, `COMPLETE.json`) |
| `Studio/02_Technique_Ref_Library/` | Owner | Studio, CraftLab | License-cleared technique clips |
| `Studio/03_Library/` | Studio | Studio | Reusable Studio-private rigs, clips, light rigs, materials, VFX setups (zero show content) |
| `Studio/04_Show_Masters/<show>/<sha256>.blend` | Studio | Studio, CraftLab | Approved script-free `.blend` Show Masters pinned in Show Lock (immutable) |
| `Studio/05_Renders/<package_sha>/` | Studio | CraftLab, Owner | `desk.json` + `<run>/` (`heartbeat.json`, `previs/`, `chunks/<chunk_id>.tar`, `final/` bundle, `COMPLETE.json`) |
| `Studio/05_Renders/_capability/<cap_sha>/` | Studio | CraftLab | `studio.capability/v1` and evidence-sized probe clips |
| `Studio/07_Productions/<prod_id>/` | Studio | Studio | Event log, text layers, receipts, epoch `lease.json` for cold-machine resume |

Markers written under `_control/`: `go_<run>.json`, `stop_<run>.json`, `redo_<run>.json`, `ingested_<run>.json`, `released.json`.

## 2. Identical `wire/` Contract (`craftlab-wire/v6.3`)

Both repos vendor the exact same `wire/` tree:
- `wire/protocol.lock` (`W1`) — `protocol_version: "craftlab-wire/v6.3"` + bare `<64-hex>` SHA-256 of all `12` crossing schemas (`W2–W13`), `5` vocabularies (`action_units.yaml`, `effort.yaml`, `gesture.yaml`, `camera.yaml`, `prosody.yaml`), and `6` golden vectors (`clock.json`, `anchor_to_frame.json`, `camera_punch_in.json`, `intent_match.json`, `audio_finish.json`, `readback_sample.json`).
- Intake rejects any lock mismatch immediately (`ERR_PROTOCOL_DRIFT`).
- `COMPLETE.json` is uploaded **last** after MD5 verification against Drive metadata. Present `COMPLETE.json` with missing/short files waits as in-flight (`ERR_PACKAGE_INCOMPLETE`); full-size byte mismatch halts (`ERR_HASH_MISMATCH`); unlisted files fail (`ERR_EXTRA_FILE`).

## 3. Four Wire Purposes (`W2 craftlab.studio-package/v1`)

| Purpose | Input | Output |
| --- | --- | --- |
| `probe` | Minimal capability probe request | `studio.capability/v1` (`W7`) + evidence-sized clips (`120f_256px`, `240f_720p`, `2s_wav`) |
| `audition` | `design/` brief (cast, sets, look profile, test lines) | Character/set test reel + Show Master `.blend` digests + `recipe.json` (`W13`, `studio.finish-recipe/v1`) |
| `board` | Candidate scene rows + nullable proxy bindings | Grey previs MP4 (halts cleanly before `sealed_build`) |
| `episode` | Full compiled episode + locked Show Masters + `bindings.json` | `previs` (from `sealed_build`) → `go`/`stop`/`redo` → chunked final return bundle |

## 4. Door B Isolation Rules (Enforced by Code)

The Desk (`studio/bridge/desk.py`) executes Door B packages inside an isolated sandbox:
- Dedicated `HOME`, `TMPDIR`, `XDG_CACHE_HOME`, and `BLENDER_USER_CONFIG`.
- `allow_network = False`; Door A story/voice tools (`(S)`) are unregistered (`ERR_DOOR_MISMATCH`).
- Zero shared caches or private starter assets cross into Door B (`ERR_ISOLATION_BREACH`).
- Incoming package cells carry `LAB` authority in `studio.xsheet/v1`—Studio executes them faithfully or emits a structured `studio.objection/v1` (`W10`) when physically impossible. Never silently alter locked words, cuts, timings, or intents.

## 5. Return Bundle & Targeted Redo

- **`final/` bundle:** `film.mp4`, `master.wav`, `stems/{dialogue,music,sfx,ambience}.wav`, `readback.json` (`W8`), `execution.json` (`W9`), `objections.json` (`W10`), `receipt.json` (`W12`), `timing.json` *(informational telemetry)*, `COMPLETE.json`, plus `recipe.json` (`W13`) on audition runs.
- **Targeted redo (`redo_<run>.json`):** Reopens only the causing department for listed `frames[]`/`findings[]`, re-seals into `<run+1>`, and adopts unchanged `chunks/<chunk_id>.tar` via server-side Drive copy without re-rendering. Text-only revisions re-run `assemble` only.
- **Two-phase GPU control:** Previs renders strictly from `sealed_build`; `craftlab.control/v1` (`action: "go"`) pins `previs_sha256` before final chunked rendering starts. `heartbeat.json` updates every `30 s` (`heartbeat_stale_s = 150 s`).

## 6. CLI Entrypoints

- `studio.py intake package` / `studio.py intake probe` — Door B Desk intake and capability probe.
- `studio.py release deliver` / `studio.py release package` — Door B final return publication and leak-checked delivery.
