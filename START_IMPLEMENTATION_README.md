# Start Here — Implementation Workflow README

This folder holds the **workflow and blueprint** for implementing `Studio_Production_Implementation_Plan.md` across separate AI chats against the clean **RC2** studio baseline.

## 1. Files in `Application Blueprints/`

| File | Purpose |
| --- | --- |
| `START_IMPLEMENTATION_README.md` | This handoff guide — read first in every new chat. |
| `IMPLEMENTATION_PROGRESS.md` | Live progress tracker (`Resume Pointer`, phase status table, and **Major Implementation Log**). |
| `Studio_Production_Implementation_Plan.md` | Complete self-contained engineering blueprint (`P01–P13` + `M1`). |

## 2. Immutable Source Baselines (Never Edit In Place)

- **Working baseline:** `Current System/Roblox_Reference_Studio_Latest_RC2.zip` (`1Hbwe4aSmDDUNfn1Yv4BoOv-GrXV7iEss`)
- **Redistributable parity baseline:** `Redistributable System/Roblox_Reference_Studio_RRS_RC2.zip` (`1jsK5Ks_s5K0aa1BuME6S3Jr8pQE4QTeC`)

Both ZIPs already contain the updated `Showrunner_Protocol.md` (`1,460L`), cleaned `CINEMATIC_ATELIER.md` (`577L`), and cleaned `director_engine/creative/model_contract.md` (`311L`). **Unpack into a separate working folder and initialize `git` — never modify the backup ZIPs.**

## 3. Mandatory Progress-Tracking Rule (For Every AI Agent)

> **Update `IMPLEMENTATION_PROGRESS.md` after every major implementation — NOT only at the end of a phase.**

Whenever you finish a **major implementation** inside a phase, update `IMPLEMENTATION_PROGRESS.md` right away:
1. Add one concise row to **Major Implementation Log** (date UTC, phase ID, what was implemented, key files changed, exact verification command + pass/fail result, and any open issue).
2. Update the **Resume Pointer** (`Last Completed`, `Next Active`, `Active Sub-Step`, `Open Blockers`, `Last Updated`) so a brand-new chat can continue with zero guesswork.
3. Flip the phase/milestone status in the **Phase & Milestone Status** table (`todo` → `in_progress` → `done` / `blocked`).

**What counts as a major implementation?**
- Creating a new core module/contract (e.g., `studio_core/{io,types,model_client}.py`, `resource_broker.py`, `scene_compiler.py`, `metrics.py`).
- Completing a caller-migration or decoupling batch (e.g., removing upward imports, rewiring `setlib` readers, migrating Blender subprocess calls to `run_managed()`).
- Wiring a major CLI verb, manual transfer + directing check, or deleting a bloat/dead-test batch.
- Finishing a phase verification gate or rendering an `M1` Early Proof Film pass.

*(Do **not** spam the log for tiny typo fixes, single-line edits, or intermediate failed retries—log completed, verified milestones.)*

## 4. Quick Start Sequence

1. **Unpack & init git:** Extract `Roblox_Reference_Studio_Latest_RC2.zip` into a working repo directory and make an initial baseline commit.
2. **Copy `IMPLEMENTATION_PROGRESS.md`** into the repo root (and keep the Drive copy in sync when handing off to another chat).
3. **Run `P01`** — strictly follow `P01.3`'s 10-step decoupling order, wire the 12-verb CLI, lock the offline wheelhouse, split `Showrunner_Protocol.md` via the Craft-Transfer Map, keep `CINEMATIC_ATELIER.md` (`577L`) and `model_contract.md` (`311L`) intact, pass the directing-comprehension check before retiring `Showrunner_Protocol.md`, and delete the 6 pure-bloat test suites outright.
4. **Run `P02`** — Master-Linked scene compiler, rational `24000/1001` clock, multi-format support, and `roblox_adapter/` boundary.
5. **Run Early Proof Film `M1`** (`projects/m1_proof/`) **before `P03`** — render one `8–12 s` proxy scene with:
   - a distinctive `W0/W1` location,
   - an actor interacting with a prop or hinged door,
   - a **reverse angle** proving the same shared world keeps the changed state across cuts,
   - one simple scene-changing effect leaving a visible residue in the next cut, and
   - a 5-line `DEFECTS.md` feeding real issues into `P03–P11`.
6. **Continue `P03` → `P12`** one phase at a time (optionally refreshing `M1` after `P07` and `P10`).
7. **Run `P13` (`Mechanisms 15–18`)** — `P13.0–P13.6` in order: `studio_core/wire/protocol.lock`, dual-schema `craftlab.bundle/v1` 2-phase headless runner (`previs -> go -> final`), `L2` CPU + `160×90` Blender marker capability probes, active Channel A/B + episode-time Living Holds + Action-Port `T_min` + SHA-256-pinned `.blend` Show Masters, tar-packed epoch-fenced T4 chunks + C99 `ctypes` linked-gain stem-sum parity, and isolated `Studio-RSI` micro-duels (`P13-T01..T24`).

## 5. Standing Implementation Rules

- **Read before acting:** In every new chat, read `IMPLEMENTATION_PROGRESS.md` first, then the relevant section of `Studio_Production_Implementation_Plan.md`.
- **Keep working tests green; delete dead ones outright:** Never keep dead test stubs or a separate retirement ledger. When a phase deletes/replaces a module or feature, delete its obsolete tests outright and note it in the commit summary and `IMPLEMENTATION_PROGRESS.md`.
- **Preserve creative craft depth:** `SHOWRUNNER.md` (`~200–220L`) is a front door, never a compressed replacement for the full specialist manuals (`CINEMATIC_ATELIER.md`, `model_contract.md`, and `docs/`).
- **Single prop-tier rule (`§3.1`):** Vertical frame-height `SW` sets the default (`< 0.08` Ambient, `0.08–<0.25` Supporting, `>= 0.25` Hero); story importance, grip/contact, `H2`/`H3`, and close-readability override framing.
- **Stop at phase boundaries:** Run the phase's verification commands, update `IMPLEMENTATION_PROGRESS.md`, summarize pass/fail results honestly, and stop before starting the next phase unless asked to continue.

## 6. Copy-Paste Prompt for Any New Chat

> Read `START_IMPLEMENTATION_README.md`, `IMPLEMENTATION_PROGRESS.md`, and the active phase section of `Studio_Production_Implementation_Plan.md` (from Drive `Application Blueprints/` or repo root).
>
> Continue from the **Resume Pointer** in `IMPLEMENTATION_PROGRESS.md` against the unpacked `Roblox_Reference_Studio_Latest_RC2.zip` working repo. Update `IMPLEMENTATION_PROGRESS.md` after **every major implementation** (not just at phase exit), keep working tests green, delete obsolete tests outright when removing a module/feature, run the phase's verification commands, and report pass/fail results before moving to the next phase.
