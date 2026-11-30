# -*- coding: utf-8 -*-
"""刻梯探针：同一列里画 d = 1..N 的等宽阶梯，量"读数 → 反解像素 x"的量化误差。

用途：把「亚像素边缘到底落在哪」这件事从单点观测变成 1..N 的完整阶梯，
直接给出量化误差的分布与奇偶结构，不靠推测。

用法：pixi run python .../probes/probe_ladder.py [--n 40] [--port 8781]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402

AXIS = 2


def build(n: int) -> tuple[str, list[dict]]:
    w, h = 260, 40 * (n + 2)
    img = np.full((h, w), 255, dtype=np.uint8)
    c_start, c_end = 40, 240
    img[0:h, c_start : c_start + AXIS] = 0  # 轴线
    zero = c_start + AXIS
    bands = []
    y = 40
    for d in range(1, n + 1):
        img[y : y + 30, zero : zero + d] = 0
        bands.append({"row0": y, "row1": y + 30, "d": d})
        y += 40
    path = os.path.join(OUT_DIR, "synth_ladder.png")
    Image.fromarray(img).save(path)
    return path, bands


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--port", type=int, default=8781)
    args = ap.parse_args()
    path, bands = build(args.n)
    h = 40 * (args.n + 2)
    rpc = Rpc(args.port)
    rpc("core.loadImage", image_path=path)
    roi_list = rpc("roi.list")
    roi_id = roi_list["primary_roi_id"]
    rpc("roi.update", roi_id=roi_id, x0=0.0, y0=0.0, x1=260.0, y1=float(h))
    roi_now = [r for r in roi_list["rois"] if r["id"] == roi_id][0]
    gid = roi_now["x_groups"][0]["id"]
    rpc(
        "roi.groupUpdate",
        roi_id=roi_id,
        group_id=gid,
        updates={"unit": "%", "plot_type": "area"},
    )
    # Y 标定：第 0 行 = 0 cm，最后一行 = 100 cm（只为拿到行号）
    rpc(
        "core.calibrateAxes",
        y_marks=[{"pixel": 0.0, "val": 0.0}, {"pixel": float(h - 1), "val": 100.0}],
        unit="cm",
        primary_axis="depth",
    )
    rpc(
        "column.add",
        column={"name": "LAD", "startX": 40, "endX": 240, "roi_id": roi_id, "x_group_id": gid},
    )
    rpc(
        "column.update",
        col_index=0,
        updates={
            "x_ticks": [{"px": 42.0, "value": 0.0}, {"px": 240.0, "value": 100.0}],
            "reader_type": "area",
        },
    )
    rpc("core.digitize", col_index=0)
    head, rows = _parse_csv(rpc("export.csv"))
    vpp = 100.0 / (240 - 42)
    slope = 100.0 / (h - 1)
    print(f"ladder: vpp={vpp:.6f} %/px   读数值→反解 x = 42 + value/vpp")
    print("  d   value    x_implied   err_px(含亚像素)")
    table = []
    for band in bands:
        row = band["row0"] + 5
        depth = row * slope
        rec = min(rows, key=lambda r: abs(float(r[head[0]]) - depth))
        val = rec["LAD"]
        x = 42.0 + val / vpp
        table.append({"d": band["d"], "value": val, "x": x, "err_px": x - (42 + band["d"])})
        print(f"{band['d']:4d} {val:8.4f} {x:10.3f} {table[-1]['err_px']:+8.3f}")
    errs = [t["err_px"] for t in table]
    print(
        f"\nerr_px: median={statistics.median(errs):+.3f} "
        f"min={min(errs):+.3f} max={max(errs):+.3f} "
        f"distinct={sorted({round(e, 3) for e in errs})}"
    )
    with open(os.path.join(OUT_DIR, "ladder_results.json"), "w", encoding="utf-8") as fh:
        json.dump({"vpp": vpp, "table": table}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
