# Start Here — Restructuring Workflow README

This repo holds the **workflow and blueprint** for restructuring **CraftLab Studio** (`CraftLab_Studio_Blueprint_v1.1.md`) across separate AI chats (`R1` through `R3`) on top of the existing implemented codebase.

## 1. Core Workflow Files

| File | Purpose |
| --- | --- |
| `START_IMPLEMENTATION_README.md` | This handoff guide — read first in every new chat. |
| `IMPLEMENTATION_PROGRESS.md` | Live progress tracker (`Resume Pointer`, phase status table, and **Major Implementation Log**). |
| `CraftLab_Studio_Blueprint_v1.1.md` | Complete self-contained restructuring blueprint (`R1–R3`, `48` error codes, `W0–W12` + `I1–I18` schemas, `12`-verb `studio.py` CLI, full automated `§9` Craft Notebook / Studio-RSI). |
| `AGENTS.md` / `CLAUDE.md` | Identical operating instructions and Colab Tesla T4 Blender `5.3.1` rules for every coding agent session. |

## 2. Mandatory Progress-Tracking Rule (For Every AI Agent)

> **Update `IMPLEMENTATION_PROGRESS.md` after every major implementation — NOT only at the end of a phase.**

Whenever you finish a **major implementation** inside a phase, update `IMPLEMENTATION_PROGRESS.md` right away:
1. Add one concise row to **Major Implementation Log** (date UTC, sub-phase ID, what was implemented, key files changed, exact verification command + pass/fail result, and any open issue).
2. Update the **Resume Pointer** (`Last Completed`, `Next Active`, `Active Sub-Step`, `Open Blockers`, `Last Updated`) so a brand-new chat can continue with zero guesswork.
3. Flip the phase/sub-phase status in the **Phase & Sub-Phase Status** table (`todo` → `in_progress` → `done` / `blocked`).

**What counts as a major implementation?**
- Completing a sub-phase milestone (`R1.1`–`R1.7`, `R2.1`–`R2.6`, `R3.1`–`R3.5`).
- Completing a `git mv` package consolidation batch or deletion ledger batch.
- Wiring `wire/` (`craftlab-wire/v6.3`), tool cards, medium packs, text-layer parsers, Critic, audio finisher, Door B Desk, or the `§9` Craft Notebook.
- Passing the `11/11` `R1` Directing-Comprehension Check or a phase unittest gate (`tests/test_r{1,2,3}_*.py`).

*(Do **not** spam the log for tiny typo fixes, single-line edits, or intermediate failed retries — log completed, verified milestones.)*

## 3. Restructuring Sequence (`R1` → `R3`)

1. **`R1` — Rebrand, Package Consolidation, Tool Cards, Medium Packs & `wire/` (`R1.1–R1.7`):** Goldens & backup → removal ledger → mechanical `git mv` (`production_studio.py` → `studio.py`) → `wire/` (`craftlab-wire/v6.3`) + clock/vocab → zero-truncation tool cards → `8` medium packs → docs/agents + **`11/11` `R1` Directing-Comprehension Check** before deleting superseded root `.md` files.
2. **`R2` — X-Sheet, Text Layers, Build-Graph Pipeline, Sub-Agents, Critic & Audio Finisher (`R2.1–R2.6`):** X-sheet & authority → `5` department YAML layers → build graph/tickets/3-part verbatim packets → `11` views + tripwires + blind `Critic` → dialogue-safe audio finisher → display-space graphics assembly.
3. **`R3` — CraftLab Desk, Performance Bridge, Readback, Sealed GPU Delivery & Craft Notebook (`R3.1–R3.5`):** Door B Desk & sandbox → performance bridge → readback/execution/objections workers → sealed build/chunks/redo → `12` `tests/bench/` X-sheets + `studio/notebook/` (fully automated `19`-knob Studio-RSI).

## 4. Standing Implementation Rules

- **Read before acting:** In every new chat, read `START_IMPLEMENTATION_README.md`, `IMPLEMENTATION_PROGRESS.md`, and the active sub-phase section of `CraftLab_Studio_Blueprint_v1.1.md`.
- **Native, phase-free code (`§0`, Invariant 8):** Never place phase labels (`R1`–`R3`, `Phase 1`, `TODO: Phase 2`) inside production code, comments, docstrings, schemas, CLI output, or directing docs — phase labels live strictly in the blueprint plan, test filenames, and `IMPLEMENTATION_PROGRESS.md`.
- **Keep working code intact until its removal step:** Restructure cleanly on top of the existing implementation; never delete old directing docs until the `11/11` `R1` comprehension check passes (`R1.7`).
- **Keep working tests green; delete obsolete ones outright:** Never leave dead test stubs or a separate retirement ledger.
- **Cross-repo wire parity:** `wire/protocol.lock` (`craftlab-wire/v6.3`) and `W2–W12` schemas must stay byte-for-byte aligned with `CraftLab_Blueprint_v6.3.md` in `happysolomon43-boop/Craftlab`.
- **Stop at phase boundaries:** Run the phase verification command, update `IMPLEMENTATION_PROGRESS.md`, report honest pass/fail results, and wait before starting the next phase unless asked.

## 5. Copy-Paste Prompt for Any New Chat

> Read `START_IMPLEMENTATION_README.md`, `IMPLEMENTATION_PROGRESS.md`, and the active sub-phase section of `CraftLab_Studio_Blueprint_v1.1.md`.
>
> Continue from the **Resume Pointer** in `IMPLEMENTATION_PROGRESS.md` against this repo. Update `IMPLEMENTATION_PROGRESS.md` after **every major implementation** (not just at phase exit). Keep production code native and phase-free, match every schema/CLI/`ERR_*` contract 1:1, run the phase’s verification command, and report honest pass/fail results before moving to the next phase.
