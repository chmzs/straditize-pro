# -*- coding: utf-8 -*-
"""Regression tests for OCR dictionary expansion, DP alignment, and wide-box splitting."""

import numpy as np

from straditize_core.ocr.dictionary import PollenDictionary
from straditize_core.ocr.engine import OcrTaxaRecognitionEngine, snap_labels_to_columns


def test_harmonization_dictionary_supplement_preserves_diatoms_and_types():
    d = PollenDictionary()
    assert len(d.latin_index) > 1500
    assert d.match_text("Abelia")["suggested_name"] == "Abelia"
    assert d.match_text("Adoxaceae")["suggested_name"] == "Adoxaceae"
    assert d.match_text("Navicla")["suggested_name"] == "Navicula"
    assert d.match_text("Astragalus")["suggested_name"] == "Astragalus"
    assert d.match_text("Solidago-type")["suggested_name"] == "Solidago-type"


def test_snap_labels_keeps_strict_contract_and_provides_dp_suggestions():
    cols = [
        {"id": "c1", "col_index": 0, "startX": 100.0, "endX": 200.0, "name": "Col1"},
        {"id": "c2", "col_index": 1, "startX": 200.0, "endX": 300.0, "name": "Col2"},
        {"id": "c3", "col_index": 2, "startX": 300.0, "endX": 400.0, "name": "Col3"},
    ]
    # Middle column c2 is missing its label, and l3 is slightly right-shifted near c3
    labels = [
        {"id": "l1", "anchor_x": 145.0, "bbox": [(130, 10), (160, 10), (160, 40), (130, 40)]},
        {"id": "l3", "anchor_x": 350.0, "bbox": [(330, 10), (370, 10), (370, 40), (330, 40)]},
    ]
    res = snap_labels_to_columns(labels, cols)
    assert res["matched"] is False
    assert res["assigned"] == {}
    assert res["columns_without_label"] == ["c2"]
    assert res["suggested_assigned"] == {"l1": "c1", "l3": "c3"}


def test_split_wide_box_only_splits_at_clear_valleys():
    gray = np.full((40, 200), 255.0)
    # Two glued words: [10..70] and [90..160] with a 20px blank valley
    gray[8:32, 10:70] = 20.0
    gray[8:32, 90:160] = 20.0
    boxes = OcrTaxaRecognitionEngine._split_wide_box(gray, 10, 8, 160, 32, max_box_w=90.0)
    assert len(boxes) == 2
    assert boxes[0][2] == boxes[1][0]

    # Single word with tiny 2px char gaps must not be split
    gray2 = np.full((40, 200), 255.0)
    for x in range(10, 150, 10):
        gray2[8:32, x : x + 8] = 20.0
    boxes2 = OcrTaxaRecognitionEngine._split_wide_box(gray2, 10, 8, 150, 32, max_box_w=90.0)
    assert len(boxes2) == 1


def test_missing_first_label_keeps_col1_unmatched_without_cascading_shift():
    """第 1 列漏识别时必须保留 col01 默认名，绝不能把第 2 列（宽列左缘锚点）强拉到第 1 列导致全表错位。"""
    cols = [
        {"id": "col01", "col_index": 0, "startX": 166.0, "endX": 211.0, "name": "col01"},
        {"id": "col02", "col_index": 1, "startX": 211.0, "endX": 319.0, "name": "col02"},
        {"id": "col03", "col_index": 2, "startX": 319.0, "endX": 362.0, "name": "col03"},
        {"id": "col04", "col_index": 3, "startX": 362.0, "endX": 407.0, "name": "col04"},
        {"id": "col05", "col_index": 4, "startX": 407.0, "endX": 452.0, "name": "col05"},
    ]
    # Col 1 (Picea) missed by OCR; Pinus sits at x=220 (inside Col 2, closer to Col 1's midpoint 188.5 than Col 2's midpoint 265!)
    labels = [
        {"id": "l_pinus", "ocr_text": "Pinus", "anchor_x": 220.0},
        {"id": "l_tsuga", "ocr_text": "Tsuga", "anchor_x": 328.0},
        {"id": "l_cup", "ocr_text": "Cupressaceae", "anchor_x": 370.0},
        {"id": "l_eph", "ocr_text": "Ephedra", "anchor_x": 415.0},
    ]
    res = snap_labels_to_columns(labels, cols)
    assert res["suggested_assigned"] == {
        "l_pinus": "col02",
        "l_tsuga": "col03",
        "l_cup": "col04",
        "l_eph": "col05",
    }
    assert "col01" not in res["suggested_assigned"].values()


