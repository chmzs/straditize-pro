import { DiagramData } from '../../types/pollen';
import { SAMPLE_SOURCE_ORDER, sampleSourceColor } from '../canvas/SampleOverlay';
import { StepContext } from './_registry';
import { t } from '../../i18n';
import { calUnitLabel } from '../../core/calUnit';
import { generateNumericSequence, parsePasteDepthsText } from '../../utils/pasteDepths';
import { notify, notifyError } from '../../ui/feedback';
import { showConfirmDialog } from '../../ui/confirm';
import { renderResetButton } from '../../ui/resetButton';
import { pushSamplesUndo } from '../../core/undoRuntime';
import type { SampleRowSnapshot } from '../../core/undoActions';
import { resolveAxisStroke, roundPx } from '../../core/axisStroke';
import { resolveColumnGroup } from '../../core/columnGroup';

export const step = 7;
export const title = '7. 拐点与采样层位';

let cachedSamplesData: DiagramData | null = null;
let cachedSamplesEpoch: number | null = null;

function resolveYAxisDisplayName(cal?: DiagramData['calibration']): string {
  const raw = String(cal?.primaryAxis || 'depth').trim();
  if (raw === 'age') return '年代';
  if (raw === 'depth') return '深度';
  if (raw === 'code') return '编号';
  if (raw.startsWith('custom:')) {
    const customName = raw.slice(7).trim();
    return customName || '采样层位';
  }
  return raw || '采样层位';
}

function formatHorizonDepth(val: number): string {
  if (!Number.isFinite(val)) return String(val);
  const rounded = Number(val.toFixed(2));
  return String(Object.is(rounded, -0) ? 0 : rounded);
}

function collectStep7QuickWarnings(data: DiagramData): {
  negativeRowPx: number | null;
  negativeCount: number;
  closeOrDupCount: number;
  strokeSuspectCols: string[];
} {
  const samples = data.samples || [];
  const cal = data.calibration;
  const isAgeAxis = cal?.primaryAxis === 'age';
  let negativeCount = 0;
  let negativeRowPx: number | null = null;
  let closeOrDupCount = 0;

  const sorted = [...samples].sort((a, b) => a.row_px - b.row_px);
  for (let i = 0; i < sorted.length; i++) {
    const s = sorted[i];
    if (!isAgeAxis && s.depth != null && Number.isFinite(s.depth) && s.depth < 0) {
      negativeCount++;
      if (negativeRowPx === null) negativeRowPx = s.row_px;
    }
    if (i > 0) {
      const prev = sorted[i - 1];
      if (Math.abs(s.row_px - prev.row_px) <= 2) {
        closeOrDupCount++;
      } else if (
        s.depth != null &&
        prev.depth != null &&
        Number.isFinite(s.depth) &&
        Number.isFinite(prev.depth) &&
        Math.abs(s.depth - prev.depth) <= 1e-6
      ) {
        closeOrDupCount++;
      }
    }
  }

  const strokeSuspectCols: string[] = [];
  if (samples.length > 0) {
    const rois = data.rois || (data.roi ? [data.roi] : []);
    for (const col of data.columns || []) {
      const pts = col.curvePoints || [];
      if (pts.length < 5) continue;
      const roiOfCol = rois.find((r) => r.id === col.roi_id) || data.roi;
      const group = resolveColumnGroup(col, roiOfCol);
      const zero = col.startX + resolveAxisStroke(col, group);
      let nZero = 0;
      const posSpans: number[] = [];
      for (const p of pts) {
        const sp = p.x - zero;
        if (sp <= 1e-9) nZero++;
        else if (sp <= 6.0) posSpans.push(sp);
      }
      if (posSpans.length < 5) continue;
      let bestCount = 0;
      for (const sp of posSpans) {
        const cnt = posSpans.filter((sp2) => Math.abs(sp2 - sp) <= 0.5).length;
        if (cnt > bestCount) bestCount = cnt;
      }
      if (bestCount >= 5 && bestCount / pts.length >= 0.2 && (nZero === 0 || bestCount >= 3 * nZero)) {
        strokeSuspectCols.push(col.name || col.id);
      }
    }
  }

  return { negativeRowPx, negativeCount, closeOrDupCount, strokeSuspectCols };
}

/** 自动共识提取参数状态缓存（默认按地学用户实测黄金组合：仅波峰 + 强共振(≥2列) + 自适应密度） */
let consensusMode: 'dual' | 'peaks' = 'peaks';
let consensusAdaptive: boolean = true;
let consensusTolerancePx: number = 2.5;
let consensusMinSupport: number = 2;

