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
