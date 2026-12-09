import type { DiagramData } from '../../types/pollen';
import type { OcrLabelEntry, OcrRecognitionResult } from './types';

const DEFAULT_COL_PLACEHOLDER_RE = /^(col|taxa_?)\d+$/i;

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
        !l.unassigned_by_user &&
        !l.associated_column_id &&
        l.associated_column_index == null &&
        l.anchor_x >= col.startX &&
        l.anchor_x < col.endX
    )
  );
}

/**
 * 解析批量粘贴的属种列名文本（支持换行、中英文逗号、分号、制表符分隔，自动剥离 `1. ` / `1) ` / `- ` 序号）。
 */
export function parseBatchTaxonNames(rawText: string): string[] {
  if (!rawText) return [];
  return rawText
    .split(/[\r\n,，;；\t]+/)
    .map((item) => item.replace(/^\s*(?:\(?\d+\)?[.)、:]|[-•*])\s+/, '').trim())
    .filter((item) => item.length > 0);
}

/**
 * 在指定列索引子集 `targetIndices` 内将已绑定的标签整体上移（-1）或下移（+1）1 格。
 *
 * - 当用户勾选了多行时，`targetIndices` 仅为勾选行的有序索引（例如 `[4, 5, 6, 7]`），
 *   移位完全限定在所选行内，未勾选的前后行不受影响；
 * - 当用户未勾选行而直接点击某行的 `↑/↓` 时，`targetIndices` 为从该行到最后一列，
 *   实现“从此处起整体顺移 1 格”。
 */
export function shiftColumnAssignments(
  labels: OcrLabelEntry[],
  columns: Array<{ id?: string; name?: string; startX: number; endX: number }>,
  targetIndices: number[],
  direction: 1 | -1
): boolean {
  const cleanIndices = Array.from(
    new Set(targetIndices.filter((i) => Number.isInteger(i) && i >= 0 && i < columns.length))
  ).sort((a, b) => a - b);
  if (cleanIndices.length === 0) return false;

  const slotLabels: Array<OcrLabelEntry | null> = cleanIndices.map((colIdx) => {
    const col = columns[colIdx];
    const lbl = findMatchedLabelForColumn(labels, col, colIdx);
    return lbl ?? null;
  });

  if (slotLabels.every((l) => l === null)) return false;

  const bindToCol = (lbl: OcrLabelEntry | null, colIdx: number) => {
    if (!lbl) return;
    const col = columns[colIdx];
    const colId = col.id || `taxa_${colIdx}`;
    lbl.unassigned_by_user = false;
    lbl.associated_column_id = colId;
    lbl.associated_column_index = colIdx;
    lbl.associated_column_name = col.name || colId;
  };

  const unbindLabel = (lbl: OcrLabelEntry | null) => {
    if (!lbl) return;
    lbl.unassigned_by_user = true;
    lbl.associated_column_id = null;
    lbl.associated_column_index = null;
    lbl.associated_column_name = null;
    lbl.accepted = false;
  };

  if (direction === 1) {
    // 末位溢出解除归属，其余顺移至下一个目标槽位
    unbindLabel(slotLabels[slotLabels.length - 1]);
    for (let k = slotLabels.length - 1; k >= 1; k--) {
      bindToCol(slotLabels[k - 1], cleanIndices[k]);
    }
  } else {
    // 首位溢出解除归属，其余顺移至前一个目标槽位
    unbindLabel(slotLabels[0]);
    for (let k = 0; k < slotLabels.length - 1; k++) {
      bindToCol(slotLabels[k + 1], cleanIndices[k]);
    }
  }
  return true;
}

/**
 * 收集当前表格中需要持久化进用户自定义词典的学名：
 * - 状态为 `unrecognized`（不在内置词典，如 Myricaria / Arenaria / Rhodiola / Triletes）
 * - 或用户手动修改/补填了有效属种名（排除 `col01` 等默认编号占位符）。
 */
