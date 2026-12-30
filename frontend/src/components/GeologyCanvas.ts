import {
  ControlPoint,
  Point2D,
  TaxaColumn,
  DiagramData,
  DataRoi,
  LineMaskStroke,
  ToolMode,
} from '../types/pollen';
import { Viewport, ImageDisplayMode } from '../core/Viewport';
import { SplineInterpolator } from '../core/SplineInterpolator';
import { HistoryManager } from '../core/HistoryManager';
import { ToolModeManager } from '../core/ToolModeManager';
import { CoordinateSystem } from '../core/CoordinateSystem';
import { controlPointsForWriteback, deduplicateControlPointsByRow } from '../core/controlPointWriteback';
import { AXIS_STROKE_MAX_PX, AXIS_STROKE_MIN_PX, resolveAxisStroke, roundPx } from '../core/axisStroke';
import { resolvePlotType } from '../core/plotType';
import { resolveColumnGroup } from '../core/columnGroup';
import { columnPick, setPickedColumnIds } from './steps/columnPick';
import {
  STAGE,
  canHitRoiHandle,
  showsCleanupOverlay,
  showsColumnBoundaries,
  showsDepthGrid,
  showsPollenCurves,
  showsRoiOverlay,
  showsYCalibMarks,
} from '../core/WorkflowStage';
import { tokens } from '../styles/tokens';
import { getAllOverlays } from './canvas/_registry';
import {
  createToolStrategies,
  ToolStrategy,
  ToolContext,
  YCalibToolStrategy,
  LineFixToolStrategy,
  DrawLineToolStrategy,
  ExclusionToolStrategy,
  MeasureToolStrategy,
  RoiToolStrategy,
  SelectToolStrategy,
  AddPointToolStrategy,
  RoiHandle,
} from '../core/tools';
import { t, onLocaleChange } from '../i18n';

// bandOf 随几何命中测试搬到 canvas/geometryHitTest.ts，画布类已不再直接用。
// （resolveAxisStroke 随 drawColumnBoundaries 搬到 canvas/columnBoundaries.ts）
import { ensureCanvasLegend } from './canvas/legend';
import { drawDepthGridOverlay } from './canvas/depthGrid';
// getColumnCalibX 随命中测试与列边界绘制一起搬到 canvas/ 下，画布类已不再直接用它。
import { drawColumnBoundariesOverlay } from './canvas/columnBoundaries';
import { drawAnchorsOverlay, drawPollenCurvesOverlay } from './canvas/pollenCurves';
import { zeroSpanOfColumn } from './canvas/groupBandRect';
import { resolveCanvasCursor } from './canvas/cursor';
import { assertNoDuplicateBindings, matchesKeyBinding, panDeltaFromArrowKey } from './canvas/keyBindings';
import type { KeyBinding } from './canvas/keyBindings';
import { findHitAnchorAt, findHitBoundaryAt, findHitRoiHandleAt } from './canvas/hitTest';
import { findHitGeometryAt } from './canvas/geometryHitTest';
import { probeHover } from './canvas/hoverProbe';
import type { GeometryCandidate, GeometryHit } from './canvas/geometryHitTest';
import { drawBackgroundDiagramOverlay } from './canvas/backgroundDiagram';
import { drawRoiOverlay as drawRoiOverlayIntoContext } from './canvas/roiRegion';
import type { AnchorHit, BoundaryHit, HitTestEnv } from './canvas/hitTest';
/**
 * 指针悬停态（每次 mousemove 重算一次）。
 *
 * 为什么收成一个对象：这五项以前是五个独立字段，各自在不同分支里置空——
 * 漏掉一个就会出现「光标变了但高亮还在」这类幽灵态。合并后一次性赋值，
 * 读的地方只有 this.pointer.xxx，谁改的、改哪一个一眼可见。
 */
interface PointerState {
  anchor: { taxaId: string; pointId: string } | null;
  boundary: { taxaId: string; type: 'start' | 'end'; x: number } | null;
  roiHandle: RoiHandle | null;
  depthHorizon: number | null;
  rulerBadge: boolean;
}
export interface CanvasEventCallbacks {
  onTaxaChange?: (taxaId: string) => void;
  onDataChange?: () => void;
  onUndo?: () => void;
  onRedo?: () => void;
  /** 列点编辑落库：拖动结束 / 删除锚点 / 微调去抖后，把整列锚点推给后端。 */
  onControlPointsCommit?: (
    colIndex: number,
    points: Array<{ row: number; x: number; manual?: boolean }>
  ) => void;
  onHoverInfo?: (info: { worldX: number; worldY: number; depth?: number; percent?: number; horizonDepth?: number | null } | null) => void;
  onFilterChange?: (mode: ImageDisplayMode, binaryOverlay: boolean) => void;
  onDropFile?: (file: File) => void;
  onStatusNotice?: (text: string) => void;
  onOpenCalibration?: () => void;
  onToolModeChange?: (mode: ToolMode) => void;
  onOpenFileDialog?: () => void;
  onToggleHelp?: () => void;
  /** ROI 拖拽结束：调用方负责把新范围推给后端（去线掩膜必须在 ROI 内计算）。 */
  onRoiCommitted?: (roi: DataRoi) => void;
  /** Y 轴两点标定选点完成（按像素 Y 升序），调用方负责弹窗收真实值。 */
  onYCalibPicked?: (marks: Point2D[]) => void;
  /** 步骤 6：点选 X 轴刻度齿的回调（世界坐标）。 */
  onTickPicked?: (pt: Point2D) => void;
  /**
   * 步骤 6：拖动绿线（0 点）改该列的轴线粗（`axis_stroke_px`，列级覆盖）。
   *
   * 绿线 = 列左缘 + 轴线粗。它**不是**列边界（红线）：红线调列宽、绿线调 0 点。
   * 三个参数都必要 —— `previousStroke` 用于后端拒绝时把画布回滚，避免"拖了但没生效"。
   */
  onAxisStrokeCommit?: (colIndex: number, strokePx: number, previousStroke: number) => void;
  onAddColumnCommit?: (newCol: TaxaColumn) => void;
  onColumnBoundsCommit?: (
    colIndex: number,
    prevBounds: { startX: number; endX: number },
    nextBounds: { startX: number; endX: number }
  ) => void;
  /** 步骤 7：画布上直接新增一条手工采样层位（#84）。 */
  onSampleAdd?: (rowPx: number) => void;
  /** 步骤 7：画布上 Alt+点击删除已有采样层位（#84）。 */
  onSampleDelete?: (index: number) => void;
  /** 线掩膜人工修正笔迹结束，调用方负责提交后端并回灌新叠加层。 */
  onLineFixStroke?: (stroke: LineMaskStroke) => void;
  /** Step 4：一条 geometry 被拖动/缩放/新建完成，调用方提交后端。 */
  onGeometryCommit?: (
    id: string | null,
    axis: 'h' | 'v',
    rect: { x0: number; y0: number; x1: number; y1: number }
  ) => void | Promise<void>;
  /** Step 4：geometry 选中态变化（面板同步高亮）。 */
  onGeometrySelected?: (id: string | null) => void;
  /** Step 4：删除一条 geometry。 */
  onGeometryDelete?: (id: string) => void;
  /** Step 5：拖拽框选排除区结束，调用方提交后端。 */
  onExclusionRectCommit?: (rect: { x0: number; y0: number; x1: number; y1: number }) => void | Promise<void>;
  /** 叠加层渲染失败：必须上报，禁止静默吞掉（否则表现为"什么都没画"）。 */
  onOverlayError?: (overlayId: string, error: unknown) => void;
  /**
   * 底图加载完成。
   *
   * `loadImage` 会重置后端下发的线掩膜叠加层（它随旧底图失效），而
   * `loadNewDiagram` 有十几处调用点。集中在这里通知一次，调用方重新向后端
   * 取一次清理叠加层，避免"刷新一次几何就看不见了"。
   */
  onDiagramReloaded?: () => void;
}

export class GeologyCanvas {
  public canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private container: HTMLElement;
  private dropOverlay: HTMLElement | null = null;
  private emptyStateOverlay: HTMLElement | null = null;
  private floatingToolbar: HTMLElement | null = null;
  private canvasLegend: HTMLElement | null = null;

  public viewport: Viewport;
  public history: HistoryManager;
  public data: DiagramData;
  public toolModeManager: ToolModeManager;
  private callbacks: CanvasEventCallbacks;

  // 图像缓存与后端下发的去线 QC 叠加层
  private diagramImage: HTMLImageElement | null = null;
  private isImageLoaded: boolean = false;
  /** 后端 algorithm.degrid 返回的 RGBA 掩膜：白=保留墨迹，红=实际剔除的线像素。 */
  private lineOverlayImage: HTMLImageElement | null = null;
  private lineOverlayUrl: string | null = null;

  // 交互状态追踪
  private isSpaceDown: boolean = false;
  private isMouseDown: boolean = false;
  private isPanning: boolean = false;
  private panningPointerId: number | null = null;
  private hasPannedDuringMouseDown: boolean = false;
  private lastMouseScreen: Point2D = { x: 0, y: 0 };

  // 策略化工具注册表
  private toolStrategies: Map<ToolMode, ToolStrategy>;

  // 悬停状态
/** 鼠标悬停态。五项一起更新：命中的边界 / 锚点 / ROI 手柄 / 深度层位 / 标尺徽标。 */
  /** 步骤 6：正在拖动的 0 点（绿线）。null = 没在拖。 */
  private zeroDrag: {
    colId: string;
    colIndex: number;
    leftEdgeX: number;
    stroke: number;
    previousStroke: number;
  } | null = null;

private pointer: PointerState = {
  anchor: null,
  boundary: null,
  roiHandle: null,
  depthHorizon: null,
  rulerBadge: false,
};

  // Y 轴两点标定：用户在图上点选的参考点（最多两个）
  private yCalibMarks: Point2D[] = [];
  private hoverWorldPt: Point2D | null = null;
  private sampleIdOcrPickCb: ((bbox: [number, number, number, number]) => void) | null = null;
  private sampleIdOcrDrag: { startWorld: Point2D; endWorld: Point2D } | null = null;
  // 线掩膜人工修正：当前笔刷模式
  public lineFixMode: 'erase' | 'restore' = 'erase';

  // Step 4 geometry 编辑：选中项
  private selectedGeometryId: string | null = null;

  private renderPending: boolean = false;
  /** 上一次 `handleResize` 见到的容器尺寸（CSS 像素），用于判定"尺寸真的变了"。 */
  private lastContainerW: number = 0;
  private lastContainerH: number = 0;
  /** 观察容器尺寸：窗口 resize 事件抓不到抽屉折叠 / 面板换内容引起的尺寸变化。 */
  private resizeObserver: ResizeObserver | null = null;
  private lastRenderedLayers: Set<string> = new Set();
  /** 上一次渲染中失败的叠加层：暴露出来供验收句柄与状态栏读取。 */
  private overlayErrors: Map<string, unknown> = new Map();

  // 屏幕恒定像素常量
  private readonly ANCHOR_HIT_RADIUS_SCREEN = 8.0;
  private readonly BOUNDARY_HIT_WIDTH_SCREEN = 6.0;
  private readonly ROI_HANDLE_SIZE_SCREEN = 8.0;
  /** geometry 命中带最小半宽（屏幕像素），保证 2px 的线也点得中。 */
  private readonly GEOMETRY_HIT_PAD_SCREEN = 6.0;
  private readonly GEOMETRY_HANDLE_SIZE_SCREEN = 9.0;

  // 显式 4 步推进工作流状态 (1: ROI界定, 2: 列切分与形态, 3: 数字化与微调, 4: 导出)
  public workflowStage: number = 3;

  constructor(
    container: HTMLElement,
    initialData: DiagramData,
    history: HistoryManager,
    callbacks: CanvasEventCallbacks = {}
  ) {
    this.container = container;
    this.data = initialData;
    this.history = history;
    this.callbacks = callbacks;
    this.toolModeManager = new ToolModeManager('select');
    this.toolStrategies = createToolStrategies();
    // 键位表查重：重复绑定会让「后加的功能静默失效」，必须加载期就炸出来。
    assertNoDuplicateBindings(this.keyBindings);
    // 步骤 6「在图上选列」需要画布重画高亮：把重绘钩子交给共享状态，
    // 面板改选中集时直接调它，不必再穿一层 callback。
    columnPick.requestRedraw = () => this.requestRender();
    // 步骤 6 的刻度齿位置来自面板的异步实测（`canvas/tickGeometry.ts`）：测完要让画布重画，
    // 否则「面板说刻距 124.5px、图上一条齿都没有」。

    this.canvas = document.createElement('canvas');
    this.canvas.id = 'geology-canvas';
    this.canvas.className = 'geology-main-canvas';
    this.container.appendChild(this.canvas);

    this.createDropOverlay();
    this.initEmptyState();
    this.createFloatingToolbar();

    const context = this.canvas.getContext('2d');
    if (!context) throw new Error('Cannot get 2D context from canvas');
    this.ctx = context;

    this.viewport = new Viewport();

    this.initEventListeners();
    this.handleResize();
    this.loadImage(this.data.imageSrc);

    // 历史记录回调联动
    this.history.onChange = () => {
      this.requestRender();
      if (this.callbacks.onDataChange) {
        this.callbacks.onDataChange();
      }
    };

    onLocaleChange(() => {
      this.createFloatingToolbar();
    });
  }

  public getToolMode(): ToolMode {
    return this.toolModeManager.getMode();
  }

  public setToolMode(mode: ToolMode): void {
    const prevMode = this.toolModeManager.getMode();
    if (prevMode !== mode) {
      this.toolStrategies.get(prevMode)?.onDeactivate?.(this.getToolContext());
    }
    this.toolModeManager.setMode(mode);
    this.syncToolModeUi(mode);
    this.toolStrategies.get(mode)?.onActivate?.(this.getToolContext());
  }

  /**
   * 把工具模式同步到界面（浮动条高亮 + 页脚「模式:」）。幂等，可重复调用。
   *
   * 与 `setToolMode` 拆开，是因为「当前用哪个工具」和「界面有没有如实显示它」
   * 是两件事：浮动条的初始 HTML 把 `active-mode` 写死在 select 上、页脚把
   * 「选择 (V)」写死在初始 HTML 里，而各步的真实默认工具未必是 select。只切
   * 模式而不强制刷展示时，初始状态恰好已等于默认工具的场景就会两者同时说谎。
   */
  private syncToolModeUi(mode: ToolMode): void {
    this.updateCursor();
    if (this.floatingToolbar) {
      this.floatingToolbar.querySelectorAll('[data-fmode]').forEach((el) => {
        if (el.getAttribute('data-fmode') === mode) {
          el.classList.add('active-mode');
        } else {
          el.classList.remove('active-mode');
        }
      });
    }
    if (this.callbacks.onToolModeChange) {
      this.callbacks.onToolModeChange(mode);
    }
  }

