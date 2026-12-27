"""Host side of the rung commands: verify inputs, run managed Blender, publish atomically.

Gate evidence is always produced here from the .blend itself, never accepted as a file.
"""
import os
import shutil
import tempfile
from pathlib import Path

from blender_runtime import run_native
from reference_engine.common import ROOT, digest, read, write
from visual_asset_engine.construction.contracts import ident, require
from visual_asset_engine.modeling.native_host import command

from . import rungs

STROKES_SCHEMA = 'studio-sculpt-strokes/v1'
POSES_SCHEMA = 'studio-rung-poses/v1'
_EVIDENCE_FILES = {'geometry_report': 'geometry_report.json', 'clay_sheet': 'clay_sheet.png',
                   'uv_audit': 'uv_audit.json', 'topology_audit': 'topology_audit.json',
                   'fit_report': 'fit_report.json', 'bake_report': 'bake_report.json',
                   'bible_sheet': 'identity_bible.png', 'pose_clearance': 'pose_clearance.json'}


def _blend(path):
    path = Path(path).resolve(strict=True)
    require(path.suffix == '.blend' and path.is_file(), 'Expected a .blend file')
    return path


def _run(stage, job, timeout):
    request, result = stage / 'request.json', stage / 'result.json'
    write(request, job)
    arguments = command()
    arguments.insert(1, '--background')
    run_native(arguments + ['--python-exit-code', '1', '--python', str(ROOT / 'blender/studio_asset_rung_worker.py'),
                            '--', str(request), str(result)], check=True, timeout=timeout)
    return read(result)


def _new_blend(source, output, job, timeout=600):
    """Run an operation that derives one new .blend; the source is never modified."""
    source = _blend(source)
    destination = Path(output).resolve()
    require(destination.suffix == '.blend' and not destination.exists(), 'Choose a new .blend output')
    destination.parent.mkdir(parents=True, exist_ok=True)
    before = digest(source)
    with tempfile.TemporaryDirectory(prefix='.rung-', dir=destination.parent) as temp:
        stage = Path(temp)
        candidate = stage / 'candidate.blend'
        report = _run(stage, {**job, 'blend': str(source), 'output': str(candidate)}, timeout)
        require(digest(source) == before, 'Source .blend changed during the operation')
        result = {**report, 'source_sha256': before, 'output_sha256': digest(candidate), 'output': str(destination)}
        os.link(candidate, destination)
    return result


def scaffold(blend, asset_id, output):
    ident(asset_id)
    return _new_blend(blend, output, {'operation': 'scaffold', 'asset_id': asset_id})


def sculpt_brush(blend, strokes_path, output):
    recipe = read(Path(strokes_path).resolve(strict=True))
    require(isinstance(recipe, dict) and set(recipe) == {'schema', 'strokes'} and recipe['schema'] == STROKES_SCHEMA,
            'Expected a studio-sculpt-strokes/v1 recipe')
    strokes = recipe['strokes']
    require(isinstance(strokes, list) and 1 <= len(strokes) <= 256, 'Give 1..256 strokes')
    for stroke in strokes:
        require(isinstance(stroke, dict) and {'object', 'kind', 'center', 'radius'} <= set(stroke)
                <= {'object', 'kind', 'center', 'radius', 'strength', 'delta', 'iterations'}, 'Invalid stroke fields')
        require(stroke['kind'] in ('grab', 'inflate', 'crease', 'smooth'), 'Stroke kind is grab, inflate, crease or smooth')
    return _new_blend(blend, output, {'operation': 'sculpt', 'strokes': strokes})


def _subject_parts(path, asset_id):
    from director_engine.creative.subject_graph import validate_subject_graph
    graph = validate_subject_graph(read(path))
    require(graph.subject_id == asset_id, 'SubjectGraph describes a different subject')
    parts = {node['part_id']: node['geometry_role'] for node in graph.to_dict()['nodes']}
    require(parts, 'The SubjectGraph skeleton names no parts')
    return parts


def _bake_sources(pairs):
    sources = {}
    for pair in pairs:
        low, separator, high = str(pair).partition('=')
        require(low and separator and high and low not in sources, 'Give each bake source once as LOW=HIGH')
        sources[low] = high
    return sources


