"""Tests for raw_id preservation, export/plotting adaptation, and ocr.recognizeSampleIds."""

from __future__ import annotations

import numpy as np
from PIL import Image

from straditize_core.session import StraditizeSession


def _make_session_with_samples() -> StraditizeSession:
    session = StraditizeSession()
    arr = np.full((120, 200, 3), 255, dtype=np.uint8)
    session.image = Image.fromarray(arr, mode="RGB")
    session.width, session.height = session.image.size
    session.is_calibrated = True
    session.primary_axis = "depth"
    session.y_marks = [{"pixel": 0, "val": 0.0}, {"pixel": 100, "val": 100.0}]
    session.y_scale = {"slope": 1.0, "intercept": 0.0}
    session.x_scales = {0: {"slope": 1.0, "intercept": 0.0}}
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "Pinus",
            "startX": 10,
            "endX": 50,
            "roi_id": "roi_0",
            "value_per_px": 1.0,
            "x_ticks": [{"px": 10.0, "val": 0.0}, {"px": 50.0, "val": 40.0}],
        }
    ]
    session.column_points = {
        0: [{"row": 20, "x": 30.0}, {"row": 60, "x": 40.0}],
    }
    session.samples_set(
        [
            {"row_px": 20, "depth": 20.0, "age_est": 200.0, "horizon_id": "H0001", "raw_id": "S-01", "source": "manual"},
            {"row_px": 60, "depth": 60.0, "age_est": 600.0, "horizon_id": "H0002", "raw_id": "S-02", "source": "manual"},
        ]
    )
    return session


def test_raw_id_preserved_and_exported_without_touching_horizon_id() -> None:
    session = _make_session_with_samples()
    assert [s["horizon_id"] for s in session.samples] == ["H0001", "H0002"]
    assert [s["raw_id"] for s in session.samples] == ["S-01", "S-02"]

    age_df = session.get_age_depth_dataframe()
    assert age_df is not None
    assert list(age_df.columns[:3]) == ["horizon_id", "raw_id", "depth"]
    assert list(age_df["raw_id"]) == ["S-01", "S-02"]

    roi_dfs = session.get_roi_dataframes()
    assert roi_dfs
    first_df = next(iter(roi_dfs.values()))
    assert list(first_df.columns[:3]) == ["horizon_id", "raw_id", "depth"]
    assert list(first_df["raw_id"]) == ["S-01", "S-02"]


def test_raw_id_omitted_when_absent() -> None:
    session = StraditizeSession()
    session.is_calibrated = True
    session.primary_axis = "depth"
    session.samples_set(
        [
            {"row_px": 20, "depth": 20.0, "age_est": 200.0, "horizon_id": "H0001", "source": "manual"},
        ]
    )
    age_df = session.get_age_depth_dataframe()
    assert age_df is not None
    assert "raw_id" not in age_df.columns


def test_ocr_recognize_sample_ids_writes_raw_id(monkeypatch) -> None:
    from straditize_core.ocr import engine as ocr_engine_mod

    session = _make_session_with_samples()
    # Clear raw_id first
    session.samples_set(
        [
            {"row_px": 20, "depth": 20.0, "horizon_id": "H0001", "source": "manual"},
            {"row_px": 60, "depth": 60.0, "horizon_id": "H0002", "source": "manual"},
        ]
    )

    def _fake_recognize(self, diagram_image, bbox, sample_rows, half_band_px=None):
        return [
            {"row_px": 20, "raw_id": "A-101"},
            {"row_px": 60, "raw_id": "A-102"},
        ]

    monkeypatch.setattr(
        ocr_engine_mod.OcrTaxaRecognitionEngine,
        "recognize_sample_ids",
        _fake_recognize,
    )
    res = session.ocr_recognize_sample_ids(bbox=[10, 5, 80, 90])
    assert res["success"] is True
    assert res["matched_count"] == 2
    assert [s["raw_id"] for s in res["samples"]] == ["A-101", "A-102"]
    assert [s["horizon_id"] for s in res["samples"]] == ["H0001", "H0002"]
