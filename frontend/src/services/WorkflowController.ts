import { RpcClient } from './RpcClient';
import { GeologyCanvas } from '../components/GeologyCanvas';
import { Toolbar } from '../components/Toolbar';
import { Sidebar } from '../components/Sidebar';
import { Inspector } from '../components/Inspector';
import { ExportModal } from '../components/ExportModal';
import { STAGE } from '../core/WorkflowStage';
import { WORKFLOW_STAGES, WorkflowStage } from '../types/workflow';
import { MessageKey, t } from '../i18n';

export interface WorkflowControllerCallbacks {
  setHudNotice: (text: string, duration?: number) => void;
  reportBackendFailure: (action: string, error: unknown) => void;
  updateFooter: () => void;
  getRoiCommitPromise: () => Promise<void>;
  onStageChange?: (stage: WorkflowStage) => void;
}

import { canAutoDetectCandidates, hasExistingCleanupState } from './workflowGuards';

export class WorkflowController {
  private rpcClient: RpcClient;
  private canvasComponent: GeologyCanvas;
  private canvasWrapper: HTMLElement;
  private getToolbar: () => Toolbar | undefined;
  private getSidebar: () => Sidebar | undefined;
  private getInspector: () => Inspector | undefined;
  private getExportModal: () => ExportModal | undefined;
  private callbacks: WorkflowControllerCallbacks;

  private currentStage: WorkflowStage = STAGE.LOAD;
  private workflowActionBar: HTMLElement;
  private viewControlsBar: HTMLElement;

  constructor(
    rpcClient: RpcClient,
    canvasComponent: GeologyCanvas,
    canvasWrapper: HTMLElement,
    getToolbar: () => Toolbar | undefined,
    getSidebar: () => Sidebar | undefined,
    getInspector: () => Inspector | undefined,
    getExportModal: () => ExportModal | undefined,
    callbacks: WorkflowControllerCallbacks
  ) {
    this.rpcClient = rpcClient;
    this.canvasComponent = canvasComponent;
    this.canvasWrapper = canvasWrapper;
    this.getToolbar = getToolbar;
    this.getSidebar = getSidebar;
    this.getInspector = getInspector;
    this.getExportModal = getExportModal;
    this.callbacks = callbacks;

    this.workflowActionBar = document.createElement('div');
    this.workflowActionBar.className = 'workflow-action-bar';
    this.workflowActionBar.style.cssText = `
      position: absolute;
      top: 0;
      left: 0;
      right: 0;
      z-index: 95;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 6px 14px;
      width: 100%;
      box-sizing: border-box;
      font-size: 11px;
      overflow: hidden;
      pointer-events: auto;
    `;
    this.canvasWrapper.appendChild(this.workflowActionBar);

    this.viewControlsBar = document.createElement('div');
    this.viewControlsBar.className = 'canvas-view-bar';
    this.viewControlsBar.id = 'canvas-view-bar';
    this.canvasWrapper.appendChild(this.viewControlsBar);

    this.canvasComponent.setWorkflowStage(this.currentStage);
  }

  public getViewControlsBar(): HTMLElement {
    return this.viewControlsBar;
  }

  public getCurrentStage(): WorkflowStage {
    return this.currentStage;
  }

  public setCurrentStage(stage: WorkflowStage): void {
    this.currentStage = stage;
    this.callbacks.onStageChange?.(this.currentStage);
    this.updateWorkflowBar();
  }

  private hasDiagramImage(): boolean {
    const data = this.canvasComponent.data;
    return Boolean(data.imageSrc) || (data.imageWidth ?? 0) > 0;
  }

  private hasValidRoi(): boolean {
    const data = this.canvasComponent.data;
    const rois = data.rois ?? [];
    if (rois.length === 0) return false;
    return rois.some((r) => {
      const w = Math.abs((r.xlim?.[1] ?? 0) - (r.xlim?.[0] ?? 0));
      const h = Math.abs((r.ylim?.[1] ?? 0) - (r.ylim?.[0] ?? 0));
      return w > 0 && h > 0;
    });
  }

