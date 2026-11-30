# -*- coding: utf-8 -*-
"""链路 1 / 2 的取数侧：基线工程的 CSV / XLSX / QA / LiPD / R 脚本 五路对照。

只做"后端能自证的"部分：侧栏与步骤 7 列表的屏幕读数由 `read_ui.py` 另行取证，
本脚本把 ③CSV ④XLSX ⑤QA 以及倍率链的 LiPD/R 脚本全部落盘到 out2/。

用法：pixi run python .../probes/probe_baseline.py [--tar <path>] [--tag zhou]
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402

DEFAULT_TAR = r"F:\Downloads\Zhou2024QSR_GahaiLake_stradpro_project_20261125_2331.tar"
HAN_TAR = r"F:\Downloads\Han2026GPC_Ngamring_Co_stradpro_project_20261125_2321.tar"


def _pct_cols(columns: list[dict]) -> list[str]:
    out = []
    for col in columns:
        unit = str(col.get("unit") or "%")
        if "%" in unit:
            out.append(col["name"])
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tar", default=DEFAULT_TAR)
    ap.add_argument("--tag", default="zhou")
    ap.add_argument("--port", type=int, default=8781)
    args = ap.parse_args()
    rpc = Rpc(args.port)
    summary: dict = {"tar": args.tar, "tag": args.tag}

    rpc("project.load", project_data=args.tar)
    diagram = rpc("straditize.getDiagramData")
    calib = diagram.get("calibration") or {}
    columns = diagram.get("columns") or []
    rois = diagram.get("rois") or []
    samples = rpc("samples.list")
    sl = samples if isinstance(samples, list) else samples.get("samples", [])
    row_px = sorted(int(round(float(s.get("row_px", 0)))) for s in sl)
    steps = [b - a for a, b in zip(row_px, row_px[1:]) if b > a]
    summary["calibration"] = calib
    summary["columns"] = [
        {
            "name": c["name"],
            "unit": c.get("unit"),
            "x_ticks": c.get("x_ticks"),
            "scale_provenance": c.get("scale_provenance"),
            "exaggeration_mult": c.get("exaggeration_mult"),
            "x_group_id": c.get("x_group_id"),
            "plot_type": c.get("plot_type"),
            "startX": c.get("startX"),
            "endX": c.get("endX"),
            "n_control_points": len(c.get("controlPoints") or []),
            "scaleCalib": c.get("scaleCalib"),
        }
        for c in columns
    ]
    summary["rois"] = [
        {
            "id": r.get("id"),
            "columns_stale": r.get("columns_stale"),
            "composition": r.get("composition"),
            "x_groups": r.get("x_groups"),
        }
        for r in rois
    ]
    summary["samples"] = {
        "n": len(sl),
        "row_px_min": row_px[0] if row_px else None,
        "row_px_max": row_px[-1] if row_px else None,
        "row_step_median": statistics.median(steps) if steps else None,
        "row_step_min": min(steps) if steps else None,
        "row_step_max": max(steps) if steps else None,
        "depth_first": sl[0].get("depth") if sl else None,
        "depth_last": sl[-1].get("depth") if sl else None,
        "depths_all_set": all(s.get("depth") is not None for s in sl),
        "first5": sl[:5],
    }

    # ---- ③ CSV ----
    csv_text = rpc("export.csv")
    head, rows = _parse_csv(csv_text)
    with open(os.path.join(OUT_DIR, f"{args.tag}_export.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write(csv_text)
    pct = [c for c in _pct_cols(columns) if c in head]
    sums = []
    for rec in rows:
        vals = [rec.get(c) for c in pct if isinstance(rec.get(c), (int, float))]
        sums.append(round(sum(vals), 6))
    sums_sorted = sorted(sums)
    summary["csv"] = {
        "n_rows": len(rows),
        "n_pct_cols": len(pct),
        "pct_cols": pct,
        "sum_max": max(sums) if sums else None,
        "sum_p50": statistics.median(sums) if sums else None,
        "n_over_102": sum(1 for s in sums if s > 102.0),
        "n_zero": sum(1 for s in sums if abs(s) < 1e-9),
        "per_column_max": {
            c: max((rec.get(c) for rec in rows if isinstance(rec.get(c), (int, float))), default=None)
            for c in head[1:]
        },
    }

    # ---- ④ XLSX ----
    xlsx_path = os.path.join(OUT_DIR, f"{args.tag}_export.xlsx")
    xres = rpc("export.exportXlsx", output_path=xlsx_path)
    summary["xlsx"] = {"result": {k: v for k, v in (xres or {}).items() if k != "xlsx_base64"}}
    diff = None
    try:
        from openpyxl import load_workbook

        wb = load_workbook(xlsx_path, data_only=True)
        sheet = None
        for nm in wb.sheetnames:
            if nm.lower() in ("data", "measurements", "measurement"):
                sheet = wb[nm]
                break
        if sheet is None:
            sheet = wb[wb.sheetnames[0]]
        grid = list(sheet.values)
        xhead = [str(v) for v in grid[0]]
        xrows = grid[1:]
        pairs = 0
        maxdiff = 0.0
        where = None
        for ri, xrow in enumerate(xrows):
            if ri >= len(rows):
                break
            rec = dict(zip(xhead, xrow))
            for c in head[1:]:
                a = rows[ri].get(c)
                b = rec.get(c)
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    pairs += 1
                    d = abs(float(a) - float(b))
                    if d > maxdiff:
                        maxdiff = d
                        where = (ri, c, a, b)
        diff = {
            "sheet": sheet.title,
            "sheets": wb.sheetnames,
            "header": xhead[:6],
            "n_compared": pairs,
            "max_abs_diff": maxdiff,
            "where": where,
        }
    except Exception as exc:  # noqa: BLE001
        diff = {"error": f"{type(exc).__name__}: {exc}"}
    summary["xlsx"]["vs_csv"] = diff

    # ---- ⑤ QA ----
    qa = rpc("qa.summarize", tolerance=2.0)
    summary["qa"] = {
        "n_horizons": qa.get("n_horizons"),
        "n_horizons_empty": qa.get("n_horizons_empty"),
        "sum": qa.get("sum"),
        "violations_over": qa.get("violations_over"),
        "empty_horizons_sample": (qa.get("empty_horizons") or [])[:5],
        "n_violations": len(qa.get("violations_over") or []),
    }

    # QA 逐层位 vs CSV 逐行：按行序对齐
    qa_rows = []
    for item in (qa.get("violations_over") or []):
        qa_rows.append({"depth": item.get("depth"), "sum": item.get("sum")})
    summary["qa_vs_csv"] = {
        "qa_n": qa.get("n_horizons"),
        "csv_n": len(rows),
        "qa_sum_max": (qa.get("sum") or {}).get("max"),
        "csv_sum_max": summary["csv"]["sum_max"],
        "qa_p50": (qa.get("sum") or {}).get("p50"),
        "csv_p50": summary["csv"]["sum_p50"],
        "qa_viol": len(qa.get("violations_over") or []),
        "csv_over_102": summary["csv"]["n_over_102"],
    }

    # ---- 倍率链：LiPD 与 R 脚本 ----
    lipd_path = os.path.join(OUT_DIR, f"{args.tag}_export.lipd.json")
    try:
        lres = rpc("export.exportLipd", output_path=lipd_path)
        summary["lipd"] = {"result": {k: v for k, v in (lres or {}).items() if not isinstance(v, (bytes, str)) or len(str(v)) < 200}}
        with open(lipd_path, encoding="utf-8") as fh:
            lipd = json.load(fh)
        vals: dict[str, list[float]] = {}
        for ds in (lipd.get("dataSet") or []):
            for tbl in (ds.get("measurementTable") or []):
                cols = tbl.get("columns") or {}
                for name, spec in cols.items():
                    if name in ("age", "depth", "year"):
                        continue
                    vv = spec.get("values") if isinstance(spec, dict) else None
                    if vv:
                        nums = [v for v in vv if isinstance(v, (int, float))]
                        if nums:
                            vals[name] = [max(nums), len(nums)]
        summary["lipd"]["column_max"] = vals
    except Exception as exc:  # noqa: BLE001
        summary["lipd"] = {"error": f"{type(exc).__name__}: {exc}"}

    r_path = os.path.join(OUT_DIR, f"{args.tag}_export.R")
    try:
        rres = rpc("export.r", output_path=r_path)
        summary["r"] = {"result": rres if isinstance(rres, dict) else {"written": True}}
        with open(r_path, encoding="utf-8") as fh:
            txt = fh.read()
        summary["r"]["n_lines"] = txt.count("\n") + 1
        summary["r"]["mentions_exag"] = txt.lower().count("exag")
        summary["r"]["head"] = txt[:400]
    except Exception as exc:  # noqa: BLE001
        summary["r"] = {"error": f"{type(exc).__name__}: {exc}"}

    with open(os.path.join(OUT_DIR, f"{args.tag}_baseline.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, default=str)

    print(json.dumps(
        {
            "tag": args.tag,
            "rows": summary["csv"]["n_rows"],
            "pct_cols": summary["csv"]["n_pct_cols"],
            "csv_sum_max": summary["csv"]["sum_max"],
            "csv_sum_p50": summary["csv"]["sum_p50"],
            "csv_over_102": summary["csv"]["n_over_102"],
            "qa": summary["qa_vs_csv"],
            "xlsx_vs_csv": (diff or {}).get("max_abs_diff") if isinstance(diff, dict) else diff,
            "lipd": (summary.get("lipd") or {}).get("column_max"),
            "r_exag_mentions": (summary.get("r") or {}).get("mentions_exag"),
            "columns_stale": [r.get("columns_stale") for r in summary["rois"]],
            "samples": summary["samples"]["n"],
            "row_step_median": summary["samples"]["row_step_median"],
        },
        ensure_ascii=False,
        indent=1,
    ))


if __name__ == "__main__":
    main()
