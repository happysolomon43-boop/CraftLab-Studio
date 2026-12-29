"""Blender side of the bounce engine: renders a baked scene (JSON from core/anim.py Scene.bake) to PNG frames.

    blender -b --python roblox_adapter/render/blender_render.py -- <bake.json> <outdir> [--res 720x1280] [--samples 16]
            [--frames a-b] [--blur 0.5] [--dof 0] [--quality auto|preview|final] [--look day|night|interior]

Uses the project's R6 avatars (assets/avatars/<name>, real Roblox meshes) through blender/rbx_import.py.
EEVEE, Standard view transform, Roblox "Future"-like look (roblox_adapter/stages/sets.py LOOKS): sun with a 2 deg penumbra,
blue-violet ambient, compositor bloom + saturation/contrast grade, distance haze, auto depth of field.

--dof   0 (default) = automatic from the look: background blur by shot size (framed height at the camera
          target): wides sharp, mediums ~3 px, close-ups ~6 px by day; night 5/8.5/11 px (at 540 wide).
        >0 = fixed physical f-stop (old behaviour), <0 = off.
--quality  preview (fast, ~0.2 s/frame at 720x1280) | final (more shadow rays, raytraced GI, AO). auto = final
          when the width is >= 1080 or --samples >= 32.
--look  override the set's look. bake.json may also carry "look": "<name>" or {key: value} overrides.
"""
import json
import math
import os
import sys

import bpy
from mathutils import Euler, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
BOUNCE = os.path.join(ROOT, "bounce")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "roblox_adapter", "blender"))
sys.path.insert(0, os.path.join(ROOT, "blender"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "roblox_adapter", "stages"))
from blender_runtime import require_version
require_version(bpy.app.version)
import rbx_import  # noqa: E402
import sets as bsets  # noqa: E402  (roblox_adapter/stages/sets.py)
import event_fx  # noqa: E402

argv = sys.argv[sys.argv.index("--") + 1:]
bake_path, outdir = os.path.abspath(argv[0]), os.path.abspath(argv[1])


def opt(name, default):
    return argv[argv.index(name) + 1] if name in argv else default


RES = [int(v) for v in opt("--res", "720x1280").split("x")]
SAMPLES = int(opt("--samples", 16))
BLUR = float(opt("--blur", 0.5))
DOF = float(opt("--dof", 0))          # 0 = auto from the look, >0 fixed f-stop, <0 off
FR = opt("--frames", None)
STILLS = opt("--still-frames", None)
QUALITY = opt("--quality", "auto")
if QUALITY == "auto":
    QUALITY = "final" if (RES[0] >= 1080 or SAMPLES >= 32) else "preview"
FACES = os.path.join(ROOT, "assets", "generated", "faces")

data = json.load(open(bake_path))
frames = data["frames"]
# per-joint euler order (limbs "XZY" = Roblox CFrame.Angles(raise, twist, swing)); old bakes: all "XYZ"
JOINT_ORDER = data.get("joint_order", {})
SET_NAME = data.get("set", "baseplate")
from cinematic_engine import config as cine_config, camera as cine_camera, backend as cine_backend
from look_engine import color as look_color, materials as look_materials
CINE = cine_config.resolve(data.get("cinematic"))
CINE_JOB = cine_config.plan(CINE, QUALITY, SAMPLES, BLUR)
CINE_REPORT = {"blender_runtime": {"executable": bpy.app.binary_path, "version": list(bpy.app.version), "build_hash": bpy.app.build_hash.decode(errors="replace")}}
LEGACY = cine_config.legacy(CINE)
if not LEGACY:
    frames = cine_camera.prepare(frames, CINE["camera"])
    data["frames"] = frames
LOOK = cine_backend.apply_look(bsets.look_for(SET_NAME, opt("--look", None) or data.get("look")), CINE)

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = cine_backend.eevee_engine(bpy)
scene.render.resolution_x, scene.render.resolution_y = RES
scene.render.resolution_percentage = 100
scene.render.fps = data["fps"]
if "production_frame_start" in data:
    scene["studio_production_frame_start"]=data["production_frame_start"]
    scene["studio_production_frame_count"]=len(frames)
scene.frame_start, scene.frame_end = 1, len(frames)
if FR:
    a, b = FR.split("-")
    scene.frame_start, scene.frame_end = int(a), int(b)
ee = scene.eevee
ee.taa_render_samples = SAMPLES
final = QUALITY == "final"
for attr, val in (("use_shadows", True), ("use_raytracing", final), ("shadow_ray_count", 3 if final else 1),
                  ("shadow_step_count", 12 if final else 6), ("use_fast_gi", True),
                  ("fast_gi_distance", 6.0), ("shadow_resolution_scale", 1.0 if final else 0.5),
                  ("bokeh_max_size", 60.0), ("gi_diffuse_bounces", 2)):
    try:
        setattr(ee, attr, val)
    except Exception:
        pass
try:
    ee.ray_tracing_options.resolution_scale = "2"
except Exception:
    pass
# flat stud colours: the one look that wants the Standard transform
look_color.apply_color_management(scene, view_transform="Standard", look="None", allow_standard_2d=True)
scene.render.use_motion_blur = BLUR > 0
if BLUR > 0:
    scene.render.motion_blur_shutter = BLUR
    try:
        ee.motion_blur_steps = 2
    except Exception:
        pass
scene.render.image_settings.file_format = "PNG"
try:
    bpy.context.preferences.system.anisotropic_filter = "FILTER_16"   # keeps the stud grid crisp to the horizon
except Exception:
    pass
scene.render.film_transparent = False
cine_backend.configure(bpy, scene, CINE, CINE_JOB, QUALITY, CINE_REPORT)
CINE_REPORT.update(resolution=RES, quality=QUALITY, fps=data["fps"], view_transform=scene.view_settings.view_transform, motion_blur=scene.render.use_motion_blur)

