import { RpcClient } from '../services/RpcClient';
import { DiagramData } from '../types/pollen';
import { setLatestReconciliation } from './steps/NamingPanel';
import { computeOcrMatchNotice, renderOcrMatchNotice, type OcrReconciliation } from './ocr/OcrMatchNotice';
import { notifyError } from '../ui/feedback';
import {
  OcrLabelEntry,
  OcrRecognitionResult,
  OcrCropperCanvas,
  OcrReviewTable,
  TaxaDictionaryModal,
} from './ocr';

export type { OcrLabelEntry, OcrRecognitionResult };

/**
 * 花粉属种名 OCR 识别与审核汇总表 (OcrReviewModal)
 *
 * 现代化粘合组装容器：
 * - OcrCropperCanvas: 负责带 8 方向控制手柄与视口缩放平移的标签裁切与旋转视口
 * - OcrReviewTable: 负责属种审校大表格渲染、就地编辑、统计指标与批量采纳
 * - TaxaDictionaryModal: 负责用户自定义属种词典管理子弹窗与期刊图版说明解析
 */
export class OcrReviewModal {
  private container: HTMLElement;
  private diagramData: DiagramData;
  private rpcClient: RpcClient;
  private onApplySuccess: () => void;

  private modalEl: HTMLElement | null = null;
  private cropperCanvas: OcrCropperCanvas | null = null;
  private reviewTable: OcrReviewTable | null = null;
  private dictModal: TaxaDictionaryModal | null = null;
  private resizeObserver: ResizeObserver | null = null;

  constructor(
    container: HTMLElement,
    diagramData: DiagramData,
    rpcClient: RpcClient,
    onApplySuccess: () => void
  ) {
    this.container = container;
    this.diagramData = diagramData;
    this.rpcClient = rpcClient;
    this.onApplySuccess = onApplySuccess;
  }

