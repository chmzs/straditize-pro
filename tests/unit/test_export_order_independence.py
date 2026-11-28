"""Regression test for issue #184: non-CSV export channels must fill missing column points."""

from __future__ import annotations

import base64
import io
import json
import tarfile
import zipfile

import openpyxl
import pandas as pd

from straditize_core.session import StraditizeSession


def _make_fresh_session() -> StraditizeSession:
    session = StraditizeSession()
    session.project_name = "order_test"
    session.primary_axis = "depth"
    session.depth_unit = "cm"
    session.is_calibrated = True
    session.y_scale = {"slope": 1.0, "intercept": 0.0}
    session.depth_calib = {
        "top_px": 0.0,
        "top_cm": 0.0,
        "bottom_px": 100.0,
        "bottom_cm": 100.0,
        "unit": "cm",
        "primary_axis": "depth",
    }
    session.rois = [
        {"id": "roi_1", "name": "pollen", "name_source": "user", "ylim": [0, 100]}
    ]
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "col_index": 0,
            "name": "Pinus",
            "roi_id": "roi_1",
            "start": 100.0,
            "end": 200.0,
            "x_ticks": [
                {"px": 100.0, "val": 0.0},
                {"px": 200.0, "val": 100.0},
            ],
            "unit": "%",
        }
    ]
    session.taxa_names = ["Pinus"]
    session.samples = [
        {"horizon_id": "H0001", "row_px": 10, "depth": 10.0},
        {"horizon_id": "H0002", "row_px": 20, "depth": 20.0},
        {"horizon_id": "H0003", "row_px": 30, "depth": 30.0},
    ]
    # Only control_points at rows 10 and 30; row 20 is interpolated (25.0 + 75.0)/2 = 50.0,
    # NOT 0.0!
    session.control_points = {0: {10: 125.0, 30: 175.0}}
    session.column_points = {}
    session.control_point_columns = set()
    return session


def test_non_csv_exports_match_csv_on_fresh_session() -> None:
    # 1. Reference CSV on fresh session
    s_csv = _make_fresh_session()
    csv_res = s_csv.export_data(format="csv")
    ref_df = pd.read_csv(io.StringIO(csv_res["csv"]))
    assert ref_df["Pinus"].tolist() == [25.0, 50.0, 75.0]

    # 2. XLSX first on fresh session
    s_xlsx = _make_fresh_session()
    xlsx_res = s_xlsx.export_multi_xlsx()
    wb = openpyxl.load_workbook(io.BytesIO(base64.b64decode(xlsx_res["base64"])))
    ws = wb["pollen"]
    xlsx_vals = [ws.cell(row=r, column=2).value for r in range(2, 5)]
    assert xlsx_vals == [25.0, 50.0, 75.0], f"XLSX mismatch: {xlsx_vals}"

    # 3. LiPD first on fresh session
    s_lipd = _make_fresh_session()
    lipd_res = s_lipd.export_multi_lipd()
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(lipd_res["base64"]))) as zf:
        csv_members = [n for n in zf.namelist() if n.endswith(".csv")]
        assert csv_members, f"No CSV found in LiPD: {zf.namelist()}"
        lipd_df = pd.read_csv(io.BytesIO(zf.read(csv_members[0])))
    assert lipd_df["Pinus"].tolist() == [25.0, 50.0, 75.0]

    # 4. TAR first on fresh session
    s_tar = _make_fresh_session()
    tar_res = s_tar.export_multi_tar()
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(tar_res["tar_base64"])), mode="r") as tf:
        data_csv = tf.extractfile("data/pollen.csv").read().decode("utf-8")
        tar_df = pd.read_csv(io.StringIO(data_csv))
        manifest = json.loads(tf.extractfile("manifest.json").read().decode("utf-8"))
    assert tar_df["Pinus"].tolist() == [25.0, 50.0, 75.0]
    assert manifest["data_csv_rowset"]["rows_count"] == 3

    # 5. Bundle ZIP first on fresh session (without needing R/plot_render if mocked?
    # Note: export_bundle_zip calls plot_render; test get_roi_dataframes + _primary_roi_export_frame directly too)
    s_bundle = _make_fresh_session()
    frame = s_bundle._primary_roi_export_frame(strict=False)
    assert frame["Pinus"].tolist() == [25.0, 50.0, 75.0]