# ------------------------------------------------------------------ camera (first: billboards track it)
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
cam.data.sensor_fit = "VERTICAL"
cam.data.sensor_height = 24.0
cam.data.clip_start = 0.1
cam.data.clip_end = 5000
cam.rotation_mode = "QUATERNION"

# ------------------------------------------------------------------ set
from director_engine.creative.requirements import revision as feature_revision
if 'photograph_recipe' in data:
    from fabrication_engine.photography import source_dependencies
    photo_deps=source_dependencies(data['photograph_recipe'])
    if photo_deps!=data['photograph_dependencies'] or photo_deps['set']!=SET_NAME or {role:r['avatar'] for role,r in photo_deps['cast'].items()}!=data['actors']:
        raise ValueError('Photograph source dependencies differ from native scene')
set_dep=feature_revision('set',SET_NAME) if any(r['kind']=='set' for r in data.get('requirement_bindings',[])) else None
set_before=set(scene.objects)
SET = bsets.build(SET_NAME, scene, LOOK)
set_objects=list(set(scene.objects)-set_before)
from reference_engine.common import B as STUDIO_B, read as read_set_metadata
from roblox_adapter.worlds.studs import loaded_receipt
arch_path=STUDIO_B.parent/'roblox_adapter/stages/setlib'/(SET_NAME+'.json')
if arch_path.is_file():
    arch_meta=read_set_metadata(arch_path)
    if 'architecture' in arch_meta:CINE_REPORT['architecture_loaded']=loaded_receipt(arch_meta,set_objects)
if set_dep is not None and feature_revision('set',SET_NAME)!=set_dep:raise ValueError('Set changed while loading')
prop_roots = {}
loaded_props = {}
interaction_props = {a["prop"] for row in data.get("contact_craft", {}).get("actors", {}).values() for a in row["attachments"]}
for p in data.get("props", []):
    prop_root = bsets.prop(p, data["fps"])
    if prop_root is not None and p.get("name"):loaded_props[p["name"]]=(p.get("prop"),prop_root)
    if p.get("name") in interaction_props:
        if p["name"] in prop_roots or prop_root is None: raise ValueError("Invalid Contact Craft prop root")
        prop_roots[p["name"]] = prop_root
bsets.finish(LOOK)
if not LEGACY:
    boxes = [("occluder_%d" % i, g["lo"], g["hi"]) for i,g in enumerate(bsets.OCCLUDERS)]
    CINE_REPORT["framing"] = cine_camera.framing(frames, CINE["camera"], RES[0]/RES[1])
    CINE_REPORT["camera_collisions"] = cine_camera.collision_adjust(frames, boxes, CINE["camera"])
    cine_backend.lighting(bpy, scene, CINE, frames, CINE_REPORT)

# ------------------------------------------------------------------ actors
rigs = {}
for name, avatar in data["actors"].items():
    cdir = os.path.join(ROOT, "assets", "avatars_classic", avatar)      # real catalogue shirts/pants
    adir = cdir if os.path.isdir(cdir) and (not os.environ.get("PAINTED") or os.path.isfile(os.path.join(cdir,"character_manifest.json"))) else os.path.join(ROOT, "assets", "avatars", avatar)
    if 'photograph_recipe' in data and os.path.realpath(adir)!=os.path.realpath(cdir):raise ValueError('Photograph requires the exact classic character source')
    rig = rbx_import.import_avatar(adir, name)
    if any(r['kind']=='character' and r['instance']==name for r in data.get('requirement_bindings',[])):
        if os.path.realpath(adir)!=os.path.realpath(cdir):raise ValueError('Required character must use the pinned classic source')
        rig['studio_revision']=feature_revision('character',avatar)['revision']
    rig["root"].rotation_mode = "XYZ"
    rigs[name] = rig
    for ob in rig["collection"].objects:
        if ob.type == "MESH":
            ob.visible_shadow = True

# hand props (phone / camera) on the right hand, shown in their windows; belly shell for heavy characters
HELD = {}
BELLY = {}


def _hand_item(kind, arm):
    import bmesh  # noqa
    def bx(name, size, loc, color, emit=0.0):
        me = bpy.data.meshes.new(name)
        sx, sy, sz = size[0] / 2, size[1] / 2, size[2] / 2
        v = [(-sx, -sy, -sz), (sx, -sy, -sz), (sx, sy, -sz), (-sx, sy, -sz),
             (-sx, -sy, sz), (sx, -sy, sz), (sx, sy, sz), (-sx, sy, sz)]
        f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        me.from_pydata(v, [], f)
        me.materials.append(bsets.emit_mat(name, color, emit) if emit else bsets.mat(name, color, 0.35))
        ob = bpy.data.objects.new(name, me)
        scene.collection.objects.link(ob)
        ob.parent = arm
        ob.location = loc
        return ob
    if kind not in ("phone", "camera"):           # prop library item, gripped per core/propinfo.py
        import proplib
        sys.path.insert(0, os.path.join(BOUNCE, "core"))
        import propinfo
        loc, rot = propinfo.grip(kind)
        root = proplib.build(kind, parent=arm)
        root.location = loc
        root.rotation_euler = tuple(math.radians(a) for a in rot)
        return [root] + list(root.children_recursive)
    if kind == "phone":       # held at the hand, screen toward the face
        return [bx("phone", (0.55, 0.12, 0.95), (0, 0.18, -1.2), "#15161a"),
                bx("phone_screen", (0.45, 0.03, 0.8), (0, 0.11, -1.2), "#7dd3fc", 1.2),
                bx("phone_case", (0.58, 0.06, 0.98), (0, 0.26, -1.2), "#f472b6")]
    return [bx("camera_body", (1.0, 0.6, 0.65), (-0.3, 0.45, -1.15), "#2b2d33"),
            bx("camera_lens", (0.45, 0.45, 0.45), (-0.3, 0.9, -1.15), "#111111"),
            bx("camera_ring", (0.5, 0.06, 0.5), (-0.3, 1.12, -1.15), "#c0c4cc"),
            bx("camera_flash", (0.3, 0.1, 0.18), (-0.55, 0.78, -0.8), "#f8fafc", 0.6)]


