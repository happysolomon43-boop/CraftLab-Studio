"""Managed Blender entry point: request.json -> candidate.blend + receipt.json."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402

from blender_runtime import require_version  # noqa: E402
from reference_engine.common import read, write  # noqa: E402
from visual_asset_engine.modeling.donor_repair_blender import repair  # noqa: E402

request, receipt = sys.argv[sys.argv.index('--') + 1:]
job = read(request)
require_version(bpy.app.version)
write(receipt, repair(bpy, job['donor'], job['recipe'], job['output']))
