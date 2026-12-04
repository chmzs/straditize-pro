# -*- coding: utf-8 -*-
"""重新数字化时保留手工增/微调点（曲线经过手工点）并避开手工删除点的回归测试。"""

from __future__ import annotations

import numpy as np
from PIL import Image

from straditize_core.session import StraditizeSession


def _make_area_session() -> StraditizeSession:
    # 构造 100x40 白底黑图：col0 [20..80]
    arr = np.full((40, 100), 255, dtype=np.uint8)
    # 两条明显黑峰：row 10..12 伸到 x=60, row 28..30 伸到 x=70, 其余行贴基线 x=22
    arr[2:38, 20:23] = 0
    arr[10:13, 20:60] = 0
    arr[28:31, 20:70] = 0

    session = StraditizeSession()
    session.image = Image.fromarray(arr)
    session.width = 100
    session.height = 40
    session.foreground_mask = arr < 128
    session.data_ylim = [2, 38]
    session.rois = [{"id": "roi_1", "name": "Main", "xlim": [0, 100], "ylim": [2, 38]}]
    session.active_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "roi_id": "roi_1",
            "name": "Pinus",
            "species": "Pinus",
            "start": 20,
            "end": 80,
            "axis_stroke_px": 0.0,
            "plot_type": "area",
            "x_ticks": [
                {"px": 20.0, "value": 0.0},
                {"px": 80.0, "value": 100.0},
            ],
        }
    ]
    session.taxa_names = ["Pinus"]
    return session


def test_redigitize_uses_manual_edit_and_avoids_deleted_point() -> None:
    session = _make_area_session()
    res0 = session.digitize(0)
    pts0 = res0["control_points"]
    assert len(pts0) >= 3

    # 找到 row 11 附近峰值与 row 29 附近峰值
    peak_top = min(pts0, key=lambda p: abs(p["y"] - 11))
    peak_bot = min(pts0, key=lambda p: abs(p["y"] - 29))
    assert abs(peak_top["y"] - 11) <= 2
    assert abs(peak_bot["y"] - 29) <= 2

    # 用户微调 peak_top 到 x=45.0（manual=True），并删除 peak_bot
    edited_payload = [
        {
            "row": int(round(p["y"])),
            "x": 45.0 if p is peak_top else float(p["x"]),
            "manual": p is peak_top,
        }
        for p in pts0
        if p is not peak_bot
    ]
    session.set_control_points(0, edited_payload)

    # 重新数字化（默认 reset_manual=False）
    res1 = session.digitize(0)
    ctrl_after = session.control_points[0]
    curve_by_row = {int(p["row"]): float(p["x"]) for p in res1["points"]}

    # 1. 曲线必须真正经过手工微调的点 (x=45.0)
    top_row = int(round(peak_top["y"]))
    assert ctrl_after[top_row] == 45.0
    assert curve_by_row[top_row] == 45.0

    # 2. 被删除的 peak_bot (±2px 内) 不得在重识别时重新冒出
    bot_row = int(round(peak_bot["y"]))
    assert all(abs(r - bot_row) > 2 for r in ctrl_after)

    # 3. reset_manual=True 时彻底重识别，清空手工增删并恢复原峰
    session.redigitize_all_columns(reset_manual=True)
    ctrl_reset = session.control_points[0]
    assert any(abs(r - bot_row) <= 2 for r in ctrl_reset)
    assert ctrl_reset[top_row] != 45.0
