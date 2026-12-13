"""Single source of truth for column X-axis scale resolution and pixel-to-value conversion.

Unifies all backend conversion paths (CSV/Parquet export, XLSX/LiPD/TAR multi-ROI export,
depth-grid extraction, QA summary, and diagram payload) so the same column and same
calibration produce identical scientific values everywhere.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterator, Sequence

from ..calibration import LinearCalibration, LogCalibration
from ..protocol import CALIBRATION_ERROR, INVALID_PARAMS, JsonRpcError

__all__ = [
    "SCALE_TYPES",
    "ColumnScale",
    "column_matches_calib_mark",
    "normalize_scale_type",
    "recalculate_group_slope_from_calib_mark",
    "resolve_column_scale",
]

#: The only two X-scale types.
#:
#: 历史断点：``scale_type`` 在写入端（``session_parts/xticks.py``）原样落盘，而这里只判
#: ``== "log"``，因此 ``"LOG"`` / ``"log10"`` / ``"sqrt"`` 一律落进线性桶 —— 表面上是
#: 一条正常的读数，实际换了公式，下游无法分辨（与 P-04 同一种失效型，只低一层）。
SCALE_TYPES: tuple[str, str] = ("linear", "log")


#: 轴线粗的兜底值（列级与组级都没设时用）。单位 px。
#:
#: 为什么是 2 而不是 5：5 是"轴线看起来有多粗"的直觉值，而这条兜底真正要回答的是
#: **0 点该放在列左缘右边几个像素**。实测四张图（S1 / Gahai / beginner / fig3）的
#: 轴线核心 1~4px，其中"未写轴粗"的工程（`output/zhou_2024_gahai`）实际放大原点在
#: `startX + 1`；兜底 5 会把 0 点推右 4px，`inner_dist` 被压到 1~2px，
#: `(outer−z0)/(inner−z0)` 从 4.18 涨到 12.5，`FLAG_EXAGG_RATIO` 483 行里误报 449。
#: 换句话说兜底值偏大时，**错的是零点的锚、不是曲线**，而误差会以放大倍率的形状
#: 出现在比值上。取 2 = 「轴线细（1~2px）+ 留 1px 抗锯齿余量」，是"量不出时最不坏"的猜测。
DEFAULT_AXIS_STROKE_PX = 2.0


def resolve_axis_stroke(
    col: dict[str, Any] | None, group: dict[str, Any] | None
) -> float:
    """轴线粗解析：**列级覆盖 > 组级初值 > 缺省 2**（ARCHITECTURE §6.4）。

    组的 `axis_stroke_px` 是初值（分列时 `measure_axis_stroke` 实测中位数，或用户在手填）；
    列的 `axis_stroke_px` 只放**用户显式覆盖** —— 分列从不写它，所以它一旦存在就是人填的值，
    重新分列也不会被冲掉。逐列差异是真实存在的（实测 beginner 3/5/5/5、fig3 1~2px），
    组级单值会让少数列的 0 点偏 1~2px。

    非法值（0 / 负数 / 非数值）一律视为"未覆盖"，回落组值，绝不静默取 0：
    那会把绿线压到列左缘上，读数整体偏小一个轴粗。
    """
    raw_col = (col or {}).get("axis_stroke_px")
    try:
        col_stroke = float(raw_col) if raw_col is not None else None
    except (TypeError, ValueError):
        col_stroke = None
    # 0 合法：0 点落在列左缘（绿线与红线重合）。负数/非数值才算未覆盖。
    if col_stroke is not None and col_stroke >= 0:
        return col_stroke
    raw_group = (group or {}).get("axis_stroke_px")
    try:
        group_stroke = float(raw_group) if raw_group is not None else None
    except (TypeError, ValueError):
        group_stroke = None
    if group_stroke is not None and group_stroke >= 0:
        return group_stroke
    return DEFAULT_AXIS_STROKE_PX


def resolve_zero_value(group: dict[str, Any] | None) -> float:
    """Return group-level 0-line baseline value (defaults to 0.0)."""
    raw = (group or {}).get("zero_value")
    if raw is None or isinstance(raw, bool):
        return 0.0
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return val if math.isfinite(val) else 0.0


def is_counts_unit(unit: Any) -> bool:
    """Return True if unit represents discrete counts (rounded to integer on export)."""
    return str(unit or "").strip().lower() in ("counts", "count")


def allows_negative_values(unit: Any, val0: float = 0.0, val1: float = 0.0) -> bool:
    """Return True if the column scale allows negative scientific values."""
    u = str(unit or "").strip().lower()
    if u in ("±num.", "±num", "z-score", "zscore"):
        return True
    return val0 < 0.0 or val1 < 0.0


def column_matches_calib_mark(
    col: dict[str, Any], col_index: int, calib_mark: dict[str, Any]
) -> bool:
    """Return True if *col* is the column referenced by *calib_mark.col_id*."""
    cm_col_id = calib_mark.get("col_id")
    if isinstance(cm_col_id, str) and cm_col_id:
        if col.get("id") == cm_col_id:
            return True
        if col.get("col_index") is not None and f"col_{col['col_index']}" == cm_col_id:
            return True
        if f"col_{col_index}" == cm_col_id or f"col-{col_index}" == cm_col_id:
            return True
    return False


def _col_bounds(col: dict[str, Any]) -> tuple[float | None, float | None]:
    raw_start = col.get("startX", col.get("start"))
    raw_end = col.get("endX", col.get("end"))
    try:
        start = float(raw_start) if raw_start is not None else None
    except (TypeError, ValueError):
        start = None
    try:
        end = float(raw_end) if raw_end is not None else None
    except (TypeError, ValueError):
        end = None
    if start is not None and not math.isfinite(start):
        start = None
    if end is not None and not math.isfinite(end):
        end = None
    return start, end


def recalculate_group_slope_from_calib_mark(
    group: dict[str, Any],
    columns: Sequence[tuple[int, dict[str, Any]] | dict[str, Any]] | None = None,
    *,
    old_group_stroke: float | None = None,
    calib_col_override: dict[str, Any] | None = None,
) -> bool:
    """Recompute ``group['value_per_px']`` and ``group['calib_mark']['dist']`` from the persisted tick anchor.

    When ``axis_stroke_px`` changes, the column 0-point shifts to ``start + new_stroke``, while
    the physical tick mark pixel ``calib_mark['px']`` and its reading remain fixed. Keeping those
    two physical facts invariant means the new pixel distance is ``px - (start + new_stroke)`` and
    ``value_per_px = reading / new_dist``.
    """
    calib_mark = group.get("calib_mark")
    if not isinstance(calib_mark, dict):
        return False

    try:
        px = float(calib_mark.get("px"))  # type: ignore[arg-type]
        reading = float(calib_mark.get("reading"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(px) and math.isfinite(reading)) or reading == 0.0:
        return False

    calib_col: dict[str, Any] | None = calib_col_override
    if calib_col is None and columns:
        normalized_cols: list[tuple[int, dict[str, Any]]] = [
            item if isinstance(item, tuple) else (idx, item)
            for idx, item in enumerate(columns)
        ]
        for idx, col in normalized_cols:
            if column_matches_calib_mark(col, idx, calib_mark):
                calib_col = col
                break
        if calib_col is None:
            for _idx, col in normalized_cols:
                c_start, c_end = _col_bounds(col)
                if c_start is not None and c_end is not None and c_start <= px <= c_end:
                    calib_col = col
                    break

    new_dist: float | None = None
    if calib_col is not None:
        c_start, _ = _col_bounds(calib_col)
        if c_start is not None:
            new_stroke = resolve_axis_stroke(calib_col, group)
            new_dist = px - (c_start + new_stroke)

    if new_dist is None and old_group_stroke is not None:
        try:
            old_dist = float(calib_mark.get("dist"))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            old_dist = math.nan
        if math.isfinite(old_dist):
            new_stroke = resolve_axis_stroke(None, group)
            new_dist = old_dist - (new_stroke - old_group_stroke)

    if new_dist is None or not math.isfinite(new_dist) or new_dist <= 0.0:
        return False

    zero_val = resolve_zero_value(group)
    group["value_per_px"] = (reading - zero_val) / new_dist
    group["calib_mark"] = {**calib_mark, "dist": new_dist}
    return True


def normalize_scale_type(scale_type: Any) -> str:
    """Validate and canonicalise an X-scale type.

    Case and surrounding whitespace are normalised（``" LOG "`` → ``"log"``，无歧义）；
    未知取值抛 ``INVALID_PARAMS``，**不静默当线性**：两个分支用同一批像素算出不同的数，
    界面上却看不出区别，静默兜底等于交付一个没人能察觉的错值。
    """
    key = str(scale_type or "linear").strip().lower()
    if key not in SCALE_TYPES:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"未知的 X 轴标度类型 {scale_type!r}：只支持 {' / '.join(SCALE_TYPES)}。",
        )
    return key


@dataclass(frozen=True)
class ColumnScale:
    """Resolved X-axis calibration and display metadata for a single column."""

    abs_px0: float
    val0: float
    abs_px1: float
    val1: float
    unit: str
    plot_type: str
    scale_type: str
    exaggeration_mult: float | None
    calibrated: bool
    source: str  # "group_slope" | "x_ticks" | "legacy" | "x_scales" | "default"
    #: 0 点可疑：abs_px0 落在列左缘与 0 点之间（比 0 点更靠左）。
    #: 只有 x_ticks 分支可能出现——它直接采信写入方给的像素，而 0 点的定义是
    #: 列左缘 + 轴粗；若写入方把列左缘当 0 点写进 x_ticks[0].px，读数会整体偏大
    #: 轴粗 x 斜率。下游据此提示/拒绝，而不是静默给出偏大的数。
    origin_suspect: bool = False
    exagg_style: str = "line"

    def __post_init__(self) -> None:
        """构造时一次性归一化，使下游只需面对两个已知取值。

        `ColumnScale` 是冻结的，所以用 ``object.__setattr__`` 写回；这样
        ``px_to_value`` 里的 ``else`` 分支恒等于线性，不再可能悄悄兜住第三个值。
        """
        object.__setattr__(self, "scale_type", normalize_scale_type(self.scale_type))
        style = str(getattr(self, "exagg_style", "line") or "line").lower()
        if style not in ("line", "area"):
            style = "line"
        object.__setattr__(self, "exagg_style", style)

    def __iter__(self) -> Iterator[Any]:
        """Support tuple unpacking; field order is the yield order below."""
        yield self.abs_px0
        yield self.val0
        yield self.abs_px1
        yield self.val1
        yield self.unit
        yield self.plot_type
        yield self.scale_type
        yield self.exaggeration_mult
        yield self.calibrated
        yield self.source

    @property
    def declared_max(self) -> float:
        """Maximum declared value across the two tick endpoints when calibrated."""
        return max(self.val0, self.val1) if self.calibrated else 0.0

    def px_to_value(
        self,
        raw_x: float,
        *,
        baseline_px: float | None = None,
        strict: bool = False,
        apply_exaggeration: bool = True,
        col_name: str = "column",
        ndigits: int | None = 4,
        require_calibrated: bool = True,
        is_1x: bool = False,
    ) -> float:
        """Convert an image X pixel coordinate to scientific abundance/value.

        - Validates log scale constraints first when ``strict=True``;
        - Applies Zero-Abundance rule (``0.0``) when ``raw_x`` sits on ``baseline_px``;
        - Uses ``LogCalibration`` for ``scale_type == 'log'`` and ``LinearCalibration`` otherwise;
        - Divides by ``exaggeration_mult`` when ``apply_exaggeration=True`` and ``exaggeration_mult > 1``.

        **未标定时默认抛错**（``require_calibrated=True``）：没有用户确认的两个端点，
        这个换算只会把分列期写入的 `clamp(0.65×列宽,20,80)` 当成满量程算出一个
        看起来正常的数。实测 diatom benchmark：用这套默认值，全表 MAE 从 0.204
        涨到 4.059（19.9 倍，见 docs/findings/bench-issues/bench-diatom.md D-03）。
        调用方若确实要一个"仅供参考"的粗值，必须显式传 False 并自行标注未标定。
        """
        if require_calibrated and not self.calibrated:
            raise ValueError(
                f"列 {col_name!r} 尚未标定 X 轴刻度（scale source={self.source}），"
                "不能把像素换算成读数。请先在步骤 6 标定该列的刻度端点。"
            )
        span = self.abs_px1 - self.abs_px0

        if self.scale_type == "log":
            try:
                log_calib = LogCalibration(
                    [self.abs_px0, self.abs_px1],
                    [self.val0, self.val1],
                    name=col_name,
                )
            except ValueError as exc:
                if strict:
                    raise JsonRpcError(
                        CALIBRATION_ERROR,
                        f"Invalid log scale calibration for column '{col_name}': {exc}",
                    ) from exc
                log_calib = None
        else:
            log_calib = None

        if baseline_px is not None and abs(raw_x - baseline_px) < 1e-6:
            base_val = float(self.val0)
            if is_counts_unit(self.unit) and ndigits is not None:
                return int(round(base_val))
            return round(base_val, ndigits) if ndigits is not None else base_val

        if abs(span) <= 1e-9:
            val = 0.0
        elif self.scale_type == "log":
            if log_calib is not None:
                val = float(log_calib.px2data(raw_x))
            else:
                val = float(
                    self.val0 + (raw_x - self.abs_px0) / span * (self.val1 - self.val0)
                )
        else:
            try:
                lin_calib = LinearCalibration(
                    [self.abs_px0, self.abs_px1],
                    [self.val0, self.val1],
                    name=col_name,
                )
                val = float(lin_calib.px2data(raw_x))
            except (ValueError, ZeroDivisionError):
                val = float(
                    self.val0 + (raw_x - self.abs_px0) / span * (self.val1 - self.val0)
                )

        if (
            apply_exaggeration
            and not is_1x
            and self.exaggeration_mult is not None
            and self.exaggeration_mult > 1.0
        ):
            val = val / self.exaggeration_mult

        if allows_negative_values(self.unit, self.val0, self.val1):
            clamped = val
        else:
            clamped = max(0.0, val)
        if ndigits is None:
            return clamped
        if is_counts_unit(self.unit):
            return int(round(clamped))
        return round(clamped, ndigits)


READ_PROFILE_EXPORT = "export"
READ_PROFILE_QA = "qa"

_READ_PROFILES: dict[str, dict[str, Any]] = {
    # 导出/网格：未标定列整列不给数，4 位小数。
    READ_PROFILE_EXPORT: {
        "require_calibrated": False,
        "ndigits": 4,
        "null_when_uncalibrated": True,
    },
    # QA：**有意**允许未标定列粗算（否则「该列没标定」这条提醒永远不会触发），
    # 且保留全精度（门限判定不该被取整影响）。
    READ_PROFILE_QA: {
        "require_calibrated": False,
        "ndigits": None,
        "null_when_uncalibrated": False,
    },
}


def read_column_values(
    scale: "ColumnScale",
    rows_px: Sequence[float],
    *,
    profile: str = READ_PROFILE_EXPORT,
    strict: bool = False,
    col_name: str = "",
    sources: Sequence[str | None] | None = None,
) -> list[float | None]:
    """把一串像素读成读数——**唯一入口**，出口差异只由 `profile` 表达。

    此前 CSV / TAR / XLSX / 网格四处各写一遍「取 0 点 → 循环 px_to_value → 未标定给 None」，
    QA 又单独写一遍（允许未标定 + 全精度）。四份拷贝里任何一份改了 `ndigits` 或基线，
    同一物理量在不同出口就会给出不同数字，而四条判据各测各的、谁都发现不了。

    基线与「未标定」两个决定都收敛到这里：
    - 基线固定取 `scale.abs_px0`（= 列左缘 + 轴线粗，ARCHITECTURE §6.4）。画布绿线画在
      0 点，换算基准必须同源，否则缺控制点的行会落进轴内算出负值再被 clamp；
    - `null_when_uncalibrated` 由 profile 决定，而不是各调用方自己 `if scale.calibrated`。
    - `sources` 支持区分外线 (exagg_Nx, 需除以 N) 与回退截断内线 (main_1x, 已经是 1x 原值，不再除以 N)。
    """
    policy = _READ_PROFILES.get(profile)
    if policy is None:
        raise ValueError(f"unknown read profile: {profile!r}")
    if policy["null_when_uncalibrated"] and not scale.calibrated:
        return [None] * len(rows_px)
    baseline = float(scale.abs_px0)
    src_list = list(sources) if sources is not None else [None] * len(rows_px)
    return [
        scale.px_to_value(
            x,
            baseline_px=baseline,
            strict=strict,
            col_name=col_name,
            require_calibrated=policy["require_calibrated"],
            ndigits=policy["ndigits"],
            is_1x=(src == "main_1x"),
        )
        for x, src in zip(rows_px, src_list)
    ]


def resolve_column_scale(
    session: Any,
    col: dict[str, Any] | None,
    col_index: int | None = None,
) -> ColumnScale:
    """Resolve a column's X-axis scale parameters from a single authoritative entry point.

    Priority (P0):
    1. ``col["x_ticks"]`` (two tick endpoints) -> ``calibrated=True, source="x_ticks"``;
    2. Legacy fields (``startValue`` / ``tickValue`` / ``tickEndX``) or ``session.x_scales``
       -> ``calibrated=False, source="legacy" | "x_scales" | "default"``.
    """
    col_dict = col or {}
    if col_index is None:
        raw_idx = col_dict.get("col_index")
        col_index = int(raw_idx) if isinstance(raw_idx, int) else None

    c_start = float(col_dict.get("startX", col_dict.get("start", 0.0)))
    c_end = float(col_dict.get("endX", col_dict.get("end", c_start + 100.0)))

    group_obj = _resolve_column_group(session, col_dict)
    scale_type, unit, plot_type = _resolve_column_visual(col_dict, group_obj)
    exaggeration_mult = _resolve_exaggeration(col_dict, group_obj)
    exagg_style = str((group_obj or {}).get("exagg_style") or col_dict.get("exagg_style") or "line").lower()
    if exagg_style not in ("line", "area"):
        exagg_style = "line"

    # Case A1: Resolved via group tick_layout and column x_values (D1: 组管位置，列管数值)
    x_values = col_dict.get("x_values")
    if isinstance(x_values, (list, tuple)) and len(x_values) >= 2 and group_obj:
        return _scale_from_group_layout(
            x_values,
            group_obj,
            c_start,
            c_end,
            col_dict=col_dict,
            unit=unit,
            plot_type=plot_type,
            scale_type=scale_type,
            exaggeration_mult=exaggeration_mult,
            exagg_style=exagg_style,
        )

    # 组级斜率（点齿标定的结果，ARCHITECTURE §6.4）优先于 x_ticks：
    # 用户点一个刻度齿 + 填它的数字 → slope = 数字 / (该齿px − 0点px)；
    # 组内所有列共用这个斜率（同量程），每列的 0 点各自算 = 左缘 + 轴线粗。
    # 组标定是用户的显式动作，旧的两点视为过期——写入组标定时会清掉组内各列的
    # x_ticks，保证单一事实源。这条优先级只能在这里表达，各分支自己看不见它。
    _slope = _group_slope_value(group_obj)
    if _slope is not None and _slope != 0:
        return _scale_from_group_slope(
            _slope,
            group_obj,
            col_dict,
            c_start,
            unit=unit,
            plot_type=plot_type,
            scale_type=scale_type,
            exaggeration_mult=exaggeration_mult,
            exagg_style=exagg_style,
        )

    # Case A2: Explicit x_ticks (transition SSOT)
    x_ticks = col_dict.get("x_ticks")
    if isinstance(x_ticks, (list, tuple)) and len(x_ticks) >= 2:
        return _scale_from_ticks(
            x_ticks,
            c_start,
            c_end,
            col_dict=col_dict,
            group_obj=group_obj,
            unit=unit,
            plot_type=plot_type,
            scale_type=scale_type,
            exaggeration_mult=exaggeration_mult,
            exagg_style=exagg_style,
        )

    return _scale_from_fallback(
        session,
        col_dict,
        col_index,
        c_start,
        c_end,
        scale_type=scale_type,
        unit=unit,
        plot_type=plot_type,
        exaggeration_mult=exaggeration_mult,
        exagg_style=exagg_style,
    )


def _resolve_column_group(
    session: Any, col_dict: dict[str, Any]
) -> dict[str, Any] | None:
    """定位列所属的 x 组：列上的 roi_id → 该 ROI；没有则回落活跃/主 ROI，再回落第一个。    组的选择同理：列上的 x_group_id → 该组；没有则用 ROI 的 default_group_id；再没有用第一个组。    """
    # Look up ROI and X-Group if session has multi-ROI context (Design 2026-09-29 P2)
    roi_obj: dict[str, Any] | None = None
    group_obj: dict[str, Any] | None = None
    rois = getattr(session, "rois", None)
    if isinstance(rois, list) and rois:
        col_roi_id = col_dict.get("roi_id")
        if col_roi_id:
            roi_obj = next((r for r in rois if r.get("id") == col_roi_id), None)
        if not roi_obj:
            active_id = getattr(session, "active_roi_id", None) or getattr(
                session, "primary_roi_id", None
            )
            roi_obj = next((r for r in rois if r.get("id") == active_id), rois[0])

        if roi_obj:
            groups = roi_obj.get("x_groups") or []
            target_grp_id = col_dict.get("x_group_id") or roi_obj.get(
                "default_group_id"
            )
            if target_grp_id:
                group_obj = next(
                    (g for g in groups if g.get("id") == target_grp_id), None
                )
            if not group_obj and groups:
                group_obj = groups[0]
    return group_obj


def _resolve_column_visual(
    col_dict: dict[str, Any], group_obj: dict[str, Any] | None
) -> tuple[str, str, str]:
    """视觉三件套（scale_type / unit / plot_type）：列级覆盖 > 组级 > 缺省。"""
    scale_type = str(
        col_dict.get("scale_type")
        or (group_obj.get("scale_type") if group_obj else None)
        or "linear"
    )
    unit = str(
        col_dict.get("unit")
        or (group_obj.get("unit") if group_obj else None)
        or "%"
    )
    plot_type = str(
        col_dict.get("plot_type")
        or col_dict.get("plotType")
        or (group_obj.get("plot_type") if group_obj else None)
        or "area"
    )
    return scale_type, unit, plot_type


def store_exaggeration(column: dict[str, Any], raw: Any) -> None:
    """把入参归一成唯一键 `exaggeration_mult`。

    `None`、非数值、以及 <=1 一律当作"未放大"：放大 1 倍等于没放大，`px_to_value` 也
    只在 >1 时才除。非数值丢弃而不是转 0——宁可没有放大，也不能留下一个错的因子。
    """
    if raw is None:
        column.pop("exaggeration_mult", None)
        return
    try:
        value = float(raw)
    except (TypeError, ValueError):
        column.pop("exaggeration_mult", None)
        return
    if value <= 1.0:
        column.pop("exaggeration_mult", None)
        return
    column["exaggeration_mult"] = value


def _resolve_exaggeration(
    col_dict: dict[str, Any], group_obj: dict[str, Any] | None
) -> float | None:
    """夸张倍数：组级 > 现代列级 > 历史键；<=1 一律视为未夸张。"""
    # 1. 组级优先（组是单一事实源，组上设了倍率则组内列一律遵循）
    if group_obj and group_obj.get("exaggeration_mult") is not None:
        try:
            raw_exag = float(group_obj["exaggeration_mult"])
            if raw_exag > 1.0:
                return raw_exag
        except (ValueError, TypeError):
            pass

    # 2. 列级显式设置
    if col_dict.get("exaggeration_mult") is not None:
        try:
            raw_exag = float(col_dict["exaggeration_mult"])
            if raw_exag > 1.0:
                return raw_exag
        except (ValueError, TypeError):
            pass

    if col_dict.get("reader_type") == "area_exaggerated":
        return 5.0

    # 3. 历史键
    if bool(
        col_dict.get("has_exaggeration", col_dict.get("hasExaggeration", False))
    ):
        try:
            raw_exag = float(
                col_dict.get(
                    "exaggeration_multiplier", col_dict.get("exaggerationMult", 1.0)
                )
                or 1.0
            )
            if raw_exag > 1.0:
                return raw_exag
        except (ValueError, TypeError):
            pass

    return None


def _scale_from_group_layout(
    x_values: list | tuple,
    group_obj: dict[str, Any],
    c_start: float,
    c_end: float,
    *,
    col_dict: dict[str, Any] | None = None,
    unit: str,
    plot_type: str,
    scale_type: str,
    exaggeration_mult: float | None,
    exagg_style: str = "line",
) -> ColumnScale:
    """组管位置、列管数值：组的 tick_layout 给出两个端点的相对位置，列的 x_values 给出数值。

    rel 的语义是**绘图区内的相对位置**（0 = 数据起点 = 0 点，1 = 列右界），不是
    "列框内的相对位置"。证据：所有写入端（project.py:662/744、roi.py:105/425）写入的
    rel 都是 0.0/1.0 这类整框比例，没有一处包含轴粗；而面积图的 0 点在轴线**右缘**，
    所以绘图区是 [c_start + 轴粗, c_end]。原实现拿 c_start 当 0 位，rel0 = 0 时
    abs_px0 = c_start，比 0 点少一个轴粗 —— 每行读数因此偏大 轴粗 × 斜率
    （本仓实测 stroke 6 + 0.16667 %/px = +1.0%；量程 100% / cell 60px 的列 = +10%）。
    """
    layout = group_obj.get("tick_layout") or [{"rel": 0.0}, {"rel": 1.0}]
    rel0 = float(layout[0].get("rel", 0.0))
    rel1 = float(layout[1].get("rel", 1.0))
    stroke = resolve_axis_stroke(col_dict, group_obj)
    plot_start = c_start + stroke
    plot_span = max(1.0, (c_end - c_start) - stroke)
    abs_px0 = plot_start + rel0 * plot_span
    abs_px1 = plot_start + rel1 * plot_span
    val0 = float(x_values[0])
    val1 = float(x_values[1])
    return ColumnScale(
        abs_px0=abs_px0,
        val0=val0,
        abs_px1=abs_px1,
        val1=val1,
        unit=unit,
        plot_type=plot_type,
        scale_type=scale_type,
        exaggeration_mult=exaggeration_mult,
        calibrated=True,
        source="group",
        exagg_style=exagg_style,
    )


def _group_slope_value(group_obj: dict[str, Any] | None) -> float | None:
    """组级斜率（点齿标定写入的 value_per_px）；非数值或缺失都为 None。"""
    _slope_raw = group_obj.get("value_per_px") if group_obj else None
    _slope: float | None
    try:
        _slope = float(_slope_raw) if _slope_raw is not None else None
    except (TypeError, ValueError):
        _slope = None
    return _slope


def _scale_from_group_slope(
    _slope: float,
    group_obj: dict[str, Any] | None,
    col_dict: dict[str, Any],
    c_start: float,
    *,
    unit: str,
    plot_type: str,
    scale_type: str,
    exaggeration_mult: float | None,
    exagg_style: str = "line",
) -> ColumnScale:
    """组级斜率标定：组内共用斜率，每列的 0 点 = 列左缘 + 轴线粗（ARCHITECTURE §6.4）。"""
    _group = group_obj or {}
    # 0 点 = 列左缘 + 轴线粗（ARCHITECTURE §6.4）。
    #
    # `c_start` 是 `detect_column_bounds` 给的**轴线左缘**（列切分线）；面积图的
    # 0 点画在轴线右缘，所以必须再加 `axis_stroke_px`。两者分工是硬的：
    # 红线 = start（列切分线，也是上一列的结束线），绿线 = start + 轴粗（0 点）。
    #
    # `detect_columns` 里的右缘锚定（`anchor_zero_at_axis_right`）默认关闭，
    # 就是为了保住这条分工；一旦开启，start 变成右缘，这里再加轴粗即双偏移。
    _stroke = resolve_axis_stroke(col_dict, _group)
    _zero = c_start + _stroke
    _zero_val = resolve_zero_value(_group)
    return ColumnScale(
        abs_px0=_zero,
        val0=_zero_val,
        abs_px1=_zero + 1.0,
        val1=_zero_val + _slope,
        unit=str(_group.get("unit") or col_dict.get("unit") or "%"),
        plot_type=str(_group.get("plot_type") or col_dict.get("plot_type") or "area"),
        scale_type=str(_group.get("scale_type") or "linear"),
        # 列级优先：`_resolve_exaggeration` 已经按「列 > 组」解析好了，这里不能再直接
        # 读 `_group["exaggeration_mult"]`——那条路径把**列级**设置静默丢掉（实测给 4 列
        # 各设 5，导出数值一字未变，因为组上没有该键），是本条 bug 的直接成因。
        exaggeration_mult=exaggeration_mult,
        calibrated=True,
        source="group_slope",
        exagg_style=exagg_style,
    )


def _scale_from_ticks(
    x_ticks: list | tuple,
    c_start: float,
    c_end: float,
    *,
    col_dict: dict[str, Any] | None = None,
    group_obj: dict[str, Any] | None = None,
    unit: str,
    plot_type: str,
    scale_type: str,
    exaggeration_mult: float | None,
    exagg_style: str = "line",
) -> ColumnScale:
    """列自己的两点刻度（迁移期的单一事实源）：px 与 value 直接取用。

    唯一不采信外部输入的地方是 0 点：若 x_ticks[0].px 落在列左缘与 0 点之间，
    说明写入方很可能把列左缘当成了 0 点（0 点的定义是 列左缘 + 轴粗）。这种情况
    不直接改数（用户量的位置就是权威），而是打 origin_suspect，由下游提示/拒绝。
    """
    t0, t1 = x_ticks[0], x_ticks[1]
    abs_px0 = float(t0.get("px", t0.get("pixel", c_start)))
    val0 = float(t0.get("value", t0.get("val", 0.0)))
    abs_px1 = float(t1.get("px", t1.get("pixel", c_end)))
    val1 = float(t1.get("value", t1.get("val", 100.0)))
    stroke = resolve_axis_stroke(col_dict, group_obj)
    origin_suspect = bool(stroke > 0 and (abs_px0 - c_start) < (stroke - 0.5))
    return ColumnScale(
        abs_px0=abs_px0,
        val0=val0,
        abs_px1=abs_px1,
        val1=val1,
        unit=unit,
        plot_type=plot_type,
        scale_type=scale_type,
        exaggeration_mult=exaggeration_mult,
        calibrated=True,
        source="x_ticks",
        origin_suspect=origin_suspect,
        exagg_style=exagg_style,
    )


def _scale_from_fallback(
    session: Any,
    col_dict: dict[str, Any],
    col_index: int | None,
    c_start: float,
    c_end: float,
    *,
    scale_type: str,
    unit: str,
    plot_type: str,
    exaggeration_mult: float | None,
    exagg_style: str = "line",
) -> ColumnScale:
    """兜底三选一：session.x_scales（已标定）> 历史三件套 > 纯缺省；结果 calibrated=False。"""
    # Fallback: session.x_scales or default uncalibrated scale
    abs_px0 = c_start
    raw_tick_end = col_dict.get("tickEndX")
    abs_px1 = float(raw_tick_end) if raw_tick_end is not None else c_end
    if abs(abs_px1 - abs_px0) < 1e-9:
        abs_px1 = c_end if abs(c_end - abs_px0) >= 1e-9 else (abs_px0 + 100.0)

    has_legacy = any(
        col_dict.get(k) is not None for k in ("startValue", "tickValue", "tickEndX")
    )
    x_scales = getattr(session, "x_scales", None) if session is not None else None
    is_calib = bool(getattr(session, "is_calibrated", False)) if session is not None else False

    if (
        not has_legacy
        and is_calib
        and isinstance(x_scales, dict)
        and col_index is not None
        and col_index in x_scales
    ):
        sx = float(x_scales[col_index].get("slope", 1.0))
        ix = float(x_scales[col_index].get("intercept", 0.0))
        val0 = sx * abs_px0 + ix
        val1 = sx * abs_px1 + ix
        source = "x_scales"
    else:
        default_val0 = 0.0 if scale_type != "log" else 1.0
        val0 = (
            float(col_dict["startValue"])
            if col_dict.get("startValue") is not None
            else default_val0
        )
        val1 = (
            float(col_dict["tickValue"])
            if col_dict.get("tickValue") is not None
            else 100.0
        )
        source = "legacy" if has_legacy else "default"

    return ColumnScale(
        abs_px0=abs_px0,
        val0=val0,
        abs_px1=abs_px1,
        val1=val1,
        unit=unit,
        plot_type=plot_type,
        scale_type=scale_type,
        exaggeration_mult=exaggeration_mult,
        calibrated=False,
        source=source,
        exagg_style=exagg_style,
    )
