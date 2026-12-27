"""Stylized medium builders (P06.4):

1. ``build_voxel_chunk`` — hidden-face culling + 2D per-slice greedy quad merging.
2. ``build_brick_assembly`` — exact metric brick geometry (8.0 mm pitch, 4.8 mm stud)
   with shared datablock instancing and ObjectInfo random tint variation.
3. ``build_gpv3_layer`` — strictly Blender 5.x GPv3 API (``bpy.data.grease_pencils``;
   zero GPv2 ``gpencil_data``/``strokes.new()`` and zero ``grease_pencils_v3`` symbols).
4. ``build_stylized_shader`` — ``cel`` (EEVEE ShaderToRGB + explicit Cycles fallback),
   ``watercolor`` (world-space paper grain + edge pooling), and ``clay`` (SSS +
   fingerprint micro-bump + on-2s seed shift).
"""

from __future__ import annotations

import math
from typing import Any, Callable, Sequence

# Exact metric brick dimensions (P06.4)
BRICK_PITCH_M = 0.008
BRICK_PLATE_H_M = 0.0032
BRICK_STUD_D_M = 0.0048
BRICK_STUD_H_M = 0.0017
BRICK_SEAM_GAP_M = 0.0001


# ------------------------------------------------------------------
# 1. Greedy-meshed voxels
# ------------------------------------------------------------------

