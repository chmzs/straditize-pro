# -*- coding: utf-8 -*-
"""Regression tests for extended Step 8 QA diagnostics and bilateral thresholds."""

from __future__ import annotations

import pytest

from straditize_core.qa import compute_qa_summary
from straditize_core.rpc_server import create_rpc_dispatcher
from straditize_core.session import StraditizeSession


def test_bilateral_sum_thresholds_default_90_105() -> None:
    session = StraditizeSession()
    roi_id = session.roi_create(name="pollen", composition=True)["roi"]["id"]
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": roi_id,
            "startX": 100.0,
            "endX": 220.0,
            "x_ticks": [{"px": 100.0, "value": 0.0}, {"px": 200.0, "value": 100.0}],
            "scale_type": "linear",
        }
    ]
    # 85% (<90), 95% (ok), 103% (ok under 105), 107% (>105), 0% (empty)
    session.column_points = {
        0: [
            {"row": 10, "x": 185.0},
            {"row": 20, "x": 195.0},
            {"row": 30, "x": 203.0},
            {"row": 40, "x": 207.0},
            {"row": 50, "x": 100.0},
        ]
    }
    session.samples = [
        {"row_px": 10, "depth": 10.0, "source": "manual"},
        {"row_px": 20, "depth": 20.0, "source": "manual"},
        {"row_px": 30, "depth": 30.0, "source": "manual"},
        {"row_px": 40, "depth": 40.0, "source": "manual"},
        {"row_px": 50, "depth": 50.0, "source": "manual"},
    ]

    summary = session.qa_summarize(roi_id=roi_id)
    assert summary["min_sum"] == pytest.approx(90.0)
    assert summary["max_sum"] == pytest.approx(105.0)
    assert [v["sum"] for v in summary["violations_under"]] == [85.0]
    assert [v["sum"] for v in summary["violations_over"]] == [107.0]
    assert len(summary["empty_horizons"]) == 1


def test_negative_depths_anomalies_and_agedepth_extrapolation() -> None:
    session = StraditizeSession()
    roi_id = session.roi_create(name="pollen", composition=True)["roi"]["id"]
    session.primary_axis = "depth"
    session.depth_calib = {"top_cm": 0.0, "bottom_cm": 100.0}
    session.age_depth_model = {
        "control_points": [
            {"depth": 0.0, "age": -50.0},
            {"depth": 80.0, "age": 5000.0},
        ]
    }
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": roi_id,
            "startX": 100.0,
            "endX": 200.0,
            "x_ticks": [{"px": 100.0, "value": 0.0}, {"px": 200.0, "value": 100.0}],
            "scale_type": "linear",
        }
    ]
    session.column_points = {
        0: [
            {"row": 10, "x": 195.0},
            {"row": 20, "x": 195.0},
            {"row": 21, "x": 195.0},
            {"row": 40, "x": 195.0},
            {"row": 60, "x": 195.0},
        ]
    }
    session.samples = [
        {"row_px": 10, "depth": -2.5, "source": "manual"},
        {"row_px": 20, "depth": 15.0, "source": "manual"},
        {"row_px": 21, "depth": 15.0, "source": "manual"},
        {"row_px": 40, "depth": 12.0, "source": "manual"},  # inverted (12 < 15)
        {"row_px": 60, "depth": 95.0, "source": "manual"},  # > 80.0 model max
    ]

    summary = session.qa_summarize(roi_id=roi_id)
    assert [n["depth"] for n in summary["negative_depths"]] == [-2.5]
    kinds = {a["kind"] for a in summary["depth_anomalies"]}
    assert {"close_rows", "duplicate_depth", "inverted_depth"}.issubset(kinds)
    assert [o["depth"] for o in summary["agedepth_out_of_range"]] == [-2.5, 95.0]

    # When primary_axis is 'age', negative depths (e.g. -50 cal yr BP) are valid.
    session.primary_axis = "age"
    summary_age = session.qa_summarize(roi_id=roi_id)
    assert summary_age["negative_depths"] == []
    assert summary_age["agedepth_out_of_range"] == []


