"""Canonical description of a built creature, for geometry and rig parity."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RENDER_PATHS = [str(ROOT / p) for p in ('roblox_adapter/render', 'bounce/core', 'roblox_adapter/blender', 'roblox_adapter/stages')]

# (id, style, dog_rig, dog_face_rig)
VARIANTS = [
    ('beetle', 'beetle', False, False), ('beetle_cap', 'beetle:#ef4444', False, False),
    ('ladybug', 'ladybug', False, False), ('ladybug_sash', 'ladybug:sash', False, False),
    ('firefly', 'firefly', False, False), ('cootie', 'cootie', False, False), ('queen', 'queen', False, False),
    ('dog', 'dog', False, False), ('dog_rig', 'dog', True, False), ('dog_face', 'dog', True, True),
    ('dog_palette', 'dog:#112233:#445566:none', True, False),
    ('dog_chest', 'dog:#112233:#445566:#778899:chest', True, True),
    ('giant', 'gatekeeper', False, False), ('giant_reach', 'gatekeeper:reach', False, False),
    ('giant_wide_red', 'gatekeeper:wide:red', False, False),
]
PLACEMENT = {'loc': (3.0, -2.0, 1.0), 'yaw': 30.0, 'scale': 1.5}


def _round(values):
    return [round(float(v), 4) + 0.0 for v in values]


def snapshot(bpy, root):
    """Every mesh and joint under `root`, independent of Blender's object naming."""
    bpy.context.view_layer.update()

    def parent_name(obj):
        parent = obj.parent
        return 'root' if parent == root else parent.name.split('.')[0]

    meshes, joints = [], []
    for obj in root.children_recursive:
        if obj.type != 'MESH':
            joints.append({'name': obj.name.split('.')[0], 'parent': parent_name(obj),
                           'position': _round(obj.matrix_world.translation),
                           'rotation': _round(obj.rotation_euler),
                           'props': {k: obj[k] for k in sorted(obj.keys())}})
            continue
        points = [obj.matrix_world @ v.co for v in obj.data.vertices]
        material = obj.data.materials[0]
        nodes = material.node_tree.nodes if material.node_tree else []
        shader = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
        look = []
        if shader:
            for name in ('Base Color', 'Roughness', 'Emission Color', 'Emission Strength'):
                socket = shader.inputs.get(name)
                if socket is not None:
                    value = socket.default_value
                    look += _round(value) if hasattr(value, '__len__') else _round([value])
        meshes.append({
            'parent': parent_name(obj), 'vertices': len(points),
            'min': _round(min(p[i] for p in points) for i in range(3)),
            'max': _round(max(p[i] for p in points) for i in range(3)),
            'centre': _round(sum(p[i] for p in points) / len(points) for i in range(3)),
            'material': material.name.split('.')[0], 'look': look,
            'smooth': all(p.use_smooth for p in obj.data.polygons),
            'bevel': _round([m.width for m in obj.modifiers if m.type == 'BEVEL']),
        })
    return {'meshes': sorted(meshes, key=lambda m: (m['min'], m['max'], m['material'], m['parent'])),
            'joints': sorted(joints, key=lambda j: j['name'])}


def build_all(bpy, build):
    """Snapshot every variant with a builder shaped like build(style, loc, yaw, scale, dog_rig=, dog_face_rig=)."""
    for path in [str(ROOT), *RENDER_PATHS]:
        if path not in sys.path:
            sys.path.insert(0, path)
    out = {}
    for name, style, rig, face in VARIANTS:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for module in ('proplib', 'sets'):  # material caches hold datablocks from the previous file
            cache = getattr(sys.modules.get(module), '_MATS', None)
            if cache is not None:
                cache.clear()
        root = build(style, PLACEMENT['loc'], PLACEMENT['yaw'], PLACEMENT['scale'], dog_rig=rig, dog_face_rig=face)
        out[name] = snapshot(bpy, root)
    return out
