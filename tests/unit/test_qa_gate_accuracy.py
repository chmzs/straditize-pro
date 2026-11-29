"""Regression test for issue #179: QA composition gate must not suffer from -0.5px cumulative bias."""

from __future__ import annotations

from pathlib import Path
import numpy as np
from PIL import Image

from straditize_core.session import StraditizeSession


def test_qa_composition_gate_matches_nominal_sums_without_subpixel_bias(
    tmp_path: Path,
):
    """Three-column synthetic diagram with nominal sums 100%, 101%, 103% must gate accurately."""
    img = np.full((60, 360, 3), 255, dtype=np.uint8)
    for sx in (40, 140, 240):
        img[:, sx : sx + 2] = 0

    # 100px = 50% (vpp = 0.5 %/px):
    # row 10 -> 40 + 30 + 30 = 100% (widths 80, 60, 60 px)
    # row 25 -> 40 + 31 + 30 = 101% (widths 80, 62, 60 px)
    # row 40 -> 43 + 30 + 30 = 103% (widths 86, 60, 60 px)
    for row_px, widths in [(10, (80, 60, 60)), (25, (80, 62, 60)), (40, (86, 60, 60))]:
        for sx, width in zip((40, 140, 240), widths):
            img[row_px - 2 : row_px + 3, sx + 2 : sx + 2 + width] = 0

    img_path = tmp_path / "synth_qa_gate.png"
    Image.fromarray(img).save(img_path)

    session = StraditizeSession()
    session.load_image(str(img_path))
    roi_id = session.rois[0]["id"]
    session.roi_update(
        roi_id=roi_id, x0=40.0, x1=340.0, y0=0.0, y1=60.0, composition=True
    )
    session.columns = [
        {
            "col_index": idx,
            "name": f"Taxon{idx}",
            "roi_id": roi_id,
            "startX": float(sx),
            "endX": float(sx + 100),
            "x_ticks": [
                {"px": float(sx + 2), "value": 0.0},
                {"px": float(sx + 102), "value": 50.0},
            ],
            "scale_type": "linear",
            "plot_type": "area",
        }
        for idx, sx in enumerate((40, 140, 240))
    ]
    session.samples = [
        {"row_px": 10, "depth": 10.0, "source": "manual"},
        {"row_px": 25, "depth": 25.0, "source": "manual"},
        {"row_px": 40, "depth": 40.0, "source": "manual"},
    ]

    for idx in range(3):
        session.digitize(idx)

    qa_tol2 = session.qa_summarize(roi_id=roi_id, tolerance=2.0)
    assert abs(qa_tol2["sum"]["min"] - 100.0) < 0.05
    assert abs(qa_tol2["sum"]["p50"] - 101.0) < 0.05
    assert abs(qa_tol2["sum"]["max"] - 103.0) < 0.05
    assert [v["depth"] for v in qa_tol2["violations_over"]] == [40.0]

    qa_tol0 = session.qa_summarize(roi_id=roi_id, tolerance=0.0)
    assert [v["depth"] for v in qa_tol0["violations_over"]] == [25.0, 40.0]

    qa_tol3 = session.qa_summarize(roi_id=roi_id, tolerance=3.0)
    assert qa_tol3["violations_over"] == []