export function collectNewCustomTaxaEntries(
  labels: OcrLabelEntry[],
  columns: Array<{ id?: string; name?: string; startX: number; endX: number }>,
  selectedColIds?: ReadonlySet<string>
): Array<{ zh_name: string; latin_name: string; group: string }> {
  const seen = new Set<string>();
  const entries: Array<{ zh_name: string; latin_name: string; group: string }> = [];

  columns.forEach((col, cIdx) => {
    const colId = col.id || `taxa_${cIdx}`;
    if (selectedColIds && !selectedColIds.has(colId)) return;
    const matched = findMatchedLabelForColumn(labels, col, cIdx);
    if (!matched) return;
    const effectiveName = String(matched.user_override_name || matched.suggested_name || '').trim();
    if (!effectiveName || DEFAULT_COL_PLACEHOLDER_RE.test(effectiveName)) return;

    const isModified =
      Boolean(matched.user_override_name) &&
      matched.user_override_name!.trim() !== String(matched.suggested_name || '').trim();
    if (!selectedColIds && matched.status !== 'unrecognized' && !isModified) return;

    const key = effectiveName.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);

    const zhName = String(matched.suggested_zh || '').trim() || effectiveName;
    const group =
      matched.group && matched.group !== '未分类 (Unassigned)' && matched.group !== '未分类'
        ? matched.group
        : '用户自定义 (User Custom)';
    entries.push({
      zh_name: zhName,
      latin_name: effectiveName,
      group,
    });
  });

  return entries;
}

export interface OcrSessionCache {
  signature: string;
  cropBounds: { x0: number; y0: number; x1: number; y1: number };
  angle: number;
  ocrResult: OcrRecognitionResult | null;
}

/**
 * 生成当前图谱与分列结构的缓存指纹（只绑定底图尺寸与列边界，不绑定列名，
 * 以便应用列名或手改后重开仍能命中上次审核结果；切图或重分列时自动失效）。
 */
export function computeOcrCacheSignature(data: {
  imageWidth?: number;
  imageHeight?: number;
  columns?: Array<{ id?: string; startX: number; endX: number }>;
}): string {
  const colsSig = (data.columns || [])
    .map((c, i) => `${c.id || `taxa_${i}`}:${Math.round(c.startX)}:${Math.round(c.endX)}`)
    .join(',');
  return `${data.imageWidth || 0}x${data.imageHeight || 0}|${colsSig}`;
}

export class OcrReviewTable {
  private container: HTMLElement;
  private diagramData: DiagramData;
  private ocrResult: OcrRecognitionResult | null = null;
  private onHoverColumn?: (colId: string | null) => void;
  private onTableChanged?: () => void;
  private onRescanColumn?: (colId: string, colIndex: number) => void;
  private onSaveRowToDict?: (colId: string, colIndex: number) => void;
  private selectedRowColIds = new Set<string>();

  constructor(
    container: HTMLElement,
    diagramData: DiagramData,
    onHoverColumn?: (colId: string | null) => void,
    options?: {
      onTableChanged?: () => void;
      onRescanColumn?: (colId: string, colIndex: number) => void;
      onSaveRowToDict?: (colId: string, colIndex: number) => void;
    }
  ) {
    this.container = container;
    this.diagramData = diagramData;
    this.onHoverColumn = onHoverColumn;
    this.onTableChanged = options?.onTableChanged;
    this.onRescanColumn = options?.onRescanColumn;
    this.onSaveRowToDict = options?.onSaveRowToDict;
  }

  public setDiagramData(data: DiagramData): void {
    this.diagramData = data;
    this.renderSummaryTable();
    this.updateStats();
  }

  public setOcrResult(res: OcrRecognitionResult | null): void {
    this.ocrResult = res;
    this.selectedRowColIds.clear();
    this.renderSummaryTable();
    this.updateStats();
  }

  public getOcrResult(): OcrRecognitionResult | null {
    return this.ocrResult;
  }

  public getSelectedRowCount(): number {
    return this.selectedRowColIds.size;
  }

  public clearRowSelection(): void {
    this.selectedRowColIds.clear();
    this.renderSummaryTable();
  }

