"""Regression tests for single control point per row invariant, edge deletion & truth sync."""

from __future__ import annotations

from straditize_core.session import StraditizeSession


def _make_digitized_session() -> StraditizeSession:
    session = StraditizeSession()
    session._init_export()
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "x_ticks": [{"px": 0.0, "value": 0.0}, {"px": 100.0, "value": 100.0}],
        }
    ]
    # Vertical axis + silhouette spanning rows 100..119 (y0=100, y1=120)
    session.column_points = {
        0: [{"row": r, "x": 10.0 if r in (100, 119) else 40.0} for r in range(100, 120)]
    }
    session.control_points = {0: {100: 10.0, 105: 40.0, 110: 55.0, 115: 70.0, 119: 10.0}}
    session.data_ylim = [100, 120]
    session.is_calibrated = True
    session.y_scale = {"slope": 1.0, "intercept": 0.0}
    return session


def test_set_control_points_manual_wins_same_row_and_returns_authoritative_points() -> None:
    session = _make_digitized_session()
    existing = session.control_points[0]
    sorted_rows = sorted(existing)
    mid_row = sorted_rows[len(sorted_rows) // 2]

    # Put new manual point BEFORE stale auto point on exact same integer row
    payload = [{"row": mid_row, "x": 65.0, "manual": True}]
    for r in sorted_rows:
        payload.append({"row": r, "x": float(existing[r]), "manual": False})

    res = session.set_control_points(0, payload)
    assert "control_points" in res
    auth = res["control_points"]
    auth_rows = [p["row"] for p in auth]
    assert auth_rows == sorted(set(auth_rows))

    mid_entry = next(p for p in auth if p["row"] == mid_row)
    assert mid_entry["x"] == 65.0
    assert mid_entry["manual"] is True

    curve_by_row = {int(p["row"]): float(p["x"]) for p in res["points"]}
    assert curve_by_row[mid_row] == 65.0


def test_set_control_points_preserves_adjacent_rows_without_skipping() -> None:
    """Adjacent points 1 px apart on distinct rows must BOTH be kept and rendered on the curve."""
    session = _make_digitized_session()
    existing = session.control_points[0]
    sorted_rows = sorted(existing)
    mid_row = sorted_rows[len(sorted_rows) // 2]

    payload = [
        {"row": int(r), "x": float(existing[r]), "manual": False}
        for r in sorted_rows
        if r not in (mid_row, mid_row + 1)
    ]
    payload.append({"row": mid_row, "x": 70.0, "manual": True})
    payload.append({"row": mid_row + 1, "x": 30.0, "manual": True})

    res = session.set_control_points(0, payload)
    auth_by_row = {int(p["row"]): p for p in res["control_points"]}
    assert auth_by_row[mid_row]["x"] == 70.0
    assert auth_by_row[mid_row + 1]["x"] == 30.0

    curve_by_row = {int(p["row"]): float(p["x"]) for p in res["points"]}
    assert curve_by_row[mid_row] == 70.0
    assert curve_by_row[mid_row + 1] == 30.0


def test_deleting_bottom_edge_anchor_updates_curve_without_resurrecting_corner() -> None:
    """Deleting a bogus bottom-edge anchor (last_row=119) must move the curve instead of re-injecting it."""
    session = _make_digitized_session()
    # Bottom anchor at 119 has x=10.0; anchor above it at 115 has x=70.0
    payload = [
        {"row": 100, "x": 10.0, "manual": False},
        {"row": 105, "x": 40.0, "manual": False},
        {"row": 110, "x": 55.0, "manual": False},
        {"row": 115, "x": 70.0, "manual": False},
    ]
    res = session.set_control_points(0, payload)

    auth_rows = [int(p["row"]) for p in res["control_points"]]
    assert 119 not in auth_rows, "Deleted edge anchor 119 must not be resurrected"

    curve_by_row = {int(p["row"]): float(p["x"]) for p in res["points"]}
    assert curve_by_row[119] == 70.0, f"Expected curve bottom at row 119 to follow row 115 (70.0), got {curve_by_row[119]}"


def test_point_on_bottom_roi_border_y1_clamps_to_last_row() -> None:
    """Clicking on bottom ROI border row y1 (120) must clamp to last_row (119) and update curve."""
    session = _make_digitized_session()
    payload = [
        {"row": 100, "x": 10.0, "manual": False},
        {"row": 115, "x": 70.0, "manual": False},
        {"row": 119, "x": 10.0, "manual": False},
        {"row": 120, "x": 85.0, "manual": True},  # right on y1 border
    ]
    res = session.set_control_points(0, payload)
    auth_by_row = {int(p["row"]): p for p in res["control_points"]}
    assert 120 not in auth_by_row
    assert auth_by_row[119]["x"] == 85.0
    assert auth_by_row[119]["manual"] is True

    curve_by_row = {int(p["row"]): float(p["x"]) for p in res["points"]}
    assert curve_by_row[119] == 85.0
