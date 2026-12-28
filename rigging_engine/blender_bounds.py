"""Measure the evaluated registered character using the same installer as native rendering."""
import argparse
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bpy

from reference_engine.common import write
from rigging_engine.anchors import mapping, matrix16
from rigging_engine.bounds import validate
from rigging_engine.native_armature import get, install
from studio_core.types import parse_fps


def arguments(argv):
    p = argparse.ArgumentParser(prog='blender_bounds')
    p.add_argument('asset')
    p.add_argument('head_bone', help="head bone, or '-' for headless rigs")
    p.add_argument('fps')
    p.add_argument('output')
    p.add_argument('anchors', nargs='*')
    p.add_argument('--primary-root')
    p.add_argument('--extremity', action='append', default=[])
    a = p.parse_intermixed_args(argv)
    a.head_bone = None if a.head_bone == '-' else a.head_bone
    if not (a.head_bone or a.primary_root):
        p.error('give a head bone or --primary-root')
    return a


def measured_anchor(evaluated, spec):
    bone = evaluated.pose.bones[spec['bone']]
    if 'point' in spec:
        return list(evaluated.matrix_world @ getattr(bone, spec['point']))
    m = spec['matrix_4x4']
    local = bone.matrix.__class__([m[i:i + 4] for i in (0, 4, 8, 12)])
    position, rotation, _ = (evaluated.matrix_world @ bone.matrix @ local).decompose()
    return matrix16(list(rotation), list(position))


def main():
    a = arguments(sys.argv[sys.argv.index('--') + 1:])
    rate = parse_fps(a.fps)
    fps = rate.as_fraction()
    out = Path(a.output)
    anchors = mapping(a.anchors)
    if out.exists() or fps > 120:
        raise ValueError('Choose unused output and valid FPS')
    _, manifest, action = get(a.asset)
    if manifest.get('schema') == 3:
        raise ValueError('Native collection already has evaluated pose bounds and an explicit head landmark; '
                         'legacy skeletal-action measurement does not apply')
    duration = action['frames'][-1]['time']
    n = math.ceil(duration * fps)
    if n + 1 > 20000:
        raise ValueError('Rig bounds sample limit exceeded')
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = rate.num, rate.den
    root = bpy.data.objects.new('MeasurementRoot', None)
    scene.collection.objects.link(root)
    proxy = bpy.data.collections.new('MeasurementProxy')
    scene.collection.children.link(proxy)
    clock = fps.numerator if fps.denominator == 1 else a.fps
    update = install(bpy, scene, {'subject': {'root': root, 'collection': proxy}},
                     {'fps': clock, 'articulated': {'subject': {'asset': a.asset, 'scale': 1.,
                                                                'files': manifest['files']}}})
    objects = list(root.children_recursive)
    focus = a.head_bone or a.primary_root
    arms = [o for o in objects if o.type == 'ARMATURE' and focus in o.pose.bones]
    if len(arms) != 1:
        raise ValueError('Explicit head or primary-root bone must identify a single armature')
    arm = arms[0]
    named = [s['bone'] for s in anchors.values()] + a.extremity + ([a.primary_root] if a.primary_root else [])
    missing = sorted(set(named) - set(arm.pose.bones.keys()))
    if missing:
        raise ValueError('Measured bone missing: ' + ', '.join(missing))
    meshes = [o for o in objects if o.type == 'MESH']
    samples = []
    for i in range(n + 1):
        t = min(float(i / fps), duration)
        frame = 1 + t * float(fps)
        whole = int(frame)
        scene.frame_set(whole, subframe=frame - whole)
        update({'actors': {'subject': {'vis': True}}})
        dg = bpy.context.evaluated_depsgraph_get()
        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        for ob in meshes:
            e = ob.evaluated_get(dg)
            mesh = e.to_mesh()
            try:
                for vertex in mesh.vertices:
                    p = e.matrix_world @ vertex.co
                    for axis in range(3):
                        lo[axis] = min(lo[axis], p[axis])
                        hi[axis] = max(hi[axis], p[axis])
            finally:
                e.to_mesh_clear()
        e = arm.evaluated_get(dg)
        sample = {'time': t}
        points = []
        if a.head_bone:
            bone = e.pose.bones[a.head_bone]
            sample['head'] = list(e.matrix_world @ ((bone.head + bone.tail) * .5))
            points.append(sample['head'])
        if a.primary_root:
            sample['primary'] = list(e.matrix_world @ e.pose.bones[a.primary_root].head)
            points.append(sample['primary'])
        if a.extremity:
            sample['extremities'] = {name: list(e.matrix_world @ e.pose.bones[name].tail) for name in a.extremity}
            points += sample['extremities'].values()
        # A root or bone tip may sit outside the skin; the envelope includes what it reports.
        sample['min'] = [min(lo[axis], *(p[axis] for p in points)) for axis in range(3)]
        sample['max'] = [max(hi[axis], *(p[axis] for p in points)) for axis in range(3)]
        if anchors:
            sample['anchors'] = {name: measured_anchor(e, spec) for name, spec in anchors.items()}
        samples.append(sample)
    if get(a.asset)[1]['files'] != manifest['files']:
        raise ValueError('Registered rig changed during measurement')
    report = {'schema': 'articulated-bounds/v1', 'asset': a.asset, 'files': manifest['files'], 'fps': clock,
              'samples': samples, 'blender': bpy.app.version_string, 'requires_review': True,
              'limits': 'Evaluated sampled mesh bounds; adjacent unions between samples are approximate. Optional '
                        'authored anchors are sampled, not inferred; no continuous contact or grasp validation.'}
    if a.head_bone:
        report['head_bone'] = a.head_bone
    if a.primary_root:
        report.update(primary_root=a.primary_root, extremities=a.extremity)
    if anchors:
        report['anchors'] = anchors
    validate(report, a.asset, manifest['files'], duration)
    write(out, report)


if __name__ == '__main__':
    main()
