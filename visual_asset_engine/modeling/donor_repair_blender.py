"""Run a reviewed repair recipe on an immutable donor mesh (P05.4).

The donor file is never written. The result is a new self-contained .blend
candidate whose untouched exterior is checked after saving and reopening.
"""
import math
from pathlib import Path

import numpy as np

from studio_core.types import token
from visual_asset_engine.construction.contracts import require
from visual_asset_engine.modeling import donor_repair as D

SCHEMA = 'studio-donor-repair/v1'
RESULT_SCHEMA = 'studio-donor-repair-result/v1'
MAX_VERTICES = 500_000
MAX_OPERATIONS = 32
# Blender's deforming custom-normal encoding is 16-bit fan space.
FAN_NORMAL_TOLERANCE = 2e-3


def _number(value, low, high, label):
    require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
            f'{label} must be a number in {low}..{high}')
    return float(value)


def _point(value, label):
    require(isinstance(value, list) and len(value) == 3, label + ' must be [x, y, z]')
    return [_number(v, -1e6, 1e6, label) for v in value]


def _selector(row, label):
    """A vertex is picked by index or by the nearest point in object space."""
    require(isinstance(row, dict) and ('vertex' in row) != ('point' in row),
            label + ' needs exactly one of vertex or point')
    if 'vertex' in row:
        require(type(row['vertex']) is int and row['vertex'] >= 0, label + ' vertex must be a non-negative integer')
    else:
        _point(row['point'], label + ' point')


def validate_recipe(recipe):
    require(isinstance(recipe, dict) and set(recipe) == {'schema', 'donor_sha256', 'object', 'operations'},
            'Repair recipe needs exactly schema, donor_sha256, object and operations')
    require(recipe['schema'] == SCHEMA, 'Unknown repair recipe schema')
    sha = recipe['donor_sha256']
    require(isinstance(sha, str) and len(sha) == 64 and set(sha) <= set('0123456789abcdef'), 'donor_sha256 is invalid')
    require(isinstance(recipe['object'], str) and recipe['object'], 'Name the donor object to repair')
    operations = recipe['operations']
    require(isinstance(operations, list) and 1 <= len(operations) <= MAX_OPERATIONS,
            f'Give 1..{MAX_OPERATIONS} operations')
    for number, op in enumerate(operations):
        label = f'operation {number}'
        require(isinstance(op, dict) and op.get('op') in ('taubin', 'arap'), label + ': op must be taubin or arap')
        picks = 'seeds' if op['op'] == 'taubin' else 'handles'
        allowed = {'op', picks, 'core_radius', 'feather_width', 'iterations'}
        require(set(op) <= allowed and {picks, 'core_radius', 'feather_width'} <= set(op),
                f'{label}: expected {sorted(allowed)}')
        _number(op['core_radius'], 0, 1e5, label + ' core_radius')
        _number(op['feather_width'], 1e-9, 1e5, label + ' feather_width')
        limit = 100 if op['op'] == 'taubin' else 50
        require(type(op.get('iterations', 1)) is int and 1 <= op.get('iterations', 1) <= limit,
                f'{label}: iterations must be 1..{limit}')
        require(isinstance(op[picks], list) and 1 <= len(op[picks]) <= 4096, f'{label}: give 1..4096 {picks}')
        for row in op[picks]:
            _selector(row, label)
            keys = {'vertex', 'point'} | ({'target'} if picks == 'handles' else set())
            require(set(row) <= keys, label + ': unknown selector field')
            if picks == 'handles':
                _point(row.get('target'), label + ' target')
    return recipe


def _array(collection, attribute, width, dtype=np.float32):
    out = np.empty(len(collection) * width, dtype)
    collection.foreach_get(attribute, out)
    return out.reshape(-1, width) if width > 1 else out


