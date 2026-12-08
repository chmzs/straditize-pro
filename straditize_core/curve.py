"""Curve control point extraction (Ramer-Douglas-Peucker) and spline reconstruction.

Enables interactive or automated curve editing, point reduction, and smoothing.
Pure Python/NumPy/SciPy implementation without GUI or Matplotlib.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import numpy as np
import pandas as pd
from scipy.interpolate import CubicSpline, PchipInterpolator, interp1d
from scipy.signal import find_peaks


def detect_stratigraphic_turning_points(
    series_or_values: pd.Series | np.ndarray,
    prominence: float = 1.5,
    min_distance: int = 3,
    epsilon: float = 1.0,
    max_points: int | None = 32,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract turning points combining Topological Prominence and RDP.

    Guarantees that all significant physical peaks (local maxima) and valleys
    (local minima / baseline landings) are strictly preserved without omission,
    while RDP adds necessary intermediate anchors on long slopes.

    Parameters
    ----------
    series_or_values : pd.Series or np.ndarray
        1D curve profile values along stratigraphic depth/time.
    prominence : float
        Topological prominence threshold for peak/trough detection.
        Peaks with vertical prominence >= prominence are mandatory anchors.
    min_distance : int
        Minimum row distance between adjacent mandatory peaks.
    epsilon : float
        RDP tolerance for intermediate slope transitions.
    max_points : int or None
        Optional upper limit for total control points.

    Returns
    -------
    rows : np.ndarray
        Sorted row coordinates of all detected turning points.
    values : np.ndarray
        Curve profile values at those coordinates.
    is_mandatory : np.ndarray
        Boolean array indicating whether each point is a mandatory physical
        peak/valley/endpoint (True) or an intermediate slope transition (False).
    """
    if isinstance(series_or_values, pd.Series):
        valid = series_or_values.dropna()
        if valid.empty:
            return (
                np.array([], dtype=float),
                np.array([], dtype=float),
                np.array([], dtype=bool),
            )
        all_rows = valid.index.values.astype(float)
        all_vals = valid.values.astype(float)
    else:
        arr = np.asarray(series_or_values, dtype=float)
        valid_idx = np.where(np.isfinite(arr))[0]
        if not len(valid_idx):
            return (
                np.array([], dtype=float),
                np.array([], dtype=float),
                np.array([], dtype=bool),
            )
        all_rows = valid_idx.astype(float)
        all_vals = arr[valid_idx]

    # Split into continuous segments (gaps > 1 row)
    split_locs = np.where(np.diff(all_rows) > 1)[0] + 1
    row_groups = np.split(all_rows, split_locs)
    val_groups = np.split(all_vals, split_locs)

    out_rows: list[float] = []
    out_vals: list[float] = []
    out_mandatory: list[bool] = []

    for seg_rows, seg_vals in zip(row_groups, val_groups):
        n_pts = len(seg_rows)
        if n_pts <= 2:
            out_rows.extend(seg_rows.tolist())
            out_vals.extend(seg_vals.tolist())
            out_mandatory.extend([True] * n_pts)
            continue

        # 1. Topological Prominence Peaks (Local Maxima)
        peaks, _ = find_peaks(seg_vals, prominence=prominence, distance=min_distance)

        # 2. Topological Valleys & Baseline Landings (Local Minima)
        valleys, _ = find_peaks(-seg_vals, prominence=prominence, distance=min_distance)

        # Endpoints are mandatory
        mandatory_indices = set(peaks.tolist() + valleys.tolist() + [0, n_pts - 1])

        # 3. Intermediate RDP on long slopes between mandatory anchors
        sorted_anchors = sorted(mandatory_indices)
        all_keep_indices = set(sorted_anchors)

        for a_start, a_end in pairwise(sorted_anchors):
            span_len = a_end - a_start + 1
            if span_len > 6:
                sub_x = seg_rows[a_start : a_end + 1]
                sub_y = seg_vals[a_start : a_end + 1]
                rdp_sub = rdp_indices(sub_x, sub_y, epsilon=epsilon)
                for rel_idx in rdp_sub:
                    all_keep_indices.add(a_start + rel_idx)

        # Keep indices sorted
        sorted_indices = sorted(all_keep_indices)

        # If points exceed max_points, progressively increase epsilon for non-mandatory points
        if max_points is not None and len(sorted_indices) > max_points:
            non_mandatory = [
                idx for idx in sorted_indices if idx not in mandatory_indices
            ]
            # Prune non-mandatory points with smallest RDP deviations
            excess = len(sorted_indices) - max_points
            if excess > 0 and len(non_mandatory) > 0:
                prune_set = set(non_mandatory[::2][:excess])
                sorted_indices = [i for i in sorted_indices if i not in prune_set]

        for i in sorted_indices:
            out_rows.append(float(seg_rows[i]))
            out_vals.append(float(seg_vals[i]))
            out_mandatory.append(i in mandatory_indices)

    # Global sort and unique by row
    unique_rows, u_idx = np.unique(out_rows, return_index=True)
    res_vals = np.asarray(out_vals, dtype=float)[u_idx]
    res_mand = np.asarray(out_mandatory, dtype=bool)[u_idx]

    return unique_rows, res_vals, res_mand


