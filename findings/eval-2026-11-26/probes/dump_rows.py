# -*- coding: utf-8 -*-
"""单图细查：逐行 dump 一列的读数，用来定位"同一条柱体内为什么逐行不一致"。

用法：pixi run python .../probes/dump_rows.py synth_s1.png S1_col 40 110
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402


def main() -> None:
    image = sys.argv[1]
    col = sys.argv[2]
    r0 = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    r1 = int(sys.argv[4]) if len(sys.argv) > 4 else 60
    with open(os.path.join(OUT_DIR, "synth_truth.json"), encoding="utf-8") as fh:
        truths = {t["image"]: t for t in json.load(fh)}
    truth = truths[image]
    rpc = Rpc(8781)
    rpc("core.loadImage", image_path=truth["path"])
    roi_list = rpc("roi.list")
    roi_id = roi_list["primary_roi_id"]
    rpc("roi.update", roi_id=roi_id, x0=0.0, y0=0.0, x1=float(truth["w"]), y1=float(truth["h"]))
    roi_now = [r for r in roi_list["rois"] if r["id"] == roi_id][0]
    gid = roi_now["x_groups"][0]["id"]
    rpc("roi.groupUpdate", roi_id=roi_id, group_id=gid, updates={"unit": "%", "plot_type": "area"})
    rpc("core.calibrateAxes", y_marks=truth["y_marks"], unit="cm", primary_axis="depth")
    target = next(c for c in truth["columns"] if c["name"] == col)
    idx = truth["columns"].index(target)
    for j, colspec in enumerate(truth["columns"]):
        rpc(
            "column.add",
            column={
                "name": colspec["name"],
                "startX": colspec["c_start"],
                "endX": colspec["c_end"],
                "roi_id": roi_id,
                "x_group_id": gid,
            },
        )
        ups = {
            "x_ticks": [
                {"px": colspec["zero_px"], "value": 0.0},
                {"px": colspec["px1"], "value": colspec["val1"]},
            ],
            "reader_type": "area",
        }
        if colspec.get("exag_mult"):
            ups["exaggeration_mult"] = colspec["exag_mult"]
        rpc("column.update", col_index=j, updates=ups)
        rpc("core.digitize", col_index=j)
    csv_text = rpc("export.csv")
    head, rows = _parse_csv(csv_text)
    vpp = target["vpp"]
    mult = target.get("exag_mult") or 1.0
    print(f"{image} / {col}  vpp={vpp:.6f}  mult={mult}  zero={target['zero_px']}")
    print(" depth   value    implied_x  (x-zero)*mult")
    ymat = truth["y_marks"]
    slope = (ymat[1]["val"] - ymat[0]["val"]) / (ymat[1]["pixel"] - ymat[0]["pixel"])
    # 深度 → 像素行 反解
    for rec in rows:
        depth = rec.get(head[0])
        if not isinstance(depth, float):
            continue
        row = round((depth - ymat[0]["val"]) / slope + ymat[0]["pixel"])
        if not (r0 <= row <= r1):
            continue
        val = rec.get(col)
        if not isinstance(val, float):
            continue
        implied_x = target["zero_px"] + val / vpp * mult
        print(f"{row:5d} {val:8.4f} {implied_x:10.3f} {val/vpp*mult:10.3f}")


if __name__ == "__main__":
    main()
