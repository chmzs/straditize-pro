"""Regression test for issue #162: LiPD export must fall back to project_name."""

from __future__ import annotations

import base64
import io
import json
import zipfile

from straditize_core.session import StraditizeSession


def test_lipd_uses_project_name_when_site_metadata_empty() -> None:
    session = StraditizeSession()
    session.project_name = "Zhou2024QSR_GahaiLake"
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
    session.samples = [{"horizon_id": "H0001", "row_px": 20, "depth": 20.0}]
    session.control_points = {0: {10: 150.0, 50: 150.0}}

    res = session.export_multi_lipd()
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(res["base64"]))) as zf:
        jsonld_names = [n for n in zf.namelist() if n.endswith(".jsonld")]
        assert jsonld_names == ["data/Zhou2024QSR_GahaiLake.jsonld"], jsonld_names
        doc = json.loads(zf.read(jsonld_names[0]).decode("utf-8"))
        assert doc["dataSetName"] == "Zhou2024QSR_GahaiLake"
        assert doc["geo"]["siteName"] == "Zhou2024QSR_GahaiLake"
