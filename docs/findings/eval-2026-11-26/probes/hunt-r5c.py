"""R5-C：门禁 × 手工点 的交叉边界。

不变量 15（已按两档重写）：全列未标定 → 拒绝导出（-32003）；部分列未标定 → 照常导出、
未标定列整列 NA。

本探针要判定的是文档没写死的那条边界：**未标定的列，如果用户手工点了控制点，导出给什么？**
三种都说得通，必须由实测决定是哪一种：

  (i) NA（因为缺 X 标度，px 无法换算成百分比）—— 与"未标定列整列 NA"一致；
  (ii) 数字（因为手工点自带 px，直接用标度换算）—— 会违反 (i) 的口径但可能是有意的；
  (iii) 报错（-32003 / -32001）。

判定：把三种列放在同一个 76 行数据集里导出，逐列看：
  A 已标定 + 数字化
  B 未标定 + 手工控制点
  C 未标定 + 仅数字化（无手工点）

用法：python docs/findings/eval-2026-11-26/probes/hunt-r5c.py --port 8797
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.request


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
        return raw


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    args = ap.parse_args()
    rpc = Rpc(args.port)

    def call(method: str, params: dict | None = None):
        raw = rpc(method, params)
        if "error" in raw:
            raise RuntimeError(f"{method}: [{raw['error'].get('code')}] {raw['error'].get('message')}")
        return raw["result"]

    call("core.reset")
    call("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    call("core.calibrateAxes", {
        "y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 100.0}],
        "unit": "cm", "primary_axis": "depth",
    })

    cols = [
        ("A_calibrated", 320.0, 419.0, True),
        ("B_uncalib_manual", 430.0, 529.0, False),
        ("C_uncalib_auto", 540.0, 639.0, False),
    ]
    for name, x0, x1, calib in cols:
        call("column.add", {"column": {"name": name, "startX": x0, "endX": x1}})
    data = call("straditize.getDiagramData")
    idx = {c["name"]: c.get("col_index", i) for i, c in enumerate(data["columns"])}

    for name, x0, x1, calib in cols:
        if calib:
            call("column.calibrateXTicks", {
                "col_index": idx[name],
                "ticks": [{"px": x0 + 2, "value": 0.0}, {"px": x1, "value": 100.0}],
            })
        call("core.digitize", {"col_index": idx[name]})

    # B 列：手工控制点（0 点右侧，避免 -32602）
    x0b = 430.0
    call("column.setControlPoints", {
        "col_index": idx["B_uncalib_manual"],
        "points": [
            {"row": 300, "x": x0b + 20.0, "manual": True},
            {"row": 500, "x": x0b + 60.0, "manual": True},
        ],
    })

    call("samples.set", {"samples": [
        {"row_px": r, "depth": float(i * 5 + 5), "source": "manual"}
        for i, r in enumerate([300, 350, 400, 450, 500])
    ]})

    out: dict = {"columns": {}}
    try:
        exp = call("export.csv", {})
        text = exp if isinstance(exp, str) else (exp.get("csv") or "")
        rows = list(csv.DictReader(io.StringIO(text))) if text else []
        out["export_ok"] = True
        out["rows"] = len(rows)
        for name, *_ in cols:
            vals = [r.get(name) for r in rows]
            filled = [v for v in vals if v not in (None, "", "NA", "nan", "NaN")]
            out["columns"][name] = {
                "filled": len(filled),
                "na": len(vals) - len(filled),
                "sample": vals[:4],
            }
    except RuntimeError as exc:
        out["export_ok"] = False
        out["error"] = str(exc)

    # 全列未标定 → 应拒绝（负对照）
    try:
        call("column.clearXTicks", {"col_index": idx["A_calibrated"]})
        call("export.csv", {})
        out["all_uncalibrated"] = {"rejected": False}
    except RuntimeError as exc:
        out["all_uncalibrated"] = {"rejected": True, "error": str(exc)[:140]}

    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
