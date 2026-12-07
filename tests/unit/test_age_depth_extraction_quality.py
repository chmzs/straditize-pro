# -*- coding: utf-8 -*-
"""Quantitative regression tests for age-depth diagram extraction.

The legacy extractor relied on a global largest-connected-component mask plus a
"darkest pixel per row" median estimator. That approach silently degrades on the two
rendering styles that dominate the literature:

* a filled grey MCMC cloud (Bacon), whose darker outline defeats the median estimator;
* an ensemble drawn as many thin disconnected lines (Bchron), where the largest
  connected component is an arbitrary single realisation.

These tests render synthetic diagrams from a known ground-truth curve and assert the
recovered ages stay within tolerance, so a regression in the extractor fails loudly
instead of quietly returning plausible-looking noise.
"""

import unittest

import numpy as np
from PIL import Image, ImageDraw

from straditize_core.age_depth import AgeDepthAxisCalibrator, extract_age_depth_model

# Synthetic figure geometry (0-indexed pixel space)
FRAME_X0, FRAME_Y0 = 110, 60
FRAME_X1, FRAME_Y1 = 800, 1000
AGE_AT_X0, AGE_AT_X1 = 7000.0, 0.0
DEPTH_AT_Y0, DEPTH_AT_Y1 = 0.0, 500.0


def _truth_age(depth: np.ndarray) -> np.ndarray:
    """Monotonic ground-truth age(depth) in cal BP."""
    d = np.asarray(depth, dtype=float)
    return 9.0 * d + 150.0 * np.log1p(d / 30.0)


def _truth_sigma(depth: np.ndarray) -> np.ndarray:
    """Age uncertainty that grows downcore."""
    return 40.0 + 0.12 * _truth_age(depth)


def _depth_to_y(depth: np.ndarray) -> np.ndarray:
    return FRAME_Y0 + (np.asarray(depth) - DEPTH_AT_Y0) / (
        DEPTH_AT_Y1 - DEPTH_AT_Y0
    ) * (FRAME_Y1 - FRAME_Y0)


def _age_to_x(age: np.ndarray) -> np.ndarray:
    return FRAME_X0 + (AGE_AT_X0 - np.asarray(age)) / (AGE_AT_X0 - AGE_AT_X1) * (
        FRAME_X1 - FRAME_X0
    )


def _make_calibrator() -> AgeDepthAxisCalibrator:
    return AgeDepthAxisCalibrator(
        depth_px=[FRAME_Y0, FRAME_Y1],
        depth_vals=[DEPTH_AT_Y0, DEPTH_AT_Y1],
        age_px=[FRAME_X0, FRAME_X1],
        age_vals=[AGE_AT_X0, AGE_AT_X1],
        depth_unit="cm",
        age_unit="cal BP",
    )


