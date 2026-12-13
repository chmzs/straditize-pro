import { notify, notifyError } from '../../ui/feedback';
import { generateAxisTicks } from '../../utils/axisTicks';
import {
  AgeDepthModelInspectionData,
  ControlPoint,
  DatingPoint,
  MappedSamplesData,
} from './types';

export interface AgeDepthDatingTableCallbacks {
  onModelModified?: () => void;
  onDatingPointsChanged?: (points: DatingPoint[]) => void;
  onSwitchTab?: (tab: 'visual' | 'table' | 'modeling') => void;
  onSamplesModified?: (mappedSamples: MappedSamplesData) => Promise<void>;
  onControlPointModified?: (idx: number, age: number, depth: number) => void;
  onControlPointsBatchModified?: (updates: Array<{ idx: number; age: number; depth: number }>) => void;
  onControlPointDeleted?: (idx: number) => void;
  onControlPointAdded?: (age: number, depth: number, kind: 'curve' | 'lower' | 'upper') => void;
  onControlPointsSorted?: () => void;
  onPastedCurveData?: (data: AgeDepthModelInspectionData) => void;
  onRefreshSamples?: () => void;
  onSedRateVariableChanged?: (colName: string) => void;
}

/**
 * Renders a number. By default formatted to 3 decimal places (display precision).
 * It is DISPLAY-ONLY: the underlying values, the sync to the backend and the
 * exports keep full precision; only the rendered text is rounded.
 */
let displayDecimals: number | null = 3;

export function getDisplayDecimals(): number | null {
  return displayDecimals;
}

export function setDisplayDecimals(n: number | null): void {
  displayDecimals = n;
}

export function formatNumber(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '';
  if (displayDecimals === null) return String(value);
  return value.toFixed(displayDecimals);
}

export class AgeDepthDatingTable {
  private container: HTMLElement;
  private callbacks: AgeDepthDatingTableCallbacks;

  private tableMode: 'points' | 'samples' = 'points';
  private suppressPointsTableRerender: boolean = false;
  private pointsDirtyForSamples: boolean = false;
  private pointsHasPendingEdits: boolean = false;
  private syncStatusTimer: ReturnType<typeof setTimeout> | null = null;

  public hasPendingPointEdits(): boolean {
    return this.pointsHasPendingEdits;
  }

  public setSyncStatus(message: string, durationMs: number = 3000): void {
    const statusEl = this.container.querySelector('#ad-table-sync-status');
    if (!statusEl) return;
    if (this.syncStatusTimer !== null) {
      clearTimeout(this.syncStatusTimer);
      this.syncStatusTimer = null;
    }
    statusEl.textContent = message;
    if (durationMs > 0 && message) {
      this.syncStatusTimer = setTimeout(() => {
        statusEl.textContent = '';
        this.syncStatusTimer = null;
      }, durationMs);
    }
  }
  private inspectionData: AgeDepthModelInspectionData | null = null;
  private mappedSamples: MappedSamplesData | null = null;
  private controlPoints: ControlPoint[] = [];
  private pointsFilter: 'all' | 'curve' | 'lower' | 'upper' = 'all';
  private datingPoints: DatingPoint[] = [];
  private pxToAgeDepthFn: ((x: number, y: number) => { age: number; depth: number } | null) | null = null;
  private ageDepthToPxFn: ((age: number, depth: number) => { x: number; y: number } | null) | null = null;

  /** Column currently driving the header sort; null = source order. */
  private sortKey: 'depth' | 'age' | 'lower' | 'upper' | 'min' | 'max' | null = null;
  private sortAsc = true;
  private sedRateXAxis: 'age' | 'depth' = 'age';
  private primaryAxis: 'age' | 'depth' = 'depth';
  private availableColumns: Array<{ id: string; name: string; unit?: string }> = [];
  private selectedVariableCol: string = '';
  private columnValuesCache: Map<string, { depths: number[]; values: number[] }> = new Map();
  private columnValuesError: Map<string, string> = new Map();

  constructor(container: HTMLElement, callbacks: AgeDepthDatingTableCallbacks = {}) {
    this.container = container;
    this.callbacks = callbacks;

    this.bindTableControls();
  }

  // --- Getters & Setters ---

  public setAvailableColumns(columns: Array<{ id: string; name: string; unit?: string }>): void {
    this.availableColumns = columns.filter((c) => c && c.name && c.name.trim().length > 0);
    this.populateVariableSelect();
  }

  public setVariableValues(colName: string, depths: number[], values: number[]): void {
    this.columnValuesError.delete(colName);
    this.columnValuesCache.set(colName, { depths, values });
    this.renderSedRateProfile();
  }

  public setVariableError(colName: string, message: string): void {
    this.columnValuesCache.delete(colName);
    this.columnValuesError.set(colName, message);
    this.renderSedRateProfile();
  }

  public getSelectedVariable(): string {
    return this.selectedVariableCol;
  }

  public getCurrentProfileDepths(): number[] {
    if (!this.inspectionData?.depths) return [];
    return [...this.inspectionData.depths];
  }

  private populateVariableSelect(): void {
    const sel = this.container.querySelector('#ad-sel-sedrate-var') as HTMLSelectElement | null;
    if (!sel) return;
    const currentVal = this.selectedVariableCol;
    sel.innerHTML = '<option value="">纯速率 (accrate)</option>';
    for (const col of this.availableColumns) {
      const opt = document.createElement('option');
      opt.value = col.name;
      opt.textContent = col.unit ? `${col.name} (${col.unit})` : col.name;
      if (col.name === currentVal) opt.selected = true;
      sel.appendChild(opt);
    }
  }

  public getTableMode(): 'points' | 'samples' {
    return this.tableMode;
  }

  public setTableMode(mode: 'points' | 'samples'): void {
    this.tableMode = mode;
    this.updateTableModeUI();
    this.updateTableHeaders();
    this.renderFullDataTable();
    this.updateMappingTable();
    this.renderSedRateProfile();
  }

  private updateTableModeUI(): void {
    const btnPoints = this.container.querySelector('#ad-tbl-view-points');
    const btnSamples = this.container.querySelector('#ad-tbl-view-samples');
    const selFilter = this.container.querySelector('#ad-tbl-points-filter') as HTMLElement | null;
    const btnAddPoint = this.container.querySelector('#ad-tbl-btn-add-point') as HTMLElement | null;
    const btnRefreshSamples = this.container.querySelector('#ad-tbl-btn-refresh-samples') as HTMLElement | null;
    const btnSort = this.container.querySelector('#ad-tbl-btn-sort') as HTMLElement | null;
    const btnPaste = this.container.querySelector('#ad-tbl-btn-paste') as HTMLElement | null;
    const btnApplyPoints = this.container.querySelector('#ad-tbl-btn-apply-points') as HTMLElement | null;
    const btnToggleSide = this.container.querySelector('#ad-btn-toggle-side-table') as HTMLElement | null;
    const footerHint = this.container.querySelector('#ad-table-footer-hint') as HTMLElement | null;

    const isPoints = this.tableMode === 'points';
    btnPoints?.classList.toggle('active', isPoints);
    btnSamples?.classList.toggle('active', !isPoints);

    if (selFilter) selFilter.style.display = isPoints ? 'inline-block' : 'none';
    if (btnAddPoint) btnAddPoint.style.display = isPoints ? 'inline-block' : 'none';
    if (btnRefreshSamples) btnRefreshSamples.style.display = !isPoints ? 'inline-block' : 'none';
    if (btnSort) btnSort.style.display = isPoints ? 'inline-block' : 'none';
    if (btnPaste) btnPaste.style.display = isPoints ? 'inline-block' : 'none';
    if (btnApplyPoints) btnApplyPoints.style.display = isPoints ? 'inline-block' : 'none';
    if (btnToggleSide) btnToggleSide.textContent = isPoints ? '年代深度关系表' : '共识层位对照表';
    if (footerHint) {
      footerHint.textContent = isPoints
        ? '提示：年代深度关系表与画布双向联动；全部确认后点击右下角「应用年代模型」保存并生效。'
        : '提示：此表为只读对照视图，由年代深度关系表按区间插值（深度 < 0 自动钳位至 0 cm，不外推）；全部确认后点击右下角「应用年代模型」写入工程。';
    }
  }

  public setCoordinateConverters(
    pxToAd: (x: number, y: number) => { age: number; depth: number } | null,
    adToPx: (age: number, depth: number) => { x: number; y: number } | null
  ): void {
    this.pxToAgeDepthFn = pxToAd;
    this.ageDepthToPxFn = adToPx;
  }

  public pxToAgeDepth(x: number, y: number): { age: number; depth: number } | null {
    if (this.pxToAgeDepthFn) return this.pxToAgeDepthFn(x, y);
    return null;
  }

  private resolvePointAgeDepth(cp: ControlPoint): { age: number; depth: number } | null {
    if (
      cp.depth !== undefined &&
      cp.age !== undefined &&
      Number.isFinite(cp.depth) &&
      Number.isFinite(cp.age)
    ) {
      return { depth: cp.depth, age: cp.age };
    }
    return this.pxToAgeDepth(cp.x, cp.y);
  }

  public ageDepthToPx(age: number, depth: number): { x: number; y: number } | null {
    if (this.ageDepthToPxFn) return this.ageDepthToPxFn(age, depth);
    return null;
  }

  public setControlPoints(cps: ControlPoint[]): void {
    this.controlPoints = cps;
    this.pointsDirtyForSamples = true;
    if (this.tableMode === 'points' && !this.suppressPointsTableRerender) {
      this.renderFullDataTable();
    }
  }

  public getControlPoints(): ControlPoint[] {
    return this.controlPoints;
  }

  public setInspectionData(data: AgeDepthModelInspectionData | null): void {
    this.inspectionData = data;
    if (!(this.suppressPointsTableRerender && this.tableMode === 'points')) {
      this.updateTableHeaders();
      this.renderFullDataTable();
    } else {
      this.renderSedRateProfile();
    }
    this.updateMappingTable();
    this.updateQualityAuditCard();
    if (this.selectedVariableCol) {
      // 深度网格或模型重算时，自动重新请求当前变量在新网格下的真实读数
      this.callbacks.onSedRateVariableChanged?.(this.selectedVariableCol);
    }
    this.renderSedRateProfile();
  }

  public getInspectionData(): AgeDepthModelInspectionData | null {
    return this.inspectionData;
  }

  public setMappedSamples(samples: MappedSamplesData | null): void {
    this.mappedSamples = samples;
    if (this.tableMode === 'samples') {
      this.updateTableHeaders();
      this.renderFullDataTable();
      this.renderSedRateProfile();
    }
    this.updateMappingTable();
  }

  public getMappedSamples(): MappedSamplesData | null {
    return this.mappedSamples;
  }

  public setDatingPoints(points: DatingPoint[]): void {
    this.datingPoints = points;
    this.renderDatingTable();
  }

  public getDatingPoints(): DatingPoint[] {
    return this.getDatingTableData();
  }

