import sys
from pathlib import Path
import bpy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from rigging_engine.sculpt_blender import author
from reference_engine.common import write
recipe,receipt=sys.argv[sys.argv.index('--')+1:]
write(receipt,author(bpy,recipe))
