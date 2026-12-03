# -*- coding: utf-8 -*-
"""`algorithm.degrid` 是对外接口：这条判据钉住"它还活着、且不是结构性 0"。

## 为什么单独立一条

S2「去线灵敏度」面板下线后，`algorithm.degrid` 在前端**零调用**（清理几何改走
`applyLineRemoval` + `lineCandidates`）。§9 因此登记过两个判断：

1. 「改它或删它，当前测试**不会红**」——**过时**：`tests/integration/test_rpc.py:1105`
   已经按 RPC 名调它并断言 strength / max_thickness / overlay_png 等返回体；
2. 「`stats.degrid_removed_pixels` 是结构性常量 0」——**也不成立**：该值是
   `(raw_ink & self.degrid_line_mask).sum()`，而掩膜由 `algorithm_degrid` 写入
   （`core.py:2020`）。它在界面上恒 0 只是因为没人调它，不是因为算不出来。

这条判据把第 2 点钉成**可证伪的性质**：经 RPC 调一次 degrid，掩膜必须非空、
`cleanup_stats["degrid_removed_pixels"]` 必须 > 0。把 `core.py` 里那句赋值摘掉
（"反正前端不调"的顺手清理），这条立刻变红。

## 反向验证

临时把 `self.degrid_line_mask = auto` 改成 `= None` → 两条断言同时红。
"""

from __future__ import annotations

from straditize_core.protocol import JsonRpcDispatcher
from straditize_core.rpc_methods import cleanup as cleanup_methods
from straditize_core.session import StraditizeSession

PLATE = "straditize_core/assets/tutorials/rlgh3-pollen.png"


def _session() -> StraditizeSession:
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=PLATE)
    session.detect_columns(data_xlim=[330, 1330], data_ylim=[233, 869])
    return session


def _dispatch(session: StraditizeSession, method: str, **params) -> dict:
    dispatcher = JsonRpcDispatcher()
    cleanup_methods.register(dispatcher, session)
    return dispatcher.handle_object(
        {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    )


def test_degrid_rpc_still_works_and_populates_the_stat() -> None:
    session = _session()

    response = _dispatch(session, "algorithm.degrid", strength="medium")

    result = response["result"]
    assert result["strength"] == "medium"
    assert result["max_thickness"] >= 1
    assert result["overlay_png"].startswith("data:image/png;base64,"), (
        "QC 叠加图是对外接口的返回值之一，前端面板下线不代表它可以不发"
    )
    assert session.degrid_line_mask is not None, (
        "掩膜没写回会话：这正是有人以『前端不调』为由删掉赋值时会发生的事"
    )

    stats = _dispatch(session, "algorithm.applyLineRemoval")["result"]["stats"]

    assert stats["degrid_removed_pixels"] > 0, (
        f"degrid_removed_pixels={stats['degrid_removed_pixels']}：它不是结构性常量 0，"
        "而应反映 degrid 掩膜与墨迹的交集"
    )


def test_degrid_off_clears_the_mask_and_the_stat() -> None:
    session = _session()
    _dispatch(session, "algorithm.degrid", strength="medium")
    assert session.degrid_line_mask is not None

    _dispatch(session, "algorithm.degrid", strength="off")
    assert session.degrid_line_mask is None

    stats = _dispatch(session, "algorithm.applyLineRemoval")["result"]["stats"]
    assert stats["degrid_removed_pixels"] == 0


def test_degrid_invalidates_readings_and_undo_restores_them(tmp_path) -> None:
    """#264: algorithm.degrid 后无需手动重数字化，导出与 QA 立即反映新掩膜，undo 同步复原。"""
    import csv
    import io
    import numpy as np
    from PIL import Image

    # 构造合成黑白图：1 列 [20, 80), 竖轴 x=20..21, 行 30 有横贯网格线 x=20..78, 行 50 正常信号 x=20..40
    arr = np.full((100, 100), 255, dtype=np.uint8)
    arr[10:90, 20:22] = 0
    arr[30, 20:79] = 0  # 横向网格线（与正常信号不同，横贯整列）
    arr[50, 20:41] = 0  # 未受清理影响的正常数据行
    # 在列外延伸一条贯穿线保证 detect_grid_lines 识别到行 30 为横向网格线
    arr[30, 5:95] = 0

    img_path = tmp_path / "grid.png"
    Image.fromarray(arr).save(img_path)

    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=str(img_path))
    session.roi_create(x0=10, x1=90, y0=10, y1=90, composition=True)
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "start": 20,
            "end": 80,
            "axis_stroke_px": 0.0,
            "x_ticks": [
                {"pixel": 20.0, "value": 0.0},
                {"pixel": 80.0, "value": 100.0},
            ],
        }
    ]
    session.calibrate_axes(
        y_marks=[{"px": 10.0, "value": 0.0}, {"px": 90.0, "value": 80.0}],
        unit="cm",
    )
    session.samples_set(
        samples=[
            {"row_px": 30, "depth": 20.0, "source": "manual"},
            {"row_px": 50, "depth": 40.0, "source": "manual"},
        ]
    )
    def _read_csv_values() -> dict[str, float]:
        csv_text = session.export_csv()
        rows = list(csv.DictReader(io.StringIO(csv_text)))
        return {r["depth"]: float(r["Pinus"]) for r in rows}

    before = _read_csv_values()
    assert before["20.0"] > 90.0, f"清理前网格线行应接近满格，实际 {before}"
    qa_before = session.qa_summarize()["sum"]["max"]

    res = _dispatch(session, "algorithm.degrid", strength="medium", remove_vertical=False)["result"]
    assert 30 in res["horizontal_rows"]

    after_degrid = _read_csv_values()
    assert after_degrid["20.0"] < 5.0, f"清理后无需重数字化，网格线行应降至 0 附近，实际 {after_degrid}"
    assert after_degrid["40.0"] == before["40.0"], "未受清理影响的行读数必须逐值相等"
    qa_after = session.qa_summarize()["sum"]["max"]
    assert qa_after < qa_before

    # history.undo 之后掩膜与读数必须同进同退
    undo_res = session.history_undo()
    assert undo_res["success"] is True
    assert session.degrid_line_mask is None
    after_undo = _read_csv_values()
    assert after_undo == before

    # 再次 degrid 后调用 strength='off' 也必须同步失效并恢复读数
    _dispatch(session, "algorithm.degrid", strength="medium", remove_vertical=False)
    assert _read_csv_values()["20.0"] < 5.0
    _dispatch(session, "algorithm.degrid", strength="off")
    assert _read_csv_values() == before
