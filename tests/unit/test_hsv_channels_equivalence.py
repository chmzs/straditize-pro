"""`hsv_channels` 与 `skimage.color.rgb2hsv` 的等价门禁。

## 为什么需要这条门禁

`hsv_channels` 是为了把步骤 6 取色预览从 3.5s 压到 1.0s 而手写的 HSV 实现
（`skimage.rgb2hsv` 是通用版，9.6M 像素上太慢）。手写色彩换算最容易犯的错不是
"算不出来"，而是**在低饱和 / 灰色 / 边界 hue 上偏一点点**——偏一点点不会报错，
只会让「目标色提取」在一部分像素上口径悄悄变掉，用户看到的是"同一张图取色结果
跟以前不一样了"。

所以这里钉两件事：
1. `hsv_channels` 与 skimage 的最大偏差 < 1e-6（三通道各自比）；
2. `guided_target_color_mask` 与**旧实现的逐字复刻**在任何像素上都不许有分歧
   （布尔掩膜必须完全相等）。
"""

from __future__ import annotations

import numpy as np
from skimage.color import rgb2hsv

from straditize_core.image import (
    guided_target_color_mask,
    hsv_channels,
    rgb_to_hsv_array,
    target_color_rgb,
)


def _reference_guided_mask(rgb: np.ndarray, target_colors) -> np.ndarray:
    """旧实现（float64 广播版）的逐字复刻，用作判据。"""
    colors = target_color_rgb(target_colors)
    arr = np.asarray(rgb, dtype=float)
    if arr.max() > 1.0:
        arr = arr / 255.0
    hsv = rgb_to_hsv_array(arr)
    target_hsv = rgb_to_hsv_array(colors.reshape(1, -1, 3)).reshape(-1, 3)
    sat = hsv[..., 1][..., np.newaxis]
    val = hsv[..., 2][..., np.newaxis]
    deltas = arr[..., np.newaxis, :] - colors[np.newaxis, np.newaxis, ...]
    dist = np.sqrt(np.sum(deltas**2, axis=-1))
    hue_dist = np.minimum(
        np.abs(hsv[..., 0][..., np.newaxis] - target_hsv[:, 0]),
        1.0 - np.abs(hsv[..., 0][..., np.newaxis] - target_hsv[:, 0]),
    )
    sat_delta = np.abs(sat - target_hsv[:, 1])
    val_delta = np.abs(val - target_hsv[:, 2])
    mask = (
        (dist <= 0.20)
        & (hue_dist <= 0.08)
        & (sat >= 0.03)
        & (sat_delta <= 0.25)
        & (val_delta <= 0.18)
        & (val <= 0.995)
    )
    return mask.any(axis=-1)


def test_hsv_channels_matches_skimage_on_random_pixels() -> None:
    rng = np.random.default_rng(20261210)
    rgb = rng.integers(0, 256, size=(160, 120, 3), dtype=np.uint8)

    hue, sat, val = hsv_channels(rgb)
    reference = rgb2hsv(np.asarray(rgb, dtype=float) / 255.0)

    assert np.max(np.abs(hue - reference[..., 0])) < 1e-6
    assert np.max(np.abs(sat - reference[..., 1])) < 1e-6
    assert np.max(np.abs(val - reference[..., 2])) < 1e-6


def test_hsv_channels_matches_skimage_on_grey_and_saturated_edges() -> None:
    """灰色（delta=0）与通道最大值并列（hue 边界）是手写实现最容易出错的两处。"""
    pixels = np.array(
        [
            [0, 0, 0],
            [255, 255, 255],
            [128, 128, 128],
            [255, 0, 0],
            [0, 255, 0],
            [0, 0, 255],
            [255, 255, 0],
            [0, 255, 255],
            [255, 0, 255],
            [1, 157, 1],
        ],
        dtype=np.uint8,
    ).reshape(2, 5, 3)

    hue, sat, val = hsv_channels(pixels)
    reference = rgb2hsv(np.asarray(pixels, dtype=float) / 255.0)

    assert np.max(np.abs(hue - reference[..., 0])) < 1e-6
    assert np.max(np.abs(sat - reference[..., 1])) < 1e-6
    assert np.max(np.abs(val - reference[..., 2])) < 1e-6


def test_guided_mask_equals_reference_implementation() -> None:
    rng = np.random.default_rng(7)
    rgb = rng.integers(0, 256, size=(90, 70, 3), dtype=np.uint8)
    rgb[10:30, 10:40] = [46, 158, 46]
    rgb[50:70, 20:60] = [246, 217, 180]

    for colors in (["#2E9E2E"], ["#FDD9B4"], ["#2E9E2E", "#FDD9B4"]):
        expected = _reference_guided_mask(rgb, colors)
        actual = guided_target_color_mask(rgb, colors)
        assert np.array_equal(expected, actual), colors


def test_guided_mask_keeps_matching_region_non_empty() -> None:
    """取色命中时掩膜不能整块为空——空掩膜会让预览退化成"什么都没有"。"""
    rgb = np.full((40, 40, 3), 250, dtype=np.uint8)
    rgb[5:35, 5:20] = [46, 158, 46]

    mask = guided_target_color_mask(rgb, ["#2E9E2E"])

    assert mask[10:30, 8:18].all()
    assert not mask[0:4, :].any()