  public async open(latestData?: DiagramData): Promise<void> {
    this.close();
    if (latestData) {
      this.diagramData = latestData;
    }

    const roi = this.diagramData.roi;
    const initialCropX0 = Math.round(roi.xMin);
    const initialCropX1 = Math.round(roi.xMax);
    const textBandHeight = Math.min(roi.yMin, Math.max(120, Math.round((roi.yMax - roi.yMin) * 0.35)));
    const initialCropY0 = Math.max(0, Math.round(roi.yMin - textBandHeight));
    const initialCropY1 = Math.round(roi.yMin + 15);

    const modal = document.createElement('div');
    modal.className = 'modal-backdrop';
    modal.innerHTML = `
      <div class="modal-dialog ocr-review-dialog">
        <div class="ui-modal__header">
          <div class="ocr-modal-header__lead">
            <h3 class="ui-modal__title">花粉属种名 OCR 识别与审核</h3>
            <span class="ui-status ui-status--success" id="ocr-dict-badge">PP-OCRv6 + 内置词典</span>
            <button class="ui-btn ui-btn--quiet ui-btn--sm" id="btn-ocr-taxa-dict" title="查看或导入自定义属种词汇表，补充内置词典未收录的微体古生物与地方特有种">词汇表</button>
          </div>
          <button class="ui-icon-btn" id="ocr-close-btn" aria-label="关闭" title="关闭">&times;</button>
        </div>

        <div class="ui-modal__body" style="flex: 1; overflow: hidden;">
          <!-- 1. 全宽交互式框选视口 (全宽交互画布，支持 8 向手柄自由调整边框与平移缩放) -->
          <div class="ocr-crop-card">
            <div style="display: flex; justify-content: space-between; align-items: center; font-size: 11px;">
              <div style="display: flex; align-items: center; gap: 8px;">
                <strong style="color: var(--accent-blue); font-weight: 700;">1. 鼠标框选标签范围:</strong>
                <span id="ocr-crop-coords-label" style="font-family: var(--font-mono); color: var(--text-primary); font-size: 11px; font-weight: 600;">
                  [X: ${initialCropX0}~${initialCropX1}, Y: ${initialCropY0}~${initialCropY1}]
                </span>
                <button class="ui-btn ui-btn--quiet ui-btn--sm" id="btn-ocr-reset-crop">重置选框</button>
                <button class="ui-btn ui-btn--quiet ui-btn--sm" id="btn-ocr-fit-crop">自适应视口</button>
                <label style="display: inline-flex; align-items: center; gap: 4px; cursor: pointer; font-size: 11px; color: var(--text-secondary);" title="在框选画布叠加 Col 1..N 列序号（绿=自动、橙=待确认、红=未识别）">
                  <input type="checkbox" id="chk-ocr-col-markers" checked style="margin: 0; cursor: pointer;" />
                  <span>列序号标记</span>
                </label>
              </div>
              <div style="font-size: 10.5px; color: var(--text-muted);">
                拖拽 8 点手柄精修边框 | 滚轮缩放 | <b>右键 / 中键拖拽（或空格+左键）平移</b> | 双击复位
              </div>
            </div>

            <!-- 全宽高清框选画布容器 -->
            <div id="ocr-cropper-container" class="ocr-canvas-wrapper">
              <canvas id="ocr-canvas-crop" style="position: absolute; inset: 0; width: 100%; height: 100%;"></canvas>
            </div>
          </div>

          <!-- 下方主区域: 左侧垂直旋转扶正控制与预览栏 + 右侧集中式审核汇总表 -->
          <div style="flex: 1; min-height: 250px; display: flex; gap: 12px; overflow: hidden;">
            <!-- 左侧: 旋转扶正控制器与垂直条带预览栏 -->
            <div class="ocr-rot-card">
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <strong style="font-size: 11px; color: var(--accent-orange);">2. 旋转校正:</strong>
                <span id="ocr-val-angle" style="font-family: var(--font-mono); color: var(--accent-blue); font-weight: 700; font-size: 11px;">45°</span>
              </div>

              <!-- 快捷角度胶囊 -->
              <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 4px;">
                <button class="ui-btn ui-btn--quiet ui-btn--xs ocr-angle-btn active" data-angle="45" style="padding: 3px; font-size: 10px;">45° 标准斜角</button>
                <button class="ui-btn ui-btn--quiet ui-btn--xs ocr-angle-btn" data-angle="0" style="padding: 3px; font-size: 10px;">0° 水平</button>
                <button class="ui-btn ui-btn--quiet ui-btn--xs ocr-angle-btn" data-angle="60" style="padding: 3px; font-size: 10px;">60° 陡峭</button>
                <button class="ui-btn ui-btn--quiet ui-btn--xs ocr-angle-btn" data-angle="30" style="padding: 3px; font-size: 10px;">30° 平缓</button>
              </div>

              <div style="display: flex; align-items: center; gap: 6px;">
                <span style="font-size: 10px; color: var(--text-muted);">-90°</span>
                <input type="range" id="ocr-rng-angle" min="-90" max="90" step="1" value="45" style="flex: 1;" />
                <span style="font-size: 10px; color: var(--text-muted);">+90°</span>
              </div>

              <!-- 执行按钮 -->
              <button id="btn-ocr-run" class="ui-btn ui-btn--primary ui-btn--block">
                执行 OCR 识别
              </button>

              <!-- 垂直方向扶正预览视口 (交互式 Canvas 视口) -->
              <div class="ocr-rot-preview-wrapper">
                <div id="ocr-rot-canvas-box" class="ocr-rot-canvas-box">
                  <canvas id="ocr-canvas-rotated" style="position: absolute; inset: 0; width: 100%; height: 100%; display: block;"></canvas>
                </div>
                <div class="ocr-rot-status-bar">
                  <span style="font-weight: 600;">扶正水平效果预览</span>
                  <span style="font-size: 9.5px; color: var(--text-muted);">滚轮缩放 | 右键 / 中键拖拽（或空格+左键）平移 | 双击居中</span>
                </div>
              </div>
            </div>

            <!-- 右侧: 集中式审核汇总表 (按图谱分列顺序排列) -->
            <div class="ocr-table-card">
              <!-- 统计摘要与批量操作 -->
              <div style="display: flex; justify-content: space-between; align-items: center;">
                <div style="display: flex; gap: 12px; font-size: 11px; align-items: center;">
                  <strong style="color: var(--text-primary);">3. 属种审核与分列对齐:</strong>
                  <span>列数: <strong id="ocr-stat-total" style="color: var(--text-primary);">--</strong></span>
                  <span class="ui-status ui-status--success">自动准确: <strong id="ocr-stat-auto">--</strong></span>
                  <span class="ui-status ui-status--warning">待确认: <strong id="ocr-stat-confirm">--</strong></span>
                  <span class="ui-status ui-status--danger">未识别: <strong id="ocr-stat-unrec">--</strong></span>
                </div>

                <div style="display: flex; gap: 6px;">
                  <button id="btn-ocr-accept-all" class="ui-btn ui-btn--secondary ui-btn--sm">全部接受</button>
                  <button id="btn-ocr-skip-all" class="ui-btn ui-btn--quiet ui-btn--sm">全部跳过</button>
                </div>
              </div>

              <!-- 自动配对未完成的提示（P1-E）。识别完成后由 runOcrRecognition 填入。 -->
              <div id="ocr-match-notice-slot"></div>

              <!-- 表格区 -->
              <div class="ocr-review-table-wrap">
                <table class="ocr-review-table">
                  <thead>
                    <tr>
                      <th style="width: 50px; text-align: center;">状态</th>
                      <th style="width: 145px; text-align: left;">对应图谱分列 (Column)</th>
                      <th style="width: 135px; text-align: left;">OCR 原始读数</th>
                      <th style="width: 195px; text-align: left;">建议属种名称 (拉丁学名 / 纠错)</th>
                      <th style="width: 125px; text-align: left;">生态与科属分组</th>
                      <th style="width: 65px; text-align: center;">采纳</th>
                    </tr>
                  </thead>
                  <tbody id="ocr-summary-tbody">
                    <tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 24px;">点击左侧“执行 OCR 识别”获取属种名单</td></tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </div>

        <div class="ui-modal__footer" style="justify-content: space-between;">
          <div style="font-size: 11px; color: var(--text-muted);">
            点击右下角按钮，将审核结果写入图谱下方全部花粉列名与分类属性。
          </div>
          <div style="display: flex; gap: 8px;">
            <button class="ui-btn ui-btn--secondary" id="ocr-btn-cancel">取消</button>
            <button class="ui-btn ui-btn--primary" id="ocr-btn-apply">
              应用到图谱各列
            </button>
          </div>
        </div>
      </div>
    `;

    this.container.appendChild(modal);
    this.modalEl = modal;

    const cropCanvas = modal.querySelector('#ocr-canvas-crop') as HTMLCanvasElement;
    const rotPreviewCanvas = modal.querySelector('#ocr-canvas-rotated') as HTMLCanvasElement;

    // 1. 初始化各子模块
    this.cropperCanvas = new OcrCropperCanvas(
      modal,
      cropCanvas,
      rotPreviewCanvas,
      { x0: initialCropX0, y0: initialCropY0, x1: initialCropX1, y1: initialCropY1 }
    );
    this.syncCropperColumnMarkers(null);
    this.cropperCanvas.loadRawDiagramImage();

    this.reviewTable = new OcrReviewTable(modal, this.diagramData, (colId) => {
      this.cropperCanvas?.setHighlightedColumn(colId);
    });
    this.reviewTable.updateStats();

    this.dictModal = new TaxaDictionaryModal(this.rpcClient, async () => {
      const badge = modal.querySelector('#ocr-dict-badge') as HTMLElement | null;
      await TaxaDictionaryModal.refreshDictBadge(badge, this.rpcClient);
    });

    // 2. 绑定模态框交互事件
    modal.querySelector('#ocr-close-btn')?.addEventListener('click', () => this.close());
    modal.querySelector('#ocr-btn-cancel')?.addEventListener('click', () => this.close());

    modal.querySelector('#btn-ocr-accept-all')?.addEventListener('click', () => {
      this.reviewTable?.handleBatchAccept(true);
    });
    modal.querySelector('#btn-ocr-skip-all')?.addEventListener('click', () => {
      this.reviewTable?.handleBatchAccept(false);
    });

    modal.querySelector('#btn-ocr-run')?.addEventListener('click', () => {
      void this.runOcrRecognition();
    });
    modal.querySelector('#ocr-btn-apply')?.addEventListener('click', () => {
      void this.applyToDiagramColumns();
    });

    modal.querySelector('#btn-ocr-reset-crop')?.addEventListener('click', () => {
      const curRoi = this.diagramData.roi;
      const x0 = Math.round(curRoi.xMin);
      const x1 = Math.round(curRoi.xMax);
      const tbH = Math.min(curRoi.yMin, Math.max(120, Math.round((curRoi.yMax - curRoi.yMin) * 0.35)));
      const y0 = Math.max(0, Math.round(curRoi.yMin - tbH));
      const y1 = Math.round(curRoi.yMin + 15);
      this.cropperCanvas?.setCropBounds(x0, y0, x1, y1);
    });

    modal.querySelector('#btn-ocr-fit-crop')?.addEventListener('click', () => {
      this.cropperCanvas?.fitCropToView();
    });

    const markersChk = modal.querySelector('#chk-ocr-col-markers') as HTMLInputElement | null;
    markersChk?.addEventListener('change', () => {
      this.cropperCanvas?.setShowColumnMarkers(Boolean(markersChk.checked));
    });

    modal.querySelector('#btn-ocr-taxa-dict')?.addEventListener('click', () => {
      void this.dictModal?.open();
    });

    // 快捷角度胶囊切换与滑块控制
    const rng = modal.querySelector('#ocr-rng-angle') as HTMLInputElement | null;
    const valEl = modal.querySelector('#ocr-val-angle');
    modal.querySelectorAll('.ocr-angle-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        modal.querySelectorAll('.ocr-angle-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        const ang = parseFloat(btn.getAttribute('data-angle') || '45');
        this.cropperCanvas?.setAngle(ang);
        if (rng) rng.value = String(ang);
        if (valEl) valEl.textContent = `${ang}°`;
      });
    });

    rng?.addEventListener('input', () => {
      const ang = parseFloat(rng.value);
      this.cropperCanvas?.setAngle(ang);
      if (valEl) valEl.textContent = `${ang}°`;
      modal.querySelectorAll('.ocr-angle-btn').forEach((b) => {
        b.classList.toggle('active', parseFloat(b.getAttribute('data-angle') || '-999') === ang);
      });
    });

    // 3. 监听弹窗尺寸变化以自动重绘双画布
    const dialog = modal.querySelector('.modal-dialog');
    if (typeof ResizeObserver !== 'undefined' && dialog) {
      this.resizeObserver = new ResizeObserver(() => {
        this.cropperCanvas?.renderCropCanvas();
        this.cropperCanvas?.renderRotatedPreview();
      });
      this.resizeObserver.observe(dialog);
    }

    // 4. 初始化词汇表徽标
    const badgeEl = modal.querySelector('#ocr-dict-badge') as HTMLElement | null;
    void TaxaDictionaryModal.refreshDictBadge(badgeEl, this.rpcClient);
  }

  public close(): void {
    this.resizeObserver?.disconnect();
    this.resizeObserver = null;
    this.cropperCanvas?.dispose();
    this.cropperCanvas = null;
    this.dictModal?.close();
    this.dictModal = null;
    this.reviewTable = null;
    this.modalEl?.remove();
    this.modalEl = null;
  }

  private async runOcrRecognition(): Promise<void> {
    if (!this.modalEl || !this.cropperCanvas || !this.reviewTable) return;
    const tbody = this.modalEl.querySelector('#ocr-summary-tbody');
    const angle = this.cropperCanvas.getAngle();
    const bounds = this.cropperCanvas.getCropBounds();

    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--accent-blue); padding: 24px;">正在以 ${angle}° 旋转扶正并执行 PP-OCRv6 识别与 500+ 植物学词典匹配...</td></tr>`;
    }

    try {
      const res = await this.rpcClient.call<any, { success: boolean; data: OcrRecognitionResult }>('ocr.recognizeLabels', {
        label_row_bbox: [bounds.x0, bounds.y0, bounds.x1, bounds.y1],
        angle_deg: angle,
      });

      if (res && res.success && res.data) {
        const ocrResult = res.data;
        if ((res.data as any).reconciliation) {
          setLatestReconciliation((res.data as any).reconciliation);
        } else {
          const assigned: Record<string, string> = {};
          ocrResult.labels.forEach((l) => {
            if (l.associated_column_id) {
              assigned[l.id] = l.associated_column_id;
            } else {
              const matchedCol = (this.diagramData.columns || []).find(
                (c) => l.anchor_x >= c.startX && l.anchor_x < c.endX
              );
              if (matchedCol) {
                assigned[l.id] = matchedCol.id;
                l.associated_column_id = matchedCol.id;
              }
            }
          });
          const colsWithLabel = new Set(Object.values(assigned));
          const colsWithout = (this.diagramData.columns || []).map((c) => c.id).filter((id) => !colsWithLabel.has(id));
          setLatestReconciliation({
            columns_without_label: colsWithout,
            labels_without_column: ocrResult.labels.filter((l) => !assigned[l.id]).map((l) => l.id),
            ambiguous: [],
            matched: colsWithout.length === 0,
            assigned,
          });
        }
        const suggestedAssigned = ((res.data as any).reconciliation?.suggested_assigned || {}) as Record<string, string>;
        const colById = new Map((this.diagramData.columns || []).map((c) => [c.id, c]));
        ocrResult.labels.forEach((l) => {
          if (!l.associated_column_id && suggestedAssigned[l.id]) {
            const col = colById.get(suggestedAssigned[l.id]);
            if (col) {
              l.associated_column_id = col.id;
              l.associated_column_name = col.name;
            }
          }
          l.accepted = l.status !== 'unrecognized';
          l.user_override_name = l.suggested_name;
        });

        this.reviewTable.setOcrResult(ocrResult);
        this.syncCropperColumnMarkers(ocrResult);
        this.renderMatchNotice(ocrResult);
      } else {
        throw new Error('未识别到有效标签数据');
      }
    } catch (err: any) {
      if (tbody) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--accent-red); padding: 24px;">识别失败: ${err.message || err}</td></tr>`;
      }
    }
  }

  /**
   * P1-E：把「后端自动配对未完成」这件事变成用户可见的说明。
   *
   * 判定只用后端下发的 `reconciliation.matched`，不自己另算一套；"没有标签的列数"
   * 则按表格真实呈现来数（`OcrReviewTable.countColumnsWithoutLabel`），保证提示里的
   * 数字与用户在表里数到的行一致。
   *
   * 每次识别后都重写这个槽位：上一次识别留下的提示不能留到这一次（否则用户会把
   * 上一轮的问题当成这一轮的）。
   */
  private syncCropperColumnMarkers(ocrResult: OcrRecognitionResult | null): void {
    if (!this.cropperCanvas) return;
    const cols = this.diagramData.columns || [];
    const labels = ocrResult ? ocrResult.labels : [];
    const markers = cols.map((col, cIdx) => {
      const colId = col.id || `taxa_${cIdx}`;
      const matched =
        labels.find((l) => l.associated_column_id === colId || l.associated_column_index === cIdx) ||
        labels.find((l) => l.anchor_x >= col.startX && l.anchor_x < col.endX);
      const status: 'pending' | 'auto' | 'confirm' | 'unrecognized' = !ocrResult
        ? 'pending'
        : matched
          ? (matched.status as 'auto' | 'confirm' | 'unrecognized')
          : 'unrecognized';
      return {
        index: cIdx + 1,
        colId,
        startX: col.startX,
        endX: col.endX,
        status,
      };
    });
    this.cropperCanvas.setColumnMarkers(markers);
  }

  private renderMatchNotice(ocrResult: OcrRecognitionResult): void {
    const slot = this.modalEl?.querySelector('#ocr-match-notice-slot');
    if (!slot) return;
    const labels = ocrResult.labels || [];
    const withoutLabel = this.reviewTable?.countColumnsWithoutLabel() ?? 0;
    const notice = computeOcrMatchNotice(
      (ocrResult as unknown as { reconciliation?: OcrReconciliation }).reconciliation,
      labels,
      withoutLabel
    );
    slot.innerHTML = renderOcrMatchNotice(notice);
  }

  private async applyToDiagramColumns(): Promise<void> {
    if (!this.modalEl || !this.reviewTable) return;
    const confirmed = this.reviewTable.getConfirmedLabels();

    if (confirmed.length === 0) {
      notifyError('请至少勾选采纳 1 项属种名称。');
      return;
    }

    try {
      const res = await this.rpcClient.call<{ confirmed_labels: any[] }, any>('ocr.applyLabels', {
        confirmed_labels: confirmed,
      });

      if (res && res.success) {
        confirmed.forEach((item) => {
          const col = this.diagramData.columns.find((c) => c.id === item.associated_column_id || c.name === item.associated_column_id);
          if (col) {
            col.name = item.suggested_name;
            col.species = item.suggested_name;
          }
        });

        this.onApplySuccess();
        this.close();
      }
    } catch (err: any) {
      notifyError(`应用属种名称失败: ${err.message || err}`);
    }
  }
}
