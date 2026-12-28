"""Managed Blender entry point for `stylized-build`: spec.json -> .blend."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import bpy  # noqa: E402

from blender_runtime import require_version  # noqa: E402
from reference_engine.common import read  # noqa: E402
from visual_asset_engine.modeling import stylized_mediums as mediums  # noqa: E402
from visual_asset_engine.modeling.stylized_host import validate_spec  # noqa: E402


def material(name, color):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    mat.node_tree.nodes.get('Principled BSDF').inputs['Base Color'].default_value = (*color, 1.0)
    return mat


def main(spec_path, output):
    require_version(bpy.app.version)
    spec = validate_spec(read(spec_path))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if spec['kind'] == 'voxels':
        palette = spec['palette']
        cells = {tuple(c[:3]): c[3] for c in spec['voxels']}
        built = mediums.build_voxel_chunk(cells, voxel_size_m=spec.get('voxel_size_m', 0.1),
                                          palette_size=len(palette), bpy=bpy)
        # The builder's UVs index a one-pixel-per-colour strip.
        image = bpy.data.images.new('VoxelPalette', len(palette), 1)
        image.pixels = [v for color in palette for v in (*color, 1.0)]
        image.pack()
        mat = material('VoxelPalette', (1, 1, 1))
        texture = mat.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image, texture.interpolation = image, 'Closest'
        mat.node_tree.links.new(texture.outputs['Color'],
                                mat.node_tree.nodes.get('Principled BSDF').inputs['Base Color'])
        built['object'].data.materials.append(mat)
    elif spec['kind'] == 'bricks':
        built = mediums.build_brick_assembly(spec['bricks'], bpy=bpy)
        # Meshes stay shared; the authored colour goes on each object's own slot.
        made = {}
        for obj, instance in zip(built['objects'], built['instances']):
            color = tuple(instance['color'])
            if color not in made:
                made[color] = material(f'Brick_{len(made):03d}', color)
            obj.material_slots[0].link = 'OBJECT'
            obj.material_slots[0].material = made[color]
    else:
        frames = spec.get('frames', 1)
        built = mediums.build_gpv3_layer(bpy, 'Lines', strokes=spec['strokes'], total_frames=frames,
                                         cadence=spec.get('cadence', 2))
        ink = bpy.data.materials.new('Ink')
        bpy.data.materials.create_gpencil_data(ink)
        built['data'].materials.append(ink)
        bpy.context.scene.frame_start, bpy.context.scene.frame_end = 1, frames
    bpy.ops.wm.save_as_mainfile(filepath=output, compress=False)


if __name__ == '__main__':
    main(*sys.argv[sys.argv.index('--') + 1:])