def test_axis_stroke_suspect_detection_and_rare_taxon_guard() -> None:
    # Hippophae: 14 rows clustered around +1.5px above zero (0 true zeros) -> suspect!
    hippophae_rows = list(range(10, 28))
    hippophae_xs = [103.5 if i < 14 else 112.0 for i in range(len(hippophae_rows))]
    hippophae_vals = [0.88 if i < 14 else 3.0 for i in range(len(hippophae_rows))]

    # RareTaxon: 12 true zeros + 5 low positive rows -> real rare taxon, NOT axis leak!
    rare_rows = list(range(10, 27))
    rare_xs = [102.0 if i < 12 else 103.5 for i in range(len(rare_rows))]
    rare_vals = [0.0 if i < 12 else 0.88 for i in range(len(rare_rows))]

    summary = compute_qa_summary(
        roi_id="pollen",
        roi_name="pollen",
        composition=True,
        horizons=[{"row_px": r, "depth": float(r), "values": [100.0]} for r in hippophae_rows],
        columns_info=[
            {
                "name": "Hippophae",
                "col_index": 0,
                "declared_max": 100.0,
                "col_values": hippophae_vals,
                "calibrated": True,
                "include_in_sum": True,
                "rows_px": hippophae_rows,
                "xs_px": hippophae_xs,
                "zero_px": 102.0,
                "right_px": 202.0,
                "axis_px": 2.0,
                "current_stroke_px": 2.0,
            },
            {
                "name": "RareTaxon",
                "col_index": 1,
                "declared_max": 100.0,
                "col_values": rare_vals,
                "calibrated": True,
                "include_in_sum": True,
                "rows_px": rare_rows,
                "xs_px": rare_xs,
                "zero_px": 102.0,
                "right_px": 202.0,
                "axis_px": 2.0,
                "current_stroke_px": 2.0,
            },
        ],
    )
    suspects = summary["axis_stroke_suspects"]
    assert len(suspects) == 1
    assert suspects[0]["column"] == "Hippophae"
    assert suspects[0]["current_stroke_px"] == pytest.approx(2.0)
    assert suspects[0]["suggested_stroke_px"] == pytest.approx(3.5)


def test_zero_only_duplicate_and_summary_column_warnings() -> None:
    summary = compute_qa_summary(
        roi_id="pollen",
        roi_name="pollen",
        composition=True,
        horizons=[{"row_px": 10, "depth": 10.0, "values": [0.0, 50.0, 50.0]}],
        columns_info=[
            {
                "name": "Abies",
                "col_index": 0,
                "declared_max": 100.0,
                "col_values": [0.0],
                "calibrated": True,
                "include_in_sum": True,
            },
            {
                "name": "abies",
                "col_index": 1,
                "declared_max": 100.0,
                "col_values": [50.0],
                "calibrated": True,
                "include_in_sum": True,
            },
            {
                "name": "Total Pollen",
                "col_index": 2,
                "declared_max": 100.0,
                "col_values": [50.0],
                "calibrated": True,
                "include_in_sum": True,
            },
            {
                "name": "Conifer Percent",
                "col_index": 3,
                "declared_max": 100.0,
                "col_values": [50.0],
                "calibrated": True,
                "include_in_sum": True,
            },
        ],
    )
    assert [z["name"] for z in summary["zero_only_columns"]] == ["Abies"]
    assert len(summary["duplicate_column_names"]) == 1
    assert summary["duplicate_column_names"][0]["count"] == 2
    assert [s["name"] for s in summary["suspect_summary_columns"]] == [
        "Total Pollen",
        "Conifer Percent",
    ]


def test_line_plot_type_uses_stricter_axis_leak_guard() -> None:
    # 12 rows at +3.5px above zero: triggers area (max_floor_px=6.0) but NOT line (max_floor_px=3.0).
    rows = list(range(10, 22))
    xs = [105.5] * 12
    vals = [1.2] * 12
    col_base = {
        "name": "LowCurve",
        "col_index": 0,
        "declared_max": 100.0,
        "col_values": vals,
        "calibrated": True,
        "include_in_sum": True,
        "rows_px": rows,
        "xs_px": xs,
        "zero_px": 102.0,
        "right_px": 202.0,
        "axis_px": 2.0,
        "current_stroke_px": 2.0,
    }
    res_line = compute_qa_summary(
        roi_id="pollen",
        roi_name="pollen",
        composition=True,
        horizons=[{"row_px": r, "depth": float(r), "values": [100.0]} for r in rows],
        columns_info=[{**col_base, "plot_type": "line"}],
    )
    assert res_line["axis_stroke_suspects"] == []

    res_area = compute_qa_summary(
        roi_id="pollen",
        roi_name="pollen",
        composition=True,
        horizons=[{"row_px": r, "depth": float(r), "values": [100.0]} for r in rows],
        columns_info=[{**col_base, "plot_type": "area"}],
    )
    assert len(res_area["axis_stroke_suspects"]) == 1


def test_system_check_update_registered_and_parses_redirect(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error

    session = StraditizeSession()
    dispatcher = create_rpc_dispatcher(session)

    class _FakeOpener:
        def open(self, req, timeout=8):  # noqa: ARG002
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=302,
                msg="Found",
                hdrs={"Location": "https://github.com/chmzs/straditize-pro/releases/tag/v2.7.0"},  # type: ignore[arg-type]
                fp=None,
            )

    import urllib.request

    monkeypatch.setattr(urllib.request, "build_opener", lambda *a, **kw: _FakeOpener())
    resp = dispatcher.handle_object(
        {"jsonrpc": "2.0", "method": "system.checkUpdate", "params": {}, "id": 1}
    )
    assert "error" not in resp
    assert resp["result"]["ok"] is True
    assert resp["result"]["latest_tag"] == "2.7.0"
