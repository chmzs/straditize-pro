import type { DiagramData } from '../../types/pollen';
import type { OcrLabelEntry, OcrRecognitionResult } from './types';

/**
 * 为单列查找已匹配的 OCR 标签：
 * 1. 优先按后端或已绑定的 `associated_column_id` / `associated_column_index` 精确匹配；
 * 2. 仅当标签尚未归属任何列时，才允许按 `anchor_x ∈ [startX, endX)` 落列兜底，
 *    防止未识别列抢占相邻列已配对标签造成重复填表或连锁错位。
 */
export function findMatchedLabelForColumn(
  labels: OcrLabelEntry[],
  col: { id?: string; startX: number; endX: number },
  colIndex: number
): OcrLabelEntry | undefined {
  const colId = col.id || `taxa_${colIndex}`;
  return (
    labels.find((l) => l.associated_column_id === colId || l.associated_column_index === colIndex) ||
    labels.find(
      (l) =>
        !l.associated_column_id &&
        l.associated_column_index == null &&
        l.anchor_x >= col.startX &&
        l.anchor_x < col.endX
    )
  );
}

export class OcrReviewTable {
  private container: HTMLElement;
  private diagramData: DiagramData;
  private ocrResult: OcrRecognitionResult | null = null;
  private onHoverColumn?: (colId: string | null) => void;

  constructor(
    container: HTMLElement,
    diagramData: DiagramData,
    onHoverColumn?: (colId: string | null) => void
  ) {
    this.container = container;
    this.diagramData = diagramData;
    this.onHoverColumn = onHoverColumn;
  }

  public setDiagramData(data: DiagramData): void {
    this.diagramData = data;
    this.renderSummaryTable();
    this.updateStats();
  }

  public setOcrResult(res: OcrRecognitionResult | null): void {
    this.ocrResult = res;
    this.renderSummaryTable();
    this.updateStats();
  }

  public getOcrResult(): OcrRecognitionResult | null {
    return this.ocrResult;
  }

  /**
   * 数「没有任何标签的列」——按**表格真实呈现**的口径。
   *
   * 判据与 `renderSummaryTable` 完全一致（先看 `associated_column_id` /
   * `associated_column_index`，再按 `anchor_x` 落列兜底）。用它而不是后端的
   * `reconciliation.columns_without_label`：后者只反映后端自己那套严格配对，
   * 而用户看到的是表格；两者在真实图版上数字不同（后端说 1 列，表格实际 2 列）。
   * 提示里报的数字必须与用户能数到的行数一致，否则提示本身就是新的误导。
   */
  public countColumnsWithoutLabel(): number {
    const cols = this.diagramData.columns || [];
    const labels = this.ocrResult ? this.ocrResult.labels : [];
    if (labels.length === 0) return 0;
    let count = 0;
    cols.forEach((col, cIdx) => {
      const matched = findMatchedLabelForColumn(labels, col, cIdx);
      if (!matched) count += 1;
    });
    return count;
  }

