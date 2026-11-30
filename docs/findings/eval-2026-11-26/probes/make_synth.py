# -*- coding: utf-8 -*-
"""第 2 轮 lane-F 合成图生成器：像素几何 → 手算真值。

三张图，全部纯白底 + 纯黑矩形，几何量手算可核：

* ``synth_s1.png``  单列、0–50% 线性轴、整数右缘柱体（16 个层带，含 0 值行与
  半强度（128 灰）边缘行）。
* ``synth_s2.png``  同图两列、同像素宽度但量程不同（左 0–50%、右 0–100%）。
* ``synth_s3.png``  单列双层（5× 夸大）：贴轴实心内线 + 外侧 3px 细线外线，
  外线中心 = 0 点 + 5×内线宽；末两组外线撞列右界，走 ``main_1x`` 回退。

真值口径（唯一约定，写进 lane 文档）：
    ``d_px``  = 柱体墨迹的**标称几何宽**（像素列 [zero, zero+d) 计数，零点为
                列左缘 + 轴粗，轴粗即轴线墨迹宽度）。
    ``value`` = ``d_px * (val1 - val0) / (px1 - px0)``。
读取层拿到的是"最右墨迹列 + 亚像素 50% 边缘"，对硬边柱体它恒定落在
``zero + d - 0.5``，即天然带 −0.5px 的像素中心约定偏差——这是**被测对象**，
不是真值。

可复跑：
    pixi run python docs/findings/eval-2026-11-26/probes/make_synth.py
写出：
    out2/synth_s1.png / synth_s2.png / synth_s3.png / synth_truth.json
"""

from __future__ import annotations

import json
import os

import numpy as np
from PIL import Image

OUT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "out2"
)

AXIS_STROKE = 2  # 轴线墨迹宽度（列左缘起算），决定 0 点 = 左缘 + 2


def _blank(w: int, h: int) -> np.ndarray:
    return np.full((h, w), 255, dtype=np.uint8)


def _vline(img: np.ndarray, x: int, y0: int, y1: int, width: int = AXIS_STROKE) -> None:
    img[y0:y1, x : x + width] = 0


def _bar(
    img: np.ndarray,
    x_from: int,
    d_px: int,
    y0: int,
    y1: int,
    edge_gray: int | None = None,
) -> None:
    """从 x_from 起画 d_px 宽的实心块；`edge_gray` 把**第 d_px+1 列**画成该灰度。

    `edge_gray` 非空时，d_px 只数纯黑列，最右那一列的覆盖率 = (255-edge_gray)/255，
    几何边缘因此落在 `x_from + d_px + cov`。
    """
    if d_px > 0:
        img[y0:y1, x_from : x_from + d_px] = 0
    if edge_gray is not None:
        img[y0:y1, x_from + d_px] = edge_gray


def _bands(start_row: int, count: int, height: int, pitch: int) -> list[tuple[int, int]]:
    return [(start_row + k * pitch, start_row + k * pitch + height) for k in range(count)]


def build_s1() -> tuple[np.ndarray, dict]:
    w, h = 320, 420
    img = _blank(w, h)
    c_start, c_end = 40, 200
    y_top, y_bot = 20, 400
    _vline(img, c_start, y_top, y_bot)
    zero = c_start + AXIS_STROKE
    px1, val1 = 200, 50.0
    vpp = val1 / (px1 - zero)

    bands = _bands(40, 16, 18, 20)
    # (纯黑宽 d_px, 边缘覆盖率 cov 或 None)
    spec = [
        (0, None),
        (4, None),
        (12, None),
        (25, None),
        (40, None),
        (55, None),
        (70, None),
        (85, None),
        (100, None),
        (115, None),
        (130, None),
        (145, None),
        (156, None),
        (40, 0.247),
        (40, 0.502),
        (40, 0.749),
    ]
    rows = []
    for (y0, y1), (d_px, cov) in zip(bands, spec):
        gray = None if cov is None else int(round(255.0 * (1.0 - cov)))
        _bar(img, zero, d_px, y0, y1, edge_gray=gray)
        d_geom = d_px + (cov or 0.0)
        rows.append(
            {
                "row0": y0,
                "row1": y1,
                "row_mid": (y0 + y1 - 1) // 2,
                "d_px": round(d_geom, 3),
                "edge": "hard" if cov is None else f"aa{cov:.3f}",
                "truth": round(d_geom * vpp, 6),
            }
        )
    truth = {
        "image": "synth_s1.png",
        "w": w,
        "h": h,
        "y_marks": [
            {"pixel": bands[0][0], "val": 0.0},
            {"pixel": bands[-1][1] - 1, "val": 100.0},
        ],
        "columns": [
            {
                "name": "S1_col",
                "c_start": c_start,
                "c_end": c_end,
                "zero_px": zero,
                "px1": px1,
                "val1": val1,
                "unit": "%",
                "exag_mult": None,
                "axis_stroke": AXIS_STROKE,
                "vpp": vpp,
                "rows": rows,
            }
        ],
    }
    return img, truth


