"""Managed Blender entry point for `base-fit`: request.json -> result.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402

from blender_runtime import require_version  # noqa: E402
from reference_engine.common import read, write  # noqa: E402
from visual_asset_engine.modeling.sculpt_pipeline import base_fit_blender  # noqa: E402

request, result = sys.argv[sys.argv.index('--') + 1:]
require_version(bpy.app.version)
write(result, base_fit_blender.fit_file(bpy, read(request)))