  private ensureOcrResultShell(): OcrRecognitionResult {
    if (!this.ocrResult) {
      this.ocrResult = {
        labels: [],
        label_row_bbox: [0, 0, 0, 0],
        label_row_image: '',
        summary: {
          total: this.diagramData.columns.length,
          auto: 0,
          confirm: 0,
          unrecognized: this.diagramData.columns.length,
        },
      };
    }
    return this.ocrResult;
  }

  private upsertManualLabel(colId: string, colIndex: number, name: string): OcrLabelEntry {
    const res = this.ensureOcrResultShell();
    const col = this.diagramData.columns[colIndex];
    const existing = findMatchedLabelForColumn(res.labels, col, colIndex);
    if (existing) {
      existing.user_override_name = name;
      existing.accepted = Boolean(name.trim());
      return existing;
    }
    const created: OcrLabelEntry = {
      id: `manual_${colId}_${Date.now()}`,
      ocr_text: '--',
      suggested_name: name,
      suggested_zh: '',
      group: '用户自定义 (User Custom)',
      confidence: 1.0,
      status: 'unrecognized',
      bbox: [],
      anchor_x: col.startX + Math.max(1, (col.endX - col.startX) * 0.2),
      anchor_y: 0,
      associated_column_id: colId,
      associated_column_index: colIndex,
      associated_column_name: col.name,
      user_override_name: name,
      accepted: Boolean(name.trim()),
    };
    res.labels.push(created);
    return created;
  }

  /**
   * 移动行配对：
   * - 若已勾选 ≥1 行，仅在勾选行之间移动；
   * - 若未勾选任何行且传入了 `anchorColIndex`，则从该行到末尾整体顺移 1 格。
   */
  public shiftRows(direction: 1 | -1, anchorColIndex?: number): boolean {
    const cols = this.diagramData.columns || [];
    if (cols.length === 0) return false;
    const res = this.ensureOcrResultShell();

    let targetIndices: number[] = [];
    if (this.selectedRowColIds.size > 0) {
      cols.forEach((col, idx) => {
        const cid = col.id || `taxa_${idx}`;
        if (this.selectedRowColIds.has(cid)) {
          targetIndices.push(idx);
        }
      });
    } else if (typeof anchorColIndex === 'number' && anchorColIndex >= 0 && anchorColIndex < cols.length) {
      for (let i = anchorColIndex; i < cols.length; i++) {
        targetIndices.push(i);
      }
    }

    if (targetIndices.length < 2) return false;
    const changed = shiftColumnAssignments(res.labels, cols, targetIndices, direction);
    if (!changed) return false;

    this.recomputeSummaryCounts();
    this.renderSummaryTable();
    this.updateStats();
    this.onTableChanged?.();
    return true;
  }

  /**
   * 批量粘贴属种名并按列序写入表格（自动启用并勾选「采纳」）。
   */
  public applyBatchNames(
    names: string[],
    options?: { startIndex?: number; onlyEmpty?: boolean }
  ): number {
    const cols = this.diagramData.columns || [];
    if (cols.length === 0 || names.length === 0) return 0;

    const res = this.ensureOcrResultShell();
    const startIdx = Math.max(0, options?.startIndex ?? 0);
    const onlyEmpty = Boolean(options?.onlyEmpty);
    let applied = 0;

    if (onlyEmpty) {
      let nameCursor = 0;
      for (let cIdx = startIdx; cIdx < cols.length && nameCursor < names.length; cIdx++) {
        const col = cols[cIdx];
        const colId = col.id || `taxa_${cIdx}`;
        const existing = findMatchedLabelForColumn(res.labels, col, cIdx);
        const existingName = existing ? String(existing.user_override_name || existing.suggested_name || '').trim() : '';
        if (existing && existingName && !DEFAULT_COL_PLACEHOLDER_RE.test(existingName)) {
          continue;
        }
        const entry = this.upsertManualLabel(colId, cIdx, names[nameCursor]);
        entry.accepted = true;
        nameCursor += 1;
        applied += 1;
      }
    } else {
      for (let k = 0; k < names.length && startIdx + k < cols.length; k++) {
        const cIdx = startIdx + k;
        const col = cols[cIdx];
        const colId = col.id || `taxa_${cIdx}`;
        const entry = this.upsertManualLabel(colId, cIdx, names[k]);
        entry.accepted = true;
        applied += 1;
      }
    }

    if (applied > 0) {
      this.recomputeSummaryCounts();
      this.renderSummaryTable();
      this.updateStats();
      this.onTableChanged?.();
    }
    return applied;
  }