  public setPrimaryAxis(axis: 'age' | 'depth'): void {
    this.primaryAxis = axis;
    this.updateTableHeaders();
    this.renderFullDataTable();
    this.renderSedRateProfile();
  }

  public getPrimaryAxis(): 'age' | 'depth' {
    return this.primaryAxis;
  }

  /**
   * 从当前拐点提取指定线轨的精确 (depth, age) 序列；不足 2 点则返回 null。
   */
  private getControlPointSeries(which: 'mean' | 'lower' | 'upper'): { depths: number[]; ages: number[] } | null {
    if (this.controlPoints.length < 2) return null;
    const matchKind = (k: ControlPoint['kind']) => {
      if (which === 'mean') return k === 'curve';
      if (which === 'lower') return k === 'lower' || k === 'min';
      return k === 'upper' || k === 'max';
    };
    const pts: Array<{ depth: number; age: number }> = [];
    for (const cp of this.controlPoints) {
      if (!matchKind(cp.kind)) continue;
      const ad = this.resolvePointAgeDepth(cp);
      if (ad && Number.isFinite(ad.depth) && Number.isFinite(ad.age)) {
        pts.push(ad);
      }
    }
    if (pts.length < 2) return null;
    pts.sort((a, b) => a.depth - b.depth);
    return {
      depths: pts.map((p) => p.depth),
      ages: pts.map((p) => p.age),
    };
  }

  /**
   * 分段线性插值（支持升序/降序，边界处钳位至端点，不外推）。
   */
  private interpolatePiecewise(xs: number[], ys: number[], targetX: number): number {
    const n = xs.length;
    if (n === 0) return 0;
    if (n === 1) return ys[0];

    const isAscending = xs[n - 1] >= xs[0];
    if (isAscending) {
      if (targetX <= xs[0]) return ys[0];
      if (targetX >= xs[n - 1]) return ys[n - 1];
      for (let i = 0; i < n - 1; i++) {
        if (targetX >= xs[i] && targetX <= xs[i + 1]) {
          const span = xs[i + 1] - xs[i];
          const frac = Math.abs(span) > 1e-9 ? (targetX - xs[i]) / span : 0;
          return ys[i] + frac * (ys[i + 1] - ys[i]);
        }
      }
    } else {
      if (targetX >= xs[0]) return ys[0];
      if (targetX <= xs[n - 1]) return ys[n - 1];
      for (let i = 0; i < n - 1; i++) {
        if (targetX <= xs[i] && targetX >= xs[i + 1]) {
          const span = xs[i + 1] - xs[i];
          const frac = Math.abs(span) > 1e-9 ? (targetX - xs[i]) / span : 0;
          return ys[i] + frac * (ys[i + 1] - ys[i]);
        }
      }
    }
    return ys[0];
  }

  /**
   * 当 primary_axis === 'age' 时，由已知 age 在模型中反向插值推导出 depth_est（边界钳位，不外推）
   */
  public invertDepthFromAge(targetAge: number): number {
    const cpSeries = this.getControlPointSeries('mean');
    if (cpSeries) {
      return this.interpolatePiecewise(cpSeries.ages, cpSeries.depths, targetAge);
    }
    if (!this.inspectionData || !this.inspectionData.ages || this.inspectionData.ages.length === 0) {
      return 0;
    }
    return this.interpolatePiecewise(this.inspectionData.ages, this.inspectionData.depths, targetAge);
  }

  /**
   * 在给定深度处插值获取 upper / lower / mean 年龄（边界钳位，不外推）
   */
  public interpAgeAtDepth(targetDepth: number, which: 'upper' | 'lower' | 'mean'): number {
    const cpSeries = this.getControlPointSeries(which);
    if (cpSeries) {
      return this.interpolatePiecewise(cpSeries.depths, cpSeries.ages, targetDepth);
    }
    if (!this.inspectionData || !this.inspectionData.depths || this.inspectionData.depths.length === 0) {
      return 0;
    }
    let targetArr = this.inspectionData.ages;
    if (which === 'upper') {
      targetArr = this.inspectionData.age_upper || this.inspectionData.age_max || targetArr;
    } else if (which === 'lower') {
      targetArr = this.inspectionData.age_lower || this.inspectionData.age_min || targetArr;
    }
    return this.interpolatePiecewise(this.inspectionData.depths, targetArr, targetDepth);
  }

  public getDepthUnit(): string {
    const el = this.container.querySelector('#ad-inp-depth-unit') as HTMLInputElement | null;
    return el?.value?.trim() || 'cm';
  }

  public getAgeUnit(): string {
    const el = this.container.querySelector('#ad-inp-age-unit') as HTMLInputElement | null;
    return el?.value?.trim() || 'cal yrBP';
  }

  public updateTableHeaders(): void {
    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();

    // 更新侧栏映射表表头
    const mappingThs = this.container.querySelectorAll('#ad-tbl-mapping thead th');
    if (mappingThs.length >= 4) {
      mappingThs[0].textContent = `深度 (${dUnit})`;
      mappingThs[1].textContent = `年代 (${aUnit})`;
      mappingThs[2].textContent = `95% 区间 (${aUnit})`;
      mappingThs[3].textContent = `沉积速率 (${dUnit}/yr)`;
    }

    const thead = this.container.querySelector('#ad-tbl-full thead');
    if (!thead) return;

    if (this.tableMode === 'points') {
      thead.innerHTML = `
        <tr>
          <th style="width: 50px; text-align: center;">#</th>
          <th style="width: 130px;">线轨</th>
          <th style="width: 120px;">深度 (${dUnit})</th>
          <th style="width: 130px;">年代 (${aUnit})</th>
          <th style="width: 120px;">像素 (X, Y)</th>
          <th style="width: 80px; text-align: center;">状态</th>
          <th style="width: 50px; text-align: center;">操作</th>
        </tr>
      `;
      return;
    }

    if (this.tableMode === 'samples') {
      if (this.primaryAxis === 'age') {
        thead.innerHTML = `
          <tr>
            <th style="width: 85px; text-align: center;" id="ad-tbl-th-id">层位 ID</th>
            <th class="ad-th-sortable" data-sort="age" style="width: 120px; cursor: pointer;" title="点击按年代排序">age (<span class="ad-th-unit-age">${aUnit}</span>) <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="depth" style="width: 110px; cursor: pointer;" title="点击按深度排序">depth (<span class="ad-th-unit-depth">${dUnit}</span>) <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="upper" style="width: 110px; cursor: pointer;" title="点击按 95% 上界排序">age_upper <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="lower" style="width: 110px; cursor: pointer;" title="点击按 95% 下界排序">age_lower <span class="ad-sort-ind"></span></th>
            <th style="width: 115px;">accrate_cmyr (<span class="ad-th-unit-rate">${dUnit}/yr</span>)</th>
            <th style="width: 115px;">accrate_cmyr_upper</th>
            <th style="width: 115px;">accrate_cmyr_lower</th>
          </tr>
        `;
      } else {
        thead.innerHTML = `
          <tr>
            <th style="width: 85px; text-align: center;" id="ad-tbl-th-id">层位 ID</th>
            <th class="ad-th-sortable" data-sort="depth" style="width: 110px; cursor: pointer;" title="点击按深度排序">depth (<span class="ad-th-unit-depth">${dUnit}</span>) <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="age" style="width: 120px; cursor: pointer;" title="点击按年代排序">age (<span class="ad-th-unit-age">${aUnit}</span>) <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="upper" style="width: 110px; cursor: pointer;" title="点击按 95% 上界排序">age_upper <span class="ad-sort-ind"></span></th>
            <th class="ad-th-sortable" data-sort="lower" style="width: 110px; cursor: pointer;" title="点击按 95% 下界排序">age_lower <span class="ad-sort-ind"></span></th>
            <th style="width: 115px;">accrate_cmyr (<span class="ad-th-unit-rate">${dUnit}/yr</span>)</th>
            <th style="width: 115px;">accrate_cmyr_upper</th>
            <th style="width: 115px;">accrate_cmyr_lower</th>
          </tr>
        `;
      }
      this.rebindSortHeaders();
      return;
    }
  }

  private rebindSortHeaders(): void {
    this.container.querySelectorAll<HTMLElement>('.ad-th-sortable').forEach((th) => {
      th.addEventListener('click', () => {
        const key = th.getAttribute('data-sort') as 'depth' | 'age' | 'min' | 'max' | 'lower' | 'upper' | null;
        if (key) this.sortByColumn(key);
      });
    });
    this.updateSortIndicators();
  }

  /**
   * 绘制符合学术期刊出图规范的沉积速率与通量剖面 (Sedimentation Rate & Influx Profile)
   * 采用高对比度墨线边框、内向刻度线、极简小圆点与自适应学术轴标题
   */
  public renderSedRateProfile(): void {
    const canvas = this.container.querySelector('#ad-sedrate-canvas') as HTMLCanvasElement | null;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();
    const summaryEl = this.container.querySelector('#ad-sedrate-meta');

    if (!this.inspectionData || !this.inspectionData.depths || this.inspectionData.depths.length < 2) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (summaryEl) summaryEl.textContent = '暂无沉积速率数据';
      return;
    }

    const d = this.inspectionData.depths;
    const a = this.inspectionData.ages;
    const sedRates = this.inspectionData.sed_rate;
    const sedSes = this.inspectionData.sed_rate_se;

    const rawPts: Array<{ depth: number; age: number; rate: number; se: number | null }> = [];
    if (Array.isArray(sedRates) && sedRates.length === d.length) {
      for (let i = 0; i < d.length; i++) {
        const r = sedRates[i];
        if (r !== null && r !== undefined && Number.isFinite(r)) {
          rawPts.push({ depth: d[i], age: a[i], rate: r, se: sedSes?.[i] ?? null });
        }
      }
    }

    if (rawPts.length < 2) {
      rawPts.length = 0;
      const stride = Math.max(1, Math.floor(d.length / 80));
      for (let i = stride; i < d.length; i += stride) {
        const dd = Math.abs(d[i] - d[i - stride]);
        const da = Math.abs(a[i] - a[i - stride]);
        if (da > 1e-2 && dd > 0) {
          const r = dd / da;
          rawPts.push({ depth: (d[i] + d[i - stride]) / 2, age: (a[i] + a[i - stride]) / 2, rate: r, se: null });
        }
      }
    }

