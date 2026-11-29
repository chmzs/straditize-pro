export interface PlotPreviewNoticeInput {
  selectedFormat: string;
  previewFormat: string;
  engine: string;
  columnsCount: number | string;
  rowsCount: number | string;
  sizeBytes: number;
  warnings: string[];
}

export interface PlotPreviewNotice {
  badgeText: string | null;
  metaText: string;
  toastText: string;
}

export function formatPlotSizeLabel(sizeBytes: number): string {
  const bytes = Number.isFinite(sizeBytes) && sizeBytes >= 0 ? sizeBytes : 0;
  if (bytes >= 1024 * 1024) {
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  return `${Math.round(bytes / 1024)} KB`;
}

export function buildPlotPreviewNotice(input: PlotPreviewNoticeInput): PlotPreviewNotice {
  const selected = String(input.selectedFormat || 'jpeg').toLowerCase();
  const preview = String(input.previewFormat || 'jpeg').toLowerCase();
  const sizeLabel = formatPlotSizeLabel(input.sizeBytes);
  const warns = input.warnings.filter(Boolean);
  const warnSuffix = warns.length ? ` · 警告：${warns.join(' / ')}` : '';
  const isSvgProxy = selected === 'svg' && preview !== 'svg';

  const badgeText = isSvgProxy
    ? 'SVG 矢量模式 · 预览为 JPEG 位图代理，下载将导出 SVG'
    : null;

  const formatPart = isSvgProxy
    ? `预览 ${preview.toUpperCase()} 位图代理 (${sizeLabel}) · 下载格式 SVG`
    : `${preview} · ${sizeLabel}`;

  const metaText = `${input.engine || '?'} · ${input.columnsCount ?? '?'} 列 · ${input.rowsCount ?? '?'} 行 · ${formatPart}${warnSuffix}`;

  const toastText = isSvgProxy
    ? `出图完成（预览为 ${preview.toUpperCase()} 位图代理 ${sizeLabel}；点「下载图片」将导出 SVG 矢量）。`
    : `出图完成（${preview.toUpperCase()} · ${sizeLabel}）：图在上方预览区，点「下载图片」保存。`;

  return { badgeText, metaText, toastText };
}

export function buildPlotDownloadToast(format: string, sizeBytes: number): string {
  const fmtLabel = String(format || 'jpeg').toUpperCase();
  return `已生成 ${fmtLabel}（${formatPlotSizeLabel(sizeBytes)}），已触发下载。`;
}
