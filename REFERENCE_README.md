# Roblox Reference Studio — Reference Video Reconstruction

Production authority: [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Apply these specialist methods within the registered production design. Candidate preparation and diagnostic evidence do not authorize film release.

The reference workflow is a local, agent-directed video reconstruction system using the native scene engine and local visual analysis. Original script and hybrid production share the same controller. The default bridge runs local computer-vision analysis without a paid API. **An agent with visual review is required to author reference-specific staging**: a video is not automatically recoverable as a precise 3D scene from image motion alone. No cloud render service is included.

## Design and reconstruct the actual place

Start with source frame clusters and Set Dossiers (Protocol §15). Record visible inscriptions, screens, photographs, documents, architectural forms and functional objects in T13. Observe text from a usable crop; if unreadable, mark uncertain rather than inventing source words. When one source shot has overlapping static textured views with translation, use `tools world-reconstruct` to estimate feature correspondences, provisional cameras and planar/nonplanar candidates. Inspect the matching images and held-out view errors, align selected geometry using `tools world-fit`, then combine it with measured authored openings, materials, fixtures and constrained dressing in the ordinary published architecture. Use a calibrated route when those observations exist. Reject unsupported matches, hidden closure claims and altered source clocks. Fabricate the source-specific visible content with the actual registered cast, or authorized source imagery; bind named set mounts/beat props and required text/image/state windows. Render source-comparison frames and inspect encoded footage. See `ENVIRONMENT_ATELIER.md` and `VISUAL_FABRICATION.md`.

## Start on your own computer

1. Extract the ZIP, open the top-level folder in Codex, Claude Code or Antigravity, and allow project/terminal access. The unified `AGENTS.md` and skill directories tell the agent how to operate. The agent should carry out the workflow, not give you a prompt to copy. Antigravity can also read `AGENTS.md` or `.agent/skills/reference-video-recreation/SKILL.md` directly if its automatic skill discovery differs.
2. Install Python 3.10+ (3.11 or 3.12 recommended), Blender 5.2 or later with EEVEE Next, and FFmpeg/ffprobe on PATH. From the folder run `python -m pip install -r requirements.txt`; use `python production_studio.py verify doctor`. If Blender is outside PATH, set `BLENDER` environment variable or the `blender` path in `settings.json` (copy `settings.example.json` first). Follow `TUTORIAL.md` for common setup. For optional full REA analysis: `python -m pip install -e "vendor/rea-video[asr]"`. Model downloads can be required for ASR; `--full` is optional, `--vlm` may transmit reference data to the configured provider and may cost money. Do not put keys in a chat or the output ZIP.
3. Place a reference file anywhere locally and tell the agent to recreate it in Roblox style, with source audio preserved. The agent follows the unified skill.  Only use source material/audio and catalogue assets you have permission to reuse.

## Executable workflow

Prepare `python production_studio.py project new NAME --mode reference --source VIDEO` and inspect registered cuts and source evidence. Use `source` and `init` to lock the actual production design; follow [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md). Source analysis, character/set authoring and frame extraction are specialist operations. Preserve exact source timing and protected audio throughout the complete production workflow.

## Analysis and cut correction

`reference.json` contains the full source hash, source duration/FPS, output frame clock, candidate shot cuts, source frame evidence and motion estimates. `overview/page_*.jpg` shows 0.5-second sampling across the entire source. `evidence/shot_*_sheet.jpg` shows up to five ordered frames per shot. REA optical flow estimates indicate 2D apparent motion, not a 3D camera recovery. If the agent identifies missing or false cuts, write a JSON `{"cuts":[240, 526, 1021]}` containing **all** reviewed interior source frame indices, not just additions, then run `python production_studio.py project new new_project --mode reference --source reference.mp4 --cuts cuts.json`. Those sample numbers are illustrative only. Inspect exact frame neighborhoods first. The newly generated clock is based on timestamps and a single 30 FPS absolute grid. Reference durations are rounded to nearest output frame; different source frame rates are supported but output cadence is 30 FPS. Cuts shorter than one output frame require explicit consolidation. The original first audio stream is preserved without mixing or retiming; all other audio streams are not included. MP4 stream incompatibility or decoded hash mismatch blocks export; remux to a compatible container externally if needed.

## Recipe examples

These examples demonstrate supported fields, not a specific video's appearance. The agent must review the reference and create appropriate recipes; don't blindly copy them for a video.

### Offline character recipe (`actor_recipe.json`)

```json
{
  "name": "hero_casual_v1",
  "base": "ben",
  "skin": "#E0AC86",
  "height": 1.1,
  "outfit": {
    "top": {"style": "tee", "color": "#FFFFFF", "sleeves": "short", "badge": {"color": "#267940", "x": 0.36, "y": 0.37}},
    "bottom": {"style": "slacks", "color": "#21643B", "side_stripe": "#F2C94C", "shoes": "#F8F8F8", "sole": "#FFFFFF"}
  },
  "accessories": [{"from": "ben", "id": 119537025570923, "tint": "#D88036"}]
}
```

Top styles: sweater, hoodie, tee, stripes, jacket, shirt_tie, suit, dress, santa; optional `pattern:"plaid"`, `trim`, `inner`, `tie`, `sleeves`, `badge`. Bottom styles: jeans, slacks, shorts, skirt; optional `side_stripe`, `shoes`, `sole`. For precise art replace `outfit` with `atlas:"path/to/body.png"` (1024×512 or 2048×1024 full R6 UV atlas, **not** the 585×559 shirt template). An optional `face` PNG replaces base face texture, but native dynamic expression textures may take precedence. An `accessories` array explicitly selects donor items (IDs in donor avatar.json); omit to retain base accessories or use [] for bald/no accessories. An accessory may use a local replacement texture or tint; recolor does not change hairstyle geometry. The built avatar is reusable in `assets/avatars_classic/<name>/` with `reference_recipe.json`. It is intentionally separate from native catalogue recipe files; use the bridge character command to clone these assets, not native `--like` for custom baked-only variants. Native `new_character.py` still supports actual Roblox 585×559 clothing templates and catalogue IDs with its original requirements. Use actual licensed custom meshes if donor silhouettes do not match.

### Reusable set (`location_recipe.json`)

```json
{
  "name": "ref_room_v1",
  "metadata": {"use": "small living room", "look": "room", "surface": "wood", "stage": [-6,-5,6,5], "lanes": [], "spots": []},
  "objects": [
    {"kind": "plane", "bounds": [-10,-9,10,9], "z": 0, "color": "#9B7155"},
    {"kind": "box", "pos": [0,-8,5], "size": [20,0.5,10], "color": "#DAD2C2", "cutaway": {"point": [0,-8,0], "normal": [0,1,0]}},
    {"kind": "box", "pos": [-8,0,5], "size": [0.5,16,10], "color": "#DAD2C2"},
    {"kind": "point", "pos": [0,0,8], "color": "#FFF2DC", "energy": 500, "radius": 1}
  ]
}
```

`box.pos` is center, `plane.bounds` are x0,y0,x1,y1, `library.pos` is bottom anchor and `prop` is a native prop library ID. `box` supports yaw, roughness, bevel and cutaway; `point` supports energy and radius. Use [Environment Atelier](docs/worlds.md) and `tools world` with `kind: architecture` for measured rooms, venues, storefronts and other constructed places: specify the source-supported layout, actual openings, wall trim, finishes, fixtures, mounted fabricated signage and imagery, and meaningful routes. Compose legible observed text with `visual fabricate-art`/`fabricate-prop`; preserve unknown wording as uncertain. Use managed geometry for irregular structural profiles. The simple declarative format remains appropriate for intentional blockout or simple forms; a color match alone cannot satisfy a distinctive location. Preview the finished set from the source camera approaches.

### Plan schema

The analyzer creates `reference_plan.json` with a locked source hash, FPS, frame count, `timeline_review` and one blank beat per candidate shot. It intentionally does **not** fabricate character descriptions or camera positions. Fill the generated skeleton after inspecting actual frames. Example fragment for a two-second shot:

```json
{
  "cast": {"hero": "hero_casual_v1"},
  "characters": {"hero": {"appearance": "Describe observed details and uncertain areas", "evidence": ["shot_001"], "wardrobe": {"casual": "hero_casual_v1"}}},
  "timeline_review": {"approved": true, "notes": "All overview pages checked; cuts confirmed"},
  "beats": [{
    "shot_id": "shot_001", "start_frame": 0, "end_frame": 60,
    "description": "Describe the observed setting and actions in order", "text": "",
    "set": "ref_room_v1", "place": {"hero": [0,0,0]}, "wardrobe": {"hero": "casual"},
    "do": [{"who": "hero", "do": "look", "at": 0.3, "turn": 12}],
    "shots": [{"at": 0, "on": "hero", "size": "medium", "height": "chest", "az": 20, "move": "hold", "amount": 0, "drift": 0}],
    "life": [0,0], "review": {"visual": true, "notes": "Evidence-based observations and interpretations"}
  }]
}
```

Use the actual analyzer's `schema`, `source_sha256`, `fps`, `total_frames` and all its beat boundaries. All action times are numeric local seconds, not `w0` tokens. Existing supported native `do`, `props`, `contacts`, `turkeys`, `signs`, `followers` and `look` are available; use upstream `plan_story.py` as schema reference. Keep `text` empty when not using native line checking, or insert verified transcript only. `review` is a declaration by a real reviewer, not a substitute for inspection.

Explicit camera `keys` replace native motion settings. Use `{"at":0,"on":"hero","keys":[{"at":0,"values":{"tx":0,"ty":0,"tz":3,"dist":14,"az":0,"el":8,"roll":0,"fov":50,"sx":0,"sy":0}},{"at":1.5,"values":{"dist":11,"az":15},"ease":"linear"}]}`. Camera target may be role(s), `prop:<name>`, or a world-space framing box `{"pos":[0,0,0],"size":[2,3,2]}`. `keys` start with all ten channels, then change only needed channels. Camera times are seconds from shot start (one camera starts at zero). Optional `actor_keys` entries `{"who":"hero","at":0.5,"values":{"root.x":1,"head.turn":20},"ease":"linear","exact":true}` disable spring on named channels when exact tracking is desired; procedural additive layers can still affect pose. Use native animation controls for realistic limb contact, not arbitrary positions that slide.

For animal/creature props use native `turkeys` entries e.g. `{"id":"dog1","style":"dog:#9F633C:#FFFFFF:none:chest","at":[1,0,0],"scale":0.8,"reference_path":[[0,1,0,0,0,0],[1.2,3,0,0,0,0]]}`. Path keys are local `[t,x,y,yaw,z,pitch]` with optional seventh scale. Native dog rig is stylized and moves as a whole; specialized limb/jaw motion needs a custom rig. Camera for animal uses a framing box or explicit camera keys. This is not an automatic motion-capture system.

The low-level reference recipe supports optional top-level `captions` entries `[absolute_start_sec, absolute_end_sec, "word", "word"]` or title style for observed source captions. This is not a creative-score field or authorization to add captions. In registered production reproduce verified source graphics only via a supported authorized visual route; omit unsupported/unverified overlays and report any required unresolved content. Reference audio is not regenerated. Automatic source transitions other than hard cuts need explicit `transition_policy` (`hard_cut_approximation`, `fade_black`, `fade_white`); fades are approximate, authorized visual recutting permits the compositing operations in `EDITORIAL.md`. Native QC warnings may be intentionally justified via `qc_waivers` per beat (exact warning text to evidence-based reason). No blanket suppressions.

### Native review

Use `production_studio.py template NAME preview` to review every native shot, required sample, content window, instance, requirement and flag; inspect continuous playback and actual audio. Register `review-preview` and advance, then complete candidate elevation and final review using the main controller. No independent reference approval file authorizes a production.

## Limitations and validation

No universal single-click 3D reconstruction, automated exact character mesh reconstruction, or automated exact lip sync is supplied. A vision-capable agent must design the actual scene and visually inspect outputs. Custom hairstyles, complex garments, creature rigging, difficult motion and missing environments may require additional work. Original audio mode uses the first audio stream; incompatible audio causes a clear export failure. Render frame count and audio sample equality can be machine checked; high-quality art, animation fidelity and accurate visual synchronization need actual preview inspection. The provided tests are integration-level, not a certification of final visual quality.

Run `python -m unittest discover -s tests_reference -v`. See `ACCEPTANCE.md`. Full optional REA / Blender rendering needs local installation. Source and license notices remain under their original paths; Town MIT and REA Apache-2.0 apply to their respective code. Asset/model licenses can differ; check provenance and permissions before publication. This package is a combined derivative workspace, not an official upstream release.

##  1 cinematic extension

Optional shared configuration: see `CINEMATIC_README.md`. Without `cinematic.json` the configured native defaults apply within the same production controller. With a configuration file, profile sample counts/backend/resolution and per-shot lighting, materials, camera and grade overrides take effect; the preview signature includes that file, evidence frames and cinematic asset dependencies. Changes require a fresh preview and approval. The original audio stream-copy and decoded-audio verification remain mandatory. Verify actual Blender rendering locally.

## Character engine character identities and wardrobe
Read `CHARACTER_README.md`. Managed characters and wardrobe variants are native cast assets; reference validation checks canonical identity consistency. Optional shot-local `facial` tracks use numeric seconds. Preview signatures include character code and nested facial assets. Preserve the reference timing and audio.

## Production control

Use `production_studio.py` and `PRODUCTION_README.md` for reviewable cut candidates and pixel/audio evidence, reviewer-anchored subject tracking, source/plan evidence ledger, encoded-video QA, content-hashed reference shot recovery and unified script/reference/hybrid production gates. Specialist reference commands prepare and inspect evidence. The production controller governs evidence registration and release review. Complete local Blender acceptance.

## Reconstruct meaningful surfaces and structures

Use measured angled walls, profiles, closed mesh forms and reviewed multi-view correspondences as documented in `ENVIRONMENT_ATELIER.md`. Keep calibration, observations and estimated/author-authored closure distinct; do not claim unseen or unreadable details as facts. Use constrained dressing with reviewed candidate rankings and protected routes, and bind exact text or imagery to named mounts and prop surfaces with `VISUAL_FABRICATION.md`. Verify actual picture content, not just the dominant palette or matching asset category.
