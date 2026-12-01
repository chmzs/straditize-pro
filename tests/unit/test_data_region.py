# -*- coding: utf-8 -*-
"""自动数据区（`suggest_data_region`）的纵向判据。

一次真实事故的钉子：rioja pollen 图顶部约 100px 是标题 + 斜排属种名（墨迹稀疏），
旧的「墨迹密度 70%」启发式直接跳过它，把 yMin 判到 188–197，而数据区实从 82–93
开始。`digitize` 只在 ROI 内取数，于是**一次丢掉 15/49 层（30.6%）且不报警**
（见 docs/findings/bench-issues/bench-pollen.md P-03）。

判据用物理结构：数据区上沿 = 面板竖直轴线的顶端。三张 pollen 图 + 硅藻图的真值
由像素独立测得（填充色分段与轴线检测两条路径互验，误差 ≤1px）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from straditize_core.session import StraditizeSession

FIGURES = Path(__file__).resolve().parent.parent / "data/figures/riojaplot"

# (文件名, 数据区上沿, 下沿) —— 真值来自填充色分段，不含底端 2px X 轴基线（566–567）
BENCHMARKS = [
    ("pollen_area_riojaplot.png", 93, 564),
    ("pollen_bars_riojaplot.png", 82, 564),
    ("pollen_curves_riojaplot.png", 82, 564),
    ("diatom_area_riojaplot.png", 78, 564),
]


@pytest.mark.parametrize(("filename", "y_top", "y_bottom"), BENCHMARKS)
def test_vertical_span_matches_axis_spine(
    filename: str, y_top: int, y_bottom: int
) -> None:
    session = StraditizeSession()
    info = session.load_image(image_path=str(FIGURES / filename))
    roi = info["suggested_roi"]
    assert roi["method"] == "axis_spine", (
        f"{filename}: 应走轴线结构判据，实际 {roi.get('method')} —— "
        "密度启发式会跳过顶部图名区，丢数据且不报警"
    )
    assert abs(roi["yMin"] - y_top) <= 3, (
        f"{filename}: 数据区上沿 {roi['yMin']:.0f}，真值 {y_top}"
    )
    assert abs(roi["yMax"] - y_bottom) <= 3, (
        f"{filename}: 数据区下沿 {roi['yMax']:.0f}，真值 {y_bottom}"
    )


def test_beginner_roi_unchanged() -> None:
    """内置范例的自动数据区稳定落在曲线数据段（不含上下外框横线）。"""
    session = StraditizeSession()
    roi = session.load_image(sample_key="beginner")["suggested_roi"]
    assert (round(roi["xMin"]), round(roi["xMax"])) == (258, 1803)
    assert (round(roi["yMin"]), round(roi["yMax"])) == (404, 1648)


def test_axis_spine_excludes_outer_frame_and_resists_short_branches_6() -> None:
    """#6: 顶底外框横线被留白隔开时不得圈入；短枝状图列不得拉低参考长度导致退化。"""
    import numpy as np
    from PIL import Image

    w, h = 400, 300
    arr = np.full((h, w), 255, dtype=np.uint8)
    # 顶底外框横线（距数据区各有 8px 留白，模拟 Zhou2024 / Han2026）
    arr[25:28, 40:360] = 0
    arr[272:275, 40:360] = 0
    # 5 条主面板竖直轴线 + 右侧 5px 填充（数据区 y=[36, 264)）
    for x in (60, 120, 180, 240, 300):
        arr[36:264, x : x + 6] = 0
    # 左侧/右侧若干较短竖线（100px < 0.45*300=135px，模拟枝状图/分带线）
    for x in range(320, 360, 4):
        arr[100:200, x] = 0

    session = StraditizeSession()
    session._image = Image.fromarray(arr, mode="L")
    session.image = session._image
    session.width, session.height = w, h

    roi = session.suggest_data_region()
    assert roi["method"] == "axis_spine"
    assert roi["yMin"] == 36.0
    assert roi["yMax"] == 264.0
