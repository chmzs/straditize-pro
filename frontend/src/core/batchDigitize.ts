import type { ControlPoint, TaxaColumn } from '../types/pollen';

export interface BatchDigitizeItemResult {
  points: ControlPoint[];
  curvePoints?: Array<{ x: number; y: number }>;
  brokenRows: number;
  ambiguousRows: number;
}

export interface BatchDigitizeOptions {
  columns: TaxaColumn[];
  digitizeOne: (taxaId: string) => Promise<BatchDigitizeItemResult>;
  onProgress?: (completed: number, total: number, colName: string) => void;
  onColumnDone?: (col: TaxaColumn, res: BatchDigitizeItemResult) => void;
  signal?: { aborted: boolean };
  showBanner?: boolean;
}

export interface BatchDigitizeSummary {
  completed: number;
  total: number;
  aborted: boolean;
  brokenRows: number;
  ambiguousRows: number;
}

interface ProgressBanner {
  update: (completed: number, total: number, colName: string) => void;
  close: () => void;
}

function createProgressBanner(onCancel: () => void): ProgressBanner | null {
  if (typeof document === 'undefined' || !document.body) return null;
  const existing = document.getElementById('batch-digitize-progress');
  if (existing) existing.remove();

  const host = document.createElement('div');
  host.id = 'batch-digitize-progress';
  host.style.cssText =
    'position:fixed;bottom:52px;right:18px;z-index:9999;min-width:260px;' +
    'background:var(--bg-card);color:var(--text-primary);' +
    'border:1px solid var(--border-color);border-radius:8px;' +
    'padding:10px 12px;box-shadow:var(--shadow-lg);font-size:12px;';
  host.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;">
      <span id="batch-digitize-label" style="font-weight:600;">准备数字化...</span>
      <button id="btn-cancel-batch-digitize" type="button" class="ui-btn ui-btn--quiet ui-btn--xs" style="font-size:11px;padding:2px 8px;">取消</button>
    </div>
    <div style="height:5px;border-radius:999px;background:var(--bg-tertiary);overflow:hidden;">
      <div id="batch-digitize-bar" style="height:100%;width:0%;background:var(--accent-blue);transition:width .12s ease;"></div>
    </div>
  `;
  document.body.appendChild(host);

  const labelEl = host.querySelector('#batch-digitize-label');
  const barEl = host.querySelector('#batch-digitize-bar') as HTMLElement | null;
  const cancelBtn = host.querySelector('#btn-cancel-batch-digitize') as HTMLButtonElement | null;
  cancelBtn?.addEventListener('click', () => {
    if (cancelBtn) {
      cancelBtn.disabled = true;
      cancelBtn.textContent = '正在中止...';
    }
    onCancel();
  });

  return {
    update(completed: number, total: number, colName: string) {
      if (labelEl) {
        labelEl.textContent = `正在数字化 ${completed}/${total}：${colName}`;
      }
      if (barEl && total > 0) {
        barEl.style.width = `${Math.round((completed / total) * 100)}%`;
      }
    },
    close() {
      host.remove();
    },
  };
}

/**
 * 逐列执行数字化取数，实时回报进度并支持随时中止（已完成列保持有效）。
 */
export async function runBatchDigitize(options: BatchDigitizeOptions): Promise<BatchDigitizeSummary> {
  const { columns, digitizeOne, onProgress, onColumnDone, showBanner = true } = options;
  const signal = options.signal ?? { aborted: false };
  const total = columns.length;
  let completed = 0;
  let brokenRows = 0;
  let ambiguousRows = 0;

  const banner = showBanner
    ? createProgressBanner(() => {
        signal.aborted = true;
      })
    : null;

  try {
    for (const col of columns) {
      if (signal.aborted) break;
      banner?.update(completed, total, col.name || col.id);
      onProgress?.(completed, total, col.name || col.id);

      const res = await digitizeOne(col.id);
      col.controlPoints = res.points;
      if (res.curvePoints && res.curvePoints.length > 0) {
        col.curvePoints = res.curvePoints;
      }
      brokenRows += res.brokenRows || 0;
      ambiguousRows += res.ambiguousRows || 0;
      completed += 1;
      onColumnDone?.(col, res);
      banner?.update(completed, total, col.name || col.id);
      onProgress?.(completed, total, col.name || col.id);
    }
  } finally {
    banner?.close();
  }

  return {
    completed,
    total,
    aborted: signal.aborted && completed < total,
    brokenRows,
    ambiguousRows,
  };
}
