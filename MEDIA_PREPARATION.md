# Media preparation

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

## Final narration alignment

Prepare the desired final mono 48 kHz WAV first, including all speed, pitch, editing and silence changes. Install the optional `faster-whisper` Python dependency separately and provide a complete locally installed CTranslate2 Whisper model directory (`model.bin`, `tokenizer.json`, `config.json`). The studio does not download models automatically. Example commands (substitute actual paths):

```
python production_studio.py tools align-words final.wav script.txt /local/model alignment.json --language en
python production_studio.py tools reconcile-words final.wav script.txt observed_words.json alignment.json
```

The second command accepts a JSON list of `{ "word": "hello", "start": 0.1, "end": 0.4, "probability": 0.95 }` observations in seconds. It is an alternative for already measured evidence, not synthetic timing generation. The report preserves original tokens, checks monotonic non-overlapping intervals on the exact 48 kHz sample clock, and records unresolved words/extras or low estimated probability. Numbers, contractions, pronunciation variants and repeated tokens can require corrected observations. Probability is not calibrated timing accuracy. Listen to the audio and inspect timing before proceeding. The final WAV and normalized transcript are hash-bound to the evidence. Verify actual model inference locally.

Use `"voice": {"kind":"aligned","audio":"final.wav","alignment":"alignment.json"}` in a script/hybrid coordination recipe. Paths are relative to the bundle. It installs native `timings.json` and `word_alignment.json`, which are verified before rendering. Word anchors use the exact script order; no approximate forward matching in aligned mode. The final visual clock rounds up to the next complete frame, and audio mixing uses the corresponding exact sample count (24 fps script: 2,000 samples/frame). The mastered WAV must have the specified stereo sample count. The aligned narration is not faded out before its own end. Legacy voice paths remain available for other projects. Do not run voice/dub over an evidence-bound project; build a new aligned job when changing its audio. This is word timing, not phoneme recognition or automatic semantic choreography. Direct phrasing and dramatic sound using `SOUND_DESIGN.md` before finalizing authorized audio. Reference mode keeps the original soundtrack unchanged.

## Secondary animation

The native actor supports protection intervals for named joint channels and groups. Decorative breathing and idle drift smoothly attenuate around protected holds and seated/root/leg constraints and fast authored joint motion, without editing authored primary keys. Default fade band is 0.12 seconds, with angular speed attenuation over 12–60 degrees/second. Existing articulated contact, IK, motion reconstruction, pose and physics systems remain authoritative. This does not constitute a general animation blending/retargeting engine for arbitrary external control rigs.

## Rendered quality preflight

Set `"quality":{"preflight":true}` (may coexist with the existing quality options) to schedule representative native stills after direction review and before preview rendering. Alternatively, run:

```
python production_studio.py tools preflight-stills PROJECT /unused/output --quality preview --budget 12
python production_studio.py tools preflight-stills PROJECT /unused/full-quality-output --quality final --budget 12
```

The still planner selects first, middle and last frames of each native camera cut, then prioritizes effects and face/visibility changes and distributes every-sixth-frame candidates. It reports omitted candidates and rejects insufficient mandatory coverage. Budget is per segment (3–120, at most 2,400 overall); output includes exact selected PNGs, a contact sheet, renderer evidence, source and image hashes, and absolute frame IDs. Full-quality stills use the configured final resolution and sample profile, not a hard-coded tutorial style. No complete render or approval is implied. Captions and post-processing are not represented in these native stills. Coordinated preflight results are surfaced at the rendered preview/final review boundaries.

The Blender renderer checks used external image datablocks, including expected UDIM tiles, before rendering. Missing files fail explicitly. Packed/generated images are handled separately. Image sequences, movies and unresolved tile layouts are reported as unverified. Intentional magenta materials are not treated as missing files on colour alone. Actual hard camera cuts use constant interpolation across cut boundaries, including legacy rendering. Verify lazy/runtime image assignments with actual Blender. No automatic repair of arbitrary assets or lighting is claimed.

## External rig and face intake

```
python production_studio.py tools inspect-character-pack /local/pack.zip pack_report.json
python production_studio.py tools extract-character-asset /local/pack.zip pack_report.json 'exact/member.png' /unused/local/face.png
```

The pack inspector verifies PNG format/size and archive safety, hashes each asset, identifies candidate Blender containers, records documentation, and does not execute scripts. One explicitly selected PNG or BLEND file can be extracted to an unused path, using the bound source/member hashes. A Blender container signature is not an armature compatibility check. Inspect and, if needed, bake control rigs and identify rest axes and mapped bone hierarchy before using the existing articulated import tools. The supplied starter rig README permits commercial/personal use but prohibits redistribution/resale. No original external rig, texture, script or guide is included in this studio distribution. Keep these assets in authorized user-local storage and review their individual terms before use.

## Research inputs and integration choices

Technical methods assessed from user-supplied Roblox Creator Hub character-body snapshot, Roblox Starter Rigs v1.2, Roblox HD Faces, and the two Kreelux production collections: final-audio timing, control-rig inspection, secondary-motion conflicts, constant cut boundaries, representative rendered stills, texture-path checks. Their scripts were not executed or incorporated. Public repository documentation consulted: [Faster Whisper](https://github.com/SYSTRAN/faster-whisper) for the optional word timestamp API, [Animate Roblox Characters](https://github.com/dillydog580/animate-roblox-characters) for rig/foot-lock and animation inspection concepts, [Blender MCP](https://github.com/ahujasid/mcp-for-blender) for the future controlled inspection interface. No repository source was copied or vendored. The MCP bridge is deferred to the application architecture. Existing rigging and contact solvers are preserved.

## Acceptance boundaries

See `ACCEPTANCE.md` for local model, character, timing and rendered-quality acceptance.

### Surface-content inputs

Prepare authorized source stills, logos, lettering, typography resources and graphic images locally. Preserve exact observed words, line breaks, case, image sources and rights; mark illegible text uncertain. Use the fabrication recipe's registered resource snapshots for deterministic composition and immutable publication. For architectural footage choose a single static translated decoded-frame window and review the local reconstruction's frame/match evidence before fitting. Never send private material or acquire external assets without the required authorization.
