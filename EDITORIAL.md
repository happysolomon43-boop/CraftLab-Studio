# Editorial direction

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

> Editing is directed under `Showrunner_Protocol.md` §7 (the Loom). Read §7.4 (Cut Court), §7.8 (velocity handoff) and §7.9 (transition ladder) before authoring any transition, retime, replacement or audio bridge. An edit that cannot name its purpose does not belong in the film.

Editorial decisions belong to the creative score, not a separate production pipeline. All frame numbers are zero-based. Visual edits operate on the canonical production clock. The creative score, protected native plans and rendered-review evidence govern the final output. No edit may silently change the script, canonical audio, output frame count or resolution.

## 1. Edit by purpose, lowest rung first

Every edit solves a named problem. Climb only as far as the problem requires.

| Rung | Tool | Solves | Cost to smoothness |
|---|---|---|---|
| 1 | No edit: continuous camera path | information, emotion and rhythm that one moving shot can carry | none |
| 2 | `cut` · `match_cut` · `reaction_cut` · `motivated_cut` | new information, a reaction, an action/gaze/object link | low if cut on action or in a pause |
| 3 | `dissolve` | passage of time or place | soft |
| 4 | `fade_black` · `fade_white` | chapter or emotional break (script/hybrid only) | soft, final-feeling |
| 5 | `wipe_*` | geography with a visual rhyme | graphic |
| 6 | `morph` | one signature moment with reviewed landmarks | high |
| — | `audio_bridges` | establish anticipation or sonic continuity across a cut | optional overlap |
| — | `retimes`, `visual_edits` | emphasis, bounded replacement | review the whole interval |

A cut earns its place with one Cut Court ground (information, geography, emotion, rhythm link, health) recorded in `transition.reason`. Choose sound overlap, hard sonic contrast or a picture effect according to the intended edit.

**Edit the authored performance, not its defects.** At the Loom take the actual staged geometry, identity, rig/prop state and T11/T12 decisions as inputs. A door that clips its frame, a hand that misses a grip, a generic object that fails the story or an occluded expression must be repaired in cast, workshop, blocking or camera first. A cut motivated by genuine camera health may be appropriate; a cut concealing broken craftsmanship is not acceptance. Before choosing an edit ask whether the action and camera path already carry the information. Never use temporal effects to manufacture missing native articulation, fake facial movement or bypass required feature binding.

### Shape the audience's time

Choose shot duration from the time needed to notice, understand or feel the intended event. A held reaction, repeated duration, jump cut or sudden tempo shift may be deliberate; inspect whether it communicates rather than automatically smoothing it. Match screen direction and motion for continuous action; break them only for a legible change of place, perspective or dramatic intention. For left-to-right continuous travel, exit at frame-right and enter the next frame at frame-left. Preserve actual protected cuts and audio. Reveal a looked-at object now, later or not at all according to the narrative. Compare continuous coverage against the necessary edit; retain the stronger treatment, not the larger edit count.

## 2. What each mode permits

| | Script / hybrid | Faithful reference | Authorized-recut reference |
|---|---|---|---|
| Hard cuts | authored | source boundaries protected; exactly one camera per source shot | authored cuts inside source segments |
| `fade_black` / `fade_white` | yes | no | no |
| `dissolve`, `wipe_*`, `morph` | yes (with `resample`) | no | yes (with `resample`) |
| `retimes`, `visual_edits` | yes | no | yes, same duration and decoded audio |
| `audio_bridges`, `sound_cues` | yes | **never**; reference audio is immutable | **never** |

## 3. Transitions

A shot starts with `transition: {kind, reason}`. `cut`, `match_cut`, `reaction_cut`, and `motivated_cut` are actual hard camera cuts with different creative intentions. The first shot starts with `cut`.

For optical edits, specify `out_frames` and `in_frames`, each 2–48 and within the neighboring shots. `fade_black` and `fade_white` use these existing frames. For `dissolve`, `wipe_left`, `wipe_right`, `wipe_up`, `wipe_down`, `wipe_radial`, or `morph`, additionally specify `resample: "stretch"` (or the handle form in §7). The direction suffix names the edge from which the incoming image is revealed (radial expands from center). The engine maps the real outgoing and incoming frame windows onto the same fixed interval, compositing both. Each side's motion is slowed within the interval; this is not separately simulated render handles or new motion inference. Inspect the effect on action and narrative timing. At both sides of a transition record the actual pose, prop/attachment state, moving component angle, gaze, surface/light continuity and direction of travel. Do not stretch lip-sync, a precisely timed impact, an important reveal or a required feature’s visible interval unless the changed visual timing is expressly intended and remains valid under the protected clock and the actual picture review.

