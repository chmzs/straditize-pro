# 2026-11-30 `#6` 与 `#132` 实测诊断备忘

> 测试样本：`F:/Downloads/Zhou2024QSR_GahaiLake_stradpro_project_20261126_0124.tar`（`3591×2003`）、`F:/Downloads/Han2026GPC_Ngamring_Co_stradpro_project_20261125_2321.tar`（`2132×928`）。

## 1. `#132` 多列求和 >102% 门禁超标

- **对照**：`Han2026`（`axis_stroke_px=1`）QA 正常：`min=81.5, p50=90.4, max=95.4, mean=90.2`，`violations_over = 0/167`。
- **`Zhou2024` 现场**：`QA sum = {'min': 35.4, 'p50': 114.6, 'max': 142.3, 'mean': 115.4}`，`violations_over = 540/541`。
- **实测正偏来源拆解**：
  1. **`axis_stroke_px = 0`（约 +10.0%）**：`Zhou2024` 4 个组均存为 `axis_stroke_px = 0`，而图上各列左轴线实测占 `2.5–3.0px`（`Elaeagnaceae`、`Brassicaceae`、`Typha` 等 0% 行仍被读出 `2.5–3.2px ≈ 0.6%–0.78%`）。把 `%` 组设为 `axis_stroke_px = 3.0` 后，`mean` 立即从 `115.4%` 降至 `105.4%`（`p50 = 104.5%`）。
  2. **水生列未排除（约 +0.7%–2.8%）**：仅 `A/C` 与 `Concentration` 在 `sum_excluded_columns` 中，水生植物 `Typha`（峰值 `2.8%`）仍计入总和。
  3. **残余描边/抗锯齿正偏（约 +2%–4%）**：`axis_stroke_px = 3.0` 后 `p50` 仍为 `104.5%`。
- **待明日补齐**：带真实原数据的工程文档，用于像素几何与真值逐列对账。

## 2. `#6` ROI 纵向边界自动建议失准

| 图版 | 手动 ROI `ylim` | 自动 `suggest_data_region()` | 命中方法 | 偏差 |
| :--- | :--- | :--- | :--- | :--- |
| `Zhou2024` | `[316, 1835]` | `yMin=303, yMax=1851` | `axis_spine` | 上多圈 **13px**，下多圈 **16px**（顶框外沿 + 底端 X 轴/刻度延伸） |
| `Han2026` | `[238, 864]` | `yMin=266, yMax=744` | `ink_density` | `_axis_spine_region` 返回 `None` 退化，顶部丢 **28px**、底部截断 **120px** |

- **源码位置**：`straditize_core/session_parts/core.py` `_axis_spine_region`（L521–613）与 `suggest_data_region`（L615–647）。
- **两处根因**：① `axis_spine` 用 `core_cols` 的 `row_frac >= 0.8` 定 `y_min/y_max`，未剔除顶底框外延伸；② `longest` 要求绝对连续黑像素段，扫描断点导致 `Han2026` 退化到 `ink_density`。
