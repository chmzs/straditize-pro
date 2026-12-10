# -*- coding: utf-8 -*-
"""透视阈值滑条纯预览隔离与高对比着色回归测试。"""

from __future__ import annotations

import base64
import io
import numpy as np
import pytest
from PIL import Image

from straditize_core.session import StraditizeSession


def test_preview_only_does_not_mutate_session_threshold_or_mask() -> None:
    arr = np.full((30, 30), 250, dtype=np.uint8)
    arr[5:15, 5:15] = 40  # 深色主墨迹
    arr[18:25, 10:25] = 190  # 浅色条纹区域

    session = StraditizeSession()
    session.image = Image.fromarray(arr).convert("RGB")
    session.width = 30
    session.height = 30
    session.rois = [{"id": "roi_1", "name": "Main", "xlim": [0, 30], "ylim": [0, 30]}]
    session.active_roi_id = "roi_1"

    # 1. 先按默认 Otsu 提取全局前景
    base_res = session.extract_foreground(mode="otsu", return_overlay=True)
    orig_thresh = session.threshold
    orig_mode = session.segmentation_mode
    orig_mask = session.foreground_mask.copy()
    orig_fg_pixels = base_res["foreground_pixels"]

    # 2. 用高阈值 210 进行纯预览（滑条拖动语义）
    prev_res = session.extract_foreground(
        threshold=210,
        mode="binary",
        return_overlay=True,
        preview_only=True,
    )
    assert prev_res["preview_only"] is True
    assert prev_res["threshold"] == 210
    assert prev_res["foreground_pixels"] > orig_fg_pixels

    # 全局状态必须原封不动（不能被预览污染）
    assert session.threshold == orig_thresh
    assert session.segmentation_mode == orig_mode
    assert np.array_equal(session.foreground_mask, orig_mask)

    # 3. overlay_png 必须采用高对比青色 (6, 182, 212, 175) 而非白纸涂白
    b64 = prev_res["overlay_png"].split(",", 1)[1]
    overlay_img = np.array(Image.open(io.BytesIO(base64.b64decode(b64))))
    assert tuple(overlay_img[10, 10]) == (6, 182, 212, 175)
    assert tuple(overlay_img[20, 15]) == (6, 182, 212, 175)
    assert tuple(overlay_img[0, 0]) == (0, 0, 0, 0)


def test_group_target_colors_filters_black_outline_and_stipples() -> None:
    arr = np.full((40, 40, 3), 255, dtype=np.uint8)
    arr[5:35, 4:14] = [46, 158, 46]  # 绿色实心主曲线 (#2E9E2E)
    arr[5:35, 16:30:2] = [80, 80, 80]  # 灰黑点阵
    arr[5:35, 31] = [10, 10, 10]  # 纯黑外轮廓线

    session = StraditizeSession()
    session.image = Image.fromarray(arr, mode="RGB")
    session.width = 40
    session.height = 40
    session.rois = [
        {
            "id": "roi_1",
            "name": "Main",
            "xlim": [0, 40],
            "ylim": [0, 40],
            "default_group_id": "grp_1",
            "x_groups": [{"id": "grp_1", "name": "默认组", "unit": "%"}],
        }
    ]
    session.active_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_1",
            "name": "Taxa1",
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "startX": 0,
            "endX": 40,
        }
    ]
    session.extract_foreground(mode="otsu")
    assert bool(session.foreground_mask[15, 31]) is True

    # 1. 预览传 target_colors 只留绿色、剔除黑线与点阵，且不污染全局掩膜
    prev = session.extract_foreground(
        return_overlay=True,
        preview_only=True,
        target_colors=["#2e9e2e"],
    )
    assert prev["preview_only"] is True
    assert bool(session.foreground_mask[15, 31]) is True

    # 2. 写入组级 target_colors，列提取掩膜必须只留绿色
    res = session.roi_group_update("roi_1", "grp_1", {"target_colors": ["#2e9e2e"]})
    assert res["group"]["target_colors"] == ["#2E9E2E"]
    col_mask = session._extraction_mask_for_column(session.columns[0], roi_id="roi_1")
    assert col_mask is not None
    assert bool(col_mask[15, 8]) is True
    assert bool(col_mask[15, 16]) is False
    assert bool(col_mask[15, 31]) is False

    # 3. 传 None 清除目标色后恢复全局掩膜
    session.roi_group_update("roi_1", "grp_1", {"target_colors": None})
    col_mask_cleared = session._extraction_mask_for_column(
        session.columns[0], roi_id="roi_1"
    )
    assert col_mask_cleared is not None
    assert bool(col_mask_cleared[15, 31]) is True


