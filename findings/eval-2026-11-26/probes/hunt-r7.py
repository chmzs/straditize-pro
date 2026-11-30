"""R7：派生状态失效族——改元数据后，读数/行值是否按预期重算。

判据不是"变了就好"，而是**按方向判定**：

  | 变更 | 期望 |
  | :--- | :--- |
  | `column.calibrateXTicks` 改分母（419→500） | 读数**变小**（同像素对应更小百分比），比例 ≈ (419-322)/(500-322) |
  | `column.update { exaggeration_mult 1→5 }` | 读数**÷5**（夸大列换算回 1x） |
  | `roi.groupUpdate { value_per_px 翻倍 }` | 读数**翻倍**（组斜率是 value/px 的直接因子） |
  | `column.update { axis_stroke_px 2→10 }` | 0 点右移 8px；**面积列读数应减少**（起点右移） |
  | `core.calibrateAxes` 改 Y 端点 | 百分比读数**不变**，只有 depth/age 标签变 |

任一"应当变却不变"= 派生状态陈旧；"不该变却变了"= 过度重算。

用法：python docs/findings/eval-2026-11-26/probes/hunt-r7.py --port 8797
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import statistics
import urllib.request


class Rpc:
    def __init__(self, port: int) -> None:
        self.url = f"http://127.0.0.1:{port}/rpc"
        self.rid = 0

    def __call__(self, method: str, params: dict | None = None):
        self.rid += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.rid, "method": method,
                           "params": params or {}}).encode()
        req = urllib.request.Request(self.url, data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req, timeout=180))
        except urllib.error.HTTPError as exc:
            return json.loads(exc.read().decode())

    def ok(self, method: str, params: dict | None = None):
        raw = self(method, params)
        return raw.get("result"), raw.get("error")


def setup(rpc: Rpc, *, mult: float = 1.0, stroke: float = 2.0, ticks=(322.0, 419.0)) -> dict:
    rpc.ok("core.reset")
    rpc.ok("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    rpc.ok("core.calibrateAxes", {
        "y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 100.0}],
        "unit": "cm", "primary_axis": "depth"})
    for roi in (rpc.ok("roi.list")[0] or {}).get("rois", []):
        rpc.ok("roi.remove", {"roi_id": roi["id"], "confirm_drop_columns": True})
    roi, _ = rpc.ok("roi.create", {"name": "A", "x0": 300, "x1": 550, "y0": 100, "y1": 700,
                                   "composition": True})
    rpc.ok("column.add", {"column": {"name": "A1", "startX": 320.0, "endX": 419.0,
                                     "roi_id": roi["roi"]["id"]}})
    rpc.ok("column.update", {"col_index": 0, "updates": {"axis_stroke_px": stroke,
                                                         "exaggeration_mult": mult}})
    rpc.ok("column.calibrateXTicks", {"col_index": 0,
                                      "ticks": [{"px": ticks[0], "value": 0.0},
                                                {"px": ticks[1], "value": 100.0}]})
    rpc.ok("core.digitize", {"col_index": 0})
    return {"roi_id": roi["roi"]["id"]}


def values(rpc: Rpc) -> dict[str, float]:
    res, err = rpc.ok("export.csv")
    if err:
        return {}
    text = res if isinstance(res, str) else (res or {}).get("csv", "")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        return {}
    col = [c for c in rows[0] if c not in ("depth", "horizon_id")][0]
    out = {}
    for row in rows:
        v = row.get(col)
        if v not in (None, "", "NA"):
            out[row["depth"]] = float(v)
    return out


def compare(before: dict[str, float], after: dict[str, float]) -> dict:
    keys = [k for k in before if k in after and before[k] != 0.0]
    if not keys:
        return {"overlap": 0}
    ratios = [after[k] / before[k] for k in keys]
    changed = sum(1 for k in keys if abs(after[k] - before[k]) > 1e-9)
    return {
        "overlap": len(keys),
        "changed": changed,
        "ratio_median": round(statistics.median(ratios), 4),
        "ratio_min": round(min(ratios), 4),
        "ratio_max": round(max(ratios), 4),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    args = ap.parse_args()
    rpc = Rpc(args.port)
    rows = []

    # 1) 改 X 标度分母：419 → 500
    setup(rpc)
    v0 = values(rpc)
    rpc.ok("column.calibrateXTicks", {"col_index": 0,
                                      "ticks": [{"px": 322.0, "value": 0.0}, {"px": 500.0, "value": 100.0}]})
    rows.append({"case": "calibrateXTicks 分母 419→500", "expect": "变小，比例≈0.545",
                 **compare(v0, values(rpc))})

    # 2) 改列级倍率 1 → 5
    setup(rpc, mult=1.0)
    v0 = values(rpc)
    rpc.ok("column.update", {"col_index": 0, "updates": {"exaggeration_mult": 5.0}})
    rows.append({"case": "exaggeration_mult 1→5", "expect": "读数÷5（ratio≈0.2）",
                 **compare(v0, values(rpc))})

    # 3) 改组斜率 ×2
    st = setup(rpc)
    v0 = values(rpc)
    groups, _ = rpc.ok("roi.groupList", {"roi_id": st["roi_id"]})
    group_id = None
    if isinstance(groups, dict):
        gl = groups.get("groups") or []
        group_id = gl[0]["id"] if gl else None
    if group_id:
        rpc.ok("roi.groupUpdate", {"group_id": group_id, "updates": {"value_per_px": 2.0}})
        rows.append({"case": "roi.groupUpdate value_per_px→2", "expect": "读数≈×2",
                     **compare(v0, values(rpc))})
    else:
        rows.append({"case": "roi.groupUpdate value_per_px→2", "expect": "读数≈×2",
                     "skipped": f"未取到 group（roi.groupList 返回 {type(groups).__name__}）"})

    # 4) 改轴粗 2 → 10（0 点右移 8px）
    setup(rpc, stroke=2.0)
    v0 = values(rpc)
    rpc.ok("column.update", {"col_index": 0, "updates": {"axis_stroke_px": 10.0}})
    rows.append({"case": "axis_stroke_px 2→10", "expect": "面积列读数应减少",
                 **compare(v0, values(rpc))})

    # 5) 改 Y 端点（不应影响百分比）
    setup(rpc)
    v0 = values(rpc)
    rpc.ok("core.calibrateAxes", {"y_marks": [{"px": 100.0, "value": 0.0},
                                             {"px": 700.0, "value": 200.0}],
                                  "unit": "cm", "primary_axis": "depth"})
    rows.append({"case": "calibrateAxes Y 端点翻倍", "expect": "百分比不变（changed=0）",
                 **compare(v0, values(rpc))})

    print(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
