# -*- coding: utf-8 -*-
"""Modifying ``axis_stroke_px`` on a calibrated group/column automatically recomputes
``value_per_px`` and ``calib_mark.dist`` from the persisted tick anchor so the
calibrated tick line stays locked to its physical pixel position.
"""

from __future__ import annotations

from typing import Any

import pytest

from straditize_core.rpc_server import create_rpc_dispatcher
from straditize_core.session import StraditizeSession
from straditize_core.session_parts.xscale import (
    DEFAULT_AXIS_STROKE_PX,
    resolve_axis_stroke,
    resolve_column_scale,
)

ROI_ID = "roi_1"
GRP_ID = "roi_1_grp1"


def _rpc(dispatcher: Any, method: str, **params: Any) -> dict[str, Any]:
    return dispatcher.handle_object(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    )


def _ok(response: dict[str, Any], what: str) -> dict[str, Any]:
    assert "error" not in response, f"{what} failed: {response.get('error')}"
    return response["result"]


def _make_session(
    *,
    group_stroke: float | None = 2.0,
    calib_mark: dict[str, Any] | None = None,
    value_per_px: float | None = 1.0,
    col0_stroke: float | None = None,
) -> tuple[StraditizeSession, Any]:
    session = StraditizeSession()
    group: dict[str, Any] = {
        "id": GRP_ID,
        "name": "Group 1",
        "unit": "%",
        "plot_type": "area",
        "scale_type": "linear",
    }
    if group_stroke is not None:
        group["axis_stroke_px"] = group_stroke
    if value_per_px is not None:
        group["value_per_px"] = value_per_px
    if calib_mark is not None:
        group["calib_mark"] = dict(calib_mark)

    session.rois = [
        {
            "id": ROI_ID,
            "name": "pollen",
            "xlim": [0, 500],
            "ylim": [0, 500],
            "x_groups": [group],
            "default_group_id": GRP_ID,
        }
    ]
    session.primary_roi_id = ROI_ID
    session.active_roi_id = ROI_ID

    col0: dict[str, Any] = {
        "id": "col_0",
        "col_index": 0,
        "name": "Pinus",
        "start": 100.0,
        "startX": 100.0,
        "end": 250.0,
        "endX": 250.0,
        "roi_id": ROI_ID,
        "x_group_id": GRP_ID,
    }
    if col0_stroke is not None:
        col0["axis_stroke_px"] = col0_stroke

    col1: dict[str, Any] = {
        "id": "col_1",
        "col_index": 1,
        "name": "Betula",
        "start": 250.0,
        "startX": 250.0,
        "end": 400.0,
        "endX": 400.0,
        "roi_id": ROI_ID,
        "x_group_id": GRP_ID,
    }
    session.columns = [col0, col1]
    session.taxa_names = ["Pinus", "Betula"]
    dispatcher = create_rpc_dispatcher(session)
    return session, dispatcher


def test_group_axis_stroke_change_recomputes_slope_and_locks_tick_px() -> None:
    calib_mark = {"px": 162, "reading": 60.0, "dist": 60.0, "col_id": "col_0"}
    session, dispatcher = _make_session(
        group_stroke=2.0, calib_mark=calib_mark, value_per_px=1.0
    )

    # Increase axis_stroke_px from 2 -> 5: 0-point moves from 102 -> 105,
    # so distance to fixed tick px=162 becomes 57 and value_per_px becomes 60/57.
    res = _ok(
        _rpc(
            dispatcher,
            "roi.groupUpdate",
            roi_id=ROI_ID,
            group_id=GRP_ID,
            updates={"axis_stroke_px": 5.0},
        ),
        "update group axis_stroke_px=5",
    )
    updated_group = res["group"]
    assert updated_group["calib_mark"]["dist"] == pytest.approx(57.0)
    assert updated_group["value_per_px"] == pytest.approx(60.0 / 57.0)

    # Physical invariant: 60 grid line stays pinned to px=162 via resolve_column_scale.
    scale = resolve_column_scale(session, session.columns[0], 0)
    assert scale.abs_px0 == pytest.approx(105.0)
    assert scale.abs_px0 + 60.0 / updated_group["value_per_px"] == pytest.approx(162.0)

    # Resetting axis_stroke_px to None restores default stroke (2.0px), dist=60, slope=1.0.
    res_reset = _ok(
        _rpc(
            dispatcher,
            "roi.groupUpdate",
            roi_id=ROI_ID,
            group_id=GRP_ID,
            updates={"axis_stroke_px": None},
        ),
        "reset group axis_stroke_px=None",
    )
    reset_group = res_reset["group"]
    assert resolve_axis_stroke(None, reset_group) == pytest.approx(DEFAULT_AXIS_STROKE_PX)
    assert reset_group["calib_mark"]["dist"] == pytest.approx(60.0)
    assert reset_group["value_per_px"] == pytest.approx(1.0)


