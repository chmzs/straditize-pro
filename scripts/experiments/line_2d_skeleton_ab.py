# -*- coding: utf-8 -*-
"""Stage-1 A/B prototype: scale-adaptive 2D skeleton line reader (read-only experiment).

Independent from production code: reads raw grayscale crop + window, runs the
4-step pipeline from the approved proposal, compares against the current
`line` reader output (old=cyan, new=red) and writes overlay PNGs + timings.

No production module is imported for the new algorithm; only the legacy reader
is invoked (through StraditizeSession) to get the A side of the comparison.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage
from scipy.signal import find_peaks
from skimage.filters import apply_hysteresis_threshold, sato, threshold_otsu, threshold_sauvola
from skimage.measure import label as sk_label
from skimage.morphology import skeletonize

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# --------------------------------------------------------------------------- #
# helpers: scale-adaptive skeleton line reader
# --------------------------------------------------------------------------- #
_N8 = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]


def _odd(v: float) -> int:
    n = max(3, int(round(v)))
    return n if n % 2 == 1 else n + 1


def _strip_axis(mask: np.ndarray, min_axis_px: float = 0.0, axis_w_override: int | None = None, return_width: bool = False):
    """Remove the column's vertical Y-axis at the left edge, row by row.

    Axes in scans can tilt slightly, so a fixed column cut leaves a vertical
    remnant that skeletonization picks as the main curve. Estimate axis width
    from the first run of rows (median) then strip that many leftmost pixels of
    the first run per row, preserving a data curve that touches the axis.
    """
    h, w = mask.shape
    if h == 0 or w == 0:
        return (mask.copy(), int(round(min_axis_px))) if return_width else mask.copy()
    # Axis existence/width from column occupancy: an axis is a thin contiguous
    # block of columns near the left edge inked across most rows. A floating
    # curve wanders across x and never fills any column for a majority of rows,
    # so this avoids mistaking the curve itself for an axis.
    col_frac = mask.mean(axis=0)
    axis_w = 0
    axis_tol = max(2, int(0.06 * w))
    for x in range(min(w, max(axis_tol + 2, int(0.35 * w)))):
        if col_frac[x] >= 0.55:
            # grow contiguous high-occupancy block
            xe = x
            while xe + 1 < w and col_frac[xe + 1] >= 0.45:
                xe += 1
            if x <= axis_tol:
                axis_w = max(axis_w, xe + 1)
            break
    if axis_w == 0 and min_axis_px > 0:
        axis_w = int(round(min_axis_px))
    axis_w = max(axis_w, int(round(min_axis_px)))
    if axis_w <= 0:
        return (mask.copy(), 0) if return_width else mask.copy()
    out = mask.copy()
    for y in range(h):
        xs = np.where(out[y])[0]
        if not len(xs):
            continue
        s0 = int(xs[0])
        if s0 <= max(3, int(0.12 * w)) + axis_w:
            br = np.where(np.diff(xs) > 1)[0]
            e0 = int(xs[br[0]]) if len(br) else int(xs[-1])
            run_len = e0 - s0 + 1
            if run_len <= max(axis_w * 2.5, axis_w + 4):
                out[y, s0 : e0 + 1] = False
            else:
                out[y, s0 : min(w, s0 + axis_w)] = False
    # zero any thin isolated vertical remnant near the left edge
    col_frac = out.mean(axis=0)
    for x in range(min(w, max(4, int(0.18 * w)))):
        if col_frac[x] > 0.72:
            out[:, x] = False
    if return_width:
        return out, axis_w
    return out


def _estimate_stroke_width(binary: np.ndarray) -> float:
    """W_stroke = median(EDT at skeleton pixels) * 2."""
    if not binary.any():
        return 3.0
    edt = ndimage.distance_transform_edt(binary)
    sk = skeletonize(binary)
    if not sk.any():
        return 3.0
    vals = edt[sk]
    if vals.size == 0:
        return 3.0
    w = float(np.median(vals) * 2.0)
    return max(1.0, w)


def _scale_foreground(gray: np.ndarray, w_stroke: float) -> tuple[np.ndarray, str]:
    """Step 1: Sato for blurred thin strokes (W<=4), Sauvola for thick strokes."""
    gray_f = gray.astype(np.float32)
    h, w = gray_f.shape
    if w_stroke <= 4.0:
        # concentration / bright ink for bright-ridge Sato
        bg = float(np.percentile(gray_f, 95))
        ink_min = float(np.percentile(gray_f, 2))
        denom = max(bg - ink_min, 1.0)
        conc = np.clip((bg - gray_f) / denom, 0.0, 1.0)
        sigma = max(0.55, 0.5 * w_stroke)
        resp = sato(conc, sigmas=[sigma], black_ridges=False)
        if float(resp.max()) <= 0:
            binary = conc > threshold_otsu(conc)
        else:
            nz = resp[resp > 0]
            # Otsu on positive ridge response (relative, no absolute pixel threshold)
            thr = float(threshold_otsu(nz)) if nz.size > 32 else 0.0
            high = max(thr, 1e-9)
            binary = apply_hysteresis_threshold(resp, max(high * 0.35, 1e-9), high)
        return binary, f"sato(sigma={sigma:.2f})"
    # thick/high-res: local adaptive threshold (Sauvola), no Sato double-edge hollow
    win = _odd(max(15.0, 6.0 * w_stroke))
    g01 = gray_f / 255.0
    thr_map = threshold_sauvola(g01, window_size=win, k=0.2, r=0.5)
    binary = g01 < thr_map
    return binary, f"sauvola(win={win})"


def _keep_main_component(skel: np.ndarray, w_stroke: float = 3.0) -> np.ndarray:
    """Keep significant stroke components and drop isolated specks.

    A line chart curve often returns to the Y axis several times, so after axis
    removal one column consists of multiple genuine arc components. Keep every
    component whose area/vertical span clears a scale-adaptive noise floor;
    fall back to the largest-span component only if nothing clears it.
    """
    lab, n = ndimage.label(skel, structure=np.ones((3, 3), dtype=bool))
    if n <= 1:
        return skel
    min_area = max(4.0, 2.5 * float(w_stroke) * float(w_stroke))
    min_span = max(4.0, 2.5 * float(w_stroke))
    keep = np.zeros_like(skel, dtype=bool)
    best_id, best_key = 0, (-1, -1)
    kept_any = False
    for cid in range(1, n + 1):
        comp = lab == cid
        ys, _xs = np.where(comp)
        if ys.size == 0:
            continue
        span = int(ys.max() - ys.min() + 1)
        area = int(ys.size)
        key = (span, area)
        if key > best_key:
            best_key, best_id = key, cid
        if area >= min_area or span >= min_span:
            keep |= comp
            kept_any = True
    return keep if kept_any else (lab == best_id)


def _drop_vertical_axis_skeleton(skel: np.ndarray, w_stroke: float) -> np.ndarray:
    """Drop thin tall near-left vertical components (residual axis after thresholding)."""
    h, w = skel.shape
    if h == 0 or w == 0 or not skel.any():
        return skel
    lab, n = ndimage.label(skel, structure=np.ones((3, 3), dtype=bool))
    if n <= 1:
        return skel
    out = skel.copy()
    max_w = max(3.0, 0.7 * float(w_stroke))
    for cid in range(1, n + 1):
        ys, xs = np.where(lab == cid)
        if ys.size == 0:
            continue
        hspan = int(ys.max() - ys.min() + 1)
        wspan = int(xs.max() - xs.min() + 1)
        if hspan >= 0.55 * h and wspan <= max_w and float(xs.mean()) < 0.40 * w:
            out[lab == cid] = False
    return out


def _remove_hlines(binary: np.ndarray, w_stroke: float) -> np.ndarray:
    """Clear thin full-width horizontal reference lines before skeletonization.

    Only rows spanning >72% of the column width whose vertical band is thinner
    than max(2.2, 0.8*W_stroke) are treated as hlines; real thick horizontal
    peaks survive. Curve gaps are bridged later by per-row interpolation.
    """
    h, w = binary.shape
    if h == 0 or w == 0 or not binary.any():
        return binary
    frac = np.zeros(h, dtype=float)
    for y in range(h):
        xs = np.where(binary[y])[0]
        if xs.size:
            frac[y] = (xs.max() - xs.min() + 1) / float(w)
    long_rows = frac > 0.85
    if not long_rows.any():
        return binary
    max_thick = max(3.0, 1.5 * float(w_stroke))
    out = binary.copy()
    y = 0
    while y < h:
        if not long_rows[y]:
            y += 1
            continue
        y0 = y
        while y + 1 < h and long_rows[y + 1]:
            y += 1
        y1 = y
        if (y1 - y0 + 1) <= max_thick:
            out[y0 : y1 + 1, :] = False
        y += 1
    return out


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
    """Remove terminal spurs shorter than 1.2*W_stroke; never prune long branches."""
    thr = 1.2 * max(w_stroke, 1.0)
    sk = skel.copy()
    # graph degrees (8-connected)
    while True:
        deg = ndimage.convolve(
            sk.astype(np.uint8),
            np.array([[1, 1, 1], [1, 0, 1], [1, 1, 1]], dtype=np.uint8),
            mode="constant",
             cval=0,
        )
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
                nd = ndimage.convolve  # noqa: F841  (placeholder keep closure simple)
                # stop if nxt is junction (degree>=3)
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
                # remove branch pixels except the junction endpoint
                for p in path[:-1]:
                    sk[p[0], p[1]] = False
                removed_any = True
        if not removed_any:
            break
    return sk


def _skeleton_to_x(skel: np.ndarray) -> np.ndarray:
    """Step 3: 2D skeleton -> per-row single-valued x(y), branch-protected."""
    h, w = skel.shape
    rows: list[list[int]] = []
    for y in range(h):
        xs = np.where(skel[y])[0]
        rows.append(xs.tolist())
    # precompute nearest single-pixel baseline below for each row
    next_single = np.full(h, np.nan)
    nxt = np.nan
    for y in range(h - 1, -1, -1):
        if len(rows[y]) == 1:
            nxt = float(rows[y][0])
        next_single[y] = nxt
    out = np.full(h, np.nan, dtype=float)
    prev_base = np.nan
    for y in range(h):
        xs = rows[y]
        if not xs:
            continue
        if len(xs) == 1 or min(xs) == max(xs):
            out[y] = 0.5 * (min(xs) + max(xs))
            prev_base = out[y]
            continue
        # multiple skeleton pixels in this row: branch-protected extreme choice,
        # never the mean. Compare extension relative to trunk baseline (above/below).
        bases = []
        if not np.isnan(prev_base):
            bases.append(prev_base)
        if not np.isnan(next_single[y]):
            bases.append(next_single[y])
        base = float(np.median(bases)) if bases else 0.5 * (min(xs) + max(xs))
        d_right = abs(float(max(xs)) - base)
        d_left = abs(base - float(min(xs)))
        if d_right > d_left:
            out[y] = float(max(xs))
        else:
            out[y] = float(min(xs))
        prev_base = out[y]
    # interpolate rows missed by skeleton (gaps / horizontal gaps)
    valid = np.where(~np.isnan(out))[0]
    if valid.size == 0:
        return np.full(h, np.nan)
    if valid.size == 1:
        return np.full(h, out[valid[0]])
    all_y = np.arange(h)
    return np.interp(all_y, valid.astype(float), out[valid])


def _refine_subpixel(gray: np.ndarray, xs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Step 4: two-mode subpixel refinement on normalized continuous field I in [0,1].

    Returns (refined_x, mode_codes) where mode 0=parabola, 1=edge-midpoint, 2=none.
    """
    h, w = gray.shape
    gf = gray.astype(float)
    bg = float(np.percentile(gf, 90))
    ink = float(np.percentile(gf, 2))
    denom = max(bg - ink, 1.0)
    I = np.clip((bg - gf) / denom, 0.0, 1.0)
    xgrid = np.arange(w, dtype=float)
    out = xs.astype(float).copy()
    modes = np.full(h, 2, dtype=int)
    for y in range(h):
        xk = xs[y]
        if np.isnan(xk):
            continue
        rowI = I[y]
        im = float(np.interp(xk - 1.0, xgrid, rowI))
        i0 = float(np.interp(xk, xgrid, rowI))
        ip = float(np.interp(xk + 1.0, xgrid, rowI))
        if i0 <= 0:
            continue
        curv = i0 - 0.5 * (im + ip)
        # significant curvature -> parabolic subpixel peak along x
        if i0 >= im and i0 >= ip and curv > 0.06 * i0:
            a = 0.5 * (im + ip) - i0
            b = 0.5 * (ip - im)
            if abs(a) > 1e-9:
                off = float(np.clip(-b / (2.0 * a), -0.5, 0.5))
                out[y] = xk + off
                modes[y] = 0
                continue
        # flat-top / pure black thick stroke: midpoint of left/right 50% edges
        level = 0.5 * i0
        # left crossing
        xi = xk
        left = None
        while xi > 0:
            a0 = float(np.interp(xi, xgrid, rowI))
            b0 = float(np.interp(xi - 0.5, xgrid, rowI))
            if b0 <= level <= a0:
                frac = (a0 - level) / max(a0 - b0, 1e-9)
                left = xi - 0.5 * frac
                break
            xi -= 0.5
        xi = xk
        right = None
        while xi < w - 1:
            a0 = float(np.interp(xi, xgrid, rowI))
            b0 = float(np.interp(xi + 0.5, xgrid, rowI))
            if a0 >= level >= b0:
                frac = (a0 - level) / max(a0 - b0, 1e-9)
                right = xi + 0.5 * frac
                break
            xi += 0.5
        if left is not None and right is not None and right > left:
            out[y] = 0.5 * (left + right)
            modes[y] = 1
    return out, modes


