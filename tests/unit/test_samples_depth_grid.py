"""`samples.fromDepthGrid`：等距网格层位（S4）。

## 要解决什么

`samples_extract_consensus` 的行集是「多列拐点聚类」，点密度由拐点数决定：同一张图，
数字化从稀疏控制点换成稠密逐行曲线后点数 203 → 355（实测，
`docs/findings/recon-20261117.md` §5）。用户要的「按钻孔采样间隔出数」是另一种行集。
本文件钉住它的三条语义：**深度严格等距**、**行落在 ROI 内**、**该报错时报错**。

## 判据

1. 生成的层位深度差恒等于 `step`（±1e-6），行数与 `floor((end-start)/step)+1` 相等；
   `source` 全为 `grid`，且 `depth_grid` 与 `samples` 是同一批数（两条导出行集同源）。
   反向：任何"取共识点再等分"的实现都会让深度差抖动，判据 1 红。
2. 导出（`export_data('csv')`）的行数 = 层位数 —— 网格是**真的**变成了导出行集，
   不是只写了个字段。
3. 越界与过细步长必须抛 `INVALID_PARAMS` 并说明真实区间 / 分辨率，不许静默外推、
   不许静默去重。
"""

from __future__ import annotations

import math

import pytest

from straditize_core.protocol import ALGORITHM_ERROR, JsonRpcError
from straditize_core.session import StraditizeSession

PLATE = "straditize_core/assets/tutorials/rlgh3-pollen.png"
YLIM = [233, 869]
Y_MARKS = [
    {"pixel": 233.0, "val": 0.0},
    {"pixel": 869.0, "val": 100.0},
]


def _session() -> StraditizeSession:
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=PLATE)
    session.detect_columns(data_xlim=[330, 1330], data_ylim=list(YLIM))
    session.calibrate_axes(y_marks=[dict(m) for m in Y_MARKS], unit="cm")
    return session


def test_grid_horizons_are_exactly_equally_spaced() -> None:
    session = _session()
    result = session.samples_from_depth_grid(step=1.0)

    samples = session.samples
    assert result["count"] == len(samples) == 101, "0..100 每 1cm ⇒ 101 层"
    depths = [float(s["depth"]) for s in samples]
    gaps = [b - a for a, b in zip(depths, depths[1:])]
    assert max(abs(gap - 1.0) for gap in gaps) < 1e-6, f"深度不等距：{gaps[:6]}"
    assert {s["source"] for s in samples} == {"grid"}
    assert len(session.depth_grid) == len(samples), "depth_grid 与 samples 必须同源"
    assert [float(d) for d in session.depth_grid] == depths

    rows = [int(s["row_px"]) for s in samples]
    assert rows == sorted(rows), "行号必须单调递增"
    assert all(YLIM[0] <= row <= YLIM[1] for row in rows), "层位必须落在 ROI 内"
    # 行距允许 ±1px：像素是整数，1cm 在该标定下是 6.36px。
    row_gaps = {b - a for a, b in zip(rows, rows[1:])}
    assert max(row_gaps) - min(row_gaps) <= 1, f"行距抖动过长：{sorted(row_gaps)}"


def test_grid_rowset_becomes_the_exported_rows() -> None:
    session = _session()
    if session.columns:
        c0 = session.columns[0]
        sx = float(c0.get("startX", c0.get("start", 330.0)))
        session.calibrate_column_xticks(
            0, [{"px": sx, "value": 0.0}, {"px": sx + 40.0, "value": 100.0}]
        )
    session.samples_from_depth_grid(step=2.0)
    expected = len(session.samples)

    result = session.export_data("csv")
    text = result.get("csv") or result.get("csv_content") or ""
    rows = [line for line in text.strip().splitlines()[1:] if line.strip()]
    assert len(rows) == expected, f"导出 {len(rows)} 行 ≠ 层位 {expected} 个"


def test_grid_rejects_interval_outside_calibration() -> None:
    session = _session()
    with pytest.raises(JsonRpcError) as exc:
        session.samples_from_depth_grid(step=1.0, start_depth=-5.0, end_depth=50.0)
    message = str(exc.value)
    assert "标定区间" in message and "0.0" in message and "100.0" in message


def test_grid_rejects_step_finer_than_pixel_resolution() -> None:
    """0.1cm 在该标定下只有 0.636px：多个深度会落到同一行 ⇒ 必须报错而不是静默去重。"""
    session = _session()
    with pytest.raises(JsonRpcError) as exc:
        session.samples_from_depth_grid(step=0.1)
    assert "行分辨率" in str(exc.value)
    assert session.samples == [], "报错时不得留下半成品层位"


def test_grid_requires_calibration() -> None:
    session = StraditizeSession()
    session._init_cleanup()
    session.load_image(image_path=PLATE)
    with pytest.raises(JsonRpcError) as exc:
        session.samples_from_depth_grid(step=1.0)
    assert "Y 轴标定" in str(exc.value)


def test_grid_count_matches_formula_for_odd_span() -> None:
    """区间不能被步长整除时，行数按 floor(span/step)+1（不偷偷补一行到上界）。"""
    session = _session()
    step = 3.0
    result = session.samples_from_depth_grid(step=step)
    expected = int(math.floor(100.0 / step)) + 1
    assert result["count"] == expected


def test_grid_step_exceeding_span_raises_algorithm_error() -> None:
    """步长大于区间长度（只能生成 1 个层位）应报 ALGORITHM_ERROR，而非参数格式不合规。"""
    session = _session()
    with pytest.raises(JsonRpcError) as exc:
        session.samples_from_depth_grid(step=150.0)
    assert exc.value.code == ALGORITHM_ERROR
    assert "不足以生成两个层位" in str(exc.value)


def test_samples_depth_mismatch_diagnostics_and_basis_labels_270() -> None:
    """#270 方案 A：不拦截手填深度，但在 samples 与两类导出中显式标注基准与偏差。"""
    session = _session()
    if session.columns:
        c0 = session.columns[0]
        sx = float(c0.get("startX", c0.get("start", 330.0)))
        session.calibrate_column_xticks(
            0, [{"px": sx, "value": 0.0}, {"px": sx + 40.0, "value": 100.0}]
        )

    # row_px=233 -> calc_depth=0.0；故意传入手填 depth=12.5
    res_set = session.samples_set([{"row_px": 233, "depth": 12.5, "source": "manual"}])
    assert res_set["samples"][0]["depth"] == 12.5
    assert res_set["samples"][0]["depth_mismatch"] is True
    assert res_set["samples"][0]["depth_calibrated"] == 0.0
    assert res_set["depth_mismatch_count"] == 1
    assert res_set["depth_mismatches"][0]["depth_declared"] == 12.5

    res_list = session.samples_list()
    assert res_list["depth_mismatch_count"] == 1

    exp_res = session.export_data("csv")
    assert exp_res["depth_basis"] == "sample_row_px"
    assert len(exp_res["sample_depth_mismatches"]) == 1

    grid_res = session.extract_grid_values(depths=[0.0, 12.5])
    assert grid_res["depth_basis"] == "y_calibration"
    assert len(grid_res["sample_depth_mismatches"]) == 1
