"""Negative Control 07: Identical-histogram shuffled pixels & all-white mask vs mask_0_64_128_255 rejected."""

from __future__ import annotations

import unittest

import numpy as np

from production_engine.verify import metrics


class Neg07ShuffledPixelTrapTests(unittest.TestCase):
    def test_shuffled_histogram_and_all_white_mask_rejected(self) -> None:
        # Identical histogram, spatially scrambled
        yy, xx = np.mgrid[0:64, 0:64]
        img = np.clip((xx + yy) / 126.0, 0.0, 1.0)
        rng = np.random.default_rng(123)
        shuffled = rng.permutation(img.ravel()).reshape(img.shape)
        np.testing.assert_array_equal(np.sort(img.ravel()), np.sort(shuffled.ravel()))  # exact same histogram

        ssim_res = metrics.masked_ssim(img, shuffled)
        self.assertEqual(ssim_res["status"], "ok")
        self.assertLess(ssim_res["ssim"], 0.25, f"False accept on shuffled pixel trap: {ssim_res}")

        # All-white prediction vs 4-value mask_0_64_128_255 ground truth
        gt = np.zeros((64, 64), dtype=np.uint8)
        gt[20:44, 20:44] = 255
        gt[0:8, 0:8] = 64
        gt[8:16, 0:8] = 128
        all_white = np.full((64, 64), 255, dtype=np.uint8)
        iou_res = metrics.silhouette_iou_dice(all_white, gt)
        self.assertLess(iou_res["iou"], 0.25, f"False accept on all-white mask: {iou_res}")


if __name__ == "__main__":
    unittest.main()
