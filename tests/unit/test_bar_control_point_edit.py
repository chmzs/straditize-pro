# -*- coding: utf-8 -*-
"""bar/symbol 离散柱状图控制点编辑回归测试：删点清零整根柱条、改点平顶同步、不强塞 0 轴假点。"""

from __future__ import annotations

from straditize_core.session import StraditizeSession


def _make_bar_session() -> StraditizeSession:
    session = StraditizeSession()
    session.data_ylim = [0, 30]
    session.columns = [
        {
            "id": "col_bar",
            "col_index": 0,
            "name": "Abies",
            "species": "Abies",
            "start": 100,
            "end": 200,
            "axis_stroke_px": 0.0,
            "plot_type": "bar",
            "x_ticks": [
                {"px": 100.0, "value": 0.0},
                {"px": 200.0, "value": 100.0},
            ],
        }
    ]
    session.taxa_names = ["Abies"]
    # 三根独立柱子：row 5..7 (x=140), row 14..16 (x=160), row 23..25 (x=130)
    pts = []
    for r in range(0, 30):
        if 5 <= r <= 7:
            x = 140.0
        elif 14 <= r <= 16:
            x = 160.0
        elif 23 <= r <= 25:
            x = 130.0
        else:
            x = 100.0
        pts.append({"row": r, "x": x, "y": float(r), "source": "read"})
    session.column_points = {0: pts}
    session.control_points = {0: {6: 140.0, 15: 160.0, 24: 130.0}}
    return session


def test_bar_delete_point_zeros_entire_bar_without_injecting_endpoints() -> None:
    """删掉中间柱子的控制点后，整根柱条清回 0 轴，且不注入 y0/last_row 假黄点。"""
    session = _make_bar_session()
    session.set_control_points(
        0,
        [
            {"row": 6, "x": 140.0, "manual": False},
            {"row": 24, "x": 130.0, "manual": False},
        ],
    )
    # 绝不强塞 y0=0 或 last_row=29 的假点
    assert sorted(session.control_points[0]) == [6, 24]

    by_row = {int(p["row"]): float(p["x"]) for p in session.column_points[0]}
    # 第 2 根柱子 (row 14..16) 必须全部清回 100.0 (zero_x)
    for r in (14, 15, 16):
        assert by_row[r] == 100.0
    # 第 1、3 根柱子及空白行不受影响
    for r in (5, 6, 7):
        assert by_row[r] == 140.0
    for r in (23, 24, 25):
        assert by_row[r] == 130.0
    assert by_row[10] == 100.0


def test_bar_move_point_updates_flat_top_of_bar() -> None:
    """拖动/微调柱子控制点时，整根柱条平顶同步伸缩。"""
    session = _make_bar_session()
    session.set_control_points(
        0,
        [
            {"row": 6, "x": 140.0, "manual": False},
            {"row": 15, "x": 175.0, "manual": True},
            {"row": 24, "x": 130.0, "manual": False},
        ],
    )
    by_row = {int(p["row"]): float(p["x"]) for p in session.column_points[0]}
    for r in (14, 15, 16):
        assert by_row[r] == 175.0
    assert by_row[13] == 100.0
    assert by_row[17] == 100.0