def _poses(path):
    data = read(Path(path).resolve(strict=True))
    require(isinstance(data, dict) and data.get('schema') == POSES_SCHEMA and isinstance(data.get('poses'), list)
            and 1 <= len(data['poses']) <= 64, 'Expected studio-rung-poses/v1 with 1..64 poses')
    for pose in data['poses']:
        require(isinstance(pose, dict) and set(pose) == {'name', 'bones'} and isinstance(pose['bones'], dict)
                and pose['bones'], 'Each pose needs a name and bone rotations in degrees')
        require(all(isinstance(v, list) and len(v) == 3 and all(type(a) in (int, float) and abs(a) <= 360 for a in v)
                    for v in pose['bones'].values()), 'Bone rotations are [x, y, z] degrees')
    return data['poses']


def submit(directory, asset_id, rung, *, subject_graph, brief=None, blend=None, poses=None, detail=(),
           bake_from=(), resolution=768, samples=32, audit_resolution=1024, bake_resolution=1024, timeout=3600):
    """Produce the evidence for `rung` and record the attempt in `rung_manifest.json`."""
    ident(asset_id)
    require(rung in rungs.RUNGS, 'Rung must be S0..S5')
    require(type(resolution) is int and 128 <= resolution <= 2048, 'Resolution is 128..2048')
    require(type(samples) is int and 1 <= samples <= 256, 'Samples are 1..256')
    require(type(bake_resolution) is int and 128 <= bake_resolution <= 8192, 'Bake resolution is 128..8192')
    sources = _bake_sources(bake_from)
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    graph = Path(subject_graph).resolve(strict=True)
    parts = _subject_parts(graph, asset_id)
    needed = rungs.GATES[rung]
    manifest = rungs.load_manifest(directory, asset_id)
    current = manifest['current_rung']
    # Refuse an out-of-order rung before spending minutes rendering.
    require(rungs.RUNGS.index(rung) <= (-1 if current is None else rungs.RUNGS.index(current)) + 1,
            f'{rung} cannot follow {current or "an empty manifest"}')
    require(('pose_clearance' in needed) == (poses is not None), 'S5 (and only S5) needs --poses')
    require('blend' not in needed or blend is not None, f'{rung} needs --blend')
    require((rung == 'S0') == (brief is not None), 'S0 (and only S0) needs --brief')
    if rung == 'S0':
        brief_path = Path(brief).resolve(strict=True)
    else:
        brief_path = rungs.accepted_brief(directory, manifest)
    brief_data = rungs.validate_brief(read(brief_path))
    number = len(manifest['history']) + 1
    final = directory / 'evidence' / f'{number:03d}_{rung}'
    require(not final.exists(), f'Evidence folder already exists: {final.name}')
    final.parent.mkdir(exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.rung-', dir=final.parent))
    try:
        shutil.copyfile(brief_path, stage / 'brief.json')
        shutil.copyfile(graph, stage / 'subject_graph.json')
        files = {'brief': 'brief.json', 'subject_graph': 'subject_graph.json'}
        if 'blend' in needed:
            source = _blend(blend)
            shutil.copyfile(source, stage / 'model.blend')
            sha = digest(stage / 'model.blend')
            _run(stage, {'operation': 'evidence', 'asset_id': asset_id, 'rung': rung, 'blend': str(stage / 'model.blend'),
                         'blend_sha256': sha, 'out': str(stage), 'parts': parts, 'height_m': brief_data['height_m'],
                         'detail': list(detail), 'poses': _poses(poses) if poses else [], 'bake_from': sources,
                         'resolution': resolution, 'samples': samples, 'audit_resolution': audit_resolution,
                         'bake_resolution': bake_resolution}, timeout)
            require(digest(stage / 'model.blend') == sha, 'Evidence run changed the .blend')
            (stage / 'request.json').unlink()
            (stage / 'result.json').unlink()
            if 'bible_sheet' in needed:
                from visual_asset_engine.construction.identity_bible import build_identity_bible_sheet
                build_identity_bible_sheet(stage, stage / 'identity_bible.png')
            files['blend'] = 'model.blend'
            files.update({key: _EVIDENCE_FILES[key] for key in needed if key in _EVIDENCE_FILES})
        os.rename(stage, final)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    entry = rungs.submit_rung(directory, asset_id, rung, {key: final / name for key, name in files.items()})
    return {**entry, 'asset_id': asset_id, 'evidence': str(final),
            'current_rung': rungs.load_manifest(directory, asset_id)['current_rung']}