def test_digitize_reset_manual_wipes_manual_and_deleted_points() -> None:
    arr = np.full((40, 40, 3), 255, dtype=np.uint8)
    arr[5:35, 2:18] = [20, 20, 20]

    session = StraditizeSession()
    session.image = Image.fromarray(arr).convert("RGB")
    session.width = 40
    session.height = 40
    session.data_ylim = [0, 39]
    session.rois = [
        {
            "id": "roi_1",
            "name": "Main",
            "xlim": [0, 40],
            "ylim": [0, 40],
            "default_group_id": "grp_1",
            "x_groups": [{"id": "grp_1", "name": "默认组", "unit": "%", "plot_type": "area"}],
        }
    ]
    session.active_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_1",
            "name": "Taxa1",
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "startX": 0,
            "endX": 40,
        }
    ]
    session.extract_foreground(mode="otsu")
    session.digitize(0)
    session.point_add(0, y=20.0, x=30.0)
    session._deleted_store().setdefault(0, set()).add(10)
    assert 20 in session._manual_store().get(0, {})

    # 默认 reset_manual=False 必须保留手工点与删除记录
    session.digitize(0)
    assert 20 in session._manual_store().get(0, {})
    assert 10 in session._deleted_store().get(0, set())

    # reset_manual=True 必须清空手工点与删除记录
    session.digitize(0, reset_manual=True)
    assert 20 not in session._manual_store().get(0, {})
    assert 10 not in session._deleted_store().get(0, set())


def test_consensus_remembers_deleted_auto_horizons_until_cleared() -> None:
    session = StraditizeSession()
    session.extract_horizon_consensus = lambda **kwargs: {  # type: ignore[method-assign]
        "pixel_y": [10, 20, 30],
        "horizons": [],
    }

    # 1. 初次提取 3 条自动共识层位
    res1 = session.samples_extract_consensus(tolerance_px=2.5, min_taxa_support=2)
    assert [s["row_px"] for s in res1["samples"]] == [10, 20, 30]

    # 2. 用户手工删掉 row=20（通过 samples_set 写回剩余两条）
    kept = [s for s in res1["samples"] if s["row_px"] != 20]
    session.samples_set(kept, source="manual")
    assert 20 in session._deleted_sample_rows_store()

    # 3. 再次提取共识：row=20 必须被跳过，不复活
    res2 = session.samples_extract_consensus(tolerance_px=2.5, min_taxa_support=2)
    assert [s["row_px"] for s in res2["samples"]] == [10, 30]

    # 4. 清空全部层位后，再提取共识：row=20 恢复（完全重置语义）
    session.samples_clear()
    assert len(session._deleted_sample_rows_store()) == 0
    res3 = session.samples_extract_consensus(tolerance_px=2.5, min_taxa_support=2)
    assert [s["row_px"] for s in res3["samples"]] == [10, 20, 30]


