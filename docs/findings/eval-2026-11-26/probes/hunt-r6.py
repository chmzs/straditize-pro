"""R6：写后端 → 必须有「门禁 / 撤销 / 纪元」——按方法逐个对账。

`protocol.py` 声称"会修改后端会话状态的 RPC 方法用乐观并发控制（session_epoch 递增）"。
本探针逐条调用**会写状态**的方法，核对三件事：

  1. 调用是否成功（失败的要记录成"前置不足"，不是缺陷）；
  2. `session_epoch` 是否递增（不递增 = 该操作逃出了并发保护）；
  3. 样本族方法是否同时递增 `samples_epoch`（不递增 = #156 的守卫对这条路径失明）。

判据：**成功**的写操作必须 `Δsession_epoch >= 1`；样本族必须 `Δsamples_epoch >= 1`。

用法：python docs/findings/eval-2026-11-26/probes/hunt-r6.py --port 8797
"""

from __future__ import annotations

import argparse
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
            raw = json.load(urllib.request.urlopen(req, timeout=180))
        except urllib.error.HTTPError as exc:
            raw = json.loads(exc.read().decode())
        return raw

    def ok(self, method: str, params: dict | None = None):
        raw = self(method, params)
        return raw.get("result"), raw.get("error")

    def epochs(self) -> tuple[int, int]:
        data, _ = self.ok("straditize.getDiagramData")
        data = data or {}
        return int(data.get("session_epoch", -1)), int(data.get("samples_epoch", -1))


def prepare(rpc: Rpc) -> dict:
    """造一个能被大多数写方法接受的状态，返回关键 id。"""
    rpc.ok("core.reset")
    rpc.ok("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    rpc.ok("core.calibrateAxes", {
        "y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 100.0}],
        "unit": "cm", "primary_axis": "depth",
    })
    for roi in (rpc.ok("roi.list")[0] or {}).get("rois", []):
        rpc.ok("roi.remove", {"roi_id": roi["id"], "confirm_drop_columns": True})
    roi, _ = rpc.ok("roi.create", {"name": "A", "x0": 300, "x1": 450, "y0": 100, "y1": 700,
                                   "composition": True})
    roi_id = roi["roi"]["id"]
    rpc.ok("column.add", {"column": {"name": "A1", "startX": 320.0, "endX": 419.0, "roi_id": roi_id}})
    rpc.ok("column.calibrateXTicks", {"col_index": 0, "ticks": [{"px": 322, "value": 0.0}, {"px": 419, "value": 100.0}]})
    rpc.ok("core.digitize", {"col_index": 0})
    rpc.ok("samples.set", {"samples": [
        {"row_px": 200, "depth": 10.0, "source": "manual"},
        {"row_px": 400, "depth": 20.0, "source": "manual"},
    ]})
    return {"roi_id": roi_id}


SAMPLE_FAMILY = {"samples.set", "samples.pasteDepths", "samples.fromDepthGrid",
                 "samples.extractConsensus", "samples.clear"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    args = ap.parse_args()
    rpc = Rpc(args.port)

    cases: list[tuple[str, dict | None]] = [
        ("column.add", {"column": {"name": "A2", "startX": 330.0, "endX": 400.0}}),
        ("column.update", {"col_index": 0, "updates": {"name": "A1x"}}),
        ("column.calibrateXTicks", {"col_index": 0, "ticks": [{"px": 322, "value": 0.0}, {"px": 419, "value": 50.0}]}),
        ("column.clearXTicks", {"col_index": 0}),
        ("column.setControlPoints", {"col_index": 0, "points": [
            {"row": 300, "x": 340.0, "manual": True}, {"row": 500, "x": 380.0, "manual": True}]}),
        ("core.updateControlPoint", {"col_index": 0, "row": 400, "x": 350.0, "manual": True}),
        ("core.digitize", {"col_index": 0}),
        ("column.redigitizeAll", {}),
        ("roi.update", {"roi_id": "ROI", "name": "A2"}),
        ("roi.setPrimary", {"roi_id": "ROI"}),
        ("roi.create", {"name": "B", "x0": 500, "x1": 600, "y0": 100, "y1": 700, "composition": False}),
        ("samples.set", {"samples": [{"row_px": 300, "depth": 15.0, "source": "manual"}]}),
        ("samples.pasteDepths", {"depths": [25.0, 35.0]}),
        ("samples.fromDepthGrid", {"step": 10.0}),
        ("samples.extractConsensus", {}),
        ("core.calibrateAxes", {"y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 200.0}],
                                "unit": "cm", "primary_axis": "depth"}),
        ("core.applyDepthGrid", {"interval": 10.0}),
        ("core.batchSetTaxa", {"assignments": []}),
        ("naming.renameColumn", {"col_index": 0, "name": "A1y"}),
        ("algorithm.degrid", {"strength": "light"}),
        ("samples.clear", {}),
        ("column.remove", {"col_index": 0, "confirm": True}),
        ("roi.remove", {"roi_id": "ROI", "confirm_drop_columns": True}),
    ]

    rows = []
    for method, params in cases:
        state = prepare(rpc)
        p = dict(params or {})
        for key, val in list(p.items()):
            if val == "ROI":
                p[key] = state["roi_id"]
        s0, m0 = rpc.epochs()
        result, error = rpc.ok(method, p)
        s1, m1 = rpc.epochs()
        rows.append({
            "method": method,
            "ok": error is None,
            "error": None if error is None else f"{error.get('code')} {str(error.get('message'))[:50]}",
            "d_session": s1 - s0,
            "d_samples": m1 - m0,
            "sample_family": method in SAMPLE_FAMILY,
        })

    print(json.dumps(rows, ensure_ascii=False, indent=1))

    print("\n=== 判据：成功的写操作必须 d_session>=1；样本族必须 d_samples>=1 ===")
    bad = [
        r for r in rows
        if r["ok"] and (r["d_session"] < 1 or (r["sample_family"] and r["d_samples"] < 1))
    ]
    for r in bad:
        print(f"FAIL  {r['method']:26s} ok  d_session={r['d_session']}  d_samples={r['d_samples']}")
    if not bad:
        print("全部通过")
    else:
        print(f"\n失败 {len(bad)} / 成功 {sum(1 for r in rows if r['ok'])}")


if __name__ == "__main__":
    main()