def _rdp(points: list[tuple[float, float]], eps: float) -> list[tuple[float, float]]:
    """Ramer-Douglas-Peucker on (y, x) polyline."""
    if len(points) <= 2:
        return points[:]
    y0, x0 = points[0]
    y1, x1 = points[-1]
    dy, dx = y1 - y0, x1 - x0
    den = float(np.hypot(dy, dx))
    dmax, idx = 0.0, 0
    for i in range(1, len(points) - 1):
        y, x = points[i]
        if den <= 1e-12:
            d = float(np.hypot(y - y0, x - x0))
        else:
            d = abs(dy * (x - x0) - dx * (y - y0)) / den
        if d > dmax:
            dmax, idx = d, i
    if dmax > eps:
        left = _rdp(points[: idx + 1], eps)
        right = _rdp(points[idx:], eps)
        return left[:-1] + right
    return [points[0], points[-1]]


def _control_points(xs: np.ndarray, w_stroke: float) -> np.ndarray:
    """RDP simplify with significant horizontal extrema locked as mandatory anchors."""
    n = len(xs)
    if n == 0:
        return np.zeros(0, dtype=int)
    prom = max(1.0, 0.8 * w_stroke)
    hi, _ = find_peaks(xs, prominence=prom)
    lo, _ = find_peaks(-xs, prominence=prom)
    anchors = np.unique(np.concatenate(([0], hi, lo, [n - 1])).astype(int))
    pts = [(float(i), float(xs[i])) for i in range(n)]
    eps = max(0.5, 0.35 * w_stroke)
    kept: list[int] = []
    for a, b in zip(anchors[:-1], anchors[1:]):
        seg = _rdp(pts[a : b + 1], eps)
        rows = [int(round(p[0])) for p in seg]
        if not kept or rows[0] != kept[-1]:
            kept.extend(rows)
        else:
            kept.extend(rows[1:])
    return np.array(kept, dtype=int)


