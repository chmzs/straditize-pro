# -*- coding: utf-8 -*-
"""中间插入列后按 startX 从左到右重排并同步 col_index 数据映射的回归测试。"""

from __future__ import annotations

from straditize_core.session import StraditizeSession


def test_column_add_inserts_in_startx_order_and_preserves_existing_data() -> None:
    session = StraditizeSession()
    session.rois = [{"id": "roi_1", "name": "Main", "xlim": [0, 500], "ylim": [0, 100]}]
    session.active_roi_id = "roi_1"

    r1 = session.column_add({"name": "Pinus", "startX": 100, "endX": 200})
    r2 = session.column_add({"name": "Quercus", "startX": 300, "endX": 400})
    assert r1["col_index"] == 0
    assert r2["col_index"] == 1

    # 给原第 1 列 (Quercus, index=1) 放一点控制点，验证插队后不会跟丢
    session.control_points[1] = {10: 350.0}

    # 在中间插入 Betula (startX=210..290)
    r_mid = session.column_add({"name": "Betula", "startX": 210, "endX": 290})
    assert r_mid["col_index"] == 1
    assert [c["name"] for c in session.columns] == ["Pinus", "Betula", "Quercus"]
    assert [c["col_index"] for c in session.columns] == [0, 1, 2]
    assert session.taxa_names == ["Pinus", "Betula", "Quercus"]
    # 原 Quercus 的控制点必须跟着迁移到新 index=2
    assert session.control_points[2] == {10: 350.0}
    assert session.control_points[1] == {}
