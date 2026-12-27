"""Managed Blender entry point for rung commands: request.json -> result.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402

from blender_runtime import require_version  # noqa: E402
from reference_engine.common import read, write  # noqa: E402
from visual_asset_engine.modeling.sculpt_pipeline import rung_blender  # noqa: E402

request, result = sys.argv[sys.argv.index('--') + 1:]
job = read(request)
require_version(bpy.app.version)
operation = {'evidence': rung_blender.evidence, 'scaffold': rung_blender.scaffold,
             'sculpt': rung_blender.sculpt}[job['operation']]
write(result, operation(bpy, job) or {})
