# -*- coding: utf-8 -*-
"""Regression tests for global binary overlay threshold and group-level threshold override."""

import numpy as np
import pytest
from PIL import Image

from straditize_core.protocol import INVALID_PARAMS, JsonRpcError
from straditize_core.session import StraditizeSession


def _make_two_column_pale_and_dark_image() -> Image.Image:
    # White canvas 240x300: col0 [20..120) pale sage-green (RGB 159,179,134, gray ~168),
    # col1 [120..220) dark teal (RGB 0,158,115, gray ~112), each with 2px black left axis.
    arr = np.full((240, 260, 3), 255, dtype=np.uint8)
    arr[20:220, 20:22] = 0
    arr[60:180, 22:95] = (159, 179, 134)
    arr[20:220, 120:122] = 0
    arr[60:180, 122:195] = (0, 158, 115)
    return Image.fromarray(arr, mode="RGB")


def test_group_threshold_validation_and_clear():
    s = StraditizeSession()
    roi_res = s.roi_create(name="pollen", composition=True)
    roi_id = roi_res["roi"]["id"]
    gid = roi_res["roi"]["default_group_id"]

    res = s.roi_group_update(roi_id, gid, {"threshold": 200})
    assert res["group"]["threshold"] == 200.0

    res_clear = s.roi_group_update(roi_id, gid, {"threshold": None})
    assert "threshold" not in res_clear["group"]

    for bad in (-1, 256, "abc"):
        with pytest.raises(JsonRpcError) as ctx:
            s.roi_group_update(roi_id, gid, {"threshold": bad})
        assert ctx.value.code == INVALID_PARAMS


def test_group_threshold_extracts_pale_column_without_changing_global(tmp_path):
    img_path = tmp_path / "pale_and_dark.png"
    _make_two_column_pale_and_dark_image().save(img_path)
    s = StraditizeSession()
    s._init_rois()
    s._init_cleanup()
    s.load_image(image_path=str(img_path))
    roi = s.rois[0]
    roi_id = roi["id"]
    s.roi_update(roi_id, x0=15, x1=240, y0=20, y1=220)
    s.columns = [
        {"col_index": 0, "id": f"{roi_id}_col01", "name": "Pinus", "roi_id": roi_id, "startX": 20.0, "endX": 120.0, "start": 20.0, "end": 120.0},
        {"col_index": 1, "id": f"{roi_id}_col02", "name": "Quercus", "roi_id": roi_id, "startX": 120.0, "endX": 220.0, "start": 120.0, "end": 220.0},
    ]

    # Global threshold at 140 misses pale RGB(159,179,134) (luminance ~168)
    fg = s.extract_foreground(threshold=140.0, mode="binary", return_overlay=True)
    assert fg["overlay_png"].startswith("data:image/png;base64,")
    global_thresh = fg["threshold"]
    assert global_thresh == 140.0

    pale_before = s.digitize(col_index=0)["points"]
    max_x_before = max(p["x"] for p in pale_before if 60 <= p["y"] < 180)
    assert max_x_before < 30.0

    # Put col0 into a dedicated group with threshold=200
    g_pale = s.roi_group_create(roi_id, name="PaleGroup")["group"]
    s.roi_group_update(roi_id, g_pale["id"], {"threshold": 200})
    s.column_update(0, {"x_group_id": g_pale["id"]})

    # Global threshold remains untouched, while col0 now extracts up to x~95
    assert s.threshold == global_thresh
    pale_after = s.digitize(col_index=0)["points"]
    max_x_after = max(p["x"] for p in pale_after if 60 <= p["y"] < 180)
    assert max_x_after >= 93.0
