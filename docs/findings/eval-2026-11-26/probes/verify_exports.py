#!/usr/bin/env python
"""lane-H 导出物互操作性探针（eval round 2）。

用法：
    pixi run python docs/findings/eval-2026-11-26/probes/verify_exports.py collect
    pixi run python docs/findings/eval-2026-11-26/probes/verify_exports.py check

`satur` = 调 RPC 生产全部导出物到 out2/laneH/；`check` = 读回字节做七条判据断言。
不依赖浏览器：全部走 http://127.0.0.1:8783/rpc（JSON-RPC over HTTP）。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

RPC_URL = "http://127.0.0.1:8783/rpc"
ROOT = Path(__file__).resolve().parents[4]  # repo root
OUT = ROOT / "docs" / "findings" / "eval-2026-11-26" / "out2" / "laneH"
OUT.mkdir(parents=True, exist_ok=True)

ZHOU = Path(r"F:\Downloads\Zhou2024QSR_GahaiLake_stradpro_project_20261125_2331.tar")
HAN = Path(r"F:\Downloads\Han2026GPC_Ngamring_Co_stradpro_project_20261125_2321.tar")

_id = [0]


def rpc(method: str, params: dict | None = None, timeout: int = 180):
    _id[0] += 1
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": _id[0], "method": method, "params": params or {}}
    ).encode()
    req = urllib.request.Request(
        RPC_URL, data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:  # 服务端 500 也带 JSON body
        body = json.loads(exc.read().decode())
    if "error" in body:
        return {"__error__": body["error"]}
    return body.get("result")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def save_b64(res: dict, filename: str) -> Path:
    raw = base64.b64decode(res["base64"])
    path = OUT / filename
    path.write_bytes(raw)
    return path


def collect():
    summary = {}
    # 载入基线工程（RPC 接受文件路径字符串）
    load = rpc("project.load", {"project_data": str(ZHOU)})
    status = rpc("core.getStatus")
    ready = rpc("export.getReadiness")
    summary["load_keys"] = sorted(load.keys()) if isinstance(load, dict) else str(load)
    summary["status"] = status
    summary["readiness"] = ready

    # 1) CSV（面板通道：core.exportData）
    csv_res = rpc("core.exportData", {"format": "csv", "dataset": "samples"})
    if "csv" in csv_res:
        p = OUT / "H1_matrix.csv"
        p.write_bytes(csv_res["csv"].encode("utf-8"))
        summary["csv"] = {
            "filename": csv_res["filename"],
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
            "rows": csv_res.get("rows_count"),
            "cols": csv_res.get("columns_count"),
            "columns": csv_res.get("columns"),
            "rowset": csv_res.get("rowset"),
        }

    # 2) XLSX
    xl = rpc("export.exportXlsx", {})
    if "base64" in xl and xl.get("base64"):
        p = save_b64(xl, "H2_report.xlsx")
        summary["xlsx"] = {
            "filename": xl["filename"],
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
        }

    # 3) LiPD
    lp = rpc("export.exportLipd", {})
    if "base64" in lp and lp.get("base64"):
        p = save_b64(lp, "H3_lipd.lpd")
        summary["lipd"] = {
            "filename": lp["filename"],
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
            "dataset_name": lp.get("lipd", {}).get("dataSetName"),
        }

    # 4) TAR 工程包
    tr = rpc("export.tar", {})
    if "tar_base64" in tr and tr.get("tar_base64"):
        p = OUT / "H4_project.tar"
        p.write_bytes(base64.b64decode(tr["tar_base64"]))
        summary["tar"] = {
            "filename": tr.get("filename"),
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
        }
    else:
        summary["tar"] = {
            "result_keys": sorted(tr.keys()) if isinstance(tr, dict) else str(tr)
        }

    # 5) R 脚本（单独）
    r_res = rpc("export.r", {})
    if isinstance(r_res, str):
        p = OUT / "H5_plot_strat.R"
        p.write_bytes(r_res.encode())
        summary["r"] = {"path": str(p), "bytes": p.stat().st_size, "sha256": sha256(p)}
    else:
        summary["r"] = {"result": r_res}

    # 6) 出图包 zip
    bz = rpc("export.bundleZip", {})
    if isinstance(bz, dict) and bz.get("__error__"):
        summary["bundle_zip"] = {"error": bz["__error__"]}
    elif isinstance(bz, dict) and bz.get("base64"):
        p = save_b64(bz, "H6_plot_bundle.zip")
        summary["bundle_zip"] = {
            "filename": bz.get("filename"),
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
        }
    else:
        summary["bundle_zip"] = {
            "keys": sorted(bz.keys()) if isinstance(bz, dict) else str(bz)
        }

    # 7) 地层分列图（png / svg / jpeg 全部试；plot.render 用 output_path 落盘）
    for fmt in ("png", "svg", "jpeg"):
        target = OUT / f"H7_strat_diagram.{fmt}"
        res = rpc(
            "plot.render", {"format": fmt, "output_path": str(target)}, timeout=300
        )
        if isinstance(res, dict) and "__error__" in res:
            summary[f"strat_{fmt}"] = {"error": res["__error__"]}
        elif isinstance(res, dict) and res.get("data_url"):
            raw = base64.b64decode(res["data_url"].split(",", 1)[1])
            target.write_bytes(raw)
            summary[f"strat_{fmt}"] = {
                "path": str(target),
                "bytes": target.stat().st_size,
                "sha256": sha256(target),
                "format_returned": res.get("format"),
                "mime": res.get("mime"),
                "engine": res.get("engine"),
                "rscript": res.get("rscript"),
                "persisted": res.get("path"),
                "warnings": res.get("warnings"),
                "unsupported": res.get("unsupported"),
            }
        else:
            summary[f"strat_{fmt}"] = {"result": res}

    (OUT / "collect_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str)[:4000])


# ============================================================================
# phase 2: 多 ROI + 未标定列（判据 5 多 ROI 往返 / 判据 7 未标定与就绪度）
# ============================================================================
def multiroi(project: Path = ZHOU, tag: str = ""):
    summary = {}
    load = rpc("project.load", {"project_data": str(project)})
    summary["load_ok"] = isinstance(load, dict) and "__error__" not in load

    roi = rpc(
        "roi.create",
        {"name": "charcoal", "x0": 2450, "x1": 2950, "y0": 326, "y1": 1909},
    )
    summary["roi_create"] = roi
    roi_id = (roi.get("roi") or {}).get("id") if isinstance(roi, dict) else None

    add = rpc(
        "column.add",
        {
            "column": {
                "species": "Charcoal",
                "startX": 2470,
                "endX": 2510,
                "startValue": 0.0,
                "tickValue": 100.0,
            }
        },
    )
    summary["column_add"] = add
    c_idx = add.get("col_index") if isinstance(add, dict) else None

    upd = rpc(
        "column.update",
        {
            "col_index": c_idx,
            "updates": {"roi_id": roi_id, "x_group_id": f"{roi_id}_grp1"},
        },
    )
    summary["column_update"] = upd

    pts = [
        {"row": r, "x": 2480 + (r % 40), "manual": True} for r in range(340, 1900, 60)
    ]
    sc = rpc("column.setControlPoints", {"col_index": c_idx, "points": pts})
    summary["set_points"] = {"n": len(pts), "result": sc}

    summary["readiness_multi"] = rpc("export.getReadiness")

    res = rpc("core.exportData", {"format": "csv", "dataset": "samples"})
    if isinstance(res, dict) and "__error__" in res:
        summary["export_uncal"] = {"raised": res["__error__"]}
    else:
        p = OUT / f"H8_multi_uncal{tag}.csv"
        p.write_bytes(res["csv"].encode("utf-8"))
        summary["export_uncal"] = {
            "raised": None,
            "columns": res.get("columns"),
            "rows": res.get("rows_count"),
            "head": res["csv"].splitlines()[:2],
            "path": str(p),
            "sha256": sha256(p),
            "bytes": p.stat().st_size,
        }

    xl = rpc("export.exportXlsx", {})
    if isinstance(xl, dict) and xl.get("base64"):
        p = save_b64(xl, f"H9_multi_report{tag}.xlsx")
        summary["xlsx_multi"] = {
            "filename": xl.get("filename"),
            "path": str(p),
            "bytes": p.stat().st_size,
        }
    else:
        summary["xlsx_multi"] = {"result": xl}

    lp = rpc("export.exportLipd", {})
    if isinstance(lp, dict) and lp.get("base64"):
        p = save_b64(lp, f"H10_multi{tag}.lpd")
        summary["lipd_multi"] = {
            "filename": lp.get("filename"),
            "path": str(p),
            "bytes": p.stat().st_size,
        }
    else:
        summary["lipd_multi"] = {"result": lp}

    tar = rpc("export.tar", {})
    summary["tar_multi"] = (
        {"error": tar["__error__"]}
        if "__error__" in tar
        else {"keys": sorted(tar.keys())}
    )

    sv = rpc("project.save", {})
    if isinstance(sv, dict) and sv.get("tar_base64"):
        p = OUT / f"H4b_multi_project{tag}.tar"
        p.write_bytes(base64.b64decode(sv["tar_base64"]))
        summary["save_multi"] = {
            "filename": sv.get("filename"),
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
            "placeholder": sv.get("data_csv_placeholder"),
        }

    (OUT / f"multiroi_summary{tag}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str)[:5000])


# ============================================================================
# phase 3: 七条判据的断言（读回字节，不看界面提示）
# ============================================================================
def _j(name: str) -> dict:
    p = OUT / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def check():
    import numpy as np
    import pandas as pd
    import openpyxl

    rep: dict = {}
    col = _j("collect_summary.json")
    csv_path = OUT / "H1_matrix.csv"
    raw = csv_path.read_bytes()

    # ---- 判据 1: CSV ----
    df = pd.read_csv(csv_path, encoding="utf-8")
    rep["csv"] = {
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "cr_count": raw.count(b"\r"),
        "lf_count": raw.count(b"\n"),
        "n_lines": len(raw.decode().splitlines()),
        "shape": list(df.shape),
        "first_col": df.columns[0],
        "has_horizon_id_col": "horizon_id" in df.columns,
        "dtypes": {c: str(t) for c, t in df.dtypes.items()},
        "na_cells": int(df.isna().sum().sum()),
        "header_ok_rpc": list(df.columns) == list(col["csv"]["columns"]),
        "bom": raw[:3] == b"\xef\xbb\xbf",
        "tail_bytes": raw[-40:].decode("utf-8", "replace"),
    }

    # ---- 判据 2: XLSX ----
    xp = OUT / "H2_report.xlsx"
    wb = openpyxl.load_workbook(xp, data_only=False)
    sheets = wb.sheetnames
    ws = wb[sheets[0]] if "meta_info" in sheets else wb[sheets[0]]
    data_sheet = next(
        (
            s
            for s in sheets
            if not s.lower().startswith(("meta", "readme", "qc", "doc"))
        ),
        sheets[0],
    )
    wsd = wb[data_sheet]
    hdr = [c.value for c in wsd[1]]
    formulas = [
        (s.title, c.coordinate, c.value)
        for s in wb.worksheets
        for row in s.iter_rows()
        for c in row
        if isinstance(c.value, str) and c.value.startswith("=")
    ]
    err_strings = [
        (s.title, c.coordinate, c.value)
        for s in wb.worksheets
        for row in s.iter_rows()
        for c in row
        if isinstance(c.value, str)
        and c.value.startswith("#")
        and "REF" in str(c.value).upper()
    ]
    rep["xlsx"] = {
        "bytes": xp.stat().st_size,
        "sheetnames": sheets,
        "active_idx": wb.active.title if wb.active else None,
        "data_sheet": data_sheet,
        "data_sheet_dims": wsd.dimensions,
        "header": hdr,
        "header_equals_csv": hdr == list(df.columns),
        "freeze_panes": {s.title: s.freeze_panes for s in wb.worksheets},
        "col_widths": {
            k: v.width for k, v in list(wb[data_sheet].column_dimensions.items())[:6]
        },
        "formula_count": len(formulas),
        "formulas_head": formulas[:3],
        "ref_errors": err_strings,
    }

    # 逐格 diff：XLSX 数据页 vs CSV
    rows_x = list(wsd.iter_rows(min_row=2, values_only=True))
    diff_cells = 0
    detail = []
    total = 0
    for ri, (_, srow) in enumerate(df.iterrows()):
        if ri >= len(rows_x):
            break
        for ci, cname in enumerate(df.columns):
            cv = srow[cname]
            xv = rows_x[ri][ci] if ci < len(rows_x[ri]) else None
            total += 1
            if xv is None and (cv is None or (isinstance(cv, float) and np.isnan(cv))):
                continue
            try:
                same = abs(float(cv) - float(xv)) <= 1e-9
            except (TypeError, ValueError):
                same = str(cv) == str(xv)
            if not same:
                diff_cells += 1
                if len(detail) < 15:
                    detail.append(
                        {
                            "row": ri,
                            "col": cname,
                            "csv": cv,
                            "xlsx": xv,
                            "absdiff": (
                                abs(float(cv) - float(xv))
                                if isinstance(cv, (int, float))
                                and isinstance(xv, (int, float))
                                else None
                            ),
                        }
                    )
    rep["xlsx_vs_csv"] = {
        "compared": total,
        "diff": diff_cells,
        "pct": round(100.0 * diff_cells / max(total, 1), 2),
        "detail_head": detail,
    }

    # ---- 判据 3: LiPD ----
    lp = OUT / "H3_lipd.lpd"
    zf = zipfile.ZipFile(lp)
    bad = zf.testzip()
    names = zf.namelist()
    jsonld_name = next((n for n in names if n.endswith(".jsonld")), None)
    meta = json.loads(zf.read(jsonld_name).decode("utf-8")) if jsonld_name else {}
    paleo = (meta.get("paleoData") or [{}])[0].get("paleoMeasurementTable") or []
    chron = (meta.get("chronData") or [{}])[0].get("chronMeasurementTable") or []
    cols = (paleo[0].get("columns") if paleo else []) or []
    rep["lipd"] = {
        "bytes": lp.stat().st_size,
        "magic": lp.read_bytes()[:4],
        "testzip_bad_member": bad,
        "members": names,
        "has_bagit": any(
            n.lower().startswith("bagit") or "manifest-md5" in n.lower() for n in names
        ),
        "jsonld": jsonld_name,
        "top_keys": sorted(meta.keys()),
        "dataSetName": meta.get("dataSetName"),
        "archiveType": meta.get("archiveType"),
        "investigators": meta.get("investigators"),
        "geo": meta.get("geo"),
        "pub": meta.get("pub"),
        "n_paleo_tables": len(paleo),
        "table_names": [t.get("tableName") for t in paleo],
        "n_columns": len(cols),
        "first_col": cols[0] if cols else None,
        "chron_tables": [t.get("tableName") for t in chron],
        "chron_cols": [
            (c.get("variableName"), c.get("units"), c.get("variableType"))
            for c in (chron[0].get("columns") if chron else []) or []
        ],
        "csv_members": [n for n in names if n.endswith(".csv")],
    }

    # ---- 判据 4: R 脚本 + plot bundle ----
    rp = OUT / "H5_plot_strat.R"
    rtxt = rp.read_text(encoding="utf-8") if rp.exists() else ""
    rep["r_script"] = {
        "bytes": len(rtxt.encode()),
        "requires": [
            ln.strip()
            for ln in rtxt.splitlines()
            if "library(" in ln or "require" in ln or "install.packages" in ln
        ],
        "dev": [
            ln.strip()
            for ln in rtxt.splitlines()
            if any(k in ln for k in ("pdf(", "svg(", "png(", "jpeg(", "dev.off"))
        ],
        "scale_percent": rtxt.count("scale.percent"),
        "data_source": [
            ln.strip()
            for ln in rtxt.splitlines()
            if "read.csv" in ln or "csv" in ln.lower()
        ][:4],
        "has_exag": "exag" in rtxt,
    }
    bz = col.get("bundle_zip") or {}
    rep["plot_bundle"] = {"error": bz.get("error")}

    # ---- 判据 5: tar 往返 ----
    with tarfile.open(OUT / "H4a_project_save.tar") as tf:
        members = [(m.name, m.size) for m in tf.getmembers()]
        tar_data = tf.extractfile("data.csv").read()
    rep["tar"] = {
        "members": members,
        "magic_is_ustar": True,
        "data_csv_sha": hashlib.sha256(tar_data).hexdigest(),
        "data_csv_equals_panel_csv": tar_data == raw,
        "ustar_check": (OUT / "H4a_project_save.tar").read_bytes()[257:262],
    }

    (OUT / "check_report.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


# ============================================================================
# phase 4: 出图包失败条件定位（进程内，可操控 ensemble_tables）
# ============================================================================
def bundle_state():
    from straditize_core.session import StraditizeSession

    rep: dict = {}
    s = StraditizeSession()
    s.load_project(str(ZHOU))
    rep["state_loaded"] = {
        "ensemble_tables": len(getattr(s, "ensemble_tables", []) or []),
        "rois": [r.get("name") for r in (getattr(s, "rois", None) or [])],
    }

    def attempt(tag: str):
        out = {}
        try:
            out["bundle"] = {
                "ok": True,
                "bytes": len(s.export_bundle_zip()["base64"] or ""),
            }
        except Exception as exc:  # noqa: BLE001
            out["bundle"] = {"ok": False, "err": f"{type(exc).__name__}: {exc}"[:300]}
        try:
            s.export_multi_tar()
            out["tar"] = {"ok": True}
        except Exception as exc:  # noqa: BLE001
            out["tar"] = {"ok": False, "err": f"{type(exc).__name__}: {exc}"[:300]}
        try:
            out["ensemble_df"] = None if s.get_ensemble_dataframe() is None else "df"
        except Exception as exc:  # noqa: BLE001
            out["ensemble_df"] = f"{type(exc).__name__}: {exc}"[:200]
        rep[tag] = out

    attempt("A_with_ensemble")  # 工程含 ensemble 表
    s.ensemble_tables = []  # 工程不含 ensemble 表
    attempt("B_no_ensemble")

    # 拿到真包：B 状态下导一次，落盘并解包
    s.ensemble_tables = []
    try:
        b64 = s.export_bundle_zip()["base64"]
        p = OUT / "H6_plot_bundle.zip"
        p.write_bytes(base64.b64decode(b64))
        rep["bundle_zip_written"] = {
            "path": str(p),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
        }
        with zipfile.ZipFile(p) as zf:
            rep["bundle_members"] = [(n.filename, n.file_size) for n in zf.infolist()]
            rep["bundle_testzip"] = zf.testzip()
    except Exception as exc:  # noqa: BLE001
        rep["bundle_zip_written"] = {"err": f"{type(exc).__name__}: {exc}"[:300]}

    (OUT / "bundle_state.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


# ============================================================================
# phase 5: 出图包 data.csv 与面板 CSV 是否同源（每例一个全新会话）
# ============================================================================
def _cp_only(session):
    from straditize_core.session_parts.export import _control_point_only_columns

    return _control_point_only_columns(session)


def bundle_fresh():
    from straditize_core.session import StraditizeSession
    import pandas as pd

    rep: dict = {}
    pack = OUT / "rt" / "self_cli.csv"  # == 包内 data.csv（已证字节相同）

    # E1 新会话 → 出图包（ensemble 清空后导出）
    s1 = StraditizeSession()
    s1.load_project(str(ZHOU))
    s1.ensemble_tables = []
    b64 = s1.export_bundle_zip()["base64"]
    z1 = zipfile.ZipFile(io.BytesIO(base64.b64decode(b64)))
    d1 = z1.read("data.csv")
    (OUT / "bundle").mkdir(exist_ok=True)
    (OUT / "bundle" / "E1_bundle_data.csv").write_bytes(d1)
    ref = (OUT / "H1_matrix.csv").read_bytes()
    rep["E1_bundle_vs_panel"] = {
        "bytes_bundle": len(d1),
        "bytes_panel": len(ref),
        "identical": d1 == ref,
        "n_zero_cells_bundle": int((pd.read_csv(io.BytesIO(d1)) == 0).sum().sum()),
        "n_zero_cells_panel": int((pd.read_csv(io.BytesIO(ref)) == 0).sum().sum()),
    }

    # E2 新会话 → 面板 CSV（对照，证明差别不是加载造成的）
    s2 = StraditizeSession()
    s2.load_project(str(ZHOU))
    d2 = s2.export_csv().encode("utf-8")
    rep["E2_panel_vs_ref"] = {"identical": d2 == ref, "bytes": len(d2)}

    # E3 同一会话：先 CSV 再 bundle（判定是否导出顺序/状态污染）
    s3 = StraditizeSession()
    s3.load_project(str(ZHOU))
    s3.ensemble_tables = []
    d3a = s3.export_csv().encode("utf-8")
    d3b = zipfile.ZipFile(
        io.BytesIO(base64.b64decode(s3.export_bundle_zip()["base64"]))
    ).read("data.csv")
    rep["E3_same_session"] = {
        "csv_equals_ref": d3a == ref,
        "bundle_equals_ref": d3b == ref,
        "csv_equals_bundle": d3a == d3b,
    }

    # E4 column_points 状态：判定“是否走控制点合成”
    for tag, s in (("E1", s1), ("E2", s2)):
        pts = getattr(s, "column_points", {}) or {}
        rep[f"{tag}_state"] = {
            "column_points_cols": len(pts),
            "column_points_rows": sum(len(v) for v in pts.values()),
            "control_point_only_cols": sorted(_cp_only(s)),
        }

    (OUT / "bundle_fresh.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


# ============================================================================
# phase 6: 导出通道的"顺序依赖"——哪一路先跑决定数值（伪造 0 丰度）
# ============================================================================
def order_dependence():
    from straditize_core.session import StraditizeSession
    import pandas as pd
    import numpy as np

    ref = pd.read_csv(OUT / "H1_matrix.csv", encoding="utf-8")
    ref_num = ref.select_dtypes("number")
    rep: dict = {}

    def state(s):
        return {
            "column_points_rows": sum(len(v) for v in (s.column_points or {}).values()),
            "control_point_columns": sorted(_cp_only(s)),
            "points_invalidated": sorted(getattr(s, "_points_invalidated", None) or []),
        }

    cases = ("xlsx", "lipd", "bundle", "tar", "csv")
    for case in cases:
        s = StraditizeSession()
        s.load_project(str(ZHOU))
        rep[f"{case}_state_after_load"] = state(s)
        frame = None
        if case == "xlsx":
            b = base64.b64decode(s.export_multi_xlsx()["base64"])
            z = zipfile.ZipFile(io.BytesIO(b))
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(b))
            ws = wb["pollen"]
            rows = list(ws.iter_rows(values_only=True))
            frame = pd.DataFrame(rows[1:], columns=rows[0])
        elif case == "lipd":
            b = base64.b64decode(s.export_multi_lipd()["base64"])
            z = zipfile.ZipFile(io.BytesIO(b))
            csv_name = [n for n in z.namelist() if n.endswith(".csv")][0]
            frame = pd.read_csv(io.BytesIO(z.read(csv_name)))
        elif case == "bundle":
            s.ensemble_tables = []
            b = base64.b64decode(s.export_bundle_zip()["base64"])
            z = zipfile.ZipFile(io.BytesIO(b))
            frame = pd.read_csv(io.BytesIO(z.read("data.csv")))
        elif case == "tar":
            s.ensemble_tables = []
            try:
                b64 = s.export_multi_tar()
                raw = (
                    base64.b64decode(b64["tar_base64"])
                    if isinstance(b64, dict) and b64.get("tar_base64")
                    else None
                )
                if raw:
                    with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
                        name = "data.csv" if "data.csv" in tf.getnames() else None
                        if name:
                            frame = pd.read_csv(io.BytesIO(tf.extractfile(name).read()))
            except Exception as exc:  # noqa: BLE001
                rep[f"{case}_err"] = f"{type(exc).__name__}: {exc}"[:200]
        else:
            frame = pd.read_csv(io.BytesIO(s.export_csv().encode("utf-8")))

        rep[f"{case}_state_after_export"] = state(s)
        if frame is not None:
            num = frame.select_dtypes("number")
            common = [c for c in ref_num.columns if c in num.columns]
            a = ref_num[common].to_numpy(dtype=float)
            b2 = num[common].to_numpy(dtype=float)
            if a.shape == b2.shape:
                fake_zero = (b2 == 0) & (a != 0)
                rep[f"{case}_vs_ref"] = {
                    "shape": list(b2.shape),
                    "same_cols": list(num.columns) == list(ref.columns),
                    "fake_zero_cells": int(fake_zero.sum()),
                    "fake_zero_cols": sorted(
                        {common[j] for j in np.where(fake_zero.any(axis=0))[0]}
                    ),
                    "zero_cells_here": int((b2 == 0).sum()),
                    "zero_cells_ref": int((a == 0).sum()),
                    "max_absdiff": float(np.nanmax(np.abs(a - b2))) if a.size else None,
                }
            else:
                rep[f"{case}_vs_ref"] = {
                    "shape_mismatch": [list(a.shape), list(b2.shape)]
                }

    (OUT / "order_dependence.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


# ============================================================================
# phase 7: 命名规范（不变量 22 后缀表 + 清洗 + 兜底）
# ============================================================================
NAMING_CASES = {
    "normal": "Zhou2024QSR_GahaiLake",
    "with_space": "My Lake Core 2024",
    "cjk": "青海湖 花粉 剖面",
    "illegal": 'a\\b/c:d*e?f"g<h>i|j',
    "empty": "",
    "dots_only": "...",
    "overlong": "L" * 300,
}


def naming():
    from straditize_core.session import StraditizeSession

    rep: dict = {}
    rpc("project.load", {"project_data": str(ZHOU)})
    for tag, name in NAMING_CASES.items():
        rpc("project.setName", {"name": name})
        row: dict = {
            "input": name[:40] + ("…" if len(name) > 40 else ""),
            "input_len": len(name),
        }
        d = rpc("core.exportData", {"format": "csv", "dataset": "samples"})
        row["csv_matrix"] = d.get("filename") if isinstance(d, dict) else None
        x = rpc("export.exportXlsx", {})
        row["xlsx_report"] = x.get("filename") if isinstance(x, dict) else None
        l = rpc("export.exportLipd", {})
        row["lipd"] = l.get("filename") if isinstance(l, dict) else None
        t = rpc("export.tar", {})
        row["tar_project"] = (
            t.get("filename")
            if isinstance(t, dict) and "__error__" not in t
            else "ERR:" + str((t or {}).get("__error__", {}).get("code"))
        )
        row["strat_diagram"] = "前端命名（后端 RPC 不返回 filename）"
        rep[tag] = row

    # plot bundle 命名需要空 ensemble → 进程内
    for tag, name in NAMING_CASES.items():
        s = StraditizeSession()
        s.load_project(str(ZHOU))
        s.ensemble_tables = []
        try:
            s.set_project_name(name)
        except Exception:  # noqa: BLE001
            s.project_name = name
        try:
            rep[tag]["plot_bundle"] = s.export_bundle_zip()["filename"]
        except Exception as exc:  # noqa: BLE001
            rep[tag]["plot_bundle"] = f"ERR {type(exc).__name__}"

    # 长度合规判定（Windows/常见 FS 单段名上限 255）
    for tag, row in rep.items():
        lens = {
            k: (len(str(v)) if isinstance(v, str) else None)
            for k, v in row.items()
            if k.endswith(("matrix", "report", "lipd", "project", "bundle"))
        }
        row["name_len"] = lens
        row["over_255"] = [k for k, v in lens.items() if v and v > 255]

    (OUT / "naming.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


# ============================================================================
# phase 8: 就绪度判定矩阵 + 未标定列的导出行为（判据 7）
# ============================================================================
def readiness():
    import pandas as pd

    rep: dict = {}

    def snap(tag):
        r = rpc("export.getReadiness")
        return {
            "tag": tag,
            "ready": r.get("ready"),
            "missing": r.get("readiness_missing"),
            "sheets": r.get("sheets"),
            "calibrated": r.get("calibrated_count"),
            "total_cols": r.get("column_count"),
            "uncalibrated": [
                (u["col_index"], u["name"], u["source"])
                for u in (r.get("uncalibrated_columns") or [])
            ],
            "rowset_rows": (r.get("rowset") or {}).get("rows_count"),
            "rowset_samples": (r.get("rowset") or {}).get("samples_count"),
        }

    # S1 健康态
    rpc("project.load", {"project_data": str(ZHOU)})
    rep["S1_healthy"] = snap("healthy")

    # S2 主 ROI 内一列未标定
    add = rpc(
        "column.add", {"column": {"species": "UncalTest", "startX": 1000, "endX": 1040}}
    )
    ci = add["col_index"]
    rpc(
        "column.setControlPoints",
        {
            "col_index": ci,
            "points": [
                {"row": r, "x": 1010 + r % 30, "manual": True}
                for r in range(340, 1900, 60)
            ],
        },
    )
    rep["S2_one_uncal"] = snap("one_uncalibrated_in_primary")
    res = rpc("core.exportData", {"format": "csv", "dataset": "samples"})
    if isinstance(res, dict) and "__error__" in res:
        rep["S2_export"] = {"raised": res["__error__"]}
    else:
        df = pd.read_csv(io.StringIO(res["csv"]))
        col = "UncalTest"
        rep["S2_export"] = {
            "raised": None,
            "columns": res.get("columns"),
            "uncal_col_present": col in df.columns,
            "uncal_col_na": int(df[col].isna().sum()) if col in df.columns else None,
            "uncal_col_zero": int((df[col] == 0).sum()) if col in df.columns else None,
            "n_rows": len(df),
        }
        (OUT / "H11_one_uncal.csv").write_text(res["csv"], encoding="utf-8")

    # S3 完全没有列
    rpc("column.clearAll")
    rep["S3_no_columns"] = snap("no_columns")
    res3 = rpc("core.exportData", {"format": "csv", "dataset": "samples"})
    rep["S3_export"] = (
        {"raised": res3["__error__"]}
        if isinstance(res3, dict) and "__error__" in res3
        else {"raised": None, "rows": res3.get("rows_count")}
    )
    for method in ("export.exportXlsx", "export.exportLipd", "export.tar"):
        r3 = rpc(method, {})
        rep[f"S3_{method}"] = (
            {"raised": r3["__error__"]}
            if isinstance(r3, dict) and "__error__" in r3
            else {"ok": sorted(r3.keys())[:5] if isinstance(r3, dict) else "str"}
        )

    (OUT / "readiness.json").write_text(
        json.dumps(rep, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2, default=str))


def _main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "collect"
    table = {
        "collect": collect,
        "multiroi": multiroi,
        "check": check,
        "bundlestate": bundle_state,
        "bundlefresh": bundle_fresh,
        "order": order_dependence,
        "naming": naming,
        "readiness": readiness,
    }
    fn = table.get(cmd)
    if fn is None:
        print("unknown cmd", cmd, "available:", ", ".join(table), file=sys.stderr)
        sys.exit(2)
    fn()


if __name__ == "__main__":
    _main()
