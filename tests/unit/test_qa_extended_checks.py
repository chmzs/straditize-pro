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


def test_zero_value_baseline_and_counts_integer_rounding() -> None:
    from straditize_core.session_parts.export import resolve_row_values
    from straditize_core.session_parts.xscale import READ_PROFILE_EXPORT

    session = StraditizeSession()
    roi_id = session.roi_create(name="pollen", composition=True)["roi"]["id"]
    grp_z = session.roi_group_create(roi_id=roi_id, name="ZScore", unit="±Num.")["group"]
    grp_c = session.roi_group_create(roi_id=roi_id, name="CountsGrp", unit="Counts")["group"]

    # Group ZScore: zero_value = -3.0, tick at px=162 (+3.0), start=100, stroke=2 -> dist=60, slope=6/60=0.1
    session.roi_group_update(
        roi_id=roi_id,
        group_id=grp_z["id"],
        updates={
            "axis_stroke_px": 2.0,
            "zero_value": -3.0,
            "calib_mark": {"px": 162, "reading": 3.0, "dist": 60.0, "col_id": "col_0"},
            "value_per_px": 0.1,
        },
    )
    # Group Counts: zero_value = 0.0, slope = 0.25 -> 10px = 2.5 -> rounds to 2 (or 11px = 2.75 -> 3)
    session.roi_group_update(
        roi_id=roi_id,
        group_id=grp_c["id"],
        updates={"axis_stroke_px": 2.0, "value_per_px": 0.25},
    )

    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "Z_PCA1",
            "roi_id": roi_id,
            "x_group_id": grp_z["id"],
            "startX": 100.0,
            "endX": 200.0,
        },
        {
            "id": "col_1",
            "col_index": 1,
            "name": "RawCounts",
            "roi_id": roi_id,
            "x_group_id": grp_c["id"],
            "startX": 200.0,
            "endX": 300.0,
        },
    ]
    session.column_points = {
        0: [
            {"row": 10, "x": 102.0},  # at zero line -> -3.0
            {"row": 20, "x": 132.0},  # midpoint -> 0.0
            {"row": 30, "x": 162.0},  # at tick -> +3.0
        ],
        1: [
            {"row": 10, "x": 213.0},  # (213 - 202) * 0.25 = 2.75 -> 3
            {"row": 20, "x": 204.0},  # (204 - 202) * 0.25 = 0.5 -> 0
            {"row": 30, "x": 211.0},  # (211 - 202) * 0.25 = 2.25 -> 2
        ],
    }

    z_vals = resolve_row_values(
        session, session.columns[0], 0, [10, 20, 30], profile=READ_PROFILE_EXPORT
    )
    assert z_vals == pytest.approx([-3.0, 0.0, 3.0])

    c_vals = resolve_row_values(
        session,
        session.columns[1],
        1,
        [10, 20, 30],
        profile=READ_PROFILE_EXPORT,
    )
    assert c_vals == [3, 0, 2]
    assert all(isinstance(v, int) for v in c_vals)

    # Updating axis_stroke_px on ZScore group recalculates slope preserving (reading - zero_value)
    res_z = session.roi_group_update(
        roi_id=roi_id,
        group_id=grp_z["id"],
        updates={"axis_stroke_px": 5.0},
    )
    assert res_z["group"]["calib_mark"]["dist"] == pytest.approx(57.0)
    assert res_z["group"]["value_per_px"] == pytest.approx(6.0 / 57.0)


def test_exclude_from_sum_and_unit_range_warnings() -> None:
    session = StraditizeSession()
    roi_res = session.roi_create(name="pollen", composition=True)
    roi_id = roi_res["roi"]["id"]
    grp_main = roi_res["roi"]["x_groups"][0]
    grp_sum = session.roi_group_create(roi_id=roi_id, name="Summary", unit="%")["group"]
    session.roi_group_update(
        roi_id=roi_id,
        group_id=grp_sum["id"],
        updates={"exclude_from_sum": True},
    )
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": roi_id,
            "x_group_id": grp_main["id"],
            "startX": 100.0,
            "endX": 200.0,
            "x_ticks": [{"px": 100.0, "value": 0.0}, {"px": 200.0, "value": 100.0}],
            "scale_type": "linear",
        },
        {
            "col_index": 1,
            "name": "Conifer Percent",
            "roi_id": roi_id,
            "x_group_id": grp_sum["id"],
            "startX": 200.0,
            "endX": 300.0,
            "x_ticks": [{"px": 200.0, "value": 0.0}, {"px": 300.0, "value": 100.0}],
            "scale_type": "linear",
        },
    ]
    session.column_points = {
        0: [{"row": 10, "x": 198.0}],
        1: [{"row": 10, "x": 298.0}],
    }
    session.samples = [{"row_px": 10, "depth": 10.0, "source": "manual"}]

    summary = session.qa_summarize(roi_id=roi_id)
    assert summary["sum"]["max"] == pytest.approx(98.0)
    assert summary["violations_over"] == []

    # Unit range warnings: % > 200, 0-1 > 1.05, ±Num. allows negatives
    qa_res = compute_qa_summary(
        roi_id="pollen",
        roi_name="pollen",
        composition=True,
        horizons=[{"row_px": 10, "depth": 10.0, "values": [500.0, 2.0, -2.5]}],
        columns_info=[
            {
                "name": "PollConc",
                "col_index": 0,
                "unit": "%",
                "declared_max": 100.0,
                "col_values": [500.0],
                "calibrated": True,
                "include_in_sum": True,
            },
            {
                "name": "RatioCol",
                "col_index": 1,
                "unit": "0–1",
                "declared_max": 1.0,
                "col_values": [2.0],
                "calibrated": True,
                "include_in_sum": False,
            },
            {
                "name": "ZScore",
                "col_index": 2,
                "unit": "±Num.",
                "declared_max": 3.0,
                "col_values": [-2.5],
                "calibrated": True,
                "include_in_sum": False,
            },
        ],
    )
    kinds = {w["kind"] for w in qa_res["unit_range_warnings"]}
    assert kinds == {"percent_too_large", "unit_0_1_out_of_range"}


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
