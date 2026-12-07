# -*- coding: utf-8 -*-
"""透视阈值滑条纯预览隔离与高对比着色回归测试。"""

from __future__ import annotations

import base64
import io
import numpy as np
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
