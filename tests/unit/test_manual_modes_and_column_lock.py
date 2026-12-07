"""Regression tests for Age-Depth manual mode persistence, column lock, and clear-to-manual."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image

from straditize_core.protocol import STATE_ERROR, JsonRpcError
from straditize_core.rpc_methods.system import _payload_column
from straditize_core.session import StraditizeSession


def _make_two_column_session(tmp_path) -> StraditizeSession:
    arr = np.full((100, 140, 3), 255, dtype=np.uint8)
    # Column 0: x in [10, 60], filled area from x=12 to x=35
    arr[15:85, 12:36] = 20
    # Column 1: x in [70, 130], filled area from x=72 to x=110
    arr[15:85, 72:111] = 20
    img_path = tmp_path / "two_cols.png"
    Image.fromarray(arr).save(img_path)

    sess = StraditizeSession()
    sess.load_image(str(img_path))
    sess.data_xlim = [0, 140]
    sess.data_ylim = [10, 90]
    sess.extract_foreground(threshold=128, mode="binary")
    sess.columns = [
        {"name": "ColA", "species": "ColA", "start": 10, "end": 60, "startX": 10, "endX": 60},
        {"name": "ColB", "species": "ColB", "start": 70, "end": 130, "startX": 70, "endX": 130},
    ]
    sess.digitize(0)
    sess.digitize(1)
    return sess


def test_agedepth_manual_mode_persists_calib_state_without_auto_extract():
    sess = StraditizeSession()
    calib_state = {
        "depth_px": [100.0, 500.0],
        "depth_vals": [0.0, 200.0],
        "age_px": [50.0, 450.0],
        "age_vals": [0.0, 10000.0],
        "depth_unit": "cm",
        "age_unit": "cal yrBP",
        "depth_log": False,
        "age_log": False,
        "axis_orientation": "x_age_y_depth",
        "calib_markers": [
            {"kind": "ageA", "x": 50.0, "y": 510.0},
            {"kind": "ageB", "x": 450.0, "y": 510.0},
            {"kind": "depthA", "x": 40.0, "y": 100.0},
            {"kind": "depthB", "x": 40.0, "y": 500.0},
        ],
    }

    res = sess.update_age_depth_model(
        depths=[0.0, 100.0, 200.0],
        ages=[0.0, 5000.0, 10000.0],
        metadata={"curve_type": "manual", "depth_unit": "cm", "age_unit": "cal yrBP"},
        calib_state=calib_state,
    )
    assert res["success"] is True

    insp = sess.get_age_depth_inspection()
    assert insp["has_model"] is True
    assert insp["calib_state"]["depth_vals"] == [0.0, 200.0]
    px = insp["inspection"]["px_points"]
    assert len(px["y"]) == 3
    assert len(px["x_curve"]) == 3
    assert px["y"][1] == pytest.approx(300.0)
    assert px["x_curve"][1] == pytest.approx(250.0)


def test_column_lock_protects_from_redigitize_and_manual_edits(tmp_path):
    sess = _make_two_column_session(tmp_path)
    # Add a distinct manual point on col 0 before locking
    sess.point_add(0, y=50, x=48.0, kind="manual")
    before_pts_0 = list(sess.column_points[0])
    before_ctrls_0 = dict(sess.control_points[0])

    # Lock column 0
    sess.column_update(0, {"is_locked": True})
    assert sess.columns[0]["is_locked"] is True

    col0 = dict(sess.columns[0], col_index=0)
    formatted = _payload_column(sess, col0)
    assert formatted["isLocked"] is True

    # Mutations on locked column must fail with STATE_ERROR
    with pytest.raises(JsonRpcError) as exc_add:
        sess.point_add(0, y=40, x=42.0)
    assert exc_add.value.code == STATE_ERROR

    with pytest.raises(JsonRpcError) as exc_rm:
        sess.point_remove(0, y=50)
    assert exc_rm.value.code == STATE_ERROR

    with pytest.raises(JsonRpcError) as exc_set:
        sess.set_control_points(0, [{"row": 20, "x": 30.0, "manual": True}])
    assert exc_set.value.code == STATE_ERROR

    with pytest.raises(JsonRpcError) as exc_clr:
        sess.clear_column_points(0)
    assert exc_clr.value.code == STATE_ERROR

    # Single digitize skips locked column
    dig_res = sess.digitize(0, reset_manual=True)
    assert dig_res.get("skipped_locked") is True
    assert sess.control_points[0] == before_ctrls_0

    # Batch redigitize skips locked column 0 and updates unlocked column 1
    batch_res = sess.redigitize_all_columns(reset_manual=True)
    assert batch_res["success"] is True
    assert batch_res["skipped_locked_count"] == 1
    assert batch_res["columns_count"] == 1
    assert sess.control_points[0] == before_ctrls_0
    assert sess.column_points[0] == before_pts_0


def test_clear_column_points_enables_pure_manual_reconstruction(tmp_path):
    sess = _make_two_column_session(tmp_path)

    res_clear = sess.clear_column_points(0)
    assert res_clear["success"] is True
    assert sess.column_points[0] == []
    assert sess.control_points[0] == {}

    res_sync = sess.set_control_points(
        0,
        [
            {"row": 20, "x": 25.0, "manual": True},
            {"row": 60, "x": 45.0, "manual": True},
        ],
    )
    assert res_sync["action"] == "manual_rebuilt"
    assert res_sync["control_points_count"] == 2
    assert len(sess.column_points[0]) >= 40
    by_row = {int(p["row"]): float(p["x"]) for p in sess.column_points[0]}
    assert by_row[20] == pytest.approx(25.0)
    assert by_row[40] == pytest.approx(35.0)
    assert by_row[60] == pytest.approx(45.0)
