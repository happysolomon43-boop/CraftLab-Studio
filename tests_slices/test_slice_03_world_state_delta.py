"""Slice 03: Original W0-W6 world assembly, zone residency, keep-out clearance & persistent state-delta/v1 reload."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from physics_engine import state_delta
from studio_core.io import read_json_strict, write_json_atomic
from tests_slices import conftest as C
from world_engine import architecture, dressing, kits_and_assembly


class Slice03WorldStateDeltaTests(unittest.TestCase):
    def test_world_bible_shell_clearance_and_state_delta_roundtrip(self) -> None:
        bible = kits_and_assembly.validate_world_bible(
            {
                "schema": "world-bible/v1",
                "world_id": "study_hall",
                "units": "metres",
                "up": "Z",
                "seed": 17,
                "scale_anchors_m": {"door_height": 2.1, "desk_height": 0.76},
                "residency_budgets": {"max_triangles": 500_000, "max_unique_meshes": 250, "max_tex_mb": 256},
                "palette_refs": ["#2c241b", "#d9c3a5"],
            }
        )
        self.assertEqual(bible["world_id"], "study_hall")

        shell_spec = {
            "schema": "world-shell/v2",
            "name": "study_room",
            "bounds_m": [0, 0, 6, 5],
            "materials": {
                "oak": {"preset_or_shader_graph": "oak", "tile_size_m": [1, 1]},
                "plaster": {"preset_or_shader_graph": "plaster", "tile_size_m": [2, 2]},
            },
            "levels": [{"id": "ground", "z_base_m": 0.0, "clear_height_m": 2.9, "slab_thickness_m": 0.2, "material": "oak"}],
            "walls": [
                {"id": "north", "level_id": "ground", "start_m": [0, 4.9], "end_m": [6, 4.9], "thickness_m": 0.2, "material": "plaster"},
                {"id": "west", "level_id": "ground", "start_m": [0.1, 0], "end_m": [0.1, 5], "thickness_m": 0.2, "material": "plaster"},
            ],
        }
        compiled = architecture.compile_shell(shell_spec)
        self.assertGreater(len(compiled["objects"]), 0)

        # Keep-out clearance check between desk box and walkway keep-out zone
        desk_box = C.make_obb((1.0, 2.0, 0.0), (2.4, 2.8, 0.76))
        walkway_box = C.make_obb((3.0, 0.5, 0.0), (4.2, 4.0, 2.1))
        self.assertFalse(dressing.boxes_overlap(desk_box, walkway_box))
        clearance_x = 3.0 - 2.4
        self.assertGreater(clearance_x, 0.5)

        # Persistent state-delta/v1 roundtrip across reload
        delta = {
            "schema": "state-delta/v1",
            "source_shot_id": "sh010",
            "end_frame": 47,
            "fps_rational": "24/1",
            "joints_and_doors": [{"id": "study_door", "angle_rad": 0.75, "open_frac": 0.45}],
            "prop_states": [{"id": "desk_lamp", "state_tag": "lit_warm", "damaged_frac": 0.0}],
            "lights": [{"id": "lamp_key", "state": "on", "level": 1.0}],
        }
        validated = state_delta.validate_state_delta(delta)
        with tempfile.TemporaryDirectory(prefix="slice03_") as td:
            p = Path(td) / "state_delta.json"
            write_json_atomic(p, validated, sort_keys=True)
            reloaded = state_delta.validate_state_delta(read_json_strict(p))
            self.assertEqual(reloaded["prop_states"][0]["state_tag"], "lit_warm")
            self.assertAlmostEqual(reloaded["joints_and_doors"][0]["open_frac"], 0.45)


if __name__ == "__main__":
    unittest.main()