`morph` additionally requires `landmarks`, 1–24 reviewed normalized XY pairs (`{"from":[0.4,0.4],"to":[0.6,0.45]}`). The image boundary is fixed, with a triangulated correspondence field and rejection of degenerate or folding meshes. Correspondence is image-space and static throughout the window; moving subjects may need an alternative. It is not arbitrary 3D topology transformation. If a story requires a true change of form with continuous physical interaction, consider a native authored pose/shape or separately published asset states with reviewed continuity rather than mistaking this compositor for a mesh editor.

Example (time jump, 24 fps; the fields sit in the incoming shot's `transition`):

```json
{"kind": "dissolve", "reason": "G2: kitchen → hospital corridor, three hours later",
 "out_frames": 14, "in_frames": 14, "resample": "stretch"}
```

Craft starting points `[C]` at 24 fps: dissolve 12–24 frames; fade 18–36; wipe 10–16; morph 16–30. Match light and grade direction across the join; do not dissolve between unrelated screen directions.

## 4. Visual time remapping

Optional top-level `retimes` contains nonoverlapping shot-local windows expressed in absolute canonical frame indices, with exclusive end. Each contains `start_frame`, `end_frame`, `keys`, `reason`, `allow_retiming: true`. Keys are pairs `[output_offset, source_offset]` relative to the window; cover output 0 through length−1 in strictly increasing output order. Source offsets stay inside the same window. Interpolation defines a piecewise speed curve; nearest-frame sampling yields holds, reverse playback and speed changes without synthesizing frames. Windows are at most 240 frames and cannot overlap optical edits or cross an authored shot boundary. Example for 24 frames:

```json
{"start_frame": 48, "end_frame": 72, "keys": [[0,0],[12,4],[23,23]],
 "reason": "Hold the initial movement then catch up", "allow_retiming": true}
```

Duration and audio remain fixed; this does not retime native simulation or regenerate speech. Assess continuous playback and event timing. Use retimes for emotional emphasis (a slow-in, a held reaction), never to repair pacing that the camera path or cut placement should have solved. Check source-to-output frame mapping against the bound feature interval and actual articulation/contact/phoneme states. The requirement receipt describes native consumption, not a guarantee of the post-edit picture; a replacement/hold cannot remove the feature the viewer must see. Correct the edit or re-author/review the native action if the protected event no longer reads.

## 5. Supplementary audio bridges (script/hybrid only)

Script/hybrid scores may contain optional top-level `audio_bridges`. Each entry has `asset` (exact installed WAV stem, listed in context), `start_sample`, `source_start_sample`, `samples`, `gain`, `fade_in`, `fade_out`, `reason`. Sample positions are integer indices at 48 kHz. Fades are sample counts; source trim and output placement must be within actual durations. Audio may overlap independently across shot boundaries, supporting supplementary J/L-cut-style sounds, fades and crossfades. Installed sound assets are hash-bound. The existing mixer masters the result on the canonical sample clock, with original narration intact. It does not arbitrarily trim, time-stretch or replace protected narration or separately rearrange all original reference audio tracks. Use authorized asset authoring and normal mixing for other stems.

Sample arithmetic at 24 fps: 1 frame = 2,000 samples; 100 ms = 4,800; 1 s = 48,000. Example, a pre-lapped room tone: the picture cut falls at canonical frame 120 (sample 240,000); the next location's ambience starts 18 frames early.

```json
{"asset": "<installed room-tone WAV>", "start_sample": 204000, "source_start_sample": 0,
 "samples": 96000, "gain": 0.8, "fade_in": 9600, "fade_out": 4800,
 "reason": "J-cut: hospital room tone enters before the cut so the jump is heard first"}
```

Rules of thumb `[C]`: try pre-lapping an incoming bed by 0.5–1 s or post-lapping outgoing room tone by 0.25–0.5 s (12–24 or 6–12 frames at 24 fps). Keep required speech intelligible. Use a hard sound cut if contrast is the purpose; each bridge must have an audible reason. See `SOUND_DESIGN.md`.

## 6. Reference policy

Faithful reference projects preserve source shot boundaries and soundtrack. Explicitly authorized visual reinterpretation may add authored camera cuts inside source segments, apply optical edits and remap bounded visual windows while keeping the same source duration and decoded audio. Before creative direction or a preview, record the user's actual approval:

```sh
python production_studio.py tools editorial-policy project_name --authorization "User-approved visual recutting; retain source audio and duration."
```

The source hash and authorization bind the creative context. Source segments remain the scene-building units: arbitrary reorder/removal of source scenes and unrestricted audiovisual recutting are not supported. For a different narrative, duration or soundtrack, prepare a separate authorized script/hybrid project rather than modifying the faithful reference. In faithful reference mode the camera path inside each protected shot is where smoothness is won; see Protocol §7.14. Source fades or dissolves in a faithful reference are approximated, without changing the clock, through the legacy reference plan's `transition_policy` (`hard_cut_approximation`, `fade_black`, `fade_white`); the creative score itself uses the cut types above unless recut is authorized.

## 7. Registered editorial media

Before compiling creative direction, use the project-local registry (with the user's explicit media-use authorization):

```sh
python production_studio.py tools editorial-media PROJECT outgoing outgoing.mp4 --kind video --authorization "Authorized footage"
python production_studio.py tools editorial-media PROJECT ambience ambience.wav --kind audio --authorization "Authorized sound"
```

Register independently rendered or supplied outgoing and incoming video handles at the canonical frame rate. The creative context lists verified IDs, sizes, frame counts and hashes. A true overlap uses `resample: "handles"` plus `outgoing: {asset, start_frame}` and `incoming: {asset, start_frame}`. Each handle must supply the entire sum of the incoming and outgoing frame counts. The compositor uses one moving picture from each handle per output frame without stretching. The agent must prepare these clips separately; automatic simulation beyond native shot boundaries is not implied. For native-rendered handles record their actual dependency revisions, actor/prop states, camera and render configuration in the working evidence. An independently rendered handle or authorized supplied clip remains registered editorial media, not a native cast/prop/set publication; do not use it to assert that an unbound native feature was rendered. With `resample: "stretch"`, no separately rendered handles are needed. Both approaches retain the total timeline length.

Use optional top-level `visual_edits` for independent registered footage within an authored shot: `{start_frame, end_frame, source:{asset,start_frame}, reason}`. End is exclusive, at most 240 frames per interval. This permits reviewed visual replacement or reordering while leaving the soundtrack in place. Images are fitted to the output canvas. Audio bridge `asset` may be a registered audio ID; stereo is preserved, with optional `pan` from −1 to 1. Registry entries are normalized to 48 kHz PCM and hashed. Review the whole edited audiovisual interval, not only stills. Do not use source audio from registered video automatically.

For overlaps, visual retimes and registered picture replacement, use uncaptioned picture. Word captions baked before these operations could move with the edited frames; the compiler therefore rejects that combination. Caption compositing after editorial finishing is not provided by this path.

**Revision and continuity.** An adapted mesh, new articulated action, rebuilt set or new material dependency can change the picture on either side of an edit even when the clock is unchanged. Keep the native publication immutable; adopt it via the applicable unapproved scoped revision or revised production (Protocol §9.6). Regenerate affected picture/handles, register reviewed media before direction where required, re-evaluate transition windows and hashes, and renew actual preview and final review. Do not edit protected source events, the sealed inputs or the baked plan to force a join; editorial registrations and retimes/visual edits are protected fields for direct scoped score revision. If they change, use a revised production.

## 8. Quality control

Protect the order of meaningful display states and cast imagery across cuts and optical windows. A display uses its full canonical schedule even across independently rendered shots; retiming or replacing the decoded image may alter the perceived timing of information. Review the actual edited interval against the event ledger, dialogue and hand action. Do not use a replacement or retime to mask defective content, a failed grip or an inconsistent photograph.

Validate score and native scene bake before production. Optical finishing processes real decoded frames and checks exact frame count, frame rate, resolution, decoded audio identity, and audio start offset before publishing. The compositing path is bounded by the edit-window and pixel budgets; memory is limited through disk-backed windows. Inspect actual final playback for motion discontinuities, correspondence artifacts, timing, object states, editorial purpose and sound. Compare the before/after picture to the intended feature, actual asset identity/revision and visual continuity: support and contact, lid/door travel, expressive face, light and materials at the join. Check native receipts against native frames and edited visibility against the encoded result; neither can stand in for the other. Source evidence and authored ledger describe pre-edit physical/narrative timing; they are not proof that a retimed visual event matches its audio. Never approve unresolved discrepancies. A separate recorded editing report binds the candidate to its actual edit instructions.

**Review protocol for every edit**: view frames cut−3 … cut+12 (or the full optical interval plus 6 frames either side); play the interval with sound; confirm the stated purpose is visible or audible; check velocity handoff, screen direction, lighting continuity and that no lip-sync, impact or reveal was stretched unintentionally; record frame indices and timecodes in the review. A transition with no recorded observation is unreviewed.

## Protected authored content

Exact-content requirement intervals are protected from retime, optical transition and visual replacement windows. Author the intended screen state and interaction on the canonical clock, bind its actual surface and content, and cut or edit outside the protected interval. Inspect full-resolution content samples and continuous playback for actual legibility and continuity.

### Information-bearing cuts

Use the T13 state and information ledger to protect the time a letter, photograph, poster or display becomes readable or changes. Exact-content intervals are native-clock protected; incompatible optical edits, visual replacements and retimes are rejected. Preserve physical instance continuity and the canonical display schedule across native cuts. Inspect the last frame before and first after each state change and the complete reading/contact window at playback speed. If a cut hides necessary information, repair staging, lighting, optics or content in its owning department, not by an unrelated inserted graphic or an unauthorized reference recut.
