# -*- coding: utf-8 -*-
"""第 2 轮 lane-F：合成图真值链跑测器（对 :8781 的后端直调 JSON-RPC）。

对 ``make_synth.py`` 产出的三张图逐条走
``core.loadImage → 标定 → 建列/写 x_ticks → core.digitize → export.csv → qa.summarize``，
把每个层带的实测值与 ``synth_truth.json`` 的手算真值逐点比对。

用法：
    pixi run python docs/findings/eval-2026-11-26/probes/drive_synth.py [--port 8781]
写出： out2/synth_results.json（逐点明细）+ stdout 汇总表
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import statistics
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")


class Rpc:
    def __init__(self, port: int) -> None:
        self.url = f"http://127.0.0.1:{port}/rpc"
        self._id = 0

    def __call__(self, method: str, **params):
        self._id += 1
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        ).encode()
        req = urllib.request.Request(
            self.url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = json.loads(resp.read().decode())
        if "error" in body:
            raise RuntimeError(f"{method} -> {body['error']}")
        return body.get("result")


def _parse_csv(text: str) -> tuple[list[str], list[dict[str, float]]]:
    rows = list(csv.reader(io.StringIO(text)))
    head = rows[0]
    out = []
    for raw in rows[1:]:
        if not raw:
            continue
        rec = {}
        for key, cell in zip(head, raw):
            try:
                rec[key] = float(cell)
            except (TypeError, ValueError):
                rec[key] = cell
        out.append(rec)
    return head, out


def _roi_payload(raw) -> tuple[list[dict], str | None]:
    if isinstance(raw, dict):
        return list(raw.get("rois") or []), raw.get("primary_roi_id")
    return list(raw or []), None


def run_image(rpc: Rpc, truth: dict) -> dict:
    img_path = truth["path"]
    rpc("core.loadImage", image_path=img_path)
    roi_list, primary_id = _roi_payload(rpc("roi.list"))
    if roi_list:
        roi_id = primary_id or roi_list[0]["id"]
        rpc(
            "roi.update",
            roi_id=roi_id,
            x0=0.0,
            y0=0.0,
            x1=float(truth["w"]),
            y1=float(truth["h"]),
        )
    else:
        created = rpc(
            "roi.create",
            x0=0.0,
            y0=0.0,
            x1=float(truth["w"]),
            y1=float(truth["h"]),
        )
        roi_id = created.get("id") or created.get("roi_id")
    roi_list, _ = _roi_payload(rpc("roi.list"))
    roi_now = [r for r in roi_list if r["id"] == roi_id][0]
    groups = roi_now.get("x_groups") or []
    group_id = groups[0]["id"] if groups else roi_now.get("default_group_id")
    rpc(
        "roi.groupUpdate",
        roi_id=roi_id,
        group_id=group_id,
        updates={"unit": "%", "plot_type": "area", "scale_type": "linear"},
    )

    rpc(
        "core.calibrateAxes",
        y_marks=truth["y_marks"],
        unit="cm",
        primary_axis="depth",
    )

    for idx, col in enumerate(truth["columns"]):
        rpc(
            "column.add",
            column={
                "name": col["name"],
                "startX": col["c_start"],
                "endX": col["c_end"],
                "roi_id": roi_id,
                "x_group_id": group_id,
            },
        )
        updates = {
            "x_ticks": [
                {"px": col["zero_px"], "value": 0.0},
                {"px": col["px1"], "value": col["val1"]},
            ],
            "reader_type": "area",
        }
        if col.get("exag_mult"):
            updates["exaggeration_mult"] = col["exag_mult"]
        rpc("column.update", col_index=idx, updates=updates)
        dig = rpc("core.digitize", col_index=idx)
        col["_digitize"] = {
            k: dig.get(k)
            for k in ("reader_type", "control_points_count", "broken_rows", "unreadable_rows")
        }

    csv_text = rpc("export.csv")
    head, rows = _parse_csv(csv_text)
    qa = rpc("qa.summarize", tolerance=2.0, roi_id=roi_id)
    readiness = rpc("export.getReadiness")

    results = []
    for idx, col in enumerate(truth["columns"]):
        key = col["name"]
        col_rows = []
        for band in col["rows"]:
            mid = band["row_mid"]
            rec = next((r for r in rows if int(r.get(head[0], -1)) >= 0 and False), None)
            # 行集是像素行 → 首列是深度值（cm），不是像素行；按深度回查
            depth = None
            rec = None
            for r in rows:
                y0 = band["row0"]
                y1 = band["row1"] - 1
                d0 = _depth_of(truth, y0)
                d1 = _depth_of(truth, y1)
                dep = r.get(head[0])
                if isinstance(dep, float) and d0 - 1e-6 <= dep <= d1 + 1e-6:
                    rec = r
                    depth = dep
                    break
            measured = rec.get(key) if rec else None
            err = None
            if isinstance(measured, float) and band["truth"]:
                err = measured - band["truth"]
            col_rows.append(
                {
                    "row0": band["row0"],
                    "row1": band["row1"],
                    "depth_cm": depth,
                    "d_px": band.get("d_px", band.get("d_in_px")),
                    "truth": band["truth"],
                    "measured": measured,
                    "abs_err": err,
                    "rel_err_pct": (
                        None
                        if err is None or not band["truth"]
                        else 100.0 * err / band["truth"]
                    ),
                    "edge": band.get("edge"),
                    "truncated": band.get("truncated"),
                }
            )
        results.append({"column": key, "rows": col_rows})

    return {
        "image": truth["image"],
        "roi_id": roi_id,
        "csv_header": head,
        "csv_rows": len(rows),
        "qa": qa,
        "readiness": readiness,
        "digitize": {c["name"]: c.get("_digitize") for c in truth["columns"]},
        "columns": results,
    }


def _depth_of(truth: dict, row: int) -> float:
    m0, m1 = truth["y_marks"][0], truth["y_marks"][1]
    slope = (m1["val"] - m0["val"]) / (m1["pixel"] - m0["pixel"])
    return m0["val"] + (row - m0["pixel"]) * slope


def summarise(res: dict) -> None:
    print(f"\n=== {res['image']}  (roi={res['roi_id']}, csv_rows={res['csv_rows']}) ===")
    for col in res["columns"]:
        print(
            f"  reader={res['digitize'][col['column']]['reader_type']}  "
            f"ctrl={res['digitize'][col['column']]['control_points_count']}"
        )
        print("   row0  dpx   truth  measured   abs_err    rel%")
        for r in col["rows"]:
            measured = "-" if r["measured"] is None else f"{r['measured']:.3f}"
            abs_err = "-" if r["abs_err"] is None else f"{r['abs_err']:+.3f}"
            rel = "-" if r["rel_err_pct"] is None else f"{r['rel_err_pct']:+.2f}"
            print(
                f"   {r['row0']:4d} {str(r['d_px']):>4} {r['truth']:7.3f} "
                f"{measured:>8} {abs_err:>8} {rel:>7}"
            )
        errs = [
            abs(r["rel_err_pct"])
            for r in col["rows"]
            if r["rel_err_pct"] is not None
        ]
        abses = [abs(r["abs_err"]) for r in col["rows"] if r["abs_err"] is not None]
        if errs:
            errs.sort()
            print(
                f"   |rel| median={statistics.median(errs):.3f}% "
                f"p95={errs[min(len(errs) - 1, int(round(0.95 * (len(errs) - 1))))]:.3f}% "
                f"max={errs[-1]:.3f}%   |abs| max={max(abses):.4f}"
            )
    print("  qa:", json.dumps(res["qa"].get("sum", res["qa"]), ensure_ascii=False))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8781)
    args = ap.parse_args()
    rpc = Rpc(args.port)
    print("health:", rpc("core.getStatus"))

    with open(os.path.join(OUT_DIR, "synth_truth.json"), encoding="utf-8") as fh:
        truths = json.load(fh)

    out = []
    for truth in truths:
        res = run_image(rpc, truth)
        out.append(res)
        summarise(res)

    with open(
        os.path.join(OUT_DIR, "synth_results.json"), "w", encoding="utf-8"
    ) as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1, default=str)
    print("\nwrote out2/synth_results.json")


if __name__ == "__main__":
    main()