def _render_cloud_diagram(
    *,
    grid_lines: bool = False,
    inline_label: bool = False,
    dashed_outline: bool = False,
) -> Image.Image:
    """Renders a Bacon-style filled grey confidence cloud with a dark median line."""
    img = Image.new("RGB", (900, 1100), (255, 255, 255))
    draw = ImageDraw.Draw(img)

    depths = np.linspace(DEPTH_AT_Y0, DEPTH_AT_Y1, 400)
    ages = _truth_age(depths)
    sigma = _truth_sigma(depths)
    ys = _depth_to_y(depths)

    if dashed_outline:
        # Real Bacon / Bchron renderings outline the envelope with a *lighter*, dashed
        # grey rule while the median line stays the darkest stroke. The dashes leave
        # white gaps, so a per-row scan must bridge them vertically.
        left_pts = [
            (float(_age_to_x(ages + 1.96 * sigma)[i]), float(ys[i]))
            for i in range(len(ys))
        ]
        right_pts = [
            (float(_age_to_x(ages - 1.96 * sigma)[i]), float(ys[i]))
            for i in range(len(ys))
        ]
        for i in range(0, len(ys) - 1, 4):
            for pts in (left_pts, right_pts):
                end = min(i + 2, len(ys) - 1)
                draw.line([pts[i], pts[end]], fill=(140, 140, 140), width=2)
    else:
        polygon = [
            (float(_age_to_x(ages - 1.96 * sigma)[i]), float(ys[i]))
            for i in range(len(ys))
        ] + [
            (float(_age_to_x(ages + 1.96 * sigma)[i]), float(ys[i]))
            for i in range(len(ys) - 1, -1, -1)
        ]
        draw.polygon(polygon, fill=(205, 205, 205))
        draw.line(
            [
                (float(_age_to_x(ages + 1.96 * sigma)[i]), float(ys[i]))
                for i in range(len(ys))
            ],
            fill=(150, 150, 150),
            width=3,
        )
        draw.line(
            [
                (float(_age_to_x(ages - 1.96 * sigma)[i]), float(ys[i]))
                for i in range(len(ys))
            ],
            fill=(150, 150, 150),
            width=3,
        )

    # Dark median line (the feature that must be recovered)
    median_pts = [(float(_age_to_x(ages)[i]), float(ys[i])) for i in range(len(ys))]
    draw.line(median_pts, fill=(60, 60, 60), width=4)

    if grid_lines:
        for frac in (0.25, 0.5, 0.75):
            y = int(FRAME_Y0 + frac * (FRAME_Y1 - FRAME_Y0))
            draw.line([(FRAME_X0, y), (FRAME_X1, y)], fill=(150, 150, 150), width=2)

    if inline_label:
        draw.text(
            (FRAME_X0 + 40, FRAME_Y0 + 470), "Bacon 3.2.0 median", fill=(20, 20, 20)
        )

    # Plot frame drawn last so it is a solid rule on top of everything
    draw.rectangle([FRAME_X0, FRAME_Y0, FRAME_X1, FRAME_Y1], outline=(0, 0, 0), width=3)

    # Axis tick labels outside the frame (must not leak into the extraction)
    for frac in (0.0, 0.25, 0.5, 0.75, 1.0):
        y = int(FRAME_Y0 + frac * (FRAME_Y1 - FRAME_Y0))
        draw.text((20, y - 6), f"{int(frac * DEPTH_AT_Y1)}", fill=(0, 0, 0))
        x = int(FRAME_X0 + frac * (FRAME_X1 - FRAME_X0))
        draw.text(
            (x - 12, FRAME_Y1 + 20), f"{int(AGE_AT_X0 * (1 - frac))}", fill=(0, 0, 0)
        )
    draw.text((320, FRAME_Y1 + 50), "Age (cal BP)", fill=(0, 0, 0))
    draw.text((20, 20), "Depth (cm)", fill=(0, 0, 0))
    return img