def test_group_texture_mode_remove_and_fill_stipples_and_dashes() -> None:
    arr = np.full((40, 50, 3), 255, dtype=np.uint8)
    # 实心黑块 [5:35, 3:13]
    arr[5:35, 3:13] = [15, 15, 15]
    # 右侧点阵 + dash 短划 [8:32, 17:35]，间距 3px
    for y in range(8, 32, 3):
        for x in range(17, 35, 4):
            arr[y, x : x + 2] = [20, 20, 20]

    session = StraditizeSession()
    session.image = Image.fromarray(arr).convert("RGB")
    session.width = 50
    session.height = 40
    session.rois = [
        {
            "id": "roi_1",
            "name": "Main",
            "xlim": [0, 50],
            "ylim": [0, 40],
            "default_group_id": "grp_1",
            "x_groups": [{"id": "grp_1", "name": "默认组", "unit": "%"}],
        }
    ]
    session.active_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_1",
            "name": "Taxa1",
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "startX": 0,
            "endX": 50,
        }
    ]
    session.extract_foreground(mode="otsu")

    # 1. 去纹理 (remove)：保留实心块中心，抹掉点阵/短划
    res_rm = session.roi_group_update("roi_1", "grp_1", {"texture_mode": "remove"})
    assert res_rm["group"]["texture_mode"] == "remove"
    mask_rm = session._extraction_mask_for_column(session.columns[0], roi_id="roi_1")
    assert mask_rm is not None
    assert bool(mask_rm[20, 8]) is True  # 实心保留
    assert int(mask_rm[8:32, 17:35].sum()) == 0  # 点阵/短划彻底清除

    # 2. 填纹理 (fill)：把点阵/短划缝隙桥接填成实心，同时右外侧白纸不被污染
    res_fill = session.roi_group_update("roi_1", "grp_1", {"texture_mode": "fill"})
    assert res_fill["group"]["texture_mode"] == "fill"
    mask_fill = session._extraction_mask_for_column(session.columns[0], roi_id="roi_1")
    assert mask_fill is not None
    assert bool(mask_fill[20, 8]) is True
    assert bool(mask_fill[15, 23]) is True  # 原本白缝隙已被填实
    assert bool(mask_fill[20, 45]) is False  # 柱外白纸保持空白

    # 3. 设回 none 清除覆写
    res_none = session.roi_group_update("roi_1", "grp_1", {"texture_mode": "none"})
    assert "texture_mode" not in res_none["group"]


