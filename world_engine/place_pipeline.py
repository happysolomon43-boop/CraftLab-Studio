"""Path B, start to finish: one ObservationSet in, one reviewable metric place out.

The eight steps run in order and write their evidence beside the result. The
folder is replaced in one rename, so a failed run never leaves a half-written
place behind, and ``world_project.json`` (the file publication consumes) exists
only when the overlay audit passed.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np

from fabrication_engine.contracts import require
from studio_core.io import canonical_sha256, read_json_strict, write_json_atomic

from . import place_delight, place_overlay, place_scene, place_solve, place_visibility
from .architecture import compile_shell
from .kits_and_assembly import BIBLE_SCHEMA, validate_world_bible
from .world_project import SCHEMA as PROJECT_SCHEMA

REPORT_SCHEMA = 'place-report/v1'
CAMERAS_SCHEMA = 'place-cameras/v1'
TAGS_SCHEMA = 'place-vertex-tags/v1'
REPORT_NAME = 'place_report.json'
PROJECT_NAME = 'world_project.json'
MAX_KIT_MESH_BYTES = 32_000_000
BUDGETS = {'max_triangles': 2_000_000, 'max_unique_meshes': 256, 'max_tex_mb': 512}


def world_bible(job, spec):
    """The publication bible for a measured place: ids and seed follow the place id."""
    anchors = {'level_height': spec['levels'][0]['clear_height_m']}
    doors = [o['height_m'] for w in spec['walls'] for o in w.get('openings', []) if o['kind'] == 'door']
    if doors:
        anchors['door_height'] = max(doors)
    seed = int.from_bytes(hashlib.sha256(job['place_id'].encode()).digest()[:7], 'big')
    return validate_world_bible({'schema': BIBLE_SCHEMA, 'world_id': job['place_id'][:58], 'units': 'metres', 'up': 'Z',
                                 'seed': seed, 'scale_anchors_m': anchors, 'residency_budgets': dict(BUDGETS)})


def load_kit_meshes(spec, kits, root):
    """The mesh of every kit the rebuild actually placed, read from inside the project folder."""
    root = Path(root).resolve()
    meshes = {}
    for name in sorted({bay['kit_asset_id'] for bay in spec.get('kit_bays', [])}):
        path = (root / kits[name]['mesh_uri']).resolve()
        require(path.is_relative_to(root) and path.is_file(), f'Kit {name}: mesh {kits[name]["mesh_uri"]} is missing')
        mesh = read_json_strict(path, max_bytes=MAX_KIT_MESH_BYTES)
        require(isinstance(mesh, dict) and mesh.get('vertices') and mesh.get('triangles'),
                f'Kit {name}: mesh needs vertices and triangles')
        meshes[name] = mesh
    return meshes


def solve_metric(job, views, observations):
    """Steps 3, 2 and 4: solve cameras, level and scale them, then judge the evidence.

    Alignment needs a solve to work on. When there is none, or it is too thin for
    the scale marks to resolve, the unaligned cameras are dropped entirely: they
    live in an arbitrary frame and must not place anything in a metric room.
    """
    solved = place_solve.solve(job, views, observations)
    frame = {'up_method': None, 'up_tag': 'inferred', 'scale_tag': 'inferred', 'ground_observed': False,
             'metres_per_solve_unit': None, 'units': 'metres', 'up': 'Z'}
    reason = 'No multi-view solution'
    if solved.cameras and len(solved.points):
        try:
            solved, frame = place_solve.align(job, views, solved)
            return solved, frame, place_solve.coverage(solved)
        except ValueError as exc:
            if place_solve.coverage(solved)['inliers'] >= place_solve.MIN_INLIERS:
                raise                       # plenty of evidence: the job's gravity or scale is wrong
            reason = str(exc)
    empty = place_solve.Solve(solved.solver, {}, np.zeros((0, 3)), [],
                              notes=solved.notes + [f'Solve not aligned ({reason}); cameras were discarded.'],
                              rejected=solved.rejected)
    return empty, frame, place_solve.coverage(empty)


def _camera_record(solved, frame):
    rows = {str(index): {'K': camera.K.tolist(), 'R': camera.R.tolist(), 't': camera.t.tolist(),
                         'size': [int(v) for v in camera.size], 'dist': [float(v) for v in camera.dist],
                         'method': camera.method, 'calibrated': bool(camera.calibrated)}
            for index, camera in sorted(solved.cameras.items())}
    return {'schema': CAMERAS_SCHEMA, 'solver': solved.solver, 'frame': frame, 'cameras': rows,
            'points_m': np.round(solved.points, 6).tolist(),
            'observations': [{str(f): [round(float(x), 4), round(float(y), 4)] for f, (x, y) in sorted(seen.items())}
                             for seen in solved.pixels]}


def _build(job, observations, root, out, validator):
    """Run the eight steps, writing into ``out``. Returns the report without its artifact table."""
    # Reject malformed marks before the expensive steps, not after them.
    place_solve.validate_job(job)
    place_scene.annotations(job)
    place_overlay.silhouette_marks(job)

    views = place_solve.intake(job, observations, root, validator=validator)                  # 1
    solved, frame, coverage = solve_metric(job, views, observations)                          # 2-4
    inventory = place_scene.inventory(job, views, solved, frame, coverage)                    # 5
    spec, kits, _, notes = place_scene.rebuild(job, inventory, solved)                        # 6
    shell = compile_shell(spec, kits)
    meshes = load_kit_meshes(spec, kits, root)
    soup = place_visibility.scene_soup(shell, kits, meshes, inventory['props'])
    stamps = place_scene.stamp(shell, inventory, solved, views, soup)

    write_json_atomic(out / 'cameras.json', _camera_record(solved, frame))
    write_json_atomic(out / 'scene_inventory.json', inventory)
    write_json_atomic(out / 'world_shell.json', spec)
    write_json_atomic(out / 'vertex_tags.json', {'schema': TAGS_SCHEMA, 'shell_sha256': canonical_sha256(spec),
                                                 'objects': stamps})
    delight = place_delight.handoff(job, spec, shell, inventory, solved, views, soup, out)    # 7
    write_json_atomic(out / 'delight_handoff.json', delight)
    check = place_overlay.verify(job, spec, shell, inventory, stamps, solved, views, soup,    # 8
                                 out / 'overlays')
    write_json_atomic(out / 'verification.json', check)

    if check['passed']:
        project = {'schema': PROJECT_SCHEMA, 'bible': world_bible(job, spec), 'shell': 'world_shell.json'}
        if meshes:
            project['kits'] = {name: kits[name] for name in meshes}
            project['kit_meshes'] = meshes
        write_json_atomic(out / PROJECT_NAME, project)

    return {'schema': REPORT_SCHEMA, 'place_id': job['place_id'], 'passed': check['passed'],
            'mode': inventory['mode'], 'solver': solved.solver, 'frame': frame, 'coverage': coverage,
            'excluded_fraction': {str(v.frame_idx): round(v.excluded_fraction, 4) for v in views},
            'counts': {'walls': len(spec['walls']), 'openings': len(inventory['openings']),
                       'props': len(inventory['props']), 'surfaces': len(inventory['surfaces']),
                       'kit_bays': len(spec.get('kit_bays', [])),
                       'observed_vertices': check['observed_vertices'],
                       'delight_surfaces': len(delight['surfaces']), 'light_probes': len(delight['light_probes'])},
            'verification': {key: check[key] for key in ('uncalibrated_observed_verts', 'reasons',
                                                         'rms_reproj_px', 'silhouette_iou')},
            'notes': list(solved.notes) + inventory['notes'] + notes,
            'warnings': check['warnings']}


def _artifacts(folder):
    return {path.relative_to(folder).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(folder.rglob('*')) if path.is_file() and path.name != REPORT_NAME}


def _replace(staging, out):
    """Swap the finished folder into place. An earlier run is only removed once the new one is in."""
    if not out.exists():
        os.rename(staging, out)
        return
    holding = Path(tempfile.mkdtemp(prefix=f'.{out.name}-old-', dir=out.parent))
    os.rename(out, holding / out.name)
    try:
        os.rename(staging, out)
    except OSError:
        os.rename(holding / out.name, out)
        raise
    finally:
        shutil.rmtree(holding, ignore_errors=True)


def reconstruct(job, observations, root, out_dir=None, *, validator=None):
    """Path B. ``root`` holds the ObservationSet's files; returns the ``place-report/v1``.

    ``out_dir`` defaults to ``root/places/<place_id>``. An existing folder is
    replaced only if this pipeline wrote it.
    """
    place_solve.validate_job(job)
    root = Path(root).resolve()
    out = Path(out_dir).resolve() if out_dir else root / 'places' / job['place_id']
    require(not root.is_relative_to(out), 'The output folder cannot contain the project folder')
    if out.exists():
        require(out.is_dir() and (not any(out.iterdir()) or (out / REPORT_NAME).is_file()),
                f'{out.name} exists and is not an earlier place reconstruction; choose another folder')
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f'.{out.name}-', dir=out.parent))
    try:
        report = _build(job, observations, root, staging, validator)
        report['artifacts'] = _artifacts(staging)
        write_json_atomic(staging / REPORT_NAME, report)
        os.chmod(staging, 0o755)
        _replace(staging, out)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return report
