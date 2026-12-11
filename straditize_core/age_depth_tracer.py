"""Age-depth computer vision, figure tracing, and curve extraction."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image
from scipy.ndimage import (
    gaussian_filter,
    grey_closing,
    grey_opening,
    median_filter,
    uniform_filter1d,
)

from .age_depth_model import AgeDepthAxisCalibrator, AgeDepthModel


def _pava_increasing(values: np.ndarray) -> np.ndarray:
    """Pool-Adjacent-Violators isotonic regression onto the non-decreasing cone.

    Returns the least-squares non-decreasing fit of ``values``. Used to enforce the
    single strongest physical prior available for an age-depth model: age must never
    decrease downcore.
    """
    y = np.asarray(values, dtype=float)
    n = y.size
    if n == 0:
        return y

    levels: list[float] = []
    counts: list[int] = []
    for yi in y:
        levels.append(float(yi))
        counts.append(1)
        while len(levels) >= 2 and levels[-2] > levels[-1]:
            v_hi = levels.pop()
            c_hi = counts.pop()
            v_lo = levels.pop()
            c_lo = counts.pop()
            levels.append((v_lo * c_lo + v_hi * c_hi) / (c_lo + c_hi))
            counts.append(c_lo + c_hi)

    out = np.empty(n, dtype=float)
    pos = 0
    for level, count in zip(levels, counts):
        out[pos : pos + count] = level
        pos += count
    return out


def _contiguous_runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """Returns inclusive (start, end) index pairs of contiguous True runs."""
    idx = np.flatnonzero(mask)
    if idx.size == 0:
        return []
    breaks = np.flatnonzero(np.diff(idx) > 1)
    starts = np.concatenate(([0], breaks + 1))
    ends = np.concatenate((breaks, [idx.size - 1]))
    return [(int(idx[s]), int(idx[e])) for s, e in zip(starts, ends)]


def _observed_age_direction(
    depths: np.ndarray, ages: np.ndarray, max_pairs: int = 4000
) -> tuple[bool, str]:
    """Reads which way age moves with depth, from the traced curve itself.

    The direction is a property of the drawn curve, not of the axes. The calibration points
    only say what a pixel *means* on each axis; along a curve the age changes as
    ``d(age)/dy = (d(age)/dx) * (dx/dy)``, and ``dx/dy`` belongs to the curve. Deciding from
    the axis signs alone therefore misfires on real figures: ``bacon_szek.png`` calibrates to
    "age grows leftwards" and "depth grows downwards", which reads as age decreasing
    downcore, yet its curve runs from x=803 at the surface to x=110 at 150 cm, so age
    increases downcore with 680 rows of support.

    The estimator is the median of pairwise slopes, which is robust to the two things that
    break a naive endpoint comparison:

    * local inversions from tracer jitter and from the isotonic fit that has not run yet;
    * long flat segments where the trace held a single column (a plateau has slope zero and
      would otherwise drag an endpoint sign towards noise).

    Returns
    -------
    (increases_downcore, reason)
        ``reason`` quotes the median slope and the fraction of pairs agreeing, so an
        unexpected verdict can be audited instead of taken on faith.
    """
    dep = np.asarray(depths, dtype=float)
    age = np.asarray(ages, dtype=float)
    finite = np.isfinite(dep) & np.isfinite(age)
    dep, age = dep[finite], age[finite]
    if dep.size < 3:
        return True, "assumed to increase downcore: too few finite points to judge"

    # Sample pairs rather than all O(n^2), deterministically, so a long trace stays cheap.
    n = dep.size
    stride = max(1, n // 64)
    anchor_idx = np.arange(0, n, stride)
    other_idx = np.arange(0, n, max(1, stride // 2))
    di = anchor_idx[:, None] - other_idx[None, :]
    ai = age[anchor_idx][:, None] - age[other_idx][None, :]
    keep = np.abs(di) > 1e-9
    if not keep.any():
        return True, "assumed to increase downcore: every sampled pair shares a depth"
    slopes = ai[keep] / di[keep]
    if slopes.size > max_pairs:
        pick = np.linspace(0, slopes.size - 1, max_pairs).astype(int)
        slopes = slopes[pick]

    median_slope = float(np.median(slopes))
    rising = slopes > 0
    agreement = float(rising.mean()) if median_slope >= 0 else float((~rising).mean())
    increases = median_slope >= 0
    reason = (
        f"read from the traced curve: median pairwise slope {median_slope:+.4g} "
        f"({'age rises' if increases else 'age falls'} as depth grows, "
        f"{agreement:.0%} of sampled pairs agree)"
    )
    return increases, reason


def _otsu_threshold(values: np.ndarray, nbins: int = 128) -> float:
    """Otsu's between-class variance maximisation on a 1-D sample."""
    if values.size == 0:
        return 100.0
    lo, hi = float(values.min()), float(values.max())
    if hi - lo < 1e-6:
        return lo
    hist, edges = np.histogram(values, bins=nbins, range=(lo, hi))
    hist = hist.astype(float)
    total = hist.sum()
    if total <= 0:
        return lo
    centres = (edges[:-1] + edges[1:]) / 2.0
    weight_bg = np.cumsum(hist)
    weight_fg = total - weight_bg
    sum_total = float((hist * centres).sum())
    cum_mean = np.cumsum(hist * centres)
    valid = (weight_bg > 0) & (weight_fg > 0)
    if not valid.any():
        return lo
    mean_bg = np.divide(
        cum_mean, weight_bg, out=np.zeros_like(cum_mean), where=weight_bg > 0
    )
    mean_fg = np.divide(
        sum_total - cum_mean,
        weight_fg,
        out=np.zeros_like(cum_mean),
        where=weight_fg > 0,
    )
    variance = weight_bg * weight_fg * (mean_bg - mean_fg) ** 2
    variance[~valid] = -1.0
    return float(centres[int(np.argmax(variance))])


def _detect_axis_rule_box(
    gray: np.ndarray, dark_thr: float = 120.0, span_frac: float = 0.5
) -> tuple[int, int, int, int] | None:
    """Bounds the drawn data area from the extents of the plot's axis rules.

    Users calibrate against *tick labels*, but the axis rules — and the drawn curve —
    routinely extend past the outermost tick. Using the rule extents as the search
    window recovers the full curve without asking the user to guess a margin.
    """
    h, w = gray.shape
    dark = gray < dark_thr
    rows = np.flatnonzero(dark.mean(axis=1) > span_frac)
    cols = np.flatnonzero(dark.mean(axis=0) > span_frac)
    if rows.size == 0 or cols.size == 0:
        return None

    x_lo, x_hi = w, -1
    for r in rows:
        xd = np.flatnonzero(dark[r])
        if xd.size:
            x_lo = min(x_lo, int(xd[0]))
            x_hi = max(x_hi, int(xd[-1]))
    y_lo, y_hi = h, -1
    for c in cols:
        yd = np.flatnonzero(dark[:, c])
        if yd.size:
            y_lo = min(y_lo, int(yd[0]))
            y_hi = max(y_hi, int(yd[-1]))

    if x_hi - x_lo < 20 or y_hi - y_lo < 20:
        return None
    return x_lo, y_lo, x_hi + 1, y_hi + 1


def _rule_box_holds_calibration(
    box: tuple[int, int, int, int],
    px_ages: list[float],
    px_depths: list[float],
    w: int,
    h: int,
    tol_frac: float = 0.02,
) -> bool:
    """Whether a detected rule box plausibly *is* this figure's plot area.

    The four calibration points sit on the plot's own axes, so any genuine data-area box
    must contain them (within a small tolerance for a point placed just outside a tick).
    This rejects a long rule found elsewhere on the figure -- a table border in a caption,
    a second panel -- which would otherwise hijack the search window.
    """
    x0, y0, x1, y1 = box
    tol_x = tol_frac * w
    tol_y = tol_frac * h
    for x in px_ages:
        if not (x0 - tol_x <= x <= x1 + tol_x):
            return False
    for y in px_depths:
        if not (y0 - tol_y <= y <= y1 + tol_y):
            return False
    return True