# ---- 步骤 7 拐点：垂直误差界族 -------------------------------------------------
#
# 判据是**垂直距离**：控制点线性重构后 |重构值 − 逐行轮廓| 的上界。
# 不是点到弦的垂直距离（perpendicular）——两者在"一行垂直台阶"上差一个数量级：
# 实测列底 172→5 的台阶，perpendicular RDP(eps=2) 会把它拉成 5 行斜坡（单点误差
# 110px），而垂直 RDP(eps=2) 的误差上界恒等于 eps。
VERTICAL_TOLERANCE_PX = 2.0
AXIS_PILEUP_MIN_GAP_PX = 7.0
AXIS_PILEUP_MIN_VALUE_GAP_PX = 2.0
# 去堆叠允许把单点 max 误差用到 2.15px，但 P95 仍必须 <= VERTICAL_TOLERANCE_PX。
# 2.15 = 2.0（RDP 的硬上界）+ 0.15（去堆叠的余量），保证 max 也在 2.15 以内。
AXIS_PILEUP_MAX_ERROR_PX = 2.15


def _abs_error(rows: np.ndarray, values: np.ndarray, keep: Sequence[int]) -> np.ndarray:
    """每个观测行上 |线性重构 − 原值|。"""
    idx = np.asarray(list(keep), dtype=int)
    return np.abs(np.interp(rows, rows[idx], values[idx]) - values)


def _error_stats(
    rows: np.ndarray, values: np.ndarray, keep: Sequence[int]
) -> tuple[float, float]:
    err = _abs_error(rows, values, keep)
    return float(np.percentile(err, 95)), float(err.max())


def count_axis_pileups(
    rows: Sequence[float],
    values: Sequence[float],
    keep: Sequence[int],
    min_gap: float = AXIS_PILEUP_MIN_GAP_PX,
    min_value_gap: float = AXIS_PILEUP_MIN_VALUE_GAP_PX,
    exclude_endpoint_pairs: bool = False,
) -> int:
    """数「贴轴密点」：相邻控制点行距 < min_gap 且取值差 < min_value_gap。

    Parameters
    ----------
    exclude_endpoint_pairs : bool
        跳过与首/末控制点相邻的对。列底（或列顶）的台阶必须同时保留
        「台阶脚」与 y1 端点，两者天然相邻数行且同为基线值；去掉台阶脚会让
        该处误差跳到上百像素，与「P95 <= 2px」直接冲突。因此端段按定义豁免。
    """
    rows = np.asarray(rows, dtype=float)
    values = np.asarray(values, dtype=float)
    keep_arr = np.asarray(list(keep), dtype=int)
    if len(keep_arr) < 2:
        return 0
    left = keep_arr[:-1]
    right = keep_arr[1:]
    mask = (rows[right] - rows[left] < min_gap) & (
        np.abs(values[right] - values[left]) <= min_value_gap + 1e-6
    )
    if exclude_endpoint_pairs:
        last = len(rows) - 1
        mask &= (left != 0) & (left != last) & (right != 0) & (right != last)
    return int(np.count_nonzero(mask))


