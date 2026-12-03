# -*- coding: utf-8 -*-
"""Verify bundled tutorial images, age-depth samples, and demo .tar projects."""

import json
import tarfile
from pathlib import Path

from straditize_core.session import StraditizeSession


DEMO_DIR = Path(__file__).resolve().parents[2] / "straditize_core" / "assets" / "demo_projects"


def test_tutorial_samples_load():
    expected = {
        "hoya": (2339, 1654),
        "beginner": (1923, 1796),
        "allen1999": (1761, 1187),
        "rlgh3": (3300, 1550),
    }
    for key, dims in expected.items():
        session = StraditizeSession()
        res = session.load_image(sample_key=key)
        assert (res["width"], res["height"]) == dims


def test_age_depth_samples_load():
    for key in ("bacon", "lithology", "allen1999", "rlgh3"):
        session = StraditizeSession()
        res = session.load_age_depth_diagram(sample_key=key)
        assert res["width"] > 100
        assert res["height"] > 100


def test_demo_tar_projects_load_into_session():
    for filename in ("allen1999_monticchio.tar", "rlgh3_pollen.tar"):
        tar_path = DEMO_DIR / filename
        assert tar_path.is_file(), f"Missing demo project archive: {tar_path}"
        with tarfile.open(tar_path, "r") as tf:
            file_names = [m.name for m in tf.getmembers() if m.isfile()]
            stradpro_member = next((n for n in file_names if n.endswith("stradpro.json")), None)
            assert stradpro_member is not None
            assert any(n.endswith("image/original.png") for n in file_names)
            assert any(n.endswith("image/age_depth.png") for n in file_names)
            proj = json.load(tf.extractfile(stradpro_member))

        session = StraditizeSession()
        # Pass the tar path directly to project_load (backend .tar path)
        res = session.project_load(str(tar_path))
        assert res["success"] is True
        assert len(session.columns) >= 10
        assert session.age_depth_image is not None
        assert proj.get("project_name")
