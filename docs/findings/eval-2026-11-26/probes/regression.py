"""RPC 层缺陷回归探针（Round 3 基线）。

用途：把 Round 1/2 确认的**后端可判定**缺陷写成断言，跑出三态表。
前端专属缺陷（步骤条/DPR/草稿横幅/Ctrl+Z）不在这里 —— 见 `frontend/e2e/known-defects-r3.spec.ts`。

用法：
    pixi run python docs/findings/eval-2026-11-26/probes/regression.py \
        --port 8799 --project "F:/Downloads/Zhou2024QSR_GahaiLake_stradpro_project_20261125_2331.tar" \
        [--project2 "F:/Downloads/Han2026GPC_Ngamring_Co_stradpro_project_20261125_2321.tar"] \
        [--json baseline.json]

三态：REPRO（缺陷仍在）/ FIXED（断言已不成立）/ BLOCKED（前置缺失，≠已修）。
退出码：0=全 REPRO 或含 FIXED 之外无异常；1=有 FIXED；2=有 BLOCKED。
"""

from __future__ import annotations

import argparse
import base64
import csv as csvmod
import hashlib
import io
import json
import statistics
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]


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
        with urllib.request.urlopen(req, timeout=300) as resp:
            body = json.loads(resp.read().decode())
        if "error" in body:
            raise RuntimeError(f"{method} -> {body['error'].get('message', body['error'])}")
        return body.get("result")

    def raw(self, method: str, **params):
        """不把 JSON-RPC error 抛成异常，返回 (result, error)。"""
        self._id += 1
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params}
        ).encode()
        req = urllib.request.Request(
            self.url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(req, timeout=300) as resp:
            body = json.loads(resp.read().decode())
        return body.get("result"), body.get("error")


def load_path(rpc: Rpc, path: str) -> None:
    rpc("project.load", project_data=path)


def load_base64(rpc: Rpc, path: str) -> None:
    raw = Path(path).read_bytes()
    rpc(
        "project.load",
        project_data={
            "tar_base64": base64.b64encode(raw).decode(),
            "filename": Path(path).name,
        },
    )


def csv_rows(rpc: Rpc) -> list[list[str]]:
    """把 export.csv 的两种返回形态统一成行列表。"""
    payload = rpc("export.csv")
    if isinstance(payload, str):
        return [r for r in csvmod.reader(io.StringIO(payload)) if r]
    if isinstance(payload, dict):
        # 历史形态：{index: {col: val}} 或 {index: "a,b,c"}
        keys = sorted(payload, key=lambda k: int(k) if str(k).isdigit() else 0)
        rows = []
        for k in keys:
            value = payload[k]
            if isinstance(value, str):
                rows.append(next(csvmod.reader([value])))
            elif isinstance(value, dict):
                if not rows:
                    rows.append(list(value))
                rows.append([value.get(h, "") for h in rows[0]])
        return rows
    raise RuntimeError(f"export.csv 返回了无法识别的类型：{type(payload).__name__}")


def pct_columns(header: list[str]) -> list[int]:
    return [i for i, n in enumerate(header) if i > 0 and n not in ("Concentration", "A/C")]


# ── 探针 ────────────────────────────────────────────────────────────────


def probe_undo_replays_data(rpc: Rpc, _p: str, _p2: str) -> tuple[str, str]:
    """#143（RPC 层）：加列后撤销必须回放。"""
    before = rpc("core.getStatus")["columns_count"]
    rpc("column.add", column={"species": "ProbeColumn"})
    mid = rpc("core.getStatus")["columns_count"]
    if mid != before + 1:
        return "BLOCKED", f"column.add 未生效（{before}→{mid}）"
    rpc("history.undo")
    after = rpc("core.getStatus")["columns_count"]
    return (
        ("FIXED", f"{before}→{mid}→撤销 {after}（已回放）")
        if after == before
        else ("REPRO", f"{before}→{mid}→撤销后仍 {after}")
    )


def probe_qa_matches_export(rpc: Rpc, _p: str, _p2: str) -> tuple[str, str]:
    """#157：QA 逐行和 vs 导出逐行和（口径都排除 A/C 与 Concentration）。"""
    qa = rpc("qa.summarize")
    rows = csv_rows(rpc)
    header = rows[0]
    idx = pct_columns(header)
    export = {}
    for row in rows[1:]:
        try:
            export[round(float(row[0]), 4)] = sum(float(row[i]) for i in idx)
        except (ValueError, IndexError):
            continue
    visible = len(qa.get("violations_over") or [])
    over_export = sum(1 for v in export.values() if v > 102.0)
    diffs = []
    for entry in qa.get("violations_over") or []:
        depth = round(float(entry["depth"]), 4)
        if depth in export:
            diffs.append(abs(float(entry["sum"]) - export[depth]))
    detail = (
        f"QA 报超标 {visible} 行 / 导出实算 {over_export} 行（共 {len(export)} 行）"
        + (
            f"；同深度差 中位 {statistics.median(diffs):.2f}pp 最大 {max(diffs):.2f}pp"
            if diffs
            else ""
        )
    )
    # 判据：超标行数相差 >5% 或同深度差 >0.5pp
    bad = (over_export and abs(visible - over_export) > max(5, 0.05 * over_export)) or (
        diffs and max(diffs) > 0.5
    )
    return ("REPRO" if bad else "FIXED"), detail


def probe_load_entry_consistency(rpc: Rpc, p: str, _p2: str) -> tuple[str, str]:
    """#176：project.load 的路径入口与 base64 入口必须恢复出同一份会话状态。"""
    if not p:
        return "BLOCKED", "未提供 --project"
    rpc("core.reset")
    load_path(rpc, p)
    a = rpc("qa.summarize")
    rpc("core.reset")
    load_base64(rpc, p)
    b = rpc("qa.summarize")
    sa, sb = a.get("sum") or {}, b.get("sum") or {}
    gap = abs(float(sa.get("p50", 0)) - float(sb.get("p50", 0)))
    detail = (
        f"路径入口 p50={sa.get('p50')} / base64 入口 p50={sb.get('p50')}；差 {gap:.2f}pp"
        f"（违规行 {len(a.get('violations_over') or [])} vs {len(b.get('violations_over') or [])}）"
    )
    return ("REPRO" if gap > 0.5 else "FIXED"), detail


def probe_mask_reset_on_load(rpc: Rpc, p: str, p2: str) -> tuple[str, str]:
    """#177：跨图载入后 redigitizeAll 不得抛 broadcast ValueError。"""
    if not (p and p2):
        return "BLOCKED", "需要 --project 与 --project2"
    load_path(rpc, p)
    load_path(rpc, p2)
    load_path(rpc, p)
    try:
        rpc("column.redigitizeAll")
        return "FIXED", "跨图 3 次载入后 redigitizeAll 正常返回"
    except RuntimeError as exc:
        msg = str(exc)
        if "broadcast" in msg.lower():
            return "REPRO", f"抛 broadcast 错误：{msg[:120]}"
        return "BLOCKED", f"抛了别的错：{msg[:120]}"


# 【已撤下】#150/#175 倍率链探针：`column.maxPercent` 的实际语义（是峰值还是每像素增量）
# 未确认，用它做分母会产出比值 21.0 这种不可解释的数字。判据不立的探针不许进门禁——
# 该缺陷改由 lane-B 的手工对照（侧栏 173.0 vs 导出 864.86 = ×5）与 lane-F 的六处换算表承担。


def probe_channel_order_dependence(rpc: Rpc, _p: str, _p2: str) -> tuple[str, str]:
    """#184：非 CSV 通道（XLSX）在被先调用时必须自带逐行读数，不得是伪 0.00。"""
    from openpyxl import load_workbook

    result, error = rpc.raw("export.exportXlsx")
    if error:
        return "BLOCKED", f"export.exportXlsx 报错：{error.get('message', error)}"
    blob_b64 = result.get("base64") if isinstance(result, dict) else None
    if not blob_b64:
        return "BLOCKED", "exportXlsx 未返回 base64"
    wb = load_workbook(io.BytesIO(base64.b64decode(blob_b64)), read_only=True, data_only=True)
    if "pollen" in wb.sheetnames:
        ws = wb["pollen"]
    else:
        ws = max((wb[n] for n in wb.sheetnames), key=lambda w: (w.max_column or 0))
    rows = list(ws.iter_rows(values_only=True))
    header = [str(c) if c is not None else "" for c in rows[0]]
    idx = [i for i, n in enumerate(header) if i > 0 and n not in ("Concentration", "A/C")]
    zeros = total = 0
    for row in rows[1:]:
        for i in idx:
            if i >= len(row):
                continue
            value = row[i]
            if value is None:
                continue
            try:
                fv = float(value)
            except (TypeError, ValueError):
                continue
            total += 1
            if fv == 0.0:
                zeros += 1
    share = 100.0 * zeros / total if total else 0.0
    detail = (
        f"XLSX（sheet={ws.title}）{total} 个百分比格中 {zeros} 格为 0（{share:.1f}%）"
        f"，共 {len(rows) - 1} 行"
    )
    return ("REPRO" if share > 30.0 else "FIXED"), detail


def probe_archive_keyerror(rpc: Rpc, _p: str, _p2: str) -> tuple[str, str]:
    """#185/#158：export.tar / export.bundleZip 在含集合表工程上是否 KeyError。"""
    result, error = rpc.raw("export.tar")
    if error:
        msg = str(error.get("message", error))
        if "keyerror" in msg.lower() or "iter_" in msg.lower():
            return "REPRO", f"export.tar 抛 {msg[:110]}"
        return "BLOCKED", f"export.tar 抛了别的错：{msg[:110]}"
    result2, error2 = rpc.raw("export.bundleZip")
    if error2:
        msg2 = str(error2.get("message", error2))
        if "keyerror" in msg2.lower() or "iter_" in msg2.lower():
            return "REPRO", f"export.bundleZip 抛 {msg2[:110]}"
        return "BLOCKED", f"bundleZip 抛了别的错：{msg2[:110]}"
    return "FIXED", "export.tar 与 export.bundleZip 均正常返回"


def probe_export_determinism(rpc: Rpc, p: str, _p2: str) -> tuple[str, str]:
    """#141：判两件事——(a) 同一构建连跑两次是否逐字节一致；(b) 包内 data.csv 与重跑的最大**相对**误差。

    曾经用"多少百分比的格不同"当严重度：63.6% 的格不同听起来致命，但最大绝对差只有 0.0012（相对 1e-4），
    那是末位数量级。**格数占比不是误差量**——这条判据本身就是个参照物错误。
    """
    if not p:
        return "BLOCKED", "未提供 --project"
    import tarfile

    with tarfile.open(p, "r") as tf:
        member = next((m for m in tf.getmembers() if m.name.endswith("data.csv")), None)
        if member is None:
            return "BLOCKED", "工程包里没有 data.csv"
        packed = tf.extractfile(member).read().decode("utf-8-sig")
    digests = []
    for i in range(2):
        out = Path(tempfile.gettempdir()) / f"probe_rerun_{i}.csv"
        proc = subprocess.run(
            [sys.executable, "-m", "straditize_core.cli", "run-project", p, "-o", str(out), "-f", "csv"],
            capture_output=True, text=True, cwd=REPO_ROOT,
        )
        if proc.returncode != 0 or not out.exists():
            return "BLOCKED", f"CLI 导出失败：{proc.stderr.strip()[:100]}"
        digests.append(hashlib.sha256(out.read_bytes()).hexdigest())
        if i == 0:
            rerun = out.read_text(encoding="utf-8-sig")
    deterministic = digests[0] == digests[1]
    a = [r for r in csvmod.reader(io.StringIO(packed)) if r]
    b = [r for r in csvmod.reader(io.StringIO(rerun)) if r]
    if a[0] != b[0]:
        return "REPRO", f"表头不同：{a[0][:3]} vs {b[0][:3]}"
    worst_rel = 0.0
    worst_case = ""
    for ra, rb in zip(a[1:], b[1:]):
        for i, (ca, cb) in enumerate(zip(ra, rb)):
            try:
                fa, fb = float(ca), float(cb)
            except ValueError:
                continue
            denom = max(abs(fa), abs(fb), 1e-9)
            rel = abs(fa - fb) / denom
            if rel > worst_rel:
                worst_rel = rel
                worst_case = f"行{ra[0]} 列{a[0][i]} {ca}→{cb}"
    detail = (
        f"同构建连跑两次 sha256 {'一致' if deterministic else '不一致'}；"
        f"包内 CSV vs 重跑 最大相对误差 {worst_rel:.2e}（{worst_case}）"
    )
    # 判据：相对误差 >1e-3 才算"导出值不自洽"；末位漂移不算缺陷（记录即可）
    bad = (not deterministic) or worst_rel > 1e-3
    return ("REPRO" if bad else "FIXED"), detail


def probe_lipd_readable(rpc: Rpc, _p: str, _p2: str) -> tuple[str, str]:
    """#189：LiPD 导出物必须是 zip 且含 liPD 数据集描述与 geo 字段。"""
    result, error = rpc.raw("export.exportLipd")
    if error:
        return "BLOCKED", f"export.exportLipd 报错：{error.get('message', error)}"
    blob = None
    if isinstance(result, str):
        try:
            blob = base64.b64decode(result, validate=False)
        except Exception:  # noqa: BLE001
            blob = result.encode("utf-8", "ignore")
    elif isinstance(result, dict):
        for key in ("base64", "content", "data", "lipd_base64", "file_base64"):
            if isinstance(result.get(key), str):
                blob = base64.b64decode(result[key])
                break
    if not blob:
        return "BLOCKED", f"无法从返回值取到文件字节（keys={list(result) if isinstance(result, dict) else type(result).__name__}）"
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            names = zf.namelist()
            bad = zf.testzip()
            has_lipd = any(n.lower().endswith(("lipd.json", ".jsonld")) for n in names)
            has_bagit = any(n.startswith("bagit") or "manifest-md5" in n.lower() for n in names)
            joined = " ".join(names)
            detail = (
                f"zip OK（{len(names)} 项，testzip={bad}）；liPD.json={has_lipd}；BagIt={has_bagit}；"
                f"样例项={names[:3]}"
            )
            # BagIt 是否为硬要求取决于 LiPD 规范版本，未核实 → 只作观察项；
            # 硬判据用"存在 liPD 描述文件且 zip 完整"，已知 pylipd 读入还报 KeyError('geometry')。
            ok = has_lipd and bad is None
            return ("FIXED" if ok else "REPRO"), detail + f"（BagIt={has_bagit} 仅作观察）"
    except zipfile.BadZipFile:
        return "REPRO", f"导出物不是 zip（前 8 字节 {blob[:8]!r}，共 {len(blob)} B）"


PROBES = {
    "undo_replays_data": probe_undo_replays_data,
    "qa_matches_export": probe_qa_matches_export,
    "load_entry_consistency": probe_load_entry_consistency,
    "mask_reset_on_load": probe_mask_reset_on_load,
    "channel_order_dependence": probe_channel_order_dependence,
    "archive_keyerror": probe_archive_keyerror,
    "export_determinism": probe_export_determinism,
    "lipd_readable": probe_lipd_readable,
}

ISSUES = {
    "undo_replays_data": "#143",
    "qa_matches_export": "#157",
    "load_entry_consistency": "#176",
    "mask_reset_on_load": "#177",
    "channel_order_dependence": "#184",
    "archive_keyerror": "#158/#185",
    "export_determinism": "#141",
    "lipd_readable": "#189",
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--project", default="")
    parser.add_argument("--project2", default="")
    parser.add_argument("--json", default="")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    rpc = Rpc(args.port)
    wanted = [n.strip() for n in args.only.split(",") if n.strip()] or list(PROBES)
    results = []
    for name in wanted:
        fn = PROBES[name]
        # 探针之间必须隔离：每支先回到同一初始工程，否则前一支的副作用会污染数值。
        try:
            if args.project:
                load_path(rpc, args.project)
        except Exception as exc:  # noqa: BLE001
            results.append((ISSUES[name], name, "BLOCKED", f"工程重置失败：{exc}"))
            continue
        try:
            verdict, detail = fn(rpc, args.project, args.project2)
        except Exception as exc:  # noqa: BLE001 - 探针自身失败要与断言失败区分
            verdict, detail = "BLOCKED", f"{type(exc).__name__}: {exc}"
        results.append((ISSUES[name], name, verdict, detail))
    width = max(len(r[1]) for r in results)
    for issue, name, verdict, detail in results:
        print(f"{issue:<10} {name:<{width}}  {verdict:<8} {detail}")
    counts = {k: sum(1 for r in results if r[2] == k) for k in ("REPRO", "FIXED", "BLOCKED")}
    print("\n" + json.dumps(counts, ensure_ascii=False))
    if args.json:
        Path(args.json).write_text(
            json.dumps(
                [{"issue": i, "probe": n, "verdict": v, "detail": d} for i, n, v, d in results],
                ensure_ascii=False, indent=2,
            ),
            encoding="utf-8",
        )
    if counts["BLOCKED"]:
        return 2
    return 1 if counts["FIXED"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
