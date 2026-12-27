"""P06 verification suite: hard-surface stack, OBB/BVH linkages, 3-tier props,
optional CAD adapter, tailored multi-panel garments, curved PBR, and stylized mediums.
"""

from __future__ import annotations

import ast
import importlib
import io
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]


class P06ObjAndFenceTests(unittest.TestCase):
    def test_studio_core_obj_import_axis_and_scale(self) -> None:
        from studio_core.obj_import import load_obj_mesh

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tri.obj"
            p.write_text("v 0 0 0\nv 2 0 0\nv 0 2 0\nvt 0 0\nvt 1 0\nvt 0 1\nf 1/1 2/2 3/3\n")
            m = load_obj_mesh(p, unit_scale=0.5, axis_map="identity", flip_v=False)
            self.assertEqual(m["verts"][1], [1.0, 0.0, 0.0])
            self.assertEqual(m["uvs"][0], [0.0, 0.0])
            m_b = load_obj_mesh(p, unit_scale=1.0, axis_map="blender", flip_v=True)
            self.assertEqual(m_b["verts"][2], [0.0, 0.0, -2.0])
            self.assertEqual(m_b["uvs"][0], [0.0, 1.0])

    def test_proplib_import_blocked_outside_roblox_adapter(self) -> None:
        # Remove cached module if present so the fence runs fresh.
        sys.modules.pop("bounce.render.proplib", None)
        with self.assertRaises(ImportError):
            importlib.import_module("bounce.render.proplib")

    def test_zero_legacy_imports_in_fabrication_and_physics(self) -> None:
        for folder in (ROOT / "fabrication_engine", ROOT / "physics_engine"):
            for py in sorted(folder.rglob("*.py")):
                txt = py.read_text(encoding="utf-8")
                self.assertNotIn("character_engine.import_obj", txt, f"{py} still imports character_engine.import_obj")
        for py in sorted((ROOT / "fabrication_engine").rglob("*.py")):
            txt = py.read_text(encoding="utf-8")
            self.assertNotIn("contact_craft", txt, f"{py} still references contact_craft")

    def test_photography_no_raw_bake_json_bypass(self) -> None:
        src = (ROOT / "fabrication_engine" / "photography.py").read_text(encoding="utf-8")
        self.assertIn("scene_compiler.compile_scene_revision", src)
        self.assertNotIn("work/'bake.json'", src)
        self.assertNotIn('work/"bake.json"', src)


class P06BehaviorAssemblyInteractionTests(unittest.TestCase):
    def test_behavior_accepts_rational_fps(self) -> None:
        from fabrication_engine.behavior import validate

        for fps in (24, 30, "24000/1001", "30000/1001", 48, 60):
            prog = {
                "frames": 10,
                "fps": fps,
                "initial": {"x": 0.0},
                "states": {"idle": {}},
                "initial_state": "idle",
                "events": [],
                "transitions": [],
                "tracks": {"x": {"keys": [[0, 0.0], [9, 1.0]], "interpolation": "linear"}},
            }
            validate(prog)

        bad = dict(prog, fps="0/1")
        with self.assertRaises(ValueError):
            validate(bad)

    def test_assembly_supports_metric_and_stud_dual_contract(self) -> None:
        from fabrication_engine.assembly import validate_contract

        def make_spec(unit: str, extra: dict | None = None) -> dict:
            asm = {"unit": unit, "parts": {"a": {"role": "structure", "purpose": "base"}}, "relations": []}
            if extra:
                asm.update(extra)
            return {
                "components": [
                    {
                        "id": "a",
                        "kind": "box",
                        "center": [0, 0, 0.5],
                        "size": [1, 1, 1],
                        "surfaces": {s: "s" for s in ("front", "back", "left", "right", "top", "bottom")},
                    }
                ],
                "assembly": asm,
            }

        res_m = validate_contract(make_spec("m"))
        self.assertEqual(res_m["unit"], "m")
        self.assertEqual(res_m["metres_per_unit"], 1.0)

        res_s = validate_contract(make_spec("stud"))
        self.assertEqual(res_s["unit"], "stud")
        self.assertAlmostEqual(res_s["metres_per_unit"], 0.28)

        res_custom = validate_contract(make_spec("stud", {"metres_per_unit": 0.3}))
        self.assertAlmostEqual(res_custom["metres_per_unit"], 0.3)

        with self.assertRaises(ValueError):
            validate_contract(make_spec("feet"))

    def test_interaction_contact_provider_protocol(self) -> None:
        from fabrication_engine.interaction import (
            AnchorContactProvider,
            ContactProvider,
            sample_contact,
            validate_contact_anchors,
        )

        anchors = validate_contact_anchors(
            [
                {
                    "anchor_id": "right_hand",
                    "provider": "generic_ik",
                    "frame": 5,
                    "matrix_4x4": [
                        [1.0, 0.0, 0.0, 0.25],
                        [0.0, 1.0, 0.0, -0.10],
                        [0.0, 0.0, 1.0, 1.15],
                        [0.0, 0.0, 0.0, 1.0],
                    ],
                }
            ]
        )
        provider = AnchorContactProvider(anchors)
        self.assertIsInstance(provider, ContactProvider)
        pt = sample_contact(provider, {"contact": "right_hand"}, 5)
        self.assertEqual(pt, [0.25, -0.10, 1.15])


