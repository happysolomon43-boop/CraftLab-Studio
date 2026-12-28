"""Optional Roblox domain adapter plugin boundary (disabled by default in pure RRS mode)."""

from .adapter import (
    ADAPTER_NAME,
    ADAPTER_ROOT,
    AVATARS_CLASSIC_DIR,
    AVATARS_DIR,
    BLENDER_DIR,
    CAST_PICTURE_SCRIPT,
    DEFAULT_STUD_TO_METRE,
    StoryAdapter,
    build_script_beats,
    cli_build_avatar,
    cli_new_character,
    ensure_registered,
    import_classic_face,
    import_rbxlx,
    import_rbxm,
    load_clip,
    load_plan,
    metres_to_studs,
    register_adapter,
    story_module,
    studs_to_metres,
)
from .plugins import register_plugins

register_plugins()

__all__ = [
    "ADAPTER_NAME",
    "ADAPTER_ROOT",
    "AVATARS_CLASSIC_DIR",
    "AVATARS_DIR",
    "BLENDER_DIR",
    "CAST_PICTURE_SCRIPT",
    "DEFAULT_STUD_TO_METRE",
    "StoryAdapter",
    "build_script_beats",
    "cli_build_avatar",
    "cli_new_character",
    "ensure_registered",
    "import_classic_face",
    "import_rbxlx",
    "import_rbxm",
    "load_clip",
    "load_plan",
    "metres_to_studs",
    "register_adapter",
    "register_plugins",
    "story_module",
    "studs_to_metres",
]
