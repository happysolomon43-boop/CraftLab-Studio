"""Shared scenes, caches and renders for the live ``vfx_engine`` tests. Needs ``bpy`` where noted."""
import tempfile
from pathlib import Path

import numpy as np

from production_engine.time_contracts import FrameClock
from vfx_engine import caches as C
from vfx_engine import recipe as R


def graph(layers, *, start=1, end=7, fps=24, seed=11, anchors=None, light_role=None, style='cinematic_pbr',
          phases=None, style_profile=None, brief_id='fx_test', forces=None):
    brief = {'schema': 'vfx-brief/v1', 'id': brief_id, 'driver': 'a measured physical test case',
             'style_profile': style, 'scale_m': 1.0, 'seed': seed,
             'time_span': {'start_frame': start, 'end_frame': end, 'fps_num': fps, 'fps_den': 1},
             'layers': layers}
    if anchors:
        brief['anchors'] = anchors
    if light_role:
        brief['light_role'] = light_role
    if phases:
        brief['phases'] = phases
    if forces:
        brief['forces'] = forces
    return R.compile_recipe(brief, FrameClock(fps, 0, 240), style_profile)


def empty_scene(bpy, *, fps=24, end=12):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = fps, 1.0
    scene.frame_start, scene.frame_end = 0, end
    return scene


def box(bpy, name, size, location=(0, 0, 0)):
    """A closed cuboid with outward normals."""
    import bmesh

    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def vdb_cache(out_dir, graph_, node_id, field, bounds, resolution):
    """Write one density grid per frame with OpenVDB and pin it like a solver bake."""
    vdb = C._openvdb()
    node = graph_.node(node_id)
    low, high = np.array(bounds[0], float), np.array(bounds[1], float)
    voxel = float((high[0] - low[0]) / resolution[0])
    frames, digests = {}, {}
    with tempfile.TemporaryDirectory() as raw:
        for number in range(node['start_frame'], node['end_frame']):
            grid = vdb.FloatGrid()
            grid.name = 'density'
            grid.copyFromArray(np.asarray(field(number), np.float32))
            grid.transform = vdb.createLinearTransform(voxel)
            path = Path(raw) / f'raw_{number:04d}.vdb'
            vdb.write(str(path), grids=[grid])
            frames[number], digests[number] = path, C.vdb_digest(path)
        colliders = {row['object_id']: row['hash'] for row in graph_['anchors']['colliders']}
        return C.pin_frames(frames, out_dir, graph=graph_, node_id=node_id, solver_kind='mantaflow',
                            blender_version='5.3.1', substeps=2, resolution=list(resolution),
                            collider_snapshot=colliders, data_digests=digests, domain_bounds_m=bounds)


def camera(bpy, *, location=(0, -6, 0), rotation=(np.pi / 2, 0, 0), ortho=2.2, size=48, samples=8):
    scene = bpy.context.scene
    data = bpy.data.cameras.new('cam')
    data.type, data.ortho_scale = 'ORTHO', ortho
    cam = bpy.data.objects.new('cam', data)
    cam.location, cam.rotation_euler = location, rotation
    scene.collection.objects.link(cam)
    scene.camera = cam
    render = scene.render
    render.engine = 'CYCLES'
    scene.cycles.samples, scene.cycles.use_denoising, scene.cycles.seed = samples, False, 3
    scene.cycles.use_adaptive_sampling = False
    render.resolution_x = render.resolution_y = size
    render.resolution_percentage = 100
    return cam


def render(bpy, frame):
    """Scene-linear ``(height, width, 4)`` pixels, top row first."""
    scene = bpy.context.scene
    scene.frame_set(frame)
    settings = scene.render.image_settings
    settings.file_format, settings.color_depth = 'OPEN_EXR', '32'
    with tempfile.TemporaryDirectory() as folder:
        scene.render.filepath = str(Path(folder) / 'frame.exr')
        bpy.ops.render.render(write_still=True)
        image = bpy.data.images.load(scene.render.filepath, check_existing=False)
        width, height = image.size
        pixels = np.empty(width * height * 4, np.float32)
        image.pixels.foreach_get(pixels)
        bpy.data.images.remove(image)
    return pixels.reshape(height, width, 4)[::-1].copy()