def build_voxel_chunk(
    voxels: Any,
    *,
    voxel_size_m: float = 0.1,
    neighbor_occupied: Callable[[int, int, int], bool] | None = None,
    palette_size: int = 16,
    micro_bevel: bool = True,
    bpy: Any = None,
    name: str = "VoxelChunk",
) -> dict[str, Any]:
    """Build a greedy-meshed voxel chunk with hidden-face culling and half-texel palette UVs.

    Parameters
    ----------
    voxels:
        3D indexable ``[x][y][z]`` array/list of integer palette IDs (``0`` = empty),
        or dict mapping ``(x, y, z) -> palette_id``.
    """
    if voxel_size_m <= 0:
        raise ValueError("voxel_size_m must be positive")
    if palette_size < 1:
        raise ValueError("palette_size must be >= 1")

    if isinstance(voxels, dict):
        if not voxels:
            return {"vertices": [], "faces": [], "uvs": [], "normals": [], "quad_count": 0, "bevel": None}
        xs = [k[0] for k in voxels]
        ys = [k[1] for k in voxels]
        zs = [k[2] for k in voxels]
        nx, ny, nz = max(xs) + 1, max(ys) + 1, max(zs) + 1
        dims = (nx, ny, nz)

        def get_vox(x: int, y: int, z: int) -> int:
            if 0 <= x < nx and 0 <= y < ny and 0 <= z < nz:
                return int(voxels.get((x, y, z), 0))
            if neighbor_occupied is not None and neighbor_occupied(x, y, z):
                return 1
            return 0
    else:
        nx = len(voxels)
        ny = len(voxels[0]) if nx else 0
        nz = len(voxels[0][0]) if ny else 0
        dims = (nx, ny, nz)

        def get_vox(x: int, y: int, z: int) -> int:
            if 0 <= x < nx and 0 <= y < ny and 0 <= z < nz:
                return int(voxels[x][y][z])
            if neighbor_occupied is not None and neighbor_occupied(x, y, z):
                return 1
            return 0

    verts: list[list[float]] = []
    faces: list[list[int]] = []
    uvs: list[list[float]] = []
    normals: list[list[float]] = []

    def _palette_uv(val: int) -> list[list[float]]:
        idx = max(0, min(palette_size - 1, abs(val) - 1))
        u0 = (idx + 0.5) / palette_size
        return [[u0, 0.5], [u0, 0.5], [u0, 0.5], [u0, 0.5]]

    # Classic Mikola Lysenko greedy meshing across all 3 axes and 2 face directions.
    for axis in (0, 1, 2):
        u_axis = (axis + 1) % 3
        v_axis = (axis + 2) % 3
        x = [0, 0, 0]
        q = [0, 0, 0]
        q[axis] = 1
        dim_u = dims[u_axis]
        dim_v = dims[v_axis]
        dim_a = dims[axis]

        for x[axis] in range(-1, dim_a):
            mask: list[int] = [0] * (dim_u * dim_v)
            n = 0
            for x[v_axis] in range(dim_v):
                for x[u_axis] in range(dim_u):
                    a_val = get_vox(x[0], x[1], x[2]) if 0 <= x[axis] else (1 if (neighbor_occupied and neighbor_occupied(x[0], x[1], x[2])) else 0)
                    b_val = get_vox(x[0] + q[0], x[1] + q[1], x[2] + q[2])
                    a_occ = a_val != 0
                    b_occ = b_val != 0
                    if a_occ == b_occ:
                        mask[n] = 0
                    elif a_occ:
                        mask[n] = a_val
                    else:
                        mask[n] = -b_val
                    n += 1

            # Sweep mask and merge maximal axis-aligned rectangles of identical material/sign.
            n = 0
            for j in range(dim_v):
                i = 0
                while i < dim_u:
                    c = mask[n]
                    if c != 0:
                        w = 1
                        while i + w < dim_u and mask[n + w] == c:
                            w += 1
                        done = False
                        h = 1
                        while j + h < dim_v:
                            for k in range(w):
                                if mask[n + k + h * dim_u] != c:
                                    done = True
                                    break
                            if done:
                                break
                            h += 1

                        x[u_axis] = i
                        x[v_axis] = j
                        du = [0, 0, 0]
                        dv = [0, 0, 0]
                        du[u_axis] = w
                        dv[v_axis] = h
                        base_pos = [x[0] + q[0], x[1] + q[1], x[2] + q[2]]
                        corners = [
                            [base_pos[m] * voxel_size_m for m in range(3)],
                            [(base_pos[m] + du[m]) * voxel_size_m for m in range(3)],
                            [(base_pos[m] + du[m] + dv[m]) * voxel_size_m for m in range(3)],
                            [(base_pos[m] + dv[m]) * voxel_size_m for m in range(3)],
                        ]
                        normal = [0.0, 0.0, 0.0]
                        normal[axis] = 1.0 if c > 0 else -1.0
                        if c < 0:
                            corners = [corners[0], corners[3], corners[2], corners[1]]
                        vi0 = len(verts)
                        verts.extend(corners)
                        faces.append([vi0, vi0 + 1, vi0 + 2, vi0 + 3])
                        uvs.extend(_palette_uv(c))
                        normals.append(normal)

                        for l_idx in range(h):
                            for k_idx in range(w):
                                mask[n + k_idx + l_idx * dim_u] = 0
                        i += w
                        n += w
                    else:
                        i += 1
                        n += 1

    bevel_spec = (
        {"type": "BEVEL", "width": 0.02 * voxel_size_m, "segments": 1}
        if micro_bevel
        else None
    )
    result: dict[str, Any] = {
        "name": name,
        "vertices": verts,
        "faces": faces,
        "uvs": uvs,
        "normals": normals,
        "quad_count": len(faces),
        "voxel_size_m": float(voxel_size_m),
        "bevel": bevel_spec,
    }
    if bpy is not None:
        me = bpy.data.meshes.new(name)
        me.from_pydata(verts, [], faces)
        if uvs and hasattr(me, "uv_layers"):
            uv_layer = me.uv_layers.new(name="UVMap")
            for loop_idx, uv in enumerate(uvs[: len(me.loops)]):
                uv_layer.data[loop_idx].uv = uv
        me.update()
        obj = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(obj)
        if micro_bevel:
            bm = obj.modifiers.new("VoxelMicroBevel", "BEVEL")
            bm.width = 0.02 * voxel_size_m
            bm.segments = 1
        result["object"] = obj
    return result


# ------------------------------------------------------------------
# 2. Dimensioned instanced bricks
# ------------------------------------------------------------------

