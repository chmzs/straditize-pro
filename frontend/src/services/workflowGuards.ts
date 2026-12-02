/**
 * 零态/缺少底图/ROI，或已有清理态（候选线/手工删线/排除区）时进入步骤 5 仅浏览或保留现场，
 * 不得自动重新扫描候选线覆盖用户已有清理操作（#140）。
 */
export function hasExistingCleanupState(
  data: {
    line_candidates?: unknown[];
    manual_line_strokes?: unknown[];
    exclusion_regions?: unknown[];
  } | null | undefined,
): boolean {
  return (
    (Array.isArray(data?.line_candidates) && data.line_candidates.length > 0) ||
    (Array.isArray(data?.manual_line_strokes) && data.manual_line_strokes.length > 0) ||
    (Array.isArray(data?.exclusion_regions) && data.exclusion_regions.length > 0)
  );
}

export function canAutoDetectCandidates(
  data: {
    imageSrc?: unknown;
    rois?: unknown[];
    line_candidates?: unknown[];
    manual_line_strokes?: unknown[];
    exclusion_regions?: unknown[];
  } | null | undefined,
): boolean {
  return (
    Boolean(data?.imageSrc) &&
    Array.isArray(data?.rois) &&
    data.rois.length > 0 &&
    !hasExistingCleanupState(data)
  );
}
