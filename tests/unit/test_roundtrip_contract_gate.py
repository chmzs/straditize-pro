"""End-to-end persistence roundtrip contract gate.

Verifies that every critical column, group, control-point, and age-depth field
survives ``save_project -> load_project -> _payload_column / get_age_depth_inspection``
without silent field drops.
"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from straditize_core.rpc_methods.system import _payload_column
from straditize_core.session import StraditizeSession


def test_full_save_load_payload_roundtrip_preserves_all_contract_fields(tmp_path) -> None:
    arr = np.full((120, 160, 3), 255, dtype=np.uint8)
    arr[15:105, 16:46, :] = 25
    img_path = tmp_path / "roundtrip.png"
    Image.fromarray(arr).save(img_path)

    sess = StraditizeSession()
    sess.load_image(str(img_path))
    sess.data_xlim = [10, 150]
    sess.data_ylim = [10, 110]
    sess.rois = [
        {
            "id": "roi_1",
            "name": "Main",
            "xlim": [10, 150],
            "ylim": [10, 110],
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "Pollen",
                    "unit": "%",
                    "plot_type": "area",
                    "scale_type": "linear",
                    "threshold": 145.0,
                    "target_colors": ["#2E9E2E"],
                    "exclude_colors": ["#FDD9B4"],
                    "texture_mode": "fill",
                    "axis_stroke_px": 3.0,
                }
            ],
        }
    ]
    sess.active_roi_id = "roi_1"
    sess.primary_roi_id = "roi_1"
    sess.columns = [
        {
            "id": "taxa_0",
            "col_index": 0,
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "name": "Pinus",
            "species": "Pinus",
            "start": 10,
            "end": 120,
            "startX": 10,
            "endX": 120,
            "axis_stroke_px": 4.0,
            "exaggeration_mult": 5.0,
            "is_locked": True,
        }
    ]
    sess.column_points = {
        0: [
            {"row": 20, "x": 30.0, "source": "main_1x"},
            {"row": 50, "x": 70.0, "source": "exagg_5x"},
            {"row": 90, "x": 35.0, "source": "main_1x"},
        ]
    }
    sess.control_points = {0: {20: 30.0, 50: 70.0, 90: 35.0}}
    sess.manual_points = {0: {90: {"x": 35.0, "kind": "manual", "source": "main_1x"}}}

    # Manual age-depth model without prior auto-extract
    calib_state = {
        "depth_px": [10.0, 110.0],
        "depth_vals": [0.0, 100.0],
        "age_px": [20.0, 120.0],
        "age_vals": [0.0, 5000.0],
        "depth_unit": "cm",
        "age_unit": "cal yrBP",
        "depth_log": False,
        "age_log": False,
        "axis_orientation": "x_age_y_depth",
        "calib_markers": [
            {"kind": "ageA", "x": 20.0, "y": 115.0},
            {"kind": "ageB", "x": 120.0, "y": 115.0},
            {"kind": "depthA", "x": 15.0, "y": 10.0},
            {"kind": "depthB", "x": 15.0, "y": 110.0},
        ],
    }
    sess.update_age_depth_model(
        depths=[0.0, 50.0, 100.0],
        ages=[0.0, 2500.0, 5000.0],
        metadata={"curve_type": "manual", "depth_unit": "cm", "age_unit": "cal yrBP"},
        calib_state=calib_state,
    )

    proj_path = tmp_path / "full_roundtrip.json"
    sess.save_project(str(proj_path))

    # Reload into a brand-new session
    sess2 = StraditizeSession()
    sess2.load_project(str(proj_path))

    # 1. Group fields survived
    grp = sess2.rois[0]["x_groups"][0]
    assert grp["threshold"] == pytest.approx(145.0)
    assert grp["target_colors"] == ["#2E9E2E"]
    assert grp["exclude_colors"] == ["#FDD9B4"]
    assert grp["texture_mode"] == "fill"
    assert grp["axis_stroke_px"] == pytest.approx(3.0)

    # 2. Column & control point payload fields survived
    col0 = dict(sess2.columns[0], col_index=0)
    payload = _payload_column(sess2, col0)
    assert payload["isLocked"] is True
    assert payload["axis_stroke_px"] == pytest.approx(4.0)
    assert payload["exaggeration_mult"] == pytest.approx(5.0)
    pts_by_y = {int(p["y"]): p for p in payload["controlPoints"]}
    assert pts_by_y[20]["source"] == "main_1x" and pts_by_y[20]["isManual"] is False
    assert pts_by_y[50]["source"] == "exagg_5x" and pts_by_y[50]["isManual"] is False
    assert pts_by_y[90]["source"] == "main_1x" and pts_by_y[90]["isManual"] is True

    # 3. Manual age-depth calib_state + px_points survived
    ad = sess2.get_age_depth_inspection()
    assert ad["has_model"] is True
    assert ad["calib_state"]["depth_vals"] == [0.0, 100.0]
    assert len(ad["inspection"]["px_points"]["y"]) == 3
    assert ad["inspection"]["px_points"]["y"][1] == pytest.approx(60.0)
    assert ad["inspection"]["px_points"]["x_curve"][1] == pytest.approx(70.0)
