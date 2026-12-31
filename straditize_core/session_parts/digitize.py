"""Digitization and control points session mixin."""

from __future__ import annotations

from bisect import bisect_right
from typing import Any, Sequence

import numpy as np

try:
    from scipy.interpolate import PchipInterpolator
except ImportError:
    PchipInterpolator = None

try:
    from scipy.signal import find_peaks
except ImportError:
    find_peaks = None

from ..curve import (
    VERTICAL_TOLERANCE_PX,
    classify_column_resolution,
    detect_turning_points_vertical,
    enforce_error_bound,
    prune_axis_pileups,
    prune_slope_noise,
    smooth_subpixel_slope_jitter,
    subpixel_line_centroid,
)
from ..digitize import (
    _axis_ink_offsets,
    _band_components,
    _band_is_filled,
    _effective_baseline_tol,
    _line_own_offset,
    _own_run_last_offset,
    _run_bounds,
    _without_axis_ink,
    compute_column_luminance_levels,
    interpolate_hlines,
    subpixel_edge_offset,
)
from ..line_reader_2d import enhance_line_profile
from .layers import store_layer_pair
from .xscale import _resolve_column_group, resolve_axis_stroke, resolve_column_scale
from ..protocol import (
    INVALID_PARAMS,
    STATE_ERROR,
    JsonRpcError,
)

#: 四种画法。与 `plot_type`、底层 `digitize_column` 共用同一套单数命名。
PLOT_TYPES: tuple[str, ...] = ("area", "line", "bar", "symbol")

#: 支持的读取器类型 = 四种画法 + 一种读取策略。
#: `area_exaggerated` 读的仍是面积图，但同一列被画了两层（内线真实值，外线夸大参考线），
#: 采用五态双轨互补读取器实现高精度提取与防截断削边回退。
READER_TYPES: tuple[str, ...] = PLOT_TYPES + ("area_exaggerated",)

#: 历史别名 → 规范名。只在此处出现一次：让别名集中在一个入口被消解，
#: 而不是散进每个分支判断（那样 `bar` 曾静默落到 else 走均值，P-04）。
_READER_ALIASES: dict[str, str] = {"bars": "bar", "symbols": "symbol"}

# ---- `area_exaggerated` 的五态判据常量 ----
_EXAG_INNER_ANCHOR_TOL_PX = 5
_EXAG_OUTER_MIN_GAP_PX = 2
_EXAG_RATIO_ORIGIN_OFFSET_PX = 1.0
_EXAG_INNER_MIN_WIDTH_PX = 4
_EXAG_OUTER_EDGE_MARGIN_PX = 3
_EXAG_SEP_RATIO_RANGE = (2.0, 7.0)
_EXAG_SELFCHECK_RANGE = (3.0, 5.5)
_EXAG_NEIGHBOUR_ROWS = 10

# ── Viterbi 连续折线追踪：结构判据与代价项 ─────────────────────────────
# 这些数字是**载荷行为**（14 张真实切片调通的就是它们），不是样式偏好：改一个就
# 会动选点。集中命名是为了能搜、能在评审里指出改哪一条，而不是散在 400 行函数体里
# 变成"看起来像随手写的数字"。**数值与命名引入时逐字相同**（golden digest 不变）。
#
# 混合列判据（1x 填充 + 夸张外轮廓）：两次统计用同一口径，避免两处各写一份分母。
_MULTI_RUN_MIN_ROWS = 5              # 至少这么多行存在 ≥2 段分离墨迹
_MULTI_RUN_MIN_FRACTION = 0.10       # …占有效墨迹行的比例
_HYBRID_BASELINE_MIN_ROWS = 5
_HYBRID_BASELINE_FRACTION = 0.45     # 紧贴基线的暗填充必须覆盖 ≥45% 行
_HYBRID_BASELINE_TOL_PX = 4          # 「贴基线」容差（工作坐标，×upsample）
# 连通域纵向跨度：短于它的是散点/小圆圈，不足以当"连续轮廓"
_CURVE_YSPAN_FRACTION = 0.12
_CURVE_YSPAN_MIN_PX = 10
_CURVE_YSPAN_MAX_PX = 30
# 垂直参考线（列内竖线/未切净的左 Y 轴）判定
_VREF_MIN_COVERAGE = 0.28            # 占据行比例下限
_VREF_MAX_RUN_PX = 8                 # 单行横向宽度上限（px）：相邻列的左轴粗实测 7px，5px 会漏判
_VREF_NARROW_FRACTION = 0.65         # 占据行里"窄"的比例下限
_VREF_PENALTY = 45.0                 # 足够大：参考线只能是"没有其它候选"时的选择
_BORDER_NOISE_PENALTY = 45.0         # 右边界外侧杂块（邻列轴头/标签残端）的惩罚
_BORDER_NOISE_MARGIN_PX = 2          # 「贴右边界」判定：距离列右缘 <= _EDGE_GUARD_MARGIN_PX + 本值
_BORDER_NOISE_AREA_FRACTION = 0.05   # 连通域面积 <= 本列最大连通域的 5% 才算杂块（真实满格峰属于大填充/曲线本体）
# 逐行候选代价项
_SPINE_PENALTY = 12.0                # 落在轴线侧的墨迹
_WIDTH_PENALTY = 2.0                 # 过宽的实心段（超过 _WIDTH_PENALTY_OVER_PX）
_WIDTH_PENALTY_OVER_PX = 8.0
_AREA_NORM_WEIGHT = 8.0              # 连通域面积归一后的权重
_GRAY_WEIGHT = 6.0                   # 行平均灰度权重（越浅越不可信）
# 整行跳过（横线）与边缘护条
_FULL_LINE_FRACTION = 0.92           # 单条连续段 ≥92% 列宽 ⇒ 横线
_FULL_LINE_MIN_WIDTH_PX = 12         # 仅在列宽 ≥12px（×upsample）时启用该判据
_EDGE_GUARD_WIDTH_PX = 10
_EDGE_GUARD_MARGIN_PX = 2            # 距右边界多少 px 内的段视为边框
# 「实墨迹」灰度上限（0–1）：排除浅灰散点/空心圆
_CONTINUOUS_GRAY_MAX = 0.60
_CONTINUOUS_GRAY_STRICT = 0.58       # hybrid 列：右侧只要有实墨即算外轮廓
_EXAGG_PENALTY = 26.0                # 已确定右侧有连续外轮廓时的左侧段惩罚
# Viterbi 转移代价
_TRANS_DX_SCALE = 0.6                # 水平跳变权重缩放
_TRANS_DX_CAP_PX = 15.0              # 水平跳变的线性段上限
_TRANS_DX_CAP_PENALTY = 0.05
# 峰尖/谷底回弹
_TIP_MAX_SPAN_ROWS = 4               # 向前后最多看几行判断"离开突刺块"
_TIP_MIN_WIDTH_PX = 3.0              # 突刺块最小宽度
_TIP_EDGE_FRACTION = 0.35            # 「入/出点在内侧」的相对位置判据
_TIP_GRAY_FRACTION = 0.45            # 端头灰度不深于 背景 + 0.45×动态范围
_TIP_GRAY_MIN_RANGE = 10.0

# 夸大列"外线断开"判据的常量（全部可判定，没有"大致/适当"）。
#
# 现场（`.recon_20261117`，3591×2003 孢粉图）：Picea/Pinus/Betula/Quercus 四列把同一组
# 数据画了两层——贴轴的填充/曲线（**内线** = 真值，宽 4–8px）与外侧放大曲线（**外线**
# = 真值 × mult）。取数读"本行最右墨迹"，外线断开的那几行就退化成内线（recon 实测
# Quercus y=1212–1221 连续 10 行；轴墨迹跨 939..943 即 5px，曲线静止位 x=944）。
#
# 每个常量的含义：
#   _INNER_RUN_START_TOL_PX      内线贴轴：段起点距列左缘 ≤ 5px（轴芯 1–5px + 填充）
#   _BROKEN_INNER_MAX_WIDTH_PX   内线（轴 + 填充）宽度上界 8px；内外线相接时的单段实测
#                                19–33px，落在 8px 之外 → 不会被当成断线补倍率
#   _INNER_WIDTH_MEDIAN_FACTOR   单段宽度 ≤ 1.5 × 内线宽中位数（见下"基准"）
#   _OUTER_DIST_SLACK_PX         比值判据余量：内线距 ≤ 中位(外线距/内线距) × 内线距 + 2px
#   _BROKEN_MIN_INNER_DIST_PX    **可分辨性下界**：内线距 0 点 < 4px 的行一律不改
#                                （见下"为什么小值行必须放着不动"）
#   _BROKEN_OUTER_CLEARANCE_PX   外线该在的位置必须真的空出 4px 以上余量，否则不改
#
# 宽中位数的基准：优先取**有外线的行**（两段行）的内线宽；整列都没有外线时退化为
# 全列首段宽度。后者对应"这一列的外线整条断裂"——此时"外线缺失"在每一行都成立，
# 不能因为没有一行带外线就不补（合成图用例 2 钉的就是这个分支）。
#
# 为什么小值行必须放着不动（可分辨性下界）：值很小时内线距 0 点只有 1–3px，放大
# mult 倍后外线也只偏 5–15px，两条线在扫描件上常常被抗锯齿并成**一段**——此时"外线
# 断了"和"内外线贴在一起"在像素上不可分。把它当断线补偿等于把 1px 的小值乘成 5px，
# 比不补更错（这是判据唯一的错误方向，必须堵死）。所以内线距 < 4px 的行只登记进
# `ambiguous_rows`、不改读数：它们的读数由"最右墨迹"给出，外线在就仍然正确。
# 下界取 4 不是拍的：现场图上对这些候选行，把"外线应在位置"（0 点 + 5×内线距）逐行取样，
# 灰度 p10/p50/p90 = 255/255/255，**100% 是纯白**（Picea 229 行、Pinus 221、Betula 58、
# Quercus 484）—— 外线是真没画，不是浅到二值阈值 200 以下。所以"外线缺失"的判断成立，
# 补偿不是把噪声当信号。反过来说：判据一旦把下界抬到 5px，就会漏掉这些确实断线的行
# （实测 Picea 139 → 69）。
_INNER_RUN_START_TOL_PX = 5
_BROKEN_INNER_MAX_WIDTH_PX = 8
_INNER_WIDTH_MEDIAN_FACTOR = 1.5
_OUTER_DIST_SLACK_PX = 2.0
_BROKEN_MIN_INNER_DIST_PX = 4.0
_BROKEN_OUTER_CLEARANCE_PX = 4.0


#: 首/末行「贴轴锚定」的像素容差（`chosen` 是像素坐标，换算后的轴侧 cutoff 才是同量纲）。
_ANCHOR_AXIS_TOL_PX = 6.0


def _work_to_px(value: float, upsample: int) -> float:
    """上采样**工作坐标** → **像素坐标**（本模块唯一的换算入口）。

    ## 为什么必须收口成一处（2026-12-14 实测缺陷）

    Viterbi 链条里同时存在两套坐标：`chosen` / `cx` / `cx_tip` 是**像素**（列内 px），
    而 `band_work` / `spine_cutoff` / `vref_cols` / `comp_yspan` 是**工作（上采样）**
    坐标。两套混用不会报错、也不会被任何断言拦住，只会在 `upsample == 2`（窄列 +
    灰度图，low/medium 分辨率）时把阈值**放宽一倍**：判据在 1:1 上成立、在 2× 上失效。

    事故形态就是 `anchor_top_to_axis`：拿像素的 `chosen[0]` 去比工作坐标的
    `spine_cutoff`，于是一条离开 Y 轴 15px 的浮动折线被判成「贴轴」，首末外侧行被
    拉回 `c_start` —— 分辨率一变，同一条曲线的读数就变。

    像素↔工作坐标**必须**经过本函数或 `_px_to_work`，不许在调用点各写一遍
    `x * 0.5 - 0.25`（那就是漂移的温床）。
    """
    return (float(value) * 0.5 - 0.25) if upsample == 2 else float(value)


def _ink_runs(row_pixels: np.ndarray) -> list[tuple[int, int]]:
    """一行墨迹的连续段 ``[(起点, 终点)]``（0 基偏移、含端点，按 x 升序）。"""
    offsets = np.flatnonzero(row_pixels)
    if not offsets.size:
        return []
    starts, ends = _run_bounds(offsets)
    return [(int(offsets[s]), int(offsets[e])) for s, e in zip(starts, ends)]


def _vertical_grid_symbol_labels(
    records: Sequence[tuple[tuple[int, int, int, int], float, int, float, float]],
    band_height: int | None = None,
) -> set[int]:
    """找出**垂直虚线参考点阵**（同一 x 上等距排列的小圆点/方块）的标签集合。

    ``records`` 为 ``(bbox=(minr, minc, maxr, maxc), area, label, centroid_x, centroid_y)``。

    ## 三重约束都是必需的（2026-12-14 修）

    旧判据只有「4px 分箱里 ≥4 个小连通域」，在真实花粉图上会误删**合法数据**：
    低分辨率图版的数值常按 5%/10% 量化，同一列十几行落在同一档 → 十几个同 x、
    同面积的小符号被判成"点阵"，整批删除且不报错，`symbol` 共识直接少掉这些层位。

    判据（三条同时成立才删，缺一条就保留）：

    * **等距**：真虚线是周期性排列的；量化值重复只共享 x、y 间距是随机的；
    * **≥4 个且每段间距 ≥3px**：两个相邻的点不构成"点阵"；
    * **贯穿整列**：`band_height` 给出时，组内 y 跨度必须 ≥ 列高一半。参考线是画满
      整列的；一段数据的同值符号只聚集在局部。

    为什么不再用"占比 ≤50%"：一条真点阵参考线在稀疏列里本来就可能是多数连通域，
    按占比删会把"该删的点阵"留下来、把"该留的数据"删掉——判据要看结构，不看数量。
    """
    if len(records) < 6:
        return set()
    p75_area = float(np.percentile([rec[1] for rec in records], 75))
    x_bins: dict[int, list[tuple[tuple[int, int, int, int], float, int, float, float]]] = {}
    for record in records:
        (minr, minc, maxr, maxc), area, _label, centroid_x, _centroid_y = record
        bh_px, bw_px = maxr - minr, maxc - minc
        if bw_px <= 12 and bh_px <= 12 and area <= max(80.0, 0.55 * p75_area):
            x_bins.setdefault(int(round(centroid_x / 4.0)), []).append(record)

    grid_labels: set[int] = set()
    for group in x_bins.values():
        if len(group) < 4:
            continue
        ys = sorted(rec[4] for rec in group)
        gaps = np.diff(np.asarray(ys, dtype=float))
        if len(gaps) < 3 or float(np.min(gaps)) < 3.0:
            continue
        median_gap = float(np.median(gaps))
        if median_gap <= 0.0 or float(np.max(np.abs(gaps - median_gap))) > 0.5 * median_gap:
            continue
        if band_height is not None and (ys[-1] - ys[0]) < 0.5 * float(band_height):
            continue
        grid_labels.update(int(rec[2]) for rec in group)
    return grid_labels


def normalize_reader_type(value: str | None) -> str:
    """把读取器类型归一化成 :data:`READER_TYPES` 里的规范名。

    未知值**直接报错**：静默退化到均值会让柱状图读数只有真值一半，
    而返回值里的 `reader_type` 仍回显用户传的名字（元数据说谎）。
    """
    key = str(value or "").strip().lower()
    key = _READER_ALIASES.get(key, key)
    if key not in READER_TYPES:
        raise JsonRpcError(
            INVALID_PARAMS,
            f"未知的读取方式 {value!r}：只支持 {' / '.join(READER_TYPES)}。",
        )
    return key


#: 局部改锚点时的行窗口半径。
#:
#: 依据（真实工程 `.recon_20261117`）：1521 个逐行点 / 436 个自动拐点，锚点平均间隔
#: 约 3.5 行。25 行 ≈ 7 个锚点间隔，窗口内的锚点密度足以让重算曲线在窗口边缘收敛回
#: 原墨迹；再放大就等于又换掉了整列形状（原缺陷 max|Δx| = 47px 的来源）。
_ANCHOR_PATCH_WINDOW_ROWS = 25


def _merge_row_windows(
    rows: list[int] | tuple[int, ...],
    y0: int | None = None,
    y1: int | None = None,
    radius: int = _ANCHOR_PATCH_WINDOW_ROWS,
) -> list[tuple[int, int]]:
    """把「改动过的锚点行」扩成 ±radius 的行窗口，裁剪到 ``[y0, y1]`` 后合并区间。

    端点保护就是这里的裁剪：改首/末锚点时窗口只能向内，不越出取数区。
    相邻或重叠的窗口合并成一段，避免同一段行被重写两次。
    """
    windows: list[tuple[int, int]] = []
    for row in rows:
        start = int(row) - radius
        end = int(row) + radius
        if y0 is not None:
            start = max(start, int(y0))
        if y1 is not None:
            end = min(end, int(y1))
        if start <= end:
            windows.append((start, end))
    windows.sort()
    merged: list[tuple[int, int]] = []
    for start, end in windows:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


# The column-curve membership rule (connected-component identity + size) lives in
# ``straditize_core.digitize`` together with its measured rationale, so that this
# path and the batch ``trace_area_profile`` reader cannot drift apart.


