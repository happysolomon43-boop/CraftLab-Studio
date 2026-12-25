"""Native geometry bindings and isolated evaluation of production recipes."""
import ctypes
import json
import subprocess
import sys
from pathlib import Path
from reference_engine.common import ROOT

SOURCE = ROOT / 'vendor' / 'forma'
LIBNAME = 'studio_geometry.dll' if sys.platform == 'win32' else 'libstudio_geometry.dylib' if sys.platform == 'darwin' else 'libstudio_geometry.so'
LIBRARY = SOURCE / 'target' / 'release' / LIBNAME

def build_native():
    subprocess.run(['cargo', 'build', '--release', '--locked', '--offline', '--target-dir', str(SOURCE / 'target'), '--manifest-path', str(SOURCE / 'Cargo.toml'), '-p', 'studio-geometry'], cwd=SOURCE, check=True)
    if not LIBRARY.is_file():
        raise RuntimeError('Native geometry library was not produced')
    return {'library': str(LIBRARY)}

def evaluate(recipe):
    if not LIBRARY.is_file():
        raise RuntimeError('Build native geometry with visual model-build before modeling')
    lib = ctypes.CDLL(str(LIBRARY))
    lib.studio_geometry_eval.argtypes = [ctypes.c_char_p]
    lib.studio_geometry_eval.restype = ctypes.c_void_p
    lib.studio_geometry_free.argtypes = [ctypes.c_void_p]
    lib.studio_geometry_free.restype = None
    ptr = lib.studio_geometry_eval(json.dumps(recipe, allow_nan=False).encode())
    if not ptr:
        raise RuntimeError('Native geometry returned no result')
    try:
        result = json.loads(ctypes.string_at(ptr))
    finally:
        lib.studio_geometry_free(ptr)
    if not result.get('ok'):
        raise ValueError(result.get('error', 'Geometry evaluation failed'))
    return result

def construct(recipe, timeout=120):
    if not isinstance(recipe, dict) or not isinstance(recipe.get('script'), str) or not recipe['script'].strip():
        raise ValueError('A nonempty modeling script is required')
    if len(recipe['script'].encode()) > 262144:
        raise ValueError('Recipe exceeds size limit')
    if type(timeout) not in (int, float) or not 0 < timeout <= 300:
        raise ValueError('Invalid geometry worker timeout')
    try:
        proc = subprocess.run(
            [sys.executable, '-m', 'visual_asset_engine.modeling.worker'],
            input=json.dumps(recipe, allow_nan=False), text=True, capture_output=True,
            cwd=ROOT, timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f'Geometry worker exceeded {timeout} seconds') from exc
    if proc.returncode:
        raise RuntimeError(proc.stderr.strip() or 'Geometry worker failed')
    return json.loads(proc.stdout)
