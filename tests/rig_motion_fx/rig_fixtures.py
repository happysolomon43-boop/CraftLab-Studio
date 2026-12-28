"""Shared fixtures for the P09 rig tests (Blender parts need ``bpy``)."""
from __future__ import annotations

import importlib.util

import numpy as np

from rigging_engine import profiles

HAS_BPY = importlib.util.find_spec("bpy") is not None
SIZES = {"biped": 1.7, "quadruped": 1.1, "winged": 2.4, "multi_limb": 0.9,
         "vehicle": 4.2, "mechanical": 2.0, "hybrid_2d": 1.6}


def reset_blender():
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene.collection


def box_skin(profile, arm, collection, *, radius=0.012):
    """One box per deform bone, rigidly weighted to it: exact, cheap interop geometry."""
    import bpy

    names = profiles.blender_names(profile)
    verts, faces, spans = [], [], []
    frames = profiles.rest_matrices(profile)
    for b in profile["bones"]:
        if not b["deform"]:
            continue
        M, length = frames[b["name"]], profiles.bone_length(b)
        r = radius * profile["scale_m"]
        start = len(verts)
        for y in (0.1 * length, 0.9 * length):
            for x, z in ((-r, -r), (r, -r), (r, r), (-r, r)):
                verts.append(tuple((M @ np.array((x, y, z, 1.0)))[:3]))
        faces += [[start + i for i in f] for f in
                  ((0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0))]
        spans.append((names[b["name"]], list(range(start, start + 8))))
    mesh = bpy.data.meshes.new("skin")
    mesh.from_pydata(verts, [], faces)
    obj = bpy.data.objects.new("skin", mesh)
    collection.objects.link(obj)
    for bone, ids in spans:
        obj.vertex_groups.new(name=bone).add(ids, 1.0, "REPLACE")
    obj.modifiers.new("Armature", "ARMATURE").object = arm
    obj.parent = arm
    return obj
