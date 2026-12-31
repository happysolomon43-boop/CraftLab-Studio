# Build Graph, Tickets & Sub-Agent Protocol (`docs/system/TICKETS.md`)

Owns `studio/pipeline/{pipeline,graph,tickets,receipts,events,layers,store,watch}.py`. Code tracks production state and tool availability; sub-agents carry department craft judgment inside strict, isolated ticket boundaries.

## 1. X-Sheet Cell Authority (`studio.xsheet/v1`, `I1`)

Every cell carries explicit ownership (`ERR_AUTHORITY_VIOLATION` on unauthorized edits):
- **`LAB`:** locked by incoming CraftLab package (Door B). Studio executes faithfully or emits `studio.objection/v1` (`W10`).
- **`SHOWRUNNER`:** authored in Door A story/voice stages; locked at Story Lock (`release approve`).
- **`STUDIO`:** owned by downstream 3D departments (`layout`, `anim`, `look`, `fx`, `sound`) via small diffable YAML layers.

**Graph pruning:** Door B episodes skip `story`/`voice`/`animatic` and reduce `cast`/`set` to master verification. `motion_graphics` skips `cast`. `purpose: "board"` stops cleanly after grey previs before `sealed_build`.

## 2. Three-Part Verbatim Ticket Packet (`studio.ticket/v1`, `I3`)

The Lead (`agents/lead.md`, `dispatcher`) dispatches every ticket in a **fresh sub-agent context** with three verbatim parts:
1. **Manuals (`manuals[].sha256`):** exact department craft manual(s) from disk—**never** paraphrased or summarized.
2. **X-sheet slice (`xsheet_slice_sha256`):** only the target scene/shot/actor cells, active `StateDelta`, and relevant `studio.tool-card/v1` entries (`trigger_expr` evaluated via AST, zero `eval()`, zero `4 KB` truncation).
3. **`commission_memo`:** populated for Door A creative tickets (`Showrunner`, `Story`) and `A`-level hero beats (`goal`, `arc`, `tricky_moments`, `locked`, `open`, `passes_if`).

The Lead never opens Blender, writes a layer, runs a recipe, or patches a frame. Every defect is solved by routing a ticket.

## 3. Text Layers Instead of `.blend` Edits (`I2`)

Specialists write **only** their assigned YAML layer path (`ERR_PROTECTED_PATH` otherwise):
- `lanes/layout/<scene>/` — camera framing, marks, lens, cuts, punch-ins
- `lanes/anim/<scene>/<actor>/` — acting stack, contacts, gaze, curves, holds
- `lanes/look/<scene>/` — light rigs, practicals, exposure, shader overrides, haze
- `lanes/fx/<scene>/` — `vfx-brief/v1` briefs and cache references
- `lanes/sound/` — SFX cues, ambience beds, room tone, music entries, bridges

Code compiles layers deterministically onto immutable masters and emits a receipt (`I4`). Unreceipted outputs are rejected (`ERR_UNRECEIPTED_OUTPUT`).

## 4. Ticket Lifecycle, Receipts & Two-Strike Escalation

1. **`studio.py project where`** — replays `events/` + receipts + `lease.json`, prints next ready ticket or owner pause.
2. **`studio.py project next`** — yields the highest-priority ready production ticket (or a background Craft Notebook proof ticket once production tickets are clear).
3. **Fresh specialist execution** — up to `3` internal inspect–edit–compile–verify rounds per ticket attempt.
4. **`studio.py project submit <ticket_id>`** — deterministic tripwires verify outputs and issue a receipt; failing tripwires record **`1` strike** (`1 attempt = 1 strike`).
5. **Blind `Critic` review** — strictly fresh context, different model family, `tools = None`, over `11` `verify views` plates.
6. **Escalation (`ERR_STRIKE_LIMIT`):** Strike 1 = local tweak; Strike 2 = escalate method (`local tweak → region rework → foundation rebuild → alternative technique`). After two failed fixes, ticket freezes and `studio.py project options <ticket_id>` compiles `2–3` concrete visual options for `project decide`.

## 5. Concurrency, Budget & Notebook Tickets

- Active leases carry `lease_ttl_s: 180` and monotonic `epoch` (`ERR_EPOCH_CONFLICT`).
- Ticket budgets halt cleanly on overflow (`ERR_BUDGET_EXCEEDED`).
- Background Craft Notebook proof tickets run only after `release approve` or `release deliver` when no production ticket is ready (`40` agent runs / `30` GPU min cap per round), writing strictly to throwaway lanes.

## 6. CLI Entrypoints

- `studio.py project {new,where,next,submit,decide,note,options,resume,watch,status,archive}`
- `studio.py plan {init,validate,beats,shots,xsheet,budget}`