def test_explicit_value_per_px_not_overwritten_when_updating_axis_stroke() -> None:
    calib_mark = {"px": 162, "reading": 60.0, "dist": 60.0, "col_id": "col_0"}
    _, dispatcher = _make_session(
        group_stroke=2.0, calib_mark=calib_mark, value_per_px=1.0
    )

    res = _ok(
        _rpc(
            dispatcher,
            "roi.groupUpdate",
            roi_id=ROI_ID,
            group_id=GRP_ID,
            updates={"axis_stroke_px": 4.0, "value_per_px": 0.5},
        ),
        "explicit slope with axis_stroke_px",
    )
    assert res["group"]["value_per_px"] == pytest.approx(0.5)


def test_group_without_calib_mark_keeps_slope_untouched() -> None:
    _, dispatcher = _make_session(
        group_stroke=2.0, calib_mark=None, value_per_px=0.5
    )

    res = _ok(
        _rpc(
            dispatcher,
            "roi.groupUpdate",
            roi_id=ROI_ID,
            group_id=GRP_ID,
            updates={"axis_stroke_px": 5.0},
        ),
        "update stroke without calib_mark",
    )
    assert res["group"]["value_per_px"] == pytest.approx(0.5)
    assert "calib_mark" not in res["group"]


def test_column_axis_stroke_override_recomputes_only_for_calib_column() -> None:
    calib_mark = {"px": 162, "reading": 60.0, "dist": 60.0, "col_id": "col_0"}
    session, dispatcher = _make_session(
        group_stroke=2.0, calib_mark=calib_mark, value_per_px=1.0
    )

    # Updating non-calibration column (col_1) must not alter the group slope.
    res_other = _ok(
        _rpc(
            dispatcher,
            "column.update",
            col_index=1,
            updates={"axis_stroke_px": 6.0},
        ),
        "update non-calib column stroke",
    )
    assert "updated_group" not in res_other
    assert session.rois[0]["x_groups"][0]["value_per_px"] == pytest.approx(1.0)

    # Updating the calibration column (col_0) recomputes group slope & returns updated_group.
    res_calib = _ok(
        _rpc(
            dispatcher,
            "column.update",
            col_index=0,
            updates={"axis_stroke_px": 5.0},
        ),
        "update calib column stroke",
    )
    assert "updated_group" in res_calib
    assert res_calib["updated_group"]["calib_mark"]["dist"] == pytest.approx(57.0)
    assert res_calib["updated_group"]["value_per_px"] == pytest.approx(60.0 / 57.0)

    # Because col_0 now has its own override (5.0), changing group stroke to 3.0 leaves
    # col_0's effective stroke at 5.0 and thus preserves value_per_px == 60/57.
    res_grp = _ok(
        _rpc(
            dispatcher,
            "roi.groupUpdate",
            roi_id=ROI_ID,
            group_id=GRP_ID,
            updates={"axis_stroke_px": 3.0},
        ),
        "update group stroke while calib column has override",
    )
    assert res_grp["group"]["calib_mark"]["dist"] == pytest.approx(57.0)
    assert res_grp["group"]["value_per_px"] == pytest.approx(60.0 / 57.0)

    # Clearing col_0 override falls back to group stroke (3.0) -> dist = 59.0, slope = 60/59.
    res_clear = _ok(
        _rpc(
            dispatcher,
            "column.update",
            col_index=0,
            updates={"axis_stroke_px": None},
        ),
        "clear calib column override",
    )
    assert res_clear["updated_group"]["calib_mark"]["dist"] == pytest.approx(59.0)
    assert res_clear["updated_group"]["value_per_px"] == pytest.approx(60.0 / 59.0)
