"""Regression test for issue #151: clearing group calibration via roi_group_update."""

from __future__ import annotations

import pytest

from straditize_core.protocol import CALIBRATION_ERROR, INVALID_PARAMS, JsonRpcError
from straditize_core.session import StraditizeSession
from straditize_core.session_parts.xscale import resolve_column_scale


def test_clear_group_slope_returns_columns_to_uncalibrated() -> None:
    session = StraditizeSession()
    session.is_calibrated = True
    session.y_scale = {"slope": 1.0, "intercept": 0.0}
    session.depth_calib = {"top_px": 0.0, "top_cm": 0.0, "bottom_px": 100.0, "bottom_cm": 100.0}
    session.rois = [
        {
            "id": "roi_1",
            "name": "pollen",
            "name_source": "user",
            "ylim": [0, 100],
            "x_groups": [
                {
                    "id": "roi_1_grp1",
                    "name": "默认组",
                    "unit": "%",
                    "value_per_px": 0.4,
                    "calib_mark": {"px": 200.0, "reading": 40.0, "dist": 100.0},
                }
            ],
            "default_group_id": "roi_1_grp1",
        }
    ]
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "x_group_id": "roi_1_grp1",
            "start": 100.0,
            "end": 200.0,
        }
    ]
    session.column_points = {0: [{"row": 10, "x": 150.0}]}

    # Before clear: calibrated via group_slope
    before_scale = resolve_column_scale(session, session.columns[0], 0)
    assert before_scale.calibrated is True
    assert before_scale.source == "group_slope"
    assert session.get_export_readiness()["calibrated_count"] == 1

    # Clear group calibration with None
    res = session.roi_group_update(
        "roi_1", "roi_1_grp1", {"value_per_px": None, "calib_mark": None}
    )
    assert "value_per_px" not in res["group"]
    assert "calib_mark" not in res["group"]

    # After clear: uncalibrated, readiness reports 0/1, export_data raises CALIBRATION_ERROR
    after_scale = resolve_column_scale(session, session.columns[0], 0)
    assert after_scale.calibrated is False
    readiness = session.get_export_readiness()
    assert readiness["calibrated_count"] == 0
    assert len(readiness["uncalibrated_columns"]) == 1

    with pytest.raises(JsonRpcError) as exc_info:
        session.export_data(format="csv", dataset="samples")
    assert exc_info.value.code == CALIBRATION_ERROR

    # Zero or non-numeric value_per_px must still be rejected
    with pytest.raises(JsonRpcError) as zero_exc:
        session.roi_group_update("roi_1", "roi_1_grp1", {"value_per_px": 0})
    assert zero_exc.value.code == INVALID_PARAMS


def test_roi_group_remove_reassigns_columns_including_none_roi_id() -> None:
    """Deleting a non-default group must reassign all its columns (even roi_id=None) back to fallback."""
    session = StraditizeSession()
    session.rois = [
        {
            "id": "roi_1",
            "name": "pollen",
            "xlim": [10, 200],
            "ylim": [10, 200],
            "default_group_id": "roi_1_grp1",
            "x_groups": [
                {"id": "roi_1_grp1", "name": "默认组", "unit": "%", "plot_type": "area", "scale_type": "linear"},
                {"id": "roi_1_grp2", "name": "组 2", "unit": "%", "plot_type": "area", "scale_type": "linear"},
            ],
        }
    ]
    session.primary_roi_id = "roi_1"
    session.columns = [
        {"col_index": 0, "name": "Pinus", "roi_id": "roi_1", "x_group_id": "roi_1_grp2"},
        {"col_index": 1, "name": "Picea", "roi_id": None, "x_group_id": "roi_1_grp2"},
    ]

    res = session.roi_group_remove("roi_1", "roi_1_grp2")
    assert res["fallback_group_id"] == "roi_1_grp1"
    assert res["reassigned_columns_count"] == 2
    assert session.columns[0]["x_group_id"] == "roi_1_grp1"
    assert session.columns[1]["x_group_id"] == "roi_1_grp1"
