"""Blender-side M1 blockout: one shared W1 world + one proxy actor on a single global timeline.

Run via blender_runtime.run_managed(). Every shot links these masters, so door, bucket,
paint and actor state carries across cuts with no per-shot rebuilding.
"""
import math
import sys
from pathlib import Path

import bpy

OUT = Path(sys.argv[sys.argv.index("--") + 1])


def reset(collection_name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.data.collections.new(collection_name)
    bpy.context.scene.collection.children.link(coll)
    return coll


def mat(name, rgb, rough=0.7, emit=0.0):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1)
        bsdf.inputs["Emission Strength"].default_value = emit
    return m


def obj(coll, name, data=None, loc=(0, 0, 0), parent=None):
    o = bpy.data.objects.new(name, data)
    o.location = loc
    o.parent = parent
    coll.objects.link(o)
    return o


def mesh(coll, name, verts, faces, material, loc=(0, 0, 0), parent=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    me.materials.append(material)
    return obj(coll, name, me, loc, parent)


def box(coll, name, size, material, loc, parent=None):
    x, y, z = (s / 2 for s in size)
    v = [(i, j, k) for i in (-x, x) for j in (-y, y) for k in (-z, z)]
    f = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    return mesh(coll, name, v, f, material, loc, parent)


def cylinder(coll, name, radius, depth, material, loc, parent=None, n=24):
    ring = [(radius * math.cos(math.tau * i / n), radius * math.sin(math.tau * i / n)) for i in range(n)]
    v = [(x, y, -depth / 2) for x, y in ring] + [(x, y, depth / 2) for x, y in ring]
    f = [(i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n)]
    f += [tuple(reversed(range(n))), tuple(range(n, 2 * n))]
    return mesh(coll, name, v, f, material, loc, parent)


def keys(o, path, frames_values):
    for frame, value in frames_values:
        setattr(o, path, value)
        o.keyframe_insert(path, frame=frame)


def shown_from(o, frame):
    for f, hidden in ((0, True), (frame, False)):
        o.hide_render = o.hide_viewport = hidden
        o.keyframe_insert("hide_render", frame=f)
        o.keyframe_insert("hide_viewport", frame=f)


def camera(coll, name, pos, target, lens):
    from mathutils import Vector

    data = bpy.data.cameras.new(name)
    data.lens = lens
    cam = obj(coll, name, data, pos)
    cam.rotation_euler = (Vector(target) - Vector(pos)).to_track_quat("-Z", "Y").to_euler()


def save(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def build_world():
    w = reset("WORLD_main")
    floor = mat("slate", (0.09, 0.11, 0.14), 0.85)
    wall = mat("plaster", (0.55, 0.36, 0.2))
    wood = mat("door_blue", (0.02, 0.16, 0.42), 0.5)
    brass = mat("brass", (0.8, 0.55, 0.12), 0.3)
    red = mat("chimney_red", (0.45, 0.03, 0.02))
    white = mat("white", (0.75, 0.73, 0.68))
    paint = mat("paint_magenta", (0.75, 0.01, 0.28), 0.15, 0.25)
    steel = mat("steel", (0.3, 0.33, 0.36), 0.35)

    box(w, "floor", (18, 18, 0.1), floor, (0, 0, -0.05))
    # Enclosing dusk backdrop so no camera looks into a blank void.
    sky = mat("dusk_sky", (0.035, 0.07, 0.16), 1.0, 1.0)
    for i, (size, loc) in enumerate((((18, 0.1, 12), (0, -9, 6)), ((18, 0.1, 12), (0, 9, 6)),
                                     ((0.1, 18, 12), (-9, 0, 6)), ((0.1, 18, 12), (9, 0, 6)))):
        box(w, f"backdrop_{i}", size, sky, loc)
    box(w, "wall_L", (2.6, 0.18, 2.8), wall, (-1.9, 0, 1.4))
    box(w, "wall_R", (2.6, 0.18, 2.8), wall, (1.9, 0, 1.4))
    box(w, "lintel", (1.2, 0.18, 0.5), wall, (0, 0, 2.55))
    for x in (-0.64, 0.64):
        box(w, f"jamb_{x}", (0.08, 0.24, 2.3), white, (x, 0, 1.15))
    # Landmarks readable from both sides: round amber window and striped chimney.
    ring = cylinder(w, "porthole_ring", 0.45, 0.22, brass, (1.75, 0, 1.75))
    pane = cylinder(w, "porthole_pane", 0.34, 0.24, mat("amber", (1.0, 0.45, 0.05), 0.4, 2.5), (1.75, 0, 1.75))
    ring.rotation_euler.x = pane.rotation_euler.x = math.pi / 2
    for i in range(7):
        cylinder(w, f"chimney_{i}", 0.27, 0.6, red if i % 2 == 0 else white, (-2.7, 0.55, 0.3 + 0.6 * i))
    box(w, "bench_top", (1.4, 0.6, 0.08), wall, (1.8, 2.3, 0.85))
    for x in (1.2, 2.4):
        box(w, f"bench_leg_{x}", (0.08, 0.5, 0.82), steel, (x, 2.3, 0.41))
    cylinder(w, "lamp", 0.14, 0.24, mat("lamp_glow", (1.0, 0.7, 0.3), 0.5, 5), (1.8, 2.3, 1.02))

    # Hero prop: hinged door. Origin sits on the hinge line.
    hinge = obj(w, "door_hinge", loc=(-0.59, 0, 0))
    box(w, "door_panel", (1.16, 0.07, 2.26), wood, (0.59, 0, 1.14), hinge)
    for y in (-0.07, 0.07):
        box(w, f"knob_{y}", (0.09, 0.08, 0.09), brass, (1.02, y, 1.05), hinge)
    keys(hinge, "rotation_euler", [(0, (0, 0, 0)), (68, (0, 0, 0)), (86, (0, 0, math.radians(38))),
                                   (108, (0, 0, math.radians(92))), (116, (0, 0, math.radians(96)))])

    # Secondary prop: paint bucket the door knocks over, pivoting on its outer bottom edge.
    pivot = obj(w, "bucket_pivot", loc=(-0.94, 1.0, 0))
    cylinder(w, "bucket", 0.16, 0.36, steel, (0.16, 0, 0.18), pivot)
    cylinder(w, "bucket_paint", 0.145, 0.02, paint, (0.16, 0, 0.365), pivot)
    keys(pivot, "rotation_euler", [(0, (0, 0, 0)), (107, (0, 0, 0)), (113, (0, math.radians(-32), 0)),
                                   (120, (0, math.radians(-92), 0))])

    # Effect residue: paint puddle that grows, then stays.
    n = 32
    pts = [(math.cos(math.tau * i / n) * (1 + 0.22 * math.sin(5 * math.tau * i / n)),
            math.sin(math.tau * i / n) * (1 + 0.22 * math.sin(5 * math.tau * i / n)), 0) for i in range(n)]
    puddle = mesh(w, "puddle", pts, [tuple(range(n))], paint, (-0.55, 0.62, 0.006))
    keys(puddle, "scale", [(0, (0.01, 0.01, 1)), (116, (0.05, 0.05, 1)), (134, (0.55, 0.4, 1)),
                           (156, (0.68, 0.5, 1))])
    shown_from(puddle, 117)
    # Footprints left after the actor steps through the paint.
    for i, (x, y, frame) in enumerate([(-0.02, 1.25, 168), (0.22, 1.55, 177), (0.05, 1.88, 186), (0.3, 2.15, 196)]):
        p = cylinder(w, f"print_{i}", 0.09, 0.006, paint, (x, y, 0.008))
        p.scale = (0.8, 1.5, 1)
        shown_from(p, frame)

    sun = bpy.data.lights.new("moon", "SUN")
    sun.energy, sun.color, sun.angle = 2.2, (0.7, 0.8, 1.0), 0.1
    sun.use_shadow = False
    obj(w, "moon", sun).rotation_euler = (math.radians(38), math.radians(25), 0)
    for name, loc, power, color in (("key_front", (1.8, -2.4, 2.8), 90, (1.0, 0.82, 0.6)),
                                    ("key_back", (-1.0, 2.6, 2.9), 100, (0.65, 0.8, 1.0))):
        light = bpy.data.lights.new(name, "AREA")
        light.energy, light.size, light.color = power, 1.5, color
        light.use_shadow = False  # draft speed: shadows off (~4x faster on software GL)
        o = obj(w, name, light, loc)
        o.rotation_euler = (math.radians(45 if loc[1] < 0 else -45), 0, 0)

    camera(w, "CAM_SH010", (3.3, -3.7, 1.9), (-0.1, -0.25, 1.05), 34)
    camera(w, "CAM_SH020", (1.9, 4.6, 2.4), (-0.4, 0.45, 0.9), 33)   # reverse side of the wall
    camera(w, "CAM_SH030", (-0.6, 4.4, 4.2), (-0.1, 0.8, 0.3), 36)
    save(OUT / "worlds" / "world_W1.blend")


def build_actor():
    a = reset("MASTER_actor")
    coat = mat("coat_yellow", (0.85, 0.5, 0.02))
    skin = mat("skin", (0.55, 0.3, 0.18))
    dark = mat("trousers", (0.03, 0.04, 0.06))
    root = obj(a, "actor_root")
    box(a, "torso", (0.48, 0.28, 0.68), coat, (0, 0, 1.17), root)
    cylinder(a, "head", 0.17, 0.3, skin, (0, 0, 1.69), root)
    cylinder(a, "cap", 0.19, 0.08, coat, (0, 0, 1.87), root)
    box(a, "nose", (0.06, 0.06, 0.06), skin, (0, 0.19, 1.68), root)
    limbs = {}
    for side, x in (("L", -0.13), ("R", 0.13)):
        hip = limbs["leg" + side] = obj(a, "hip_" + side, loc=(x, 0, 0.84), parent=root)
        box(a, "leg_" + side, (0.17, 0.19, 0.84), dark, (0, 0, -0.42), hip)
        sh = limbs["arm" + side] = obj(a, "shoulder_" + side, loc=(x * 2.4, 0, 1.45), parent=root)
        box(a, "arm_" + side, (0.12, 0.13, 0.66), coat, (0, 0, -0.33), sh)
        box(a, "hand_" + side, (0.11, 0.11, 0.11), skin, (0, 0, -0.69), sh)

    # Walk to the knob, push the door, then walk through the opened doorway.
    path = [(0, -0.05, -2.7), (54, 0.2, -0.66), (84, 0.2, -0.62), (108, 0.2, -0.28),
            (132, 0.15, -0.15), (168, 0.05, 1.2), (200, 0.2, 2.15), (263, 0.2, 2.15)]
    keys(root, "location", [(f, (x, y, 0)) for f, x, y in path])
    walking = [(0, 54), (132, 200)]
    for part, hip in (("legL", 1), ("legR", -1)):
        track = [(0, 0)]
        for a0, a1 in walking:
            track += [(f, hip * (0.45 if ((f - a0) // 9) % 2 else -0.45)) for f in range(a0 + 5, a1 - 3, 9)]
            track += [(a0, 0), (a1, 0)]
        keys(limbs[part], "rotation_euler", [(f, (v, 0, 0)) for f, v in sorted(track)])
    reach = math.radians(68)  # +X rotation swings a hanging arm toward +Y (the door)
    keys(limbs["armR"], "rotation_euler", [(f, (v, 0, 0)) for f, v in
         [(0, 0.2), (27, -0.2), (46, 0), (64, reach), (100, reach), (124, 0), (263, 0)]])
    keys(limbs["armL"], "rotation_euler", [(f, (v, 0, 0)) for f, v in
         [(0, -0.2), (27, 0.2), (54, 0), (132, 0), (150, 0.25), (168, -0.25), (200, 0), (263, 0)]])
    save(OUT / "assets" / "actor_proxy.blend")


build_world()
build_actor()