  /**
   * 用单列局部重识返回的新标签替换该列当前结果。
   */
  public replaceColumnLabel(colId: string, colIndex: number, newLabel: OcrLabelEntry | null): void {
    const res = this.ensureOcrResultShell();
    const col = this.diagramData.columns[colIndex];
    if (!col) return;

    const old = findMatchedLabelForColumn(res.labels, col, colIndex);
    if (old) {
      old.associated_column_id = null;
      old.associated_column_index = null;
      old.associated_column_name = null;
      res.labels = res.labels.filter((l) => l !== old);
    }

    if (newLabel) {
      newLabel.associated_column_id = colId;
      newLabel.associated_column_index = colIndex;
      newLabel.associated_column_name = col.name;
      newLabel.user_override_name = newLabel.suggested_name;
      newLabel.accepted = newLabel.status !== 'unrecognized';
      res.labels.push(newLabel);
    }

    this.recomputeSummaryCounts();
    this.renderSummaryTable();
    this.updateStats();
    this.onTableChanged?.();
  }

  /**
   * 收集当前表中待入词典的新/未收录学名；默认仅收集用户勾选行（防全量污染词典）。
   */
  public getCustomTaxaCandidates(
    onlySelected: boolean = true
  ): Array<{ zh_name: string; latin_name: string; group: string }> {
    if (!this.ocrResult) return [];
    if (onlySelected) {
      if (this.selectedRowColIds.size === 0) return [];
      return collectNewCustomTaxaEntries(
        this.ocrResult.labels,
        this.diagramData.columns || [],
        this.selectedRowColIds
      );
    }
    return collectNewCustomTaxaEntries(this.ocrResult.labels, this.diagramData.columns || []);
  }

  /**
   * 收集指定单列的待入词典学名（供行内「+词典」按钮单独收录）。
   */
  public getCustomTaxaCandidateForColumn(
    colId: string,
    colIndex: number
  ): Array<{ zh_name: string; latin_name: string; group: string }> {
    if (!this.ocrResult) return [];
    const cols = this.diagramData.columns || [];
    const col = cols[colIndex] || cols.find((c) => c.id === colId);
    if (!col) return [];
    const resolvedId = col.id || `taxa_${colIndex}`;
    return collectNewCustomTaxaEntries(
      this.ocrResult.labels,
      cols,
      new Set<string>([resolvedId])
    );
  }

  /**
   * 存入词典后，把当前表格里匹配到的学名立即由红（未识别）转绿（自动采纳）。
   */
  public markTaxaAsRecognized(savedLatins: Set<string>): number {
    if (!this.ocrResult || savedLatins.size === 0) return 0;
    const cols = this.diagramData.columns || [];
    let updated = 0;

    cols.forEach((col, cIdx) => {
      const matched = findMatchedLabelForColumn(this.ocrResult!.labels, col, cIdx);
      if (!matched) return;
      const effective = String(matched.user_override_name || matched.suggested_name || '').trim();
      if (!effective || !savedLatins.has(effective.toLowerCase())) return;
      matched.suggested_name = effective;
      matched.status = 'auto';
      matched.accepted = true;
      if (!matched.group || matched.group === '未分类 (Unassigned)' || matched.group === '未分类') {
        matched.group = '用户自定义 (User Custom)';
      }
      updated += 1;
    });

    if (updated > 0) {
      this.recomputeSummaryCounts();
      this.renderSummaryTable();
      this.updateStats();
      this.onTableChanged?.();
    }
    return updated;
  }

