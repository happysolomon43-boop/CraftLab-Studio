# Directing, ATLAS Capabilities & Discovery

*Migrated from `Showrunner_Protocol.md` §§3–5. Index alongside the authoritative [CINEMATIC_ATELIER.md](../CINEMATIC_ATELIER.md).*

Use this manual during **Understand**, **Previsualize**, and **Engineer** to interpret source material, discover production demands, allocate effort by consequence, and choose credible alternatives before manufacturing begins.

## 1. Companion Authority: `CINEMATIC_ATELIER.md`

Read [CINEMATIC_ATELIER.md](../CINEMATIC_ATELIER.md) (`577L`, 10 chapters) in full for narrative interpretation, staging, visual storytelling, camera motivation, and sound/picture interplay. It remains the authoritative directing treatise and is never compressed away.

## 2. Three-Pass Source Reading (Scanner)

Read every source (script, reference video, hybrid brief, or series outline) three distinct ways before planning:

1. **Establish the record.** Work clause by clause or shot by shot. Identify people, actions, places, time, stated claims, rights, and protected elements. Quote exact source spans. Separate what happened from what someone *says* happened; preserve unknowns and disagreements (`observed`, `stated`, `inferred`, `authored`).
2. **Follow the change.** Locate the initial condition, pressure, choice, resistance, and consequence. Identify the decisive moment where a viewer distinguishes this event from its nearest alternative. Track who can know what, by what means, and at which exact frame.
3. **Explore the world.** Trace where a change originates, how it travels, what routine it interrupts, and what physical residue remains afterward. Identify witnesses, working surfaces, doors/thresholds, barriers, lighting sources, and changing sounds. Record every essential carrier in the surface/content register (`K17`).

Revisit the sequence after integration; record newly discovered dependencies as `LATE` findings with their owner stage.

### Routing Discovery Signals

- **Time and recurrence:** Choose persistent wear, wardrobe, unfinished work, light, or sound that proves time passed versus place changed.
- **Thresholds, stairs, and sightlines:** Verify who can see, hear, or reach through an opening; preserve offscreen targets when revealing them prematurely breaks suspense.
- **Speech, attention, and contradiction:** Pinpoint the word or gesture that alters someone's options; direct speaker, listener, and tactic (including deliberate stillness or concealment).
- **Choice, risk, and pursuit:** Confirm obstacle, alternatives, and agency. If removing the choice still yields success, distinguish skill from luck or uncertainty.
- **Use, handling, and transfer:** Follow approach -> grip -> operation -> release -> new owner/state with measured contacts and sound cues.
- **Reading, writing, and displays:** Separate recognizing a carrier, reading exact words, and reacting to them; protect reading intervals from retimes or optical edits.
- **Institutions, occupations, and identities:** Supply the real fixtures, routes, uniforms, tools, and signage that make a place recognizable.
- **Mechanisms, breakage, and fluids:** Prove real degrees of freedom, pivots, collision shapes, cache timing, and resulting `StateDelta`.
- **Quiet, memory, and revelation:** Test withholding the answer, shifting listening perspective, or holding an ordinary action; guard against accidental premature reveals.

## 3. Challenge the First Interpretation

For open creative work, develop a lead treatment and at least two credible alternatives across the opening, an ordinary passage, the hardest turn, and the ending. Hold words, duration, and finish comparable so the strongest dramatic idea wins. Run a **recall check**: temporarily remove your favorite visual device—if a neglected part of the source tells the story better, reconsider. Record deciding tradeoffs in the treatment (`choice_reason`, `alternatives`).

## 4. ATLAS Department Overview (D01–D23)

Each department answers *Unlocks*, *Limits*, and *Proof*:

