"""Background entry point invoked only on the user's Blender host."""
import json,sys
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from visual_asset_engine.modeling.native_blender import worker
from reference_engine.common import write
recipe,receipt=sys.argv[sys.argv.index('--')+1:]
write(receipt,worker(bpy,recipe))