@dataclass(frozen=True)
class _SearchWindow:
    """读图范围与两幅预处理图：原三通道 + 灰度。"""

    img_arr: np.ndarray
    gray_full: np.ndarray
    rx0: int
    ry0: int
    rx1: int
    ry1: int
    roi_source: str


def _prepare_search_window(
    image: Image.Image | np.ndarray,
    calibrator: AgeDepthAxisCalibrator,
    roi_box: tuple[int, int, int, int] | list[int] | None,
    depth_range: tuple[float, float] | list[float] | None,
    retain_frac: float,
) -> _SearchWindow:
    """决定读哪块像素：灰度化 → 搜索窗 → 按深度范围裁剪。

    三段必须一起搬：灰度图是搜索窗检测（_detect_axis_rule_box）的输入，
    而搜索窗的 y 范围又被 depth_range 收紧——任何一段单独存在都没有意义。
    """

    if isinstance(image, Image.Image):
        img_arr = np.array(image.convert("RGB"))
    else:
        img_arr = np.asarray(image)

    h, w = img_arr.shape[:2]

    # ---- 0. Greyscale (needed before the search window can be derived) -------
    if img_arr.ndim == 3:
        gray_full = np.dot(img_arr[..., :3], [0.299, 0.587, 0.114]).astype(np.float32)
    else:
        gray_full = img_arr.astype(np.float32)

    # ---- 1. Determine the search window -------------------------------------
    px_ages = sorted(
        (float(calibrator.age_cal.px_points[0]), float(calibrator.age_cal.px_points[1]))
    )
    px_depths = sorted(
        (
            float(calibrator.depth_cal.px_points[0]),
            float(calibrator.depth_cal.px_points[1]),
        )
    )

    if roi_box is not None:
        rx0, ry0, rx1, ry1 = (int(round(v)) for v in roi_box)
        roi_source = "caller-supplied roi_box"
    else:
        # The search region is the plot's own data area, derived from the axis rules and
        # INDEPENDENT of where the calibration points sit.
        #
        # This used to clamp the rule extent to at most `retain_frac` beyond the
        # calibration rectangle. That coupling is unjustified: the two calibration points
        # say what the pixels MEAN, not which part of the panel to read. It also failed
        # silently on the bundled Bacon figure, because a user picks two legible ticks
        # rather than the outermost ones:
        #
        #   ticks 3000/0     -> depth   0.0 .. 160.1,  age  -30 .. 2871   (full curve)
        #   ticks 2000/1000  -> depth  64.6 .. 148.8,  age  734 .. 2242   (upper 65 cm lost)
        #   ticks 1500/500   -> depth  25.7 .. 140.3,  age  208 .. 1791
        #
        # The truncation was horizontal, so rows whose curve fell outside the clamped
        # x-window found no candidates at all and dropped out vertically too; a generous
        # depth_range could not recover them.
        span_x = max(1.0, px_ages[1] - px_ages[0])
        span_y = max(1.0, px_depths[1] - px_depths[0])
        rule_box = _detect_axis_rule_box(gray_full)
        if rule_box is not None and _rule_box_holds_calibration(
            rule_box, px_ages, px_depths, w, h
        ):
            rx0, ry0, rx1, ry1 = rule_box
            # When _detect_axis_rule_box misses a spine on one side, it falls back
            # to the image border (0 or w/h). On multi-panel figures (e.g. Bacon
            # MCMC trace panels above the main plot), an un-anchored border lets
            # the search window swallow adjacent subplots; clamp any border-bound
            # edge that overshoots the calibrated span back to the calibration margin.
            overshoot_x = 0.35 * span_x
            overshoot_y = 0.35 * span_y
            if rx0 <= 0 and px_ages[0] - rx0 > overshoot_x:
                rx0 = int(px_ages[0] - retain_frac * span_x)
            if rx1 >= w and rx1 - px_ages[1] > overshoot_x:
                rx1 = int(px_ages[1] + retain_frac * span_x) + 1
            if ry0 <= 0 and px_depths[0] - ry0 > overshoot_y:
                ry0 = int(px_depths[0] - retain_frac * span_y)
            if ry1 >= h and ry1 - px_depths[1] > overshoot_y:
                ry1 = int(px_depths[1] + retain_frac * span_y) + 1
            roi_source = f"axis rule extents {rule_box}"
        else:
            # No usable rule box (a frame-less or very light rendering, or the detected
            # rules are something else on the figure): fall back to the calibration
            # rectangle plus a margin, and record that this weaker basis was used.
            margin_x = retain_frac * span_x
            margin_y = retain_frac * span_y
            rx0 = int(px_ages[0] - margin_x)
            rx1 = int(px_ages[1] + margin_x) + 1
            ry0 = int(px_depths[0] - margin_y)
            ry1 = int(px_depths[1] + margin_y) + 1
            roi_source = (
                "calibration rectangle + "
                f"{retain_frac:.0%} margin (no usable axis rules detected)"
            )

    rx0 = max(0, min(w - 1, rx0))
    rx1 = max(rx0 + 1, min(w, rx1))
    ry0 = max(0, min(h - 1, ry0))
    ry1 = max(ry0 + 1, min(h, ry1))

    # ---- 2. Clip vertically to the requested depth range --------------------
    if depth_range is not None and len(depth_range) == 2:
        d_lo, d_hi = sorted(float(v) for v in depth_range)
        py_a = float(calibrator.depth2px(d_lo))
        py_b = float(calibrator.depth2px(d_hi))
        ry0 = max(ry0, int(np.floor(min(py_a, py_b))))
        ry1 = min(ry1, int(np.ceil(max(py_a, py_b))) + 1)
        if ry1 - ry0 < 2:
            raise ValueError(
                f"Depth range {depth_range} maps to fewer than 2 pixel rows inside the "
                f"search window; check the depth calibration."
            )

    return _SearchWindow(
        img_arr=img_arr,
        gray_full=gray_full,
        rx0=rx0,
        ry0=ry0,
        rx1=rx1,
        ry1=ry1,
        roi_source=roi_source,
    )


@dataclass(frozen=True)
class _Response:
    """两幅响应图（原始 / 平滑）与「用哪个通道定位中值」的判定。"""

    dark: np.ndarray
    chroma: np.ndarray
    smoothed: np.ndarray
    chroma_smoothed: np.ndarray
    use_chroma: bool
    chroma_mode_reason: str
    chroma_available: bool
    erased_blue_mask: np.ndarray


