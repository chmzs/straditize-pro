"""Age-depth session mixin managing chronological harmonization and modeling."""

from __future__ import annotations

import base64
import io
import math
import os
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from PIL import Image

from ..age_depth import (
    AgeDepthAxisCalibrator,
    AgeDepthModel,
    check_local_r_environment,
    export_bacon_package as export_bacon_package_func,
    extract_age_depth_model,
    run_local_bacon as run_local_bacon_func,
)
from ..components import component_manager
from ..protocol import (
    CALIBRATION_ERROR,
    FILE_NOT_FOUND_ERROR,
    INVALID_PARAMS,
    STATE_ERROR,
    JsonRpcError,
)

#: Rate columns an age-depth export may carry, keyed by the ``predict_age`` field name.
#: The value is the column name written into the dataset. Units live INSIDE the name so a
#: spreadsheet cannot drop them.
#:
#: Every rate is expressed per REAL YEAR, whatever scale the age axis uses: ``predict_age``
#: converts the extracted age magnitude (0..9 on a "ka BP" axis) to years before inverting,
#: and reports the factor as ``years_per_age_unit``. The names below therefore say "year",
#: not ``{age_unit}`` -- an earlier version templated the age label in, which produced
#: "acc_rate (cal BP per cm)" over a number that was actually years per cm.
AGE_DEPTH_RATE_COLUMNS: dict[str, str] = {
    "volume_ar_cm_per_yr": "volume_ar (cm per yr; = cm3 cm-2 yr-1)",
    "sed_rate_depth_per_yr": "sed_rate ({depth_unit} per yr)",
    "acc_rate_yr_per_depth": "acc_rate (yr per {depth_unit})",
    "interval_acc_rate_yr_per_depth": "interval_acc_rate (yr per {depth_unit})",
    "interval_sed_rate_depth_per_yr": "interval_sed_rate ({depth_unit} per yr)",
    # Windowed regression over a fixed depth thickness, with its error bar. These are the
    # reportable values: the pointwise columns above are the curve's local derivative, which
    # carries no uncertainty and goes undefined wherever isotonic pooling flattened the curve.
    "windowed_sed_rate": "sed_rate_windowed ({depth_unit} per yr)",
    "windowed_sed_rate_se": "sed_rate_windowed_se ({depth_unit} per yr)",
    "windowed_acc_rate": "acc_rate_windowed (yr per {depth_unit})",
}

#: Non-rate columns an age-depth export always carries. Everything not listed here and not
#: in AGE_DEPTH_RATE_COLUMNS is dropped, so a unit-less legacy alias such as
#: ``sed_rate_yr_per_cm`` cannot slip into the dataset as a duplicate of ``acc_rate``.
AGE_DEPTH_BASE_COLUMNS: tuple[str, ...] = ("horizon_id", "depths", "age_est", "age_lower", "age_upper")


def attach_windowed_rates(
    pred: dict[str, Any],
    model: Any,
    rate_columns: list[str] | None,
) -> dict[str, Any]:
    """Adds the windowed-regression rate columns to a ``predict_age`` payload.

    Only computed when the caller actually asked for one of them: it regresses over a depth
    window for every requested horizon, which is pointless work for an export that carries no
    rate at all. A refusal (fewer than three horizons) leaves the columns absent rather than
    filling them with placeholder numbers.
    """
    wanted = {
        "windowed_sed_rate",
        "windowed_sed_rate_se",
        "windowed_acc_rate",
    } & set(rate_columns or [])
    if not wanted or model is None:
        return pred
    depths = pred.get("depths") or []
    if not depths:
        return pred
    try:
        est = model.estimate_sedimentation_rate(depths)
    except ValueError:
        # Too few horizons to regress on. The export proceeds with the pointwise columns and
        # without the windowed ones -- an absent column is honest, a fabricated one is not.
        return pred
    merged = dict(pred)
    merged["windowed_sed_rate"] = est["sed_rate"]
    merged["windowed_sed_rate_se"] = est["sed_rate_se"]
    merged["windowed_acc_rate"] = est["acc_rate"]
    return merged


def build_age_depth_frame(
    pred: dict[str, Any],
    rate_columns: list[str] | None,
    age_unit: str,
    depth_unit: str,
) -> pd.DataFrame:
    """Builds the exported age-depth table with units embedded in the column names.

    Only :data:`AGE_DEPTH_BASE_COLUMNS` plus the user-selected rates survive. An allow-list
    rather than a deny-list, because the field dict also carries unit-less legacy aliases
    (``sed_rate_yr_per_cm``), ``rate_units``, and nested ``metadata`` that must never reach
    a spreadsheet as columns. Selecting no rates still returns the age columns.
    """
    clean = {k: v for k, v in pred.items() if isinstance(v, (list, tuple))}
    selected = set(rate_columns or [])

    renamed: dict[str, Any] = {}
    for key in AGE_DEPTH_BASE_COLUMNS:
        if key in clean:
            renamed[key] = clean[key]
        elif key == "age_lower" and "age_min" in clean:
            renamed[key] = clean["age_min"]
        elif key == "age_upper" and "age_max" in clean:
            renamed[key] = clean["age_max"]
    for key, template in AGE_DEPTH_RATE_COLUMNS.items():
        if key in selected and key in clean:
            renamed[template.format(age_unit=age_unit, depth_unit=depth_unit)] = clean[
                key
            ]

    units = pred.get("rate_units", {})
    n_rows = len(clean.get("depths", []))
    if selected and units and n_rows:
        # An explicit unit row, so the sheet still states its convention even if a
        # downstream consumer renames the columns.
        renamed["rate_units"] = [
            f"acc={units.get('acc_rate', '')}; vol={units.get('volume_ar', '')}"
        ] * n_rows
    return pd.DataFrame(renamed)