def rdp_vertical(
    x: Sequence[float], y: Sequence[float], epsilon: float = VERTICAL_TOLERANCE_PX
) -> list[int]:
    """Ramer-Douglas-Peucker with VERTICAL distance.

    与 rdp_indices 的区别只在距离定义：这里量的是点到弦的**竖直**偏差，
    因此结果满足 max|线性重构 − y| <= epsilon；rdp_indices 量的是点到弦的
    垂直距离，在陡段上不约束竖直误差。

    Returns
    -------
    list of int
        Sorted indices of the preserved points (first and last always kept).
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(x)
    if n <= 2:
        return list(range(n))

    keep = np.zeros(n, dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, n - 1)]
    while stack:
        start, end = stack.pop()
        if end - start < 2:
            continue
        span = x[end] - x[start]
        if span == 0:
            continue
        chord = y[start] + (y[end] - y[start]) * (x[start + 1 : end] - x[start]) / span
        dev = np.abs(y[start + 1 : end] - chord)
        best = int(np.argmax(dev))
        if dev[best] > epsilon:
            mid = start + 1 + best
            keep[mid] = True
            stack.append((start, mid))
            stack.append((mid, end))
    return np.where(keep)[0].tolist()


def detect_turning_points_vertical(
    series_or_values: pd.Series | np.ndarray,
    epsilon: float = VERTICAL_TOLERANCE_PX,
    prominence: float = 2.0,
    min_distance: int = 3,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Extract turning points under a VERTICAL error bound.

    两步，且第二步只做加密、不做删减：
    1. 每个显著极值（prominence >= prominence 的局部极大/极小）都是**强制锚点**，
       因此凸点/凹点不会被"误差够小"这一步吞掉；
    2. 相邻锚点之间用 rdp_vertical 加密，保证 max|重构 − 原值| <= epsilon。

    Parameters
    ----------
    series_or_values : pd.Series or np.ndarray
        Curve profile along the row axis. A Series contributes its index as row
        coordinates; an array is treated as rows 0..n-1.
    epsilon : float
        Vertical tolerance in the profile's own units (pixels for digitizing).
    prominence : float
        Topological prominence threshold for mandatory peaks/valleys.
    min_distance : int
        Minimum row distance between adjacent mandatory peaks.

    Returns
    -------
    rows : np.ndarray
    values : np.ndarray
    is_mandatory : np.ndarray
        True for peaks/valleys/endpoints, False for error-bound reinforcements.
    """
    if isinstance(series_or_values, pd.Series):
        valid = series_or_values.dropna()
        if valid.empty:
            return np.array([], float), np.array([], float), np.array([], bool)
        all_rows = valid.index.values.astype(float)
        all_vals = valid.values.astype(float)
    else:
        arr = np.asarray(series_or_values, dtype=float)
        valid_idx = np.where(np.isfinite(arr))[0]
        if not len(valid_idx):
            return np.array([], float), np.array([], float), np.array([], bool)
        all_rows = valid_idx.astype(float)
        all_vals = arr[valid_idx]

    split_locs = np.where(np.diff(all_rows) > 1)[0] + 1
    row_groups = np.split(all_rows, split_locs)
    val_groups = np.split(all_vals, split_locs)

    out_rows: list[float] = []
    out_vals: list[float] = []
    out_mandatory: list[bool] = []

    for seg_rows, seg_vals in zip(row_groups, val_groups):
        n_pts = len(seg_rows)
        if n_pts <= 2:
            out_rows.extend(seg_rows.tolist())
            out_vals.extend(seg_vals.tolist())
            out_mandatory.extend([True] * n_pts)
            continue

        peaks, _ = find_peaks(seg_vals, prominence=prominence, distance=min_distance)
        valleys, _ = find_peaks(-seg_vals, prominence=prominence, distance=min_distance)
        # 高显著度尖峰/深谷允许更近距离（min_distance=2），避免密集图谱中相邻 2px 的真实尖峰被 distance=3 吞掉
        sharp_prom = max(prominence * 2.0, 5.0)
        sharp_dist = min(2, max(1, int(min_distance)))
        sharp_peaks, _ = find_peaks(
            seg_vals, prominence=sharp_prom, distance=sharp_dist
        )
        sharp_valleys, _ = find_peaks(
            -seg_vals, prominence=sharp_prom, distance=sharp_dist
        )
        anchors = sorted(
            {0, n_pts - 1}
            | set(peaks.tolist())
            | set(valleys.tolist())
            | set(sharp_peaks.tolist())
            | set(sharp_valleys.tolist())
        )

        keep = set(anchors)
        for start, end in pairwise(anchors):
            if end - start < 2:
                continue
            sub = rdp_vertical(
                seg_rows[start : end + 1], seg_vals[start : end + 1], epsilon
            )
            keep.update(start + i for i in sub)

        for i in sorted(keep):
            out_rows.append(float(seg_rows[i]))
            out_vals.append(float(seg_vals[i]))
            out_mandatory.append(i in anchors)

    unique_rows, u_idx = np.unique(out_rows, return_index=True)
    return (
        unique_rows,
        np.asarray(out_vals, dtype=float)[u_idx],
        np.asarray(out_mandatory, dtype=bool)[u_idx],
    )