  private createFloatingToolbar(): void {
    if (this.floatingToolbar) {
      this.floatingToolbar.remove();
      this.floatingToolbar = null;
    }
    const palette = document.createElement('div');
    palette.className = 'floating-tool-palette';
    palette.innerHTML = `
      <button class="floating-tool-btn help-btn-item" id="btn-palette-help" title="${t('tool.helpTitle')}">
        <span style="font-size: 14px; font-weight: 700; line-height: 1;">?</span>
        <span>${t('tool.help')}</span>
      </button>
      <div class="palette-divider" style="width: 1px; height: 24px; background: var(--border-color); opacity: 0.7; margin: 0 1px;"></div>
      <button class="floating-tool-btn active-mode" data-fmode="select" title="${t('tool.selectHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <path d="m3 3 7.07 16.97 2.51-7.39 7.39-2.51L3 3z"/>
        </svg>
        <span>${t('tool.select')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="addPoint" title="${t('tool.addPointHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="12" cy="12" r="4" fill="currentColor"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/>
        </svg>
        <span>${t('tool.addPoint')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="eraser" title="${t('tool.eraserHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <path d="m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21"/><path d="M22 21H7"/><path d="m5 11 9 9"/>
        </svg>
        <span>${t('tool.eraser')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="addCol" title="${t('tool.addColHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <line x1="12" y1="2" x2="12" y2="22" stroke-dasharray="3 3"/><line x1="5" y1="12" x2="19" y2="12"/>
        </svg>
        <span>${t('tool.addCol')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="pan" title="${t('tool.panHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M18 11V6a2 2 0 0 0-2-2v0a2 2 0 0 0-2 2v0M14 10V4a2 2 0 0 0-2-2v0a2 2 0 0 0-2 2v2M10 10.5V6a2 2 0 0 0-2-2v0a2 2 0 0 0-2 2v8M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>
        </svg>
        <span>${t('tool.pan')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="measure" title="${t('tool.measureHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M3 17 17 3l4 4L7 21z"/><path d="m8 12 2 2M11 9l2 2M14 6l2 2"/>
        </svg>
        <span>${t('tool.measure')}</span>
      </button>
      <button class="floating-tool-btn" data-fmode="linefix" title="${t('tool.linefixHint')}">
        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2">
          <path d="m14 4 6 6-9.5 9.5a2 2 0 0 1-2.83 0L4 15.83a2 2 0 0 1 0-2.83L14 4z"/><line x1="12" y1="6" x2="18" y2="12"/>
        </svg>
        <span>${t('tool.linefix')}</span>
      </button>
    `;
    this.container.appendChild(palette);
    this.floatingToolbar = palette;

    // 画布图例：说明列上那几条线的**实际**含义（与 ARCHITECTURE §6.4 的四条线一一对应）。
    //
    // 文案曾长期停留在旧的三条（「基线（0点）/ 端点 2 刻度齿 / 底图原有线」），而画法
    // 是「红=列切分线、绿=0 点、蓝=单位刻度」——图例与实际对不上比没有图例更坏：
    // 用户会按错的颜色理解图。样式类名见 style.css 的 .legend-sw-*，
    // 两边必须同名，否则色块退化成 currentColor（灰）。
    // 用 DOM 元素而不是 canvas 绘制：不改变任何像素，不影响 e2e 的墨迹差值断言。
    this.canvasLegend = ensureCanvasLegend(this.container);
    this.updateFloatingToolbarForStage(this.workflowStage);

    palette.querySelector('#btn-palette-help')?.addEventListener('click', () => {
      this.callbacks.onToggleHelp?.();
    });

    palette.querySelectorAll('[data-fmode]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.getAttribute('data-fmode') as ToolMode;
        if (mode) {
          this.setToolMode(mode);
        }
      });
    });
  }

  private createDropOverlay(): void {
    const overlay = document.createElement('div');
    overlay.className = 'canvas-drop-overlay';
    overlay.innerHTML = `
      <div class="drop-modal-box">
        <svg viewBox="0 0 24 24" width="48" height="48" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M4 14.899A7 7 0 1 1 15.71 8h1.79a4.5 4.5 0 0 1 2.5 8.242"/>
          <path d="M12 12v9"/>
          <path d="m8 16 4-4 4 4"/>
        </svg>
        <h3>松开鼠标以载入图谱</h3>
        <p>支持 PNG / JPG / WebP / SVG 地学花粉与沉积剖面图像</p>
      </div>
    `;
    this.container.appendChild(overlay);
    this.dropOverlay = overlay;
  }

  private initEmptyState(): void {
    const emptyBox = document.createElement('div');
    emptyBox.className = 'empty-canvas-container';
    emptyBox.innerHTML = `
      <div class="empty-state-card">
        <div class="empty-icon-wrap">
          <svg viewBox="0 0 24 24" width="48" height="48" fill="none" stroke="currentColor" stroke-width="1.8">
            <path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/>
          </svg>
        </div>
        <button id="btn-empty-load-img" class="ui-btn ui-btn--primary" style="padding: 8px 24px; font-size: 13px; font-weight: 600; margin-bottom: 8px; cursor: pointer;">
          加载图片
        </button>
        <p style="font-size: 12px; color: var(--text-secondary); margin: 0 0 16px 0;">或将图片拖拽到此处</p>
        <div class="empty-specs-badge">
          <span>支持格式：PNG / JPG / TIFF / WebP</span>
          <span>建议尺寸：A4 600 DPI 以内</span>
          <span>最大支持：8000×12000 px</span>
        </div>
      </div>
    `;
    this.container.appendChild(emptyBox);
    this.emptyStateOverlay = emptyBox;

    emptyBox.querySelector('#btn-empty-load-img')?.addEventListener('click', () => {
      this.callbacks.onOpenFileDialog?.();
    });

    this.updateEmptyStateVisibility();
  }

  public updateEmptyStateVisibility(): void {
    if (!this.emptyStateOverlay) return;
    const isEmpty = !this.data.imageSrc || this.workflowStage === STAGE.EMPTY;
    this.emptyStateOverlay.style.display = isEmpty ? 'flex' : 'none';
  }

  public loadNewDiagram(newData: DiagramData): void {
    // 方向键微调是「本地即时改 + 500ms 防抖提交」。数据刷新会整块替换 this.data，
    // 所以必须**先**把待提交的改动落库，否则防抖窗口内的最后一次微调会被这次刷新
    // 无声吃掉（本地改动被覆盖、闭包又还没发出去）。
    void this.flushPendingGeometryEdits();
    const isSameImage = Boolean(
      this.isImageLoaded &&
      this.diagramImage &&
      this.data?.imageSrc &&
      this.data.imageSrc === newData.imageSrc
    );
    this.data = newData;
    // 选中态是画布 UI 状态：数据刷新后若该 geometry 已不存在就必须清掉，
    // 否则 CleanupOverlay 会为一个悬空 id 画手柄。
    if (
      this.selectedGeometryId &&
      !(newData.line_candidates || []).some((c) => c.id === this.selectedGeometryId)
    ) {
      this.selectedGeometryId = null;
    }
    this.data.cleanup_selected_id = this.selectedGeometryId;
    if (!isSameImage) {
      this.loadImage(newData.imageSrc);
    } else {
      this.requestRender();
    }
    if (this.callbacks.onDataChange) {
      this.callbacks.onDataChange();
    }
    if (this.callbacks.onTaxaChange) {
      this.callbacks.onTaxaChange(newData.activeTaxaId);
    }
  }

  public loadImage(src: string): void {
    if (!src) {
      this.isImageLoaded = false;
      this.diagramImage = null;
      this.setLineOverlay(null);
      this.updateEmptyStateVisibility();
      this.requestRender();
      return;
    }

    this.isImageLoaded = false;
    this.diagramImage = new Image();
    this.diagramImage.crossOrigin = 'anonymous';
    this.diagramImage.src = src;

    this.diagramImage.onload = () => {
      this.isImageLoaded = true;
      if (this.diagramImage) {
        this.data.imageWidth = this.diagramImage.naturalWidth;
        this.data.imageHeight = this.diagramImage.naturalHeight;
      }

      // 后端下发的去线掩膜随底图一起失效：新图尚未在 S2 重新检测
      this.setLineOverlay(null);
      this.updateEmptyStateVisibility();
      this.fitToScreen();
      this.requestRender();
      // 通知调用方重新向后端取一次清理叠加层（几何/排除区仍存在于 data 中）。
      this.callbacks.onDiagramReloaded?.();
    };

    this.diagramImage.onerror = () => {
      // 图片没加载成功就不能算"已加载"：置 true 会让下面的 drawBackgroundDiagram
      // 对处于 broken 状态的元素调用 drawImage，抛 InvalidStateError 并把整条
      // render() 管线中断掉——ROI 矩形、深度网格、分列标线全都不会被画出来。
      // （原注释声称会 "using procedural canvas"，但那个兜底并不存在。）
      console.warn('Failed to load image from', src, '- background will be skipped');
      this.isImageLoaded = false;
      this.updateEmptyStateVisibility();
      this.requestRender();
    };
  }

  /**
   * 装载后端下发的去线 QC 叠加层（白=保留墨迹，红=实际剔除的线像素）。
   *
   * 前端不再自行实现一套"看起来像去线"的显示逻辑：历史实现是每行连续墨迹
   * run 超阈值就整段标红，实测在 Hoya 图上把 Pinus 列 99% 的实心轮廓抹掉，
   * 而那张图 ROI 内根本没有横向网格线。现在所见即后端数字化实际所用。
   */
  public setLineOverlay(dataUrl: string | null): void {
    this.lineOverlayUrl = dataUrl;
    if (!dataUrl) {
      this.lineOverlayImage = null;
      this.requestRender();
      return;
    }
    const img = new Image();
    img.onload = () => {
      this.lineOverlayImage = img;
      this.requestRender();
    };
    img.onerror = () => {
      // 叠加层载入失败只影响透视，不影响提取；如实记录而不是静默假装成功。
      console.warn('[canvas] 去线叠加层解码失败，B 键透视本次不可用');
      this.lineOverlayImage = null;
    };
    img.src = dataUrl;
  }

  public getLineOverlayUrl(): string | null {
    return this.lineOverlayUrl;
  }

  private pendingColorPick: ((hex: string) => void) | null = null;

  public startColorPick(onPicked: (hex: string) => void): void {
    this.pendingColorPick = onPicked;
    this.canvas.style.cursor = 'crosshair';
  }

  public cancelColorPick(): void {
    if (!this.pendingColorPick) return;
    this.pendingColorPick = null;
    this.updateCursor();
  }

  private sampleDiagramPixelHex(worldPt: Point2D): string | null {
    if (!this.diagramImage || !this.isImageLoaded) return null;
    const px = Math.floor(worldPt.x);
    const py = Math.floor(worldPt.y);
    if (px < 0 || py < 0 || px >= this.diagramImage.naturalWidth || py >= this.diagramImage.naturalHeight) {
      return null;
    }
    const offscreen = document.createElement('canvas');
    offscreen.width = 1;
    offscreen.height = 1;
    const ctx = offscreen.getContext('2d');
    if (!ctx) return null;
    ctx.drawImage(this.diagramImage, px, py, 1, 1, 0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    const hex = [r, g, b].map((c) => c.toString(16).padStart(2, '0').toUpperCase()).join('');
    return `#${hex}`;
  }

  public fitToScreen(): void {
    const rect = this.container.getBoundingClientRect();
    const w = this.data.imageWidth || 1600;
    const h = this.data.imageHeight || 1000;
    this.viewport.fitToScreen(rect.width, rect.height, w, h, 60);
    this.requestRender();
  }

  public resetZoom100(): void {
    const rect = this.container.getBoundingClientRect();
    const w = this.data.imageWidth || 1600;
    const h = this.data.imageHeight || 1000;
    this.viewport.reset100(rect.width, rect.height, w, h);
    this.requestRender();
  }

  public focusWorldPoint(worldPt: Point2D, targetScale: number = 2.0): void {
    const rect = this.container.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    this.viewport.focusWorldPoint(worldPt, rect.width, rect.height, targetScale);
    this.requestRender();
  }

  /**
   * 同步画布后备缓冲尺寸到当前容器，并在「视口仍是适应屏幕取景」时重新适配。
   *
   * ## 为什么必须在这里重新适配（Issue #8）
   *
   * `fitToScreen` 只在三处被主动调用：底图 onload、F 键/双击/【适应屏幕】按钮、
   * 重置全部。容器的宽度由左右抽屉决定、高度由 `100vh` 决定，抽屉折叠、窗口缩放
   * 都会让它变——而尺寸一变，旧 `scale`/`panX` 就不再让图居中：实测 860×793 时
   * 适配得到 scale=0.3164、panX=60，把容器长回 1140×943 后仍停在 0.3164，
   * 图宽只剩 739px，居中应有的 panX 是 200px，于是整幅图偏左 140px。
   * 所以尺寸变化必须重算，否则"图不再居中"是必然结果而不是偶发。
   *
   * ## 为什么不能无条件重算（会冲掉用户手动缩放的成果）
   *
   * 用户滚到 300% 精修某个控制点时，折叠一次抽屉（容器变宽）就把他打回 fit 比例，
   * 等于在干活中途抢走视口。因此自动重算的条件是**两条同时成立**：
   * ① 容器尺寸确实变了（`sizeChanged`，不是每次 resize 事件都重算，避免抖动）；
   * ② 视口仍停在适应屏幕的取景上（`viewport.fittedToScreen`，任何手动缩放/平移
   *    都会把它置 false）。用户一旦动过手，就由他自己按 F 决定何时回到适配。
   *
   * 这两条也覆盖了「步骤切换导致容器尺寸变化」：步骤面板换内容可能改变容器尺寸，
   * `ResizeObserver` 只看尺寸、不看谁引起的，因而一视同仁。
   */
  public handleResize(): void {
    const rect = this.container.getBoundingClientRect();
    const sizeChanged =
      Math.abs(rect.width - this.lastContainerW) > 0.5 ||
      Math.abs(rect.height - this.lastContainerH) > 0.5;
    this.lastContainerW = rect.width;
    this.lastContainerH = rect.height;

    this.viewport.updateDpr();
    const dpr = this.viewport.dpr;

    this.canvas.width = Math.round(rect.width * dpr);
    this.canvas.height = Math.round(rect.height * dpr);
    this.canvas.style.width = `${rect.width}px`;
    this.canvas.style.height = `${rect.height}px`;

    if (sizeChanged && this.viewport.fittedToScreen) {
      // 只改 viewport 的 scale/pan 与画布尺寸，不触发第二条 resize 路径。
      const w = this.data.imageWidth || 1600;
      const h = this.data.imageHeight || 1000;
      this.viewport.fitToScreen(rect.width, rect.height, w, h, 60);
    }

    this.requestRender();
  }

  /** 释放本组件持有的全局资源。SPA 里画布随会话存活，目前仅在切换工程时可调用。 */
  public dispose(): void {
    this.resizeObserver?.disconnect();
    this.resizeObserver = null;
  }

  public requestRender(): void {
    if (!this.renderPending) {
      this.renderPending = true;
      requestAnimationFrame(() => {
        this.renderPending = false;
        this.render();
      });
    }
  }

  public setActiveTaxa(taxaId: string): void {
    this.data.activeTaxaId = taxaId;
    this.requestRender();
    if (this.callbacks.onTaxaChange) {
      this.callbacks.onTaxaChange(taxaId);
    }
  }

  /**
   * 平移视口使指定列在画布中水平居中，必要时将对应 ROI 纵向拉回视野。
   */
  public scrollToColumn(taxaId: string): void {
    const col = this.data.columns.find((c) => c.id === taxaId);
    if (!col) return;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    // 列中心水平世界坐标
    const colCenterX = (col.startX + col.endX) / 2;
    // 保持当前用户设置的缩放 scale，将列水平居中
    this.viewport.panX = rect.width / 2 - colCenterX * this.viewport.scale;

    // 检查纵向 (Y) 视口是否已经包含该列所属的 ROI
    const roi = this.data.rois?.find((r) => r.id === col.roi_id) || this.data.roi;
    if (roi) {
      const y0 = roi.ylim ? roi.ylim[0] : roi.yMin;
      const y1 = roi.ylim ? roi.ylim[1] : (roi.yMax ?? (this.data.imageHeight || 1000));
      const viewYTop = -this.viewport.panY / this.viewport.scale;
      const viewYBottom = (rect.height - this.viewport.panY) / this.viewport.scale;
      const overlaps = viewYBottom >= y0 && viewYTop <= y1;
      if (!overlaps && Number.isFinite(y0) && Number.isFinite(y1)) {
        const roiCenterY = (y0 + y1) / 2;
        this.viewport.panY = rect.height / 2 - roiCenterY * this.viewport.scale;
      }
    }

    this.viewport.fittedToScreen = false;
    this.requestRender();
  }

  /**
   * 平移视口使指定候选干扰线在画布中居中，并适当缩放以便看清局部干扰线。
   */
  public scrollToCandidate(candidateId: string): void {
    const cand = this.data.line_candidates?.find((c) => c.id === candidateId);
    if (!cand) return;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const g = cand.geometry;
    const centerX = (g.x0 + g.x1) / 2;
    const centerY = (g.y0 + g.y1) / 2;

    // 缩放到舒适的局部观察比例（至少 0.9，若当前已更大则维持当前缩放）
    const targetScale = Math.max(this.viewport.scale, 0.9);
    this.viewport.scale = targetScale;
    this.viewport.panX = rect.width / 2 - centerX * targetScale;
    this.viewport.panY = rect.height / 2 - centerY * targetScale;

    this.viewport.fittedToScreen = false;
    this.requestRender();
  }

  /**
   * 选中并高亮指定采样层位线（鲜红实线），并将视口垂直居中到该行。
   */
  public scrollToSampleRow(rowPx: number): void {
    if (!Number.isFinite(rowPx)) return;
    this.data.selectedSampleRowPx = rowPx;
    const rect = this.canvas.getBoundingClientRect();
    if (rect.height > 0) {
      this.viewport.panY = rect.height / 2 - rowPx * this.viewport.scale;
      this.viewport.fittedToScreen = false;
    }
    this.requestRender();
  }

  public getActiveColumn(): TaxaColumn | undefined {
    return this.data.columns.find((c) => c.id === this.data.activeTaxaId);
  }

  // ===================== 事件监听与交互 =====================

  private initEventListeners(): void {
    window.addEventListener('resize', () => this.handleResize());

    // 容器尺寸变化的**权威来源**：窗口 resize 事件只在窗口尺寸变化时触发，
    // 而左右抽屉折叠、步骤面板换内容都会改容器大小却不触发它（实测：折叠左栏后
    // 容器从 1140 变到 1330，视口仍停在旧 fit 值）。ResizeObserver 观察的是容器
    // 本身的盒尺寸，与谁引起的无关，因而两种情形一并覆盖。
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.handleResize());
      this.resizeObserver.observe(this.container);
    }

    // 全局键盘监听采用捕获阶段（capture: true）：
    // 1. 彻底切断任何残留在按钮上的焦点因按「空格键（临时平移）」被浏览器当作原生 click 误触发（如误跳步骤 5 等恶性缺陷）；
    // 2. 文本输入框通过 isInput 守卫放行，非文本输入的全局快捷键（S/A/D/Alt+方向键等）一律优先由画布接管。
    window.addEventListener('keydown', (e) => this.onKeyDown(e), { capture: true });
    window.addEventListener('keyup', (e) => this.onKeyUp(e), { capture: true });

    this.canvas.addEventListener('wheel', (e) => this.onWheel(e), { passive: false });
    this.canvas.addEventListener('pointerdown', (e) => this.onPointerDown(e));
    this.canvas.addEventListener('pointerup', (e) => this.onPointerUp(e));
    this.canvas.addEventListener('pointercancel', (e) => this.onPointerUp(e));
    this.canvas.addEventListener('mousedown', (e) => this.onMouseDown(e));
    this.canvas.addEventListener('dblclick', (e) => this.onDoubleClick(e));
    this.canvas.addEventListener('mouseleave', (e) => this.onMouseLeave(e));
    window.addEventListener('mousemove', (e) => this.onMouseMove(e));
    window.addEventListener('mouseup', (e) => this.onMouseUp(e));
    this.canvas.addEventListener('contextmenu', (e) => this.onContextMenu(e));

    // 拖拽文件到画布直接打开
    this.initDragDrop();

    // 监听剪贴板粘贴直接打开图片
    this.initClipboardPaste();
  }

  private initDragDrop(): void {
    const wrapper = this.container;

    wrapper.addEventListener('dragenter', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (this.dropOverlay) {
        this.dropOverlay.classList.add('visible');
      }
    });

    wrapper.addEventListener('dragover', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (this.dropOverlay) {
        this.dropOverlay.classList.add('visible');
      }
    });

    wrapper.addEventListener('dragleave', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.target === this.dropOverlay && this.dropOverlay) {
        this.dropOverlay.classList.remove('visible');
      }
    });

    wrapper.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (this.dropOverlay) {
        this.dropOverlay.classList.remove('visible');
      }

      const files = e.dataTransfer?.files;
      if (files && files.length > 0) {
        const file = files[0];
        if (file.type.startsWith('image/')) {
          this.callbacks.onDropFile?.(file);
        } else {
          this.notifyNotice('请拖入有效的地学图谱图片文件 (PNG/JPG/WebP)');
        }
      }
    });
  }

  private initClipboardPaste(): void {
    window.addEventListener('paste', (e: ClipboardEvent) => {
      // 避免在输入框输入时误拦截
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;

      const items = e.clipboardData?.items;
      if (!items) return;

      for (let i = 0; i < items.length; i++) {
        if (items[i].type.startsWith('image/')) {
          const file = items[i].getAsFile();
          if (file) {
            this.callbacks.onDropFile?.(file);
            this.notifyNotice('已从剪贴板粘贴载入图谱图片');
            break;
          }
        }
      }
    });
  }

  private notifyNotice(text: string): void {
    if (this.callbacks.onStatusNotice) {
      this.callbacks.onStatusNotice(text);
    }
  }

  private getCanvasPoint(e: MouseEvent): Point2D {
    const rect = this.canvas.getBoundingClientRect();
    return {
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
    };
  }

  /**
   * 键盘绑定表。**顺序即优先级**，第一命中即执行并终止。
   *
   * 为什么用表而不是顺序 if 链：KeyC 曾同时绑「添加属种列」与「高对比度」，
   * 前者先 return，后者从加进去那天起就不可达——顺序链没有任何机制能暴露重复。
   * 现在表在初始化时查重（assertNoDuplicateBindings），重复直接抛错。
   *
   * 修饰键语义：plain = 无 Ctrl/Meta/Alt；ctrl = 有 Ctrl 或 Meta；都不设 = 不限。
   */
  private readonly keyBindings: KeyBinding[] = [
    // 1. 方向键微调（无选中目标时不拦截，交给浏览器）
    //
    // `plain` = 不接受 Ctrl / Meta / Alt（Shift 仍可用于 10px 步）。加上它不是收紧
    // 体验，而是把 `Alt+方向键`（下面的视口平移）从这条规则里**结构性地**摘出去：
    // 旧写法没声明修饰键，Alt+方向键也会命中微调，于是"平移"会静默改动几何。
    {
      codes: ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'],
      plain: true,
      when: () =>
        Boolean(this.data.selectedEntity) ||
        (this.workflowStage === STAGE.CLEANUP && Boolean(this.selectedGeometryId)),
      run: (e) => {
        const isPointNudge =
          !this.selectedGeometryId && this.data.selectedEntity?.type === 'point';
        const zoomScale = Math.max(this.viewport.scale || 1, 1e-6);
        // 仿 WebPlotDigitizer：按 1 屏幕像素（1 / zoom）自适应微调；Shift 为加速粗调
        const screenAdaptive = 1 / zoomScale;
        const fineX = isPointNudge
          ? Math.min(0.25, Math.max(0.02, screenAdaptive))
          : Math.min(0.5, Math.max(0.05, screenAdaptive));
        const fineY = fineX;
        const coarseStep = Math.min(5, Math.max(1, 10 / zoomScale));
        const xStep = e.shiftKey ? coarseStep : fineX;
        const yStep = e.shiftKey ? coarseStep : fineY;
        let dx = 0;
        let dy = 0;
        if (e.code === 'ArrowLeft') dx = -xStep;
        if (e.code === 'ArrowRight') dx = xStep;
        if (e.code === 'ArrowUp') dy = -yStep;
        if (e.code === 'ArrowDown') dy = yStep;
        // 控制点垂直保持整行（后端 point_add/set_control_points 会 round(y)），水平按屏幕缩放亚像素精调。
        if (this.selectedGeometryId && !this.data.selectedEntity) {
          this.nudgeSelectedGeometry(dx, dy);
        } else {
          this.nudgeSelectedEntity(dx, dy);
        }
      },
      label: '方向键微调',
    },
    // 1b. Alt+方向键：平移视口（issue #106）。
    //
    // 与上一条互斥：微调要求 `plain`（无 Alt），平移要求 Alt。所以两者在任何选中态下
    // 都不会同时命中——有选中时按 Alt+方向键只平移，不会改到几何。
    // 步长是**屏幕像素**（`PAN_KEY_STEP_PX` = 40），与缩放无关；更新入口与拖拽平移
    // 完全相同：`viewport.panBy()` + 重绘。方向约定见 `panDeltaFromArrowKey`。
    {
      codes: ['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'],
      keys: ['arrowup', 'arrowdown', 'arrowleft', 'arrowright'],
      when: (e) => e.altKey && !e.ctrlKey && !e.metaKey,
      run: (e) => {
        const delta = panDeltaFromArrowKey(e);
        if (!delta) return;
        this.viewport.panBy(delta.dx, delta.dy);
        this.requestRender();
      },
      label: 'Alt+方向键平移',
    },
    // 2. 删除：几何优先（步骤 4 无「删点」工具，不该被 eraser 门禁吞掉）
    {
      codes: ['Delete'],
      when: () => Boolean(this.selectedGeometryId) || Boolean(this.data.selectedEntity),
      run: () => {
        if (this.selectedGeometryId) {
          void this.deleteSelectedGeometry();
          return;
        }
        if (!this.guardTool('eraser')) return;
        this.deleteSelectedEntity();
      },
      label: 'Delete 删除选中',
    },
    {
      codes: ['Backspace'],
      when: () => Boolean(this.selectedGeometryId),
      run: () => void this.deleteSelectedGeometry(),
      label: 'Backspace 删除几何',
    },
    // 3. 工具切换（步骤门禁由 guardTool 负责）
    {
      codes: ['KeyS', 'KeyV'],
      plain: true,
      run: () => {
        this.setToolMode('select');
        this.notifyNotice('切换工具: 微调与选择 (S) - 拖动锚点或方向键精调');
      },
      label: 'S/V 微调与选择',
    },
    {
      codes: ['KeyA'],
      plain: true,
      run: () => {
        if (!this.guardTool('addPoint')) return;
        this.setToolMode('addPoint');
        this.notifyNotice('切换工具: 添加控制点 (A) - 点击左键插入锚点');
      },
      label: 'A 添加控制点',
    },
    {
      codes: ['KeyD'],
      plain: true,
      run: () => {
        if (!this.guardTool('eraser')) return;
        this.setToolMode('eraser');
        this.notifyNotice('切换工具: 删除控制点 (D) - 点击左键删除锚点或列');
      },
      label: 'D 删除控制点',
    },
    {
      codes: ['KeyX'],
      plain: true,
      when: () =>
        (this.workflowStage === STAGE.SPEARS_AND_SAMPLES || this.workflowStage === STAGE.QA) &&
        this.data.selectedEntity?.type === 'point',
      run: () => {
        this.toggleSelectedPointsSource();
      },
      label: 'X 切换控制点内/外点 (Step 7/8)',
    },
    {
      codes: ['KeyM'],
      plain: true,
      run: () => {
        if (!this.guardTool('measure')) return;
        if (this.toolModeManager.getMode() === 'measure') {
          this.setToolMode('select');
          this.notifyNotice('已退出测量尺');
          return;
        }
        this.setToolMode('measure');
        this.notifyNotice('测量尺 (M): 在图上按住左键拖一条线，读出 Δx / Δy / 距离 (px)');
      },
      label: 'M 测量尺',
    },
    {
      codes: ['KeyH'],
      plain: true,
      run: () => {
        this.setToolMode('pan');
        this.notifyNotice('切换工具: 抓手平移模式 (H) [提示: 右键直接拖拽也可平移]');
      },
      label: 'H 抓手平移',
    },
    {
      codes: ['KeyR'],
      plain: true,
      run: () => {
        if (!this.guardTool('roi')) return;
        this.setToolMode('roi');
        this.notifyNotice('切换工具: 数据取数区 ROI 模式 (R)');
      },
      label: 'R ROI 模式',
    },
    {
      codes: ['KeyK'],
      plain: true,
      run: () => {
        if (!this.guardTool('linefix')) return;
        this.setToolMode('linefix');
        this.notifyNotice(
          '切换工具: 线掩膜修正 (K) —— 当前为' +
            (this.lineFixMode === 'erase' ? '擦除误标' : '补回漏标') +
            '笔，按 B 可切换叠加层显隐'
        );
      },
      label: 'K 线掩膜修正',
    },
    {
      codes: ['KeyY'],
      plain: true,
      run: () => {
        if (!this.guardTool('ycalib')) return;
        this.clearYCalibMarks();
        this.setToolMode('ycalib');
        this.notifyNotice('切换工具: Y 轴两点标定 (Y) —— 依次点击 Y 轴上两个已知刻度所在的行');
      },
      label: 'Y Y 轴标定',
    },
    {
      codes: ['KeyT'],
      plain: true,
      run: () => {
        if (!this.guardTool('pickTick')) return;
        if (this.toolModeManager.getMode() === 'pickTick') {
        this.setToolMode('select');
          this.notifyNotice('已退出点选刻度齿');
          return;
        }
        this.setToolMode('pickTick');
        this.notifyNotice('点选刻度齿 (T): 在画布上点一个 X 轴刻度齿，再填它的真实数值');
      },
      label: 'T 点选刻度齿',
    },
    // 4. 视图与状态键
    {
      codes: ['Escape'],
      plain: true,
      run: () => {
        if (this.pendingColorPick) {
          this.cancelColorPick();
          this.notifyNotice('已取消吸管取色');
          return;
        }
        if (this.toolModeManager.getMode() !== 'select') {
          this.setToolMode('select');
          this.notifyNotice('已返回微调与选择模式 (S)');
        } else if (this.data.selectedEntity) {
          this.data.selectedEntity = null;
          this.requestRender();
          this.notifyNotice('已取消选中');
        }
      },
      label: 'Esc 取消/回选择',
    },
    {
      codes: ['Digit1', 'Numpad1'],
      plain: true,
      when: () => this.workflowStage === STAGE.ROI,
      run: () => {
        const rois = this.data.rois && this.data.rois.length > 0 ? this.data.rois : [this.data.roi];
        const activeId = this.data.active_roi_id || rois[0]?.id;
        const roi = (this.data.rois || []).find((r) => r.id === activeId) || this.data.roi;
        const x = roi.xlim ? roi.xlim[0] : roi.xMin;
        const y = roi.ylim ? roi.ylim[0] : roi.yMin;
        this.focusWorldPoint({ x, y }, 2.0);
        this.notifyNotice('聚焦 ROI 左上角 (1) - 方便对齐顶部边缘与起始列');
      },
      label: '1 聚焦 ROI 左上角',
    },
    {
      codes: ['Digit2', 'Numpad2'],
      plain: true,
      when: () => this.workflowStage === STAGE.ROI,
      run: () => {
        const rois = this.data.rois && this.data.rois.length > 0 ? this.data.rois : [this.data.roi];
        const activeId = this.data.active_roi_id || rois[0]?.id;
        const roi = (this.data.rois || []).find((r) => r.id === activeId) || this.data.roi;
        const x = roi.xlim ? roi.xlim[1] : roi.xMax;
        const y = roi.ylim ? roi.ylim[1] : roi.yMax;
        this.focusWorldPoint({ x, y }, 2.0);
        this.notifyNotice('聚焦 ROI 右下角 (2) - 方便对齐底部边缘与末尾列');
      },
      label: '2 聚焦 ROI 右下角',
    },
    {
      codes: ['KeyF'],
      plain: true,
      run: () => {
        this.fitToScreen();
        this.notifyNotice('视图: 适应屏幕居中 (F)');
      },
      label: 'F 适应屏幕',
    },
    {
      keys: ['=', '+'],
      plain: true,
      run: () => {
        const rect = this.canvas.getBoundingClientRect();
        this.viewport.zoomStepAt({ x: rect.width / 2, y: rect.height / 2 }, true);
        this.requestRender();
        this.notifyNotice('视图放大: ' + Math.round(this.viewport.scale * 100) + '%');
      },
      label: '= 放大',
    },
    {
      keys: ['-', '_'],
      plain: true,
      run: () => {
        const rect = this.canvas.getBoundingClientRect();
        this.viewport.zoomStepAt({ x: rect.width / 2, y: rect.height / 2 }, false);
        this.requestRender();
        this.notifyNotice('视图缩小: ' + Math.round(this.viewport.scale * 100) + '%');
      },
      label: '- 缩小',
    },
    {
      codes: ['Space'],
      when: () => !this.isSpaceDown,
      run: () => {
        this.isSpaceDown = true;
        this.updateCursor();
      },
      label: '空格临时平移',
    },
    {
      codes: ['KeyB'],
      run: () => {
        const isActive = this.viewport.toggleBinaryOverlay();
        this.notifyNotice(
          isActive
            ? '透视遮罩: 二值化墨迹高亮模式 [已开启] (按 B 键关闭)'
            : '透视遮罩: 二值化墨迹高亮模式 [已关闭] (按 B 键开启)'
        );
        this.callbacks.onFilterChange?.(this.viewport.imageMode, this.viewport.showBinaryOverlay);
        this.requestRender();
      },
      label: 'B 透视遮罩',
    },
    {
      codes: ['KeyI'],
      plain: true,
      run: () => {
        this.viewport.imageMode = this.viewport.imageMode === 'invert' ? 'normal' : 'invert';
        this.notifyNotice(
          '底图滤镜: ' + (this.viewport.imageMode === 'invert' ? '反相负片 (Invert)' : '原图 (Normal)')
        );
        this.callbacks.onFilterChange?.(this.viewport.imageMode, this.viewport.showBinaryOverlay);
        this.requestRender();
      },
      label: 'I 反相',
    },
    // 5. Ctrl 组合
    {
      codes: ['Digit1'],
      ctrl: true,
      run: () => {
        this.resetZoom100();
        this.notifyNotice('视图: 1:1 原始尺寸 (Ctrl+1)');
      },
      label: 'Ctrl+1 原始尺寸',
    },
    {
      keys: ['=', '+'],
      ctrl: true,
      run: () => {
        const rect = this.canvas.getBoundingClientRect();
        this.viewport.zoomStepAt({ x: rect.width / 2, y: rect.height / 2 }, true, true);
        this.requestRender();
        this.notifyNotice('视图放大: ' + Math.round(this.viewport.scale * 100) + '%');
      },
      label: 'Ctrl+= 放大',
    },
    {
      keys: ['-', '_'],
      ctrl: true,
      run: () => {
        const rect = this.canvas.getBoundingClientRect();
        this.viewport.zoomStepAt({ x: rect.width / 2, y: rect.height / 2 }, false, true);
        this.requestRender();
        this.notifyNotice('视图缩小: ' + Math.round(this.viewport.scale * 100) + '%');
      },
      label: 'Ctrl+- 缩小',
    },
    {
      keys: ['z'],
      ctrl: true,
      when: (e) => !e.shiftKey,
      run: () => {
        this.callbacks.onUndo?.();
      },
      label: 'Ctrl+Z 撤销',
    },
    {
      keys: ['y'],
      ctrl: true,
      run: () => {
        this.callbacks.onRedo?.();
      },
      label: 'Ctrl+Y 重做',
    },
  ];

  private onKeyDown(e: KeyboardEvent): void {
    if (document.querySelector('.modal-backdrop')) {
      return;
    }

    const targetTag = (e.target as HTMLElement)?.tagName;
    const isInput = targetTag === 'INPUT' || targetTag === 'TEXTAREA' || targetTag === 'SELECT';

    // Alt + 方向键是全局视口平移导航手势（issue #106 / 统一交互规范 §4），
    // 即使当前焦点停在属性面板或顶栏输入框中也必须放行平移，严禁一刀切拦截；
    // 纯方向键在输入框中保留为光标文本移动，继续由 isInput 拦截。
    const code = e.code || '';
    const key = e.key || '';
    const isArrow =
      code === 'ArrowUp' || code === 'ArrowDown' || code === 'ArrowLeft' || code === 'ArrowRight' ||
      key === 'ArrowUp' || key === 'ArrowDown' || key === 'ArrowLeft' || key === 'ArrowRight';
    const isAltPan = e.altKey && !e.ctrlKey && !e.metaKey && isArrow;

    if (isAltPan) {
      // 必须立刻阻止默认行为，防止 Chromium/Windows 触发历史回退或菜单激活
      e.preventDefault();
      e.stopPropagation();
      // 用户制度：Alt + 方向键 在 window 层处理并 blur 输入框，确保视口平移绝不受输入框死锁
      if (document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
        document.activeElement.blur();
      }
      const delta = panDeltaFromArrowKey(e);
      if (delta) {
        this.viewport.panBy(delta.dx, delta.dy);
        this.requestRender();
      }
      return;
    } else if (isInput) {
      return;
    }

    // 空格键平移必须在捕获阶段最高优先级阻断：
    // 当焦点残留在任意 HTML 按钮上时，浏览器默认行为是将 Space 翻译为对该按钮的 click！
    // 导致用户按空格平移画布时被误跳步骤（如跳到步骤 5）。
    if (e.code === 'Space') {
      e.preventDefault();
      e.stopPropagation();
      if (!this.isSpaceDown) {
        this.isSpaceDown = true;
        this.updateCursor();
      }
      return;
    }

    for (const binding of this.keyBindings) {
      if (!matchesKeyBinding(binding, e)) continue;
      if (binding.when && !binding.when(e)) continue;
      if (binding.preventDefault !== false) e.preventDefault();
      binding.run(e);
      return;
    }
  }

  private onKeyUp(e: KeyboardEvent): void {
    if (e.code === 'Space') {
      e.preventDefault();
      e.stopPropagation();
      this.isSpaceDown = false;
      this.isPanning = false;
      this.updateCursor();
    }
  }

  private onWheel(e: WheelEvent): void {
    e.preventDefault();

    // 1. Shift + 滚轮：水平平移视口
    if (e.shiftKey && !e.ctrlKey && !e.metaKey) {
      this.viewport.panBy(-e.deltaY, 0);
      this.requestRender();
      return;
    }

    // 2. Alt + 滚轮：垂直平移视口
    if (e.altKey && !e.ctrlKey && !e.metaKey) {
      this.viewport.panBy(0, -e.deltaY);
      this.requestRender();
      return;
    }

    // 3. 默认 / Ctrl+滚轮：以鼠标所指处为锚点进行平滑缩放
    const screenPt = this.getCanvasPoint(e);
    const zoomIn = e.deltaY < 0;
    this.viewport.zoomStepAt(screenPt, zoomIn, e.ctrlKey || e.metaKey);
    this.requestRender();
  }

  private onDoubleClick(e: MouseEvent): void {
    // 解放鼠标左键双击：编辑控制点连续快击时不再触发视口缩放或 Fit-to-Screen 跳变；
    // 全图居中请使用快捷键 F 或工具栏「适应屏幕」按钮。
    if (e.button !== 0) return;
  }

  private getToolContext(): ToolContext {
    return {
      data: this.data,
      viewport: this.viewport,
      workflowStage: this.workflowStage,
      toolMode: this.toolModeManager.getMode(),
      history: this.history,
      requestRender: () => this.requestRender(),
      notifyNotice: (msg) => this.notifyNotice(msg),
      commitControlPoints: (colId) => this.commitControlPoints(colId),
      recordControlPointsBeforeEdit: (colId) => this.recordControlPointsBeforeEdit(colId),
      getSelectedPointIds: () => this.selectedPointIds,
      setSelectedPointIds: (ids) => {
        this.selectedPointIds = ids;
      },
      updateCursor: () => this.updateCursor(),
      setToolMode: (mode) => this.setToolMode(mode),
      getActiveColumn: () => this.getActiveColumn() ?? null,
      callbacks: this.callbacks,
      isToolAllowed: (mode) => this.isToolAllowed(mode),
      isWithinDiagramBounds: (worldPt) => this.isWithinDiagramBounds(worldPt),
      findHitAnchor: (screenPt) => this.findHitAnchor(screenPt),
      findHitBoundary: (screenPt) => this.findHitBoundary(screenPt),
      findHitRoiHandle: (screenPt) => this.findHitRoiHandle(screenPt),
      findHitColumn: (worldPt) => this.findHitColumn(worldPt),
      findHitGeometry: (worldPt) => this.findHitGeometry(worldPt),
      getSelectedGeometryId: () => this.selectedGeometryId,
      setSelectedGeometryId: (id) => this.setSelectedGeometryId(id),
      commitGeometry: (id, axis, r) => this.commitGeometry(id, axis, r),
      commitExclusionRect: (r) => this.callbacks.onExclusionRectCommit?.(r),
      hoveredDepthHorizon: this.pointer.depthHorizon,
      hoverWorldPt: this.hoverWorldPt,
      lineFixMode: this.lineFixMode,
      yCalibMarks: this.yCalibMarks,
      setYCalibMarks: (marks) => this.setYCalibMarks(marks),
      clearYCalibMarks: () => this.clearYCalibMarks(),
    };
  }

  private onPointerDown(e: PointerEvent): void {
    const mode = this.toolModeManager.getMode();
    // 用户制度：右键平移用 setPointerCapture（严禁使用 Pointer Lock），确保指针移出画布时平移依然顺畅持续
    if (e.button === 2 || e.button === 1 || (e.button === 0 && (this.isSpaceDown || mode === 'pan'))) {
      try {
        this.canvas.setPointerCapture(e.pointerId);
        this.panningPointerId = e.pointerId;
      } catch {}
    }
  }

  private onPointerUp(e: PointerEvent): void {
    if (this.panningPointerId !== null && this.panningPointerId === e.pointerId) {
      try {
        if (this.canvas.hasPointerCapture(this.panningPointerId)) {
          this.canvas.releasePointerCapture(this.panningPointerId);
        }
      } catch {}
      this.panningPointerId = null;
    }
  }

  private onMouseDown(e: MouseEvent): void {
    const screenPt = this.getCanvasPoint(e);
    this.lastMouseScreen = screenPt;
    this.isMouseDown = true;
    this.hasPannedDuringMouseDown = false;

    const mode = this.toolModeManager.getMode();

    // 选列模式（步骤 6 的「+ 分组」）：左键点列 = 选中/取消，Shift+左键 = 取两次点击之间的
    // 连续段。必须**优先于**工具策略与 pan 模式，否则当前工具（测量/清理）会把这个点击吃掉，
    // 用户点了没反应。点在空白处不清空已选，避免手抖丢掉整批。
    if (e.button === 0 && columnPick.active && !this.isSpaceDown) {
      const worldPt = this.viewport.screenToWorld(screenPt);
      const hit =
        this.findHitColumn(worldPt) ||
        (worldPt.y >= 0 && worldPt.y <= this.data.roi.yMax + 60
          ? this.data.columns.find(
              (c) => c.visible && worldPt.x >= c.startX - 3 && worldPt.x <= c.endX + 3
            ) || null
          : null);
      if (hit) {
        const order = this.data.columns.filter((c) => c.visible).map((c) => c.id);
        const idx = order.indexOf(hit.id);
        if (e.shiftKey && columnPick.ids.length > 0 && idx >= 0) {
          const lastIdx = order.indexOf(columnPick.ids[columnPick.ids.length - 1]);
          if (lastIdx >= 0) {
            const lo = Math.min(lastIdx, idx);
            const hi = Math.max(lastIdx, idx);
            setPickedColumnIds([
              ...new Set([...columnPick.ids, ...order.slice(lo, hi + 1)]),
            ]);
            return;
          }
        }
        setPickedColumnIds(
          columnPick.ids.includes(hit.id)
            ? columnPick.ids.filter((x) => x !== hit.id)
            : [...columnPick.ids, hit.id]
        );
        return;
      }
    }

    // ROI 手柄优先于工具模式：手柄画出来了就必须点得到（WorkflowStage.canHitRoiHandle）。
    //
    // 进入步骤 2 后默认工具是 roi，但用户按过 H、点过浮动条的抓手之后，模式会停在
    // pan：旧实现里这时手柄既拖不动也没有任何提示（光标还是 grab），画布看起来像坏了
    // ——用户原话「有时候 roi 会没法拖动改变范围，即使我还没调好和确定好 roi」。
    // 这里在按下时先认手柄：命中就把工具切回 roi 并照常开始拖拽，用户不必先猜
    // 「要先切回 ROI 工具」。空格临时平移仍然优先（按住空格 = 明确要平移）。
    if (e.button === 0 && !this.isSpaceDown && canHitRoiHandle(this.workflowStage)) {
      const roiHandleHit = this.findHitRoiHandle(screenPt);
      if (roiHandleHit) {
        if (mode !== 'roi') {
          this.setToolMode('roi');
          this.notifyNotice('已切回 ROI 工具：拖动手柄即可调整取数区范围');
        }
        const worldPt = this.viewport.screenToWorld(screenPt);
        this.toolStrategies.get('roi')?.onMouseDown?.(e, screenPt, worldPt, this.getToolContext());
        return;
      }
    }

    // 鼠标右键 (2)、鼠标中键 (1)、空格键按住、或处于 pan 抓手模式：一律进入视口平移
    if (e.button === 2 || e.button === 1 || (e.button === 0 && (this.isSpaceDown || mode === 'pan'))) {
      e.preventDefault();
      this.isPanning = true;
      this.updateCursor();
      return;
    }

    if (e.button === 0 && !this.isSpaceDown && this.pendingColorPick) {
      const worldPt = this.viewport.screenToWorld(screenPt);
      const hex = this.sampleDiagramPixelHex(worldPt);
      const cb = this.pendingColorPick;
      this.cancelColorPick();
      if (hex) {
        cb(hex);
      } else {
        this.notifyNotice('请点击底图有效区域内的颜色像素');
      }
      return;
    }

    // 步骤 6/7：拖动绿线（0 点）改轴线粗。必须**先于**工具策略——否则 pickTick 之类会把
    // 这次按下当成「点选刻度齿」。在步骤 7 仅在 select 模式且未命中控制锚点时抢这一步，
    // 避免把压在绿线上的控制点拖拽吃掉。
    const allowZeroDrag =
      !e.shiftKey &&
      !e.altKey &&
      (this.workflowStage === STAGE.CALIBRATE_COLUMNS
        ? mode !== 'pickTick'
        : this.workflowStage === STAGE.SPEARS_AND_SAMPLES && mode === 'select' && !this.pointer.anchor);
    if (e.button === 0 && !this.isSpaceDown && allowZeroDrag) {
      const zeroHit = this.findHitZeroLine(screenPt);
      if (zeroHit) {
        this.zeroDrag = {
          colId: zeroHit.col.id,
          colIndex: zeroHit.colIndex,
          leftEdgeX: zeroHit.leftEdgeX,
          stroke: zeroHit.stroke,
          previousStroke: zeroHit.stroke,
        };
        this.isMouseDown = true;
        this.canvas.style.cursor = 'ew-resize';
        return;
      }
    }

    if (e.button === 0) {
      const worldPt = this.viewport.screenToWorld(screenPt);
      if (this.sampleIdOcrPickCb) {
        this.sampleIdOcrDrag = { startWorld: worldPt, endWorld: worldPt };
        this.isMouseDown = true;
        this.canvas.style.cursor = 'crosshair';
        this.requestRender();
        return;
      }
      const strategy = this.toolStrategies.get(mode);
      if (strategy?.onMouseDown) {
        const handled = strategy.onMouseDown(e, screenPt, worldPt, this.getToolContext());
        if (handled) return;
      }
    }
  }

  private onMouseMove(e: MouseEvent): void {
    const screenPt = this.getCanvasPoint(e);
    const deltaX = screenPt.x - this.lastMouseScreen.x;
    const deltaY = screenPt.y - this.lastMouseScreen.y;
    this.lastMouseScreen = screenPt;

    const worldPt = this.viewport.screenToWorld(screenPt);
    this.hoverWorldPt = { x: worldPt.x, y: worldPt.y };

    if (this.sampleIdOcrDrag) {
      this.sampleIdOcrDrag.endWorld = worldPt;
      this.requestRender();
      return;
    }

    // 手柄拖拽期间指针可能移出画布（mouseleave 不再中断拖拽，见 onMouseLeave）。
    // 若用户在窗口外松开左键，这里按「按键已松开」补一次收尾，避免 ROI 继续跟着
    // 鼠标跑却不落库。按住左键时 e.buttons 为 1。
    const roiStrategy = this.toolStrategies.get('roi') as RoiToolStrategy | undefined;
    if (roiStrategy?.getDraggingHandle() && e.buttons === 0) {
      roiStrategy.onMouseUp(e, screenPt, worldPt, this.getToolContext());
    }

    // 若在窗口外部松开了鼠标按键，安全清理平移态
    if (this.isPanning && e.buttons === 0) {
      this.isPanning = false;
      this.isMouseDown = false;
      this.updateCursor();
      this.requestRender();
      return;
    }

    if (this.isPanning) {
      if (Math.abs(deltaX) > 1 || Math.abs(deltaY) > 1) {
        this.hasPannedDuringMouseDown = true;
      }
      this.viewport.panBy(deltaX, deltaY);
      this.requestRender();
      return;
    }

    // 拖 0 点：绿线跟手（乐观写画布数据），松手才提交后端。
    if (this.zeroDrag) {
      const col = this.data.columns.find((c) => c.id === this.zeroDrag!.colId);
      if (col) {
        const span = Math.max(1, col.endX - col.startX);
        // 三重钳制：① 后端只接受 0–20px（越界会被 -32602 拒绝并回滚）；
        // ② 不越过列右界（0 点落进下一列就等于改列宽）；③ 支持 0.1px 精细拖动。
        const next = Math.max(
          AXIS_STROKE_MIN_PX,
          Math.min(
            AXIS_STROKE_MAX_PX,
            span - 1,
            roundPx(worldPt.x - this.zeroDrag.leftEdgeX)
          )
        );
        this.zeroDrag.stroke = next;
        col.axis_stroke_px = next;
        this.requestRender();
      }
      return;
    }

    const mode = this.toolModeManager.getMode();
    const strategy = this.toolStrategies.get(mode);
    if (strategy?.onMouseMove) {
      const handled = strategy.onMouseMove(e, screenPt, worldPt, { x: deltaX, y: deltaY }, this.getToolContext());
      if (handled) return;
    }

    const probe = probeHover({
      worldPt,
      calibration: this.data.calibration,
      roi: this.data.roi,
      scale: this.viewport.scale,
      activeColumn: this.getActiveColumn() ?? null,
      columns: this.data.columns,
    });
    this.pointer.depthHorizon = probe.horizon;

    // 标尺徽标 hover 变化才重绘：这是高频路径，不能每次都 requestRender。
    const wasHoveringBadge = this.pointer.rulerBadge;
    this.pointer.rulerBadge = probe.overRulerBadge;
    if (wasHoveringBadge !== this.pointer.rulerBadge) {
      this.updateCursor();
      this.requestRender();
    }

    this.callbacks.onHoverInfo?.(probe.info);

    // 普通悬停探测
    const prevHoverAnchor = this.pointer.anchor;
    const prevHoverBoundary = this.pointer.boundary;
    const prevHoverRoi = this.pointer.roiHandle;

    this.pointer.roiHandle = canHitRoiHandle(this.workflowStage) ? this.findHitRoiHandle(screenPt) : null;
    this.pointer.anchor = this.findHitAnchor(screenPt);
    this.pointer.boundary = !this.pointer.anchor ? this.findHitBoundary(screenPt) : null;

    if (
      prevHoverAnchor?.pointId !== this.pointer.anchor?.pointId ||
      prevHoverBoundary?.taxaId !== this.pointer.boundary?.taxaId ||
      prevHoverBoundary?.type !== this.pointer.boundary?.type ||
      prevHoverRoi !== this.pointer.roiHandle
    ) {
      this.updateCursor();
      this.requestRender();
    }
  }

  private onMouseUp(e: MouseEvent): void {
    if (this.zeroDrag) {
      const { colIndex, stroke, previousStroke } = this.zeroDrag;
      this.zeroDrag = null;
      this.isMouseDown = false;
      this.updateCursor();
      this.requestRender();
      if (stroke !== previousStroke) {
        // 值没变就不发 RPC：一次拖动不该产生一条无意义的 history。
        void this.callbacks.onAxisStrokeCommit?.(colIndex, stroke, previousStroke);
      }
      return;
    }

    if (this.isPanning) {
      this.isPanning = false;
      this.isMouseDown = false;
      if (this.panningPointerId !== null) {
        try {
          if (this.canvas.hasPointerCapture(this.panningPointerId)) {
            this.canvas.releasePointerCapture(this.panningPointerId);
          }
        } catch {}
        this.panningPointerId = null;
      }
      this.updateCursor();
      this.requestRender();
      return;
    }

    if (this.sampleIdOcrDrag) {
      const drag = this.sampleIdOcrDrag;
      const cb = this.sampleIdOcrPickCb;
      this.sampleIdOcrDrag = null;
      this.sampleIdOcrPickCb = null;
      this.isMouseDown = false;
      this.updateCursor();
      this.requestRender();
      const x0 = Math.round(Math.min(drag.startWorld.x, drag.endWorld.x));
      const y0 = Math.round(Math.min(drag.startWorld.y, drag.endWorld.y));
      const x1 = Math.round(Math.max(drag.startWorld.x, drag.endWorld.x));
      const y1 = Math.round(Math.max(drag.startWorld.y, drag.endWorld.y));
      if (cb && x1 - x0 >= 6 && y1 - y0 >= 6) {
        cb([x0, y0, x1, y1]);
      }
      return;
    }

    const screenPt = this.getCanvasPoint(e);
    const worldPt = this.viewport.screenToWorld(screenPt);
    const mode = this.toolModeManager.getMode();
    const strategy = this.toolStrategies.get(mode);
    if (strategy?.onMouseUp) {
      strategy.onMouseUp(e, screenPt, worldPt, this.getToolContext());
    }

    this.isMouseDown = false;
    this.updateCursor();
    this.requestRender();
  }

  private onMouseLeave(e: MouseEvent): void {
    // 拖拽平移、拖动 0 点或 ROI 手柄是模态按住操作：指针滑出画布（例如滑过浮层工具栏/图例）时，
    // 严禁在此处粗暴中止平移与拖拽状态，否则鼠标稍快就会直接卡死！
    // 收尾由 window 上的 mousemove（e.buttons === 0）与 mouseup 全局监听兜底。
    const roiStrat = this.toolStrategies.get('roi') as RoiToolStrategy | undefined;
    if (this.isPanning || this.zeroDrag || roiStrat?.getDraggingHandle() || (this.isMouseDown && e.buttons !== 0)) {
      this.updateCursor();
      return;
    }
    this.isMouseDown = false;
    this.isPanning = false;
    const mode = this.toolModeManager.getMode();
    this.toolStrategies.get(mode)?.onMouseLeave?.(e, this.getToolContext());
    this.updateCursor();
  }

  public startSampleIdOcrPick(cb: (bbox: [number, number, number, number]) => void): void {
    this.sampleIdOcrPickCb = cb;
    this.sampleIdOcrDrag = null;
    this.canvas.style.cursor = 'crosshair';
  }

  /** Y 轴两点标定：清空已点选但尚未提交的参考点。 */
  public clearYCalibMarks(): void {
    this.yCalibMarks = [];
    this.requestRender();
  }

  /** 供外部（弹出真值对话框被取消时）回退已点选的参考点。 */
  public setYCalibMarks(marks: Point2D[]): void {
    this.yCalibMarks = marks.slice(0, 2);
    this.requestRender();
  }

  public getYCalibMarks(): Point2D[] {
    return [...this.yCalibMarks];
  }

  /** 返回最近一次完整渲染实际调用过的图层，供只读验收句柄使用。 */
  public getLastRenderedLayers(): string[] {
    return [...this.lastRenderedLayers];
  }

  /** 返回最近一次渲染中失败的叠加层 id → 错误，供验收与状态栏读取。 */
  public getOverlayErrors(): Array<{ id: string; error: unknown }> {
    return [...this.overlayErrors.entries()].map(([id, error]) => ({ id, error }));
  }

  /**
   * 把某列的锚点整列推给后端（`column.setControlPoints`）。
   *
   * 画布上的拖动/删除/微调只改前端模型；不回写后端，导出面板与 data.csv
   * 拿到的仍是上一次 `core.digitize` / `project.load` 时的锚点。
   */
  private pendingPrevControlPoints = new Map<string, ControlPoint[]>();
  private lastControlPointsUndoPayload = new Map<
    number,
    {
      prevWriteback: Array<{ row: number; x: number; manual: boolean }>;
      prevControlPoints: ControlPoint[];
      nextControlPoints: ControlPoint[];
    }
  >();

  public recordControlPointsBeforeEdit(colId: string): void {
    if (this.pendingPrevControlPoints.has(colId)) return;
    const col = this.data.columns.find((c) => c.id === colId);
    if (!col) return;
    this.pendingPrevControlPoints.set(
      colId,
      col.controlPoints.map((p) => ({ ...p }))
    );
  }

  public consumeControlPointsUndoPayload(colIndex: number): {
    prevWriteback: Array<{ row: number; x: number; manual: boolean }>;
    prevControlPoints: ControlPoint[];
    nextControlPoints: ControlPoint[];
  } | null {
    const payload = this.lastControlPointsUndoPayload.get(colIndex) ?? null;
    this.lastControlPointsUndoPayload.delete(colIndex);
    return payload;
  }

  public commitControlPoints(colId: string): void {
    const idx = this.data.columns.findIndex((c) => c.id === colId);
    if (idx < 0) return;
    const col = this.data.columns[idx];
    // 写回前按**当前** 0 点重算下界：镜像里的 x 可能来自上一次标定（拖动/换标度后
    // originX 变了），直接回写会被后端拒绝（-32602 读数不能为负），整列写回失败。
    // 拖动 / 微调（去抖 500ms）/ 删除 / 新增 都走这里，所以只需要这一处。
    // 0 点用**几何规则**算，不读 col.scaleCalib.originX：换标定后前端镜像里的
    // scaleCalib 可能还是旧值（实测 319 vs 后端 324），那样钳制等于没钳。
    // 规则与后端 xscale.resolve_axis_stroke 同源：列级 axis_stroke_px > 组级 > 兜底
    // （`DEFAULT_AXIS_STROKE_PX`，不在本文件写数）。
    const preferredId =
      this.data.selectedEntity?.type === 'point' && this.data.selectedEntity.colId === colId
        ? this.data.selectedEntity.pointId
        : null;
    col.controlPoints = deduplicateControlPointsByRow(col.controlPoints, preferredId);
    const zeroX = col.startX + resolveAxisStroke(col, this.groupOfColumn(col));
    const points = controlPointsForWriteback(col.controlPoints, zeroX, preferredId);
    const prevControlPoints = this.pendingPrevControlPoints.get(colId);
    this.pendingPrevControlPoints.delete(colId);
    if (prevControlPoints) {
      this.lastControlPointsUndoPayload.set(idx, {
        prevWriteback: controlPointsForWriteback(prevControlPoints, zeroX),
        prevControlPoints,
        nextControlPoints: col.controlPoints.map((p) => ({ ...p })),
      });
    }
    // 提交控制点给后端同步。前端保留当前 curvePoints 避免白屏蒸发，
    // 后端 setControlPoints 重建邻域点集后，将在 onControlPointsCommit 回调中就地更新。
    this.callbacks.onControlPointsCommit?.(idx, points);
  }

  private selectedPointIds: string[] = [];
  private nudgeTimer: number | null = null;
  private pendingColumnNudgeBounds = new Map<string, { startX: number; endX: number }>();

  /**
   * Step 7–8 专用：切换选中单点（或 Ctrl+左键连续区间）的内点/外点属性（`main_1x` ↔ `exagg_Nx`）。
   */
  public toggleSelectedPointsSource(): void {
    if (this.workflowStage !== STAGE.SPEARS_AND_SAMPLES && this.workflowStage !== STAGE.QA) return;
    if (this.data.selectedEntity?.type !== 'point') return;
    const { colId, pointId } = this.data.selectedEntity;
    const col = this.data.columns.find((c) => c.id === colId);
    if (!col) return;

    const mult = col.exaggeration_mult ?? this.groupOfColumn(col)?.exaggeration_mult;
    if (typeof mult !== 'number' || !Number.isFinite(mult) || mult <= 1) {
      this.notifyNotice(`列 "${col.name}" 未设置夸大倍数，无需切换内/外点`);
      return;
    }

    const targetIdSet =
      this.selectedPointIds.length > 0 ? new Set(this.selectedPointIds) : new Set([pointId]);
    const targets = col.controlPoints.filter((p) => targetIdSet.has(p.id));
    if (targets.length === 0) return;

    const exaggTag = `exagg_${Math.round(mult)}x`;
    const hasNonMain = targets.some((p) => p.source !== 'main_1x');
    const nextSource = hasNonMain ? 'main_1x' : exaggTag;

    this.recordControlPointsBeforeEdit(col.id);
    for (const pt of targets) {
      pt.source = nextSource;
      pt.isManual = true;
    }
    this.commitControlPoints(col.id);
    this.requestRender();
    this.callbacks.onDataChange?.();
    const label = nextSource === 'main_1x' ? '内点 (1×)' : `外点 (${Math.round(mult)}×)`;
    this.notifyNotice(`已将 ${targets.length} 个控制点切换为 ${label}`);
  }

  public nudgeSelectedEntity(dx: number, dy: number): void {
    if (!this.data.selectedEntity) return;

    if (this.data.selectedEntity.type === 'point') {
      const { colId, pointId } = this.data.selectedEntity;
      const col = this.data.columns.find((c) => c.id === colId);
      if (col) {
        const pt = col.controlPoints.find((p) => p.id === pointId);
        if (pt) {
          this.recordControlPointsBeforeEdit(col.id);
          pt.x += dx;
          pt.y += dy;
          pt.isManual = true;
          col.controlPoints.sort((a, b) => a.y - b.y);
          this.requestRender();
          this.callbacks.onDataChange?.();
          const fmtNum = (n: number): string => String(Number(n.toFixed(2)));
          const dxText = dx !== 0 ? `${dx > 0 ? '+' : ''}${fmtNum(dx)}px` : '';
          const dyText = dy !== 0 ? `${dy > 0 ? '+' : ''}${fmtNum(dy)}px` : '';
          this.notifyNotice(
            `微调控制点: ${col.name} [X:${fmtNum(pt.x)}, Y:${fmtNum(pt.y)}] (${dxText} ${dyText})`
          );

          // 连续微调 500ms 后提交控制点写回与撤销记录
          if (this.nudgeTimer) clearTimeout(this.nudgeTimer);
          this.nudgeTimer = window.setTimeout(() => {
            this.commitControlPoints(col.id);
            this.nudgeTimer = null;
          }, 500);
        }
      }
    } else if (this.data.selectedEntity.type === 'column') {
      const colId = this.data.selectedEntity.id;
      const part = this.data.selectedEntity.part;
      const colIdx = this.data.columns.findIndex((c) => c.id === colId);
      const col = colIdx >= 0 ? this.data.columns[colIdx] : undefined;
      if (col && dx !== 0) {
        if (!this.pendingColumnNudgeBounds.has(col.id)) {
          this.pendingColumnNudgeBounds.set(col.id, { startX: col.startX, endX: col.endX });
        }
        if (part === 'start') {
          col.startX += dx;
          // 0 点 = 列左缘 + 轴粗：拖列左缘只挪几何，轴粗不变，originX 必须跟着加回轴粗，
          // 否则拖动一次就丢掉轴粗（读数系统性偏大 轴粗×斜率）。
          if (col.scaleCalib) {
            col.scaleCalib.originX = col.startX + resolveAxisStroke(col, this.groupOfColumn(col));
          }
        } else {
          col.endX += dx;
        }
        this.requestRender();
        this.callbacks.onDataChange?.();
        const fmtNum = (n: number): string => String(Number(n.toFixed(2)));
        this.notifyNotice(`微调分列线: ${col.name} (${dx > 0 ? `+${fmtNum(dx)}px` : `${fmtNum(dx)}px`})`);

        if (this.nudgeTimer) clearTimeout(this.nudgeTimer);
        this.nudgeTimer = window.setTimeout(() => {
          this.flushPendingColumnNudge();
        }, 500);
      }
    }
  }

  /** 立刻把防抖窗口内挂起的列边界微调提交给后端（供「确认分列」前 flush，防止旧快照覆盖）。 */
  public flushPendingColumnNudge(): void {
    if (this.nudgeTimer) {
      clearTimeout(this.nudgeTimer);
      this.nudgeTimer = null;
    }
    if (this.pendingColumnNudgeBounds.size === 0) return;
    const entries = Array.from(this.pendingColumnNudgeBounds.entries());
    this.pendingColumnNudgeBounds.clear();
    for (const [colId, prevBounds] of entries) {
      const colIdx = this.data.columns.findIndex((c) => c.id === colId);
      const col = colIdx >= 0 ? this.data.columns[colIdx] : undefined;
      if (col && (prevBounds.startX !== col.startX || prevBounds.endX !== col.endX)) {
        this.callbacks.onColumnBoundsCommit?.(
          col.col_index ?? colIdx,
          prevBounds,
          { startX: col.startX, endX: col.endX }
        );
      }
    }
  }

  private geometryNudgeTimer: number | null = null;
  /** 防抖窗口内待提交的微调；与回调闭包解耦，flush 时按此载荷提交。 */
  private pendingGeometryNudge: {
    id: string;
    axis: 'h' | 'v';
    rect: { x0: number; y0: number; x1: number; y1: number };
  } | null = null;

  /**
   * 立刻把待提交的方向键微调落库（无待提交时为空操作）。**必须 await**。
   *
   * 防抖是为了不把 RPC 打爆，但防抖窗口内的改动不能是「薛定谔的改动」：只要
   * 后面还有别的几何写操作（删除 / 改厚度 / 重扫 / 清空），就必须先让它落地。
   *
   * 为什么必须是 async 而不是"发出去就算"：`onGeometryCommit` 内部要走一次 RPC。
   * 若只同步发起，微调的 upsert 与随后的 delete 会同时在途、顺序无保证 —— 实测
   * 复现过 delete 先到、延迟的 upsert 后到，于是被删掉的几何**原地复活**。
   *
   * 先把 `pendingGeometryNudge` 清空再回调，故回调内部再次调用本函数会立即返回，
   * 不会无限递归（runCleanupAction 内部也会 flush 一次）。
   */
  public async flushPendingGeometryEdits(): Promise<void> {
    if (this.geometryNudgeTimer) {
      clearTimeout(this.geometryNudgeTimer);
      this.geometryNudgeTimer = null;
    }
    const pending = this.pendingGeometryNudge;
    if (!pending) return;
    this.pendingGeometryNudge = null;
    await this.callbacks.onGeometryCommit?.(pending.id, pending.axis, pending.rect);
  }

  /**
   * 方向键微调选中的 geometry（步骤 4）。
   *
   * 与 `nudgeSelectedEntity` 同构：先本地即时改（跟手、不卡），连按停止 500ms 后
   * 才提交后端——否则按住方向键会把 RPC 打爆。
   */
  public nudgeSelectedGeometry(dx: number, dy: number): void {
    const id = this.selectedGeometryId;
    if (!id) return;
    const cand = (this.data.line_candidates || []).find((c) => c.id === id);
    const g = cand?.geometry;
    if (!cand || !g) return;

    const next = {
      type: 'rect' as const,
      x0: g.x0 + dx,
      y0: g.y0 + dy,
      x1: g.x1 + dx,
      y1: g.y1 + dy,
    };
    cand.geometry = next;
    // 同步派生显示字段，面板读数不滞后。
    if (cand.axis === 'h') cand.at = Math.round((next.y0 + next.y1) / 2);
    else cand.at = Math.round((next.x0 + next.x1) / 2);
    this.requestRender();
    const fmtNum = (n: number): string => String(Number(n.toFixed(2)));
    const d = [
      dx !== 0 ? `${dx > 0 ? '+' : ''}${fmtNum(dx)}px` : '',
      dy !== 0 ? `${dy > 0 ? '+' : ''}${fmtNum(dy)}px` : '',
    ]
      .filter(Boolean)
      .join(' ');
    this.notifyNotice(`微调几何: ${d}`);

    // 载荷存在字段里，而不是靠回调闭包捕获 next：数据刷新会先 flush（见
    // loadNewDiagram），随后 this.data 被整块替换，闭包里的 next 就不再是权威值。
    this.pendingGeometryNudge = {
      id,
      axis: cand.axis,
      rect: { x0: next.x0, y0: next.y0, x1: next.x1, y1: next.y1 },
    };
    if (this.geometryNudgeTimer) clearTimeout(this.geometryNudgeTimer);
    this.geometryNudgeTimer = window.setTimeout(() => {
      // 走同一个 flush，保证"防抖到期提交"与"被别的操作逼着提交"两条路径行为一致。
      void this.flushPendingGeometryEdits();
    }, 500);
  }

  private onContextMenu(e: MouseEvent): void {
    e.preventDefault();

    // 如果鼠标右键拖拽期间实际产生过视口平移位移，松手触发的 contextmenu 仅做默认阻止，
    // 严禁误判为「原地点击右键」去重置工具模式或取消选中！
    if (this.hasPannedDuringMouseDown) {
      this.hasPannedDuringMouseDown = false;
      return;
    }

    // 右键原地点击（非拖动平移）：退出当前模式或取消选中
    if (this.toolModeManager.getMode() !== 'select') {
      this.setToolMode('select');
      this.notifyNotice('右键已退出当前工具，返回微调与选择模式 (S)');
      return;
    }

    if (this.data.selectedEntity) {
      this.data.selectedEntity = null;
      this.requestRender();
      this.callbacks.onDataChange?.();
      this.notifyNotice('已取消选中');
      return;
    }
  }

  public deleteSelectedEntity(): void {
    if (!this.data.selectedEntity) return;

    if (this.data.selectedEntity.type === 'point') {
      const { colId, pointId } = this.data.selectedEntity;
      const col = this.data.columns.find((c) => c.id === colId);
      if (col) {
        this.recordControlPointsBeforeEdit(col.id);
        const pt = col.controlPoints.find((p) => p.id === pointId);
        col.controlPoints = col.controlPoints.filter((p) => p.id !== pointId);
        this.commitControlPoints(col.id);
        this.data.selectedEntity = null;
        this.pointer.anchor = null;
        this.updateCursor();
        this.requestRender();
        this.callbacks.onDataChange?.();
        this.notifyNotice(`已删除 ${col.name} 的锚点 [Y:${pt ? pt.y : '--'}]`);
      }
    }
  }

  /**
   * 光标决策：规则见 canvas/cursor.ts（纯函数）。这里只收集状态。
   *
   * 平移态**不**调用策略的 getCursor，与原实现一致：拖图时不该唤醒工具策略。
   */
  private updateCursor(): void {
    const mode = this.toolModeManager.getMode();
    const strategy = this.toolStrategies.get(mode);
    const isPanMode = this.isPanning || this.isSpaceDown || mode === 'pan';
    // 手柄拖拽态必须从 **roi 策略**取，与当前工具无关：pan 模式下按在手柄上会
    // 自动切回 roi（见 onMouseDown），拖动期间光标得一直是 resize。
    const roiStrat = this.toolStrategies.get('roi') as RoiToolStrategy | undefined;
    // 只有真在平移（左键按下拖动 / 空格临时平移）才让抓手优先；pan 工具本身不再
    // 吞掉手柄光标——旧实现把 roiHandle 在 pan 模式下一律置空，于是手柄高亮着、
    // 光标却是抓手，点下去只平移，用户以为手柄坏了。
    const panning = this.isPanning || this.isSpaceDown;
    this.canvas.style.cursor = resolveCanvasCursor({
      defaultCursor: this.toolModeManager.getToolDescription(mode).cursor,
      strategyCursor: isPanMode ? null : strategy?.getCursor?.(this.getToolContext()),
      roiHandle: panning ? null : roiStrat?.getDraggingHandle() ?? this.pointer.roiHandle,
      hasAnchor: Boolean(this.pointer.anchor),
      hasBoundary: Boolean(this.pointer.boundary),
      isPanning: this.isPanning,
      isSpaceDown: this.isSpaceDown,
      modeIsPan: mode === 'pan',
      isMouseDown: this.isMouseDown,
    });
  }

  /**
   * 步骤 6：命中某列的 0 点（绿线 = 列左缘 + 轴线粗）。
   *
   * 绿线与红线（列切分线 = 列左缘）是**两条不同的线**：红线动的是列宽（分列结果），
   * 绿线动的是轴线粗（0 点偏移）。拖绿线只改 `axis_stroke_px`，不碰列几何。
   *
   * 容差按**屏幕像素**算（6/scale）：放大到 300% 时仍好点中，缩到 50% 时不会误抓整片。
   */
  private findHitZeroLine(
    screenPt: Point2D
  ): { col: TaxaColumn; colIndex: number; leftEdgeX: number; stroke: number } | null {
    if (
      this.workflowStage !== STAGE.CALIBRATE_COLUMNS &&
      this.workflowStage !== STAGE.SPEARS_AND_SAMPLES
    ) {
      return null;
    }
    const worldPt = this.viewport.screenToWorld(screenPt);
    const roi = this.data.roi;
    if (!roi) return null;
    if (worldPt.y < roi.yMin - 60 || worldPt.y > roi.yMax + 40) return null;

    const tol = 6 / this.viewport.scale;
    const columns = this.data.columns ?? [];
    for (let i = 0; i < columns.length; i++) {
      const col = columns[i];
      if (!col.visible) continue;
      const stroke = resolveAxisStroke(col, this.groupOfColumn(col));
      const zeroX = col.startX + stroke;
      const distZero = Math.abs(worldPt.x - zeroX);
      const distStart = Math.abs(worldPt.x - col.startX);
      // 绿线与红线距离很近（如 1-2px）时，点在红线一侧优先命中红线（列边界），
      // 点在绿线一侧才命中绿线（0 点/轴粗），避免绿线把红线拖拽全部吃掉。
      if (distZero <= tol && distZero < distStart) {
        return { col, colIndex: col.col_index ?? i, leftEdgeX: col.startX, stroke };
      }
    }
    return null;
  }

  /** 列所属的 x 组（组级 `axis_stroke_px` 是列级覆盖的初值）。 */
  private groupOfColumn(col: TaxaColumn) {
    for (const roi of this.data.rois ?? []) {
      // 与画布绘制同源：`resolveColumnGroup` 带 `default_group_id` 回退。
      const group = resolveColumnGroup(col, roi);
      if (group) return group;
    }
    return undefined;
  }
  private findHitColumn(worldPt: Point2D): TaxaColumn | null {
    const roi = this.data.roi;
    // 允许在数据区深度范围以及上方标签区域点击选中该列
    if (worldPt.y < roi.yMin - 60 || worldPt.y > roi.yMax + 40) {
      return null;
    }

    for (const col of this.data.columns) {
      if (!col.visible) continue;
      // 在本列基线 startX 与隔离右界 endX 范围内判定
      if (worldPt.x >= col.startX - 3 && worldPt.x <= col.endX + 3) {
        return col;
      }
    }
    return null;
  }

  // ===================== 几何命中判定 (严格屏幕像素恒定) =====================

  private isWithinDiagramBounds(worldPt: Point2D): boolean {
    const roi = this.data.roi;
    return worldPt.y >= roi.yMin - 50 && worldPt.y <= roi.yMax + 50;
  }

  private findHitAnchor(screenPt: Point2D): AnchorHit | null {
    return findHitAnchorAt(this.hitTestEnv(screenPt));
  }

  /** 命中测试的公共入参（纯函数见 canvas/hitTest.ts）。 */
  private hitTestEnv(screenPt: Point2D): HitTestEnv {
    return {
      screenPt,
      viewport: this.viewport,
      columns: this.data.columns,
      activeTaxaId: this.data.activeTaxaId ?? null,
      roi: this.data.roi,
      anchorHitRadius: this.ANCHOR_HIT_RADIUS_SCREEN,
      boundaryHitWidth: this.BOUNDARY_HIT_WIDTH_SCREEN,
      roiHandleHitDist: this.ROI_HANDLE_SIZE_SCREEN + 2.0,
    };
  }

  /**
   * 该列是否有**用户确认过的**两点标定。只有 `x_ticks` 算数：
   * `tickEndX` / `scaleCalib.calibX` 在分列时就被写成 `startX + max(20, min(0.65×列宽, 80))`
   * 的猜测值，拿它画刻度等于把假数据画成"已标定"。
   */
  public static hasRealCalibration(col: TaxaColumn): boolean {
    // 判据单一源在 CoordinateSystem.hasRealCalibration：画布与侧栏必须读同一个事实，
    // 否则未标定列会在一边显示「未标定」、另一边显示猜测的 20%。
    return CoordinateSystem.hasRealCalibration(col);
  }

  private findHitBoundary(screenPt: Point2D): BoundaryHit | null {
    return findHitBoundaryAt(this.hitTestEnv(screenPt));
  }

  private findHitRoiHandle(screenPt: Point2D): RoiHandle | null {
    // workflowStage 门控：只有 ROI 步骤才允许抓手柄（命中逻辑本身与阶段无关）。
    if (!canHitRoiHandle(this.workflowStage)) return null;
    return findHitRoiHandleAt(this.hitTestEnv(screenPt));
  }

  // ===================== 核心高保真渲染管线 =====================

  public render(): void {
    this.lastRenderedLayers.clear();
    this.overlayErrors.clear();
    const ctx = this.ctx;
    const rect = this.canvas.getBoundingClientRect();
    const dpr = this.viewport.dpr;
    const isLight = document.body.classList.contains('theme-light');

    ctx.save();
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    // 视口底层画板底色：日间模式使用纯白清爽画板 (#ffffff)，夜间模式使用深蓝黑 (#0b0f19)
    ctx.fillStyle = isLight ? '#ffffff' : '#0b0f19';
    ctx.fillRect(0, 0, rect.width, rect.height);

    // 绘制微网格
    this.drawGrid(ctx, rect.width, rect.height, isLight);

    // 应用世界视口矩阵变换
    this.viewport.applyTransform(ctx);

    // 1. 底层扫描地质图谱（支持原图、反相、高对比、纯二值化与透视遮罩）
    this.drawBackgroundDiagram(ctx, isLight);
    this.lastRenderedLayers.add('background');

    // 2. 地层深度标尺网格系统（阶段语义集中在 core/WorkflowStage.ts）
    if (showsDepthGrid(this.workflowStage) && this.drawDepthGrid(ctx, isLight)) {
      this.lastRenderedLayers.add('depthGrid');
    }

    // 3. 取数区域矩形与控制手柄 (ROI)
    if (showsRoiOverlay(this.workflowStage)) {
      this.drawRoiOverlay(ctx, isLight);
      this.lastRenderedLayers.add('roi');
    }

    // 3.1 Y 轴两点标定记号与标定跨度指示
    // 与 canPickYCalibMark 成对：绘制与拾取任一侧落后一步都会让点击毫无反馈。
    if (showsYCalibMarks(this.workflowStage)) {
      const ystrat = this.toolStrategies.get('ycalib') as YCalibToolStrategy | undefined;
      if (ystrat && ystrat.hasMarksOrHover(this.getToolContext())) {
        ystrat.renderOverlay(ctx, this.getToolContext());
        this.lastRenderedLayers.add('yCalibMarks');
      }
    }

    // 3.2 线掩膜人工修正笔迹预览 (涂抹中显示)
    const lineFixStrat = this.toolStrategies.get('linefix') as LineFixToolStrategy | undefined;
    if (lineFixStrat?.hasStrokePreview()) {
      lineFixStrat.renderOverlay(ctx, this.getToolContext());
      this.lastRenderedLayers.add('lineFix');
    }

    // 4. 列分界标线 / 0 点 / 刻度齿 / 组归属条。
    // **必须在 `showsPollenCurves` 的 if 之外**：列标线从步骤 3 起就要画，曲线从步骤 7 起
    // 才画。曾把这段挪进曲线的 if 里，结果步骤 6 一条线都不画（只剩底图），
    // `step-visibility` 的绘制层表立刻抓到。顺序仍保持在曲线之前（曲线压在标线之上是设计意图，
    // 步骤 7 用锚点编辑曲线，标线不该盖在面积填充上）。
    if (showsColumnBoundaries(this.workflowStage, this.data.columns.length)) {
      this.drawColumnBoundaries(ctx, isLight);
      this.lastRenderedLayers.add('columnBoundaries');
    }

    // 5. 花粉轮廓面积图与曲线 + 控制锚点 + 质检比对层
    if (showsPollenCurves(this.workflowStage, this.data.columns.length)) {
      this.drawPollenCurves(ctx);
      this.lastRenderedLayers.add('pollenCurves');
      // 6. 控制锚点渲染
      this.drawAnchors(ctx);
      this.lastRenderedLayers.add('anchors');
      // 7. 原位半透明逆向重绘绿色质检比对层 (Visual Ghosting Layer)
      this.drawGhostingOverlay(ctx);
      this.lastRenderedLayers.add('ghosting');
    }

    // 7.1 拖拽新建 geometry 的实时预览
    const drawH = this.toolStrategies.get('drawLineH') as DrawLineToolStrategy | undefined;
    const drawV = this.toolStrategies.get('drawLineV') as DrawLineToolStrategy | undefined;
    if (drawH?.getGeometryCreate()) {
      drawH.renderOverlay(ctx, this.getToolContext());
      this.lastRenderedLayers.add('geometryCreatePreview');
    } else if (drawV?.getGeometryCreate()) {
      drawV.renderOverlay(ctx, this.getToolContext());
      this.lastRenderedLayers.add('geometryCreatePreview');
    }
    const exclusionStrat = this.toolStrategies.get('exclusion') as ExclusionToolStrategy | undefined;
    if (exclusionStrat?.hasActiveDrag()) {
      exclusionStrat.renderOverlay(ctx, this.getToolContext());
      this.lastRenderedLayers.add('exclusionCreatePreview');
    }

    // 7.1b 测量尺（M）
    const measureStrat = this.toolStrategies.get('measure') as MeasureToolStrategy | undefined;
    if (measureStrat?.hasActiveRuler()) {
      measureStrat.renderOverlay(ctx, this.getToolContext());
      this.lastRenderedLayers.add('measureRuler');
    }

    if (this.sampleIdOcrDrag) {
      const { startWorld, endWorld } = this.sampleIdOcrDrag;
      const x = Math.min(startWorld.x, endWorld.x);
      const y = Math.min(startWorld.y, endWorld.y);
      const w = Math.abs(endWorld.x - startWorld.x);
      const h = Math.abs(endWorld.y - startWorld.y);
      ctx.save();
      const inv = 1 / Math.max(this.viewport.scale, 1e-6);
      ctx.strokeStyle = '#0ea5e9';
      ctx.fillStyle = 'rgba(14, 165, 233, 0.14)';
      ctx.lineWidth = 1.6 * inv;
      ctx.setLineDash([5 * inv, 4 * inv]);
      ctx.fillRect(x, y, w, h);
      ctx.strokeRect(x, y, w, h);
      ctx.restore();
    }

    // 7.2 自动收集并调用注册叠加层 (W3 叠加层扩展点)
    // 叠加层在世界坐标下绘制（见 `canvas/_registry.ts` 的坐标契约）。
    // 逐个 try/catch 而不是整体包一层：一个叠加层出错不能再连累其他叠加层，
    // 也不能静默 —— 静默吞异常会表现成"画布上什么都没有"，极难排查。
    const overlays = getAllOverlays();
    for (const ov of overlays) {
      try {
        ov.draw(ctx, this.data, this.viewport, this.workflowStage);
        this.lastRenderedLayers.add(ov.id);
      } catch (error) {
        this.overlayErrors.set(ov.id, error);
        this.callbacks.onOverlayError?.(ov.id, error);
      }
    }

    // 选列高亮画在**所有**叠加层之后：整列盖一层半透明色，让"哪些列已选"一眼可见。
    // 放在曲线/锚点/注册叠加层之前会让不透明的面积填充把它整段盖掉（只剩顶部空白处一小块）。
    this.drawColumnPickOverlay(ctx);
    if (columnPick.active) this.lastRenderedLayers.add('columnPick');

    ctx.restore();
  }

  private drawGrid(ctx: CanvasRenderingContext2D, width: number, height: number, isLight: boolean): void {
    ctx.save();
    ctx.strokeStyle = isLight ? 'rgba(0, 0, 0, 0.05)' : 'rgba(255, 255, 255, 0.035)';
    ctx.lineWidth = 1;
    const gridSize = 40;
    ctx.beginPath();
    for (let x = 0; x < width; x += gridSize) {
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
    }
    for (let y = 0; y < height; y += gridSize) {
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
    }
    ctx.stroke();
    ctx.restore();
  }

  /** 底图：实现见 canvas/backgroundDiagram.ts（含 broken 短路与 B 键遮罩）。 */
  private drawBackgroundDiagram(ctx: CanvasRenderingContext2D, isLight: boolean): void {
    const rect = this.canvas.getBoundingClientRect();
    drawBackgroundDiagramOverlay({
      ctx,
      isLight,
      image: this.diagramImage,
      imageLoaded: this.isImageLoaded,
      overlayImage: this.lineOverlayImage,
      imageMode: this.viewport.imageMode,
      showBinaryOverlay: this.viewport.showBinaryOverlay,
      scale: this.viewport.scale,
      viewportSize: { x: rect.width, y: rect.height },
      screenToWorld: (pt) => this.viewport.screenToWorld(pt),
      data: this.data,
    });
  }

  /**
   * 绘制地层深度标尺网格系统 (Depth Grid Ruler)。
   *
   * 未完成两点标定时整段不画：没有标定就没有"深度"这回事，画一组 0/50/100
   * 的假刻度会让人以为深度轴已经生效（旧实现正是拿 ROI 边界冒充刻度）。
   */
  /**
   * 深度网格：实现见 canvas/depthGrid.ts（纯绘制，只读标定 / ROI / 列）。
   *
   * 这里只做适配：private 状态打包成 env，阶段门控在 render 的 showsDepthGrid 已判过。
   */
  private drawDepthGrid(ctx: CanvasRenderingContext2D, isLight: boolean): boolean {
    return drawDepthGridOverlay({
      ctx,
      isLight,
      calibration: this.data.calibration,
      roi: this.data.roi,
      columns: this.data.columns,
      scale: this.viewport.scale,
      hoveredDepthHorizon: this.pointer.depthHorizon,
      hoveringRulerBadge: this.pointer.rulerBadge,
    });
  }

  /**
   * 绘制取数区域 (ROI) 矩形与 8 个手柄。
   *
   * 标签只报像素范围 —— 这个框不代表任何深度值。深度轴由 S4 的两点标定决定，
   * 由 drawYAxisCalibration 单独呈现。
   */
  /** ROI 叠层：实现见 canvas/roiOverlay.ts（手柄屏幕像素恒定）。 */
  private drawRoiOverlay(ctx: CanvasRenderingContext2D, isLight: boolean): void {
    const roiStrat = this.toolStrategies.get('roi') as RoiToolStrategy | undefined;
    drawRoiOverlayIntoContext({
      ctx,
      isLight,
      roi: this.data.roi,
      scale: this.viewport.scale,
      isRoiMode: this.toolModeManager.getMode() === 'roi',
      // 画手柄与命中手柄同一判据：画了就一定点得到（canHitRoiHandle 即此语义）。
      showHandles: canHitRoiHandle(this.workflowStage),
      handleSizeScreen: this.ROI_HANDLE_SIZE_SCREEN,
      hoveredHandle: this.pointer.roiHandle,
      draggingHandle: roiStrat?.getDraggingHandle() ?? null,
    });
  }

  /**
   * 选列模式：给已选列整列盖一层高亮（含上方标签区，便于在标签区也能看出选中）。
   * 画布叠色豁免主题门禁（`docs/UI_DESIGN_SYSTEM.md`），但颜色仍取自强调色的同色系。
   */
  private drawColumnPickOverlay(ctx: CanvasRenderingContext2D): void {
    if (!columnPick.active || columnPick.ids.length === 0) return;
    const roi = this.data.roi;
    // **世界坐标**：本方法在 `applyTransform` 之后被调用（ctx 已带 world→screen 变换），
    // 再调 `viewport.worldToScreen()` 会把变换应用第二次 —— 实测后果是选中列的高亮框
    // 缩小成一小块并偏到左上（用户截图里的「红框里的蓝色矩形」就是这样来的）。
    // 用**屏幕坐标**画，并显式把变换复位：本方法在渲染管线末尾，之前若干叠加层各自
    // save/restore，靠"当前 ctx 还带着 world→screen"这个假设画过一次，结果是整块高亮
    // 只露出 1/21（用户截图里那块浮在空中的蓝矩形）。这里不再依赖管线状态。
    const canvas = this.canvas;
    const k = canvas && canvas.clientWidth > 0 ? canvas.width / canvas.clientWidth : 1;
    const yTop = this.viewport.worldToScreen({ x: 0, y: roi.yMin - 40 }).y;
    const yBot = this.viewport.worldToScreen({ x: 0, y: roi.yMax }).y;
    const top = Math.min(yTop, yBot) * k;
    const h = Math.max(1, Math.abs(yBot - yTop) * k);

    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = 'rgba(56, 189, 248, 0.20)';
    ctx.strokeStyle = 'rgba(56, 189, 248, 0.85)';
    ctx.lineWidth = 1.5 * k;
    for (const col of this.data.columns) {
      if (!columnPick.ids.includes(col.id)) continue;
      const x0 = this.viewport.worldToScreen({ x: col.startX, y: 0 }).x * k;
      const x1 = this.viewport.worldToScreen({ x: col.endX, y: 0 }).x * k;
      const left = Math.min(x0, x1);
      const w = Math.max(2, Math.abs(x1 - x0));
      ctx.fillRect(left, top, w, h);
      ctx.strokeRect(left, top, w, h);
    }
    ctx.restore();
  }

  /**
   * 列边界与刻度：实现见 canvas/columnBoundaries.ts（纯绘制，只读数据 + 画 ctx）。
   *
   * 这里只把 private 交互态（hover / 拖拽中的边界）打包成 env 传出去；
   * 纯函数不再反向窥探 toolStrategies。
   */
  private drawColumnBoundaries(ctx: CanvasRenderingContext2D, isLight: boolean): void {
    const selectStrategy = this.toolStrategies.get('select') as SelectToolStrategy | undefined;
    drawColumnBoundariesOverlay({
      ctx,
      isLight,
      columns: this.data.columns,
      roi: this.data.roi,
      rois: this.data.rois,
      imageHeight: this.data.imageHeight || 12000,
      scale: this.viewport.scale,
      activeTaxaId: this.data.activeTaxaId ?? null,
      hovered: this.pointer.boundary,
      dragging: selectStrategy?.getDraggingBoundary() ?? null,
      workflowStage: this.workflowStage,
      showTicks: this.viewport.showTicks,
    });
  }

  /** 花粉曲线：实现见 canvas/pollenCurves.ts（只读 columns / activeTaxaId / scale）。 */
  private drawPollenCurves(ctx: CanvasRenderingContext2D): void {
    if (!this.viewport.showPollenCurves) return;
    drawPollenCurvesOverlay({
      ctx,
      scale: this.viewport.scale,
      columns: this.data.columns,
      activeTaxaId: this.data.activeTaxaId ?? null,
      // 组参数统一走这里：`axis_stroke_px` 决定 0 点（面积/柱条的左边界），
      // `plot_type` 决定形态（组是单一事实源，不传就只能退回列上的旧快照）。
      groupOfColumn: (col) => this.groupOfColumn(col),
    });
  }

  /** 控制锚点：实现见 canvas/pollenCurves.ts（拖拽态在此取，纯函数不碰工具策略）。 */
  private drawAnchors(ctx: CanvasRenderingContext2D): void {
    const selectStrategy = this.toolStrategies.get('select') as SelectToolStrategy | undefined;
    const addPointStrategy = this.toolStrategies.get('addPoint') as AddPointToolStrategy | undefined;
    const dragAnchor =
      selectStrategy?.getDraggingAnchor() ?? addPointStrategy?.getDraggingAnchor() ?? null;
    drawAnchorsOverlay({
      ctx,
      scale: this.viewport.scale,
      activeColumn: this.getActiveColumn() ?? null,
      hoveredPointId: this.pointer.anchor?.pointId ?? null,
      draggingPointId: dragAnchor?.pointId ?? null,
      selectedPointIds: new Set(this.selectedPointIds),
    });
  }

  public setWorkflowStage(stage: number): void {
    // 换步之前先把待提交的微调落库（切步后 this.data 会被刷新覆盖）。
    if (this.workflowStage !== stage) void this.flushPendingGeometryEdits();
    const stageChanged = this.workflowStage !== stage;
    this.workflowStage = stage;
    this.updateEmptyStateVisibility();
    this.updateFloatingToolbarForStage(stage);
    // 进入某一步时激活该步的默认主画布工具（`getAllowedTools` 的首位，
    // 与旧的 LOAD→pan / ROI→roi / Y_CALIB→ycalib 三个特例逐一对应）。
    //
    // 两个约束，缺一个就会退回历史投诉的样子：
    // ① 必须走 `setToolMode()`，不能直接 `toolModeManager.setMode()`——后者只改内部
    //    状态，跳过 active-mode 高亮与页脚「模式:」的同步，于是工具条高亮/页脚卡在
    //    上一个工具上（"工具条缺了微调(S)"、"模式不对"的真身之一）。
    // ② 只在**真的换了步**时才重置。`updateWorkflowBar()` 会被数据刷新反复调用，
    //    无条件重置会在用户干活时把工具抢走。
    const allowed = this.getAllowedTools(stage);
    if (stageChanged || !allowed.includes(this.toolModeManager.getMode())) {
      this.setToolMode(allowed[0] || 'pan');
    } else {
      // 模式不用切，但展示仍要重刷：浮动条与页脚的初值都是写死的 HTML，
      // 冷启动时当前工具恰好等于该步默认工具，就会「高亮在 A、页脚写 B」。
      this.syncToolModeUi(this.toolModeManager.getMode());
    }
    this.updateCursor();
    this.requestRender();
  }

  /**
   * 重置全部 (Reset All)：清空当前图谱上的全部操作 —— 分列、控制点、刻度钉、
   * 取数区域、Y 轴标定与线掩膜修正，仅保留底图本身，使用户可从 S1 重新开始。
   * 注意：本方法只复位"数据内容"，不卸载底图，可被「重置」按钮与新建项目流程复用。
   */
  public resetAllOperations(): void {
    const w = this.data.imageWidth || 1600;
    const h = this.data.imageHeight || 1000;

    // 1. 清空全部属种列、控制点与选中态
    this.data.columns = [];
    this.data.activeTaxaId = '';
    this.data.selectedEntity = null;

    // 2. 取数区域回到几何建议值；Y 轴标定如实清空为"未标定"。
    //    旧实现顺手写死 depthTopValue=0/depthBottomValue=100 并置 isCalibrated=true，
    //    等于凭空声明了一把并不存在的深度尺。
    this.data.roi = {
      xMin: Math.round(w * 0.12),
      xMax: Math.round(w * 0.94),
      yMin: Math.round(h * 0.18),
      yMax: Math.round(h * 0.88),
    };
    this.data.calibration = {
      isCalibrated: false,
      top_px: null,
      top_cm: null,
      bottom_px: null,
      bottom_cm: null,
      unit: 'cm',
      depthInterval: 2,
      depthGridEnabled: false,
    };
    this.data.line_strokes = [];

    // 3. 复位所有悬停 / 拖拽 / 平移交互状态，防止残留手势锁死
    this.pointer.anchor = null;
    this.pointer.boundary = null;
    this.pointer.roiHandle = null;
    this.pointer.depthHorizon = null;
    this.pointer.rulerBadge = false;
    this.isPanning = false;
    this.isMouseDown = false;
    this.yCalibMarks = [];

    // 4. 视图滤镜回归原图，工具模式回归微调 (S)
    this.viewport.imageMode = 'normal';
    this.viewport.showBinaryOverlay = false;
    this.setLineOverlay(null);
    this.setToolMode('select');

    // 5. 清空撤销历史栈（基线同步记录 ROI 与空标定），回到 S1 并重新居中
    this.history.reset([], '', this.data.calibration, this.data.roi);
    this.workflowStage = STAGE.LOAD;
    this.updateEmptyStateVisibility();
    this.updateFloatingToolbarForStage(STAGE.LOAD);
    this.updateCursor();
    this.fitToScreen();
    this.requestRender();

    this.callbacks.onFilterChange?.(this.viewport.imageMode, this.viewport.showBinaryOverlay);
    this.callbacks.onTaxaChange?.('');
    this.callbacks.onDataChange?.();
  }

  /**
   * 工作流阶段 → 允许激活的工具集（唯一事实源 / Single Source of Truth）。
   * 浮动工具条置灰、键盘模式切换守卫、鼠标编辑路径三处必须全部走本表，禁止各写一份。
   *
   *   S0–S1 加载   ：仅平移（截图与检查图谱形态）
   *   S2    ROI    ：框选数据有效区 + 线掩膜人工修正
   *   S3–S4 分列/标尺：可重新调整 ROI、加列、删列、选择、平移、线掩膜修正；S4 起可做 Y 轴标定
   *   S5–S7 拐点及以后：开放全部编辑能力（含加点）
   */
  /**
   * 8 步工作流阶段门禁：
   *   Step 1    载入：仅平移
   *   Step 2    ROI ：框选数据有效区 + 平移
   *   Step 3    Y标定：Y轴两点标定 + 平移
   *   Step 4    清理：选择/微调候选几何 + 线掩膜修正 + 平移
   *   Step 5    分列：加列、删列、选择、平移
   *   Step 6    标定列：选择、加列、删列、平移
   *   Step 7-8  拐点与采样/校验：开放全部编辑能力（加点等）
   */
  public getAllowedTools(stage: number = this.workflowStage): ToolMode[] {
    if (stage <= STAGE.LOAD) return ['pan'];
    if (stage === STAGE.ROI) return ['roi', 'pan'];
    if (stage === STAGE.Y_CALIB) return ['ycalib', 'pan'];
    // 步骤 4 必须同时给出「微调/选择 (S)」：候选几何要在画布上点选、整体拖动、
    // 拖端点改范围，全靠 select 模式；只给 linefix 会表现为「工具栏缺了微调(S)」。
    // select 放首位 = 进入步骤 4 的默认工具；画笔(修线 K)是局部修补的备用工具，
    // 不该抢默认。新建几何走 drawLineH/drawLineV，由侧栏按钮触发，不占按钮位。
    if (stage === STAGE.CLEANUP) return ['select', 'measure', 'linefix', 'pan'];
    if (stage === STAGE.SPLIT) return ['addCol', 'eraser', 'select', 'pan'];
    // pickTick：步骤 6 的组级标定要能点选画布上的刻度齿。select 仍放首位（默认工具）。
    if (stage === STAGE.CALIBRATE_COLUMNS)
      return ['select', 'pickTick', 'addCol', 'eraser', 'pan'];
    return ['select', 'addPoint', 'eraser', 'pan'];
  }

  /** 当前阶段是否允许该工具 */
  public isToolAllowed(mode: ToolMode, stage: number = this.workflowStage): boolean {
    return this.getAllowedTools(stage).includes(mode);
  }

  /** 各工具被阶段门禁拦下时的提示文案 */
  private static readonly TOOL_STAGE_HINT: Partial<Record<ToolMode, string>> = {
    roi: '提示: ROI 框选在步骤 2 (ROI) 启用',
    addCol: '提示: 添加属种列在步骤 4 (分列) 启用',
    addPoint: '提示: 控制点编辑在步骤 7 (拐点与采样) 启用',
    eraser: '提示: 删除操作在步骤 4 起启用',
    ycalib: '提示: Y 轴两点标定在步骤 3 (Y标定) 启用',
    measure: '提示: 测量尺在步骤 5 (去线清理) 启用',
    linefix: '提示: 线掩膜人工修正在步骤 5 (清理) 启用',
    pickTick: '提示: 点选刻度齿在步骤 6 (列标定) 启用',
  };

  /** 统一门禁：不允许时给出阶段提示并返回 false，允许时返回 true */
  private guardTool(mode: ToolMode): boolean {
    if (this.isToolAllowed(mode)) return true;
    const hint = GeologyCanvas.TOOL_STAGE_HINT[mode];
    if (hint) this.notifyNotice(hint);
    return false;
  }

  private updateFloatingToolbarForStage(stage: number): void {
    if (!this.floatingToolbar) return;
    // 图例从步骤 6 起才显示：那一步才开始画基线 / 端点 2 两条竖线。
    // 列边界线从**分列（步骤 5）**起就画（drawColumnBoundaries 无 stage 门槛），
    // 图例若只在 6 起显示，就会出现「step 5 有彩色线但没有图例」——图例必须同步。
    this.canvasLegend?.classList.toggle('is-visible', stage >= STAGE.SPLIT);
    // 步骤 6 专属提示（拖绿线 = 改本列 / 组参数 = 改整组）只在这一步露出来。
    this.canvasLegend?.classList.toggle('is-step6', stage === STAGE.CALIBRATE_COLUMNS);
    const allowed = this.getAllowedTools(stage);
    this.floatingToolbar.querySelectorAll('[data-fmode]').forEach((btn) => {
      const mode = btn.getAttribute('data-fmode') as ToolMode;
      const btnEl = btn as HTMLButtonElement;
      const isAllowed = allowed.includes(mode);
      // 浮动工具条只显示当前步骤可用的工具，不把无关按钮长期置灰
      btnEl.style.display = isAllowed ? '' : 'none';
      btnEl.style.opacity = '1';
      btnEl.style.pointerEvents = 'auto';
    });
  }

  private drawGhostingOverlay(ctx: CanvasRenderingContext2D): void {
    if (!this.viewport.showGhosting) return;
    const scale = this.viewport.scale;
    ctx.save();

    this.data.columns.forEach((col) => {
      if (!col.visible || col.controlPoints.length === 0) return;
      const sorted = [...col.controlPoints].sort((a, b) => a.y - b.y);
      // 组级 `plot_type` 是单一事实源，列上那份只是显式覆盖（见 `core/plotType.ts`）。
      const pType = resolvePlotType(col, this.groupOfColumn(col));

      if (pType === 'area') {
        // 幽灵叠加也是「从基线起填充」：基线必须是 0 点（绿线），不是列左缘。
        const zero = zeroSpanOfColumn(col, this.groupOfColumn(col));
        if (!zero) return;
        const areaPath = SplineInterpolator.buildAreaPath(sorted, zero.x);
        ctx.fillStyle = tokens.color.ghost.overlayFill;
        ctx.fill(areaPath);

        const curvePath = SplineInterpolator.buildPath(sorted);
        ctx.strokeStyle = tokens.color.ghost.overlayStroke;
        ctx.lineWidth = 1.6 / scale;
        ctx.setLineDash([4 / scale, 3 / scale]);
        ctx.stroke(curvePath);
      }
    });

    ctx.restore();
  }

  /** 修正笔刷模式：erase = 擦掉误标，restore = 补回漏标。 */
  public setLineFixMode(mode: 'erase' | 'restore'): void {
    this.lineFixMode = mode;
    this.requestRender();
  }

  public setLineFixBrushRadius(radiusScreen: number): void {
    const strat = this.toolStrategies.get('linefix') as LineFixToolStrategy | undefined;
    strat?.setBrushRadiusScreen(radiusScreen);
    this.requestRender();
  }

  public getLineFixBrushRadius(): number {
    const strat = this.toolStrategies.get('linefix') as LineFixToolStrategy | undefined;
    return strat?.brushRadiusScreen ?? 12;
  }

  // ===================== Step 4：geometry 画布编辑 =====================

  /** 当前选中的 geometry id（未选中为 null）。 */
  public getSelectedGeometryId(): string | null {
    return this.selectedGeometryId;
  }

  /** 选中/取消选中一条 geometry；选中态由叠加层画成白色描边 + 端点手柄。 */
  public setSelectedGeometryId(id: string | null): void {
    if (this.selectedGeometryId === id) return;
    this.selectedGeometryId = id;
    // 叠加层通过 data 读取选中态（纯前端交互状态，不属于后端契约）。
    this.data.cleanup_selected_id = id;
    this.requestRender();
    this.callbacks.onGeometrySelected?.(id);
  }

  /**
   * 删除当前选中的 Step 4 geometry（Delete/Backspace 与步骤 4 的 D 键共用）。
   *
   * 顺序很关键：先 `setSelectedGeometryId(null)` 再回调删除。前者会立刻通知
   * 侧栏重绘取消高亮，后者异步刷新清单把那一行移除；反过来的话，删完几何后
   * 侧栏那一行还会亮着（选中 id 指向一个已不存在的几何）。
   */
  private async deleteSelectedGeometry(): Promise<void> {
    const id = this.selectedGeometryId;
    if (!id) return;
    // 必须先 await 微调落库再删：同步发起的话两个 RPC 同时在途，删除可能先落地，
    // 随后到达的 upsert 会把这条几何重新写回来。
    await this.flushPendingGeometryEdits();
    this.setSelectedGeometryId(null);
    this.callbacks.onGeometryDelete?.(id);
    this.requestRender();
  }

  /** 当前是否处于"拖拽新建 geometry"模式。 */
  public getGeometryCreateAxis(): 'h' | 'v' | null {
    const mode = this.toolModeManager.getMode();
    if (mode === 'drawLineH') return 'h';
    if (mode === 'drawLineV') return 'v';
    return null;
  }

  /** 命中测试：几何体 id 与抓取的手柄（实现见 canvas/geometryHitTest.ts）。仅在步骤 4 允许。 */
  private findHitGeometry(worldPt: Point2D): GeometryHit | null {
    if (!showsCleanupOverlay(this.workflowStage)) return null;
    return findHitGeometryAt({
      worldPt,
      invScale: 1 / (this.viewport.scale || 1),
      padScreen: this.GEOMETRY_HIT_PAD_SCREEN,
      handleSizeScreen: this.GEOMETRY_HANDLE_SIZE_SCREEN,
      selectedId: this.selectedGeometryId,
      candidates: (this.data.line_candidates || []) as GeometryCandidate[],
    });
  }

  /** 拖拽新建 geometry 时的实时预览（世界坐标，跟随鼠标）。 */
  /** 提交一条 geometry 变更给后端（松手时调用，避免拖拽期间刷屏 RPC）。 */
  private commitGeometry(
    id: string | null,
    axis: 'h' | 'v',
    rect: { x0: number; y0: number; x1: number; y1: number }
  ): void {
    this.callbacks.onGeometryCommit?.(id, axis, rect);
  }
}
