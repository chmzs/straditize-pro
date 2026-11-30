"""R5-B：验证 `column.setControlPoints` 的「±25 行窗口」是否真的局部生效。

设计意图（`digitize.py:1455` docstring）：整列同步锚点，但**只重写改动锚点的邻域**
（`_ANCHOR_PATCH_WINDOW_ROWS = 25`），窗口外逐值保留原墨迹曲线 —— 目的是避免
"按 436 个锚点分段线性插值整列重写"把 1521 行稠密轮廓换成插值折线（历史上
mean|Δx|=0.68px、max|Δx|=47px，即"一编辑就退回拐点"）。

判定：
  1) 改**一个**中间锚点（其余锚点原样回传）→ 变化的行数应 ≤ 2*25+1 = 51；
  2) 且变化只出现在该锚点 ±25 行内，远处行必须逐值相同；
  3) 改回原值后应完全复原（幂等）。

用法：python docs/findings/eval-2026-11-26/probes/hunt-r5b.py --port 8797
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.request

WINDOW = 25


class Rpc:
    def __init__(self, port: int) -> None:
        self.url = f"http://127.0.0.1:{port}/rpc"
        self.rid = 0

    def __call__(self, method: str, params: dict | None = None):
        self.rid += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "id": self.rid, "method": method, "params": params or {}}
        ).encode()
        req = urllib.request.Request(
            self.url, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            raw = json.load(urllib.request.urlopen(req, timeout=120))
        except urllib.error.HTTPError as exc:
            raw = json.loads(exc.read().decode())
        if "error" in raw:
            raise RuntimeError(f"{method}: [{raw['error'].get('code')}] {raw['error'].get('message')}")
        return raw["result"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    args = ap.parse_args()
    rpc = Rpc(args.port)

    rpc("core.reset")
    rpc("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    x0, x1 = 320.0, 419.0
    rpc("column.add", {"column": {"name": "Pinus", "startX": x0, "endX": x1}})
    rpc("column.calibrateXTicks", {"col_index": 0, "ticks": [{"px": x0 + 2, "value": 0.0}, {"px": x1, "value": 100.0}]})
    rpc("core.calibrateAxes", {"y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 100.0}],
                               "unit": "cm", "primary_axis": "depth"})
    rpc("core.digitize", {"col_index": 0})

    def anchors() -> list[dict]:
        data = rpc("straditize.getDiagramData")
        col = (data.get("columns") or [{}])[0]
        return [
            {
                "row": int(p["y"] if "y" in p else p["row"]),
                "x": float(p["x"]),
                "manual": bool(p.get("isManual", p.get("manual", False))),
            }
            for p in (col.get("controlPoints") or [])
        ]

    def values() -> list[tuple[int, str]]:
        exp = rpc("export.csv", {})
        text = exp if isinstance(exp, str) else (exp.get("csv") or "")
        rows = list(csv.DictReader(io.StringIO(text))) if text else []
        cols = [c for c in (rows[0] if rows else {}) if c not in ("depth", "horizon_id")]
        name = "Pinus" if "Pinus" in cols else (cols[0] if cols else None)
        return [
            (float(r.get("depth") or 0.0), (r.get(name) or "")) for r in rows
        ]

    base = anchors()
    v_base = values()

    def to_row(depth: float) -> int:
        return int(round(100.0 + depth * 6.0))
    if len(base) < 10:
        print(json.dumps({"error": "锚点太少，无法验证窗口", "anchors": len(base)}, ensure_ascii=False))
        return

    mid = len(base) // 2
    target_row = base[mid]["row"]
    bumped = [dict(p) for p in base]
    bumped[mid] = {"row": target_row, "x": base[mid]["x"] + 3.0}

    rpc("column.setControlPoints", {"col_index": 0, "points": bumped})
    v_after = values()

    changed = [(to_row(d), a, b) for (d, a), (_, b) in zip(v_base, v_after) if a != b]
    rows_sorted = [r for r, _, _ in changed]
    far = [r for r in rows_sorted if not (target_row - WINDOW <= r <= target_row + WINDOW)]
    vals_a = [a for _, a, _ in changed]
    vals_b = [b for _, _, b in changed]
    max_delta = max(
        (abs(float(b) - float(a)) for a, b in zip(vals_a, vals_b) if a not in ("", "NA") and b not in ("", "NA")),
        default=0.0,
    )

    # 幂等：改回原值应完全复原
    rpc("column.setControlPoints", {"col_index": 0, "points": base})
    v_restore = values()
    rest_pairs = [
        (to_row(d), a, b) for (d, a), (_, b) in zip(v_base, v_restore) if a != b
    ]
    restored = len(rest_pairs)
    rest_max_delta = max(
        (
            abs(float(b) - float(a))
            for _, a, b in rest_pairs
            if a not in ("", "NA") and b not in ("", "NA")
        ),
        default=0.0,
    )

    out = {
        "anchors": len(base),
        "target_row": target_row,
        "changed_rows": len(changed),
        "window_budget": 2 * WINDOW + 1,
        "changed_outside_window_rows": len(far),
        "outside_sample": far[:5],
        "max_abs_value_delta": round(max_delta, 4),
        "restore_mismatch_rows": restored,
        "restore_max_abs_delta": round(rest_max_delta, 6),
        "restore_rows_sample": [r for r, _, _ in rest_pairs][:6],
    }
    ok = (
        len(changed) <= 2 * WINDOW + 1
        and len(far) == 0
        and rest_max_delta < 1e-3
    )
    print(("PASS  " if ok else "FAIL  ") + json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
