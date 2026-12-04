import { DiagramData } from '../../types/pollen';
import { StepContext } from './_registry';
import { t } from '../../i18n';
import { notifyError } from '../../ui/feedback';
import { renderSplitLostXTicksNotice } from './XTicksDroppedNotice';
import { renderSplitSuspectNotice } from './SuspectBlockNotice';
import { renderResetButton } from '../../ui/resetButton';
import { showConfirmDialog } from '../../ui/confirm';

export const step = 4;
export const title = '4. 自动分列与属种命名';

export interface LabelReconciliation {
  columns_without_label: string[];
  labels_without_column: string[];
  ambiguous: string[];
  matched: boolean;
  assigned: Record<string, string>; // label_id -> col_id
}

let latestReconciliation: LabelReconciliation | null = null;
let splitConfirmed = false;

export function setLatestReconciliation(recon: LabelReconciliation | null): void {
  latestReconciliation = recon;
}

export function setSplitConfirmed(confirmed: boolean): void {
  splitConfirmed = confirmed;
}

export function isSplitConfirmed(): boolean {
  return splitConfirmed;
}

export function render(data: DiagramData): string {
  const columns = data.columns || [];
  const activeCol = columns.find((c) => c.id === data.activeTaxaId) || columns[0];
  const activeColId = activeCol ? activeCol.id : 'none';

  const recon: LabelReconciliation = latestReconciliation || {
    columns_without_label: columns.map((c) => c.id),
    labels_without_column: [],
    ambiguous: [],
    matched: false,
    assigned: {},
  };

  const assignPairs = Object.entries(recon.assigned || {}).map(([lbl, col]) => `${lbl}=${col}`);
  const assignGrammar = `[${assignPairs.join(',')}]`;
  const withoutLabelGrammar = `[${(recon.columns_without_label || []).join(',')}]`;
  const withoutColumnGrammar = `[${(recon.labels_without_column || []).join(',')}]`;

  // 分列正是把列边界改掉的那一步，所以「原来的标定被清空」必须在这里就报出来，
  // 而不是等用户走到步骤 6 才发现读数不见了。纯函数渲染：没有丢弃列时是空串。
  const lostTicksNotice = renderSplitLostXTicksNotice(columns);
  // 分列正是产生色块标记的那一步（P1 suspect_block），必须在这一步就报出来。
  const suspectNotice = renderSplitSuspectNotice(columns);

  const hasCols = columns.length > 0;
  // 老工程（从步骤 5+ 退回或加载已有非默认命名列）视为已确认；新分列/增删改列后需显式点击「确认分列」落地。
  const effectiveConfirmed = hasCols && splitConfirmed;

  return `
    <div class="step-panel" data-step="4"
         data-label-assign="${assignPairs.join(',')}"
         data-without-label="${recon.columns_without_label.join(',')}"
         data-without-column="${recon.labels_without_column.join(',')}"
         data-lost-x-ticks="${lostTicksNotice ? 'true' : 'false'}"
         data-split-confirmed="${effectiveConfirmed ? 'true' : 'false'}"
         data-highlight-col="${activeColId}">
      <div class="step-title">${t('step4.title')}</div>
      <div class="step-desc">
        ${t('step4.desc')}
      </div>

      ${suspectNotice}
      ${lostTicksNotice}

      <!-- 1. 开始分列 + 2. 确认分列 -->
      <div style="display: flex; gap: 6px; margin-bottom: 6px;">
        <button id="btn-start-split" class="ui-btn ui-btn--secondary" style="flex: 1; font-size: 11px; padding: 6px;" title="基于当前有效区自动切分属种垂直基线">
          ${hasCols ? '重新开始分列' : '开始分列'}
        </button>
        <button id="btn-confirm-split" class="ui-btn ${effectiveConfirmed ? 'ui-btn--secondary' : 'ui-btn--primary'}" style="flex: 1; font-size: 11px; padding: 6px; font-weight: 600;" ${hasCols ? '' : 'disabled'} title="将当前调整好的列边界同步落地并解锁 OCR 与下一步">
          ${effectiveConfirmed ? '✓ 已确认分列' : '确认分列'}
        </button>
      </div>

      <!-- 3. 扫描匹配 taxa 名（仅确认分列后可用） -->
      <div style="display: flex; gap: 6px; margin-bottom: 6px;">
        <button id="btn-trigger-ocr" class="ui-btn ui-btn--secondary" style="flex: 1; font-size: 11px; padding: 5px;" ${effectiveConfirmed ? '' : 'disabled'} title="${effectiveConfirmed ? t('step4.ocrDesc') : '请先点击「确认分列」应用列划分后再执行 OCR 扫描'}">
          扫描匹配 taxa 名
        </button>
      </div>

      <!-- 对账清单与逐列说明：默认折叠成一行摘要。
           侧栏的主要职责是让用户浏览属种表格，这三个常驻区块会把表格挤到只剩
           几行（用户实测反馈"表格浏览留着这么小的空间"）。 -->
      <details class="inspector-section" style="margin-bottom: 6px; padding: 3px 8px; background: var(--bg-tertiary); border: 1px solid var(--border-color); border-radius: 4px;">
        <summary style="font-size: 10px; font-weight: 600; color: var(--text-secondary); cursor: pointer; list-style: none; display: flex; align-items: center; gap: 4px;">
          <span style="flex-shrink: 0;">${t('step4.reconTitle')}</span>
          <span style="color: ${recon.columns_without_label.length > 0 || recon.labels_without_column.length > 0 ? 'var(--status-warning)' : 'var(--text-muted)'}; font-weight: 400; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            ${recon.columns_without_label.length > 0 || recon.labels_without_column.length > 0 ? '有未配对项，点击展开' : '全部已配对'}
          </span>
        </summary>
        <div id="naming-recon-box" class="info-kv-box" style="line-height: 1.5; font-family: monospace; font-size: 9.5px; padding: 4px 0 2px 0;">
          <div>• 配对列表: <span id="lbl-assign" style="color: var(--accent-blue); font-weight: 600;">${assignGrammar}</span></div>
          <div>• 缺标签列: <span id="lbl-without-label" style="color: ${recon.columns_without_label.length > 0 ? 'var(--status-warning)' : 'inherit'}; font-weight: 600;">${withoutLabelGrammar}</span></div>
          <div>• 列外标签: <span id="lbl-without-column" style="color: ${recon.labels_without_column.length > 0 ? 'var(--accent-red)' : 'inherit'}; font-weight: 600;">${withoutColumnGrammar}</span></div>
          <div>• 跨界/歧义: <span>[${recon.ambiguous.join(',')}]</span></div>
          <div style="margin-top: 4px; color: var(--text-muted);">${t('step4.sequentialTitle')} ${t('step4.selectedCol')} <strong id="naming-sequential-highlight" style="color: var(--accent-green);">${activeColId}</strong> — ${t('step4.sequentialDesc')}</div>
        </div>
      </details>

      <!-- 5. 进入干扰清理(步骤 5) -->
      <button id="btn-apply-naming-next" class="ui-btn ui-btn--primary" style="width: 100%; padding: 8px 12px; font-size: 12px; font-weight: 600;" ${effectiveConfirmed ? '' : 'disabled'} title="${effectiveConfirmed ? '推进到步骤 5：干扰清理' : '请先点击「确认分列」应用列划分'}">
        进入干扰清理(步骤 5)
      </button>

      <!-- 4. 重置步骤4（清空所有分列，不自动重建） -->
      <div style="display: flex; justify-content: center; margin-top: 8px;">
        ${renderResetButton({
          id: 'btn-reset-step4-split',
          title: '清空当前所有已切分的属种分列线，不自动重建',
          label: '重置步骤4',
        })}
      </div>
    </div>
  `;
}

