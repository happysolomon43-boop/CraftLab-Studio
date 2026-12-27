# Getting started with Roblox Reference Studio

Productions are operated by a local coding agent running the studio's Python tools under one control document: **`Showrunner_Protocol.md`**. The Protocol is what turns a capable toolset into finished, high-quality video: it forces every department (acting, faces, camera, light, world, sound, FX, edit) to be considered on every beat, and it governs gates, evidence and review. Keep it at the studio root next to `AGENTS.md`, and start every production with the registered design and controller described in [Production Workflow](STUDIO_PROGRESSIVE_WORKFLOW.md).

## 1. Prepare your computer

Install Python 3.11 or 3.12, Blender 5.2 or later (5.2.5 is the pinned source version), and FFmpeg with FFprobe. Use the official downloads:

- https://www.python.org/downloads/
- https://www.blender.org/download/
- https://ffmpeg.org/download.html

Extract the studio ZIP. Open the directory containing `production_studio.py`, `AGENTS.md`, `Showrunner_Protocol.md` and `assets` in your terminal and a local coding agent. Codex, Claude Code and other compatible agents can operate the same Python tools. The agent must have permission to read and write the project directory and launch local commands. A normal browser chat cannot operate local Blender merely by receiving the ZIP. A Blender MCP server is optional; the native controller launches Blender directly. The bundled Blender source is not an executable; see [Native authoring](NATIVE_AUTHORING.md) for local installation, source build and application launch (`python production_studio.py blender-source`, `blender-app`).

## 2. Install dependencies

Create a project virtual environment. On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

On macOS/Linux:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Run `python production_studio.py verify doctor`. If Blender is not found, copy `settings.example.json` to `settings.json` and set the Blender executable path. Confirm FFmpeg and FFprobe are on PATH. `python setup_check.py` provides further checks; `--fix` explicitly permits installation. `python production_studio.py verify smoke` runs real Blender acceptance jobs; **inspect the rendered images** before production. Private Starter Rigs require individually reviewed calibration as described in `STARTER_RIG_INTEGRATION.md` and `CHARACTER_ATELIER.md`; native characters can be used without them.

To record the complete installed Python package environment after successful checks, use `python dependency_lock.py record environment.json`. On the same Python/platform a clean environment can replay it with `python dependency_lock.py install environment.json` or compare it with `verify`. Record Blender/FFmpeg versions and model files separately. Optional voice/model providers require their own setup and authorization.

### Optional external asset access

If you authorize use of an external Google Drive asset collection, configure credentials on the production host via private environment variables. From the extracted Studio root run:

```sh
python3 setup_studio_drive.py --source "$STUDIO_DRIVE_SOURCE" --folder-url "$STUDIO_DRIVE_FOLDER_URL"
python3 visual_asset_studio.py external-sources
python3 visual_asset_studio.py external-search "$STUDIO_DRIVE_SOURCE" "wooden chest" --kind model
```

The launcher registers the source and indexes **metadata only**, not the collection’s asset bodies. It prompts for a Google Drive API key if one is not already in `STUDIO_DRIVE_API_KEY`. If public API-key access is insufficient, use an authorized read-only `STUDIO_DRIVE_ACCESS_TOKEN` with the regular Studio CLI (`visual external-register`, then `visual external-index ... --allow-external`); the launcher specifically selects the key route. Do not embed keys in source, archives or production outputs. Its child-process credential does not persist in your shell: later live requests need their own authorized environment, or the launcher can forward a single CLI command after `--`. Local catalogue search requires a completed index but no new network request. A failed index is a blocker for that source, not proof that the collection is empty.

Example of a selected fetch, only after authorizing the specific network operation and a sufficient positive byte cap (replace `FILE_ID` with an actual indexed ID; 50,000,000 is an illustrative maximum, not a default):

```sh
python3 setup_studio_drive.py --source "$STUDIO_DRIVE_SOURCE" --folder-url "$STUDIO_DRIVE_FOLDER_URL" -- visual external-fetch "$STUDIO_DRIVE_SOURCE" FILE_ID --max-bytes 50000000 --allow-external
```

The agent inspects the resulting cached bytes and required sidecar files, records actual author/licence and derivative rights, and chooses the appropriate native publication path. `visual external-publish-prop` directly accepts a reviewed triangulated single-material OBJ with an optional separately fetched texture; other formats need inspected conversion/character/rig/world preparation. An archive must be fetched as the selected whole file and inspected; members cannot be individually retrieved through this index and there is no automatic extraction. Do not fetch an entire collection. Once published, the local asset participates in the normal production pipeline. Live access and catalogue contents must be verified on the host; a shared link alone establishes neither access nor reuse rights.

## 3. Start the agent correctly

Open [SHOWRUNNER.md](SHOWRUNNER.md) and [AGENT_GUIDE.md](AGENT_GUIDE.md). Prepare the source with the appropriate mode, establish canonical clock, author a full production design, and use the 12-verb `production_studio.py` controller. Use `project status` and `verify` gates across stages. The preliminary animatic is not a native render. Manufacture the actual subjects, exact content and interfaces before final camera treatment. Complete the independent elevation pass and final-profile review before release.

## 4. Troubleshooting

If a command fails, inspect the actual error, check dependencies and paths, and run the affected validation again. Never bypass source, capability, render or review checks. Unavailable Blender, uncalibrated rigs and unresolved assets are blockers, not evidence of a completed render. If the agent drifts (generic shots, empty facial tracks, no light or sound design), use the registered refinement frontier and return to the responsible production stage. Keep API credentials outside shared projects. See `ACCEPTANCE.md` for local validation and `README.md` for the operating guide index.

## Construct and verify story-specific environmental content

Author the actual artwork and publish it with `visual fabricate-prop`. Define an architecture recipe with measured `forms` or `dressing` slots and use `tools world-inspect --recipe RECIPE.json` before `tools world RECIPE.json`. Use the exact installed revision in the creative score, and bind the content with the named surface (or architectural mount), layer IDs, text or photograph fingerprint and required frame interval. See the complete contracts in `VISUAL_FABRICATION.md` and `ENVIRONMENT_ATELIER.md`. Inspect full-resolution content samples and continuous encoded footage before approval.

### Manufacture the actual scene information

For a script or reference scene, first identify what the viewer must recognize or read: the physical location, meaningful fixtures, name/logo, exact supported message, photograph or other content. Use the Protocol’s T13 register with T11/T12. Compose artwork and publish compatible named-surface props using `visual fabricate-art` / `visual fabricate-prop`; use `visual photograph` for an image of the actual registered cast. Construct architectural assemblies and mounts, then rank compatible dressing candidates and let the bounded placement solver check clear routes. For a translating static reference shot, use `tools world-reconstruct` and review the output; align chosen mesh candidates with `tools world-fit`, then `tools world-inspect --recipe` and `tools world`. The precise input bounds and commands are in `ENVIRONMENT_ATELIER.md`. Bind each meaningful carrier’s exact content and state/interval in the score; watch the actual preview and final for recognition, readable words and physical action. A fabricated artwork image is not proof of its rendered appearance.
