"""Negative Control 08: Horizontally mirrored asset violating protected_asymmetry rejected."""

from __future__ import annotations

import unittest

import numpy as np

from director_engine.creative import subject_graph
from production_engine.verify import metrics
from tests_slices import conftest as C


class Neg08MirroredAsymmetryTests(unittest.TestCase):
    def test_mirrored_landmarks_and_unexempted_asymmetry_rejected(self) -> None:
        # 1. Signed-orientation landmark_nme catches horizontal mirroring
        gt = np.array([[0.0, 0.0], [10.0, 0.0], [2.5, 7.0], [8.5, 2.0]])
        mirrored = gt.copy()
        mirrored[:, 0] = 10.0 - mirrored[:, 0]
        res = metrics.landmark_nme(mirrored, gt, mode="face", inter_ocular_px=10.0)
        self.assertTrue(res["chirality_flipped"], f"False accept on mirrored landmarks: {res}")
        self.assertGreater(abs(res["delta_theta_deg"]), 90.0)

        # 2. SubjectGraph rejects asymmetric left/right pair without protected_asymmetry exemption
        sg_doc = C.make_subject_graph("asym_check")
        sg_doc["nodes"].extend(
            [
                {
                    "part_id": "arm_L",
                    "geometry_role": "deforming_hero",
                    "parent": "torso",
                    "protected_asymmetry": [],
                    "sockets": {"wrist": {"matrix_4x4": C.identity_4x4(-0.4, 0.0, 1.0), "radius_m": 0.04, "axis_role": "X"}},
                },
                {
                    "part_id": "arm_R",
                    "geometry_role": "deforming_hero",
                    "parent": "torso",
                    "protected_asymmetry": [],
                    "sockets": {"wrist": {"matrix_4x4": C.identity_4x4(0.4, 0.0, 1.0), "radius_m": 0.12, "axis_role": "X"}},
                },
            ]
        )
        with self.assertRaises(ValueError):
            subject_graph.validate_subject_graph(sg_doc)


if __name__ == "__main__":
    unittest.main()
