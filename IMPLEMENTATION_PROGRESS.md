# CraftLab Studio — Restructuring Progress

Tracker for restructuring this repository to `CraftLab_Studio_Blueprint_v1.1.md` (`R1`–`R3`). Read `START_IMPLEMENTATION_README.md` first in every new chat.

*(The existing implemented codebase on `main` is the intact starting baseline; restructuring begins cleanly at `R1.1`.)*

## Resume Pointer

| Field | Value |
| --- | --- |
| **Blueprint** | `CraftLab_Studio_Blueprint_v1.1.md` (`craftlab-wire/v6.3`) |
| **Last Completed** | *None (reset to square one for `R1–R3` restructuring)* |
| **Next Active** | **`R1` — Rebrand, Package Consolidation, Tool Cards, Medium Packs & `wire/`** |
| **Active Sub-Step** | **`R1.1` Goldens & Backup** |
| **Open Blockers** | None |
| **Last Updated** | 2026-12-31 (UTC) |

---

## Phase & Sub-Phase Status

| Phase | Sub-Phase | Scope | Test Target | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `R1` | `R1.1` | Goldens & backup (`$STUDIO_PRIVATE_ASSETS/cache/r0_goldens/`) | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.2` | Removal ledger (`§1.3`) | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.3` | Mechanical `git mv` into `studio/` packages (`production_studio.py` → `studio.py`) | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.4` | Wire (`craftlab-wire/v6.3`), clock (`ceil`), & `AU1..AU45` + 15-shape Tier-1 vocab | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.5` | Tool cards (`studio.tool-card/v1`), AST `trigger_expr`, & `docs/system/TOOLS.md` | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.6` | `8` medium packs & `tests/bench/conformance_cup.xsheet.json` | `tests/test_r1_structure.py` | `todo` | — |
| `R1` | `R1.7` | Docs, `13` `agents/` files, `.skills/craftlab-studio/`, & `11/11` comprehension check | `tests/test_r1_structure.py` | `todo` | — |
| `R2` | `R2.1` | X-sheet & authority (`studio/core/xsheet.py`, `plan`, Door A `intake`) | `tests/test_r2_pipeline.py` | `todo` | — |
| `R2` | `R2.2` | `5` department YAML text layers, scene-time holds, & optical punch-in | `tests/test_r2_pipeline.py` | `todo` | — |
| `R2` | `R2.3` | Build graph, 3-part verbatim packets, events, leases, & `11` `project` subcommands | `tests/test_r2_pipeline.py` | `todo` | — |
| `R2` | `R2.4` | `11` `verify views`, tripwires, blind `Critic`, & agent hooks | `tests/test_r2_pipeline.py` | `todo` | — |
| `R2` | `R2.5` | Dialogue-safe audio finisher (`studio/sound/finisher.py`) | `tests/test_r2_pipeline.py` | `todo` | — |
| `R2` | `R2.6` | Display-space graphics assembly (`studio/render/assembly.py`) | `tests/test_r2_pipeline.py` | `todo` | — |
| `R3` | `R3.1` | Door B Desk & sandbox (`studio/bridge/`, `4` wire purposes) | `tests/test_r3_bridge.py` | `todo` | — |
| `R3` | `R3.2` | Performance bridge (`studio/anim/bridge.py`) | `tests/test_r3_bridge.py` | `todo` | — |
| `R3` | `R3.3` | Workers, `readback/v1`, `execution/v1`, `objection/v1`, & `+240` pre-roll | `tests/test_r3_bridge.py` | `todo` | — |
| `R3` | `R3.4` | Sealed build, tar chunks, `redo`, OOM ladder, & cold-machine sync | `tests/test_r3_bridge.py` | `todo` | — |
| `R3` | `R3.5` | `12` `tests/bench/` X-sheets, sealed scenes, & automated `§9` Craft Notebook | `tests/test_r3_bridge.py` | `todo` | — |

---

## Major Implementation Log

| Date (UTC) | Phase | What Was Implemented | Key Files | Verification Command & Result | Open Issues |
| --- | --- | --- | --- | --- | --- |
| — | — | *No restructuring implementations logged yet — starting from square one (`R1.1`).* | — | — | — |
