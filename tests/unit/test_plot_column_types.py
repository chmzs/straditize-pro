"""逐列形态（`plot_type`）必须逐列生效，不是全局一个开关。

## 背景

画布上每列可以是 `area / bar / line / symbol`（`frontend/src/types/pollen.ts`），
但 R 模板此前只有全局 `silhouette/bar/line` 三个 flag —— 画布改了形态，出图还是老样子。

## 做法

`plot_type.<列名>` 写进 settings，R 侧按相邻同形态连续切片，用 `rioja::strat.plot(..., add = TRUE)`
逐段渲染，保证只依赖 CRAN `rioja` 且严格对齐逐列形态。

## 判据

1. settings 里每列都有一条 `plot_type.<列名>`；
2. 把一列改成 `line`、另一列改成 `symbol`，产物字节必须变化；
3. 脚本里必须出现 `rioja::strat.plot(` 与逐片 `plot.poly = sl$poly`（缺 key 的列退回全局开关）。

反向验证：把 `plot.poly = sl$poly` 改成恒 `TRUE` → 判据 2 变红（字节相同）。
"""

from __future__ import annotations

import pytest

from straditize_core.plotting import candidate_rscripts
from straditize_core.strat_plot import STRAT_PLOT_SCRIPT, render_strat_diagram

CSV = "depth,Picea,Abies,Concentration\n10,10,20,1000\n20,50,10,2000\n30,90,40,3000\n"


def _rscript() -> str | None:
    found = candidate_rscripts()
    return found[0] if found else None


RSCRIPT = _rscript()


def _has_rioja() -> bool:
    """CI 上有 R 但没有 rioja 包：只探测 Rscript 会让这两条转成运行期报错，而不是 skip。"""
    if not RSCRIPT:
        return False
    import subprocess

    try:
        out = subprocess.run(
            [RSCRIPT, "-e", 'cat(requireNamespace("rioja", quietly = TRUE))'],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return out.stdout.strip().upper() == "TRUE"


@pytest.mark.skipif(not _has_rioja(), reason="plot_render 需要 R + rioja")
def test_every_column_carries_a_plot_type_key() -> None:
    from straditize_core.session import StraditizeSession

    session = StraditizeSession()
    session._init_export()
    session.columns = [
        {
            "col_index": 0,
            "name": "Picea",
            "roi_id": "roi_1",
            "plot_type": "line",
            "x_ticks": [{"px": 0.0, "value": 0.0}, {"px": 100.0, "value": 100.0}],
        },
        {
            "col_index": 1,
            "name": "Abies",
            "roi_id": "roi_1",
            "x_ticks": [{"px": 0.0, "value": 0.0}, {"px": 100.0, "value": 100.0}],
        },
    ]
    session.column_points = {
        0: [{"row": 10, "x": 10.0}, {"row": 20, "x": 50.0}],
        1: [{"row": 10, "x": 20.0}, {"row": 20, "x": 40.0}],
    }
    session.samples = [{"row_px": r, "depth": float(r)} for r in (10, 20)]
    session.is_calibrated = True
    session.y_scale = {"slope": 1.0, "intercept": 0.0}

    result = session.plot_render()
    settings = result["settings"]

    assert settings["plot_type.Picea"] == "line"
    assert settings["plot_type.Abies"] == "area", "没设过的列按默认 area 写出去"


def test_template_wires_vectors_for_every_call() -> None:
    assert "rioja::strat.plot(" in STRAT_PLOT_SCRIPT
    assert "plot.poly = sl$poly" in STRAT_PLOT_SCRIPT
    assert (
        'symb_v[[.ptype_col]] <- identical(.ptype_val, "symbol")' in STRAT_PLOT_SCRIPT
    )


@pytest.mark.skipif(not _has_rioja(), reason="本机没有 R + rioja")
def test_plot_type_changes_the_artifact(tmp_path) -> None:
    csv_path = tmp_path / "in.csv"
    csv_path.write_text(CSV, encoding="utf-8")
    base = {"plot_segments": False}

    area = render_strat_diagram(
        csv_path=str(csv_path),
        out_path=str(tmp_path / "area.jpeg"),
        rscript=str(RSCRIPT),
        settings={**base, "plot_type.Picea": "area", "plot_type.Abies": "area"},
    )
    lines = render_strat_diagram(
        csv_path=str(csv_path),
        out_path=str(tmp_path / "line.jpeg"),
        rscript=str(RSCRIPT),
        settings={**base, "plot_type.Picea": "line", "plot_type.Abies": "symbol"},
    )

    assert area["size_bytes"] != lines["size_bytes"], (
        "改了列形态但产物字节一样：R 侧根本没吃 plot_type.<列名>"
    )


def test_group_update_preserves_explicit_column_plot_type_and_export_r_respects_plot_type_263() -> None:
    """#263: 改组级不覆盖显式列级 plot_type，且 export.r 必须随 plot_type 变化。"""
    from straditize_core.session import StraditizeSession
    from straditize_core.session_parts.xscale import resolve_column_scale

    session = StraditizeSession()
    session.load_image(sample_key="hoya")
    session.roi_create(x0=315, x1=1946, y0=511, y1=1311, composition=True)
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "x_group_id": "roi_1_grp1",
            "start": 320,
            "end": 420,
            "plot_type": "area",
            "x_ticks": [{"pixel": 322.0, "value": 0.0}, {"pixel": 419.0, "value": 100.0}],
        },
        {
            "id": "col_1",
            "col_index": 1,
            "name": "Abies",
            "roi_id": "roi_1",
            "x_group_id": "roi_1_grp1",
            "start": 430,
            "end": 530,
            "plot_type": "area",
            "x_ticks": [{"pixel": 432.0, "value": 0.0}, {"pixel": 529.0, "value": 100.0}],
        },
    ]
    session.calibrate_axes(
        y_marks=[{"px": 520.0, "value": 0.0}, {"px": 1300.0, "value": 100.0}],
        unit="cm",
    )
    session.samples_set(
        [
            {"row_px": 600, "depth": 10.0, "source": "manual"},
            {"row_px": 900, "depth": 50.0, "source": "manual"},
        ]
    )

    # 显式设 col_0 为 bar，随后改组级为 symbol：col_0 保持 bar，col_1 跟随 symbol
    session.column_update(0, {"plot_type": "bar"})
    session.roi_group_update("roi_1", "roi_1_grp1", {"plot_type": "symbol"})
    assert resolve_column_scale(session, session.columns[0], 0).plot_type == "bar"
    assert resolve_column_scale(session, session.columns[1], 1).plot_type == "symbol"

    script = session.export_r()
    assert "plot.poly = FALSE, plot.bar = TRUE, plot.line = FALSE, plot.symb = FALSE" in script
    assert "plot.poly = FALSE, plot.bar = FALSE, plot.line = FALSE, plot.symb = TRUE" in script
