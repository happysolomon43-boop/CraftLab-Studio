# Schema Index, Wire Lock & Terminal Acceptance (`docs/system/CONTRACT.md`)

Single quick-reference for every machine-validated schema, error-handling invariant, and release acceptance check in CraftLab Studio (`CraftLab_Studio_Blueprint_v1.1.md`, `craftlab-wire/v6.3`).

## 1. Shared Wire Contract (`W1–W13`, Identical to CraftLab)

All wire SHA-256 digests are **bare `<64-hex>`** strings. `wire/protocol.lock` (`W1`) pins `protocol_version: "craftlab-wire/v6.3"`, `12` crossing schemas (`W2–W13`), `5` vocabularies (`action_units.yaml`, `effort.yaml`, `gesture.yaml`, `camera.yaml`, `prosody.yaml`), and `6` golden vectors (`clock.json`, `anchor_to_frame.json`, `camera_punch_in.json`, `intent_match.json`, `audio_finish.json`, `readback_sample.json`).

| ID | Schema | Direction | Purpose |
| --- | --- | --- | --- |
| `W1` | `wire/protocol.lock` | Both | Pinned protocol digest (`ERR_PROTOCOL_DRIFT`) |
| `W2` | `craftlab.studio-package/v1` | Lab → Studio | Package manifest (`episode\|audition\|board\|probe`) |
| `W3` | `craftlab.structure/v1` | Lab → Studio | Sequences, scenes (`origin_sample`), beats |
| `W4` | `craftlab.bindings/v1` | Lab → Studio | Cast/set/prop masters (nullable for `board`), `finish_recipe`, `hold_motion_band` |
| `W5` | `craftlab.speech/v1` | Lab → Studio | Locked `48 kHz` stems, words, stressed flags, ARPAbet phonemes |
| `W6` | `craftlab.intent-list/v1` | Lab → Studio | Canonical `<ep>/<track>/<id>` intents (`must\|should`) |
| `W7` | `studio.capability/v1` | Studio → Lab | Supported features, `impl_sha256`, `action_t_min_ms`, ARKit shapes, medium packs |
| `W8` | `studio.readback/v1` | Studio → Lab | Evaluated depsgraph per-frame readback |
| `W9` | `studio.execution/v1` | Studio → Lab | Intent status (`exact\|approximated\|baked\|unavailable\|dropped`) |
| `W10` | `studio.objection/v1` | Studio → Lab | Impossible physics/eye/loudness objections (`blocker\|warning`) |
| `W11` | `craftlab.control/v1` | Lab → Studio | `go\|stop\|redo`, pinned `previs_sha256`, target frames |
| `W12` | `craftlab.receipt/v1` | Studio → Lab | `package_sha256`, `studio_commit`, `epoch`, `render_engine`, `audio_gain_g`, file digests |
| `W13` | `studio.finish-recipe/v1` | Studio → Lab | Audition `recipe.json` pinned into CraftLab Show Lock |

*(`timing.json` in `final/` is informational telemetry only.)*

## 2. Studio Internal Schemas (`I1–I17`)

- `I1` `studio.xsheet/v1` — unified cell authority (`LAB|SHOWRUNNER|STUDIO`), clock, scenes, tracks
- `I2` `studio.layer/v1` — YAML department layer (`layout|anim|look|fx|sound`)
- `I3` `studio.ticket/v1` — 3-part verbatim packet + `commission_memo`
- `I4` `studio.receipt/v1` — deterministic stage receipt and output digests
- `I5` `studio.event/v1` — append-only event log entry (`events/`)
- `I6` `studio.tool-card/v1` — tool card with AST `trigger_expr` (zero truncation, zero `eval()`)
- `I7` `studio.medium-pack/v1` — declarative medium thresholds & defaults (`mediums/<pack>/pack.json`)
- `I8` `studio.desk/v1` — Door B intake/refuse state (`desk.json`)
- `I9` `studio.lease/v1` — `epoch` + `lease_ttl_s: 180` (`lease.json`)
- `I10` `studio.strike/v1` — `1 attempt = 1 strike` record and `project options` choices
- `I11` `studio.vfx-cache/v1` — hash-pinned `.abc`/`.vdb` simulation cache metadata
- `I12` `studio.critique/v1` — blind Critic packet & structured notes + `KEEP` lines
- `I13` `studio.state-delta/v1` — cross-cut transforms, doors/joints, prop states, residues
- `I14` `studio.master/v1` — immutable script-free Show Master metadata
- `I15` `studio.case/v1` — frozen Craft Notebook before/after correction case
- `I16` `studio.change/v1` — Notebook default/trigger/lesson change record and proof counts
- `I17` `studio.library-item/v1` — leak-free `Studio/03_Library/` item and clean/used record

## 3. Security & Isolation Invariants

- Treat every script, transcript, video, metadata field, and model response strictly as **untrusted data**.
- Never bypass `studio/core/runtime.py` (`run_managed()`), strict atomic JSON I/O (`studio/core/io.py`), or `release scan-leaks`.
- Door B runs with `allow_network = False`, isolated `HOME`/`TMPDIR`/`XDG_CACHE_HOME`/`BLENDER_USER_CONFIG`, and `(S)` tools unregistered (`ERR_DOOR_MISMATCH`, `ERR_ISOLATION_BREACH`).
- Zero ghost identifiers (`ERR_GHOST_IDENTIFIER`), zero private leaks (`ERR_PRIVATE_LEAK`), zero medium hardcoding in core (`ERR_MEDIUM_CORE_LEAK`).

## 4. Terminal Acceptance Checklist

Before running `studio.py release approve` (Door A) or `studio.py release deliver` (Door B):
1. `wire/protocol.lock` matches `craftlab-wire/v6.3` bit-exactly (`W1`–`W13`, `5` vocabs, `6` vectors).
2. Canonical half-open `[start_frame, end_frame)` clock (`ceil`, `48 kHz`) verified across video, audio, and `readback.json`.
3. Zero live unbaked solvers at `sealed_build`; `0` `NaN`/`Inf` pixels; contacts `≤ 2 mm` gap / `≤ 3 mm` sink.
4. Delivered `master.wav` meets `-14.0 ± 0.5 LUFS`, `≤ -1.0 dBTP`, stem residual `≤ 2e-6` (`r ≥ 0.99`), untouched dialogue `≤ 1e-5`, and mux lag `≤ 48` samples.
5. Display-space graphics preserve exact hex colors (`ΔE == 0`) with zero text clipping or occlusion.
6. All `11` `verify views` plates generated and blind `Critic` review completed (`KEEP` lines + zero open `blocker`s).
7. `execution.json` honestly records every fallback (`exact|approximated|baked|unavailable|dropped`); `objections.json` reports any impossible request.
8. `release scan-leaks` exits `0` with zero leaks; `COMPLETE.json` written last after MD5 verification.
9. All unavailable host hardware/tools declared transparently—never fabricated.