def prune_axis_pileups(
    rows: Sequence[float],
    values: Sequence[float],
    mandatory: Sequence[bool] | None = None,
    min_gap: float = AXIS_PILEUP_MIN_GAP_PX,
    min_value_gap: float = AXIS_PILEUP_MIN_VALUE_GAP_PX,
    tolerance: float = VERTICAL_TOLERANCE_PX,
    max_drop_error: float = AXIS_PILEUP_MAX_ERROR_PX,
) -> tuple[np.ndarray, np.ndarray]:
    """Remove control points that pile up against the axis, under an error guard.

    一次删除只在**两个条件同时成立**时被接受：
    1. 贴轴密点数严格下降（否则删掉中间点会把左右两个并成新的一对）；
    2. P95 <= tolerance 且 max <= max_drop_error。

    首末控制点永不删除（曲线必须覆盖整段）；mandatory 为 True 的点也不删除，
    这样强制极值锚点不会被去堆叠顺手吃掉。

    Returns
    -------
    rows, values : np.ndarray
        Pruned control points, sorted by row.
    """
    rows = np.asarray(rows, dtype=float)
    values = np.asarray(values, dtype=float)
    n_total = len(rows)
    if n_total < 3:
        return rows, values
    if mandatory is None:
        mandatory = np.zeros(n_total, dtype=bool)
    mandatory = np.asarray(mandatory, dtype=bool)

    cap = float(max_drop_error)
    tol_lim = float(tolerance) + 1e-9
    cap_lim = cap + 1e-9
    val_lim = float(min_value_gap) + 1e-6

    # 双向链表 + 局部误差缓存（#277）：每次删除/合并只重算受影响区间 [lo, hi] 内的插值误差，
    # 避免每步 O(N) 重扫全表与全列 np.interp，将复杂度从 O(N²) 降至 O(N)。
    prev_idx = list(range(-1, n_total - 1))
    next_idx = list(range(1, n_total)) + [-1]
    alive = [True] * n_total
    cur_err = np.zeros(n_total, dtype=float)
    over_tol_count = 0
    tried: set[tuple[int, int]] = set()
    n_keep = n_total

    def _is_pileup(a: int, b: int) -> bool:
        return (rows[b] - rows[a] < min_gap) and (abs(values[b] - values[a]) <= val_lim)

    def _seg_err(ctrl_nodes: list[int]) -> np.ndarray:
        lo, hi = ctrl_nodes[0], ctrl_nodes[-1]
        c_rows = rows[ctrl_nodes]
        c_vals = values[ctrl_nodes]
        return np.abs(np.interp(rows[lo : hi + 1], c_rows, c_vals) - values[lo : hi + 1])

    def _p95_ok(lo: int, hi: int, seg_err: np.ndarray) -> bool:
        seg_over = int(np.count_nonzero(seg_err > tol_lim))
        if seg_over == 0 and over_tol_count == 0:
            return True
        old_seg_over = int(np.count_nonzero(cur_err[lo : hi + 1] > tol_lim))
        new_over = over_tol_count - old_seg_over + seg_over
        # 当且仅当超过容差的点数严格少于总数的 5%（含线性插值分位余量）时可直接放行，
        # 否则用局部替换切片精确算一次 P95，与全列 np.percentile(..., 95) 完全一致。
        if new_over * 20 < n_total - 1:
            return True
        saved = cur_err[lo : hi + 1].copy()
        cur_err[lo : hi + 1] = seg_err
        p95 = float(np.percentile(cur_err, 95))
        cur_err[lo : hi + 1] = saved
        return p95 <= tol_lim

    def _commit_seg(lo: int, hi: int, seg_err: np.ndarray) -> None:
        nonlocal over_tol_count
        old_over = int(np.count_nonzero(cur_err[lo : hi + 1] > tol_lim))
        new_over = int(np.count_nonzero(seg_err > tol_lim))
        cur_err[lo : hi + 1] = seg_err
        over_tol_count += new_over - old_over

    cursor = 0
    for _ in range(4 * n_total + 16):
        while cursor != -1:
            nxt = next_idx[cursor]
            if nxt == -1:
                cursor = -1
                break
            if _is_pileup(cursor, nxt) and (cursor, nxt) not in tried:
                break
            cursor = nxt
        if cursor == -1:
            break

        left, right = cursor, next_idx[cursor]

        accepted = False
        for candidate in (right, left):
            if candidate in (0, n_total - 1) or n_keep <= 2:
                continue
            lo = prev_idx[candidate]
            hi = next_idx[candidate]
            if lo == -1 or hi == -1:
                continue
            delta_pileup = (
                int(_is_pileup(lo, hi))
                - int(_is_pileup(lo, candidate))
                - int(_is_pileup(candidate, hi))
            )
            if delta_pileup > 0:
                continue
            seg_err = _seg_err([lo, hi])
            if float(seg_err.max()) > cap_lim:
                continue
            seg_mand = mandatory[lo : hi + 1]
            if np.any(seg_mand) and float(seg_err[seg_mand].max()) > tol_lim:
                continue
            if not _p95_ok(lo, hi, seg_err):
                continue

            _commit_seg(lo, hi, seg_err)
            next_idx[lo] = hi
            prev_idx[hi] = lo
            alive[candidate] = False
            n_keep -= 1
            cursor = lo
            accepted = True
            break
        if accepted:
            continue

        if left in (0, n_total - 1) or right in (0, n_total - 1):
            tried.add((left, right))
            cursor = right
            continue

        # 两点并一点：在 [left, right] 内挑局部误差最小的那一行
        lo = prev_idx[left]
        hi = next_idx[right]
        if lo == -1 or hi == -1:
            tried.add((left, right))
            cursor = right
            continue
        best_row, best_local, best_seg_err = left, np.inf, None
        for candidate_row in range(left, right + 1):
            seg_err = _seg_err([lo, candidate_row, hi])
            local = float(seg_err.max())
            if local < best_local:
                best_local, best_row, best_seg_err = local, candidate_row, seg_err

        old_local_pileups = (
            int(_is_pileup(lo, left))
            + int(_is_pileup(left, right))
            + int(_is_pileup(right, hi))
        )
        new_local_pileups = (
            int(_is_pileup(lo, best_row)) + int(_is_pileup(best_row, hi))
        )
        if (
            best_seg_err is not None
            and new_local_pileups <= old_local_pileups
            and float(best_seg_err.max()) <= cap_lim
            and (
                not np.any(mandatory[lo : hi + 1])
                or float(best_seg_err[mandatory[lo : hi + 1]].max()) <= tol_lim
            )
            and _p95_ok(lo, hi, best_seg_err)
        ):
            _commit_seg(lo, hi, best_seg_err)
            alive[left] = False
            alive[right] = False
            alive[best_row] = True
            next_idx[lo] = best_row
            prev_idx[best_row] = lo
            next_idx[best_row] = hi
            prev_idx[hi] = best_row
            n_keep -= 1
            cursor = lo
            continue

        tried.add((left, right))
        cursor = right

    idx = np.flatnonzero(alive)
    return rows[idx], values[idx]