def _subpixel_right_boundary(
    gray_row: np.ndarray | None,
    last_offset: int,
    w_col: int,
    l_bg: float,
    l_fg: float,
    zero_offset: float,
) -> float:
    """将右缘像素索引转换为像素角边界坐标（中心系 + 0.5 = 边界系）。

    轴线内部行（``last_offset < zero_offset``）原样返回 ``float(last_offset)``，避免稀疏列
    噪声把轴线右缘推入数据区；到达列右界像素（``last_offset >= w_col - 1``）或无灰度图时
    直接返回 ``float(last_offset + 1)``；其余实测墨迹行经 ``subpixel_edge_offset`` 求 50%
    亮度穿越后加 ``0.5`` 对齐像素角边界，使纯二值阶跃落在 ``last_offset + 1`` 并保留
    ``1px`` 窄柱（``last_offset == zero_offset``）。
    """
    if zero_offset > 0.0 and last_offset < zero_offset:
        return float(last_offset)
    if last_offset >= w_col - 1:
        return float(last_offset + 1)
    if gray_row is None or gray_row.size == 0:
        return float(max(zero_offset, float(last_offset + 1)))
    sub_offset = subpixel_edge_offset(
        gray_row,
        last_offset,
        l_bg=l_bg,
        l_fg=l_fg,
        zero_offset=0.0,
    )
    return float(max(zero_offset, sub_offset + 0.5))


def _subpixel_left_boundary(
    gray_row: np.ndarray | None,
    first_offset: int,
    w_col: int,
    l_bg: float,
    l_fg: float,
) -> float:
    """将左缘像素索引转换为像素角边界坐标（镜像复用右缘亚像素 50% 定位）。"""
    if first_offset <= 0:
        return 0.0
    if gray_row is None or gray_row.size == 0:
        return float(first_offset)
    mirrored_right = _subpixel_right_boundary(
        gray_row[::-1],
        w_col - 1 - first_offset,
        w_col,
        l_bg,
        l_fg,
        zero_offset=0.0,
    )
    return float(max(0.0, w_col - mirrored_right))