class P06LinkageTests(unittest.TestCase):
    def _linkage_spec(self) -> tuple[dict, dict]:
        spec = {
            "components": [
                {"id": "arm", "kind": "box"},
                {"id": "base", "kind": "box"},
            ],
            "programs": {
                "p": {
                    "frames": 32,
                    "fps": "24000/1001",
                    "initial": {"angle": 0.0},
                    "states": {"on": {}},
                    "initial_state": "on",
                    "events": [],
                    "transitions": [],
                    "tracks": {"angle": {"keys": [[0, 0.0], [31, 90.0]], "interpolation": "linear"}},
                }
            },
            "mechanism_system": {
                "substeps": 4,
                "parents": {},
                "couplings": {},
                "servos": {"j1": {"mass": 1.0, "stiffness": 200.0, "damping": 25.0, "initial_velocity": 0.0}},
                "clearances": [{"id": "c1", "a": "arm", "b": "base", "distance": 0.01}],
                "max_interpolation_error": 0.05,
            },
        }
        rows = {
            "j1": {
                "program": "p",
                "field": "angle",
                "component": "arm",
                "kind": "hinge",
                "axis": [0.0, 0.0, 1.0],
                "local_pivot": [0.0, 0.0, 0.0],
                "limits": [-180.0, 180.0],
            }
        }
        return spec, rows

    def test_stateless_out_of_order_scrub(self) -> None:
        from fabrication_engine.linkages import LinkageSystem

        spec, rows = self._linkage_spec()
        sys_eval = LinkageSystem(spec, rows)
        fwd = {f: sys_eval.evaluate_at(f, use_cache=False) for f in (0, 5, 22, 30)}
        bwd = {f: sys_eval.evaluate_at(f, use_cache=False) for f in (30, 5, 22, 0)}
        for f in (0, 5, 22, 30):
            self.assertEqual(fwd[f]["transforms"], bwd[f]["transforms"])
            self.assertEqual(fwd[f]["values"], bwd[f]["values"])

    def test_rotating_arm_obb_bvh_collision(self) -> None:
        from fabrication_engine.linkages import check_swept_obb_clearance, identity, joint

        # Thin arm along +X from x=0 to x=1.0, rotating about Z.
        arm_verts = [
            [0.0, -0.02, -0.02], [1.0, -0.02, -0.02], [1.0, 0.02, -0.02], [0.0, 0.02, -0.02],
            [0.0, -0.02, 0.02], [1.0, -0.02, 0.02], [1.0, 0.02, 0.02], [0.0, 0.02, 0.02],
        ]
        box_tris = [
            (0, 1, 2), (0, 2, 3), (4, 6, 5), (4, 7, 6),
            (0, 4, 5), (0, 5, 1), (2, 6, 7), (2, 7, 3),
            (0, 3, 7), (0, 7, 4), (1, 5, 6), (1, 6, 2),
        ]
        # Fixed obstacle sitting along the 45-degree arc around (0.65, 0.65, 0).
        obs_verts = [
            [0.60, 0.60, -0.05], [0.70, 0.60, -0.05], [0.70, 0.70, -0.05], [0.60, 0.70, -0.05],
            [0.60, 0.60, 0.05], [0.70, 0.60, 0.05], [0.70, 0.70, 0.05], [0.60, 0.70, 0.05],
        ]
        row = {"kind": "hinge", "axis": [0.0, 0.0, 1.0], "local_pivot": [0.0, 0.0, 0.0]}
        transforms_arm = [joint(row, deg) for deg in (0, 15, 30, 45, 60)]
        transforms_obs = [identity() for _ in transforms_arm]

        hit = check_swept_obb_clearance(
            arm_verts, box_tris, transforms_arm,
            obs_verts, box_tris, transforms_obs,
            pair=("arm", "obstacle"),
            frame_range=[0, 5],
            required_clearance_m=0.01,
        )
        self.assertTrue(hit["overlap"])
        self.assertFalse(hit["passed"])
        self.assertEqual(hit["min_clearance_m"], 0.0)