class TestAgeDepthExtractionQuality(unittest.TestCase):
    def setUp(self):
        self.calibrator = _make_calibrator()

    def _assert_close_to_truth(
        self, model, tolerance_frac: float = 0.015, p95_frac: float = 0.03
    ) -> None:
        """Assert the extracted curve tracks ground truth within a relative tolerance."""
        depths = np.asarray(model.depths, dtype=float)
        ages = np.asarray(model.ages, dtype=float)
        truth = _truth_age(depths)

        # Compare only where the truth is well above zero ref age (top of core is ~0).
        mask = truth > 300
        self.assertGreater(mask.sum(), 20, "too few comparable horizons extracted")

        rel_err = np.abs(ages[mask] - truth[mask]) / truth[mask]
        median_err = float(np.median(rel_err))
        p95_err = float(np.percentile(rel_err, 95))
        self.assertLess(
            median_err,
            tolerance_frac,
            f"median relative age error {median_err:.3%} exceeds {tolerance_frac:.1%}",
        )
        self.assertLess(
            p95_err,
            p95_frac,
            f"p95 relative age error {p95_err:.3%} exceeds {p95_frac:.1%}",
        )

        # Envelope must bracket the true curve on the overwhelming majority of horizons.
        lo = np.asarray(model.age_min, dtype=float)
        hi = np.asarray(model.age_max, dtype=float)
        inside = (truth[mask] >= lo[mask] * 0.9) & (truth[mask] <= hi[mask] * 1.1)
        self.assertGreater(
            float(inside.mean()), 0.95, "envelope fails to bracket ground truth"
        )

    def test_01_filled_cloud_extraction(self):
        """Bacon-style filled cloud: median line recovered within tolerance."""
        model = extract_age_depth_model(_render_cloud_diagram(), self.calibrator)
        self._assert_close_to_truth(model)

    def test_02_grid_lines_and_inline_label(self):
        """Horizontal grid lines and an inline text label must not derail extraction."""
        img = _render_cloud_diagram(grid_lines=True, inline_label=True)
        model = extract_age_depth_model(img, self.calibrator)
        self._assert_close_to_truth(model)

    def test_03_dashed_outline_envelope(self):
        """White interior with a lighter dashed outline; dashes must be bridged vertically."""
        img = _render_cloud_diagram(dashed_outline=True)
        model = extract_age_depth_model(img, self.calibrator)
        self._assert_close_to_truth(model)

    def test_04_monotonicity_enforced(self):
        """Extracted ages must never decrease downcore."""
        model = extract_age_depth_model(_render_cloud_diagram(), self.calibrator)
        order = np.argsort(np.asarray(model.depths, dtype=float))
        ages = np.asarray(model.ages, dtype=float)[order]
        self.assertTrue(
            np.all(np.diff(ages) >= -1e-6), "extracted ages are not monotonic"
        )

    def test_05_depth_range_clipping(self):
        """depth_range clips the extracted section independently of the calibration."""
        full = extract_age_depth_model(_render_cloud_diagram(), self.calibrator)
        clipped = extract_age_depth_model(
            _render_cloud_diagram(), self.calibrator, depth_range=(100.0, 300.0)
        )

        self.assertGreater(len(full.depths), len(clipped.depths))
        self.assertGreaterEqual(float(np.min(clipped.depths)), 98.0)
        self.assertLessEqual(float(np.max(clipped.depths)), 302.0)

    def test_07_exclude_mask_erases_interference(self):
        """An exclude mask suppresses an interfering region (eraser-brush semantics)."""
        img = _render_cloud_diagram(inline_label=True)
        baseline = extract_age_depth_model(img, self.calibrator)

        mask = np.zeros((img.height, img.width), dtype=bool)
        mask[FRAME_Y0 + 440 : FRAME_Y0 + 500, FRAME_X0 + 10 : FRAME_X0 + 320] = True
        erased = extract_age_depth_model(img, self.calibrator, exclude_mask=mask)

        # The eraser must not damage the recovered curve.
        order_b = np.argsort(np.asarray(baseline.depths, dtype=float))
        order_e = np.argsort(np.asarray(erased.depths, dtype=float))
        self.assertTrue(
            np.all(np.diff(np.asarray(baseline.ages, dtype=float)[order_b]) >= -1e-6)
        )
        self.assertTrue(
            np.all(np.diff(np.asarray(erased.ages, dtype=float)[order_e]) >= -1e-6)
        )
        self._assert_close_to_truth(erased)

    def test_08_log_calibration_axis(self):
        """A logarithmic x-axis round-trips through the calibrator."""
        cal = AgeDepthAxisCalibrator(
            depth_px=[0.0, 500.0],
            depth_vals=[0.0, 500.0],
            age_px=[0.0, 300.0],
            age_vals=[100.0, 100000.0],
            age_log=True,
        )
        self.assertTrue(cal.age_log)
        mid_px = 150.0
        mid_age = cal.px2age(mid_px)
        # Geometric mid-point of a log axis
        self.assertAlmostEqual(float(mid_age), np.sqrt(100.0 * 100000.0), places=4)
        self.assertAlmostEqual(float(cal.age2px(mid_age)), mid_px, places=6)

    def test_09_inspection_arrays_are_aligned(self):
        """to_inspection_data must decimate every parallel array with the same stride."""
        model = extract_age_depth_model(_render_cloud_diagram(), self.calibrator)
        payload = model.to_inspection_data()
        px = payload["px_points"]

        self.assertEqual(payload["decimation_step"], max(1, len(model.px_y) // 400))
        n = len(px["y"])
        self.assertGreater(n, 0)
        # A single index must address all parallel arrays consistently.
        for key in ("depths", "ages", "age_min", "age_max"):
            self.assertEqual(
                len(payload[key]), n, f"{key} length differs from px_points.y"
            )
        for key in ("x_curve", "x_min", "x_max"):
            self.assertEqual(
                len(px[key]), n, f"px_points.{key} length differs from px_points.y"
            )

    def test_09b_tracks_align_with_depths(self):
        """Pixel tracks keep the same length as the depth array, and map back to it.

        This used to guard the resampling path; resampling is gone (the extractor always
        emits native per-row sampling), so the same alignment now guards the native path:
        a consumer that indexes `px_points` alongside `depths` must not read across by a
        stride factor.
        """
        model = extract_age_depth_model(
            _render_cloud_diagram(),
            self.calibrator,
            depth_range=(0.0, 500.0),
        )
        payload = model.to_inspection_data()
        px = payload["px_points"]

        self.assertEqual(len(model.px_y), len(model.depths))
        self.assertEqual(len(model.px_x_curve), len(model.depths))
        self.assertEqual(len(px["y"]), len(payload["depths"]))

        # The pixel rows must correspond to the reported depths.
        depths = np.asarray(payload["depths"], dtype=float)
        rows = np.asarray(px["y"], dtype=float)
        recovered = np.asarray(self.calibrator.px2depth(rows), dtype=float)
        self.assertTrue(
            np.allclose(recovered, depths, atol=0.2),
            "pixel rows no longer map back to their depth grid",
        )

    def test_10_degenerate_input_raises(self):
        """A depth range outside the drawn curve fails loudly rather than returning noise."""
        blank = Image.new("RGB", (900, 1100), (255, 255, 255))
        with self.assertRaises(ValueError):
            extract_age_depth_model(blank, self.calibrator)

    def test_11_x_depth_y_age_bacon_orientation(self):
        """Standard Bacon layout (X=Depth left-to-right, Y=Age bottom-to-top) extracts cleanly."""
        img = _render_cloud_diagram()
        # Transpose (W=900, H=1100) -> (W=1100, H=900) and flip vertically so
        # X runs shallow->deep (left->right) and Y runs young->old (bottom->top).
        arr = np.asarray(img).swapaxes(0, 1)[::-1, :, :].copy()
        bacon_img = Image.fromarray(arr)
        w, h = bacon_img.size  # 1100, 900

        # Original depth_px=[FRAME_Y0, FRAME_Y1] -> X=[FRAME_Y0, FRAME_Y1]
        # Original curve starts at FRAME_X1 (0 yr) at shallow depth and ends at FRAME_X0 (20000 yr).
        # After vertical flip, 0 yr sits at h - 1 - FRAME_X1 and 20000 yr sits at h - 1 - FRAME_X0.
        cal = AgeDepthAxisCalibrator(
            depth_px=[float(FRAME_Y0), float(FRAME_Y1)],
            depth_vals=[0.0, 500.0],
            age_px=[float(h - 1 - FRAME_X1), float(h - 1 - FRAME_X0)],
            age_vals=[0.0, 20000.0],
        )
        model = extract_age_depth_model(
            bacon_img,
            cal,
            axis_orientation="x_depth_y_age",
        )
        self.assertTrue(model.age_increases_downcore)
        self.assertEqual(model.axis_orientation, "x_depth_y_age")
        payload = model.to_inspection_data()
        px = payload["px_points"]
        self.assertIn("x", px)
        self.assertIn("y_curve", px)
        self.assertEqual(len(px["x"]), len(payload["depths"]))
        self.assertEqual(len(px["y_curve"]), len(payload["ages"]))
        order = np.argsort(np.asarray(model.depths, dtype=float))
        ages = np.asarray(model.ages, dtype=float)[order]
        self.assertTrue(np.all(np.diff(ages) >= -1e-6))

    def test_12_blue_14c_blocks_do_not_derail_median_or_envelope(self):
        """Blue 14C distribution blobs across the red median must not dent the envelope or derail the median."""
        from PIL import ImageDraw

        img = Image.new("RGB", (600, 600), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Draw plot frame
        draw.rectangle([60, 40, 540, 540], outline=(0, 0, 0), width=2)
        # Draw grey MCMC envelope + red median curve from (120, 60) -> (460, 520)
        for y in range(60, 521):
            t = (y - 60) / 460.0
            cx = 120.0 + 340.0 * t
            draw.line([(cx - 18, y), (cx + 18, y)], fill=(180, 180, 180), width=1)
            draw.line([(cx - 1, y), (cx + 1, y)], fill=(220, 20, 20), width=1)
        # Overlay 3 large blue 14C distribution blobs sticking far outside the envelope
        for cy in (160, 290, 420):
            t = (cy - 60) / 460.0
            cx = 120.0 + 340.0 * t
            draw.rectangle([cx - 65, cy - 5, cx + 65, cy + 5], fill=(20, 90, 235))

        cal = AgeDepthAxisCalibrator(
            depth_px=[40.0, 540.0],
            depth_vals=[0.0, 500.0],
            age_px=[60.0, 540.0],
            age_vals=[0.0, 10000.0],
        )
        model = extract_age_depth_model(img, cal)
        self.assertEqual(model.curve_channel, "chroma")
        # Envelope half-width must stay near ~18px (not inflated to 65px by blue blobs)
        px_lo = np.asarray(model.px_x_lower, dtype=float)
        px_hi = np.asarray(model.px_x_upper, dtype=float)
        self.assertLess(float(np.max(px_hi - px_lo)), 50.0)

    def test_13_black_boxplot_markers_do_not_derail_median_or_envelope(self):
        """Pure black horizontal boxplot dating markers must not derail the red median or inflate the envelope."""
        from PIL import ImageDraw

        img = Image.new("RGB", (600, 600), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([60, 40, 540, 540], outline=(0, 0, 0), width=2)
        for y in range(60, 521):
            t = (y - 60) / 460.0
            cx = 120.0 + 340.0 * t
            draw.line([(cx - 16, y), (cx + 16, y)], fill=(175, 175, 175), width=1)
            draw.line([(cx - 1, y), (cx + 1, y)], fill=(220, 20, 20), width=1)
        # Overlay pure black horizontal boxplot bars + whiskers on top of the curve
        for cy in (150, 300, 430):
            t = (cy - 60) / 460.0
            cx = 120.0 + 340.0 * t
            draw.line([(cx - 70, cy), (cx + 70, cy)], fill=(0, 0, 0), width=2)
            draw.rectangle([cx - 25, cy - 4, cx + 25, cy + 4], fill=(0, 0, 0))

        cal = AgeDepthAxisCalibrator(
            depth_px=[40.0, 540.0],
            depth_vals=[0.0, 500.0],
            age_px=[60.0, 540.0],
            age_vals=[0.0, 10000.0],
        )
        model = extract_age_depth_model(img, cal)
        self.assertEqual(model.curve_channel, "chroma")
        # Median must stay within ~4px of true line even across black boxplots
        rows = np.asarray(model.px_y, dtype=float)
        expected_x = 120.0 + 340.0 * ((rows - 60.0) / 460.0)
        err = np.abs(np.asarray(model.px_x_curve, dtype=float) - expected_x)
        self.assertLess(float(np.percentile(err, 95)), 4.0)
        # Envelope must not spike out to +/-70px
        px_lo = np.asarray(model.px_x_lower, dtype=float)
        px_hi = np.asarray(model.px_x_upper, dtype=float)
        self.assertLess(float(np.max(px_hi - px_lo)), 50.0)

    def test_grayscale_median_masks_discrete_blue_14c_bells(self):
        """黑白中值线 + 离散蓝色 14C 分布块：蓝块必须被屏蔽，不得把 95% 包络横向拉宽。"""
        h, w = 220, 260
        arr = np.full((h, w, 3), 255, dtype=np.uint8)
        # 黑色中值线：y=20..200, x 从 60 线性增至 180，带 ±5px 浅灰云
        for y in range(20, 200):
            cx = int(round(60 + (y - 20) * (120.0 / 180.0)))
            arr[y, cx - 5 : cx + 6] = (190, 190, 190)
            arr[y, cx - 1 : cx + 2] = (20, 20, 20)
        # 3 处离散蓝色 14C 分布块（横向伸出 45px，垂直各占 10px，总行占比 < 18%）
        for y_c in (65, 115, 165):
            cx = int(round(60 + (y_c - 20) * (120.0 / 180.0)))
            arr[y_c - 4 : y_c + 5, max(0, cx - 45) : min(w, cx + 46)] = (40, 100, 235)
            # 重绘穿过蓝块的黑线
            arr[y_c - 4 : y_c + 5, cx - 1 : cx + 2] = (20, 20, 20)

        cal = AgeDepthAxisCalibrator(
            depth_px=[20.0, 200.0],
            depth_vals=[0.0, 180.0],
            age_px=[60.0, 180.0],
            age_vals=[0.0, 12000.0],
        )
        model = extract_age_depth_model(
            Image.fromarray(arr),
            cal,
            roi_box=(10, 15, 250, 205),
            enforce_monotonic=True,
        )
        insp = model.to_inspection_data()
        px_lo = np.asarray(insp["px_points"]["x_lower"], dtype=float)
        px_hi = np.asarray(insp["px_points"]["x_upper"], dtype=float)
        # 若蓝块未屏蔽，包络全宽会被拉到 80-90px；屏蔽后应紧贴 ±5px 灰云（< 22px）
        self.assertLess(float(np.max(px_hi - px_lo)), 22.0)

    def test_detached_dashed_95_envelope_tracked_across_white_gap(self):
        """无灰云填充、由白隙隔开的两条 95% 细虚线包络应被定向串联，不得塌陷到中值线上。"""
        h, w = 220, 260
        arr = np.full((h, w, 3), 255, dtype=np.uint8)
        for y in range(20, 200):
            cx = int(round(65 + (y - 20) * (110.0 / 180.0)))
            # 实心黑中值线
            arr[y, cx - 1 : cx + 2] = (15, 15, 15)
            # 两侧距中值线 ±16px 的独立 95% 虚线（6px 画 4px 虚线）
            if (y % 6) < 4:
                arr[y, cx - 17 : cx - 15] = (60, 60, 60)
                arr[y, cx + 16 : cx + 18] = (60, 60, 60)

        cal = AgeDepthAxisCalibrator(
            depth_px=[20.0, 200.0],
            depth_vals=[0.0, 180.0],
            age_px=[65.0, 175.0],
            age_vals=[0.0, 11000.0],
        )
        model = extract_age_depth_model(
            Image.fromarray(arr),
            cal,
            roi_box=(10, 15, 250, 205),
            enforce_monotonic=True,
        )
        insp = model.to_inspection_data()
        px_lo = np.asarray(insp["px_points"]["x_lower"], dtype=float)
        px_hi = np.asarray(insp["px_points"]["x_upper"], dtype=float)
        med_width = float(np.median(px_hi - px_lo))
        # 期望全宽约 32px（±16px），绝不能塌陷到 2-4px
        self.assertGreater(med_width, 24.0)
        self.assertLess(med_width, 40.0)


if __name__ == "__main__":
    unittest.main()