  public async advanceToWorkflowStage(targetStage: WorkflowStage): Promise<void> {
    if (!Number.isInteger(targetStage) || targetStage < STAGE.LOAD || targetStage > STAGE.QA) {
      throw new RangeError(`Invalid workflow stage: ${String(targetStage)}`);
    }
    if (targetStage > STAGE.LOAD && !this.hasDiagramImage()) {
      const msg = '还没有载入图谱，请先在步骤 1 载入图片。';
      this.callbacks.reportBackendFailure('前置状态缺失', new Error(msg));
      this.callbacks.setHudNotice(msg, 6000);
      return;
    }
    if (targetStage >= STAGE.Y_CALIB) {
      await this.callbacks.getRoiCommitPromise();
    }
    if (targetStage === STAGE.LOAD) {
      this.currentStage = STAGE.LOAD;
      this.callbacks.onStageChange?.(this.currentStage);
      this.updateWorkflowBar();
      this.canvasComponent.setToolMode('pan');
      this.canvasComponent.requestRender();
      if (!this.canvasComponent.data.imageSrc) {
        (document.getElementById('file-input-image') as HTMLInputElement | null)?.click();
      }
    } else if (targetStage === STAGE.ROI) {
      this.currentStage = STAGE.ROI;
      this.callbacks.onStageChange?.(this.currentStage);
      this.updateWorkflowBar();
      this.canvasComponent.setToolMode('roi');
      this.canvasComponent.requestRender();
      this.callbacks.setHudNotice(
        '已进入步骤 2：数据有效区 (ROI) 划分。拖拽手柄界定数据有效区。',
        4500
      );
    } else if (targetStage === STAGE.Y_CALIB) {
      if (!this.hasValidRoi()) {
        const msg = '当前没有有效的数据区域 (ROI)，请先在步骤 2 框定有效区。';
        this.callbacks.reportBackendFailure('前置状态缺失', new Error(msg));
        this.callbacks.setHudNotice(msg, 6000);
        return;
      }
      this.currentStage = STAGE.Y_CALIB;
      this.callbacks.onStageChange?.(this.currentStage);
      this.updateWorkflowBar();
      this.canvasComponent.setToolMode('ycalib');
      this.canvasComponent.requestRender();
      this.callbacks.setHudNotice(
        '已进入步骤 3：Y 轴标定。在图上点选两点，或在右侧侧栏填入已知刻度与真实深度值。',
        5000
      );
    } else if (targetStage === STAGE.SPLIT) {
      // 从步骤 5+ 退回步骤 4 且已有分列数据时直接切回，避免重复 getDiagramData() + loadNewDiagram() 重解码大图导致 6-10s 卡顿 (#146)
      if (this.currentStage <= STAGE.SPLIT || (this.canvasComponent.data.columns ?? []).length === 0) {
        this.callbacks.setHudNotice('正在检查并加载属种分列...', 3000);
        let authoritative;
        try {
          authoritative = await this.rpcClient.getDiagramData();
        } catch (err) {
          this.callbacks.reportBackendFailure('分列识别', err);
          this.callbacks.setHudNotice('读取图谱数据失败，已停留在当前步骤。', 6000);
          return;
        }
        const existingCols = authoritative.columns ?? [];
        // 只有在当前尚无任何列时，推进到步骤 4 才自动触发初始检测；
        // 已有列时严禁自动重跑 detectColumnsInRoi，避免冲毁已有的列命名、标度与控制点！
        if (existingCols.length === 0) {
          const wfNextBtn = document.querySelector('#btn-wf-next') as HTMLButtonElement | null;
          const prevNextText = wfNextBtn?.textContent ?? null;
          if (wfNextBtn) {
            wfNextBtn.disabled = true;
            wfNextBtn.textContent = '正在切分属种基线...';
          }
          this.callbacks.setHudNotice(
            '正在基于数据有效区切分各属种垂直基线，请稍候...',
            5000
          );
          try {
            const rois = authoritative.rois ?? [];
            const targets = rois.length > 0 ? rois : [];
            if (targets.length === 0) {
              throw new Error(
                '后端当前没有任何 ROI，无法分列。请回到步骤 2 先框定数据有效区。'
              );
            }
            for (const r of targets) {
              const xlim = r.xlim;
              const ylim = r.ylim;
              if (!xlim || !ylim || xlim[1] <= xlim[0] || ylim[1] <= ylim[0]) {
                throw new Error(
                  `ROI ${r.name || r.id || '(未命名)'} 尚未框选（尺寸为 0×0），无法分列。请回到步骤 2 拖拽框定该有效区。`
                );
              }
              await this.rpcClient.detectColumnsInRoi({
                ...r,
                xMin: xlim[0],
                xMax: xlim[1],
                yMin: ylim[0],
                yMax: ylim[1],
              });
            }
            const freshData = await this.rpcClient.getDiagramData();
            this.canvasComponent.loadNewDiagram(freshData);
          } catch (err) {
            if (wfNextBtn) {
              wfNextBtn.disabled = false;
              if (prevNextText !== null) {
                wfNextBtn.textContent = prevNextText;
              }
            }
            this.callbacks.reportBackendFailure('分列识别', err);
            this.callbacks.setHudNotice('分列识别失败，已停留在步骤 3。请检查有效区后重试。', 6000);
            return;
          }
        } else {
          this.canvasComponent.loadNewDiagram(authoritative);
        }
      }
      this.currentStage = STAGE.SPLIT;
      this.callbacks.onStageChange?.(this.currentStage);
      this.canvasComponent.setToolMode('select');
      this.getSidebar()?.updateData(this.canvasComponent.data);
      this.getInspector()?.updateData(this.canvasComponent.data);
      this.updateWorkflowBar();
      this.callbacks.updateFooter();
      this.canvasComponent.requestRender();
      this.callbacks.setHudNotice(
        `已进入步骤 4：属种分列。已切分 ${this.canvasComponent.data.columns.length} 个属种列。可点 OCR 识别，或在左栏输入各列名称。`,
        5000
      );
    } else if (targetStage === STAGE.CLEANUP) {
      const hasImage =
        Boolean(this.canvasComponent.data.imageSrc) ||
        (this.canvasComponent.data.imageWidth ?? 0) > 0;
      const rois = this.canvasComponent.data.rois ?? [];
      if (!hasImage || rois.length === 0) {
        const msg = !hasImage
          ? '还没有载入图谱，请先在步骤 1 载入图片。'
          : '后端当前没有任何 ROI，无法清理干扰线。请回到步骤 2 先框定数据有效区。';
        this.callbacks.reportBackendFailure('干扰清理', new Error(msg));
        this.callbacks.setHudNotice(msg, 6000);
        return;
      }
      this.currentStage = STAGE.CLEANUP;
      this.callbacks.onStageChange?.(this.currentStage);
      this.updateWorkflowBar();
      this.canvasComponent.setToolMode('select');
      this.canvasComponent.requestRender();
      if (canAutoDetectCandidates(this.canvasComponent.data)) {
        queueMicrotask(() => {
          (document.querySelector('#btn-detect-candidates') as HTMLButtonElement | null)?.click();
        });
        this.callbacks.setHudNotice(
          '已进入步骤 5：干扰清理。基于已分列边界生成列内候选线：橙色待确认，红色已去除。',
          4500
        );
      } else if (hasExistingCleanupState(this.canvasComponent.data)) {
        this.callbacks.setHudNotice(
          '已返回步骤 5：干扰清理。已保留当前清理结果与手工删线（如需重扫请手动点击“重新检测”）。',
          4500
        );
      } else {
        this.callbacks.setHudNotice(
          '已进入步骤 5：干扰清理。请先在步骤 1 载入图谱并在步骤 2 划定 ROI 后再扫描候选线。',
          4500
        );
      }
    } else if (targetStage === STAGE.CALIBRATE_COLUMNS) {
      this.currentStage = STAGE.CALIBRATE_COLUMNS;
      this.callbacks.onStageChange?.(this.currentStage);
      this.canvasComponent.setToolMode('select');
      this.updateWorkflowBar();
      this.getInspector()?.updateData(this.canvasComponent.data);
      this.callbacks.setHudNotice('已进入步骤 6：列标定。在底端刻度尺上点锯齿即可吸附第二个刻度点。', 4500);
    } else if (targetStage === STAGE.SPEARS_AND_SAMPLES) {
      this.currentStage = STAGE.SPEARS_AND_SAMPLES;
      this.callbacks.onStageChange?.(this.currentStage);
      this.canvasComponent.setToolMode('select');
      this.updateWorkflowBar();
      this.getInspector()?.updateData(this.canvasComponent.data);
      this.callbacks.setHudNotice('已进入步骤 7：拐点与采样层位。点侧栏【提取采样共识】，或从外部粘贴真实层位。', 4500);
    } else if (targetStage === STAGE.QA) {
      this.currentStage = STAGE.QA;
      this.callbacks.onStageChange?.(this.currentStage);
      this.canvasComponent.setToolMode('select');
      this.updateWorkflowBar();
      this.getInspector()?.updateData(this.canvasComponent.data);
      this.callbacks.setHudNotice('已进入步骤 8：校验。检查组分总和 ≤100% 门禁与空层位。', 4000);
    }
  }