def _patch_discrete_bar_rows(
    patched_x: dict[int, float],
    old_ctrls: dict[int, float],
    ctrls: dict[int, float],
    x_changed_rows: list[int],
    zero_x: float,
    patch_low: int,
    patch_high: int,
) -> None:
    """离散柱状图/符号图控制点同步：删点清零整根柱条，改/加点平顶同步整根柱条，绝不跨柱线性插值。"""
    sorted_rows = sorted(patched_x)
    if not sorted_rows:
        return
    threshold = zero_x + 0.5
    bar_runs: list[tuple[int, int]] = []
    run_start: int | None = None
    prev_r: int | None = None
    for r in sorted_rows:
        is_bar = patched_x[r] > threshold
        if is_bar:
            if run_start is None:
                run_start = r
            elif prev_r is not None and r - prev_r > 1:
                bar_runs.append((run_start, prev_r))
                run_start = r
            prev_r = r
        else:
            if run_start is not None and prev_r is not None:
                bar_runs.append((run_start, prev_r))
                run_start = None
                prev_r = None
    if run_start is not None and prev_r is not None:
        bar_runs.append((run_start, prev_r))

    all_anchors = sorted(set(old_ctrls) | set(ctrls))

    for r in x_changed_rows:
        pos = bisect_right(all_anchors, r)
        prev_other = all_anchors[pos - 2] if pos >= 2 else None
        next_other = all_anchors[pos] if pos < len(all_anchors) else None
        lo_guard = int((prev_other + r) // 2) + 1 if prev_other is not None else patch_low
        hi_guard = int((r + next_other) // 2) if next_other is not None else patch_high

        matched_run = next((run for run in bar_runs if run[0] <= r <= run[1]), None)
        if r not in ctrls:
            if matched_run is not None:
                lo = max(matched_run[0], lo_guard)
                hi = min(matched_run[1], hi_guard)
                for row_i in range(lo, hi + 1):
                    if row_i in patched_x:
                        patched_x[row_i] = float(zero_x)
        else:
            new_x = float(ctrls[r])
            if matched_run is not None:
                lo = max(matched_run[0], lo_guard)
                hi = min(matched_run[1], hi_guard)
            elif new_x > threshold:
                lo = max(patch_low, lo_guard, r - 2)
                hi = min(patch_high, hi_guard, r + 2)
            else:
                lo, hi = r, r
            for row_i in range(lo, hi + 1):
                if row_i in patched_x:
                    patched_x[row_i] = new_x


def _is_exaggerated_border_truncation(
    runs: list[tuple[int, int]],
    w_col: int,
    border_threshold: int,
    axis_offset: float,
    mult: float,
    exagg_style: str,
) -> bool:
    """判断触及列右界（`run_end >= border_threshold`）的夸大行是否属于物理截断。

    两类情况必须回退 `main_1x` 读贴轴内线：
    1) **物理溢出**：内线宽 `>= 0.45 * W_col`，或完整内线乘以倍率 `N * inner_dist >= 1.30 * (W_col - axis_offset)`；
       （旧判据只查 `0.45 * W_col`，在 `N >= 3` 如 `5×` 时只需 ~20% 列宽外线即溢出，导致漏判）。
    2) **右界削边贴壁**（如 `synth_s3` `d_in=20/34` 外线压在 `c_end-2..c_end`）：存在完整内线且末段
       紧贴右壁（`run_start >= border_threshold - 2`，或 `<= 5px` 内且相对 `N * inner_dist` 偏高 > 35%）。
    """
    run_start, run_end = runs[-1]
    if run_end < border_threshold:
        return False

    first_run = runs[0]
    inner_width = (
        float(first_run[1] - first_run[0]) if first_run[0] <= axis_offset + 2 else 0.0
    )
    if inner_width >= 0.45 * w_col:
        return True

    has_intact_inner = (
        first_run[0] <= axis_offset + 2 and first_run[1] < border_threshold
    )
    if not has_intact_inner:
        return False

    inner_dist = max(0.0, float(first_run[1] + 1) - axis_offset)
    avail_span = max(w_col - axis_offset, 1.0)
    if mult > 1.0 and mult * inner_dist >= 1.30 * avail_span:
        return True

    if len(runs) >= 2:
        if run_start >= border_threshold - 2:
            return True
        if run_start >= border_threshold - 5:
            outer_center = (
                (run_start + run_end + 1) / 2.0
                if exagg_style != "area"
                else float(run_end + 1)
            )
            outer_span = max(0.0, outer_center - axis_offset)
            if outer_span > max(mult * inner_dist, 10.0) * 1.35:
                return True
    return False


class DigitizeSessionMixin:
    """Digitization of curves/bars and manual/automatic control point manipulations."""

    def _get_gray_image(self) -> np.ndarray | None:
        """获取并缓存会话当前图像的灰度矩阵，供亚像素边缘定位使用。"""
        img = getattr(self, "image", None)
        if img is None:
            return None
        cached = getattr(self, "_gray_cache", None)
        h = getattr(img, "height", None) or (img.size[1] if hasattr(img, "size") else 0)
        w = getattr(img, "width", None) or (img.size[0] if hasattr(img, "size") else 0)
        if cached is None or (h > 0 and cached.shape != (h, w)):
            try:
                cached = np.array(img.convert("L"), dtype=np.uint8)
                self._gray_cache = cached
            except Exception:
                return None
        return cached

    def _manual_store(self) -> dict[int, dict[int, dict[str, Any]]]:
        """手工控制点的存储：`col_index -> row -> {"x", "kind"}`。

        `control_points[c]` 只有"行 → x"，没有"这个点是谁给的"。用户手工补/改的点
        是他唯一无法重做的劳动，必须跨 保存 → 载入 → 重分列 存活，所以另立一张表，
        而不是把 `control_points` 的值类型改成字典（那是 20+ 处读点的公共结构）。
        缺失时惰性建立，行为与"没有手工点"完全一致。
        """
        store = getattr(self, "manual_points", None)
        if not isinstance(store, dict):
            store = {}
            self.manual_points = store
        return store

    def _deleted_store(self) -> dict[int, set[int]]:
        """用户手工删除过的控制点行集合：`col_index -> set[row]`。"""
        store = getattr(self, "deleted_points", None)
        if not isinstance(store, dict):
            store = {}
            self.deleted_points = store
        return store

    def digitize(
        self,
        col_index: int,
        reader_type: str | None = None,
        reset_manual: bool = False,
    ) -> dict[str, Any]:
        """Digitizes curve or bars in the specified column to extract data points."""
        explicit_reader = reader_type is not None
        if reader_type is not None:
            reader_type = normalize_reader_type(reader_type)
        if not getattr(self, "columns", None):
            raise JsonRpcError(
                STATE_ERROR,
                "No columns detected. Please call core.detectColumns first.",
            )

        columns = self.columns
        if col_index < 0 or col_index >= len(columns):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"col_index {col_index} out of range (0 to {len(columns) - 1})",
            )

        col = columns[col_index]
        if col.get("is_locked"):
            existing_pts = self.column_points.get(col_index) or []
            existing_ctrls = self.control_points.get(col_index) or {}
            manual_col = self._manual_store().get(col_index, {})
            ctrl_pts_list = [
                {
                    "row": int(r),
                    "x": float(x_v),
                    "manual": int(r) in manual_col,
                    "kind": str(manual_col[int(r)].get("kind", "manual"))
                    if int(r) in manual_col
                    else "auto",
                }
                for r, x_v in sorted(existing_ctrls.items())
                if x_v is not None
            ]
            return {
                "col_index": col_index,
                "reader_type": self.reader_types.get(col_index, "area"),
                "points": existing_pts,
                "control_points": ctrl_pts_list,
                "control_points_count": len(existing_ctrls),
                "broken_rows": 0,
                "ambiguous_rows": 0,
                "unreadable_rows": 0,
                "skipped_locked": True,
            }
        col.pop("_manual_cleared", None)
        if reset_manual:
            self._manual_store().pop(col_index, None)
            self._deleted_store().pop(col_index, None)
        scale = resolve_column_scale(self, col, col_index)
        mult = scale.exaggeration_mult

        if not explicit_reader:
            if mult is not None and mult > 1.0:
                reader_type = "area_exaggerated"
            else:
                raw_rt = col.get("reader_type")
                if raw_rt == "area_exaggerated":
                    raw_rt = None
                reader_type = normalize_reader_type(
                    raw_rt or self._resolve_col_plot_type(col) or "area"
                )

        col_roi_id = col.get("roi_id")
        c_start, c_end, y0, y1 = self._digitize_column_window(
            col, col_roi_id, col_index
        )

        if getattr(self, "foreground_mask", None) is None:
            if getattr(self, "image", None) is not None:
                self._extract_foreground_from_settings()
            else:
                raise JsonRpcError(STATE_ERROR, "No foreground mask or image loaded.")

        mask = self._extraction_mask_for_column(col, roi_id=col_roi_id)
        if mask is None:
            raise JsonRpcError(STATE_ERROR, "No foreground mask or image loaded.")

        self._refuse_if_column_ink_was_erased(
            mask, col, c_start, c_end, y0, y1, col_index
        )

        group = _resolve_column_group(self, col)
        stroke = resolve_axis_stroke(col, group)

        if reader_type == "area_exaggerated":
            effective_mult = mult if (mult is not None and mult > 1.0) else 5.0
            zero_x = float(scale.abs_px0)
            points = self._read_exaggerated_profile(
                mask,
                c_start,
                c_end,
                y0,
                y1,
                zero_x,
                effective_mult,
                col,
                exagg_style=getattr(scale, "exagg_style", "line"),
            )
            broken_rows, ambiguous_rows = [], []
        else:
            points = self._read_column_profile(
                mask, c_start, c_end, y0, y1, reader_type, zero_offset=float(stroke)
            )
            if points:
                broken_rows, ambiguous_rows = self._compensate_broken_inner_rows(
                    mask, col, c_start, c_end, points, col_index
                )
            else:
                broken_rows, ambiguous_rows = [], []

        unreadable_rows: list[int] = []
        if reader_type == "area_exaggerated":
            emitted = {int(p["row"]) for p in points}
            unreadable_rows = [
                row
                for row in range(y0, min(y1, self.height - 1) + 1)
                if row not in emitted
            ]

        if not points:
            return {
                "col_index": col_index,
                "reader_type": reader_type,
                "points": [],
                "control_points_count": 0,
                "broken_rows": broken_rows,
                "ambiguous_rows": ambiguous_rows,
                "unreadable_rows": unreadable_rows,
            }

        self._interpolate_across_hlines(points, c_start)

        if reader_type in ("bar", "symbol"):
            col_zero = self._zero_point_x(col_index)
            sym_centers = self._extract_bar_centers_map(points, c_start, zero_x=col_zero)
            control_points = {int(r): float(x_v) for r, x_v in sym_centers.items()}
            ctrl_pts_list = [
                {
                    "id": f"pt_{col_index}_{row_int}",
                    "x": float(x_val),
                    "y": float(row_int),
                    "type": "peak",
                    "isManual": False,
                    "source": "read",
                }
                for row_int, x_val in sorted(control_points.items())
            ]
        else:
            control_points, ctrl_pts_list = self._turning_control_points(
                points,
                c_start,
                y0,
                y1,
                col_index,
                float(c_end - c_start),
                stroke,
            )

        # 重建只产出**算法**拐点；用户手工点原样并入（不删、不移动）。
        # 没有这一步，重分列/重识别会把手工点整体覆盖掉（2026-11-10 用户缺陷：
        # 重跑检测分列后 type 33→34、Chenopodiaceae 40→42，人工补的点全部消失）。
        manual = self._manual_store().get(col_index, {})
        manual_rows_set = {int(k) for k in manual}
        deleted_rows = self._deleted_store().get(col_index, set())
        prev_ctrls = (getattr(self, "control_points", None) or {}).get(col_index) or {}
        protected_manual_spans: list[tuple[int, int]] = []
        if len(manual_rows_set) >= 2 and prev_ctrls:
            prev_sorted = sorted(int(r) for r in prev_ctrls)
            for r_a, r_b in zip(prev_sorted[:-1], prev_sorted[1:]):
                if r_a in manual_rows_set and r_b in manual_rows_set:
                    protected_manual_spans.append((r_a, r_b))

        suppressed_rows: list[int] = []
        suppressed_orig: dict[int, float] = {}
        if deleted_rows or manual_rows_set:
            for r_val in list(control_points):
                r_int = int(r_val)
                if r_int in manual_rows_set:
                    continue
                hit_deleted = bool(
                    deleted_rows and any(abs(r_int - d_r) <= 2 for d_r in deleted_rows)
                )
                hit_manual_near = bool(
                    manual_rows_set
                    and any(abs(r_int - m_r) <= 2 for m_r in manual_rows_set)
                )
                hit_manual_span = bool(
                    protected_manual_spans
                    and any(a < r_int < b for a, b in protected_manual_spans)
                )
                if hit_deleted or hit_manual_near or hit_manual_span:
                    suppressed_rows.append(r_int)
                    suppressed_orig[r_int] = float(control_points.pop(r_val))
            if suppressed_rows:
                suppressed_set = set(suppressed_rows)
                ctrl_pts_list = [
                    p
                    for p in ctrl_pts_list
                    if int(round(float(p["y"]))) not in suppressed_set
                ]

        for m_row, rec in manual.items():
            control_points[int(m_row)] = float(rec["x"])
        if manual or suppressed_rows:
            existing_sources = {p["id"]: p.get("source") for p in ctrl_pts_list}
            ctrl_pts_list = [
                {
                    "id": f"pt_{col_index}_{row_int}",
                    "x": float(x_val),
                    "y": float(row_int),
                    "type": str(manual.get(row_int, {}).get("kind") or "peak"),
                    "isManual": row_int in manual,
                    "source": (
                        manual.get(row_int, {}).get("source")
                        or existing_sources.get(f"pt_{col_index}_{row_int}")
                        or "manual"
                    ),
                }
                for row_int, x_val in sorted(control_points.items())
            ]

            # 同步把手工删除抑制与手工增/微调点真正融进逐行曲线 points，
            # 确保重识别后曲线经过手工点且避开已删除点。
            pts_by_row = {
                int(p["row"]): p
                for p in points
                if p.get("row") is not None
            }
            if pts_by_row:
                patch_low = min(pts_by_row)
                patch_high = max(pts_by_row)
                patched_x_map = {r: float(p["x"]) for r, p in pts_by_row.items()}
                if reader_type in ("bar", "symbol"):
                    if suppressed_rows:
                        _patch_discrete_bar_rows(
                            patched_x_map,
                            suppressed_orig,
                            {},
                            suppressed_rows,
                            float(scale.abs_px0),
                            patch_low,
                            patch_high,
                        )
                    if manual:
                        manual_ctrls = {int(k): float(v["x"]) for k, v in manual.items()}
                        _patch_discrete_bar_rows(
                            patched_x_map,
                            {},
                            manual_ctrls,
                            sorted(manual_ctrls),
                            float(scale.abs_px0),
                            patch_low,
                            patch_high,
                        )
                elif control_points and (manual or suppressed_rows):
                    sorted_c_rows = sorted(int(r) for r in control_points)
                    c_rows_arr = np.array(sorted_c_rows, dtype=float)
                    c_xs_arr = np.array(
                        [float(control_points[r]) for r in sorted_c_rows], dtype=float
                    )
                    trigger_rows = sorted(
                        {int(k) for k in manual} | set(suppressed_rows)
                    )
                    windows = _merge_row_windows(
                        trigger_rows, patch_low, patch_high
                    )
                    for span_a, span_b in protected_manual_spans:
                        windows.append(
                            (max(patch_low, span_a), min(patch_high, span_b))
                        )
                    for start_w, end_w in windows:
                        if end_w < start_w:
                            continue
                        rows_w = np.arange(start_w, end_w + 1)
                        xs_w = np.interp(rows_w, c_rows_arr, c_xs_arr)
                        for r_w, x_w in zip(rows_w, xs_w):
                            r_int = int(r_w)
                            if r_int in patched_x_map:
                                patched_x_map[r_int] = float(x_w)
                for r_int, p_entry in pts_by_row.items():
                    p_entry["x"] = float(patched_x_map[r_int])
                    if r_int in manual and manual[r_int].get("source"):
                        p_entry["source"] = str(manual[r_int]["source"])

        self.column_points[col_index] = points
        self.control_points[col_index] = control_points
        self.reader_types[col_index] = reader_type
        ctrl_cols = getattr(self, "control_point_columns", None)
        if isinstance(ctrl_cols, set):
            ctrl_cols.discard(col_index)
        for attr in ("_anchor_patch_baseline_ctrls", "_anchor_patch_baseline_x"):
            store = getattr(self, attr, None)
            if isinstance(store, dict):
                store.pop(col_index, None)

        return {
            "col_index": col_index,
            "reader_type": reader_type,
            "points": points,
            "control_points": ctrl_pts_list,
            "control_points_count": len(control_points),
            "broken_rows": broken_rows,
            "ambiguous_rows": ambiguous_rows,
            "unreadable_rows": unreadable_rows,
        }

    def _read_exaggerated_profile(
        self,
        mask: np.ndarray,
        c_start: int,
        c_end: int,
        y0: int,
        y1: int,
        zero_x: float,
        mult: float = 5.0,
        col_dict: dict[str, Any] | None = None,
        exagg_style: str = "line",
    ) -> list[dict[str, Any]]:
        """`area_exaggerated`：二选一最外缘优先 + 撞界回退内线模型。

        【Step 7 视觉核验与科学换算契约】：
        1. Canvas 视觉层（供用户肉眼检查，统一对齐像素角边界坐标系）：
           - 常态（未截断外线）：提取扫描图上外线的真实物理像素位置（不提前除以 N），
             来源记为 exagg_Nx（如 exagg_5x），黄色控制点与轮廓直接描绘外线！
             - exagg_style == 'line'（默认）：外层为细折线，取像素角左右边缘中点 (sub_left+sub_right)/2.0；
             - exagg_style == 'area'：外层为浅色填充，取像素角最右轮廓边缘。
           - 截断/断线回退：外线撞右分割线削边、物理溢出或彻底丢失时，取贴轴实心黑块右缘像素角边界，
             来源记为 main_1x，蓝色控制点与轮廓描绘内线！
        2. 数值换算层（Step 7 之后：导出 CSV / 侧栏读数 / QA 质检）：
           - 由 read_column_values / px_to_value 统一换算为 1x 科学值：
             - main_1x 点（截断内线）：已经是 1x 原值，不再除以 N；
             - exagg_Nx 点（外线）：按 self.exaggeration_mult 除以 N 换算为 1x 值。
        """
        points: list[dict[str, Any]] = []
        W_col = c_end - c_start
        axis_offset = max(0.0, zero_x - c_start)
        N = max(1.0, float(mult))
        tag_exagg = f"exagg_{int(round(N))}x"
        border_threshold = W_col - 1

        gray_image = self._get_gray_image()
        if (
            gray_image is not None
            and y0 < gray_image.shape[0]
            and c_start < gray_image.shape[1]
        ):
            gray_band = gray_image[
                y0 : min(y1 + 1, gray_image.shape[0]),
                c_start : min(c_end, gray_image.shape[1]),
            ]
            l_bg, l_fg = compute_column_luminance_levels(gray_band)
        else:
            gray_band = None
            l_bg, l_fg = 255.0, 0.0

        # 第一遍扫描：收集逐行游程、确凿的独立外线位置，以及确凿的内线右缘
        row_runs: dict[int, list[tuple[int, int]]] = {}
        confirmed_outer_rows: list[int] = []
        confirmed_outer_xs: list[float] = []
        confirmed_inner_rows: list[int] = []
        confirmed_inner_xs: list[float] = []

        for row_y in range(y0, y1 + 1):
            if row_y < 0 or row_y >= mask.shape[0]:
                continue
            row_pixels = mask[row_y, c_start:c_end]
            if not np.any(row_pixels):
                continue
            runs = _ink_runs(row_pixels)
            row_runs[row_y] = runs

            # 收集确凿内线（贴轴黑块右缘像素角边界，未撞列右边界）
            first_run = runs[0]
            if first_run[0] <= axis_offset + 2 and first_run[1] < border_threshold:
                confirmed_inner_rows.append(row_y)
                confirmed_inner_xs.append(c_start + float(first_run[1] + 1))

            # 收集确凿外线（像素角坐标，与 Pass 2 一致）
            outer_cand: tuple[int, int] | None = None
            if len(runs) >= 2:
                last_run = runs[-1]
                if last_run[1] < border_threshold and last_run[0] > axis_offset + 3:
                    outer_cand = last_run
            elif len(runs) == 1:
                r = runs[0]
                if r[0] > axis_offset + 5 and r[1] < border_threshold:
                    outer_cand = r
            if outer_cand is not None:
                confirmed_outer_rows.append(row_y)
                outer_center = (
                    (outer_cand[0] + outer_cand[1] + 1) / 2.0
                    if exagg_style != "area"
                    else float(outer_cand[1] + 1)
                )
                confirmed_outer_xs.append(c_start + outer_center)

        has_outer_curve = len(confirmed_outer_rows) > 0

        for row_y in range(y0, y1 + 1):
            if row_y < 0 or row_y >= mask.shape[0]:
                continue
            runs = row_runs.get(row_y, [])
            if not runs:
                points.append(
                    {
                        "row": row_y,
                        "x": float(zero_x),
                        "y": float(row_y),
                        "source": "main_1x",
                    }
                )
                continue

            local_y = row_y - y0
            gray_row = (
                gray_band[local_y]
                if gray_band is not None and 0 <= local_y < gray_band.shape[0]
                else None
            )

            last_run = runs[-1]
            run_start, run_end = last_run

            is_true_truncation = _is_exaggerated_border_truncation(
                runs,
                W_col,
                border_threshold,
                axis_offset,
                N,
                exagg_style,
            )

            if not has_outer_curve or is_true_truncation:
                # 真实截断：回退抓贴轴内线实心黑块右缘像素角边界作为 1x 原值，打上科技蓝点 (main_1x)
                inner_candidates = [r for r in runs if r[0] <= axis_offset + 2]
                if inner_candidates:
                    inner_run = inner_candidates[0]
                    # 防横线噪点把截断内线拉到右边界：若 inner_run[1] 贯穿整个列宽且有参考内线，做插值保护
                    if inner_run[1] >= border_threshold and confirmed_inner_rows:
                        x_pos = float(
                            np.interp(row_y, confirmed_inner_rows, confirmed_inner_xs)
                        )
                    else:
                        x_pos = float(
                            c_start
                            + _subpixel_right_boundary(
                                gray_row, inner_run[1], W_col, l_bg, l_fg, axis_offset
                            )
                        )
                else:
                    x_pos = float(zero_x)
                tag = "main_1x"
            else:
                # 正常外线（包括未削边触碰边界的外线大峰顶）与粘连态保护（Glue Fallback）
                is_tiny_hole_glue = len(runs) == 2 and (runs[1][0] - runs[0][1]) <= 2

                if (len(runs) >= 2 and not is_tiny_hole_glue) or (
                    run_start > axis_offset + 5
                ):
                    # 独立外线游程：Line 取像素角左右缘中点，Area 取像素角最右缘，供视觉核验
                    sub_right = _subpixel_right_boundary(
                        gray_row, run_end, W_col, l_bg, l_fg, axis_offset
                    )
                    if exagg_style != "area":
                        sub_start = _subpixel_left_boundary(
                            gray_row, run_start, W_col, l_bg, l_fg
                        )
                        x_feat = c_start + (sub_start + sub_right) / 2.0
                    else:
                        x_feat = c_start + sub_right
                    x_pos = float(x_feat)
                    tag = tag_exagg
                else:
                    actual_right_edge = c_start + _subpixel_right_boundary(
                        gray_row, run_end, W_col, l_bg, l_fg, axis_offset
                    )
                    act_span = actual_right_edge - (c_start + axis_offset)
                    expected_outer_x = (
                        float(
                            np.interp(row_y, confirmed_outer_rows, confirmed_outer_xs)
                        )
                        if confirmed_outer_rows
                        else (c_start + axis_offset)
                    )
                    exp_span = expected_outer_x - (c_start + axis_offset)

                    if (
                        not is_tiny_hole_glue
                        and exp_span >= 30.0
                        and act_span < 0.4 * exp_span
                        and (expected_outer_x - actual_right_edge) >= 20.0
                    ):
                        # 确凿断线回退内线：外线缺失，抓贴轴内线右缘像素角边界输出 1x 原值
                        x_pos = float(actual_right_edge)
                        tag = "main_1x"
                    else:
                        # 粘连态保护（Glue Fallback）或外线平缓小起伏：
                        # 不退回读 1x 内线，以像素角右缘减去半个描边线宽换算为外线（触界则回退 1x 内层右缘）
                        if run_end >= border_threshold:
                            x_pos = float(
                                c_start
                                + _subpixel_right_boundary(
                                    gray_row,
                                    runs[0][1],
                                    W_col,
                                    l_bg,
                                    l_fg,
                                    axis_offset,
                                )
                            )
                            tag = "main_1x"
                        else:
                            sub_right = _subpixel_right_boundary(
                                gray_row, run_end, W_col, l_bg, l_fg, axis_offset
                            )
                            x_feat = (
                                c_start
                                + sub_right
                                - (0.5 if exagg_style != "area" else 0.0)
                            )
                            x_pos = float(x_feat)
                            tag = tag_exagg

            x_final = float(max(zero_x, x_pos))
            pt_dict = {"row": row_y, "x": x_final, "y": float(row_y), "source": tag}
            if len(runs) >= 2 and tag == tag_exagg:
                try:
                    inner_x = float(c_start + runs[0][1])
                    outer_x = float(c_start + runs[-1][1])
                    if outer_x > inner_x:
                        store_layer_pair(pt_dict, inner_x=inner_x, outer_x=outer_x)
                except Exception:
                    pass
            points.append(pt_dict)

        return points

    # ---- digitize 的分段实现 ----

    def _digitize_column_window(
        self,
        col: dict[str, Any],
        col_roi_id: str | None,
        col_index: int,
    ) -> tuple[int, int, int, int]:
        """确定该列的取样窗口（x 起止去右边界 1px、y 用 ROI 或 data 范围），并挡掉整列落在 ROI 外。"""
        roi = self._roi_box(roi_id=col_roi_id)
        c_start = round(col.get("start", col.get("startX", 0)))
        c_end = round(col.get("end", col.get("endX", 100)))
        # 排除列右边界那一个像素：它通常是**下一列的 Y 轴基线**或本列边框，
        # 不是本列数据。
        #
        # 实测证据（Aber Empetrum，col10 [331,362)）：
        #   y=180 这一行全列只有三个墨点 x=330(左基线) / 361 / 362(下一列基线)。
        #   数字化取"最右墨迹"时，361 被读成 (361-331)/31 = 96.8% → 满值 34.4%，
        #   而真值该行是 0%。整列 R² 因此从 0.991 崩到 0.115。
        #   收缩 1px 后该行只剩左侧墨迹，读数正确，全图 Mean R² 0.8959 → 0.9834。
        #
        # 这条与零点位置无关：`detect_column_bounds` 的 end 本就是"下一列起点"，
        # 天然包含邻列基线的第一个像素。只有排除它，量程才是本列自己的。
        if c_end - c_start > 2:
            c_end -= 1
        if roi is not None:
            y0 = round(roi[1])
            y1 = round(roi[3])
        else:
            y0 = round(self.data_ylim[0])
            y1 = round(self.data_ylim[1])

        # A zero-area ROI means the user created an empty ROI shell and has not dragged it yet (#275)
        if roi is not None and (round(roi[2]) <= round(roi[0]) or round(roi[3]) <= round(roi[1])):
            name = col.get("species") or col.get("name") or f"col{col_index + 1:02d}"
            raise JsonRpcError(
                INVALID_PARAMS,
                f"列 '{name}' 所属的数据有效区 (ROI) 尚未框选（尺寸为 0×0："
                f"x {round(roi[0])}..{round(roi[2])}, y {round(roi[1])}..{round(roi[3])}）。"
                "请先在步骤 2 画布拖拽框定该 ROI 区域。",
            )

        # A column lying entirely outside the ROI cannot yield data
        if roi is not None and not (c_end > round(roi[0]) and c_start < round(roi[2])):
            name = col.get("species") or col.get("name") or f"col{col_index + 1:02d}"
            raise JsonRpcError(
                INVALID_PARAMS,
                f"Column '{name}' (x {c_start}..{c_end}) lies entirely outside the data "
                f"ROI (x {round(roi[0])}..{round(roi[2])}). Widen the ROI or move the column; "
                "no data was produced.",
            )
        return c_start, c_end, y0, y1

    def _refuse_if_column_ink_was_erased(
        self,
        mask: np.ndarray,
        col: dict[str, Any],
        c_start: int,
        c_end: int,
        y0: int,
        y1: int,
        col_index: int,
    ) -> None:
        """整列墨迹被清理擦光时拒绝取数 —— 返回全 0 就是编造读数。

        ## 为什么必须拒绝而不是报警

        `_read_column_profile` 对"该行没有墨迹"的处理是 ``feat_x = float(c_start)``
        （见那里的 ``else`` 分支）。因此一列墨迹被擦光后，`digitize` 仍然返回
        ``y1-y0+1`` 个点、每个点的 x 都等于列左缘 —— 换算成读数就是**整列 0**，
        与"这一列真的是 0"在返回结构上完全一致。这是"没有测量值"被伪装成
        "测量值为 0"，直接违反 `docs/ARCHITECTURE.md` §2
        （取不到就报错并停在原地，绝不返回替代数据）。报警不够：调用方
        （导出、批量取数、前端）都只读 `points`，没人会去读 `warnings`。

        ## 判据：raw 有墨、kept 无墨

        两个计数取**同一个窗口**：

        * ``raw``  = `foreground_mask`，原图墨迹，未扣任何清理；
        * ``kept`` = `_extraction_mask()`，实际喂给读取器的墨迹。

        ``raw > 0 and kept == 0`` 就是"这一列的数据被擦光了"，判据没有可调参数：
        它不是"读数偏小"，而是**一个像素都不剩**。

        ## 刻意不做的两件事

        * **不按"读数全 0"拒**：某一层没有花粉是合法读数，`_read_column_profile`
          对空行返回基线正是为此；按"全 0"拒会把正常的空层当缺陷。
        * **不按去掉比例拒**：部分擦除（一条干扰线、一小块污点）是步骤 4 的正常
          用法。这种情况由 `cleanup` 的 `_axis_erasure_warnings` 在"轴线被覆盖
          ≥50% 高度"时报警，两条判据分工明确：**数据还在就报警，数据不在就拒绝**。
        """
        raw = getattr(self, "foreground_mask", None)
        if raw is None or mask is None:
            return
        rows = slice(max(0, int(y0)), min(int(raw.shape[0]), int(y1) + 1))
        if rows.stop <= rows.start:
            return
        raw_count = int(raw[rows, c_start:c_end].sum())
        if raw_count == 0:
            return
        kept_count = int(mask[rows, c_start:c_end].sum())
        if kept_count > 0:
            return

        name = col.get("species") or col.get("name") or f"col{col_index + 1:02d}"
        raise JsonRpcError(
            STATE_ERROR,
            f"列 '{name}'（x {c_start}..{c_end}）的 {raw_count} 个墨迹像素被步骤 4 的"
            "编辑整列删掉了，本行一个像素都不剩 —— 这里没有测量值可取，因此不产出读数。"
            "如果照常返回，整列会变成 0，而那只是'没有数据'被写成了'数值为 0'。"
            "请检查：① 是否有排除区盖住了整列；② 是否把这一列的轴线当干扰线确认删除了；"
            "③ 去网格线强度是否过高。修好后重跑该列取数；确实要按 0 处理，"
            "请手工录入而不要求自动取数。",
        )

    def _read_column_profile(
        self,
        mask: np.ndarray,
        c_start: int,
        c_end: int,
        y0: int,
        y1: int,
        reader_type: str,
        zero_offset: float = 0.0,
    ) -> list[dict[str, float]]:
        """逐行把墨迹变成特征 x：area 读本列墨迹右缘、line 读曲线中心或填充顶边、bar 读柱子右缘。

        ``zero_offset``（由调用方传 ``float(stroke)``）仅作**轴内零花粉保护**，不可整个删除：
        稀疏列（仅轴线有墨迹、其余为空白）下 ``compute_column_luminance_levels`` 的 10%
        分位会落进 JPEG/纸底灰度噪声（实测 ``han2026GPC`` col01 ``l_fg=230``），若不以
        ``zero_offset`` 拦住 ``x_right <= zero_offset``，``subpixel_edge_offset`` 会把
        轴线右缘虚假右移 ``0.5–1.46px``；保留它后 ``aber`` 低丰度物种 MAE 从 ``0.55–0.71%``
        降至 ``0.35–0.43%``。同时 ``subpixel_edge_offset`` 在 ``x_right <= zero_offset`` 时
        返回 ``float(x_right)``、无前景行停留 ``float(c_start)``，绝不把零值行抬高到 ``zero_offset``。
        """
        points: list[dict[str, float]] = []

        band = mask[y0:y1, c_start:c_end]
        band_axis_offsets = _axis_ink_offsets(band)

        if reader_type == "symbol":
            return self._read_symbol_profile(
                band=band,
                c_start=c_start,
                c_end=c_end,
                y0=y0,
                y1=min(y1, self.height),
                band_axis_offsets=band_axis_offsets,
                zero_offset=zero_offset,
            )

        band_labels, band_label_areas = _band_components(band)
        band_is_filled = (
            _band_is_filled(band, band_axis_offsets) if reader_type == "line" else False
        )
        band_filled_initially = bool(band_is_filled)
        if band_is_filled and band.shape[0] > 0:
            # 1x 实心填充 + 5x/10x 外轮廓夸张线：左侧紧贴 Y 轴导致 _band_is_filled 为 True，
            # 但大量行存在 >=2 个分离暗像素段（内填 + 外轮廓线），此时仍需走 Viterbi 折线追踪。
            ink_rows = 0
            multi_run_rows = 0
            for local_y in range(band.shape[0]):
                fg = np.where(band[local_y])[0]
                data_idx = _without_axis_ink(fg, band_axis_offsets)
                if not len(data_idx):
                    continue
                ink_rows += 1
                if int(np.sum(np.diff(data_idx) > 1)) >= 1:
                    multi_run_rows += 1
            if ink_rows > 0 and multi_run_rows >= max(
                _MULTI_RUN_MIN_ROWS, int(_MULTI_RUN_MIN_FRACTION * ink_rows)
            ):
                band_is_filled = False

        gray_image = self._get_gray_image()
        if (
            gray_image is not None
            and y0 < gray_image.shape[0]
            and c_start < gray_image.shape[1]
        ):
            gray_band = gray_image[
                y0 : min(y1, gray_image.shape[0]),
                c_start : min(c_end, gray_image.shape[1]),
            ]
            l_bg, l_fg = compute_column_luminance_levels(gray_band)
        else:
            gray_band = None
            l_bg, l_fg = 255.0, 0.0

        if reader_type == "line" and not band_is_filled and band.shape[0] > 0:
            base_line_points = self._read_line_viterbi_profile(
                band=band,
                gray_band=gray_band,
                c_start=c_start,
                y0=y0,
                y1=min(y1, self.height),
                band_axis_offsets=band_axis_offsets,
                band_labels=band_labels,
                band_label_areas=band_label_areas,
                zero_offset=zero_offset,
                l_bg=l_bg,
            )
            # 旧 Viterbi 行中心为主干；同一份 band/gray_band/axis geometry 上
            # 按需用 2D 骨架修复零位卡死/右界平台/宽横切尖峰行。
            # 只对描边图启用：原始 _band_is_filled 为 True 的填充/粗块列
            # （如 01_spiky_line、实心填充+外线）绝不骨架化，原样走 Viterbi。
            if band_filled_initially:
                return base_line_points
            return enhance_line_profile(
                band=band,
                gray_band=gray_band,
                points=base_line_points,
                c_start=c_start,
                y0=y0,
                y1=min(y1, self.height),
                band_axis_offsets=band_axis_offsets,
                zero_offset=zero_offset,
                l_bg=l_bg,
            )

        eff_baseline_tol = _effective_baseline_tol(band_axis_offsets)
        for row_y in range(y0, y1):
            if row_y >= self.height:
                break
            row_pixels = mask[row_y, c_start:c_end]
            fg_indices = np.where(row_pixels)[0]
            data_indices = _without_axis_ink(fg_indices, band_axis_offsets)
            if not len(data_indices):
                data_indices = fg_indices

            local_y = row_y - y0
            gray_row = (
                gray_band[local_y]
                if gray_band is not None and 0 <= local_y < gray_band.shape[0]
                else None
            )

            if len(fg_indices) > 0:
                if reader_type in ("line", "area"):
                    if 0 <= local_y < band_labels.shape[0]:
                        row_labels = band_labels[local_y]
                    else:
                        row_labels = np.zeros(c_end - c_start, dtype=int)
                    if reader_type == "area":
                        last_offset = _own_run_last_offset(
                            data_indices,
                            row_labels,
                            band_label_areas,
                            baseline_tol=eff_baseline_tol,
                        )
                        right_px = _subpixel_right_boundary(
                            gray_row,
                            last_offset,
                            c_end - c_start,
                            l_bg,
                            l_fg,
                            zero_offset,
                        )
                        feat_x = float(c_start + right_px)
                    else:
                        feat_x = float(
                            c_start
                            + _line_own_offset(
                                data_indices,
                                row_labels,
                                band_label_areas,
                                baseline_tol=eff_baseline_tol,
                                filled=band_is_filled,
                            )
                        )
                elif reader_type == "bar":
                    last_offset = int(np.max(fg_indices))
                    right_px = _subpixel_right_boundary(
                        gray_row,
                        last_offset,
                        c_end - c_start,
                        l_bg,
                        l_fg,
                        zero_offset,
                    )
                    feat_x = float(c_start + right_px)
                else:  # pragma: no cover - normalize_reader_type 已排除其余取值
                    raise JsonRpcError(
                        INVALID_PARAMS, f"未实现的读取方式 {reader_type!r}"
                    )
            else:
                feat_x = float(c_start)

            points.append({"row": row_y, "x": feat_x, "y": float(row_y)})
        return points

    @staticmethod
    def _read_line_viterbi_profile(
        band: np.ndarray,
        gray_band: np.ndarray | None,
        c_start: int,
        y0: int,
        y1: int,
        band_axis_offsets: np.ndarray,
        band_labels: np.ndarray,
        band_label_areas: np.ndarray,
        zero_offset: float = 0.0,
        l_bg: float = 255.0,
    ) -> list[dict[str, float]]:
        """全局最小代价 Viterbi 连续折线追踪器（分辨率分级自适应 + 2x 亚像素重心 + 保峰平滑）。

        根据列宽与采样高度自动识别 low / medium / high 分辨率级别：
        - low 窄列有灰度图时启用横向 2x 双三次上采样 + 灰度加权亚像素重心 + 斜坡去阶梯；
        - medium/high 列直接用灰度加权亚像素重心，兼顾精度与速度。
        """
        h = min(int(band.shape[0]), max(0, y1 - y0))
        w = int(band.shape[1]) if band.ndim == 2 else 0
        if h <= 0 or w <= 0:
            return []

        res_profile = classify_column_resolution(w, h)
        upsample = (
            int(res_profile["upsample_factor"])
            if gray_band is not None and w >= 8 and gray_band.shape[0] >= h and gray_band.shape[1] >= w
            else 1
        )
        axis_arr = np.asarray(list(band_axis_offsets), dtype=int) if not isinstance(band_axis_offsets, np.ndarray) else band_axis_offsets
        if upsample == 2:
            from PIL import Image

            w_work = w * 2
            gray_src = np.clip(gray_band[:h, :w], 0, 255).astype(np.uint8)
            gray_work = np.asarray(
                Image.fromarray(gray_src).resize(
                    (w_work, h), Image.Resampling.BICUBIC
                ),
                dtype=float,
            )
            # 按双三次像素中心对齐：将原图二值 mask 同步升到 2x 网格，并保留双三次灰度暗度阈值细化
            band_2x_mask = np.repeat(band[:h, :w], 2, axis=1)
            band_labels_work = np.repeat(band_labels[:h, :w], 2, axis=1)
            fg_vals = gray_src[band[:h, :w]]
            if fg_vals.size > 0:
                fg_thresh = min(float(l_bg) - 8.0, float(np.percentile(fg_vals, 85)) + 15.0)
                # 仅在原始二值前景邻域 1px 内做双三次暗度细化，绝不引入远端背景噪点
                dilated_mask = band_2x_mask.copy()
                dilated_mask[:, 1:] |= band_2x_mask[:, :-1]
                dilated_mask[:, :-1] |= band_2x_mask[:, 1:]
                band_work = dilated_mask & (gray_work <= fg_thresh)
                # 若某行被细化清空，回退该行原始 2x 掩膜
                empty_rows = band_2x_mask.any(axis=1) & ~band_work.any(axis=1)
                band_work[empty_rows] = band_2x_mask[empty_rows]
            else:
                band_work = band_2x_mask
            axis_offsets_work = (
                np.unique(np.concatenate([axis_arr * 2, axis_arr * 2 + 1]))
                if axis_arr.size > 0
                else np.empty(0, dtype=int)
            )
            zero_work = float(zero_offset) * 2.0
        else:
            w_work = w
            band_work = band[:h, :w]
            gray_work = gray_band[:h, :w] if gray_band is not None else None
            band_labels_work = band_labels[:h, :w]
            axis_offsets_work = axis_arr
            zero_work = float(zero_offset)

        max_area = (
            float(np.max(band_label_areas[1:])) if len(band_label_areas) > 1 else 1.0
        )
        from scipy import ndimage

        label_slices = ndimage.find_objects(band_labels_work)
        min_curve_yspan = min(
            _CURVE_YSPAN_MAX_PX,
            max(_CURVE_YSPAN_MIN_PX, int(round(_CURVE_YSPAN_FRACTION * h))),
        )
        label_y_spans = np.zeros(len(band_label_areas), dtype=int)
        for lb_idx, slc in enumerate(label_slices, start=1):
            if slc is not None and lb_idx < len(label_y_spans):
                label_y_spans[lb_idx] = int(slc[0].stop - slc[0].start)
        # 1. 探测列内部垂直参考线/未切净的左Y轴（实线或虚线）：占据 >=28% 行且 >=65% 占据行横向宽度 <=8px*upsample
        vref_cols = np.zeros(w_work, dtype=bool)
        max_vref_run = _VREF_MAX_RUN_PX * upsample
        # 扫到**整幅列宽**（含最右几像素）：rioja/Tilia 的列首尾相接，右边界上压着的
        # 是**下一列的左轴**。少扫 3px 等于让这条竖线拿不到惩罚，于是本列曲线在缺口处
        # 被它吸走（实测教程图 col0 line 在第 270 行读到 x=560 = 邻列轴线）。
        for x in range(0, w_work):
            col_ink = band_work[:h, x]
            if float(np.mean(col_ink)) < _VREF_MIN_COVERAGE:
                continue
            occ_rows = np.where(col_ink)[0]
            narrow_hits = 0
            for ry in occ_rows:
                left = x
                while left > 0 and band_work[ry, left - 1]:
                    left -= 1
                right = x
                while right < w_work - 1 and band_work[ry, right + 1]:
                    right += 1
                if (right - left + 1) <= max_vref_run:
                    narrow_hits += 1
            if narrow_hits / max(1, len(occ_rows)) >= _VREF_NARROW_FRACTION:
                vref_cols[max(0, x - upsample) : min(w_work, x + upsample + 1)] = True

        # 统计列内双段/多段分离行占比，以及左侧基线填充占比，精确区分：
        # - is_exagg_hybrid_col：左侧紧贴基线有 1x 暗填充（>=50% 行）+ 右侧有分离外轮廓线（>=10% 行）
        multi_run_count = 0
        baseline_ink_count = 0
        ink_row_count = 0
        spine_cutoff = max(2 * upsample, int(round(zero_work)) + upsample)
        for local_y in range(h):
            fg_m = np.where(band_work[local_y])[0]
            d_m = _without_axis_ink(fg_m, axis_offsets_work)
            if len(d_m) == 0:
                continue
            ink_row_count += 1
            if int(d_m[0]) <= spine_cutoff + _HYBRID_BASELINE_TOL_PX * upsample:
                baseline_ink_count += 1
            if int(np.sum(np.diff(d_m) > 1)) >= 1:
                multi_run_count += 1
        has_exagg_runs = ink_row_count > 0 and multi_run_count >= max(
            _MULTI_RUN_MIN_ROWS, int(_MULTI_RUN_MIN_FRACTION * ink_row_count)
        )
        is_exagg_hybrid_col = (
            has_exagg_runs
            and ink_row_count > 0
            and baseline_ink_count
            >= max(_HYBRID_BASELINE_MIN_ROWS, int(_HYBRID_BASELINE_FRACTION * ink_row_count))
        )

        # 2. 逐行收集候选前景段（跳过横贯整列的分区横线与左右边框）
        row_cands: list[list[tuple[float, float]]] = []
        for local_y in range(h):
            fg = np.where(band_work[local_y])[0]
            if len(fg) == 0:
                row_cands.append([])
                continue
            data_idx = _without_axis_ink(fg, axis_offsets_work)
            if len(data_idx) == 0:
                row_cands.append([])
                continue
            splits = np.where(np.diff(data_idx) > 1)[0] + 1
            runs = np.split(data_idx, splits)
            # 仅当存在贯穿全列 (>=92% 列宽) 的单条连续横线时才整行跳过；
            # 散点背景或长尖峰不会被误当横线整行丢弃。
            if w_work >= _FULL_LINE_MIN_WIDTH_PX * upsample and any(
                (int(r[-1]) - int(r[0]) + 1) >= _FULL_LINE_FRACTION * w_work for r in runs
            ):
                row_cands.append([])
                continue
            gray_row = (
                gray_work[local_y]
                if gray_work is not None and local_y < gray_work.shape[0]
                else None
            )
            raw_cands: list[tuple[float, float, int, int, float, int, float]] = []
            for run in runs:
                r0, r1 = int(run[0]), int(run[-1])
                if (
                    w_work >= _EDGE_GUARD_WIDTH_PX * upsample
                    and r0 >= w_work - _EDGE_GUARD_MARGIN_PX * upsample
                ):
                    continue
                cx_work = subpixel_line_centroid(gray_row, r0, r1, l_bg=l_bg)
                cx = _work_to_px(cx_work, upsample)
                r_width = (r1 - r0 + 1) / float(upsample)
                run_lbls = band_labels_work[local_y, run]
                comp_area = max(
                    (
                        int(band_label_areas[int(lb)])
                        for lb in run_lbls
                        if 0 < int(lb) < len(band_label_areas)
                    ),
                    default=0,
                )
                comp_yspan = max(
                    (
                        int(label_y_spans[int(lb)])
                        for lb in run_lbls
                        if 0 < int(lb) < len(label_y_spans)
                    ),
                    default=0,
                )
                area_norm = min(1.0, comp_area / max(1.0, max_area))
                if gray_row is not None:
                    mean_g = float(np.mean(gray_row[run])) / 255.0
                else:
                    mean_g = 0.0
                on_vref = bool(np.all(vref_cols[run])) and r_width <= float(_VREF_MAX_RUN_PX)
                vref_pen = _VREF_PENALTY if on_vref else 0.0
                spine_pen = _SPINE_PENALTY if r1 <= spine_cutoff else 0.0
                width_pen = _WIDTH_PENALTY if r_width > _WIDTH_PENALTY_OVER_PX else 0.0
                # 贴**列右缘**的孤立小连通域是邻列的轴头/标签残端，不是本列读数：
                # 教程图 col0 line 第 270–282 行在 x=560（列右缘）读到一块 7×13px 的
                # 邻列 Alnus 轴头，Viterbi 在曲线缺口处把它当候选（两版都中招）。
                # 判据用「连通域占比」而不是「贴边」单条件：真实的 100% 满格峰贴边，
                # 但它属于本列最大的填充/曲线连通域（area_norm≈1），不受影响。
                border_noise = r1 >= w_work - (
                    _EDGE_GUARD_MARGIN_PX + _BORDER_NOISE_MARGIN_PX
                ) * upsample and comp_area <= _BORDER_NOISE_AREA_FRACTION * max_area
                border_pen = _BORDER_NOISE_PENALTY if border_noise else 0.0
                emit = (
                    (1.0 - area_norm) * _AREA_NORM_WEIGHT
                    + mean_g * _GRAY_WEIGHT
                    + vref_pen
                    + spine_pen
                    + width_pen
                    + border_pen
                )
                raw_cands.append((cx, emit, r0, r1, r_width, comp_yspan, mean_g))

            # 若同行右侧存在纵向连续且墨迹足够深的主轮廓曲线（非浅灰散点/小圆圈），
            # 对左侧全部内侧段统一加惩罚（不再限制基线距离或宽度），避免蓝黄点在 1x 与外轮廓间左右横跳。
            # 若为混合夸张列上的单段实心宽尖峰（1x 填充与尖峰连成一体），额外生成右端线中心候选并惩罚左质心。
            cands: list[tuple[float, float]] = []
            if len(raw_cands) >= 2:
                if is_exagg_hybrid_col:
                    # 1x 暗填充 + 外轮廓夸张混合列：右侧只要有实墨迹（非浅灰杂点）即为外轮廓，
                    # 即使外轮廓因横线清理或抗锯齿断成多段也不退回左侧 1x 填充。
                    rightmost_continuous_x = max(
                        (item[0] for item in raw_cands[1:] if item[6] <= _CONTINUOUS_GRAY_STRICT),
                        default=-1.0,
                    )
                else:
                    rightmost_continuous_x = max(
                        (
                            item[0]
                            for item in raw_cands[1:]
                            if item[5] >= min_curve_yspan
                            and item[6] <= _CONTINUOUS_GRAY_MAX
                        ),
                        default=-1.0,
                    )
                for cx, emit, _r0, _r1, _r_width, _comp_yspan, _mean_g in raw_cands:
                    exagg_pen = (
                        _EXAGG_PENALTY
                        if (rightmost_continuous_x > 0.0 and cx < rightmost_continuous_x - 3.0)
                        else 0.0
                    )
                    cands.append((cx, emit + exagg_pen))
            elif len(raw_cands) == 1:
                cx, emit, r0, r1, r_width, comp_yspan, mean_g = raw_cands[0]
                if (
                    is_exagg_hybrid_col
                    and r_width >= 6.0
                    and comp_yspan >= min_curve_yspan
                    and mean_g <= _CONTINUOUS_GRAY_STRICT
                ):
                    tip_r0 = max(r0, r1 - max(2, 2 * upsample))
                    cx_tip_work = subpixel_line_centroid(gray_row, tip_r0, r1, l_bg=l_bg)
                    cx_tip = _work_to_px(cx_tip_work, upsample)
                    cands.append((cx, emit + 26.0))
                    cands.append((cx_tip, max(0.0, emit - 2.0)))
                else:
                    cands.append((cx, emit))
            row_cands.append(cands)

        valid_rows = [y for y, cs in enumerate(row_cands) if cs]
        if not valid_rows:
            return [
                {"row": y0 + y, "x": float(c_start), "y": float(y0 + y)}
                for y in range(h)
            ]

        # 3. Viterbi 动态规划求解全局最优连续曲线
        dx_weight = float(res_profile["viterbi_dx_weight"])
        dp_prev = np.array([c[1] for c in row_cands[valid_rows[0]]], dtype=float)
        back: list[np.ndarray] = []
        for idx in range(1, len(valid_rows)):
            y_prev = valid_rows[idx - 1]
            y_curr = valid_rows[idx]
            dy = max(1, y_curr - y_prev)
            prev_xs = np.array([c[0] for c in row_cands[y_prev]], dtype=float)
            curr_cands = row_cands[y_curr]
            dp_curr = np.empty(len(curr_cands), dtype=float)
            bp = np.empty(len(curr_cands), dtype=int)
            for j, (cx, emit) in enumerate(curr_cands):
                dx = np.abs(cx - prev_xs)
                trans = (dx / (1.0 + 0.25 * (dy - 1))) * (
                    dx_weight * _TRANS_DX_SCALE
                ) + np.minimum(dx, _TRANS_DX_CAP_PX) * _TRANS_DX_CAP_PENALTY
                scores = dp_prev + trans
                best_i = int(np.argmin(scores))
                dp_curr[j] = scores[best_i] + emit
                bp[j] = best_i
            dp_prev = dp_curr
            back.append(bp)

        chosen = np.empty(len(valid_rows), dtype=float)
        best_idx = int(np.argmin(dp_prev))
        chosen[-1] = row_cands[valid_rows[-1]][best_idx][0]
        for idx in range(len(valid_rows) - 2, -1, -1):
            best_idx = int(back[idx][best_idx])
            chosen[idx] = row_cands[valid_rows[idx]][best_idx][0]

        # 横向转折段峰尖/谷底回弹（支持 1–4 行宽的多行尖峰块与空心三角折返）：
        # Viterbi 倾向走 dx 最小的内侧根部，若连续横向墨迹块（跨 1–4 行）的两端进入/离开位置均明显在内侧，
        # 且端头墨迹足够深（非浅灰干扰圆），则把尖端对齐到峰尖/谷底。
        chosen_raw = chosen.copy()
        curve_gray_samples: list[float] = []
        if gray_work is not None:
            for idx_g, ly_g in enumerate(valid_rows):
                gx = int(np.clip(round(chosen_raw[idx_g] * (2.0 if upsample == 2 else 1.0)), 0, w_work - 1))
                curve_gray_samples.append(float(gray_work[ly_g, gx]))
        curve_dark_ref = float(np.median(curve_gray_samples)) if curve_gray_samples else 0.0
        tip_gray_max = curve_dark_ref + _TIP_GRAY_FRACTION * max(
            _TIP_GRAY_MIN_RANGE, float(l_bg) - curve_dark_ref
        )

        max_tip_span = _TIP_MAX_SPAN_ROWS
        for idx in range(1, len(valid_rows) - 1):
            ly = valid_rows[idx]
            fg = np.where(band_work[ly])[0]
            data_idx = _without_axis_ink(fg, axis_offsets_work)
            if len(data_idx) == 0:
                continue
            splits = np.where(np.diff(data_idx) > 1)[0] + 1
            for run in np.split(data_idx, splits):
                r_w = (int(run[-1]) - int(run[0]) + 1) / float(upsample)
                if r_w < _TIP_MIN_WIDTH_PX:
                    continue
                r0_px = _work_to_px(run[0], upsample)
                r1_px = _work_to_px(run[-1], upsample)
                if not (r0_px - 2.0 <= chosen_raw[idx] <= r1_px + 2.0):
                    continue
                # 向前后各最多看 max_tip_span 行，找出离开该横向突刺区域前的入/出位置
                prev_win = chosen_raw[max(0, idx - max_tip_span) : idx]
                next_win = chosen_raw[idx + 1 : min(len(valid_rows), idx + 1 + max_tip_span)]
                if len(prev_win) == 0 or len(next_win) == 0:
                    continue
                if (
                    np.min(prev_win) < r0_px + _TIP_EDGE_FRACTION * r_w
                    and np.min(next_win) < r0_px + _TIP_EDGE_FRACTION * r_w
                ):
                    if gray_work is None or float(gray_work[ly, int(run[-1])]) <= tip_gray_max:
                        chosen[idx] = r1_px
                elif (
                    np.max(prev_win) > r1_px - _TIP_EDGE_FRACTION * r_w
                    and np.max(next_win) > r1_px - _TIP_EDGE_FRACTION * r_w
                ):
                    if gray_work is None or float(gray_work[ly, int(run[0])]) <= tip_gray_max:
                        chosen[idx] = r0_px
                break

        # 4. 仅在首末有效行之间插值补齐被横线/缺口跳过的行；对 low/medium 列做保峰斜坡去阶梯
        first_v, last_v = valid_rows[0], valid_rows[-1]
        v_arr = np.array(valid_rows, dtype=float)
        interp_xs = np.interp(np.arange(h, dtype=float), v_arr, chosen)
        jitter_px = float(res_profile["slope_jitter_px"])
        if jitter_px > 0.0 and last_v - first_v >= 4:
            interp_xs[first_v : last_v + 1] = smooth_subpixel_slope_jitter(
                interp_xs[first_v : last_v + 1],
                max_jitter_px=jitter_px,
            )
        points: list[dict[str, float]] = []
        # `chosen` 是像素坐标 → 轴侧 cutoff 必须先换算（见 `_work_to_px` 的缺陷记录）。
        spine_cutoff_px = _work_to_px(spine_cutoff, upsample)
        anchor_top_to_axis = float(chosen[0]) <= spine_cutoff_px + _ANCHOR_AXIS_TOL_PX
        anchor_bot_to_axis = float(chosen[-1]) <= spine_cutoff_px + _ANCHOR_AXIS_TOL_PX
        for local_y in range(h):
            row_y = y0 + local_y
            if local_y < first_v and anchor_top_to_axis:
                feat_x = float(c_start)
            elif local_y > last_v and anchor_bot_to_axis:
                feat_x = float(c_start)
            else:
                feat_x = float(c_start + interp_xs[local_y])
            points.append({"row": row_y, "x": feat_x, "y": float(row_y)})
        return points

    @staticmethod
    def _read_symbol_profile(
        band: np.ndarray,
        c_start: int,
        c_end: int,
        y0: int,
        y1: int,
        band_axis_offsets: np.ndarray,
        zero_offset: float = 0.0,
    ) -> list[dict[str, float]]:
        """离散符号/存在度标记（symbol）识别：剔除左轴线后按连通域提取质心层位 (#133-1)。"""
        from skimage.measure import label as cc_label, regionprops

        h = max(0, y1 - y0)
        w = max(0, c_end - c_start)
        if h == 0 or w == 0:
            return []

        data_band = band[:h, :w].copy()
        if len(band_axis_offsets):
            valid_offsets = band_axis_offsets[band_axis_offsets < w]
            data_band[:, valid_offsets] = False
        axis_guard = int(zero_offset)
        if axis_guard > 0:
            data_band[:, : min(w, axis_guard)] = False

        labeled = cc_label(data_band, connectivity=2)
        symbol_map: dict[int, float] = {}
        max_sym_h = max(20, int(0.25 * h))
        full_line_w = max(10, w - 2)

        valid_props = []
        for prop in regionprops(labeled):
            if prop.area < 4:
                continue
            minr, minc, maxr, maxc = prop.bbox
            bh = maxr - minr
            bw = maxc - minc
            # 过滤残余长竖线或贯穿整列的横线
            if bh > max_sym_h and bw <= 3:
                continue
            if bw >= full_line_w and bh <= 3:
                continue
            valid_props.append(prop)

        # 过滤垂直虚线参考点（沿同一 x 轴**等距**排列的小圆点/方块）。
        # 判据见 `_vertical_grid_symbol_labels`。
        grid_labels = _vertical_grid_symbol_labels(
            [
                (
                    tuple(p.bbox),
                    float(p.area),
                    int(p.label),
                    float(p.centroid[1]),
                    float(p.centroid[0]),
                )
                for p in valid_props
            ],
            band_height=h,
        )
        if grid_labels:
            valid_props = [p for p in valid_props if p.label not in grid_labels]

        med_bh = (
            float(np.median([p.bbox[2] - p.bbox[0] for p in valid_props]))
            if valid_props
            else 0.0
        )

        try:
            from scipy.ndimage import binary_fill_holes as _fill_holes
            from scipy.signal import find_peaks
        except ImportError:
            _fill_holes = None
            find_peaks = None

        for prop in valid_props:
            minr, minc, maxr, maxc = prop.bbox
            bh = maxr - minr
            bw = maxc - minc
            ref_h = min(med_bh, max(3.0, float(bw))) if med_bh >= 3.0 else float(bw)
            split_done = False

            # 垂直粘连符号拆分：先填充空心圆环内部避免双峰，再按逐行投影局部波峰拆分
            if find_peaks is not None and ref_h >= 3.0 and bh >= max(7, int(round(ref_h * 1.65))):
                comp_mask = labeled[minr:maxr, minc:maxc] == prop.label
                filled_mask = _fill_holes(comp_mask) if _fill_holes is not None else comp_mask
                row_counts = filled_mask.sum(axis=1).astype(float)
                if len(row_counts) >= 5:
                    smooth = np.convolve(row_counts, np.array([0.25, 0.5, 0.25]), mode="same")
                else:
                    smooth = row_counts
                min_dist = max(3, int(round(ref_h * 0.65)))
                prom = max(0.4, 0.12 * float(smooth.max()))
                peaks, _ = find_peaks(smooth, distance=min_dist, prominence=prom)
                if len(peaks) >= 2:
                    split_done = True
                    bounds = [0]
                    for idx in range(len(peaks) - 1):
                        bounds.append(int((int(peaks[idx]) + int(peaks[idx + 1])) // 2) + 1)
                    bounds.append(bh)
                    for b0, b1 in zip(bounds[:-1], bounds[1:]):
                        sub = comp_mask[b0:b1, :]
                        ys, xs = np.nonzero(sub)
                        if len(ys) == 0:
                            continue
                        cy = y0 + minr + b0 + int(round(float(np.mean(ys))))
                        cx = float(c_start + minc) + float(np.mean(xs))
                        if cy not in symbol_map or cx > symbol_map[cy]:
                            symbol_map[cy] = cx

            if not split_done:
                cy = y0 + int(round(float(prop.centroid[0])))
                cx = float(c_start) + float(prop.centroid[1])
                if cy not in symbol_map or cx > symbol_map[cy]:
                    symbol_map[cy] = cx

        return [
            {
                "row": row_y,
                "x": symbol_map.get(row_y, float(c_start)),
                "y": float(row_y),
            }
            for row_y in range(y0, y1)
        ]

    def _compensate_broken_inner_rows(
        self,
        mask: np.ndarray,
        col: dict[str, Any],
        c_start: int,
        c_end: int,
        points: list[dict[str, float]],
        col_index: int,
    ) -> tuple[list[int], list[int]]:
        """把"外线断开"的行从内线补回外线位置，返回 `(broken_rows, ambiguous_rows)`。

        ## 物理事实（recon-20261117，用户已确认，此处不复述论证）

        这批列把同一组数据画了两层：贴轴的填充/曲线（**内线** = 真值）与外侧放大曲线
        （**外线** = 真值 × `exaggeration_mult`）。取数口径是"本行最右墨迹"，正常行读到
        外线，`px_to_value` 再除以倍率得真值。外线在部分行**断开**，这些行的最右墨迹退化
        成内线，除倍率后只有真值的 1/mult —— 图上因此出现并不存在的低谷。

        ## 修法（用户拍板）：内线 × 倍率

        行级特例只能改 x：`x ← z0 + (x_in − z0) × mult`，于是
        `(x − z0) × slope / mult ≡ (x_in − z0) × slope`，恒等于"这一行不除倍率"，与换算
        侧零耦合。`z0` 必须与 `px_to_value` 用同一个 0 点（`scale.abs_px0`）；换成别的 0 点
        会让两种口径差一个轴粗、再被乘 mult。

        补 x 发生在 `_interpolate_across_hlines` **之前**：横线行的插值因此发生在"已折算成
        同一物理量"的空间里（断线行的 `z0 + mult·d` 与正常行的外线位置本就重合），
        若在插值之后再补，横线行会把内线与外线混在一起平均。

        ## 判据与常量

        逐行取列窗内的连续墨迹段，**三条同时成立**才判 broken：

        1. **只有一段**——有外线的行一定有第二段（外线与填充之间隔着空白）；
        2. 该段**贴轴**（起点 ≤ `c_start + _INNER_RUN_START_TOL_PX`）→ 它是内线，
           右缘记 `x_in`；
        3. 段宽 ≤ `_INNER_WIDTH_MEDIAN_FACTOR` × 同列"两段行"的内线宽中位数，且
           `x_in − z0 ≤ 中位(外线距/内线距) × (x_in − z0) + _OUTER_DIST_SLACK_PX`。

        兜底判据：只有一段且段宽 `< _BROKEN_INNER_MAX_WIDTH_PX` 也算候选。它与上面三条
        在本图量级下等价——内线 = 轴线（≤5px）+ 贴轴曲线（1–2px）恒 < 8px；而"内外线相接"
        造成的单段实测 ≥ 19px，永远落不进 8px。误判方向：**厚轴图（轴粗 ≥ 8px）会漏判**
        （读数偏小 1/mult，与现状相同），不会反向误补。

        候选行还要过**可分辨性**这一关，否则不改：

        * `内线距 < _BROKEN_MIN_INNER_DIST_PX`（4px）→ 判不出。值这么小时内线只有 1–3px，
          放大后外线也只偏 5–15px，两条线被抗锯齿并成一段就分不清"外线断了"和
          "内外线贴在一起"，硬补等于把 1px 的小值乘成 5px；
        * `外线该在的位置 − 本行墨迹右缘 < _BROKEN_OUTER_CLEARANCE_PX`（4px）→ 本行墨迹
          已经压在外线位置上，没有"缺失"可言。

        这两关拒掉的行进 `ambiguous_rows`（不补偿，`source="ambiguous"`）；另有"内线小到
        判不出"的非候选行（外线在、只是贴得近）也进 `ambiguous_rows`，但读数不动、
        `source` 仍是 `"read"` —— 该列表回答的是"这一行有没有判别力"，不是"改了什么"。

        倍率取 `resolve_column_scale(...).exaggeration_mult`——唯一解析入口（列级 > 组级 >
        历史键，`<=1` 视为未放大），且它正是 `px_to_value` 要除的那个数；两处取同一个值，
        补偿与除法才会精确抵消。解析不到或 ≤1 时整条逻辑不启动：没有倍率就没有"两层"，
        硬补会把普通单层列的读数放大 mult 倍。此时也**不写 `source` 字段**——普通列的点
        字典必须与改动前逐字节相同（`tests/unit/test_digitize_golden.py` 钉着 x 序列）。

        ## 顺带落库：内线 / 外线右缘（issue #99）

        本方法本来就要量两条线各自的右缘（判"外线断开"必须知道内线右缘，判"外线在哪"
        要末段右缘），此前用完即弃。现在**同时看到两条线段**的行把这两个数写进点字典
        `inner_xs_px` / `outer_xs_px`（键名与写入口在 `layers.py`，唯一一处定义），
        供 `FLAG_EXAGG_RATIO` 逐行算 `(outer−z0)/(inner−z0)`。

        - **哪些列**：`exaggeration_mult > 1` 的列（上面的早退决定了这一点：没有倍率
          就不进入本方法，一个键都不写，点字典与 #99 之前逐字节相同）。
        - **哪些行**：列窗内 ≥2 段连续墨迹、首段贴轴（起点 ≤ `c_start + 5px`）、
          且末段右缘严格在首段右缘外侧的行。
        - **哪些行不写**：① 外线整行断裂的行——它只有内线一段，没有外线可测，`x` 由
          "内线 × 倍率"补出，那个位置是算出来的，拿它当外线读数算 ratio 恒等于倍率，
          属自证循环；② 内线不贴轴的行（首段离轴太远，分不清哪条是内线）。
        - **缺省不写键**：没有成对读数的行**不写这两个键**，绝不写 0 —— 0 会算出
          `ratio = 0`，把"没有读数"变成一条假告警。
        - **旧工程**：工程包存的是控制点，稠密点不入库，载入后重新数字化之前没有任何
          逐行读数；"点字典没有这两个键"因此是正常状态，`qa.py` 据此整列标 `skipped`。
        """
        scale = resolve_column_scale(self, col, col_index)
        mult = scale.exaggeration_mult
        if mult is None or mult <= 1.0:
            return [], []
        zero = float(scale.abs_px0)

        row_segments: list[tuple[dict[str, float], list[tuple[int, int]]]] = []
        for point in points:
            row_y = int(point["row"])
            if row_y < 0 or row_y >= mask.shape[0]:
                continue
            row_segments.append((point, _ink_runs(mask[row_y, c_start:c_end])))

        # 先量这一列的两层几何：内线宽中位数与"外线距/内线距"中位数。
        inner_widths: list[float] = []
        outer_ratios: list[float] = []
        for _point, segments in row_segments:
            if len(segments) < 2:
                continue
            run_start, run_end = segments[0]
            if run_start > _INNER_RUN_START_TOL_PX:
                continue
            inner_dist = (c_start + run_end) - zero
            outer_dist = (c_start + segments[-1][1]) - zero
            inner_widths.append(float(run_end - run_start + 1))
            if inner_dist > 0 and outer_dist > inner_dist:
                outer_ratios.append(outer_dist / inner_dist)
        median_outer_ratio: float | None = (
            float(np.median(outer_ratios)) if outer_ratios else None
        )
        if not inner_widths:
            # 整列看不到外线：宽基准退化为全列首段宽度（见常量处的说明）。
            inner_widths = [
                float(segments[0][1] - segments[0][0] + 1)
                for _point, segments in row_segments
                if segments and segments[0][0] <= _INNER_RUN_START_TOL_PX
            ]
        if not inner_widths:
            return [], []
        median_inner_width = float(np.median(inner_widths))

        broken_rows: list[int] = []
        ambiguous_rows: list[int] = []
        for point, segments in row_segments:
            row_int = int(point["row"])
            # 内线距：本行最左侧那段（贴轴的那段）的右缘到 0 点的距离。
            inner_dist: float | None = None
            if segments and segments[0][0] <= _INNER_RUN_START_TOL_PX:
                inner_dist = (c_start + segments[0][1]) - zero
            candidate = len(segments) == 1 and inner_dist is not None and inner_dist > 0
            if candidate:
                run_end = segments[0][1]
                width = float(run_end - segments[0][0] + 1)
                narrow_enough = width <= _INNER_WIDTH_MEDIAN_FACTOR * median_inner_width
                # 比值判据：整列没有一行带外线时无基准可比，按"成立"处理（此时每一行都
                # 只有内线，"外线缺失"没有反例可反驳）。
                inside_envelope = median_outer_ratio is None or (
                    inner_dist <= median_outer_ratio * inner_dist + _OUTER_DIST_SLACK_PX
                )
                # 单段太窄就是"只剩内线"：宽 < 8px 的兜底判据（见 docstring）。
                candidate = (narrow_enough and inside_envelope) or (
                    width < _BROKEN_INNER_MAX_WIDTH_PX
                )
            if candidate:
                # 可分辨性：内线太小 / 本行墨迹已经压到外线该在的位置 → 判不出，不改。
                # 后一条对单段行恒等于 (mult−1)×inner_dist，所以起作用的是前一条；
                # 留着它是为了让"外线位置必须真的空着"这条前提在代码里显式成立。
                outer_position = zero + inner_dist * mult
                clearance = outer_position - float(c_start + segments[0][1])
                if (
                    inner_dist < _BROKEN_MIN_INNER_DIST_PX
                    or clearance < _BROKEN_OUTER_CLEARANCE_PX
                ):
                    point["source"] = "ambiguous"
                    ambiguous_rows.append(row_int)
                    continue
                # 内线 × 倍率 = 外线该在的位置；px_to_value 再除以同一个倍率 → 等于不除。
                point["x"] = float(outer_position)
                point["source"] = "broken_inner"
                broken_rows.append(row_int)
                continue
            # 非候选行读数不动；内线小到判不出的行只登记，供下游知道"这一行没有判别力"。
            point["source"] = "read"
            if inner_dist is not None and 0 < inner_dist < _BROKEN_MIN_INNER_DIST_PX:
                ambiguous_rows.append(row_int)
            # 双层读数落库（issue #99）：这一行墨迹里**两条线都在**——首段贴轴是内线，
            # 末段是外线，两个右缘各自独立可测，成对写进点字典。
            #
            # 只有两段及以上的行才写：断线行（只有内线一段）的"外线位置"是下面按
            # `zero + inner_dist × mult` 算出来的，拿它当外线读数去算 ratio 恒等于倍率，
            # 是自证循环。哪一列、哪些行会带这两个键，见 `layers.py` 的模块 docstring。
            if len(segments) >= 2 and inner_dist is not None and inner_dist > 0.0:
                inner_right = float(c_start + segments[0][1])
                outer_right = float(c_start + segments[-1][1])
                if outer_right > inner_right:
                    store_layer_pair(point, inner_x=inner_right, outer_x=outer_right)

        broken_rows.sort()
        ambiguous_rows.sort()
        return broken_rows, ambiguous_rows

    def _interpolate_across_hlines(
        self, points: list[dict[str, float]], c_start: int
    ) -> None:
        """跨横线插值：以 Step 5 确认的横线几何区间 [y0, y1] 为唯一事实源，按相邻行线性补回来（就地改 points）。"""
        removed_rows: set[int] = set()
        for cand in getattr(self, "line_candidates", []) or []:
            if cand.get("axis") == "h" and cand.get("status") == "removed":
                geom = cand.get("geometry")
                if isinstance(geom, dict):
                    y_min = min(int(geom.get("y0", 0)), int(geom.get("y1", 0)))
                    y_max = max(int(geom.get("y0", 0)), int(geom.get("y1", 0)))
                else:
                    cy = int(round(float(cand.get("at", cand.get("y", 0)))))
                    w = int(round(float(cand.get("width", cand.get("thickness", 1)))))
                    y_min = cy - w // 2
                    y_max = y_min + w - 1
                for r in range(y_min, y_max + 1):
                    removed_rows.add(r)

        if removed_rows and points:
            raw_vals = np.array([p["x"] - c_start for p in points], dtype=float)
            rel_hlines = [
                idx
                for idx, p in enumerate(points)
                if int(round(float(p.get("row", p.get("y", 0))))) in removed_rows
            ]
            if rel_hlines:
                interp_vals = interpolate_hlines(raw_vals[:, np.newaxis], rel_hlines)[
                    :, 0
                ]
                for p_idx in rel_hlines:
                    points[p_idx]["x"] = float(c_start + interp_vals[p_idx])

    def _zero_point_x(self, col_index: int) -> float | None:
        """该列的 0 点像素（列左缘 + 轴粗）。取不到返回 None。"""
        cols = getattr(self, "columns", None) or []
        if col_index < 0 or col_index >= len(cols):
            return None
        col = cols[col_index]
        c_start = float(col.get("startX", col.get("start", 0.0)) or 0.0)
        try:
            group = _resolve_column_group(self, col)
        except Exception:  # pragma: no cover - 组结构异常时退化为无轴粗
            group = None
        return c_start + float(resolve_axis_stroke(col, group))

    def _reject_below_zero_point(self, col_index: int, row: int, x: float) -> None:
        """手工点落在 0 点左侧时拒绝（不静默钳制：那是用户亲手放的点）。

        x == 0 点允许——丰度 0 是合法数据；只有严格小于 0 点才是负读数。
        """
        zero = self._zero_point_x(col_index)
        if zero is None:
            return
        if float(x) < zero - 1e-9:
            raise JsonRpcError(
                INVALID_PARAMS,
                f"读数不能为负：该列 0 点在 x={zero:.6g}，"
                f"你给的点（row {row}, x={float(x):.6g}）在它左侧。",
            )

    def _turning_control_points(
        self,
        points: list[dict[str, float]],
        c_start: int,
        y0: int,
        y1: int,
        col_index: int,
        col_width: float,
        zero_offset: float = 0.0,
    ) -> tuple[dict[int, float], list[dict[str, Any]]]:
        """按垂直误差界抽拐点，再补首末两个端点控制点，返回 (行号→x 字典, 控制点列表)。

        判据是**垂直距离**（见 straditize_core.curve.detect_turning_points_vertical）：
        显著极值（凸点/凹点/肩部）作为强制锚点先保留，锚点之间再用垂直 RDP 加密到
        VERTICAL_TOLERANCE_PX 的误差界，因此"重构 vs 逐行轮廓"的 P95/max 误差
        有上界，而不是靠调阈值碰运气。

        三条旧启发式**已删除**，它们都只在"看不出错"的地方悄悄丢点：
        ① 只在锚点区间长度 > 6 行时才跑 RDP（短区间完全不复核）——实测列底
           172→5 的一行台阶因此被拉成 3 行斜坡，单点误差 110px；
        ② 丢弃 |v| <= baseline_px 的近基线点——台阶脚恰好落在基线附近；
        ③ max_points 上限裁剪。
        """
        control_points: dict[int, float] = {}
        # 0 点是轴线右缘（列左缘 + 轴粗）：控制点落在它左侧等于给出负读数，
        # 因此曲线宽度的下限取轴粗，而不是 0。
        min_width = max(0.0, float(zero_offset))
        curve_profile = np.clip(
            np.array([p["x"] - c_start for p in points], dtype=float), min_width, None
        )
        # 显著度随列宽缩放：绝对显著度在宽列上会把抗锯齿与基线抖动当作拐点。
        # 下限设为 2.5px：贴轴处 2.0px 的量化与抗锯齿抖动不作为 mandatory 极值，
        # 避免生成密集的贴轴伪拐点；垂直容差仍为绝对 2px，重构误差由误差界兜底。
        res_cfg = classify_column_resolution(float(col_width), len(curve_profile))
        prominence_px = max(
            2.2 if res_cfg["tier"] == "low" else 2.5,
            (0.015 if res_cfg["tier"] == "low" else 0.005) * float(col_width),
        )
        turning_rows, turning_vals, is_mandatory = detect_turning_points_vertical(
            curve_profile,
            epsilon=VERTICAL_TOLERANCE_PX,
            prominence=prominence_px,
            min_distance=int(res_cfg["turning_min_distance"]),
        )
        kept_rows, kept_vals = prune_axis_pileups(
            turning_rows, turning_vals, is_mandatory
        )
        # 兜底：去堆叠的两点并一点可能把误差顶起来，这里把超差行补回去。
        raw_rel_rows = np.arange(len(curve_profile), dtype=float)
        kept_rows, kept_vals = enforce_error_bound(
            raw_rel_rows,
            curve_profile,
            kept_rows,
            kept_vals,
        )
        # 保峰去噪：移除斜坡上的冗余非极值过渡点（严守 P95 <= 2px、零吞峰、法向误差 <= 1.8px）。
        mandatory_rows = {
            int(round(turning_rows[i]))
            for i in range(len(turning_rows))
            if is_mandatory[i]
        }
        kept_rows, kept_vals = prune_slope_noise(
            raw_rel_rows,
            curve_profile,
            kept_rows,
            kept_vals,
            mandatory_rows=mandatory_rows,
        )

        removed_hl_bands = []
        for cand in getattr(self, "line_candidates", []) or []:
            if cand.get("axis") == "h" and cand.get("status") == "removed":
                geom = cand.get("geometry")
                if isinstance(geom, dict):
                    y_min = min(int(geom.get("y0", 0)), int(geom.get("y1", 0)))
                    y_max = max(int(geom.get("y0", 0)), int(geom.get("y1", 0)))
                else:
                    cy = int(round(float(cand.get("at", cand.get("y", 0)))))
                    w = int(round(float(cand.get("width", cand.get("thickness", 1)))))
                    y_min = cy - w // 2
                    y_max = y_min + w - 1
                # [y0 - 1, y1 + 1] 屏蔽伪拐点
                removed_hl_bands.append((y_min - 1, y_max + 1))

        def _in_removed_hl(row_val: int) -> bool:
            return any(b0 <= row_val <= b1 for b0, b1 in removed_hl_bands)

        row_source_map = {
            int(round(float(p.get("row", p["y"])))): str(p.get("source") or "read")
            for p in points
        }

        ctrl_pts_list: list[dict[str, Any]] = []
        for idx_k, (r_rel, v_rel) in enumerate(zip(kept_rows, kept_vals)):
            r_int = int(y0 + r_rel)
            if _in_removed_hl(r_int):
                # 仅当该点明显向右突刺出上下邻近正常曲线（残余横线毛刺）时才跳过；
                # 穿过实心填充区的真实拐点保留，避免 Issue #97 在横线处削平峰谷。
                nbr_vals = [
                    float(kept_vals[j])
                    for j in range(max(0, idx_k - 2), min(len(kept_vals), idx_k + 3))
                    if j != idx_k and not _in_removed_hl(int(y0 + kept_rows[j]))
                ]
                if nbr_vals and float(v_rel) - float(np.median(nbr_vals)) > 5.0:
                    continue
            x_val = float(c_start + max(min_width, float(v_rel)))
            control_points[r_int] = x_val
            pt_source = row_source_map.get(r_int, "read")
            ctrl_pts_list.append(
                {
                    "id": f"pt_{col_index}_{r_int}",
                    "x": x_val,
                    "y": float(r_int),
                    "type": "peak" if v_rel > 1.0 else "trough",
                    "isManual": False,
                    "source": pt_source,
                }
            )

        # Ensure endpoints exist。末端锚点落在**最后一行的实测点**上，不落在 `y1`：
        # `y1` 是 ROI 下边界，那一行属图框、不在行集里（见 `_read_column_profile`），
        # 拿它当锚点会在数据末行下方 1px 留一个拖得动却没有数据支撑的手柄。
        last_row = int(round(float(points[-1].get("row", points[-1]["y"]))))
        y0_x = float(c_start + max(min_width, points[0]["x"] - c_start))
        y1_x = float(c_start + max(min_width, points[-1]["x"] - c_start))

        # 仅在非空且真实有必要闭合时设置首末端点；
        # 若首行/末行本身就是无墨迹行（未探测到有效数据），严禁在空行强塞伪拐点拽回 0 轴（issue: 边缘多出一个点收到 0 处）！
        has_ink_0 = bool(points[0]["x"] > c_start + min_width)
        has_ink_1 = bool(points[-1]["x"] > c_start + min_width)

        if has_ink_0 or len(ctrl_pts_list) == 0:
            control_points[y0] = y0_x
            if not any(p["y"] == float(y0) for p in ctrl_pts_list):
                ctrl_pts_list.insert(
                    0,
                    {
                        "id": f"pt_{col_index}_{y0}",
                        "x": y0_x,
                        "y": float(y0),
                        "type": "trough"
                        if y0_x <= c_start + min_width + 1.0
                        else "transition",
                        "isManual": False,
                        "source": row_source_map.get(int(y0), "read"),
                    },
                )
        if has_ink_1 or len(ctrl_pts_list) == 0:
            control_points[last_row] = y1_x
            if not any(p["y"] == float(last_row) for p in ctrl_pts_list):
                ctrl_pts_list.append(
                    {
                        "id": f"pt_{col_index}_{last_row}",
                        "x": y1_x,
                        "y": float(last_row),
                        "type": "trough"
                        if y1_x <= c_start + min_width + 1.0
                        else "transition",
                        "isManual": False,
                        "source": row_source_map.get(last_row, "read"),
                    },
                )

        ctrl_pts_list.sort(key=lambda p: p["y"])
        return control_points, ctrl_pts_list

    def update_control_point(
        self,
        col_index: int,
        row: int,
        x: float,
        remove: bool = False,
    ) -> dict[str, Any]:
        """Adds, updates, or removes a control point and recalculates interpolated curve."""
        if col_index not in self.column_points:
            try:
                self._digitize_column(col_index)
            except Exception:
                raise JsonRpcError(
                    STATE_ERROR,
                    f"Column {col_index} has not been digitized yet. Call core.digitize first.",
                )

        # 入口守卫：这两样都可能为空，缺了就直接 500（实测 `float() argument must be
        # a string or a real number, not 'NoneType'` 冒成 -32603，用户只会看到
        # "后端算法执行异常，请查看服务器控制台日志" —— 不可执行）。缺就说清缺什么。
        ylim = getattr(self, "data_ylim", None)
        if not ylim or len(ylim) < 2 or ylim[0] is None or ylim[1] is None:
            raise JsonRpcError(
                STATE_ERROR,
                "缺少可读数据范围（data_ylim 为空）：请先在步骤 2 确认有效区，再增删控制点。",
            )
        usable_xs = [
            p.get("x")
            for p in (self.column_points.get(col_index) or [])
            if p.get("x") is not None
        ]
        if not usable_xs:
            raise JsonRpcError(
                STATE_ERROR,
                "该列缺少可读点（点的 x 全为空）：请先重新数字化该列，再加控制点。",
            )

        ctrls = self.control_points.get(col_index, {})
        y0 = round(ylim[0])
        y1 = round(ylim[1])

        action = "updated"
        manual = dict(self._manual_store().get(col_index, {}))
        if remove:
            if ctrls:
                nearest_row = min(ctrls.keys(), key=lambda r: abs(r - row))
                if abs(nearest_row - row) <= max(15, (y1 - y0) // 10):
                    del ctrls[nearest_row]
                    manual.pop(nearest_row, None)
                    action = "removed"
                else:
                    raise JsonRpcError(
                        INVALID_PARAMS, f"No control point near row {row} to remove"
                    )
            else:
                raise JsonRpcError(
                    INVALID_PARAMS, "No control points available to remove"
                )
        else:
            self._reject_below_zero_point(col_index, int(row), float(x))
            ctrls[int(row)] = float(x)
            # 这里的每一次写都是用户在图上的显式编辑 → 记为手工点
            manual[int(row)] = {"x": float(x), "kind": "manual"}
            action = "updated"
        self._manual_store()[col_index] = manual

        # Ensure boundary anchor points exist。
        #
        # 末端锚点取 `y1 - 1`（最后一行的实测点），与 `_digitize_column` 写下的锚点集
        # 一致：`y1` 那一行属图框、不在行集里，若这里仍注 `y1`，每次同步都会被判成
        # "删掉 y1 那枚、加上 y1-1 那枚"，凭空多一个 ±25 行的窗口。
        # 除了这两个端点，不注入调用方没给的其它行 —— 本方法的契约是
        # "`points` 就是这一列现在全部锚点"，多补一枚会让"同一批锚点连发两次"退化成 rebuild。
        last_row = max(int(y0), int(y1) - 1)
        if y0 not in ctrls:
            ctrls[y0] = float(usable_xs[0])
        if last_row not in ctrls:
            ctrls[last_row] = float(usable_xs[-1])

        # 脏状态：`ctrls` 里可能有值为 None 的历史条目（例如组标度被清空后旧控制点残留）。
        # 直接喂给 PchipInterpolator 会抛 `float() argument must be ... not 'NoneType'`，
        # 被 handler 包成 -32603「后端算法执行异常」——用户完全无法执行。
        # 这里剔除脏值，并在剩余点不足时给可执行提示。
        dirty_rows = [r for r, v in list(ctrls.items()) if v is None]
        for r in dirty_rows:
            ctrls.pop(r, None)
        if len(ctrls) < 2:
            raise JsonRpcError(
                STATE_ERROR,
                "该列的控制点不足（剔除无效值后少于 2 个）：请重新数字化该列，或重新添加控制点。",
            )

        sorted_rows = sorted(ctrls.keys())
        sorted_x = [float(ctrls[r]) for r in sorted_rows]

        all_rows = np.arange(y0, last_row + 1)
        if len(sorted_rows) >= 3 and PchipInterpolator is not None:
            interpolator = PchipInterpolator(sorted_rows, sorted_x)
            interpolated_x = interpolator(all_rows)
        else:
            interpolated_x = np.interp(all_rows, sorted_rows, sorted_x)

        new_points = []
        for r_val, x_val in zip(all_rows, interpolated_x):
            new_points.append({"row": int(r_val), "x": float(x_val), "y": float(r_val)})

        self.column_points[col_index] = new_points
        self.control_points[col_index] = ctrls

        return {
            "col_index": col_index,
            "action": action,
            "updated_row": int(row),
            "control_points_count": len(ctrls),
            "points": new_points,
        }

    def _rebuild_column_points_from_anchors(
        self, c_idx: int, ctrls: dict[int, float]
    ) -> None:
        """锚点变了 -> 按锚点重建整列稠密曲线（画布与导出读同一份）。

        为什么不能只 pop 掉让下游重建：_ensure_export_column_points 只在
        column_points **整张表为空**时才补点，pop 掉一列不会触发重建 ——
        实测 pop 之后该列读出 0.0（被 clamp），链路断在这里。
        """
        rows = sorted(ctrls)
        if not rows:
            self.column_points.pop(c_idx, None)
            return
        span = list(range(int(rows[0]), int(rows[-1]) + 1))
        xs = np.interp(
            span,
            [float(row) for row in rows],
            [float(ctrls[row]) for row in rows],
        )
        self.column_points[c_idx] = [
            {"row": int(row), "x": float(x)} for row, x in zip(span, xs)
        ]
        self.control_point_columns = set(
            getattr(self, "control_point_columns", set()) or set()
        ) | {c_idx}

    def set_control_points(
        self, col_index: int | str, points: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """整列同步锚点：画布上一次编辑（拖动结束 / 删除 / 微调去抖）一次往返落库。

        `points` = [{"row": int, "x": float, "manual": bool}]，语义是「这一列现在就是这些
        锚点」——整列替换，不是增量。存在的理由：画布编辑一次可能同时改好几个锚点，
        走单点接口 `core.updateControlPoint` 要逐点往返。

        **只重写改动锚点的邻域**（`_ANCHOR_PATCH_WINDOW_ROWS` 行窗口）：
        用户拖的是一个手柄，改的却必须是整列形状 —— 旧实现按"436 个锚点的分段线性
        插值"整列重写，把 1521 行稠密轮廓换成插值折线（实测 mean|Δx| = 0.68px、
        max|Δx| = 47px，只有锚点所在行 Δ = 0），于是"一编辑就退回拐点"。
        现在窗口外的行**逐值保留**原 `column_points`（墨迹曲线），窗口内才按新锚点
        线性重算；窗口外的行若原本不存在，仍然不存在（不给没测过的行编数）。
        """
        c_idx = self._resolve_col_index(col_index)
        if 0 <= c_idx < len(self.columns) and self.columns[c_idx].get("is_locked"):
            raise JsonRpcError(
                STATE_ERROR,
                "该列已锁定，请先解锁再编辑控制点。",
            )
        if c_idx not in self.column_points:
            try:
                self._digitize_column(c_idx)
            except Exception:
                raise JsonRpcError(
                    STATE_ERROR,
                    f"Column {c_idx} has not been digitized yet. Call core.digitize first.",
                )

        ylim = getattr(self, "data_ylim", None)
        has_ylim = bool(
            ylim and len(ylim) >= 2 and ylim[0] is not None and ylim[1] is not None
        )
        if has_ylim:
            y0, y1 = sorted((round(float(ylim[0])), round(float(ylim[1]))))
            last_row = max(int(y0), int(y1) - 1)
        else:
            y0 = y1 = last_row = None

        ctrls: dict[int, float] = {}
        row_is_manual: dict[int, bool] = {}
        explicit_sources: dict[int, str] = {}
        manual = dict(self._manual_store().get(c_idx, {}))
        for point in points or []:
            row_raw = point.get("row", point.get("y"))
            x_raw = point.get("x")
            if row_raw is None or x_raw is None:
                raise JsonRpcError(
                    INVALID_PARAMS,
                    "控制点必须同时带 row 与 x：收到 " + repr(point),
                )
            row = int(round(float(row_raw)))
            if has_ylim and y1 is not None and last_row is not None and row == int(y1):
                # 底边 ROI 虚线框所在行 y1 属图框，落在 y1 的操作钳制回实际末行 last_row (y1 - 1)
                row = last_row
            self._reject_below_zero_point(c_idx, row, float(x_raw))
            is_man = bool(point.get("manual", True))
            if row in ctrls and row_is_manual.get(row, False) and not is_man:
                # 同一整数行上已落人工点时，禁止排在后面的旧自动点覆盖
                continue
            ctrls[row] = float(x_raw)
            row_is_manual[row] = is_man
            src_raw = point.get("source")
            src_val = str(src_raw).strip() if isinstance(src_raw, str) and src_raw.strip() else None
            if src_val is not None:
                explicit_sources[row] = src_val
            if is_man:
                rec: dict[str, Any] = {"x": float(x_raw), "kind": "manual"}
                if src_val is not None:
                    rec["source"] = src_val
                elif isinstance(manual.get(row), dict) and manual[row].get("source"):
                    rec["source"] = manual[row]["source"]
                manual[row] = rec
            else:
                manual.pop(row, None)

        def _serialized_control_points() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for r in sorted(ctrls):
                entry: dict[str, Any] = {
                    "row": int(r),
                    "x": float(ctrls[r]),
                    "manual": bool(r in manual),
                }
                src = explicit_sources.get(r)
                if not src and isinstance(manual.get(r), dict):
                    src = manual[r].get("source")
                if src:
                    entry["source"] = src
                out.append(entry)
            return out
        # 整列替换语义：已从控制点列表删除的手工锚点必须同步移出 manual_points，
        # 否则后续重新数字化（digitize / redigitize_all）会将其重新合入。
        for stale_row in [r for r in manual if r not in ctrls]:
            manual.pop(stale_row, None)

        col = self.columns[c_idx]
        scale = resolve_column_scale(self, col, c_idx)
        mult = scale.exaggeration_mult
        plot_type = (
            "area_exaggerated"
            if (mult is not None and mult > 1.0)
            else normalize_reader_type(
                col.get("reader_type") or self._resolve_col_plot_type(col) or "area"
            )
        )
        is_discrete_bar = plot_type in ("bar", "symbol")

        if not ctrls and not is_discrete_bar:
            raise JsonRpcError(
                INVALID_PARAMS,
                "控制点列表为空：至少要保留两个端点，否则这一列没有可插值的曲线。",
            )

        # 端点锚点与插值域：与单点接口同口径（本方法不再经 `update_control_point`，
        # 否则它会把整列重写成插值）。
        if not has_ylim:
            raise JsonRpcError(
                STATE_ERROR,
                "缺少可读数据范围（data_ylim 为空）：请先在步骤 2 确认有效区，再编辑控制点。",
            )
        usable_xs = [
            p.get("x")
            for p in (self.column_points.get(c_idx) or [])
            if p.get("x") is not None
        ]
        if not usable_xs:
            if col.get("_manual_cleared") and ctrls:
                self._record_history("Sync control points")
                self.control_points[c_idx] = ctrls
                self._manual_store()[c_idx] = manual
                self._rebuild_column_points_from_anchors(c_idx, ctrls)
                return {
                    "col_index": c_idx,
                    "action": "manual_rebuilt",
                    "unchanged": False,
                    "patched_rows": sorted(ctrls),
                    "control_points_count": len(ctrls),
                    "control_points": _serialized_control_points(),
                    "points": self.column_points.get(c_idx) or [],
                }
            raise JsonRpcError(
                STATE_ERROR,
                "该列缺少可读点（点的 x 全为空）：请先重新数字化该列，再编辑控制点。",
            )
        assert y0 is not None and y1 is not None and last_row is not None
        # 允许用户直接删除误贴在首/末行 (y0 / y1-1) 上的边角锚点：不再用 usable_xs[0]/[-1]
        # 偷偷补回，只要剩余 >=2 个锚点，后续 _merge_row_windows + np.interp 会自动把首/末
        # 有效锚点水平延伸到窗口边界。
        # 历史脏值：值为 None 的锚点喂给插值会抛 float() 型错误 → 直接剔除。
        for dirty_row in [r for r, v in list(ctrls.items()) if v is None]:
            ctrls.pop(dirty_row, None)
        if not is_discrete_bar and len(ctrls) < 2:
            raise JsonRpcError(
                STATE_ERROR,
                "该列的控制点不足（剔除无效值后少于 2 个）：请重新数字化该列，或重新添加控制点。",
            )

        original = {
            int(p["row"]): p
            for p in (self.column_points.get(c_idx) or [])
            if p.get("row") is not None
        }
        source_changed_rows = {
            row
            for row, src_val in explicit_sources.items()
            if (original.get(row) or {}).get("source") != src_val
        }
        old_ctrls = {
            int(r): float(v)
            for r, v in (self.control_points.get(c_idx) or {}).items()
            if v is not None
        }
        x_changed_rows = sorted(
            row
            for row in set(old_ctrls) | set(ctrls)
            if row not in old_ctrls
            or row not in ctrls
            or float(ctrls[row]) != old_ctrls[row]
        )
        changed_rows = sorted(set(x_changed_rows) | source_changed_rows)

        # 幂等：同一批锚点连发（前端微调去抖后重发、双击触发两次 commit）不重写任何行，
        # 也不推一条空的撤销项 —— 用户没改动，撤销栈就不该多一格。
        if not changed_rows:
            self.control_points[c_idx] = ctrls
            self._manual_store()[c_idx] = manual
            return {
                "col_index": c_idx,
                "action": "unchanged",
                "unchanged": True,
                "patched_rows": [],
                "control_points_count": len(ctrls),
                "control_points": _serialized_control_points(),
                "points": self.column_points.get(c_idx) or [],
            }

        self._record_history("Sync control points")
        # #254：首次局部编辑前保存该列的原始锚点与原始数字化 x，以便锚点改回原值时
        # 能逐行复原原始墨迹曲线，而不是对着原锚点重新线性插值。
        base_ctrls_store = getattr(self, "_anchor_patch_baseline_ctrls", None)
        if not isinstance(base_ctrls_store, dict):
            base_ctrls_store = {}
            self._anchor_patch_baseline_ctrls = base_ctrls_store
        base_x_store = getattr(self, "_anchor_patch_baseline_x", None)
        if not isinstance(base_x_store, dict):
            base_x_store = {}
            self._anchor_patch_baseline_x = base_x_store
        if c_idx not in base_x_store:
            base_ctrls_store[c_idx] = dict(old_ctrls)
            base_x_store[c_idx] = {
                int(p["row"]): float(p["x"])
                for p in (self.column_points.get(c_idx) or [])
                if p.get("row") is not None and p.get("x") is not None
            }
        base_ctrls = base_ctrls_store[c_idx]
        base_x_col = base_x_store[c_idx]
        base_rows = sorted(base_ctrls)
        base_row_pos = {r: idx for idx, r in enumerate(base_rows)}

        deleted_col = self._deleted_store().setdefault(c_idx, set())
        for r_del in set(old_ctrls) - set(ctrls):
            deleted_col.add(int(r_del))
        for r_keep, rec_keep in manual.items():
            # 用户在某行显式增/改了手工点 → 撤销该行附近 ±2px 的删除屏蔽
            for d_r in list(deleted_col):
                if abs(int(r_keep) - int(d_r)) <= 2:
                    deleted_col.discard(d_r)

        self.control_points[c_idx] = ctrls
        self._manual_store()[c_idx] = manual

        # 只重写改动锚点的邻域；窗口外逐值保留原墨迹曲线。
        sorted_anchor_rows = sorted(ctrls)
        anchor_rows = np.array(sorted_anchor_rows, dtype=float)
        anchor_xs = np.array([float(ctrls[int(r)]) for r in sorted_anchor_rows], dtype=float)
        patched_x = {
            int(row): float(point["x"])
            for row, point in original.items()
            if point.get("x") is not None
        }
        # 窗口再收缩到「原本就有点的行」：局部重写只覆盖实测过的行，
        # 不给这一列从没数字化过的行编数（取数窗口比实测行宽时才会遇到）。
        patch_low = max(y0, min(original)) if original else y0
        # 上界收到 `y1 - 1`：`y1` 那一行属图框、不在行集里，窗口覆盖它只会
        # 给一个没有实测点的行编数（见 `_read_column_profile`）。
        patch_high = min(last_row, max(original)) if original else last_row
        if is_discrete_bar:
            patched_rows = []
            if x_changed_rows:
                _patch_discrete_bar_rows(
                    patched_x,
                    old_ctrls,
                    ctrls,
                    x_changed_rows,
                    float(scale.abs_px0),
                    patch_low,
                    patch_high,
                )
        else:
            # 只对坐标 (x/增删) 发生变化的锚点邻域重插值；仅切换 source 时保留原墨迹 x。
            patched_rows = _merge_row_windows(x_changed_rows, patch_low, patch_high)

            def _segment_matches_baseline(row_int: int) -> bool:
                if row_int not in base_x_col or not sorted_anchor_rows:
                    return False
                pos = bisect_right(sorted_anchor_rows, row_int)
                if pos > 0 and sorted_anchor_rows[pos - 1] == row_int:
                    return base_ctrls.get(row_int) == ctrls[row_int]
                if pos == 0 or pos >= len(sorted_anchor_rows):
                    return False
                r_lo = sorted_anchor_rows[pos - 1]
                r_hi = sorted_anchor_rows[pos]
                if base_ctrls.get(r_lo) != ctrls[r_lo] or base_ctrls.get(r_hi) != ctrls[r_hi]:
                    return False
                idx_lo = base_row_pos.get(r_lo)
                idx_hi = base_row_pos.get(r_hi)
                return idx_lo is not None and idx_hi is not None and idx_hi == idx_lo + 1

            for start, end in patched_rows:
                rows = np.arange(start, end + 1)
                xs = np.interp(rows, anchor_rows, anchor_xs)
                for row_val, x_val in zip(rows, xs):
                    row_int = int(row_val)
                    if _segment_matches_baseline(row_int):
                        patched_x[row_int] = base_x_col[row_int]
                    else:
                        patched_x[row_int] = float(x_val)

        # 若用户显式切换了某些锚点的 source（main_1x ↔ exagg_Nx），按相邻锚点中点同步其邻域行 source。
        patched_sources: dict[int, str] = {}
        if source_changed_rows and sorted_anchor_rows:
            for idx_a, a_row in enumerate(sorted_anchor_rows):
                if a_row not in source_changed_rows:
                    continue
                new_src = explicit_sources[a_row]
                lo_bound = (
                    (sorted_anchor_rows[idx_a - 1] + a_row) / 2.0
                    if idx_a > 0
                    else float("-inf")
                )
                hi_bound = (
                    (a_row + sorted_anchor_rows[idx_a + 1]) / 2.0
                    if idx_a + 1 < len(sorted_anchor_rows)
                    else float("inf")
                )
                for row in patched_x:
                    if row == a_row or (lo_bound < row <= hi_bound):
                        patched_sources[int(row)] = new_src

        rebuilt = []
        for row in sorted(patched_x):
            entry = dict(original.get(row) or {})
            entry["row"] = int(row)
            entry["x"] = float(patched_x[row])
            if int(row) in patched_sources:
                entry["source"] = patched_sources[int(row)]
            rebuilt.append(entry)
        self.column_points[c_idx] = rebuilt

        return {
            "col_index": c_idx,
            "action": "patched",
            "unchanged": False,
            "patched_rows": [[start, end] for start, end in patched_rows],
            "control_points_count": len(ctrls),
            "control_points": _serialized_control_points(),
            "points": rebuilt,
        }

    def point_add(
        self,
        col_index: int | str,
        y: float,
        x: float,
        kind: str = "peak",
    ) -> dict[str, Any]:
        """Adds or updates a control point in a column."""
        c_idx = self._resolve_col_index(col_index)
        if 0 <= c_idx < len(self.columns) and self.columns[c_idx].get("is_locked"):
            raise JsonRpcError(
                STATE_ERROR,
                "该列已锁定，请先解锁再添加或移动控制点。",
            )
        self._record_history("Add point")
        y_int = round(y)
        if c_idx not in self.control_points:
            self.control_points[c_idx] = {}
        self.control_points[c_idx][y_int] = float(x)
        # 锚点变了 → 稠密曲线按新锚点重建（画布与导出同源）。
        self._rebuild_column_points_from_anchors(c_idx, self.control_points[c_idx])
        # 走 `point.add` 的每一次加/改都是用户在图上的显式动作 → 手工点
        self._manual_store().setdefault(c_idx, {})[y_int] = {
            "x": float(x),
            "kind": str(kind or "manual"),
        }
        return {
            "success": True,
            "col_index": c_idx,
            "y": y_int,
            "x": float(x),
            "kind": kind,
        }

    def point_move(
        self,
        col_index: int | str,
        y: float,
        new_x: float,
    ) -> dict[str, Any]:
        """Moves a control point."""
        return self.point_add(col_index=col_index, y=y, x=new_x)

    def point_remove(
        self,
        col_index: int | str,
        y: float,
    ) -> dict[str, Any]:
        """Removes a control point."""
        c_idx = self._resolve_col_index(col_index)
        if 0 <= c_idx < len(self.columns) and self.columns[c_idx].get("is_locked"):
            raise JsonRpcError(
                STATE_ERROR,
                "该列已锁定，请先解锁再删除控制点。",
            )
        self._record_history("Remove point")
        y_int = round(y)
        if c_idx in self.control_points and y_int in self.control_points[c_idx]:
            del self.control_points[c_idx][y_int]
            self._manual_store().get(c_idx, {}).pop(y_int, None)
            return {"success": True, "removed_y": y_int}
        return {"success": False, "message": "Point not found"}

    @staticmethod
    def _extract_bar_runs(
        pts: list[dict[str, float]],
        c_start: float,
        noise_margin: float = 1.5,
        *,
        zero_x: float | None = None,
    ) -> tuple[list[tuple[int, int]], np.ndarray, np.ndarray, float]:
        """Extract valid foreground runs (filtering 1-row <=1.2px axis ripples)."""
        if not pts:
            return [], np.empty(0, dtype=int), np.empty(0, dtype=float), float(c_start)
        p_rows = np.array([p["row"] for p in pts], dtype=int)
        p_x = np.array([p["x"] for p in pts], dtype=float)

        if zero_x is not None:
            baseline_x = max(float(c_start), float(zero_x))
        elif len(p_x) >= 10:
            p10 = float(np.percentile(p_x, 10))
            baseline_x = p10 if p10 <= float(c_start) + 3.0 else float(c_start)
        else:
            baseline_x = float(c_start)

        threshold = baseline_x + min(float(noise_margin), 0.9)
        is_bar = p_x > threshold

        raw_runs: list[tuple[int, int]] = []
        in_bar = False
        start_idx = 0
        for i in range(len(is_bar)):
            gap_split = in_bar and (p_rows[i] - p_rows[i - 1] > 1)
            if gap_split:
                raw_runs.append((start_idx, i))
                in_bar = False
            if is_bar[i] and not in_bar:
                in_bar = True
                start_idx = i
            elif not is_bar[i] and in_bar:
                raw_runs.append((start_idx, i))
                in_bar = False
        if in_bar:
            raw_runs.append((start_idx, len(is_bar)))

        valid_runs: list[tuple[int, int]] = []
        for s_idx, e_idx in raw_runs:
            if (e_idx - s_idx) == 1 and (float(np.max(p_x[s_idx:e_idx])) - baseline_x) <= 1.2:
                continue
            valid_runs.append((s_idx, e_idx))
        return valid_runs, p_rows, p_x, baseline_x

    @classmethod
    def _estimate_typical_bar_height(
        cls,
        col_specs: list[tuple[list[dict[str, float]], float, float | None]],
    ) -> float | None:
        """Estimate typical single bar/symbol height across all bar/symbol columns."""
        h_ge2: list[int] = []
        h_ge3: list[int] = []
        for pts, c_start, z_x in col_specs:
            runs, p_rows, _, _ = cls._extract_bar_runs(pts, c_start, zero_x=z_x)
            for s_idx, e_idx in runs:
                h = int(p_rows[e_idx - 1] - p_rows[s_idx] + 1)
                if h >= 2:
                    h_ge2.append(h)
                if h >= 3:
                    h_ge3.append(h)
        heights = h_ge3 if len(h_ge3) >= 2 else h_ge2
        if len(heights) >= 3:
            return float(np.clip(np.percentile(heights, 50), 2.0, 40.0))
        if len(heights) == 2:
            return float(np.clip(min(heights), 2.0, 40.0))
        return None

    @classmethod
    def _extract_bar_centers_map(
        cls,
        pts: list[dict[str, float]],
        c_start: float,
        noise_margin: float = 1.5,
        *,
        zero_x: float | None = None,
        typical_height: float | None = None,
    ) -> dict[int, float]:
        """对水平柱状图 (bar/symbol) 提取柱体垂直中心行与柱端读数 (#133-2)。

        以真实 0 点（或左缘基线）过滤低分辨率轴线 1px 毛刺；遇到密集粘连或部分重叠柱/符号时，
        优先用局部波峰拆分，若为等宽平顶粘连则按全图/本列典型单柱高度等分拆出中心行。
        """
        if not pts:
            return {}
        raw_runs, p_rows, p_x, baseline_x = cls._extract_bar_runs(
            pts, c_start, noise_margin, zero_x=zero_x
        )
        dyn_range = float(np.ptp(p_x)) if len(p_x) > 0 else 0.0
        if dyn_range < 0.75 or not raw_runs:
            return {}

        def _commit_slice(bar_rows: np.ndarray, bar_xs: np.ndarray) -> None:
            if not len(bar_rows):
                return
            max_x = float(np.max(bar_xs))
            best_rows = bar_rows[bar_xs >= max_x - 0.5]
            if len(best_rows) >= 2 and (best_rows[-1] - best_rows[0] + 1) == len(
                best_rows
            ):
                center_y = int(best_rows[len(best_rows) // 2])
            else:
                weights = np.maximum(0.0, bar_xs - baseline_x)
                w_sum = float(np.sum(weights))
                center_y = (
                    int(round(float(np.sum(bar_rows * weights) / w_sum)))
                    if w_sum > 0.0
                    else int(best_rows[len(best_rows) // 2])
                )
            centers_map[center_y] = max_x

        # 若单个 run 内存在单调阶跃（紧邻不同宽柱子粘连），先拆出单柱分段再估计 typical_h，
        # 避免整张图全是 2-3 柱粘连组时 typical_h 被误估成组高。
        step_thresh = max(8.0, 0.06 * dyn_range)

        def _find_step_cuts(xs: np.ndarray) -> list[int]:
            cuts: list[int] = [0]
            if len(xs) >= 8:
                i = 4
                while i <= len(xs) - 4:
                    if abs(float(xs[i]) - float(xs[i - 1])) >= step_thresh * 0.7:
                        left_win = xs[max(cuts[-1], i - 4) : i]
                        right_win = xs[i : min(len(xs), i + 4)]
                        if np.ptp(left_win) <= 3.5 and np.ptp(right_win) <= 3.5:
                            left_med = float(np.median(left_win))
                            right_med = float(np.median(right_win))
                            if abs(right_med - left_med) >= step_thresh:
                                cuts.append(i)
                                i += 4
                                continue
                    i += 1
            cuts.append(len(xs))
            return cuts

        step_heights: list[int] = []
        for s_idx, e_idx in raw_runs:
            bar_xs = p_x[s_idx:e_idx]
            bar_rows = p_rows[s_idx:e_idx]
            cuts = _find_step_cuts(bar_xs)
            for k in range(len(cuts) - 1):
                seg_r = bar_rows[cuts[k] : cuts[k + 1]]
                if len(seg_r) >= 2:
                    step_heights.append(int(seg_r[-1] - seg_r[0] + 1))

        h_ge3 = [h for h in step_heights if h >= 3]
        h_ge2 = [h for h in step_heights if h >= 2]
        valid_heights = h_ge3 if len(h_ge3) >= 2 else h_ge2
        has_measured_h = typical_height is not None or len(valid_heights) >= 2
        if typical_height is not None:
            typical_h = float(np.clip(typical_height, 2.0, 40.0))
        elif len(valid_heights) >= 3:
            typical_h = float(np.clip(np.percentile(valid_heights, 50), 2.0, 40.0))
        elif len(valid_heights) == 2:
            typical_h = float(np.clip(min(valid_heights), 2.0, 40.0))
        else:
            typical_h = 5.0
        merged_height_thresh = (1.8 * typical_h) if has_measured_h else max(9.0, 1.8 * typical_h)

        centers_map: dict[int, float] = {}
        try:
            from scipy.signal import find_peaks as _find_peaks
        except ImportError:
            _find_peaks = None

        for s_idx, e_idx in raw_runs:
            bar_rows = p_rows[s_idx:e_idx]
            bar_xs = p_x[s_idx:e_idx]
            h_run = int(bar_rows[-1] - bar_rows[0] + 1)
            step_cuts = _find_step_cuts(bar_xs)
            has_steps = len(step_cuts) >= 3
            if (h_run <= merged_height_thresh and not has_steps) or (e_idx - s_idx) < 5:
                _commit_slice(bar_rows, bar_xs)
                continue

            peaks = np.empty(0, dtype=int)
            props: dict[str, Any] = {}
            if _find_peaks is not None:
                # 两端加哨兵，确保紧贴粘连块上下边缘的首尾子柱也能被 find_peaks 检出
                padded_xs = np.concatenate([[baseline_x], bar_xs, [baseline_x]])
                min_dist = max(2, int(round(typical_h * 0.6)))
                prom = max(1.0, dyn_range * 0.03)
                peaks, props = _find_peaks(
                    padded_xs,
                    prominence=prom,
                    distance=min_dist,
                    plateau_size=True,
                )

            if has_steps and len(peaks) < len(step_cuts) - 1:
                for k in range(len(step_cuts) - 1):
                    seg_s, seg_e = step_cuts[k], step_cuts[k + 1]
                    seg_rows = bar_rows[seg_s:seg_e]
                    seg_xs = bar_xs[seg_s:seg_e]
                    seg_h = int(seg_rows[-1] - seg_rows[0] + 1) if len(seg_rows) else 0
                    if has_measured_h and seg_h >= 1.8 * typical_h:
                        n_sub = max(2, int(round(seg_h / typical_h)))
                        for sub_k in range(n_sub):
                            ss = (sub_k * len(seg_rows)) // n_sub
                            se = ((sub_k + 1) * len(seg_rows)) // n_sub
                            if se > ss:
                                _commit_slice(seg_rows[ss:se], seg_xs[ss:se])
                    else:
                        _commit_slice(seg_rows, seg_xs)
            elif len(peaks) >= 2:
                left_edges = props.get("left_edges")
                right_edges = props.get("right_edges")
                for k, pk in enumerate(peaks):
                    if left_edges is not None and right_edges is not None:
                        c_idx_pad = int((int(left_edges[k]) + int(right_edges[k])) // 2)
                    else:
                        c_idx_pad = int(pk)
                    local_idx = int(np.clip(c_idx_pad - 1, 0, len(bar_rows) - 1))
                    centers_map[int(bar_rows[local_idx])] = float(bar_xs[local_idx])
            elif has_measured_h and h_run >= 1.8 * typical_h:
                n_split = max(2, int(round(h_run / typical_h)))
                n_pts = len(bar_rows)
                for k in range(n_split):
                    seg_s = (k * n_pts) // n_split
                    seg_e = ((k + 1) * n_pts) // n_split
                    if seg_e > seg_s:
                        _commit_slice(bar_rows[seg_s:seg_e], bar_xs[seg_s:seg_e])
            else:
                _commit_slice(bar_rows, bar_xs)

        return centers_map

    def _resolve_col_plot_type(self, col: dict[str, Any]) -> str:
        """解析列的绘图形态，优先使用列显式覆盖，未显式覆盖时从所属组继承 (ARCHITECTURE §6.4)。"""
        pt = col.get("plot_type") or col.get("reader_type")
        if pt:
            return pt
        gid = col.get("x_group_id")
        if gid and hasattr(self, "rois") and self.rois:
            for r in self.rois:
                for g in r.get("x_groups", []):
                    if g.get("id") == gid:
                        gpt = g.get("plot_type")
                        if gpt:
                            return gpt
        return "area"

    def algorithm_extract_turning_points(
        self,
        col_index: int | None = None,
        prominence_ratio: float = 0.05,
    ) -> dict[str, Any]:
        """Extracts peak and valley control points per column, preserving manual points (Section 六 item 7)."""
        target_cols = (
            [col_index]
            if col_index is not None
            else [c["col_index"] for c in self.columns]
        )
        if not target_cols:
            return {"success": False, "message": "No columns available"}

        for c_idx in target_cols:
            if c_idx not in self.column_points:
                self.digitize(c_idx)

        updated = []
        for c_idx in target_cols:
            pts = self.column_points.get(c_idx, [])
            if not pts:
                continue

            col = self.columns[c_idx] if c_idx < len(self.columns) else {}
            col_plot_type = self._resolve_col_plot_type(col)

            p_rows = np.array([p["row"] for p in pts], dtype=int)
            p_x = np.array([p["x"] for p in pts], dtype=float)
            dyn_range = float(np.ptp(p_x)) if len(p_x) > 0 else 1.0
            c_start = float(col.get("start", col.get("startX", np.min(p_x))))
            noise_cutoff = c_start + max(1.5, dyn_range * 0.04)

            is_bar_like = col_plot_type in ("bar", "symbol")

            detected_rows_map: dict[int, float] | None = None
            if is_bar_like:
                col_zero = self._zero_point_x(c_idx)
                detected_rows_map = self._extract_bar_centers_map(
                    pts, c_start, zero_x=col_zero
                )
                detected_rows = set(detected_rows_map.keys())
            else:
                prominence = max(1.0, dyn_range * prominence_ratio)

                peaks_idx = []
                valleys_idx = []
                if find_peaks is not None and len(p_x) > 5:
                    peaks_idx, _ = find_peaks(p_x, prominence=prominence)
                    valleys_idx, _ = find_peaks(-p_x, prominence=prominence)

                # 收集已移除的水平横线带，屏蔽横线边缘毛刺被误检为波峰/波谷
                removed_hl_bands = []
                for cand in getattr(self, "line_candidates", []):
                    if cand.get("axis") == "h" and cand.get("status") == "removed":
                        geom = cand.get("geometry")
                        w = int(
                            round(float(cand.get("width", cand.get("thickness", 3))))
                        )
                        if isinstance(geom, dict):
                            y_min = min(geom.get("y0", 0), geom.get("y1", 0))
                            y_max = max(geom.get("y0", 0), geom.get("y1", 0))
                            removed_hl_bands.append(
                                (int(y_min) - w // 2 - 1, int(y_max) + w // 2 + 1)
                            )
                        else:
                            cy = int(round(float(cand.get("y", 0))))
                            removed_hl_bands.append((cy - w // 2 - 1, cy + w // 2 + 1))

                def _in_removed_hl(row_val: int) -> bool:
                    return any(b0 <= row_val <= b1 for b0, b1 in removed_hl_bands)

                valid_peaks = [p for p in peaks_idx if not _in_removed_hl(p_rows[p])]
                valid_valleys = [
                    v
                    for v in valleys_idx
                    if p_x[v] > noise_cutoff and not _in_removed_hl(p_rows[v])
                ]
                detected_rows = set(p_rows[valid_peaks]).union(
                    set(p_rows[valid_valleys])
                )

            # 合并控制点：峰谷算法点合并进已有控制点，严格保留原有控制点与用户手工点 (manual)
            existing_ctrls = self.control_points.get(c_idx, {})
            merged_ctrls: dict[int, float] = dict(existing_ctrls)
            if detected_rows_map is not None:
                for r, x_val in detected_rows_map.items():
                    merged_ctrls[int(r)] = float(x_val)
            else:
                for r in detected_rows:
                    idx_arr = np.where(p_rows == r)[0]
                    if len(idx_arr) > 0:
                        merged_ctrls[int(r)] = float(p_x[idx_arr[0]])

            manual = self._manual_store().get(c_idx, {})
            for r, rec in manual.items():
                r_int = int(r)
                if "x" in rec:
                    merged_ctrls[r_int] = float(rec["x"])
                elif r_int in merged_ctrls:
                    pass
                else:
                    idx_arr = np.where(p_rows == r_int)[0]
                    if len(idx_arr) > 0:
                        merged_ctrls[r_int] = float(p_x[idx_arr[0]])

            self.control_points[c_idx] = merged_ctrls
            updated.append(c_idx)

        self._record_history("Extract turning points")
        return {"success": True, "columns_updated": updated}

    def clear_column_points(self, col_index: int | str) -> dict[str, Any]:
        """Clears all digitized and manual points for a single column to enter pure manual mode."""
        c_idx = self._resolve_col_index(col_index)
        if c_idx < 0 or c_idx >= len(self.columns):
            raise JsonRpcError(
                INVALID_PARAMS,
                f"col_index {col_index} out of range",
            )
        col = self.columns[c_idx]
        if col.get("is_locked"):
            raise JsonRpcError(
                STATE_ERROR,
                "该列已锁定，请先解锁再清空控制点。",
            )
        self._record_history("Clear column points")
        col["_manual_cleared"] = True
        self.column_points[c_idx] = []
        self.control_points[c_idx] = {}
        self._manual_store().pop(c_idx, None)
        self._deleted_store().pop(c_idx, None)
        for attr in ("_anchor_patch_baseline_ctrls", "_anchor_patch_baseline_x"):
            store = getattr(self, attr, None)
            if isinstance(store, dict):
                store.pop(c_idx, None)
        return {"success": True, "col_index": c_idx}

    def redigitize_all_columns(self, reset_manual: bool = False) -> dict[str, Any]:
        """Redigitize all unlocked columns and regenerate turning control points based on the latest mask.

        Locked columns are preserved intact. If reset_manual is True, wipes manual
        control points of unlocked columns before regeneration.
        """
        if not getattr(self, "columns", None):
            return {
                "success": False,
                "message": "No columns available",
                "columns_count": 0,
                "skipped_locked_count": 0,
            }

        locked_indices = {
            c_idx
            for c_idx, col in enumerate(self.columns)
            if col.get("is_locked")
        }

        if reset_manual:
            manual_store = self._manual_store()
            deleted_store = self._deleted_store()
            for c_idx in range(len(self.columns)):
                if c_idx not in locked_indices:
                    manual_store.pop(c_idx, None)
                    deleted_store.pop(c_idx, None)

        # Reset cached points only for unlocked columns
        for c_idx in range(len(self.columns)):
            if c_idx not in locked_indices:
                self.column_points.pop(c_idx, None)
                self.control_points.pop(c_idx, None)

        updated_count = 0
        for c_idx in range(len(self.columns)):
            if c_idx in locked_indices:
                continue
            self.digitize(c_idx)
            updated_count += 1

        self._record_history("Redigitize all columns")
        return {
            "success": True,
            "columns_count": updated_count,
            "skipped_locked_count": len(locked_indices),
        }


DigitizeMixin = DigitizeSessionMixin
