# -*- coding: utf-8 -*-
"""生产 ``line_reader_2d`` 回归钉子（同一掩膜 / 相对分支 / 描边专属 / 连续性）。"""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw
from scipy.ndimage import gaussian_filter

from straditize_core.digitize import _axis_ink_offsets, _band_is_filled
from straditize_core.line_reader_2d import (
    _continuity_guard,
    enhance_line_profile,
    flat_top_ratio,
)
from straditize_core.session import StraditizeSession


def _make_points(x_local: np.ndarray, *, c_start: int = 0, y0: int = 0):
    return [
        {"row": y0 + i, "x": float(x_local[i]) + float(c_start) + 0.5, "y": float(y0 + i)}
        for i in range(len(x_local))
    ]


def _blurred_line(
    h: int,
    w: int,
    x_true: np.ndarray,
    *,
    sigma: float = 1.2,
    axis_cols: int = 2,
):
    """真实栅格画法：连续折线（像素中心坐标）→ 高斯模糊 → 掩膜/灰度带。"""
    canvas = Image.new("L", (w, h), 255)
    draw = ImageDraw.Draw(canvas)
    pts = [(float(x_true[y]), float(y)) for y in range(h)]
    draw.line(pts, fill=0, width=2)
    gray = np.asarray(gaussian_filter(np.asarray(canvas, dtype=float), sigma=sigma), dtype=float)
    gray[:, :axis_cols] = 0.0
    band = gray < 190.0
    band[:, :axis_cols] = True
    return band, gray


def _thick_line(h: int, w: int, x_true: np.ndarray, *, width: float = 10.0, axis_cols: int = 2):
    gray = np.full((h, w), 255.0)
    xs = np.arange(w, dtype=float)[None, :]
    band = np.abs(xs - x_true[:, None]) <= width / 2.0
    gray[band] = 0.0
    gray[:, :axis_cols] = 0.0
    band[:, :axis_cols] = True
    return band, gray


def test_lowres_blurred_narrow_spike_uses_sato_and_fixes_zero_plateau_cut():
    h, w = 160, 70
    yy = np.arange(h, dtype=float)
    x_true = 22.0 + 3.0 * np.sin(yy / 9.0)
    # 高频窄尖峰：y=66 附近猛冲到右界附近再回落
    x_true += 24.0 * np.exp(-0.5 * ((yy - 66.0) / 1.8) ** 2)
    band, gray = _blurred_line(h, w, x_true, sigma=1.2)
    old = x_true.copy()
    # 三类不可信行（人工模拟旧 Viterbi 失效）
    old[20:23] = 2.5        # 零位卡死（该行实际墨迹在 x≈23）
    old[64:68] = float(w - 3)  # 右界平台
    old[66] = float(w - 3)
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1]),
        zero_offset=2.0,
        return_debug=True,
    )
    assert dbg["enabled"] is True
    assert dbg["branch"] == "sato", dbg
    assert dbg["replaced_reasons"]["zero_floor"] >= 3
    assert dbg["replaced_reasons"]["right_plateau"] >= 4
    xs = np.array([p["x"] for p in out])
    # 零位行离开零线、贴右界平台被消除
    assert np.all(xs[20:23] > 8.0), xs[20:23]
    assert np.all(xs[64:68] < w - 4.0), xs[64:68]
    # 零位行应靠近合成中心线；尖峰必须到达顶端（不得被骶斩拉回横带中点）
    for row in (20, 21, 22):
        assert abs(xs[row] - (x_true[row] + 0.5)) <= 2.5, (row, xs[row], x_true[row])
    spike_rows = slice(63, 69)
    assert float(np.max(xs[spike_rows])) >= float(np.max(x_true[63:69])) - 1.5, xs[spike_rows]
    assert abs(xs[66] - (x_true[66] + 0.5)) <= 3.0, (xs[66], x_true[66])
    # 干净普通行保持旧值不动
    assert xs[30] == pytest.approx(old[30] + 0.5)


def test_highres_thick_flat_top_uses_adaptive_branch_and_tracks_center():
    h, w = 120, 160
    yy = np.arange(h, dtype=float)
    x_true = 70.0 + 8.0 * np.sin(yy / 14.0)
    band, gray = _thick_line(h, w, x_true, width=10.0)
    band_na = band.copy()
    band_na[:, 0:2] = False
    ratio = flat_top_ratio(band_na, gray, l_bg=255.0)
    assert ratio >= 0.55, ratio
    old = x_true.copy()
    old[30:33] = 2.5
    old[80:84] = float(w - 3)
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1]),
        zero_offset=2.0,
        return_debug=True,
    )
    assert dbg["branch"] == "sauvola", dbg
    assert dbg["replaced_rows"] >= 5
    xs = np.array([p["x"] for p in out])
    for row in (30, 31, 32, 81, 82):
        assert abs(xs[row] - (x_true[row] + 0.5)) <= 2.0, (row, xs[row], x_true[row])


