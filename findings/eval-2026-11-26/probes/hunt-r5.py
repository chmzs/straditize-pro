"""R5 深挖探针：针对本轮改动的三处"可能引入新缺陷"的入口做可判定检查。

1) 不变量 2 深挖：部分行有手工控制点、部分行没有 → 缺行必须是 NA，不得写 0。
2) #207 语义：syncToSamples 收到含 None 的 mapped_samples → count / skipped_rows / 实际写入数三者一致。
3) #199 epoch：合法串行（用上一次返回的 epoch）不得被误拒；用陈旧 epoch 必须被拒。

用法：python docs/findings/eval-2026-11-26/probes/hunt-r5.py --port 8797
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
        except urllib.error.HTTPError as exc:  # 业务错误也带 body
            raw = json.loads(exc.read().decode())
        if "error" in raw:
            raise RuntimeError(f"{method}: [{raw['error'].get('code')}] {raw['error'].get('message')}")
        return raw["result"]


RESULTS: list[dict] = []


def check(name: str, ok: bool, detail) -> None:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(detail, ensure_ascii=False)[:300]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    args = ap.parse_args()
    rpc = Rpc(args.port)

    # ── 1) 部分行有手工点 → 缺行必须 NA ────────────────────────────
    rpc("core.reset")
    rpc("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    st = rpc("core.getStatus")
    x0 = 320.0
    x1 = 419.0
    rpc("column.add", {"column": {"name": "Pinus", "startX": x0, "endX": x1}})
    rpc("column.calibrateXTicks", {"col_index": 0, "ticks": [{"px": x0, "value": 0.0}, {"px": x1, "value": 100.0}]})
    rpc("core.calibrateAxes", {"y_marks": [{"px": 100.0, "value": 0.0}, {"px": 700.0, "value": 100.0}],
                                 "unit": "cm", "primary_axis": "depth"})
    rpc("core.digitize", {"col_index": 0})

    def csv_values() -> list[str]:
        exp = rpc("export.csv", {})
        if isinstance(exp, str):
            text = exp
        else:
            text = exp.get("csv") or exp.get("content") or ""
            if not text and exp.get("data"):
                import base64

                text = base64.b64decode(exp["data"]).decode("utf-8", "replace")
        rows = list(csv.DictReader(io.StringIO(text))) if text else []
        cols = [c for c in (rows[0] if rows else {}) if c not in ("depth", "horizon_id")]
        name = "Pinus" if "Pinus" in cols else (cols[0] if cols else None)
        return [r.get(name) for r in rows] if name else []

    base_vals = csv_values()
    def stats(vals: list[str]) -> dict:
        filled = [v for v in vals if v not in (None, "", "NA", "nan", "NaN")]
        zeros = [v for v in filled if v.strip() in ("0", "0.0", "0.00", "0.000")]
        return {"rows": len(vals), "filled": len(filled), "zeros": len(zeros), "na": len(vals) - len(filled)}

    # 只改 3 行点，其余行保留数字化结果：它们不得变成 0，也不得变成 NA
    pts = [{"row": 300, "x": x0 + 2.0}, {"row": 320, "x": x0 + 30}, {"row": 340, "x": x1}]
    rpc("column.setControlPoints", {"col_index": 0, "points": pts})
    after_vals = csv_values()
    sb, sa = stats(base_vals), stats(after_vals)
    check(
        "C1 部分行改点：其余行不得被写成 0 或 NA",
        sb["rows"] == sa["rows"] and sa["zeros"] <= sb["zeros"] and sa["na"] <= sb["na"],
        {"before": sb, "after": sa, "changed_rows": sum(1 for a, b in zip(after_vals, base_vals) if a != b)},
    )

    # ── 2) #207 count / skipped_rows / 实写数三者一致 ─────────────
    rpc("core.reset")
    rpc("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    res = rpc(
        "agedepth.syncToSamples",
        {
            "mapped_samples": {
                "depths": [10.0, None, 30.0],
                "age_est": [1000.0, 2000.0, None],
                "horizon_id": ["H1", "H2", "H3"],
            }
        },
    )
    samples = rpc("samples.list").get("samples") or []
    check(
        "C2 #207 count/skipped/实写 一致",
        res.get("skipped_rows") == [2, 3]
        and len(samples) == 1
        and str(res.get("warning") or "") != "",
        {"result": {k: res.get(k) for k in ("count", "skipped_rows", "warning")}, "samples_len": len(samples)},
    )

    # ── 3) #199 epoch：合法串行不得误拒；陈旧必须被拒 ──────────────
    rpc("core.reset")
    rpc("core.loadImage", {"image_path": "straditize_core/assets/tutorials/hoya-del-castillo.png"})
    rpc("samples.set", {"samples": [{"row_px": 100, "depth": 10.0, "source": "manual"}]})
    base = rpc("straditize.getDiagramData")
    epoch0 = base.get("samples_epoch")
    ok_serial = None
    try:
        r2 = rpc("samples.set", {"samples": [{"row_px": 100, "depth": 11.0, "source": "manual"}],
                                 "expected_epoch": epoch0})
        ok_serial = {"accepted": True, "echo": r2.get("samples_epoch")}
    except RuntimeError as exc:
        ok_serial = {"accepted": False, "error": str(exc)}
    stale_rejected = None
    try:
        rpc("samples.set", {"samples": [{"row_px": 100, "depth": 12.0, "source": "manual"}],
                            "expected_epoch": max(0, (epoch0 or 0) - 1)})
        stale_rejected = {"rejected": False}
    except RuntimeError as exc:
        stale_rejected = {"rejected": True, "error": str(exc)[:120]}
    check(
        "C3 epoch：合法串行接受 / 陈旧拒绝",
        bool(ok_serial and ok_serial.get("accepted")) and bool(stale_rejected and stale_rejected.get("rejected")),
        {"epoch0": epoch0, "serial": ok_serial, "stale": stale_rejected},
    )

    summary = {"total": len(RESULTS), "failed": sum(1 for r in RESULTS if not r["ok"]), "checks": RESULTS}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