def test_texture_remove_preserves_thin_continuous_outline_while_erasing_stipples() -> None:
    from straditize_core.image import apply_texture_morphology

    mask = np.zeros((60, 60), dtype=bool)
    mask[:, 0:2] = True
    # 1px 连续斜向细黑外轮廓（模拟浅灰填充未被阈值吃进时仅剩外轮廓的情形）
    for y in range(5, 55):
        x = 20 + (y // 3)
        mask[y, x] = True
    # 右侧点阵背景 (2x2px)
    for y in range(6, 54, 5):
        for x in range(44, 58, 5):
            mask[y : y + 2, x : x + 2] = True

    cleaned = apply_texture_morphology(mask, "remove")
    # 1px 连续轮廓必须 100% 保留，不得腐蚀断裂导致曲线掉 0
    assert int(cleaned[5:55, 18:42].any(axis=1).sum()) == 50
    # 点阵背景必须彻底清零
    assert int(cleaned[5:55, 44:58].sum()) == 0


def test_texture_fill_closes_mesh_without_flooding_closed_column_frame() -> None:
    from straditize_core.image import apply_texture_morphology

    mask = np.zeros((100, 80), dtype=bool)
    # 封闭外框（左脊 + 右框 + 上下框）
    mask[:, 0:2] = True
    mask[:, 78:80] = True
    mask[0:2, :] = True
    mask[98:100, :] = True
    # 左侧 [2, 32] 交叉斜线网格填充
    for y in range(2, 98):
        for x in range(2, 32):
            if (x + y) % 8 == 0 or (x - y) % 8 == 0:
                mask[y, x] = True
    # 右侧 [40, 74] 稀疏点阵背景
    for y in range(6, 94, 9):
        for x in range(42, 74, 9):
            mask[y : y + 2, x : x + 2] = True

    filled = apply_texture_morphology(mask, "fill", column_edges=[0, 80])
    # 左侧交叉网格内部已被填实
    assert float(filled[10:90, 6:28].mean()) > 0.85
    # 右侧空白区不得被封闭外框淹没（点阵已剥离，前景占比必须 <5%）
    assert float(filled[10:90, 40:74].mean()) < 0.05


def test_exclude_colors_removes_pale_orange_band_while_preserving_crossing_black_ink() -> None:
    arr = np.full((80, 80, 3), 255, dtype=np.uint8)
    # 浅橙色横跨气候事件带 (#FDD9B4)
    arr[25:55, :, :] = (253, 217, 180)
    # 穿过事件带的黑色主曲线（RGB 25,25,25）
    arr[10:70, 18:22, :] = (25, 25, 25)

    session = StraditizeSession()
    session.image = Image.fromarray(arr)
    session.image_array = arr.copy()
    session.width, session.height = 80, 80
    session.data_xlim = (0, 80)
    session.data_ylim = (0, 80)

    session.extract_foreground(threshold=235, mode="binary", exclude_colors=["#FDD9B4"])
    mask = session.foreground_mask
    assert mask is not None
    # 浅橙事件带纯色区必须被完全踢出
    assert int(mask[25:55, 35:75].sum()) == 0
    # 穿过事件带的黑线必须 100% 保留
    assert float(mask[25:55, 18:22].mean()) == 1.0


def test_line_viterbi_resists_vertical_dashed_reference_line_and_scatter_circles(tmp_path) -> None:
    arr = np.full((120, 90, 3), 255, dtype=np.uint8)
    # 左脊
    arr[:, 10:12, :] = 20
    # 内部垂直虚线参考线（x=45，每 6px 画 3px 短划）
    for y in range(10, 110, 6):
        arr[y : y + 3, 45:47, :] = 40
    # 横贯全列的 1px 分区横线（y=60）
    arr[60, 10:85, :] = 30
    # 浅灰散点干扰（偏离主曲线）
    for y in range(16, 106, 12):
        arr[y : y + 3, 70:73, :] = 120
    # 真实连续黑色斜向折线（从 x=30 穿过参考线 x=45 到 x=65）
    true_xs = {}
    for y in range(15, 105):
        tx = int(round(30 + (y - 15) * (35.0 / 90.0)))
        true_xs[y] = tx
        arr[y, tx - 1 : tx + 2, :] = 15

    img_path = tmp_path / "line_vref.png"
    Image.fromarray(arr).save(img_path)

    sess = StraditizeSession()
    sess.load_image(str(img_path))
    sess.data_xlim = [10, 85]
    sess.data_ylim = [10, 110]
    sess.extract_foreground(threshold=150, mode="binary")
    sess.columns = [
        {"name": "ACy", "species": "ACy", "start": 10, "end": 85, "startX": 10, "endX": 85, "plot_type": "line"}
    ]
    res = sess.digitize(0, reader_type="line", reset_manual=True)
    by_row = {int(p["row"]): float(p["x"]) for p in res["points"]}
    errs = [abs(by_row[y] - true_xs[y]) for y in range(15, 105)]
    assert float(np.mean(errs)) <= 1.5
    assert float(np.max(errs)) <= 3.0


def test_extract_foreground_preview_columns_returns_coverage() -> None:
    arr = np.full((60, 100, 3), 255, dtype=np.uint8)
    # Col 0 [0, 50]: solid ink on all rows [10:50]
    arr[10:50, 8:30, :] = 20
    # Col 1 [50, 100]: ink only on half the rows [10:30]
    arr[10:30, 58:80, :] = 20

    sess = StraditizeSession()
    sess.image = Image.fromarray(arr)
    sess.image_array = arr.copy()
    sess.width, sess.height = 100, 60
    sess.data_xlim = (0, 100)
    sess.data_ylim = (10, 50)
    sess.columns = [
        {"name": "FullCol", "start": 0, "end": 50, "startX": 0, "endX": 50},
        {"name": "HalfCol", "start": 50, "end": 100, "startX": 50, "endX": 100},
    ]

    res = sess.extract_foreground(
        threshold=128,
        mode="binary",
        return_overlay=True,
        preview_only=True,
        preview_columns=[0, 1],
    )
    cov = res.get("column_coverage")
    assert cov is not None and len(cov) == 2
    assert cov[0]["name"] == "FullCol" and cov[0]["coverage"] == pytest.approx(1.0)
    assert cov[1]["name"] == "HalfCol" and cov[1]["coverage"] == pytest.approx(0.5)
    assert sess.foreground_mask is None  # preview_only must not mutate session


def test_main_1x_source_survives_export_and_payload_roundtrip(tmp_path) -> None:
    from straditize_core.rpc_methods.system import _payload_column

    arr = np.full((100, 100, 3), 255, dtype=np.uint8)
    img_path = tmp_path / "exag.png"
    Image.fromarray(arr).save(img_path)

    sess = StraditizeSession()
    sess.load_image(str(img_path))
    sess.data_xlim = (0, 100)
    sess.data_ylim = (10, 90)
    sess.columns = [
        {
            "id": "taxa_0",
            "col_index": 0,
            "name": "Pinus",
            "start": 10,
            "end": 90,
            "startX": 10,
            "endX": 90,
            "exaggeration_mult": 5.0,
        }
    ]
    sess.column_points = {
        0: [
            {"row": 20, "x": 30.0, "source": "main_1x"},
            {"row": 50, "x": 60.0, "source": "exagg_5x"},
        ]
    }
    sess.control_points = {0: {20: 30.0, 50: 60.0}}
    sess.manual_points = {}

    proj_path = tmp_path / "exag_proj.json"
    sess.save_project(str(proj_path))

    sess2 = StraditizeSession()
    sess2.load_project(str(proj_path))
    col0 = dict(sess2.columns[0], col_index=0)
    payload = _payload_column(sess2, col0)
    p_by_y = {int(p["y"]): p for p in payload["controlPoints"]}
    assert p_by_y[20].get("source") == "main_1x"
    assert p_by_y[50].get("source") == "exagg_5x"


def test_patterned_fill_4cols_fixture_solidifies_all_four_patterns() -> None:
    """用真实难图 patterned_fill_4cols.jpg 验证纯黑/横条纹/棋盘/人字纹四列在 texture_mode='fill' 下全部填实且不淹没列右外缘空白。"""
    from pathlib import Path
    from straditize_core.image import apply_texture_morphology, to_binary

    fixture = Path(__file__).resolve().parent / "fixtures" / "hard_diagrams" / "patterned_fill_4cols.jpg"
    img = Image.open(fixture).convert("RGB")
    mask = to_binary(img, threshold=180)
    col_bounds = [(39, 145), (149, 257), (261, 371), (375, 490)]
    edges = [39, 145, 257, 371, 490]

    filled = apply_texture_morphology(mask, "fill", column_edges=edges)
    band_y0, band_y1 = 42, 285
    for c0, c1 in col_bounds:
        sub = filled[band_y0:band_y1, c0:c1]
        assert float(sub[:, 4:].any(axis=1).mean()) == 1.0
        # 所有行从左到右最远前景以内不允许残留内部空洞
        for ry in range(sub.shape[0]):
            fg = np.where(sub[ry, 3:])[0]
            assert fg.size > 0
            last_x = int(fg[-1])
            assert bool(sub[ry, 3 : 3 + last_x + 1].all()) is True
        # 列最右端原本空白的像素在填充后不得被无界填洞淹没（仅允许分区横线附近 5x5 闭运算扩展）
        orig_bg_right = ~np.asarray(mask[band_y0:band_y1, c1 - 2 : c1], dtype=bool)
        assert float(sub[:, -2:][orig_bg_right].mean()) < 0.05


def test_auto_foreground_cache_reuses_mask_and_invalidates() -> None:
    """自动前景掩膜的缓存键必须是（图像对象、阈值、模式、列边界）。

    这条门禁防两类静默错误：
    ① 每改一次目标色都重算整张掩膜（4000×2400 实测 2.5s，取色"卡住"的主因）；
    ② 换图后沿用上一张图的掩膜（比慢严重得多：读数会按上图的墨迹算）。
    """
    arr = np.full((40, 40, 3), 255, dtype=np.uint8)
    arr[5:35, 4:14] = [46, 158, 46]

    session = StraditizeSession()
    session.image = Image.fromarray(arr, mode="RGB")
    session.width = 40
    session.height = 40
    session.image_array = np.array(session.image)

    rgb = session.image_array[..., :3]
    alpha = np.full(rgb.shape[:2], 255, dtype=np.uint8)
    stacked = np.dstack([rgb, alpha])

    first = session._cached_auto_foreground(stacked, 600.0, "standard", None)
    again = session._cached_auto_foreground(stacked, 600.0, "standard", None)
    assert first is again, "同一组输入必须命中缓存（否则每个颜色旋钮都白付一次全图重算）"

    other_threshold = session._cached_auto_foreground(stacked, 300.0, "standard", None)
    assert other_threshold is not first, "阈值变了必须重算"

    session.image_array = np.array(session.image)  # 换图 = 新对象
    after_reload = session._cached_auto_foreground(stacked, 600.0, "standard", None)
    assert after_reload is not first, "换图后不得沿用上一张图的自动掩膜"