def test_zero_and_blank_rows_are_not_turned_negative_or_replaced():
    h, w = 30, 40
    band = np.zeros((h, w), dtype=bool)
    band[:, 0:2] = True  # 只有轴线墨迹
    gray = np.full((h, w), 255.0)
    gray[:, 0:2] = 0.0
    old = np.full(h, 2.5)
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1]),
        zero_offset=2.0,
        return_debug=True,
    )
    assert dbg["replaced_rows"] == 0
    xs = np.array([p["x"] for p in out])
    assert np.all(xs >= 2.5 - 1e-9)


def test_axis_columns_are_ignored_and_step5_cleared_hlines_are_preserved():
    h, w = 90, 60
    yy = np.arange(h, dtype=float)
    x_true = 30.0 + 4.0 * np.sin(yy / 10.0)
    band, gray = _blurred_line(h, w, x_true, sigma=1.2, axis_cols=3)
    # 模拟 Step5 已清理掉的横向参考线：band 该行无墨（gray 可仍有原图痕迹）
    band[45, :] = False
    old = x_true.copy()
    old[20:23] = 2.5  # 应修到曲线中心而不是轴 x≈1
    old[45] = 5.0     # 被清理的横线行：保持旧值，不替换、不拉负
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1, 2]),
        zero_offset=3.0,
        return_debug=True,
    )
    xs = np.array([p["x"] for p in out])
    assert dbg["replaced_reasons"]["zero_floor"] >= 3
    assert np.all(xs[20:23] > 15.0), xs[20:23]
    assert xs[45] == pytest.approx(5.0 + 0.5)


def test_continuity_guard_clamps_isolated_jump_but_keeps_monotone_spike_chain():
    w_stroke = 4.0  # cap = 10px
    # 孤立单行跳变：中间行 60 与两侧 10 差 50px -> 被压回 cap
    final = np.array([10.0, 10.0, 60.0, 10.0, 10.0])
    replaced = np.array([False, False, True, False, False])
    n_adj = _continuity_guard(final, replaced, w_stroke)
    assert n_adj >= 1
    assert abs(final[2] - final[1]) <= 10.0 + 1e-9
    assert abs(final[2] - final[3]) <= 10.0 + 1e-9
    # 前驱带微弱同向漂移（10.0 -> 10.2 -> 60.0）时，孤立替换行仍必须被压回 cap
    final_drift = np.array([10.0, 10.2, 60.0, 10.0, 10.0])
    replaced_drift = np.array([False, False, True, False, False])
    n_adj_drift = _continuity_guard(final_drift, replaced_drift, w_stroke)
    assert n_adj_drift >= 1
    assert abs(final_drift[2] - final_drift[1]) <= 10.0 + 1e-9
    assert abs(final_drift[2] - final_drift[3]) <= 10.0 + 1e-9
    # 连续 >=2 行同向尖峰斜坡：允许保留
    final2 = np.array([10.0, 25.0, 40.0, 55.0, 10.0])
    replaced2 = np.array([False, True, True, True, False])
    _continuity_guard(final2, replaced2, w_stroke)
    assert final2[1] == pytest.approx(25.0)
    assert final2[2] == pytest.approx(40.0)
    assert final2[3] == pytest.approx(55.0)


def test_step5_cleared_hline_gray_ghost_does_not_pull_adjacent_bad_row():
    h, w = 90, 80
    x_true = np.full(h, 40.0)
    band, gray = _blurred_line(h, w, x_true, sigma=1.2, axis_cols=3)
    # 模拟 Step 5 已清掉 y=45 的参考横线，但灰度原图仍保留整行暗线残影
    gray[45, 3 : w - 2] = 0.0
    band[45, :] = False
    # 紧邻的 y=44 是零位卡死异常行，应修回 x≈40，而不是被 y=45 灰度残影横线拉偏
    old = x_true.copy()
    old[44] = 3.0
    old[45] = 5.0
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1, 2]),
        zero_offset=3.0,
        return_debug=True,
    )
    xs = np.array([p["x"] for p in out])
    assert dbg["replaced_reasons"]["zero_floor"] >= 1
    assert abs(xs[44] - (x_true[44] + 0.5)) <= 2.5, (xs[44], x_true[44])
    assert xs[45] == pytest.approx(5.0 + 0.5)


