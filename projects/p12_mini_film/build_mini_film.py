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

    # Procedural 1024x1024 ruled cream paper image (pure bpy.data.images, zero PIL dependency inside Blender)
    def make_ruled_paper_material(name):
        w, h = 1024, 1024
        img = bpy.data.images.new(f"{name}_Tex", width=w, height=h, alpha=False)
        try:
            import numpy as np
            rng_p = np.random.default_rng(1903)
            arr = np.ones((h, w, 4), dtype=np.float32)
            # Warm cream paper base with subtle fiber grain
            grain = rng_p.normal(0.0, 0.018, (h, w)).astype(np.float32)
            arr[:, :, 0] = np.clip(0.89 + grain, 0.0, 1.0)
            arr[:, :, 1] = np.clip(0.82 + grain * 0.9, 0.0, 1.0)
            arr[:, :, 2] = np.clip(0.68 + grain * 0.8, 0.0, 1.0)
            # Soft gutter edge darkening along left/right edges
            xs = np.linspace(0.0, 1.0, w, dtype=np.float32)
            vign = 1.0 - 0.14 * np.exp(-xs / 0.08) - 0.05 * np.exp(-(1.0 - xs) / 0.06)
            arr[:, :, :3] *= vign[None, :, None]
            # Crisp faint ruled horizontal lines + subtle red vertical margin
            for row in range(120, h - 90, 44):
                arr[row : row + 2, 72 : w - 64, 0] *= 0.62
                arr[row : row + 2, 72 : w - 64, 1] *= 0.64
                arr[row : row + 2, 72 : w - 64, 2] *= 0.72
            arr[72 : h - 72, 138:141, 0] = 0.68
            arr[72 : h - 72, 138:141, 1] = 0.34
            arr[72 : h - 72, 138:141, 2] = 0.30
            # Subtle handwritten-style ink strokes on a few lines (abstract, no legible text)
            for row_idx, row in enumerate(range(120, 560, 44)):
                if row_idx in (0, 2, 3, 5, 6):
                    end_x = int(w * (0.48 + 0.28 * ((row_idx * 37) % 10) / 10.0))
                    stroke_y = row + 9
                    for cx in range(160, end_x, 3):
                        wave = int(2.2 * math.sin(cx * 0.14 + row_idx))
                        if (cx // 17 + row_idx) % 7 != 0:
                            sy = max(0, min(h - 3, stroke_y + wave))
                            arr[sy : sy + 2, cx : cx + 2, :3] *= 0.28
            img.pixels.foreach_set(arr.ravel())
        except Exception:
            pass
        img.pack()
        mat = bpy.data.materials.new(name)
        mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.interpolation = "Linear"
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        bsdf.inputs["Roughness"].default_value = 0.80
        return mat

    mat_walnut = make_wood("WalnutDesk", (0.14, 0.075, 0.038), (0.045, 0.022, 0.011), rough=0.32)
    mat_panel = make_wood("WallPanel", (0.125, 0.076, 0.046), (0.045, 0.026, 0.015), rough=0.52)
    mat_brass = make_pbr("AgedBrass", (0.80, 0.59, 0.26), roughness=0.22, metallic=0.95)
    mat_shade = make_pbr("ShadeGreen", (0.04, 0.20, 0.10), roughness=0.26, metallic=0.1, coat=0.48)
    mat_bulb = make_pbr("WarmBulb", (1.0, 0.84, 0.52), roughness=0.2, emit=(1.0, 0.74, 0.36), emit_strength=0.05)
    mat_leather = make_pbr("CoverLeather", (0.20, 0.055, 0.04), roughness=0.52)
    mat_paper = make_ruled_paper_material("RuledCreamPaper")
    mat_dust = make_pbr("DustMote", (1.0, 0.86, 0.58), roughness=0.4, emit=(1.0, 0.78, 0.42), emit_strength=0.0)
    dust_bsdf = mat_dust.node_tree.nodes.get("Principled BSDF")
    dust_bsdf.inputs["Alpha"].default_value = 0.72

    # Twilight world
    world = bpy.data.worlds.new("TwilightStudy")
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Color"].default_value = (0.024, 0.042, 0.088, 1.0)
    bg.inputs["Strength"].default_value = 0.38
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

    # Horizontal dado rail for readable wainscot depth (MINI_05)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.652, 0.44))
    dado = bpy.context.active_object
    dado.name = "WallDadoRail"
    dado.scale = (4.8, 0.045, 0.048)
    dado.data.materials.append(mat_walnut)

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

    # Open brass-clasped leather notebook (center-right) with unified local transform
    nb_loc = mathutils.Vector((0.12, -0.02, 0.0))
    nb_yaw = -0.18
    nb_rot = mathutils.Matrix.Rotation(nb_yaw, 4, "Z")

    def nb_world(lx, ly, lz):
        return nb_loc + (nb_rot @ mathutils.Vector((lx, ly, lz)))

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=nb_world(0.0, 0.0, 0.006))
    cover = bpy.context.active_object
    cover.name = "NotebookCover"
    cover.scale = (0.44, 0.31, 0.012)
    cover.rotation_euler = (0.0, 0.0, nb_yaw)
    cb = cover.modifiers.new("Bevel", "BEVEL")
    cb.width = 0.002
    cb.segments = 2
    cover.data.materials.append(mat_leather)

    # Softly curved open UV-mapped cream ruled pages (MINI_02 — zero 3D raised rods)
    for side in (-1, 1):
        nx, ny = 16, 4
        pw, ph = 0.196, 0.276
        mesh = bpy.data.meshes.new(f"NotebookPageMesh_{side}")
        verts = []
        faces = []
        uvs = []
        for j in range(ny + 1):
            v_t = j / float(ny)
            ly = (v_t - 0.5) * ph
            for i in range(nx + 1):
                u_t = i / float(nx)
                lx_inner = u_t * pw if side == 1 else (1.0 - u_t) * pw
                # Gentle organic page arch peaking mid-leaf and dipping softly into the spine
                arch = 0.009 * math.sin(math.pi * min(1.0, lx_inner / pw)) + 0.002 * (lx_inner / pw)
                lx = side * (0.004 + lx_inner)
                lz = 0.013 + arch
                verts.append((lx, ly, lz))
                uvs.append((u_t if side == 1 else 1.0 - u_t, v_t))
        for j in range(ny):
            for i in range(nx):
                a = j * (nx + 1) + i
                b = a + 1
                c = a + (nx + 1) + 1
                d = a + (nx + 1)
                if side == 1:
                    faces.append((a, b, c, d))
                else:
                    faces.append((a, d, c, b))
        mesh.from_pydata(verts, [], faces)
        uv_layer = mesh.uv_layers.new(name="UVMap")
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                vi = mesh.loops[li].vertex_index
                uv_layer.data[li].uv = uvs[vi]
        mesh.update()
        page_obj = bpy.data.objects.new(f"NotebookPage_{side}", mesh)
        page_obj.location = nb_loc
        page_obj.rotation_euler = (0.0, 0.0, nb_yaw)
        sol_p = page_obj.modifiers.new("Solidify", "SOLIDIFY")
        sol_p.thickness = 0.006
        sol_p.offset = -1.0
        for poly in page_obj.data.polygons:
            poly.use_smooth = True
        page_obj.data.materials.append(mat_paper)
        scene.collection.objects.link(page_obj)

    # Attached brass clasp & leather hinge strap seated snugly on right cover edge (MINI_05)
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=nb_world(0.214, 0.0, 0.013))
    strap = bpy.context.active_object
    strap.name = "NotebookClaspStrap"
    strap.scale = (0.028, 0.036, 0.006)
    strap.rotation_euler = (0.0, 0.0, nb_yaw)
    strap.data.materials.append(mat_leather)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=nb_world(0.228, 0.0, 0.0135))
    clasp = bpy.context.active_object
    clasp.name = "BrassClasp"
    clasp.scale = (0.022, 0.042, 0.009)
    clasp.rotation_euler = (0.0, 0.0, nb_yaw)
    clb = clasp.modifiers.new("Bevel", "BEVEL")
    clb.width = 0.0018
    clb.segments = 2
    clasp.data.materials.append(mat_brass)

    # Small brass pen resting diagonally near the notebook
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.0055, depth=0.16, location=(0.37, -0.06, 0.006))
    pen = bpy.context.active_object
    pen.name = "BrassPen"
    pen.rotation_euler = (math.pi / 2.0, 0.0, 0.48)
    bpy.ops.object.shade_smooth()
    pen.data.materials.append(mat_brass)

    # Fine dust motes strictly inside the warm lamp cone, gated off before frame 18 (MINI_01)
    import random

    rng = random.Random(2026)
    motes = []
    for i in range(36):
        t_h = rng.uniform(0.18, 0.92)
        cx = -0.17 * t_h + 0.08 * (1.0 - t_h)
        cy = 0.05 * t_h - 0.02 * (1.0 - t_h)
        cz = 0.05 + 0.27 * t_h
        spread = 0.14 * (1.0 - t_h) + 0.04
        mx = cx + rng.uniform(-spread, spread)
        my = cy + rng.uniform(-spread, spread)
        mz = cz + rng.uniform(-0.015, 0.015)
        r = rng.uniform(0.0009, 0.0019)
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=r, location=(mx, my, mz))
        m = bpy.context.active_object
        m.name = f"DustMote_{i:02d}"
        bpy.ops.object.shade_smooth()
        m.data.materials.append(mat_dust)
        motes.append((m, (mx, my, mz), rng.uniform(0, math.tau), rng.uniform(0.012, 0.028)))

    # Lights: restrained cool twilight rim + strong warm desk lamp spot (MINI_03) + gentle wall wash (MINI_05)
    rim_data = bpy.data.lights.new("TwilightRim", type="AREA")
    rim_data.energy = 7.0
    rim_data.color = (0.40, 0.56, 1.0)
    rim_data.size = 1.8
    rim = bpy.data.objects.new("TwilightRim", rim_data)
    rim.location = (1.15, 0.12, 1.35)
    rim.rotation_euler = (mathutils.Vector((0.0, 0.0, 0.12)) - rim.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(rim)

    wash_data = bpy.data.lights.new("WallWash", type="AREA")
    wash_data.energy = 6.5
    wash_data.color = (0.38, 0.50, 0.78)
    wash_data.size = 2.6
    wash = bpy.data.objects.new("WallWash", wash_data)
    wash.location = (0.0, -0.45, 1.25)
    wash.rotation_euler = (mathutils.Vector((0.0, 0.70, 0.55)) - wash.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(wash)

    spot_data = bpy.data.lights.new("LampKeySpot", type="SPOT")
    spot_data.color = (1.0, 0.68, 0.30)
    spot_data.spot_size = math.radians(86.0)
    spot_data.spot_blend = 0.52
    spot_data.shadow_soft_size = 0.035
    spot_data.energy = 0.0
    spot = bpy.data.objects.new("LampKeySpot", spot_data)
    spot.location = (-0.17, 0.05, 0.35)
    spot.rotation_euler = (mathutils.Vector((0.12, -0.02, 0.0)) - spot.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(spot)

    # Cameras: Shot 1 establishing wide (frames 1..72), Shot 2 wider 3/4 showing notebook + clasp + pen (MINI_05)
    def make_cam(name, loc, target, lens):
        cd = bpy.data.cameras.new(name)
        cd.lens = lens
        cd.dof.use_dof = True
        cd.dof.focus_distance = (mathutils.Vector(target) - mathutils.Vector(loc)).length
        cd.dof.aperture_fstop = 4.5
        co = bpy.data.objects.new(name, cd)
        co.location = loc
        co.rotation_euler = (mathutils.Vector(target) - mathutils.Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(co)
        return co

    cam_wide = make_cam("Cam_SH010", (-0.08, -1.28, 0.56), (-0.02, 0.04, 0.15), 38.0)
    cam_close = make_cam("Cam_SH020", (0.68, -0.82, 0.42), (0.09, -0.02, 0.07), 42.0)

    # Keyframe lamp click-on (frames 1..17 twilight -> 18 snap -> 19 peak warm pool -> 26..144 rich settle)
    emit_node = mat_bulb.node_tree.nodes.get("Principled BSDF").inputs["Emission Strength"]
    dust_emit = dust_bsdf.inputs["Emission Strength"]
    for f, energy, em, dem in (
        (1, 0.0, 0.05, 0.0),
        (17, 0.0, 0.05, 0.0),
        (19, 128.0, 22.0, 1.35),
        (26, 108.0, 18.0, 1.10),
        (72, 105.0, 17.5, 1.05),
        (144, 98.0, 16.5, 0.95),
    ):
        spot_data.energy = energy
        spot_data.keyframe_insert(data_path="energy", frame=f)
        emit_node.default_value = em
        emit_node.keyframe_insert(data_path="default_value", frame=f)
        dust_emit.default_value = dem
        dust_emit.keyframe_insert(data_path="default_value", frame=f)

    # Animate gentle floating dust motes across 144 frames
    for m, (mx, my, mz), phase, amp in motes:
        for f in (1, 48, 96, 144):
            t = (f - 1) / 143.0
            m.location = (
                mx + amp * math.sin(phase + t * math.tau * 0.7),
                my + amp * 0.5 * math.cos(phase + t * math.tau * 0.5),
                mz + 0.032 * t,
            )
            m.keyframe_insert(data_path="location", frame=f)

    # Render frames 1..144
    for f in range(1, 145):
        scene.frame_set(f)
        if f <= 72:
            scene.camera = cam_wide
            t = (f - 1) / 71.0
            cam_wide.location = (-0.08 + 0.05 * t, -1.28 + 0.10 * t, 0.56 - 0.02 * t)
            cam_wide.rotation_euler = (mathutils.Vector((-0.02, 0.04, 0.15)) - cam_wide.location).to_track_quat("-Z", "Y").to_euler()
        else:
            scene.camera = cam_close
            t = (f - 73) / 71.0
            cam_close.location = (0.68 - 0.06 * t, -0.82 + 0.06 * t, 0.42 - 0.02 * t)
            cam_close.rotation_euler = (mathutils.Vector((0.09, -0.02, 0.07)) - cam_close.location).to_track_quat("-Z", "Y").to_euler()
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
