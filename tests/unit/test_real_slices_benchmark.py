# -*- coding: utf-8 -*-
"""真实期刊图谱切片基准回归：锁定 line 尖峰、点阵背景折线与紧邻粘连柱状图。"""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from straditize_core.session import StraditizeSession

SLICE_DIR = Path(__file__).parent / "fixtures" / "real_slices"


def _make_single_col_session(
    image_path: Path,
    reader_type: str,
    *,
    x0: float,
    x1: float,
    y0: int,
    y1: int,
    axis_stroke_px: float = 2.0,
) -> StraditizeSession:
    session = StraditizeSession()
    session.load_image(image_path=str(image_path))
    session._extract_foreground_from_settings()
    session.rois = [
        {
            "id": "roi_1",
            "x0": int(x0),
            "x1": int(x1),
            "y0": int(y0),
            "y1": int(y1),
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "g1",
                    "plot_type": reader_type,
                    "unit": "%",
                    "axis_stroke_px": axis_stroke_px,
                }
            ],
        }
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": image_path.stem,
            "start": float(x0),
            "end": float(x1),
            "startX": float(x0),
            "endX": float(x1),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": reader_type,
            "reader_type": reader_type,
        }
    ]
    return session


def test_stippled_line_tracks_dark_curve_without_losing_band() -> None:
    """复杂点阵+空心圆背景下的黑折线：不得因散点行丢弃整段或跳到左右边框。"""
    path = SLICE_DIR / "04_stippled_line_circles.jpg"
    w, h = Image.open(path).size
    session = _make_single_col_session(
        path,
        "line",
        x0=10.0,
        x1=float(w - 10),
        y0=32,
        y1=h,
        axis_stroke_px=0.0,
    )
    session.digitize(0, reader_type="line")
    pts = session.column_points[0]
    ctrls = session.control_points[0]
    xs = [float(p["x"]) for p in pts]
    assert len(ctrls) >= 40
    assert min(xs) >= 140.0
    assert max(xs) <= 400.0


def test_tight_touching_bars_split_beyond_merged_groups() -> None:
    """紧邻粘连柱状图：阶梯切分必须把 2-3 柱粘连组拆开，不能只检出 18 个分组。"""
    path = SLICE_DIR / "03_tight_bars.png"
    w, h = Image.open(path).size
    session = _make_single_col_session(
        path,
        "bar",
        x0=0.0,
        x1=float(w),
        y0=46,
        y1=h,
        axis_stroke_px=2.0,
    )
    session.digitize(0, reader_type="bar")
    cons = session.extract_horizon_consensus()
    assert cons["horizons_count"] >= 22


def test_spiky_line_reaches_outer_spike_tips() -> None:
    """高频长尖峰折线：不得把 >65% 列宽的尖峰当横线整行删掉。"""
    path = SLICE_DIR / "01_spiky_line.jpg"
    w, h = Image.open(path).size
    x0 = float(int(round(w * 0.45)))
    x1 = float(int(round(w * 0.98)))
    session = _make_single_col_session(
        path,
        "line",
        x0=x0,
        x1=x1,
        y0=0,
        y1=h,
        axis_stroke_px=2.0,
    )
    session.digitize(0, reader_type="line")
    pts = session.column_points[0]
    assert max(float(p["x"]) - x0 for p in pts) >= 255.0


def test_stippled_area_ignores_background_dots() -> None:
    """复杂点阵背景下的面积填充图：主连通域追踪不被零散点阵吸偏。"""
    path = SLICE_DIR / "05_stippled_area.jpg"
    w, h = Image.open(path).size
    x0 = float(int(round(w * 0.22)))
    session = _make_single_col_session(
        path,
        "area",
        x0=x0,
        x1=float(w),
        y0=52,
        y1=h,
        axis_stroke_px=2.0,
    )
    session.digitize(0, reader_type="area")
    pts = session.column_points[0]
    xs = [float(p["x"]) - x0 for p in pts]
    assert len(session.control_points[0]) >= 50
    assert min(xs) >= 60.0
    assert max(xs) <= 280.0


def test_overlapping_circles_filters_vertical_dotted_grid() -> None:
    """密集重叠空心圆+垂直虚线图：虚线圆点不混入 symbol 共识，空心圆环按单心拆分。"""
    path = SLICE_DIR / "06_overlapping_circles.png"
    w, h = Image.open(path).size
    session = _make_single_col_session(
        path,
        "symbol",
        x0=0.0,
        x1=float(w),
        y0=0,
        y1=h,
        axis_stroke_px=2.0,
    )
    session.digitize(0, reader_type="symbol")
    cons = session.extract_horizon_consensus()
    assert 8 <= cons["horizons_count"] <= 32