def _build_response_channels(
    window: _SearchWindow,
    exclude_mask: np.ndarray | None,
) -> _Response:
    """段 3-6：双响应 → 擦规则线 → 垂向平滑 → 通道选择候选。

    darkness 与 chroma 必须一起算：中值由 chroma 定位、包络由 darkness 测量，
    两者共享同一套「擦规则线 / 平滑」几何；拆开会让两幅图落在不同的像素基础上。
    """
    img_arr = window.img_arr
    gray_full = window.gray_full
    rx0, ry0, rx1, ry1 = window.rx0, window.ry0, window.rx1, window.ry1
    h, w = img_arr.shape[:2]
    # ---- 3. Two response channels: darkness and chromatic ink ----------------
    rgb_shape = (ry1 - ry0, rx1 - rx0)
    erased_blue_mask = np.zeros(rgb_shape, dtype=bool)
    dark = (255.0 - gray_full[ry0:ry1, rx0:rx1]).astype(np.float32)
    # Published age-depth figures very often draw the median as a *coloured* dashed line
    # (red is common) over a grey ensemble cloud whose outline is black-dashed. Collapsing
    # to greyscale throws away the only signal that separates them: red (255,0,0) is grey 76
    # while black is 0, so a darkness-only tracker locks onto the envelope outline and
    # traces a boundary instead of the median.
    #
    # The response is a projection onto the figure's own dominant chromatic direction, not
    # HSV chroma. Measured on a red-dashed figure: chroma along the line swings between 0
    # and 114 row to row (the dashes and the blend into the grey cloud both shrink it),
    # whereas R - mean(G,B) stays well separated from grey and recovers 777 of 843 rows at
    # a threshold of 12. Projecting rather than taking a magnitude keeps this hue-agnostic:
    # a blue or green median projects just as cleanly.
    if img_arr.ndim == 3:
        rgb = img_arr[..., :3].astype(np.int16)
        centred = rgb - rgb.mean(axis=2, keepdims=True)
        ink_mask = (rgb.max(axis=2) - rgb.min(axis=2)) > 25
        # 专门检测红色特征（常见 Bacon 红线：R 远大于 G 和 B）
        r_sig = np.maximum(0, rgb[..., 0] - np.maximum(rgb[..., 1], rgb[..., 2]))
        b_sig = np.maximum(0, rgb[..., 2] - np.maximum(rgb[..., 0], rgb[..., 1]))
        has_red_stroke = (r_sig > 35).sum() >= 50

        if has_red_stroke:
            # 有明确红线时，直接用纯红通道定位中值线，避免黄/绿/蓝等测年符号污染 chroma；
            # 同时将蓝色 14C 分布块（B >> R,G）从 dark 与 chroma 中屏蔽（保护穿过蓝块的红线像素）。
            r_roi = r_sig[ry0:ry1, rx0:rx1]
            chroma = r_roi.astype(np.float32)
            blue_roi = b_sig[ry0:ry1, rx0:rx1] > 25
            if blue_roi.any():
                blue_dilated = blue_roi.copy()
                blue_dilated[1:, :] |= blue_roi[:-1, :]
                blue_dilated[:-1, :] |= blue_roi[1:, :]
                blue_dilated[:, 1:] |= blue_roi[:, :-1]
                blue_dilated[:, :-1] |= blue_roi[:, 1:]
                blue_clean = blue_dilated & (r_roi <= 25)
                dark[blue_clean] = 0.0
                chroma[blue_clean] = 0.0
                erased_blue_mask |= blue_clean
        elif ink_mask.sum() >= 50:
            # 无红线时（如黑白 Bchron / OxCal / 灰度 Bacon）：若蓝色仅局部出现（<45% 行高），
            # 说明它是离散的 14C 概率分布块而非贯穿全图的蓝色中值线，将其从 dark 屏蔽以防拉偏包络。
            blue_roi = b_sig[ry0:ry1, rx0:rx1] > 25
            if blue_roi.any() and float(blue_roi.any(axis=1).mean()) < 0.45:
                blue_dilated = blue_roi.copy()
                blue_dilated[1:, :] |= blue_roi[:-1, :]
                blue_dilated[:-1, :] |= blue_roi[1:, :]
                blue_dilated[:, 1:] |= blue_roi[:, :-1]
                blue_dilated[:, :-1] |= blue_roi[:, 1:]
                # 保护穿过蓝块的深黑主曲线像素（dark >= 185），避免曲线末端坐落在底端 14C 蓝块上时被截断
                blue_mask_cut = blue_dilated & (dark < 185.0)
                dark[blue_mask_cut] = 0.0
                erased_blue_mask |= blue_mask_cut
            direction = centred[ink_mask].mean(axis=0).astype(np.float32)
            norm = float(np.linalg.norm(direction))
            if norm > 1e-6:
                projected = centred.astype(np.float32) @ (direction / norm)
                chroma = np.clip(projected[ry0:ry1, rx0:rx1], 0.0, None)
            else:
                chroma = np.zeros_like(dark)
        else:
            chroma = np.zeros_like(dark)
    else:
        chroma = np.zeros_like(dark)

    # ---- 4. Exclusion mask (user eraser brush) ------------------------------
    if exclude_mask is not None:
        em = np.asarray(exclude_mask, dtype=bool)
        if em.shape[:2] == (h, w):
            dark[em[ry0:ry1, rx0:rx1]] = 0.0
            chroma[em[ry0:ry1, rx0:rx1]] = 0.0

    rh, rw = dark.shape
    if rh < 3 or rw < 3:
        raise ValueError(
            "Search window is degenerate; recalibrate or widen the depth range."
        )

    # ---- 5. Erase long straight rules (plot frame, axis lines, grid lines) ---
    # A vertical rule spans nearly the full window height; a horizontal grid line spans
    # nearly the full width. The age-depth curve itself is never straight across the
    # whole panel, so both are safe to delete. Erased rows are recovered by interpolation.
    col_dark_frac = (dark > 60.0).mean(axis=0)
    long_v = col_dark_frac > 0.55
    if long_v.any():
        # Dilate by one column so the rule's anti-aliased shoulders go with it.
        widened = long_v.copy()
        widened[1:] |= long_v[:-1]
        widened[:-1] |= long_v[1:]
        dark[:, widened] = 0.0
        chroma[:, widened] = 0.0

    row_dark_frac = (dark > 60.0).mean(axis=1)
    long_h = row_dark_frac > 0.75
    if long_h.any():
        dark[long_h, :] = 0.0
        chroma[long_h, :] = 0.0

    # ---- 6. Vertical smoothing bridges dashed strokes -----------------------
    if rh >= 5:
        smoothed = gaussian_filter(dark, sigma=(1.6, 0.8))
        chroma_smoothed = gaussian_filter(chroma, sigma=(1.6, 0.8))
    else:
        smoothed = dark
        chroma_smoothed = chroma

    # Decide which channel locates the median line. Chroma is preferred when the figure
    # actually carries a chromatic stroke, which is detected as *narrow* high-chroma runs:
    # a plotted curve is a few pixels wide, whereas a colour key or lithology swatch is a
    # solid block. Without that width test, a figure with a big colour fill (a map, a
    # legend-heavy layout) would hand the tracker a meaningless chroma profile.
    use_chroma = False
    chroma_mode_reason = "figure carries no chromatic stroke"
    chroma_available = float(chroma.max()) > 60.0

    return _Response(
        dark=dark,
        chroma=chroma,
        smoothed=smoothed,
        chroma_smoothed=chroma_smoothed,
        use_chroma=use_chroma,
        chroma_mode_reason=chroma_mode_reason,
        chroma_available=chroma_available,
        erased_blue_mask=erased_blue_mask,
    )


@dataclass(frozen=True)
class _Thresholds:
    """曲线选取阈值：darkness / chroma 各一套（两者量纲不同）。"""

    dark_threshold: float
    thr_dark: float
    thr_loose: float
    thr_chroma: float


def _resolve_thresholds(
    response: _Response,
    dark_threshold: float | None,
    loose_threshold: float,
) -> _Thresholds:
    """段 7：Otsu 自适应阈值 + 区间夹取 + chroma 独立阈值。"""
    smoothed = response.smoothed
    chroma_smoothed = response.chroma_smoothed
    chroma_available = response.chroma_available

    # ---- 7. Thresholds -----------------------------------------------------
    if dark_threshold is None:
        sample = smoothed[smoothed > 12.0]
        dark_threshold = _otsu_threshold(sample) if sample.size else 90.0
        # Otsu on a mostly-empty profile tends to land too low; keep it in a sane band.
        dark_threshold = float(np.clip(dark_threshold, 45.0, 170.0))
    thr_dark = float(dark_threshold)
    thr_loose = float(255.0 - loose_threshold)
    if thr_loose >= thr_dark:
        thr_loose = max(8.0, thr_dark * 0.35)

    # The curve-selection threshold applies to whichever channel locates the median.
    # Chroma and darkness have different scales, so the darkness threshold must not be
    # reused for a chroma profile.
    if chroma_available:
        chromatic_sample = chroma_smoothed[chroma_smoothed > 20.0]
        thr_chroma = (
            float(np.clip(_otsu_threshold(chromatic_sample), 45.0, 190.0))
            if chromatic_sample.size
            else 60.0
        )
    else:
        thr_chroma = thr_dark
    return _Thresholds(
        dark_threshold=float(dark_threshold),
        thr_dark=thr_dark,
        thr_loose=thr_loose,
        thr_chroma=thr_chroma,
    )