def _open(bpy, donor):
    donor = Path(donor)
    if donor.suffix == '.blend':
        require('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(donor), load_ui=False, use_scripts=False),
                'Donor could not be opened')
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        require('FINISHED' in bpy.ops.import_scene.gltf(filepath=str(donor)), 'Donor could not be imported')
    require(not bpy.data.libraries, 'Donor links external libraries')
    loose = [i.name for i in bpy.data.images if i.source in ('FILE', 'TILED') and i.packed_file is None and i.filepath]
    require(not loose, 'Donor textures must be packed into the file: ' + ', '.join(loose[:5]))


def _seam_vertices(mesh, faces, topology):
    """Vertices at a welded position that carries more than one UV in any layer."""
    seams = set()
    corners = np.array([v for face in faces for v in face])
    for layer in mesh.uv_layers:
        uvs = _array(layer.uv, 'vector', 2)
        seen = {}
        for vertex, uv in zip(corners, np.round(uvs.astype(float), 5)):
            node = int(topology.weld_of[vertex])
            first = seen.setdefault(node, (uv[0], uv[1]))
            if first != (uv[0], uv[1]):
                seams.add(node)
    return np.flatnonzero(np.isin(topology.weld_of, sorted(seams))).tolist() if seams else []


def _resolve(row, coords, reach, label):
    if 'vertex' in row:
        require(row['vertex'] < len(coords), label + ': vertex is outside the mesh')
        return row['vertex']
    distance = np.linalg.norm(coords - np.asarray(row['point'], float), axis=1)
    index = int(np.argmin(distance))
    require(distance[index] <= reach, f'{label}: no vertex within {reach:.4g} of {row["point"]}')
    return index


def _deformable(obj):
    mesh = obj.data
    return bool(obj.vertex_groups or mesh.shape_keys or
                any(m.type in ('ARMATURE', 'LATTICE', 'SURFACE_DEFORM', 'MESH_DEFORM', 'SIMPLE_DEFORM',
                               'CURVE', 'CAST', 'WARP') for m in obj.modifiers))


def _write_normals(mesh, normals, deformable):
    """Exact float normals when nothing deforms the mesh; fan space otherwise.

    Blender's float ("free") custom normals do not follow an armature.
    """
    old = mesh.attributes.get('custom_normal')
    if old is not None:
        mesh.attributes.remove(old)
    if deformable:
        mesh.normals_split_custom_set([tuple(n) for n in normals.tolist()])
        storage = 'fan_space'
    else:
        layer = mesh.attributes.new('custom_normal', 'FLOAT_VECTOR', 'CORNER')
        layer.data.foreach_set('vector', normals.astype(np.float32).ravel())
        storage = 'free_float'
    mesh.update()
    return storage