def test_lowres_exaggerated_cross_column_digitizes_both_cols() -> None:
    """低分辨率双层夸大+跨列穿轴：两列均可产出有效读数与控制点。"""
    path = SLICE_DIR / "02_lowres_exagg_cross.png"
    w, h = Image.open(path).size
    mid_x = w * 0.48
    session = StraditizeSession()
    session.load_image(image_path=str(path))
    session._extract_foreground_from_settings()
    session.rois = [
        {
            "id": "roi_1",
            "x0": 0,
            "x1": w,
            "y0": int(h * 0.14),
            "y1": h,
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "g1",
                    "plot_type": "area",
                    "exaggeration_mult": 5.0,
                    "unit": "%",
                    "axis_stroke_px": 2.0,
                }
            ],
        }
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "left",
            "start": 0.0,
            "end": float(mid_x),
            "startX": 0.0,
            "endX": float(mid_x),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": "area",
            "exaggeration_mult": 5.0,
        },
        {
            "id": "col_1",
            "col_index": 1,
            "name": "right",
            "start": float(mid_x),
            "end": float(w),
            "startX": float(mid_x),
            "endX": float(w),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": "area",
            "exaggeration_mult": 5.0,
        },
    ]
    for idx in (0, 1):
        session.digitize(idx, reader_type="area_exaggerated")
        assert len(session.control_points[idx]) >= 40


def test_multicolor_lines_with_cyan_background_separate_cleanly() -> None:
    """同列紫/橙双色曲线 + 浅蓝气候事件带：target_colors + exclude_colors 可分别追踪两曲线。"""
    path = SLICE_DIR / "07_multicolor_lines_bg.png"
    w, h = Image.open(path).size
    expected = [
        ("purple", ["#6c55a4"], 150.0),
        ("orange", ["#e59a40"], 100.0),
    ]
    for name, tc, min_peak_x in expected:
        session = StraditizeSession()
        session.load_image(image_path=str(path))
        session._extract_foreground_from_settings()
        session.rois = [
            {
                "id": "roi_1",
                "x0": 0,
                "x1": w,
                "y0": 0,
                "y1": h,
                "default_group_id": "grp_1",
                "x_groups": [
                    {
                        "id": "grp_1",
                        "name": name,
                        "plot_type": "line",
                        "unit": "%",
                        "axis_stroke_px": 0.0,
                        "target_colors": tc,
                        "exclude_colors": ["#c9ecec"],
                    }
                ],
            }
        ]
        session.active_roi_id = "roi_1"
        session.primary_roi_id = "roi_1"
        session.columns = [
            {
                "id": "col_0",
                "col_index": 0,
                "name": name,
                "start": 0.0,
                "end": float(w),
                "startX": 0.0,
                "endX": float(w),
                "roi_id": "roi_1",
                "x_group_id": "grp_1",
                "plot_type": "line",
            }
        ]
        session.digitize(0, reader_type="line")
        pts = session.column_points[0]
        assert len(session.control_points[0]) >= 20
        assert max(float(p["x"]) for p in pts) >= min_peak_x


def test_hatched_area_exaggerated_separates_inner_and_outer() -> None:
    """斜线填充内层 + 空心夸大外线：能稳定分离内外双层读数。"""
    path = SLICE_DIR / "08_hatched_area_exagg.png"
    w, h = Image.open(path).size
    session = StraditizeSession()
    session.load_image(image_path=str(path))
    session._extract_foreground_from_settings()
    session.rois = [
        {
            "id": "roi_1",
            "x0": 0,
            "x1": w,
            "y0": 5,
            "y1": h - 5,
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "g1",
                    "plot_type": "area",
                    "exaggeration_mult": 5.0,
                    "unit": "%",
                    "axis_stroke_px": 4.0,
                    "texture_mode": "fill",
                }
            ],
        }
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "hatched",
            "start": 0.0,
            "end": float(w),
            "startX": 0.0,
            "endX": float(w),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": "area",
            "exaggeration_mult": 5.0,
        }
    ]
    session.digitize(0, reader_type="area_exaggerated")
    pts = session.column_points[0]
    has_io = sum(1 for p in pts if "inner_xs_px" in p and "outer_xs_px" in p)
    assert len(session.control_points[0]) >= 20
    assert has_io >= 200


def test_zscore_floating_line_does_not_collapse_to_axis() -> None:
    """不与 Y 轴闭合的浮动 z-score 折线（含 2 条贯穿横线）：不得被拉回 Y 轴或被横线打断。"""
    path = SLICE_DIR / "09_zscore_floating_line.png"
    w, h = Image.open(path).size
    y1 = 335
    session = _make_single_col_session(
        path,
        "line",
        x0=0.0,
        x1=float(w),
        y0=0,
        y1=y1,
        axis_stroke_px=1.0,
    )
    session.digitize(0, reader_type="line")
    pts = session.column_points[0]
    xs = [float(p["x"]) for p in pts]
    assert len(session.control_points[0]) >= 25
    assert min(xs[:340]) >= 35.0
    assert max(xs[:340]) <= float(w) - 10.0