  public updateWorkflowBar(): void {
    const meta = WORKFLOW_STAGES[this.currentStage];
    this.canvasComponent.setWorkflowStage(this.currentStage);
    this.getToolbar()?.setWorkflowStep(this.currentStage);
    this.getInspector()?.setWorkflowStage(this.currentStage);

    const stepLabel = t(`workflow.name${this.currentStage}` as MessageKey);
    const missingImage = !this.hasDiagramImage() && this.currentStage < STAGE.QA;
    const missingRoi = this.currentStage === STAGE.ROI && !this.hasValidRoi();
    const nextDisabled = missingImage || missingRoi;
    const nextTitle = missingImage
      ? '请先在步骤 1 载入图谱图片'
      : missingRoi
        ? '请先在步骤 2 框定非空数据有效区 (ROI)'
        : '';
    this.workflowActionBar.innerHTML = `
      <div class="workflow-action-bar__context">
        <span class="workflow-action-bar__step">${this.currentStage}</span>
        <strong>${stepLabel}</strong>
        <span class="workflow-action-bar__guide">${meta.guideText}</span>
      </div>
      <div class="workflow-action-bar__actions">
        ${this.currentStage > 1 ? `<button id="btn-wf-prev" class="ui-btn ui-btn--quiet ui-btn--sm">${t('workflow.prev')}</button>` : ''}
        ${meta.primaryActionLabel ? `<button id="btn-wf-next" class="ui-btn ui-btn--primary ui-btn--sm" ${nextDisabled ? 'disabled' : ''} ${nextTitle ? `title="${nextTitle}"` : ''}>${meta.primaryActionLabel}</button>` : ''}
      </div>
    `;

    this.workflowActionBar.querySelector('#btn-wf-prev')?.addEventListener('click', () => {
      if (this.currentStage > 1) {
        void this.advanceToWorkflowStage((this.currentStage - 1) as WorkflowStage);
      }
    });

    this.workflowActionBar.querySelector('#btn-wf-next')?.addEventListener('click', async () => {
      if (this.currentStage === STAGE.QA) {
        const modal = this.getExportModal();
        if (modal) {
          modal.updateData(this.canvasComponent.data);
          modal.open();
        }
      } else {
        await this.advanceToWorkflowStage((this.currentStage + 1) as WorkflowStage);
      }
    });
  }
}