- **D01 Narrative Lens:** Canon, character dossiers, initial states, continuity events, audience-information ledger. A shot's `requires` must already be established earlier.
- **D02 Creative Compass:** Treatment thesis, audience, visual/sonic world, approach (`literal | interpretive | visual_retelling`), alternatives.
- **D03 Audio Spine:** Protected narration/source track, aligned speech timing, dialogue stems, finalized before alignment.
- **D04 Casting & Identity:** Versioned character identities, wardrobe variants, proportions, compatible visible foundations.
- **D05 Faces & Speech:** Layered independent blink/gaze/lip-sync or authored rig shape tracks; silent characters never mouth narration.
- **D06 Props & Asset Authoring:** `S0–S5` construction, sculpting, hard-surface, graphic carriers, immutable revisions.
- **D07 Environment:** `W0–W6` layered spaces, real apertures, fixtures, zones, route clearance, Path A/B reconstruction.
- **D08 Blocking & Navigation:** Coordinates, marks, terrain/obstacle-aware routes, sightlines, crowd spacing.
- **D09 Body Performance:** Root/torso/head/limb channels, spring or stepped/spline acting, alive holds.
- **D10 Motion Layer:** Blended clips, gaze limits, contact solving, attachments, animal motion.
- **D11 Contact, Rig & Secondary Dynamics:** FK/IK switches, skinning, secondary hair/garment dynamics, garment fit.
- **D12 Physics & FX:** Composable VFX briefs, weather, rigid/convex/cloth/liquid/fracture solvers, hash-pinned caches.
- **D13 Camera:** Motivated framing, Energy Curve, Lens/DOF, Dolly/Orbit/Follow, collision clearance.
- **D14 Light, Material & Grade:** Motivated practicals, key/fill/rim, Principled/stylized shaders, OCIO/`AgX`, grade arcs.
- **D15 Render:** Draft proxy -> HD preview -> final render profiles, budgets, checkpoints.
- **D16 Sound:** Dramatic listening, foley, ambience, room tone, deliberate silence, `-14 LUFS` / true-peak control.
- **D17 Editorial:** Cut Court (`G1–G5`), transition ladder, velocity handoff, retimes, audio bridges.
- **D18 Continuity Ledger:** Persistent identity, wardrobe, prop state (`StateDelta`), position, lighting, information state.
- **D19 QC & Review:** 4-gate verification, 12 quality axes, 7 critic passes, rendered pixel & audio inspection.
- **D20 Coordination & Recovery:** Isolated workspaces, `ProjectSnapshot`, `flock` locks, broker/quarantine recovery.
- **D21 Reference Intelligence:** Frame extraction, tracking, Set Dossier, Screen Weight, Similarity Scorecard.
- **D22 Feature Binding & Revisions:** Exact pinned asset revisions, named instances, half-open `[start, end)` intervals.
- **D23 External Asset Intake:** Authorized metadata search, byte-capped fetch, inspection, rights review, local publication.

*(Note: `production_engine/capability_utilization.py` retains the declarative family/signal catalog for P04 harvesting into `studio_registry/catalog.py`; its runtime plan/audit enforcement is deferred to P04.)*

## 5. Effort Allocation & Heat Map

Score every beat `H0–H3` across **stakes, emotion, reveal, and change**:
- `H0` — transitional/low consequence (lean, clean coverage).
- `H1` — supporting beat (clear staging, readable framing).
- `H2` — turning point (prioritize performance, camera, sound, key props).
- `H3` — peak beat (examine all 8 elevation lanes: `PERF`, `FACE`, `CAM`, `LIGHT`, `WORLD`, `SOUND`, `FX`, `EDIT`).

**Three-pass discipline:** (1) Baseline against brief; (2) Upgrade where heat and story demand; (3) Restraint pass—remove any unmotivated flourish or redundant layer.

A waiver or omission must cite a concrete source/design fact, studio limit, or measured cost—never *"not needed"*.

## 6. Rival-Film Check & Evidence-Tagged Coverage

When comparing candidate treatments for an open creative brief:
- **Hold constraints equal:** Keep words, duration, and finish tier comparable so dramatic staging—not shinier polish—decides the winner.
- **Name what each option loses:** A credible alternative is never a strawman; state the exact tradeoff (`choice_reason` + `alternatives` in the treatment record).
- **Recall test:** Temporarily hide your favorite visual flourish. If an ordinary moment, reaction, or piece of geography tells the story more clearly, lead with that instead.
- **Surface/content register (`K17`):** Every readable sign, label, document, screen, or mark that carries narrative meaning must be listed once with its exact authorized text/asset, minimum reading window, and epistemic tag (`observed`, `stated`, `inferred`, or `authored`).
- **One set per location:** Cluster shots by shared geography in a **Location Registry** before building assets. Every camera angle of the same room shares one versioned editable world so state changes remain physically consistent across cuts.
