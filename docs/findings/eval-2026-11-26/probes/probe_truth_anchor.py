# -*- coding: utf-8 -*-
"""链路 1 的真值锚：归档 `data.csv`（用户保存的读数）对比
导出 CSV / XLSX / QA 三路，逐格给差值。

真值口径：工程包内的 `data.csv` 是"这份工程自己的数据"（保存时刻写下的读数）。
导出/QA 是"载入后重新算出来的读数"——两者必须一致，否则就是重建口径问题。

用法：pixi run python .../probes/probe_truth_anchor.py --tag zhou
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "out2")
sys.path.insert(0, HERE)
from drive_synth import Rpc, _parse_csv  # noqa: E402


def _read_csv(path: str) -> tuple[list[str], list[dict]]:
    with open(path, encoding="utf-8") as fh:
        return _parse_csv(fh.read())


def _sums(head: list[str], rows: list[dict], cols: list[str]) -> list[float]:
    out = []
    for rec in rows:
        out.append(sum(rec[c] for c in cols if isinstance(rec.get(c), float)))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="zhou")
    ap.add_argument("--archive", default=os.path.join(OUT_DIR, "zhou_tar", "data.csv"))
    ap.add_argument("--port", type=int, default=8781)
    args = ap.parse_args()
    rpc = Rpc(args.port)

    a_head, a_rows = _read_csv(args.archive)
    e_text = rpc("export.csv")
    e_head, e_rows = _parse_csv(e_text)
    with open(os.path.join(OUT_DIR, f"{args.tag}_export_live.csv"), "w", encoding="utf-8", newline="") as fh:
        fh.write(e_text)

    pct = [c for c in a_head[1:] if c not in ("A/C", "Concentration") and c in e_head]
    n = min(len(a_rows), len(e_rows))
    print(f"archive rows={len(a_rows)} export rows={len(e_rows)} pct_cols={len(pct)}")

    # 逐格差
    per_col = {}
    for c in a_head[1:]:
        if c not in e_head:
            continue
        diffs = []
        for i in range(n):
            a = a_rows[i].get(c)
            b = e_rows[i].get(c)
            if isinstance(a, float) and isinstance(b, float):
                diffs.append(abs(a - b))
        if diffs:
            per_col[c] = {
                "n": len(diffs),
                "max_abs": max(diffs),
                "p50_abs": statistics.median(diffs),
                "n_diff_gt_0.01": sum(1 for d in diffs if d > 0.01),
            }
    worst = sorted(per_col.items(), key=lambda kv: -kv[1]["max_abs"])[:8]
    print("\n列                n   max|Δ|   p50|Δ|  >0.01 的格数")
    for name, stat in worst:
        print(
            f"{name:14} {stat['n']:5d} {stat['max_abs']:8.3f} {stat['p50_abs']:8.4f} {stat['n_diff_gt_0.01']:6d}"
        )

    a_sums = _sums(a_head, a_rows, pct)
    e_sums = _sums(e_head, e_rows, pct)
    qa = rpc("qa.summarize", tolerance=2.0)
    qa_all = rpc("qa.summarize", tolerance=-1000.0)
    q_sums = [item["sum"] for item in (qa_all.get("violations_over") or [])]

    def stat(vs: list[float]) -> dict:
        vs2 = sorted(vs)
        return {
            "n": len(vs2),
            "max": round(max(vs2), 3) if vs2 else None,
            "p50": round(statistics.median(vs2), 3) if vs2 else None,
            "over102": sum(1 for v in vs2 if v > 102),
            "zero": sum(1 for v in vs2 if abs(v) < 1e-9),
        }

    print("\n总和（17 个百分比列）   n     max      p50    >102    全零")
    for label, vs in (("归档 data.csv", a_sums), ("导出 CSV", e_sums), ("QA(qa.summarize)", q_sums)):
        s = stat(vs)
        print(f"{label:16} {s['n']:5d} {s['max']:8.3f} {s['p50']:8.3f} {s['over102']:6d} {s['zero']:6d}")

    # 同层位对齐：归档 vs 导出 逐行和差
    row_delta = [b - a for a, b in zip(a_sums, e_sums)]
    print(
        f"\n逐行和差（导出−归档）: median={statistics.median(row_delta):+.3f} "
        f"min={min(row_delta):+.3f} max={max(row_delta):+.3f} "
        f"|Δ|>1 的行数={sum(1 for d in row_delta if abs(d) > 1)}/{len(row_delta)}"
    )

    report = {
        "per_column": per_col,
        "sums": {
            "archive": stat(a_sums),
            "export": stat(e_sums),
            "qa": stat(q_sums),
        },
        "row_delta": {
            "median": statistics.median(row_delta),
            "min": min(row_delta),
            "max": max(row_delta),
            "n_gt1": sum(1 for d in row_delta if abs(d) > 1),
            "n": len(row_delta),
        },
        "qa": {
            "n_horizons": qa.get("n_horizons"),
            "n_empty": qa.get("n_horizons_empty"),
            "sum": qa.get("sum"),
            "n_viol": len(qa.get("violations_over") or []),
        },
    }
    with open(os.path.join(OUT_DIR, f"{args.tag}_truth_anchor.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
