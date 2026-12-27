"""S0-S5 asset rungs: canonical collections, gated manifest and sculpt brushes.

The manifest and the brushes are pure Python/NumPy. Only `ensure_collections`
and `apply_brush` touch Blender, through the objects the caller passes in.
"""
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from visual_asset_engine.construction.contracts import ident, require
from visual_asset_engine.construction.declarative import RUNGS

SCHEMA = 'studio-asset-rung/v1'
MANIFEST = 'rung_manifest.json'
COLLECTIONS = ('REF', 'BODY', 'WARDROBE', 'HAIR', 'RIG', 'EXPORT')
# Evidence each rung must present before it counts as reached.
_S0 = ('brief', 'subject_graph')
_S1 = _S0 + ('blend', 'geometry_report', 'clay_sheet')
_S3 = _S1 + ('uv_audit', 'topology_audit')
_S4 = _S3 + ('fit_report', 'bake_report', 'bible_sheet')
GATES = {'S0': _S0, 'S1': _S1, 'S2': _S1, 'S3': _S3, 'S4': _S4, 'S5': _S4 + ('pose_clearance',)}
# Reports that carry their own `passed` verdict.
VERDICTS = ('uv_audit', 'topology_audit', 'fit_report', 'bake_report', 'pose_clearance')
BRIEF_SCHEMA = 'studio-asset-brief/v1'


def validate_brief(data):
    """The S0 contract: what is being made, and how tall it is in metres."""
    require(isinstance(data, dict) and set(data) == {'schema', 'description', 'height_m'}
            and data['schema'] == BRIEF_SCHEMA, 'Expected studio-asset-brief/v1 with description and height_m')
    text, height = data['description'], data['height_m']
    require(isinstance(text, str) and 12 <= len(text.strip()) <= 4000, 'Brief description needs 12..4000 characters')
    require(type(height) in (int, float) and 0.001 <= height <= 100, 'Brief height_m is 0.001..100 metres')
    return data


def accepted_brief(directory, manifest):
    """The brief file recorded by the latest passing S0, verified against its hash."""
    for number, entry in reversed(list(enumerate(manifest['history'], 1))):
        if entry['rung'] == 'S0' and entry['passed']:
            path = Path(directory) / 'evidence' / f'{number:03d}_S0' / 'brief.json'
            require(_sha(path) == entry['brief_sha256'], 'The accepted brief changed; resubmit S0')
            return path
    require(False, 'No accepted S0 brief; submit S0 first')


def master_name(subject_id):
    ident(subject_id)
    return 'MASTER_' + subject_id


def ensure_collections(bpy, subject_id):
    """`MASTER_<id>` under the scene with the canonical children; idempotent."""
    name = master_name(subject_id)
    scene = bpy.context.scene.collection
    master = bpy.data.collections.get(name) or bpy.data.collections.new(name)
    if master.name not in scene.children:
        scene.children.link(master)
    out = {'MASTER': master}
    for role in COLLECTIONS:
        # Collection names are file-global, so each subject owns suffixed ones.
        child_name = f'{role}_{subject_id}'
        child = bpy.data.collections.get(child_name) or bpy.data.collections.new(child_name)
        if child.name not in master.children:
            master.children.link(child)
        out[role] = child
    return out


def _sha(path):
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), 'Missing rung evidence: ' + path.name)
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _passes(rung, evidence):
    """Reports carry their own verdict; a failing one cannot advance a rung."""
    if 'geometry_report' in evidence:
        report = json.loads(Path(evidence['geometry_report']).read_text(encoding='utf-8'))
        errors = report.get('summary', {}).get('errors')
        if type(errors) is not int or errors:
            return False
    for key in VERDICTS:
        if key in evidence and json.loads(Path(evidence[key]).read_text(encoding='utf-8')).get('passed') is not True:
            return False
    return True


def load_manifest(directory, asset_id):
    path = Path(directory) / MANIFEST
    if not path.exists():
        return {'schema': SCHEMA, 'asset_id': ident(asset_id) or asset_id, 'current_rung': None, 'history': []}
    data = json.loads(path.read_text(encoding='utf-8'))
    require(data.get('schema') == SCHEMA and data.get('asset_id') == asset_id, 'Rung manifest belongs elsewhere')
    return data


