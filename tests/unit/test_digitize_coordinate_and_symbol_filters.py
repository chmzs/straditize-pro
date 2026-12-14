# -*- coding: utf-8 -*-
"""坐标空间（工作/上采样 ↔ 像素）与垂直点阵过滤的判据门禁。

## 两个缺陷都来自"绿着但读数错"（2026-12-14 评审）

1. `anchor_top_to_axis` 拿**像素**的 `chosen[0]` 去比**工作坐标**的 `spine_cutoff`：
   `upsample == 2`（窄列 + 灰度图）时阈值实际放宽一倍 → 离开 Y 轴 ~11px 的浮动折线
   被判成贴轴，首末外侧行被拉回 `c_start`，同一张图在 low/high 两档分辨率下读数不同。
2. 垂直虚线过滤只看"4px 分箱里 ≥4 个小连通域"，把低分辨率量化数据（同列十几行落在
   同一 5%/10% 档）当点阵整批删除 → `symbol` 共识少掉层位，且不留痕。

两条都在这里用**行为**断言，不复刻实现里的公式：第 1 条跑真实 `digitize` 后检查
"浮动折线不得被拉回列首"，第 2 条直接喂连通域记录检查删除/保留。
"""

from __future__ import annotations

import numpy as np
from PIL import Image

from straditize_core.session import StraditizeSession
from straditize_core.session_parts.digitize import (
    _vertical_grid_symbol_labels,
    _work_to_px,
)


# --------------------------------------------------------------------------
# 1. 坐标换算与「贴轴锚定」不得随分辨率改变
# --------------------------------------------------------------------------


def test_work_to_px_inverts_the_2x_upsample_mapping() -> None:
    """`x_work = 2·x_px`（双三次上采样）→ 反算必须回到像素。"""
    for px in (0.0, 3.0, 11.5, 40.0):
        work = px * 2.0
        assert abs(_work_to_px(work, 2) - px) <= 0.25
    assert _work_to_px(7.0, 1) == 7.0, "upsample=1 必须是恒等映射"


def _floating_line_session(width: int, height: int, line_x: int) -> StraditizeSession:
    """窄列（<70px → `upsample=2`）里画一条**离开 Y 轴**的水平折线。

    折线只占中间行（20..80），上下留白：这两段若被判「贴轴锚定」，会被写成 `c_start`
    （列首），而不是沿曲线外推。断言的就是这两段。
    """
    arr = np.full((height, width), 250, dtype=np.uint8)
    arr[20:81, line_x : line_x + 2] = 40  # 暗折线，约 2px 宽

    session = StraditizeSession()
    session.image = Image.fromarray(arr).convert("RGB")
    session.image_array = np.array(session.image)
    session.width = width
    session.height = height
    session.rois = [
        {
            "id": "roi_1",
            "name": "roi",
            "xlim": [0, width],
            "ylim": [0, height],
            "default_group_id": "grp_1",
            "x_groups": [{"id": "grp_1", "name": "g1", "unit": "%", "plot_type": "line", "axis_stroke_px": 2.0}],
        }
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "floating",
            "start": 0.0,
            "end": float(width),
            "startX": 0.0,
            "endX": float(width),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": "line",
        }
    ]
    session._extract_foreground_from_settings()
    return session


def test_narrow_column_does_not_clamp_floating_line_to_column_start() -> None:
    """`upsample=2` 下浮动折线的首末外侧行必须外推，不得被拉回 `c_start`（列首）。"""
    width, height, line_x = 40, 120, 10
    session = _floating_line_session(width, height, line_x)
    session.digitize(0, reader_type="line")

    points = session.column_points[0]
    xs = [float(p["x"]) for p in points]
    assert len(xs) == height

    outside = [xs[y] for y in range(height) if y < 18 or y > 83]
    assert outside, "测试构造错误：外侧行不存在"
    assert min(outside) >= 6.0, (
        "浮动折线的外侧行被拉回列首（x≈0）——`anchor_*_to_axis` 又把像素与工作坐标混用了："
        f"外侧最小 x={min(outside):.2f}"
    )


# --------------------------------------------------------------------------
# 2. 垂直点阵过滤：等距才删，量化重复的合法符号必须保留
# --------------------------------------------------------------------------