def test_symbol_line_hybrid_tracks_connected_diamonds() -> None:
    """symbol + line 混合：折线连接菱形符号时，line 模式可完整追踪每处菱形转折。"""
    path = SLICE_DIR / "10_symbol_line_hybrid.png"
    w, h = Image.open(path).size
    session = _make_single_col_session(
        path,
        "line",
        x0=0.0,
        x1=float(int(round(w * 0.48))),
        y0=0,
        y1=h,
        axis_stroke_px=2.0,
    )
    session.digitize(0, reader_type="line")
    assert len(session.control_points[0]) >= 8


def test_dense_fill_and_exagg_digitize_cleanly() -> None:
    """高样本密度 fill + exagg line 与高密度绿 fill 均可完整保留高频尖峰。"""
    p11 = SLICE_DIR / "11_dense_fill_exagg.png"
    w11, h11 = Image.open(p11).size
    s11 = _make_single_col_session(
        p11,
        "area",
        x0=0.0,
        x1=float(int(round(w11 * 0.48))),
        y0=0,
        y1=h11,
        axis_stroke_px=2.0,
    )
    s11.digitize(0, reader_type="area_exaggerated")
    assert len(s11.control_points[0]) >= 30

    p12 = SLICE_DIR / "12_dense_green_fill.png"
    w12, h12 = Image.open(p12).size
    s12 = _make_single_col_session(
        p12,
        "area",
        x0=0.0,
        x1=float(w12),
        y0=0,
        y1=h12,
        axis_stroke_px=1.0,
    )
    s12.digitize(0, reader_type="area")
    assert len(s12.control_points[0]) >= 40


def test_hline_removal_preserves_filled_curve_interior_issue97() -> None:
    """Issue #97：横线清理在分列前后均不得把实心填充曲线内部挖出白槽。"""
    path = SLICE_DIR / "13_hline_notch_damage.png"
    w, h = Image.open(path).size
    session = StraditizeSession()
    session.load_image(image_path=str(path))
    session._extract_foreground_from_settings()
    session.rois = [
        {"id": "roi_1", "x0": 0, "x1": w, "y0": 0, "y1": h, "default_group_id": "g1", "x_groups": []}
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    # 故意在分列前（columns=[]）执行检测与移除（截图放大线宽约 10-14px，放宽 line_width_max=20）
    det = session.detect_line_candidates(
        "roi_1", include_horizontal=True, include_vertical=False, line_width_max=20
    )
    h_cands = [c for c in det["candidates"] if c.get("axis") == "h"]
    assert len(h_cands) >= 1
    session.apply_line_removal("roi_1", selected_ids=[h_cands[0]["id"]])
    # 第 1 列实心填充区 x=32..55 在横线处仍应保留前景连通（不被挖白槽）
    at_y = int(h_cands[0]["at"])
    kept = session.foreground_mask & ~session.grid_line_mask
    assert kept[at_y, 32:55].all()


def test_dashed_horizontal_line_is_detected() -> None:
    """虚线横线（覆盖率 ~35% < 默认 0.55）必须被检出，单列实心块不得误报。"""
    import numpy as np
    from straditize_core.lines import detect_line_candidates

    ink = np.zeros((100, 200), dtype=bool)
    # row 30..31: 虚线横线（每 12px 画 4px，覆盖率 33%）
    for x in range(10, 190, 12):
        ink[30:32, x : x + 4] = True
    # row 60..75: 单列实心尖峰块（覆盖率 40%，非虚线）
    ink[60:75, 20:100] = True
    cands = detect_line_candidates(ink, [0, 200, 0, 100], include_horizontal=True, include_vertical=False)
    ats = [c["at"] for c in cands]
    assert any(29 <= y <= 32 for y in ats)
    assert not any(60 <= y <= 75 for y in ats)


def test_exagg_hollow_line_tracks_outer_contour() -> None:
    """1x 实心暗填充 + 5x/10x 浅色夸张外轮廓混合列：line 模式必须追踪最外侧连续轮廓。"""
    import numpy as np

    path = SLICE_DIR / "14_exagg_hollow_line.jpg"
    rgb = np.asarray(Image.open(path).convert("RGB"))
    h, _w, _ = rgb.shape
    dark_mask = (rgb[:, :, 0] < 110) & (rgb[:, :, 1] < 110) & (rgb[:, :, 2] < 120)

    # Col 1 (x0=8..283), Col 2 (x0=284..554), Col 3 (x0=554..798)
    for x0, x1, min_median_x, min_max_x in [
        (8.0, 283.0, 120.0, 230.0),
        (284.0, 554.0, 320.0, 440.0),
        (554.0, 798.0, 595.0, 670.0),
    ]:
        session = _make_single_col_session(
            path,
            "line",
            x0=x0,
            x1=x1,
            y0=0,
            y1=h,
            axis_stroke_px=10.0,
        )
        session.foreground_mask = dark_mask.copy()
        session.digitize(0, reader_type="line")
        xs = np.array([float(p["x"]) for p in session.column_points[0]])
        assert float(np.median(xs)) >= min_median_x
        assert float(np.max(xs)) >= min_max_x
