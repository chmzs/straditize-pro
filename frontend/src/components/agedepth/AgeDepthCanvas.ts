import { Viewport } from '../../core/Viewport.ts';
import { panDeltaFromArrowKey } from '../canvas/keyBindings.ts';
import { AgeDepthHistory } from './AgeDepthHistory.ts';
import type {
  AgeDepthHistorySnapshot,
  AgeDepthModelInspectionData,
  CalibKind,
  CalibMarker,
  ControlPoint,
  DatingPoint,
  MappedSamplesData,
} from './types.ts';
import {
  CALIB_META,
  CALIB_ORDER,
  CURVE_COLORS,
  EXCLUDE_BOX_COLOR,
  MARKER_HIT_RADIUS,
  strokeWithHalo,
} from './types.ts';

export interface AgeDepthCanvasCallbacks {
  onModelRefitted?: () => void;
  onCalibMarkersChanged?: () => void;
  onDatingPointPicked?: (point: DatingPoint) => void;
  onExcludeBoxesChanged?: () => void;
  onControlPointsChanged?: (points: ControlPoint[]) => void;
  onSelectedControlPointChanged?: (idx: number | null, cp: ControlPoint | null) => void;
}

export class AgeDepthCanvas {
  private container: HTMLElement;
  private canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D | null = null;
  private callbacks: AgeDepthCanvasCallbacks;

  private viewport: Viewport = new Viewport();
  private isSpaceDown: boolean = false;
  private panning: { lastX: number; lastY: number } | null = null;
  private disposers: Array<() => void> = [];

  private bgImage: HTMLImageElement | null = null;
  private inspectionData: AgeDepthModelInspectionData | null = null;
  private mappedSamples: MappedSamplesData | null = null;

  // 四点标定交互状态
  private calibMarkers: CalibMarker[] = [];
  private calibPicking: boolean = false;
  private draggingMarker: number | null = null;

  // 矩形排除区（橡皮擦）
  private excludeBoxes: number[][] = [];
  private excludeArmed: boolean = false;
  private excludeDragStart: { x: number; y: number } | null = null;
  private excludePreview: number[] | null = null;

  // 测年点列表
  private datingPoints: DatingPoint[] = [];

  // 控制点与模式
  private activeFMode: 'adjust' | 'add' | 'delete' | 'pickDate' = 'adjust';
  private editTarget: 'curve' | 'lower' | 'upper' | 'min' | 'max' = 'curve';
  private controlPoints: ControlPoint[] = [];
  private selectedControlPointIndex: number | null = null;
  private hoveredControlPointIndex: number | null = null;
  private draggingControlPoint: number | null = null;

  // 历史撤销重做状态
  private history: AgeDepthHistory = new AgeDepthHistory(50);
  private dragStartSnapshot: AgeDepthHistorySnapshot | null = null;
  private arrowKeyStartSnapshot: AgeDepthHistorySnapshot | null = null;
  private arrowKeyHistoryTimer: number | null = null;
  private hudNoticeTimer: number | null = null;

  // 视觉复选选项
  private showCurve: boolean = true;
  private showEnvelope: boolean = true;
  private showPollenHorizons: boolean = true;
  private overlayOpacity: number = 0.65;

  constructor(
    container: HTMLElement,
    canvas: HTMLCanvasElement,
    callbacks: AgeDepthCanvasCallbacks = {}
  ) {
    this.container = container;
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.callbacks = callbacks;

    this.history.onChange = (canUndo, canRedo) => this.updateHistoryUI(canUndo, canRedo);
    this.bindInteractions();
    this.bindPaneSplitter();
  }

  /**
   * Lets the user drag the divider to re-balance the image pane against the control column.
   *
   * The control column used to be a fixed 330px, which on a 1920px display left the image
   * pane narrower than half the screen -- the figure being digitised is the thing that needs
   * room, and its aspect ratio is not knowable in advance, so a fixed split is always wrong
   * for somebody. The chosen width is persisted per browser so it survives reopening the
   * dialog, and double-clicking the divider restores the default.
   */
  private bindPaneSplitter(): void {
    const splitter = this.container.querySelector('#ad-pane-splitter') as HTMLElement | null;
    const pane = this.container.querySelector('.ad-control-pane') as HTMLElement | null;
    const shell = this.container.querySelector('.agedepth-dialog') as HTMLElement | null;
    if (!splitter || !pane || !shell) return;

    const STORAGE_KEY = 'straditize.agedepth.paneWidth';
    const DEFAULT_PX = 330;
    const MIN_PANE = 260;
    // Never let the control column eat the image pane: cap it at 60% of the dialog.
    const maxPane = () => Math.max(MIN_PANE, shell.clientWidth * 0.6);

    const apply = (px: number) => {
      const clamped = Math.round(Math.min(maxPane(), Math.max(MIN_PANE, px)));
      pane.style.setProperty('--ad-pane-width', `${clamped}px`);
      return clamped;
    };

    const stored = Number(window.localStorage.getItem(STORAGE_KEY));
    if (Number.isFinite(stored) && stored >= MIN_PANE) apply(stored);

    let dragging = false;
    const onMove = (e: MouseEvent) => {
      if (!dragging) return;
      // Width is measured from the dialog's right edge, since the pane is the last column.
      const rect = shell.getBoundingClientRect();
      apply(rect.right - e.clientX);
    };
    const onUp = () => {
      if (!dragging) return;
      dragging = false;
      splitter.classList.remove('is-dragging');
      document.body.classList.remove('ad-pane-resizing');
      const current = Number.parseFloat(
        pane.style.getPropertyValue('--ad-pane-width') || ''
      );
      if (Number.isFinite(current)) {
        window.localStorage.setItem(STORAGE_KEY, String(Math.round(current)));
      }
      // The canvas backing store follows the container size, so re-measure after the drag.
      this.renderCanvas();
    };

    splitter.addEventListener('mousedown', (e) => {
      dragging = true;
      splitter.classList.add('is-dragging');
      document.body.classList.add('ad-pane-resizing');
      e.preventDefault();
    });
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);

    splitter.addEventListener('dblclick', () => {
      window.localStorage.removeItem(STORAGE_KEY);
      apply(DEFAULT_PX);
      this.renderCanvas();
    });

    // Keyboard access: 8px of pointer target is not the only way in.
    splitter.addEventListener('keydown', (e) => {
      const current = Number.parseFloat(
        pane.style.getPropertyValue('--ad-pane-width') || ''
      ) || DEFAULT_PX;
      if (e.key === 'ArrowLeft') {
        apply(current + 24);
        e.preventDefault();
      } else if (e.key === 'ArrowRight') {
        apply(current - 24);
        e.preventDefault();
      } else if (e.key === 'Home') {
        apply(DEFAULT_PX);
        e.preventDefault();
      }
    });