def build_s2() -> tuple[np.ndarray, dict]:
    w, h = 460, 420
    img = _blank(w, h)
    y_top, y_bot = 20, 400
    _vline(img, 40, y_top, y_bot)
    _vline(img, 160, y_top, y_bot)
    bands = _bands(60, 8, 24, 30)
    spec = [(10, 30), (30, None)]
    spec = [(10, None), (30, None), (50, None), (70, None)]
    rows = []
    widths = [10, 30, 50, 70]
    for k, (y0, y1) in enumerate(bands):
        d_px = widths[k % len(widths)]
        _bar(img, 42, d_px, y0, y1)
        _bar(img, 162, d_px, y0, y1)
        rows.append(
            {"row0": y0, "row1": y1, "row_mid": (y0 + y1 - 1) // 2, "d_px": d_px}
        )
    col_a = {
        "name": "S2_A_50pct",
        "c_start": 40,
        "c_end": 140,
        "zero_px": 42,
        "px1": 140,
        "val1": 50.0,
        "unit": "%",
        "exag_mult": None,
        "axis_stroke": AXIS_STROKE,
        "vpp": 50.0 / (140 - 42),
        "rows": [
            dict(r, truth=round(r["d_px"] * 50.0 / (140 - 42), 6)) for r in rows
        ],
    }
    col_b = {
        "name": "S2_B_100pct",
        "c_start": 160,
        "c_end": 260,
        "zero_px": 162,
        "px1": 260,
        "val1": 100.0,
        "unit": "%",
        "exag_mult": None,
        "axis_stroke": AXIS_STROKE,
        "vpp": 100.0 / (260 - 162),
        "rows": [
            dict(r, truth=round(r["d_px"] * 100.0 / (260 - 162), 6)) for r in rows
        ],
    }
    truth = {
        "image": "synth_s2.png",
        "w": w,
        "h": h,
        "y_marks": [
            {"pixel": bands[0][0], "val": 0.0},
            {"pixel": bands[-1][1] - 1, "val": 100.0},
        ],
        "columns": [col_a, col_b],
    }
    return img, truth


def build_s3() -> tuple[np.ndarray, dict]:
    w, h = 320, 420
    img = _blank(w, h)
    c_start, c_end = 40, 300
    y_top, y_bot = 20, 400
    _vline(img, c_start, y_top, y_bot)
    zero = c_start + AXIS_STROKE
    mult = 5.0
    px1, val1 = 300, 50.0
    vpp = val1 / (px1 - zero)
    bands = _bands(50, 10, 22, 28)
    inner_w = [6, 12, 18, 24, 30, 40, 18, 18, 20, 34]
    # kind: outer3 / outer5 / outer3_shift / trunc
    kinds = [
        "outer3",
        "outer3",
        "outer3",
        "outer3",
        "outer3",
        "outer3",
        "outer5",
        "outer3_shift",
        "trunc",
        "trunc",
    ]
    rows = []
    for (y0, y1), d_in, kind in zip(bands, inner_w, kinds):
        # 内线：贴轴实心块（1x 层）
        _bar(img, zero, d_in, y0, y1)
        outer_center = zero + int(round(mult * d_in))
        half = 1  # 3px 线 → 半宽 1
        if kind == "outer5":
            half = 2
        if kind == "outer3_shift":
            outer_center += 2
        if kind == "trunc":
            # 外线撞列右分割线：线体压到列右界（被削边）
            img[y0:y1, c_end - 2 : c_end] = 0
        else:
            img[y0:y1, outer_center - half : outer_center + half + 1] = 0
        rows.append(
            {
                "row0": y0,
                "row1": y1,
                "row_mid": (y0 + y1 - 1) // 2,
                "d_in_px": d_in,
                "outer_center": outer_center,
                "kind": kind,
                "truncated": kind == "trunc",
                # 真值取内线（1x 层）几何：d_in * vpp；截断行由 main_1x 回退给出同一值
                "truth": round(d_in * vpp, 6),
            }
        )
    truth = {
        "image": "synth_s3.png",
        "w": w,
        "h": h,
        "y_marks": [
            {"pixel": bands[0][0], "val": 0.0},
            {"pixel": bands[-1][1] - 1, "val": 100.0},
        ],
        "columns": [
            {
                "name": "S3_exag5x",
                "c_start": c_start,
                "c_end": c_end,
                "zero_px": zero,
                "px1": px1,
                "val1": val1,
                "unit": "%",
                "exag_mult": mult,
                "exagg_style": "line",
                "axis_stroke": AXIS_STROKE,
                "vpp": vpp,
                "rows": rows,
            }
        ],
    }
    return img, truth


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    truths = []
    for builder in (build_s1, build_s2, build_s3):
        img, truth = builder()
        path = os.path.join(OUT_DIR, truth["image"])
        Image.fromarray(img).save(path)
        truth["path"] = path
        truths.append(truth)
        print(f"wrote {path}  {truth['w']}x{truth['h']}")
    with open(os.path.join(OUT_DIR, "synth_truth.json"), "w", encoding="utf-8") as fh:
        json.dump(truths, fh, ensure_ascii=False, indent=1)
    print("wrote", os.path.join(OUT_DIR, "synth_truth.json"))


if __name__ == "__main__":
    main()