def submit_rung(directory, asset_id, rung, evidence):
    """Record one attempt. Rungs advance one at a time and only on passing evidence.

    Redoing an earlier rung drops the current rung back to it, because everything
    built on the previous version of that stage is now unproven.
    """
    require(rung in RUNGS, 'Rung must be S0..S5')
    manifest = load_manifest(directory, asset_id)
    current = manifest['current_rung']
    reached = -1 if current is None else RUNGS.index(current)
    require(RUNGS.index(rung) <= reached + 1, f'{rung} requires {RUNGS[max(reached + 1, 0)]} first')
    missing = [key for key in GATES[rung] if key not in evidence]
    require(not missing, f'{rung} evidence missing: ' + ', '.join(missing))
    entry = {'rung': rung}
    entry.update({key + '_sha256': _sha(evidence[key]) for key in GATES[rung]})
    entry['passed'] = _passes(rung, {key: evidence[key] for key in GATES[rung]})
    manifest['history'].append(entry)
    if entry['passed']:
        manifest['current_rung'] = rung
    elif RUNGS.index(rung) <= reached:
        manifest['current_rung'] = RUNGS[RUNGS.index(rung) - 1] if rung != 'S0' else None
    path = Path(directory) / MANIFEST
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding='utf-8')
    os.replace(temporary, path)
    return entry


def falloff(points, center, radius):
    """Smooth 1 -> 0 weight inside the brush sphere."""
    require(radius > 0, 'Brush radius must be positive')
    t = np.clip(1.0 - np.linalg.norm(points - np.asarray(center, float), axis=1) / radius, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def vertex_normals(points, triangles):
    faces = np.asarray(triangles, int)
    a, b, c = points[faces[:, 0]], points[faces[:, 1]], points[faces[:, 2]]
    face = np.cross(b - a, c - a)          # length carries the area weight
    normals = np.zeros_like(points)
    for corner in range(3):
        np.add.at(normals, faces[:, corner], face)
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return np.divide(normals, length, out=np.zeros_like(normals), where=length > 0)


def brush(points, triangles, kind, center, radius, *, strength=1.0, delta=None, iterations=1):
    """Return new positions for `grab`, `inflate`, `crease` or `smooth`.

    grab     move by `delta`
    inflate  move along each vertex normal by `strength` metres
    crease   sink by `strength` along normals and pinch towards the brush centre
    smooth   relax towards neighbour averages; `strength` in 0..1
    Vertices outside the radius are returned bit-exact.
    """
    points = np.asarray(points, float)
    require(points.ndim == 2 and points.shape[1] == 3 and np.isfinite(points).all(), 'Invalid brush points')
    weight = falloff(points, center, radius)[:, None]
    inside = weight[:, 0] > 0
    out = points.copy()
    if kind == 'grab':
        require(delta is not None and len(delta) == 3, 'grab needs a delta vector')
        out[inside] += (weight * np.asarray(delta, float) * strength)[inside]
    elif kind == 'inflate':
        out[inside] += (weight * vertex_normals(points, triangles) * strength)[inside]
    elif kind == 'crease':
        normals = vertex_normals(points, triangles)
        offset = np.asarray(center, float) - points
        # Pinch within the surface; the normal part is handled by the sink.
        offset -= normals * (offset * normals).sum(1, keepdims=True)
        out[inside] += (weight * (offset * 0.25 - normals * strength))[inside]
    elif kind == 'smooth':
        require(0 <= strength <= 1 and type(iterations) is int and 1 <= iterations <= 64, 'Invalid smoothing')
        faces = np.asarray(triangles, int)
        edges = np.unique(np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1), axis=0)
        pairs = np.vstack([edges, edges[:, ::-1]])
        degree = np.bincount(pairs[:, 0], minlength=len(points))[:, None]
        for _ in range(iterations):
            total = np.zeros_like(out)
            np.add.at(total, pairs[:, 0], out[pairs[:, 1]])
            average = np.divide(total, degree, out=out.copy(), where=degree > 0)
            out[inside] += (weight * strength * (average - out))[inside]
    else:
        raise ValueError('Unknown sculpt brush: ' + str(kind))
    return out


def apply_brush(obj, kind, center, radius, **options):
    """Apply a brush to a mesh object; centre, radius and delta are in local units."""
    require(obj.type == 'MESH' and not obj.data.shape_keys, 'Brushes need a mesh without shape keys')
    mesh = obj.data
    mesh.calc_loop_triangles()
    points = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get('co', points)
    triangles = [list(t.vertices) for t in mesh.loop_triangles]
    moved = brush(points.reshape(-1, 3).astype(float), triangles, kind, center, radius, **options)
    mesh.vertices.foreach_set('co', moved.astype(np.float32).ravel())
    mesh.update()
    return int((np.abs(moved - points.reshape(-1, 3)).max(1) > 1e-7).sum())