export function render(data: DiagramData): string {
  cachedSamplesData = data;
  const rawEpoch = (data as { samples_epoch?: unknown }).samples_epoch;
  if (typeof rawEpoch === 'number') cachedSamplesEpoch = rawEpoch;
  const samples = data.samples || [];
  const autoCount = samples.filter((s) => s.source === 'auto').length;
  const pasteCount = samples.filter((s) => s.source === 'paste').length;
  const manualCount = samples.filter((s) => s.source === 'manual').length;
  const gridCount = samples.filter((s) => s.source === 'grid').length;

  // 统计行同时也是**色标**（issue #85）：画布四种来源的颜色由
  // `canvas/SampleOverlay.ts::SAMPLE_SOURCE_COLORS` 单点定义，这里按同一顺序取色，
  // 保证面板色块与画布线条一一对应。文案仍全部来自 i18n 模板，按 `|` 切段，
  // 不新增键、不硬编码任何语言的字面量；切段数不符（模板被改）时退回整行纯文本。
  const statsText = t('step7.samplesStats', {
    auto: autoCount,
    paste: pasteCount,
    manual: manualCount,
    grid: gridCount,
  });
  const statsSegments = statsText.split('|').map((segment) => segment.trim());
  const legendHtml =
    statsSegments.length === SAMPLE_SOURCE_ORDER.length
      ? SAMPLE_SOURCE_ORDER.map((source, idx) => {
          const swatch = `<span aria-hidden="true" style="display: inline-block; width: 9px; height: 9px; border-radius: 2px; background: ${sampleSourceColor(source)}; border: 1px solid rgba(0, 0, 0, 0.18);"></span>`;
          return `<span style="display: inline-flex; align-items: center; gap: 4px;">${swatch}${statsSegments[idx]}</span>`;
        }).join('')
      : null;

  // 深度分辨率：1 像素对应多少深度。粘贴的深度最终只能落到**整数行**上，
  // 所以这个数就是「导入精度」的量化说明——必须显示出来，否则用户会以为深度是精确对齐的。
  const cal = data.calibration;
  const yAxisDisplayName = resolveYAxisDisplayName(cal);
  const isCodeAxis = cal?.primaryAxis === 'code';
  // 单位文案走**唯一入口** `core/calUnit`：缺单位一律显示"单位未定"，编号轴显示"号/px"。
  const unitLabel = isCodeAxis ? '号' : calUnitLabel(cal);
  const spanPx =
    cal?.top_px !== null && cal?.bottom_px !== null
      ? Math.abs(Number(cal.bottom_px) - Number(cal.top_px))
      : 0;
  const spanValue =
    cal?.top_cm !== null && cal?.bottom_cm !== null
      ? Math.abs(Number(cal.bottom_cm) - Number(cal.top_cm))
      : 0;
  const resolutionText =
    spanPx > 0 && spanValue > 0
      ? `${(spanValue / spanPx).toFixed(3)} ${unitLabel}/px`
      : t('step7.resolutionUnknown');
  const quickWarn = collectStep7QuickWarnings(data);
  const warnParts: string[] = [];
  if (quickWarn.negativeCount > 0) {
    warnParts.push(
      `<button type="button" id="btn-step7-jump-neg-depth" data-row-px="${quickWarn.negativeRowPx ?? ''}" style="background: none; border: none; padding: 0; color: inherit; text-decoration: underline; cursor: pointer; font-weight: 600;">发现 ${quickWarn.negativeCount} 个负深度层位（&lt;0）</button>`
    );
  }
  if (quickWarn.closeOrDupCount > 0) {
    warnParts.push(`${quickWarn.closeOrDupCount} 处层位过近/重复`);
  }
  if (quickWarn.strokeSuspectCols.length > 0) {
    const preview = quickWarn.strokeSuspectCols.slice(0, 2).join('、');
    const extra = quickWarn.strokeSuspectCols.length > 2 ? ` 等 ${quickWarn.strokeSuspectCols.length} 列` : '';
    warnParts.push(`疑似轴粗偏小漏墨：${preview}${extra}（进 Step 8 可一键修正）`);
  }
  const quickWarningBanner =
    warnParts.length > 0
      ? `<div id="step7-quick-warning" style="margin-bottom: 8px; padding: 6px 8px; border-radius: 5px; background: rgba(245, 158, 11, 0.12); border: 1px solid rgba(245, 158, 11, 0.45); color: var(--status-warning); font-size: 10.5px; line-height: 1.45;">
          质检预提醒：${warnParts.join('；')}
        </div>`
      : '';

  const activeCol = data.activeTaxaId
    ? (data.columns || []).find((c) => c.id === data.activeTaxaId) || null
    : null;
  const activeRoi =
    data.rois?.find((r) => r.id === (activeCol?.roi_id || data.active_roi_id || data.rois[0]?.id)) ||
    data.rois?.[0];
  const activeGroup = activeCol ? resolveColumnGroup(activeCol, activeRoi) : undefined;
  const step7ColStrokeOverride =
    activeCol?.axis_stroke_px != null && Number(activeCol.axis_stroke_px) >= 0
      ? Number(activeCol.axis_stroke_px)
      : null;
  const step7EffectiveStroke = resolveAxisStroke(activeCol ?? undefined, activeGroup);

  return `
    <div class="step-panel" data-step="7" style="display: flex; flex-direction: column; height: 100%; min-height: 0;">
      <div class="step-title">${t('step7.title')}</div>
      <div data-role="step7-active-col-bar" style="display: flex; align-items: center; gap: 6px; padding: 5px 8px; margin-bottom: 8px; border-radius: 6px; background: var(--bg-tertiary); border: 1px solid var(--border-color); font-size: 11px;">
        <span style="color: var(--text-muted); white-space: nowrap;">当前列</span>
        <strong style="color: ${activeCol ? 'var(--text-primary)' : 'var(--text-muted)'}; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; min-width: 0;" title="${activeCol ? activeCol.name : '点击画布上的列即可选中'}">${activeCol ? activeCol.name : '未选中（点画布列）'}</strong>
        <span style="color: var(--text-muted); white-space: nowrap;">轴粗</span>
        <input type="number" id="step7-inp-col-axis-stroke" value="${step7ColStrokeOverride != null ? String(step7ColStrokeOverride) : ''}" placeholder="${activeCol ? String(step7EffectiveStroke) : ''}" min="0" max="20" step="0.1" ${activeCol ? '' : 'disabled'}
               title="${activeCol ? '单列轴粗覆盖（0.1px 精度，留空跟随组值）' : '请先在画布上点选一列'}"
               style="width: 50px; font-size: 11px; padding: 1px 4px; border-radius: 3px; border: 1px solid var(--border-color); background: var(--bg-card); color: var(--text-primary); text-align: right;" />
        <span style="color: var(--text-muted); font-size: 10px;">px</span>
        ${step7ColStrokeOverride != null ? `<button type="button" id="step7-btn-clear-col-axis-stroke" class="ui-btn ui-btn--quiet ui-btn--xs" style="font-size: 10px; padding: 1px 5px; white-space: nowrap;" title="清除本列覆盖，回到组值">回组值</button>` : ''}
      </div>
      ${quickWarningBanner}

      <!-- 自动采样共识发现 -->
      <div class="inspector-section" style="padding: 8px; background: var(--bg-tertiary); border-radius: 6px; margin-bottom: 8px; border: 1px solid var(--border-color);" title="${t('step7.consensusDesc')}">
        <div style="font-size: 11px; font-weight: 700; margin-bottom: 6px;">${t('step7.consensusTitle')}</div>

        <!-- 模式选择药丸 (双轨 / 仅波峰) -->
        <div style="margin-bottom: 8px;">
          <div style="font-size: 10px; font-weight: 600; margin-bottom: 4px; color: var(--text-primary);">${t('step7.modeLabel')}</div>
          <div style="display: flex; gap: 4px;">
            <button type="button" class="ui-btn ui-btn--sm ${consensusMode === 'dual' ? 'ui-btn--primary' : 'ui-btn--quiet'} btn-consensus-mode" data-mode="dual" style="flex: 1; font-size: 10px; padding: 3px 4px;" title="${t('step7.modeDualDesc')}">
              ${t('step7.modeDual')}
            </button>
            <button type="button" class="ui-btn ui-btn--sm ${consensusMode === 'peaks' ? 'ui-btn--primary' : 'ui-btn--quiet'} btn-consensus-mode" data-mode="peaks" style="flex: 1; font-size: 10px; padding: 3px 4px;" title="${t('step7.modePeaksDesc')}">
              ${t('step7.modePeaks')}
            </button>
          </div>
        </div>

        <!-- 自适应密度容差与固定容差微调 -->
        <div style="margin-bottom: 8px; display: flex; flex-direction: column; gap: 4px;">
          <label style="display: flex; align-items: center; gap: 6px; font-size: 10px; cursor: pointer;">
            <input type="checkbox" id="chk-consensus-adaptive" ${consensusAdaptive ? 'checked' : ''} style="cursor: pointer;" />
            <span>${t('step7.adaptiveLabel')}</span>
          </label>
          <div id="row-fixed-tol" style="display: ${consensusAdaptive ? 'none' : 'flex'}; align-items: center; gap: 6px; margin-left: 18px;">
            <span style="font-size: 9.5px; color: var(--text-muted);">${t('step7.fixedTolLabel')}:</span>
            <input id="input-consensus-tol" type="number" min="0.5" max="20" step="0.5" value="${consensusTolerancePx}"
                   style="width: 55px; padding: 2px 4px; font-size: 10px; font-family: var(--font-mono); background: var(--bg-card); color: var(--text-primary); border: 1px solid var(--border-color); border-radius: 4px;" />
          </div>
        </div>

        <!-- 共振门槛 (支持列数) -->
        <div style="margin-bottom: 8px;">
          <div style="font-size: 10px; font-weight: 600; margin-bottom: 4px; color: var(--text-primary);">${t('step7.minSupportLabel')}</div>
          <div style="display: flex; gap: 4px;">
            <button type="button" class="ui-btn ui-btn--sm ${consensusMinSupport === 1 ? 'ui-btn--primary' : 'ui-btn--quiet'} btn-consensus-support" data-support="1" style="flex: 1; font-size: 10px; padding: 3px 4px;">
              ${t('step7.minSupport1')}
            </button>
            <button type="button" class="ui-btn ui-btn--sm ${consensusMinSupport === 2 ? 'ui-btn--primary' : 'ui-btn--quiet'} btn-consensus-support" data-support="2" style="flex: 1; font-size: 10px; padding: 3px 4px;">
              ${t('step7.minSupport2')}
            </button>
          </div>
        </div>

        <button id="btn-extract-consensus" class="ui-btn ui-btn--secondary" style="width: 100%; font-size: 11px; padding: 5px;">
          ${t('step7.consensusBtn')}
        </button>
      </div>

      <!-- 层位统计与快捷操作 -->
      <div class="inspector-section" style="margin-bottom: 8px; flex: 1; min-height: 0; display: flex; flex-direction: column;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 4px;">
          <span style="font-size: 11px; font-weight: 700;">${t('step7.listTitle', { count: samples.length })}</span>
          ${samples.some((s) => Boolean(s.raw_id)) ? '<button id="btn-edit-sample-ids" class="icon-btn btn-subaction" style="font-size: 10px; padding: 1px 6px; color: var(--accent-blue);" title="打开样本编号核对与批量编辑弹窗">核对编号</button>' : ''}
        </div>
        <div style="font-size: 10px; color: var(--text-muted); margin-bottom: 4px;${legendHtml ? ' display: flex; flex-wrap: wrap; gap: 8px;' : ''}" title="画布增删：Shift+点击添加 · Alt+点击删除">
          ${legendHtml ?? statsText}
        </div>

      <!-- 导入自定义采样层位 & 样本编号 OCR -->
      <div class="inspector-section" style="padding: 6px 8px; background: var(--bg-tertiary); border-radius: 6px; margin-bottom: 6px; border: 1px solid var(--border-color);" title="从 Excel/文本粘贴真实${yAxisDisplayName}序列，或用内置 seq() 生成等差层位">
        <div style="display: flex; align-items: center; gap: 6px;">
          <button id="btn-paste-depths" class="ui-btn ui-btn--secondary" style="flex: 1; font-size: 11px; padding: 4px 8px;">
            粘贴${yAxisDisplayName}
          </button>
          <button id="btn-ocr-sample-ids" class="ui-btn ui-btn--secondary" style="font-size: 10.5px; padding: 4px 8px;" ${samples.length === 0 ? 'disabled' : ''} title="在主图上框选样本编号列，按当前共识层位行号 OCR 识别原始样本编号 (raw_id)">
            识别编号
          </button>
          <span style="font-size: 9.5px; color: var(--text-muted); line-height: 1.3;">
            ${resolutionText}
          </span>
        </div>
      </div>

        <div id="horizons-list-container" style="flex: 1; min-height: 280px; max-height: 480px; overflow-y: auto; border: 1px solid var(--border-color); border-radius: 4px; padding: 4px; background: var(--bg-card); font-size: 10px; font-family: monospace;">
          ${
            samples.length === 0
              ? '<div style="color: var(--text-muted); text-align: center; padding: 12px; font-family: sans-serif;">-- 暂无层位 --</div>'
              : samples
                  .map(
                    (s, idx) => {
                      const polarityBadge = s.polarity
                        ? `<span style="font-size: 8.5px; padding: 0 3px; border-radius: 2px; ${
                            s.polarity === 'peak'
                              ? 'background: color-mix(in srgb, var(--status-success) 15%, transparent); color: var(--status-success);'
                              : s.polarity === 'valley'
                              ? 'background: color-mix(in srgb, var(--accent-blue) 15%, transparent); color: var(--accent-blue);'
                              : 'background: color-mix(in srgb, var(--accent-violet) 15%, transparent); color: var(--accent-violet);'
                          }">${s.polarity === 'peak' ? t('step7.polarityPeak') : s.polarity === 'valley' ? t('step7.polarityValley') : t('step7.polarityMixed')}</span>`
                        : '';
                      const supportText =
                        s.support_columns && s.support_columns > 1
                          ? `<span style="font-size: 8.5px; color: var(--text-muted);">${s.support_columns}列</span>`
                          : '';
                      const ageBadge =
                        cal?.primaryAxis !== 'age' && (s.age_est !== undefined || s.age !== undefined)
                          ? `<span style="font-size: 8.5px; color: var(--accent-amber); background: rgba(245, 158, 11, 0.1); padding: 0 3px; border-radius: 2px; white-space: nowrap;" title="95% CI: ${s.age_lower ?? s.age_min ?? '--'} ~ ${s.age_upper ?? s.age_max ?? '--'} cal yrBP">≈ ${Math.round(s.age_est ?? s.age ?? 0)} cal yrBP</span>`
                          : '';
                      const hid = s.horizon_id || ('H' + String(idx + 1).padStart(4, '0'));
                      const rawIdVal = (s.raw_id ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
                      const rawIdBadge = rawIdVal
                        ? `<span class="sample-raw-id-tag" data-sample-idx="${idx}" title="原始编号: ${rawIdVal}（点击修改）" style="font-size: 8.5px; padding: 0 4px; border-radius: 2px; background: rgba(59, 130, 246, 0.12); color: var(--accent-blue); white-space: nowrap; max-width: 68px; overflow: hidden; text-overflow: ellipsis; cursor: pointer;">${rawIdVal}</span>`
                        : '';
                      const isSel =
                        data.selectedSampleRowPx != null &&
                        Math.abs(s.row_px - data.selectedSampleRowPx) < 0.5;
                      return `
                        <div class="sample-horizon-row" data-row-px="${s.row_px}" style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 3px 6px; border-bottom: 1px solid rgba(0,0,0,0.04); cursor: pointer; ${isSel ? 'background: rgba(239, 68, 68, 0.12);' : ''}">
                          <div style="display: flex; align-items: center; gap: 4px; min-width: 0; overflow: hidden; white-space: nowrap;">
                            <strong style="color: var(--accent-blue); flex-shrink: 0;">${hid}</strong>
                            ${rawIdBadge}
                            <span style="color: var(--text-muted); flex-shrink: 0;">Y=${s.row_px}</span>
                            ${polarityBadge}
                            ${supportText}
                            ${ageBadge}
                          </div>
                          <div style="display: flex; align-items: center; gap: 4px; flex-shrink: 0; white-space: nowrap;">
                            <span${s.depth !== null ? ` title="${s.depth} ${unitLabel}"` : ''}>${s.depth !== null ? `<strong>${formatHorizonDepth(s.depth)}</strong> ${unitLabel}` : '[--]'}</span>
                            <button class="icon-btn btn-toggle-lock-sample" data-sample-idx="${idx}" title="${s.locked ? '已锁定：重跑共识保留' : '未锁定：点击锁定保护'}" style="color: ${s.locked ? 'var(--status-warning)' : 'var(--text-muted)'}; display: inline-flex; align-items: center; padding: 0 2px; background: none; border: none; cursor: pointer;">
                              ${
                                s.locked
                                  ? `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>`
                                  : `<svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" opacity="0.6"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>`
                              }
                            </button>
                            <button class="icon-btn btn-delete-sample" data-sample-idx="${idx}" title="删除该层位" style="color: var(--accent-red); font-size: 12px; padding: 0 4px; background: none; border: none; cursor: pointer;">&times;</button>
                          </div>
                        </div>
                      `;
                    }
                  )
                  .join('')
          }
        </div>
      </div>

      <!-- 阶段提交按钮 -->
      <button id="btn-apply-samples-next" class="ui-btn ui-btn--primary" style="width: 100%; padding: 8px 12px; font-size: 12px; font-weight: 600;">
        ${t('step7.next')}
      </button>

      <!-- 重设操作区 (图2样式) -->
      <div style="display: flex; justify-content: center; margin-top: 8px;">
        ${renderResetButton({
          id: 'btn-reset-step7-samples',
          title: '清空已提取或导入的全部采样层位',
          label: '重设采样层位',
        })}
      </div>
    </div>
  `;
}

