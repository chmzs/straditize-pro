import { DiagramData } from '../types/pollen';
import { RpcClient } from '../services/RpcClient';
import {
  AgeDepthModelInspectionData,
  DatingPoint,
  CalibKind,
  CalibMarker,
  MappedSamplesData,
} from './agedepth/types';
import { AgeDepthCanvas } from './agedepth/AgeDepthCanvas';
import { AgeDepthDatingTable } from './agedepth/AgeDepthDatingTable';
import { AgeDepthController } from './agedepth/AgeDepthController';
import { createAgeDepthModalHtml } from './agedepth/AgeDepthTemplate';
import { notifyError } from '../ui/feedback';

export type {
  AgeDepthModelInspectionData,
  DatingPoint,
  CalibKind,
  CalibMarker,
};

/**
 * 年代-深度模型视觉检查与解译弹窗 (AgeDepthModal)。
 *
 * 现代架构重构：
 * - AgeDepthCanvas: 负责视口、Canvas 渲染、控制点与标定点交互。
 * - AgeDepthDatingTable: 负责钻孔实测年代数据表、结果大表、侧边预览表及地质事件。
 * - AgeDepthController: 负责与后端 RPC 交互、环境探测、WebR 算力包与状态同步。
 * - AgeDepthModal: 组装容器，负责弹窗生命周期与子组件协调。
 */
export class AgeDepthModal {
  private container: HTMLElement;
  private pollenData: DiagramData | null = null;
  private rpcClient: RpcClient;
  private onApplyAgeModel: (model: AgeDepthModelInspectionData) => void;
  private onSamplesChanged?: (samples?: DiagramData['samples'], samplesEpoch?: number) => void;

  private modalEl: HTMLElement | null = null;
  private canvasComp: AgeDepthCanvas | null = null;
  private tableComp: AgeDepthDatingTable | null = null;
  private controller: AgeDepthController | null = null;
  private disposers: Array<() => void> = [];
  private rangeManualOverride: boolean = false;

  constructor(
    container: HTMLElement,
    pollenData: DiagramData,
    rpcClient: RpcClient,
    onApplyAgeModel: (model: AgeDepthModelInspectionData) => void,
    onSamplesChanged?: (samples?: DiagramData['samples'], samplesEpoch?: number) => void
  ) {
    this.container = container;
    this.pollenData = pollenData;
    this.rpcClient = rpcClient;
    this.onApplyAgeModel = onApplyAgeModel;
    this.onSamplesChanged = onSamplesChanged;
  }