def _fill_known_sample_ages(
    mapped_samples: dict[str, Any] | None, depth_provenance: dict[str, Any]
) -> None:
    """Preserve known sample ages when primary_axis == 'age' and predict_age returns None."""
    if not mapped_samples or depth_provenance.get("primary_axis") != "age":
        return
    known_ages = depth_provenance.get("known_ages")
    age_est = mapped_samples.get("age_est")
    if not isinstance(known_ages, list) or not isinstance(age_est, list):
        return
    if len(known_ages) != len(age_est):
        return
    for idx, val in enumerate(age_est):
        if val is None:
            age_est[idx] = known_ages[idx]


class AgeDepthSessionMixin:
    """Age-depth model diagram loading, calibration, extraction, and Bacon modeling."""

    def age_depth_model_summary(self) -> dict[str, Any]:
        """Return lightweight presence & range summary of the active age-depth model (#266)."""
        model = getattr(self, "age_depth_model", None)
        if model is None:
            return {
                "present": False,
                "n_points": 0,
                "depth_range": None,
                "age_range": None,
            }
        depths = getattr(model, "depths", None)
        ages = getattr(model, "ages", None)
        n_points = int(len(depths)) if depths is not None else 0
        depth_range = (
            [float(min(depths)), float(max(depths))]
            if depths is not None and len(depths) > 0
            else None
        )
        age_range = (
            [float(min(ages)), float(max(ages))]
            if ages is not None and len(ages) > 0
            else None
        )
        return {
            "present": True,
            "n_points": n_points,
            "depth_range": depth_range,
            "age_range": age_range,
            "depth_unit": str(getattr(model, "depth_unit", "cm")),
            "age_unit": str(getattr(model, "age_unit", "cal yrBP")),
        }

    def _attach_horizon_ids(self, mapped_samples: dict[str, Any] | None) -> None:
        """Attach standardized 4-digit horizon_id (H0001, H0002, ...) to mapped_samples."""
        if not mapped_samples or not mapped_samples.get("depths"):
            return
        samples = getattr(self, "samples", None)
        n_depths = len(mapped_samples["depths"])
        if samples and len(samples) == n_depths:
            mapped_samples["horizon_id"] = [
                s.get("horizon_id", f"H{idx + 1:04d}") for idx, s in enumerate(samples)
            ]
        else:
            mapped_samples["horizon_id"] = [f"H{idx + 1:04d}" for idx in range(n_depths)]

    def sample_depths_for_model(self, model: Any) -> tuple[list[float], dict[str, Any]]:
        """Depths of the pollen samples, plus how they were obtained.

        Three sources in priority order: the pollen diagram's Y readings, an explicit
        depth grid, then a thinned sample of the model's own horizons.

        The first two sources are only *depths* when the diagram's Y axis measures depth.
        When the user declared ``primary_axis = "age"`` they are ages, so their depths must
        be recovered by inverting the age-depth model. Treating them as depths anyway would
        place every sample at a wrong-but-plausible position with no error to notice --
        which is exactly why the axis has to be declared rather than guessed from the unit
        string. The third source is the model's own horizons, already depths by definition.
        """
        model_depths = getattr(model, "depths", None) if model is not None else None

        # 1. 优先读取已检出的样品层位 (self.samples)
        samples = getattr(self, "samples", None)
        if samples and len(samples) > 0 and getattr(self, "is_calibrated", False):
            readings = []
            for s in samples:
                d = s.get("depth")
                if d is None and "row_px" in s:
                    d = self._depth_for_row_px(s["row_px"])
                if d is not None:
                    readings.append(float(d))
            if readings:
                axis = getattr(self, "primary_axis", "depth") or "depth"
                if axis == "age":
                    if model is None:
                        raise JsonRpcError(
                            STATE_ERROR,
                            "The diagram's Y axis is declared as age, but no age-depth model "
                            "is loaded to invert, so sample depths cannot be recovered.",
                        )
                    inverse = model.predict_depth(readings)
                    raw_depths = [round(float(d), 2) for d in inverse["depth_est"]]
                    clamped_depths = [max(0.0, d) for d in raw_depths]
                    known_ages = [round(float(v), 4) for v in readings]
                    if any(d < 0.0 for d in raw_depths):
                        zero_age = model.predict_age([0.0]).get("age_est", [None])[0]
                        if zero_age is not None:
                            known_ages = [
                                round(float(zero_age), 4) if raw_depths[i] < 0.0 else known_ages[i]
                                for i in range(len(raw_depths))
                            ]
                    return clamped_depths, {
                        "primary_axis": "age",
                        "depth_source": "sample horizons read as age; depths inverted from the model",
                        "inverse_extrapolated_count": int(sum(inverse["extrapolated"])),
                        "observed_age_range": inverse["observed_age_range"],
                        "known_ages": known_ages,
                    }
                elif axis == "depth":
                    return [max(0.0, round(float(v), 2)) for v in readings], {
                        "primary_axis": "depth",
                        "depth_source": "sample horizons read as depth",
                    }
                else:
                    return [], {
                        "primary_axis": axis,
                        "depth_source": f"Y axis is {axis} (incompatible with age-depth model)",
                    }

        # 2. 次优先从列识别数据点 (column_points) 的行号换算
        if self.column_points and self.is_calibrated and (self.y_scale or getattr(self, "y_marks", None)):
            rows = sorted(
                {p["row"] for pts in self.column_points.values() for p in pts}
            )
            readings = []
            for r in rows:
                v = self._depth_for_row_px(r)
                if v is None and self.y_scale:
                    v = self.y_scale["slope"] * r + self.y_scale["intercept"]
                if v is not None:
                    readings.append(float(v))
            axis = getattr(self, "primary_axis", "depth") or "depth"
            if axis == "age":
                if model is None:
                    raise JsonRpcError(
                        STATE_ERROR,
                        "The diagram's Y axis is declared as age, but no age-depth model "
                        "is loaded to invert, so sample depths cannot be recovered.",
                    )
                inverse = model.predict_depth(readings)
                return [max(0.0, round(float(d), 2)) for d in inverse["depth_est"]], {
                    "primary_axis": "age",
                    "depth_source": "Y axis read as age; depths inverted from the model",
                    "inverse_extrapolated_count": int(sum(inverse["extrapolated"])),
                    "observed_age_range": inverse["observed_age_range"],
                }
            elif axis == "depth":
                return [max(0.0, round(float(v), 2)) for v in readings], {
                    "primary_axis": "depth",
                    "depth_source": "Y axis read as depth",
                }
            else:
                return [], {
                    "primary_axis": axis,
                    "depth_source": f"Y axis is {axis} (incompatible with age-depth model)",
                }

        if self.depth_grid:
            # Same axis semantics as the Y-reading branch above. A grid generated under an
            # age axis (``fromGrid``) holds ages, so its depths must come from inverting
            # the model rather than from the grid values themselves.
            axis = getattr(self, "primary_axis", "depth") or "depth"
            if axis == "age":
                if model is None:
                    raise JsonRpcError(
                        STATE_ERROR,
                        "The diagram's Y axis is declared as age, but no age-depth model "
                        "is loaded to invert, so sample depths cannot be recovered.",
                    )
                inverse = model.predict_depth([float(d) for d in self.depth_grid])
                return [round(float(d), 2) for d in inverse["depth_est"]], {
                    "primary_axis": "age",
                    "depth_source": "sample grid read as age; depths inverted from the model",
                    "inverse_extrapolated_count": int(sum(inverse["extrapolated"])),
                    "observed_age_range": inverse["observed_age_range"],
                }
            elif axis == "depth":
                return [round(float(d), 2) for d in self.depth_grid], {
                    "primary_axis": "depth",
                    "depth_source": "explicit depth grid",
                }
            else:
                return [], {
                    "primary_axis": axis,
                    "depth_source": f"sample grid is {axis} (incompatible with age-depth model)",
                }

        if model_depths is not None and len(model_depths) > 0:
            step_stride = max(1, len(model_depths) // 30)
            return [round(float(d), 2) for d in model_depths[::step_stride]], {
                "primary_axis": "depth",
                "depth_source": "thinned model horizons",
            }

        return [], {"primary_axis": "depth", "depth_source": "none"}

    def load_age_depth_diagram(
        self,
        image_path: str | None = None,
        base64_data: str | None = None,
        sample_key: str | None = None,
    ) -> dict[str, Any]:
        """Loads an age-depth model diagram image into session for chronological harmonization."""
        if sample_key:
            # 内置范例随包分发（pyproject package-data 与 PyInstaller datas 均已登记）。
            sample_dir = (
                Path(__file__).resolve().parent.parent / "assets" / "age_models"
            )
            sample_map = {
                "bacon": str(sample_dir / "szek-bacon.png"),
                "lithology": str(sample_dir / "lithology-bacon.jpg"),
                "allen1999": str(sample_dir / "allen1999-bacon.jpg"),
                "rlgh3": str(sample_dir / "rlgh3-bacon.jpg"),
            }
            image_path = sample_map.get(sample_key.lower())

        if base64_data:
            if "," in base64_data:
                base64_data = base64_data.split(",", 1)[1]
            raw_bytes = base64.b64decode(base64_data)
            self.age_depth_image = Image.open(io.BytesIO(raw_bytes))
            self.age_depth_image_path = None
            self._age_depth_png_bytes = None
        elif image_path and os.path.exists(image_path):
            self.age_depth_image = Image.open(image_path)
            self.age_depth_image_path = os.path.abspath(image_path)
            self._age_depth_png_bytes = None
        else:
            raise JsonRpcError(
                FILE_NOT_FOUND_ERROR, f"Age-depth image not found: {image_path}"
            )

        return {
            "status": "loaded",
            "width": self.age_depth_image.width,
            "height": self.age_depth_image.height,
            "has_model": self.age_depth_model is not None,
        }

    def calibrate_and_extract_age_depth(
        self,
        depth_px: list[float],
        depth_vals: list[float],
        age_px: list[float],
        age_vals: list[float],
        roi_box: tuple[float, float, float, float] | None = None,
        curve_type: str = "median",
        envelope_type: str = "95_hpd",
        depth_unit: str = "cm",
        age_unit: str = "cal yrBP",
        cal_curve: str = "IntCal20",
        notes: str = "",
        depth_range: list[float] | tuple[float, float] | None = None,
        depth_log: bool = False,
        age_log: bool = False,
        exclude_boxes: list[list[float]] | None = None,
        age_increases_downcore: bool | None = None,
        age_is_calendar_year: bool = True,
        rate_columns: list[str] | None = None,
        curve_channel: str = "auto",
        calib_markers: list[dict[str, Any]] | None = None,
        axis_orientation: str = "x_age_y_depth",
    ) -> dict[str, Any]:
        """Extracts age-depth curves and the 95% confidence envelope with inspection data."""
        if self.age_depth_image is None:
            raise JsonRpcError(
                STATE_ERROR,
                "No age-depth diagram is loaded in this session. Load the figure first "
                "(agedepth.loadModelDiagram) before calibrating and extracting.",
            )

        calibrator = AgeDepthAxisCalibrator(
            depth_px=depth_px,
            depth_vals=depth_vals,
            age_px=age_px,
            age_vals=age_vals,
            depth_unit=depth_unit,
            age_unit=age_unit,
            depth_log=depth_log,
            age_log=age_log,
        )

        # Rectangular eraser regions supplied by the UI, rasterised into a boolean mask.
        exclude_mask = None
        if exclude_boxes:
            img_w, img_h = self.age_depth_image.size
            exclude_mask = np.zeros((img_h, img_w), dtype=bool)
            for box in exclude_boxes:
                if len(box) != 4:
                    continue
                bx0, by0, bx1, by1 = (int(round(v)) for v in box)
                lo_x, hi_x = sorted((max(0, min(img_w, bx0)), max(0, min(img_w, bx1))))
                lo_y, hi_y = sorted((max(0, min(img_h, by0)), max(0, min(img_h, by1))))
                exclude_mask[lo_y:hi_y, lo_x:hi_x] = True

        model = extract_age_depth_model(
            self.age_depth_image,
            calibrator=calibrator,
            roi_box=roi_box,
            curve_type=curve_type,
            envelope_type=envelope_type,
            cal_curve=cal_curve,
            notes=notes,
            depth_range=depth_range,
            exclude_mask=exclude_mask,
            age_increases_downcore=age_increases_downcore,
            curve_channel=curve_channel,
            axis_orientation=axis_orientation,
        )
        self.age_depth_model = model
        self.age_depth_is_calendar_year = bool(age_is_calendar_year)
        self.age_depth_calib_state = {
            "depth_px": [float(v) for v in depth_px],
            "depth_vals": [float(v) for v in depth_vals],
            "age_px": [float(v) for v in age_px],
            "age_vals": [float(v) for v in age_vals],
            "depth_unit": depth_unit,
            "age_unit": age_unit,
            "cal_curve": cal_curve,
            "depth_range": list(depth_range) if depth_range else None,
            "depth_log": bool(depth_log),
            "age_log": bool(age_log),
            "exclude_boxes": [list(b) for b in (exclude_boxes or [])],
            "calib_markers": [dict(m) for m in calib_markers]
            if calib_markers
            else None,
            "axis_orientation": axis_orientation,
            "notes": notes,
        }
        self.age_depth_rate_columns = [
            c for c in (rate_columns or []) if c in AGE_DEPTH_RATE_COLUMNS
        ]

        # Harmonize with current pollen sample depths if available. When the diagram's Y
        # axis is declared as age, this is also where the model is inverted to recover
        # those samples' depths.
        sample_depths, depth_provenance = self.sample_depths_for_model(model)
        mapped_samples = model.predict_age(sample_depths) if sample_depths else None
        if mapped_samples:
            _fill_known_sample_ages(mapped_samples, depth_provenance)
            mapped_samples["depth_provenance"] = depth_provenance
            self._attach_horizon_ids(mapped_samples)

        ensemble_info = None
        if sample_depths and not age_is_calendar_year:
            ensemble_info = {
                "skipped": True,
                "reason": "AGEDEPTH_UNCALIBRATED_14C",
                "message": (
                    "The age axis is uncalibrated 14C, not a calendar timescale. "
                    "Calibrate the dates first; no age ensemble was generated."
                ),
            }
        elif sample_depths:
            model_tag = (
                "Bacon"
                if "bacon" in notes.lower()
                or "bacon" in (self.age_depth_image_path or "").lower()
                else "AgeModel"
            )
            ensemble_table = model.generate_age_ensemble(
                sample_depths=sample_depths,
                n_ensembles=1000,
                name=f"{model_tag}_Ensemble_1000",
                return_diagnostics=True,
            )
            self.ensemble_tables = [
                t
                for t in self.ensemble_tables
                if t.get("name") != ensemble_table["name"]
            ]
            self.ensemble_tables.append(ensemble_table)
            diagnostics = ensemble_table.get("diagnostics", {})
            ensemble_info = {
                "name": ensemble_table["name"],
                "columns_count": len(ensemble_table["columns"]),
                "rows_count": len(ensemble_table["data"]),
                "diagnostics": diagnostics,
            }
            if isinstance(mapped_samples, dict) and diagnostics.get("rate"):
                mapped_samples["rate"] = diagnostics["rate"]

        if mapped_samples and mapped_samples.get("depths"):
            calib_year_ages = mapped_samples.get("age_est", [])

            def _to_px(fn: Any, val: Any) -> float | None:
                if val is None:
                    return None
                try:
                    v = float(val)
                    if not math.isfinite(v):
                        return None
                    px = fn(v)
                    if px is None:
                        return None
                    f_px = float(px)
                    return round(f_px, 1) if math.isfinite(f_px) else None
                except (TypeError, ValueError, ZeroDivisionError):
                    return None

            if axis_orientation == "x_depth_y_age":
                mapped_samples["px_x_curve"] = [
                    _to_px(calibrator.depth2px, d) for d in mapped_samples["depths"]
                ]
                mapped_samples["px_y"] = [
                    _to_px(calibrator.age2px, a) for a in calib_year_ages
                ]
            else:
                mapped_samples["px_y"] = [
                    _to_px(calibrator.depth2px, d) for d in mapped_samples["depths"]
                ]
                mapped_samples["px_x_curve"] = [
                    _to_px(calibrator.age2px, a) for a in calib_year_ages
                ]
            # Attach the windowed regression rate with its standard error. The pointwise
            # derivative already present in ``rate`` has no uncertainty and lapses to null
            # wherever isotonic pooling flattened the curve; this is the estimate a user can
            # actually report. Failure is surfaced, not silently skipped: a missing error bar
            # is a different claim from "the error bar is zero".
            try:
                mapped_samples["sedimentation"] = model.estimate_sedimentation_rate(
                    mapped_samples["depths"]
                )
            except ValueError as exc:
                mapped_samples["sedimentation"] = {
                    "error": str(exc),
                    "sed_rate": [],
                    "sed_rate_se": [],
                }

        return {
            "status": "extracted",
            "inspection": model.to_inspection_data(),
            "mapped_samples": mapped_samples,
            "generated_ensemble": ensemble_info,
        }

    def get_age_depth_inspection(self) -> dict[str, Any]:
        """Returns current age-depth model visual inspection data and metadata."""
        if (
            self.age_depth_model is None
            and getattr(self, "age_depth_image", None) is None
        ):
            return {"has_model": False, "has_image": False}
        mapped_samples = None
        if self.age_depth_model is not None:
            sample_depths, depth_provenance = self.sample_depths_for_model(
                self.age_depth_model
            )
            if sample_depths:
                mapped_samples = self.age_depth_model.predict_age(sample_depths)
                if mapped_samples:
                    _fill_known_sample_ages(mapped_samples, depth_provenance)
                    mapped_samples["depth_provenance"] = depth_provenance
                    self._attach_horizon_ids(mapped_samples)
                    try:
                        mapped_samples["sedimentation"] = (
                            self.age_depth_model.estimate_sedimentation_rate(
                                mapped_samples["depths"]
                            )
                        )
                    except Exception:
                        pass

        return {
            "has_model": self.age_depth_model is not None,
            "has_image": getattr(self, "age_depth_image", None) is not None,
            "image_width": self.age_depth_image.width
            if getattr(self, "age_depth_image", None)
            else 0,
            "image_height": self.age_depth_image.height
            if getattr(self, "age_depth_image", None)
            else 0,
            "calib_state": getattr(self, "age_depth_calib_state", None),
            "inspection": (
                self.age_depth_model.to_inspection_data()
                if self.age_depth_model is not None
                else None
            ),
            "mapped_samples": mapped_samples,
        }

    def update_age_depth_model(
        self,
        depths: list[float],
        ages: list[float],
        age_lower: list[float] | None = None,
        age_upper: list[float] | None = None,
        age_min: list[float] | None = None,
        age_max: list[float] | None = None,
        metadata: dict[str, Any] | None = None,
        calib_state: dict[str, Any] | None = None,
        control_points: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Updates the session age-depth model from user-edited tabular or manual data."""
        if len(depths) < 2 or len(ages) < 2:
            raise JsonRpcError(
                INVALID_PARAMS,
                "Age-depth model requires at least 2 depth-age pairs.",
            )
        if len(depths) != len(ages):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"Depths count ({len(depths)}) does not match ages count ({len(ages)}).",
            )
        eff_lower = age_lower if age_lower is not None else age_min
        eff_upper = age_upper if age_upper is not None else age_max
        if eff_lower is not None and len(eff_lower) != len(depths):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"age_lower count ({len(eff_lower)}) does not match depths count ({len(depths)}).",
            )
        if eff_upper is not None and len(eff_upper) != len(depths):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"age_upper count ({len(eff_upper)}) does not match depths count ({len(depths)}).",
            )

        depths_arr = np.asarray(depths, dtype=float)
        ages_arr = np.asarray(ages, dtype=float)
        s_idx = np.argsort(depths_arr)

        sorted_depths = depths_arr[s_idx]
        sorted_ages = ages_arr[s_idx]
        sorted_lower = (
            np.asarray(eff_lower, dtype=float)[s_idx] if eff_lower is not None else None
        )
        sorted_upper = (
            np.asarray(eff_upper, dtype=float)[s_idx] if eff_upper is not None else None
        )

        prev_insp = (
            self.age_depth_model.to_inspection_data()
            if self.age_depth_model is not None
            else {}
        )
        prev_meta = prev_insp.get("metadata", {})
        meta = metadata or {}
        curve_type = meta.get("curve_type", prev_meta.get("curve_type", "mean"))
        envelope_type = meta.get(
            "envelope_type", prev_meta.get("envelope_type", "95_hpd")
        )
        depth_unit = meta.get("depth_unit", prev_meta.get("depth_unit", "cm"))
        age_unit = meta.get("age_unit", prev_meta.get("age_unit", "cal yrBP"))
        cal_curve = meta.get(
            "calibration_curve", prev_meta.get("calibration_curve", "IntCal20")
        )
        notes = meta.get("notes", prev_meta.get("notes", "User edited age-depth table"))

        if isinstance(calib_state, dict) and (
            "depth_px" in calib_state
            and "age_px" in calib_state
            and "depth_vals" in calib_state
            and "age_vals" in calib_state
        ):
            self.age_depth_calib_state = dict(calib_state)

        cs = getattr(self, "age_depth_calib_state", None)
        axis_orientation = meta.get("axis_orientation") or (
            cs.get("axis_orientation") if isinstance(cs, dict) else None
        ) or prev_meta.get("axis_orientation", "x_age_y_depth")

        model = AgeDepthModel(
            depths=sorted_depths,
            ages=sorted_ages,
            age_lower=sorted_lower,
            age_upper=sorted_upper,
            curve_type=curve_type,
            envelope_type=envelope_type,
            depth_unit=depth_unit,
            age_unit=age_unit,
            cal_curve=cal_curve,
            notes=notes,
            axis_orientation=axis_orientation,
            control_points=(
                control_points
                if control_points is not None
                else prev_insp.get("control_points")
            ),
        )

        if (
            cs
            and "depth_px" in cs
            and "age_px" in cs
            and "depth_vals" in cs
            and "age_vals" in cs
        ):
            calibrator = AgeDepthAxisCalibrator(
                depth_px=cs["depth_px"],
                depth_vals=cs["depth_vals"],
                age_px=cs["age_px"],
                age_vals=cs["age_vals"],
                depth_unit=cs.get("depth_unit", depth_unit),
                age_unit=cs.get("age_unit", age_unit),
                depth_log=cs.get("depth_log", False),
                age_log=cs.get("age_log", False),
            )
            if axis_orientation == "x_depth_y_age":
                model.px_x = np.asarray(calibrator.depth2px(sorted_depths), dtype=float)
                model.px_y_curve = np.asarray(
                    calibrator.age2px(sorted_ages), dtype=float
                )
                if sorted_lower is not None:
                    model.px_y_lower = np.asarray(
                        calibrator.age2px(sorted_lower), dtype=float
                    )
                if sorted_upper is not None:
                    model.px_y_upper = np.asarray(
                        calibrator.age2px(sorted_upper), dtype=float
                    )
            else:
                model.px_y = np.asarray(calibrator.depth2px(sorted_depths), dtype=float)
                model.px_x_curve = np.asarray(
                    calibrator.age2px(sorted_ages), dtype=float
                )
                if sorted_lower is not None:
                    model.px_x_lower = np.asarray(
                        calibrator.age2px(sorted_lower), dtype=float
                    )
                if sorted_upper is not None:
                    model.px_x_upper = np.asarray(
                        calibrator.age2px(sorted_upper), dtype=float
                    )

        self.age_depth_model = model

        sample_depths, depth_provenance = self.sample_depths_for_model(model)
        mapped_samples = model.predict_age(sample_depths) if sample_depths else None
        if mapped_samples:
            _fill_known_sample_ages(mapped_samples, depth_provenance)
            mapped_samples["depth_provenance"] = depth_provenance
            self._attach_horizon_ids(mapped_samples)

        return {
            "success": True,
            "inspection": model.to_inspection_data(),
            "mapped_samples": mapped_samples,
        }

    def run_local_bacon(
        self,
        dates: list[dict[str, Any]],
        core_name: str = "MyCore",
        thickness: float = 5.0,
        cc: int = 1,
        hiatus_depths: list[float] | None = None,
        slumps: list[tuple[float, float]] | None = None,
        d_r: float | None = None,
        d_std: float | None = None,
        depth_min: float = 0.0,
        depth_max: float = 150.0,
        depth_step: float = 1.0,
    ) -> dict[str, Any]:
        """Runs native local Rscript rbacon simulation and updates current session age-depth model."""
        rscript_path = (self.config.get("rscript_path") or "").strip() or None
        res = run_local_bacon_func(
            dates=dates,
            core_name=core_name,
            thickness=thickness,
            cc=cc,
            hiatus_depths=hiatus_depths,
            slumps=slumps,
            d_r=d_r,
            d_std=d_std,
            depth_min=depth_min,
            depth_max=depth_max,
            depth_step=depth_step,
            explicit_rscript=rscript_path,
        )
        if res.get("success"):
            depths = res.get("depths", [])
            ages = res.get("ages", [])
            age_lower = res.get("age_lower", res.get("age_min", []))
            age_upper = res.get("age_upper", res.get("age_max", []))
            model = AgeDepthModel(
                depths=depths,
                ages=ages,
                age_lower=age_lower,
                age_upper=age_upper,
                curve_type="mean",
                envelope_type="95_hpd",
                depth_unit="cm",
                age_unit="cal yrBP",
                cal_curve="IntCal20" if cc == 1 else f"cc_{cc}",
                notes="Generated by native R rbacon MCMC simulation (mean curve)",
            )
            self.age_depth_model = model

            # This path keeps its historical priority (explicit depth grid first) rather
            # than unifying with the extraction path: changing it would silently alter
            # which horizons a Bacon run reports, which is outside this change.
            axis = getattr(self, "primary_axis", "depth") or "depth"
            depth_provenance: dict[str, Any] = {
                "primary_axis": "depth",
                "depth_source": "explicit depth grid" if self.depth_grid else "none",
            }
            sample_depths: list[float] = []
            if self.depth_grid:
                if axis == "age":
                    # An age-axis grid holds ages, so the model has to invert them first;
                    # feeding the grid through as depths would put every sample at a
                    # wrong-but-plausible position with no error to notice.
                    inverse = model.predict_depth([float(d) for d in self.depth_grid])
                    sample_depths = [round(float(d), 2) for d in inverse["depth_est"]]
                    depth_provenance = {
                        "primary_axis": "age",
                        "depth_source": (
                            "sample grid read as age; depths inverted from the model"
                        ),
                        "inverse_extrapolated_count": int(sum(inverse["extrapolated"])),
                        "observed_age_range": inverse["observed_age_range"],
                    }
                else:
                    sample_depths = [round(float(d), 2) for d in self.depth_grid]
            elif self.column_points and self.is_calibrated and self.y_scale:
                # Same Y-axis semantics as the extraction path: with the axis declared as
                # age, the model is inverted to recover the samples' depths.
                sample_depths, depth_provenance = self.sample_depths_for_model(model)

            mapped_samples = model.predict_age(sample_depths) if sample_depths else None
            if mapped_samples:
                mapped_samples["depth_provenance"] = depth_provenance
                self._attach_horizon_ids(mapped_samples)
            res["inspection"] = model.to_inspection_data()
            res["mapped_samples"] = mapped_samples

            if sample_depths:
                ens_table = model.generate_age_ensemble(
                    sample_depths=sample_depths,
                    n_ensembles=1000,
                    name="Bacon_Native_Ensemble_1000",
                )
                self.ensemble_tables = [
                    t
                    for t in self.ensemble_tables
                    if t.get("name") != ens_table["name"]
                ]
                self.ensemble_tables.append(ens_table)
                res["generated_ensemble"] = {
                    "name": ens_table["name"],
                    "columns_count": len(ens_table["columns"]),
                    "rows_count": len(ens_table["data"]),
                }

        return res

    def export_bacon_package(
        self,
        dates: list[dict[str, Any]],
        core_name: str = "MyCore",
        thickness: float = 5.0,
        cc: int = 1,
        hiatus_depths: list[float] | None = None,
        hiatus_max: float | None = None,
        slumps: list | None = None,
        d_r: float | None = None,
        d_std: float | None = None,
    ) -> dict[str, Any]:
        """Exports standard Bacon project package (core.csv + run_core.R + depths.txt in zip)."""
        if not dates:
            raise JsonRpcError(
                INVALID_PARAMS,
                "导出 Bacon 标准工程包至少需要一条测年数据。",
            )
        sample_depths, _ = (
            self.sample_depths_for_model(self.age_depth_model)
            if self.age_depth_model is not None
            else (None, {})
        )
        return export_bacon_package_func(
            dates=dates,
            core_name=core_name,
            thickness=thickness,
            cc=cc,
            sample_depths=sample_depths,
            hiatus_depths=hiatus_depths,
            hiatus_max=hiatus_max,
            slumps=slumps,
            d_r=d_r,
            d_std=d_std,
        )

    def sync_to_samples(
        self,
        mapped_samples: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Writes current age-depth model predictions (mean age, 95% CI) back to Step 7 sample horizons."""
        if not hasattr(self, "samples") or self.samples is None:
            self._init_samples()

        if self.age_depth_model is None and not mapped_samples:
            raise JsonRpcError(
                STATE_ERROR,
                "当前工程没有可用的年代-深度模型，无法回写年代至采样层位。",
            )

        def _as_float(value: Any) -> float | None:
            """把表格回传的值转成有限浮点；`None`/空串/非数/NaN/inf 一律返回 None。

            不能直接 `float(v)`：结果表里未被模型覆盖的层位、或用户清空的格子会以
            `None` 回传，`float(None)` 会把**整批**回写打成 -32603 内部错误（issue #207）。
            """
            if value is None:
                return None
            if isinstance(value, str) and not value.strip():
                return None
            try:
                parsed = float(value)
            except (TypeError, ValueError):
                return None
            return parsed if math.isfinite(parsed) else None

        def _skip_list(values: Any) -> list[float | None] | None:
            return [_as_float(v) for v in values] if values else None

        # If user passed custom mapped_samples from result table, use them directly
        if mapped_samples and "depths" in mapped_samples and "age_est" in mapped_samples:
            m_depths = [_as_float(d) for d in mapped_samples["depths"]]
            m_ages = [_as_float(a) for a in mapped_samples["age_est"]]
            raw_hids = mapped_samples.get("horizon_id") or []
            m_hids = [str(h).strip() if h is not None else "" for h in raw_hids]
            m_lower = _skip_list(
                mapped_samples.get("age_lower")
                or mapped_samples.get("age_min")
                or None
            )
            m_upper = _skip_list(
                mapped_samples.get("age_upper")
                or mapped_samples.get("age_max")
                or None
            )
            n_depths = len(m_depths)
            for fname, arr in (
                ("age_est", m_ages),
                ("age_lower", m_lower),
                ("age_upper", m_upper),
                ("horizon_id", raw_hids if raw_hids else None),
            ):
                if arr is not None and len(arr) != n_depths:
                    missing = list(range(len(arr), n_depths))
                    raise JsonRpcError(
                        INVALID_PARAMS,
                        f"mapped_samples.{fname} 长度 ({len(arr)}) 与 depths 长度 ({n_depths}) 不一致，"
                        f"缺少索引：{missing}。",
                        {
                            "field": fname,
                            "expected": n_depths,
                            "actual": len(arr),
                            "missing_indices": missing,
                        },
                    )
            # 缺 depth 或 age 的行不能凭空补：如实跳过并回报行号（1-based），
            # 让用户知道"哪几行没被回写"，而不是整批失败或静默少写。
            skipped_rows: list[int] = []
            axis = getattr(self, "primary_axis", "depth") or "depth"
            has_explicit_hids = bool(m_hids) and any(bool(h) for h in m_hids)

            def _build_new_sample(idx: int, md: float, age_i: float, hid: str) -> dict[str, Any]:
                y_val = age_i if axis == "age" else md
                calc_px = self._row_px_for_depth(y_val)
                if calc_px is None and self.samples:
                    if axis == "age":
                        matched = min(
                            self.samples,
                            key=lambda s: abs(float(s.get("age_est") or s.get("depth", 0)) - age_i),
                        )
                        calc_px = float(matched.get("row_px", 0))
                    else:
                        matched = min(
                            self.samples,
                            key=lambda s: abs(float(s.get("depth", 0)) - md),
                        )
                        if abs(float(matched.get("depth", 0)) - md) < 1.0:
                            calc_px = float(matched.get("row_px", 0))
                s_dict: dict[str, Any] = {
                    "horizon_id": hid or f"H{idx + 1:04d}",
                    "row_px": int(round(calc_px)) if calc_px is not None else 0,
                    "depth": y_val if axis == "age" else md,
                    "depth_est": md if axis == "age" else None,
                    "source": "manual",
                    "age_est": age_i,
                }
                if m_lower and idx < len(m_lower) and m_lower[idx] is not None:
                    s_dict["age_lower"] = m_lower[idx]
                if m_upper and idx < len(m_upper) and m_upper[idx] is not None:
                    s_dict["age_upper"] = m_upper[idx]
                return s_dict

            written_count = 0
            if has_explicit_hids:
                merged: list[dict[str, Any]] = [dict(s) for s in (self.samples or [])]
                hid_to_pos = {
                    str(s.get("horizon_id") or "").strip(): pos
                    for pos, s in enumerate(merged)
                    if str(s.get("horizon_id") or "").strip()
                }
                for i, md in enumerate(m_depths):
                    age_i = m_ages[i] if i < len(m_ages) else None
                    if md is None or age_i is None:
                        skipped_rows.append(i + 1)
                        continue
                    hid = m_hids[i]
                    if hid and hid in hid_to_pos:
                        target = merged[hid_to_pos[hid]]
                        target["age_est"] = age_i
                        if axis == "age":
                            target["depth"] = age_i
                            target["depth_est"] = md
                        elif target.get("depth") is None:
                            target["depth"] = md
                        if m_lower and i < len(m_lower) and m_lower[i] is not None:
                            target["age_lower"] = m_lower[i]
                        if m_upper and i < len(m_upper) and m_upper[i] is not None:
                            target["age_upper"] = m_upper[i]
                    else:
                        new_item = _build_new_sample(i, md, age_i, hid)
                        if new_item.get("horizon_id"):
                            hid_to_pos[str(new_item["horizon_id"])] = len(merged)
                        merged.append(new_item)
                    written_count += 1
                result = self.samples_set(merged, source="manual")
                join_mode = "horizon_id"
                join_note = None
            else:
                new_samples = []
                for i, md in enumerate(m_depths):
                    age_i = m_ages[i] if i < len(m_ages) else None
                    if md is None or age_i is None:
                        skipped_rows.append(i + 1)
                        continue
                    new_samples.append(_build_new_sample(i, md, age_i, f"H{i + 1:04d}"))
                    written_count += 1
                result = self.samples_set(new_samples, source="manual")
                join_mode = "index_new_batch"
                join_note = "未传入 horizon_id，已按数组下标整批新建层位并顺序编号。"

            if isinstance(result, dict):
                result["join_mode"] = join_mode
                if join_note:
                    result["join_note"] = join_note
            if skipped_rows:
                if not isinstance(result, dict):
                    result = {"result": result}
                result["skipped_rows"] = skipped_rows
                result["warning"] = (
                    f"{len(skipped_rows)} 个样品缺少 depth 或 age，未回写（行 "
                    + "、".join(str(r) for r in skipped_rows[:20])
                    + ("…" if len(skipped_rows) > 20 else "")
                    + "）；其余 "
                    + str(written_count)
                    + " 个已回写。"
                )
            return result

        # Otherwise evaluate from self.age_depth_model
        if self.samples and self.age_depth_model is not None:
            axis = getattr(self, "primary_axis", "depth") or "depth"
            if axis == "age":
                sample_ages = []
                for s in self.samples:
                    a = s.get("age_est")
                    if a is None and "row_px" in s:
                        a = self._depth_for_row_px(s["row_px"])
                    if a is not None:
                        sample_ages.append(float(a))
                if sample_ages:
                    inv = self.age_depth_model.predict_depth(sample_ages)
                    pred = self.age_depth_model.predict_age(inv["depth_est"])
                    new_samples = []
                    for s, d_est, a_val, lo, up in zip(
                        self.samples,
                        inv["depth_est"],
                        sample_ages,
                        pred.get("age_lower", pred.get("age_min", [])),
                        pred.get("age_upper", pred.get("age_max", [])),
                    ):
                        s_copy = dict(s)
                        s_copy["depth"] = round(float(a_val), 2)
                        s_copy["depth_est"] = round(float(d_est), 2)
                        s_copy["age_est"] = round(float(a_val), 2)
                        s_copy["age_lower"] = lo
                        s_copy["age_upper"] = up
                        new_samples.append(s_copy)
                    return self.samples_set(new_samples, source="manual")
            else:
                sample_depths = []
                for s in self.samples:
                    d = s.get("depth")
                    if d is None and "row_px" in s:
                        d = self._depth_for_row_px(s["row_px"])
                    if d is not None:
                        sample_depths.append(float(d))
                if sample_depths:
                    pred = self.age_depth_model.predict_age(sample_depths)
                    new_samples = []
                    for s, est, lo, up in zip(
                        self.samples,
                        pred["age_est"],
                        pred.get("age_lower", pred.get("age_min", [])),
                        pred.get("age_upper", pred.get("age_max", [])),
                    ):
                        s_copy = dict(s)
                        s_copy["age_est"] = est
                        s_copy["age_lower"] = lo
                        s_copy["age_upper"] = up
                        new_samples.append(s_copy)
                    return self.samples_set(new_samples, source="manual")

        return {"samples": self.samples, "count": len(self.samples)}

    def run_age_modeling(
        self,
        dates: list[dict[str, Any]],
        core_name: str = "MyCore",
        thickness: float = 5.0,
        cc: int = 1,
        hiatus_depths: list[float] | None = None,
        slumps: list[tuple[float, float]] | None = None,
        d_r: float | None = None,
        d_std: float | None = None,
        depth_min: float = 0.0,
        depth_max: float = 150.0,
        depth_step: float = 1.0,
    ) -> dict[str, Any]:
        """Workflow matching execution hierarchy."""
        r_env = check_local_r_environment()
        if r_env.get("has_r") and r_env.get("has_rbacon"):
            return self.run_local_bacon(
                dates=dates,
                core_name=core_name,
                thickness=thickness,
                cc=cc,
                hiatus_depths=hiatus_depths,
                slumps=slumps,
                d_r=d_r,
                d_std=d_std,
                depth_min=depth_min,
                depth_max=depth_max,
                depth_step=depth_step,
            )

        status = component_manager.get_status("age-modeling")
        if status.get("is_installed"):
            return {
                "success": True,
                "backend": "webr",
                "code": "AGEDEPTH_WEBR_READY",
                "message": "WebR add-on is installed; computation runs in-browser via WASM.",
                "component_status": status,
            }

        return {
            "success": False,
            "need_installation": True,
            "has_local_r": r_env.get("has_r", False),
            "has_rbacon": False,
            "r_version": r_env.get("r_version"),
            "component_status": status,
            "code": "AGEDEPTH_NO_RBACON",
            "message": (
                "Local rbacon was not detected and the WebR add-on is not installed. "
                "Download the ~40MB add-on, or run install.packages('rbacon')."
            ),
        }

    def generate_age_ensemble(
        self,
        n_ensembles: int = 1000,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Generates native Age Ensemble Table from the current age-depth model and mounts it into session."""
        if self.age_depth_model is None:
            raise JsonRpcError(
                CALIBRATION_ERROR, "No age-depth model extracted in current session."
            )

        # The fallback here stays "every model horizon" (not the thinned sample used by
        # extraction): an explicit ensemble request should cover the whole curve.
        if self.column_points and self.is_calibrated and self.y_scale:
            sample_depths, _depth_provenance = self.sample_depths_for_model(
                self.age_depth_model
            )
        elif self.depth_grid:
            # An age-axis grid holds ages, so the model has to invert them; feeding the
            # grid through as depths would report every horizon at a wrong-but-plausible
            # level. Deliberately not routed through ``sample_depths_for_model``: that
            # helper thins the fallback branch, and an explicit ensemble request must
            # still cover the whole curve here.
            axis = getattr(self, "primary_axis", "depth") or "depth"
            if axis == "age":
                inverse = self.age_depth_model.predict_depth(
                    [float(d) for d in self.depth_grid]
                )
                sample_depths = [float(d) for d in inverse["depth_est"]]
            else:
                sample_depths = self.depth_grid
        else:
            sample_depths = self.age_depth_model.depths.tolist()

        table_name = name or "age_ensemble"
        table = self.age_depth_model.generate_age_ensemble(
            sample_depths=sample_depths,
            n_ensembles=n_ensembles,
            name=table_name,
        )

        self.ensemble_tables = [
            t for t in self.ensemble_tables if t.get("name") != table_name
        ]
        self.ensemble_tables.append(table)

        return {
            "success": True,
            "table_name": table_name,
            "columns": table["columns"][:5]
            + [f"... (+{len(table['columns']) - 5} cols)"],
            "rows_count": len(table["data"]),
            "total_ensembles": len(self.ensemble_tables),
        }


AgeDepthMixin = AgeDepthSessionMixin
