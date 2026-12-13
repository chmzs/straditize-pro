# -*- coding: utf-8 -*-
"""稠密粘连 bar 自动按局部波峰拆分控制点与共识层位的回归测试。"""

from __future__ import annotations

from straditize_core.session import StraditizeSession
from straditize_core.session_parts.digitize import DigitizeSessionMixin


def test_merged_dense_bars_split_into_subpeaks_and_consensus_horizons() -> None:
    # 构造 1 列 bar：上半段 3 根粘连柱子 (row 10..27 未跌回基线), 下半段 2 根独立短柱 (每根高 4px)
    xs_by_row: dict[int, float] = {}
    for r in range(60):
        xs_by_row[r] = 10.0

    # 上半段粘连块 (10..27 全部 > 10，但分别在 row 12(x=60), 18(x=75), 24(x=55) 有 3 个子峰，中间凹槽为 40)
    for r in range(10, 28):
        xs_by_row[r] = 40.0
    for r in (11, 12, 13):
        xs_by_row[r] = 60.0
    for r in (17, 18, 19):
        xs_by_row[r] = 75.0
    for r in (23, 24, 25):
        xs_by_row[r] = 55.0

    # 下半段两根独立短柱：row 35..38 (x=65), row 46..49 (x=80)
    for r in range(35, 39):
        xs_by_row[r] = 65.0
    for r in range(46, 50):
        xs_by_row[r] = 80.0

    pts = [{"row": r, "x": xs_by_row[r], "y": float(r)} for r in range(60)]
    centers = DigitizeSessionMixin._extract_bar_centers_map(pts, c_start=10.0)

    # 3 个粘连子峰 + 2 根独立柱 = 5 个中心控制点
    assert len(centers) == 5
    sorted_rows = sorted(centers)
    assert abs(sorted_rows[0] - 12) <= 1
    assert abs(sorted_rows[1] - 18) <= 1
    assert abs(sorted_rows[2] - 24) <= 1
    assert abs(sorted_rows[3] - 36) <= 1
    assert abs(sorted_rows[4] - 47) <= 1

    # 验证共识层位提取也能对应出 5 条层位
    session = StraditizeSession()
    session.data_ylim = [0, 60]
    session.columns = [
        {
            "id": "col_bar",
            "col_index": 0,
            "name": "Abies",
            "species": "Abies",
            "start": 10,
            "end": 100,
            "axis_stroke_px": 0.0,
            "plot_type": "bar",
        }
    ]
    session.taxa_names = ["Abies"]
    session.column_points = {0: pts}
    session.control_points = {0: centers}
    res = session.extract_horizon_consensus(tolerance_px=2.5, min_taxa_support=1, mode="dual")
    assert len(res["pixel_y"]) == 5


def test_flat_top_overlapping_bars_split_using_cross_column_typical_height() -> None:
    session = StraditizeSession()
    session.data_ylim = [0, 60]
    session.columns = [
        {
            "id": "col_ref",
            "col_index": 0,
            "name": "RefBar",
            "species": "RefBar",
            "start": 10.0,
            "end": 90.0,
            "axis_stroke_px": 0.0,
            "plot_type": "bar",
        },
        {
            "id": "col_flat",
            "col_index": 1,
            "name": "FlatOverlap",
            "species": "FlatOverlap",
            "start": 100.0,
            "end": 180.0,
            "axis_stroke_px": 0.0,
            "plot_type": "bar",
        },
    ]
    session.taxa_names = ["RefBar", "FlatOverlap"]

    # col_ref: 3 isolated bars of height 4px each (rows 10..13, 25..28, 40..43) -> global_bar_h = 4.0
    ref_pts = [
        {
            "row": r,
            "x": 50.0 if (10 <= r <= 13 or 25 <= r <= 28 or 40 <= r <= 43) else 10.0,
            "y": float(r),
            "source": "read",
        }
        for r in range(60)
    ]
    # col_flat: ONLY 1 flat-top overlapping block of 2 equal-width 4px bars (rows 18..25, height 8px, no dip!)
    flat_pts = [
        {
            "row": r,
            "x": 160.0 if 18 <= r <= 25 else 100.0,
            "y": float(r),
            "source": "read",
        }
        for r in range(60)
    ]
    session.column_points = {0: ref_pts, 1: flat_pts}

    res = session.extract_horizon_consensus(tolerance_px=2.5, min_taxa_support=1, mode="dual")
    rows = res["pixel_y"]
    # 3 from col_ref + 2 split from the 8px flat-top block in col_flat = 5 horizons total
    in_flat = [r for r in rows if 18 <= r <= 25]
    assert len(in_flat) == 2
    assert len(rows) == 5