def _trace_curve(
    channel: np.ndarray,
    smoothed: np.ndarray,
    thr: float,
    thr_loose: float,
    half_window: int,
    *,
    allow_row_adaptive: bool = False,
    erased_blue_mask: np.ndarray | None = None,
) -> tuple[list[int], list[float], list[float], list[float]]:
    """逐行追踪中值线，并测量其周围的包络。

    一行上的候选段先按强度筛选（只有接近该行最强特征的段才算），再选离上一行
    接受位置最近的那一段。用「追踪连续性」而不是「最大积分响应」，是为了在曲线
    陡峭、单行横跨多列的地方仍然咬住中值线。

    channel / thr 决定用哪个响应定位中值；包络**始终**从 smoothed（darkness）测量，
    因为 MCMC 云与其轮廓是灰色的，在 chroma 里贡献为零。
    """
    rh, rw = smoothed.shape
    # Collect candidate runs per row from the curve channel.
    candidates: dict[int, list[tuple[float, float, int, int]]] = {}
    for row in range(rh):
        prof = channel[row]
        row_peak = float(prof.max())
        if row_peak < max(20.0, thr * 0.55):
            # Nothing strong enough: a genuine gap (hiatus) or blank margin.
            continue
        eff_thr = (
            min(thr, max(20.0, row_peak * 0.75))
            if (allow_row_adaptive and row_peak < thr)
            else thr
        )
        runs = _contiguous_runs(prof >= eff_thr)
        keep: list[tuple[float, float, int, int]] = []
        for r0, r1 in runs:
            seg = prof[r0 : r1 + 1]
            peak = float(seg.max())
            # 放宽相对峰值门槛至 0.50（原 0.80），避免同一行出现高亮测年符号/黑色箱线时把淡红虚线直接丢弃
            if peak < 0.50 * row_peak:
                continue
            weights = np.maximum(seg - eff_thr * 0.5, 0.0)
            w2 = weights ** 2
            if w2.sum() <= 0:
                centroid = (r0 + r1) / 2.0
            else:
                centroid = float(
                    r0 + (w2 * np.arange(seg.size)).sum() / w2.sum()
                )
            keep.append((centroid, peak, r0, r1))
        if keep:
            keep.sort(key=lambda c: c[1], reverse=True)
            candidates[row] = keep[:6]

    # When dark 14C markers in one half of a figure push Otsu `thr` above the
    # faint envelope of the remaining half (leaving >25 untraced rows), collect
    # candidates in those untraced regions with a row-adaptive threshold so the
    # curve is not truncated prematurely.
    if candidates and not allow_row_adaptive:
        traced_sorted = sorted(candidates)
        untraced_ranges: list[range] = []
        if traced_sorted[0] > 25:
            untraced_ranges.append(range(0, traced_sorted[0]))
        for prev_r, next_r in zip(traced_sorted, traced_sorted[1:]):
            if next_r - prev_r - 1 > 25:
                untraced_ranges.append(range(prev_r + 1, next_r))
        if rh - 1 - traced_sorted[-1] > 25:
            untraced_ranges.append(range(traced_sorted[-1] + 1, rh))
        for r_range in untraced_ranges:
            for row in r_range:
                prof = channel[row]
                row_peak = float(prof.max())
                if row_peak < max(20.0, thr * 0.55):
                    continue
                eff_thr = min(thr, max(20.0, row_peak * 0.75))
                runs = _contiguous_runs(prof >= eff_thr)
                keep = []
                for r0, r1 in runs:
                    seg = prof[r0 : r1 + 1]
                    peak = float(seg.max())
                    if peak < 0.50 * row_peak:
                        continue
                    weights = np.maximum(seg - eff_thr * 0.5, 0.0)
                    w2 = weights ** 2
                    if w2.sum() <= 0:
                        centroid = (r0 + r1) / 2.0
                    else:
                        centroid = float(
                            r0 + (w2 * np.arange(seg.size)).sum() / w2.sum()
                        )
                    keep.append((centroid, peak, r0, r1))
                if keep:
                    keep.sort(key=lambda c: c[1], reverse=True)
                    candidates[row] = keep[:6]

    if not candidates:
        return [], [], [], []

    # 双向单调动态规划（Viterbi 全局最优路径）：
    # 年代-深度曲线在像素空间必然单调（左->右或右->左），在「响应得分 − 跳跃惩罚 − 逆行惩罚」下
    # 分别求非递减与非递增两条全局路径并择优，可跨过黑色箱线/蓝色 14C 遮挡而不偏入旁侧灰影。
    active_rows = sorted(candidates.keys())
    max_jump_per_row = max(6.0, rw * 0.05)
    norm_scale = max(1.0, float(np.percentile([c[1] for r in active_rows for c in candidates[r]], 90)))

    def _run_viterbi(sign: int) -> tuple[float, dict[int, float]]:
        # sign = +1: x non-decreasing with row; sign = -1: x non-increasing with row
        n_rows = len(active_rows)
        dp_scores: list[list[float]] = []
        dp_prev: list[list[tuple[int, int] | None]] = []
        best_global_score = -1e18
        best_global_end: tuple[int, int] | None = None

        for idx, row in enumerate(active_rows):
            cands = candidates[row]
            row_scores: list[float] = []
            row_back: list[tuple[int, int] | None] = []
            lookback_start = max(0, idx - 12)
            for c_i, cand in enumerate(cands):
                cx, c_peak, _, _ = cand
                node_score = c_peak / norm_scale
                best_s = node_score
                best_p: tuple[int, int] | None = None
                for p_idx in range(idx - 1, lookback_start - 1, -1):
                    p_row = active_rows[p_idx]
                    span = row - p_row
                    max_reach = max_jump_per_row * span
                    skip_pen = 0.20 * (idx - p_idx - 1)
                    for p_ci, p_cand in enumerate(candidates[p_row]):
                        dx = (cx - p_cand[0]) * sign
                        # 允许 2px 抗锯齿微小抖动；超出物理走廊或大逆行则跳过
                        if dx < -2.0 or abs(cx - p_cand[0]) > max_reach:
                            continue
                        jump_pen = 0.30 * (abs(cx - p_cand[0]) / max(1.0, max_reach))
                        cand_s = dp_scores[p_idx][p_ci] + node_score - jump_pen - skip_pen
                        if cand_s > best_s:
                            best_s = cand_s
                            best_p = (p_idx, p_ci)
                row_scores.append(best_s)
                row_back.append(best_p)
                if best_s > best_global_score:
                    best_global_score = best_s
                    best_global_end = (idx, c_i)
            dp_scores.append(row_scores)
            dp_prev.append(row_back)

        chosen_path: dict[int, float] = {}
        cur = best_global_end
        while cur is not None:
            r_idx, c_i = cur
            chosen_path[active_rows[r_idx]] = candidates[active_rows[r_idx]][c_i][0]
            cur = dp_prev[r_idx][c_i]
        return best_global_score, chosen_path

    score_inc, path_inc = _run_viterbi(1)
    score_dec, path_dec = _run_viterbi(-1)
    chosen = path_inc if score_inc >= score_dec else path_dec
    if not chosen:
        return [], [], [], []

    # Measure the envelope around each accepted row using connected outward tracing.
    # Deliberately reads the DARKNESS channel even in chroma mode: the MCMC cloud and
    # its outline are grey, so they contribute nothing to chroma and would give a
    # zero-width band. Chroma locates the median; darkness measures the spread.
    #
    # 采用轻量形态学闭运算 (垂直3, 水平5) 弥合虚线与中值线周围的抗锯齿缝隙，
    # 彻底杜绝在 3~4 像素微隙处因局部下凹提前腰斩塌陷。
    closed_env = grey_closing(smoothed, size=(3, 5)) if smoothed.shape[0] >= 3 and smoothed.shape[1] >= 5 else smoothed

    rows_out: list[int] = []
    curve_out: list[float] = []
    min_out: list[float] = []
    max_out: list[float] = []
    occ_left: list[bool] = []
    occ_right: list[bool] = []
    gap_tolerance = 4
    for row in sorted(chosen):
        centroid = chosen[row]
        prof = closed_env[row]
        mid_lo = int(np.floor(centroid))
        mid_hi = int(np.ceil(centroid))
        lo = max(0, mid_lo - half_window)
        hi = min(rw - 1, mid_hi + half_window)

        # 向左连通扫描（寻找 95% 置信区间下缘/左边界，杜绝跳过空白粘到坐标轴上）
        last_valid_left = mid_lo
        consecutive_low = 0
        stopped_by_gap_left = False
        for x in range(mid_lo, lo - 1, -1):
            if prof[x] >= thr_loose:
                consecutive_low = 0
                last_valid_left = x
            else:
                consecutive_low += 1
                if consecutive_low > gap_tolerance:
                    stopped_by_gap_left = True
                    break
        env_min = float(last_valid_left)
        left_occluded = bool(
            stopped_by_gap_left
            and erased_blue_mask is not None
            and erased_blue_mask[
                row, max(lo, last_valid_left - gap_tolerance - 1) : last_valid_left + 1
            ].any()
        )

        # 向右连通扫描（寻找 95% 置信区间上缘/右边界）
        last_valid_right = mid_hi
        consecutive_low = 0
        stopped_by_gap_right = False
        for x in range(mid_hi, hi + 1):
            if prof[x] >= thr_loose:
                consecutive_low = 0
                last_valid_right = x
            else:
                consecutive_low += 1
                if consecutive_low > gap_tolerance:
                    stopped_by_gap_right = True
                    break
        env_max = float(last_valid_right)
        right_occluded = bool(
            stopped_by_gap_right
            and erased_blue_mask is not None
            and erased_blue_mask[
                row, last_valid_right : min(hi, last_valid_right + gap_tolerance + 1) + 1
            ].any()
        )

        rows_out.append(row)
        curve_out.append(centroid)
        min_out.append(min(env_min, centroid))
        max_out.append(max(env_max, centroid))
        occ_left.append(left_occluded)
        occ_right.append(right_occluded)

    # 蓝色 14C 测年符号遮挡桥接：擦除蓝块后会在原包络位置留下零值洞导致扫描提前内收，
    # 此处用未受遮挡行的左右半宽（curve - min / max - curve）线性插值恢复被遮挡行的边界。
    if len(rows_out) >= 3:
        rows_arr = np.asarray(rows_out, dtype=float)
        if any(occ_left):
            valid_l = np.asarray([not o for o in occ_left], dtype=bool)
            if int(valid_l.sum()) >= 2:
                hw_l = np.asarray(
                    [curve_out[i] - min_out[i] for i in range(len(rows_out))],
                    dtype=float,
                )
                interp_hw_l = np.interp(rows_arr, rows_arr[valid_l], hw_l[valid_l])
                for i in range(len(rows_out)):
                    if occ_left[i]:
                        min_out[i] = max(0.0, min(min_out[i], curve_out[i] - float(interp_hw_l[i])))
        if any(occ_right):
            valid_r = np.asarray([not o for o in occ_right], dtype=bool)
            if int(valid_r.sum()) >= 2:
                hw_r = np.asarray(
                    [max_out[i] - curve_out[i] for i in range(len(rows_out))],
                    dtype=float,
                )
                interp_hw_r = np.interp(rows_arr, rows_arr[valid_r], hw_r[valid_r])
                for i in range(len(rows_out)):
                    if occ_right[i]:
                        max_out[i] = min(float(rw - 1), max(max_out[i], curve_out[i] + float(interp_hw_r[i])))

    # 独立分离式 95% 虚线包络定向追踪：
    # 当 95% 置信区间是两条与中值线间存在 >4px 白隙的细虚线（常见于无灰云填充的 Bchron/OxCal 线图）时，
    # 向外连通扫描会在白隙处提前停步；此处在两侧探测连续存在的独立细边界并在确认覆盖 >=25% 行后定向串联。
    if len(rows_out) >= 10:
        max_detach_gap = max(24, int(round(half_window * 0.65)))
        det_left_rows: list[int] = []
        det_left_xs: list[float] = []
        det_right_rows: list[int] = []
        det_right_xs: list[float] = []

        for idx, row in enumerate(rows_out):
            prof = closed_env[row]
            c_min = int(np.floor(min_out[idx]))
            c_max = int(np.ceil(max_out[idx]))
            lo_search = max(0, c_min - max_detach_gap)
            hi_search = min(rw - 1, c_max + max_detach_gap)

            # 左侧独立细边界（距连通边界 5..max_detach_gap px，宽度 <= 8px）
            if c_min - 5 >= lo_search:
                left_slice = prof[lo_search : c_min - 4]
                l_runs = _contiguous_runs(left_slice >= thr_loose)
                # 取离中值线最近的一条细边界
                for r0, r1 in reversed(l_runs):
                    if (r1 - r0 + 1) <= 8:
                        det_left_rows.append(row)
                        det_left_xs.append(float(lo_search + 0.5 * (r0 + r1)))
                        break

            # 右侧独立细边界
            if c_max + 5 <= hi_search:
                right_slice = prof[c_max + 5 : hi_search + 1]
                r_runs = _contiguous_runs(right_slice >= thr_loose)
                for r0, r1 in r_runs:
                    if (r1 - r0 + 1) <= 8:
                        det_right_rows.append(row)
                        det_right_xs.append(float(c_max + 5 + 0.5 * (r0 + r1)))
                        break

        rows_np = np.asarray(rows_out, dtype=float)
        if len(det_left_rows) / len(rows_out) >= 0.25:
            dl_arr = np.asarray(det_left_xs, dtype=float)
            if len(dl_arr) >= 5:
                dl_arr = median_filter(dl_arr, size=min(7, len(dl_arr) // 2 * 2 + 1))
            interp_l = np.interp(rows_np, np.asarray(det_left_rows, dtype=float), dl_arr)
            for idx in range(len(rows_out)):
                min_out[idx] = min(min_out[idx], float(interp_l[idx]))

        if len(det_right_rows) / len(rows_out) >= 0.25:
            dr_arr = np.asarray(det_right_xs, dtype=float)
            if len(dr_arr) >= 5:
                dr_arr = median_filter(dr_arr, size=min(7, len(dr_arr) // 2 * 2 + 1))
            interp_r = np.interp(rows_np, np.asarray(det_right_rows, dtype=float), dr_arr)
            for idx in range(len(rows_out)):
                max_out[idx] = max(max_out[idx], float(interp_r[idx]))

    return rows_out, curve_out, min_out, max_out


@dataclass(frozen=True)
class _CurveSelection:
    """选定的中值追踪结果（四元组）与选它的理由。"""

    row_idx: list[int]
    x_curve: list[float]
    x_min: list[float]
    x_max: list[float]
    use_chroma: bool
    chroma_mode_reason: str


def _select_curve_channel(
    smoothed: np.ndarray,
    chroma_smoothed: np.ndarray,
    thr_dark: float,
    thr_chroma: float,
    thr_loose: float,
    chroma_available: bool,
    curve_channel: str,
    erased_blue_mask: np.ndarray | None = None,
) -> _CurveSelection:
    """段 8 的后半：两通道各追一遍 → 按行覆盖率决定用哪个定位中值 → 收紧包络窗口。

    判据是「实测两通道各覆盖多少行」，不是阈值化代理统计：色笔既可能是中值线、
    也可能是测年概率条，两者都很细，能分开它们的只有各自占了多少面板高度。
    「低于 5 行即报错」也在这里，因为那是选择结果的合法性判据。
    """
    rw = smoothed.shape[1]
    # Decide which response locates the median by *measuring* both, not by thresholding
    # proxy statistics. A chromatic stroke can be either the plotted curve or a set of
    # dating-point probability bars, and both are thin; what separates them is how much of
    # the panel height each one spans. Tracing both channels with a generous window and
    # comparing how many rows each covers decides it directly.
    #
    # Measured on the bundled figures: a red dashed median covers 70% as many rows as the
    # darkness trace, while blue dating-point bars reach only 23% -- a 3x separation, so the
    # cut sits at 0.55 with margin on both sides. A heuristic thickness test alone picked
    # chroma for the dating-bar figure and dragged the trace along the wrong feature.
    generous = max(2, int(round(rw * 0.45)))
    row_idx, x_curve, x_min, x_max = _trace_curve(
        smoothed, smoothed, thr_dark, thr_loose, generous, erased_blue_mask=erased_blue_mask
    )
    use_chroma = False
    chroma_mode_reason = "figure carries no chromatic stroke"

    forced = str(curve_channel or "auto").lower()
    if forced not in ("auto", "chroma", "darkness"):
        raise ValueError(
            f"curve_channel must be 'auto', 'chroma' or 'darkness' (got {curve_channel!r})."
        )
    if forced == "chroma" and not chroma_available:
        raise ValueError(
            "curve_channel='chroma' was requested, but this figure carries no chromatic "
            "stroke (no pixel deviates enough from grey). Use 'auto' or 'darkness'."
        )

    if chroma_available:
        c_rows, c_curve, c_min, c_max = _trace_curve(
            chroma_smoothed,
            smoothed,
            thr_chroma,
            thr_loose,
            generous,
            allow_row_adaptive=True,
            erased_blue_mask=erased_blue_mask,
        )
        span_ratio = len(c_rows) / max(1, len(row_idx))
        auto_prefers_chroma = len(c_rows) >= 5 and span_ratio >= 0.55

        if forced == "chroma":
            if len(c_rows) < 5:
                raise ValueError(
                    f"curve_channel='chroma' was requested, but the chromatic trace found "
                    f"only {len(c_rows)} usable rows. Try 'auto' or 'darkness'."
                )
            row_idx, x_curve, x_min, x_max = c_rows, c_curve, c_min, c_max
            use_chroma = True
            chroma_mode_reason = (
                f"forced to chroma by the caller; automatic selection would have "
                f"{'chosen it' if auto_prefers_chroma else f'rejected it (row ratio {span_ratio:.2f})'}"
            )
        elif forced == "darkness":
            chroma_mode_reason = (
                "forced to darkness by the caller; automatic selection would have "
                f"{'chosen chroma (row ratio ' + format(span_ratio, '.2f') + ')' if auto_prefers_chroma else f'rejected chroma (row ratio {span_ratio:.2f})'}"
            )
        elif auto_prefers_chroma:
            row_idx, x_curve, x_min, x_max = c_rows, c_curve, c_min, c_max
            use_chroma = True
            chroma_mode_reason = f"chromatic stroke spans {len(c_rows)} rows vs {len(row_idx)} for darkness"
        else:
            chroma_mode_reason = (
                f"chromatic strokes span only {len(c_rows)} rows vs {len(row_idx)} for "
                f"darkness (ratio {span_ratio:.2f}); chromatic pixels are probably dating "
                f"distributions or a legend, not the median line"
            )
    elif forced == "darkness":
        chroma_mode_reason = "forced to darkness by the caller"

    # Tighten the envelope window once the median channel is settled.
    if len(row_idx) >= 5:
        observed = 0.5 * (np.asarray(x_max) - np.asarray(x_min))
        typical = float(np.median(observed))
        if typical > 0:
            tightened = int(np.clip(np.ceil(typical * 3.0) + 4, 6, max(6, generous)))
            ch = chroma_smoothed if use_chroma else smoothed
            th = thr_chroma if use_chroma else thr_dark
            row2, curve2, min2, max2 = _trace_curve(
                ch, smoothed, th, thr_loose, tightened, erased_blue_mask=erased_blue_mask
            )
            if len(row2) >= 5:
                row_idx, x_curve, x_min, x_max = row2, curve2, min2, max2

    if len(row_idx) < 5:
        raise ValueError(
            "Age-depth extraction found fewer than 5 usable rows. Verify the four "
            "calibration points sit on the plot axes and that the depth range overlaps "
            "the drawn curve."
        )
    return _CurveSelection(
        row_idx=row_idx,
        x_curve=x_curve,
        x_min=x_min,
        x_max=x_max,
        use_chroma=use_chroma,
        chroma_mode_reason=chroma_mode_reason,
    )


def _rows_to_model(
    row_idx: list[int],
    x_curve: list[float],
    x_min: list[float],
    x_max: list[float],
    *,
    rw: int,
    ry0: int,
    rx0: int,
    calibrator: AgeDepthAxisCalibrator,
    selection: _CurveSelection,
    enforce_monotonic: bool,
    age_increases_downcore: bool | None,
    curve_type: str,
    envelope_type: str,
    cal_curve: str,
    notes: str,
    roi_source: str,
    axis_orientation: str = "x_age_y_depth",
) -> AgeDepthModel:
    """段 9-12：离群剔除 → 插值 → 单位换算 → 单调化，并组装 AgeDepthModel。

    两处「宁可报错也不猜」的判据也在这里：
    - 观测行占比 < 35% 就拒绝：否则整条曲线主要是插值编出来的，下游看不出来；
    - 相邻层位与声明方向的一致性 < 55% 就拒绝：isotonic 会把它压成一条常数线，
      反而把「方向声明错了」这件事藏起来。
    """
    use_chroma = selection.use_chroma
    chroma_mode_reason = selection.chroma_mode_reason
    # ---- 9. Outlier rejection against a running median ----------------------
    rows_arr = np.asarray(row_idx, dtype=float)
    curve_arr = np.asarray(x_curve, dtype=float)
    min_arr = np.asarray(x_min, dtype=float)
    max_arr = np.asarray(x_max, dtype=float)

    # 离群点检测采用较长滑动窗口识别与主线脱靶的孤立噪点
    win_outlier = min(31, len(curve_arr) // 2 * 2 + 1)
    if win_outlier >= 5:
        baseline = median_filter(curve_arr, size=win_outlier)
        tol = max(6.0, 0.06 * rw)
        keep = np.abs(curve_arr - baseline) <= tol
        if keep.sum() >= 5:
            rows_arr, curve_arr = rows_arr[keep], curve_arr[keep]
            min_arr, max_arr = min_arr[keep], max_arr[keep]

    # Rows the tracer actually observed, before any gap interpolation. Everything below
    # measures against this, because after interpolation the array is contiguous by
    # construction and any coverage statistic computed on it reads a meaningless 100%.
    observed_rows = int(rows_arr.size)
    observed_span = (
        float(rows_arr.max() - rows_arr.min() + 1.0) if rows_arr.size else 0.0
    )
    observed_fraction = observed_rows / max(1.0, observed_span)

    # Refuse a trace that is mostly interpolation. A handful of surviving rows over a tall
    # panel produces a smooth-looking curve that is almost entirely invented between them,
    # and nothing downstream can tell. Measured on real figures, a genuine trace observes
    # at least ~55% of its own span, so 0.35 leaves room for genuinely dashed or broken
    # curves while catching "the channel found 36 rows out of 680".
    if rows_arr.size and observed_fraction < 0.35:
        raise ValueError(
            f"The '{'chroma' if use_chroma else 'darkness'}' channel only observed "
            f"{observed_rows} of {int(observed_span)} rows ({observed_fraction:.0%}); the "
            f"rest would be interpolated rather than traced. Try the other channel, widen "
            f"the depth range, or mark the problem region with the eraser."
        )

    # ---- 10. Interpolate the gaps onto every row in the window --------------
    full_rows = np.arange(rows_arr.min(), rows_arr.max() + 1, dtype=float)
    curve_f = np.interp(full_rows, rows_arr, curve_arr)
    min_f = np.interp(full_rows, rows_arr, min_arr)
    max_f = np.interp(full_rows, rows_arr, max_arr)

    # 从第一性原理出发：Bacon / Bchron 年代模型在物理上为分段线性（层段内速率恒定、仅在测年点/层界处转折）。
    # 改用 Ramer-Douglas-Peucker（rdp_vertical, epsilon=0.75px）提取中值线真实几何拐点并在拐点间线性连接，
    # 彻底消除一维 median_filter 在斜线上制造的阶梯波折，同时保留真实转折角与 Bchron 阶梯。
    if len(curve_f) >= 3:
        from .curve import rdp_vertical

        knot_idx = rdp_vertical(full_rows, curve_f, epsilon=0.75)
        if len(knot_idx) >= 2:
            curve_f = np.interp(full_rows, full_rows[knot_idx], curve_f[knot_idx])
    win_smooth = min(5, len(curve_f) // 2 * 2 + 1)

    # 包络线形态学净化与平滑：
    # 1. 采用一维形态学开/闭滤波精准消除黑色箱线/测年点引起的外凸尖刺与残留虚线留白微隙
    win_morph = int(np.clip(len(curve_f) // 35 * 2 + 1, 15, 35))
    if len(curve_f) >= win_morph:
        max_f = grey_opening(max_f, size=win_morph)
        min_f = grey_closing(min_f, size=win_morph)

    # 2. 结合中值滤波与轻量均值平滑消除阶梯效应，保持 95% 置信区间边界光滑自然
    if len(curve_f) >= 7:
        max_f = uniform_filter1d(median_filter(max_f, size=7), size=5)
        min_f = uniform_filter1d(median_filter(min_f, size=7), size=5)
    elif win_smooth >= 3:
        min_f = median_filter(min_f, size=win_smooth)
        max_f = median_filter(max_f, size=win_smooth)

    # 3. 强制包络线在像素空间严格包裹中值线
    min_f = np.minimum(min_f, curve_f)
    max_f = np.maximum(max_f, curve_f)

    # Row / column indices above are relative to the search window; the calibrator and
    # the canvas overlay both work in absolute image pixels, so offset them back.
    abs_rows = full_rows + float(ry0)
    abs_curve = curve_f + float(rx0)
    abs_min = min_f + float(rx0)
    abs_max = max_f + float(rx0)

    # ---- 11. Convert to scientific units -----------------------------------
    phys_depths = np.asarray(calibrator.px2depth(abs_rows), dtype=float)
    phys_ages = np.asarray(calibrator.px2age(abs_curve), dtype=float)
    phys_age_lo = np.asarray(calibrator.px2age(abs_min), dtype=float)
    phys_age_hi = np.asarray(calibrator.px2age(abs_max), dtype=float)

    true_min = np.minimum(phys_age_lo, phys_age_hi)
    true_max = np.maximum(phys_age_lo, phys_age_hi)

    # ---- 12. Enforce monotonic age versus depth ----------------------------
    order = np.argsort(phys_depths)
    depths_sorted = phys_depths[order]
    ages_sorted = phys_ages[order]
    min_sorted = true_min[order]
    max_sorted = true_max[order]

    # The prior is "age moves monotonically with depth". Which way it moves is a property of
    # the traced curve, NOT of the axes: the calibration only says what a pixel means, while
    # the direction in depth-age space comes from which way the drawn curve runs. Two figures
    # with identical axis directions can trace opposite directions. So the default reads the
    # curve itself -- robustly, by the sign of the median pairwise slope over the whole trace
    # -- and the caller may force either direction or let the curve decide (the default).
    # Median of pairwise slopes over a subsample: insensitive to local wiggles and to the
    # flat segments an envelope-boundary trace leaves behind, unlike a bare endpoint sign.
    observed_direction, observed_reason = _observed_age_direction(
        depths_sorted, ages_sorted
    )

    if age_increases_downcore is None:
        resolved_direction = observed_direction
        direction_reason = observed_reason
    else:
        resolved_direction = bool(age_increases_downcore)
        if observed_direction == resolved_direction:
            direction_reason = f"forced by the caller, agreeing with the traced curve ({observed_reason})"
        else:
            direction_reason = (
                f"forced by the caller against the traced curve, which "
                f"{'increases' if observed_direction else 'decreases'} downcore "
                f"({observed_reason})"
            )

    # ``depths_sorted`` is already ordered from shallowest to deepest physical depth,
    # so age increases along ``depths_sorted`` iff ``resolved_direction`` is True,
    # regardless of which way depth pixels run on screen.
    ascending = bool(resolved_direction)

    if enforce_monotonic and ages_sorted.size >= 3:
        # Guard against a misdeclared age direction. Isotonic regression happily "fixes"
        # data that runs the other way by flattening it, which would return a degenerate
        # constant chronology with no signal that anything was wrong. Check the raw trend
        # against the direction first and refuse instead.
        raw_diffs = np.diff(ages_sorted)
        agreement = (
            float((raw_diffs >= 0).mean())
            if ascending
            else float((raw_diffs <= 0).mean())
        )
        if agreement < 0.55:
            declared = "increases" if resolved_direction else "decreases"
            observed = (
                "decreases" if float((raw_diffs >= 0).mean()) < 0.5 else "increases"
            )
            raise ValueError(
                f"The curve contradicts the age direction ({direction_reason}): the "
                f"calibration says age {declared} downcore, but the extracted curve "
                f"{observed} downcore ({agreement:.0%} of adjacent horizons agree). Either "
                f"the two age calibration points are on the wrong ticks, or the trace "
                f"locked onto the wrong stroke -- check the channel diagnostic, and force "
                f"the direction explicitly if the figure really runs the other way."
            )

        target = ages_sorted if ascending else ages_sorted[::-1]
        fitted = _pava_increasing(target)
        ages_sorted = fitted if ascending else fitted[::-1]

        # Rebuild the envelope around the regularised median, then re-impose ordering.
        centre = ages_sorted
        lo = np.minimum(min_sorted, centre)
        hi = np.maximum(max_sorted, centre)
        # The envelope must be ordered the same way; otherwise a wiggle can invert it.
        if ascending:
            min_sorted = _pava_increasing(lo)
            max_sorted = _pava_increasing(hi)
            max_sorted = np.maximum(max_sorted, centre)
        else:
            min_sorted = _pava_increasing(lo[::-1])[::-1]
            max_sorted = _pava_increasing(hi[::-1])[::-1]
            max_sorted = np.maximum(max_sorted, centre)

    # Restore the original row order so pixel tracks stay aligned with the serialized arrays.
    inv = np.empty_like(order)
    inv[order] = np.arange(order.size)
    phys_depths = depths_sorted[inv]
    phys_ages = ages_sorted[inv]
    true_min = min_sorted[inv]
    true_max = max_sorted[inv]

    model = AgeDepthModel(
        depths=phys_depths,
        ages=phys_ages,
        age_lower=true_min,
        age_upper=true_max,
        curve_type=curve_type,
        envelope_type=envelope_type,
        depth_unit=calibrator.depth_unit,
        age_unit=calibrator.age_unit,
        cal_curve=cal_curve,
        notes=notes,
        axis_orientation=axis_orientation,
    )
    age_px_flipped = calibrator.px2age(1.0) < calibrator.px2age(0.0)
    if axis_orientation == "x_depth_y_age":
        model.px_x = abs_rows
        model.px_y_curve = abs_curve
        model.px_y_lower = abs_max if age_px_flipped else abs_min
        model.px_y_upper = abs_min if age_px_flipped else abs_max
    else:
        model.px_y = abs_rows
        model.px_x_curve = abs_curve
        model.px_x_lower = abs_min
        model.px_x_upper = abs_max
    # Which response located the median, for diagnostics and for the UI to report honestly
    # when a figure fell back to darkness despite carrying colour.
    model.curve_channel = "chroma" if use_chroma else "darkness"
    model.curve_channel_reason = chroma_mode_reason
    # Fraction of the traced span the channel actually observed; the remainder is
    # interpolated. Reported so a mostly-interpolated curve is visible rather than silent.
    model.observed_row_fraction = round(float(observed_fraction), 4)
    #: How the search region was derived, so a fallback to the weaker basis is visible.
    model.roi_source = roi_source
    #: The resolved age direction and why, so a deduction is auditable in the UI instead of
    #: being an invisible default. The UI shows this and offers it as a manual override.
    model.age_increases_downcore = bool(resolved_direction)
    model.age_direction_reason = direction_reason

    return model


def extract_age_depth_model(
    image: Image.Image | np.ndarray,
    calibrator: AgeDepthAxisCalibrator,
    roi_box: tuple[int, int, int, int] | list[int] | None = None,
    curve_type: str = "median",
    envelope_type: str = "95_hpd",
    cal_curve: str = "IntCal20",
    notes: str = "",
    depth_range: tuple[float, float] | list[float] | None = None,
    exclude_mask: np.ndarray | None = None,
    dark_threshold: float | None = None,
    loose_threshold: float = 240.0,
    enforce_monotonic: bool = True,
    age_increases_downcore: bool | None = None,
    curve_channel: str = "auto",
    retain_frac: float = 0.30,
    axis_orientation: str = "x_age_y_depth",
) -> AgeDepthModel:
    """Extracts the central best-fit line and the uncertainty envelope from an age-depth diagram.

    An age-depth curve is a single-valued function of depth (one x per row) and is
    physically monotonic (age never decreases downcore). The extractor therefore works
    row by row instead of relying on global connected components, which collapse on
    every common Bacon / Bchron rendering:

    * a filled grey MCMC cloud fuses into one blob whose darker outline defeats a
      "darkest pixel per row" median estimator;
    * a Bchron-style plot drawn as many thin grey lines is not connected at all, so the
      largest component is an arbitrary single realisation;
    * a solid plot frame merges with the envelope and turns the per-row extent into the
      frame edges.

    The pipeline is:

    1. Clip the search window to the calibration rectangle, the depth range, and any
       caller-supplied exclusion mask.
    2. Erase long axis / grid lines detected as columns that are dark over most of the
       window height.
    3. Smooth vertically to bridge dashed envelope outlines.
    4. Per row, pick the contiguous run with the greatest integrated darkness under a
       dark threshold (the median line) and expand it under a loose threshold to obtain
       the envelope extent.
    5. Reject outliers against a running median, interpolate gaps (hiatuses), and apply
       isotonic regression so age is non-decreasing in depth.
    6. Optionally resample onto a regular depth grid.

    Parameters
    ----------
    image:
        Diagram PIL Image or NumPy RGB / greyscale array.
    calibrator:
        AgeDepthAxisCalibrator providing pixel-to-scientific conversions.
    roi_box:
        Optional (x0, y0, x1, y1) search window. Defaults to the calibration rectangle.
    depth_range:
        Optional (min_depth, max_depth) clip applied *in scientific depth units*,
        independent of the calibration points, so a user may calibrate against the full
        axis while extracting only the analysed section.
    exclude_mask:
        Optional boolean array shaped like the image; ``True`` marks pixels to ignore
        (equivalent to an eraser brush over labels, legends or dating-point panels).
    dark_threshold:
        Darkness floor (0-255) selecting the median line. Auto-detected via Otsu if omitted.
    loose_threshold:
        Greyscale ceiling (0-255) used to bound the envelope extent.
    enforce_monotonic:
        Apply isotonic regression so extracted age is monotonic in depth.
    age_increases_downcore:
        Direction of that monotonicity. ``True`` for BP-style axes ("cal yr BP", "ka BP",
        "yr b2k"), which increase downcore; ``False`` for AD/CE-style axes, which increase
        upcore so age decreases downcore.

        ``None`` (default) deduces it from the four calibration points, which already fix
        the sign of d(age)/d(depth) -- see
        ``AgeDepthAxisCalibrator.infer_age_increases_downcore``. A caller may still force
        either direction to override the deduction on an unusual figure. The resolved value
        and the reasoning are reported on the returned model via
        ``age_increases_downcore`` / ``age_direction_reason``.
    curve_channel:
        Which response locates the median line.

        ``"auto"`` (default) traces both the darkness and the chromatic channel and picks
        whichever covers more of the panel height, which is the right answer for the
        rendering styles seen so far. ``"chroma"`` / ``"darkness"`` force one channel, as a
        manual override for a figure where the automatic comparison picks wrong -- the
        chosen channel and the reason are reported on the returned model via
        ``curve_channel`` / ``curve_channel_reason``.
    retain_frac:
        Margin applied when the axis rules cannot be used, as a fraction of each calibrated
        span. Only a fallback: the primary search region comes from the axis rule extents
        and is deliberately independent of the calibration points.
    """
    if axis_orientation not in ("x_age_y_depth", "x_depth_y_age"):
        raise ValueError(
            f"axis_orientation must be 'x_age_y_depth' or 'x_depth_y_age', got {axis_orientation!r}."
        )

    work_image: Image.Image | np.ndarray = image
    work_roi_box = roi_box
    work_exclude_mask = exclude_mask
    if axis_orientation == "x_depth_y_age":
        # Transpose spatial axes so the row-wise tracer operates along depth (X -> row)
        # and traces age along columns (Y -> col) without duplicating CV logic.
        if isinstance(image, Image.Image):
            work_image = np.array(image.convert("RGB")).swapaxes(0, 1)
        else:
            work_image = np.asarray(image).swapaxes(0, 1)
        if roi_box is not None:
            work_roi_box = (roi_box[1], roi_box[0], roi_box[3], roi_box[2])
        if exclude_mask is not None:
            work_exclude_mask = np.asarray(exclude_mask, dtype=bool).T

    window = _prepare_search_window(
        work_image, calibrator, work_roi_box, depth_range, retain_frac
    )
    img_arr = window.img_arr
    gray_full = window.gray_full
    rx0, ry0, rx1, ry1 = window.rx0, window.ry0, window.rx1, window.ry1
    roi_source = window.roi_source
    h, w = img_arr.shape[:2]
    response = _build_response_channels(window, work_exclude_mask)
    dark = response.dark
    chroma = response.chroma
    smoothed = response.smoothed
    chroma_smoothed = response.chroma_smoothed
    use_chroma = response.use_chroma
    chroma_mode_reason = response.chroma_mode_reason
    chroma_available = response.chroma_available
    rh, rw = smoothed.shape

    thresholds = _resolve_thresholds(response, dark_threshold, loose_threshold)
    dark_threshold = thresholds.dark_threshold
    thr_dark = thresholds.thr_dark
    thr_loose = thresholds.thr_loose
    thr_chroma = thresholds.thr_chroma

    # ---- 8. Per-row profile extraction --------------------------------------

    selection = _select_curve_channel(
        smoothed,
        chroma_smoothed,
        thr_dark,
        thr_chroma,
        thr_loose,
        chroma_available,
        curve_channel,
        erased_blue_mask=response.erased_blue_mask,
    )
    row_idx = selection.row_idx
    x_curve = selection.x_curve
    x_min = selection.x_min
    x_max = selection.x_max
    use_chroma = selection.use_chroma
    chroma_mode_reason = selection.chroma_mode_reason
    return _rows_to_model(
        row_idx,
        x_curve,
        x_min,
        x_max,
        rw=rw,
        ry0=ry0,
        rx0=rx0,
        calibrator=calibrator,
        selection=selection,
        enforce_monotonic=enforce_monotonic,
        age_increases_downcore=age_increases_downcore,
        curve_type=curve_type,
        envelope_type=envelope_type,
        cal_curve=cal_curve,
        notes=notes,
        roi_source=roi_source,
        axis_orientation=axis_orientation,
    )