def test_slanted_baseline_overhang_aligns_without_left_shift():
    """45° 斜向标签受旋转框 3px 外扩影响，anchor_x 常落在列左缘 startX 左侧 1~6px（紧贴上一列右缘）；
    满列时必须精确 1 对 1 对齐，漏掉第 1 列时仍不得整体左移一列。"""
    cols = [
        {"id": "col01", "col_index": 0, "startX": 166.0, "endX": 211.0, "name": "col01"},
        {"id": "col02", "col_index": 1, "startX": 211.0, "endX": 319.0, "name": "col02"},
        {"id": "col03", "col_index": 2, "startX": 319.0, "endX": 362.0, "name": "col03"},
        {"id": "col04", "col_index": 3, "startX": 362.0, "endX": 407.0, "name": "col04"},
        {"id": "col05", "col_index": 4, "startX": 407.0, "endX": 452.0, "name": "col05"},
    ]
    full_labels = [
        {"id": "l_picea", "ocr_text": "Picea", "anchor_x": 162.2},
        {"id": "l_pinus", "ocr_text": "Pinus", "anchor_x": 206.8},
        {"id": "l_tsuga", "ocr_text": "Tsuga", "anchor_x": 315.6},
        {"id": "l_cup", "ocr_text": "Cupressaceae", "anchor_x": 360.9},
        {"id": "l_eph", "ocr_text": "Ephedra", "anchor_x": 404.0},
    ]
    res_full = snap_labels_to_columns(full_labels, cols)
    assert res_full["suggested_assigned"] == {
        "l_picea": "col01",
        "l_pinus": "col02",
        "l_tsuga": "col03",
        "l_cup": "col04",
        "l_eph": "col05",
    }

    # 即使 Picea 真漏识，ax=206.8（距 Col 2 startX 仅 4.2px、在 Col 1 右缘 91% 处）仍应归 Col 2
    res_missing = snap_labels_to_columns(full_labels[1:], cols)
    assert res_missing["suggested_assigned"] == {
        "l_pinus": "col02",
        "l_tsuga": "col03",
        "l_cup": "col04",
        "l_eph": "col05",
    }
    assert "col01" not in res_missing["suggested_assigned"].values()


def test_session_ocr_rescan_column_targets_requested_column(tmp_path):
    """ocr.rescanColumn 应只针对目标列重识并返回绑定到该列的 label 条目。"""
    from PIL import Image, ImageDraw
    from straditize_core.session import StraditizeSession

    img = Image.new("RGB", (400, 220), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((220, 40), "Pinus", fill=(0, 0, 0))

    sess = StraditizeSession()
    sess.image = img
    sess.width, sess.height = img.size
    sess.columns = [
        {"id": "roi_1_col01", "col_index": 0, "name": "col01", "startX": 80.0, "endX": 180.0},
        {"id": "roi_1_col02", "col_index": 1, "name": "col02", "startX": 180.0, "endX": 300.0},
    ]

    res = sess.ocr_rescan_column("roi_1_col02", label_row_bbox=[60, 10, 340, 120], angle_deg=0.0)
    assert res["success"] is True
    assert res["column_id"] == "roi_1_col02"
    # 即使纯像素字太小未检出，返回契约也必须严格为 None 或带 associated_column_id 的条目
    if res["label"] is not None:
        assert res["label"]["associated_column_id"] == "roi_1_col02"


def test_ocr_apply_labels_allows_swapping_or_shifting_existing_column_names():
    """两列交换名称或整段顺移时，最终态无重名，ocr.applyLabels 不得误报冲突；真重复仍应报错。"""
    import pytest
    from straditize_core.protocol import JsonRpcError
    from straditize_core.session import StraditizeSession

    sess = StraditizeSession()
    sess.columns = [
        {"id": "roi_1_col19", "col_index": 0, "name": "Thalictrum", "species": "Thalictrum", "roi_id": "roi_1"},
        {"id": "roi_1_col20", "col_index": 1, "name": "Umbelliferae", "species": "Umbelliferae", "roi_id": "roi_1"},
    ]
    sess.taxa_names = ["Thalictrum", "Umbelliferae"]

    res = sess.ocr_apply_labels(
        [
            {"associated_column_id": "roi_1_col19", "suggested_name": "Umbelliferae"},
            {"associated_column_id": "roi_1_col20", "suggested_name": "Thalictrum"},
        ]
    )
    assert res["success"] is True
    assert [c["name"] for c in sess.columns] == ["Umbelliferae", "Thalictrum"]

    with pytest.raises(JsonRpcError):
        sess.ocr_apply_labels(
            [
                {"associated_column_id": "roi_1_col19", "suggested_name": "Pinus"},
                {"associated_column_id": "roi_1_col20", "suggested_name": "Pinus"},
            ]
        )
