"""Deterministic, stage-scoped capability, workflow, and film-craft registry.

Harvests surviving metadata from legacy ``production_engine/tool_selection.py``,
``production_engine/capability_utilization.py``, and all 23 craft cards from
``director_engine/creative/knowledge.json`` behind one pure-stdlib + Layer-0
``studio_core`` interface.

Stage payloads returned by :func:`for_stage` are canonical JSON strictly
bounded to ``max_bytes`` (default ``4096`` UTF-8 bytes) with live,
non-crashing optional-package availability probes.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from studio_core.io import studio_root
from studio_core.types import need

REGISTRY_SCHEMA = "studio-registry/v1"
KNOWLEDGE_JSON = studio_root() / "director_engine" / "creative" / "knowledge.json"
DEFAULT_MAX_BYTES = 4096
TARGET_COVERAGE_PERCENT = 90

# ---------------------------------------------------------------------------
# Harvested workflow preference order (from tool_selection.py)
# ---------------------------------------------------------------------------
WORKFLOWS: dict[str, tuple[tuple[str, tuple[str, ...]], ...]] = {
    "identity": (
        ("reuse-character", ("reviewed_matching_identity",)),
        ("visual sculpt-rig", ("rights", "rig_sculpt_recipe", "weights", "blender")),
        ("visual foundation-edit", ("rights", "foundation_recipe", "mapped_mesh")),
        ("visual native-foundation-retopo", ("rights", "native_mesh", "native_retopology_recipe", "blender")),
        ("visual native-foundation-rig", ("rights", "native_mesh", "authored_skeleton", "blender")),
        ("character_studio build", ("native_base", "identity_description")),
        ("visual import-character", ("rights", "mesh", "rig_mapping")),
    ),
    "face": (
        ("native facial timeline", ("layered_face", "reviewed_expression")),
        ("Portrait Composer", ("reviewed_portrait", "compatible_foundation", "reviewed_expression")),
        ("rig-phonemes", ("rig_action", "shape_mapping", "reviewed_phonemes")),
    ),
    "motion": (
        ("native action", ("known_step_or_gesture",)),
        ("apply-motion", ("reviewed_landmarks", "placed_character")),
        ("tracked-pose → apply-motion", ("role_track", "local_pose_model", "source_frames", "placed_character")),
        ("apply-rig", ("reviewed_rig", "reviewed_action", "placed_character")),
    ),
    "grounding": (
        ("native action", ("known_step_or_gesture", "clear_ground")),
        ("apply-route", ("reviewed_route", "placed_character")),
        ("refine-motion → apply-motion", ("reviewed_landmarks", "foot_intervals", "placed_character")),
    ),
    "contact": (
        ("native held attachment", ("native_grip", "registered_prop", "reviewed_target")),
        ("Contact Craft", ("reviewed_anchors", "reviewed_targets", "placed_character")),
        ("articulated-contact", ("reviewed_landmarks", "joint_mapping", "reviewed_targets")),
    ),
    "wardrobe": (
        ("reuse-character outfit", ("matching_reviewed_outfit",)),
        ("character_studio build", ("managed_identity", "wardrobe_description")),
        ("fit-garment-sequence", ("body_poses", "garment_mesh", "visible_deformation")),
        ("visual surface-fit", ("body_surface", "garment_mesh", "surface_fit_recipe")),
        ("visual native-garment-bake", ("native_scene", "garment_mesh", "body_surface", "garment_bake_recipe", "blender")),
    ),
    "set": (
        ("reuse-set", ("matching_registered_set",)),
        ("world", ("layout_recipe",)),
        ("world-inspect", ("architecture_recipe",)),
        ("world-reconstruct", ("static_source_shot", "estimated_scene_span")),
        ("world-fit", ("reviewed_reconstruction", "architecture_recipe", "measured_alignment")),
        ("texture-atlas", ("calibrated_views", "surface_mesh", "rights")),
    ),
    "prop": (
        ("visual fabricate-prop", ("rights", "fabrication_recipe", "surface_geometry")),
        ("visual sculpt", ("rights", "mesh", "sculpt_recipe")),
        ("visual foundation-edit", ("rights", "foundation_recipe", "mapped_mesh")),
        ("visual native-foundation-retopo", ("rights", "native_mesh", "native_retopology_recipe", "blender")),
        ("visual native-foundation-rig", ("rights", "native_mesh", "authored_skeleton", "blender")),
        ("visual sculpt-assembly", ("rights", "component_meshes", "joint_mapping", "sculpt_recipe")),
        ("visual native-sculpt", ("rights", "native_mesh", "native_edit_recipe", "blender")),
        ("reuse-prop", ("matching_registered_prop",)),
        ("hull", ("calibrated_silhouettes", "rights")),
    ),
    "fabrication": (
        ("visual fabricate-art", ("rights", "artwork_recipe")),
        ("visual fabricate-prop", ("rights", "fabrication_recipe", "surface_geometry")),
    ),
    "photography": (
        ("visual photograph", ("rights", "photograph_recipe", "registered_cast", "blender")),
    ),
    "display": (
        ("visual fabricate-prop", ("rights", "fabrication_recipe", "surface_geometry", "display_artworks")),
        ("visual fabrication-frame", ("fabrication_recipe", "functional_program", "frame_clock")),
        ("visual fabrication-tracks", ("matching_registered_prop",)),
        ("visual fabrication-migrate", ("matching_registered_prop", "functional_program")),
    ),
    "external_asset": (
        ("visual external-search", ("indexed_external_source", "asset_description")),
        ("visual external-fetch", ("selected_external_candidate", "authorized_download", "byte_budget")),
        ("visual external-publish-prop", ("cached_obj", "reviewed_geometry", "rights")),
    ),
    "effect": (
        ("native timed effect", ("frame_clock", "effect_anchor", "effect_recipe")),
    ),
    "interaction": (
        ("authored joint tracks", ("single_known_mechanism", "joint_mapping")),
        ("convex-bodies", ("collision_geometry", "physical_recipe", "frame_clock")),
        ("apply-simulation", ("reviewed_cache", "frame_clock")),
    ),
    "timing": (
        ("direct clock comparison", ("authoritative_frame_clock", "planned_frame_clock")),
        ("align-words", ("local_alignment_model", "narration", "transcript")),
        ("reference-brief", ("source_frames",)),
    ),
    "composition": (
        ("native camera adjustment", ("identified_composition_defect", "native_camera")),
        ("preflight-stills", ("native_bake", "blender")),
        ("motion-preflight", ("native_bake", "blender", "contiguous_window")),
    ),
    "appearance_evidence": (
        ("material-evidence", ("source_image", "color_uncertain")),
        ("preflight-stills", ("native_bake", "blender")),
        ("semantic-evidence", ("source_frames", "authorized_external_provider")),
    ),
    "motion_evidence": (
        ("motion-preflight", ("native_bake", "blender", "contiguous_window")),
    ),
    "sound": (
        ("direct playback", ("reviewable_audio",)),
        ("apply-dialogue", ("reviewed_speech_stems", "frame_clock")),
    ),
}

# ---------------------------------------------------------------------------
# Harvested capability tags (from tool_selection.py)
# ---------------------------------------------------------------------------
CAPABILITIES: dict[str, set[str]] = {
    "authored_architecture": {"world"},
    "measured_architectural_forms": {"world"},
    "calibrated_architectural_reconstruction": {"world"},
    "constraint_dressed_environment": {"world"},
    "structural_openings": {"world"},
    "architectural_graphic_mounts": {"world"},
    "authored_typography": {"visual fabricate-art", "visual fabricate-prop"},
    "mapped_graphic_surface": {"visual fabricate-prop"},
    "static_graphic_content": {"visual fabricate-prop"},
    "identity_bound_imagery": {"visual fabricate-prop"},
    "dynamic_display": {"visual fabricate-prop"},
    "functional_visual_state": {"visual fabricate-prop"},
    "streamed_surface": {"visual fabricate-prop", "visual fabrication-migrate"},
    "canonical_mechanism": {"visual fabricate-prop"},
    "surface_control": {"visual fabricate-prop", "Contact Craft"},
    "authored_surface_imagery": {"visual fabricate-art", "visual fabricate-prop"},
    "source_matched_motion": {"apply-motion", "tracked-pose → apply-motion", "apply-rig"},
    "bone_articulation": {"apply-rig", "articulated-contact", "rig-phonemes", "visual sculpt-rig", "visual native-foundation-rig"},
    "deforming_sculpt": {"visual sculpt-rig", "visual native-foundation-retopo", "visual native-foundation-rig"},
    "evaluated_contact": {"Contact Craft", "articulated-contact"},
    "continuous_motion_review": {"motion-preflight"},
    "independent_facial_artwork": {"Portrait Composer"},
    "deforming_garment": {"fit-garment-sequence"},
    "authored_sculpt": {"character_studio build"},
    "world_space_effect": {"native timed effect"},
    "actor_anchored_effect": {"native timed effect"},
    "custom_sculpted_geometry": {"visual sculpt", "visual native-sculpt", "visual sculpt-rig", "visual sculpt-assembly"},
    "articulated_prop": {"visual sculpt-assembly"},
    "topology_changing_sculpt": {"visual native-sculpt", "visual native-foundation-retopo"},
    "topology_preserving_deformation": {"visual sculpt", "visual native-sculpt", "visual sculpt-rig", "visual sculpt-assembly"},
}


def match(
    requirement: str,
    facts: list[str] | tuple[str, ...],
    *,
    exact_tool: str | None = None,
    capability: str | None = None,
) -> dict[str, Any]:
    """Filter workflow candidates by satisfied prerequisites and required capability."""
    if not isinstance(requirement, str) or requirement not in WORKFLOWS:
        raise ValueError("Unknown production requirement")
    candidates = WORKFLOWS[requirement]
    allowed_facts = {fact for _, required in candidates for fact in required}
    if (
        not isinstance(facts, (list, tuple))
        or any(not isinstance(fact, str) or fact not in allowed_facts for fact in facts)
    ):
        raise ValueError("Use registered evidence facts for this production requirement")
    if exact_tool is not None and exact_tool not in {tool for tool, _ in candidates}:
        raise ValueError("Tool is outside the requested production requirement")
    if capability is not None and (
        capability not in CAPABILITIES
        or not any(tool in CAPABILITIES[capability] for tool, _ in candidates)
    ):
        raise ValueError("Capability is outside the requested production requirement")
    rows = []
    selected = None
    fact_set = set(facts)
    for tool, prerequisites in candidates:
        missing = sorted(set(prerequisites) - fact_set)
        status = "missing_inputs" if missing else "eligible"
        if (
            (capability is not None and tool not in CAPABILITIES[capability])
            or (exact_tool is not None and tool != exact_tool)
        ):
            status = "outside_required_capability"
        if status == "eligible" and selected is None:
            selected = tool
            status = "selected"
        rows.append({"tool": tool, "status": status, "missing": missing})
    return {
        "requirement": requirement,
        "capability": capability,
        "selected": selected,
        "status": "recommended" if selected else "needs_evidence",
        "candidates": rows,
    }


def resolve_all(
    requirement: str,
    facts: list[str] | tuple[str, ...],
    *,
    capability: str | None = None,
) -> dict[str, Any]:
    """Return every eligible candidate without picking a first winner."""
    result = match(requirement, facts, capability=capability)
    rows = [
        {**row, "status": "eligible" if row["status"] == "selected" else row["status"]}
        for row in result["candidates"]
    ]
    return {
        "requirement": requirement,
        "capability": capability,
        "candidates": rows,
        "eligible": [row["tool"] for row in rows if row["status"] == "eligible"],
        "selected": None,
    }


def budget(value: int, maximum: int = 120) -> int:
    """Validate an integer frame review budget in ``[0, maximum]``."""
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f"Review budget must be an integer in 0..{maximum} frames")
    return value


# ---------------------------------------------------------------------------
# Harvested capability-utilization metadata (from capability_utilization.py)
# ---------------------------------------------------------------------------
ROWS: dict[str, dict[str, Any]] = {}


def _family(
    key: str,
    domain: str,
    description: str,
    routes: tuple[str, ...],
    anchors: tuple[str, ...],
    workflow: str | None = None,
) -> None:
    if key in ROWS:
        raise ValueError(f"Duplicate capability family: {key}")
    choices: dict[str, list[str]] = {x: [] for x in routes}
    if workflow:
        for name, prerequisites in WORKFLOWS[workflow]:
            choices[name] = list(prerequisites)
    ROWS[key] = {
        "atlas": domain,
        "description": description,
        "routes": choices,
        "anchors": tuple(anchors),
        "workflow": workflow,
    }


_family("narrative", "D01", "Source meaning, information, causal beats", ("source interpretation", "information ledger"), ("source", "review"))
_family("creative_treatment", "D02", "Creative thesis, visual and sound treatment", ("treatment alternatives", "creative score"), ("direction",))
_family("speech_preparation", "D03", "Narration, aligned dialogue and immutable timing", ("prepared narration", "supplied voice stems", "protected soundtrack", "tools dialogue", "tools align-words", "tools reconcile-words"), ("source", "audio"))
_family("character_identity", "D04", "Character identity and suitable foundation", ("native character reuse", "new_character.py", "Character Atelier", "native publication"), ("binding", "cast", "place"), "identity")
_family("wardrobe", "D04", "Clothing, accessories and wardrobe adaptation", ("image outfit projection", "native wardrobe", "Starter wardrobe", "visual surface-fit", "visual native-garment-bake"), ("wardrobe", "outfit_assets", "cast", "binding"), "wardrobe")
_family("face", "D05", "Prepared facial artwork, expression, gaze and blink", ("prepared native face", "authored native facial action"), ("facial", "articulated", "do", "binding"), "face")
_family("lip_sync", "D05", "Speaker-specific speech articulation and visemes", ("motion.dialogue", "motion_studio phonemes", "tools rig-phonemes"), ("motion.dialogue", "facial", "articulated", "audio"))
_family("prop", "D06", "Prop identity, construction and selection", ("native publication", "registered prop", "construction"), ("props", "binding"), "prop")
_family("procedural_modeling", "D06", "Measured primitives, profiles, lathe, swept and custom meshes", ("Forma", "construction component operations"), ("binding", "construction"))
_family("sculpting", "D06", "Sculpted geometry, detail and native mesh authoring", ("visual sculpt", "visual native-sculpt", "visual sculpt-assembly", "visual sculpt-rig", "Blender sculpting", "visual foundation-edit", "visual foundation-extract", "visual native-foundation-inspect", "visual native-foundation-edit", "visual foundation-transfer", "visual native-foundation-retopo"), ("binding", "construction"))
_family("articulated_modeling", "D06", "Moving components, native hierarchy and editable actions", ("visual sculpt-assembly", "native collection publication", "construction"), ("binding", "construction", "props", "articulated"))
_family("image_reconstruction", "D06", "Image masks, calibrated hull, textures and image mesh", ("tools foreground", "tools semantic-mask", "tools hull", "tools texture-atlas", "tools repair-texture", "tools image-mesh"), ("binding", "construction"))
_family("graphics", "D06", "Exact typography, imagery and physical graphic surfaces", ("native text", "native panel", "construction"), ("binding", "construction", "props"), "fabrication")
_family("photography", "D06", "Cast-consistent staged photographs", (), ("binding", "construction", "props"), "photography")
_family("display", "D06", "Timed screen and image-state content", ("native animated panel", "native text"), ("binding", "construction", "props"), "display")
_family("environment", "D07", "Location, geometry and environmental identity", ("native collection publication", "construction"), ("set", "binding", "construction"), "set")
_family("architecture", "D07", "Measured architecture, openings and irregular forms", ("tools world", "tools world-fit", "native construction"), ("set", "binding", "construction"))
_family("dressing", "D07", "Story props, zones, dressing and practical detail", ("world architecture dressing", "native set dressing", "registered prop placement"), ("set", "props", "binding", "construction"))
_family("extras", "D07", "Ambient life and background extras", ("life walkers", "life idle", "authored cast"), ("life", "place"))
_family("blocking", "D08", "Placement, staging and spatial marks", ("native place", "authored blocking"), ("place", "props", "set", "binding"))
_family("navigation", "D08", "Routes and grounding", ("tools route", "tools crowd-route", "tools apply-crowd"), ("do", "motion", "place"), "grounding")
_family("crowd", "D08", "Crowd spacing and coordinated routes", ("tools crowd-route", "tools apply-crowd", "life"), ("life", "place", "motion", "do"))
_family("body_performance", "D09", "Native body action, gesture, pose and alive holds", ("Bounce native actions", "authored motion", "native actor actions"), ("do", "motion", "articulation", "articulated", "place"))
_family("motion", "D10", "Motion tracks, layered clips, reconstructed and authored action", ("motion clips", "motion tracks", "native internal animation"), ("motion", "do", "articulated", "articulation"), "motion")
_family("gaze", "D10", "Motivated character gaze and attention", ("motion.gaze", "native facial timeline", "native look action", "authored rig action"), ("motion.gaze", "facial", "do", "articulated"))
_family("contact", "D10", "Contact solving and target alignment", ("motion.contacts", "native mesh relationship"), ("motion.contacts", "motion.attachments", "articulation", "articulated", "binding", "rehearsal"), "contact")
_family("attachments", "D10", "Held objects, moving attachments and object transfers", ("motion.attachments", "native hold/give action", "authored native attachment"), ("motion.attachments", "do", "props", "articulated"))
_family("animal", "D10", "Species-specific or authored articulated animal performance", ("native quadruped", "authored articulated animal"), ("motion.animals", "articulated", "binding"))
_family("rigging", "D11", "Skeletal articulation, skinning and native deformation", ("tools apply-rig", "visual sculpt-rig", "visual native-foundation-rig", "visual native-foundation-retopo", "native publication", "authored rig action"), ("articulated", "articulation", "binding", "construction"))
_family("secondary", "D11", "Secondary movement, cloth and garment dynamics", ("Component Dynamics", "fit-garment-sequence", "native secondary animation", "physics cloth"), ("articulation", "articulated", "physics", "motion", "binding"))
_family("physics", "D12", "Authored or simulated object interactions", ("native physics", "native mesh distance/clearance"), ("physics", "rehearsal", "binding", "props"), "interaction")
_family("weather", "D12", "Bounded atmospheric and environmental effects via vfx_briefs", ("native weather", "native timed effect", "native environment effects"), ("physics", "cinematic", "binding"), "effect")
_family("rigid_bodies", "D12", "Rigid or convex object dynamics, impact and breakup", ("convex-bodies", "impact-break", "authored joint tracks"), ("physics", "props", "binding", "rehearsal"))
_family("liquid", "D12", "Supported stylized liquid movement and surface appearance", ("liquid cache", "authored liquid state", "water material"), ("physics", "props", "cinematic", "binding"))
_family("cloth", "D12", "Supported cloth collision or authored fabric movement", ("cloth cache", "fit-garment-sequence", "visual native-garment-bake", "authored garment action"), ("physics", "articulated", "binding", "motion"))
_family("camera", "D13", "Shot purpose, camera framing and path", ("native camera adjustment", "THE LOOM", "authored camera keys"), ("shots", "cinematic", "direction"), "composition")
_family("focus", "D13", "Depth of field, focus keys and rack focus", ("cinematic focus", "authored focus keys"), ("cinematic", "shots"))
_family("lighting", "D14", "Motivated light, practicals and authored light tracks", ("native lighting rig", "cinematic light tracks", "authored environment lighting"), ("cinematic", "direction", "set"))
_family("materials", "D14", "Native surface materials, textures and optical appearance", ("Principled materials", "authored native materials", "material-evidence"), ("cinematic", "binding", "construction", "set", "props"))
_family("grade", "D14", "Colour grading and reference look matching", ("cinematic grade", "reference grade proposal", "authored look"), ("cinematic", "direction"))
_family("atmosphere", "D14", "HDRI, volumetrics, haze and atmospheric look", ("HDRI", "native volumetrics", "authored atmosphere"), ("cinematic", "physics", "set"))
_family("render", "D15", "Native Blender preview and final production rendering", ("EEVEE", "Cycles", "configured native renderer"), ("preview", "film"))
_family("preflight", "D15", "Diagnostic stills, motion windows and visual inspection", ("preflight-stills", "motion-preflight", "native sampled review"), ("preview", "review", "rehearsal"), "motion_evidence")
_family("sound", "D16", "Audible source or authored production sound", ("protected soundtrack", "native audio mix", "supplied speech stems", "authored audio"), ("audio", "film", "source"), "sound")
_family("foley", "D16", "Motivated sound effects and physical cues", ("native foley", "authored sound_cues", "provided effects"), ("sound_cues", "audio", "direction"))
_family("ambience", "D16", "Ambience, room tone, acoustics, stereo and silence", ("native ambience", "authored ambience", "room response", "motivated silence"), ("audio", "sound_cues", "direction"))
_family("editorial", "D17", "Purposeful cuts, shot rhythm and continuity", ("hard cut", "authored editorial sequence"), ("shots", "direction"))
_family("transitions", "D17", "Dissolves, wipes, fades, morphs and audio bridges", ("editorial transition", "audio bridge"), ("shots", "direction", "audio"))
_family("retime_media", "D17", "Supported time remapping and supplementary media", ("authored visual time remap", "registered editorial media"), ("shots", "direction"))
_family("continuity", "D18", "Identity, persistent state, spatial and clock continuity", ("tools continuity", "native binding continuity", "editorial continuity review"), ("review", "binding", "shots"))
_family("quality_review", "D19", "Actual shot, playback and positive improvement review", ("native preview review", "seven critic perspectives"), ("review", "preview", "film"))
_family("recovery", "D20", "Candidate comparison and recovery where improvement warrants it", ("candidate comparison", "restore-candidate"), ("comparison",))
_family("reference_intelligence", "D21", "Reference interpretation and visual-source fidelity", ("reference evidence", "REPLICA", "frame extraction"), ("source", "review"))
_family("reference_geometry", "D21", "Multi-view correspondence and measured architecture reconstruction", ("tools world-reconstruct", "tools world-fit", "calibrated triangulation"), ("binding", "construction", "source"))
_family("reference_motion", "D21", "Tracked pose and reconstructed performance", ("tracked-pose → apply-motion", "multi-view triangulation", "apply-rig"), ("motion", "articulated", "source"))
_family("feature_binding", "D22", "Exact native asset revision, instance and required interval", ("registered exact binding", "native adoption"), ("binding",))
_family("external_assets", "D23", "Authorized external discovery and reviewed acquisition", (), ("binding", "construction"), "external_asset")
_family("timing", "D03", "Protected picture and audio clock and alignment", (), ("source", "preview"), "timing")
_family("appearance_evidence", "D19", "Reference material or actual still evidence", (), ("review", "preview", "source"), "appearance_evidence")

EMPIRICAL_AXES: dict[str, str] = {
    "creative_treatment": "story",
    "character_identity": "character_continuity",
    "wardrobe": "character_continuity",
    "face": "face_speech",
    "lip_sync": "face_speech",
    "prop": "objects",
    "procedural_modeling": "objects",
    "sculpting": "objects",
    "articulated_modeling": "objects",
    "image_reconstruction": "objects",
    "graphics": "objects",
    "photography": "objects",
    "display": "objects",
    "environment": "environment",
    "architecture": "environment",
    "dressing": "environment",
    "extras": "environment",
    "reference_geometry": "environment",
    "blocking": "performance",
    "body_performance": "performance",
    "motion": "performance",
    "gaze": "performance",
    "animal": "performance",
    "reference_motion": "performance",
    "navigation": "motion_physics",
    "crowd": "motion_physics",
    "contact": "motion_physics",
    "attachments": "motion_physics",
    "rigging": "motion_physics",
    "secondary": "motion_physics",
    "physics": "motion_physics",
    "weather": "motion_physics",
    "rigid_bodies": "motion_physics",
    "liquid": "motion_physics",
    "cloth": "motion_physics",
    "camera": "camera",
    "focus": "camera",
    "lighting": "light_look",
    "materials": "light_look",
    "grade": "light_look",
    "atmosphere": "light_look",
    "sound": "sound",
    "foley": "sound",
    "ambience": "sound",
    "editorial": "editorial",
    "transitions": "editorial",
    "retime_media": "editorial",
}

EXPERIMENT_INPUTS: dict[str, tuple[str, ...]] = {
    "character_identity": ("cast", "characters", "articulated", "requirement_bindings", "outfit_assets", "subject/"),
    "wardrobe": ("wardrobe", "outfit_assets", "cast", "characters", "requirement_bindings"),
    "prop": ("props", "requirement_bindings", "subject/"),
    "procedural_modeling": ("props", "set", "requirement_bindings", "subject/"),
    "sculpting": ("props", "set", "requirement_bindings", "articulated", "subject/"),
    "articulated_modeling": ("articulated", "props", "requirement_bindings", "motion"),
    "image_reconstruction": ("props", "set", "requirement_bindings", "subject/"),
    "graphics": ("props", "requirement_bindings", "subject/"),
    "photography": ("props", "requirement_bindings", "subject/"),
    "display": ("props", "requirement_bindings", "subject/"),
    "environment": ("set", "props", "requirement_bindings", "subject/"),
    "architecture": ("set", "requirement_bindings", "props", "subject/"),
    "dressing": ("props", "set", "requirement_bindings"),
    "extras": ("life", "place"),
    "reference_geometry": ("set", "props", "requirement_bindings", "subject/"),
    "blocking": ("place", "do", "props"),
    "navigation": ("place", "motion", "do"),
    "crowd": ("life", "place", "motion"),
    "contact": ("motion", "articulated", "articulation", "do", "props", "place", "requirement_bindings"),
    "attachments": ("motion", "props", "do", "articulated"),
    "rigging": ("articulated", "articulation", "motion", "requirement_bindings"),
    "secondary": ("articulated", "articulation", "motion", "physics"),
    "physics": ("physics", "motion", "props"),
    "weather": ("physics", "cinematic", "vfx_briefs"),
    "rigid_bodies": ("physics", "motion", "props"),
    "liquid": ("physics", "props"),
    "cloth": ("physics", "motion", "articulated"),
    "animal": ("motion", "articulated", "do", "requirement_bindings"),
    "reference_motion": ("motion", "articulated", "do"),
    "camera": ("shots", "camera", "focus", "dof", "motion_blur"),
    "focus": ("shots", "focus", "dof", "camera"),
    "lighting": ("lighting", "light", "look", "set"),
    "grade": ("grade", "grade_adjust", "view_transform", "look"),
    "materials": ("materials", "requirements", "subject/", "set", "props"),
    "atmosphere": ("atmosphere", "lighting", "look", "set"),
    "face": ("facial", "motion", "do", "articulated", "subject/"),
    "lip_sync": ("facial", "motion", "do", "articulated", "subject/"),
    "body_performance": ("do", "motion", "articulated", "articulation", "performance", "place", "subject/"),
    "motion": ("motion", "do", "articulated", "articulation", "subject/"),
    "gaze": ("motion", "facial", "do", "articulated"),
    "sound": ("audio", "sound", "sfx", "sound_cues", "ambience", "music", "dialogue", "sound_design", "audio_bridges"),
    "foley": ("sfx", "sound_cues", "audio", "sound", "sound_design"),
    "ambience": ("ambience", "sfx", "sound_cues", "audio", "sound", "sound_design"),
    "editorial": ("shots", "editorial", "transition", "transitions"),
    "transitions": ("shots", "editorial", "transition", "transitions", "audio"),
    "retime_media": ("editorial", "shots", "transition", "transitions"),
}

CAP_TAGS: dict[str, str] = {
    "calibrated_atelier_foundation": "rigging",
    "bone_articulation": "rigging",
    "deforming_sculpt": "rigging",
    "articulated_prop": "articulated_modeling",
    "custom_sculpted_geometry": "sculpting",
    "topology_changing_sculpt": "sculpting",
    "topology_preserving_deformation": "sculpting",
    "authored_architecture": "architecture",
    "measured_architectural_forms": "architecture",
    "structural_openings": "architecture",
    "calibrated_architectural_reconstruction": "reference_geometry",
    "constraint_dressed_environment": "dressing",
    "authored_typography": "graphics",
    "mapped_graphic_surface": "graphics",
    "static_graphic_content": "graphics",
    "authored_surface_imagery": "graphics",
    "identity_bound_imagery": "photography",
    "dynamic_display": "display",
    "functional_visual_state": "display",
    "streamed_surface": "display",
    "canonical_mechanism": "articulated_modeling",
    "surface_control": "contact",
    "architectural_graphic_mounts": "graphics",
    "source_matched_motion": "motion",
    "evaluated_contact": "contact",
    "continuous_motion_review": "preflight",
    "independent_facial_artwork": "face",
    "deforming_garment": "secondary",
    "world_space_effect": "weather",
    "actor_anchored_effect": "weather",
    "authored_sculpt": "sculpting",
    "native_collection": "feature_binding",
    "native_materials": "materials",
    "native_evaluated_geometry": "feature_binding",
    "native_authored_motion": "motion",
    "native_bone_deformation": "rigging",
    "native_content": "graphics",
    "native_set": "environment",
}

SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"\b(?:later|years? later|months? later|evening|morning|season)\b", ("lighting", "grade", "wardrobe", "dressing", "transitions", "ambience")),
    (r"\b(?:rain(?:ing)?|snow(?:ing)?|fog|mist|wind(?:y)?|storm)\b", ("weather", "atmosphere", "ambience", "secondary")),
    (r"\b(?:door|window|stairs?|threshold|hallway)\b", ("architecture", "navigation", "camera", "continuity")),
    (r"\b(?:hold(?:s|ing)?|held|hug(?:s|ged|ging)?|grab(?:s|bed|bing)?|hand(?:s|ed)? over|open(?:s|ed|ing)?|pour(?:s|ed|ing)?|carry|carries|carried)\b", ("contact", "attachments", "camera", "foley")),
    (r"\b(?:look(?:s|ed|ing)?|notic(?:e|es|ed|ing)|watch(?:es|ed|ing)?|wait(?:s|ed|ing)?|sees?|saw)\b", ("gaze", "face", "camera")),
    (r"\b(?:say|says|said|speak(?:s|ing)?|spoke|dialogue|whisper(?:s|ed|ing)?|shout(?:s|ed|ing)?)\b", ("speech_preparation", "lip_sync", "face", "sound", "camera")),
    (r"\b(?:smile(?:s|d)?|cry|cries|cried|crying|angry|sad|happy|fear|afraid|shock(?:ed)?|emotion)\b", ("face", "body_performance", "grade", "camera")),
    (r"\b(?:crowd|everyone|students|group|audience)\b", ("crowd", "extras", "navigation", "camera")),
    (r"\b(?:dog|cat|animal|horse|bird|creature)\b", ("animal", "rigging", "sculpting", "foley")),
    (r"\b(?:break(?:s|ing)?|broke|smash(?:es|ed|ing)?|drop(?:s|ped|ping)?|shatter(?:s|ed|ing)?|impact|explosion)\b", ("rigid_bodies", "physics", "foley", "camera")),
    (r"\b(?:liquid|water|pour(?:s|ed|ing)?|spill(?:s|ed|ing)?|puddle)\b", ("liquid", "materials", "physics")),
    (r"\b(?:cloth|hair|cape|flag|garment|dress|coat)\b", ("wardrobe", "cloth", "secondary", "materials")),
    (r"\b(?:rotate(?:s|d)?|hinge|joint|mechanical|deform(?:s|ed|ing)?|articulated)\b", ("articulated_modeling", "rigging", "physics")),
    (r"\b(?:hospital|school|institution|uniform|occupation|historical|brand|logo|sign|letter|book)\b", ("architecture", "graphics", "dressing", "prop", "wardrobe")),
    (r"\b(?:read(?:s|ing)?|write(?:s|ing)?|wrote|dial(?:s|ed|ing)?|scroll(?:s|ed|ing)?|screen|phone|display|message)\b", ("graphics", "display", "contact", "attachments", "camera")),
    (r"\b(?:photograph|portrait|family photo|picture frame)\b", ("photography", "graphics", "prop")),
    (r"\b(?:night|dusk|dawn|sunset|sunrise|dark|lamp)\b", ("lighting", "atmosphere", "dressing")),
    (r"\b(?:chase|run(?:s|ning)?|ran|fall(?:s|ing)?|fell|jump(?:s|ed|ing)?)\b", ("body_performance", "motion", "navigation", "camera", "foley", "physics")),
    (r"\b(?:silence|silent|lonely|alone|loneliness)\b", ("ambience", "body_performance", "camera")),
    (r"\b(?:memory|dream|flashback|reveal|secret)\b", ("editorial", "transitions", "grade", "camera", "narrative")),
    (r"\b(?:reference image|silhouette|image projection|texture projection)\b", ("image_reconstruction", "sculpting", "materials")),
)

ROUTE_ANCHORS: dict[str, set[str]] = {
    "motion.contacts": {"motion.contacts"},
    "motion.attachments": {"motion.attachments"},
    "motion.gaze": {"motion.gaze"},
    "motion.dialogue": {"motion.dialogue"},
    "native timed effect": {"physics", "vfx_briefs"},
    "Bounce native actions": {"do", "place"},
    "native place": {"place"},
    "native facial timeline": {"facial"},
    "native lighting rig": {"cinematic", "direction", "set"},
    "native foley": {"audio", "sound_cues"},
    "protected soundtrack": {"audio", "source", "film"},
    "registered exact binding": {"binding"},
    "native mesh relationship": {"rehearsal"},
    "native mesh distance/clearance": {"rehearsal"},
    "candidate comparison": {"comparison"},
    "restore-candidate": {"comparison"},
}


def scanner(facts: dict[str, Any]) -> dict[str, dict[str, list[str]]]:
    """Lexical review hints mirroring the Showrunner scanner (leads only, not mandates)."""
    hits: dict[str, dict[str, set[str]]] = {}
    for ref, obj in facts.items():
        if ref == "source_beat":
            text_val = obj.get("text", "")
        elif ref == "beat":
            text_val = " ".join(str(obj.get(k, "")) for k in ("intent", "performance", "light", "sound"))
        elif ref.startswith(("requirement:", "subject:")):
            text_val = str(obj.get("description", ""))
        else:
            continue
        for pattern, keys in SIGNALS:
            matches = sorted({m.group(0).casefold() for m in re.finditer(pattern, text_val, re.I)})
            if matches:
                for key in keys:
                    hits.setdefault(key, {}).setdefault(ref, set()).update(matches)
    return {
        k: {ref: sorted(v) for ref, v in sorted(rows.items())}
        for k, rows in sorted(hits.items())
    }


def capability_catalog() -> dict[str, Any]:
    """Return the unified capability catalog payload (replaces capability_utilization.catalog)."""
    return {
        "schema": "studio-capability-catalog/v1",
        "registry_schema": REGISTRY_SCHEMA,
        "coverage_target_percent": TARGET_COVERAGE_PERCENT,
        "families": ROWS,
        "empirical_axes": EMPIRICAL_AXES,
        "empirical_inputs": EXPERIMENT_INPUTS,
        "specific_route_anchors": {k: sorted(v) for k, v in ROUTE_ANCHORS.items()},
        "scanner_signals": [{"pattern": p, "families": list(k)} for p, k in SIGNALS],
        "native_capability_tags": {**{x: CAP_TAGS.get(x, "feature_binding") for x in CAPABILITIES}, **CAP_TAGS},
        "craft_card_count": len(craft_cards()),
        "scope": "Bounded instrument families and alternatives. Authored semantic applicability and saturation; no automatic artistic optimality claim.",
    }


# ---------------------------------------------------------------------------
# Role-driven semantic action schemas (replaces hardcoded R6 verbs in atelier)
# ---------------------------------------------------------------------------
_DEFAULT_ACTION_SCHEMA: dict[str, tuple[str, ...]] = {
    "walk": ("to",),
    "run": ("to",),
    "wave": ("side", "face"),
    "fall": ("face",),
    "jump": ("dx", "dy", "height"),
    "sit": ("on", "face"),
    "stand": ("face",),
    "nod": (),
    "sleep": ("on",),
    "hop": (),
    "shock": (),
    "get_up": (),
    "turn": ("yaw",),
    "look": ("turn", "nod"),
    "point": ("xy", "face"),
    "face": ("face",),
    "hug": ("to",),
    "high_five": ("to",),
    "help_up": ("target",),
    "pose": ("pose", "face", "keep", "hold"),
    "alive": (),
    "hide": (),
    "show": (),
    "hold": ("item", "arm", "face"),
    "give": ("to", "item"),
    "eat": ("item",),
    "lie": ("on",),
    "idle": (),
    "approach": ("target",),
    "retreat": ("from",),
    "reach": ("target",),
    "grab": ("prop",),
    "release": ("prop",),
    "use": ("prop",),
    "open": ("target",),
    "close": ("target",),
    "push": ("target",),
    "pull": ("target",),
    "shake_head": (),
    "gesture": ("kind",),
    "react": ("emotion",),
    "speak": ("line",),
}

_ROLE_ACTION_OVERRIDES: dict[str, dict[str, tuple[str, ...]]] = {
    "camera": {
        "hold": (),
        "pan": ("amount",),
        "tilt": ("amount",),
        "dolly": ("amount",),
        "track": ("target",),
        "orbit": ("target", "amount"),
        "focus": ("target",),
    },
    "prop": {
        "open": ("angle",),
        "close": ("angle",),
        "rotate": ("axis", "angle"),
        "activate": ("state",),
        "deactivate": ("state",),
    },
    "quadruped": {
        "idle": (),
        "walk": ("to",),
        "run": ("to",),
        "sit": (),
        "lie": (),
        "look": ("target",),
        "approach": ("target",),
        "jump": ("target",),
        "react": ("emotion",),
    },
    "vehicle": {
        "idle": (),
        "move": ("to",),
        "turn": ("yaw",),
        "stop": (),
        "open": ("part",),
        "close": ("part",),
    },
}


def action_ports(record: dict[str, Any] | None) -> dict[str, tuple[str, ...]]:
    """The verbs one bound subject can actually perform, from its capability record.

    An explicit ``actions`` map wins; otherwise ``action_class`` or ``rig_class``
    selects a class schema; otherwise the humanoid default. The director prompt and
    the score compiler both call this, so they cannot disagree.
    """
    record = record or {}
    declared = record.get("actions")
    if isinstance(declared, dict) and declared:
        need(all(isinstance(v, str) and isinstance(a, (list, tuple)) and all(isinstance(x, str) for x in a)
                 for v, a in declared.items()), f"Malformed actions on capability record {record.get('id')!r}")
        return {verb: tuple(args) for verb, args in declared.items()}
    for key in ("action_class", "rig_class"):
        if record.get(key) in _ROLE_ACTION_OVERRIDES:
            return dict(_ROLE_ACTION_OVERRIDES[record[key]])
    return dict(_DEFAULT_ACTION_SCHEMA)


def action_schema(role: str | None = None) -> dict[str, tuple[str, ...]]:
    """Return allowed semantic action verbs and required argument names for ``role``."""
    if role and role in _ROLE_ACTION_OVERRIDES:
        return dict(_ROLE_ACTION_OVERRIDES[role])
    return dict(_DEFAULT_ACTION_SCHEMA)


# ---------------------------------------------------------------------------
# Film-craft cards (23 cards from director_engine/creative/knowledge.json)
# ---------------------------------------------------------------------------
_CARDS_CACHE: list[dict[str, Any]] | None = None


def craft_cards() -> list[dict[str, Any]]:
    """Load and return all 23 film-craft cards from ``knowledge.json``."""
    global _CARDS_CACHE
    if _CARDS_CACHE is not None:
        return [dict(c) for c in _CARDS_CACHE]
    data = json.loads(KNOWLEDGE_JSON.read_text(encoding="utf-8"))
    cards = list(data.get("cards", []))
    _CARDS_CACHE = cards
    return [dict(c) for c in cards]


def retrieve_cards(query: str = "", limit: int = 12) -> list[dict[str, Any]]:
    """Context-sensitive deterministic retrieval over all 23 film-craft cards."""
    if type(limit) is not int or not 1 <= limit <= 24:
        raise ValueError("limit must be an integer in 1..24")
    words = set(re.findall(r"[a-z0-9]+", str(query).casefold()))
    ranked = sorted(
        craft_cards(),
        key=lambda c: (
            not bool(c.get("core")),
            -len(
                words
                & set(
                    re.findall(
                        r"[a-z0-9]+",
                        f"{c.get('discipline', '')} {' '.join(c.get('tags', []))} {c.get('principle', '')} {c.get('application', '')}".casefold(),
                    )
                )
            ),
            str(c.get("id", "")),
        ),
    )
    return ranked[:limit]


# ---------------------------------------------------------------------------
# CatalogEntry & deterministic < 4 KB stage-scoped selector
# ---------------------------------------------------------------------------
def _default_envelope() -> dict[str, int]:
    return {"ram_mb": 512, "vram_mb": 0, "cpu_cores": 1, "timeout_s": 60}


@dataclass(frozen=True)
class CatalogEntry:
    """Single registered capability, workflow, craft card, adapter, shader, or medium."""

    id: str
    kind: str
    stages: tuple[str, ...] = ("direction",)
    roles: tuple[str, ...] = ("*",)
    inputs_schema: dict[str, Any] = field(default_factory=dict)
    outputs_schema: dict[str, Any] = field(default_factory=dict)
    blender_min_version: tuple[int, ...] = (5, 0)
    resource_envelope: dict[str, int] = field(default_factory=_default_envelope)
    license_scope: str = "internal"
    optional_package: str | None = None
    binary: str | None = None
    available: bool = True
    summary: str = ""
    priority: int = 50

    def live_available(self) -> bool:
        """Probe optional Python package / binary availability without raising."""
        if not self.available:
            return False
        if self.optional_package:
            try:
                if importlib.util.find_spec(self.optional_package) is None:
                    return False
            except (ImportError, ValueError, ModuleNotFoundError):
                return False
        if self.binary and shutil.which(self.binary) is None:
            return False
        return True

    def compact_dict(self) -> dict[str, Any]:
        """Compact canonical dict used inside ``< 4 KB`` prompt payloads."""
        return {
            "id": self.id,
            "k": self.kind,
            "a": self.live_available(),
            "p": self.priority,
            "s": self.summary[:120],
        }


_BUILTIN_MEDIUM_ENTRIES: tuple[CatalogEntry, ...] = (
    CatalogEntry(id="medium:realistic_3d", kind="medium", stages=("direction", "look", "asset"), summary="PBR GGX, AgX, physical DoF, on-1s", priority=90),
    CatalogEntry(id="medium:stylized_3d", kind="medium", stages=("direction", "look", "asset"), summary="Simplified silhouettes, controlled roughness, rim light", priority=85),
    CatalogEntry(id="medium:painterly_npr", kind="medium", stages=("direction", "look"), summary="Directional brushstrokes, canvas grain, pigment bleed", priority=80),
    CatalogEntry(id="medium:cel", kind="medium", stages=("direction", "look"), summary="Quantized terminator bands, SHADER_TO_RGB, ink px", priority=80),
    CatalogEntry(id="medium:voxel", kind="medium", stages=("direction", "look", "asset"), summary="Chunk grid, micro-bevels, palette UV indexing", priority=75),
    CatalogEntry(id="medium:brick", kind="medium", stages=("direction", "look", "asset"), summary="8mm pitch, 3.2mm plate, 4.8mm stud, 0.1mm seam", priority=75),
    CatalogEntry(id="medium:stop_motion", kind="medium", stages=("direction", "look", "motion"), summary="On-2s/3s exposure cadence, smear frames, tactile jitter", priority=75),
    CatalogEntry(id="medium:hybrid_2d_25d", kind="medium", stages=("direction", "look", "compositing"), summary="GPv3 parallax layers, depth-sorted occlusion", priority=75),
)

_BUILTIN_TOOL_ENTRIES: tuple[CatalogEntry, ...] = (
    CatalogEntry(id="tool:blender", kind="tool", stages=("direction", "asset", "world", "render", "verify"), binary="blender", summary="Headless Blender 5.x+ runtime via run_managed()", priority=95),
    CatalogEntry(id="tool:ffmpeg", kind="tool", stages=("direction", "intake", "render", "audio", "verify"), binary="ffmpeg", summary="Media probing, encoding, and frame extraction", priority=92),
    CatalogEntry(id="tool:opencv", kind="tool", stages=("intake", "verify"), optional_package="cv2", summary="Full-res intake, geometry tracking, masks", priority=85),
    CatalogEntry(id="tool:numpy", kind="tool", stages=("intake", "asset", "motion", "verify"), optional_package="numpy", summary="Numerical array & linear algebra backend", priority=88),
    CatalogEntry(id="tool:pil", kind="tool", stages=("direction", "intake", "verify"), optional_package="PIL", summary="Image IO, contact sheets, motion strips", priority=88),
)


def _stage_map_for_workflow(req: str) -> tuple[str, ...]:
    mapping = {
        "identity": ("direction", "asset", "character"),
        "face": ("direction", "character", "motion"),
        "motion": ("direction", "motion"),
        "grounding": ("direction", "motion", "world"),
        "contact": ("direction", "motion", "physics"),
        "wardrobe": ("direction", "asset", "character"),
        "set": ("direction", "world"),
        "prop": ("direction", "asset"),
        "fabrication": ("direction", "asset"),
        "photography": ("direction", "asset", "look"),
        "display": ("direction", "asset"),
        "external_asset": ("direction", "asset"),
        "effect": ("direction", "physics", "vfx"),
        "interaction": ("direction", "physics"),
        "timing": ("direction", "intake", "audio"),
        "composition": ("direction", "render", "verify"),
        "appearance_evidence": ("direction", "look", "verify"),
        "motion_evidence": ("direction", "motion", "verify"),
        "sound": ("direction", "audio"),
    }
    return mapping.get(req, ("direction",))


def all_entries() -> list[CatalogEntry]:
    """Return the complete deterministic list of built-in + harvested registry entries."""
    entries: list[CatalogEntry] = list(_BUILTIN_TOOL_ENTRIES) + list(_BUILTIN_MEDIUM_ENTRIES)
    for req, candidates in sorted(WORKFLOWS.items()):
        stages = _stage_map_for_workflow(req)
        top_tools = ", ".join(tool for tool, _ in candidates[:2])
        entries.append(
            CatalogEntry(
                id=f"wf:{req}",
                kind="workflow",
                stages=stages,
                summary=f"{len(candidates)} routes: {top_tools}",
                priority=70,
            )
        )
    for card in craft_cards():
        cid = str(card.get("id", "unknown"))
        disc = str(card.get("discipline", ""))
        principle = str(card.get("principle", ""))
        entries.append(
            CatalogEntry(
                id=f"card:{cid}",
                kind="craft_card",
                stages=("direction", "verify"),
                summary=f"{disc}: {principle}"[:120],
                priority=65 if card.get("core") else 45,
            )
        )
    return entries


def for_stage(
    stage: str,
    *,
    role: str | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    extra_entries: Iterable[CatalogEntry] | None = None,
) -> str:
    """Return deterministic canonical JSON for ``stage`` strictly <= ``max_bytes`` UTF-8."""
    if not isinstance(stage, str) or not stage.strip():
        raise ValueError("stage must be a non-empty string")
    if type(max_bytes) is not int or max_bytes < 64:
        raise ValueError("max_bytes must be an integer >= 64")

    pool = all_entries()
    if extra_entries:
        pool.extend(extra_entries)

    filtered = [
        entry
        for entry in pool
        if stage in entry.stages
        and (role is None or "*" in entry.roles or role in entry.roles)
    ]
    # Rank deterministically: available first, highest priority, lexical id.
    ranked = sorted(
        filtered,
        key=lambda e: (-int(e.live_available()), -e.priority, e.id),
    )

    selected: list[dict[str, Any]] = []
    truncated = 0

    def _serialize(items: list[dict[str, Any]], trunc: int) -> str:
        doc: dict[str, Any] = {
            "schema": REGISTRY_SCHEMA,
            "stage": stage,
            "role": role,
            "entries": items,
        }
        if trunc:
            doc["truncated"] = trunc
        return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    for idx, entry in enumerate(ranked):
        candidate = entry.compact_dict()
        remaining = len(ranked) - (idx + 1)
        trial = _serialize(selected + [candidate], remaining)
        if len(trial.encode("utf-8")) <= max_bytes:
            selected.append(candidate)
        else:
            truncated = len(ranked) - idx
            break

    payload = _serialize(selected, truncated)
    if len(payload.encode("utf-8")) > max_bytes:
        # Extreme budget fallback: emit header only with truncation count.
        payload = json.dumps(
            {"schema": REGISTRY_SCHEMA, "stage": stage, "entries": [], "truncated": len(ranked)},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
    assert len(payload.encode("utf-8")) <= max_bytes, f"Registry payload exceeded {max_bytes} bytes"
    return payload


def sha256_for_stage(
    stage: str,
    *,
    role: str | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> str:
    """Return SHA-256 hex digest of the deterministic payload from :func:`for_stage`."""
    payload = for_stage(stage, role=role, max_bytes=max_bytes)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def get_entry(entry_id: str) -> CatalogEntry | None:
    """Return a single registered :class:`CatalogEntry` by exact ID, or ``None``."""
    for entry in all_entries():
        if entry.id == entry_id:
            return entry
    return None


def search(
    query: str = "",
    *,
    stage: str | None = None,
    kind: str | None = None,
    only_available: bool = False,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Deterministic lexical search across all registry entries."""
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    terms = set(re.findall(r"[a-z0-9]+", str(query).casefold()))
    matches: list[tuple[int, int, int, str, dict[str, Any]]] = []
    for entry in all_entries():
        if stage is not None and stage not in entry.stages:
            continue
        if kind is not None and entry.kind != kind:
            continue
        avail = entry.live_available()
        if only_available and not avail:
            continue
        haystack = set(re.findall(r"[a-z0-9]+", f"{entry.id} {entry.kind} {entry.summary}".casefold()))
        overlap = len(terms & haystack) if terms else 1
        if terms and overlap == 0:
            continue
        matches.append((-overlap, -int(avail), -entry.priority, entry.id, {
            "id": entry.id,
            "kind": entry.kind,
            "stages": list(entry.stages),
            "available": avail,
            "priority": entry.priority,
            "summary": entry.summary,
        }))
    matches.sort(key=lambda row: row[:4])
    return [row[4] for row in matches[:limit]]


__all__ = [
    "CAPABILITIES",
    "CAP_TAGS",
    "EMPIRICAL_AXES",
    "EXPERIMENT_INPUTS",
    "KNOWLEDGE_JSON",
    "REGISTRY_SCHEMA",
    "ROUTE_ANCHORS",
    "ROWS",
    "SIGNALS",
    "WORKFLOWS",
    "CatalogEntry",
    "action_schema",
    "all_entries",
    "budget",
    "capability_catalog",
    "craft_cards",
    "for_stage",
    "get_entry",
    "match",
    "resolve_all",
    "retrieve_cards",
    "scanner",
    "search",
    "sha256_for_stage",
]
