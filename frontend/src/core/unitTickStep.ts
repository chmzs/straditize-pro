/**
 * 计算步骤 6 蓝色单位刻度线的人读步长（单位数/条）。
 *
 * 按 `1/2/5 × 10^n` 序列选取最小步长，使相邻蓝线在当前视口缩放下的屏幕间距
 * 至少达到 `minScreenGapPx`（默认 18 屏幕像素），避免 `%` 图等低 `cellPx` 场景
 * 出现每 2.5px 一条线把曲线淹没的视觉遮挡（#154）。
 */
export function niceUnitTickStep(
  cellPx: number,
  scale: number,
  minScreenGapPx: number = 18
): number {
  if (!Number.isFinite(cellPx) || cellPx <= 0) return 1;
  const effectiveScale = Number.isFinite(scale) && scale > 0 ? scale : 1;
  const minUnits = minScreenGapPx / (cellPx * effectiveScale);
  if (minUnits <= 1) return 1;

  const exp = Math.floor(Math.log10(minUnits));
  const base = Math.pow(10, exp);
  for (const mult of [1, 2, 5, 10]) {
    const candidate = base * mult;
    if (candidate >= minUnits) return candidate;
  }
  return base * 10;
}

/**
 * 步骤 6 蓝色单位刻度线的世界坐标（自 `zeroX` 向右按 `stepPx` 等距外推）。
 *
 * ## 为什么必须抽成纯函数
 *
 * 旧实现把三件事写死在画布绘制里：可见性判据 `cellPx > 0.5`、步长选择、
 * 列内截断。中间的 `cellPx > 0.5` 是个**单位量级敏感**的硬门槛：
 * `cellPx` 是「一个单位占多少像素」，只有 `%` 图（0.4%/px ⇒ 2.5px/单位）才天然
 * 大于 0.5。图谱上方的刻度标的是 200/400/800 这类计数时，一个单位只占 0.2–0.3px，
 * 于是**标定成功、开关打开，却一条蓝线都不画**——用户看到的是"标定后刻度线不显示"。
 *
 * 现在的判据只剩 `cellPx > 0`：密度由 `niceUnitTickStep` 的屏幕间距保证，
 * 与单位量级无关。列内截断（`endX`）保留——蓝线属于本列。
 */
export function unitTickPositions(
  zeroX: number,
  endX: number,
  cellPx: number,
  scale: number,
  minScreenGapPx: number = 18
): number[] {
  if (!Number.isFinite(cellPx) || cellPx <= 0) return [];
  if (!Number.isFinite(zeroX) || !Number.isFinite(endX)) return [];
  if (endX <= zeroX) return [];
  const stepPx = cellPx * niceUnitTickStep(cellPx, scale, minScreenGapPx);
  if (!Number.isFinite(stepPx) || stepPx <= 0) return [];
  const positions: number[] = [];
  const kMax = Math.floor((endX - zeroX) / stepPx);
  for (let k = 1; k <= kMax; k += 1) {
    const tickX = zeroX + k * stepPx;
    if (tickX > endX + 0.5) break;
    positions.push(tickX);
  }
  return positions;
}