def prune_slope_noise(
    raw_rows: Sequence[float],
    raw_vals: Sequence[float],
    ctrl_rows: Sequence[float],
    ctrl_vals: Sequence[float],
    mandatory_rows: set[int] | None = None,
    p95_tol: float = VERTICAL_TOLERANCE_PX,
    perp_tol: float = 1.8,
    max_vert_cap: float = 6.0,
) -> tuple[np.ndarray, np.ndarray]:
    """保峰去噪：自底向上移除斜坡上的冗余非极值 RDP 过渡点。

    每删一个非强制过渡点必须同时满足四条硬守卫：
    1. 绝不删首末点或强制极值锚点（mandatory_rows），保证零吞峰；
    2. 删后弦线到原始逐行轮廓的垂直（法向）距离 <= perp_tol（斜坡几何零削角）；
    3. 删后局部竖直偏差 <= max_vert_cap（不拉平陡台阶）；
    4. 全列竖直重构误差 P95 严格 <= p95_tol - 0.05（守住 P95 <= 2px 硬门禁）。
    """
    import heapq

    r_raw = np.asarray(raw_rows, dtype=float)
    v_raw = np.asarray(raw_vals, dtype=float)
    r_ctrl = np.asarray(ctrl_rows, dtype=float)
    v_ctrl = np.asarray(ctrl_vals, dtype=float)
    n = len(r_ctrl)
    if n <= 2 or len(r_raw) == 0:
        return r_ctrl, v_ctrl

    mand_set = mandatory_rows or set()
    raw_idx = np.clip(np.searchsorted(r_raw, r_ctrl), 0, len(r_raw) - 1)
    prev_i = list(range(-1, n - 1))
    next_i = list(range(1, n)) + [-1]
    alive = [True] * n
    version = [0] * n
    cur_err = np.abs(np.interp(r_raw, r_ctrl, v_ctrl) - v_raw)

    def _eval_removal(k: int) -> tuple[float, float, np.ndarray | None]:
        lo, hi = prev_i[k], next_i[k]
        if lo == -1 or hi == -1:
            return float("inf"), float("inf"), None
        r0, r1 = int(raw_idx[lo]), int(raw_idx[hi])
        if r1 <= r0:
            return 0.0, 0.0, np.zeros(1, dtype=float)
        seg_r = r_raw[r0 : r1 + 1]
        seg_v = v_raw[r0 : r1 + 1]
        x0, y0 = float(r_ctrl[lo]), float(v_ctrl[lo])
        x1, y1 = float(r_ctrl[hi]), float(v_ctrl[hi])
        chord = np.interp(seg_r, [x0, x1], [y0, y1])
        vert_err = np.abs(chord - seg_v)
        max_v = float(vert_err.max())
        dx, dy = x1 - x0, y1 - y0
        seg_len = float(np.hypot(dx, dy))
        if seg_len < 1e-9:
            max_p = max_v
        else:
            max_p = float(
                np.max(np.abs(dx * (seg_v - y0) - dy * (seg_r - x0))) / seg_len
            )
        return max_p, max_v, vert_err

    heap: list[tuple[float, float, int, int]] = []
    for k in range(1, n - 1):
        if int(round(r_ctrl[k])) in mand_set:
            continue
        max_p, max_v, _ = _eval_removal(k)
        if max_p <= perp_tol + 1e-9 and max_v <= max_vert_cap + 1e-9:
            heapq.heappush(heap, (max_p, max_v, k, version[k]))

    p95_lim = max(0.0, float(p95_tol) - 0.05)
    while heap:
        _, _, k, ver = heapq.heappop(heap)
        if not alive[k] or ver != version[k]:
            continue
        lo, hi = prev_i[k], next_i[k]
        if lo == -1 or hi == -1:
            continue
        # 避免删除后把左右两个贴轴等值点并成新的贴轴密点
        if (
            r_ctrl[hi] - r_ctrl[lo] < AXIS_PILEUP_MIN_GAP_PX
            and abs(v_ctrl[hi] - v_ctrl[lo]) <= AXIS_PILEUP_MIN_VALUE_GAP_PX + 1e-6
        ):
            continue
        max_p, max_v, seg_err = _eval_removal(k)
        if seg_err is None or max_p > perp_tol + 1e-9 or max_v > max_vert_cap + 1e-9:
            continue
        r0, r1 = int(raw_idx[lo]), int(raw_idx[hi])
        saved = cur_err[r0 : r1 + 1].copy()
        cur_err[r0 : r1 + 1] = seg_err
        if float(np.percentile(cur_err, 95)) > p95_lim:
            cur_err[r0 : r1 + 1] = saved
            continue
        alive[k] = False
        next_i[lo] = hi
        prev_i[hi] = lo
        for nb in (lo, hi):
            if nb in (0, n - 1) or not alive[nb]:
                continue
            if int(round(r_ctrl[nb])) in mand_set:
                continue
            version[nb] += 1
            nb_p, nb_v, _ = _eval_removal(nb)
            if nb_p <= perp_tol + 1e-9 and nb_v <= max_vert_cap + 1e-9:
                heapq.heappush(heap, (nb_p, nb_v, nb, version[nb]))

    keep = [i for i in range(n) if alive[i]]
    return r_ctrl[keep], v_ctrl[keep]