def repair(bpy, donor, recipe, output):
    """Apply `recipe` to `donor`, save `output`, reopen it and verify. Returns metrics."""
    validate_recipe(recipe)
    output = Path(output)
    require(output.suffix == '.blend' and not output.exists(), 'Choose a new .blend output')
    _open(bpy, donor)
    obj = bpy.data.objects.get(recipe['object'])
    require(obj is not None and obj.type == 'MESH' and obj.data.library is None,
            'Recipe object must be a local mesh in the donor')
    mesh = obj.data
    require(mesh.users == 1, 'Donor mesh is shared between objects')
    require(not mesh.shape_keys, 'Repairing a mesh with shape keys would desynchronise them')
    require(0 < len(mesh.vertices) <= MAX_VERTICES and len(mesh.polygons), 'Donor mesh outside repair budget')

    original = _array(mesh.vertices, 'co', 3)
    faces = [list(p.vertices) for p in mesh.polygons]
    normals = _array(mesh.corner_normals, 'vector', 3)
    uvs = {layer.name: _array(layer.uv, 'vector', 2) for layer in mesh.uv_layers}
    weights = [[(g.group, g.weight) for g in v.groups] for v in mesh.vertices]
    coords = original.astype(np.float64)
    topology = D.IndexedTopologyMap.build(coords, faces)
    seams = _seam_vertices(mesh, faces, topology)
    diagonal = float(np.linalg.norm(coords.max(0) - coords.min(0)))

    current = coords.copy()
    edited = np.zeros(len(coords), bool)
    for number, op in enumerate(recipe['operations']):
        label = f'operation {number}'
        reach = max(op['core_radius'], 1e-4 * diagonal)
        picks = op['seeds' if op['op'] == 'taubin' else 'handles']
        indices = [_resolve(row, current, reach, label) for row in picks]
        step_topology = D.IndexedTopologyMap.build(current, faces)
        alpha = D.zone_weights(step_topology, indices, op['core_radius'], op['feather_width'])
        edited |= alpha[step_topology.weld_of] > 0
        if op['op'] == 'taubin':
            current, _ = D.taubin_smooth(current, faces, indices, op['core_radius'], op['feather_width'],
                                         iterations=op.get('iterations', 10), pinned=seams)
        else:
            handles = {index: row['target'] for index, row in zip(indices, picks)}
            current = D.arap_deform(current, faces, handles, op['core_radius'], op['feather_width'],
                                    iterations=op.get('iterations', 3))
            edited[indices] = True

    moved = np.abs(current - coords).max(axis=1) > 0
    require(moved.any(), 'The recipe moved nothing; check the zone radius and targets')
    result = original.copy()
    result[moved] = current[moved].astype(np.float32)
    moved = (result != original).any(axis=1)
    # Welded copies of an edited vertex count as edited.
    edited_nodes = np.zeros(len(topology.positions), bool)
    np.logical_or.at(edited_nodes, topology.weld_of, edited | moved)
    locked = ~edited_nodes[topology.weld_of]

    deformable = _deformable(obj)
    rotated = D.rotate_normals(coords, result.astype(np.float64), faces, normals, locked=locked)
    rotated = rotated.astype(np.float32)
    corner_locked = locked[np.array([v for face in faces for v in face])]
    rotated[corner_locked] = normals[corner_locked]
    mesh.vertices.foreach_set('co', result.ravel())
    mesh.update()
    storage = _write_normals(mesh, rotated, deformable)

    bpy.ops.file.pack_all()
    require('FINISHED' in bpy.ops.wm.save_as_mainfile(filepath=str(output), compress=False), 'Save failed')
    require('FINISHED' in bpy.ops.wm.open_mainfile(filepath=str(output), load_ui=False, use_scripts=False),
            'Saved candidate could not be reopened')
    mesh = bpy.data.objects[recipe['object']].data

    saved = _array(mesh.vertices, 'co', 3)
    require(saved.shape == result.shape and np.array_equal(saved, result), 'Saved coordinates differ')
    locked_delta = float(np.abs(saved[locked] - original[locked]).max()) if locked.any() else 0.0
    require(locked_delta == 0.0, 'Locked exterior moved')
    for name, before in uvs.items():
        require(np.array_equal(_array(mesh.uv_layers[name].uv, 'vector', 2), before), 'UVs changed: ' + name)
    require([[(g.group, g.weight) for g in v.groups] for v in mesh.vertices] == weights, 'Vertex weights changed')
    saved_normals = _array(mesh.corner_normals, 'vector', 3)
    error = np.abs(saved_normals - normals)[corner_locked]
    locked_error = float(error.max()) if error.size else 0.0
    limit = FAN_NORMAL_TOLERANCE if storage == 'fan_space' else 0.0
    require(locked_error <= limit, f'Locked exterior normals changed by {locked_error:.2e}')
    return {
        'recipe_sha256': token(recipe), 'object': recipe['object'], 'vertex_count': len(saved),
        'moved_vertices': int(moved.sum()), 'locked_vertices': int(locked.sum()),
        'pinned_seam_vertices': len(seams),
        'max_displacement': float(np.linalg.norm(saved.astype(float) - coords, axis=1).max()),
        'max_locked_coordinate_delta': locked_delta, 'max_locked_normal_error': locked_error,
        'normal_storage': storage,
    }