  public open(latestData?: DiagramData): void {
    if (latestData) {
      this.pollenData = latestData;
    }
    this.close();

    const modal = document.createElement('div');
    modal.className = 'modal-backdrop';
    modal.innerHTML = createAgeDepthModalHtml();
    this.container.appendChild(modal);
    this.modalEl = modal;

    const canvasEl = modal.querySelector('#ad-inspection-canvas') as HTMLCanvasElement;

    // 1. 初始化子模块
    this.canvasComp = new AgeDepthCanvas(modal, canvasEl, {
      onModelRefitted: () => {
        const insp = this.canvasComp?.getInspectionData() || null;
        this.tableComp?.setInspectionData(insp);
        void this.syncCurrentModel(insp);
      },
      onCalibMarkersChanged: () => {
        this.canvasComp?.updateCalibReadout();
        this.canvasComp?.updateCalibChecklist();
      },
      onDatingPointPicked: () => {
        const points = this.canvasComp?.getDatingPoints() || [];
        this.tableComp?.setDatingPoints(points);
      },
      onExcludeBoxesChanged: () => {
        this.canvasComp?.updateExcludeCount();
      },
      onControlPointsChanged: (points) => {
        this.tableComp?.setControlPoints(points);
        this.deriveAndSetMappedSamples();
      },
    });

    this.tableComp = new AgeDepthDatingTable(modal, {
      onModelModified: () => {
        this.canvasComp?.syncPxPointsFromModel();
        this.canvasComp?.renderCanvas();
        this.deriveAndSetMappedSamples();
        const insp = this.canvasComp?.getInspectionData();
        void this.syncCurrentModel(insp);
      },
      onDatingPointsChanged: (points) => {
        this.canvasComp?.setDatingPoints(points);
        this.canvasComp?.renderCanvas();
      },
      onControlPointModified: (idx, age, depth) => {
        this.canvasComp?.updateControlPointAgeDepth(idx, age, depth);
        this.deriveAndSetMappedSamples();
        void this.syncCurrentModel(this.canvasComp?.getInspectionData());
      },
      onControlPointDeleted: (idx) => {
        this.canvasComp?.deleteControlPointByIndex(idx);
        this.deriveAndSetMappedSamples();
        void this.syncCurrentModel(this.canvasComp?.getInspectionData());
      },
      onControlPointAdded: (age, depth, kind) => {
        this.canvasComp?.addControlPointAgeDepth(age, depth, kind);
        this.deriveAndSetMappedSamples();
        void this.syncCurrentModel(this.canvasComp?.getInspectionData());
      },
      onRequestSyncModel: async () => {
        const insp = this.tableComp?.getInspectionData() || this.canvasComp?.getInspectionData();
        await this.syncCurrentModel(insp);
      },
      onSwitchTab: (tab) => this.switchTab(tab),
      onSamplesModified: async (mappedSamples) => {
        this.canvasComp?.setMappedSamples(mappedSamples);
        this.canvasComp?.renderCanvas();
        if (this.controller) {
          await this.controller.handleSyncToSamples(mappedSamples);
          if (this.pollenData && mappedSamples?.depths) {
            const rawAxis = (this.pollenData.calibration?.primaryAxis ?? 'age').trim().toLowerCase();
            const isAgeAxis = rawAxis === 'age';
            // 同步主界面 samples 结构，确保当主轴为年代时物理标定 Y 坐标 depth 不被覆盖
            this.pollenData.samples = mappedSamples.depths.map((d, i) => {
              const existing = this.pollenData?.samples?.[i];
              const ageEst = mappedSamples.age_est[i];
              return {
                row_px: existing?.row_px ?? 0,
                depth: isAgeAxis ? (existing?.depth ?? ageEst) : d,
                depth_est: d,
                horizon_id: mappedSamples.horizon_id?.[i] ?? `H${String(i + 1).padStart(4, '0')}`,
                age: ageEst,
                age_est: ageEst,
                age_lower: mappedSamples.age_lower?.[i],
                age_upper: mappedSamples.age_upper?.[i],
                source: existing?.source ?? 'manual',
              };
            });
          }
          this.onSamplesChanged?.();
        }
      },
      onSedRateVariableChanged: async (colName: string) => {
        if (!colName) {
          this.tableComp?.renderSedRateProfile();
          return;
        }
        const depths = this.tableComp?.getCurrentProfileDepths() || [];
        if (depths.length === 0) return;

        try {
          const res = await this.rpcClient.call<any, any>('core.extractGridValues', { depths });
          const rows = Array.isArray(res?.data) ? res.data : null;
          if (rows) {
            let validCount = 0;
            const vals = rows.map((r: any) => {
              const v = r[colName];
              if (typeof v === 'number' && Number.isFinite(v)) {
                validCount++;
                return v;
              }
              return 0;
            });
            if (validCount === 0) {
              this.tableComp?.setVariableError(
                colName,
                '该列尚未完成数字化或 X 刻度标定，无有效数值'
              );
              return;
            }
            this.tableComp?.setVariableValues(colName, depths, vals);
          } else {
            this.tableComp?.setVariableError(colName, '后端未返回有效网格数据');
          }
        } catch (err: any) {
          const msg = err?.message || String(err);
          this.tableComp?.setVariableError(colName, msg);
          notifyError(`提取 ${colName} 通量数据失败：${msg}`);
        }
      },
    });

    const primaryAxis = this.pollenData?.calibration?.primaryAxis === 'age' ? 'age' : 'depth';
    this.tableComp.setPrimaryAxis(primaryAxis);
    this.tableComp.setCoordinateConverters(
      (x, y) => this.canvasComp?.pxToAgeDepth(x, y) ?? null,
      (age, depth) => this.canvasComp?.ageDepthToPx(age, depth) ?? null
    );

    if (this.pollenData?.columns) {
      const validCols = this.pollenData.columns
        .filter((c) => c && c.name && c.name.trim().length > 0)
        .map((c) => ({ id: c.id, name: c.name, unit: c.unit || '' }));
      this.tableComp.setAvailableColumns(validCols);
    }

    this.controller = new AgeDepthController(modal, this.rpcClient, {
      onImageLoaded: (img, label) => {
        if (!this.canvasComp || !this.tableComp) return;
        this.canvasComp.setBgImage(img);
        const loadingZone = modal.querySelector('#ad-loading-zone') as HTMLElement | null;
        if (loadingZone) loadingZone.style.display = 'none';
        const emptyZone = modal.querySelector('#ad-empty-drop-zone') as HTMLElement | null;
        if (emptyZone) emptyZone.style.display = 'none';

        this.rangeManualOverride = false;
        const lbl = modal.querySelector('#ad-current-source-label');
        if (lbl) lbl.textContent = label;
        const replaceBtn = modal.querySelector('#ad-btn-replace-image') as HTMLElement | null;
        if (replaceBtn) replaceBtn.style.display = 'inline-flex';

        this.canvasComp.setInspectionData(null);
        this.tableComp.setInspectionData(null);
        this.canvasComp.setMappedSamples(null);
        this.tableComp.setMappedSamples(null);
        this.canvasComp.clearExcludeBoxes();

        if (label.startsWith('范例:')) {
          this.canvasComp.seedCalibration(img.naturalWidth, img.naturalHeight);
          const inpAL = modal.querySelector('#ad-inp-age-left') as HTMLInputElement | null;
          const inpAR = modal.querySelector('#ad-inp-age-right') as HTMLInputElement | null;
          const inpDT = modal.querySelector('#ad-inp-depth-top') as HTMLInputElement | null;
          const inpDB = modal.querySelector('#ad-inp-depth-bottom') as HTMLInputElement | null;
          if (label.toUpperCase().includes('BCHRON')) {
            if (inpAL) inpAL.value = '0';
            if (inpAR) inpAR.value = '10000';
            if (inpDT) inpDT.value = '0';
            if (inpDB) inpDB.value = '250';
          } else {
            // Default Bacon
            if (inpAL) inpAL.value = '3000';
            if (inpAR) inpAR.value = '0';
            if (inpDT) inpDT.value = '0';
            if (inpDB) inpDB.value = '150';
          }
          this.canvasComp.updateCalibReadout();
          this.canvasComp.updateCalibChecklist();
        } else {
          this.canvasComp.startCalibration();
        }
        this.canvasComp.fitViewport();
        this.canvasComp.renderCanvas();
      },
      onSessionModelRestored: (payload) => {
        if (!this.canvasComp || !this.tableComp) return;
        this.canvasComp.setBgImage(payload.img);
        const loadingZone = modal.querySelector('#ad-loading-zone') as HTMLElement | null;
        if (loadingZone) loadingZone.style.display = 'none';
        const emptyZone = modal.querySelector('#ad-empty-drop-zone') as HTMLElement | null;
        if (emptyZone) emptyZone.style.display = 'none';
        this.rangeManualOverride = false;
        const lbl = modal.querySelector('#ad-current-source-label');
        if (lbl) lbl.textContent = '已载入工程年代图';
        const replaceBtn = modal.querySelector('#ad-btn-replace-image') as HTMLElement | null;
        if (replaceBtn) replaceBtn.style.display = 'inline-flex';

        const cs = payload.calibState;
        const restoredOrientation =
          cs?.axis_orientation || payload.inspection?.metadata?.axis_orientation || 'x_age_y_depth';
        const orientStdEl = modal.querySelector('#ad-orient-std') as HTMLInputElement | null;
        const orientRevEl = modal.querySelector('#ad-orient-rev') as HTMLInputElement | null;
        if (orientStdEl && orientRevEl) {
          orientStdEl.checked = restoredOrientation !== 'x_depth_y_age';
          orientRevEl.checked = restoredOrientation === 'x_depth_y_age';
        }
        if (cs && Array.isArray(cs.calib_markers) && cs.calib_markers.length === 4) {
          this.canvasComp.setCalibMarkers(
            cs.calib_markers.map((m: any) => ({
              kind: m.kind,
              x: Number(m.x),
              y: Number(m.y),
            }))
          );
          this.canvasComp.setCalibPicking(false);
        } else if (
          cs &&
          Array.isArray(cs.age_px) &&
          cs.age_px.length === 2 &&
          Array.isArray(cs.depth_px) &&
          cs.depth_px.length === 2
        ) {
          const padX = payload.img.naturalWidth * 0.022;
          const padY = payload.img.naturalHeight * 0.022;
          if (restoredOrientation === 'x_depth_y_age') {
            this.canvasComp.setCalibMarkers([
              { kind: 'ageA', x: Number(cs.depth_px[0]) - padX, y: Number(cs.age_px[0]) },
              { kind: 'ageB', x: Number(cs.depth_px[0]) - padX, y: Number(cs.age_px[1]) },
              { kind: 'depthA', x: Number(cs.depth_px[0]), y: Number(cs.age_px[0]) + padY },
              { kind: 'depthB', x: Number(cs.depth_px[1]), y: Number(cs.age_px[0]) + padY },
            ]);
          } else {
            this.canvasComp.setCalibMarkers([
              { kind: 'ageA', x: Number(cs.age_px[0]), y: Number(cs.depth_px[1]) + padY },
              { kind: 'ageB', x: Number(cs.age_px[1]), y: Number(cs.depth_px[1]) + padY },
              { kind: 'depthA', x: Number(cs.age_px[0]) - padX, y: Number(cs.depth_px[0]) },
              { kind: 'depthB', x: Number(cs.age_px[0]) - padX, y: Number(cs.depth_px[1]) },
            ]);
          }
          this.canvasComp.setCalibPicking(false);
        } else {
          this.canvasComp.seedCalibration(payload.img.naturalWidth, payload.img.naturalHeight);
        }

        if (cs) {
          if (Array.isArray(cs.age_vals) && cs.age_vals.length === 2) {
            const inpL = modal.querySelector('#ad-inp-age-left') as HTMLInputElement | null;
            const inpR = modal.querySelector('#ad-inp-age-right') as HTMLInputElement | null;
            if (inpL) inpL.value = String(cs.age_vals[0]);
            if (inpR) inpR.value = String(cs.age_vals[1]);
          }
          if (Array.isArray(cs.depth_vals) && cs.depth_vals.length === 2) {
            const inpT = modal.querySelector('#ad-inp-depth-top') as HTMLInputElement | null;
            const inpB = modal.querySelector('#ad-inp-depth-bottom') as HTMLInputElement | null;
            if (inpT) inpT.value = String(cs.depth_vals[0]);
            if (inpB) inpB.value = String(cs.depth_vals[1]);
          }
          if (Array.isArray(cs.exclude_boxes)) {
            this.canvasComp.setExcludeBoxes(
              cs.exclude_boxes.map((b: number[]) => [b[0], b[1], b[2], b[3]])
            );
            this.canvasComp.updateExcludeCount();
          }
          this.canvasComp.updateCalibChecklist();
          this.canvasComp.updateCalibReadout();
        }

        if (payload.inspection) {
          this.canvasComp.setInspectionData(payload.inspection);
          this.tableComp.setInspectionData(payload.inspection);
          this.tableComp.setControlPoints(this.canvasComp.getControlPoints());
          if (payload.mapped_samples) {
            this.canvasComp.setMappedSamples(payload.mapped_samples);
            this.tableComp.setMappedSamples(payload.mapped_samples);
          } else if (this.pollenData?.samples?.length) {
            this.deriveAndSetMappedSamples();
          }
          if (this.pollenData?.samples?.length) {
            this.tableComp.setTableMode('samples');
          }
          const statusEl = modal.querySelector('#ad-status-msg');
          if (statusEl) {
            statusEl.textContent = `已从工程还原年代模型（${(payload.inspection.depths || []).length} 个深度层位）`;
          }
        }
        this.canvasComp.fitViewport();
        this.canvasComp.renderCanvas();
      },
      onExtractionSuccess: (res) => {
        if (!this.canvasComp || !this.tableComp) return;
        this.canvasComp.setInspectionData(res.inspection);
        this.canvasComp.setMappedSamples(res.mapped_samples);
        this.tableComp.setInspectionData(res.inspection);
        this.tableComp.setMappedSamples(res.mapped_samples);
        this.tableComp.setControlPoints(this.canvasComp.getControlPoints());
        // 提取成功后表格应落在「花粉样品层位表」（9 列，含速率±SE）——
        // 这是用户此刻要看的东西；控制点表（7 列）是"三线点"阶段的视图。
        // 与「从工程还原」路径同口径（下方 payload.inspection 分支早就是这么做的），
        // 此前漏了这一步，导致 #205 里提取后仍停在 7 列控制点表。
        if (res.mapped_samples?.depths?.length) {
          this.tableComp.setTableMode('samples');
        }
        this.canvasComp.renderCanvas();
      },
      onLocalBaconSuccess: (res) => {
        if (!this.canvasComp || !this.tableComp) return;
        this.canvasComp.setInspectionData(res.inspection);
        this.canvasComp.setMappedSamples(res.mapped_samples);
        this.tableComp.setInspectionData(res.inspection);
        this.tableComp.setMappedSamples(res.mapped_samples);
        this.tableComp.setControlPoints(this.canvasComp.getControlPoints());
        this.canvasComp.renderCanvas();
        this.switchTab('visual');
      },
      onSamplesSynced: (samples, samplesEpoch) => {
        this.onSamplesChanged?.(samples as DiagramData['samples'], samplesEpoch);
      },
    });

    // 2. 绑定装配胶水事件
    this.bindModalEvents();

    // 3. 初始状态同步
    this.canvasComp.updateExcludeCount();
    this.canvasComp.updateCalibChecklist();
    // 性能优化：不再在弹窗打开时同步探测外部 R 环境（Windows 下执行 Rscript 耗时 4s+ 且阻塞后端），
    // 改在用户切换到「测年与建模」Tab 时按需懒加载触发
    this.controller.setupSseListener();
    this.syncFromPollenData();

    void this.controller.restoreExistingSessionModel();
  }