export function mount(root: HTMLElement, ctx: StepContext): void {
  // 模式切换药丸
  root.querySelectorAll('.btn-consensus-mode').forEach((btn) => {
    btn.addEventListener('click', () => {
      const mode = btn.getAttribute('data-mode') as 'dual' | 'peaks';
      if (mode) {
        consensusMode = mode;
        ctx.onDataChange?.();
      }
    });
  });

  // 自适应容差勾选框
  const chkAdaptive = root.querySelector('#chk-consensus-adaptive') as HTMLInputElement | null;
  chkAdaptive?.addEventListener('change', () => {
    consensusAdaptive = chkAdaptive.checked;
    const rowFixed = root.querySelector('#row-fixed-tol') as HTMLElement | null;
    if (rowFixed) rowFixed.style.display = consensusAdaptive ? 'none' : 'flex';
  });

  // 固定容差输入
  const inputTol = root.querySelector('#input-consensus-tol') as HTMLInputElement | null;
  const validateConsensusTol = (): boolean => {
    if (!inputTol) return true;
    const raw = inputTol.value.trim();
    const val = Number(raw);
    if (!raw || !Number.isFinite(val) || val < 0.5 || val > 20) {
      inputTol.style.borderColor = 'var(--status-error)';
      notifyError(`固定容差无效（需 0.5 ~ 20 px），已恢复为 ${consensusTolerancePx} px`);
      inputTol.value = String(consensusTolerancePx);
      return false;
    }
    inputTol.style.borderColor = 'var(--border-color)';
    consensusTolerancePx = val;
    return true;
  };
  inputTol?.addEventListener('change', validateConsensusTol);

  // 共振门槛切换
  root.querySelectorAll('.btn-consensus-support').forEach((btn) => {
    btn.addEventListener('click', () => {
      const sup = Number(btn.getAttribute('data-support'));
      if (sup === 1 || sup === 2) {
        consensusMinSupport = sup;
        ctx.onDataChange?.();
      }
    });
  });

  root.querySelector('#btn-extract-consensus')?.addEventListener('click', () => {
    if (!consensusAdaptive && !validateConsensusTol()) {
      return;
    }
    ctx.onExtractConsensusHorizons?.({
      mode: consensusMode,
      adaptive_window: consensusAdaptive,
      tolerance_px: consensusTolerancePx,
      min_taxa_support: consensusMinSupport,
    });
  });

  // Step 7 内直接微调当前选中列的轴线粗（0.1px），免去切回 Step 6。
  const applyStep7ColStroke = async (nextPx: number | null): Promise<void> => {
    const rpc = ctx.rpcClient;
    const cols = cachedSamplesData?.columns || [];
    const activeId = cachedSamplesData?.activeTaxaId;
    const col = activeId ? cols.find((c) => c.id === activeId) : undefined;
    if (!rpc || !col) return;
    const colIndex = col.col_index ?? cols.indexOf(col);
    try {
      const res = await rpc.updateColumn(colIndex, { axis_stroke_px: nextPx });
      col.axis_stroke_px = res?.column?.axis_stroke_px ?? (nextPx ?? undefined);
      ctx.onDataChange?.();
    } catch (err) {
      notifyError(`更新轴线粗失败：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  root.querySelector('#step7-inp-col-axis-stroke')?.addEventListener('change', (e) => {
    const raw = (e.target as HTMLInputElement).value.trim();
    const parsed = raw === '' ? null : Number.parseFloat(raw);
    if (parsed != null && (!Number.isFinite(parsed) || parsed < 0 || parsed > 20)) {
      notifyError('单列轴线粗必须是 0–20 之间的数值；要清除覆盖请留空。');
      return;
    }
    void applyStep7ColStroke(parsed != null ? roundPx(parsed) : null);
  });

  root.querySelector('#step7-btn-clear-col-axis-stroke')?.addEventListener('click', () => {
    void applyStep7ColStroke(null);
  });

  // 导入自定义深度（步骤 7 的职责：决定「在哪些深度出数」）
  root.querySelector('#btn-paste-depths')?.addEventListener('click', () => {
    openPasteDepthsModal(ctx);
  });

  const applySamplesSnapshot = (res?: {
    samples?: DiagramData['samples'];
    samples_epoch?: number;
  }): void => {
    if (cachedSamplesData && Array.isArray(res?.samples)) {
      cachedSamplesData.samples = res.samples;
    }
    if (typeof res?.samples_epoch === 'number') {
      cachedSamplesEpoch = res.samples_epoch;
      if (cachedSamplesData) {
        (cachedSamplesData as { samples_epoch?: number }).samples_epoch = res.samples_epoch;
      }
    }
  };

  const syncSamplesToApp = (samples?: SampleRowSnapshot[], epoch?: number): void => {
    applySamplesSnapshot({
      samples: samples as DiagramData['samples'],
      samples_epoch: epoch,
    });
    ctx.onSyncSamples?.(samples as DiagramData['samples'], epoch);
    ctx.onDataChange?.();
  };

  const syncSamplesFromBackend = async (): Promise<void> => {
    if (!ctx.rpcClient) return;
    const latest = (await ctx.rpcClient.call('samples.list', {})) as {
      samples?: DiagramData['samples'];
      samples_epoch?: number;
    };
    applySamplesSnapshot(latest);
  };

  // 样本编号 OCR：在主图上框选编号列，按共识层位行号识别并写入 raw_id
  root.querySelector('#btn-ocr-sample-ids')?.addEventListener('click', () => {
    const samples = cachedSamplesData?.samples;
    if (!samples || samples.length === 0) {
      notifyError('请先提取或导入共识层位，再识别样本编号。');
      return;
    }
    if (!ctx.onStartSampleIdOcr || !ctx.rpcClient) return;
    notify('请在主图上拖拽框选样本编号所在列区域。', 'info', 4000);
    ctx.onStartSampleIdOcr(async (bbox) => {
      if (!ctx.rpcClient) return;
      try {
        if (cachedSamplesEpoch === null) {
          await syncSamplesFromBackend();
        }
        const prevSamples = (cachedSamplesData?.samples || []).map((s) => ({ ...s })) as SampleRowSnapshot[];
        const res = (await ctx.rpcClient.call('ocr.recognizeSampleIds', { bbox })) as {
          matched_count?: number;
          samples?: SampleRowSnapshot[];
          samples_epoch?: number;
        };
        const nextSamples = (res?.samples || []).map((s) => ({ ...s }));
        syncSamplesToApp(nextSamples, res?.samples_epoch);
        pushSamplesUndo(
          `OCR 识别样本编号（匹配 ${res?.matched_count ?? 0} 条）`,
          prevSamples,
          nextSamples,
          ctx.rpcClient,
          syncSamplesToApp
        );
        notify(`已完成样本编号 OCR：匹配 ${res?.matched_count ?? 0}/${nextSamples.length} 个层位。`, 'success');
        openSampleRawIdModal(ctx, syncSamplesFromBackend, syncSamplesToApp);
      } catch (err) {
        notifyError(err instanceof Error ? err.message : String(err));
      }
    });
  });

  root.querySelector('#btn-edit-sample-ids')?.addEventListener('click', () => {
    openSampleRawIdModal(ctx, syncSamplesFromBackend, syncSamplesToApp);
  });

  root.querySelectorAll('.sample-raw-id-tag').forEach((tagEl) => {
    tagEl.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = parseInt(tagEl.getAttribute('data-sample-idx') || '-1', 10);
      openSampleRawIdModal(ctx, syncSamplesFromBackend, syncSamplesToApp, idx >= 0 ? idx : undefined);
    });
  });

  // 点击层位列表行：在画布上以鲜红实线突出显示并垂直居中
  root.querySelectorAll('.sample-horizon-row').forEach((rowEl) => {
    rowEl.addEventListener('click', (e) => {
      if ((e.target as HTMLElement)?.closest('button, input, .sample-raw-id-tag')) return;
      const rowPx = Number(rowEl.getAttribute('data-row-px'));
      if (!Number.isFinite(rowPx)) return;
      root.querySelectorAll('.sample-horizon-row').forEach((el) => {
        (el as HTMLElement).style.background =
          Number(el.getAttribute('data-row-px')) === rowPx ? 'rgba(239, 68, 68, 0.12)' : '';
      });
      ctx.onFocusSampleRow?.(rowPx);
    });
  });

  // 单行层位锁定/解锁切换 (issue #86 / #156：写前先校验 epoch，防陈旧快照整表回滚)
  root.querySelectorAll('.btn-toggle-lock-sample').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const idx = parseInt(btn.getAttribute('data-sample-idx') || '-1', 10);
      if (idx < 0 || !ctx.rpcClient) return;
      try {
        if (cachedSamplesEpoch === null) {
          await syncSamplesFromBackend();
        }
        const samples = cachedSamplesData?.samples;
        if (!samples || !samples[idx]) return;
        const prevSamples = samples.map((s) => ({ ...s })) as SampleRowSnapshot[];
        const nextSamples = samples.map((s, i) =>
          i === idx ? { ...s, locked: !s.locked } : s
        );
        const res = (await ctx.rpcClient.call('samples.set', {
          samples: nextSamples,
          ...(cachedSamplesEpoch !== null ? { expected_epoch: cachedSamplesEpoch } : {}),
        })) as { samples?: DiagramData['samples']; samples_epoch?: number };
        const applied = (res?.samples ?? nextSamples) as SampleRowSnapshot[];
        syncSamplesToApp(applied, res?.samples_epoch);
        pushSamplesUndo(
          `${samples[idx].locked ? '解锁' : '锁定'}采样层位 #${idx + 1}`,
          prevSamples,
          applied,
          ctx.rpcClient,
          syncSamplesToApp
        );
      } catch (err) {
        await syncSamplesFromBackend().catch(() => {});
        ctx.onDataChange?.();
        notifyError(err instanceof Error ? err.message : String(err));
      }
    });
  });

  // 单行层位删除 (同步后端 samples.set + epoch 校验 #156)
  root.querySelectorAll('.btn-delete-sample').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const idx = parseInt(btn.getAttribute('data-sample-idx') || '-1', 10);
      if (idx < 0 || !ctx.rpcClient) return;
      try {
        if (cachedSamplesEpoch === null) {
          await syncSamplesFromBackend();
        }
        const samples = cachedSamplesData?.samples;
        if (!samples || !samples[idx]) return;
        const prevSamples = samples.map((s) => ({ ...s })) as SampleRowSnapshot[];
        const nextSamples = samples.filter((_, i) => i !== idx);
        const res = (await ctx.rpcClient.call('samples.set', {
          samples: nextSamples,
          ...(cachedSamplesEpoch !== null ? { expected_epoch: cachedSamplesEpoch } : {}),
        })) as { samples?: DiagramData['samples']; samples_epoch?: number };
        const applied = (res?.samples ?? nextSamples) as SampleRowSnapshot[];
        syncSamplesToApp(applied, res?.samples_epoch);
        pushSamplesUndo(
          `删除采样层位 #${idx + 1}`,
          prevSamples,
          applied,
          ctx.rpcClient,
          syncSamplesToApp
        );
      } catch (err) {
        await syncSamplesFromBackend().catch(() => {});
        ctx.onDataChange?.();
        notifyError(err instanceof Error ? err.message : String(err));
      }
    });
  });

  root.querySelector('#btn-step7-jump-neg-depth')?.addEventListener('click', (e) => {
    const raw = (e.currentTarget as HTMLElement).getAttribute('data-row-px');
    const rowPx = raw ? Number(raw) : Number.NaN;
    if (Number.isFinite(rowPx)) {
      ctx.onFocusSampleRow?.(rowPx);
    }
  });

  root.querySelector('#btn-apply-samples-next')?.addEventListener('click', () => {
    ctx.onAdvanceWorkflowStage?.(8);
  });

  root.querySelector('#btn-reset-step7-samples')?.addEventListener('click', async () => {
    if (
      !(await showConfirmDialog(
        '清空采样层位',
        '确定清空当前已提取或导入的全部采样层位吗？此操作无法撤销。',
        { destructive: true }
      ))
    ) {
      return;
    }
    await ctx.onClearHorizons?.();
  });
}

