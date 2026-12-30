"""A small real scene for the bundle runner: rigged actor, hinged door, hand socket.

``python blender --background --python tests/core/p13_live_fixtures.py -- <out_dir>`` writes the two
``.blend`` files; :func:`build_live_bundle` wraps them in a sealed synthetic bundle. Invented content.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

FRAMES = 72                      # 3 s at 24 fps
SAMPLES = 144_000
CUT = 48
SIZE = (160, 90)
HINGE = (-0.65, -0.35, 0.0)
HANDLE_LOCAL = (0.20, 0.0, 1.10)
SWING_RAD = 0.9


def _box(bm, center, half):
    import bmesh
    from mathutils import Matrix

    made = bmesh.ops.create_cube(bm, size=2.0)["verts"]
    bmesh.ops.transform(bm, verts=made, matrix=Matrix.LocRotScale(center, None, half))
    return made


def _mesh(bpy, name, boxes, color, collection):
    import bmesh

    data = bpy.data.meshes.new(name)
    bm = bmesh.new()
    counts = []
    for center, half in boxes:
        counts.append(len(_box(bm, center, half)))
    bm.to_mesh(data)
    bm.free()
    material = bpy.data.materials.new(name + "_mat")
    material.diffuse_color = (*color, 1.0)
    material.use_nodes = True
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*color, 1.0)
    data.materials.append(material)
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    return obj, counts


def build_master(bpy, path: Path) -> None:
    from mathutils import Vector
    from rigging_engine import profiles

    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.data.collections.new("MASTER_hero")
    bpy.context.scene.collection.children.link(coll)
    profile = profiles.preset_template("biped", 1.8)
    armature = profiles.build_armature(profile, coll, name="hero_rig")
    names = profiles.blender_names(profile)
    deform = [b for b in profile["bones"] if b["deform"]]
    boxes = []
    for bone in deform:
        head, tail = Vector(bone["head_m"]), Vector(bone["tail_m"])
        half = [max(0.035, abs(tail[i] - head[i]) / 2) for i in range(3)]
        boxes.append(((head + tail) / 2, half))
    body, counts = _mesh(bpy, "hero_body", boxes, (0.75, 0.32, 0.18), coll)
    cursor = 0
    for bone, count in zip(deform, counts):
        group = body.vertex_groups.new(name=names[bone["name"]])
        group.add(list(range(cursor, cursor + count)), 1.0, "REPLACE")
        cursor += count
    body.modifiers.new("rig", "ARMATURE").object = armature
    body.shape_key_add(name="Basis")
    body.shape_key_add(name="blink")
    from studio_pipeline import masters

    packed = masters.pack(bpy, path.parent / "packed")       # the shipping packer: strips drivers, packs data
    Path(packed["path"]).replace(path)
    print("removed drivers:", len(packed["removed_drivers"]))


def build_world(bpy, path: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    coll = bpy.data.collections.new("WORLD_room")
    bpy.context.scene.collection.children.link(coll)
    _mesh(bpy, "floor", [((0, 0, -0.05), (3, 3, 0.05))], (0.25, 0.3, 0.35), coll)
    _mesh(bpy, "wall", [((0, 1.5, 1.5), (3, 0.05, 1.5))], (0.45, 0.5, 0.55), coll)
    door, _ = _mesh(bpy, "door", [((0.12, 0.0, 1.0), (0.12, 0.02, 1.0))], (0.2, 0.45, 0.25), coll)
    door.location = HINGE
    handle = bpy.data.objects.new("door_handle", None)
    handle.location = HANDLE_LOCAL
    handle.parent = door
    coll.objects.link(handle)
    light = bpy.data.lights.new("key", "SUN")
    light.energy = 3.0
    sun = bpy.data.objects.new("key", light)
    sun.rotation_euler = (0.7, 0.3, 0.0)
    coll.objects.link(sun)
    bpy.ops.wm.save_as_mainfile(filepath=str(path))


def build_blends(out_dir: Path) -> None:
    import bpy

    out_dir.mkdir(parents=True, exist_ok=True)
    build_master(bpy, out_dir / "hero.blend")
    build_world(bpy, out_dir / "room.blend")


def build_live_bundle(dest: Path, blends: Path, *, freeze_second: bool = False,
                      purpose: str = "episode") -> Path:
    from tests.core import p13_runner_fixtures as R

    camera = [{"id": "CAM_PROD_main", "location": [-0.3, -3.2, 1.15], "rotation_euler": [1.5707963, 0, 0],
               "lens": 45}]
    common = {"engine": "CYCLES", "samples": 4, "cameras": camera,
              "masters": [{"subject_id": "hero", "path": "assets/hero.blend"}],
              "world": {"path": "assets/room.blend", "collection": "WORLD_room"}}
    docs = {
        "studio_contracts/audio_cues.json": {"schema": "studio-audio-cues/v1",
                                             "takes": [{"id": "line_1", "path": "stems/L001.wav"}]},
        "studio_contracts/shots.json": {
            "schema": "studio-shots/v1",
            "shots": [
                {"id": "sh_a", "start_frame": 0, "end_frame": CUT, **common},
                {"id": "sh_b", "start_frame": CUT, "end_frame": FRAMES, **common, "true_freeze": freeze_second,
                 "holds": [{"subject_id": "hero", "start_frame": CUT, "end_frame": FRAMES}]},
            ],
            "actions": [{"id": "open_door", "subject_id": "hero", "verb": "open", "object_class": "door",
                         "object_id": "door", "socket": "door_handle", "start_frame": 2, "end_frame": 46,
                         "angle_rad": SWING_RAD}],
        },
        "studio_contracts/still.json": {"still": {"source_frame": 60, "overlay_text": "THE OPEN DOOR"}},
    }
    audio, shots = "studio_contracts/audio_cues.json#", "studio_contracts/shots.json#"
    rows = [R._intent("I001", "shot", f"{shots}/shots/0", 0),
            R._intent("I002", "dialogue_take", f"{audio}/takes/0", 24_000),
            R._intent("I003", "action", f"{shots}/actions/0", 4_000),
            R._intent("I004", "shot", f"{shots}/shots/1", CUT * 2000),
            R._intent("I005", "still_spec", "studio_contracts/still.json#/still", 0)]
    extra = {f"assets/{name}.blend": (blends / f"{name}.blend").read_bytes() for name in ("hero", "room")}
    return R.build_bundle(dest, docs=docs, rows=rows, extra_assets=extra, frames=FRAMES, samples=SAMPLES,
                          size=SIZE, purpose=purpose)


if __name__ == "__main__":
    import bpy  # noqa: F401  (fails clearly outside Blender)

    build_blends(Path(sys.argv[sys.argv.index("--") + 1]))