def test_large_tall_thick_column_uses_downsample_fallback():
    h, w = 2600, 160
    yy = np.arange(h, dtype=float)
    x_true = 80.0 + 2.0 * np.sin(yy / 30.0)
    band, gray = _thick_line(h, w, x_true, width=10.0)
    old = x_true.copy()
    old[1200:1203] = 2.5
    pts = _make_points(old)
    out, dbg = enhance_line_profile(
        band,
        gray,
        pts,
        c_start=0,
        y0=0,
        y1=h,
        band_axis_offsets=np.array([0, 1]),
        zero_offset=2.0,
        return_debug=True,
    )
    assert dbg["downsample"] == 2
    assert dbg["w_stroke"] > 8.0
    xs = np.array([p["x"] for p in out])
    assert np.all((xs[1200:1203] > 60.0) & (xs[1200:1203] < 100.0)), xs[1200:1203]


def test_filled_silhouette_skips_skeleton_path(tmp_path, monkeypatch):
    """填充剪影走原“填充顶边/右缘”逻辑，不进入 2D 骨架。"""
    h, w = 80, 100
    img = np.full((h, w), 255, dtype=np.uint8)
    for y in range(20, 70):
        img[y, 10 : 10 + (y - 20) + 10] = 0
    plate = tmp_path / "filled_line.png"
    Image.fromarray(np.stack([img] * 3, axis=-1)).save(plate)
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=str(plate))
    session.columns = [
        {
            "col_index": 0,
            "id": "roi_1_col00",
            "name": "filled",
            "species": "filled",
            "roi_id": None,
            "start": 10.0,
            "startX": 10.0,
            "end": float(w),
            "endX": float(w),
            "x_ticks": [
                {"px": 12.0, "value": 0.0},
                {"px": 22.0, "value": 10.0},
            ],
            "plot_type": "line",
            "reader_type": "line",
            "scale_type": "linear",
            "unit": "%",
            "axis_stroke_px": 2.0,
        }
    ]
    session.rois = {}
    session.roi = None
    session.data_ylim = [20.0, 70.0]

    import straditize_core.session_parts.digitize as digitize_mod

    def _boom(*_a, **_k):
        raise AssertionError("填充剪影不应调用 2D 骨架")

    monkeypatch.setattr(digitize_mod, "enhance_line_profile", _boom)
    res = session.digitize(0, reader_type="line")
    assert res["reader_type"] == "line"
    assert len(res["points"]) > 0


def test_wide_4px_axis_floating_line_strips_full_axis_and_enters_skeleton(
    tmp_path, monkeypatch
):
    """4px 宽 Y 轴 + 漂浮曲线（如 wuxuhai PCA1/PCA2）：第 4 列轴残墨不得把列误判为 filled。"""
    h, w = 120, 110
    img = np.full((h, w), 255, dtype=np.uint8)
    # 4px 宽独立左 Y 轴（c_start=10 -> band offset 0..3）
    img[10:110, 10:14] = 0
    yy = np.arange(10, 110)
    x_curve = np.round(50.0 + 14.0 * np.sin(yy / 9.0)).astype(int)
    for y, xc in zip(yy, x_curve):
        img[y, xc - 1 : xc + 2] = 0

    band = img[10:110, 10:105] < 128
    ax = _axis_ink_offsets(band)
    assert ax.tolist() == [0, 1, 2, 3]
    assert _band_is_filled(band, ax) is False

    plate = tmp_path / "wide_axis_line.png"
    Image.fromarray(np.stack([img] * 3, axis=-1)).save(plate)
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=str(plate))
    session.columns = [
        {
            "col_index": 0,
            "id": "roi_1_col00",
            "name": "PCA1",
            "species": "PCA1",
            "roi_id": None,
            "start": 10.0,
            "startX": 10.0,
            "end": 105.0,
            "endX": 105.0,
            "x_ticks": [{"px": 14.0, "value": 0.0}, {"px": 94.0, "value": 1.0}],
            "plot_type": "line",
            "reader_type": "line",
            "scale_type": "linear",
            "unit": "",
            "axis_stroke_px": 4.0,
        }
    ]
    session.rois = {}
    session.roi = None
    session.data_ylim = [10.0, 110.0]

    import straditize_core.session_parts.digitize as digitize_mod

    called = {"count": 0}
    orig = digitize_mod.enhance_line_profile

    def _spy(*args, **kwargs):
        called["count"] += 1
        return orig(*args, **kwargs)

    monkeypatch.setattr(digitize_mod, "enhance_line_profile", _spy)
    session.digitize(0, reader_type="line")
    assert called["count"] == 1


