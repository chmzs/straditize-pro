"""Regression tests for issue #190: stem length cap and plot_render filename."""

from __future__ import annotations

from unittest.mock import patch

import pandas as pd

from straditize_core.session import StraditizeSession
from straditize_core.session_parts.export import (
    format_export_filename,
    sanitize_filename_stem,
)


def test_long_project_name_is_capped_and_keeps_suffix() -> None:
    for raw_len in (0, 3, 300):
        stem = "L" * raw_len
        for suffix, ext in (
            ("_matrix", "csv"),
            ("_report", "xlsx"),
            ("_lipd", "lpd"),
            ("_plot_bundle", "zip"),
            ("_strat_diagram", "png"),
        ):
            name = format_export_filename(stem, suffix, ext)
            assert len(name) <= 255, f"Filename too long ({len(name)}): {name}"
            assert f"_stradpro{suffix}_" in name
            assert name.endswith(f".{ext}")
    assert len(sanitize_filename_stem("中" * 300)) == 80


def test_plot_render_returns_standard_filename(tmp_path) -> None:
    session = StraditizeSession()
    session.project_name = "Zhou2024QSR_GahaiLake"
    session.primary_axis = "depth"
    session.depth_unit = "cm"

    fake_img = tmp_path / "out.png"
    fake_img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    fake_df = pd.DataFrame({"depth": [10.0, 20.0], "Pinus": [30.0, 40.0]})

    with (
        patch.object(session, "plot_detect_r", return_value={"path": "Rscript"}),
        patch.object(session, "_plot_source_frame", return_value=fake_df),
        patch(
            "straditize_core.session_parts.plotting.render_strat_diagram",
            return_value={
                "path": str(fake_img),
                "engine": "mock",
                "size_bytes": 24,
                "settings": {},
                "warnings": [],
                "rscript": "Rscript",
            },
        ),
    ):
        res = session.plot_render(format="png")

    assert res["success"] is True
    assert "filename" in res
    assert res["filename"].startswith("Zhou2024QSR_GahaiLake_stradpro_strat_diagram_")
    assert res["filename"].endswith(".png")
