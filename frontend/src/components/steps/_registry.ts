import { DiagramData } from '../../types/pollen';

export interface StepContext {
  onDataChange: () => void;
  onAdvanceWorkflowStage?: (stage: number) => void;
  /** 打开 OCR 复核模态。步骤 5 面板的【自动识别属种名】按钮用它。 */
  onOpenOcrReviewModal?: () => void;
  /** 步骤 6：两点式 X 轴（列标度）标定。像素取自列几何，用户只填两个读数。
   *  传原始字符串而非已解析数字：解析与报错统一在 main.ts（唯一错误出口）。 */
  onCalibrateXTicks?: (
    colIndex: number,
    val1Raw: string,
    val2Raw: string,
    measuredEndPx?: number | null
  ) => void;
  /** 步骤 6：清空该列的 X 标度，回到「未标定」。 */
  onClearXTicks?: (colIndex: number) => void;
  /** 步骤 6：清空全部列的 X 标度。 */
  onClearAllXTicks?: () => Promise<void>;
  /** 步骤 4：清空并重新自动分列。 */
  onRedetectColumns?: () => Promise<void>;
  /** 步骤 4：确认应用当前列划分（同步后端并解锁 OCR 与下一步）。 */
  onConfirmSplitColumns?: () => Promise<void>;
  /** 步骤 4：清空全部属种列。 */
  onClearAllColumns?: () => Promise<void>;
  /** 步骤 3：清空 Y 轴两点标定。 */
  onClearYCalibration?: () => void;
  /** 切换画布工具模式（如切到 measure 测距工具） */
  onSetToolMode?: (mode: any) => void;
  /** 快速跳转并放大到指定的图像世界坐标点 */
  onFocusWorldPoint?: (worldPt: { x: number; y: number }, targetScale?: number) => void;
  /** 选中并高亮指定采样层位线并垂直居中画布 */
  onFocusSampleRow?: (rowPx: number) => void;
  /** 视口重置适应屏幕居中 */
  onFitToScreen?: () => void;
  /** 步骤 7：样本层位变更后同步画布镜像、epoch 与撤销按钮 */
  onSyncSamples?: (samples: DiagramData['samples'], samplesEpoch?: number) => void;
  /** 步骤 6：进入画布吸管取色（点击底图返回 #RRGGBB） */
  onPickGroupColor?: (onPicked: (hex: string) => void) => void;
  /** 步骤 6：透视开启时，按当前组阈值/目标色/纹理刷新预览叠层 */
  onPreviewGroupForeground?: (opts: {
    threshold?: number | null;
    target_colors?: string[] | null;
    exclude_colors?: string[] | null;
    texture_mode?: 'none' | 'remove' | 'fill' | null;
    column_indices?: number[] | null;
    onCoverage?: (items: Array<{ col_index: number; name: string; coverage: number }>) => void;
  }) => void;
  [key: string]: any;
}

export interface StepPanelModule {
  step: number;
  title?: string;
  render: (data: DiagramData) => string;
  mount: (root: HTMLElement, ctx: StepContext) => void;
}

// 自动扫描 steps 目录下的所有 *Panel.ts
const modules = import.meta.glob<StepPanelModule>('./*Panel.ts', { eager: true });

const stepRegistry = new Map<number, StepPanelModule>();

for (const path in modules) {
  const mod = modules[path];
  if (typeof mod.step === 'number' && typeof mod.render === 'function' && typeof mod.mount === 'function') {
    stepRegistry.set(mod.step, mod);
  }
}

export function getStepPanel(step: number): StepPanelModule | undefined {
  return stepRegistry.get(step);
}

export function getAllStepPanels(): StepPanelModule[] {
  return Array.from(stepRegistry.values());
}