  /**
   * 与主图谱 Y 轴物理标定与性质无缝对接（步骤 3 深度/年代/单位/区间同步）。
   */
  private syncFromPollenData(): void {
    if (!this.modalEl || !this.pollenData) return;
    const modal = this.modalEl;
    const cal = this.pollenData.calibration;
    const badgeEl = modal.querySelector('#ad-ycal-sync-badge') as HTMLElement | null;
    const hintEl = modal.querySelector('#ad-ycal-sync-hint') as HTMLElement | null;
    const inpDepthUnit = modal.querySelector('#ad-inp-depth-unit') as HTMLInputElement | null;
    const inpAgeUnit = modal.querySelector('#ad-inp-age-unit') as HTMLInputElement | null;
    const inpDepthTop = modal.querySelector('#ad-inp-depth-top') as HTMLInputElement | null;
    const inpDepthBot = modal.querySelector('#ad-inp-depth-bottom') as HTMLInputElement | null;
    const inpRangeMin = modal.querySelector('#ad-inp-range-min') as HTMLInputElement | null;
    const inpRangeMax = modal.querySelector('#ad-inp-range-max') as HTMLInputElement | null;
    const inpAgeLeft = modal.querySelector('#ad-inp-age-left') as HTMLInputElement | null;
    const inpAgeRight = modal.querySelector('#ad-inp-age-right') as HTMLInputElement | null;

    if (!cal || !cal.isCalibrated) {
      if (badgeEl) {
        badgeEl.textContent = '主图未标定';
        badgeEl.style.background = 'rgba(239, 68, 68, 0.1)';
        badgeEl.style.color = 'var(--accent-red)';
      }
      if (hintEl) {
        hintEl.textContent = '当前图谱 Y 轴尚未在步骤 3 完成标定，可先手动填报标定值与提取范围。';
      }
      return;
    }

    const rawAxis = (cal.primaryAxis ?? 'age').trim().toLowerCase();
    const isAgeAxis = rawAxis === 'age';
    const isDepthAxis = rawAxis === 'depth' || (!isAgeAxis && rawAxis !== 'code');
    const unit = (cal.unit || '').trim();

    if (isDepthAxis) {
      if (badgeEl) {
        badgeEl.textContent = '已对接 Y 轴 (深度)';
        badgeEl.style.background = 'rgba(16, 185, 129, 0.1)';
        badgeEl.style.color = 'var(--status-success)';
      }
      const depthUnit = unit || 'cm';
      if (inpDepthUnit) inpDepthUnit.value = depthUnit;

      const topVal = cal.top_cm;
      const botVal = cal.bottom_cm;
      if (topVal !== null && botVal !== null && Number.isFinite(topVal) && Number.isFinite(botVal)) {
        if (inpDepthTop) inpDepthTop.value = String(topVal);
        if (inpDepthBot) inpDepthBot.value = String(botVal);
        const minD = Math.min(topVal, botVal);
        const maxD = Math.max(topVal, botVal);
        if (inpRangeMin) inpRangeMin.value = String(minD);
        if (inpRangeMax) inpRangeMax.value = String(maxD);
        if (hintEl) {
          hintEl.textContent = `已自动同步主图 Y 轴深度区间：${topVal} ~ ${botVal} ${depthUnit}，提取范围已对齐 [${minD}, ${maxD}]。`;
        }
      }
    } else if (isAgeAxis) {
      if (badgeEl) {
        badgeEl.textContent = '已对接 Y 轴 (年代)';
        badgeEl.style.background = 'rgba(59, 130, 246, 0.1)';
        badgeEl.style.color = 'var(--accent-blue)';
      }
      const ageUnit = unit || 'cal yrBP';
      if (inpAgeUnit) inpAgeUnit.value = ageUnit;

      const topVal = cal.top_cm;
      const botVal = cal.bottom_cm;
      if (topVal !== null && botVal !== null && Number.isFinite(topVal) && Number.isFinite(botVal)) {
        const older = Math.max(topVal, botVal);
        const younger = Math.min(topVal, botVal);
        if (inpAgeLeft) inpAgeLeft.value = String(older);
        if (inpAgeRight) inpAgeRight.value = String(younger);
        if (hintEl) {
          hintEl.textContent = `主图 Y 轴为年代轴（${older} ~ ${younger} ${ageUnit}），模型将用于层位反演深度。`;
        }
      }
    }

    if (this.pollenData.samples?.length && this.tableComp?.getInspectionData()) {
      this.deriveAndSetMappedSamples();
      this.tableComp.setTableMode('points');
      modal.querySelector('#ad-tbl-view-points')?.classList.add('active');
      modal.querySelector('#ad-tbl-view-samples')?.classList.remove('active');
    }

    this.tableComp?.updateTableHeaders();
    this.tableComp?.renderFullDataTable();
  }

