# -*- coding: utf-8 -*-
"""对照探针：同一列里只有硬边柱 vs 混入一条抗锯齿柱，看硬边柱的读数会不会变。

背景：`synth_s1.png` 的硬边柱读数反解出 x 比阶梯图（`synth_ladder.png`）多偏 0.5px，
两者的柱宽集合重叠，唯一差别是 s1 里混了三条灰度边缘柱。若"混入 AA 柱会移动硬边柱
的读数"成立，说明逐行亚像素阈值用的是**列级**亮度基准，误差随同列内容漂移。

用法：pixi run python .../probes/probe_aa_effect.py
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
ZERO = C_START + AXIS


def _build(path: str, aa_gray: int | None) -> tuple[int, list[dict]]:
    widths = [4, 12, 25, 40, 60]
    n = len(widths) + (1 if aa_gray is not None else 0)
    h = 40 * (n + 2)
    img = np.full((h, 260), 255, dtype=np.uint8)
    img[0:h, C_START : C_START + AXIS] = 0
    bands = []
    y = 40
    for d in widths:
        img[y : y + 30, ZERO : ZERO + d] = 0
        bands.append({"row0": y, "d": d, "kind": "hard"})
        y += 40
    if aa_gray is not None:
        img[y : y + 30, ZERO : ZERO + 40] = 0
        img[y : y + 30, ZERO + 40] = aa_gray
        bands.append({"row0": y, "d": 40.0, "kind": "aa"})
    Image.fromarray(img).save(path)
    return h, bands


def _run(rpc: Rpc, path: str, h: int, bands: list[dict]) -> list[dict]:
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
    rpc("column.add", column={"name": "C", "startX": C_START, "endX": 240, "roi_id": roi_id, "x_group_id": gid})
    rpc(
        "column.update",
        col_index=0,
        updates={
            "x_ticks": [{"px": float(ZERO), "value": 0.0}, {"px": 240.0, "value": 100.0}],
            "reader_type": "area",
        },
    )
    rpc("core.digitize", col_index=0)
    head, rows = _parse_csv(rpc("export.csv"))
    vpp = 100.0 / (240 - ZERO)
    slope = 100.0 / (h - 1)
    out = []
    for band in bands:
        row = band["row0"] + 5
        rec = min(rows, key=lambda r: abs(float(r[head[0]]) - row * slope))
        x = ZERO + rec["C"] / vpp
        out.append(
            {
                "kind": band["kind"],
                "d": band["d"],
                "value": rec["C"],
                "x": round(x, 3),
                "err_px": round(x - (ZERO + band["d"]), 3),
            }
        )
    return out


def main() -> None:
    rpc = Rpc(8781)
    plain = os.path.join(OUT_DIR, "probe_hardonly.png")
    mixed = os.path.join(OUT_DIR, "probe_hard_plus_aa.png")
    h1, b1 = _build(plain, None)
    h2, b2 = _build(mixed, 64)
    r1 = _run(rpc, plain, h1, b1)
    r2 = _run(rpc, mixed, h2, b2)
    print("只有硬边柱:")
    for r in r1:
        print(f"  d={r['d']:>5} value={r['value']:8.4f} x={r['x']:7.2f} err={r['err_px']:+.3f}px")
    print("硬边柱 + 一条 64 灰边缘柱（同列）:")
    for r in r2:
        print(f"  d={r['d']:>5} kind={r['kind']:>4} value={r['value']:8.4f} x={r['x']:7.2f} err={r['err_px']:+.3f}px")
    with open(os.path.join(OUT_DIR, "aa_effect.json"), "w", encoding="utf-8") as fh:
        json.dump({"hard_only": r1, "mixed": r2}, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
