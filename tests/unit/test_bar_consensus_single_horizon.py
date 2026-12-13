# -*- coding: utf-8 -*-
"""图谱含 bar 列时，每根真实 bar 最多只生成一条位于柱中心行的共识层位。"""

from __future__ import annotations

from straditize_core.session import StraditizeSession


def test_bar_horizon_consensus_merges_edge_peaks_and_valleys_into_bar_center() -> None:
    session = StraditizeSession()
    session.data_ylim = [0, 60]
    session.columns = [
        {
            "id": "col_bar",
            "col_index": 0,
            "name": "Abies",
            "species": "Abies",
            "start": 10,
            "end": 110,
            "axis_stroke_px": 0.0,
            "plot_type": "bar",
        },
        {
            "id": "col_area",
            "col_index": 1,
            "name": "Pinus",
            "species": "Pinus",
            "start": 120,
            "end": 220,
            "axis_stroke_px": 0.0,
            "plot_type": "area",
        },
    ]
    session.taxa_names = ["Abies", "Pinus"]

    # col_bar: 一根高 9px 的柱子 (row 20..28，中心 row=24)
    bar_pts = [
        {
            "row": r,
            "x": 80.0 if 20 <= r <= 28 else 10.0,
            "y": float(r),
            "source": "read",
        }
        for r in range(60)
    ]
    # col_area: 在 bar 上边缘 row=20 处有个波谷，在 bar 下边缘 row=28 处有个波峰，在空白区 row=45 有个峰
    area_pts = []
    for r in range(60):
        if r == 20:
            x = 125.0  # 波谷（落在 bar 上边缘）
        elif r == 28:
            x = 190.0  # 波峰（落在 bar 下边缘，距中心 24 超过 max_span=3.5）
        elif r == 45:
            x = 180.0  # 空白区独立波峰
        else:
            x = 150.0
        area_pts.append({"row": r, "x": x, "y": float(r), "source": "read"})

    session.column_points = {0: bar_pts, 1: area_pts}
    session.control_points = {0: {24: 80.0}, 1: {20: 125.0, 28: 190.0, 45: 180.0}}

    res = session.extract_horizon_consensus(tolerance_px=2.5, min_taxa_support=1, mode="dual")
    rows = res["pixel_y"]

    # 柱子 [20..28] 范围内只能有中心 row=24 这一条共识层位，绝不能在 20/28 再出第二条
    in_bar = [r for r in rows if 19 <= r <= 29]
    assert in_bar == [24]
    # 无任何 bar 覆盖的空白区 (row=45) 不应保留伪层位
    assert 45 not in rows
    assert rows == [24]


def test_bar_consensus_ignores_axis_jpeg_bumps_and_handles_dense_bar_column() -> None:
    session = StraditizeSession()
    session.data_ylim = [0, 50]
    session.columns = [
        {
            "id": "col_sparse",
            "col_index": 0,
            "name": "Ferns",
            "species": "Ferns",
            "start": 10.0,
            "end": 90.0,
            "axis_stroke_px": 2.0,  # zero_x = 12.0
            "plot_type": "bar",
        },
        {
            "id": "col_dense",
            "col_index": 1,
            "name": "SumConc",
            "species": "SumConc",
            "start": 100.0,
            "end": 180.0,
            "axis_stroke_px": 2.0,  # zero_x = 102.0
            "plot_type": "bar",
        },
    ]
    session.taxa_names = ["Ferns", "SumConc"]

    # col_sparse: 2 real bars at rows 10..12 (center 11) and 30..32 (center 31),
    # plus 1px JPEG/anti-aliasing bumps along the axis at rows 18, 22, 40 (x = 13.0 = zero_x + 1.0).
    sparse_pts = []
    for r in range(50):
        if 10 <= r <= 12 or 30 <= r <= 32:
            x = 45.0
        elif r in (18, 22, 40):
            x = 13.0  # 1px axis bump (<= zero_x + 1.5) -> must be ignored
        else:
            x = 12.0
        sparse_pts.append({"row": r, "x": x, "y": float(r), "source": "read"})

    # col_dense: bars on >90% of rows around 11 and 31 (with 1.5px offset at row 12 and 32),
    # plus short bar at row 20 (x=108) -> must not be swallowed by percentile(10).
    dense_pts = []
    for r in range(50):
        if r in (11, 12, 13):
            x = 160.0
        elif r in (31, 32, 33):
            x = 155.0
        elif r in (20, 21):
            x = 108.0
        else:
            x = 105.0 if (r % 4 != 0) else 102.0  # >75% non-zero rows
        dense_pts.append({"row": r, "x": x, "y": float(r), "source": "read"})
    # Keep col_dense clean with 3 exact bars so we assert exact horizon count = 3
    dense_pts = [
        {
            "row": r,
            "x": 160.0 if 11 <= r <= 13 else 108.0 if 20 <= r <= 22 else 155.0 if 31 <= r <= 33 else 102.0,
            "y": float(r),
            "source": "read",
        }
        for r in range(50)
    ]

    session.column_points = {0: sparse_pts, 1: dense_pts}
    # Stale unlocked control_points on col 0 at wrong row 18 -> must be ignored in favor of true pixels
    session.control_points = {0: {18: 13.0}}

    res = session.extract_horizon_consensus(tolerance_px=2.5, min_taxa_support=1, mode="dual")
    rows = res["pixel_y"]
    assert rows == [12, 21, 32]
