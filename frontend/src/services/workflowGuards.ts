/**
 * 零态或缺少底图/ROI 时进入步骤 5 仅浏览面板，不得自动触发候选线扫描（#140）。
 */
export function canAutoDetectCandidates(
  data: { imageSrc?: unknown; rois?: unknown[] } | null | undefined,
): boolean {
  return Boolean(data?.imageSrc) && Array.isArray(data?.rois) && data.rois.length > 0;
}
