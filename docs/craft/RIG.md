# Rigging, Cast Forge & Deformation Craft (`docs/craft/RIG.md`)

Owns `lanes/rig/<actor>/` (`studio/rig/`). Design every actor's anatomy, proportions, and performance range before choosing a rig profile. All core rigging is medium- and platform-agnostic; legacy brick-avatar adapters are retired outside core.

## 1. Cast Forge: Actor Before Rig

1. **Brief from dossier:** Define silhouette, proportions, age/status cues, palette, posture, wardrobe, signature tell, and required motion/contact/facial range. Keep `observed` facts distinct from `authored` choices.
2. **Choose the right anatomy:**
   - **Standard / stylized humanoid:** biped FK/IK rig with volume-audited skinning, clean joint limits, and contact anchors (`foot_L_sole`, `foot_R_sole`, `hand_L_grip`, `hand_R_grip`).
   - **Creature / quadruped / nonstandard anatomy:** species-appropriate articulated skeleton and pose tracks; never borrow human channels blindly.
   - **Layered or rigid decal heads:** keep static head textures clearly labeled; never pretend a rigid head supports independent brow/lid/mouth blendshapes.
3. **Identity & wardrobe continuity:** Use one logical identity across variants (`hero_v1`, `hero_v1_coat`, `hero_v1_night`). Variants change wardrobe or state, never identity.

## 2. Canonical Facial Rig Contract (`AU1`..`AU45` + Tier-1 ARKit Core)

- Normalize all FACS Action Unit identifiers without zero-padding: **`AU1`..`AU45`** (never `AU01`, `AU04`).
- **Tier-1 MVP Floor (15-shape ARKit core):** core brow/lid/cheek/jaw/mouth blendshapes plus eye aim, independent per-lid blink, and WAV-driven lip-sync.
- Unsupported AUs on stylized/early rigs degrade gracefully to `approximated` or `unavailable` reported honestly in `studio.execution/v1`—never silently dropped.
- Every audition reel runs `8` FACS AU combinations × `3` intensities (`0.3`, `0.65`, `1.0`), gaze shift with eye→head→torso lag, walk + sit, and full gesture range so CraftLab can assign each rig's `evidence_route` (`pixels_and_readback` vs `readback_primary`).

## 3. Weighting, Garment Fit & Deformation Checks (`ERR_RIG_DEFORM`)

Inspect front, profile, back, and extreme ROM poses at delivery camera distance:
- Ground sole clearance (`z = 0` at neutral rest pose).
- Normalized vertex weights (zero un-weighted vertices or stray cross-limb spikes).
- Shoulder, elbow, hip, and knee volume preservation during extreme bends.
- Garment overlap and secondary cloth/hair pin regions free of rest-pose clipping.
- Grip, seat, and head/eye attachment anchors verified on exact bone transforms.

## 4. Show Master Hygiene

Approved character `.blend` Show Masters saved to `Studio/04_Show_Masters/<show>/<sha256>.blend` must be:
- Script-free and self-contained (zero external absolute paths or private starter dependencies).
- Immutable once pinned in CraftLab's Show Lock (`bindings.json`).
- Height-verified to `1 cm` against the cast brief.

## 5. CLI Entrypoints

- `studio.py character {inspect,face,bind,rom,smoke}`
- `studio.py verify capabilities`
