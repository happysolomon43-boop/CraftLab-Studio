"""Commands that run the garment drape and the stylized geometry builders in managed Blender."""
import math
import os
import tempfile
from pathlib import Path

from blender_runtime import run_native
from reference_engine.common import ROOT, read
from visual_asset_engine.construction.contracts import require
from visual_asset_engine.modeling.native_host import command

SCHEMA = 'studio-stylized/v1'


def _blender(script, arguments, timeout):
    base = command()
    base.insert(1, '--background')
    run_native(base + ['--python-exit-code', '1', '--python', str(ROOT / script), '--'] + arguments,
               check=True, timeout=timeout)


def drape(job, timeout=3600):
    """``pattern_drape`` job file -> its output folder and verification report."""
    job = Path(job).resolve(strict=True)
    output = (job.parent / read(job)['output']).resolve()
    require(not output.exists(), 'Drape output already exists; choose a fresh folder')
    _blender('rigging_engine/pattern_drape.py', ['--job', str(job)], timeout)
    return {'output': str(output), **read(output / 'report.json')}


def _vector(value):
    return isinstance(value, list) and len(value) == 3 and all(
        type(x) in (int, float) and math.isfinite(x) for x in value)


def validate_spec(data):
    require(isinstance(data, dict) and data.get('schema') == SCHEMA, 'Expected studio-stylized/v1')
    kind = data.get('kind')
    allowed = {'voxels': {'voxels', 'voxel_size_m', 'palette'}, 'bricks': {'bricks'},
               'lines': {'strokes', 'frames', 'cadence'}}
    require(kind in allowed and set(data) <= allowed[kind] | {'schema', 'kind'}, 'Unknown kind or field')
    if kind == 'voxels':
        cells, palette = data.get('voxels'), data.get('palette')
        require(isinstance(palette, list) and 1 <= len(palette) <= 256 and all(map(_vector, palette)),
                'palette is 1..256 RGB triples')
        require(isinstance(cells, list) and 0 < len(cells) <= 200_000 and all(
            isinstance(c, list) and len(c) == 4 and all(type(v) is int for v in c)
            and all(0 <= v < 256 for v in c[:3]) and 1 <= c[3] <= len(palette) for c in cells),
            'voxels are [x, y, z, palette index from 1] with coordinates 0..255')
        size = data.get('voxel_size_m', 0.1)
        require(type(size) in (int, float) and 0.001 <= size <= 10, 'voxel_size_m is 0.001..10')
    elif kind == 'bricks':
        bricks = data.get('bricks')
        require(isinstance(bricks, list) and 0 < len(bricks) <= 5000, 'bricks is 1..5000 entries')
        for b in bricks:
            require(isinstance(b, dict) and set(b) <= {'studs_x', 'studs_y', 'plates_z', 'grid_pos', 'color'},
                    'Unknown brick field')
            require(all(type(b.get(k, 1)) is int and 1 <= b.get(k, 1) <= 48
                        for k in ('studs_x', 'studs_y', 'plates_z')), 'Brick sizes are 1..48')
            require(_vector(b.get('grid_pos', [0, 0, 0])) and _vector(b.get('color', [0.8, 0.2, 0.2])),
                    'grid_pos and color are three numbers')
    else:
        strokes = data.get('strokes')
        require(isinstance(strokes, list) and strokes and all(
            isinstance(s, dict) and set(s) <= {'points', 'radius', 'opacity'}
            and isinstance(s.get('points'), list) and len(s['points']) >= 2 and all(map(_vector, s['points']))
            for s in strokes), 'strokes need at least two 3D points each')
        require(sum(len(s['points']) for s in strokes) <= 100_000, 'Too many stroke points')
        require(type(data.get('frames', 1)) is int and 1 <= data.get('frames', 1) <= 10_000, 'frames is 1..10000')
        require(data.get('cadence', 2) in (1, 2, 3), 'cadence is 1, 2 or 3')
    return data


def stylized(spec, output, timeout=900):
    spec = Path(spec).resolve(strict=True)
    validate_spec(read(spec))
    output = Path(output).resolve()
    require(output.suffix == '.blend' and not output.exists(), 'Choose a new .blend output')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.stylized-', dir=output.parent) as temp:
        candidate = Path(temp) / 'result.blend'
        _blender('blender/studio_stylized_worker.py', [str(spec), str(candidate)], timeout)
        os.link(candidate, output)
    return {'output': str(output), 'kind': read(spec)['kind']}
