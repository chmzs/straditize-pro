import assert from 'node:assert/strict';
import {
  buildPlotDownloadToast,
  buildPlotPreviewNotice,
  formatPlotSizeLabel,
} from './src/components/exportPlotFormatNotice.ts';

assert.equal(formatPlotSizeLabel(956 * 1024), '956 KB');
assert.equal(formatPlotSizeLabel(3_308_113), '3.2 MB');

const jpegNotice = buildPlotPreviewNotice({
  selectedFormat: 'jpeg',
  previewFormat: 'jpeg',
  engine: 'rioja',
  columnsCount: 17,
  rowsCount: 40,
  sizeBytes: 956 * 1024,
  warnings: [],
});
assert.equal(jpegNotice.badgeText, null);
assert.match(jpegNotice.metaText, /jpeg · 956 KB/);
assert.match(jpegNotice.toastText, /JPEG · 956 KB/);

const svgProxyNotice = buildPlotPreviewNotice({
  selectedFormat: 'svg',
  previewFormat: 'jpeg',
  engine: 'rioja',
  columnsCount: 17,
  rowsCount: 40,
  sizeBytes: 956 * 1024,
  warnings: [],
});
assert.ok(svgProxyNotice.badgeText?.includes('JPEG 位图代理'));
assert.ok(svgProxyNotice.badgeText?.includes('SVG'));
assert.ok(svgProxyNotice.metaText.includes('预览 JPEG 位图代理'));
assert.ok(svgProxyNotice.metaText.includes('下载格式 SVG'));
assert.ok(svgProxyNotice.toastText.includes('JPEG 位图代理'));
assert.ok(svgProxyNotice.toastText.includes('SVG 矢量'));

assert.equal(
  buildPlotDownloadToast('svg', 3_308_113),
  '已生成 SVG（3.2 MB），已触发下载。',
);
assert.equal(
  buildPlotDownloadToast('jpeg', 956 * 1024),
  '已生成 JPEG（956 KB），已触发下载。',
);

console.log('test-export-plot-format-notice: all assertions passed');
