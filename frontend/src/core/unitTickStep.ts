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