def _dot(box: tuple[int, int], label: int, *, size: int = 6, area: float = 20.0):
    (row, col) = box
    return ((row, col, row + size, col + size), area, label, float(col) + size / 2, float(row) + size / 2)


def test_vertical_dotted_grid_is_removed() -> None:
    """同 x、y 等距（每 12px）的 8 个小圆点 = 真点阵 → 全删。"""
    records = [_dot((10 + 12 * k, 100), k + 1) for k in range(8)]
    # 掺几个正常符号，保证点阵不占多数
    records += [_dot((20 + 40 * k, 30 + 10 * k), 100 + k, size=10, area=90.0) for k in range(6)]
    assert _vertical_grid_symbol_labels(records, band_height=120) == set(range(1, 9))


def test_quantized_symbols_sharing_x_are_kept() -> None:
    """低分辨率量化数据：同 x 但 y 间距随机 → 是数据，不是点阵，必须全部保留。"""
    ys = [12, 40, 47, 88, 91, 130, 160, 205]
    records = [_dot((y, 60), k + 1) for k, y in enumerate(ys)]
    records += [_dot((20 + 40 * k, 20 + 8 * k), 100 + k, size=10, area=90.0) for k in range(4)]
    assert _vertical_grid_symbol_labels(records, band_height=220) == set()


def test_short_span_periodic_group_is_kept() -> None:
    """等距但只聚集在局部（跨度 < 半列高）→ 是数据，不是贯穿整列的参考线。"""
    records = [_dot((20 + 10 * k, 60), k + 1) for k in range(6)]
    records += [_dot((260 + 30 * k, 10 + 5 * k), 100 + k, size=10, area=90.0) for k in range(4)]
    assert _vertical_grid_symbol_labels(records, band_height=400) == set()


def test_majority_group_spanning_column_is_removed() -> None:
    """判断看结构不看数量：贯穿整列的等距同 x 符号即使是多数也仍按点阵删。"""
    records = [_dot((8 + 11 * k, 60), k + 1) for k in range(10)]
    records += [_dot((30 + 30 * k, 10), 100 + k, size=10, area=90.0) for k in range(3)]
    assert _vertical_grid_symbol_labels(records, band_height=120) == set(range(1, 11))


def test_sparse_or_adjacent_points_are_not_a_grid() -> None:
    """3 个点不算点阵；间距 <3px 的相邻点也不算。"""
    assert (
        _vertical_grid_symbol_labels(
            [_dot((10 + 12 * k, 60), k + 1) for k in range(3)], band_height=120
        )
        == set()
    )
    tight = [_dot((10 + 2 * k, 60), k + 1) for k in range(8)]
    tight += [_dot((20 + 40 * k, 10 + 9 * k), 100 + k, size=10, area=90.0) for k in range(6)]
    assert _vertical_grid_symbol_labels(tight, band_height=120) == set()


def test_line_curve_does_not_capture_neighbour_column_axis_blob() -> None:
    """教程图 col0(line)：第 270–282 行不得读到列右缘的邻列轴头（x≈560）。

    缺陷实测（2026-12-14）：该处 7×13px 的邻列 Alnus 轴头在曲线缺口里成了候选，
    Viterbi 一路贴到列右缘 x=560（本列填充右缘只有 ~445），两版实现都中招。

    判据：整列没有任何控制点落在 x ≥ 550（=列右缘 562 的贴边带），
    且缺口行（269–282）仍落在 430–470 的曲线带里。
    """
    session = _tutorial_col0_session()
    session.digitize(0, reader_type="line")

    pts = session.column_points[0]
    assert [p["y"] for p in pts]  # 有输出
    assert max(p["x"] for p in pts) < 550.0, "曲线被邻列轴头吸到列右缘"

    gap_rows = [p for p in pts if 269 <= p["y"] <= 282]
    assert gap_rows, "缺口行必须仍有读数（插值补齐）"
    assert all(430.0 <= p["x"] <= 470.0 for p in gap_rows), [
        (p["y"], p["x"]) for p in gap_rows
    ]


def _tutorial_col0_session():
    """教程图 + 与 digitize_golden 同一列的几何（x 330–1330 / y 233–869）。"""
    from straditize_core.session import StraditizeSession

    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(
        image_path="straditize_core/assets/tutorials/rlgh3-pollen.png"
    )
    session.detect_columns(data_xlim=[330, 1330], data_ylim=[233, 869])
    return session
