# Verification, Critique & Diagnose-First Refinement

*Migrated from `Showrunner_Protocol.md` §13 (Review, Diagnosis & Repair).*

Automated validators prove structure, hashes, and contracts—**never** artistic quality (`K10`). Watch assembled sequences in order with sound before inspecting isolated frames.

## 1. Four-Gate Verification × Rigor Profile

| Gate | Scope | `draft` | `standard` | `hero` |
|---|---|---|---|---|
| **G1 Structural** | Schema, DAG, CAS, scale, normals, contact | AST + JSON checks | + contact/penetration tolerance | + manifold, UV overlap & rig stress |
| **G2 Continuity** | `SubjectGraph`, clock, `StateDelta`, EDL | ID + frame-range match | + palette/exposure drift & sightline | + pixel landmarks & cross-shot lighting delta |
| **G3 Perceptual** | Rendered frame metrics + audio loudness/sync | Low-res playblast check | Keyframes + LUFS/peak | Full decode + SSIM/edge/hist + stems |
| **G4 Visual Critique** | Unbiased visual & audio review | Spot-check | Hero beats | Every shot + final release sign-off |

## 2. Twelve Quality Axes (Score `0–4` With Frame Citations)

`0` broken · `1` weak · `2` baseline · `3` good (release floor) · `4` excellent. H3 peaks require `4` on performance, camera, look, and face/speech when applicable. Deliberate restraint, stillness, or silence can earn `4`.

1. **Q1 Story clarity** — intended facts and uncertainty read at the right time.
2. **Q2 Performance** — motivation, attention, timing, and stillness read cleanly.
3. **Q3 Face & speech** — compatible face route, actor-specific lip-sync, readable emotion.
4. **Q4 Character continuity** — identity, wardrobe, and authorized changes persist.
5. **Q5 Objects & assets** — silhouette, scale, support, fit, and story function.
6. **Q6 Environment** — specific place identity, layout, depth, light, and usable stage.
7. **Q7 Camera** — composed, motivated holds/moves/cuts with clean handoffs.
8. **Q8 Light & look** — motivated values, palette, contrast, and readability.
9. **Q9 Motion & physics** — weight, contact, zero unintended slide/float/clip.
10. **Q10 Sound** — intelligible focus, sync, perspective, silence, and protected source audio.
11. **Q11 Editorial rhythm** — shot durations, cuts, and transitions serve dramatic intent.
12. **Q12 Technical integrity** — clean decode, exact clock, resolution, zero artifacts.

## 3. Seven Critic Passes (Run in Order Over Identical Evidence)

Each pass emits `shot · frames · defect · axis · owner_stage` or `CLEAN` citing exact frames:

1. **C7 Technical Director** (`Q12`, `Q9`) — decode errors, blank/black frames, clock, resolution, audio offset, clipping, missing textures, receipt mismatches.
2. **C5 Continuity Supervisor** (`Q4`) — identity, wardrobe, prop persistence, `StateDelta` across reverse angles, axis side, screen direction, light/grade continuity.
3. **C3 Cinematographer** (`Q7`, `Q8`) — Cut Court grounds, motion smoothness, framing, focus, occlusion, light direction, skin exposure.
4. **C4 Production Designer** (`Q5`, `Q6`) — silhouettes, architecture/openings, `T13` text/image accuracy, scale, depth layering, reference Similarity Scorecard.
5. **C2 Acting Coach** (`Q2`, `Q3`) — intention readable muted, reaction chains, alive holds, contacts, gaze, lip-sync, purposeful stillness.
6. **C6 Sound Mixer** (`Q10`) — foreground clarity, sync, source protection, room tone continuity, silence, loudness/true peak.
7. **C1 Story Editor** (`Q1`, `Q11`) — full-sequence viewing: thesis lands, pacing earns time, redundant flourishes flagged for restraint pass.

## 4. Diagnostic Calibration Signals (Leads, Not Sole Pass/Fail)

| Signal | Watch Range | Likely Earliest Cause | Route Fix To |
|---|---|---|---|
| Frame luma mean / clip `%` | `< 0.05` or `> 8%` clipped | Exposure, key light, colour space (`AgX`/sRGB) | Lighting / color pipeline |
| Contrast / edge energy drop | `< 0.035` std or blurry | Defocus, fog overload, lens obstruction | World / camera / VFX haze |
| Contact gap / sink | `> 2 mm` gap or `> 3 mm` sink | Unapplied scale, origin mismatch, solver margin | Asset / placement / rigging |
| Foot slide velocity | `> 0.03 m/frame` | Broken IK pin or unbaked step curve | Motion / IK contact |
| Integrated loudness | Outside target `±1.5 LU` / `> -1.0 dBTP` | Unnormalized mix bus or missing limiter | Audio master |
| A/V sync offset | `> 1` frame (`41.7 ms` at 24 fps) | Sample-rate mismatch, VFR encode, edit drift | Timebase / audio |

## 5. Unbiased Visual Critique & 2-Strike Escalation

- **Protect strengths first:** Before changing anything, record what already works best and preserve a reproducible candidate.
- **Unbiased Critique Packet:** Present rendered contact sheets, clay/wire/depth diagnostics, side-by-side reference frames (when applicable), exact metrics, and neutral defect questions—never leak creator rationale or target scores.
- **Rewind to the owner (`K5`):** Fix geometry at Manufacture, placement/contact at Integrate, lighting before grade, speech timing before lip-sync.
- **2-Strike Escalation Ladder:**
  - *Attempt 1:* Diagnose root cause, apply targeted upstream fix, re-verify affected gate.
  - *Attempt 2:* Try a different root-cause hypothesis or route, re-verify affected gate + neighbor continuity.
  - *Strike 2 (still failing):* Stop blind iteration. Escalate with the Critique Packet, hypothesis diff, cost spent, and 2–3 concrete options (simplify staging, swap route, request executive-producer call, or mark `exempt` with signed rationale).