  /**
   * 从主图谱共识层位与当前年代模型中自动派生 MappedSamplesData，
   * 确保图 2（花粉样品层位）与图 1（年代深度点表）无缝打通
   */
  private deriveAndSetMappedSamples(): void {
    if (!this.pollenData?.samples?.length || !this.tableComp) return;
    const insp = this.tableComp.getInspectionData();
    if (!insp || !insp.depths || insp.depths.length < 2) return;

    const rawAxis = (this.pollenData.calibration?.primaryAxis ?? 'age').trim().toLowerCase();
    const isAgeAxis = rawAxis === 'age';

    const depths: number[] = [];
    const ageEst: number[] = [];
    const ageLower: number[] = [];
    const ageUpper: number[] = [];
    const horizonIds: string[] = [];

    for (let i = 0; i < this.pollenData.samples.length; i++) {
      const s = this.pollenData.samples[i];
      const hid = s.horizon_id || ('H' + String(i + 1).padStart(4, '0'));
      horizonIds.push(hid);

      let a = s.age_est ?? s.age;
      let d = s.depth;

      if (isAgeAxis) {
        if (a === null || a === undefined) a = d ?? 0;
        const estD = this.tableComp.invertDepthFromAge(a);
        depths.push(Math.round(estD * 1000) / 1000);
        ageEst.push(a);
        const estLower = this.tableComp.interpAgeAtDepth(estD, 'lower');
        const estUpper = this.tableComp.interpAgeAtDepth(estD, 'upper');
        ageLower.push(Math.round(estLower * 1000) / 1000);
        ageUpper.push(Math.round(estUpper * 1000) / 1000);
      } else {
        if (d === null || d === undefined) d = 0;
        const estA = this.tableComp.interpAgeAtDepth(d, 'mean');
        const estLower = this.tableComp.interpAgeAtDepth(d, 'lower');
        const estUpper = this.tableComp.interpAgeAtDepth(d, 'upper');
        depths.push(d);
        ageEst.push(Math.round(estA * 1000) / 1000);
        ageLower.push(Math.round(estLower * 1000) / 1000);
        ageUpper.push(Math.round(estUpper * 1000) / 1000);
      }
    }

    const mapped: MappedSamplesData = {
      depths,
      age_est: ageEst,
      age_lower: ageLower,
      age_upper: ageUpper,
      horizon_id: horizonIds,
    };
    this.canvasComp?.setMappedSamples(mapped);
    this.tableComp?.setMappedSamples(mapped);
    this.tableComp.setMappedSamples(mapped);
  }

