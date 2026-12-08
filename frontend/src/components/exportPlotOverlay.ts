export interface PlotDataRegion {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  baselines: number[];
}

/**
 * 从 R (rioja::strat.plot) 渲染图 RGBA 像素中探测数据区包围盒与各列左基线 X 坐标。
 */
export function detectPlotDataRegion(
  rgba: Uint8ClampedArray,
  width: number,
  height: number
): PlotDataRegion | null {
  if (width < 20 || height < 20 || rgba.length < width * height * 4) return null;

  const isDark = (x: number, y: number): boolean => {
    const idx = (y * width + x) * 4;
    return rgba[idx] < 130 && rgba[idx + 1] < 130 && rgba[idx + 2] < 130 && rgba[idx + 3] > 60;
  };

  // 1. 找高度超过 25% 的垂直基线候选列，定位精确的公共 Y 轴区间 [y0, y1]
  const minLineH = Math.max(20, Math.floor(height * 0.25));
  const candidateRuns: Array<{ x: number; y0: number; y1: number }> = [];
  for (let x = 0; x < width; x++) {
    let bestLen = 0;
    let bestStart = 0;
    let curStart = -1;
    let gap = 0;
    for (let y = 0; y < height; y++) {
      if (isDark(x, y)) {
        if (curStart === -1) curStart = y;
        gap = 0;
        const len = y - curStart + 1;
        if (len > bestLen) {
          bestLen = len;
          bestStart = curStart;
        }
      } else if (curStart !== -1) {
        gap += 1;
        if (gap > 2) curStart = -1;
      }
    }
    if (bestLen >= minLineH) {
      candidateRuns.push({ x, y0: bestStart, y1: bestStart + bestLen - 1 });
    }
  }

  if (candidateRuns.length === 0) return null;

  // 取中位上下界作为数据区 [y0, y1]，避免个别超长装饰线干扰
  const y0s = candidateRuns.map((r) => r.y0).sort((a, b) => a - b);
  const y1s = candidateRuns.map((r) => r.y1).sort((a, b) => a - b);
  const y0 = y0s[Math.floor(y0s.length / 2)];
  const y1 = y1s[Math.floor(y1s.length / 2)];
  const bandH = y1 - y0 + 1;
  if (bandH < 20) return null;

  // 2. 在 [y0, y1] 内聚合相邻垂直基线簇，得到每列左基线 X
  const baselines: number[] = [];
  let clusterXs: number[] = [];
  for (const run of candidateRuns) {
    // 需在 [y0, y1] 内覆盖至少 70% 高度
    const overlap = Math.min(run.y1, y1) - Math.max(run.y0, y0) + 1;
    if (overlap < bandH * 0.7) continue;
    if (clusterXs.length === 0 || run.x - clusterXs[clusterXs.length - 1] <= 3) {
      clusterXs.push(run.x);
    } else {
      baselines.push(Math.round(clusterXs.reduce((a, b) => a + b, 0) / clusterXs.length));
      clusterXs = [run.x];
    }
  }
  if (clusterXs.length > 0) {
    baselines.push(Math.round(clusterXs.reduce((a, b) => a + b, 0) / clusterXs.length));
  }
  if (baselines.length === 0) return null;

  const x0 = baselines[0];
  // 3. 在 [y0, y1] 内从右往左找最右实际墨迹位置作为 x1
  let x1 = Math.min(width - 1, baselines[baselines.length - 1] + 20);
  for (let x = width - 1; x > x0; x--) {
    let darkCnt = 0;
    for (let y = y0; y <= y1; y++) {
      if (isDark(x, y)) darkCnt += 1;
    }
    if (darkCnt >= 2) {
      x1 = x;
      break;
    }
  }

  return { x0, y0, x1: Math.max(x0 + 10, x1), y1, baselines };
}

/**
 * 将原图的数据区（`roi` 与各列 `[startX, endX]`）自动对齐到 R 渲染图的数据框，
 * 返回与 `plotImg` 同尺寸的叠加底图 DataURL；若无法探测则返回原图 src。
 */
export function buildAlignedOriginalOverlayDataUrl(
  origImg: HTMLImageElement,
  plotImg: HTMLImageElement,
  roi: { xMin: number; yMin: number; xMax: number; yMax: number },
  columns: Array<{ startX: number; endX: number }>
): string | null {
  const pw = plotImg.naturalWidth;
  const ph = plotImg.naturalHeight;
  const ow = origImg.naturalWidth;
  const oh = origImg.naturalHeight;
  if (!pw || !ph || !ow || !oh) return null;

  const probeCanvas = document.createElement('canvas');
  probeCanvas.width = pw;
  probeCanvas.height = ph;
  const probeCtx = probeCanvas.getContext('2d');
  if (!probeCtx) return null;
  probeCtx.drawImage(plotImg, 0, 0, pw, ph);
  const rgba = probeCtx.getImageData(0, 0, pw, ph).data;
  const region = detectPlotDataRegion(rgba, pw, ph);
  if (!region) return null;

  const outCanvas = document.createElement('canvas');
  outCanvas.width = pw;
  outCanvas.height = ph;
  const ctx = outCanvas.getContext('2d');
  if (!ctx) return null;

  const roiW = Math.max(1, roi.xMax - roi.xMin);
  const roiH = Math.max(1, roi.yMax - roi.yMin);
  const plotDataW = Math.max(1, region.x1 - region.x0);
  const plotDataH = Math.max(1, region.y1 - region.y0);

  // 如果探测到的基线数与列数匹配（>=2），按列逐一对齐，消除原图宽窄列与 R 等宽列的错位
  if (columns.length >= 2 && region.baselines.length === columns.length) {
    const gaps: number[] = [];
    for (let i = 0; i < region.baselines.length - 1; i++) {
      gaps.push(region.baselines[i + 1] - region.baselines[i]);
    }
    const medGap = gaps.slice().sort((a, b) => a - b)[Math.floor(gaps.length / 2)] || 20;

    // 先把原图左轴/Y刻度区带到第一列左侧
    const leftPadOrig = Math.min(roi.xMin, Math.round(roiW * 0.14));
    const leftPadPlot = Math.min(region.x0, Math.round(medGap * 2.2));
    if (leftPadOrig > 4 && leftPadPlot > 4) {
      ctx.drawImage(
        origImg,
        roi.xMin - leftPadOrig,
        roi.yMin,
        leftPadOrig,
        roiH,
        region.x0 - leftPadPlot,
        region.y0,
        leftPadPlot,
        plotDataH
      );
    }

    for (let i = 0; i < columns.length; i++) {
      const col = columns[i];
      const sx = Math.max(0, col.startX);
      const sw = Math.max(1, col.endX - col.startX);
      const dx = region.baselines[i];
      const dw =
        i + 1 < region.baselines.length
          ? Math.max(2, region.baselines[i + 1] - dx - 2)
          : Math.max(2, Math.min(region.x1 - dx, Math.round(medGap)));
      ctx.drawImage(origImg, sx, roi.yMin, sw, roiH, dx, region.y0, dw, plotDataH);
    }
    return outCanvas.toDataURL('image/png');
  }

  // 兜底：整体将原图 ROI 数据区对齐到 R 数据框 [x0..x1, y0..y1]
  const scaleX = plotDataW / roiW;
  const scaleY = plotDataH / roiH;
  const dx = region.x0 - roi.xMin * scaleX;
  const dy = region.y0 - roi.yMin * scaleY;
  ctx.drawImage(origImg, dx, dy, ow * scaleX, oh * scaleY);
  return outCanvas.toDataURL('image/png');
}