def run_skeleton_reader(
    gray_full: np.ndarray,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    *,
    right_margin_px: int = 2,
    axis_stroke_px: float = 2.0,
    debug: dict | None = None,
) -> dict:
    """Run the 4-step scale-adaptive skeleton pipeline on one column crop.

    Returns per-row absolute x (original image pixel-center coordinate), W_stroke,
    chosen branch, skeleton control-point rows, and intermediate masks for debug.
    """
    t_start = time.perf_counter()
    x1_eff = max(x0 + 3, x1 - max(1, int(right_margin_px)))
    gray = gray_full[int(y0) : int(y1), int(x0) : int(x1_eff)].astype(np.float32)
    h, w = gray.shape
    # initial mask: Otsu on concentration (relative, no absolute pixel threshold)
    bg = float(np.percentile(gray, 95))
    ink = float(np.percentile(gray, 2))
    conc = np.clip((bg - gray) / max(bg - ink, 1.0), 0.0, 1.0)
    init_mask = conc > threshold_otsu(conc)
    init_mask, axis_w_est = _strip_axis(
        init_mask, min_axis_px=axis_stroke_px, return_width=True
    )
    w_stroke = _estimate_stroke_width(init_mask)

    # large-image performance fallback: H>2500 and thick stroke -> 2x downsample
    down = 2 if (h > 2500 and w_stroke > 8.0) else 1

    def _extract(binary_src: np.ndarray, work_gray: np.ndarray, scale: int):
        if scale > 1:
            hh, ww = binary_src.shape
            small = np.asarray(
                Image.fromarray((binary_src * 255).astype(np.uint8)).resize(
                    (max(1, ww // scale), max(1, hh // scale)), Image.Resampling.BOX
                )
            ) > 127
            small = _strip_axis(small, min_axis_px=0.0)
            small = _remove_hlines(small, w_stroke / scale)
            sk = skeletonize(small)
            sk = _drop_vertical_axis_skeleton(sk, w_stroke / scale)
            sk = _keep_main_component(sk, w_stroke / scale)
            sk = _prune_short_spurs(sk, w_stroke / scale)
            xs_small = _skeleton_to_x(sk)
            xs_arr = np.interp(
                np.linspace(0, len(xs_small) - 1, hh), np.arange(len(xs_small)), xs_small
            ) * scale
            sk_full = None
        else:
            cleaned = _remove_hlines(binary_src, w_stroke)
            sk = skeletonize(cleaned)
            sk = _drop_vertical_axis_skeleton(sk, w_stroke)
            sk = _keep_main_component(sk, w_stroke)
            sk = _prune_short_spurs(sk, w_stroke)
            xs_arr = _skeleton_to_x(sk)
            sk_full = sk
        xs_ref, modes = _refine_subpixel(work_gray, xs_arr)
        return xs_ref, modes, sk_full

    if down > 1:
        # scale-adaptive foreground on downsampled grayscale would change width;
        # use initial binary mask for main path, then refine at full resolution.
        xs_ref, modes, sk = _extract(init_mask, gray, down)
        branch = f"downsample x{down} + refine"
        binary = init_mask
    else:
        binary_raw, branch = _scale_foreground(gray, w_stroke)
        binary = _strip_axis(binary_raw, min_axis_px=axis_stroke_px, axis_w_override=axis_w_est)
        xs_ref, modes, sk = _extract(binary, gray, 1)

    ctrl_rows = _control_points(xs_ref, w_stroke)
    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    if debug is not None:
        debug.update(
            gray=gray,
            init_mask=init_mask,
            binary=binary,
            skeleton=sk,
            w_stroke=w_stroke,
            branch=branch,
        )
    return {
        "x_local": xs_ref,
        "x_abs": xs_ref + 0.5 + float(x0),
        "rows": np.arange(int(y0), int(y1)),
        "w_stroke": float(w_stroke),
        "branch": branch,
        "downsample": int(down),
        "ctrl_rows": ctrl_rows,
        "elapsed_ms": elapsed_ms,
        "mode_counts": {int(k): int(v) for k, v in zip(*np.unique(modes, return_counts=True))},
    }


def _classify_hybrid_rows(
    old_local: np.ndarray,
    w: float,
    cleaned: np.ndarray | None,
    axis_stroke_px: float,
    x1: int,
    x0: int,
    *,
    span_factor: float = 1.8,
    diff_factor: float = 1.5,
) -> np.ndarray:
    """Flag unreliable legacy rows (0=keep legacy, 1=zero floor, 2=right plateau, 3=wide cut)."""
    h = len(old_local)
    reasons = np.zeros(h, dtype=np.int8)
    zero_floor = axis_stroke_px + 0.5
    right_floor = float(x1 - x0) - 3.0
    for ly in range(h):
        ov = old_local[ly]
        has_clean = False
        span = 0
        run_center = np.nan
        if cleaned is not None and ly < cleaned.shape[0]:
            idx = np.where(cleaned[ly])[0]
            if len(idx):
                groups = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
                g = max(groups, key=len)
                has_clean = True
                span = int(g[-1] - g[0] + 1)
                run_center = 0.5 * (float(g[0]) + float(g[-1]))
        bad_zero = (not np.isfinite(ov)) or (ov <= zero_floor)
        bad_right = np.isfinite(ov) and ov >= right_floor
        bad_cut = (
            has_clean
            and np.isfinite(ov)
            and span > span_factor * w
            and abs(ov - run_center) > diff_factor * w
        )
        if bad_zero:
            reasons[ly] = 1
        elif bad_right:
            reasons[ly] = 2
        elif bad_cut:
            reasons[ly] = 3
    return reasons


def _quick_stroke_width_estimate(binary: np.ndarray) -> float:
    """Fast q10 horizontal-run width estimate used ONLY to place windows/clean hlines.

    Full EDT W_stroke is still computed by the window skeleton pass; this avoids
    an O(H*W) EDT+skeletonize over a large mostly-empty column just to pick windows.
    """
    h = binary.shape[0]
    if h <= 0 or not binary.any():
        return 3.0
    step = max(1, h // 96)
    widths: list[int] = []
    for y in range(0, h, step):
        idx = np.where(binary[y])[0]
        if not len(idx):
            continue
        for run in np.split(idx, np.where(np.diff(idx) > 1)[0] + 1):
            widths.append(int(len(run)))
    if not widths:
        return 3.0
    return max(1.0, float(np.percentile(widths, 10)))


def _quick_initial_mask(gray: np.ndarray, axis_stroke_px: float) -> tuple[np.ndarray, int]:
    """Otsu threshold on a sampled grid (if large), then applied at full resolution."""
    h, w = gray.shape
    stride = max(1, int(np.ceil(np.sqrt((h * w) / 100000.0))))
    sm = gray[::stride, ::stride] if stride > 1 else gray
    bg = float(np.percentile(sm, 95))
    ink = float(np.percentile(sm, 2))
    denom = max(bg - ink, 1.0)
    conc_s = np.clip((bg - sm) / denom, 0.0, 1.0)
    thr = float(threshold_otsu(conc_s))
    mask = ((bg - gray) / denom) > thr
    mask, axis_w_est = _strip_axis(mask, min_axis_px=axis_stroke_px, return_width=True)
    return mask, int(axis_w_est)


def run_fast_hybrid_reader(
    gray_full: np.ndarray,
    old_pts: dict[int, float],
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    *,
    right_margin_px: int = 2,
    axis_stroke_px: float = 2.0,
) -> dict:
    """Optimized Stage-1b hybrid: lazy, windowed skeleton only around flagged rows.

    Steps:
    1. Cheap initial Otsu mask + EDT stroke-width estimate; classify unreliable rows.
    2. If none -> return legacy (zero skeleton cost).
    3. Else group flagged rows into padded row windows; merge; if total window
       height > 55% of column or few dense windows -> one full-window skeleton,
       else skeletonize each window separately (x extent unchanged, y window only).
    4. Build full candidate array (NaN outside windows) and run the SAME
       apply_hybrid_reader selection + 2.5*W continuity guard + RDP.
    """
    t0 = time.perf_counter()
    x1_eff = max(x0 + 3, x1 - max(1, int(right_margin_px)))
    gray = gray_full[int(y0) : int(y1), int(x0) : int(x1_eff)].astype(np.float32)
    h, w_px = gray.shape
    init_mask, axis_w_est = _quick_initial_mask(gray, axis_stroke_px)
    w_quick = _quick_stroke_width_estimate(init_mask)
    cleaned = _remove_hlines(init_mask, w_quick) if h > 0 else init_mask
    old_local = np.array(
        [(old_pts.get(y0 + i) - x0 - 0.5) if (y0 + i) in old_pts else np.nan for i in range(h)],
        dtype=float,
    )
    # Slightly permissive wide-cut superset for WINDOW PLACEMENT only; exact
    # criteria are re-applied in apply_hybrid_reader with the window skeleton's
    # exact W_stroke.
    reasons_all = _classify_hybrid_rows(
        old_local, w_quick, cleaned, axis_stroke_px, x1, x0,
        span_factor=1.4, diff_factor=1.25,
    )
    bad_rows = np.where(reasons_all != 0)[0]
    pre_ms = (time.perf_counter() - t0) * 1000.0
    xs_full = np.full(h, np.nan, dtype=float)
    windows: list[tuple[int, int]] = []
    skel_ms = 0.0
    w_exact = w_quick
    if bad_rows.size:
        pad = max(12, int(np.ceil(3.0 * w_quick)))
        intervals: list[list[int]] = []
        for i in bad_rows.tolist():
            a = max(0, i - pad)
            b = min(h, i + pad + 1)
            if intervals and a <= intervals[-1][1]:
                intervals[-1][1] = max(intervals[-1][1], b)
            else:
                intervals.append([a, b])
        covered = sum(b - a for a, b in intervals)
        if covered > 0.55 * h:
            intervals = [[0, h]]
        windows = [(int(a), int(b)) for a, b in intervals]

        def _skel_on_window(wa: int, wb: int) -> dict:
            return run_skeleton_reader(
                gray_full,
                x0,
                x1,
                y0 + wa,
                y0 + wb,
                right_margin_px=right_margin_px,
                axis_stroke_px=axis_stroke_px,
            )

        t_sk = time.perf_counter()
        w_runs: list[float] = []
        for wa, wb in windows:
            if wb - wa >= h:
                # full height: reuse normal runner semantics exactly
                rr = _skel_on_window(0, h)
                xs_full[:] = np.asarray(rr["x_local"], dtype=float)[:h]
            else:
                rr = _skel_on_window(wa, wb)
                seg = np.asarray(rr["x_local"], dtype=float)
                m = min(len(seg), wb - wa)
                xs_full[wa : wa + m] = seg[:m]
            if rr.get("w_stroke"):
                w_runs.append(float(rr["w_stroke"]))
        skel_ms = (time.perf_counter() - t_sk) * 1000.0
        if w_runs:
            w_exact = float(np.median(w_runs))
    # Apply selection/continuity only on the computed candidates; debug mask is
    # the cheap cleaned mask used to classify rows.
    skel_stub = {
        "x_local": xs_full,
        "w_stroke": float(w_exact),
        "downsample": 1,
        "branch": f"windowed_skeleton",
    }
    debug_stub = {"binary": init_mask, "cleaned": cleaned}
    out = apply_hybrid_reader(
        skel_stub, debug_stub, old_pts, x0, x1, y0, y1, axis_stroke_px=axis_stroke_px
    )
    # If no bad rows, apply_hybrid_reader keeps legacy anyway; make x_abs exact.
    out["elapsed_ms"] = (time.perf_counter() - t0) * 1000.0
    out["fast_pre_ms"] = round(pre_ms, 2)
    out["fast_windows"] = [[int(a), int(b)] for a, b in windows]
    out["fast_window_count"] = len(windows)
    out["fast_window_rows"] = int(sum(b - a for a, b in windows))
    out["fast_skel_ms"] = round(skel_ms, 2)
    return out


def apply_hybrid_reader(
    skel_result: dict,
    debug: dict,
    old_pts: dict[int, float],
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    axis_stroke_px: float = 2.0,
) -> dict:
    """Stage-1b hybrid: legacy row-center as base, 2D skeleton only on unreliable rows.

    A row is unreliable when the legacy x is (a) missing / stuck at the zero
    floor, (b) stuck in a right-boundary plateau, or (c) a horizontal run much
    wider than the stroke (`span > 1.8*W`) whose legacy x sits far from the run
    centre (`> 1.5*W`, i.e. the old reader cut/knee-capped a spike).
    All other rows keep the smooth legacy result. For rows without cleaned ink,
    a trustworthy legacy x is kept (handles reference hlines); otherwise the
    skeleton/interpolated x fills the gap.
    """
    t0 = time.perf_counter()
    xs_sk = np.asarray(skel_result["x_local"], dtype=float)
    w = float(skel_result["w_stroke"])
    h = len(xs_sk)
    old_local = np.array(
        [
            (old_pts.get(y0 + i) - x0 - 0.5) if (y0 + i) in old_pts else np.nan
            for i in range(h)
        ],
        dtype=float,
    )
    binary = debug.get("binary")
    cleaned = debug.get("cleaned")
    if cleaned is None and binary is not None:
        cleaned = _remove_hlines(binary, w) if skel_result.get("downsample", 1) == 1 else binary
    final = old_local.copy()
    reasons = np.zeros(h, dtype=np.int8)  # 0=legacy,1=zero,2=right,3=wide-cut,4=no-data
    replaced = np.zeros(h, dtype=bool)
    zero_floor = axis_stroke_px + 0.5  # local x <= floor => legacy stuck at axis zero
    right_floor = float(x1 - x0) - 3.0  # local x >= width-3 => right plateau
    for ly in range(h):
        ov = old_local[ly]
        has_clean = False
        span = 0
        run_center = np.nan
        if cleaned is not None and ly < cleaned.shape[0]:
            idx = np.where(cleaned[ly])[0]
            if len(idx):
                groups = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
                g = max(groups, key=len)
                has_clean = True
                span = int(g[-1] - g[0] + 1)
                run_center = 0.5 * (float(g[0]) + float(g[-1]))
        bad_zero = (not np.isfinite(ov)) or (ov <= zero_floor)
        bad_right = np.isfinite(ov) and ov >= right_floor
        bad_cut = (
            has_clean
            and np.isfinite(ov)
            and span > 1.8 * w
            and abs(ov - run_center) > 1.5 * w
        )
        bad = bool(bad_zero or bad_right or bad_cut)
        if not bad:
            # keep smooth legacy value
            continue
        if bad_zero and not np.isfinite(ov):
            reasons[ly] = 1
        elif bad_zero:
            reasons[ly] = 1
        elif bad_right:
            reasons[ly] = 2
        else:
            reasons[ly] = 3
        sk = xs_sk[ly] if ly < len(xs_sk) else np.nan
        if not np.isfinite(sk):
            # no skeleton candidate: keep legacy if it was only a wide-cut suspicion
            if np.isfinite(ov) and not (bad_zero or bad_right):
                reasons[ly] = 0
                continue
            final[ly] = np.nan
            replaced[ly] = True
            continue
        if not has_clean and np.isfinite(ov) and not (bad_zero or bad_right):
            # rows removed as reference hlines: legacy is smooth and trustworthy
            reasons[ly] = 0
            continue
        final[ly] = sk
        replaced[ly] = True
    # fill any remaining gaps linearly from trusted values
    valid = np.where(np.isfinite(final))[0]
    if valid.size >= 2:
        final = np.interp(np.arange(h), valid.astype(float), final[valid])

    # ── continuity guard (Stage-1b): a replaced row cannot jump more than
    # 2.5 * W_stroke away from its neighbour as an isolated single-row step.
    # A monotonic multi-row transition following the skeleton trajectory
    # (same-sign step before or after) is allowed and kept untouched; old
    # trusted rows are never modified (only replaced rows move).
    continuity_cap = 2.5 * w if w > 0 else 0.0
    continuity_adjusted_rows: set[int] = set()
    old_dx = np.abs(np.diff(old_local[np.isfinite(old_local)])) if old_local.size >= 2 else np.array([])
    if continuity_cap > 0 and h >= 3:
        def _supported(i: int) -> bool:
            """Whether jump (i-1 -> i) is part of a >=2-row same-direction trajectory."""
            d = final[i] - final[i - 1]
            if d == 0.0:
                return True
            sign = 1.0 if d > 0 else -1.0
            prev_chain = i >= 2 and (final[i - 1] - final[i - 2]) * sign > 0
            next_chain = i + 1 < h and (final[i + 1] - final[i]) * sign > 0
            return bool(prev_chain or next_chain)

        for _pass in range(4):
            moved = 0
            for i in range(1, h):
                if not (replaced[i] or replaced[i - 1]):
                    continue
                d = final[i] - final[i - 1]
                if abs(d) <= continuity_cap or _supported(i):
                    continue
                sign = 1.0 if d > 0 else -1.0
                if replaced[i]:
                    final[i] = final[i - 1] + sign * continuity_cap
                    continuity_adjusted_rows.add(i)
                    moved += 1
                elif replaced[i - 1]:
                    final[i - 1] = final[i] - sign * continuity_cap
                    continuity_adjusted_rows.add(i - 1)
                    moved += 1
            for i in range(h - 2, -1, -1):
                if not (replaced[i] or replaced[i + 1]):
                    continue
                d = final[i + 1] - final[i]
                if abs(d) <= continuity_cap or _supported(i + 1):
                    continue
                sign = 1.0 if d > 0 else -1.0
                if replaced[i]:
                    final[i] = final[i + 1] - sign * continuity_cap
                    continuity_adjusted_rows.add(i)
                    moved += 1
                elif replaced[i + 1]:
                    final[i + 1] = final[i] + sign * continuity_cap
                    continuity_adjusted_rows.add(i + 1)
                    moved += 1
            if moved == 0:
                break
        # zero-floor clamp stays untouched for legacy rows; skeleton rows use
        # the same lower bound as the column's non-negative data domain
        final[replaced] = np.maximum(final[replaced], 0.0)

    final_dx = np.abs(np.diff(final)) if h >= 2 else np.array([])
    _jump_edges = np.where(final_dx > continuity_cap)[0] + 1 if final_dx.size else np.array([], dtype=int)
    _jump_old_only = [int(i) for i in _jump_edges if not replaced[i] and not replaced[i - 1]]
    _jump_with_replaced = [int(i) for i in _jump_edges if replaced[i] or replaced[i - 1]]
    final_abs = final + x0 + 0.5
    ctrl_rows = _control_points(final_abs, w)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "x_local": final,
        "x_abs": final_abs,
        "ctrl_rows": ctrl_rows,
        "replaced_rows": int(replaced.sum()),
        "replaced_reasons": {
            "zero_floor": int((reasons == 1).sum()),
            "right_plateau": int((reasons == 2).sum()),
            "wide_cut": int((reasons == 3).sum()),
        },
        "replaced_indices": np.where(replaced)[0].tolist(),
        "continuity_cap_px": float(continuity_cap),
        "continuity_adjusted_rows": int(len(continuity_adjusted_rows)),
        "continuity_old_p95_dx": float(np.percentile(old_dx, 95)) if old_dx.size else None,
        "continuity_old_max_dx": float(old_dx.max()) if old_dx.size else None,
        "continuity_hybrid_p95_dx": float(np.percentile(final_dx, 95)) if final_dx.size else None,
        "continuity_hybrid_max_dx": float(final_dx.max()) if final_dx.size else None,
        "continuity_hybrid_jumps_over_cap": int((final_dx > continuity_cap).sum()) if final_dx.size else 0,
        "continuity_jump_old_only_rows": _jump_old_only,
        "continuity_jump_with_replaced_rows": _jump_with_replaced,
        "elapsed_ms": elapsed_ms,
    }


# --------------------------------------------------------------------------- #
# legacy reader A-side + overlay / A-B harness
# --------------------------------------------------------------------------- #
def _make_single_col_session(image_path: str, x0: float, x1: float, y0: int, y1: int, axis_stroke_px: float = 2.0):
    from straditize_core.session import StraditizeSession

    session = StraditizeSession()
    session.load_image(image_path=str(image_path))
    session.data_xlim = [float(x0), float(x1)]
    session.data_ylim = [float(y0), float(y1)]
    session._extract_foreground_from_settings()
    session.rois = [
        {
            "id": "roi_1",
            "x0": int(x0),
            "x1": int(x1),
            "y0": int(y0),
            "y1": int(y1),
            "default_group_id": "grp_1",
            "x_groups": [
                {
                    "id": "grp_1",
                    "name": "g1",
                    "plot_type": "line",
                    "unit": "%",
                    "axis_stroke_px": axis_stroke_px,
                }
            ],
        }
    ]
    session.active_roi_id = "roi_1"
    session.primary_roi_id = "roi_1"
    session.columns = [
        {
            "id": "col_0",
            "col_index": 0,
            "name": "line",
            "start": float(x0),
            "end": float(x1),
            "startX": float(x0),
            "endX": float(x1),
            "roi_id": "roi_1",
            "x_group_id": "grp_1",
            "plot_type": "line",
            "reader_type": "line",
        }
    ]
    return session


def _timed_old_points(image_path: str, x0: int, x1: int, y0: int, y1: int, axis_stroke_px: float):
    session = _make_single_col_session(image_path, x0, x1, y0, y1, axis_stroke_px)
    t0 = time.perf_counter()
    res = session.digitize(0, reader_type="line")
    elapsed = (time.perf_counter() - t0) * 1000.0
    pts = {int(p["row"]): float(p["x"]) for p in res["points"]}
    return pts, elapsed


def _timed_old_points_from_tar(tar_path: str, col_name: str):
    from straditize_core.session import StraditizeSession

    s = StraditizeSession()
    s._init_cleanup()
    s.project_load(tar_path)
    s._extract_foreground_from_settings()
    c = next(c for c in s.columns if col_name in str(c.get("name")))
    ci = int(c["col_index"])
    t0 = time.perf_counter()
    res = s.digitize(ci, reader_type="line", reset_manual=True)
    elapsed = (time.perf_counter() - t0) * 1000.0
    pts = {int(p["row"]): float(p["x"]) for p in res["points"]}
    return s, c, pts, elapsed


def _draw_overlay(
    image_path: str,
    x0: int,
    x1: int,
    y0: int,
    y1: int,
    old_pts: dict[int, float],
    new_x_abs: np.ndarray,
    out_path: Path,
    *,
    label: str,
    scale: int = 1,
    pad: int = 14,
):
    img = Image.open(image_path).convert("RGB")
    W_img, H_img = img.size
    bx0 = max(0, x0 - pad)
    bx1 = min(W_img, x1 + pad)
    by0 = max(0, y0)
    by1 = min(H_img, y1)
    crop = img.crop((bx0, by0, bx1, by1))
    if scale != 1:
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(crop)

    def pt(row: int, x: float) -> tuple[float, float]:
        return ((x - bx0) * scale, (row - by0 + 0.5) * scale)

    # old = cyan (wider stroke so red centered on top leaves cyan fringe on mismatch)
    old_rows = sorted(old_pts)
    seg: list[tuple[float, float]] = []
    for r in old_rows:
        if y0 <= r < y1:
            seg.append(pt(r, old_pts[r]))
        if r == old_rows[-1] or (r + 1 not in old_pts):
            if len(seg) >= 2:
                draw.line(seg, fill=(0, 200, 255), width=max(2, int(2.2 * scale)), joint="curve")
            seg = []
    # new = red
    seg = []
    for i, x in enumerate(new_x_abs):
        r = y0 + i
        if np.isfinite(x):
            seg.append(pt(r, float(x)))
    if len(seg) >= 2:
        draw.line(seg, fill=(255, 30, 30), width=max(1, int(1.2 * scale)), joint="curve")
    # legend
    text = f"{label}  cyan=old line  red=new 2D skeleton"
    tx, ty = 6, 6
    draw.rectangle((tx - 2, ty - 2, tx + 6 * len(text), ty + 16), fill=(255, 255, 255))
    draw.text((tx, ty), text, fill=(0, 0, 0))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out_path)
    return crop.size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default="output/line_2d_ab")
    ap.add_argument("--hybrid", action="store_true", help="Stage-1b hybrid: legacy base + 2D skeleton repair on unreliable rows")
    ap.add_argument("--fast", action="store_true", help="Optimized hybrid: lazy windowed skeleton only around flagged rows (use with --hybrid)")
    args = ap.parse_args()
    mode_tag = "hybrid" if args.hybrid else "skeleton"
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    results = {}

    # ------------------------------------------------------------------ #
    # Case A: real low-res high-frequency narrow-spike column (Potentilla, tar)
    # 44 px wide column, 867 rows, blurred thin stroke W<4 + sharp spikes
    # ------------------------------------------------------------------ #
    tar = r"F:\Downloads\wuxuhai.jpg_stradpro_project_20261214_1327.tar"
    try:
        sess, col, old_pot, old_pot_ms = _timed_old_points_from_tar(tar, "Potentilla")
        rgb = sess.image.convert("RGB")
        tmp_img = outdir / "_potentilla_src.png"
        rgb.save(tmp_img)
        gray_pot = np.asarray(rgb.convert("L"))
        px0, px1 = int(col["start"]), int(col["end"])
        py0, py1 = int(sess.data_ylim[0]), int(sess.data_ylim[1])
        times = []
        new_pot = None
        dbg_pot: dict = {}
        for _ in range(3):
            r = run_skeleton_reader(gray_pot, px0, px1, py0, py1, right_margin_px=1, axis_stroke_px=2.0, debug=dbg_pot)
            times.append(r["elapsed_ms"])
            new_pot = r
        assert new_pot is not None
        hyb_pot = (run_fast_hybrid_reader(gray_pot, old_pot, px0, px1, py0, py1, right_margin_px=1, axis_stroke_px=2.0) if args.fast else apply_hybrid_reader(new_pot, dbg_pot, old_pot, px0, px1, py0, py1, axis_stroke_px=2.0)) if args.hybrid else None
        draw_pot = hyb_pot["x_abs"] if hyb_pot is not None else new_pot["x_abs"]
        size = _draw_overlay(
            str(tmp_img), px0, px1, py0, py1, old_pot, draw_pot, outdir / "lowres_spiky_potentilla_ab.png",
            label=f"lowres high-freq Potentilla ({mode_tag})", scale=2, pad=8,
        )
        # zoom rows 418..439 (the user's stated hard block)
        full = Image.open(outdir / "lowres_spiky_potentilla_ab.png")
        # overlay scale=2, y0=py0 -> row offset *2
        ry0 = (418 - py0) * 2
        ry1 = (440 - py0) * 2
        zoom = full.crop((0, max(0, ry0), full.width, min(full.height, ry1)))
        zoom = zoom.resize((zoom.width * 4, zoom.height * 4), Image.Resampling.NEAREST)
        zoom_path = outdir / "lowres_spiky_potentilla_zoom_418_439.png"
        zoom.save(zoom_path)
        results["lowres_spiky"] = {
            "image": "wuxuhai tar: Potentilla (44px low-res high-frequency spikes)",
            "window": [px0, px1, py0, py1], "overlay": str(outdir / "lowres_spiky_potentilla_ab.png"),
            "zoom_overlay": str(zoom_path), "overlay_size": size,
            "w_stroke": round(new_pot["w_stroke"], 2), "branch": new_pot["branch"], "downsample": new_pot["downsample"],
            "old_points": len(old_pot), "old_x_range": [round(min(old_pot.values()), 1), round(max(old_pot.values()), 1)] if old_pot else None,
            "new_rows": int(np.isfinite(new_pot["x_abs"]).sum()),
            "new_x_range": [round(float(np.nanmin(new_pot["x_abs"])), 1), round(float(np.nanmax(new_pot["x_abs"])), 1)],
            "new_ctrl_points": int(len(new_pot["ctrl_rows"])),
            "old_ms": round(old_pot_ms, 2), "new_ms_median": round(float(np.median(times)), 2), "new_ms_runs": [round(t, 2) for t in times],
            "modes": new_pot["mode_counts"],
        }
        if hyb_pot is not None:
            results["lowres_spiky"].update(
                hybrid=True, hybrid_replaced_rows=hyb_pot["replaced_rows"],
                hybrid_reasons=hyb_pot["replaced_reasons"],
                hybrid_ctrl_points=int(len(hyb_pot["ctrl_rows"])),
                hybrid_ms_median=round(float(np.median([hyb_pot["elapsed_ms"]])), 2),
                hybrid_x_range=[round(float(np.nanmin(hyb_pot["x_abs"])), 1), round(float(np.nanmax(hyb_pot["x_abs"])), 1)],
                hybrid_continuity_cap_px=round(hyb_pot["continuity_cap_px"], 2),
                hybrid_continuity_adjusted_rows=hyb_pot["continuity_adjusted_rows"],
                hybrid_old_p95_dx=round(hyb_pot["continuity_old_p95_dx"], 2),
                hybrid_old_max_dx=round(hyb_pot["continuity_old_max_dx"], 2),
                hybrid_p95_dx=round(hyb_pot["continuity_hybrid_p95_dx"], 2),
                hybrid_max_dx=round(hyb_pot["continuity_hybrid_max_dx"], 2),
                hybrid_jumps_over_cap=hyb_pot["continuity_hybrid_jumps_over_cap"],
                hybrid_jump_old_only_rows=hyb_pot["continuity_jump_old_only_rows"],
                hybrid_jump_with_replaced_rows=hyb_pot["continuity_jump_with_replaced_rows"],
            )
    except Exception as e:
        results["lowres_spiky_error"] = repr(e)

    # ------------------------------------------------------------------ #
    # Case B: high-res standard line (rlgh3 tutorial, Total Count black curve)
    # 3300x1550 high-resolution standard image
    # ------------------------------------------------------------------ #
    hi_path = "straditize_core/assets/tutorials/rlgh3-pollen.png"
    gray_hi = np.asarray(Image.open(hi_path).convert("L"))
    hx0, hx1, hy0, hy1 = 2553, 2825, 340, 1450
    try:
        old_hi, old_hi_ms = _timed_old_points(hi_path, hx0, hx1, hy0, hy1, 2.0)
    except Exception as e:
        old_hi, old_hi_ms = {}, 0.0
        results.setdefault("warnings", []).append(f"old highres failed: {e}")
    times = []
    new_hi = None
    dbg_hi: dict = {}
    for _ in range(3):
        r = run_skeleton_reader(gray_hi, hx0, hx1, hy0, hy1, right_margin_px=2, axis_stroke_px=0.0, debug=dbg_hi)
        times.append(r["elapsed_ms"])
        new_hi = r
    assert new_hi is not None
    hyb_hi = (run_fast_hybrid_reader(gray_hi, old_hi, hx0, hx1, hy0, hy1, right_margin_px=2, axis_stroke_px=0.0) if args.fast else apply_hybrid_reader(new_hi, dbg_hi, old_hi, hx0, hx1, hy0, hy1, axis_stroke_px=0.0)) if args.hybrid else None
    draw_hi = hyb_hi["x_abs"] if hyb_hi is not None else new_hi["x_abs"]
    size = _draw_overlay(
        hi_path, hx0, hx1, hy0, hy1, old_hi, draw_hi, outdir / "highres_standard_ab.png",
        label=f"highres standard rlgh3 Total Count ({mode_tag})", scale=1, pad=8,
    )
    results["highres_standard"] = {
        "image": hi_path, "window": [hx0, hx1, hy0, hy1], "overlay": str(outdir / "highres_standard_ab.png"), "overlay_size": size,
        "w_stroke": round(new_hi["w_stroke"], 2), "branch": new_hi["branch"], "downsample": new_hi["downsample"],
        "old_points": len(old_hi), "old_x_range": [round(min(old_hi.values()), 1), round(max(old_hi.values()), 1)] if old_hi else None,
        "new_rows": int(np.isfinite(new_hi["x_abs"]).sum()),
        "new_x_range": [round(float(np.nanmin(new_hi["x_abs"])), 1), round(float(np.nanmax(new_hi["x_abs"])), 1)],
        "new_ctrl_points": int(len(new_hi["ctrl_rows"])),
        "old_ms": round(old_hi_ms, 2), "new_ms_median": round(float(np.median(times)), 2), "new_ms_runs": [round(t, 2) for t in times],
        "modes": new_hi["mode_counts"],
    }
    if hyb_hi is not None:
        results["highres_standard"].update(
            hybrid=True, hybrid_replaced_rows=hyb_hi["replaced_rows"],
            hybrid_reasons=hyb_hi["replaced_reasons"],
            hybrid_ctrl_points=int(len(hyb_hi["ctrl_rows"])),
            hybrid_ms_median=round(float(np.median([hyb_hi["elapsed_ms"]])), 2),
            hybrid_x_range=[round(float(np.nanmin(hyb_hi["x_abs"])), 1), round(float(np.nanmax(hyb_hi["x_abs"])), 1)],
            hybrid_continuity_cap_px=round(hyb_hi["continuity_cap_px"], 2),
            hybrid_continuity_adjusted_rows=hyb_hi["continuity_adjusted_rows"],
            hybrid_old_p95_dx=round(hyb_hi["continuity_old_p95_dx"], 2),
            hybrid_old_max_dx=round(hyb_hi["continuity_old_max_dx"], 2),
            hybrid_p95_dx=round(hyb_hi["continuity_hybrid_p95_dx"], 2),
            hybrid_max_dx=round(hyb_hi["continuity_hybrid_max_dx"], 2),
            hybrid_jumps_over_cap=hyb_hi["continuity_hybrid_jumps_over_cap"],
        )

    # ------------------------------------------------------------------ #
    # Case C: additional low-res thin floating high-freq line (09_zscore)
    # 163x403 low-resolution thin line with dense narrow peaks + reference hlines
    # ------------------------------------------------------------------ #
    path09 = "tests/unit/fixtures/real_slices/09_zscore_floating_line.png"
    gray09 = np.asarray(Image.open(path09).convert("L")).astype(np.float32)
    try:
        old09, old09_ms = _timed_old_points(path09, 0, 163, 0, 335, 1.0)
    except Exception as e:
        old09, old09_ms = {}, 0.0
    times = []
    new09 = None
    dbg09: dict = {}
    for _ in range(3):
        r = run_skeleton_reader(gray09, 0, 163, 0, 335, right_margin_px=2, axis_stroke_px=0.0, debug=dbg09)
        times.append(r["elapsed_ms"])
        new09 = r
    assert new09 is not None
    hyb09 = (run_fast_hybrid_reader(gray09, old09, 0, 163, 0, 335, right_margin_px=2, axis_stroke_px=0.0) if args.fast else apply_hybrid_reader(new09, dbg09, old09, 0, 163, 0, 335, axis_stroke_px=0.0)) if args.hybrid else None
    draw09 = hyb09["x_abs"] if hyb09 is not None else new09["x_abs"]
    size = _draw_overlay(path09, 0, 163, 0, 335, old09, draw09, outdir / "lowres_09_zscore_ab.png",
                         label=f"lowres thin line 09_zscore ({mode_tag})", scale=4, pad=6)
    results["lowres_thin_line_09"] = {
        "image": path09, "window": [0, 163, 0, 335], "overlay": str(outdir / "lowres_09_zscore_ab.png"), "overlay_size": size,
        "w_stroke": round(new09["w_stroke"], 2), "branch": new09["branch"], "downsample": new09["downsample"],
        "old_points": len(old09), "old_x_range": [round(min(old09.values()), 1), round(max(old09.values()), 1)] if old09 else None,
        "new_rows": int(np.isfinite(new09["x_abs"]).sum()),
        "new_x_range": [round(float(np.nanmin(new09["x_abs"])), 1), round(float(np.nanmax(new09["x_abs"])), 1)],
        "new_ctrl_points": int(len(new09["ctrl_rows"])),
        "old_ms": round(old09_ms, 2), "new_ms_median": round(float(np.median(times)), 2), "new_ms_runs": [round(t, 2) for t in times],
        "modes": new09["mode_counts"],
    }
    if hyb09 is not None:
        results["lowres_thin_line_09"].update(
            hybrid=True, hybrid_replaced_rows=hyb09["replaced_rows"],
            hybrid_reasons=hyb09["replaced_reasons"],
            hybrid_ctrl_points=int(len(hyb09["ctrl_rows"])),
            hybrid_ms_median=round(float(np.median([hyb09["elapsed_ms"]])), 2),
            hybrid_x_range=[round(float(np.nanmin(hyb09["x_abs"])), 1), round(float(np.nanmax(hyb09["x_abs"])), 1)],
            hybrid_continuity_cap_px=round(hyb09["continuity_cap_px"], 2),
            hybrid_continuity_adjusted_rows=hyb09["continuity_adjusted_rows"],
            hybrid_old_p95_dx=round(hyb09["continuity_old_p95_dx"], 2),
            hybrid_old_max_dx=round(hyb09["continuity_old_max_dx"], 2),
            hybrid_p95_dx=round(hyb09["continuity_hybrid_p95_dx"], 2),
            hybrid_max_dx=round(hyb09["continuity_hybrid_max_dx"], 2),
            hybrid_jumps_over_cap=hyb09["continuity_hybrid_jumps_over_cap"],
        )

    # ------------------------------------------------------------------ #
    # Case D: high-res thick-line standard (synthetic, W>4 -> Sauvola branch)
    # 1600x900 black stroke width ~10 px, high-res thick-line compatibility check
    # ------------------------------------------------------------------ #
    synth_path = outdir / "_synth_highres_thick.png"
    Ws, Hs = 1600, 900
    yy = np.arange(Hs, dtype=float)
    curve = (
        720.0
        + 190.0 * np.sin(yy / 65.0)
        + 70.0 * np.sin(yy / 19.0)
        + 95.0 * np.exp(-((yy - 310.0) / 9.0) ** 2)
        - 80.0 * np.exp(-((yy - 620.0) / 7.0) ** 2)
    )
    synth = Image.new("L", (Ws, Hs), 255)
    d = ImageDraw.Draw(synth)
    pts = [(int(round(curve[i])), i) for i in range(Hs)]
    d.line(pts, fill=0, width=10, joint="curve")
    synth.convert("RGB").save(synth_path)
    gray_syn = np.asarray(Image.open(synth_path).convert("L")).astype(np.float32)
    try:
        old_syn, old_syn_ms = _timed_old_points(str(synth_path), 0, Ws, 0, Hs, 0.0)
    except Exception:
        old_syn, old_syn_ms = {}, 0.0
    times = []
    new_syn = None
    dbg_syn: dict = {}
    for _ in range(3):
        r = run_skeleton_reader(gray_syn, 0, Ws, 0, Hs, right_margin_px=2, axis_stroke_px=0.0, debug=dbg_syn)
        times.append(r["elapsed_ms"])
        new_syn = r
    assert new_syn is not None
    hyb_syn = (run_fast_hybrid_reader(gray_syn, old_syn, 0, Ws, 0, Hs, right_margin_px=2, axis_stroke_px=0.0) if args.fast else apply_hybrid_reader(new_syn, dbg_syn, old_syn, 0, Ws, 0, Hs, axis_stroke_px=0.0)) if args.hybrid else None
    draw_syn = hyb_syn["x_abs"] if hyb_syn is not None else new_syn["x_abs"]
    size = _draw_overlay(str(synth_path), 0, Ws, 0, Hs, old_syn, draw_syn, outdir / "highres_thick_synthetic_ab.png",
                         label=f"highres thick line synthetic W~10px ({mode_tag})", scale=1, pad=10)
    results["highres_thick_synthetic"] = {
        "image": str(synth_path), "window": [0, Ws, 0, Hs], "overlay": str(outdir / "highres_thick_synthetic_ab.png"), "overlay_size": size,
        "w_stroke": round(new_syn["w_stroke"], 2), "branch": new_syn["branch"], "downsample": new_syn["downsample"],
        "old_points": len(old_syn), "old_x_range": [round(min(old_syn.values()), 1), round(max(old_syn.values()), 1)] if old_syn else None,
        "new_rows": int(np.isfinite(new_syn["x_abs"]).sum()),
        "new_x_range": [round(float(np.nanmin(new_syn["x_abs"])), 1), round(float(np.nanmax(new_syn["x_abs"])), 1)],
        "new_ctrl_points": int(len(new_syn["ctrl_rows"])),
        "old_ms": round(old_syn_ms, 2), "new_ms_median": round(float(np.median(times)), 2), "new_ms_runs": [round(t, 2) for t in times],
        "modes": new_syn["mode_counts"],
    }
    if hyb_syn is not None:
        results["highres_thick_synthetic"].update(
            hybrid=True, hybrid_replaced_rows=hyb_syn["replaced_rows"],
            hybrid_reasons=hyb_syn["replaced_reasons"],
            hybrid_ctrl_points=int(len(hyb_syn["ctrl_rows"])),
            hybrid_ms_median=round(float(np.median([hyb_syn["elapsed_ms"]])), 2),
            hybrid_x_range=[round(float(np.nanmin(hyb_syn["x_abs"])), 1), round(float(np.nanmax(hyb_syn["x_abs"])), 1)],
            hybrid_continuity_cap_px=round(hyb_syn["continuity_cap_px"], 2),
            hybrid_continuity_adjusted_rows=hyb_syn["continuity_adjusted_rows"],
            hybrid_old_p95_dx=round(hyb_syn["continuity_old_p95_dx"], 2),
            hybrid_old_max_dx=round(hyb_syn["continuity_old_max_dx"], 2),
            hybrid_p95_dx=round(hyb_syn["continuity_hybrid_p95_dx"], 2),
            hybrid_max_dx=round(hyb_syn["continuity_hybrid_max_dx"], 2),
            hybrid_jumps_over_cap=hyb_syn["continuity_hybrid_jumps_over_cap"],
        )

    if args.fast:
        fast_stats_keys = (
            "fast_pre_ms", "fast_skel_ms", "fast_window_count", "fast_window_rows", "fast_windows"
        )
        for _key, _obj in (
            ("lowres_spiky", locals().get("hyb_pot")),
            ("highres_standard", locals().get("hyb_hi")),
            ("lowres_thin_line_09", locals().get("hyb09")),
            ("highres_thick_synthetic", locals().get("hyb_syn")),
        ):
            if _obj is not None and _key in results:
                results[_key].update({k: _obj[k] for k in fast_stats_keys if k in _obj})
                if "old_ms" in results[_key]:
                    results[_key]["fast_total_ms"] = round(
                        float(results[_key]["old_ms"]) + float(_obj["elapsed_ms"]), 2
                    )
    out_json = outdir / ("ab_metrics_hybrid.json" if args.hybrid else "ab_metrics.json")
    out_json.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
