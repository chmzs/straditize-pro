# -*- coding: utf-8 -*-
"""尺度自适应 2D 骨架线读取器（生产接入层）。

设计口径（2026-12-17 冻结）：

* 只服务 ``line`` 的**描边图**分支；实心填充继续走 ``_band_is_filled`` 的
  顶边/右缘逻辑，本模块不骨架化填充块；
* 同一份前景掩膜 / 灰度带（生产 ``_read_column_profile`` 传入的 band、
  gray_band 与 ``band_axis_offsets``），不重新生成列掩膜 ``band``、
  不自行检测横线/轴线；骨架前景提取在同源 ``gray_band`` 上按平顶度走
  Sato（响应 Otsu + 滞后阈值）或 Sauvola 局部自适应阈值，并同步屏蔽
  ``band_axis_offsets`` 与 Step 5 已清零的空行；
* 线宽估计：对传入掩膜做欧氏距离变换，取骨架处距离中位 ×2 = W_stroke；
* 尺度分支用**相对平顶度**（描边横截面近谷宽/半深宽比），不用绝对像素阈值：
  低平顶（模糊细脊）走 Sato 脊增强，高平顶（清晰粗黑线）走局部自适应阈值；
* 旧 Viterbi 行中心结果作为主干；只对不可信行（零位卡死/右界平台/宽横切尖峰）
  用 2D 骨架候选替换，并施加 2.5×W_stroke 的孤立单行连续性限幅；
  连续多行同向骨架轨迹保留；
* 亚像素精修：明显曲率走三点抛物线极值，粗线平顶走左右 50% 边缘中点；
* 不做中值/高斯平滑；极值锚点由上层 ``_turning_control_points`` 的
  mandatory 极值机制继续锁定。
"""
from __future__ import annotations

from typing import Any

import numpy as np
from scipy import ndimage
from skimage.filters import (
    apply_hysteresis_threshold,
    sato,
    threshold_otsu,
    threshold_sauvola,
)
from skimage.morphology import skeletonize

_N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]

#: 相对“平顶度”阈值：薄而模糊的尖脊 < 阈值；清晰粗黑线平台 >= 阈值。
_FLAT_TOP_RATIO_THRESHOLD = 0.55
#: 毛刺剪枝长度上限（×W_stroke）。
_SPUR_LENGTH_FACTOR = 1.2
#: 连续性限幅（×W_stroke）；只压孤立单行跳变。
_CONTINUITY_CAP_FACTOR = 2.5
#: 不可信行判定（相对 W_stroke / 列几何）。
_WIDE_SPAN_FACTOR = 1.8
_WIDE_DIFF_FACTOR = 1.5
_RIGHT_PLATEAU_MARGIN_PX = 3.0
#: 局部窗口 padding（×W_stroke，下限 12 行）。
_WINDOW_PAD_MIN = 12
_WINDOW_PAD_W_FACTOR = 3.0
#: 异常行覆盖超过该比例列高时回退整列骨架。
_FULL_WINDOW_COVERAGE_FRACTION = 0.55


def _odd(v: float) -> int:
    n = max(3, int(round(float(v))))
    return n if n % 2 == 1 else n + 1


def estimate_stroke_width(binary: np.ndarray) -> float:
    """W_stroke = median(EDT at skeleton) * 2.

    只在紧包围盒（四周补 1px 空白边以保留背景距离）上算 EDT + 骨架：
    整列掩膜绝大多数像素是空白（实测 1600×900 列前景包围盒仅 165×840，
    EDT 141ms → 约 12ms），线宽结果与全图 EDT 一致，不改变口径。
    """
    if not binary.any():
        return 3.0
    ys, xs = np.where(binary)
    top = max(0, int(ys.min()) - 1)
    bottom = min(binary.shape[0], int(ys.max()) + 2)
    left = max(0, int(xs.min()) - 1)
    right = min(binary.shape[1], int(xs.max()) + 2)
    crop = np.zeros((bottom - top, right - left), dtype=bool)
    crop[
        int(ys.min()) - top : int(ys.max()) - top + 1,
        int(xs.min()) - left : int(xs.max()) - left + 1,
    ] = binary[
        int(ys.min()) : int(ys.max()) + 1,
        int(xs.min()) : int(xs.max()) + 1,
    ]
    edt = ndimage.distance_transform_edt(crop)
    sk = skeletonize(crop)
    if not sk.any():
        return 3.0
    vals = edt[sk]
    if vals.size == 0:
        return 3.0
    return max(1.0, float(np.median(vals) * 2.0))