class P06PropTiersAndCadTests(unittest.TestCase):
    def test_tier_budgets_and_promotion_rules(self) -> None:
        from fabrication_engine.prop_tiers import TIERS, enforce_tier_budget, evaluate_tier

        self.assertEqual(TIERS["HERO_INTERACTIVE"].max_tris, 150_000)
        self.assertEqual(TIERS["MIDGROUND"].max_tris, 25_000)
        self.assertEqual(TIERS["BACKGROUND"].max_tris, 3_000)

        # Framing promotion by SW
        d_bg = evaluate_tier({"asset_id": "pebble"}, animatic_stats={"pebble": {"sw": 0.03}})
        self.assertEqual(d_bg.to_tier, "BACKGROUND")

        d_mid = evaluate_tier({"asset_id": "crate"}, animatic_stats={"crate": {"sw": 0.12}})
        self.assertEqual(d_mid.to_tier, "MIDGROUND")

        d_hero = evaluate_tier({"asset_id": "desk"}, animatic_stats={"desk": {"sw": 0.30}})
        self.assertEqual(d_hero.to_tier, "HERO_INTERACTIVE")

        # Story / H2-H3 / read_required / actor grip overrides framing
        bd = {"hero_tiers": {"key": "H3"}, "screen_weights": {"key": 0.01}}
        d_story = evaluate_tier({"asset_id": "key"}, breakdown=bd)
        self.assertEqual(d_story.to_tier, "HERO_INTERACTIVE")

        d_grip = evaluate_tier({"asset_id": "mug", "has_grip": True}, animatic_stats={"mug": {"sw": 0.02}})
        self.assertEqual(d_grip.to_tier, "HERO_INTERACTIVE")

        d_read = evaluate_tier({"asset_id": "note", "read_required": True}, animatic_stats={"note": {"sw": 0.02}})
        self.assertEqual(d_read.to_tier, "HERO_INTERACTIVE")

        # Justified tier_override demotes large non-narrative background silhouette
        d_ovr = evaluate_tier(
            {
                "asset_id": "distant_tower",
                "tier_override": "MIDGROUND",
                "override_reason": "Defocused background silhouette with no narrative role",
            },
            animatic_stats={"distant_tower": {"sw": 0.45}},
        )
        self.assertEqual(d_ovr.to_tier, "MIDGROUND")

        # Override cannot demote an actor-gripped prop
        d_blocked = evaluate_tier(
            {
                "asset_id": "wand",
                "has_grip": True,
                "tier_override": "BACKGROUND",
                "override_reason": "Test block",
            },
            animatic_stats={"wand": {"sw": 0.02}},
        )
        self.assertEqual(d_blocked.to_tier, "HERO_INTERACTIVE")

        self.assertFalse(enforce_tier_budget("BACKGROUND", 3_500)["passed"])
        self.assertTrue(enforce_tier_budget("HERO_INTERACTIVE", 90_000)["passed"])

    def test_cad_adapter_raises_typed_error_when_absent(self) -> None:
        from fabrication_engine import cad_adapter

        if cad_adapter.cad_available():
            self.skipTest("cadquery is installed in this environment")
        with self.assertRaises(cad_adapter.OptionalDependencyUnavailable) as ctx:
            cad_adapter.cad_to_mesh("dummy.step", "out.glb")
        payload = ctx.exception.to_dict()
        self.assertEqual(payload["package"], "cadquery")
        self.assertIn("construction_modelkit", payload["fallback"]["module"])