  private recomputeSummaryCounts(): void {
    if (!this.ocrResult) return;
    const cols = this.diagramData.columns || [];
    let auto = 0;
    let confirm = 0;
    let unrec = 0;
    cols.forEach((col, cIdx) => {
      const matched = findMatchedLabelForColumn(this.ocrResult!.labels, col, cIdx);
      if (!matched || matched.status === 'unrecognized') {
        unrec += 1;
      } else if (matched.status === 'auto') {
        auto += 1;
      } else {
        confirm += 1;
      }
    });
    this.ocrResult.summary = {
      total: cols.length,
      auto,
      confirm,
      unrecognized: unrec,
    };
  }

  /**
   * 数「没有任何标签的列」——按**表格真实呈现**的口径。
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
          <td colspan="8" style="text-align: center; color: var(--status-warning); padding: 28px; line-height: 1.6;">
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
    const selectAllChk = this.container.querySelector('#chk-ocr-select-all-rows') as HTMLInputElement | null;
    if (selectAllChk) {
      selectAllChk.checked = cols.length > 0 && this.selectedRowColIds.size === cols.length;
      selectAllChk.indeterminate =
        this.selectedRowColIds.size > 0 && this.selectedRowColIds.size < cols.length;
    }

    cols.forEach((col, cIdx) => {
      const colId = col.id || `taxa_${cIdx}`;
      const matchedLabel = findMatchedLabelForColumn(labels, col, cIdx);
      if (matchedLabel && !matchedLabel.associated_column_id) {
        matchedLabel.associated_column_id = colId;
        matchedLabel.associated_column_index = cIdx;
      }

      const tr = document.createElement('tr');
      tr.id = `table-row-col-${colId}`;
      const isRowSelected = this.selectedRowColIds.has(colId);
      if (isRowSelected) {
        tr.classList.add('ocr-row-selected');
      }
      tr.addEventListener('mouseenter', () => this.onHoverColumn?.(colId));
      tr.addEventListener('mouseleave', () => this.onHoverColumn?.(null));

      const rawText = matchedLabel ? matchedLabel.ocr_text : '--';
      const suggName = matchedLabel ? (matchedLabel.user_override_name || matchedLabel.suggested_name) : col.name;
      const groupText = matchedLabel ? matchedLabel.group : (this.ocrResult ? '未分类' : '待匹配');
      const status = matchedLabel ? matchedLabel.status : (this.ocrResult ? 'unrecognized' : 'pending');
      const isAccepted = matchedLabel ? Boolean(matchedLabel.accepted) : false;

      let statusBadge = '<span style="color:var(--text-muted);font-weight:600;">待识别</span>';
      if (status === 'auto') {
        statusBadge = '<span style="color:var(--status-success);font-weight:600;">自动</span>';
      } else if (status === 'confirm') {
        statusBadge = '<span style="color:var(--status-warning);font-weight:600;">待确认</span>';
      } else if (status === 'unrecognized') {
        statusBadge = '<span style="color:var(--text-muted);font-weight:600;">手动</span>';
      }

      tr.innerHTML = `
        <td style="text-align: center;">
          <input type="checkbox" class="ocr-row-select-chk" data-col-id="${colId}" ${isRowSelected ? 'checked' : ''} title="勾选此行用于局部整体上下移" style="cursor: pointer;" />
        </td>
        <td style="text-align: center;">${statusBadge}</td>
        <td style="font-size: 11px;">
          <strong style="color: var(--accent-blue);">Col ${cIdx + 1} (${col.name})</strong>
          <span style="color: var(--text-muted); font-size: 9.5px; margin-left: 4px;">X:${Math.round(col.startX)}</span>
        </td>
        <td class="ocr-raw-text-cell" style="font-family: var(--font-mono); color: var(--text-primary); font-size: 11px;">${rawText}</td>
        <td>
          <input type="text" class="ocr-edit-input" data-col-id="${colId}" value="${suggName}" placeholder="${col.name}" />
        </td>
        <td style="color: var(--text-muted); font-size: 10.5px;">${groupText}</td>
        <td style="text-align: center;">
          <label style="display: inline-flex; align-items: center; gap: 4px; font-size: 11px; cursor: pointer;">
            <input type="checkbox" class="ocr-accept-chk" data-col-id="${colId}" ${isAccepted ? 'checked' : ''} ${!matchedLabel ? 'disabled' : ''} />
            <span style="color: ${isAccepted ? 'var(--status-success)' : 'var(--text-muted)'}; font-weight:600;">采纳</span>
          </label>
        </td>
        <td style="text-align: center; white-space: nowrap;">
          <div style="display: inline-flex; gap: 2px; align-items: center;">
            <button type="button" class="ui-btn ui-btn--quiet ui-btn--xs ocr-row-shift-up" data-col-idx="${cIdx}" title="若勾选了行则上移选中行；否则从本行起到末尾上移 1 格" style="padding: 1px 5px; font-size: 10px;">↑</button>
            <button type="button" class="ui-btn ui-btn--quiet ui-btn--xs ocr-row-shift-down" data-col-idx="${cIdx}" title="若勾选了行则下移选中行；否则从本行起到末尾下移 1 格" style="padding: 1px 5px; font-size: 10px;">↓</button>
            <button type="button" class="ui-btn ui-btn--quiet ui-btn--xs ocr-row-rescan" data-col-id="${colId}" data-col-idx="${cIdx}" title="仅对这一列上方小区域重新执行 OCR 识别" style="padding: 1px 5px; font-size: 10px;">重识</button>
            <button type="button" class="ui-btn ui-btn--quiet ui-btn--xs ocr-row-save-dict" data-col-id="${colId}" data-col-idx="${cIdx}" title="仅将这一列的学名收录到本地自定义词典" style="padding: 1px 5px; font-size: 10px;">+词典</button>
          </div>
        </td>
      `;

      const rowSelChk = tr.querySelector('.ocr-row-select-chk') as HTMLInputElement | null;
      const input = tr.querySelector('.ocr-edit-input') as HTMLInputElement | null;
      const chk = tr.querySelector('.ocr-accept-chk') as HTMLInputElement | null;
      const upBtn = tr.querySelector('.ocr-row-shift-up') as HTMLButtonElement | null;
      const downBtn = tr.querySelector('.ocr-row-shift-down') as HTMLButtonElement | null;
      const rescanBtn = tr.querySelector('.ocr-row-rescan') as HTMLButtonElement | null;
      const saveDictBtn = tr.querySelector('.ocr-row-save-dict') as HTMLButtonElement | null;

      rowSelChk?.addEventListener('change', () => {
        if (rowSelChk.checked) {
          this.selectedRowColIds.add(colId);
        } else {
          this.selectedRowColIds.delete(colId);
        }
        tr.classList.toggle('ocr-row-selected', rowSelChk.checked);
        this.onTableChanged?.();
      });

      input?.addEventListener('input', () => {
        const val = input.value;
        if (matchedLabel) {
          matchedLabel.user_override_name = val;
          matchedLabel.accepted = Boolean(val.trim());
        } else if (val.trim()) {
          this.upsertManualLabel(colId, cIdx, val.trim());
        }
        if (chk && val.trim()) {
          chk.disabled = false;
          chk.checked = true;
          const span = chk.parentElement?.querySelector('span');
          if (span) span.style.color = 'var(--status-success)';
        }
      });

      chk?.addEventListener('change', () => {
        if (matchedLabel) {
          matchedLabel.accepted = chk.checked;
        }
        const span = chk.parentElement?.querySelector('span');
        if (span) span.style.color = chk.checked ? 'var(--status-success)' : 'var(--text-muted)';
      });

      upBtn?.addEventListener('click', () => {
        this.shiftRows(-1, cIdx);
      });

      downBtn?.addEventListener('click', () => {
        this.shiftRows(1, cIdx);
      });

      rescanBtn?.addEventListener('click', () => {
        this.onRescanColumn?.(colId, cIdx);
      });

      saveDictBtn?.addEventListener('click', () => {
        this.onSaveRowToDict?.(colId, cIdx);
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
