"""Regression tests for 95% envelope extraction under blue 14C dating-blob occlusion."""

from __future__ import annotations

import numpy as np
from PIL import Image

from straditize_core.age_depth_model import AgeDepthAxisCalibrator
from straditize_core.age_depth_tracer import extract_age_depth_model


def test_envelope_does_not_pinch_or_bloat_at_blue_dating_blobs() -> None:
    """Blue 14C clouds drawn over a red median + grey envelope must not pinch the CI band."""
    h, w = 240, 240
    arr = np.full((h, w, 3), 255, dtype=np.uint8)

    # Axes inside margins so auto-ROI detects frame cleanly
    arr[20:220, 30] = [0, 0, 0]
    arr[220, 30:220] = [0, 0, 0]

    blob_rows = (80, 125, 170)
    for y in range(25, 215):
        cx = int(round(65 + 0.55 * (y - 25)))
        # Grey 95% envelope cloud of half-width 20 px
        lo = max(32, cx - 20)
        hi = min(215, cx + 20)
        arr[y, lo : hi + 1] = [195, 195, 195]
        # Slightly darker dashed boundary at +-20 px
        if (y // 3) % 2 == 0:
            arr[y, lo : lo + 2] = [110, 110, 110]
            arr[y, hi - 1 : hi + 1] = [110, 110, 110]
        # Red median stroke (width 3 px)
        arr[y, cx - 1 : cx + 2] = [210, 30, 30]

    # Overlay 3 bright blue 14C dating blobs covering the grey cloud + extending +/-35 px
    for by in blob_rows:
        cx = int(round(65 + 0.55 * (by - 25)))
        for dy in range(-5, 6):
            y = by + dy
            half_blue = 36 - abs(dy) * 4
            x0 = max(32, cx - half_blue)
            x1 = min(218, cx + half_blue)
            for x in range(x0, x1 + 1):
                # Keep red center visible at the core, blue elsewhere
                if abs(x - cx) <= 1:
                    arr[y, x] = [210, 30, 30]
                else:
                    arr[y, x] = [25, 45, 235]

    img = Image.fromarray(arr)
    cal = AgeDepthAxisCalibrator(
        depth_px=(25.0, 215.0),
        depth_vals=(0.0, 190.0),
        age_px=(30.0, 220.0),
        age_vals=(0.0, 1900.0),
    )

    model = extract_age_depth_model(
        img,
        cal,
        roi_box=(32, 24, 219, 216),
        curve_channel="auto",
        enforce_monotonic=True,
    )

    assert model.has_envelope
    assert model.px_x_lower is not None and model.px_x_upper is not None

    px_widths = model.px_x_upper - model.px_x_lower
    assert float(px_widths.min()) > 26.0, f"Envelope pinched under blue blob: min width={px_widths.min():.2f} px"
    assert float(px_widths.max()) < 54.0, f"Envelope bloated onto blue tails: max width={px_widths.max():.2f} px"
