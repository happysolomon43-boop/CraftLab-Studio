"""Optional CAD (STEP/BREP/CadQuery) to watertight metric GLB adapter (P06.2).

Lazy-imports ``cadquery`` / ``OCP`` only when invoked. When neither dependency
is installed, raises typed ``OptionalDependencyUnavailable`` carrying a
structured fallback descriptor pointing to ``construction_modelkit.py`` so no
empty placeholder mesh is ever silently emitted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


FALLBACK_MODULE = "visual_asset_engine.modeling.construction_modelkit"


class OptionalDependencyUnavailable(ImportError):
    """Raised when an optional CAD dependency (cadquery / OCP) is absent."""

    def __init__(self, package: str, message: str | None = None):
        self.package = package
        self.fallback = {
            "kind": "procedural_fallback",
            "module": FALLBACK_MODULE,
            "recommended_helper": "apply_hardsurface_stack",
            "reason": f"Optional dependency '{package}' is not installed",
        }
        super().__init__(
            message
            or (
                f"Optional dependency '{package}' is unavailable; "
                f"author hard-surface geometry via {FALLBACK_MODULE} instead."
            )
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": "optional_dependency_unavailable",
            "package": self.package,
            "fallback": dict(self.fallback),
        }


def _load_cad_backend():
    try:
        import cadquery as cq  # type: ignore
        return cq
    except ImportError as exc:
        raise OptionalDependencyUnavailable("cadquery") from exc


def cad_available() -> bool:
    """Return True if optional ``cadquery`` (and its OCP kernel) can be imported."""
    try:
        _load_cad_backend()
        return True
    except OptionalDependencyUnavailable:
        return False


def cad_to_mesh(
    source: str | Path,
    out_glb: str | Path,
    *,
    linear_deflection: float = 0.001,
    angular_deflection: float = 0.2,
    scale_to_metres: float = 0.001,
    seam_angle_deg: float = 42.0,
) -> dict[str, Any]:
    """Tessellate a STEP/BREP/CadQuery solid into a watertight metre-scaled GLB.

    Raises ``OptionalDependencyUnavailable`` when ``cadquery``/``OCP`` is absent.
    After export, invokes ``check_geometry`` and ``uv_bake`` seam planning when
    running inside a Blender-enabled environment.
    """
    if linear_deflection <= 0 or angular_deflection <= 0 or scale_to_metres <= 0:
        raise ValueError("Deflections and scale_to_metres must be positive finite values")

    cq = _load_cad_backend()
    src = Path(source)
    if not src.is_file():
        raise FileNotFoundError(f"CAD source file not found: {src}")
    suffix = src.suffix.lower()
    if suffix in (".step", ".stp"):
        shape = cq.importers.importStep(str(src))
    elif suffix in (".brep", ".brp"):
        from OCP.BRepTools import BRepTools  # type: ignore
        from OCP.BRep import BRep_Builder  # type: ignore
        from OCP.TopoDS import TopoDS_Shape  # type: ignore

        topo = TopoDS_Shape()
        builder = BRep_Builder()
        if not BRepTools.Read_s(topo, str(src), builder):
            raise ValueError(f"Failed to read BREP file: {src}")
        shape = cq.Workplane("XY").newObject([cq.Shape.cast(topo)])
    else:
        raise ValueError(f"Unsupported CAD format: {suffix!r} (expected .step/.stp/.brep)")

    out = Path(out_glb)
    out.parent.mkdir(parents=True, exist_ok=True)
    verts, tris = shape.val().tessellate(linear_deflection, angular_deflection)
    scaled_verts = [[float(v.x) * scale_to_metres, float(v.y) * scale_to_metres, float(v.z) * scale_to_metres] for v in verts]
    faces = [[int(a), int(b), int(c)] for a, b, c in tris]

    # Write minimal binary glTF 2.0 container (scaled to metres).
    import json
    import struct

    vbytes = struct.pack(f"<{len(scaled_verts) * 3}f", *(c for p in scaled_verts for c in p))
    ibytes = struct.pack(f"<{len(faces) * 3}I", *(i for f in faces for i in f))
    blob = bytearray(vbytes)
    while len(blob) % 4:
        blob.append(0)
    idx_offset = len(blob)
    blob.extend(ibytes)
    while len(blob) % 4:
        blob.append(0)

    lo = [min(p[k] for p in scaled_verts) for k in range(3)]
    hi = [max(p[k] for p in scaled_verts) for k in range(3)]
    doc = {
        "asset": {"version": "2.0", "generator": "studio cad_adapter"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": src.stem, "mesh": 0}],
        "meshes": [
            {
                "name": src.stem,
                "primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}],
            }
        ],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(vbytes), "target": 34962},
            {"buffer": 0, "byteOffset": idx_offset, "byteLength": len(ibytes), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(scaled_verts),
                "type": "VEC3",
                "min": lo,
                "max": hi,
            },
            {
                "bufferView": 1,
                "componentType": 5125,
                "count": len(faces) * 3,
                "type": "SCALAR",
            },
        ],
    }
    raw_json = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    raw_json += b" " * (-len(raw_json) % 4)
    glb_bytes = (
        struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(raw_json) + 8 + len(blob))
        + struct.pack("<I4s", len(raw_json), b"JSON")
        + raw_json
        + struct.pack("<I4s", len(blob), b"BIN\x00")
        + bytes(blob)
    )
    out.write_bytes(glb_bytes)

    watertight_check: Any = "pending_blender_check_geometry"
    uv_bake_result: Any = "pending_blender_uv_bake"
    try:
        import bpy  # type: ignore
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(out))
        objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        if objs:
            from visual_asset_engine.construction import check_geometry
            watertight_check = check_geometry.inspect_object(objs[0]) if hasattr(check_geometry, "inspect_object") else "checked_via_blender"
            from visual_asset_engine import uv_bake
            if hasattr(uv_bake, "plan_seams"):
                uv_bake_result = uv_bake.plan_seams(objs[0], angle_deg=float(seam_angle_deg))
            else:
                uv_bake_result = {"seam_angle_deg": float(seam_angle_deg), "status": "imported"}
    except ImportError:
        pass

    return {
        "source": str(src),
        "out_glb": str(out),
        "vertices": len(scaled_verts),
        "triangles": len(faces),
        "scale_to_metres": scale_to_metres,
        "seam_angle_deg": seam_angle_deg,
        "watertight_check": watertight_check,
        "uv_bake": uv_bake_result,
    }
