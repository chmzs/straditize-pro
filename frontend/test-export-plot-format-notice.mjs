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

const { detectPlotDataRegion } = await import('./src/components/exportPlotOverlay.ts');
const w = 120;
const h = 100;
const rgba = new Uint8ClampedArray(w * h * 4).fill(255);
// 在 x=20, 50, 80 绘制 3 条 y=20..80 的垂直基线
for (const bx of [20, 50, 80]) {
  for (let y = 20; y <= 80; y++) {
    const idx = (y * w + bx) * 4;
    rgba[idx] = 0;
    rgba[idx + 1] = 0;
    rgba[idx + 2] = 0;
  }
}
// 在第 3 列右侧 x=95 处画一个小峰
for (let y = 40; y <= 45; y++) {
  const idx = (y * w + 95) * 4;
  rgba[idx] = 0;
  rgba[idx + 1] = 0;
  rgba[idx + 2] = 0;
}
const region = detectPlotDataRegion(rgba, w, h);
assert.ok(region, '应探测出 R 出图数据区域');
assert.deepEqual(region.baselines, [20, 50, 80], '应精准找出 3 条列左基线');
assert.equal(region.y0, 20);
assert.equal(region.y1, 80);
assert.equal(region.x1, 95);

console.log('test-export-plot-format-notice: all assertions passed');