export function mount(root: HTMLElement, ctx: StepContext): void {
  root.querySelector('#btn-start-split')?.addEventListener('click', async () => {
    if (ctx.onRedetectColumns) {
      splitConfirmed = false;
      await ctx.onRedetectColumns();
    }
  });

  root.querySelector('#btn-confirm-split')?.addEventListener('click', async () => {
    if (ctx.onConfirmSplitColumns) {
      await ctx.onConfirmSplitColumns();
    } else {
      splitConfirmed = true;
      ctx.onDataChange();
    }
  });

  root.querySelector('#btn-trigger-ocr')?.addEventListener('click', () => {
    if (!splitConfirmed) {
      notifyError('请先点击「确认分列」应用列划分，再执行 OCR 扫描。');
      return;
    }
    if (ctx.onOpenOcrReviewModal) {
      ctx.onOpenOcrReviewModal();
      return;
    }
    notifyError('请使用顶栏【OCR】按钮框选并识别图谱顶部标签。');
  });

  root.querySelector('#btn-apply-naming-next')?.addEventListener('click', () => {
    if (!splitConfirmed) {
      notifyError('请先点击「确认分列」应用列划分，再进入干扰清理。');
      return;
    }
    ctx.onAdvanceWorkflowStage?.(5);
  });

  root.querySelector('#btn-reset-step4-split')?.addEventListener('click', async () => {
    if (
      !(await showConfirmDialog(
        '重置分列',
        '确定清空当前所有属种列吗？已有的列边界与命名将被清空，之后可重新点击「开始分列」。',
        { destructive: true }
      ))
    ) {
      return;
    }
    splitConfirmed = false;
    if (ctx.onClearAllColumns) {
      await ctx.onClearAllColumns();
    }
  });
}