def _brick_sku_geometry(studs_x: int, studs_y: int, plates_z: int) -> dict[str, Any]:
    """Generate exact metric dimensions and stud centers for one brick SKU."""
    w = studs_x * BRICK_PITCH_M - BRICK_SEAM_GAP_M
    d = studs_y * BRICK_PITCH_M - BRICK_SEAM_GAP_M
    h = plates_z * BRICK_PLATE_H_M
    stud_r = BRICK_STUD_D_M * 0.5
    stud_centers = []
    for ix in range(studs_x):
        for iy in range(studs_y):
            cx = (ix + 0.5) * BRICK_PITCH_M
            cy = (iy + 0.5) * BRICK_PITCH_M
            stud_centers.append([cx, cy, h])
    return {
        "sku": f"brick_{studs_x}x{studs_y}x{plates_z}",
        "studs_x": studs_x,
        "studs_y": studs_y,
        "plates_z": plates_z,
        "body_size_m": [round(w, 6), round(d, 6), round(h, 6)],
        "pitch_m": BRICK_PITCH_M,
        "plate_h_m": BRICK_PLATE_H_M,
        "stud_diameter_m": BRICK_STUD_D_M,
        "stud_radius_m": stud_r,
        "stud_height_m": BRICK_STUD_H_M,
        "seam_gap_m": BRICK_SEAM_GAP_M,
        "stud_centers_m": stud_centers,
    }


def build_brick_assembly(
    bricks: Sequence[dict[str, Any]],
    *,
    bpy: Any = None,
    name: str = "BrickAssembly",
) -> dict[str, Any]:
    """Build a metric brick assembly with shared datablock instancing per SKU.

    Each brick entry: ``{studs_x, studs_y, plates_z, grid_pos: [gx, gy, gz], color: [r, g, b]}``.
    """
    skus: dict[str, dict[str, Any]] = {}
    instances: list[dict[str, Any]] = []
    for idx, spec in enumerate(bricks):
        sx = int(spec.get("studs_x", 2))
        sy = int(spec.get("studs_y", 4))
        pz = int(spec.get("plates_z", 3))
        if sx < 1 or sy < 1 or pz < 1:
            raise ValueError("Brick dimensions must be positive integers")
        sku_key = f"brick_{sx}x{sy}x{pz}"
        if sku_key not in skus:
            skus[sku_key] = _brick_sku_geometry(sx, sy, pz)
        gx, gy, gz = spec.get("grid_pos", [0, 0, 0])
        loc = [gx * BRICK_PITCH_M, gy * BRICK_PITCH_M, gz * BRICK_PLATE_H_M]
        instances.append(
            {
                "name": f"{name}_{idx:04d}",
                "sku": sku_key,
                "location_m": loc,
                "color": list(spec.get("color", [0.8, 0.2, 0.2])),
                "shared_datablock": sku_key,
            }
        )

    out: dict[str, Any] = {
        "name": name,
        "pitch_m": BRICK_PITCH_M,
        "plate_h_m": BRICK_PLATE_H_M,
        "stud_diameter_m": BRICK_STUD_D_M,
        "seam_gap_m": BRICK_SEAM_GAP_M,
        "skus": skus,
        "instances": instances,
        "unique_datablocks": len(skus),
        "shader_tint_variation": "ShaderNodeObjectInfo -> Random -> Hue/Sat/ColorRamp",
    }

    if bpy is not None:
        import bmesh
        from mathutils import Vector

        sku_meshes: dict[str, Any] = {}
        for sku_key, sku in skus.items():
            bm = bmesh.new()
            bx, by, bz = sku["body_size_m"]
            bmesh.ops.create_cube(bm, size=1.0)
            bmesh.ops.scale(bm, vec=Vector((bx, by, bz)), verts=bm.verts)
            bmesh.ops.translate(bm, vec=Vector((bx * 0.5 + BRICK_SEAM_GAP_M * 0.5, by * 0.5 + BRICK_SEAM_GAP_M * 0.5, bz * 0.5)), verts=bm.verts)
            for cx, cy, cz in sku["stud_centers_m"]:
                res = bmesh.ops.create_cone(
                    bm,
                    cap_ends=True,
                    segments=16,
                    radius1=BRICK_STUD_D_M * 0.5,
                    radius2=BRICK_STUD_D_M * 0.5,
                    depth=BRICK_STUD_H_M,
                )
                bmesh.ops.translate(bm, vec=Vector((cx, cy, cz + BRICK_STUD_H_M * 0.5)), verts=res["verts"])
            me = bpy.data.meshes.new(sku_key)
            bm.to_mesh(me)
            bm.free()

            mat = bpy.data.materials.new(f"Mat_{sku_key}")
            mat.use_nodes = True
            nt = mat.node_tree
            bs = nt.nodes.get("Principled BSDF")
            info = nt.nodes.new("ShaderNodeObjectInfo")
            ramp = nt.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].color = (0.92, 0.92, 0.92, 1.0)
            ramp.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
            nt.links.new(info.outputs["Random"], ramp.inputs["Fac"])
            if bs is not None:
                nt.links.new(ramp.outputs["Color"], bs.inputs["Base Color"])
            me.materials.append(mat)
            sku_meshes[sku_key] = me

        objs = []
        for inst in instances:
            ob = bpy.data.objects.new(inst["name"], sku_meshes[inst["sku"]])
            ob.location = inst["location_m"]
            bpy.context.scene.collection.objects.link(ob)
            objs.append(ob)
        out["objects"] = objs

    return out