    if (rawPts.length < 2) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      if (summaryEl) summaryEl.textContent = '层位点过少，无法绘制速率曲线';
      return;
    }

    // 变量计算：若选择了变量（如浓度），计算 通量 Influx = acc * Concentration
    const isFlux = Boolean(this.selectedVariableCol);
    const varName = this.selectedVariableCol;
    const varCache = isFlux ? this.columnValuesCache.get(varName) : null;
    const colMeta = isFlux ? this.availableColumns.find((c) => c.name === varName) : null;
    const cUnit = colMeta?.unit ? colMeta.unit.trim() : '';
    const fluxUnit = cUnit ? `${cUnit}·${dUnit}/yr` : `${dUnit}/yr`;

    // 辅助线性插值函数：从已取到的各深度变量值中内插出特定深度对应值
    const getVarValAtDepth = (targetD: number): number | null => {
      if (!varCache || !varCache.depths.length || !varCache.values.length) return null;
      const cd = varCache.depths;
      const cv = varCache.values;
      if (cd.length === 1) return cv[0];
      if (targetD <= cd[0]) return cv[0];
      if (targetD >= cd[cd.length - 1]) return cv[cv.length - 1];
      for (let k = 0; k < cd.length - 1; k++) {
        if (targetD >= cd[k] && targetD <= cd[k + 1]) {
          const span = cd[k + 1] - cd[k];
          if (span <= 1e-6) return cv[k];
          const frac = (targetD - cd[k]) / span;
          return cv[k] + frac * (cv[k + 1] - cv[k]);
        }
      }
      return cv[cv.length - 1];
    };

    const pts: Array<{ depth: number; age: number; val: number; se: number | null }> = [];
    for (const rp of rawPts) {
      if (!isFlux) {
        pts.push({ depth: rp.depth, age: rp.age, val: rp.rate, se: rp.se });
      } else {
        const cVal = getVarValAtDepth(rp.depth);
        if (cVal !== null && Number.isFinite(cVal)) {
          // 物理非负保护：地学花粉浓度与通量严禁出现负值
          const nonNegC = Math.max(0, cVal);
          const flux = Math.max(0, rp.rate * nonNegC);
          const fluxSe = rp.se !== null ? Math.max(0, rp.se * nonNegC) : null;
          pts.push({ depth: rp.depth, age: rp.age, val: flux, se: fluxSe });
        } else {
          // 变量值尚未加载完时保持显示速率或等待
          pts.push({ depth: rp.depth, age: rp.age, val: rp.rate, se: rp.se });
        }
      }
    }

    // 根据选定的 X 轴进行排序 (确保折线从左往右连续单调绘制)
    const isAge = this.sedRateXAxis === 'age';
    pts.sort((p1, p2) => (isAge ? p1.age - p2.age : p1.depth - p2.depth));

    // HiDPI 适配
    const dpr = window.devicePixelRatio || 1;
    const w = rect.width;
    const h = rect.height;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    ctx.resetTransform();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    // 留出边距放置学术坐标轴标注与刻度
    const padLeft = 58;
    const padRight = 24;
    const padTop = 18;
    const padBottom = 26;
    const plotW = Math.max(10, w - padLeft - padRight);
    const plotH = Math.max(10, h - padTop - padBottom);

    let minX = isAge ? pts[0].age : pts[0].depth;
    let maxX = isAge ? pts[0].age : pts[0].depth;
    let minVal = pts[0].val;
    let maxVal = pts[0].val;
    let sumVal = 0;

    for (const p of pts) {
      const xVal = isAge ? p.age : p.depth;
      if (xVal < minX) minX = xVal;
      if (xVal > maxX) maxX = xVal;
      const upper = p.se !== null && p.se > 0 ? p.val + p.se : p.val;
      const lower = p.se !== null && p.se > 0 ? Math.max(0, p.val - p.se) : p.val;
      if (lower < minVal) minVal = lower;
      if (upper > maxVal) maxVal = upper;
      sumVal += p.val;
    }
    const avgVal = sumVal / pts.length;
    const valSpan = maxVal - minVal;
    if (valSpan > 1e-6) {
      maxVal = maxVal + valSpan * 0.12;
      minVal = Math.max(0, minVal - valSpan * 0.05);
    } else {
      maxVal = Math.max(maxVal * 1.2, 1e-4);
      minVal = Math.max(0, minVal * 0.8);
    }

    const roundNum = (v: number, decimals: number): string => {
      const p = Math.pow(10, decimals);
      return String(Math.round(v * p) / p);
    };

    if (summaryEl) {
      const axisName = isAge ? `年代 Age (${aUnit})` : `深度 Depth (${dUnit})`;
      if (isFlux) {
        const varErr = this.columnValuesError.get(varName);
        if (varErr) {
          summaryEl.textContent = `无法计算通量 (${varName}): ${varErr}`;
        } else if (!varCache) {
          summaryEl.textContent = `正在提取 ${varName} 数值以计算通量... ｜ 坐标轴: ${axisName}`;
        } else {
          summaryEl.textContent = `平均通量: ${roundNum(avgVal, 4)} ${fluxUnit} ｜ 范围: ${roundNum(minVal, 4)} ~ ${roundNum(maxVal, 4)} ｜ 变量: ${varName}`;
        }
      } else {
        summaryEl.textContent = `平均: ${roundNum(avgVal, 4)} ${dUnit}/yr ｜ 范围: ${roundNum(minVal, 4)} ~ ${roundNum(maxVal, 4)} ${dUnit}/yr ｜ 坐标轴: ${axisName}`;
      }
    }

    const toX = (p: { depth: number; age: number }) => {
      const v = isAge ? p.age : p.depth;
      return padLeft + ((v - minX) / Math.max(1e-6, maxX - minX)) * plotW;
    };
    const toY = (val: number) => padTop + plotH - ((val - minVal) / Math.max(1e-6, maxVal - minVal)) * plotH;

    // 1. 生成自适应学术整洁刻度 (Nice Numbers)
    const xTicksRes = generateAxisTicks(minX, maxX, plotW, 110);
    const yTicksRes = generateAxisTicks(minVal, maxVal, plotH, 28);

    // 绘制学术出图风格背景与浅灰虚线网格 (仅在主刻度处对齐)
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(padLeft, padTop, plotW, plotH);

    ctx.save();
    ctx.setLineDash([2, 3]);
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.4)';
    ctx.lineWidth = 1;

    for (const yv of yTicksRes.majorTicks) {
      const py = toY(yv);
      if (py > padTop + 2 && py < padTop + plotH - 2) {
        ctx.beginPath();
        ctx.moveTo(padLeft, py);
        ctx.lineTo(padLeft + plotW, py);
        ctx.stroke();
      }
    }

    for (const xv of xTicksRes.majorTicks) {
      const px = padLeft + ((xv - minX) / Math.max(1e-6, maxX - minX)) * plotW;
      if (px > padLeft + 2 && px < padLeft + plotW - 2) {
        ctx.beginPath();
        ctx.moveTo(px, padTop);
        ctx.lineTo(px, padTop + plotH);
        ctx.stroke();
      }
    }
    ctx.restore();

    // 2. 绘制误差置信带 (若有 standard error)
    const hasSe = pts.some((p) => p.se !== null && p.se > 0);
    if (hasSe) {
      ctx.fillStyle = isFlux ? 'rgba(16, 185, 129, 0.16)' : 'rgba(29, 78, 216, 0.16)';
      ctx.beginPath();
      for (let i = 0; i < pts.length; i++) {
        const seVal = pts[i].se || 0;
        const px = toX(pts[i]);
        const pyTop = toY(pts[i].val + seVal);
        if (i === 0) ctx.moveTo(px, pyTop);
        else ctx.lineTo(px, pyTop);
      }
      for (let i = pts.length - 1; i >= 0; i--) {
        const seVal = pts[i].se || 0;
        const px = toX(pts[i]);
        const pyBot = toY(Math.max(0, pts[i].val - seVal));
        ctx.lineTo(px, pyBot);
      }
      ctx.closePath();
      ctx.fill();
    }

    // 3. 绘制主体折线 (速率用经典学术蓝，通量用墨绿以示区分)
    const lineColor = isFlux ? '#059669' : '#1d4ed8';
    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 2;
    ctx.beginPath();
    for (let i = 0; i < pts.length; i++) {
      const px = toX(pts[i]);
      const py = toY(pts[i].val);
      if (i === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    }
    ctx.stroke();

    // 4. 绘制数据点小圆圈（极简小圆点，半径 1.2，零复杂抽样）
    ctx.fillStyle = lineColor;
    for (let i = 0; i < pts.length; i++) {
      const p = pts[i];
      const px = toX(p);
      const py = toY(p.val);
      ctx.beginPath();
      ctx.arc(px, py, 1.2, 0, Math.PI * 2);
      ctx.fill();
    }

    // 5. 绘制学术出图规范的深色边框（Box Outline）与内向刻度短线（Tick Marks）
    ctx.strokeStyle = '#0f172a';
    ctx.lineWidth = 1.4;
    ctx.strokeRect(padLeft, padTop, plotW, plotH);

    const tickMajorLen = 5;
    const tickMinorLen = 2.5;

    // Y 轴刻度短线与高对比度文字
    ctx.font = '600 10px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    ctx.fillStyle = '#0f172a';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    // Y 轴次刻度 (短刻度，无标签)
    ctx.lineWidth = 1.0;
    for (const yv of yTicksRes.minorTicks) {
      const py = toY(yv);
      if (py >= padTop && py <= padTop + plotH) {
        ctx.beginPath();
        ctx.moveTo(padLeft, py);
        ctx.lineTo(padLeft + tickMinorLen, py);
        ctx.moveTo(padLeft + plotW, py);
        ctx.lineTo(padLeft + plotW - tickMinorLen, py);
        ctx.stroke();
      }
    }

    // Y 轴主刻度 (长刻度 + 自动小数位标签)
    ctx.lineWidth = 1.4;
    for (const yv of yTicksRes.majorTicks) {
      const py = toY(yv);
      if (py >= padTop && py <= padTop + plotH) {
        ctx.beginPath();
        ctx.moveTo(padLeft, py);
        ctx.lineTo(padLeft + tickMajorLen, py);
        ctx.moveTo(padLeft + plotW, py);
        ctx.lineTo(padLeft + plotW - tickMajorLen, py);
        ctx.stroke();
        ctx.fillText(yv.toFixed(yTicksRes.decimals), padLeft - 6, py);
      }
    }

    // X 轴刻度短线与高对比度文字
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';

    // X 轴次刻度 (短刻度，无标签)
    ctx.lineWidth = 1.0;
    for (const xv of xTicksRes.minorTicks) {
      const px = padLeft + ((xv - minX) / Math.max(1e-6, maxX - minX)) * plotW;
      if (px >= padLeft && px <= padLeft + plotW) {
        ctx.beginPath();
        ctx.moveTo(px, padTop + plotH);
        ctx.lineTo(px, padTop + plotH - tickMinorLen);
        ctx.moveTo(px, padTop);
        ctx.lineTo(px, padTop + tickMinorLen);
        ctx.stroke();
      }
    }

    // X 轴主刻度 (长刻度 + 自动小数位标签)
    ctx.lineWidth = 1.4;
    for (const xv of xTicksRes.majorTicks) {
      const px = padLeft + ((xv - minX) / Math.max(1e-6, maxX - minX)) * plotW;
      if (px >= padLeft && px <= padLeft + plotW) {
        ctx.beginPath();
        ctx.moveTo(px, padTop + plotH);
        ctx.lineTo(px, padTop + plotH - tickMajorLen);
        ctx.moveTo(px, padTop);
        ctx.lineTo(px, padTop + tickMajorLen);
        ctx.stroke();
        const labelText = xv.toFixed(xTicksRes.decimals);
        ctx.fillText(labelText, px, padTop + plotH + 5);
      }
    }

    // 6. 绘制学术坐标轴标题与物理单位
    ctx.font = '700 10.5px -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
    ctx.fillStyle = '#0f172a';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'bottom';
    const yAxisTitle = isFlux
      ? `通量 Influx (${varName} × acc, ${fluxUnit})`
      : `沉积速率 accrate (${dUnit}/yr)`;
    ctx.fillText(yAxisTitle, padLeft, padTop - 3);

    // X 轴标题（位于下方居中）
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const axisTitle = isAge ? `年代 Age (${aUnit})` : `深度 Depth (${dUnit})`;
    ctx.fillText(axisTitle, padLeft + plotW / 2, padTop + plotH + 15);
  }

  // --- Geological Parameters & Event Bounds ---

  public getSelectedThickness(): number {
    const activeBtn = this.container.querySelector('.ad-btn-thick.active');
    return activeBtn ? parseFloat(activeBtn.getAttribute('data-thick') || '5') : 5.0;
  }

  public getHiatusDepths(): number[] | undefined {
    const chk = this.container.querySelector('#ad-chk-hiatus') as HTMLInputElement | null;
    if (chk && chk.checked) {
      const val = (this.container.querySelector('#ad-inp-hiatus-depth') as HTMLInputElement | null)?.value.trim();
      if (val) {
        const d = parseFloat(val);
        if (!isNaN(d)) return [d];
      }
    }
    return undefined;
  }

  public getDeltaR(): number | undefined {
    const chk = this.container.querySelector('#ad-chk-dr') as HTMLInputElement | null;
    if (chk && chk.checked) {
      const val = (this.container.querySelector('#ad-inp-dr-val') as HTMLInputElement | null)?.value;
      if (val) return parseFloat(val);
    }
    return undefined;
  }

  public getDeltaRStd(): number | undefined {
    const chk = this.container.querySelector('#ad-chk-dr') as HTMLInputElement | null;
    if (chk && chk.checked) {
      const val = (this.container.querySelector('#ad-inp-dr-std') as HTMLInputElement | null)?.value;
      if (val) return parseFloat(val);
    }
    return undefined;
  }

  public getDatingTableData(): DatingPoint[] {
    const rows = this.container.querySelectorAll('#ad-dating-tbody tr');
    if (!rows || rows.length === 0) return this.datingPoints;

    const list: DatingPoint[] = [];
    rows.forEach((tr, idx) => {
      const inps = tr.querySelectorAll('input');
      const sel = tr.querySelector('select');
      if (inps.length >= 5) {
        list.push({
          id: inps[0].value.trim() || `14C_${idx + 1}`,
          depth: parseFloat(inps[1].value) || 0,
          age: parseFloat(inps[2].value) || 0,
          error: parseFloat(inps[3].value) || 30,
          thickness: parseFloat(inps[4].value) || 1,
          cc: sel ? parseInt(sel.value, 10) : 1,
        });
      }
    });
    this.datingPoints = list;
    return list;
  }

  // --- Rendering Tab 3: Dating Table ---

  public renderDatingTable(): void {
    const tbody = this.container.querySelector('#ad-dating-tbody');
    if (!tbody) return;

    tbody.innerHTML = '';
    this.datingPoints.forEach((p, idx) => {
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><input type="text" class="ad-date-id" value="${p.id}" style="width:100%;font-size:10px;" /></td>
        <td><input type="number" class="ad-date-depth" value="${p.depth}" style="width:100%;font-size:10px;" /></td>
        <td><input type="number" class="ad-date-age" value="${p.age}" style="width:100%;font-size:10px;" /></td>
        <td><input type="number" class="ad-date-error" value="${p.error}" style="width:100%;font-size:10px;" /></td>
        <td><input type="number" class="ad-date-thick" value="${p.thickness}" style="width:100%;font-size:10px;" /></td>
        <td>
          <select class="ad-date-cc" style="width:100%;font-size:9.5px;">
            <option value="1" ${p.cc === 1 ? 'selected' : ''}>IntCal20</option>
            <option value="2" ${p.cc === 2 ? 'selected' : ''}>Marine20</option>
            <option value="3" ${p.cc === 3 ? 'selected' : ''}>SHCal20</option>
            <option value="0" ${p.cc === 0 ? 'selected' : ''}>Non-14C</option>
          </select>
        </td>
        <td style="text-align: center;">
          <button class="icon-btn btn-del-date-row" data-idx="${idx}" style="color: var(--accent-red); font-size: 13px; cursor: pointer; background: none; border: none; padding: 0 4px;">&times;</button>
        </td>
      `;
      tr.querySelector('.ad-date-id')?.addEventListener('change', (e) => {
        p.id = (e.target as HTMLInputElement).value.trim() || p.id;
        this.callbacks.onDatingPointsChanged?.(this.datingPoints);
      });
      tr.querySelector('.ad-date-depth')?.addEventListener('change', (e) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) {
          p.depth = v;
          this.callbacks.onDatingPointsChanged?.(this.datingPoints);
        }
      });
      tr.querySelector('.ad-date-age')?.addEventListener('change', (e) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) {
          p.age = v;
          this.callbacks.onDatingPointsChanged?.(this.datingPoints);
        }
      });
      tr.querySelector('.ad-date-error')?.addEventListener('change', (e) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) {
          p.error = v;
          this.callbacks.onDatingPointsChanged?.(this.datingPoints);
        }
      });
      tr.querySelector('.ad-date-thick')?.addEventListener('change', (e) => {
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) {
          p.thickness = v;
          this.callbacks.onDatingPointsChanged?.(this.datingPoints);
        }
      });
      tr.querySelector('.ad-date-cc')?.addEventListener('change', (e) => {
        p.cc = parseInt((e.target as HTMLSelectElement).value, 10) || 0;
        this.callbacks.onDatingPointsChanged?.(this.datingPoints);
      });
      tbody.appendChild(tr);
    });

    tbody.querySelectorAll('.btn-del-date-row').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const rowIdx = parseInt((btn as HTMLElement).getAttribute('data-idx') || '-1', 10);
        if (rowIdx >= 0 && rowIdx < this.datingPoints.length) {
          this.datingPoints.splice(rowIdx, 1);
          this.renderDatingTable();
          this.callbacks.onDatingPointsChanged?.(this.datingPoints);
        }
      });
    });
  }

  public addDateRow(): void {
    const nextNum = this.datingPoints.length + 1;
    const lastDepth = this.datingPoints.length > 0 ? this.datingPoints[this.datingPoints.length - 1].depth + 20 : 10;
    const lastAge = this.datingPoints.length > 0 ? this.datingPoints[this.datingPoints.length - 1].age + 500 : 500;
    this.datingPoints.push({
      id: `14C_${nextNum}`,
      depth: lastDepth,
      age: lastAge,
      error: 30,
      thickness: 1,
      cc: 1,
    });
    this.renderDatingTable();
    this.callbacks.onDatingPointsChanged?.(this.datingPoints);
  }

  // --- Rendering Side Mapping Table ---

  public updateMappingTable(): void {
    const visualPanel = this.container.querySelector('#ad-tab-panel-visual') as HTMLElement | null;
    if (visualPanel && visualPanel.style.display === 'none') {
      return;
    }
    const tbody = this.container.querySelector('#ad-mapping-tbody');
    if (!tbody) return;

    tbody.innerHTML = '';

    if (!this.inspectionData) {
      tbody.innerHTML = `<tr><td colspan="4" style="text-align: center; color: var(--text-muted); padding: 12px;">尚未执行识别提取</td></tr>`;
      return;
    }

    const rates = this.mappedSamples?.rate;
    const accMid = rates?.acc_rate_yr_per_depth;
    const accLo = rates?.acc_rate_yr_per_depth_min;
    const accHi = rates?.acc_rate_yr_per_depth_max;
    // Significant digits, not fixed decimals: rates run from 0.008 to 1200 on real figures,
    // so `toFixed(2)` printed "0.01" and "1200.00" for values that are precise to six digits.
    const fmt = (v: number | null | undefined): string =>
      v === null || v === undefined || !Number.isFinite(v) ? '—' : formatNumber(v);
    const rateCell = (i: number): string => {
      const mid = accMid?.[i];
      if (mid === undefined) {
        return '<td style="color:var(--text-muted); font-size:9px;">—</td>';
      }
      if (mid === null) {
        return '<td style="color:var(--accent-amber); font-size:9px;" title="瞬时沉积层：该段历时为 0，速率无定义">∞</td>';
      }
      return (
        `<td style="color:var(--text-secondary); font-size:9.5px;">${fmt(mid)}` +
        `<br><span style="color:var(--text-muted); font-size:8.5px;">${fmt(accLo?.[i])}–${fmt(accHi?.[i])}</span></td>`
      );
    };

    const dUnit = this.getDepthUnit();
    if (this.tableMode === 'samples' && this.mappedSamples?.depths && this.mappedSamples.depths.length > 0) {
      const ms = this.mappedSamples;
      for (let i = 0; i < ms.depths.length; i++) {
        const tr = document.createElement('tr');
        const minVal = ms.age_lower !== undefined ? ms.age_lower[i] : (ms.age_min ? ms.age_min[i] : ms.age_est[i] - 100);
        const maxVal = ms.age_upper !== undefined ? ms.age_upper[i] : (ms.age_max ? ms.age_max[i] : ms.age_est[i] + 100);
        const hid = ms.horizon_id?.[i] || ('H' + String(i + 1).padStart(4, '0'));
        tr.innerHTML = `
          <td style="font-weight: 600; color: var(--accent-blue); padding: 2px 4px;"><span style="color: var(--text-muted); font-size: 8.5px; margin-right: 3px; font-family: var(--font-mono);">${hid}</span>${formatNumber(ms.depths[i])} ${dUnit}</td>
          <td style="padding: 2px 4px; font-family: var(--font-mono); font-size: 10px; font-weight: 600;" title="${ms.age_est[i]}">${formatNumber(ms.age_est[i])}</td>
          <td style="padding: 2px 4px; font-family: var(--font-mono); font-size: 9px; color: var(--text-secondary);" title="${minVal} ~ ${maxVal}">${formatNumber(minVal)} ~ ${formatNumber(maxVal)}</td>
          ${rateCell(i)}
        `;
        tbody.appendChild(tr);
      }

      this.updateQualityAuditCard();
      return;
    }

    const d = this.inspectionData.depths;
    const a = this.inspectionData.ages;
    const mi = this.inspectionData.age_lower || this.inspectionData.age_min || a;
    const ma = this.inspectionData.age_upper || this.inspectionData.age_max || a;

    for (let i = 0; i < d.length; i++) {
      const tr = document.createElement('tr');
      const isInverted = i > 0 && a[i] < a[i - 1];
      if (isInverted) tr.classList.add('ad-row-inversion');

      let rateStr = '—';
      if (i > 0 && d[i] !== d[i - 1]) {
        const da = Math.abs(a[i] - a[i - 1]);
        const dd = Math.abs(d[i] - d[i - 1]);
        // Significant digits, not toFixed(1): a 0.04 ka/cm rate printed as "0.0".
        rateStr = formatNumber(da / Math.max(1e-12, dd));
      }

      tr.innerHTML = `
        <td style="font-weight: 600; color: var(--accent-blue); padding: 1px 2px;">
          <input type="number" step="any" class="ad-tbl-input ad-input-side-depth" data-idx="${i}" value="${d[i]}" style="font-size: 10px;" />
        </td>
        <td style="padding: 1px 2px;">
          <input type="number" step="any" class="ad-tbl-input ad-input-side-age" data-idx="${i}" value="${formatNumber(a[i])}" style="font-size: 10px; font-weight: 600;" />
        </td>
        <td style="padding: 1px 2px;">
          <div style="display: flex; gap: 2px; align-items: center;">
            <input type="number" step="any" class="ad-tbl-input ad-input-side-min" data-idx="${i}" value="${formatNumber(mi[i])}" style="font-size: 9px;" />
            <span style="color: var(--text-muted); font-size: 9px;">~</span>
            <input type="number" step="any" class="ad-tbl-input ad-input-side-max" data-idx="${i}" value="${formatNumber(ma[i])}" style="font-size: 9px;" />
          </div>
        </td>
        <td style="color: var(--text-secondary); font-size: 9px;">${rateStr}</td>
      `;
      tbody.appendChild(tr);
    }

    tbody.querySelectorAll('.ad-input-side-depth').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        const idx = parseInt((e.target as HTMLElement).getAttribute('data-idx') || '0', 10);
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) this.onModelPointEdited(idx, 'depth', v);
      });
    });
    tbody.querySelectorAll('.ad-input-side-age').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        const idx = parseInt((e.target as HTMLElement).getAttribute('data-idx') || '0', 10);
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) this.onModelPointEdited(idx, 'age', v);
      });
    });
    tbody.querySelectorAll('.ad-input-side-min').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        const idx = parseInt((e.target as HTMLElement).getAttribute('data-idx') || '0', 10);
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) this.onModelPointEdited(idx, 'min', v);
      });
    });
    tbody.querySelectorAll('.ad-input-side-max').forEach((inp) => {
      inp.addEventListener('change', (e) => {
        const idx = parseInt((e.target as HTMLElement).getAttribute('data-idx') || '0', 10);
        const v = parseFloat((e.target as HTMLInputElement).value);
        if (Number.isFinite(v)) this.onModelPointEdited(idx, 'max', v);
      });
    });

    this.updateQualityAuditCard();
  }

  // --- Rendering Tab 2: Full Data Table ---

  public renderFullDataTable(): void {
    if (this.tableMode === 'points') {
      this.renderPointsTable();
    } else {
      this.renderSamplesTable();
    }
    this.renderSedRateProfile();
  }

  public renderPointsTable(): void {
    const tbody = this.container.querySelector('#ad-full-table-tbody');
    const badge = this.container.querySelector('#ad-table-summary-badge');
    if (!tbody) return;

    if (!this.controlPoints || this.controlPoints.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; color: var(--text-muted); padding: 30px;">暂无数值化控制点（可在左侧画布中点击【加点 (A)】或运行识别自动采集）</td></tr>`;
      if (badge) badge.textContent = '共 0 个控制点';
      return;
    }

    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();

    const curveCount = this.controlPoints.filter((p) => p.kind === 'curve').length;
    const lowerCount = this.controlPoints.filter((p) => p.kind === 'lower' || p.kind === 'min').length;
    const upperCount = this.controlPoints.filter((p) => p.kind === 'upper' || p.kind === 'max').length;

    let items = this.controlPoints.map((cp, realIdx) => ({ cp, realIdx }));
    if (this.pointsFilter !== 'all') {
      items = items.filter(({ cp }) => {
        const k = cp.kind === 'min' ? 'lower' : cp.kind === 'max' ? 'upper' : cp.kind;
        return k === this.pointsFilter;
      });
    }

    if (badge) {
      badge.textContent = `年代深度关系: ${items.length}/${this.controlPoints.length} ｜ 均值 ${curveCount} · 下界 ${lowerCount} · 上界 ${upperCount}`;
    }

    const rowsHtml: string[] = [];
    for (let pos = 0; pos < items.length; pos++) {
      const { cp, realIdx } = items[pos];
      const normKind = cp.kind === 'min' ? 'lower' : cp.kind === 'max' ? 'upper' : cp.kind;

      const tagColor = normKind === 'curve' ? '#38bdf8' : normKind === 'lower' ? '#fb923c' : '#a78bfa';
      const tagBg = normKind === 'curve' ? 'rgba(56,189,248,0.14)' : normKind === 'lower' ? 'rgba(251,146,60,0.14)' : 'rgba(167,139,250,0.14)';
      const tagBorder = normKind === 'curve' ? 'rgba(56,189,248,0.38)' : normKind === 'lower' ? 'rgba(251,146,60,0.38)' : 'rgba(167,139,250,0.38)';
      const tagName = normKind === 'curve' ? '均值线 (Mean)' : normKind === 'lower' ? '95%下界 (Lower)' : '95%上界 (Upper)';

      const ad = this.resolvePointAgeDepth(cp);
      const curAge = ad ? ad.age : 0;
      const curDepth = ad ? ad.depth : 0;

      rowsHtml.push(`
        <tr>
          <td style="text-align: center; font-weight: 600; font-family: var(--font-mono); font-size: 10px; color: var(--text-muted);">#${String(pos + 1).padStart(3, '0')}</td>
          <td style="padding: 2px 6px;">
            <span style="display: inline-block; padding: 1px 6px; border-radius: 3px; font-size: 9.5px; font-weight: 600; background: ${tagBg}; color: ${tagColor}; border: 1px solid ${tagBorder};">
              ${tagName}
            </span>
          </td>
          <td>
            <input type="number" step="any" class="ad-tbl-input ad-input-point-depth" data-real-idx="${realIdx}" value="${formatNumber(curDepth)}" title="深度 (${dUnit})" style="font-weight: 600; font-size: 10.5px;" />
          </td>
          <td>
            <input type="number" step="any" class="ad-tbl-input ad-input-point-age" data-real-idx="${realIdx}" value="${formatNumber(curAge)}" title="年代 (${aUnit})" style="font-size: 10.5px;" />
          </td>
          <td class="ad-point-px-cell" style="font-family: var(--font-mono); font-size: 9.5px; color: var(--text-muted);">
            (${Math.round(cp.x)}, ${Math.round(cp.y)})
          </td>
          <td style="text-align: center;">
            <span style="font-size: 9.5px; color: var(--status-success);">已捕获</span>
          </td>
          <td style="text-align: center;">
            <button class="ui-btn ui-btn--quiet ui-btn--xs ad-btn-del-point-row" data-real-idx="${realIdx}" title="删除此控制点" style="padding: 1px 6px; font-size: 9.5px; color: var(--accent-red);">✕</button>
          </td>
        </tr>
      `);
    }
    tbody.innerHTML = rowsHtml.join('');
    this.pointsHasPendingEdits = false;
  }

  public renderSamplesTable(): void {
    const tbody = this.container.querySelector('#ad-full-table-tbody');
    const badge = this.container.querySelector('#ad-table-summary-badge');
    if (!tbody) return;

    if (!this.mappedSamples || !this.mappedSamples.depths || this.mappedSamples.depths.length === 0) {
      tbody.innerHTML = `<tr><td colspan="8" style="text-align: center; color: var(--text-muted); padding: 30px;">主图当前未检测到采样层位数据（Step 7）</td></tr>`;
      if (badge) badge.textContent = '共 0 个层位';
      return;
    }

    const ms = this.mappedSamples;
    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();

    if (badge) {
      badge.textContent = `共识层位: ${ms.depths.length} 个 ｜ ${
        this.primaryAxis === 'age'
          ? `年代(${aUnit}) ➔ 深度(${dUnit})`
          : `深度(${dUnit}) ➔ 年代(${aUnit})`
      }`;
    }

    const sed = ms.sedimentation;
    const d = ms.depths;
    const a = ms.age_est;
    const mi = ms.age_lower !== undefined ? ms.age_lower : (ms.age_min ? ms.age_min : a.map((v) => v - 100));
    const ma = ms.age_upper !== undefined ? ms.age_upper : (ms.age_max ? ms.age_max : a.map((v) => v + 100));
    const order = this.displayOrder(d, a, mi, ma);

    const rowsHtml: string[] = [];
    for (let pos = 0; pos < order.length; pos++) {
      const i = order[pos];

      let ageVal = a[i];
      let depthVal = d[i];

      if (this.primaryAxis === 'age') {
        if (depthVal === undefined || depthVal === null || isNaN(depthVal)) {
          depthVal = this.invertDepthFromAge(ageVal);
          ms.depths[i] = depthVal;
        }
      } else {
        if (ageVal === undefined || ageVal === null || isNaN(ageVal)) {
          ageVal = this.interpAgeAtDepth(depthVal, 'mean');
          ms.age_est[i] = ageVal;
        }
      }

      const lowerVal = mi[i] !== undefined && !isNaN(mi[i]) ? mi[i] : this.interpAgeAtDepth(depthVal, 'lower');
      const upperVal = ma[i] !== undefined && !isNaN(ma[i]) ? ma[i] : this.interpAgeAtDepth(depthVal, 'upper');

      let accRate: number | null = null;
      let accUpper: number | null = null;
      let accLower: number | null = null;

      if (sed && Array.isArray(sed.sed_rate) && i < sed.sed_rate.length) {
        const mid = sed.sed_rate[i];
        if (mid !== null && mid !== undefined && Number.isFinite(mid)) {
          accRate = mid;
          const se = sed.sed_rate_se?.[i];
          if (se !== null && se !== undefined && Number.isFinite(se)) {
            accUpper = mid + 1.96 * se;
            accLower = Math.max(0, mid - 1.96 * se);
          }
        }
      }

      if (accRate === null && i > 0) {
        const prevD = d[i - 1];
        const prevA = a[i - 1];
        const da = Math.abs(ageVal - prevA);
        const dd = Math.abs(depthVal - prevD);
        if (da > 1e-6) {
          accRate = dd / da;
          accUpper = accRate;
          accLower = accRate;
        }
      }

      const isInverted = i > 0 && ageVal < a[i - 1];
      const hid = ms.horizon_id?.[i] || ('H' + String(i + 1).padStart(4, '0'));
      const rowCls = isInverted ? ' class="ad-row-inversion"' : '';

      if (this.primaryAxis === 'age') {
        rowsHtml.push(`<tr${rowCls}>
          <td style="text-align: center; font-weight: 600; color: var(--text-primary); font-family: var(--font-mono); font-size: 10px;">${hid}</td>
          <td class="ad-sample-cell-age" data-idx="${i}" style="font-weight: 600; font-family: var(--font-mono); font-size: 10.5px;" title="${ageVal}">${formatNumber(ageVal)}</td>
          <td class="ad-sample-cell-depth" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10.5px;" title="${depthVal}">${formatNumber(depthVal)}</td>
          <td class="ad-sample-cell-upper" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10px; color: var(--text-secondary);" title="${upperVal}">${formatNumber(upperVal)}</td>
          <td class="ad-sample-cell-lower" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10px; color: var(--text-secondary);" title="${lowerVal}">${formatNumber(lowerVal)}</td>
          <td style="color: var(--text-secondary); font-size: 10px; font-family: var(--font-mono);">${formatNumber(accRate)}</td>
          <td style="color: var(--text-muted); font-size: 9.5px; font-family: var(--font-mono);">${formatNumber(accUpper)}</td>
          <td style="color: var(--text-muted); font-size: 9.5px; font-family: var(--font-mono);">${formatNumber(accLower)}</td>
        </tr>`);
      } else {
        rowsHtml.push(`<tr${rowCls}>
          <td style="text-align: center; font-weight: 600; color: var(--text-primary); font-family: var(--font-mono); font-size: 10px;">${hid}</td>
          <td class="ad-sample-cell-depth" data-idx="${i}" style="font-weight: 600; font-family: var(--font-mono); font-size: 10.5px;" title="${depthVal}">${formatNumber(depthVal)}</td>
          <td class="ad-sample-cell-age" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10.5px;" title="${ageVal}">${formatNumber(ageVal)}</td>
          <td class="ad-sample-cell-upper" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10px; color: var(--text-secondary);" title="${upperVal}">${formatNumber(upperVal)}</td>
          <td class="ad-sample-cell-lower" data-idx="${i}" style="font-family: var(--font-mono); font-size: 10px; color: var(--text-secondary);" title="${lowerVal}">${formatNumber(lowerVal)}</td>
          <td style="color: var(--text-secondary); font-size: 10px; font-family: var(--font-mono);">${formatNumber(accRate)}</td>
          <td style="color: var(--text-muted); font-size: 9.5px; font-family: var(--font-mono);">${formatNumber(accUpper)}</td>
          <td style="color: var(--text-muted); font-size: 9.5px; font-family: var(--font-mono);">${formatNumber(accLower)}</td>
        </tr>`);
      }
    }
    tbody.innerHTML = rowsHtml.join('');
    this.pointsHasPendingEdits = false;
  }

  /**
   * Display permutation for the model table. The arrays themselves are never reordered
   * by a header click -- `data-idx`, the canvas overlay and the synced model all keep
   * working in original order; only the row sequence changes. Null sort key = source order.
   */
  private displayOrder(
    d: number[],
    a: number[],
    mi: number[],
    ma: number[]
  ): number[] {
    const idx = d.map((_, i) => i);
    if (this.sortKey === null) return idx;
    const col =
      this.sortKey === 'depth' ? d :
      this.sortKey === 'age' ? a :
      this.sortKey === 'min' ? mi : ma;
    const dir = this.sortAsc ? 1 : -1;
    idx.sort((x, y) => {
      const vx = col[x];
      const vy = col[y];
      // Non-finite (null rates serialise to null, never for depths, but be safe) sinks.
      const fx = Number.isFinite(vx) ? vx : Infinity;
      const fy = Number.isFinite(vy) ? vy : Infinity;
      return fx === fy ? x - y : (fx < fy ? -1 : 1) * dir;
    });
    return idx;
  }

  /** Header click: toggle ascending -> descending -> raw (null). */
  public sortByColumn(key: 'depth' | 'age' | 'min' | 'max' | 'lower' | 'upper'): void {
    const canonicalKey = key === 'lower' ? 'min' : key === 'upper' ? 'max' : key;
    if (this.sortKey === canonicalKey) {
      if (this.sortAsc) {
        this.sortAsc = false;
      } else {
        this.sortKey = null;
        this.sortAsc = true;
      }
    } else {
      this.sortKey = canonicalKey;
      this.sortAsc = true;
    }
    this.renderFullDataTable();
    this.updateSortIndicators();
  }

  private updateSortIndicators(): void {
    this.container.querySelectorAll<HTMLElement>('.ad-th-sortable').forEach((th) => {
      const ind = th.querySelector('.ad-sort-ind');
      if (!ind) return;
      const key = th.getAttribute('data-sort');
      ind.textContent =
        key && key === this.sortKey ? (this.sortAsc ? '▲' : '▼') : '';
    });
  }

  /**
   * Display precision for every number in this dialog (Format button). Display-only:
   * the underlying arrays, the sync to the backend, and exports keep the raw values.
   * Empty selection = raw values (default).
   */
  public applyDisplayPrecision(raw: string): void {
    if (raw === '') {
      setDisplayDecimals(null);
    } else {
      const n = Number.parseInt(raw, 10);
      if (!Number.isFinite(n) || n < 0 || n > 12) {
        notifyError('格式位数须为 0–12 的整数。');
        return;
      }
      setDisplayDecimals(n);
    }
    this.renderFullDataTable();
    this.updateMappingTable();
  }

  // --- Quality Audit Card ---
  public updateQualityAuditCard(): void {
    const card = this.container.querySelector('#ad-quality-card') as HTMLElement | null;
    const badge = this.container.querySelector('#ad-qc-badge') as HTMLElement | null;
    const details = this.container.querySelector('#ad-qc-details') as HTMLElement | null;
    if (!card || !badge || !details) return;

    if (!this.inspectionData) {
      card.style.display = 'none';
      return;
    }

    const d = this.inspectionData.depths || [];
    const a = this.inspectionData.ages || [];
    const mi = this.inspectionData.age_min || [];
    const ma = this.inspectionData.age_max || [];

    if (d.length === 0 || a.length === 0) {
      card.style.display = 'none';
      return;
    }

    let inversions = 0;
    for (let i = 1; i < a.length; i++) {
      if (a[i] < a[i - 1]) {
        inversions++;
      }
    }

    let totalSpan = 0;
    let validSpanCount = 0;
    for (let i = 0; i < d.length; i++) {
      if (ma[i] !== undefined && mi[i] !== undefined) {
        totalSpan += Math.abs(ma[i] - mi[i]);
        validSpanCount++;
      }
    }
    const avgSpan =
      validSpanCount > 0 ? formatNumber(totalSpan / validSpanCount) : '—';
    const depthSpan = formatNumber(Math.abs(d[d.length - 1] - d[0]));

    card.style.display = 'block';

    if (inversions === 0) {
      badge.textContent = '质量优良 (单调)';
      // 用状态 token，不写死 hex。裸 `#10b981` 是深色主题的绿，浅色主题下
      // 官方值是 `#047857`（5.48:1），硬编码的绿在浅色底上对比度不足，看起来"不协调"。
      badge.style.background = 'color-mix(in srgb, var(--status-success) 15%, transparent)';
      badge.style.color = 'var(--status-success)';
      badge.style.border = '1px solid color-mix(in srgb, var(--status-success) 40%, transparent)';
    } else {
      badge.textContent = `发现 ${inversions} 处年代倒置`;
      badge.style.background = 'color-mix(in srgb, var(--accent-red) 15%, transparent)';
      badge.style.color = 'var(--accent-red)';
      badge.style.border = '1px solid color-mix(in srgb, var(--accent-red) 40%, transparent)';
    }

    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();

    details.innerHTML = `
      <div>• 深度跨度: <b>${formatNumber(d[0])} ~ ${formatNumber(d[d.length - 1])} ${dUnit}</b> (跨 ${depthSpan} ${dUnit}, ${d.length} 个点位)</div>
      <div>• 年代跨度: <b>${formatNumber(a[0])} ~ ${formatNumber(a[a.length - 1])} ${aUnit}</b> (平均 95% CI 宽度: ±${avgSpan} yr)</div>
      ${inversions > 0 ? '<div style="color:var(--accent-red);">• 提示: 存在年代倒置，建议在倒置深度处修改表格数值、使用【微调 (S)】或拖框排除杂斑。</div>' : '<div style="color:var(--status-success);">• 年代单调递增，无层位倒置，拟合曲线连续平滑。</div>'}
    `;
  }

  // --- Row Manipulation & Import/Export ---

  public onModelPointEdited(
    idx: number,
    field: 'depth' | 'age' | 'min' | 'max',
    value: number
  ): void {
    if (!this.inspectionData) return;
    if (field === 'depth') {
      this.inspectionData.depths[idx] = value;
    } else if (field === 'age') {
      this.inspectionData.ages[idx] = value;
    } else if (field === 'min') {
      if (!this.inspectionData.age_min) this.inspectionData.age_min = [...this.inspectionData.ages];
      this.inspectionData.age_min[idx] = value;
    } else if (field === 'max') {
      if (!this.inspectionData.age_max) this.inspectionData.age_max = [...this.inspectionData.ages];
      this.inspectionData.age_max[idx] = value;
    }
    // Any edited row makes the attached windowed rates stale (they were fitted to the
    // pre-edit curve). Drop them; the table falls back to a finite difference recomputed
    // from the CURRENT values, which cannot display a stale number as a live one.
    this.invalidateWindowedRates();

    this.updateQualityAuditCard();
    this.renderSedRateProfile();
    this.callbacks.onModelModified?.();
  }

  /** Drop the attached windowed rates; see onModelPointEdited for why. */
  private invalidateWindowedRates(): void {
    if (!this.inspectionData) return;
    this.inspectionData.sed_rate = undefined;
    this.inspectionData.sed_rate_se = undefined;
    this.inspectionData.sed_window_depth = undefined;
  }

  public deleteTableRow(idx: number): void {
    if (!this.inspectionData || this.inspectionData.depths.length <= 2) {
      notifyError('年代模型至少需要保留 2 个层位。');
      return;
    }
    this.inspectionData.depths.splice(idx, 1);
    this.inspectionData.ages.splice(idx, 1);
    if (this.inspectionData.age_min) this.inspectionData.age_min.splice(idx, 1);
    if (this.inspectionData.age_max) this.inspectionData.age_max.splice(idx, 1);
    this.invalidateWindowedRates();

    this.updateQualityAuditCard();
    this.renderFullDataTable();
    this.updateMappingTable();
    this.callbacks.onModelModified?.();
  }

  public applyPointsTableEdits(): void {
    if (this.tableMode !== 'points') return;
    const tbody = this.container.querySelector('#ad-full-table-tbody');
    if (!tbody) return;

    const updates: Array<{ idx: number; age: number; depth: number }> = [];
    tbody.querySelectorAll('tr').forEach((tr) => {
      const depthInp = tr.querySelector('.ad-input-point-depth') as HTMLInputElement | null;
      const ageInp = tr.querySelector('.ad-input-point-age') as HTMLInputElement | null;
      if (!depthInp || !ageInp) return;
      const realIdx = parseInt(depthInp.getAttribute('data-real-idx') || '-1', 10);
      if (realIdx < 0 || !this.controlPoints[realIdx]) return;
      const newD = parseFloat(depthInp.value);
      const newA = parseFloat(ageInp.value);
      if (Number.isFinite(newD) && Number.isFinite(newA)) {
        updates.push({ idx: realIdx, age: newA, depth: newD });
      }
    });

    if (updates.length === 0) {
      notifyError('当前没有可应用的拐点数据，请先完成四点标定并采集拐点。');
      return;
    }

    this.pointsHasPendingEdits = false;
    this.callbacks.onControlPointsBatchModified?.(updates);
    this.setSyncStatus(`已将 ${updates.length} 个拐点坐标应用到画布曲线，并同步更新共识层位对照表。`, 3000);
  }

  public sortTableByDepth(): void {
    if (this.tableMode === 'points' && this.controlPoints.length >= 2) {
      this.callbacks.onControlPointsSorted?.();
      return;
    }
    if (!this.inspectionData || this.inspectionData.depths.length < 2) return;
    const indices = this.inspectionData.depths.map((_, i) => i);
    indices.sort((a, b) => this.inspectionData!.depths[a] - this.inspectionData!.depths[b]);

    this.inspectionData.depths = indices.map((i) => this.inspectionData!.depths[i]);
    this.inspectionData.ages = indices.map((i) => this.inspectionData!.ages[i]);
    if (this.inspectionData.age_lower) {
      this.inspectionData.age_lower = indices.map((i) => this.inspectionData!.age_lower![i]);
    }
    if (this.inspectionData.age_upper) {
      this.inspectionData.age_upper = indices.map((i) => this.inspectionData!.age_upper![i]);
    }
    if (this.inspectionData.age_min) {
      this.inspectionData.age_min = indices.map((i) => this.inspectionData!.age_min![i]);
    }
    if (this.inspectionData.age_max) {
      this.inspectionData.age_max = indices.map((i) => this.inspectionData!.age_max![i]);
    }
    // This sort permutes the arrays themselves, so the attached windowed rates must be
    // permuted identically or they would describe the wrong horizons. (They are also
    // refitted against a depth-sorted curve on the next sync, which is why this stays
    // valid rather than merely cosmetically aligned.)
    if (this.inspectionData.sed_rate) {
      this.inspectionData.sed_rate = indices.map((i) => this.inspectionData!.sed_rate![i]);
    }
    if (this.inspectionData.sed_rate_se) {
      this.inspectionData.sed_rate_se = indices.map((i) => this.inspectionData!.sed_rate_se![i]);
    }

    this.updateQualityAuditCard();
    this.renderFullDataTable();
    this.updateMappingTable();
    this.callbacks.onModelModified?.();
  }

  public async copyTableTsv(): Promise<void> {
    const dUnit = this.getDepthUnit();
    const aUnit = this.getAgeUnit();
    let tsv = '';
    let rowCount = 0;

    if (this.tableMode === 'samples' && this.mappedSamples?.depths?.length) {
      const ms = this.mappedSamples;
      const mi = ms.age_lower ?? ms.age_min ?? ms.age_est;
      const ma = ms.age_upper ?? ms.age_max ?? ms.age_est;
      tsv = `Horizon_ID\tDepth_${dUnit}\tAge_${aUnit}\tAge_Lower_${aUnit}\tAge_Upper_${aUnit}\n`;
      for (let i = 0; i < ms.depths.length; i++) {
        const hid = ms.horizon_id?.[i] || `H${String(i + 1).padStart(4, '0')}`;
        tsv += `${hid}\t${ms.depths[i]}\t${ms.age_est[i]}\t${mi[i] ?? ''}\t${ma[i] ?? ''}\n`;
      }
      rowCount = ms.depths.length;
    } else if (this.tableMode === 'points' && this.controlPoints.length > 0) {
      tsv = `Line\tDepth_${dUnit}\tAge_${aUnit}\tPx_X\tPx_Y\n`;
      for (const cp of this.controlPoints) {
        const ad = this.resolvePointAgeDepth(cp);
        const normKind = cp.kind === 'min' ? 'lower' : cp.kind === 'max' ? 'upper' : cp.kind;
        tsv += `${normKind}\t${ad ? ad.depth : ''}\t${ad ? ad.age : ''}\t${Math.round(cp.x)}\t${Math.round(cp.y)}\n`;
      }
      rowCount = this.controlPoints.length;
    } else if (this.inspectionData && this.inspectionData.depths.length > 0) {
      const d = this.inspectionData.depths;
      const a = this.inspectionData.ages;
      const mi = this.inspectionData.age_min || a;
      const ma = this.inspectionData.age_max || a;

      const sedRate = this.inspectionData.sed_rate || null;
      const sedSe = this.inspectionData.sed_rate_se || null;
      const hasRates = Boolean(sedRate && sedRate.length === d.length);
      // Header names carry the units; TSV pasted into a spreadsheet must stay interpretable.
      tsv = hasRates
        ? `Depth_${dUnit}\tAge_${aUnit}\tAge_Min_${aUnit}\tAge_Max_${aUnit}\tSed_rate_${dUnit}_per_yr\tSed_rate_se_${dUnit}_per_yr\n`
        : `Depth_${dUnit}\tAge_${aUnit}\tAge_Min_${aUnit}\tAge_Max_${aUnit}\n`;
      for (let i = 0; i < d.length; i++) {
        tsv += hasRates
          ? `${d[i]}\t${a[i]}\t${mi[i]}\t${ma[i]}\t${sedRate![i] ?? ''}\t${sedSe?.[i] ?? ''}\n`
          : `${d[i]}\t${a[i]}\t${mi[i]}\t${ma[i]}\n`;
      }
      rowCount = d.length;
    } else {
      notify('当前没有年代-深度数据可复制。', 'info');
      return;
    }

    try {
      if (navigator?.clipboard?.writeText) {
        await navigator.clipboard.writeText(tsv);
      } else {
        const ta = document.createElement('textarea');
        ta.value = tsv;
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
      }
      const statusEl = this.container.querySelector('#ad-table-sync-status');
      if (statusEl) {
        statusEl.textContent = `已复制 ${rowCount} 行数据到剪贴板（TSV 格式）。`;
        setTimeout(() => { if (statusEl) statusEl.textContent = ''; }, 3000);
      }
    } catch {
      notifyError('复制失败，请检查剪贴板权限。');
    }
  }

  public openPasteDataModal(): void {
    const pasteModal = this.container.querySelector('#ad-paste-data-modal') as HTMLElement | null;
    if (pasteModal) {
      pasteModal.style.display = 'flex';
      const ta = pasteModal.querySelector('#ad-paste-data-textarea') as HTMLTextAreaElement | null;
      if (ta) {
        ta.value = '';
        ta.focus();
      }
    }
  }

  public processPastedTsv(text: string, replace: boolean): void {
    const lines = text.trim().split(/\r?\n/);
    const newDepths: number[] = [];
    const newAges: number[] = [];
    const newMin: number[] = [];
    const newMax: number[] = [];

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      if (/^[a-zA-Z#_]/.test(line)) continue;

      const tokens = line.split(/[\t,; ]+/).map((t) => parseFloat(t)).filter((n) => Number.isFinite(n));
      if (tokens.length >= 2) {
        const d = tokens[0];
        const a = tokens[1];
        const mi = tokens.length >= 3 ? tokens[2] : a - 100;
        const ma = tokens.length >= 4 ? tokens[3] : a + 100;
        newDepths.push(d);
        newAges.push(a);
        newMin.push(mi);
        newMax.push(ma);
      }
    }

    if (newDepths.length < 2) {
      notifyError('未能解析出有效的年代-深度数据，请确认至少包含两列数值（深度与年代）且至少两行。');
      return;
    }

    if (!this.inspectionData || replace) {
      this.inspectionData = {
        depths: newDepths,
        ages: newAges,
        age_lower: newMin,
        age_upper: newMax,
        age_min: newMin,
        age_max: newMax,
        metadata: this.inspectionData?.metadata || {
          curve_type: 'median',
          envelope_type: '95_hpd',
          depth_unit: (this.container.querySelector('#ad-inp-depth-unit') as HTMLInputElement | null)?.value?.trim() || 'cm',
          age_unit: (this.container.querySelector('#ad-inp-age-unit') as HTMLInputElement | null)?.value?.trim() || 'cal yrBP',
          calibration_curve: 'IntCal20',
        },
      };
    } else {
      this.inspectionData.depths.push(...newDepths);
      this.inspectionData.ages.push(...newAges);
      if (!this.inspectionData.age_lower) this.inspectionData.age_lower = [...this.inspectionData.ages];
      if (!this.inspectionData.age_upper) this.inspectionData.age_upper = [...this.inspectionData.ages];
      if (!this.inspectionData.age_min) this.inspectionData.age_min = [...this.inspectionData.ages];
      if (!this.inspectionData.age_max) this.inspectionData.age_max = [...this.inspectionData.ages];
      this.inspectionData.age_lower.push(...newMin);
      this.inspectionData.age_upper.push(...newMax);
      this.inspectionData.age_min.push(...newMin);
      this.inspectionData.age_max.push(...newMax);
      // Appended rows have no fitted rate; drop the stale attached arrays wholesale
      // rather than rely on the renderer's length guard alone.
      this.invalidateWindowedRates();
    }

    // Sort pasted/merged inspectionData directly by depth (do NOT delegate to sortTableByDepth,
    // which early-returns in 'points' mode before updating inspectionData / controlPoints).
    const indices = this.inspectionData.depths.map((_, i) => i);
    indices.sort((a, b) => this.inspectionData!.depths[a] - this.inspectionData!.depths[b]);
    this.inspectionData.depths = indices.map((i) => this.inspectionData!.depths[i]);
    this.inspectionData.ages = indices.map((i) => this.inspectionData!.ages[i]);
    if (this.inspectionData.age_lower) {
      this.inspectionData.age_lower = indices.map((i) => this.inspectionData!.age_lower![i]);
    }
    if (this.inspectionData.age_upper) {
      this.inspectionData.age_upper = indices.map((i) => this.inspectionData!.age_upper![i]);
    }
    if (this.inspectionData.age_min) {
      this.inspectionData.age_min = indices.map((i) => this.inspectionData!.age_min![i]);
    }
    if (this.inspectionData.age_max) {
      this.inspectionData.age_max = indices.map((i) => this.inspectionData!.age_max![i]);
    }

    this.callbacks.onPastedCurveData?.(this.inspectionData);
    this.updateQualityAuditCard();
    this.renderFullDataTable();
    this.updateMappingTable();
    this.renderSedRateProfile();
  }

  // --- Controls & Event Binding ---

  private bindTableControls(): void {
    // 展开大表
    this.container.querySelector('#ad-btn-expand-full-table')?.addEventListener('click', () => {
      this.callbacks.onSwitchTab?.('table');
    });

    // 侧边栏表格切换：拐点表 vs 花粉层位
    this.container.querySelector('#ad-btn-toggle-side-table')?.addEventListener('click', () => {
      this.setTableMode(this.tableMode === 'points' ? 'samples' : 'points');
    });

    this.container.querySelector('#ad-tbl-view-points')?.addEventListener('click', () => {
      this.setTableMode('points');
    });

    this.container.querySelector('#ad-tbl-view-samples')?.addEventListener('click', () => {
      if (this.tableMode === 'samples') return;
      if (this.pointsDirtyForSamples && this.controlPoints.length >= 2) {
        this.pointsDirtyForSamples = false;
        this.tableMode = 'samples';
        this.updateTableModeUI();
        this.updateTableHeaders();
        this.callbacks.onRefreshSamples?.();
      } else {
        this.setTableMode('samples');
      }
    });

    // 事件委托：年代深度关系表输入框与删除按钮（避免每次渲染绑定数百个监听器导致切换卡顿）
    const fullTbody = this.container.querySelector('#ad-full-table-tbody');
    fullTbody?.addEventListener('keydown', (e) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (
        (e as KeyboardEvent).key === 'Enter' &&
        (target.classList.contains('ad-input-point-depth') || target.classList.contains('ad-input-point-age'))
      ) {
        target.blur();
      }
    });
    fullTbody?.addEventListener('change', (e) => {
      const target = e.target as HTMLInputElement | null;
      if (!target) return;
      if (!target.classList.contains('ad-input-point-depth') && !target.classList.contains('ad-input-point-age')) {
        return;
      }
      const tr = target.closest('tr');
      const realIdx = parseInt(target.getAttribute('data-real-idx') || '-1', 10);
      if (!tr || realIdx < 0 || !this.controlPoints[realIdx]) return;
      const depthInp = tr.querySelector('.ad-input-point-depth') as HTMLInputElement | null;
      const ageInp = tr.querySelector('.ad-input-point-age') as HTMLInputElement | null;
      const cp = this.controlPoints[realIdx];
      const ad = this.resolvePointAgeDepth(cp);
      const dVal = depthInp ? parseFloat(depthInp.value) : NaN;
      const aVal = ageInp ? parseFloat(ageInp.value) : NaN;
      const newD = Number.isFinite(dVal) ? dVal : (ad ? ad.depth : 0);
      const newA = Number.isFinite(aVal) ? aVal : (ad ? ad.age : 0);

      this.pointsHasPendingEdits = true;
      const pt = this.ageDepthToPx(newA, newD);
      const pxCell = tr.querySelector('.ad-point-px-cell');
      if (pxCell && pt) {
        pxCell.textContent = `(${Math.round(pt.x)}, ${Math.round(pt.y)})`;
      }
      this.setSyncStatus('已修改表格坐标（点击「✓ 应用表修改」同步到画布与模型）。', 0);
    });
    fullTbody?.addEventListener('click', (e) => {
      const btn = (e.target as HTMLElement | null)?.closest('.ad-btn-del-point-row') as HTMLElement | null;
      if (!btn) return;
      const realIdx = parseInt(btn.getAttribute('data-real-idx') || '-1', 10);
      if (realIdx >= 0) {
        this.callbacks.onControlPointDeleted?.(realIdx);
      }
    });

    this.container.querySelector('#ad-tbl-points-filter')?.addEventListener('change', (e) => {
      this.pointsFilter = ((e.target as HTMLSelectElement).value as any) || 'all';
      if (this.tableMode === 'points') {
        this.renderPointsTable();
      }
    });

    this.container.querySelector('#ad-tbl-btn-add-point')?.addEventListener('click', () => {
      let defaultAge = 1000;
      let defaultDepth = 10;
      if (this.controlPoints.length > 0) {
        const last = this.controlPoints[this.controlPoints.length - 1];
        const ad = this.resolvePointAgeDepth(last);
        if (ad) {
          defaultAge = Math.round(ad.age + 100);
          defaultDepth = Math.round((ad.depth + 5) * 10) / 10;
        }
      } else if (this.inspectionData?.ages?.length) {
        const midIdx = Math.floor(this.inspectionData.ages.length / 2);
        defaultAge = Math.round(this.inspectionData.ages[midIdx]);
        defaultDepth = Math.round(this.inspectionData.depths[midIdx] * 10) / 10;
      }
      const kind = this.pointsFilter === 'all' ? 'curve' : this.pointsFilter;
      this.callbacks.onControlPointAdded?.(defaultAge, defaultDepth, kind);
    });

    this.container.querySelector('#ad-tbl-btn-refresh-samples')?.addEventListener('click', () => {
      this.callbacks.onRefreshSamples?.();
    });
    this.container.querySelector('#ad-tbl-btn-sort')?.addEventListener('click', () => this.sortTableByDepth());
    this.container.querySelector('#ad-tbl-btn-copy')?.addEventListener('click', () => this.copyTableTsv());
    this.container.querySelector('#ad-tbl-btn-paste')?.addEventListener('click', () => this.openPasteDataModal());
    this.container.querySelector('#ad-tbl-btn-apply-points')?.addEventListener('click', () => {
      this.applyPointsTableEdits();
    });

    // 表头点击排序：these <th> live in the static template (only tbody is rebuilt by
    // renderFullDataTable), so binding once in the constructor is correct.
    this.container.querySelectorAll<HTMLElement>('.ad-th-sortable').forEach((th) => {
      th.addEventListener('click', () => {
        const key = th.getAttribute('data-sort') as 'depth' | 'age' | 'min' | 'max' | null;
        if (key) this.sortByColumn(key);
      });
    });

    // 格式：显示位数下拉。Display-only; the data and any sync keep the raw values.
    this.container.querySelector('#ad-tbl-fmt-digits')?.addEventListener('change', (e) => {
      this.applyDisplayPrecision((e.target as HTMLSelectElement).value);
    });

    // 沉积速率剖面 X 轴切换 (年代 vs 深度)
    this.container.querySelectorAll('.ad-btn-sedrate-axis').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.container.querySelectorAll('.ad-btn-sedrate-axis').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        const axis = (btn.getAttribute('data-axis') as 'age' | 'depth') || 'age';
        this.sedRateXAxis = axis;
        this.renderSedRateProfile();
      });
    });

    // 沉积速率剖面 变量选择 (纯沉积速率 vs 通量计算 Influx = acc * Concentration)
    const selVar = this.container.querySelector('#ad-sel-sedrate-var') as HTMLSelectElement | null;
    selVar?.addEventListener('change', () => {
      this.selectedVariableCol = selVar.value;
      if (this.selectedVariableCol) {
        this.callbacks.onSedRateVariableChanged?.(this.selectedVariableCol);
      }
      this.renderSedRateProfile();
    });

    // 粘贴导入弹窗控制
    const pasteModal = this.container.querySelector('#ad-paste-data-modal') as HTMLElement | null;
    const closePaste = () => { if (pasteModal) pasteModal.style.display = 'none'; };
    this.container.querySelector('#ad-paste-cancel-btn')?.addEventListener('click', closePaste);
    this.container.querySelector('#ad-paste-cancel-x')?.addEventListener('click', closePaste);
    this.container.querySelector('#ad-paste-confirm-btn')?.addEventListener('click', () => {
      const ta = this.container.querySelector('#ad-paste-data-textarea') as HTMLTextAreaElement | null;
      const replace = (this.container.querySelector('#ad-paste-replace-mode') as HTMLInputElement | null)?.checked ?? true;
      if (ta) {
        this.processPastedTsv(ta.value, replace);
        closePaste();
      }
    });

    // 地质事件勾选联动
    const chkHiatus = this.container.querySelector('#ad-chk-hiatus') as HTMLInputElement | null;
    const boxHiatus = this.container.querySelector('#ad-hiatus-box') as HTMLElement | null;
    chkHiatus?.addEventListener('change', () => {
      if (boxHiatus) boxHiatus.style.display = chkHiatus.checked ? 'block' : 'none';
    });

    const chkSlump = this.container.querySelector('#ad-chk-slump') as HTMLInputElement | null;
    const boxSlump = this.container.querySelector('#ad-slump-box') as HTMLElement | null;
    chkSlump?.addEventListener('change', () => {
      if (boxSlump) boxSlump.style.display = chkSlump.checked ? 'block' : 'none';
    });

    const chkDr = this.container.querySelector('#ad-chk-dr') as HTMLInputElement | null;
    const boxDr = this.container.querySelector('#ad-dr-box') as HTMLElement | null;
    chkDr?.addEventListener('change', () => {
      if (boxDr) boxDr.style.display = chkDr.checked ? 'block' : 'none';
    });

    // 分段厚度胶囊点击
    this.container.querySelectorAll('.ad-btn-thick').forEach((btn) => {
      btn.addEventListener('click', () => {
        this.container.querySelectorAll('.ad-btn-thick').forEach((b) => {
          b.classList.remove('active');
          (b as HTMLElement).style.borderColor = '';
        });
        btn.classList.add('active');
        (btn as HTMLElement).style.borderColor = 'var(--accent-blue)';
        const th = btn.getAttribute('data-thick') || '5';
        const valEl = this.container.querySelector('#ad-val-thick');
        if (valEl) valEl.textContent = `${th} cm`;
      });
    });

    // 测年表加行按钮
    this.container.querySelector('#btn-ad-add-date-row')?.addEventListener('click', () => {
      this.addDateRow();
    });

    // 从 Excel 粘贴测年序列按钮
    this.container.querySelector('#btn-ad-paste-dates')?.addEventListener('click', async () => {
      try {
        if (!navigator?.clipboard?.readText) {
          notifyError('请直接在网页上使用快捷键 Ctrl+V，或手动在测年数据表中填入数据。');
          return;
        }
        const text = await navigator.clipboard.readText();
        this.processPastedDates(text);
      } catch {
        notifyError('无法访问剪贴板，请检查权限。');
      }
    });
  }

  private processPastedDates(text: string): void {
    const lines = text.trim().split(/\r?\n/);
    const newDates: DatingPoint[] = [];
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].trim();
      if (!line || /^[a-zA-Z#_]/.test(line)) continue;
      const tokens = line.split(/[\t,; ]+/);
      if (tokens.length >= 3) {
        const d = parseFloat(tokens[0]);
        const a = parseFloat(tokens[1]);
        const err = parseFloat(tokens[2]);
        const thick = tokens.length >= 4 ? parseFloat(tokens[3]) : 1;
        const cc = tokens.length >= 5 ? parseInt(tokens[4], 10) : 1;
        if (Number.isFinite(d) && Number.isFinite(a)) {
          newDates.push({
            id: `14C_${this.datingPoints.length + newDates.length + 1}`,
            depth: d,
            age: a,
            error: Number.isFinite(err) ? err : 30,
            thickness: Number.isFinite(thick) ? thick : 1,
            cc: Number.isFinite(cc) ? cc : 1,
          });
        }
      }
    }
    if (newDates.length > 0) {
      this.datingPoints.push(...newDates);
      this.renderDatingTable();
      this.callbacks.onDatingPointsChanged?.(this.datingPoints);
    }
  }
}