  private async syncCurrentModel(
    insp: AgeDepthModelInspectionData | null | undefined
  ): Promise<void> {
    if (!insp || !this.controller) return;
    const calibState = this.canvasComp
      ? this.controller.collectCalibState(
          this.canvasComp.getCalibMarkers(),
          this.canvasComp.getExcludeBoxes()
        )
      : null;
    await this.controller.syncModelToBackend(insp, calibState);
  }

  public close(): void {
    const insp = this.canvasComp?.getInspectionData();
    void this.syncCurrentModel(insp);

    this.disposers.forEach((fn) => {
      try {
        fn();
      } catch {
        /* teardown must not throw */
      }
    });
    this.disposers = [];

    this.canvasComp?.dispose();
    this.canvasComp = null;

    this.controller?.dispose();
    this.controller = null;

    this.tableComp = null;

    if (this.modalEl) {
      this.modalEl.remove();
      this.modalEl = null;
    }
  }

  private switchTab(tab: 'visual' | 'table' | 'modeling'): void {
    if (!this.modalEl) return;
    const btnVisual = this.modalEl.querySelector('#ad-tab-btn-visual') as HTMLElement | null;
    const btnTable = this.modalEl.querySelector('#ad-tab-btn-table') as HTMLElement | null;
    const btnModeling = this.modalEl.querySelector('#ad-tab-btn-modeling') as HTMLElement | null;
    const pVisual = this.modalEl.querySelector('#ad-tab-panel-visual') as HTMLElement | null;
    const pTable = this.modalEl.querySelector('#ad-tab-panel-table') as HTMLElement | null;
    const pModeling = this.modalEl.querySelector('#ad-tab-panel-modeling') as HTMLElement | null;

    const tabs: Array<[HTMLElement | null, string]> = [
      [btnVisual, 'visual'],
      [btnTable, 'table'],
      [btnModeling, 'modeling'],
    ];
    tabs.forEach(([btn, name]) => {
      btn?.classList.toggle('active', name === tab);
      btn?.setAttribute('aria-selected', name === tab ? 'true' : 'false');
    });

    if (pVisual) pVisual.style.display = 'none';
    if (pTable) pTable.style.display = 'none';
    if (pModeling) pModeling.style.display = 'none';

    if (tab === 'visual') {
      if (pVisual) pVisual.style.display = 'flex';
      this.canvasComp?.renderCanvas();
      this.tableComp?.updateMappingTable();
    } else if (tab === 'table') {
      if (pTable) pTable.style.display = 'flex';
      this.tableComp?.renderFullDataTable();
    } else if (pModeling) {
      pModeling.style.display = 'flex';
      void this.controller?.checkLocalR();
      void this.controller?.checkComponentStatus();
    }
  }