# ------------------------------------------------------------------
# 3. Blender 5.x GPv3 2D/2.5D layer builder
# ------------------------------------------------------------------

def build_exposure_table(
    total_frames: int,
    *,
    cadence: int = 2,
    frame_start: int = 1,
    replacements: dict[int, str] | None = None,
) -> list[dict[str, Any]]:
    """Generate an on-1s / on-2s / on-3s exposure table with optional replacement switches."""
    if cadence not in (1, 2, 3):
        raise ValueError("cadence must be 1 (on-1s), 2 (on-2s), or 3 (on-3s)")
    if total_frames < 1:
        raise ValueError("total_frames must be >= 1")
    table: list[dict[str, Any]] = []
    rep = replacements or {}
    for offset in range(0, total_frames, cadence):
        frame_num = frame_start + offset
        table.append(
            {
                "frame": frame_num,
                "hold_frames": min(cadence, total_frames - offset),
                "replacement": rep.get(frame_num),
            }
        )
    return table


def build_gpv3_layer(
    bpy: Any,
    name: str,
    *,
    layer_name: str = "Lines",
    strokes: Sequence[dict[str, Any]] = (),
    cadence: int = 2,
    total_frames: int = 1,
    frame_start: int = 1,
    replacements: dict[int, str] | None = None,
    lineart_source: Any = None,
    depth_occluded: bool = True,
) -> dict[str, Any]:
    """Create a Blender 5.x GPv3 object strictly using ``bpy.data.grease_pencils``.

    Never uses removed GPv2 APIs or nonexistent ``grease_pencils_v3``.
    """
    exposures = build_exposure_table(
        total_frames,
        cadence=cadence,
        frame_start=frame_start,
        replacements=replacements,
    )
    gp = bpy.data.grease_pencils.new(name)
    obj = bpy.data.objects.new(name, gp)
    obj.show_in_front = not depth_occluded
    bpy.context.scene.collection.objects.link(obj)

    layer = gp.layers.new(layer_name)
    created_frames = []
    for entry in exposures:
        frame = layer.frames.new(entry["frame"])
        drawing = frame.drawing
        frame_strokes = list(strokes)
        if frame_strokes:
            lengths = [len(s["points"]) for s in frame_strokes if s.get("points")]
            if lengths:
                drawing.add_strokes(lengths)
                # Write per-point position/radius/opacity attributes via GPv3 API.
                pt_idx = 0
                pos_attr = drawing.attributes.get("position")
                rad_attr = drawing.attributes.get("radius")
                if rad_attr is None and hasattr(drawing.attributes, "new"):
                    rad_attr = drawing.attributes.new("radius", "FLOAT", "POINT")
                op_attr = drawing.attributes.get("opacity")
                if op_attr is None and hasattr(drawing.attributes, "new"):
                    op_attr = drawing.attributes.new("opacity", "FLOAT", "POINT")
                for s in frame_strokes:
                    pts = s.get("points") or []
                    radius = float(s.get("radius", 0.005))
                    opacity = float(s.get("opacity", 1.0))
                    for pt in pts:
                        if pos_attr is not None:
                            pos_attr.data[pt_idx].vector = pt
                        if rad_attr is not None:
                            rad_attr.data[pt_idx].value = radius
                        if op_attr is not None:
                            op_attr.data[pt_idx].value = opacity
                        pt_idx += 1
        created_frames.append(entry["frame"])

    lineart_attached = False
    if lineart_source is not None:
        mod = obj.modifiers.new("LineArt", "LINEART")
        mod.source_type = "OBJECT"
        mod.source_object = lineart_source
        lineart_attached = True

    return {
        "object": obj,
        "data": gp,
        "api": "grease_pencils",
        "layer": layer_name,
        "cadence": cadence,
        "frames": created_frames,
        "exposure_table": exposures,
        "lineart_attached": lineart_attached,
        "depth_occluded": bool(depth_occluded),
    }


