# -*- coding: utf-8 -*-
"""夸大列控制点内外切换（main_1x ↔ exagg_Nx）的后端同步与换算回归测试。"""

from __future__ import annotations

from straditize_core.rpc_methods.system import _payload_column
from straditize_core.session import StraditizeSession
from straditize_core.session_parts.xscale import read_column_values, resolve_column_scale


def _make_exagg_session() -> StraditizeSession:
    session = StraditizeSession()
    session.data_ylim = [0, 20]
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "Pinus",
            "species": "Pinus",
            "start": 100,
            "end": 200,
            "axis_stroke_px": 0.0,
            "x_ticks": [
                {"px": 100.0, "value": 0.0},
                {"px": 200.0, "value": 100.0},
            ],
            "exaggeration_mult": 5.0,
        }
    ]
    session.taxa_names = ["Pinus"]
    session.column_points = {
        0: [
            {"row": r, "x": 150.0, "y": float(r), "source": "exagg_5x"}
            for r in range(0, 20)
        ]
    }
    session.control_points = {0: {0: 150.0, 10: 150.0, 19: 150.0}}
    return session


def test_set_control_points_toggles_source_and_syncs_midpoint_window() -> None:
    """将中间锚点从 exagg_5x 切为 main_1x 时，相邻中点窗口内的稠密点同步为 main_1x。"""
    session = _make_exagg_session()
    res = session.set_control_points(
        0,
        [
            {"row": 0, "x": 150.0, "manual": False, "source": "exagg_5x"},
            {"row": 10, "x": 150.0, "manual": True, "source": "main_1x"},
            {"row": 19, "x": 150.0, "manual": False, "source": "exagg_5x"},
        ],
    )
    assert res["action"] == "patched"

    pts_by_row = {int(p["row"]): p for p in session.column_points[0]}
    # (0+10)/2 = 5.0, (10+19)/2 = 14.5 -> 窗口 (5, 14] 归 row 10 的 main_1x
    assert pts_by_row[5]["source"] == "exagg_5x"
    assert pts_by_row[6]["source"] == "main_1x"
    assert pts_by_row[10]["source"] == "main_1x"
    assert pts_by_row[14]["source"] == "main_1x"
    assert pts_by_row[15]["source"] == "exagg_5x"

    # 读数换算：main_1x 行读 50.0，exagg_5x 行读 50.0 / 5 = 10.0
    scale = resolve_column_scale(session, session.columns[0], 0)
    ordered_rows = [pts_by_row[r] for r in sorted(pts_by_row)]
    values = read_column_values(
        scale,
        [float(p["x"]) for p in ordered_rows],
        sources=[p.get("source") for p in ordered_rows],
    )
    assert values[6] == 50.0
    assert values[10] == 50.0
    assert values[5] == 10.0
    assert values[15] == 10.0


def test_column_payload_exposes_point_source() -> None:
    """下发给前端的 controlPoints 必须保留 source，刷新/重开后不丢内外点状态。"""
    session = _make_exagg_session()
    session.set_control_points(
        0,
        [
            {"row": 0, "x": 150.0, "manual": False, "source": "exagg_5x"},
            {"row": 10, "x": 150.0, "manual": True, "source": "main_1x"},
            {"row": 19, "x": 150.0, "manual": False, "source": "exagg_5x"},
        ],
    )
    payload = _payload_column(session, session.columns[0])
    by_y = {p["y"]: p for p in payload["controlPoints"]}
    assert by_y[0]["source"] == "exagg_5x"
    assert by_y[10]["source"] == "main_1x"
    assert by_y[10]["isManual"] is True