for aname, items in (data.get("held") or {}).items():
    arm = rigs[aname]["parts"].get("Right Arm")
    if arm is None:
        continue
    for kind, t0, t1 in items:
        HELD.setdefault(aname, []).append((_hand_item(kind, arm), t0, t1))

for aname, rig in rigs.items():
    if any("girth" in fr["actors"].get(aname, {}) for fr in frames[:: max(1, len(frames) // 40)] + frames[-1:]):
        tor = rig["parts"]["Torso"]
        shell = bpy.data.objects.new(tor.name + "_belly", tor.data)      # same mesh + shirt texture, widened
        scene.collection.objects.link(shell)
        shell.parent = rig["joints"]["Torso"]
        shell.location = tor.location
        shell.rotation_euler = tor.rotation_euler
        shell.hide_render = True
        BELLY[aname] = shell
        rig["collection"].objects.link(shell) if shell.name not in rig["collection"].objects else None

# cooties bug kit (baked "bug" 0..3): green spots climb the body (0-1), antennae pop out (2), wings flap (3)
BUGS = {}


def _bug_kit(aname, rig):
    import bmesh
    import random as _r
    from mathutils import Vector as _V
    rng = _r.Random(sum(map(ord, aname)) * 7919)
    spot_m = bsets.mat("cootie_spot", "#5fd13f", 0.45)
    dark_m = bsets.mat("cootie_spot_dk", "#3c9a2a", 0.5)
    me = bpy.data.meshes.new("cootie_spot")                         # one shared flattened-sphere mesh
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=10, v_segments=6, radius=1.0)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    me.materials.append(spot_m)
    spots = []
    plan = [("Left Arm", 0.00, 0.40, 8), ("Torso", 0.25, 0.70, 10), ("Right Arm", 0.40, 0.80, 7),
            ("Left Leg", 0.50, 0.85, 5), ("Right Leg", 0.55, 0.90, 5), ("Head", 0.70, 1.00, 6)]
    for part, u0, u1, n in plan:
        ob = rig["parts"].get(part)
        if ob is None:
            continue
        bb = [_V(c) for c in ob.bound_box]
        lo = _V((min(c.x for c in bb), min(c.y for c in bb), min(c.z for c in bb)))
        hi = _V((max(c.x for c in bb), max(c.y for c in bb), max(c.z for c in bb)))
        for k in range(n):
            fz = (k + rng.uniform(0.1, 0.9)) / n                    # bottom -> top, so they "climb"
            if part == "Head":
                fz = 0.25 + 0.5 * fz
            z = lo.z + (hi.z - lo.z) * (0.06 + 0.88 * fz)
            face = rng.choice(("front", "front", "left", "right", "back")) if part != "Head" else rng.choice(("left", "right", "back", "front_side"))
            fx, fy = rng.uniform(0.15, 0.85), rng.uniform(0.15, 0.85)
            x = lo.x + (hi.x - lo.x) * fx
            y = lo.y + (hi.y - lo.y) * fy
            r = rng.uniform(0.11, 0.2) * (0.8 if part == "Head" else 1.0)
            sc = [r, r, r]
            if face in ("front", "front_side"):
                y, sc[1] = hi.y + 0.01, r * 0.3
                if face == "front_side":
                    x = lo.x + (hi.x - lo.x) * rng.choice((0.12, 0.88))
            elif face == "back":
                y, sc[1] = lo.y - 0.01, r * 0.3
            elif face == "left":
                x, sc[0] = lo.x - 0.01, r * 0.3
            else:
                x, sc[0] = hi.x + 0.01, r * 0.3
            s = bpy.data.objects.new("%s_spot" % aname, me)
            s.data = me
            scene.collection.objects.link(s)
            s.parent = ob
            s.location = (x, y, z)
            s.scale = sc
            if rng.random() < 0.3:                                  # a few darker spots (per-object material)
                s.material_slots[0].link = "OBJECT"
                s.material_slots[0].material = dark_m
            s.hide_render = True
            spots.append((s, u0 + (u1 - u0) * fz))
    head = rig["parts"].get("Head")
    ant = []
    if head is not None:
        bb = [_V(c) for c in head.bound_box]
        top = max(c.z for c in bb)
        cy = (min(c.y for c in bb) + max(c.y for c in bb)) / 2
        stem_m, tip_m = bsets.mat("cootie_ant", "#1f2937", 0.5), bsets.mat("cootie_tip", "#5fd13f", 0.4)
        for sx in (-1, 1):
            piv = bpy.data.objects.new("%s_antpiv" % aname, None)
            scene.collection.objects.link(piv)
            piv.parent = head
            piv.location = (sx * 0.35, cy + 0.1, top - 0.15)
            piv.rotation_euler = (math.radians(-15), math.radians(sx * 22), 0)
            bpy.ops.mesh.primitive_cylinder_add(vertices=8, radius=0.07, depth=1.5, location=(0, 0, 0.75))
            st = bpy.context.active_object
            st.data.materials.append(stem_m)
            st.parent = piv
            st.location = (0, 0, 0.75)
            bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=0.2, location=(0, 0, 1.55))
            tp = bpy.context.active_object
            tp.data.materials.append(tip_m)
            tp.parent = piv
            tp.location = (0, 0, 1.55)
            for o in (st, tp):
                o.hide_render = True
            ant.append((piv, [st, tp]))
    tor = rig["parts"].get("Torso")
    wings = []
    if tor is not None:
        bb = [_V(c) for c in tor.bound_box]
        back = min(c.y for c in bb)
        ztop = max(c.z for c in bb)
        wing_m = bsets.emit_mat("cootie_wing", "#d9f7ff", 0.35)
        vein_m = bsets.mat("cootie_vein", "#7dd3fc", 0.4)
        for sx in (-1, 1):
            piv = bpy.data.objects.new("%s_wingpiv" % aname, None)
            scene.collection.objects.link(piv)
            piv.parent = tor
            piv.location = (sx * 0.25, back - 0.15, ztop - 0.35)
            parts = []
            for j, (L, Wd, dz) in enumerate(((2.6, 1.3, 0.35), (1.9, 0.9, -0.75))):   # big upper + small lower wing
                bpy.ops.mesh.primitive_uv_sphere_add(segments=20, ring_count=10, radius=0.5)   # oval wing
                w = bpy.context.active_object
                bpy.ops.object.shade_smooth()
                w.scale = (L, 0.05, Wd)
                w.location = (sx * (L / 2 + 0.1), 0, dz)
                w.rotation_euler = (0, math.radians(sx * (-18 if j == 0 else 15)), 0)
                w.data.materials.append(wing_m)
                w.parent = piv
                bpy.ops.mesh.primitive_cube_add(size=1.0)
                v = bpy.context.active_object
                v.scale = (L * 0.9, 0.07, 0.07)
                v.location = w.location
                v.rotation_euler = w.rotation_euler
                v.data.materials.append(vein_m)
                v.parent = piv
                parts += [w, v]
            for o in parts:
                o.hide_render = True
            wings.append((piv, parts, sx))
    BUGS[aname] = dict(spots=spots, ant=ant, wings=wings)


for aname, rig in rigs.items():
    if any(fr["actors"].get(aname, {}).get("bug", 0) > 0 for fr in frames):
        _bug_kit(aname, rig)


def _bug_update(name, st, vis, t_now):
    k = BUGS[name]
    g = st.get("bug", 0.0)
    for s, thr in k["spots"]:
        s.hide_render = (not vis) or min(g, 1.0) < thr + 1e-3 or g <= 0.0
    a = max(0.0, min(1.0, (g - 1.4) / 0.5))                          # antennae grow out (with a little overshoot)
    for piv, objs in k["ant"]:
        sc = a * (1.0 + 0.25 * math.sin(math.pi * a)) if a < 1 else 1.0
        piv.scale = (1.0, 1.0, max(0.001, sc))
        for o in objs:
            o.hide_render = (not vis) or a <= 0.02
    w = max(0.0, min(1.0, (g - 2.4) / 0.5))
    for piv, objs, sx in k["wings"]:
        flap = 28.0 * math.sin(t_now * 2 * math.pi * 7.0)              # buzz
        piv.rotation_euler = (0, math.radians(sx * flap), math.radians(sx * 35))
        piv.scale = (max(0.001, w), 1.0, max(0.001, w))
        for o in objs:
            o.hide_render = (not vis) or w <= 0.02


# holes: anyone below the floor stands in a visible pit (dark hole + cracked rim chunks) that follows them
HOLES = {}


def _make_hole(aname):
    import random as _r
    rng = _r.Random(hash(aname) & 0xffff)
    root = bpy.data.objects.new(aname + "_hole", None)
    scene.collection.objects.link(root)
    pit = bpy.data.meshes.new("pit")
    n, R = 20, 1.0
    vs = [(0.0, 0.0, 0.0)] + [(R * math.cos(2 * math.pi * k / n) * rng.uniform(0.9, 1.1),
                                R * math.sin(2 * math.pi * k / n) * rng.uniform(0.9, 1.1), 0.0) for k in range(n)]
    fs = [(0, 1 + k, 1 + (k + 1) % n) for k in range(n)]
    pit.from_pydata(vs, [], fs)
    pit.materials.append(bsets.mat("pit", "#1b1512", 0.95))
    po = bpy.data.objects.new("pit", pit)
    scene.collection.objects.link(po)
    po.parent = root
    po.location = (0, 0, 0.03)
    objs = [po]
    rim = [bsets.mat("rim_a", "#8a7f78", 0.85), bsets.mat("rim_b", "#5c534d", 0.85)]
    for k in range(14):                                   # broken floor chunks tilted around the edge
        a = 2 * math.pi * k / 14 + rng.uniform(-0.15, 0.15)
        me = bpy.data.meshes.new("chunk")
        sx, sy, sz = rng.uniform(0.18, 0.32), rng.uniform(0.12, 0.22), rng.uniform(0.06, 0.12)
        v = [(-sx, -sy, -sz), (sx, -sy, -sz), (sx, sy, -sz), (-sx, sy, -sz),
             (-sx, -sy, sz), (sx, -sy, sz), (sx, sy, sz), (-sx, sy, sz)]
        f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        me.from_pydata(v, [], f)
        me.materials.append(rng.choice(rim))
        c = bpy.data.objects.new("chunk", me)
        scene.collection.objects.link(c)
        c.parent = root
        r = 1.05 + rng.uniform(-0.05, 0.12)
        c.location = (r * math.cos(a), r * math.sin(a), 0.07)
        c.rotation_euler = (rng.uniform(-0.5, 0.5), rng.uniform(-0.5, 0.5), a)
        objs.append(c)
    HOLES[aname] = (root, objs)


for aname in rigs:
    if any(fr["actors"].get(aname, {}).get("loc", (0, 0, 0))[2] < -0.08 for fr in frames):
        _make_hole(aname)

GROUND = {}      # (round x, round y) -> top of the floor there (sidewalks and paths sit above z = 0)


def _ground_z(x, y):
    """Height of the walkable surface around (x, y): rays straight down at the hole's rim (outside the body),
    ignoring characters; the highest floor hit below 0.6 wins. Cached per 0.25 stud."""
    key = (round(x * 4), round(y * 4))
    if key in GROUND:
        return GROUND[key]
    dg = bpy.context.evaluated_depsgraph_get()
    rig_objs = {o.name for r in rigs.values() for o in r["collection"].objects}
    best = 0.0
    for dx, dy in ((1.9, 0), (-1.9, 0), (0, 1.9), (0, -1.9)):
        ok, loc, _n, _i, ob, _m = scene.ray_cast(dg, (x + dx, y + dy, 0.6), (0, 0, -1), distance=1.2)
        if ok and ob is not None and ob.name not in rig_objs and not ob.name.startswith(("pit", "chunk")):
            best = max(best, loc[2])
    GROUND[key] = best
    return best

# Face motion is prepared on the host and hash-checked before native rendering.
from character_engine.facial_animation import validate_native
FACE_MOTION=validate_native(data,bake_path)
FACE_TEXTURES={role:{key:bpy.data.images.load(str(path),check_existing=True) for key,path in paths.items()} for role,paths in FACE_MOTION.items()}
FACE_LOADED={role:{} for role in FACE_TEXTURES}
# Legacy non-production bakes retain their original texture inspection path.
face_nodes = {}
for name, rig in rigs.items():
    if "face_design" in rig["data"] or rig["data"].get("imported_model"): continue
    head = rig["parts"]["Head"]
    for slot in head.material_slots:
        for n in slot.material.node_tree.nodes:
            if n.type == "TEX_IMAGE":
                face_nodes[name] = (n, n.image)
face_imgs = {}


def face_image(fname):
    if fname not in face_imgs:
        p = os.path.join(FACES, fname + ".png")
        face_imgs[fname] = bpy.data.images.load(p, check_existing=True) if os.path.exists(p) else None
    return face_imgs[fname]


# ------------------------------------------------------------------ compositor: bloom + grade


def build_compositor(lk):
    """Exposure -> bloom (glare) -> to sRGB -> saturation, contrast, lift -> back to linear.
    Grading in display space matches Roblox ColorCorrection (contrast pivots on mid grey)."""
    ng = bpy.data.node_groups.new("bounce_comp", "CompositorNodeTree")
    try:
        ng.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    except Exception:
        pass
    N, L = ng.nodes, ng.links.new
    rl = N.new("CompositorNodeRLayers")
    cur = rl.outputs["Image"]
    if lk.get("exposure"):
        ex = N.new("CompositorNodeExposure")
        ex.inputs["Exposure"].default_value = lk["exposure"]
        L(cur, ex.inputs["Image"])
        cur = ex.outputs["Image"]
    if lk.get("bloom"):
        g = N.new("CompositorNodeGlare")
        g.inputs["Type"].default_value = "Bloom"
        try:
            g.inputs["Quality"].default_value = "High" if final else "Medium"
        except Exception:
            pass
        g.inputs["Threshold"].default_value = lk.get("bloom_threshold", 0.9)
        g.inputs["Smoothness"].default_value = 0.25
        g.inputs["Strength"].default_value = lk["bloom"]
        g.inputs["Size"].default_value = lk.get("bloom_size", 0.55)
        L(cur, g.inputs["Image"])
        cur = g.outputs["Image"]
    to = N.new("CompositorNodeConvertColorSpace")
    to.from_color_space, to.to_color_space = "Linear Rec.709", "sRGB"
    L(cur, to.inputs["Image"])
    cur = to.outputs["Image"]
    if abs(lk.get("sat", 1.0) - 1.0) > 1e-3:
        hs = N.new("CompositorNodeHueSat")
        hs.inputs["Saturation"].default_value = lk["sat"]
        L(cur, hs.inputs["Image"])
        cur = hs.outputs["Image"]
    if abs(lk.get("contrast", 0.0)) > 1e-3:
        bc = N.new("CompositorNodeBrightContrast")
        bc.inputs["Contrast"].default_value = 100.0 * lk["contrast"]
        L(cur, bc.inputs["Image"])
        cur = bc.outputs["Image"]
    lift = lk.get("lift") or (0, 0, 0)
    if any(abs(v) > 1e-4 for v in lift):
        mx = N.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        mx.blend_type = "ADD"
        mx.inputs[0].default_value = 1.0
        L(cur, mx.inputs[6])
        mx.inputs[7].default_value = (lift[0], lift[1], lift[2], 1.0)
        cur = mx.outputs[2]
    back = N.new("CompositorNodeConvertColorSpace")
    back.from_color_space, back.to_color_space = "sRGB", "Linear Rec.709"
    L(cur, back.inputs["Image"])
    out = N.new("NodeGroupOutput")
    L(back.outputs["Image"], out.inputs[0])
    scene.compositing_node_group = ng
    try:
        scene.render.use_compositing = True
    except Exception:
        pass


if LEGACY:
    build_compositor(LOOK)
else:
    look_materials.apply_surface_rules(bpy, CINE["materials"], CINE_REPORT, resolve_path=cine_config.asset_path)
    cine_backend.compositor(bpy, scene, CINE, CINE_JOB, LOOK, CINE_REPORT)

# ------------------------------------------------------------------ DOF


def cam_quat(pos, target, roll):
    d = Vector(target) - Vector(pos)
    q = d.to_track_quat("-Z", "Y")
    q = q @ Euler((0, 0, math.radians(roll))).to_quaternion()
    return q


def _interp(table, h):
    """table: ((framed_height, px), ...) descending heights."""
    if h >= table[0][0]:
        return table[0][1]
    for (h0, p0), (h1, p1) in zip(table, table[1:]):
        if h >= h1:
            u = (h0 - h) / (h0 - h1)
            return p0 + (p1 - p0) * u
    return table[-1][1]


def auto_fstop(D, fov_deg, px540, behind=12.0):
    """f-stop that blurs a background `behind` studs past the focus plane by px540 px (at 540 wide)."""
    if px540 <= 0.05:
        return 0.0
    f = 12.0 / math.tan(math.radians(fov_deg) / 2)     # mm, 24 mm sensor height
    Dm, Db = D * 1000.0, (D + behind) * 1000.0
    coc_mm = px540 * (RES[0] / 540.0) / RES[1] * 24.0
    N = f * f * (Db - Dm) / (coc_mm * Db * max(Dm - f, 1.0))
    return max(0.02, min(64.0, N))


dof_table = LOOK.get("dof")
focus_values = cine_camera.focus(frames, CINE["camera"]) if not LEGACY else [None]*len(frames)
use_dof = DOF > 0 or (DOF == 0 and bool(dof_table))
if not LEGACY:
    mode=CINE["camera"]["focus_mode"]
    if mode=="off": use_dof=False
    elif mode!="native" or CINE["camera"]["aperture"] is not None: use_dof=True
    cam.data.dof.aperture_blades=CINE["camera"]["blades"]
cam.data.dof.use_dof = use_dof
if DOF > 0:
    cam.data.dof.aperture_fstop = DOF

# ------------------------------------------------------------------ keyframes (one per frame for everything)
dof_log = []
previous_quat = None
for i, fr in enumerate(frames):
    f = i + 1
    c = fr["cam"]
    cam.location = c["pos"]
    q = cam_quat(c["pos"], c["target"], c["roll"])
    if not LEGACY and previous_quat is not None and q.dot(previous_quat)<0: q.negate()
    previous_quat=q.copy()
    cam.rotation_quaternion = q
    cam.data.angle = math.radians(c["fov"])
    if not LEGACY and CINE["camera"]["focal_length"] is not None: cam.data.lens=CINE["camera"]["focal_length"]
    cam.data.shift_x, cam.data.shift_y = c["sx"], c["sy"]
    cam.keyframe_insert("location", frame=f)
    cam.keyframe_insert("rotation_quaternion", frame=f)
    cam.data.keyframe_insert("lens", frame=f)
    cam.data.keyframe_insert("shift_x", frame=f)
    cam.data.keyframe_insert("shift_y", frame=f)
    if use_dof:
        focus = focus_values[i]
        D = focus[0] if focus is not None else (Vector(c["pos"]) - Vector(c["target"])).length
        cam.data.dof.focus_distance = D
        cam.data.dof.keyframe_insert("focus_distance", frame=f)
        ap = (focus[1] if focus else None) or CINE["camera"]["aperture"]
        if not LEGACY and ap is not None:
            cam.data.dof.aperture_fstop=ap
            cam.data.dof.keyframe_insert("aperture_fstop",frame=f)
        elif DOF == 0 and dof_table:
            h = 2 * D * math.tan(math.radians(c["fov"]) / 2)
            px = _interp(dof_table, h)
            N = auto_fstop(D, c["fov"], px)
            cam.data.dof.aperture_fstop = N if N > 0 else 64.0
            cam.data.dof.keyframe_insert("aperture_fstop", frame=f)
            dof_log.append((f, round(h, 1), round(px, 1), round(N, 2)))
    for name, st in fr["actors"].items():
        rig = rigs[name]
        r = rig["root"]
        r.location = st["loc"]
        r.rotation_euler = (0, 0, st["yaw"])
        r.keyframe_insert("location", frame=f)
        r.keyframe_insert("rotation_euler", frame=f)
        r.hide_render = not st.get("vis", True)
        r.keyframe_insert("hide_render", frame=f)
        for part, e in st["joints"].items():
            j = rig["joints"][part]
            j.rotation_mode = JOINT_ORDER.get(part, "XYZ")
            j.rotation_euler = e
            j.keyframe_insert("rotation_euler", frame=f)
if dof_log:
    print("DOF (frame, framed h, px, f-stop):", dof_log[:: max(1, len(dof_log) // 8)])


# Install deterministic effects and secondary shape keys after native animation is authored.
if data.get("physics"):
    from physics_engine.blender_backend import install as install_physics
    update_physics = install_physics(bpy, scene, rigs, data, CINE_REPORT)
else:
    update_physics = lambda frame: None

import roblox_adapter  # noqa: F401  registers the Starter rig plugin
from rigging_engine.native_armature import install as install_articulated, rig_plugin

update_articulated = install_articulated(bpy, scene, rigs, data, CINE_REPORT, bake_path=bake_path, prop_roots=prop_roots)
# Registry assets replace the R6 stand-in entirely; plugin rigs manage their own proxies.
PROXY_ROLES = [role for role, spec in data.get("articulated", {}).items() if rig_plugin(spec) is None]
from roblox_adapter.rigging.component_dynamics import validate_report as validate_dynamics
validate_dynamics(data, CINE_REPORT)
from roblox_adapter.rigging.contact_craft import validate_report as validate_contacts
validate_contacts(data, CINE_REPORT)
if data.get("articulated"):
    CINE_REPORT["articulated"] = sorted(data["articulated"])

from fabrication_engine.blender_backend import display_updater
from hashlib import sha256
cache_dir=os.path.join(os.path.dirname(outdir),'.fabrication_cache',sha256(open(bake_path,'rb').read()).hexdigest())
update_displays, display_receipts = display_updater(bpy, loaded_props, data.get('props',[]), len(frames),cache_dir=cache_dir)
# visibility of children follows root via a handler (hide_render does not inherit)
def _apply_frame(scn, *_):
    i = max(0, min(len(frames) - 1, scn.frame_current - 1))
    fr = frames[i]
    update_displays(i)
    for name, st in fr["actors"].items():
        vis = st.get("vis", True)
        for ob in rigs[name]["collection"].objects:
            ob.hide_render = not vis
        t_now = (scn.frame_current - 1) / data["fps"]
        for objs, t0, t1 in HELD.get(name, []):
            show = vis and t0 <= t_now <= t1
            for o in objs:
                o.hide_render = not show
        if name in HOLES:
            root, objs = HOLES[name]
            depth = -st["loc"][2]
            show = vis and depth > 0.08
            for o in objs:
                o.hide_render = not show
            if show:
                rad = 1.35 + 0.25 * min(1.0, depth / 2.0) + 0.25 * st.get("girth", 0.0)
                root.location = (st["loc"][0], st["loc"][1], HOLE_Z.get((name, scn.frame_current), 0.0))
                root.scale = (rad, rad, 1.0)
        if name in BUGS:
            _bug_update(name, st, vis, t_now)
        if name in BELLY:
            g = st.get("girth", 0.0)
            BELLY[name].hide_render = (not vis) or g < 0.03
            BELLY[name].scale = (1.0 + 0.22 * g, 1.0 + 1.25 * g, 0.92 - 0.05 * g)   # x wide, y = belly out
        fn = st.get("face")
        if name in FACE_TEXTURES:
            key=data['facial_animation'][name]['frames'][i]
            rbx_import.set_composed_expression(rigs[name],FACE_TEXTURES[name][key])
            FACE_LOADED[name][i]=key
        elif "face_design" in rigs[name]["data"]:
            from character_engine.faces import state_at
            rbx_import.set_expression(rigs[name],st.get('facial') or state_at([],t_now,fn,False))
        elif name in face_nodes:
            node, orig = face_nodes[name]
            node.image = (face_image(fn) if fn else None) or orig   # None = the avatar's own face
    update_articulated(fr)
    for role in PROXY_ROLES:
        for o in rigs[role]['collection'].objects:
            o.hide_render = True
    update_physics(scn.frame_current)
    bsets.update_cutaways(fr["cam"]["pos"], fr["cam"].get("target"))
    bsets.apply_shot_hides(fr.get("cut", 0), (scn.frame_current - 1) / data["fps"])   # per shot, never mid-shot


# Capture actual instantiated managed roots, including managed geometry inside sets.
CINE_REPORT['managed_geometry_loaded']=[{'asset_id':o.get('studio_asset_id'),'instance':o.get('studio_asset_instance'),'revision':o.get('studio_asset_revision'),'object':o.name,'mesh_count':sum(x.type in ('MESH','CURVE','FONT','SURFACE','META') for x in [o,*o.children_recursive])} for o in scene.objects if o.get('studio_asset_revision')]
CINE_REPORT['native_collections_loaded']=[{'asset_id':o.get('studio_asset_id'),'instance':o.get('studio_asset_instance'),'revision':o.get('studio_asset_revision'),'receipt_sha256':o.get('studio_native_receipt_sha256'),'evaluated_frames':o.get('studio_native_evaluated_frames')} for o in scene.objects if o.get('studio_native_collection')]
CINE_REPORT['fabricated_surfaces_loaded']=[{'asset_id':o.get('studio_asset_id'),'instance':o.get('studio_asset_instance'),'revision':o.get('studio_asset_revision'),'content_sha256':o.get('studio_fabrication_content_sha256'),'surface_ids':sorted(m.get('studio_surface_id') for m in o.data.materials if m and m.get('studio_surface_id'))} for o in scene.objects if o.type=='MESH' and o.get('studio_fabrication_content_sha256')]
if data.get('requirement_bindings'):
    loaded=[]
    for row in data['requirement_bindings']:
        kind=row['kind'];instance=row['instance'];asset=row['asset_id'];expected=row['dependency']['revision']
        if kind=='prop':
            if instance not in loaded_props or loaded_props[instance][0]!=asset:raise ValueError('Required prop failed to instantiate')
            root=loaded_props[instance][1]
            actual=root.get('studio_asset_revision') or feature_revision(kind,asset)['revision']
            if root.get('studio_asset_id') and root.get('studio_asset_id')!=asset:raise ValueError('Loaded prop ID differs')
        elif kind=='character':
            if instance not in rigs or data['actors'][instance]!=asset:raise ValueError('Required character failed to instantiate')
            atelier=row['dependency'].get('atelier');spec=data.get('articulated',{}).get(instance)
            if atelier is None:
                if spec is not None:raise ValueError('Required classic character replaced by articulated mesh')
            else:
                entry=CINE_REPORT.get('starter_rigs',{}).get(instance,{})
                if not spec or spec.get('atelier_avatar')!=asset or entry.get('atelier_avatar')!=asset or entry.get('rig')!=atelier['starter'] or entry.get('files')!=atelier['files'] or not entry.get('visible_meshes'):raise ValueError('Required Atelier character failed to instantiate')
            actual=rigs[instance]['studio_revision']
        elif kind=='articulated_rig':
            entry=CINE_REPORT.get('articulated_loaded',{}).get(instance,{})
            if entry.get('asset_id')!=asset:raise ValueError('Required articulated mesh failed to instantiate')
            actual=entry['revision']
        elif kind=='set':
            if SET_NAME!=asset:raise ValueError('Required set failed to instantiate')
            actual=set_dep['revision']
        else:
            built=next((e for e in CINE_REPORT.get('physics',{}).get('vfx',[]) if e['id']==instance and e['nodes']),None)
            if built is None:raise ValueError('Required effect failed to instantiate')
            actual=built['revision']
        if actual!=expected:raise ValueError('Loaded required revision changed: '+instance)
        loaded.append({'id':row['id'],'kind':kind,'instance':instance,'asset_id':asset,'revision':actual})
    CINE_REPORT['required_features_loaded']=loaded

event_fx.build_event_fx(bpy, data, bsets.billboard)
bsets.precompute_shot_hides(frames, data["fps"])
HOLE_Z = {}                         # (actor, frame) -> floor height under that actor's hole
for _fi, _fr in enumerate(frames):
    for _n in HOLES:
        _st = _fr["actors"].get(_n)
        if _st and _st["loc"][2] < -0.08:
            HOLE_Z[(_n, _fi + 1)] = _ground_z(_st["loc"][0], _st["loc"][1])
bpy.app.handlers.frame_change_pre.append(_apply_frame)

# linear interpolation between the per-frame keys (motion blur samples between frames)
for ob in list(bpy.data.objects) + [cam.data]:
    if ob.get("studio_native_preserve_animation"):
        from visual_asset_engine.construction.native_publication import curves
        ad=getattr(ob,"animation_data",None)
        if ad and ad.action:
            for fc in curves(ad.action):
                if fc.data_path=="hide_render":
                    for kp in fc.keyframe_points:kp.interpolation="CONSTANT"
        continue
    if ob.get("vfx_node_id"):
        continue                       # effect builders key their own stepped and held curves
    ad = getattr(ob, "animation_data", None)
    if ad and ad.action:
        try:
            for fc in ad.action.fcurves:
                if fc.data_path == "hide_render":
                    continue
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
        except AttributeError:  # Blender 5 layered actions
            for layer in ad.action.layers:
                for strip in layer.strips:
                    for bag in strip.channelbags:
                        for fc in bag.fcurves:
                            if fc.data_path == "hide_render":
                                for kp in fc.keyframe_points:
                                    kp.interpolation = "CONSTANT"
                                continue
                            for kp in fc.keyframe_points:
                                kp.interpolation = "LINEAR"

# A hard cut must not interpolate across unrelated camera positions, including subframe motion blur.
cuts={i for i in range(1,len(frames)) if frames[i].get("cut",0)!=frames[i-1].get("cut",0)}
for ob in (cam,cam.data):
    ad=ob.animation_data
    if not ad or not ad.action: continue
    try: curves=ad.action.fcurves
    except AttributeError: curves=[fc for layer in ad.action.layers for strip in layer.strips for bag in strip.channelbags for fc in bag.fcurves]
    for fc in curves:
        for kp in fc.keyframe_points:
            if round(kp.co.x) in cuts: kp.interpolation="CONSTANT"
os.makedirs(outdir, exist_ok=True)
scene.render.filepath = os.path.join(outdir, "")
scene.render.use_file_extension = True
print("LOOK", LOOK["name"], "quality", QUALITY, "dof", "auto" if DOF == 0 else DOF)
# Inspect the actual loaded Blender dependencies before spending render time.
from production_engine.verify.still_preflight import image_dependencies
CINE_REPORT["image_dependencies"] = image_dependencies(bpy.data.images,bpy.path.abspath)
if CINE_REPORT["image_dependencies"]["missing"]:
    raise ValueError("Missing external image dependencies: " + ", ".join(CINE_REPORT["image_dependencies"]["missing"]))
if data.get('requirement_bindings'):
    from director_engine.creative.render_evidence import camera_observations
    def feature_subjects(row):
        kind=row['kind'];instance=row['instance']
        if kind=='prop':
            root=loaded_props[instance][1];return [root,*root.children_recursive]
        if kind=='character':
            if row['dependency'].get('atelier') is not None:return [o for o in scene.objects if o.get('studio_atelier_instance')==instance]
            return list(rigs[instance]['collection'].objects)
        if kind=='articulated_rig':return [o for o in scene.objects if o.get('studio_articulated_instance')==instance]
        if kind=='set':return set_objects
        return [o for o in scene.objects if o.get('studio_effect_instance')==instance]
    observations=camera_observations(bpy,scene,cam,data['requirement_bindings'],feature_subjects,scene.frame_start-1,scene.frame_end,[int(x) for x in STILLS.split(',')] if STILLS else None)
    rows={r['id']:r for r in data['requirement_bindings']}
    for obs in observations:
        span=next(s for s in rows[obs['id']]['spans'] if s['local_start_frame']<=obs['local_frame']<s['local_end_frame'])
        obs['global_frame']=span['start_frame']+obs['local_frame']-span['local_start_frame']
    CINE_REPORT['required_camera_observations']=observations
    CINE_REPORT['camera_observation_limits']='Bounded actual evaluated geometry projection and ray samples; not a visual approval or proof of complete visibility.'
if data.get('mesh_interfaces'):
    from physics_engine.native_relations import render_measurements
    CINE_REPORT['native_mesh_interfaces']=render_measurements(bpy,scene,data)
from fabrication_engine.interaction import renderer as interaction_renderer
interaction_frames=set(int(x) for x in STILLS.split(',')) if STILLS else set(range(scene.frame_start-1,scene.frame_end))
interaction_receipts=interaction_renderer(bpy,scene,data,loaded_props,CINE_REPORT.get('contact_craft') or {},interaction_frames)
if interaction_receipts:CINE_REPORT['fabricated_interactions']=interaction_receipts
from fabrication_engine.mechanisms import render_measurements as mechanism_measurements
mechanism_receipts=mechanism_measurements(bpy,scene,data,loaded_props,interaction_frames)
if mechanism_receipts:CINE_REPORT['fabricated_mechanisms']=mechanism_receipts
from fabrication_engine.content import renderer as content_renderer
observe_content, content_receipts=content_renderer(bpy,scene,data.get('requirement_bindings',[]),len(frames))
def _content_render_write(scn,*_):
    observe_content(scn.frame_current-1)
bpy.app.handlers.render_write.append(_content_render_write)
if STILLS:
    requested=[int(x) for x in STILLS.split(',')]
    if FR or not requested or len(requested)>120 or len(set(requested))!=len(requested) or any(not 0<=i<len(frames) for i in requested):
        raise ValueError("Invalid local still frame selection")
    for i in sorted(requested):
        scene.frame_set(i+1)
        scene.render.filepath=os.path.join(outdir,f"{i+1:04d}.png")
        bpy.ops.render.render(write_still=True)
    CINE_REPORT["still_frames"]=sorted(requested)
else:
    bpy.ops.render.render(animation=True)
with open(os.path.join(os.path.dirname(outdir),"cinematic_render_report.json"),"w",encoding="utf8") as f:
    CINE_REPORT['facial_animation']={role:{'frames':[[i,key] for i,key in sorted(keys.items())],'loaded':sorted(set(keys.values())),'images':{key:data['facial_animation'][role]['images'][key]['sha256'] for key in sorted(set(keys.values()))}} for role,keys in FACE_LOADED.items()}
    if 'photograph_recipe' in data:
        if source_dependencies(data['photograph_recipe'])!=photo_deps:raise ValueError('Photograph dependencies changed during rendering')
        CINE_REPORT['photograph_dependencies']=photo_deps
    CINE_REPORT['fabricated_display_states']=display_receipts
    CINE_REPORT['required_content_loaded']=content_receipts()
    CINE_REPORT['rendered_frame_range']=[scene.frame_start-1,scene.frame_end]
    json.dump(CINE_REPORT,f,indent=2)
print("RENDERED", scene.frame_start, scene.frame_end, "->", outdir)
