"""Build a described creature in Blender: joints become empties, parts become kit meshes."""
import math

import bpy

import proplib
from roblox_adapter.creatures import describe


def _offset(at, joint):
    return at if joint is None else tuple(a - b for a, b in zip(at, joint.at))


def assemble(creature):
    """Return the root empty of `creature`, at the origin."""
    kit = proplib.Kit("bug_" + creature.style)
    empties = {}
    for joint in creature.joints:  # parents are always declared before their children
        empty = bpy.data.objects.new(joint.name, None)
        bpy.context.scene.collection.objects.link(empty)
        empty.parent = kit.root if joint.parent is None else empties[joint.parent]
        empty.location = _offset(joint.at, joint.parent)
        empty.rotation_euler = tuple(math.radians(a) for a in joint.rot)
        for key, value in joint.props.items():
            empty[key] = value
        empties[joint] = empty
    draw = {"box": kit.box, "sphere": kit.sphere, "cylinder": kit.cyl}
    for part in creature.parts:
        args = dict(part.args)
        obj = draw[part.kind](loc=_offset(part.at, part.joint), color=part.color, **args)
        obj.rotation_euler = tuple(math.radians(a) for a in part.rot)
        if part.joint is not None:
            obj.parent = empties[part.joint]
    return kit.root


def build(style_spec, loc=(0, 0, 0), yaw=0.0, scale=1.0, dog_rig=False, dog_face_rig=False):
    root = assemble(describe(style_spec, dog_rig=dog_rig, dog_face_rig=dog_face_rig))
    root.location = loc
    root.rotation_euler = (0, 0, math.radians(yaw))
    root.scale = (scale, scale, scale)
    return root
