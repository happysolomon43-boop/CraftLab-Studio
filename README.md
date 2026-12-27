# Roblox Reference Studio

An AI-assisted, agent-directed 3D animation and video reconstruction system for Roblox-style storytelling. The studio combines reusable characters, wardrobe, authored motion, environments, cameras, cinematic rendering, reference evidence, visual asset reconstruction, audio production and review-controlled delivery. Python directs production; Blender authors and renders 3D scenes; FFmpeg processes media.

![Bundled classic character cast](assets/cast_lineup.jpg)

For agent-directed productions, see [Showrunner Protocol](SHOWRUNNER.md) for source interpretation, compulsory craftsmanship, camera design and review.

## Production modes

- **Script:** Produce an original story from exact narration text, with authored scene direction and native voice/mixing tools.
- **Reference:** Rebuild authorized source footage using reviewed shot evidence and an exact 30 FPS output clock; preserve the first source audio stream and verify decoded samples and synchronization.
- **Hybrid:** Produce a new script using a separate reference as visual guidance; the new script and its narration remain authoritative.

The studio is a production framework, not an autonomous neural video generator. Its authoring tools can draft native direction, reconstruct calibrated landmarks, retarget mapped skeletons, generate modular sets, schedule actor paths, build silhouette meshes and weighted rigs, prepare visual masks, constrain articulated contacts, fit sampled garment meshes and assemble expressive spatial dialogue. An agent or operator must review evidence, prepare missing assets, inspect rendered footage and submit current registered review evidence. Exact visual reconstruction or unconstrained monocular motion capture is not guaranteed.

## Setup

Follow [Getting started](TUTORIAL.md). Install Python, Blender 5.2 or later and FFmpeg/FFprobe. Open the extracted directory in a local coding agent or terminal. Use the shared compatible dependency ranges and optionally record the resolved environment with `dependency_lock.py`.

```sh
python -m pip install -r requirements.txt
python production_studio.py verify doctor
python production_studio.py verify smoke
```

Inspect real smoke renders. Optional model and voice providers require separate setup and authorization.

## Production workflow

Use `python production_studio.py project new NAME --mode script|reference|hybrid --source SOURCE` (hybrid requires `--reference`). Prepare narration before design enrollment, inspect source/clock, then follow [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md) through Understand, Previsualize, Engineer, Manufacture, Integrate, Realize, Elevate and Accept. The controller derives readiness from the registered design and evidence. See [Showrunner Protocol](SHOWRUNNER.md) and [Production guide](PRODUCTION_README.md).

## System guides

- [Creative direction and editorial operations](CINEMATIC_ATELIER.md)
- [Editing contracts](docs/cinematography_acting.md)

- [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md)
- [Integrated construction](STUDIO_CONSTRUCTION.md) and [compulsory craftsmanship](STUDIO_CRAFTSMANSHIP.md)
- [Native interoperability](NATIVE_INTEROPERABILITY.md)
- [Studio authoring, reconstruction and isolation](SYSTEM_TOOLS.md)
- [Advanced authoring and reconstruction](ADVANCED_AUTHORING.md)
- [Native mesh and articulated asset authoring](NATIVE_AUTHORING.md)
- [Native visual fabrication](VISUAL_FABRICATION.md)
- [Environment Atelier — architectural construction and spatial identity](docs/worlds.md)
- [Architecture and runtime boundaries](docs/architecture.md)
- [Production orchestration](PRODUCTION_README.md)
- [Reference reconstruction](REFERENCE_README.md)
- [Cinematic rendering](CINEMATIC_README.md)
- [Character identity and wardrobe](CHARACTER_README.md)
- [Motion and performance](MOTION_README.md)
- [Environmental physics and asset registry](PHYSICS_README.md)
- [Visual asset reconstruction](VISUAL_ASSET_README.md)
- [Classic character tools](CHARACTERS.md) and [native story pipeline](bounce/STORY_PIPELINE.md)
- [Verification and acceptance](docs/directing_contract.md)

Agent operation is governed by `AGENTS.md`, `CLAUDE.md` and the local skills. Specialist authoring and inspection are available under the shared controller and native engine tools; production rendering, review and release require the registered design.

## Acceptance

Automated checks cover numerical baking, identity validation, timing, media processing, reconstruction utilities and controller orchestration. Actual Blender rendering, visual acceptance, platform/device compatibility, optional external dependencies and full production quality require local verification. See [ACCEPTANCE.md](docs/directing_contract.md) for executable acceptance procedures. Do not treat synthetic test frames or numerical diagnostics as finished video evidence.

## License and attribution

See [LICENSE](LICENSE), [creative acknowledgements](LICENSES/creative.md), and the bundled `vendor/rea-video/` Apache-2.0 notices for code and documentation terms.


The code and docs are MIT licensed (see [LICENSE](LICENSE)): use them, change them, make money with your videos.
Included third-party assets keep their own terms: Roblox avatar items and models belong to Roblox and their
creators (bundled so the tool works out of the box; use them under Roblox's terms); sound effects are from Kenney
(CC0) and BigSoundBank (free, don't resell the raw sounds), see `assets/sfx/LICENSES.md`; ground textures are
ambientCG (CC0); fonts Fredoka and Montserrat are SIL Open Font License. Not affiliated with Roblox.

## Production control

Use `status`, `advance`, `revise` and `recover` on the registered production. [Coordination](docs/architecture.md) describes the shared scheduler and isolation. Only the production controller can authorize native whole-film rendering and accepted release.

## Starter Rig foundations

Optional user-supplied seven-rig and HD-face library, calibrated FK playback, timed face texture selection, native-clock cast placement and evaluated ground inspection: [Starter Rig integration guide](STARTER_RIG_INTEGRATION.md). Latest contains the authorized private source assets; RRS requires separately authorized local assets. Native character generation is also supported. Actual Blender calibration and rendering are required before using any Starter Rig in accepted production.

### Character Atelier

A compositional authoring path within the existing character engine: immutable identities combine native wardrobe and components, compatible reviewed Starter body foundations, and independent HD/native facial layers. See [Character Atelier](CHARACTER_ATELIER.md) for Rig Anatomy calibration, Portrait Composer, semantic motion controls and actual acceptance boundaries. Use the same character recipes and ordinary cast IDs; direct Starter placement is also supported. The asset-inclusive Latest edition contains the user-supplied source rigs and faces and all seven Blender-measured body-control and Rig Anatomy profiles. RRS requires licensed local source assets and calibration.

### Facial artwork and performance
Use [Portrait Composer](PORTRAIT_COMPOSER.md) to select a reviewed HD artwork, prepare a managed identity, and author emotion, strength, gaze, blink and speech with the existing facial timeline. Search the complete personal collection using `python character_studio.py face-list`; select only prepared faces and verify independent-control capabilities.

## Story-world construction

[Environment Atelier](docs/worlds.md) covers measured angled structures, irregular profiles and meshes, local video reconstruction with camera/feature estimation and reviewed mesh fitting, calibrated reconstruction and constrained dressing. [Visual Fabrication](VISUAL_FABRICATION.md) covers exact content bindings, immutable artwork, photographic identities, changing displays and full-resolution picture review. Both use the ordinary Studio production lifecycle; the Showrunner’s Surface & Content Register (T13) connects visual facts and fabricated surfaces to exact requirement bindings and picture review. No calibration inputs are necessary for the bounded local static-shot route, but useful evidence and deliberate scale/alignment and review are necessary.
