# -*- coding: utf-8 -*-
"""链路 4 探针：QA 判据本身对不对。

造一张 3 列 × 5 层位的图，层位百分比总和分别为 **100 / 101 / 103 / 0 / 100**，
然后回答三个问题：

1. `qa.summarize` 在这三档上的判定是否落在容差 2 的正确一侧（只有 103 该超标）？
2. QA 报的 sum 与**同一层位在导出 CSV 里的行和**是否同值（同源）？
3. QA 算的是"选中层位"还是"全部层位"（改 samples 后 horizon 数是否跟着变）？

用法：pixi run python .../probes/probe_qa_gate.py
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
COLS = [
    {"name": "QA_A", "c_start": 40, "c_end": 150, "px1": 142},
    {"name": "QA_B", "c_start": 160, "c_end": 270, "px1": 262},
    {"name": "QA_C", "c_start": 280, "c_end": 390, "px1": 382},
]
# 每层位的三列像素宽（d px），vpp = 0.5 %/px
BANDS = [
    ("sum100", [60, 60, 80]),
    ("sum101", [60, 60, 82]),
    ("sum103", [60, 60, 86]),
    ("empty", [0, 0, 0]),
    ("sum100b", [100, 100, 0]),
]


def build(path: str) -> tuple[int, list[dict]]:
    pitch = 40
    h = pitch * (len(BANDS) + 2)
    img = np.full((h, 420), 255, dtype=np.uint8)
    for col in COLS:
        img[0:h, col["c_start"] : col["c_start"] + AXIS] = 0
    rows = []
    y = pitch
    for label, widths in BANDS:
        for col, d in zip(COLS, widths):
            if d > 0:
                img[y : y + 24, col["c_start"] + AXIS : col["c_start"] + AXIS + d] = 0
        rows.append({"label": label, "row0": y, "widths": widths})
        y += pitch
    Image.fromarray(img).save(path)
    return h, rows


def main() -> None:
    path = os.path.join(OUT_DIR, "probe_qa_gate.png")
    h, bands = build(path)
    rpc = Rpc(8781)
    rpc("core.loadImage", image_path=path)
    roi = rpc("roi.list")
    roi_id = roi["primary_roi_id"]
    rpc("roi.update", roi_id=roi_id, x0=0.0, y0=0.0, x1=420.0, y1=float(h))
    gid = [r for r in roi["rois"] if r["id"] == roi_id][0]["x_groups"][0]["id"]
    rpc(
        "roi.groupUpdate",
        roi_id=roi_id,
        group_id=gid,
        updates={"unit": "%", "plot_type": "area", "scale_type": "linear"},
    )
    rpc(
        "core.calibrateAxes",
        y_marks=[{"pixel": 0.0, "val": 0.0}, {"pixel": float(h - 1), "val": 100.0}],
        unit="cm",
        primary_axis="depth",
    )
    for idx, col in enumerate(COLS):
        rpc(
            "column.add",
            column={
                "name": col["name"],
                "startX": col["c_start"],
                "endX": col["c_end"],
                "roi_id": roi_id,
                "x_group_id": gid,
            },
        )
        rpc(
            "column.update",
            col_index=idx,
            updates={
                "x_ticks": [
                    {"px": float(col["c_start"] + AXIS), "value": 0.0},
                    {"px": float(col["px1"]), "value": 50.0},
                ],
                "reader_type": "area",
            },
        )
        rpc("core.digitize", col_index=idx)

    # 层位：每个层带取中间行
    samples = [{"row_px": b["row0"] + 12} for b in bands]
    rpc("samples.set", samples=samples)

    out = {"nominal": {}, "qa": {}, "csv": {}, "csv_header": None}
    head, rows = _parse_csv(rpc("export.csv"))
    out["csv_header"] = head
    slope = 100.0 / (h - 1)
    for band in bands:
        row_px = band["row0"] + 12
        rec = min(rows, key=lambda r: abs(float(r[head[0]]) - row_px * slope))
        total = sum(rec[c["name"]] for c in COLS)
        nominal = sum(d * 0.5 for d in band["widths"])
        out["nominal"][band["label"]] = nominal
        out["csv"][band["label"]] = {
            "per_column": {c["name"]: rec[c["name"]] for c in COLS},
            "sum": round(total, 4),
        }
    for tol in (0.0, 1.0, 2.0, 3.0):
        qa = rpc("qa.summarize", tolerance=tol, roi_id=roi_id)
        out["qa"][f"tol{tol:g}"] = {
            "n_horizons": qa.get("n_horizons"),
            "n_horizons_empty": qa.get("n_horizons_empty"),
            "sum": qa.get("sum"),
            "violations_over": qa.get("violations_over"),
            "violations": qa.get("violations"),
        }

    print(f"image={path}  h={h}")
    print("层位     名义和   CSV行和   QA口径?")
    for band in bands:
        label = band["label"]
        print(
            f"{label:>8} {out['nominal'][label]:7.2f} {out['csv'][label]['sum']:9.4f}"
        )
    for key, val in out["qa"].items():
        print(
            f"{key:>7}: n={val['n_horizons']} empty={val['n_horizons_empty']} "
            f"max={val['sum']['max']} p50={val['sum']['p50']} over={val['violations_over']}"
        )

    # samples 选子集 → QA 是否跟着变（判"选中层位还是全部层位"）
    rpc("samples.set", samples=[samples[2]])
    qa_one = rpc("qa.summarize", tolerance=2.0, roi_id=roi_id)
    out["qa_one_sample"] = {
        "n_horizons": qa_one.get("n_horizons"),
        "sum": qa_one.get("sum"),
        "violations_over": qa_one.get("violations_over"),
    }
    print("只留 1 个层位 →", json.dumps(out["qa_one_sample"], ensure_ascii=False))

    with open(os.path.join(OUT_DIR, "qa_gate.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
