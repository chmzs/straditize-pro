# -*- coding: utf-8 -*-
"""对照探针 3：柱宽 / 柱右缘到列右界的距离，哪个决定"多偏 0.5px"？

前两个探针已固定：窄柱恒定 −0.50px；宽柱 −1.00px；顶到列右界 −2.00px。
本探针固定列窗（40..200，跨度 158px），只改柱宽，看误差在哪一档翻转。

用法：pixi run python .../probes/probe_width_scan.py
"""

from __future__ import annotations

import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402

AXIS = 2
C_START = 40
C_END = 200
ZERO = C_START + AXIS


def main() -> None:
    widths = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120, 130, 140, 150, 157]
    h = 30 * (len(widths) + 2)
    img = np.full((h, 260), 255, dtype=np.uint8)
    img[0:h, C_START : C_START + AXIS] = 0
    bands = []
    y = 30
    for d in widths:
        img[y : y + 24, ZERO : ZERO + d] = 0
        bands.append({"row0": y, "d": d})
        y += 30
    path = os.path.join(OUT_DIR, "probe_widthscan.png")
    Image.fromarray(img).save(path)

    rpc = Rpc(8781)
    rpc("core.loadImage", image_path=path)
    roi = rpc("roi.list")
    roi_id = roi["primary_roi_id"]
    rpc("roi.update", roi_id=roi_id, x0=0.0, y0=0.0, x1=260.0, y1=float(h))
    gid = [r for r in roi["rois"] if r["id"] == roi_id][0]["x_groups"][0]["id"]
    rpc("roi.groupUpdate", roi_id=roi_id, group_id=gid, updates={"unit": "%", "plot_type": "area"})
    rpc(
        "core.calibrateAxes",
        y_marks=[{"pixel": 0.0, "val": 0.0}, {"pixel": float(h - 1), "val": 100.0}],
        unit="cm",
        primary_axis="depth",
    )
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
    head, rows = _parse_csv(rpc("export.csv"))
    vpp = 50.0 / (C_END - ZERO)
    slope = 100.0 / (h - 1)
    print("  d  dist_to_c_end   value      x     err_px")
    table = []
    for band in bands:
        row = band["row0"] + 5
        rec = min(rows, key=lambda r: abs(float(r[head[0]]) - row * slope))
        x = ZERO + rec["C"] / vpp
        err = x - (ZERO + band["d"])
        table.append({"d": band["d"], "dist": C_END - (ZERO + band["d"]), "x": round(x, 3), "err_px": round(err, 3)})
        print(
            f"{band['d']:4d} {C_END - (ZERO + band['d']):>10d} {rec['C']:9.4f} {x:8.3f} {err:+8.3f}"
        )
    with open(os.path.join(OUT_DIR, "width_scan.json"), "w", encoding="utf-8") as fh:
        json.dump({"vpp": vpp, "table": table}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