class P06GarmentTests(unittest.TestCase):
    def _sample_pattern(self) -> dict:
        return {
            "schema": "studio-garment-pattern/v1",
            "garment_id": "jacket_3panel",
            "units": "metres",
            "panels": [
                {
                    "panel_id": "front_left",
                    "fabric_id": "twill",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.24, 0.0], [0.24, 0.50], [0.0, 0.50]],
                    "place_3d": {"position": [-0.12, -0.18, 1.1], "rotation_euler": [0.0, 0.0, 0.0], "wrap_radius_m": 0.25},
                    "grid_spacing_m": 0.08,
                },
                {
                    "panel_id": "front_right",
                    "fabric_id": "twill",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.24, 0.0], [0.24, 0.50], [0.0, 0.50]],
                    "place_3d": {"position": [0.12, -0.18, 1.1], "rotation_euler": [0.0, 0.0, 0.0], "wrap_radius_m": 0.25},
                    "grid_spacing_m": 0.08,
                },
                {
                    "panel_id": "back",
                    "fabric_id": "twill",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.44, 0.0], [0.44, 0.50], [0.0, 0.50]],
                    "place_3d": {"position": [0.0, 0.18, 1.1], "rotation_euler": [0.0, 0.0, 3.14159], "wrap_radius_m": 0.25},
                    "grid_spacing_m": 0.08,
                },
            ],
            "seams": [
                {"seam_id": "side_l", "panel_a": "front_left", "edge_a": [3, 0], "panel_b": "back", "edge_b": [1, 2], "kind": "sewn", "ease_ratio": 1.0},
                {"seam_id": "side_r", "panel_a": "front_right", "edge_a": [1, 2], "panel_b": "back", "edge_b": [3, 0], "kind": "sewn", "ease_ratio": 1.0},
            ],
            "trims": [
                {"trim_id": "placket", "panel_id": "front_left", "path_2d_m": [[0.01, 0.02], [0.01, 0.48]], "profile_mm": 3.0, "raised_height_mm": 1.5, "material_id": "trim_01"}
            ],
            "uv_pattern_layer": "UVPattern",
            "cache": {"format": "abc", "rel_path": "caches/jacket_3panel.abc", "fps_rational": "24000/1001", "preroll_frames": 36},
        }

    def test_pattern_validation_caps_lifted_and_uv_pattern(self) -> None:
        from rigging_engine.native_garment import (
            build_panel_mesh_data,
            validate,
            validate_pattern,
            verify_zero_penetration,
        )

        pat = self._sample_pattern()
        validate_pattern(pat)
        mesh_data = build_panel_mesh_data(pat)
        self.assertEqual(mesh_data["uv_pattern_layer"], "UVPattern")
        self.assertEqual(len(mesh_data["uv_pattern"]), len(mesh_data["vertices"]))
        self.assertGreater(len(mesh_data["sewing_edges"]), 0)

        # Validate 180-frame, rational FPS, >500k vframes budget, moving root, .abc format.
        bake_spec = {
            "schema": "studio-native-garment-bake/v1",
            "source_sha256": "a" * 64,
            "garment": "jacket",
            "colliders": ["body"],
            "mode": "cloth",
            "first": 1,
            "last": 180,
            "clearance": 0.003,
            "maximum_correction": 0.05,
            "cache_budget_vframes": 12_000_000,
            "cache_format": "abc",
            "preroll_frames": 36,
            "allow_moving_root": True,
            "fps_rational": "24000/1001",
            "pattern": pat,
        }
        validate(bake_spec)

        # Reject non-abc cache format (.mdd is not whitelisted).
        bad_fmt = dict(bake_spec, cache_format="mdd")
        with self.assertRaises(ValueError):
            validate(bad_fmt)

        # Signed ray-parity check against a unit cube collider centered at origin.
        cv = [
            [-0.1, -0.1, -0.1], [0.1, -0.1, -0.1], [0.1, 0.1, -0.1], [-0.1, 0.1, -0.1],
            [-0.1, -0.1, 0.1], [0.1, -0.1, 0.1], [0.1, 0.1, 0.1], [-0.1, 0.1, 0.1],
        ]
        cf = [
            (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
            (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
            (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5),
        ]
        clear_rep = verify_zero_penetration(mesh_data["vertices"], cv, cf)
        self.assertTrue(clear_rep["passed"])
        pen_rep = verify_zero_penetration([[0.0, 0.0, 0.0]], cv, cf)
        self.assertFalse(pen_rep["passed"])
        self.assertEqual(pen_rep["penetrating_count"], 1)


class P06CurvedPbrAndStylizedTests(unittest.TestCase):
    def test_surfaces_alpha_mask_and_90k_tris(self) -> None:
        from fabrication_engine.surfaces import atlas, geometry, surface_specs

        art_img = Image.new("RGBA", (16, 16), (255, 80, 40, 128))
        specs = surface_specs(
            {
                "decal": {
                    "artwork": "art",
                    "alpha_mode": "MASK",
                    "alpha_cutoff": 0.4,
                    "roughness": 0.3,
                    "emission": 1.2,
                    "smooth_shading": True,
                }
            },
            {"art": art_img},
        )
        self.assertEqual(specs["decal"]["alpha_mode"], "MASK")
        tex, pos = atlas(specs, {"art": art_img})
        self.assertEqual(tex.mode, "RGBA")

        # 90,000 triangles grid passes HERO_INTERACTIVE (150k) cap.
        cols, rows = 200, 225  # 200 * 225 * 2 = 90,000 tris
        verts = []
        uvs = []
        for j in range(rows + 1):
            for i in range(cols + 1):
                verts.append([i * 0.01, j * 0.01, 0.0])
                uvs.append([i / cols, j / rows])
        tris = []
        for j in range(rows):
            for i in range(cols):
                a = j * (cols + 1) + i
                b = a + 1
                c = a + (cols + 1)
                d = c + 1
                tris.append([a, b, d])
                tris.append([a, d, c])
        self.assertEqual(len(tris), 90_000)

        from fabrication_engine.surfaces import _mesh
        # Verify _mesh validator accepts 90,000 triangles directly.
        gen = _mesh({
            "id": "cyl_hi",
            "kind": "mesh",
            "vertices": verts,
            "uvs": uvs,
            "triangles": tris,
            "surfaces": ["decal"] * len(tris),
            "smooth_flags": [True] * len(tris),
        })
        first = next(gen)
        self.assertEqual(first[0], "decal")

    def test_stylized_voxels_bricks_and_gpv3_hygiene(self) -> None:
        from visual_asset_engine.modeling import stylized_mediums as sm

        # 16x16x1 flat plane merges into <= 6 quads (exact 6!).
        vox = {(x, y, 0): 1 for x in range(16) for y in range(16)}
        chunk = sm.build_voxel_chunk(vox, voxel_size_m=0.1)
        self.assertLessEqual(chunk["quad_count"], 6)
        self.assertEqual(chunk["quad_count"], 6)

        # Brick dimensions: 4.8 mm ± 0.05 mm stud, 8.0 mm pitch.
        b = sm.build_brick_assembly(
            [
                {"studs_x": 2, "studs_y": 4, "plates_z": 3, "grid_pos": [0, 0, 0]},
                {"studs_x": 2, "studs_y": 4, "plates_z": 3, "grid_pos": [2, 0, 0]},
            ]
        )
        self.assertAlmostEqual(b["stud_diameter_m"], 0.0048, delta=0.00005)
        self.assertAlmostEqual(b["pitch_m"], 0.008, delta=1e-6)
        self.assertEqual(b["unique_datablocks"], 1)

        # GPv3 hygiene: zero GPv2 or grease_pencils_v3 symbols in source.
        src = (ROOT / "visual_asset_engine" / "modeling" / "stylized_mediums.py").read_text(encoding="utf-8")
        code_only = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith("#")
        )
        tree = ast.parse(src)
        attr_names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        self.assertIn("grease_pencils", attr_names)
        self.assertNotIn("grease_pencils_v3", attr_names)
        self.assertNotIn("gpencil_data", attr_names)
        self.assertNotIn("strokes", attr_names - {"add_strokes"})
        self.assertIn("gran_mix", src)
        self.assertIn('uv_layers.new(name="UVMap")', src)
        self.assertIn("cycles_dot_product_fallback", src)
        _ = code_only

    def test_surfaces_emission_track_and_pbr_maps(self):
        from fabrication_engine import surfaces

        out = surfaces.surface_specs(
            {
                "beacon": {
                    "color": "#ffaa22",
                    "metallic": 0.2,
                    "roughness": 0.35,
                    "coat": 0.5,
                    "coat_roughness": 0.1,
                    "emission": 1.0,
                    "emission_track": [[0, 0.0], [12, 8.5], [24, 2.0]],
                    "metallic_map": "metal.png",
                    "roughness_map": "rough.png",
                    "normal_map": "normal.png",
                }
            },
            {},
        )
        self.assertEqual(out["beacon"]["emission_track"], [[0, 0.0], [12, 8.5], [24, 2.0]])
        self.assertEqual(out["beacon"]["metallic_map"], "metal.png")
        with self.assertRaises(ValueError):
            surfaces.surface_specs(
                {"bad": {"color": "#ffffff", "emission_track": [[0, -1.0]]}},
                {},
            )

    def test_garment_darts_pleats_and_grain_angle(self):
        from rigging_engine import native_garment

        base_pattern = {
            "schema": "studio-garment-pattern/v1",
            "garment_id": "skirt_pleat_01",
            "units": "metres",
            "panels": [
                {
                    "panel_id": "front",
                    "fabric_id": "wool",
                    "grain_angle_deg": 0.0,
                    "outline_2d_m": [[0.0, 0.0], [0.4, 0.0], [0.4, 0.5], [0.0, 0.5]],
                    "place_3d": {"position": [0.0, 0.0, 0.8], "rotation_euler": [0.0, 0.0, 0.0], "wrap_radius_m": 0.25},
                    "grid_spacing_m": 0.05,
                }
            ],
            "seams": [],
            "uv_pattern_layer": "UVPattern",
            "cache": {"format": "abc", "rel_path": "caches/skirt.abc", "fps_rational": "24000/1001", "preroll_frames": 24},
        }
        shaped_pattern = {
            **base_pattern,
            "panels": [
                {
                    **base_pattern["panels"][0],
                    "grain_angle_deg": 45.0,
                    "darts": [{"apex": [0.2, 0.35], "width_m": 0.08, "depth_m": 0.2}],
                    "pleats": [{"start": [0.1, 0.0], "end": [0.1, 0.25], "depth_m": 0.04, "fold": "knife"}],
                }
            ],
        }
        flat = native_garment.build_panel_mesh_data(base_pattern)
        shaped = native_garment.build_panel_mesh_data(shaped_pattern)
        self.assertNotEqual(flat["vertices"], shaped["vertices"])
        self.assertNotEqual(flat["uv_pattern"], shaped["uv_pattern"])

    def test_photography_atomic_bake_and_import_obj_removed(self):
        photo_src = (ROOT / "fabrication_engine" / "photography.py").read_text(encoding="utf-8")
        self.assertIn("write_json_atomic(stage/'bake.json',data)", photo_src)
        self.assertNotIn("frames/'0001.png'", photo_src)
        self.assertFalse((ROOT / "character_engine" / "import_obj.py").exists())


if __name__ == "__main__":
    unittest.main()