def test_near_zero_hollow_curve_is_not_misclassified_as_filled(tmp_path, monkeypatch):
    """近零空心曲线（>60% 行贴近基线、峰值行脱离基线留白）必须判为非填充并允许进 2D 骨架。"""
    h, w = 140, 90
    img = np.full((h, w), 255, dtype=np.uint8)
    # 2px 左轴（offset 0..1）
    img[10:130, 10:12] = 0
    for y in range(10, 130):
        ly = y - 10
        if 25 <= ly < 45 or 75 <= ly < 95:
            # 空心外冲峰：笔画脱离基线，中间留白
            xc = 10 + 18 + int(round(12.0 * np.sin((ly % 25) / 20.0 * np.pi)))
            img[y, xc - 1 : xc + 2] = 0
        else:
            # 近零行（占 80/120 = 66.7% > 50%）：笔画紧贴轴线右侧 offset 2..3
            img[y, 12:14] = 0

    band = img[10:130, 10:85] < 128
    ax = _axis_ink_offsets(band)
    assert ax.tolist() == [0, 1]
    assert _band_is_filled(band, ax) is False

    plate = tmp_path / "near_zero_hollow.png"
    Image.fromarray(np.stack([img] * 3, axis=-1)).save(plate)
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=str(plate))
    session.columns = [
        {
            "col_index": 0,
            "id": "roi_1_col00",
            "name": "Empetrum",
            "species": "Empetrum",
            "roi_id": None,
            "start": 10.0,
            "startX": 10.0,
            "end": 85.0,
            "endX": 85.0,
            "x_ticks": [{"px": 12.0, "value": 0.0}, {"px": 62.0, "value": 50.0}],
            "plot_type": "line",
            "reader_type": "line",
            "scale_type": "linear",
            "unit": "%",
            "axis_stroke_px": 2.0,
        }
    ]
    session.rois = {}
    session.roi = None
    session.data_ylim = [10.0, 130.0]

    import straditize_core.session_parts.digitize as digitize_mod

    called = {"count": 0}
    orig = digitize_mod.enhance_line_profile

    def _spy(*args, **kwargs):
        called["count"] += 1
        return orig(*args, **kwargs)

    monkeypatch.setattr(digitize_mod, "enhance_line_profile", _spy)
    session.digitize(0, reader_type="line")
    assert called["count"] == 1


def test_wide_fill_and_exaggerated_hybrid_remain_classified_as_filled():
    """反向护栏：宽实心填充、4px 宽轴实心填充、1x 实心+5x 外轮廓线仍必须判为 filled。"""
    # 1) 宽实心填充（前 10 列覆盖率全为 1.0，无断崖）：轴剥离不得越过 [0, 1, 2]
    wide_fill = np.zeros((100, 60), dtype=bool)
    wide_fill[:, :15] = True
    wide_fill[30:70, :35] = True
    ax_wide = _axis_ink_offsets(wide_fill)
    assert ax_wide.tolist() == [0, 1, 2]
    assert _band_is_filled(wide_fill, ax_wide) is True

    # 2) 4px 宽轴（0..3 全覆盖）+ 55% 行实心填充（offset 4..20）：
    #    断崖使轴剥离到 [0,1,2,3]，相对基线容差仍必须把贴着 x=4 的填充判为 True
    wide_axis_fill = np.zeros((100, 60), dtype=bool)
    wide_axis_fill[:, 0:4] = True
    wide_axis_fill[20:75, 4:22] = True
    ax_waf = _axis_ink_offsets(wide_axis_fill)
    assert ax_waf.tolist() == [0, 1, 2, 3]
    assert _band_is_filled(wide_axis_fill, ax_waf) is True

    # 3) 1x 实心填充 + 5x 分离外轮廓线（如 Potentilla）：外冲行仍有基线实心锚定，保持 True
    hybrid = np.zeros((100, 50), dtype=bool)
    hybrid[:, 0:3] = True
    hybrid[10:90, 3:7] = True
    hybrid[25:65, 20:23] = True
    ax_hyb = _axis_ink_offsets(hybrid)
    assert _band_is_filled(hybrid, ax_hyb) is True