def _quick_stroke_width(binary: np.ndarray) -> float:
    """仅用于“无异常列快速放行”的便宜线宽近似：墨迹水平游程宽度 q10。

    正常无异常列只需这个近似值做分类即可直接返回，不付全列 EDT+骨架成本；
    一旦发现可疑行，正式修复流程仍用 ``estimate_stroke_width`` 的 EDT 中位口径。
    """
    if not binary.any():
        return 3.0
    h = int(binary.shape[0])
    step = max(1, h // 96)
    widths: list[int] = []
    for y in range(0, h, step):
        idx = np.where(binary[y])[0]
        if idx.size == 0:
            continue
        for run in np.split(idx, np.where(np.diff(idx) > 1)[0] + 1):
            widths.append(int(run.size))
    if not widths:
        return 3.0
    return max(1.0, float(np.percentile(widths, 10)))


def flat_top_ratio(
    binary: np.ndarray,
    gray: np.ndarray | None,
    *,
    l_bg: float = 255.0,
    axis_offsets: np.ndarray | list[int] | None = None,
) -> float:
    """无量纲平顶度：横截面近谷宽（<=min+15%depth）/ 半深宽（<=min+50%depth）。

    在灰度剖面上测量（不能只看二值墨段——二值段内所有像素都暗，比值恒为 1）：
    对每行仅有单条描边段的行，以该段中心为轴取左右对称窗口，统计原始灰度
    在 ``min+0.15·depth`` / ``min+0.50·depth`` 内的像素数。模糊细线的高斯型
    横截面只有一个尖峰，近谷宽明显窄于半深宽（比值小）；纯黑/粗线中心是平台，
    两者接近（比值大）。所有有效行取中位数。
    """
    if gray is None or gray.size == 0 or binary.size == 0:
        return 0.0
    h = min(binary.shape[0], gray.shape[0])
    w = min(binary.shape[1], gray.shape[1])
    if h <= 0 or w <= 0:
        return 0.0
    axis_mask = np.zeros(w, dtype=bool)
    if axis_offsets is not None:
        arr = np.asarray(list(axis_offsets), dtype=int)
        arr = arr[(arr >= 0) & (arr < w)]
        if arr.size:
            axis_mask[arr] = True
    ratios: list[float] = []
    step = max(1, h // 400)
    for y in range(0, h, step):
        idx = np.where(binary[y, :w])[0]
        if idx.size == 0:
            continue
        runs = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
        if len(runs) != 1:
            continue
        run = runs[0]
        if run.size < 2:
            continue
        center = 0.5 * (float(run[0]) + float(run[-1]))
        half = max(3, int(np.ceil(2.0 * float(run.size))))
        a = max(0, int(center - half))
        b = min(w, int(center + half) + 1)
        if axis_mask[a:b].any():
            vals = np.asarray(gray[y, a:b], dtype=float)[~axis_mask[a:b]]
        else:
            vals = np.asarray(gray[y, a:b], dtype=float)
        if vals.size < 2:
            continue
        minv = float(vals.min())
        depth = max(float(l_bg) - minv, 1.0)
        near_w = int(np.count_nonzero(vals <= minv + 0.15 * depth))
        half_w = int(np.count_nonzero(vals <= minv + 0.50 * depth))
        if half_w >= 2:
            ratios.append(near_w / float(half_w))
    if not ratios:
        return 0.0
    return float(np.median(ratios))


def _extract_foreground_by_flatness(
    gray: np.ndarray, w_stroke: float, use_adaptive: bool
) -> np.ndarray:
    """Step 1 前景提取：低平顶（模糊细线）Sato；高平顶（粗线）Sauvola。"""
    gray_f = gray.astype(np.float32)
    bg = float(np.percentile(gray_f, 95))
    ink_min = float(np.percentile(gray_f, 2))
    denom = max(bg - ink_min, 1.0)
    if not use_adaptive:
        conc = np.clip((bg - gray_f) / denom, 0.0, 1.0)
        sigma = max(0.55, 0.5 * float(w_stroke))
        resp = sato(conc, sigmas=[sigma], black_ridges=False)
        if float(resp.max()) <= 0:
            return conc > float(threshold_otsu(conc))
        nz = resp[resp > 0]
        thr = float(threshold_otsu(nz)) if nz.size > 32 else 0.0
        high = max(thr, 1e-9)
        return apply_hysteresis_threshold(resp, max(high * 0.35, 1e-9), high)
    # 粗线 / 清晰平台：局部自适应阈值，避免 Sato 在纯黑粗线上双边空心
    win = _odd(max(5.0, 6.0 * float(w_stroke)))
    g01 = gray_f / 255.0
    thr_map = threshold_sauvola(g01, window_size=win, k=0.2, r=0.5)
    return g01 < thr_map


def _keep_main_components(skel: np.ndarray, w_stroke: float) -> np.ndarray:
    """保留显著连通域（曲线可多次回轴），全不达标时退最大跨度域。"""
    lab, n = ndimage.label(skel, structure=np.ones((3, 3), dtype=bool))
    if n <= 1:
        return skel
    # 保留真实尖峰小分支：旧 2.5×W 门槛会把被 1 行断口隔开的尖峰尖端当噪点删掉
    # （实测合成窄尖峰 W=4px、尖端段仅 4 行被整段丢弃）。噪声滤除靠 1×W 尺度。
    min_area = max(3.0, 1.0 * float(w_stroke) * float(w_stroke))
    min_span = max(3.0, 1.0 * float(w_stroke))
    keep = np.zeros_like(skel, dtype=bool)
    best_id, best_key = 0, (-1, -1)
    kept_any = False
    for cid in range(1, n + 1):
        comp = lab == cid
        ys, _xs = np.where(comp)
        if ys.size == 0:
            continue
        span = int(ys.max() - ys.min() + 1)
        key = (span, int(ys.size))
        if key > best_key:
            best_key, best_id = key, cid
        if int(ys.size) >= min_area or span >= min_span:
            keep |= comp
            kept_any = True
    return keep if kept_any else (lab == best_id)


def _skeleton_neighbors(p: tuple[int, int], sk: np.ndarray) -> list[tuple[int, int]]:
    h, w = sk.shape
    y, x = p
    out = []
    for dy, dx in _N8:
        yy, xx = y + dy, x + dx
        if 0 <= yy < h and 0 <= xx < w and sk[yy, xx]:
            out.append((yy, xx))
    return out


def _prune_short_spurs(skel: np.ndarray, w_stroke: float) -> np.ndarray:
    """只剪掉长度 < 1.2×W_stroke 的末端短毛刺；长横向分支必须保留。"""
    thr = _SPUR_LENGTH_FACTOR * max(float(w_stroke), 1.0)
    sk = skel.copy()
    kernel = np.array([[1, 1, 1], [1, 0, 1], [1, 1, 1]], dtype=np.uint8)
    while True:
        deg = ndimage.convolve(sk.astype(np.uint8), kernel, mode="constant", cval=0)
        deg = deg * sk
        endpoints = np.argwhere(sk & (deg == 1))
        if len(endpoints) == 0:
            break
        removed_any = False
        for ey, ex in endpoints:
            if not sk[ey, ex]:
                continue
            path = [(int(ey), int(ex))]
            prev = None
            cur = (int(ey), int(ex))
            reached_junction = False
            length = 0.0
            while True:
                nbrs = [p for p in _skeleton_neighbors(cur, sk) if p != prev]
                if not nbrs:
                    break
                if len(nbrs) > 1:
                    reached_junction = True
                    break
                nxt = nbrs[0]
                nbrs_nxt = _skeleton_neighbors(nxt, sk)
                length += float(np.hypot(nxt[0] - cur[0], nxt[1] - cur[1]))
                path.append(nxt)
                if len(nbrs_nxt) >= 3:
                    reached_junction = True
                    break
                prev, cur = cur, nxt
                if length > thr:
                    break
            if reached_junction and length < thr and len(path) >= 2:
                for p in path[:-1]:
                    sk[p[0], p[1]] = False
                removed_any = True
        if not removed_any:
            break
    return sk


def _skeleton_to_x(skel: np.ndarray) -> np.ndarray:
    """Step 3: 2D 骨架 -> 逐行单值 x(y)，带分支保护（禁止均值）。"""
    h, w = skel.shape
    if h == 0 or w == 0:
        return np.full(h, np.nan)
    counts = skel.sum(axis=1).astype(int)
    cols = np.arange(w, dtype=float)[None, :]
    xmin = np.where(skel, cols, float(w)).min(axis=1)
    xmax = np.where(skel, cols, -1.0).max(axis=1)

    next_single = np.full(h, np.nan)
    nxt = np.nan
    for y in range(h - 1, -1, -1):
        if counts[y] == 1:
            nxt = float(xmin[y])
        next_single[y] = nxt
    out = np.full(h, np.nan, dtype=float)
    prev_base = np.nan
    for y in range(h):
        if counts[y] == 0:
            continue
        lo = float(xmin[y])
        hi = float(xmax[y])
        if counts[y] == 1 or lo == hi:
            out[y] = 0.5 * (lo + hi)
            prev_base = out[y]
            continue
        bases = []
        if not np.isnan(prev_base):
            bases.append(prev_base)
        if not np.isnan(next_single[y]):
            bases.append(next_single[y])
        base = float(np.median(bases)) if bases else 0.5 * (lo + hi)
        if abs(hi - base) > abs(base - lo):
            out[y] = hi
        else:
            out[y] = lo
        prev_base = out[y]
    valid = np.where(~np.isnan(out))[0]
    if valid.size == 0:
        return np.full(h, np.nan)
    if valid.size == 1:
        return np.full(h, out[valid[0]])
    return np.interp(np.arange(h), valid.astype(float), out[valid])


def _refine_subpixel(
    gray: np.ndarray,
    xs: np.ndarray,
    w_stroke: float = 4.0,
    refine_rows: np.ndarray | None = None,
) -> np.ndarray:
    """Step 4: 归一化连续前景浓度场 I∈[0,1] 上的双模式亚像素精修。"""
    h, w = gray.shape
    gf = gray.astype(float)
    bg = float(np.percentile(gf, 90))
    ink = float(np.percentile(gf, 2))
    denom = max(bg - ink, 1.0)
    I = np.clip((bg - gf) / denom, 0.0, 1.0)
    xgrid = np.arange(w, dtype=float)
    out = xs.astype(float).copy()
    for y in range(h):
        if refine_rows is not None and not bool(refine_rows[y]):
            continue
        xk = float(xs[y])
        if np.isnan(xk):
            continue
        rowI = I[y]
        im = float(np.interp(xk - 1.0, xgrid, rowI))
        i0 = float(np.interp(xk, xgrid, rowI))
        ip = float(np.interp(xk + 1.0, xgrid, rowI))
        if i0 <= 0:
            continue
        curv = i0 - 0.5 * (im + ip)
        if i0 >= im and i0 >= ip and curv > 0.06 * i0:
            a = 0.5 * (im + ip) - i0
            b = 0.5 * (ip - im)
            if abs(a) > 1e-9:
                out[y] = xk + float(np.clip(-b / (2.0 * a), -0.5, 0.5))
                continue
        level = 0.5 * i0
        # 50% 边缘中点只对“局部平顶粗线”有效；限制在约 0.9×W 的搜索半径内。
        # 否则在尖峰顶端的水平长墨带上，会把整条横带的中心当成笔画中心，
        # 反而把已到达尖峰的 x 拉回横带中点（腰斩切峰）。
        search_r = max(1.5, 0.9 * float(w_stroke))
        xi = xk
        left = None
        while xi > max(xk - search_r, 0.0):
            a0 = float(np.interp(xi, xgrid, rowI))
            b0 = float(np.interp(xi - 0.5, xgrid, rowI))
            if b0 <= level <= a0:
                left = xi - 0.5 * (a0 - level) / max(a0 - b0, 1e-9)
                break
            xi -= 0.5
        xi = xk
        right = None
        while xi < min(xk + search_r, w - 1):
            a0 = float(np.interp(xi, xgrid, rowI))
            b0 = float(np.interp(xi + 0.5, xgrid, rowI))
            if a0 >= level >= b0:
                right = xi + 0.5 * (a0 - level) / max(a0 - b0, 1e-9)
                break
            xi += 0.5
        if left is not None and right is not None and right > left:
            out[y] = 0.5 * (left + right)
    return out


def _skeleton_xs_window(
    band: np.ndarray,
    gray: np.ndarray | None,
    axis_offsets: np.ndarray,
    w_stroke: float,
    use_adaptive: bool,
    *,
    downsample: bool = False,
    refine_rows: np.ndarray | None = None,
) -> np.ndarray:
    """在一个列窗口（同一掩膜、同一线宽）上执行骨架→x→亚像素。"""
    h_full, w_full = band.shape
    if h_full <= 0 or w_full <= 0:
        return np.full(h_full, np.nan)
    # 窗口 x 向只保留有墨迹的紧包围盒（两侧留 2×W padding），不改变结果，
    # 但把粗线 Sauvola/骨架/精修的处理宽度从整列 1600px 降到前景所在 ~200px。
    ys, xs_fg = np.where(band)
    if ys.size == 0:
        return np.full(h_full, np.nan)
    pad = max(2, int(np.ceil(2.0 * float(w_stroke))))
    x_left = max(0, int(xs_fg.min()) - pad)
    x_right = min(w_full, int(xs_fg.max()) + pad + 1)
    band = band[:, x_left:x_right]
    if gray is not None:
        gray = gray[:, x_left:x_right]
    axis_offsets = np.asarray(axis_offsets, dtype=int)
    axis_offsets = axis_offsets[
        (axis_offsets >= x_left) & (axis_offsets < x_right)
    ] - x_left
    h, w = band.shape
    work = band.copy()
    if axis_offsets.size:
        work[:, axis_offsets] = False
    empty_rows = ~work.any(axis=1)
    if gray is not None and empty_rows.any():
        # Step 5 已清零的横线行先在灰度副本中用背景值抹平，防止 Sato/Sauvola
        # 的邻域卷积把灰度残影扩散进紧邻 bad_row 的骨架分支。
        gray = gray.copy()
        gray[empty_rows, :] = float(np.percentile(gray, 95))
    binary = (
        _extract_foreground_by_flatness(gray, w_stroke, use_adaptive)
        if gray is not None
        else work
    )
    if gray is not None:
        binary = binary.copy()
        if axis_offsets.size:
            binary[:, axis_offsets] = False
        if empty_rows.any():
            binary[empty_rows, :] = False
    scale = 2 if downsample else 1
    if scale > 1:
        from PIL import Image

        small = (
            np.asarray(
                Image.fromarray((binary * 255).astype(np.uint8)).resize(
                    (max(1, w // scale), max(1, h // scale)),
                    Image.Resampling.BOX,
                )
            )
            > 127
        )
        if axis_offsets.size:
            small[:, np.unique(axis_offsets // scale)] = False
        sk = skeletonize(small)
        sk = _keep_main_components(sk, w_stroke / scale)
        sk = _prune_short_spurs(sk, w_stroke / scale)
        xs_small = _skeleton_to_x(sk)
        xs = (
            np.interp(np.linspace(0, len(xs_small) - 1, h), np.arange(len(xs_small)), xs_small)
            * scale
        )
    else:
        sk = skeletonize(binary)
        sk = _keep_main_components(sk, w_stroke)
        sk = _prune_short_spurs(sk, w_stroke)
        xs = _skeleton_to_x(sk)
    if gray is not None:
        xs = _refine_subpixel(gray, xs, w_stroke=w_stroke, refine_rows=refine_rows)
    if x_left:
        xs = xs + float(x_left)
    return xs


def _classify_unreliable_rows(
    old_local: np.ndarray,
    band_work: np.ndarray,
    w_stroke: float,
    zero_offset: float,
    full_width: int,
) -> np.ndarray:
    """0=旧线可信；1=零位卡死；2=右界平台；3=宽横切尖峰（向量化）。

    只在“旧线明显卡在错误位置”时才标记：
    * 零位卡死必须同时满足该行确有远离轴线的墨迹（否则真实近零行不应动）；
    * 宽横切尖峰只看单墨迹段且旧 x 落在该段内，忽略整幅列宽级别的参考横线行
      （由 Step 5 清理层负责，本模块不另做检测）。
    """
    h, w = band_work.shape
    reasons = np.zeros(h, dtype=np.int8)
    if h == 0 or w == 0:
        return reasons
    has_ink = band_work.any(axis=1)
    if not has_ink.any():
        return reasons
    first = np.argmax(band_work, axis=1).astype(float)
    last = (w - 1 - np.argmax(band_work[:, ::-1], axis=1)).astype(float)
    starts = band_work.copy()
    starts[:, 1:] &= ~band_work[:, :-1]
    n_runs = starts.sum(axis=1)
    span = last - first + 1.0
    center = 0.5 * (first + last)
    finite = np.isfinite(old_local)
    zero_floor = float(zero_offset) + 0.5
    right_floor = float(full_width) - _RIGHT_PLATEAU_MARGIN_PX
    full_line_guard = 0.85 * float(full_width)
    away_limit = zero_floor + max(1.0, 1.5 * float(w_stroke))
    span_limit = _WIDE_SPAN_FACTOR * w_stroke
    diff_limit = _WIDE_DIFF_FACTOR * w_stroke
    bad_zero = (
        finite
        & has_ink
        & (old_local <= zero_floor)
        & (last > away_limit)
    )
    bad_right = finite & has_ink & (old_local >= right_floor)
    bad_cut = (
        finite
        & has_ink
        & ~bad_zero
        & ~bad_right
        & (n_runs == 1)
        & (first - 1.5 <= old_local)
        & (old_local <= last + 1.5)
        & (span > span_limit)
        & (span < full_line_guard)
        & (np.abs(old_local - center) > diff_limit)
    )
    reasons[bad_zero] = 1
    reasons[bad_right] = 2
    reasons[bad_cut] = 3
    return reasons


def _continuity_guard(
    final: np.ndarray,
    replaced: np.ndarray,
    w_stroke: float,
    has_ink: np.ndarray | None = None,
) -> int:
    """只约束被替换行的孤立单行跳变；连续 >=2 行同向且两端均为替换行的轨迹保留。

    ``has_ink`` 为逐行前景存在掩膜；无墨行（如空白行或 Step 5 已清理横线行）
    不得作为相邻有墨行的连续性锚点，避免把正常修复的曲线行拉向空行旧值。
    """
    h = len(final)
    cap = _CONTINUITY_CAP_FACTOR * float(w_stroke) if w_stroke > 0 else 0.0
    if cap <= 0 or h < 3:
        return 0
    adjusted: set[int] = set()

    def _edge_in_chain(k: int) -> bool:
        """Edge (k-1 -> k) 属于 >=2 行同向、且两端均为替换行的连续轨迹。"""
        if k < 1 or k >= h:
            return False
        if has_ink is not None and not (has_ink[k] and has_ink[k - 1]):
            return False
        if not (replaced[k] and replaced[k - 1]):
            return False
        d = final[k] - final[k - 1]
        if d == 0.0:
            return True
        sign = 1.0 if d > 0 else -1.0
        prev = (
            k >= 2
            and replaced[k - 2]
            and (has_ink is None or has_ink[k - 2])
            and (final[k - 1] - final[k - 2]) * sign > 0
        )
        nxt = (
            k + 1 < h
            and replaced[k + 1]
            and (has_ink is None or has_ink[k + 1])
            and (final[k + 1] - final[k]) * sign > 0
        )
        return bool(prev or nxt)

    def _row_in_chain(idx: int) -> bool:
        if not replaced[idx]:
            return True
        return _edge_in_chain(idx) or _edge_in_chain(idx + 1)

    for _pass in range(4):
        moved = 0
        for i in range(1, h):
            if has_ink is not None and not (has_ink[i] and has_ink[i - 1]):
                continue
            if not (replaced[i] or replaced[i - 1]):
                continue
            if not (np.isfinite(final[i]) and np.isfinite(final[i - 1])):
                continue
            d = final[i] - final[i - 1]
            if abs(d) <= cap or _edge_in_chain(i):
                continue
            sign = 1.0 if d > 0 else -1.0
            if replaced[i] and not _row_in_chain(i):
                final[i] = final[i - 1] + sign * cap
                adjusted.add(i)
                moved += 1
            elif replaced[i - 1] and not _row_in_chain(i - 1):
                final[i - 1] = final[i] - sign * cap
                adjusted.add(i - 1)
                moved += 1
        for i in range(h - 2, -1, -1):
            if has_ink is not None and not (has_ink[i] and has_ink[i + 1]):
                continue
            if not (replaced[i] or replaced[i + 1]):
                continue
            if not (np.isfinite(final[i]) and np.isfinite(final[i + 1])):
                continue
            d = final[i + 1] - final[i]
            if abs(d) <= cap or _edge_in_chain(i + 1):
                continue
            sign = 1.0 if d > 0 else -1.0
            if replaced[i] and not _row_in_chain(i):
                final[i] = final[i + 1] - sign * cap
                adjusted.add(i)
                moved += 1
            elif replaced[i + 1] and not _row_in_chain(i + 1):
                final[i + 1] = final[i] + sign * cap
                adjusted.add(i + 1)
                moved += 1
        if moved == 0:
            break
    return len(adjusted)


def enhance_line_profile(
    band: np.ndarray,
    gray_band: np.ndarray | None,
    points: list[dict[str, Any]],
    *,
    c_start: int,
    y0: int,
    y1: int,
    band_axis_offsets: np.ndarray | list[int] | None,
    zero_offset: float = 0.0,
    l_bg: float = 255.0,
    right_margin_px: int = 2,
    return_debug: bool = False,
) -> list[dict[str, Any]] | tuple[list[dict[str, Any]], dict[str, Any]]:
    """对 ``line`` 描边图做“旧线为主 + 2D 骨架按需修异常行”。

    ``points`` 是旧 ``_read_line_viterbi_profile`` 返回的稠密点（x 为绝对像素
    坐标，约定与 ``_subpixel_right_boundary`` 一致）；返回同结构点列，仅更新
    被修复行的 x，不增删行、不改行序、不加 source/draw_x 等字段。
    """
    if not points or band.ndim != 2 or band.size == 0:
        return (points, {"enabled": False}) if return_debug else points
    h = min(int(band.shape[0]), max(0, int(y1) - int(y0)))
    w = int(band.shape[1])
    if h <= 0 or w <= 0:
        return (points, {"enabled": False}) if return_debug else points

    w_eff = max(3, w - max(1, int(right_margin_px)))
    band_work = np.asarray(band[:h, :w_eff], dtype=bool).copy()
    axis_arr = np.asarray(
        [] if band_axis_offsets is None else list(band_axis_offsets), dtype=int
    )
    axis_arr = axis_arr[(axis_arr >= 0) & (axis_arr < w_eff)]
    if axis_arr.size:
        band_work[:, axis_arr] = False
    gray_work = (
        np.asarray(gray_band[:h, :w_eff], dtype=float)
        if gray_band is not None and gray_band.shape[0] >= h and gray_band.shape[1] >= w_eff
        else None
    )

    # 旧线 x -> 本列局部像素坐标（与原型/现有 line 输出坐标一致）
    old_local = np.full(h, np.nan, dtype=float)
    for p in points:
        row_i = int(round(float(p["row"] if "row" in p else p["y"])))
        local_i = row_i - int(y0)
        if 0 <= local_i < h:
            old_local[local_i] = float(p["x"]) - float(c_start) - 0.5

    quick_w = _quick_stroke_width(band_work)
    debug: dict[str, Any] = {
        "enabled": False,
        "w_stroke": float(quick_w),
        "replaced_rows": 0,
        "replaced_reasons": {},
        "branch": "none",
        "downsample": 1,
        "windows": [],
    }
    # 相对尺度保护：粗黑填充块/极窄列粗块（笔画宽 > 列宽 10%）不是描边线，
    # 不做骨架化，原样保留旧 Viterbi 结果（01_spiky_line、扫描粗块图）。
    if quick_w > 0.10 * float(w):
        debug["skipped"] = "thick_block"
        return (points, debug) if return_debug else points
    # Lazy W：先用便宜近似做不可信行预筛；无异常列不付 EDT+骨架成本。
    quick_reasons = _classify_unreliable_rows(
        old_local, band_work, quick_w, float(zero_offset), w
    )
    if not (quick_reasons != 0).any():
        return (points, debug) if return_debug else points
    w_stroke = estimate_stroke_width(band_work)
    debug["w_stroke"] = float(w_stroke)
    if w_stroke > 0.10 * float(w):
        debug["skipped"] = "thick_block"
        return (points, debug) if return_debug else points
    reasons = _classify_unreliable_rows(
        old_local, band_work, w_stroke, float(zero_offset), w
    )
    bad_rows = np.where(reasons != 0)[0]
    debug["enabled"] = bool(bad_rows.size)
    if bad_rows.size == 0:
        return (points, debug) if return_debug else points

    flat_ratio = flat_top_ratio(band_work, gray_work, l_bg=l_bg, axis_offsets=axis_arr)
    use_adaptive = flat_ratio >= _FLAT_TOP_RATIO_THRESHOLD
    branch = "sauvola" if use_adaptive else "sato"

    pad = max(_WINDOW_PAD_MIN, int(np.ceil(_WINDOW_PAD_W_FACTOR * w_stroke)))
    intervals: list[list[int]] = []
    for i in bad_rows.tolist():
        a = max(0, i - pad)
        b = min(h, i + pad + 1)
        if intervals and a <= intervals[-1][1]:
            intervals[-1][1] = max(intervals[-1][1], b)
        else:
            intervals.append([a, b])
    if sum(b - a for a, b in intervals) > _FULL_WINDOW_COVERAGE_FRACTION * h:
        intervals = [[0, h]]
    debug["windows"] = [[int(a), int(b)] for a, b in intervals]
    debug["branch"] = branch
    downsample = h > 2500 and w_stroke > 8.0
    debug["downsample"] = 2 if downsample else 1

    xs_sk = np.full(h, np.nan, dtype=float)
    bad_set = set(int(i) for i in bad_rows.tolist())
    for wa, wb in intervals:
        refine_mask = np.array([int(wa + i) in bad_set for i in range(wb - wa)], dtype=bool)
        seg = _skeleton_xs_window(
            band_work[wa:wb],
            gray_work[wa:wb] if gray_work is not None else None,
            axis_arr,
            w_stroke,
            use_adaptive,
            downsample=downsample,
            refine_rows=refine_mask,
        )
        xs_sk[wa:wb] = seg[: wb - wa]

    final = old_local.copy()
    replaced = np.zeros(h, dtype=bool)
    for ly in bad_rows.tolist():
        if not np.isfinite(old_local[ly]):
            continue
        # 该行在清理后的掩膜上有墨迹时才允许替换；空行保持旧线零位语义
        if not band_work[ly].any():
            continue
        sk = xs_sk[ly] if ly < len(xs_sk) else np.nan
        if not np.isfinite(sk):
            continue
        final[ly] = float(sk)
        replaced[ly] = True

    adjusted = _continuity_guard(final, replaced, w_stroke, has_ink=band_work.any(axis=1))
    final[replaced] = np.maximum(final[replaced], 0.0)

    out_points: list[dict[str, Any]] = []
    for p in points:
        row_i = int(round(float(p["row"] if "row" in p else p["y"])))
        local_i = row_i - int(y0)
        if 0 <= local_i < h and replaced[local_i]:
            new_p = dict(p)
            new_p["x"] = float(final[local_i] + float(c_start) + 0.5)
            out_points.append(new_p)
        else:
            out_points.append(p)

    debug.update(
        {
            "replaced_rows": int(replaced.sum()),
            "replaced_reasons": {
                "zero_floor": int((reasons == 1).sum()),
                "right_plateau": int((reasons == 2).sum()),
                "wide_cut": int((reasons == 3).sum()),
            },
            "continuity_adjusted_rows": int(adjusted),
            "continuity_cap_px": float(_CONTINUITY_CAP_FACTOR * w_stroke),
            "flat_top_ratio": float(flat_ratio),
        }
    )
    return (out_points, debug) if return_debug else out_points
