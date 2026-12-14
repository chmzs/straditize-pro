import type { QaAggregate } from '../core/qaVerdict';
import type { DiagramData, QaSummary } from '../types/pollen';
import { calUnitLabel } from '../core/calUnit';

function esc(raw: unknown): string {
  return String(raw ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function fmtAxisVal(val: number | null | undefined): string {
  if (val == null || !Number.isFinite(val)) return '[未标定]';
  const r = Number(val.toFixed(2));
  return String(Object.is(r, -0) ? 0 : r);
}

function countAllQaFlags(summaries: QaSummary[]): {
  horizonCount: number;
  columnCount: number;
  metaCount: number;
  total: number;
} {
  let horizonCount = 0;
  let columnCount = 0;
  let metaCount = 0;

  for (const s of summaries) {
    horizonCount +=
      s.violations_over.length +
      (s.violations_under?.length ?? 0) +
      s.empty_horizons.length +
      (s.negative_depths?.length ?? 0) +
      (s.depth_anomalies?.length ?? 0) +
      (s.agedepth_out_of_range?.length ?? 0);

    const truncatedCols = Object.keys(s.flags?.FLAG_TRUNCATED?.by_column ?? {}).length;
    const collisionCols = Object.keys(s.flags?.FLAG_COLLISION?.by_column ?? {}).length;
    const exaggCols = Object.values(s.flags?.FLAG_EXAGG_RATIO?.by_column ?? {}).filter((cnt) => cnt >= 30).length;
    columnCount +=
      (s.axis_stroke_suspects?.length ?? 0) +
      truncatedCols +
      collisionCols +
      exaggCols +
      (s.zero_only_columns?.length ?? 0);

    metaCount +=
      (s.duplicate_column_names?.length ?? 0) +
      (s.suspect_summary_columns?.length ?? 0) +
      (s.unit_range_warnings?.length ?? 0);
  }

  return {
    horizonCount,
    columnCount,
    metaCount,
    total: horizonCount + columnCount + metaCount,
  };
}

export function getQaIssueTotalCount(agg: QaAggregate | null): number {
  if (!agg) return 0;
  return countAllQaFlags(agg.parts.map((p) => p.summary as unknown as QaSummary)).total;
}

export type QaHorizonSortMode = 'dev_desc' | 'dev_asc' | 'horizon';

export function qaHorizonSortLabel(mode: QaHorizonSortMode): string {
  if (mode === 'dev_desc') return '按异常 ↓';
  if (mode === 'dev_asc') return '按异常 ↑';
  return '按层位';
}

export function renderSidebarQaView(
  agg: QaAggregate | null,
  data: DiagramData,
  sortMode: QaHorizonSortMode = 'dev_desc'
): string {
  if (!agg) {
    return `
      <div style="padding: 16px 12px; text-align: center; color: var(--text-muted); font-size: 11px;">
        正在等待 Step 8 质检诊断结果…
      </div>
    `;
  }

  const summaries = agg.parts.map((p) => p.summary as unknown as QaSummary);
  const counts = countAllQaFlags(summaries);
  const cal = data.calibration;
  const axisLabel = cal?.primaryAxis === 'age' ? '年代' : '深度';
  const unitSuffix = cal?.unit ? ` ${calUnitLabel(cal)}` : '';

  // ── 1. 层位异常 ──────────────────────────────────────────────────────
  const horizonEntries: Array<{ sortDev: number; sortRow: number; html: string }> = [];
  for (const part of agg.parts) {
    const s = part.summary as unknown as QaSummary;
    const minSum = s.min_sum ?? 90;
    const maxSum = s.max_sum ?? 100 + s.tolerance;
    const roiTag = agg.parts.length > 1 ? `<span style="color: var(--text-muted);">[${esc(part.roiName)}]</span> ` : '';

    for (const v of s.violations_over) {
      horizonEntries.push({
        sortDev: Math.abs((v.sum ?? 100) - 100),
        sortRow: v.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${v.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${v.row_px != null ? 'pointer' : 'default'};">
          <span style="min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            ${roiTag}<span style="color: var(--accent-red); font-weight: 700;">高标 &gt;${maxSum}%</span> · ${axisLabel} ${fmtAxisVal(v.depth)}${esc(unitSuffix)}
          </span>
          <strong style="color: var(--accent-red); flex-shrink: 0;">${v.sum}%</strong>
        </div>
      `,
      });
    }
    for (const v of s.violations_under ?? []) {
      horizonEntries.push({
        sortDev: Math.abs((v.sum ?? 100) - 100),
        sortRow: v.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${v.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${v.row_px != null ? 'pointer' : 'default'};">
          <span style="min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            ${roiTag}<span style="color: var(--status-warning); font-weight: 700;">低标 &lt;${minSum}%</span> · ${axisLabel} ${fmtAxisVal(v.depth)}${esc(unitSuffix)}
          </span>
          <strong style="color: var(--status-warning); flex-shrink: 0;">${v.sum}%</strong>
        </div>
      `,
      });
    }
    for (const n of s.negative_depths ?? []) {
      horizonEntries.push({
        sortDev: 1000 + Math.abs(n.depth ?? 0),
        sortRow: n.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${n.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${n.row_px != null ? 'pointer' : 'default'};">
          <span>${roiTag}<span style="color: var(--accent-red); font-weight: 700;">负深度</span> · ${fmtAxisVal(n.depth)}${esc(unitSuffix)}</span>
          <span style="color: var(--text-muted); font-size: 9.5px;">&lt; 0</span>
        </div>
      `,
      });
    }
    for (const d of s.depth_anomalies ?? []) {
      const label =
        d.kind === 'close_rows'
          ? `过近层位 (Δ≤2px)`
          : d.kind === 'duplicate_depth'
          ? '重复深度'
          : '深度倒置';
      horizonEntries.push({
        sortDev: 500,
        sortRow: d.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${d.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${d.row_px != null ? 'pointer' : 'default'};">
          <span>${roiTag}<span style="color: var(--status-warning); font-weight: 700;">${label}</span></span>
          <span style="color: var(--text-muted);">${fmtAxisVal(d.depth)}${esc(unitSuffix)}</span>
        </div>
      `,
      });
    }
    for (const o of s.agedepth_out_of_range ?? []) {
      horizonEntries.push({
        sortDev: 400,
        sortRow: o.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${o.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${o.row_px != null ? 'pointer' : 'default'};">
          <span>${roiTag}<span style="color: var(--status-warning); font-weight: 700;">模型外推</span> · ${fmtAxisVal(o.depth)}${esc(unitSuffix)}</span>
          <span style="color: var(--text-muted); font-size: 9.5px;">[${fmtAxisVal(o.min_cp_depth)}~${fmtAxisVal(o.max_cp_depth)}]</span>
        </div>
      `,
      });
    }
    for (const e of s.empty_horizons) {
      horizonEntries.push({
        sortDev: 100,
        sortRow: e.row_px ?? Number.MAX_SAFE_INTEGER,
        html: `
        <div class="qa-sidebar-row qa-jump-horizon" data-row-px="${e.row_px ?? ''}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: ${e.row_px != null ? 'pointer' : 'default'};">
          <span>${roiTag}<span style="color: var(--text-muted); font-weight: 600;">空层</span> · ${axisLabel} ${fmtAxisVal(e.depth)}${esc(unitSuffix)}</span>
          <span style="color: var(--text-muted); font-size: 9.5px;">0%</span>
        </div>
      `,
      });
    }
  }
  if (sortMode === 'dev_desc') {
    horizonEntries.sort((a, b) => b.sortDev - a.sortDev || a.sortRow - b.sortRow);
  } else if (sortMode === 'dev_asc') {
    horizonEntries.sort((a, b) => a.sortDev - b.sortDev || a.sortRow - b.sortRow);
  } else {
    horizonEntries.sort((a, b) => a.sortRow - b.sortRow);
  }
  const horizonRowsHtml = horizonEntries.map((e) => e.html);

  // ── 2. 列质量异常 ────────────────────────────────────────────────────
  const colRowsHtml: string[] = [];
  const allStrokeSuspects: Array<{ colIndex: number; suggestedPx: number; colName: string }> = [];
  for (const part of agg.parts) {
    const s = part.summary as unknown as QaSummary;
    for (const ax of s.axis_stroke_suspects ?? []) {
      allStrokeSuspects.push({
        colIndex: ax.col_index,
        suggestedPx: ax.suggested_stroke_px,
        colName: ax.column,
      });
      const floorDesc =
        ax.floor_value != null ? `底噪 ${ax.floor_value}` : `底噪 +${ax.floor_px}px`;
      colRowsHtml.push(`
        <div class="qa-sidebar-row qa-jump-col" data-col-name="${esc(ax.column)}" data-col-index="${ax.col_index}"
             style="display: flex; flex-direction: column; gap: 4px; padding: 5px 6px; border-bottom: 1px solid var(--border-color); cursor: pointer;">
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 4px;">
            <span style="font-weight: 700; color: var(--status-warning);">${esc(ax.column)}</span>
            <span style="font-size: 9.5px; color: var(--text-muted);">${floorDesc} (${ax.repeat_count}/${ax.total_horizons}层)</span>
          </div>
          <div style="display: flex; justify-content: space-between; align-items: center; gap: 6px;">
            <span style="font-size: 10px; color: var(--text-secondary);">轴粗 ${ax.current_stroke_px}px → 建议 <strong>${ax.suggested_stroke_px}px</strong></span>
            <button type="button" class="ui-btn ui-btn--primary ui-btn--xs btn-apply-suggested-stroke"
                    data-col-index="${ax.col_index}" data-suggested-stroke="${ax.suggested_stroke_px}" data-col-name="${esc(ax.column)}"
                    style="font-size: 10px; padding: 2px 6px;">
              设为 ${ax.suggested_stroke_px}px
            </button>
          </div>
        </div>
      `);
    }

    const flagSpecs: Array<{ key: 'FLAG_TRUNCATED' | 'FLAG_COLLISION' | 'FLAG_EXAGG_RATIO'; label: string; color: string }> = [
      { key: 'FLAG_TRUNCATED', label: '右缘截断', color: 'var(--status-warning)' },
      { key: 'FLAG_COLLISION', label: '跨列串墨', color: 'var(--accent-red)' },
      { key: 'FLAG_EXAGG_RATIO', label: '倍率失配', color: 'var(--status-warning)' },
    ];
    for (const spec of flagSpecs) {
      const byCol = s.flags?.[spec.key]?.by_column ?? {};
      for (const [colName, cnt] of Object.entries(byCol)) {
        if (spec.key === 'FLAG_EXAGG_RATIO' && cnt < 30) continue;
        colRowsHtml.push(`
          <div class="qa-sidebar-row qa-jump-col" data-col-name="${esc(colName)}"
               style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: pointer;">
            <span><span style="color: ${spec.color}; font-weight: 700;">${spec.label}</span> · ${esc(colName)}</span>
            <span style="color: var(--text-muted); font-size: 9.5px;">${cnt} 行</span>
          </div>
        `);
      }
    }

    for (const z of s.zero_only_columns ?? []) {
      colRowsHtml.push(`
        <div class="qa-sidebar-row qa-jump-col" data-col-name="${esc(z.name)}" data-col-index="${z.col_index}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); cursor: pointer;">
          <span><span style="color: var(--text-muted); font-weight: 700;">全零死列</span> · ${esc(z.name)}</span>
          <span style="color: var(--text-muted); font-size: 9.5px;">max = 0</span>
        </div>
      `);
    }
  }

  // ── 3. 导出前提示 ────────────────────────────────────────────────────
  const metaRowsHtml: string[] = [];
  for (const part of agg.parts) {
    const s = part.summary as unknown as QaSummary;
    for (const dup of s.duplicate_column_names ?? []) {
      metaRowsHtml.push(`
        <div class="qa-sidebar-row" style="padding: 4px 6px; border-bottom: 1px solid var(--border-color); color: var(--status-warning);">
          重复列名「<strong>${esc(dup.name)}</strong>」(${dup.count} 列)，导出将重名
        </div>
      `);
    }
    for (const sumCol of s.suspect_summary_columns ?? []) {
      const canExclude = Boolean(sumCol.group_id && (sumCol.roi_id || part.roiId));
      metaRowsHtml.push(`
        <div class="qa-sidebar-row qa-jump-col" data-col-name="${esc(sumCol.name)}" data-col-index="${sumCol.col_index}"
             style="display: flex; justify-content: space-between; align-items: center; gap: 6px; padding: 4px 6px; border-bottom: 1px solid var(--border-color); color: var(--status-warning); cursor: pointer;">
          <span style="min-width: 0; overflow: hidden; text-overflow: ellipsis;">疑似汇总列「<strong>${esc(sumCol.name)}</strong>」参与了 % 求和</span>
          ${
            canExclude
              ? `<button type="button" class="ui-btn ui-btn--secondary ui-btn--xs btn-exclude-group-from-sum"
                         data-roi-id="${esc(sumCol.roi_id || part.roiId)}" data-group-id="${esc(sumCol.group_id)}" data-col-name="${esc(sumCol.name)}"
                         style="font-size: 9.5px; padding: 1px 6px; flex-shrink: 0;">不计入总和</button>`
              : ''
          }
        </div>
      `);
    }
    for (const uw of s.unit_range_warnings ?? []) {
      const msg =
        uw.kind === 'percent_too_large'
          ? `「<strong>${esc(uw.name)}</strong>」峰值 ${uw.peak} 但单位为 %，疑似忘改 Conc./Counts`
          : uw.kind === 'unit_0_1_out_of_range'
          ? `「<strong>${esc(uw.name)}</strong>」单位为 ${esc(uw.unit)} 但值域越界 (${uw.min_val}~${uw.peak})`
          : `「<strong>${esc(uw.name)}</strong>」非负单位 ${esc(uw.unit)} 出现负值 (${uw.min_val})`;
      metaRowsHtml.push(`
        <div class="qa-sidebar-row qa-jump-col" data-col-name="${esc(uw.name)}" data-col-index="${uw.col_index}"
             style="padding: 4px 6px; border-bottom: 1px solid var(--border-color); color: var(--status-warning); cursor: pointer;">
          ${msg}
        </div>
      `);
    }
  }

  const renderGroup = (
    title: string,
    count: number,
    itemsHtml: string[],
    emptyText: string,
    extraRightHtml = ''
  ): string => `
    <details ${count > 0 ? 'open' : ''} style="margin-bottom: 8px; border: 1px solid var(--border-color); border-radius: 6px; background: var(--bg-card); overflow: hidden;">
      <summary style="display: flex; justify-content: space-between; align-items: center; padding: 6px 8px; font-size: 11px; font-weight: 700; cursor: pointer; background: var(--bg-tertiary); user-select: none;">
        <span>${title}</span>
        <span style="display: inline-flex; align-items: center; gap: 6px;">
          ${extraRightHtml}
          <span style="font-size: 10px; padding: 1px 6px; border-radius: 10px; background: ${count > 0 ? 'rgba(239, 68, 68, 0.14)' : 'rgba(16, 185, 129, 0.14)'}; color: ${count > 0 ? 'var(--accent-red)' : 'var(--status-success)'};">
            ${count}
          </span>
        </span>
      </summary>
      <div style="font-size: 10.5px; max-height: 280px; overflow-y: auto;">
        ${itemsHtml.length > 0 ? itemsHtml.join('') : `<div style="padding: 8px; color: var(--text-muted); text-align: center;">${emptyText}</div>`}
      </div>
    </details>
  `;

  const sortBtnHtml =
    counts.horizonCount > 0
      ? `<button type="button" id="btn-qa-sidebar-sort" class="ui-btn ui-btn--quiet ui-btn--xs" style="font-size: 9.5px; padding: 1px 5px;" title="切换层位异常排序">${qaHorizonSortLabel(sortMode)}</button>`
      : '';
  const applyAllStrokesHtml =
    allStrokeSuspects.length >= 2
      ? `<button type="button" id="btn-qa-apply-all-strokes" class="ui-btn ui-btn--primary ui-btn--xs" data-items='${esc(JSON.stringify(allStrokeSuspects))}' style="font-size: 9.5px; padding: 1px 5px;" title="一键按建议值修正全部疑似漏墨列的轴线粗">全部修正 (${allStrokeSuspects.length})</button>`
      : '';

  return `
    <div id="qa-sidebar-list-container" style="padding: 8px; overflow-y: auto; flex: 1; min-height: 0;">
      ${renderGroup('1. 层位异常', counts.horizonCount, horizonRowsHtml, '层位总和与深度均正常', sortBtnHtml)}
      ${renderGroup('2. 列质量异常', counts.columnCount, colRowsHtml, '未发现轴粗漏墨或几何异常', applyAllStrokesHtml)}
      ${renderGroup('3. 导出前提示', counts.metaCount, metaRowsHtml, '列名与汇总口径无冲突')}
    </div>
  `;
}