  public renderSummaryTable(): void {
    const tbody = this.container.querySelector('#ocr-summary-tbody');
    if (!tbody) return;

    tbody.innerHTML = '';

    const cols = this.diagramData.columns;
    if (!cols || cols.length === 0) {
      tbody.innerHTML = `
        <tr>
          <td colspan="6" style="text-align: center; color: var(--status-warning); padding: 28px; line-height: 1.6;">
            <strong>当前图谱尚未切分属种列</strong><br>
            <span style="font-size: 11px; color: var(--text-muted);">
              列是在完成数据有效区 (ROI) 确认后分列产生的。<br>
              请先在主界面 S3 阶段完成分列（自动生成 col01, col02... 编号列），随后再使用 OCR 自动匹配列名。
            </span>
          </td>
        </tr>
      `;
      return;
    }

    const labels = this.ocrResult ? this.ocrResult.labels : [];

    cols.forEach((col, cIdx) => {
      const colId = col.id || `taxa_${cIdx}`;
      const matchedLabel = findMatchedLabelForColumn(labels, col, cIdx);
      if (matchedLabel && !matchedLabel.associated_column_id) {
        matchedLabel.associated_column_id = colId;
        matchedLabel.associated_column_index = cIdx;
      }

      const tr = document.createElement('tr');
      tr.id = `table-row-col-${colId}`;
      tr.addEventListener('mouseenter', () => this.onHoverColumn?.(colId));
      tr.addEventListener('mouseleave', () => this.onHoverColumn?.(null));

      const rawText = matchedLabel ? matchedLabel.ocr_text : '--';
      const suggName = matchedLabel ? (matchedLabel.user_override_name || matchedLabel.suggested_name) : col.name;
      const groupText = matchedLabel ? matchedLabel.group : (this.ocrResult ? '未分类' : '待匹配');
      const status = matchedLabel ? matchedLabel.status : (this.ocrResult ? 'unrecognized' : 'pending');
      const isAccepted = matchedLabel ? matchedLabel.accepted : false;

      let statusBadge = '<span style="color:var(--text-muted);font-weight:600;">待识别</span>';
      if (status === 'auto') {
        statusBadge = '<span style="color:var(--status-success);font-weight:600;">自动</span>';
      } else if (status === 'confirm') {
        statusBadge = '<span style="color:var(--status-warning);font-weight:600;">待确认</span>';
      } else if (status === 'unrecognized') {
        statusBadge = '<span style="color:var(--text-muted);font-weight:600;">手动</span>';
      }

      tr.innerHTML = `
        <td style="text-align: center;">${statusBadge}</td>
        <td style="font-size: 11px;">
          <strong style="color: var(--accent-blue);">Col ${cIdx + 1} (${col.name})</strong>
          <span style="color: var(--text-muted); font-size: 9.5px; margin-left: 4px;">X:${Math.round(col.startX)}</span>
        </td>
        <td style="font-family: var(--font-mono); color: var(--text-primary); font-size: 11px;">${rawText}</td>
        <td>
          <input type="text" class="ocr-edit-input" data-col-id="${colId}" value="${suggName}" placeholder="${col.name}" />
        </td>
        <td style="color: var(--text-muted); font-size: 10.5px;">${groupText}</td>
        <td style="text-align: center;">
          <label style="display: inline-flex; align-items: center; gap: 4px; font-size: 11px; cursor: pointer;">
            <input type="checkbox" class="ocr-accept-chk" data-col-id="${colId}" ${isAccepted || (matchedLabel && isAccepted) ? 'checked' : ''} ${!matchedLabel ? 'disabled' : ''} />
            <span style="color: ${isAccepted ? 'var(--status-success)' : 'var(--text-muted)'}; font-weight:600;">采纳</span>
          </label>
        </td>
      `;

      const input = tr.querySelector('.ocr-edit-input') as HTMLInputElement | null;
      const chk = tr.querySelector('.ocr-accept-chk') as HTMLInputElement | null;

      input?.addEventListener('input', () => {
        if (matchedLabel) {
          matchedLabel.user_override_name = input.value;
        }
        if (chk && input.value.trim()) {
          chk.disabled = false;
          chk.checked = true;
          const span = chk.parentElement?.querySelector('span');
          if (span) span.style.color = 'var(--accent-green, #059669)';
        }
      });

      chk?.addEventListener('change', () => {
        if (matchedLabel) {
          matchedLabel.accepted = chk.checked;
        }
        const span = chk.parentElement?.querySelector('span');
        if (span) span.style.color = chk.checked ? 'var(--accent-green, #059669)' : 'var(--text-muted)';
      });

      tbody.appendChild(tr);
    });
  }

  public handleBatchAccept(accept: boolean): void {
    if (!this.ocrResult) return;
    this.ocrResult.labels.forEach((l) => {
      if (l.associated_column_id || l.associated_column_index != null) {
        l.accepted = accept;
      }
    });
    this.container.querySelectorAll('.ocr-accept-chk').forEach((el) => {
      const chk = el as HTMLInputElement;
      if (chk.disabled) return;
      chk.checked = accept;
      const span = chk.parentElement?.querySelector('span');
      if (span) span.style.color = accept ? 'var(--status-success)' : 'var(--text-muted)';
    });
  }

  public updateStats(): void {
    const setVal = (id: string, val: string | number) => {
      const el = this.container.querySelector(id);
      if (el) el.textContent = String(val);
    };
    if (this.ocrResult) {
      const s = this.ocrResult.summary;
      setVal('#ocr-stat-total', s.total);
      setVal('#ocr-stat-auto', s.auto);
      setVal('#ocr-stat-confirm', s.confirm);
      setVal('#ocr-stat-unrec', s.unrecognized);
    } else {
      setVal('#ocr-stat-total', this.diagramData.columns.length);
      setVal('#ocr-stat-auto', 0);
      setVal('#ocr-stat-confirm', 0);
      setVal('#ocr-stat-unrec', this.diagramData.columns.length);
    }
  }

  public getConfirmedLabels(): Array<{ associated_column_id: string; suggested_name: string; ocr_text: string }> {
    const confirmed: Array<{ associated_column_id: string; suggested_name: string; ocr_text: string }> = [];

    this.container.querySelectorAll('#ocr-summary-tbody tr').forEach((tr) => {
      const chk = tr.querySelector('.ocr-accept-chk') as HTMLInputElement | null;
      const inp = tr.querySelector('.ocr-edit-input') as HTMLInputElement | null;
      if (chk && chk.checked && inp && inp.value.trim()) {
        const colId = inp.getAttribute('data-col-id') || '';
        confirmed.push({
          associated_column_id: colId,
          suggested_name: inp.value.trim(),
          ocr_text: inp.value.trim(),
        });
      }
    });

    return confirmed;
  }
}