def enforce_error_bound(
    rows: Sequence[float],
    values: Sequence[float],
    ctrl_rows: Sequence[float],
    ctrl_values: Sequence[float],
    tolerance: float = VERTICAL_TOLERANCE_PX,
    max_passes: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """把违背误差界的行补回控制点集合（结构性的兜底，不是可调参数）。

    正常路径上 detect_turning_points_vertical 已经保证 max <= epsilon，本函数只在
    后续步骤（去堆叠的两点并一点、端点补齐）把误差顶起来时兜住它：每轮把超差行
    的连续段各补一个 argmax 行，直到不再超差或轮数用尽。
    """
    rows = np.asarray(rows, dtype=float)
    values = np.asarray(values, dtype=float)
    ctrl_rows = np.asarray(ctrl_rows, dtype=float)
    ctrl_values = np.asarray(ctrl_values, dtype=float)
    if len(ctrl_rows) < 2:
        return ctrl_rows, ctrl_values

    for _ in range(max_passes):
        err = np.abs(np.interp(rows, ctrl_rows, ctrl_values) - values)
        bad = np.where(err > tolerance + 1e-9)[0]
        if not len(bad):
            break
        extra = []
        for run in np.split(bad, np.where(np.diff(bad) > 1)[0] + 1):
            if len(run):
                extra.append(int(run[int(np.argmax(err[run]))]))
        if not extra:
            break
        merged = sorted(set(ctrl_rows.tolist()) | set(rows[extra].tolist()))
        ctrl_rows = np.asarray(merged, dtype=float)
        ctrl_values = np.interp(ctrl_rows, rows, values)
    return ctrl_rows, ctrl_values


def rdp_indices(
    x: Sequence[float], y: Sequence[float], epsilon: float = 1.0
) -> list[int]:
    """Calculate point indices to keep using the Ramer-Douglas-Peucker algorithm.

    Parameters
    ----------
    x : sequence of float
        X-coordinates (e.g. curve row index or pixel coordinates).
    y : sequence of float
        Y-coordinates (e.g. curve profile values).
    epsilon : float
        Perpendicular distance tolerance threshold.

    Returns
    -------
    list of int
        Sorted indices of the preserved control points.
    """
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    n = len(x)
    if n <= 2:
        return list(range(n))

    start = np.array([x[0], y[0]], dtype=float)
    end = np.array([x[-1], y[-1]], dtype=float)
    vec = end - start
    norm = np.hypot(vec[0], vec[1])

    if norm == 0:
        dists = np.hypot(x[1:-1] - start[0], y[1:-1] - start[1])
    else:
        pts = np.column_stack([x[1:-1], y[1:-1]])
        rel = pts - start
        dists = np.abs(vec[0] * rel[:, 1] - vec[1] * rel[:, 0]) / norm

    if not len(dists):
        return [0, n - 1]

    imax = int(np.argmax(dists))
    if dists[imax] <= epsilon:
        return [0, n - 1]

    split = imax + 1
    left = rdp_indices(x[: split + 1], y[: split + 1], epsilon)
    right = rdp_indices(x[split:], y[split:], epsilon)
    return left[:-1] + [i + split for i in right]


def extract_control_points(
    series_or_values: pd.Series | np.ndarray,
    epsilon: float = 1.0,
    max_points: int | None = 24,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract key turning/control points from a 1D curve.

    Preserves segment endpoints and significant geometric turning points.

    Parameters
    ----------
    series_or_values : pd.Series or np.ndarray
        Curve profile. If pd.Series, uses its index as row coordinates.
    epsilon : float
        Initial RDP distance tolerance (default: 1.0).
    max_points : int or None
        Maximum number of control points per continuous segment.
        If exceeded, epsilon is iteratively increased.

    Returns
    -------
    rows : np.ndarray
        Row coordinates of extracted control points.
    values : np.ndarray
        Curve values at those control points.
    """
    if isinstance(series_or_values, pd.Series):
        valid = series_or_values.dropna()
        if valid.empty:
            return np.array([], dtype=float), np.array([], dtype=float)
        all_rows = valid.index.values.astype(float)
        all_vals = valid.values.astype(float)
    else:
        arr = np.asarray(series_or_values, dtype=float)
        valid_idx = np.where(np.isfinite(arr))[0]
        if not len(valid_idx):
            return np.array([], dtype=float), np.array([], dtype=float)
        all_rows = valid_idx.astype(float)
        all_vals = arr[valid_idx]

    # Split into continuous segments (gap in rows > 1)
    split_locs = np.where(np.diff(all_rows) > 1)[0] + 1
    row_groups = np.split(all_rows, split_locs)
    val_groups = np.split(all_vals, split_locs)

    out_rows = []
    out_vals = []

    for seg_rows, seg_vals in zip(row_groups, val_groups):
        if len(seg_rows) <= 2:
            out_rows.extend(seg_rows.tolist())
            out_vals.extend(seg_vals.tolist())
            continue

        tol = float(epsilon)
        keep = rdp_indices(seg_rows, seg_vals, tol)
        if max_points is not None and max_points > 2:
            while len(keep) > max_points:
                tol *= 1.5
                keep = rdp_indices(seg_rows, seg_vals, tol)

        # Ensure endpoints are strictly included
        if 0 not in keep:
            keep = [0] + keep
        if (len(seg_rows) - 1) not in keep:
            keep = keep + [len(seg_rows) - 1]
        keep = sorted(set(keep))

        out_rows.extend(seg_rows[keep].tolist())
        out_vals.extend(seg_vals[keep].tolist())

    # Sort and deduplicate
    unique_rows, idx = np.unique(out_rows, return_index=True)
    return unique_rows, np.asarray(out_vals, dtype=float)[idx]


def reconstruct_curve(
    rows: Sequence[float],
    values: Sequence[float],
    target_rows: Sequence[float],
    method: str = "linear",
) -> np.ndarray:
    """Reconstruct a full curve from sparse control points across target rows.

    Parameters
    ----------
    rows : sequence of float
        Row coordinates of control points.
    values : sequence of float
        Values at control points.
    target_rows : sequence of float
        Target row coordinates to interpolate across.
    method : str
        Interpolation method: 'linear' (default), 'pchip' (monotonic cubic),
        'spline' / 'cubic' (cubic spline), or 'nearest'.

    Returns
    -------
    np.ndarray
        Reconstructed 1D curve array evaluated at `target_rows`.
    """
    rows = np.asarray(rows, dtype=float)
    values = np.asarray(values, dtype=float)
    target = np.asarray(target_rows, dtype=float)

    if len(target) == 0:
        return np.array([], dtype=float)
    if len(rows) == 0:
        return np.full_like(target, np.nan, dtype=float)
    if len(rows) == 1:
        return np.full_like(target, values[0], dtype=float)

    order = np.argsort(rows)
    rows = rows[order]
    values = values[order]

    unique_rows, idx = np.unique(rows, return_index=True)
    rows = unique_rows
    values = values[idx]

    if len(rows) == 1:
        return np.full_like(target, values[0], dtype=float)

    method = method.lower()
    if method == "linear":
        return np.interp(target, rows, values)
    elif method in ("pchip", "monotonic"):
        # Monotone cubic interpolation prevents overshoot
        if len(rows) >= 2:
            interp = PchipInterpolator(rows, values, extrapolate=True)
            return interp(target)
        return np.interp(target, rows, values)
    elif method in ("spline", "cubic"):
        if len(rows) >= 4:
            cs = CubicSpline(rows, values, bc_type="natural", extrapolate=True)
            return cs(target)
        elif len(rows) >= 2:
            interp = PchipInterpolator(rows, values, extrapolate=True)
            return interp(target)
        return np.interp(target, rows, values)
    elif method == "nearest":
        f = interp1d(rows, values, kind="nearest", fill_value="extrapolate")
        return f(target)
    else:
        raise ValueError(
            f"Unknown interpolation method: '{method}'. Choose from 'linear', 'pchip', 'spline', 'nearest'."
        )


@dataclass
class ControlPointSet:
    """Manages control points for a single curve column."""

    rows: list[float] = field(default_factory=list)
    values: list[float] = field(default_factory=list)

    @classmethod
    def from_curve(
        cls,
        series_or_values: pd.Series | np.ndarray,
        epsilon: float = 1.0,
        max_points: int = 24,
    ) -> ControlPointSet:
        r, v = extract_control_points(
            series_or_values, epsilon=epsilon, max_points=max_points
        )
        return cls(rows=list(r), values=list(v))

    def add_or_update(self, row: float, value: float) -> None:
        """Add a new control point or update an existing one at row."""
        row = float(row)
        value = float(value)
        for i, r in enumerate(self.rows):
            if abs(r - row) < 1e-4:
                self.values[i] = value
                return
        self.rows.append(row)
        self.values.append(value)
        # Keep sorted
        order = np.argsort(self.rows)
        self.rows = [self.rows[i] for i in order]
        self.values = [self.values[i] for i in order]

    def remove_at(self, row: float, tol: float = 1.0) -> bool:
        """Remove the control point closest to row if within tol."""
        if not self.rows:
            return False
        diffs = [abs(r - row) for r in self.rows]
        imin = int(np.argmin(diffs))
        if diffs[imin] <= tol:
            self.rows.pop(imin)
            self.values.pop(imin)
            return True
        return False

    def reconstruct(
        self, target_rows: Sequence[float], method: str = "linear"
    ) -> np.ndarray:
        """Reconstruct values along target_rows."""
        return reconstruct_curve(self.rows, self.values, target_rows, method=method)


def classify_column_resolution(
    col_width_px: float,
    band_height_px: int = 0,
    stroke_width_px: float = 2.0,
) -> dict[str, Any]:
    """根据列宽、采样高度与线宽划分分辨率等级，并输出自适应追踪参数。

    - ``low``: 窄列或低分辨率扫描图（如列宽 < 70px），启用 2x 横向双三次上采样 +
      斜坡防锯齿平滑 + 紧凑峰距；
    - ``medium``: 中等分辨率（70px <= col_width < 150px），启用亚像素重心 + 轻度斜坡去抖；
    - ``high``: 高分辨率宽列（col_width >= 150px），仅做亚像素重心，保留全部细微特征。
    """
    w = max(1.0, float(col_width_px))
    h = max(0, int(band_height_px))
    sw = max(1.0, float(stroke_width_px))

    if w < 70.0 or (w < 95.0 and 0 < h < 400):
        return {
            "tier": "low",
            "col_width_px": w,
            "stroke_width_px": sw,
            "upsample_factor": 2,
            "viterbi_dx_weight": 0.95,
            "slope_jitter_px": 1.35,
            "turning_min_distance": 4,
        }
    if w < 150.0:
        return {
            "tier": "medium",
            "col_width_px": w,
            "stroke_width_px": sw,
            "upsample_factor": 1,
            "viterbi_dx_weight": 1.15,
            "slope_jitter_px": 0.85,
            "turning_min_distance": 3,
        }
    return {
        "tier": "high",
        "col_width_px": w,
        "stroke_width_px": sw,
        "upsample_factor": 1,
        "viterbi_dx_weight": 1.25,
        "slope_jitter_px": 0.0,
        "turning_min_distance": 3,
    }


def subpixel_line_centroid(
    gray_row: np.ndarray | None,
    r0: int,
    r1: int,
    l_bg: float = 255.0,
) -> float:
    """对前景线段 [r0, r1] 计算灰度暗度加权的亚像素线心位置。

    向线段左右各扩 1px 抗锯齿过渡晕（不越界），以 ``max(0, l_bg - g)^1.5`` 为权重；
    若无灰度信息或有效权重和为零，退回几何中点 ``0.5 * (r0 + r1)``。
    """
    geom_mid = 0.5 * (r0 + r1)
    if gray_row is None or len(gray_row) == 0:
        return geom_mid
    lo = max(0, int(r0) - 1)
    hi = min(len(gray_row) - 1, int(r1) + 1)
    if hi < lo:
        return geom_mid
    xs = np.arange(lo, hi + 1, dtype=float)
    darkness = np.maximum(0.0, float(l_bg) - gray_row[lo : hi + 1].astype(float))
    weights = np.power(darkness, 1.5)
    w_sum = float(np.sum(weights))
    if w_sum <= 1e-6:
        return geom_mid
    return float(np.sum(xs * weights) / w_sum)


def smooth_subpixel_slope_jitter(
    xs: np.ndarray,
    max_jitter_px: float = 1.35,
) -> np.ndarray:
    """保峰去阶梯：消除低分辨率斜坡上的 1px 回折毛刺，严格保护全部局部极值峰尖。"""
    arr = np.asarray(xs, dtype=float).copy()
    n = len(arr)
    if n < 5 or max_jitter_px <= 0.0:
        return arr

    # 标记所有显著局部极值（峰尖/谷底），绝不削峰
    is_extremum = np.zeros(n, dtype=bool)
    is_extremum[0] = True
    is_extremum[-1] = True
    for i in range(1, n - 1):
        dl = arr[i] - arr[i - 1]
        dr = arr[i + 1] - arr[i]
        # 同侧严格单调反转且突刺幅度超过毛刺阈值，或平台极值端
        if (dl > 0 and dr < 0 and min(dl, -dr) > max_jitter_px) or (
            dl < 0 and dr > 0 and min(-dl, dr) > max_jitter_px
        ):
            is_extremum[i] = True
        elif abs(arr[i] - arr[i - 1]) > max_jitter_px and abs(arr[i] - arr[i + 1]) > max_jitter_px:
            is_extremum[i] = True

    out = arr.copy()
    for i in range(1, n - 1):
        if is_extremum[i]:
            continue
        dl = arr[i] - arr[i - 1]
        dr = arr[i + 1] - arr[i]
        # 仅修复斜坡上的反向小锯齿回折（单侧回折幅度 <= max_jitter_px）
        if dl * dr < 0 and min(abs(dl), abs(dr)) <= max_jitter_px:
            out[i] = 0.25 * arr[i - 1] + 0.5 * arr[i] + 0.25 * arr[i + 1]
    return out
