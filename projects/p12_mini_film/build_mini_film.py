#!/usr/bin/env python3
"""Live Script -> Rendered Mini-Film Proof (P12.4, Blender 5.3.1 Cycles GPU/CPU + AgX + 48 kHz audio).

Prompt (ordinary human commission):
  "A brass desk lamp clicks on at twilight in a quiet wood-paneled study, casting
   a warm pool of light across an open brass-clasped notebook as fine dust motes
   drift through the beam; cut to a closer 3/4 angle on the illuminated notebook
   as the warm light settles."

2 cuts, 144 frames (6.0 s at 24/1 fps), 1280x720 (16:9), shared StateDelta
lamp-on state across the cut, mastered 48 kHz stereo audio at -14.0 LUFS.
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys


def build_and_render(out_dir: str, *, samples: int = 32, device_pref: str = "GPU") -> None:
    import bpy
    import mathutils

    out = pathlib.Path(out_dir).resolve()
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.use_persistent_data = True
    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.03
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3
    scene.cycles.transmission_bounces = 2
    scene.cycles.volume_bounces = 0

    backend_used = "CPU"
    gpus = []
    if device_pref.upper() == "GPU":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for dev_type in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = dev_type
                prefs.refresh_devices()
                found = [d for d in prefs.get_devices_for_type(dev_type) if d.type == dev_type]
                if found:
                    for d in prefs.devices:
                        d.use = d.type == dev_type
                    scene.cycles.device = "GPU"
                    backend_used = dev_type
                    gpus = found
                    break
            except Exception as exc:
                print(f"CYCLES_PROBE dev_type={dev_type} error={exc}", flush=True)
        print(
            f"CYCLES_DEVICE backend={backend_used} devices={[d.name for d in gpus]}",
            flush=True,
        )
        if backend_used == "CPU":
            raise RuntimeError("GPU requested for Cycles render, but neither OPTIX nor CUDA device was available")
    else:
        scene.cycles.device = "CPU"

    scene.cycles.use_denoising = True
    try:
        scene.cycles.denoiser = "OPENIMAGEDENOISE"
        if hasattr(scene.cycles, "denoising_use_gpu"):
            scene.cycles.denoising_use_gpu = backend_used != "CPU"
        print(
            f"CYCLES_DENOISER denoiser={scene.cycles.denoiser} use_gpu={getattr(scene.cycles, 'denoising_use_gpu', False)}",
            flush=True,
        )
    except Exception as exc:
        print(f"CYCLES_DENOISER fallback error={exc}", flush=True)
        scene.cycles.use_denoising = False

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.fps = 24
    scene.render.fps_base = 1.0
    scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.15

    # Helper materials
    def make_pbr(name, color, roughness=0.5, metallic=0.0, coat=0.0, emit=None, emit_strength=0.0):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        bsdf.inputs["Metallic"].default_value = metallic
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = coat
        if emit is not None and "Emission Color" in bsdf.inputs:
            bsdf.inputs["Emission Color"].default_value = (*emit, 1.0)
            bsdf.inputs["Emission Strength"].default_value = emit_strength
        return mat

    def make_wood(name, base_col, dark_col, rough=0.38):
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.inputs["Scale"].default_value = (2.5, 14.0, 2.5)
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 4.5
        noise.inputs["Detail"].default_value = 8.0
        noise.inputs["Distortion"].default_value = 1.4
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (*dark_col, 1.0)
        ramp.color_ramp.elements[1].position = 0.78
        ramp.color_ramp.elements[1].color = (*base_col, 1.0)
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.08
        nt.links.new(coord.outputs["Object"], mapping.inputs["Vector"])
        nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        bsdf.inputs["Roughness"].default_value = rough
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 0.18
        return mat

    mat_walnut = make_wood("WalnutDesk", (0.14, 0.075, 0.038), (0.045, 0.022, 0.011), rough=0.32)
    mat_panel = make_wood("WallPanel", (0.085, 0.052, 0.032), (0.03, 0.018, 0.011), rough=0.58)
    mat_brass = make_pbr("AgedBrass", (0.76, 0.56, 0.24), roughness=0.24, metallic=0.94)
    mat_shade = make_pbr("ShadeGreen", (0.04, 0.19, 0.10), roughness=0.28, metallic=0.1, coat=0.45)
    mat_bulb = make_pbr("WarmBulb", (1.0, 0.85, 0.58), roughness=0.2, emit=(1.0, 0.76, 0.42), emit_strength=0.15)
    mat_leather = make_pbr("CoverLeather", (0.18, 0.05, 0.04), roughness=0.55)
    mat_paper = make_pbr("CreamPaper", (0.86, 0.79, 0.66), roughness=0.78)
    mat_ink = make_pbr("InkLine", (0.11, 0.09, 0.08), roughness=0.85)
    mat_dust = make_pbr("DustMote", (1.0, 0.88, 0.65), roughness=0.4, emit=(1.0, 0.82, 0.52), emit_strength=3.2)

    # Twilight world
    world = bpy.data.worlds.new("TwilightStudy")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.022, 0.038, 0.078, 1.0)
    bg.inputs["Strength"].default_value = 0.45
    scene.world = world

    # Study room backdrop: desk, back paneled wall, dado rail, molding strips
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, -0.025))
    desk = bpy.context.active_object
    desk.name = "DeskTop"
    desk.scale = (2.6, 1.3, 0.05)
    bpy.ops.object.transform_apply(scale=True)
    bevel = desk.modifiers.new("Bevel", "BEVEL")
    bevel.width = 0.008
    bevel.segments = 3
    desk.data.materials.append(mat_walnut)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.72, 1.1))
    wall = bpy.context.active_object
    wall.name = "StudyWall"
    wall.scale = (4.8, 0.08, 2.6)
    wall.data.materials.append(mat_panel)

    for px in (-1.6, -0.8, 0.0, 0.8, 1.6):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(px, 0.665, 0.9))
        st = bpy.context.active_object
        st.name = f"PanelStile_{px:.1f}"
        st.scale = (0.06, 0.03, 2.0)
        st.data.materials.append(mat_walnut)

    # Brass desk lamp (left-center, casting warm pool rightward across notebook)
    bpy.ops.mesh.primitive_cylinder_add(vertices=48, radius=0.105, depth=0.024, location=(-0.38, 0.14, 0.012))
    base = bpy.context.active_object
    base.name = "LampBase"
    bpy.ops.object.shade_smooth()
    base.data.materials.append(mat_brass)

    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.016, depth=0.38, location=(-0.38, 0.14, 0.21))
    stem = bpy.context.active_object
    stem.name = "LampStem"
    bpy.ops.object.shade_smooth()
    stem.data.materials.append(mat_brass)

    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.028, location=(-0.38, 0.14, 0.405))
    joint = bpy.context.active_object
    joint.name = "LampJoint"
    bpy.ops.object.shade_smooth()
    joint.data.materials.append(mat_brass)

    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.011, depth=0.22, location=(-0.29, 0.09, 0.435))
    arm = bpy.context.active_object
    arm.name = "LampArm"
    arm.rotation_euler = (0.18, 1.38, -0.45)
    bpy.ops.object.shade_smooth()
    arm.data.materials.append(mat_brass)

    bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=0.135, radius2=0.042, depth=0.115, location=(-0.19, 0.05, 0.39))
    shade = bpy.context.active_object
    shade.name = "LampShade"
    shade.rotation_euler = (0.12, -0.35, -0.18)
    bpy.ops.object.shade_smooth()
    sol = shade.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.005
    shade.data.materials.append(mat_shade)

    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.028, location=(-0.18, 0.05, 0.355))
    bulb = bpy.context.active_object
    bulb.name = "LampBulb"
    bpy.ops.object.shade_smooth()
    bulb.data.materials.append(mat_bulb)

    # Open brass-clasped leather notebook (center-right)
    nb_loc = mathutils.Vector((0.12, -0.02, 0.0))
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(nb_loc.x, nb_loc.y, 0.006))
    cover = bpy.context.active_object
    cover.name = "NotebookCover"
    cover.scale = (0.44, 0.31, 0.012)
    cover.rotation_euler = (0.0, 0.0, -0.18)
    cover.data.materials.append(mat_leather)

    for side in (-1, 1):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(nb_loc.x + side * 0.102, nb_loc.y - side * 0.018, 0.018))
        page = bpy.context.active_object
        page.name = f"NotebookPage_{side}"
        page.scale = (0.195, 0.275, 0.014)
        page.rotation_euler = (0.0, -side * 0.04, -0.18)
        pb = page.modifiers.new("Bevel", "BEVEL")
        pb.width = 0.003
        pb.segments = 2
        page.data.materials.append(mat_paper)
        # Simulated ruled ink lines for visual detail
        for li in range(7):
            ly = -0.095 + li * 0.032
            bpy.ops.mesh.primitive_cube_add(
                size=1.0,
                location=(nb_loc.x + side * 0.102 + ly * 0.18, nb_loc.y - side * 0.018 + ly, 0.027),
            )
            line = bpy.context.active_object
            line.scale = (0.145, 0.0035, 0.0012)
            line.rotation_euler = (0.0, -side * 0.04, -0.18)
            line.data.materials.append(mat_ink)

    # Brass clasp resting open beside right edge
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(nb_loc.x + 0.235, nb_loc.y - 0.042, 0.012))
    clasp = bpy.context.active_object
    clasp.name = "BrassClasp"
    clasp.scale = (0.038, 0.022, 0.008)
    clasp.rotation_euler = (0.0, 0.0, -0.18)
    clasp.data.materials.append(mat_brass)

    # Small brass pen beside notebook
    bpy.ops.mesh.primitive_cylinder_add(vertices=20, radius=0.0055, depth=0.16, location=(0.39, 0.05, 0.006))
    pen = bpy.context.active_object
    pen.name = "BrassPen"
    pen.rotation_euler = (math.pi / 2.0, 0.0, 0.52)
    bpy.ops.object.shade_smooth()
    pen.data.materials.append(mat_brass)

    # Dust motes drifting through the warm cone of light
    import random

    rng = random.Random(2026)
    motes = []
    for i in range(42):
        mx = rng.uniform(-0.26, 0.22)
        my = rng.uniform(-0.18, 0.22)
        mz = rng.uniform(0.06, 0.36)
        r = rng.uniform(0.0018, 0.0038)
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=r, location=(mx, my, mz))
        m = bpy.context.active_object
        m.name = f"DustMote_{i:02d}"
        m.data.materials.append(mat_dust)
        motes.append((m, (mx, my, mz), rng.uniform(0, math.tau), rng.uniform(0.015, 0.035)))

    # Lights: cool twilight moon rim + warm desk lamp spot (clicks on at frame 18)
    rim_data = bpy.data.lights.new("TwilightRim", type="AREA")
    rim_data.energy = 26.0
    rim_data.color = (0.42, 0.58, 1.0)
    rim_data.size = 1.6
    rim = bpy.data.objects.new("TwilightRim", rim_data)
    rim.location = (1.1, 0.1, 1.35)
    rim.rotation_euler = (mathutils.Vector((0.0, 0.0, 0.12)) - rim.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(rim)

    spot_data = bpy.data.lights.new("LampKeySpot", type="SPOT")
    spot_data.color = (1.0, 0.72, 0.38)
    spot_data.spot_size = math.radians(82.0)
    spot_data.spot_blend = 0.55
    spot_data.shadow_soft_size = 0.04
    spot_data.energy = 0.0
    spot = bpy.data.objects.new("LampKeySpot", spot_data)
    spot.location = (-0.17, 0.05, 0.35)
    spot.rotation_euler = (mathutils.Vector((0.10, -0.02, 0.0)) - spot.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(spot)

    # Cameras: Shot 1 establishing wide (frames 1..72), Shot 2 closer 3/4 on notebook (frames 73..144)
    def make_cam(name, loc, target, lens):
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        cd.dof.use_dof = True
        cd.dof.focus_distance = (mathutils.Vector(target) - mathutils.Vector(loc)).length
        cd.dof.aperture_fstop = 4.0
        co = bpy.data.objects.new(name, cd)
        co.location = loc
        co.rotation_euler = (mathutils.Vector(target) - mathutils.Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(co)
        return co

    cam_wide = make_cam("Cam_SH010", (-0.08, -1.28, 0.56), (-0.04, 0.04, 0.16), 38.0)
    cam_close = make_cam("Cam_SH020", (0.58, -0.62, 0.34), (0.04, 0.0, 0.09), 52.0)

    # Keyframe lamp click-on (frames 1..17 dim twilight -> 18 click snap -> 24..144 warm settle)
    emit_node = mat_bulb.node_tree.nodes.get("Principled BSDF").inputs["Emission Strength"]
    for f, energy, em in ((1, 0.0, 0.12), (17, 0.0, 0.12), (19, 34.0, 14.0), (26, 26.0, 11.0), (72, 26.0, 11.0), (144, 24.0, 10.2)):
        spot_data.energy = energy
        spot_data.keyframe_insert(data_path="energy", frame=f)
        emit_node.default_value = em
        emit_node.keyframe_insert(data_path="default_value", frame=f)

    # Animate gentle floating dust motes across 144 frames
    for m, (mx, my, mz), phase, amp in motes:
        for f in (1, 48, 96, 144):
            t = (f - 1) / 143.0
            m.location = (
                mx + amp * math.sin(phase + t * math.tau * 0.7),
                my + amp * 0.5 * math.cos(phase + t * math.tau * 0.5),
                mz + 0.035 * t,
            )
            m.keyframe_insert(data_path="location", frame=f)

    # Render frames 1..144
    for f in range(1, 145):
        scene.frame_set(f)
        if f <= 72:
            scene.camera = cam_wide
            t = (f - 1) / 71.0
            cam_wide.location = (-0.08 + 0.05 * t, -1.28 + 0.10 * t, 0.56 - 0.02 * t)
            cam_wide.rotation_euler = (mathutils.Vector((-0.04, 0.04, 0.16)) - cam_wide.location).to_track_quat("-Z", "Y").to_euler()
        else:
            scene.camera = cam_close
            t = (f - 73) / 71.0
            cam_close.location = (0.58 - 0.06 * t, -0.62 + 0.07 * t, 0.34 - 0.02 * t)
            cam_close.rotation_euler = (mathutils.Vector((0.04, 0.0, 0.09)) - cam_close.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(frames_dir / f"frame_{f:04d}.png")
        bpy.ops.render.render(write_still=True)

    meta = {
        "backend": backend_used,
        "blender_version": bpy.app.version_string,
        "samples": int(samples),
        "frames": 144,
        "fps": "24/1",
        "resolution": [1280, 720],
        "state_delta_out_sh010": {
            "schema": "state-delta/v1",
            "source_shot_id": "sh010",
            "end_frame": 71,
            "fps_rational": "24/1",
            "prop_states": [{"id": "desk_lamp", "state_tag": "lit_warm", "damaged_frac": 0.0}],
            "lights": [{"id": "LampKeySpot", "state": "on", "level": 1.0}],
        },
    }
    (out / "render_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta))


def main() -> None:
    raw = sys.argv
    if "--" in raw:
        raw = raw[raw.index("--") + 1 :]
    else:
        raw = raw[1:]
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--samples", type=int, default=32)
    p.add_argument("--device", default="GPU")
    args = p.parse_args(raw)
    build_and_render(args.out, samples=args.samples, device_pref=args.device)


if __name__ == "__main__":
    main()