  private bindModalEvents(): void {
    if (!this.modalEl) return;
    const modal = this.modalEl;

    // 关闭与取消
    modal.querySelector('#ad-close-btn')?.addEventListener('click', () => this.close());
    modal.querySelector('#ad-btn-cancel')?.addEventListener('click', () => this.close());

    // 选项卡切换
    modal.querySelector('#ad-tab-btn-visual')?.addEventListener('click', () => this.switchTab('visual'));
    modal.querySelector('#ad-tab-btn-table')?.addEventListener('click', () => this.switchTab('table'));
    modal.querySelector('#ad-tab-btn-modeling')?.addEventListener('click', () => this.switchTab('modeling'));

    // 视觉复选框
    modal.querySelector('#ad-chk-curve')?.addEventListener('change', (e) => {
      this.canvasComp?.setDisplayOptions({ showCurve: (e.target as HTMLInputElement).checked });
    });
    modal.querySelector('#ad-chk-envelope')?.addEventListener('change', (e) => {
      this.canvasComp?.setDisplayOptions({ showEnvelope: (e.target as HTMLInputElement).checked });
    });
    modal.querySelector('#ad-chk-horizons')?.addEventListener('change', (e) => {
      this.canvasComp?.setDisplayOptions({ showPollenHorizons: (e.target as HTMLInputElement).checked });
    });
    modal.querySelector('#ad-rng-opacity')?.addEventListener('input', (e) => {
      const v = parseFloat((e.target as HTMLInputElement).value) || 0.65;
      this.canvasComp?.setDisplayOptions({ overlayOpacity: v });
    });

    // 缩放操作
    modal.querySelector('#ad-btn-zoom-in')?.addEventListener('click', () => this.canvasComp?.zoomAtCentre(true));
    modal.querySelector('#ad-btn-zoom-out')?.addEventListener('click', () => this.canvasComp?.zoomAtCentre(false));
    modal.querySelector('#ad-btn-zoom-fit')?.addEventListener('click', () => {
      this.canvasComp?.fitViewport();
      this.canvasComp?.renderCanvas();
    });
    modal.querySelector('#ad-btn-zoom-100')?.addEventListener('click', () => this.canvasComp?.reset100());

    // 浮动交互工具条模式切换
    modal.querySelectorAll('.ad-fmode-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        modal.querySelectorAll('.ad-fmode-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        const mode = btn.getAttribute('data-fmode') as any;
        if (mode && this.canvasComp) this.canvasComp.setActiveFMode(mode);
      });
    });

    // 编辑控制目标 (中位线/下界Min/上界Max)
    modal.querySelector('#ad-sel-edit-target')?.addEventListener('change', (e) => {
      const target = (e.target as HTMLSelectElement).value as 'curve' | 'min' | 'max';
      this.canvasComp?.setEditTarget(target);
    });

    // 物理单位变更监听
    (['ad-inp-depth-unit', 'ad-inp-age-unit'] as const).forEach((id) => {
      modal.querySelector(`#${id}`)?.addEventListener('input', () => {
        this.tableComp?.updateTableHeaders();
        this.tableComp?.renderFullDataTable();
        this.canvasComp?.renderCanvas();
      });
    });

    // 四点标定按钮与输入
    modal.querySelector('#ad-btn-calib-start')?.addEventListener('click', () => this.canvasComp?.startCalibration());
    modal.querySelector('#ad-btn-calib-reset')?.addEventListener('click', () => this.canvasComp?.resetCalibration());
    modal.querySelector('#ad-chk-age-log')?.addEventListener('change', () => this.canvasComp?.updateCalibReadout());
    modal.querySelector('#ad-chk-depth-log')?.addEventListener('change', () => this.canvasComp?.updateCalibReadout());
    const syncRangeFromDepthCalib = () => {
      const inpDT = modal.querySelector('#ad-inp-depth-top') as HTMLInputElement | null;
      const inpDB = modal.querySelector('#ad-inp-depth-bottom') as HTMLInputElement | null;
      const inpRMin = modal.querySelector('#ad-inp-range-min') as HTMLInputElement | null;
      const inpRMax = modal.querySelector('#ad-inp-range-max') as HTMLInputElement | null;
      if (!inpDT || !inpDB || !inpRMin || !inpRMax) return;
      const d1 = Number(inpDT.value);
      const d2 = Number(inpDB.value);
      if (!Number.isFinite(d1) || !Number.isFinite(d2) || inpDT.value.trim() === '' || inpDB.value.trim() === '') return;
      const bothEmpty = inpRMin.value.trim() === '' && inpRMax.value.trim() === '';
      if (!this.rangeManualOverride || bothEmpty) {
        inpRMin.value = String(Math.min(d1, d2));
        inpRMax.value = String(Math.max(d1, d2));
        this.rangeManualOverride = false;
      }
    };
    (['ad-inp-range-min', 'ad-inp-range-max'] as const).forEach((id) =>
      modal.querySelector(`#${id}`)?.addEventListener('input', () => {
        const inpRMin = modal.querySelector('#ad-inp-range-min') as HTMLInputElement | null;
        const inpRMax = modal.querySelector('#ad-inp-range-max') as HTMLInputElement | null;
        this.rangeManualOverride = Boolean(inpRMin?.value.trim() || inpRMax?.value.trim());
      })
    );
    (['ad-inp-age-left', 'ad-inp-age-right', 'ad-inp-depth-top', 'ad-inp-depth-bottom'] as const).forEach(
      (id) => modal.querySelector(`#${id}`)?.addEventListener('input', () => {
        this.canvasComp?.updateCalibReadout();
        if (id === 'ad-inp-depth-top' || id === 'ad-inp-depth-bottom') {
          syncRangeFromDepthCalib();
        }
      })
    );
    modal.querySelectorAll('input[name="ad-axis-orient"]').forEach((el) =>
      el.addEventListener('change', () => {
        this.canvasComp?.updateCalibChecklist();
        this.canvasComp?.updateCalibReadout();
        this.canvasComp?.renderCanvas();
      })
    );

    // 排除笔刷
    modal.querySelector('#ad-btn-exclude-add')?.addEventListener('click', () => this.canvasComp?.toggleExcludeArmed());
    modal.querySelector('#ad-btn-exclude-clear')?.addEventListener('click', () => this.canvasComp?.clearExcludeBoxes());

    // 载入范例下拉
    const adSampleSelect = modal.querySelector('#ad-select-sample') as HTMLSelectElement | null;
    adSampleSelect?.addEventListener('change', () => {
      const key = adSampleSelect.value;
      if (key) {
        this.controller?.loadSampleImage(key);
        adSampleSelect.value = '';
      }
    });

    // 本地文件上传：唯一入口是画布中央的 #ad-btn-center-browse。
    // 右侧控制栏原有一个「上传本地图谱」按钮指向同一个 input，与它完全重复，已随该块删除；
    // 这里不再监听 #ad-btn-upload-file（元素已不存在，监听只会变成死代码）。
    const fileInput = modal.querySelector('#ad-file-input') as HTMLInputElement | null;
    modal.querySelector('#ad-btn-center-browse')?.addEventListener('click', () => fileInput?.click());
    modal.querySelector('#ad-btn-replace-image')?.addEventListener('click', () => {
      this.rangeManualOverride = false;
      const emptyZone = modal.querySelector('#ad-empty-drop-zone') as HTMLElement | null;
      if (emptyZone) emptyZone.style.display = 'flex';
      const canvasEl = modal.querySelector('#ad-inspection-canvas') as HTMLElement | null;
      if (canvasEl) canvasEl.style.display = 'none';
      const replaceBtn = modal.querySelector('#ad-btn-replace-image') as HTMLElement | null;
      if (replaceBtn) replaceBtn.style.display = 'none';
      const lbl = modal.querySelector('#ad-current-source-label');
      if (lbl) lbl.textContent = '未载入';
      this.canvasComp?.setInspectionData(null);
      this.tableComp?.setInspectionData(null);
      this.canvasComp?.setMappedSamples(null);
      this.tableComp?.setMappedSamples(null);
      this.canvasComp?.clearExcludeBoxes();
      this.canvasComp?.resetCalibration();
    });
    fileInput?.addEventListener('change', () => {
      const file = fileInput.files?.[0];
      if (file) this.controller?.handleCustomImageFile(file);
      fileInput.value = '';
    });

    // 拖拽载图。空白区文案一直写着「直接将 … 年代图拖拽至此处」，但这里从未有过
    // dragover/drop 监听——拖进来毫无反应，文案在说谎。挂在容器而不是空白区上：
    // 空白区在图载入后就 display:none 了，挂它等于只在首次可用；挂容器则任何时候
    // 都能拖入替换，与主画布 GeologyCanvas.initDragDrop 的行为一致。
    const dropHost = modal.querySelector('#ad-canvas-container') as HTMLElement | null;
    if (dropHost) {
      // dragover 必须 preventDefault，否则浏览器不会派发 drop（默认行为是拒绝投放）。
      const allowDrop = (e: DragEvent) => {
        e.preventDefault();
        e.stopPropagation();
        if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
        dropHost.style.borderColor = 'var(--accent-blue)';
      };
      dropHost.addEventListener('dragenter', allowDrop);
      dropHost.addEventListener('dragover', allowDrop);
      dropHost.addEventListener('dragleave', (e) => {
        e.preventDefault();
        e.stopPropagation();
        // 只有真正离开容器才复位；在子元素间移动会连续触发 dragleave。
        if (e.target === dropHost) dropHost.style.borderColor = '';
      });
      dropHost.addEventListener('drop', (e) => {
        e.preventDefault();
        e.stopPropagation();
        dropHost.style.borderColor = '';
        const file = e.dataTransfer?.files?.[0];
        if (!file) return;
        if (!file.type.startsWith('image/')) {
          // 如实拒绝，不静默吞掉：用户拖错了文件必须知道为什么没反应。
          notifyError(`「${file.name}」不是图片文件，请拖入 PNG / JPG / WebP 年代图。`);
          return;
        }
        this.controller?.handleCustomImageFile(file);
      });
    }

    // 运行视觉提取
    modal.querySelector('#ad-btn-extract')?.addEventListener('click', () => {
      if (!this.canvasComp || !this.controller) return;
      void this.controller.executeExtraction({
        calibMarkers: this.canvasComp.getCalibMarkers(),
        excludeBoxes: this.canvasComp.getExcludeBoxes(),
        markerMap: this.canvasComp.markerMap(),
      });
    });

    // 手动描点模式（跳过自动识别）
    modal.querySelector('#ad-btn-manual-mode')?.addEventListener('click', () => {
      if (!this.canvasComp || !this.controller) return;
      const errEl = modal.querySelector('#ad-extract-error') as HTMLElement | null;
      const calibState = this.controller.collectCalibState(
        this.canvasComp.getCalibMarkers(),
        this.canvasComp.getExcludeBoxes()
      );
      if (!calibState) {
        if (errEl) {
          errEl.textContent = '请先完成步骤 ① 的四点标定并填完 4 个坐标轴数值，再开始手动描点。';
          errEl.style.display = 'block';
        }
        return;
      }
      if (errEl) {
        errEl.textContent = '';
        errEl.style.display = 'none';
      }
      this.canvasComp.setActiveFMode('add');
      this.canvasComp.updateFModeUI('add');
      this.canvasComp.setEditTarget('curve');
      this.canvasComp.showHudNotice(
        '已进入手动描点模式：在图上依次点击 ≥2 个均值线控制点即自动拟合保存，完成后点击「确认应用」。'
      );
      const statusEl = modal.querySelector('#ad-status-msg');
      if (statusEl) {
        statusEl.textContent = '手动描点模式：直接点击画布添加 ≥2 个控制点（按 1/2/3 可切换均值/下界/上界）。';
      }
    });

    // 确认应用
    modal.querySelector('#ad-btn-apply')?.addEventListener('click', async () => {
      const inspection = this.canvasComp?.getInspectionData();
      if (!inspection || !inspection.depths || inspection.depths.length < 2) {
        notifyError('请先运行提取，或在手动描点模式下添加至少 2 个控制点。');
        return;
      }
      try {
        await this.syncCurrentModel(inspection);
      } catch (err) {
        console.warn('Sync age model to backend warning:', err);
      }
      this.onApplyAgeModel(inspection);
      this.close();
    });

    // 运行 Bacon 年龄建模
    modal.querySelector('#btn-ad-run-local-r')?.addEventListener('click', () => {
      if (!this.tableComp || !this.controller) return;
      void this.controller.handleRunBaconModeling({
        dates: this.tableComp.getDatingTableData(),
        thickness: this.tableComp.getSelectedThickness(),
        hiatusDepths: this.tableComp.getHiatusDepths(),
        deltaR: this.tableComp.getDeltaR(),
        deltaRStd: this.tableComp.getDeltaRStd(),
      });
    });

    // 导出 geoChronR 脚本
    modal.querySelector('#btn-ad-export-geochronr')?.addEventListener('click', () => {
      this.controller?.exportGeoChronRScript();
    });

    // 导出 Bacon 标准工程包
    modal.querySelector('#btn-ad-export-bacon-pkg')?.addEventListener('click', () => {
      if (!this.tableComp || !this.controller) return;
      void this.controller.handleExportBaconPackage({
        dates: this.tableComp.getDatingTableData(),
        thickness: this.tableComp.getSelectedThickness(),
        hiatusDepths: this.tableComp.getHiatusDepths() || [],
        deltaR: this.tableComp.getDeltaR() ?? null,
        deltaRStd: this.tableComp.getDeltaRStd() ?? null,
      });
    });

    // 回写至采样层位
    modal.querySelector('#btn-ad-writeback-samples')?.addEventListener('click', () => {
      if (!this.controller || !this.tableComp) return;
      void this.controller.handleSyncToSamples(this.tableComp.getMappedSamples());
    });

    // WebR 组件安装与离线导入
    modal.querySelector('#btn-ad-install-webr')?.addEventListener('click', () => {
      void this.controller?.handleInstallComponent();
    });
    const zipInput = modal.querySelector('#inp-ad-webr-zip') as HTMLInputElement | null;
    modal.querySelector('#btn-ad-import-webr-zip')?.addEventListener('click', () => zipInput?.click());
    zipInput?.addEventListener('change', () => {
      const file = zipInput.files?.[0];
      if (file) void this.controller?.handleOfflineZipUpload(file);
    });
  }
}
