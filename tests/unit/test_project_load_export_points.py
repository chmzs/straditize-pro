"""Regression test for issue #176: project.load + empty-list column_points must fill points."""

from __future__ import annotations

import base64
import io
import os
import tempfile

import numpy as np
import pandas as pd
from PIL import Image

from straditize_core.session import StraditizeSession


def _build_tar_with_controls() -> tuple[str, str]:
    s1 = StraditizeSession()
    arr = np.full((100, 300, 3), 255, dtype=np.uint8)
    arr[10:90, 100:150] = 0
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as img_f:
        Image.fromarray(arr).save(img_f.name)
        img_path = img_f.name

    s1.load_image(img_path)
    s1.rois = [
        {"id": "roi_1", "name": "pollen", "name_source": "user", "xlim": [0, 300], "ylim": [0, 100]}
    ]
    s1.primary_roi_id = "roi_1"
    s1.is_calibrated = True
    s1.y_scale = {"slope": 1.0, "intercept": 0.0}
    s1.depth_calib = {
        "top_px": 0.0,
        "top_cm": 0.0,
        "bottom_px": 100.0,
        "bottom_cm": 100.0,
        "unit": "cm",
        "primary_axis": "depth",
    }
    s1.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "start": 100.0,
            "end": 200.0,
            "x_ticks": [
                {"px": 100.0, "val": 0.0},
                {"px": 200.0, "val": 100.0},
            ],
            "unit": "%",
        }
    ]
    s1.samples = [{"horizon_id": "H0001", "row_px": 20, "depth": 20.0}]
    s1.control_points = {0: {10: 150.0, 50: 150.0}}
    tar_res = s1.project_save(format="tar")
    tar_bytes = base64.b64decode(tar_res["tar_base64"])
    with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as tf:
        tf.write(tar_bytes)
        tar_path = tf.name
    return tar_path, img_path


def test_project_load_populates_column_points_for_export_and_qa() -> None:
    tar_path, img_path = _build_tar_with_controls()
    try:
        s2 = StraditizeSession()
        # Simulate stale empty-list dict {0: []} before or after load
        s2.column_points = {0: []}
        s2.project_load(tar_path)
        assert s2.column_points.get(0), "project_load should populate column_points from controls"

        csv_res = s2.export_data("csv")
        df = pd.read_csv(io.StringIO(csv_res["csv"]))
        assert float(df["Pinus"].iloc[0]) > 40.0

        # Also verify lazy fill when column_points is {0: []} (non-empty dict, empty lists)
        s2.column_points = {0: []}
        qa = s2.qa_summarize()
        assert qa["n_horizons_empty"] == 0
        assert qa["sum"]["max"] > 40.0

        s2.column_points = {0: []}
        csv_res2 = s2.export_data("csv")
        df2 = pd.read_csv(io.StringIO(csv_res2["csv"]))
        assert float(df2["Pinus"].iloc[0]) > 40.0
    finally:
        for p in (tar_path, img_path):
            if os.path.exists(p):
                os.unlink(p)