## 6. Symptom → Owner-Stage Routing Table (Rewind to Root Cause)

Fix every defect at the **earliest stage that owns it** (`K5`), never by masking downstream:

| Visible Symptom | Owner Stage | Surgical Action |
| --- | --- | --- |
| Same generic room regardless of source | **Understand / Engineer** | Complete Location Registry + Set Dossier + plan-view layout before building geometry |
| Floor and four walls only / sparse set | **Engineer / Manufacture** | Raise `W2` structural detail and `W4` dressing density to match visible source/brief |
| Primitive blobs or flat single-hex walls | **Manufacture / Look** | Sculpt/subdivide silhouette (`S1–S4`) and apply sampled albedo + roughness variation |
| Floating, clipped, or mis-scaled props | **Manufacture / Integrate** | Lock bottom contact to `Z = 0` resting plane, verify BVH grounding & OBB clearance |
| Camera-side wall blocks view | **Engineer / Integrate** | Mark camera-side shell as `cutaway` or adjust blocking marks / camera azimuth |
| Light from wrong side / flat lighting | **Realize (Light)** | Read shadow direction first; reposition key/practicals before touching color grade |
| Mood faked solely by LUT/grade | **Realize (Light)** | Reset grade, fix key/fill contrast and practical motivation first, then grade |
| Voice buried or muddled | **Realize (Sound)** | Rebalance stem gains, dialogue-first ducking, and music level before mastering |
| A/V drift across cuts | **Understand (Clock)** | Check rational `FrameClock`, word alignment, and source `pcm_sha256` |
| FX in wrong place or wrong timing | **Elevate (FX)** | Check emitter socket anchor, collision bounds, and hash-pinned cache range |
| Slow stretch / dead pacing | **Understand / Previsualize / Realize** | Re-check heat allocation (`H0–H3`), reading windows, and secondary action |
| Over-busy frame | **Restraint pass** | Remove the weakest unmotivated elevation (`K4`) |
| Door/prop resets on reverse angle | **Integrate / Continuity** | Bind both shots to one shared world + `StateDelta` handoff |

## 7. Reference Similarity Scorecard (`M1–M8`) & Convergence Discipline

When reconstructing a referenced environment or hero prop, evaluate all eight axes (diagnostic leads alongside visual critique):

- **M1 Layout:** Top-5 major masses align within `~10%` of frame width/height.
- **M2 Proportion & scale:** Relative sizes agree within `~15%` of measured anchors.
- **M3 Prop recall:** `>= 80%` of hero props and `>= 60%` of identifiable props present and recognizable.
- **M4 Palette:** Dominant 5 colors share hue family and value separation.
- **M5 Light:** Key direction, color temperature, and contrast read consistently.
- **M6 Depth layering:** Foreground, midground, and background planes present; horizon matches.
- **M7 Atmosphere & mood:** Haze, saturation, and grade agree without masking poor lighting.
- **M8 Camera framing:** Horizon height, subject scale, and lens feel match the anchor frame.

**Controlled convergence:** Close the highest-consequence finding on the *current* candidate before starting a new experiment. Record preserved strengths explicitly so downstream fixes never silently regress working elements.

## 8. Dual-Channel Reference Guidance, Critique Packet Denylist & Two-Speed Reinforcement

- **Unbiased Critique Packet (`critique-packet/v1`):** `production_engine/verify/smart_verify.py:build_critique_packet()` stages only allowlisted directories (`renders/`, `crops/`, `clay_shaded_pairs/`, `cut_boundary_sheets/`, `audio_clips/`, `reference_anchors/`) plus `objective_spec.json` and `critique_packet.json`. The denylist scanner hard-fails (`ERR_CRITIQUE_LEAK`) on forbidden keys (`builder_notes`, `rationale`, `self_score`, `attempt_history`, `prompt_draft`, `confidence`, `reasoning`) or self-grading phrases (`I tried`, `looks great`, `fixed by`, `score: <n>`).
- **Independent Review Gate (`review_record.json`):** Hero and release approvals hard-enforce `reviewer_id != builder_id` (`ERR_SELF_APPROVAL`), continuous viewing/listening, cited `Q1–Q12` scores `>= 3` (`== 4` on `H3` peak axes), and `reference_citations[]` for any active Channel A/B slot (`ERR_AVAILABLE_REF_IGNORED`).
- **Two-Speed Reference Reinforcement (`production_engine/verify/refinement_loop.py`):**
  - *Fast Loop (`reinforce_from_anchors()`):* Compares renders blind against active Channel A refs and Channel B anchors (verifying `upgrade_directives[]` are elevated, never downgraded) and routes gaps into the 8-domain root-cause classifier + 2-strike escalation ladder (`Local Tweak -> Region Rework -> Foundation Rebuild -> Method Switch`) with atomic `ProjectSnapshot` rollback on regression.
  - *Slow Loop (`graduate_house_anchor()`):* Logs blind verdicts to gitignored `assets/cache/reinforcement_ledger.jsonl` and promotes a slot to `assets/cache/house_refs/` (Channel A) or `assets/cache/house_anchors/` (Channel B) only after `>= 2` qualifying blind wins with `q_min >= 3`, `h3_score == 4`, and `identity_clean == true`.

