# -*- coding: utf-8 -*-
"""symbol（标记）图形类型：每个标识点中心对应唯一层位，及垂直粘连标记自动拆分回归测试。"""

from __future__ import annotations

import numpy as np
from PIL import Image

from straditize_core.session import StraditizeSession


def _draw_disk(arr: np.ndarray, cy: int, cx: int, radius: float) -> None:
    yy, xx = np.ogrid[: arr.shape[0], : arr.shape[1]]
    mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= radius**2
    arr[mask] = [15, 15, 15]


def _make_symbol_session(arr: np.ndarray) -> StraditizeSession:
    h, w = arr.shape[:2]
    session = StraditizeSession()
    session.image = Image.fromarray(arr).convert("RGB")
    session.width = w
    session.height = h
    session.data_ylim = [0, h - 1]
    session.rois = [
        {
            "id": "roi_1",
            "name": "Main",
            "xlim": [0, w],
            "ylim": [0, h],
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "符号组",
                    "unit": "%",
                    "plot_type": "symbol",
                    "axis_stroke_px": 2,
                }
            ],
        }
    ]
    session.active_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_1",
            "name": "SymbolTaxa",
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "startX": 0,
            "endX": w,
        }
    ]
    session.extract_foreground(mode="otsu")
    return session


def test_symbol_count_equals_horizon_count_and_centers_match() -> None:
    arr = np.full((120, 40, 3), 255, dtype=np.uint8)
    arr[:, 0:2] = [10, 10, 10]  # 左侧基线
    expected_rows = [18, 42, 74, 98]
    for cy in expected_rows:
        _draw_disk(arr, cy, 18, 2.6)

    session = _make_symbol_session(arr)
    res = session.digitize(0, "symbol")
    cp_rows = sorted(int(round(p["y"])) for p in res["control_points"])
    assert len(cp_rows) == len(expected_rows)
    for got, exp in zip(cp_rows, expected_rows):
        assert abs(got - exp) <= 1

    consensus = session.extract_horizon_consensus(
        tolerance_px=2.5, min_taxa_support=2, mode="dual"
    )
    horizon_rows = sorted(int(h["row_px"]) for h in consensus["horizons"])
    assert len(horizon_rows) == len(expected_rows)
    for got, exp in zip(horizon_rows, expected_rows):
        assert abs(got - exp) <= 1


def test_vertically_touching_symbols_split_into_distinct_horizons() -> None:
    arr = np.full((100, 40, 3), 255, dtype=np.uint8)
    arr[:, 0:2] = [10, 10, 10]  # 左侧基线
    # 两个独立圆点 + 一对垂直粘连圆点（圆心距 6px，半径 3.2px，上下像素相连成单连通域）
    _draw_disk(arr, 15, 18, 3.0)
    _draw_disk(arr, 42, 18, 3.2)
    _draw_disk(arr, 48, 18, 3.2)
    _draw_disk(arr, 80, 18, 3.0)

    session = _make_symbol_session(arr)
    res = session.digitize(0, "symbol")
    cp_rows = sorted(int(round(p["y"])) for p in res["control_points"])
    expected_rows = [15, 42, 48, 80]
    assert len(cp_rows) == 4, f"粘连符号未拆开，仅识别到 {cp_rows}"
    for got, exp in zip(cp_rows, expected_rows):
        assert abs(got - exp) <= 1

    consensus = session.extract_horizon_consensus(
        tolerance_px=2.5, min_taxa_support=2, mode="dual"
    )
    horizon_rows = sorted(int(h["row_px"]) for h in consensus["horizons"])
    assert len(horizon_rows) == 4, f"粘连符号在共识层位中被合并：{horizon_rows}"
    for got, exp in zip(horizon_rows, expected_rows):
        assert abs(got - exp) <= 1