# ------------------------------------------------------------------
# 4. Cel / Watercolor / Clay stop-motion shaders
# ------------------------------------------------------------------

def build_stylized_shader(
    bpy: Any,
    name: str,
    style: str,
    *,
    engine: str = "BLENDER_EEVEE",
    base_color: tuple[float, float, float] = (0.8, 0.35, 0.25),
    shadow_color: tuple[float, float, float] = (0.28, 0.14, 0.22),
    outline_color: tuple[float, float, float] = (0.04, 0.03, 0.05),
    frame: int = 1,
    cadence: int = 2,
) -> dict[str, Any]:
    """Build a stylized shader graph for ``cel``, ``watercolor``, or ``clay``.

    Under Cycles, ``cel`` uses an explicit OSL-free fallback (no ``ShaderNodeShaderToRGB``)
    built from ``NEW_GEOMETRY`` normal + ``DOT_PRODUCT`` light approximation + constant ramp.
    """
    if style not in ("cel", "watercolor", "clay"):
        raise ValueError(f"Unsupported stylized shader style: {style!r}")
    is_cycles = str(engine).upper() == "CYCLES"

    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")

    if style == "cel":
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.interpolation = "CONSTANT"
        ramp.color_ramp.elements[0].position = 0.0
        ramp.color_ramp.elements[0].color = (*shadow_color, 1.0)
        ramp.color_ramp.elements[1].position = 0.45
        ramp.color_ramp.elements[1].color = (*base_color, 1.0)

        if not is_cycles:
            # EEVEE path: ShaderToRGB -> constant ColorRamp -> Emission
            diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
            diff.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
            s2r = nt.nodes.new("ShaderNodeShaderToRGB")
            nt.links.new(diff.outputs["BSDF"], s2r.inputs["Shader"])
            nt.links.new(s2r.outputs["Color"], ramp.inputs["Fac"])
            mode = "eevee_shader_to_rgb"
        else:
            # Cycles fallback: OSL-free normal dot key-direction + AO ramp (no ShaderToRGB).
            geom = nt.nodes.new("ShaderNodeNewGeometry")
            vec_math = nt.nodes.new("ShaderNodeVectorMath")
            vec_math.operation = "DOT_PRODUCT"
            vec_math.inputs[1].default_value = (0.577, -0.577, 0.577)
            nt.links.new(geom.outputs["Normal"], vec_math.inputs[0])
            remap = nt.nodes.new("ShaderNodeMapRange")
            remap.inputs["From Min"].default_value = -1.0
            remap.inputs["From Max"].default_value = 1.0
            remap.inputs["To Min"].default_value = 0.0
            remap.inputs["To Max"].default_value = 1.0
            nt.links.new(vec_math.outputs["Value"], remap.inputs["Value"])
            nt.links.new(remap.outputs["Result"], ramp.inputs["Fac"])
            mode = "cycles_dot_product_fallback"

        emit = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(ramp.outputs["Color"], emit.inputs["Color"])
        # Ink outline rim via LayerWeight fresnel blend.
        lw = nt.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.35
        ink = nt.nodes.new("ShaderNodeValToRGB")
        ink.color_ramp.interpolation = "CONSTANT"
        ink.color_ramp.elements[0].position = 0.0
        ink.color_ramp.elements[0].color = (0.0, 0.0, 0.0, 1.0)
        ink.color_ramp.elements[1].position = 0.82
        ink.color_ramp.elements[1].color = (1.0, 1.0, 1.0, 1.0)
        nt.links.new(lw.outputs["Facing"], ink.inputs["Fac"])
        ink_emit = nt.nodes.new("ShaderNodeEmission")
        ink_emit.inputs["Color"].default_value = (*outline_color, 1.0)
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(ink.outputs["Color"], mix.inputs["Fac"])
        nt.links.new(emit.outputs["Emission"], mix.inputs[1])
        nt.links.new(ink_emit.outputs["Emission"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    elif style == "watercolor":
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        paper = nt.nodes.new("ShaderNodeTexNoise")
        paper.inputs["Scale"].default_value = 48.0
        paper.inputs["Detail"].default_value = 6.0
        nt.links.new(tex_coord.outputs["Object"], paper.inputs["Vector"])

        gran = nt.nodes.new("ShaderNodeTexNoise")
        gran.inputs["Scale"].default_value = 12.0
        nt.links.new(tex_coord.outputs["Object"], gran.inputs["Vector"])

        lw = nt.nodes.new("ShaderNodeLayerWeight")
        lw.inputs["Blend"].default_value = 0.3
        edge_ramp = nt.nodes.new("ShaderNodeValToRGB")
        edge_ramp.color_ramp.elements[0].color = (*base_color, 1.0)
        edge_ramp.color_ramp.elements[1].color = (base_color[0] * 0.55, base_color[1] * 0.55, base_color[2] * 0.6, 1.0)
        nt.links.new(lw.outputs["Fresnel"], edge_ramp.inputs["Fac"])

        gran_mix = nt.nodes.new("ShaderNodeMix")
        gran_mix.data_type = "RGBA"
        gran_mix.blend_type = "MULTIPLY"
        gran_mix.inputs["Factor"].default_value = 0.25
        nt.links.new(edge_ramp.outputs["Color"], gran_mix.inputs["A"])
        nt.links.new(gran.outputs["Fac"], gran_mix.inputs["B"])

        gran_rough = nt.nodes.new("ShaderNodeMapRange")
        gran_rough.inputs["To Min"].default_value = 0.80
        gran_rough.inputs["To Max"].default_value = 0.96
        nt.links.new(gran.outputs["Fac"], gran_rough.inputs["Value"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.08
        nt.links.new(paper.outputs["Fac"], bump.inputs["Height"])

        bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(gran_rough.outputs["Result"], bs.inputs["Roughness"])
        nt.links.new(gran_mix.outputs["Result"], bs.inputs["Base Color"])
        nt.links.new(bump.outputs["Normal"], bs.inputs["Normal"])
        nt.links.new(bs.outputs["BSDF"], out.inputs["Surface"])
        mode = "watercolor_paper_pooling"

    else:  # clay
        seed = float((int(frame) // max(1, int(cadence))) * 17)
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        mapping = nt.nodes.new("ShaderNodeMapping")
        mapping.inputs["Location"].default_value = (seed * 0.13, seed * 0.29, seed * 0.07)
        nt.links.new(tex_coord.outputs["Object"], mapping.inputs["Vector"])

        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 180.0
        noise.inputs["Detail"].default_value = 8.0
        nt.links.new(mapping.outputs["Vector"], noise.inputs["Vector"])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.15
        nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])

        bs = nt.nodes.new("ShaderNodeBsdfPrincipled")
        bs.inputs["Base Color"].default_value = (*base_color, 1.0)
        bs.inputs["Roughness"].default_value = 0.68
        if "Subsurface Weight" in bs.inputs:
            bs.inputs["Subsurface Weight"].default_value = 0.25
        nt.links.new(bump.outputs["Normal"], bs.inputs["Normal"])
        nt.links.new(bs.outputs["BSDF"], out.inputs["Surface"])
        mode = "clay_stop_motion"

    return {
        "material": mat,
        "style": style,
        "engine": str(engine),
        "mode": mode,
        "uses_shader_to_rgb": (style == "cel" and not is_cycles),
    }