/**
 * 导入自定义深度 —— 走 samples.pasteDepths，这是**唯一**的落库通道。
 *
 * 后端要求 Y 轴已标定（否则返回 -32001 并指路步骤 3），且会把每个深度换算成**整数像素行**
 * （row = (depth - intercept) / slope 后四舍五入）。所以面板上同时显示「深度分辨率 ≈ X cm/px」：
 * 粘贴 12.5 而读数取自 12.48 那一行是正常的，但用户必须能看见这件事。
 */
function openPasteDepthsModal(ctx: StepContext): void {
  if (document.querySelector('#txt-paste-depths')) {
    return;
  }
  const cal = cachedSamplesData?.calibration;
  const axisLabel = resolveYAxisDisplayName(cal);
  const isCodeAxis = cal?.primaryAxis === 'code';
  const defaultTop = cal?.top_cm !== null && cal?.top_cm !== undefined ? String(cal.top_cm) : '';
  const defaultBot = cal?.bottom_cm !== null && cal?.bottom_cm !== undefined ? String(cal.bottom_cm) : '';
  const defaultStep = isCodeAxis ? '1' : '';

  const modal = document.createElement('div');
  modal.className = 'modal-backdrop';
  modal.innerHTML = `
    <div class="modal-dialog" style="--modal-width: 480px;">
      <div class="ui-modal__header">
        <h3 class="ui-modal__title">导入自定义${axisLabel}</h3>
        <button class="ui-icon-btn" id="modal-close-paste" aria-label="关闭">&times;</button>
      </div>
      <div class="ui-modal__body" style="padding: 12px;">
        <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding: 7px 8px; margin-bottom: 8px; border-radius: 4px; background: var(--bg-tertiary); border: 1px solid var(--border-color); font-size: 11px;">
          <span style="font-weight: 600; color: var(--accent-blue); font-family: var(--font-mono);">seq(</span>
          <input id="inp-seq-start" type="number" step="any" value="${defaultTop}" placeholder="起始" title="起始${axisLabel}" style="width: 68px; padding: 3px 5px; font-size: 11px; font-family: var(--font-mono); border-radius: 3px; border: 1px solid var(--border-color); background: var(--bg-card); color: var(--text-primary);" />
          <span style="color: var(--text-muted);">,</span>
          <input id="inp-seq-end" type="number" step="any" value="${defaultBot}" placeholder="结束" title="结束${axisLabel}" style="width: 68px; padding: 3px 5px; font-size: 11px; font-family: var(--font-mono); border-radius: 3px; border: 1px solid var(--border-color); background: var(--bg-card); color: var(--text-primary);" />
          <span style="color: var(--text-muted);">,</span>
          <input id="inp-seq-step" type="number" step="any" value="${defaultStep}" placeholder="步长" title="步长 (step)" style="width: 60px; padding: 3px 5px; font-size: 11px; font-family: var(--font-mono); border-radius: 3px; border: 1px solid var(--border-color); background: var(--bg-card); color: var(--text-primary);" />
          <span style="font-weight: 600; color: var(--accent-blue); font-family: var(--font-mono);">)</span>
          <button type="button" id="btn-seq-generate" class="ui-btn ui-btn--secondary ui-btn--xs" style="margin-left: auto; font-size: 11px; padding: 3px 8px;">生成序列</button>
        </div>
        <textarea id="txt-paste-depths" placeholder="示例:\n${isCodeAxis ? '1\n2\n3\n4\n5' : '12.5\n14.0\n18.2\n22.0\n35.5'}" style="width: 100%; height: 150px; font-family: var(--font-mono); font-size: 11px; padding: 8px; border-radius: 4px; border: 1px solid var(--border-color); background: var(--bg-tertiary); color: var(--text-primary); box-sizing: border-box;"></textarea>
        <div id="paste-depths-feedback" style="font-size: 10.5px; color: var(--text-muted); margin-top: 6px; line-height: 1.4;">
          请输入至少 2 个有效${axisLabel}（每行一个，或逗号 / 分号分隔）
        </div>
        <div style="display: flex; gap: 8px; margin-top: 10px;">
          <button id="btn-cancel-paste" class="ui-btn ui-btn--quiet ui-btn--sm" style="flex: 1;">取消</button>
          <button id="btn-confirm-paste" class="ui-btn ui-btn--primary ui-btn--sm" style="flex: 1;" disabled>${t('step7.pasteConfirm')}</button>
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);

  const txt = modal.querySelector('#txt-paste-depths') as HTMLTextAreaElement;
  const fb = modal.querySelector('#paste-depths-feedback') as HTMLElement;
  const confirmBtn = modal.querySelector('#btn-confirm-paste') as HTMLButtonElement;
  const seqStartInp = modal.querySelector('#inp-seq-start') as HTMLInputElement;
  const seqEndInp = modal.querySelector('#inp-seq-end') as HTMLInputElement;
  const seqStepInp = modal.querySelector('#inp-seq-step') as HTMLInputElement;
  const seqGenBtn = modal.querySelector('#btn-seq-generate') as HTMLButtonElement;

  let parsedDepths: number[] = [];

  const updateFeedback = () => {
    const { depths, invalidCount, duplicateCount } = parsePasteDepthsText(txt.value);
    parsedDepths = depths;
    const notices: string[] = [];
    if (invalidCount > 0) {
      notices.push(`已忽略 ${invalidCount} 行非数字`);
    }
    if (duplicateCount > 0) {
      notices.push(`已去重 ${duplicateCount} 个重复值`);
    }
    const suffix = notices.length > 0 ? `（${notices.join('，')}）` : '';

    if (parsedDepths.length >= 2) {
      fb.style.color = invalidCount > 0 ? 'var(--status-warning, var(--status-success))' : 'var(--status-success)';
      const last = parsedDepths[parsedDepths.length - 1];
      fb.textContent = `已识别 ${parsedDepths.length} 个${axisLabel}层位（${parsedDepths[0]} ~ ${last}）${suffix}`;
      confirmBtn.disabled = false;
    } else {
      fb.style.color = invalidCount > 0 ? 'var(--status-warning, var(--text-muted))' : 'var(--text-muted)';
      fb.textContent = `请输入至少 2 个有效${axisLabel}（每行一个，或逗号 / 分号分隔）${suffix}`;
      confirmBtn.disabled = true;
    }
  };

  seqGenBtn?.addEventListener('click', () => {
    const startVal = Number(seqStartInp.value.trim());
    const endVal = Number(seqEndInp.value.trim());
    const stepVal = Number(seqStepInp.value.trim());
    try {
      const seq = generateNumericSequence(startVal, endVal, stepVal);
      txt.value = seq.join('\n');
      updateFeedback();
    } catch (err) {
      notifyError(err instanceof Error ? err.message : String(err));
    }
  });

  txt.addEventListener('input', updateFeedback);
  txt.focus();

  const close = () => modal.remove();
  modal.querySelector('#modal-close-paste')?.addEventListener('click', close);
  modal.querySelector('#btn-cancel-paste')?.addEventListener('click', close);

  confirmBtn.addEventListener('click', async () => {
    if (parsedDepths.length < 2) return;
    confirmBtn.disabled = true;
    const rpc = ctx.rpcClient;
    if (!rpc) {
      notifyError('粘贴导入失败：面板拿不到后端通道（ctx.rpcClient 未注入）。');
      confirmBtn.disabled = false;
      return;
    }
    try {
      const before = (await rpc.call('samples.list', {})) as {
        samples?: SampleRowSnapshot[];
      };
      const prevSamples = (before?.samples || []).map((s) => ({ ...s }));
      const res = await rpc.call('samples.pasteDepths', {
        depths: parsedDepths,
      });
      const after = (await rpc.call('samples.list', {})) as {
        samples?: SampleRowSnapshot[];
        samples_epoch?: number;
      };
      const nextSamples = (after?.samples || []) as SampleRowSnapshot[];
      const syncPasteSamples = (samples?: SampleRowSnapshot[], epoch?: number): void => {
        if (cachedSamplesData && Array.isArray(samples)) {
          cachedSamplesData.samples = samples as DiagramData['samples'];
        }
        if (typeof epoch === 'number') {
          cachedSamplesEpoch = epoch;
          if (cachedSamplesData) {
            (cachedSamplesData as { samples_epoch?: number }).samples_epoch = epoch;
          }
        }
        ctx.onSyncSamples?.(samples as DiagramData['samples'], epoch);
        ctx.onDataChange?.();
      };
      syncPasteSamples(nextSamples, after?.samples_epoch);
      pushSamplesUndo(
        `粘贴导入 ${parsedDepths.length} 个深度层位`,
        prevSamples,
        nextSamples,
        rpc,
        syncPasteSamples
      );
      const pasteRes = res as { count?: number; sample_count?: number } | null;
      const count = pasteRes?.count ?? pasteRes?.sample_count ?? parsedDepths.length;
      fb.style.color = 'var(--status-success)';
      fb.textContent = `已导入 ${count} 个层位；导出的行由这些深度决定`;
      setTimeout(close, 400);
    } catch (err) {
      // 未标定等前置缺失由后端给出可执行文案（-32001 指路步骤 3），原样呈现。
      const message = err instanceof Error ? err.message : String(err);
      fb.style.color = 'var(--accent-red)';
      fb.textContent = message;
      notifyError(message);
      confirmBtn.disabled = false;
    }
  });
}

function openSampleRawIdModal(
  ctx: StepContext,
  syncSamplesFromBackend: () => Promise<void>,
  syncSamplesToApp: (samples?: SampleRowSnapshot[], epoch?: number) => void,
  focusIdx?: number
): void {
  if (document.querySelector('#modal-sample-raw-ids')) return;
  const samples = cachedSamplesData?.samples || [];
  if (samples.length === 0) {
    notifyError('当前没有采样层位可核对编号。');
    return;
  }
  const cal = cachedSamplesData?.calibration;
  const axisLabel = resolveYAxisDisplayName(cal);
  const unitLabel = cal?.primaryAxis === 'code' ? '号' : calUnitLabel(cal);

  const escHtml = (val: string) =>
    val.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  const rowsHtml = samples
    .map((s, idx) => {
      const hid = s.horizon_id || `H${String(idx + 1).padStart(4, '0')}`;
      const axisVal = s.depth !== null ? `${formatHorizonDepth(s.depth)} ${unitLabel}` : `Y=${s.row_px}`;
      const rawVal = escHtml(s.raw_id ?? '');
      return `
        <tr>
          <td style="padding: 4px 8px; font-family: var(--font-mono); font-weight: 700; color: var(--accent-blue);">${hid}</td>
          <td style="padding: 4px 8px; font-family: var(--font-mono); color: var(--text-muted);">${axisVal}</td>
          <td style="padding: 3px 8px;">
            <input type="text" class="modal-raw-id-inp" data-sample-idx="${idx}" value="${rawVal}" placeholder="可选原始编号" style="width: 100%; padding: 3px 6px; font-size: 11px; font-family: var(--font-mono); border: 1px solid var(--border-color); border-radius: 3px; background: var(--bg-tertiary); color: var(--text-primary);" />
          </td>
        </tr>
      `;
    })
    .join('');

  const modal = document.createElement('div');
  modal.id = 'modal-sample-raw-ids';
  modal.className = 'modal-backdrop';
  modal.innerHTML = `
    <div class="modal-dialog" style="--modal-width: 520px;">
      <div class="ui-modal__header">
        <h3 class="ui-modal__title">样本原始编号 (raw_id) 核对 (${samples.length} 行)</h3>
        <button class="ui-icon-btn" id="modal-close-raw-ids" aria-label="关闭">&times;</button>
      </div>
      <div class="ui-modal__body" style="padding: 12px;">
        <div style="font-size: 11px; color: var(--text-muted); margin-bottom: 8px;">
          <code>raw_id</code> 仅用于记录图谱中标注的原始样本号，随导出表输出，不影响系统 <code>horizon_id</code> 与 ${axisLabel} 数值。
        </div>
        <div style="max-height: 360px; overflow-y: auto; border: 1px solid var(--border-color); border-radius: 4px;">
          <table style="width: 100%; border-collapse: collapse; font-size: 11px;">
            <thead style="position: sticky; top: 0; background: var(--bg-tertiary); border-bottom: 1px solid var(--border-color);">
              <tr>
                <th style="padding: 5px 8px; text-align: left; width: 84px;">层位 ID</th>
                <th style="padding: 5px 8px; text-align: left; width: 130px;">${axisLabel}</th>
                <th style="padding: 5px 8px; text-align: left;">原始样本编号 (raw_id)</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
        <div style="display: flex; align-items: center; gap: 8px; margin-top: 10px;">
          <button type="button" id="btn-clear-all-raw-ids" class="ui-btn ui-btn--quiet ui-btn--sm" style="color: var(--accent-red);">清空全部编号</button>
          <div style="margin-left: auto; display: flex; gap: 8px;">
            <button type="button" id="btn-cancel-raw-ids" class="ui-btn ui-btn--quiet ui-btn--sm">取消</button>
            <button type="button" id="btn-save-raw-ids" class="ui-btn ui-btn--primary ui-btn--sm">保存编号</button>
          </div>
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(modal);

  const closeModal = () => modal.remove();
  modal.querySelector('#modal-close-raw-ids')?.addEventListener('click', closeModal);
  modal.querySelector('#btn-cancel-raw-ids')?.addEventListener('click', closeModal);

  if (focusIdx !== undefined) {
    const inp = modal.querySelector(`.modal-raw-id-inp[data-sample-idx="${focusIdx}"]`) as HTMLInputElement | null;
    inp?.focus();
    inp?.scrollIntoView({ block: 'center' });
  }

  modal.querySelector('#btn-clear-all-raw-ids')?.addEventListener('click', () => {
    modal.querySelectorAll<HTMLInputElement>('.modal-raw-id-inp').forEach((el) => {
      el.value = '';
    });
  });

  modal.querySelector('#btn-save-raw-ids')?.addEventListener('click', async () => {
    if (!ctx.rpcClient) return;
    try {
      if (cachedSamplesEpoch === null) {
        await syncSamplesFromBackend();
      }
      const curSamples = cachedSamplesData?.samples;
      if (!curSamples?.length) return;
      const prevSamples = curSamples.map((s) => ({ ...s })) as SampleRowSnapshot[];
      const valByIdx = new Map<number, string>();
      modal.querySelectorAll<HTMLInputElement>('.modal-raw-id-inp').forEach((el) => {
        const idx = parseInt(el.getAttribute('data-sample-idx') || '-1', 10);
        if (idx >= 0) valByIdx.set(idx, el.value.trim());
      });
      const nextSamples = curSamples.map((s, i) => {
        const copy = { ...s };
        const val = valByIdx.get(i) ?? '';
        if (val) copy.raw_id = val;
        else delete copy.raw_id;
        return copy;
      }) as SampleRowSnapshot[];
      const res = (await ctx.rpcClient.call('samples.set', {
        samples: nextSamples,
        expected_epoch: cachedSamplesEpoch ?? undefined,
      })) as { samples?: SampleRowSnapshot[]; samples_epoch?: number };
      const saved = (res?.samples || nextSamples).map((s) => ({ ...s }));
      syncSamplesToApp(saved, res?.samples_epoch);
      pushSamplesUndo('核对修改样本编号 (raw_id)', prevSamples, saved, ctx.rpcClient, syncSamplesToApp);
      closeModal();
      notify('已保存样本编号 (raw_id)。', 'success');
    } catch (err) {
      notifyError(err instanceof Error ? err.message : String(err));
    }
  });
}
