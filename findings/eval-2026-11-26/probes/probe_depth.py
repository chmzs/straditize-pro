# -*- coding: utf-8 -*-
"""链路 5 探针：深度轴 px→值的线性换算是怎么回事，中间行插值差多少。

三个用例：
 A 合成图（`synth_s1.png`）整型标定点 — 逐行比 `depth_expected = v0 + (row-p0)*(v1-v0)/(p1-p0)`；
 B 同一张图标定点带 0.5px（40.5 / 357.5）— 检验小数像素是采信还是被取整；
 C 基线工程（Zhou tar）— 用 samples 的 row_px 间距当"行距"，把深度误差折算成行距百分比。

判据（本轮口径）：中间任意行的插值误差 ≤ 0.5 行距。

用法：pixi run python .../probes/probe_depth.py [--tar <path>] [--port 8781]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402

AXIS = 2
C_START = 40
C_END = 200
ZERO = 42


def _build_s1(path: str, marks: list[dict]) -> int:
    import numpy as np
    from PIL import Image

    widths = [10, 30, 60, 100, 140, 156]
    pitch = 40
    h = pitch * (len(widths) + 2)
    img = np.full((h, 260), 255, dtype=np.uint8)
    img[0:h, C_START : C_START + AXIS] = 0
    y = pitch
    for d in widths:
        img[y : y + 24, ZERO : ZERO + d] = 0
        y += pitch
    Image.fromarray(img).save(path)
    return h


def _setup(rpc: Rpc, path: str, h: int, marks: list[dict]) -> str:
    rpc("core.loadImage", image_path=path)
    roi = rpc("roi.list")
    roi_id = roi["primary_roi_id"]
    rpc("roi.update", roi_id=roi_id, x0=0.0, y0=0.0, x1=260.0, y1=float(h))
    gid = [r for r in roi["rois"] if r["id"] == roi_id][0]["x_groups"][0]["id"]
    rpc("roi.groupUpdate", roi_id=roi_id, group_id=gid, updates={"unit": "%", "plot_type": "area"})
    rpc("core.calibrateAxes", y_marks=marks, unit="cm", primary_axis="depth")
    rpc("column.add", column={"name": "C", "startX": C_START, "endX": C_END, "roi_id": roi_id, "x_group_id": gid})
    rpc(
        "column.update",
        col_index=0,
        updates={
            "x_ticks": [{"px": float(ZERO), "value": 0.0}, {"px": float(C_END), "value": 50.0}],
            "reader_type": "area",
        },
    )
    rpc("core.digitize", col_index=0)
    return roi_id


def _fit(rows: list[dict], head: list[str]) -> dict:
    ys = []
    xs = []
    for i, rec in enumerate(rows):
        d = rec.get(head[0])
        if isinstance(d, float):
            xs.append(i)
            ys.append(d)
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = my - slope * mx
    resid = [y - (slope * x + intercept) for x, y in zip(xs, ys)]
    return {
        "n": n,
        "slope_per_row": slope,
        "intercept": intercept,
        "resid_max": max(abs(r) for r in resid),
        "resid_p50": statistics.median(abs(r) for r in resid),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tar", default=r"F:\Downloads\Zhou2024QSR_GahaiLake_stradpro_project_20261125_2331.tar")
    ap.add_argument("--port", type=int, default=8781)
    args = ap.parse_args()
    rpc = Rpc(args.port)
    report: dict = {}

    for label, marks in (
        ("int_marks", [{"pixel": 40.0, "val": 0.0}, {"pixel": 357.0, "val": 100.0}]),
        ("half_px_marks", [{"pixel": 40.5, "val": 0.0}, {"pixel": 357.5, "val": 100.0}]),
    ):
        path = os.path.join(OUT_DIR, f"probe_depth_{label}.png")
        h = _build_s1(path, marks)
        _setup(rpc, path, h, marks)
        head, rows = _parse_csv(rpc("export.csv"))
        fit = _fit(rows, head)
        # 逐行与"手算线性"比
        p0, v0 = marks[0]["pixel"], marks[0]["val"]
        p1, v1 = marks[1]["pixel"], marks[1]["val"]
        worst = 0.0
        worst_row = None
        for i, rec in enumerate(rows):
            d = rec.get(head[0])
            if not isinstance(d, float):
                continue
            expect = v0 + (i - p0) * (v1 - v0) / (p1 - p0)
            if abs(d - expect) > worst:
                worst = abs(d - expect)
                worst_row = i
        row_pitch = 1.0
        report[label] = {
            "fit": fit,
            "max_abs_err_cm": round(worst, 6),
            "worst_row": worst_row,
            "max_err_rows": round(worst / abs(fit["slope_per_row"]) if fit["slope_per_row"] else 0, 4),
            "slope_expected": (v1 - v0) / (p1 - p0),
        }
        print(
            f"[{label}] 期望斜率={report[label]['slope_expected']:.6f} cm/row  "
            f"实测拟合={fit['slope_per_row']:.6f} 截距={fit['intercept']:.6f}  "
            f"最大偏差={worst:.6f} cm = {report[label]['max_err_rows']:.4f} 行 (@row {worst_row})"
        )

    # C: 基线工程
    rpc("project.load", project_data=args.tar)
    head, rows = _parse_csv(rpc("export.csv"))
    samples = rpc("samples.list")
    sl = samples if isinstance(samples, list) else samples.get("samples", [])
    rows_px = sorted(int(round(float(s.get("row_px", 0)))) for s in sl)
    steps = [b - a for a, b in zip(rows_px, rows_px[1:]) if b > a]
    med_step = statistics.median(steps) if steps else 0
    fit = _fit(rows, head)
    worst = 0.0
    worst_row = None
    calib = rpc("straditize.getDiagramData").get("calibration") or {}
    for rec in rows:
        d = rec.get(head[0])
        if not isinstance(d, float):
            continue
        # 用工程自报的标定端点当参照
        p0, v0 = float(calib["top_px"]), float(calib["top_cm"])
        p1, v1 = float(calib["bottom_px"]), float(calib["bottom_cm"])
        row = (d - v0) * (p1 - p0) / (v1 - v0) + p0
        err_rows = abs(row - round(row))
        if err_rows > worst:
            worst = err_rows
            worst_row = round(row)
    report["baseline"] = {
        "n_rows": len(rows),
        "samples": len(rows_px),
        "median_row_step_px": med_step,
        "fit": fit,
        "max_err_rows_vs_app_calib": round(worst, 4),
        "worst_row": worst_row,
        "calib": calib,
        "depth_first_last": [rows[0].get(head[0]), rows[-1].get(head[0])],
    }
    print(
        f"[baseline] rows={len(rows)} samples={len(rows_px)} 行距中位={med_step}px  "
        f"拟合斜率={fit['slope_per_row']:.6f} cm/row 残差max={fit['resid_max']:.6f}"
    )
    print(
        f"[baseline] 用工程自报标定反算行号，最大非整行偏差={worst:.4f} 行 "
        f"(= {worst / med_step * 100:.2f}% 行距, @row {worst_row})"
    )
    with open(os.path.join(OUT_DIR, "depth_axis.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    main()
