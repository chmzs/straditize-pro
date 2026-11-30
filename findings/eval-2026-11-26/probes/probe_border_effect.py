# -*- coding: utf-8 -*-
"""对照探针 2：同列里存在一条"贴到列右界"的宽柱，会不会改变其它柱的读数？

`s1` 的硬边柱读数反解比阶梯图多偏 −0.5px；两者柱宽集合重叠、轴线与零点相同，
差别只在 s1 有一条 d=156 的宽柱（右缘 198，列右界 200，仅剩 2px 余量）。
本探针把"最宽柱与列右界的余量"当作唯一自变量：

    margin = 60 / 20 / 4 / 2 / 0   （0 = 墨迹顶到列右界）

其余柱完全不变。若其它柱的读数随 margin 变化，说明逐行右缘取值依赖列级连通域选择，
而不是逐行独立测量。

用法：pixi run python .../probes/probe_border_effect.py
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


def _build(path: str, margin: int) -> tuple[int, list[dict]]:
    hard = [4, 12, 25, 40]
    wide = C_END - ZERO - margin  # 最宽柱宽度
    widths = hard + [wide]
    h = 40 * (len(widths) + 2)
    img = np.full((h, 260), 255, dtype=np.uint8)
    img[0:h, C_START : C_START + AXIS] = 0
    bands = []
    y = 40
    for d in widths:
        img[y : y + 30, ZERO : ZERO + d] = 0
        bands.append({"row0": y, "d": d, "kind": "hard"})
        y += 40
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
    rpc(
        "column.add",
        column={"name": "C", "startX": C_START, "endX": C_END, "roi_id": roi_id, "x_group_id": gid},
    )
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
    out = []
    for band in bands:
        row = band["row0"] + 5
        rec = min(rows, key=lambda r: abs(float(r[head[0]]) - row * slope))
        x = ZERO + rec["C"] / vpp
        out.append(
            {
                "d": band["d"],
                "value": rec["C"],
                "x": round(x, 3),
                "err_px": round(x - (ZERO + band["d"]), 3),
            }
        )
    return out


def main() -> None:
    rpc = Rpc(8781)
    report = {}
    for margin in (60, 20, 4, 2, 0):
        path = os.path.join(OUT_DIR, f"probe_margin_{margin}.png")
        h, bands = _build(path, margin)
        rows = _run(rpc, path, h, bands)
        report[margin] = rows
        line = "  ".join(f"d={r['d']}:{r['err_px']:+.2f}px" for r in rows)
        print(f"margin={margin:>3}px  {line}")
    with open(os.path.join(OUT_DIR, "border_effect.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