    // Shrinking the dialog must not leave the control column holding 60% of it: the stored
    // absolute width has to be re-clamped against the new cap.
    const onResize = () => {
      const current = Number.parseFloat(
        pane.style.getPropertyValue('--ad-pane-width') || ''
      );
      if (Number.isFinite(current)) apply(current);
      this.renderCanvas();
    };
    window.addEventListener('resize', onResize);
  }

  // --- Getters & Setters ---

  public getBgImage(): HTMLImageElement | null {
    return this.bgImage;
  }

  public setBgImage(img: HTMLImageElement | null): void {
    this.bgImage = img;
    if (img) {
      this.canvas.width = img.naturalWidth;
      this.canvas.height = img.naturalHeight;
      this.canvas.style.display = 'block';
    } else {
      this.canvas.style.display = 'none';
    }
  }

  public getInspectionData(): AgeDepthModelInspectionData | null {
    return this.inspectionData;
  }

  public setInspectionData(data: AgeDepthModelInspectionData | null): void {
    // Control points are the user's manual edits. Rebuilding them from ``px_points`` on
    // every assignment silently discards a drag: the refit callback round-trips through the
    // dating table, which re-assigns this same payload, so each drag point was snapped back
    // to the traced curve it was being edited away from.
    //
    // Rebuild only when the payload is genuinely a different model. A fresh extraction
    // carries a new object identity; a round-trip of the model under edit carries the same
    // reference we already hold.
    const isNewModel = data !== this.inspectionData;
    this.inspectionData = data;
    if (isNewModel) {
      if (Array.isArray(data?.control_points) && data.control_points.length >= 2) {
        this.controlPoints = data.control_points.map((cp, idx) => ({
          id: cp.id || `cp_${idx}`,
          x: Number(cp.x),
          y: Number(cp.y),
          kind: cp.kind,
          ...(cp.depth !== undefined ? { depth: cp.depth } : {}),
          ...(cp.age !== undefined ? { age: cp.age } : {}),
        }));
      } else if (data?.px_points && (data.px_points.x_curve || data.px_points.y_curve)) {
        this.initControlPointsFromPx(data.px_points);
      } else if (Array.isArray(data?.depths) && data.depths.length >= 2) {
        this.controlPoints = this.buildControlPointsFromModelArrays(data);
      } else {
        this.controlPoints = [];
      }
      this.selectedControlPointIndex = null;
      this.history.clear();
      this.notifySelectedControlPoint();
    }
  }

  private notifySelectedControlPoint(): void {
    const idx = this.selectedControlPointIndex;
    const cp = idx !== null && this.controlPoints[idx] ? this.controlPoints[idx] : null;
    this.callbacks.onSelectedControlPointChanged?.(cp ? idx : null, cp);
  }

  public getSelectedControlPointIndex(): number | null {
    return this.selectedControlPointIndex;
  }

  public getMappedSamples(): MappedSamplesData | null {
    return this.mappedSamples;
  }

  public setMappedSamples(samples: MappedSamplesData | null): void {
    this.mappedSamples = samples;
    this.syncMappedSamplesPx();
  }

  public syncMappedSamplesPx(): void {
    if (!this.mappedSamples || this.calibMarkers.length < 4) return;
    const depths = this.mappedSamples.depths;
    const ages = this.mappedSamples.age_est;
    const px_y: number[] = [];
    const px_x_curve: number[] = [];
    for (let i = 0; i < depths.length; i++) {
      if (ages[i] == null || !Number.isFinite(ages[i]) || depths[i] == null || !Number.isFinite(depths[i])) {
        px_y.push(null as unknown as number);
        px_x_curve.push(null as unknown as number);
        continue;
      }
      const pt = this.ageDepthToPx(ages[i], depths[i]);
      if (pt) {
        px_y.push(pt.y);
        px_x_curve.push(pt.x);
      } else {
        px_y.push(null as unknown as number);
        px_x_curve.push(null as unknown as number);
      }
    }
    this.mappedSamples.px_y = px_y;
    this.mappedSamples.px_x_curve = px_x_curve;
  }

  public getCalibMarkers(): CalibMarker[] {
    return this.calibMarkers;
  }

  public setCalibMarkers(markers: CalibMarker[]): void {
    this.calibMarkers = markers;
  }

  public isCalibPicking(): boolean {
    return this.calibPicking;
  }

  public setCalibPicking(picking: boolean): void {
    this.calibPicking = picking;
  }

  public getExcludeBoxes(): number[][] {
    return this.excludeBoxes;
  }

  public setExcludeBoxes(boxes: number[][]): void {
    this.excludeBoxes = boxes;
  }

  public isExcludeArmed(): boolean {
    return this.excludeArmed;
  }

  public getDatingPoints(): DatingPoint[] {
    return this.datingPoints;
  }

  public setDatingPoints(points: DatingPoint[]): void {
    this.datingPoints = points;
  }

  public getActiveFMode(): 'adjust' | 'add' | 'delete' | 'pickDate' {
    return this.activeFMode;
  }

  public setActiveFMode(mode: 'adjust' | 'add' | 'delete' | 'pickDate'): void {
    this.activeFMode = mode;
  }

  public getEditTarget(): 'curve' | 'lower' | 'upper' | 'min' | 'max' {
    return this.editTarget;
  }

  public getControlPoints(): ControlPoint[] {
    return this.controlPoints;
  }

  public setControlPoints(cps: ControlPoint[]): void {
    this.controlPoints = cps.map((cp) => ({ ...cp }));
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
  }

  private buildControlPointsFromModelArrays(data: AgeDepthModelInspectionData): ControlPoint[] {
    const cps: ControlPoint[] = [];
    const depths = data.depths || [];
    const ages = data.ages || [];
    const lowers = data.age_lower || data.age_min || [];
    const uppers = data.age_upper || data.age_max || [];
    for (let i = 0; i < depths.length; i++) {
      const d = depths[i];
      const a = ages[i];
      if (Number.isFinite(d) && Number.isFinite(a)) {
        const pt = this.ageDepthToPx(a, d);
        cps.push({ id: `cp_ext_curve_${i}`, x: pt ? pt.x : 0, y: pt ? pt.y : 0, kind: 'curve', depth: d, age: a });
      }
      const lo = lowers[i];
      if (Number.isFinite(d) && Number.isFinite(lo)) {
        const pt = this.ageDepthToPx(lo, d);
        cps.push({ id: `cp_ext_lower_${i}`, x: pt ? pt.x : 0, y: pt ? pt.y : 0, kind: 'lower', depth: d, age: lo });
      }
      const up = uppers[i];
      if (Number.isFinite(d) && Number.isFinite(up)) {
        const pt = this.ageDepthToPx(up, d);
        cps.push({ id: `cp_ext_upper_${i}`, x: pt ? pt.x : 0, y: pt ? pt.y : 0, kind: 'upper', depth: d, age: up });
      }
    }
    return cps;
  }

  public setExternalModelData(data: AgeDepthModelInspectionData): void {
    this.history.push('粘贴导入外部年代深度数据', this.captureState());
    this.inspectionData = data;
    this.controlPoints = this.buildControlPointsFromModelArrays(data);
    this.selectedControlPointIndex = null;
    this.syncPxPointsFromModel();
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
  }

  public updateControlPointAgeDepth(idx: number, age: number, depth: number): void {
    if (!this.controlPoints[idx]) return;
    const pt = this.ageDepthToPx(age, depth);
    if (!pt && this.controlPoints[idx].depth === undefined) return;
    this.history.push('表格修改控制点', this.captureState());
    this.controlPoints[idx].depth = depth;
    this.controlPoints[idx].age = age;
    if (pt) {
      this.controlPoints[idx].x = pt.x;
      this.controlPoints[idx].y = pt.y;
    }
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
  }

  public updateControlPointsBatch(
    updates: Array<{ idx: number; age: number; depth: number }>
  ): boolean {
    if (!updates.length) return false;
    const mapped: Array<{ idx: number; x: number | null; y: number | null; age: number; depth: number }> = [];
    for (const u of updates) {
      const cp = this.controlPoints[u.idx];
      if (!cp) continue;
      const pt = this.ageDepthToPx(u.age, u.depth);
      if (!pt && cp.depth === undefined) continue;
      mapped.push({ idx: u.idx, x: pt ? pt.x : null, y: pt ? pt.y : null, age: u.age, depth: u.depth });
    }
    if (!mapped.length) return false;
    this.history.push('批量应用表格拐点修改', this.captureState());
    for (const m of mapped) {
      this.controlPoints[m.idx].depth = m.depth;
      this.controlPoints[m.idx].age = m.age;
      if (m.x !== null && m.y !== null) {
        this.controlPoints[m.idx].x = m.x;
        this.controlPoints[m.idx].y = m.y;
      }
    }
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
    return true;
  }

  public deleteControlPointByIndex(idx: number): void {
    if (idx < 0 || idx >= this.controlPoints.length) return;
    this.history.push('删除控制点', this.captureState());
    this.controlPoints.splice(idx, 1);
    this.selectedControlPointIndex = null;
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
  }

  public addControlPointAgeDepth(age: number, depth: number, kind: 'curve' | 'lower' | 'upper' = 'curve'): void {
    const pt = this.ageDepthToPx(age, depth);
    if (!pt && !this.inspectionData?.depths?.length) return;
    this.history.push('添加控制点', this.captureState());
    const newCp: ControlPoint = {
      id: `cp_${kind}_${Date.now()}`,
      x: pt ? pt.x : 0,
      y: pt ? pt.y : 0,
      kind,
      depth,
      age,
    };
    this.controlPoints.push(newCp);
    this.controlPoints.sort((a, b) => (a.depth ?? a.y) - (b.depth ?? b.y));
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
  }

  public sortControlPointsByDepth(): void {
    if (this.controlPoints.length < 2) return;
    this.history.push('按深度排序控制点', this.captureState());
    this.controlPoints.sort((a, b) => {
      const da = a.depth ?? this.pxToAgeDepth(a.x, a.y)?.depth ?? a.y;
      const db = b.depth ?? this.pxToAgeDepth(b.x, b.y)?.depth ?? b.y;
      return da - db;
    });
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
  }

  public setEditTarget(target: 'curve' | 'lower' | 'upper' | 'min' | 'max'): void {
    const norm = target === 'min' ? 'lower' : target === 'max' ? 'upper' : target;
    this.editTarget = norm;
    const sel = this.container.querySelector('#ad-sel-edit-target') as HTMLSelectElement | null;
    if (sel && sel.value !== norm) sel.value = norm;
    this.updateEditTargetUI(norm);
    this.renderCanvas();
  }

  public updateEditTargetUI(target: 'curve' | 'lower' | 'upper'): void {
    this.container.querySelectorAll('.ad-target-btn').forEach((btn) => {
      const t = btn.getAttribute('data-target');
      const active = t === target;
      btn.classList.toggle('active', active);
      (btn as HTMLElement).style.fontWeight = active ? '700' : '400';
      (btn as HTMLElement).style.background = active ? 'var(--bg-hover, rgba(255,255,255,0.12))' : '';
    });
  }

  public updateFModeUI(mode: 'adjust' | 'add' | 'delete' | 'pickDate'): void {
    this.container.querySelectorAll('.ad-fmode-btn').forEach((btn) => {
      const m = btn.getAttribute('data-fmode');
      btn.classList.toggle('active', m === mode);
    });
  }

  public setDisplayOptions(opts: {
    showCurve?: boolean;
    showEnvelope?: boolean;
    showPollenHorizons?: boolean;
    overlayOpacity?: number;
  }): void {
    if (opts.showCurve !== undefined) this.showCurve = opts.showCurve;
    if (opts.showEnvelope !== undefined) this.showEnvelope = opts.showEnvelope;
    if (opts.showPollenHorizons !== undefined) this.showPollenHorizons = opts.showPollenHorizons;
    if (opts.overlayOpacity !== undefined) this.overlayOpacity = opts.overlayOpacity;
    this.renderCanvas();
  }

  // --- History & Snapshots ---

  public captureState(description: string = ''): AgeDepthHistorySnapshot {
    return AgeDepthHistory.cloneSnapshot(description, {
      controlPoints: this.controlPoints,
      selectedControlPointIndex: this.selectedControlPointIndex,
      editTarget: this.editTarget,
      calibMarkers: this.calibMarkers,
      excludeBoxes: this.excludeBoxes,
      datingPoints: this.datingPoints,
    });
  }

  public applySnapshot(snap: AgeDepthHistorySnapshot): void {
    this.controlPoints = snap.controlPoints.map((cp) => ({ ...cp }));
    this.selectedControlPointIndex = snap.selectedControlPointIndex;
    this.editTarget = snap.editTarget;
    if (snap.calibMarkers) {
      this.calibMarkers = snap.calibMarkers.map((m) => ({ ...m }));
      this.updateCalibChecklist();
      this.updateCalibReadout();
    }
    if (snap.excludeBoxes) {
      this.excludeBoxes = snap.excludeBoxes.map((b) => [...b]);
      this.updateExcludeCount();
    }
    if (snap.datingPoints) {
      this.datingPoints = snap.datingPoints.map((d) => ({ ...d }));
    }
    this.updateFModeUI(this.activeFMode);
    const sel = this.container.querySelector('#ad-sel-edit-target') as HTMLSelectElement | null;
    if (sel && sel.value !== this.editTarget) sel.value = this.editTarget;
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
  }

  public undo(): boolean {
    if (this.arrowKeyHistoryTimer && this.arrowKeyStartSnapshot) {
      clearTimeout(this.arrowKeyHistoryTimer);
      this.history.pushSnapshot(this.arrowKeyStartSnapshot);
      this.arrowKeyStartSnapshot = null;
      this.arrowKeyHistoryTimer = null;
    }
    const prev = this.history.undo(this.captureState());
    if (!prev) return false;
    this.applySnapshot(prev);
    this.showHudNotice(`已撤销: ${prev.description || '操作'} (Ctrl+Z)`);
    return true;
  }

  public redo(): boolean {
    const next = this.history.redo(this.captureState());
    if (!next) return false;
    this.applySnapshot(next);
    this.showHudNotice(`已重做: ${next.description || '操作'} (Ctrl+Y)`);
    return true;
  }

  public canUndo(): boolean {
    return this.history.canUndo();
  }

  public canRedo(): boolean {
    return this.history.canRedo();
  }

  public showHudNotice(msg: string): void {
    const hud = this.container.querySelector('#ad-canvas-hud');
    if (!hud) return;
    hud.innerHTML = `<span style="color:var(--accent-blue); font-weight:600;">${msg}</span>`;
    if (this.hudNoticeTimer) {
      clearTimeout(this.hudNoticeTimer);
    }
    this.hudNoticeTimer = window.setTimeout(() => {
      this.hudNoticeTimer = null;
      const h = this.container.querySelector('#ad-canvas-hud');
      if (h) {
        h.textContent = '悬停查验: 移动光标在年代曲线上即可实时测读深度与对应年代';
      }
    }, 2500);
  }

  public updateHistoryUI(canUndo: boolean, canRedo: boolean): void {
    const btnUndo = this.container.querySelector('#ad-btn-undo') as HTMLButtonElement | null;
    const btnRedo = this.container.querySelector('#ad-btn-redo') as HTMLButtonElement | null;
    if (btnUndo) {
      btnUndo.disabled = !canUndo;
      btnUndo.style.opacity = canUndo ? '1' : '0.45';
      btnUndo.style.cursor = canUndo ? 'pointer' : 'not-allowed';
    }
    if (btnRedo) {
      btnRedo.disabled = !canRedo;
      btnRedo.style.opacity = canRedo ? '1' : '0.45';
      btnRedo.style.cursor = canRedo ? 'pointer' : 'not-allowed';
    }
  }

  // --- Viewport & Coordinates ---

  public canvasToImage(clientX: number, clientY: number): { x: number; y: number } {
    const rect = this.canvas.getBoundingClientRect();
    return this.viewport.screenToWorld({ x: clientX - rect.left, y: clientY - rect.top });
  }

  public resizeCanvasBackingStore(): boolean {
    const host = this.container.querySelector('#ad-canvas-container') as HTMLElement | null;
    if (!host) return false;
    const cssW = Math.max(1, Math.round(host.clientWidth));
    const cssH = Math.max(1, Math.round(host.clientHeight));
    this.viewport.updateDpr();
    const needW = Math.round(cssW * this.viewport.dpr);
    const needH = Math.round(cssH * this.viewport.dpr);
    if (this.canvas.width !== needW || this.canvas.height !== needH) {
      this.canvas.width = needW;
      this.canvas.height = needH;
    }
    return true;
  }

  public fitViewport(): void {
    if (!this.bgImage) return;
    const host = this.container.querySelector('#ad-canvas-container') as HTMLElement | null;
    if (!host) return;
    const cssW = Math.max(1, Math.round(host.clientWidth));
    const cssH = Math.max(1, Math.round(host.clientHeight));
    this.viewport.fitToScreen(cssW, cssH, this.bgImage.naturalWidth, this.bgImage.naturalHeight, 16);
    this.updateZoomLabel();
    this.renderCanvas();
  }

  public reset100(): void {
    if (!this.bgImage) return;
    const host = this.container.querySelector('#ad-canvas-container') as HTMLElement | null;
    if (!host) return;
    this.viewport.reset100(
      host.clientWidth,
      host.clientHeight,
      this.bgImage.naturalWidth,
      this.bgImage.naturalHeight
    );
    this.updateZoomLabel();
    this.renderCanvas();
  }

  public zoomAtCentre(zoomIn: boolean, accelerated: boolean = false): void {
    const host = this.container.querySelector('#ad-canvas-container') as HTMLElement | null;
    if (!host) return;
    this.viewport.zoomStepAt(
      { x: host.clientWidth / 2, y: host.clientHeight / 2 },
      zoomIn,
      accelerated
    );
    this.updateZoomLabel();
    this.renderCanvas();
  }

  public updateZoomLabel(): void {
    const el = this.container.querySelector('#ad-zoom-label') as HTMLElement | null;
    if (el) el.textContent = `${Math.round(this.viewport.scale * 100)}%`;
  }

  private getCalibValues(): { aL: number; aR: number; dT: number; dB: number } | null {
    const parse = (id: string) => {
      const el = this.container.querySelector(`#${id}`) as HTMLInputElement | null;
      if (!el || !el.value.trim()) return null;
      const v = parseFloat(el.value);
      return Number.isFinite(v) ? v : null;
    };
    const aL = parse('ad-inp-age-left');
    const aR = parse('ad-inp-age-right');
    const dT = parse('ad-inp-depth-top');
    const dB = parse('ad-inp-depth-bottom');
    if (aL === null || aR === null || dT === null || dB === null) return null;
    return { aL, aR, dT, dB };
  }

  private isUiStdOrientation(): boolean {
    return (this.container.querySelector('#ad-orient-std') as HTMLInputElement | null)?.checked ?? true;
  }

  private getAxisCalibBounds(): { x0: number; x1: number; y0: number; y1: number; orientStd: boolean } | null {
    const m = this.markerMap();
    if (!m) return null;
    const orientStd = this.isUiStdOrientation();
    return orientStd
      ? { x0: m.ageA.x, x1: m.ageB.x, y0: m.depthA.y, y1: m.depthB.y, orientStd }
      : { x0: m.depthA.x, x1: m.depthB.x, y0: m.ageA.y, y1: m.ageB.y, orientStd };
  }

  public ageDepthToPx(age: number, depth: number): { x: number; y: number } | null {
    const bounds = this.getAxisCalibBounds();
    const calib = this.getCalibValues();
    if (!bounds || !calib) return null;
    const { aL, aR, dT, dB } = calib;
    const da = Math.abs(aR - aL) < 1e-9 ? 1e-9 : (aR - aL);
    const dd = Math.abs(dB - dT) < 1e-9 ? 1e-9 : (dB - dT);
    const fa = (age - aL) / da;
    const fd = (depth - dT) / dd;
    const fx = bounds.orientStd ? fa : fd;
    const fy = bounds.orientStd ? fd : fa;
    return {
      x: bounds.x0 + fx * (bounds.x1 - bounds.x0),
      y: bounds.y0 + fy * (bounds.y1 - bounds.y0),
    };
  }

  public pxToAgeDepth(x: number, y: number): { age: number; depth: number } | null {
    const bounds = this.getAxisCalibBounds();
    const calib = this.getCalibValues();
    if (!bounds || !calib) return null;
    const { aL, aR, dT, dB } = calib;
    const dx = Math.abs(bounds.x1 - bounds.x0) < 1e-9 ? 1e-9 : (bounds.x1 - bounds.x0);
    const dy = Math.abs(bounds.y1 - bounds.y0) < 1e-9 ? 1e-9 : (bounds.y1 - bounds.y0);
    const fx = (x - bounds.x0) / dx;
    const fy = (y - bounds.y0) / dy;

    if (bounds.orientStd) {
      return {
        age: aL + fx * (aR - aL),
        depth: dT + fy * (dB - dT),
      };
    }
    return {
      depth: dT + fx * (dB - dT),
      age: aL + fy * (aR - aL),
    };
  }

  public syncPxPointsFromModel(): void {
    if (!this.inspectionData || this.calibMarkers.length < 4) return;
    const d = this.inspectionData.depths;
    const a = this.inspectionData.ages;
    const mi = this.inspectionData.age_lower || this.inspectionData.age_min || a;
    const ma = this.inspectionData.age_upper || this.inspectionData.age_max || a;
    const orientStd = this.isUiStdOrientation();

    const deps: number[] = [];
    const valsCurve: number[] = [];
    const valsLower: number[] = [];
    const valsUpper: number[] = [];

    for (let i = 0; i < d.length; i++) {
      const ptMean = this.ageDepthToPx(a[i], d[i]);
      const ptLower = this.ageDepthToPx(mi[i], d[i]);
      const ptUpper = this.ageDepthToPx(ma[i], d[i]);
      if (ptMean) {
        deps.push(orientStd ? ptMean.y : ptMean.x);
        valsCurve.push(orientStd ? ptMean.x : ptMean.y);
        valsLower.push(ptLower ? (orientStd ? ptLower.x : ptLower.y) : (orientStd ? ptMean.x : ptMean.y));
        valsUpper.push(ptUpper ? (orientStd ? ptUpper.x : ptUpper.y) : (orientStd ? ptMean.x : ptMean.y));
      }
    }

    if (deps.length > 0) {
      this.inspectionData.px_points = orientStd
        ? {
            y: deps,
            x_curve: valsCurve,
            x_lower: valsLower,
            x_upper: valsUpper,
            x_min: valsLower,
            x_max: valsUpper,
          }
        : {
            x: deps,
            y_curve: valsCurve,
            y_lower: valsLower,
            y_upper: valsUpper,
            y_min: valsLower,
            y_max: valsUpper,
          };
      // 双向绑定：表格驱动画布控制点同步更新
      this.initControlPointsFromPx(this.inspectionData.px_points);
    }
  }

  // --- Control Points & Calibration Logic ---

  private rdpVerticalIndices(ys: number[], xs: number[], epsilon: number, maxSpan: number): number[] {
    const n = Math.min(ys.length, xs.length);
    if (n <= 2) return Array.from({ length: n }, (_, i) => i);
    const keep = new Uint8Array(n);
    keep[0] = 1;
    keep[n - 1] = 1;
    const stack: Array<[number, number]> = [[0, n - 1]];
    while (stack.length > 0) {
      const [start, end] = stack.pop()!;
      if (end - start < 2) continue;
      const dy = ys[end] - ys[start];
      let bestIdx = -1;
      let bestDev = -1;
      for (let i = start + 1; i < end; i++) {
        const t = dy === 0 ? 0 : (ys[i] - ys[start]) / dy;
        const chordX = xs[start] + (xs[end] - xs[start]) * t;
        const dev = Math.abs(xs[i] - chordX);
        if (dev > bestDev) {
          bestDev = dev;
          bestIdx = i;
        }
      }
      if (bestIdx !== -1 && (bestDev > epsilon || Math.abs(ys[end] - ys[start]) > maxSpan)) {
        const splitIdx = bestDev > epsilon ? bestIdx : Math.floor((start + end) / 2);
        keep[splitIdx] = 1;
        stack.push([start, splitIdx], [splitIdx, end]);
      }
    }
    const out: number[] = [];
    for (let i = 0; i < n; i++) {
      if (keep[i]) out.push(i);
    }
    return out;
  }

  public initControlPointsFromPx(
    px: NonNullable<AgeDepthModelInspectionData['px_points']>
  ): void {
    this.controlPoints = [];
    const isHorizDepth = Boolean(px.x && px.y_curve);
    const depArr = (isHorizDepth ? px.x : px.y) || [];
    const curveArr = (isHorizDepth ? px.y_curve : px.x_curve) || [];
    const lowerArr = isHorizDepth ? (px.y_lower || px.y_min) : (px.x_lower || px.x_min);
    const upperArr = isHorizDepth ? (px.y_upper || px.y_max) : (px.x_upper || px.x_max);

    if (depArr.length === 0 || curveArr.length === 0) {
      this.callbacks.onControlPointsChanged?.(this.controlPoints);
      return;
    }

    const pushPts = (
      indices: number[],
      vals: number[],
      kind: ControlPoint['kind'],
      prefix: string
    ) => {
      for (const i of indices) {
        this.controlPoints.push({
          id: `${prefix}_${i}`,
          x: isHorizDepth ? depArr[i] : vals[i],
          y: isHorizDepth ? vals[i] : depArr[i],
          kind,
        });
      }
    };

    // 1. 均值代表线控制点 (kind: 'curve')：按像素跨度做 RDP 几何拐点采样（直段不再按数组下标乱切）
    const pxSpan = depArr.length >= 2 ? Math.abs(depArr[depArr.length - 1] - depArr[0]) : 0;
    const curveMaxSpan = Math.max(80, pxSpan / 6);
    const curveIndices = this.rdpVerticalIndices(depArr, curveArr, 2.5, curveMaxSpan);
    pushPts(curveIndices, curveArr, 'curve', 'cp_curve');

    // 2. 置信区间下界 (kind: 'lower')：按 RDP 几何拐点采样
    const envMaxSpan = Math.max(100, pxSpan / 5);
    if (lowerArr && lowerArr.length === depArr.length) {
      pushPts(this.rdpVerticalIndices(depArr, lowerArr, 3.0, envMaxSpan), lowerArr, 'lower', 'cp_lower');
    }

    // 3. 置信区间上界 (kind: 'upper')：按 RDP 几何拐点采样
    if (upperArr && upperArr.length === depArr.length) {
      pushPts(this.rdpVerticalIndices(depArr, upperArr, 3.0, envMaxSpan), upperArr, 'upper', 'cp_upper');
    }
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
  }

  public simplifyControlPoints(epsilonPx: number = 4.0): { before: number; after: number } {
    const before = this.controlPoints.length;
    if (before < 3) {
      return { before, after: before };
    }
    const px = this.inspectionData?.px_points;
    const isHorizDepth = Boolean(
      px?.x !== undefined ||
        this.inspectionData?.metadata?.axis_orientation === 'x_depth_y_age' ||
        !this.isUiStdOrientation()
    );
    const getDep = (p: ControlPoint) => (isHorizDepth ? p.x : p.y);
    const getVal = (p: ControlPoint) => (isHorizDepth ? p.y : p.x);

    const curvePts = this.controlPoints.filter((p) => p.kind === 'curve');
    const lowerPts = this.controlPoints.filter((p) => p.kind === 'lower' || p.kind === 'min');
    const upperPts = this.controlPoints.filter((p) => p.kind === 'upper' || p.kind === 'max');

    const simplifyGroup = (pts: ControlPoint[]): ControlPoint[] => {
      if (pts.length <= 2) return pts.map((p) => ({ ...p }));
      const sorted = [...pts].sort((a, b) => getDep(a) - getDep(b));
      const deps = sorted.map(getDep);
      const vals = sorted.map(getVal);
      const keepIdx = this.rdpVerticalIndices(deps, vals, epsilonPx, Infinity);
      return keepIdx.map((i) => ({ ...sorted[i] }));
    };

    const nextPoints = [
      ...simplifyGroup(curvePts),
      ...simplifyGroup(lowerPts),
      ...simplifyGroup(upperPts),
    ];
    if (nextPoints.length >= before) {
      return { before, after: before };
    }

    this.history.push('精简拐点', this.captureState());
    this.controlPoints = nextPoints;
    this.selectedControlPointIndex = null;
    this.hoveredControlPointIndex = null;
    this.refitCurveFromControlPoints(true);
    this.renderCanvas();
    this.callbacks.onControlPointsChanged?.(this.controlPoints);
    this.notifySelectedControlPoint();
    return { before, after: nextPoints.length };
  }

  public findControlPointAt(
    pt: { x: number; y: number },
    preferredKind?: 'curve' | 'lower' | 'upper' | 'min' | 'max'
  ): number {
    const radius = 10.0 / Math.max(this.viewport.scale, 1e-6);
    const norm = (k: string) => (k === 'min' ? 'lower' : k === 'max' ? 'upper' : k);
    const targetKind = norm(preferredKind || this.editTarget);

    let bestPrefIdx = -1;
    let minPrefDist = Infinity;
    let bestOtherIdx = -1;
    let minOtherDist = Infinity;

    for (let i = 0; i < this.controlPoints.length; i++) {
      const cp = this.controlPoints[i];
      const dist = Math.hypot(cp.x - pt.x, cp.y - pt.y);
      if (dist <= radius) {
        if (norm(cp.kind) === targetKind) {
          if (dist < minPrefDist) {
            minPrefDist = dist;
            bestPrefIdx = i;
          }
        } else {
          if (dist < minOtherDist) {
            minOtherDist = dist;
            bestOtherIdx = i;
          }
        }
      }
    }
    // 严格优先返回当前激活目标线的最近控制点；仅当容差内完全没有当前目标点时才降级返回其它点
    return bestPrefIdx >= 0 ? bestPrefIdx : bestOtherIdx;
  }

  /**
   * 单线在控制点跨度内的线性插值。
   */
  private fitLineFromPoints(
    cps: ControlPoint[],
    deps: number[],
    targetVals: number[],
    isHorizDepth: boolean = false
  ): void {
    if (cps.length === 0 || deps.length === 0) return;
    const getDep = (p: ControlPoint) => (isHorizDepth ? p.x : p.y);
    const getVal = (p: ControlPoint) => (isHorizDepth ? p.y : p.x);
    if (cps.length === 1) {
      targetVals.fill(getVal(cps[0]));
      return;
    }
    const sorted = [...cps].sort((a, b) => getDep(a) - getDep(b));
    const n = sorted.length;
    const d0 = getDep(sorted[0]);
    const dLast = getDep(sorted[n - 1]);

    for (let i = 0; i < deps.length; i++) {
      const cd = deps[i];
      if (cd <= d0) {
        targetVals[i] = getVal(sorted[0]);
      } else if (cd >= dLast) {
        targetVals[i] = getVal(sorted[n - 1]);
      } else {
        let j = 0;
        while (j < n - 1 && getDep(sorted[j + 1]) < cd) j++;
        const dd = Math.max(1e-6, getDep(sorted[j + 1]) - getDep(sorted[j]));
        const frac = (cd - getDep(sorted[j])) / dd;
        targetVals[i] = getVal(sorted[j]) + frac * (getVal(sorted[j + 1]) - getVal(sorted[j]));
      }
    }
  }

  public refitCurveFromControlPoints(notify: boolean = true): void {
    if (this.controlPoints.length < 2) return;
    if (!this.inspectionData) {
      const isHoriz = !this.isUiStdOrientation();
      const dUnit = (this.container.querySelector('#ad-inp-depth-unit') as HTMLInputElement | null)?.value?.trim() || 'cm';
      const aUnit = (this.container.querySelector('#ad-inp-age-unit') as HTMLInputElement | null)?.value?.trim() || 'cal yrBP';
      this.inspectionData = {
        depths: [],
        ages: [],
        age_lower: [],
        age_upper: [],
        px_points: isHoriz ? { x: [], y_curve: [] } : { y: [], x_curve: [] },
        metadata: {
          curve_type: 'manual',
          envelope_type: '95_hpd',
          depth_unit: dUnit,
          age_unit: aUnit,
          calibration_curve: 'IntCal20',
          axis_orientation: isHoriz ? 'x_depth_y_age' : 'x_age_y_depth',
        },
      };
    }
    if (!this.inspectionData.px_points) {
      const isHoriz = !this.isUiStdOrientation();
      this.inspectionData.px_points = isHoriz ? { x: [], y_curve: [] } : { y: [], x_curve: [] };
    }
    const px = this.inspectionData.px_points;
    const isHorizDepth = Boolean(px.x !== undefined || this.inspectionData.metadata?.axis_orientation === 'x_depth_y_age');
    const getDep = (p: ControlPoint) => (isHorizDepth ? p.x : p.y);

    const curveCps = this.controlPoints.filter((p) => p.kind === 'curve').sort((a, b) => getDep(a) - getDep(b));
    const lowerCps = this.controlPoints.filter((p) => p.kind === 'lower' || p.kind === 'min').sort((a, b) => getDep(a) - getDep(b));
    const upperCps = this.controlPoints.filter((p) => p.kind === 'upper' || p.kind === 'max').sort((a, b) => getDep(a) - getDep(b));

    if (curveCps.length < 2 && lowerCps.length < 2 && upperCps.length < 2) return;

    // 动态重算控制点深度范围：加点自适应延伸，删点立即收回（严禁脱离控制点的强制外推）
    let minDep = Infinity;
    let maxDep = -Infinity;
    for (const cp of this.controlPoints) {
      const d = getDep(cp);
      if (d < minDep) minDep = d;
      if (d > maxDep) maxDep = d;
    }
    if (!Number.isFinite(minDep) || !Number.isFinite(maxDep) || minDep >= maxDep) return;

    // 保留精确浮点端点 [minDep, ...整数像素..., maxDep]，避免 Math.floor/ceil 把 0 cm 截断成负像素偏移
    const newDeps: number[] = [minDep];
    const firstInt = Math.floor(minDep) + 1;
    const lastInt = Math.ceil(maxDep) - 1;
    for (let d = firstInt; d <= lastInt; d++) {
      if (d > minDep + 1e-6 && d < maxDep - 1e-6) {
        newDeps.push(d);
      }
    }
    if (maxDep > minDep + 1e-6) {
      newDeps.push(maxDep);
    }
    this.inspectionData.control_points = this.controlPoints.map((cp) => ({ ...cp }));

    const valsCurve = new Array(newDeps.length).fill(0);
    const valsLower = lowerCps.length >= 2 ? new Array(newDeps.length).fill(0) : null;
    const valsUpper = upperCps.length >= 2 ? new Array(newDeps.length).fill(0) : null;

    if (isHorizDepth) {
      px.x = newDeps;
      px.y_curve = valsCurve;
      if (valsLower) { px.y_lower = valsLower; px.y_min = valsLower; }
      else { delete px.y_lower; delete px.y_min; }
      if (valsUpper) { px.y_upper = valsUpper; px.y_max = valsUpper; }
      else { delete px.y_upper; delete px.y_max; }
    } else {
      px.y = newDeps;
      px.x_curve = valsCurve;
      if (valsLower) { px.x_lower = valsLower; px.x_min = valsLower; }
      else { delete px.x_lower; delete px.x_min; }
      if (valsUpper) { px.x_upper = valsUpper; px.x_max = valsUpper; }
      else { delete px.x_upper; delete px.x_max; }
    }

    this.inspectionData.depths = new Array(newDeps.length).fill(0);
    this.inspectionData.ages = new Array(newDeps.length).fill(0);
    if (valsLower) {
      this.inspectionData.age_lower = new Array(newDeps.length).fill(0);
      this.inspectionData.age_min = this.inspectionData.age_lower;
    } else {
      delete (this.inspectionData as any).age_lower;
      delete (this.inspectionData as any).age_min;
    }
    if (valsUpper) {
      this.inspectionData.age_upper = new Array(newDeps.length).fill(0);
      this.inspectionData.age_max = this.inspectionData.age_upper;
    } else {
      delete (this.inspectionData as any).age_upper;
      delete (this.inspectionData as any).age_max;
    }

    const toAD = (dep: number, val: number) =>
      isHorizDepth ? this.pxToAgeDepth(dep, val) : this.pxToAgeDepth(val, dep);

    // 拟合均值代表线
    if (curveCps.length >= 2) {
      this.fitLineFromPoints(curveCps, newDeps, valsCurve, isHorizDepth);
      for (let i = 0; i < newDeps.length; i++) {
        const ad = toAD(newDeps[i], valsCurve[i]);
        if (ad) {
          this.inspectionData.depths[i] = ad.depth;
          this.inspectionData.ages[i] = ad.age;
        }
      }
    }

    // 拟合 95% 置信区间下界
    if (valsLower) {
      this.fitLineFromPoints(lowerCps, newDeps, valsLower, isHorizDepth);
      for (let i = 0; i < newDeps.length; i++) {
        const ad = toAD(newDeps[i], valsLower[i]);
        if (ad && this.inspectionData.age_lower) {
          this.inspectionData.age_lower[i] = ad.age;
        }
      }
    }

    // 拟合 95% 置信区间上界
    if (valsUpper) {
      this.fitLineFromPoints(upperCps, newDeps, valsUpper, isHorizDepth);
      for (let i = 0; i < newDeps.length; i++) {
        const ad = toAD(newDeps[i], valsUpper[i]);
        if (ad && this.inspectionData.age_upper) {
          this.inspectionData.age_upper[i] = ad.age;
        }
      }
    }

    this.inspectionData.sed_rate = undefined;
    this.inspectionData.sed_rate_se = undefined;
    this.inspectionData.sed_window_depth = undefined;
    if (notify) {
      this.callbacks.onModelRefitted?.();
    }
  }

  public findMarkerAt(pt: { x: number; y: number }): number {
    const radius = MARKER_HIT_RADIUS / Math.max(this.viewport.scale, 1e-6);
    for (let i = 0; i < this.calibMarkers.length; i++) {
      const mk = this.calibMarkers[i];
      if (Math.hypot(mk.x - pt.x, mk.y - pt.y) <= radius) return i;
    }
    return -1;
  }

  public markerMap(): Record<CalibKind, CalibMarker> | null {
    const map = {} as Record<CalibKind, CalibMarker>;
    for (const mk of this.calibMarkers) map[mk.kind] = mk;
    if (!map.ageA || !map.ageB || !map.depthA || !map.depthB) return null;
    return map;
  }

  public seedCalibration(width: number, height: number): void {
    const xLeft = width * 0.13;
    const xRight = width * 0.94;
    const yTop = height * 0.04;
    const yBottom = height * 0.88;
    const padX = width * 0.022;
    const padY = height * 0.022;
    this.calibMarkers = [
      { kind: 'ageA', x: xLeft, y: yBottom + padY },
      { kind: 'ageB', x: xRight, y: yBottom + padY },
      { kind: 'depthA', x: xLeft - padX, y: yTop },
      { kind: 'depthB', x: xLeft - padX, y: yBottom },
    ];
    this.calibPicking = false;
    this.updateCalibChecklist();
    this.updateCalibReadout();
    this.callbacks.onCalibMarkersChanged?.();
  }

  public startCalibration(): void {
    this.calibMarkers = [];
    this.calibPicking = true;
    this.draggingMarker = null;
    this.updateCalibChecklist();
    this.updateCalibReadout();
    this.renderCanvas();
    this.callbacks.onCalibMarkersChanged?.();
  }

  public resetCalibration(): void {
    this.calibMarkers = [];
    this.calibPicking = false;
    this.draggingMarker = null;
    this.updateCalibChecklist();
    this.updateCalibReadout();
    this.renderCanvas();
    this.callbacks.onCalibMarkersChanged?.();
  }

  public addCalibMarker(pt: { x: number; y: number }): void {
    const nextKind = CALIB_ORDER[this.calibMarkers.length];
    if (!nextKind) return;
    this.calibMarkers.push({ kind: nextKind, x: pt.x, y: pt.y });
    if (this.calibMarkers.length >= CALIB_ORDER.length) this.calibPicking = false;
    this.updateCalibChecklist();
    this.updateCalibReadout();
    this.renderCanvas();
    this.callbacks.onCalibMarkersChanged?.();
  }

  public updateCalibChecklist(): void {
    const placed = new Set(this.calibMarkers.map((mk) => mk.kind));
    const orientStd = this.isUiStdOrientation();
    const axisHint = (kind: CalibKind | null): string => {
      if (kind === 'ageA' || kind === 'ageB') {
        return orientStd ? '（横轴刻度，顺序不限）' : '（纵轴刻度，顺序不限）';
      }
      if (kind === 'depthA' || kind === 'depthB') {
        return orientStd ? '（纵轴刻度，顺序不限）' : '（横轴刻度，顺序不限）';
      }
      return '';
    };

    this.container.querySelectorAll('#ad-calib-checklist li').forEach((node) => {
      const li = node as HTMLElement;
      const kind = li.getAttribute('data-kind') as CalibKind | null;
      const done = kind ? placed.has(kind) : false;
      li.style.color = done ? 'var(--accent-green)' : 'var(--text-muted)';
      li.style.fontWeight = done ? '600' : '400';
      const base = CALIB_META[kind as CalibKind]?.label || '';
      const text = `${base}${axisHint(kind)}`;
      li.textContent = done ? `✓ ${text}` : text;
    });

    const hint = this.container.querySelector('#ad-calib-hint') as HTMLElement | null;
    if (hint) {
      if (this.calibPicking) {
        const next = CALIB_ORDER[this.calibMarkers.length];
        hint.style.color = 'var(--accent-amber)';
        hint.innerHTML = next
          ? `请在图上点击：<strong>${CALIB_META[next].ordinal} ${CALIB_META[next].label}${axisHint(next)}</strong>`
          : '';
      } else if (this.calibMarkers.length >= 4) {
        hint.style.color = 'var(--accent-green)';
        hint.innerHTML = '✓ 四点已落位，可拖动微调；下方数值按 ①②③④ 对应填入即可。';
      } else {
        hint.style.color = 'var(--text-muted)';
        hint.innerHTML = '未标定，无法识别。';
      }
    }

    const startBtn = this.container.querySelector('#ad-btn-calib-start') as HTMLButtonElement | null;
    if (startBtn) {
      startBtn.textContent = this.calibMarkers.length >= 4 ? '重新点击标定点' : '在图上点击 4 个标定点';
    }

    const values = this.container.querySelector('#ad-calib-values') as HTMLElement | null;
    if (values) values.style.display = this.calibMarkers.length >= 4 ? 'block' : 'none';
  }

  public updateCalibReadout(): void {
    this.updateCalibChecklist();
    const out = this.container.querySelector('#ad-calib-readout') as HTMLElement | null;
    const m = this.markerMap();
    if (!out || !m) return;

    const readNum = (id: string) => {
      const el = this.container.querySelector(`#${id}`) as HTMLInputElement | null;
      const v = Number(el?.value.trim());
      return Number.isFinite(v) ? v : null;
    };

    const orientStd = this.isUiStdOrientation();
    const ageVals = [readNum('ad-inp-age-left'), readNum('ad-inp-age-right')];
    const depthVals = [readNum('ad-inp-depth-top'), readNum('ad-inp-depth-bottom')];
    const agePxSpan = orientStd ? Math.abs(m.ageB.x - m.ageA.x) : Math.abs(m.ageB.y - m.ageA.y);
    const depthPxSpan = orientStd ? Math.abs(m.depthB.y - m.depthA.y) : Math.abs(m.depthB.x - m.depthA.x);

    const parts: string[] = [];
    if (ageVals[0] !== null && ageVals[1] !== null && agePxSpan > 1e-6) {
      const perPx = Math.abs(ageVals[1] - ageVals[0]) / agePxSpan;
      // Raw span and raw scale. `toFixed(0)` on the span turned a 0.062..1.482 calibration
      // into "= 1", and the rounded scale then disagreed with the two numbers beside it.
      parts.push(
        `年龄: ${agePxSpan} px = ${Math.abs(ageVals[1] - ageVals[0])} → ${perPx}/px`,
      );
    }
    if (depthVals[0] !== null && depthVals[1] !== null && depthPxSpan > 1e-6) {
      const perPx = Math.abs(depthVals[1] - depthVals[0]) / depthPxSpan;
      parts.push(
        `深度: ${depthPxSpan} px = ${Math.abs(depthVals[1] - depthVals[0])} → ${perPx}/px`,
      );
    }
    out.textContent = parts.join(' ｜ ');
  }

  // --- Exclude Boxes ---

  public toggleExcludeArmed(): void {
    this.excludeArmed = !this.excludeArmed;
    this.excludeDragStart = null;
    this.excludePreview = null;
    this.applyExcludeArmedUI();
    this.renderCanvas();
  }

  public applyExcludeArmedUI(): void {
    const btn = this.container.querySelector('#ad-btn-exclude-add') as HTMLElement | null;
    if (btn) {
      btn.style.borderColor = this.excludeArmed ? 'var(--accent-red, #ef4444)' : '';
      btn.style.color = this.excludeArmed ? 'var(--accent-red, #ef4444)' : '';
      btn.textContent = this.excludeArmed ? '✕ 拖框以排除…' : '＋ 拖框添加';
    }
    this.canvas.style.cursor = this.excludeArmed ? 'crosshair' : 'default';
  }

  public updateExcludeCount(): void {
    const el = this.container.querySelector('#ad-exclude-count');
    if (el) el.textContent = `${this.excludeBoxes.length} 个`;
  }

  public clearExcludeBoxes(): void {
    this.excludeBoxes = [];
    this.excludePreview = null;
    this.updateExcludeCount();
    this.renderCanvas();
    this.callbacks.onExcludeBoxesChanged?.();
  }

  // --- Canvas Rendering ---

  public renderCanvas(): void {
    if (!this.ctx || !this.bgImage) return;
    if (!this.resizeCanvasBackingStore()) return;
    const ctx = this.ctx;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.save();
    this.viewport.applyTransform(ctx);

    ctx.imageSmoothingEnabled = true;
    ctx.drawImage(this.bgImage, 0, 0);

    if (this.inspectionData?.px_points || this.controlPoints.length > 0) {
      this.renderModelOverlay(ctx, this.inspectionData?.px_points ?? {});
    }

    this.renderCalibrationOverlay(ctx);
    ctx.restore();

    this.updateZoomLabel();
  }

  private renderCalibrationOverlay(ctx: CanvasRenderingContext2D): void {
    const boxes = [...this.excludeBoxes];
    if (this.excludePreview) boxes.push(this.excludePreview);
    boxes.forEach((box) => {
      const [x0, y0, x1, y1] = box;
      ctx.save();
      ctx.fillStyle = 'rgba(239, 68, 68, 0.18)';
      ctx.strokeStyle = EXCLUDE_BOX_COLOR;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([6, 4]);
      ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
      ctx.strokeRect(x0, y0, x1 - x0, y1 - y0);
      ctx.restore();
    });

    const m = this.markerMap();
    if (m) {
      const rx0 = Math.min(m.ageA.x, m.ageB.x);
      const rx1 = Math.max(m.ageA.x, m.ageB.x);
      const ry0 = Math.min(m.depthA.y, m.depthB.y);
      const ry1 = Math.max(m.depthA.y, m.depthB.y);

      // 这里曾用 `rgba(56,189,248,.75)` + setLineDash([8,5]) 画一个虚线矩形，表示"四点标定
      // 的外包框"。已删除：全仓没有任何文档解释它，界面上也没有文案，用户唯一能读到的含义
      // 是"这是个选择框"——而它既不能选也不能拖，还容易被误当成提取范围（真正的搜索窗来自
      // 坐标轴框线，与标定点无关，见 TestSearchRegionIndependentOfCalibration）。
      // 下面这组淡十字线保留：它们穿过四个标定点，拖点时有位置参照，本身不围成方块。

      ctx.save();
      ctx.strokeStyle = 'rgba(56, 189, 248, 0.35)';
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(m.ageA.x, ry0);
      ctx.lineTo(m.ageA.x, ry1);
      ctx.moveTo(m.ageB.x, ry0);
      ctx.lineTo(m.ageB.x, ry1);
      ctx.moveTo(rx0, m.depthA.y);
      ctx.lineTo(rx1, m.depthA.y);
      ctx.moveTo(rx0, m.depthB.y);
      ctx.lineTo(rx1, m.depthB.y);
      ctx.stroke();
      ctx.restore();
    }

    const inv = 1 / Math.max(this.viewport.scale, 1e-6);
    const radius = Math.max(6, 7 * inv);

    this.calibMarkers.forEach((mk) => {
      const meta = CALIB_META[mk.kind];
      ctx.save();
      ctx.beginPath();
      ctx.arc(mk.x, mk.y, radius, 0, Math.PI * 2);
      ctx.fillStyle = meta.color;
      ctx.globalAlpha = 0.9;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = Math.max(1.5, 2 * inv);
      ctx.stroke();

      ctx.font = `bold ${Math.max(12, Math.round(14 * inv))}px sans-serif`;
      ctx.fillStyle = meta.color;
      ctx.strokeStyle = 'rgba(0,0,0,0.65)';
      ctx.lineWidth = Math.max(2, 3 * inv);
      const ty = mk.y - radius - 3 * inv;
      ctx.strokeText(meta.ordinal, mk.x - radius * 0.55, ty);
      ctx.fillText(meta.ordinal, mk.x - radius * 0.55, ty);
      ctx.restore();
    });
  }

  private renderModelOverlay(
    ctx: CanvasRenderingContext2D,
    px: NonNullable<AgeDepthModelInspectionData['px_points']>
  ): void {
    ctx.save();
    ctx.globalAlpha = this.overlayOpacity;
    const inv = 1 / Math.max(this.viewport.scale, 1e-6);

    const curveCps = this.controlPoints.filter((p) => p.kind === 'curve');
    const lowerCps = this.controlPoints.filter((p) => p.kind === 'lower' || p.kind === 'min');
    const upperCps = this.controlPoints.filter((p) => p.kind === 'upper' || p.kind === 'max');

    const isHorizDepth = Boolean(px.x && px.y_curve);
    const depArr = (isHorizDepth ? px.x : px.y) || [];
    const curveArr = (isHorizDepth ? px.y_curve : px.x_curve) || [];
    const lowerArr = isHorizDepth ? (px.y_lower || px.y_min) : (px.x_lower || px.x_min);
    const upperArr = isHorizDepth ? (px.y_upper || px.y_max) : (px.x_upper || px.x_max);
    const getDep = (p: ControlPoint) => (isHorizDepth ? p.x : p.y);
    const ptAt = (idx: number, val: number): [number, number] =>
      isHorizDepth ? [depArr[idx], val] : [val, depArr[idx]];

    // 1. 置信区间上下界描边（不铺设半透明填充，避免遮挡底图虚线包络与测年点）
    if (this.showEnvelope && depArr.length > 0 && lowerArr && upperArr && lowerCps.length >= 2 && upperCps.length >= 2) {
      const minLowerD = Math.min(...lowerCps.map(getDep));
      const maxLowerD = Math.max(...lowerCps.map(getDep));
      const minUpperD = Math.min(...upperCps.map(getDep));
      const maxUpperD = Math.max(...upperCps.map(getDep));

      // 下界线 (仅在 lower 控制点有效范围内)
      const lowerIdxs: number[] = [];
      for (let i = 0; i < depArr.length; i++) {
        if (depArr[i] >= minLowerD && depArr[i] <= maxLowerD) lowerIdxs.push(i);
      }
      if (lowerIdxs.length >= 2) {
        strokeWithHalo(ctx, () => {
          const [lx0, ly0] = ptAt(lowerIdxs[0], lowerArr[lowerIdxs[0]]);
          ctx.moveTo(lx0, ly0);
          for (let k = 1; k < lowerIdxs.length; k++) {
            const [lx, ly] = ptAt(lowerIdxs[k], lowerArr[lowerIdxs[k]]);
            ctx.lineTo(lx, ly);
          }
        }, CURVE_COLORS.lower, 1.5 * inv);
      }

      // 上界线 (仅在 upper 控制点有效范围内)
      const upperIdxs: number[] = [];
      for (let i = 0; i < depArr.length; i++) {
        if (depArr[i] >= minUpperD && depArr[i] <= maxUpperD) upperIdxs.push(i);
      }
      if (upperIdxs.length >= 2) {
        strokeWithHalo(ctx, () => {
          const [ux0, uy0] = ptAt(upperIdxs[0], upperArr[upperIdxs[0]]);
          ctx.moveTo(ux0, uy0);
          for (let k = 1; k < upperIdxs.length; k++) {
            const [ux, uy] = ptAt(upperIdxs[k], upperArr[upperIdxs[k]]);
            ctx.lineTo(ux, uy);
          }
        }, CURVE_COLORS.upper, 1.5 * inv);
      }
    }

    // 2. 均值代表线 (仅在 curve 控制点有效范围内绘制)
    if (this.showCurve && depArr.length > 0 && curveArr.length > 0 && curveCps.length >= 2) {
      const minCurveD = Math.min(...curveCps.map(getDep));
      const maxCurveD = Math.max(...curveCps.map(getDep));
      const cIdxs: number[] = [];
      for (let i = 0; i < depArr.length; i++) {
        if (depArr[i] >= minCurveD && depArr[i] <= maxCurveD) cIdxs.push(i);
      }
      if (cIdxs.length >= 2) {
        strokeWithHalo(ctx, () => {
          const [cx0, cy0] = ptAt(cIdxs[0], curveArr[cIdxs[0]]);
          ctx.moveTo(cx0, cy0);
          for (let k = 1; k < cIdxs.length; k++) {
            const [cx, cy] = ptAt(cIdxs[k], curveArr[cIdxs[k]]);
            ctx.lineTo(cx, cy);
          }
        }, CURVE_COLORS.mean, 2.5 * inv);
      }
    }

    if (this.showCurve && this.controlPoints.length > 0) {
      const norm = (k: string) => (k === 'min' ? 'lower' : k === 'max' ? 'upper' : k);
      const currTarget = norm(this.editTarget);

      // 先画非当前编辑目标的控制点（半透明淡化），后画当前编辑目标的控制点（置顶高亮）
      const sortedIndices = this.controlPoints.map((_, idx) => idx).sort((a, b) => {
        const aIsTarget = norm(this.controlPoints[a].kind) === currTarget ? 1 : 0;
        const bIsTarget = norm(this.controlPoints[b].kind) === currTarget ? 1 : 0;
        return aIsTarget - bIsTarget;
      });

      for (const i of sortedIndices) {
        const cp = this.controlPoints[i];
        const isSelected = i === this.selectedControlPointIndex;
        const isHovered = i === this.hoveredControlPointIndex;
        const isCurrentTarget = norm(cp.kind) === currTarget;

        const color = (cp.kind === 'lower' || cp.kind === 'min')
          ? '#10b981'
          : (cp.kind === 'upper' || cp.kind === 'max')
          ? '#ef4444'
          : '#0284c7';
        const baseR = (cp.kind === 'curve' ? 4.2 : 3.6) * inv;
        const r = isCurrentTarget ? baseR * 1.15 : baseR;

        // 悬停发光外环 (白色高亮光晕)
        if (isHovered) {
          ctx.save();
          ctx.beginPath();
          ctx.arc(cp.x, cp.y, r + 4.2 * inv, 0, Math.PI * 2);
          ctx.strokeStyle = isCurrentTarget ? '#ffffff' : 'rgba(255,255,255,0.7)';
          ctx.lineWidth = 2.2 * inv;
          ctx.shadowColor = color;
          ctx.shadowBlur = 8;
          ctx.stroke();
          ctx.restore();
        }

        // 选中高亮光环 (金黄醒目外环)
        if (isSelected) {
          ctx.save();
          ctx.beginPath();
          ctx.arc(cp.x, cp.y, r + 5.0 * inv, 0, Math.PI * 2);
          ctx.strokeStyle = '#f59e0b';
          ctx.lineWidth = 2.6 * inv;
          ctx.shadowColor = '#f59e0b';
          ctx.shadowBlur = 6;
          ctx.stroke();
          ctx.restore();
        }

        ctx.save();
        // 非当前编辑目标的点降低透明度（Focus & Dimming，彻底杜绝多层重叠混淆）
        if (!isCurrentTarget && !isSelected && !isHovered) {
          ctx.globalAlpha = 0.35;
        }

        ctx.beginPath();
        if (cp.kind === 'curve') {
          ctx.arc(cp.x, cp.y, r, 0, Math.PI * 2);
        } else {
          // min 与 max 使用菱形标记区分
          ctx.moveTo(cp.x, cp.y - r * 1.25);
          ctx.lineTo(cp.x + r * 1.25, cp.y);
          ctx.lineTo(cp.x, cp.y + r * 1.25);
          ctx.lineTo(cp.x - r * 1.25, cp.y);
          ctx.closePath();
        }
        ctx.fillStyle = isSelected ? '#fef3c7' : '#ffffff';
        ctx.fill();
        ctx.strokeStyle = color;
        ctx.lineWidth = (isCurrentTarget ? 2.2 : 1.4) * inv;
        ctx.stroke();
        ctx.restore();
      }
    }

    if (this.datingPoints.length > 0 && this.calibMarkers.length >= 4) {
      for (const dp of this.datingPoints) {
        const mapped = this.ageDepthToPx(dp.age, dp.depth);
        if (!mapped) continue;
        ctx.beginPath();
        ctx.arc(mapped.x, mapped.y, 6.0 * inv, 0, Math.PI * 2);
        ctx.fillStyle = 'rgba(16, 185, 129, 0.35)';
        ctx.fill();
        ctx.beginPath();
        ctx.arc(mapped.x, mapped.y, 3.5 * inv, 0, Math.PI * 2);
        ctx.fillStyle = '#10b981';
        ctx.fill();
        ctx.strokeStyle = '#ffffff';
        ctx.lineWidth = 1.2 * inv;
        ctx.stroke();
      }
    }

    if (this.showPollenHorizons && this.mappedSamples?.px_y && this.mappedSamples?.px_x_curve) {
      const ys = this.mappedSamples.px_y;
      const xs = this.mappedSamples.px_x_curve;
      const n = Math.min(ys.length, xs.length);
      ctx.fillStyle = '#34d399';
      ctx.strokeStyle = 'rgba(255,255,255,0.9)';
      ctx.lineWidth = 1 * inv;
      for (let i = 0; i < n; i++) {
        if (xs[i] == null || ys[i] == null || !Number.isFinite(xs[i]) || !Number.isFinite(ys[i])) continue;
        ctx.beginPath();
        ctx.arc(xs[i], ys[i], 2.6 * inv, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
      }
    }

    ctx.restore();
  }

  public handleCanvasHover(e: MouseEvent): void {
    if (!this.inspectionData?.px_points) return;
    const pt = this.canvasToImage(e.clientX, e.clientY);
    const px = this.inspectionData.px_points;
    const hud = this.container.querySelector('#ad-canvas-hud');
    if (!hud || !px.y || px.y.length === 0) return;

    let bestIdx = 0;
    let minDiff = 99999;
    for (let i = 0; i < px.y.length; i++) {
      const diff = Math.abs(px.y[i] - pt.y);
      if (diff < minDiff) {
        minDiff = diff;
        bestIdx = i;
      }
    }

    const d = this.inspectionData.depths[bestIdx];
    const a = this.inspectionData.ages[bestIdx];
    const lowerVal = this.inspectionData.age_lower
      ? this.inspectionData.age_lower[bestIdx]
      : this.inspectionData.age_min
      ? this.inspectionData.age_min[bestIdx]
      : a - 100;
    const upperVal = this.inspectionData.age_upper
      ? this.inspectionData.age_upper[bestIdx]
      : this.inspectionData.age_max
      ? this.inspectionData.age_max[bestIdx]
      : a + 100;

    const dUnit = (this.container.querySelector('#ad-inp-depth-unit') as HTMLInputElement | null)?.value?.trim() || 'cm';
    const aUnit = (this.container.querySelector('#ad-inp-age-unit') as HTMLInputElement | null)?.value?.trim() || 'cal yrBP';

    const cursorAd = this.pxToAgeDepth(pt.x, pt.y);
    const hudNum = (v: number): string => (Number.isFinite(v) ? v.toFixed(3) : '—');

    let cursorInfo = '';
    if (cursorAd) {
      cursorInfo = `光标物理坐标: <strong style="color:var(--text-heading);">${hudNum(cursorAd.depth)} ${dUnit}</strong> | <strong style="color:var(--text-heading);">${hudNum(cursorAd.age)} ${aUnit}</strong> ➔ `;
    }

    hud.innerHTML = `${cursorInfo}最近层位: <strong style="color:var(--accent-blue);">${hudNum(d)} ${dUnit}</strong> ➔ 均值年代: <strong style="color:var(--text-heading);">${hudNum(a)} ${aUnit}</strong> (95% CI: <span style="color:var(--accent-amber);">${hudNum(lowerVal)} ~ ${hudNum(upperVal)}</span>)`;
  }

  // --- Interaction Listeners ---

  private bindInteractions(): void {
    const canvas = this.canvas;

    canvas.addEventListener(
      'wheel',
      (e: WheelEvent) => {
        e.preventDefault();
        const rect = canvas.getBoundingClientRect();
        this.viewport.zoomStepAt(
          { x: e.clientX - rect.left, y: e.clientY - rect.top },
          e.deltaY < 0,
          e.ctrlKey || e.metaKey
        );
        this.updateZoomLabel();
        this.renderCanvas();
      },
      { passive: false }
    );

    canvas.addEventListener('contextmenu', (e) => e.preventDefault());
    const canPan = (e: MouseEvent) =>
      e.button === 2 || e.button === 1 || (e.button === 0 && this.isSpaceDown);

    canvas.addEventListener('mousedown', (e) => {
      const pt = this.canvasToImage(e.clientX, e.clientY);

      if (canPan(e)) {
        e.preventDefault();
        this.panning = { lastX: e.clientX, lastY: e.clientY };
        return;
      }

      if (this.excludeArmed) {
        this.excludeDragStart = pt;
        this.excludePreview = [pt.x, pt.y, pt.x, pt.y];
        e.preventDefault();
        return;
      }

      if (this.activeFMode === 'pickDate') {
        const mapped = this.pxToAgeDepth(pt.x, pt.y);
        const pickedDepth = mapped ? Math.round(mapped.depth * 10) / 10 : 0;
        const pickedAge = mapped ? Math.round(mapped.age) : 0;
        this.history.push('拾取测年点', this.captureState());
        const newPoint: DatingPoint = {
          id: `14C_${this.datingPoints.length + 1}`,
          depth: Math.max(0, pickedDepth),
          age: pickedAge,
          error: 30,
          thickness: 1,
          cc: 1,
        };
        this.datingPoints.push(newPoint);
        this.callbacks.onDatingPointPicked?.(newPoint);
        this.showHudNotice(`已拾取测年点: ${newPoint.depth} cm ➔ ${newPoint.age} cal yrBP (可按 Ctrl+Z 撤销)`);
        this.renderCanvas();
        return;
      }

      if (this.activeFMode === 'add') {
        if (!this.pxToAgeDepth(pt.x, pt.y)) {
          this.showHudNotice('请先完成四点标定并填写坐标轴刻度数值，再手动添加控制点。');
          return;
        }
        this.history.push('添加控制点', this.captureState());
        const px = this.inspectionData?.px_points;
        const newCp: ControlPoint = {
          id: `cp_${this.editTarget}_${Date.now()}`,
          x: pt.x,
          y: pt.y,
          kind: this.editTarget,
        };
        const isHorizDepth = Boolean(
          px?.x !== undefined ||
            this.inspectionData?.metadata?.axis_orientation === 'x_depth_y_age' ||
            !this.isUiStdOrientation()
        );
        this.controlPoints.push(newCp);
        this.controlPoints.sort((a, b) => (isHorizDepth ? a.x - b.x : a.y - b.y));
        this.selectedControlPointIndex = this.controlPoints.indexOf(newCp);
        this.refitCurveFromControlPoints();
        this.renderCanvas();
        this.callbacks.onControlPointsChanged?.(this.controlPoints);
        this.notifySelectedControlPoint();
        const targetName = this.editTarget === 'curve' ? '均值线' : this.editTarget === 'lower' ? '下界线' : '上界线';
        this.showHudNotice(`已在${targetName}添加控制点 (可按 Ctrl+Z 撤销)`);
        return;
      }

      if (this.activeFMode === 'delete') {
        const cpIdx = this.findControlPointAt(pt, this.editTarget);
        if (cpIdx >= 0) {
          const cp = this.controlPoints[cpIdx];
          const norm = (k: string) => (k === 'min' ? 'lower' : k === 'max' ? 'upper' : k);
          if (norm(cp.kind) !== norm(this.editTarget)) {
            const targetName = this.editTarget === 'curve' ? '均值线' : this.editTarget === 'lower' ? '下界线' : '上界线';
            this.showHudNotice(`当前处于【${targetName}】编辑模式，已忽略其它图层的控制点（请按 1/2/3 切换编辑目标）`);
            return;
          }
          const sameKindCount = this.controlPoints.filter((p) => norm(p.kind) === norm(this.editTarget)).length;
          if (norm(cp.kind) === 'curve' && sameKindCount <= 2) {
            this.showHudNotice('均值线至少需要保留 2 个端点控制点，无法继续删除');
            return;
          }
          this.history.push('删除控制点', this.captureState());
          this.controlPoints.splice(cpIdx, 1);
          this.selectedControlPointIndex = null;
          this.hoveredControlPointIndex = null;
          this.refitCurveFromControlPoints();
          this.renderCanvas();
          this.callbacks.onControlPointsChanged?.(this.controlPoints);
          this.notifySelectedControlPoint();
          this.showHudNotice('已删除控制点 (可按 Ctrl+Z 撤销)');
          return;
        }
      }

      if (this.activeFMode === 'adjust') {
        const cpIdx = this.findControlPointAt(pt, this.editTarget);
        if (cpIdx >= 0) {
          this.selectedControlPointIndex = cpIdx;
          const cp = this.controlPoints[cpIdx];
          const norm = (k: string) => (k === 'min' ? 'lower' : k === 'max' ? 'upper' : k);
          // 仅在明确点中了其它线的独立控制点时才切换目标线并提示，绝不在重叠区域误篡改
          if (norm(cp.kind) !== norm(this.editTarget)) {
            this.setEditTarget(cp.kind);
            const name = norm(cp.kind) === 'curve' ? '均值线' : norm(cp.kind) === 'lower' ? '下界线' : '上界线';
            this.showHudNotice(`已切换编辑目标为: ${name}`);
          }
          this.draggingControlPoint = cpIdx;
          canvas.style.cursor = 'grabbing';
          this.dragStartSnapshot = this.captureState('移动控制点');
          e.preventDefault();
          this.renderCanvas();
          this.notifySelectedControlPoint();
          return;
        } else {
          this.selectedControlPointIndex = null;
          this.renderCanvas();
          this.notifySelectedControlPoint();
        }
      }

      const hit = this.findMarkerAt(pt);
      if (hit >= 0) {
        this.draggingMarker = hit;
        e.preventDefault();
      }
    });

    canvas.addEventListener('mousemove', (e) => {
      const pt = this.canvasToImage(e.clientX, e.clientY);

      if (this.panning) {
        this.viewport.panBy(e.clientX - this.panning.lastX, e.clientY - this.panning.lastY);
        this.panning = { lastX: e.clientX, lastY: e.clientY };
        this.renderCanvas();
        return;
      }

      if (this.draggingControlPoint !== null && this.controlPoints[this.draggingControlPoint]) {
        this.controlPoints[this.draggingControlPoint].x = pt.x;
        this.controlPoints[this.draggingControlPoint].y = pt.y;
        this.refitCurveFromControlPoints(false);
        this.renderCanvas();
        return;
      }

      if (this.excludeArmed && this.excludeDragStart) {
        this.excludePreview = [
          Math.min(this.excludeDragStart.x, pt.x),
          Math.min(this.excludeDragStart.y, pt.y),
          Math.max(this.excludeDragStart.x, pt.x),
          Math.max(this.excludeDragStart.y, pt.y),
        ];
        this.renderCanvas();
        return;
      }

      if (this.draggingMarker !== null && this.calibMarkers[this.draggingMarker]) {
        this.calibMarkers[this.draggingMarker].x = pt.x;
        this.calibMarkers[this.draggingMarker].y = pt.y;
        this.updateCalibReadout();
        this.renderCanvas();
        return;
      }

      // 控制点悬停检测与光标手势动态切换
      if (!this.panning && this.draggingControlPoint === null && !this.excludeArmed && this.draggingMarker === null) {
        if (this.activeFMode === 'adjust' || this.activeFMode === 'delete') {
          const cpIdx = this.findControlPointAt(pt, this.editTarget);
          if (cpIdx !== this.hoveredControlPointIndex) {
            this.hoveredControlPointIndex = cpIdx >= 0 ? cpIdx : null;
            this.renderCanvas();
          }
          if (this.activeFMode === 'adjust') {
            canvas.style.cursor = cpIdx >= 0 ? 'grab' : 'crosshair';
          } else if (this.activeFMode === 'delete') {
            canvas.style.cursor = cpIdx >= 0 ? 'pointer' : 'crosshair';
          }
        } else {
          if (this.hoveredControlPointIndex !== null) {
            this.hoveredControlPointIndex = null;
            this.renderCanvas();
          }
          if (this.activeFMode === 'add') {
            canvas.style.cursor = 'crosshair';
          }
        }
      }

      this.handleCanvasHover(e);
    });

    const endDrag = () => {
      if (this.draggingControlPoint !== null) {
        const cpIdx = this.draggingControlPoint;
        this.draggingControlPoint = null;
        canvas.style.cursor = this.hoveredControlPointIndex !== null ? 'grab' : 'crosshair';
        if (this.dragStartSnapshot && this.controlPoints[cpIdx]) {
          const origCp = this.dragStartSnapshot.controlPoints[cpIdx];
          const currCp = this.controlPoints[cpIdx];
          if (!origCp || Math.hypot(currCp.x - origCp.x, currCp.y - origCp.y) > 0.5) {
            this.history.pushSnapshot(this.dragStartSnapshot);
            this.showHudNotice('已微调控制点位置 (可按 Ctrl+Z 撤销)');
          }
        }
        this.dragStartSnapshot = null;
        this.callbacks.onModelRefitted?.();
        this.callbacks.onControlPointsChanged?.(this.controlPoints);
        this.notifySelectedControlPoint();
        return;
      }
      if (this.panning) {
        this.panning = null;
        return;
      }
      if (this.excludeArmed && this.excludePreview) {
        const [x0, y0, x1, y1] = this.excludePreview;
        if (Math.abs(x1 - x0) > 4 && Math.abs(y1 - y0) > 4) {
          this.history.push('添加排除区', this.captureState());
          this.excludeBoxes.push([
            Math.round(x0),
            Math.round(y0),
            Math.round(x1),
            Math.round(y1),
          ]);
          this.showHudNotice('已添加排除区 (可按 Ctrl+Z 撤销)');
        }
        this.excludePreview = null;
        this.excludeDragStart = null;
        this.excludeArmed = false;
        this.applyExcludeArmedUI();
        this.updateExcludeCount();
        this.renderCanvas();
        this.callbacks.onExcludeBoxesChanged?.();
        return;
      }
      this.draggingMarker = null;
    };
    canvas.addEventListener('mouseup', endDrag);
    window.addEventListener('mouseup', endDrag);
    canvas.addEventListener('mouseleave', () => {
      if (this.draggingControlPoint !== null) {
        endDrag();
      }
      this.hoveredControlPointIndex = null;
      this.draggingMarker = null;
      this.panning = null;
      if (this.excludeDragStart) endDrag();
      this.renderCanvas();
    });

    canvas.addEventListener('click', (e) => {
      if (!this.calibPicking || this.excludeArmed) return;
      const pt = this.canvasToImage(e.clientX, e.clientY);
      if (this.findMarkerAt(pt) >= 0) return;
      this.addCalibMarker(pt);
    });

    // 绑定编辑目标分段按钮 (均值/下界/上界)
    this.container.querySelectorAll('.ad-target-btn').forEach((btn) => {
      const handleTargetClick = () => {
        const t = btn.getAttribute('data-target') as 'curve' | 'lower' | 'upper' | null;
        if (t) {
          this.setEditTarget(t);
          const name = t === 'curve' ? '均值代表线' : t === 'lower' ? '95% 置信下界' : '95% 置信上界';
          this.showHudNotice(`编辑目标: ${name}`);
        }
      };
      btn.addEventListener('click', handleTargetClick);
      this.disposers.push(() => btn.removeEventListener('click', handleTargetClick));
    });

    // 绑定编辑目标下拉框变更事件 (兼容外部驱动与测试)
    const selTarget = this.container.querySelector('#ad-sel-edit-target') as HTMLSelectElement | null;
    if (selTarget) {
      const handleSelChange = () => {
        const v = selTarget.value as 'curve' | 'lower' | 'upper';
        this.setEditTarget(v);
      };
      selTarget.addEventListener('change', handleSelChange);
      this.disposers.push(() => selTarget.removeEventListener('change', handleSelChange));
    }

    // 绑定撤销/重做按钮
    const btnUndo = this.container.querySelector('#ad-btn-undo');
    const btnRedo = this.container.querySelector('#ad-btn-redo');
    if (btnUndo) {
      const handleUndoClick = () => this.undo();
      btnUndo.addEventListener('click', handleUndoClick);
      this.disposers.push(() => btnUndo.removeEventListener('click', handleUndoClick));
    }
    if (btnRedo) {
      const handleRedoClick = () => this.redo();
      btnRedo.addEventListener('click', handleRedoClick);
      this.disposers.push(() => btnRedo.removeEventListener('click', handleRedoClick));
    }

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.code === 'Space' && !this.isSpaceDown) {
        this.isSpaceDown = true;
        canvas.style.cursor = 'grab';
      }
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;

      // 撤销快捷键 (Ctrl+Z / Cmd+Z，排除 Shift)
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && (e.key === 'z' || e.key === 'Z' || e.code === 'KeyZ')) {
        e.preventDefault();
        e.stopPropagation();
        this.undo();
        return;
      }

      // 重做快捷键 (Ctrl+Y / Cmd+Y 或 Ctrl+Shift+Z / Cmd+Shift+Z)
      if (
        (e.ctrlKey || e.metaKey) &&
        ((e.key === 'y' || e.key === 'Y' || e.code === 'KeyY') ||
          (e.shiftKey && (e.key === 'z' || e.key === 'Z' || e.code === 'KeyZ')))
      ) {
        e.preventDefault();
        e.stopPropagation();
        this.redo();
        return;
      }

      // 视口快捷键对齐主画布
      // 适屏 (F / f)
      if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === 'f' || e.key === 'F' || e.code === 'KeyF')) {
        e.preventDefault();
        this.fitViewport();
        this.showHudNotice('视图: 适应屏幕居中 (F)');
        return;
      }

      // 1:1 原始比例 (Ctrl+1 / Cmd+1)
      if ((e.ctrlKey || e.metaKey) && (e.key === '1' || e.code === 'Digit1')) {
        e.preventDefault();
        this.reset100();
        this.showHudNotice('视图: 1:1 原始尺寸 (Ctrl+1)');
        return;
      }

      // 视图放大 (+ / =)
      if (!e.altKey && (e.key === '=' || e.key === '+')) {
        e.preventDefault();
        this.zoomAtCentre(true, e.ctrlKey || e.metaKey);
        this.showHudNotice(`视图放大: ${Math.round(this.viewport.scale * 100)}%`);
        return;
      }

      // 视图缩小 (- / _)
      if (!e.altKey && (e.key === '-' || e.key === '_')) {
        e.preventDefault();
        this.zoomAtCentre(false, e.ctrlKey || e.metaKey);
        this.showHudNotice(`视图缩小: ${Math.round(this.viewport.scale * 100)}%`);
        return;
      }

      // 快捷键模式切换对齐主画布：S=微调, A=加点, D=删点, P=拾取测年点
      if (!e.ctrlKey && !e.metaKey && !e.altKey) {
        const k = e.key.toLowerCase();
        if (k === 's') {
          this.setActiveFMode('adjust');
          this.updateFModeUI('adjust');
          e.preventDefault();
          return;
        }
        if (k === 'a') {
          this.setActiveFMode('add');
          this.updateFModeUI('add');
          e.preventDefault();
          return;
        }
        if (k === 'd') {
          this.setActiveFMode('delete');
          this.updateFModeUI('delete');
          e.preventDefault();
          return;
        }
        if (k === 'p') {
          this.setActiveFMode('pickDate');
          this.updateFModeUI('pickDate');
          e.preventDefault();
          return;
        }

        // 快捷键 1/2/3 切换编辑目标：1=均值线, 2=置信下界, 3=置信上界
        if (e.key === '1' || e.code === 'Digit1') {
          this.setEditTarget('curve');
          this.showHudNotice('编辑目标: 均值代表线 (1)');
          e.preventDefault();
          return;
        }
        if (e.key === '2' || e.code === 'Digit2') {
          this.setEditTarget('lower');
          this.showHudNotice('编辑目标: 95% 置信下界 (2)');
          e.preventDefault();
          return;
        }
        if (e.key === '3' || e.code === 'Digit3') {
          this.setEditTarget('upper');
          this.showHudNotice('编辑目标: 95% 置信上界 (3)');
          e.preventDefault();
          return;
        }
        if (e.key === 'Tab') {
          const targets: Array<'curve' | 'lower' | 'upper'> = ['curve', 'lower', 'upper'];
          const norm = (t: string) => (t === 'min' ? 'lower' : t === 'max' ? 'upper' : t);
          const curIdx = targets.indexOf(norm(this.editTarget) as any);
          const nextTarget = targets[(curIdx + 1) % targets.length];
          this.setEditTarget(nextTarget);
          const name = nextTarget === 'curve' ? '均值线' : nextTarget === 'lower' ? '置信下界' : '置信上界';
          this.showHudNotice(`编辑目标: ${name} (Tab)`);
          e.preventDefault();
          return;
        }
      }

      // 控制点物理删除 (Delete / Backspace)
      if (e.key === 'Delete' || e.key === 'Backspace') {
        if (this.selectedControlPointIndex !== null && this.controlPoints[this.selectedControlPointIndex]) {
          this.history.push('删除控制点', this.captureState());
          this.controlPoints.splice(this.selectedControlPointIndex, 1);
          this.selectedControlPointIndex = null;
          this.refitCurveFromControlPoints();
          this.renderCanvas();
          this.notifySelectedControlPoint();
          this.showHudNotice('已删除控制点 (可按 Ctrl+Z 撤销)');
          e.preventDefault();
          return;
        }
      }

      // 控制点键盘微调（仿 WebPlotDigitizer：按 1 屏幕像素 1/zoom 自适应，Shift 加速粗调）
      if (!e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight' || e.key === 'ArrowUp' || e.key === 'ArrowDown')) {
        if (this.selectedControlPointIndex !== null && this.controlPoints[this.selectedControlPointIndex]) {
          const zoomScale = Math.max(this.viewport.scale || 1, 1e-6);
          const step = e.shiftKey
            ? Math.min(5, Math.max(1, 10 / zoomScale))
            : Math.min(0.25, Math.max(0.02, 1 / zoomScale));
          const cp = this.controlPoints[this.selectedControlPointIndex];
          let moved = false;
          if (e.key === 'ArrowLeft') {
            cp.x -= step;
            moved = true;
          } else if (e.key === 'ArrowRight') {
            cp.x += step;
            moved = true;
          } else if (e.key === 'ArrowUp') {
            cp.y -= step;
            moved = true;
          } else if (e.key === 'ArrowDown') {
            cp.y += step;
            moved = true;
          }
          if (moved) {
            if (!this.arrowKeyStartSnapshot) {
              this.arrowKeyStartSnapshot = this.captureState('微调控制点');
            }
            if (this.arrowKeyHistoryTimer) {
              clearTimeout(this.arrowKeyHistoryTimer);
            }
            this.arrowKeyHistoryTimer = window.setTimeout(() => {
              if (this.arrowKeyStartSnapshot) {
                this.history.pushSnapshot(this.arrowKeyStartSnapshot);
                this.arrowKeyStartSnapshot = null;
              }
              this.arrowKeyHistoryTimer = null;
            }, 500);

            this.refitCurveFromControlPoints(false);
            this.renderCanvas();
            this.notifySelectedControlPoint();
            e.preventDefault();
            return;
          }
        } else {
          this.showHudNotice('提示: 请先点击选中一个控制点，再使用方向键微调 (按 1/2/3 可切换目标线)');
        }
      }

      // Alt+方向键平移（issue #106）
      const pan = panDeltaFromArrowKey(e);
      if (pan) {
        e.preventDefault();
        this.viewport.panBy(pan.dx, pan.dy);
        this.renderCanvas();
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      if (e.code === 'Space') {
        this.isSpaceDown = false;
        canvas.style.cursor = this.excludeArmed ? 'crosshair' : 'default';
      }
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    this.disposers.push(() => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    });

    const observedParent = canvas.parentElement;
    if (typeof ResizeObserver !== 'undefined' && observedParent) {
      const ro = new ResizeObserver(() => this.renderCanvas());
      ro.observe(observedParent);
      this.disposers.push(() => ro.disconnect());
    }
  }

  public dispose(): void {
    if (this.arrowKeyHistoryTimer) {
      clearTimeout(this.arrowKeyHistoryTimer);
      this.arrowKeyHistoryTimer = null;
    }
    if (this.hudNoticeTimer) {
      clearTimeout(this.hudNoticeTimer);
      this.hudNoticeTimer = null;
    }
    this.disposers.forEach((fn) => {
      try {
        fn();
      } catch {
        /* teardown must not throw */
      }
    });
    this.disposers = [];
    this.isSpaceDown = false;
    this.panning = null;
  }
}
