import type { Point2D } from '../types/pollen';

export type ImageDisplayMode = 'normal' | 'invert' | 'contrast' | 'binary';

export class Viewport {
  // 视口变换参数 (World to Screen: screenX = worldPt.x * scale + panX; screenY = worldPt.y * scale + panY)
  public scale: number = 1.0;
  public panX: number = 0;
  public panY: number = 0;
  public dpr: number = 1.0;

  public minScale: number = 0.1;  // 10%
  public maxScale: number = 10.0; // 1000%

  /**
   * 当前取景是否仍等于「适应屏幕」算出来的那一套（此后没有任何手动缩放/平移）。
   *
   * 唯一消费者是 `GeologyCanvas.handleResize()`：容器尺寸变了要不要自动重新适配，
   * 取决于用户有没有动手调过视口。判据写在本类内部而非画面层，是因为本类是全部
   * 视口写入的唯一入口（画面层只读 scale/panX，见 `grep viewport.scale`），
   * 散在调用点上必然漏掉某条缩放路径。
   */
  public fittedToScreen: boolean = false;

  // 图像高保真滤镜与透视遮罩模式
  public imageMode: ImageDisplayMode = 'normal';
  public showBinaryOverlay: boolean = false; // B 键快速透视遮罩
  public showGhosting: boolean = false;       // 原位逆向重叠质检覆盖层 (Ghosting)（默认关闭，避免与真实轮廓线混淆）
  public showTicks: boolean = true;           // 步骤 6+ 蓝色单位刻度外推竖线显示开关
  public showSamples: boolean = true;         // 步骤 7 & 8 采样层位水平线显示开关
  public showPollenCurves: boolean = true;    // 步骤 7 & 8 拟合曲线/柱条填充显示开关（关闭时保留拐点圆点）
  public showCleanupFill: boolean = true;     // 步骤 5 干扰线检测块填充显示开关
  public binaryThreshold: number = 138;      // 墨迹灰度阈值

  private scaleListeners = new Set<(scale: number) => void>();

  constructor() {
    this.updateDpr();
  }

  public subscribeScale(listener: (scale: number) => void): () => void {
    this.scaleListeners.add(listener);
    return () => {
      this.scaleListeners.delete(listener);
    };
  }

  private notifyScaleChange(): void {
    for (const listener of this.scaleListeners) {
      listener(this.scale);
    }
  }

  public updateDpr(): void {
    this.dpr = window.devicePixelRatio || 1;
  }

  /**
   * 循环切换底图渲染模式: normal -> invert -> contrast -> binary -> normal
   */
  public cycleImageMode(): ImageDisplayMode {
    const modes: ImageDisplayMode[] = ['normal', 'invert', 'contrast', 'binary'];
    const curIdx = modes.indexOf(this.imageMode);
    this.imageMode = modes[(curIdx + 1) % modes.length];
    return this.imageMode;
  }

  /**
   * 切换 B 键二值化墨迹叠加透视
   */
  public toggleBinaryOverlay(): boolean {
    this.showBinaryOverlay = !this.showBinaryOverlay;
    return this.showBinaryOverlay;
  }

  /**
   * 切换步骤 6+ 单位刻度线显示
   */
  public toggleTicks(): boolean {
    this.showTicks = !this.showTicks;
    return this.showTicks;
  }

  /**
   * 切换步骤 5 干扰线检测块半透明填充显示
   */
  public toggleCleanupFill(): boolean {
    this.showCleanupFill = !this.showCleanupFill;
    return this.showCleanupFill;
  }

  /**
   * 切换步骤 7+ 采样层位线显示
   */
  public toggleSamples(): boolean {
    this.showSamples = !this.showSamples;
    return this.showSamples;
  }

  /**
   * 切换步骤 7+ 拟合曲线/柱条填充显示（保留拐点圆点）
   */
  public togglePollenCurves(): boolean {
    this.showPollenCurves = !this.showPollenCurves;
    return this.showPollenCurves;
  }

  /**
   * 将屏幕坐标（以 Canvas 左上角为原点的 CSS 像素）转换为世界（图谱图像）真实坐标
   */
  public screenToWorld(screenPt: Point2D): Point2D {
    return {
      x: (screenPt.x - this.panX) / this.scale,
      y: (screenPt.y - this.panY) / this.scale,
    };
  }

  /**
   * 将世界坐标转换为屏幕 CSS 像素坐标
   */
  public worldToScreen(worldPt: Point2D): Point2D {
    return {
      x: worldPt.x * this.scale + this.panX,
      y: worldPt.y * this.scale + this.panY,
    };
  }

  /**
   * 平移视口
   */
  public panBy(deltaScreenX: number, deltaScreenY: number): void {
    this.panX += deltaScreenX;
    this.panY += deltaScreenY;
    if (deltaScreenX !== 0 || deltaScreenY !== 0) this.fittedToScreen = false;
  }

  /**
   * 以某个屏幕点为锚点进行缩放（常用于鼠标滚轮）
   */
  public zoomAt(screenPt: Point2D, zoomFactor: number): void {
    const oldScale = this.scale;
    const newScale = Math.min(Math.max(oldScale * zoomFactor, this.minScale), this.maxScale);

    if (newScale === oldScale) return;

    const worldPt = this.screenToWorld(screenPt);
    this.scale = newScale;
    this.panX = screenPt.x - worldPt.x * newScale;
    this.panY = screenPt.y - worldPt.y * newScale;
    this.fittedToScreen = false;
    this.notifyScaleChange();
  }

  /**
   * 按照地学规范的阶梯步长进行缩放:
   * 100% 以下: +10%
   * 100% ~ 400%: +25%
   * 400% 以上: +100%
   * 支持 Ctrl+滚轮 加速缩放
   */
  public zoomStepAt(screenPt: Point2D, zoomIn: boolean, accelerated: boolean = false): void {
    const oldScale = this.scale;
    let delta = 0.10;
    if (oldScale < 1.0) {
      delta = 0.10;
    } else if (oldScale < 4.0) {
      delta = 0.25;
    } else {
      delta = 1.00;
    }

    if (accelerated) {
      delta *= 2;
    }

    let newScale = zoomIn ? oldScale + delta : oldScale - delta;
    newScale = Math.round(newScale * 100) / 100;
    newScale = Math.min(Math.max(newScale, this.minScale), this.maxScale);

    if (newScale === oldScale) return;

    const worldPt = this.screenToWorld(screenPt);
    this.scale = newScale;
    this.panX = screenPt.x - worldPt.x * newScale;
    this.panY = screenPt.y - worldPt.y * newScale;
    this.fittedToScreen = false;
    this.notifyScaleChange();
  }

  /**
   * 将整幅图谱适中并完全居中适应屏幕
   */
  public fitToScreen(canvasW: number, canvasH: number, imageW: number, imageH: number, padding: number = 40): void {
    if (imageW <= 0 || imageH <= 0 || canvasW <= 0 || canvasH <= 0) return;

    const availableW = Math.max(10, canvasW - padding * 2);
    const availableH = Math.max(10, canvasH - padding * 2);

    const scaleW = availableW / imageW;
    const scaleH = availableH / imageH;
    const oldScale = this.scale;
    this.scale = Math.min(scaleW, scaleH, 1.5);

    this.panX = (canvasW - imageW * this.scale) / 2;
    this.panY = (canvasH - imageH * this.scale) / 2;
    this.fittedToScreen = true;
    if (this.scale !== oldScale) this.notifyScaleChange();
  }

  /**
   * 重置缩放到 100% 原始尺寸并在当前中心居中
   */
  public reset100(canvasW: number, canvasH: number, imageW: number, imageH: number): void {
    const oldScale = this.scale;
    this.scale = 1.0;
    this.panX = (canvasW - imageW) / 2;
    this.panY = (canvasH - imageH) / 2;
    // 1:1 是用户显式要求的取景，不是「适应屏幕」，容器再变也不该被悄悄改回适配值。
    this.fittedToScreen = false;
    if (this.scale !== oldScale) this.notifyScaleChange();
  }

  /**
   * 将某个世界坐标点（如 ROI 顶点）定位到屏幕中心，并缩放到指定目标比例。
   */
  public focusWorldPoint(
    worldPt: Point2D,
    canvasW: number,
    canvasH: number,
    targetScale: number = 2.0
  ): void {
    if (canvasW <= 0 || canvasH <= 0) return;
    const oldScale = this.scale;
    const newScale = Math.min(Math.max(targetScale, this.minScale), this.maxScale);
    this.scale = newScale;
    this.panX = canvasW / 2 - worldPt.x * newScale;
    this.panY = canvasH / 2 - worldPt.y * newScale;
    this.fittedToScreen = false;
    if (this.scale !== oldScale) this.notifyScaleChange();
  }

  /**
   * 应用变换矩阵到 CanvasRenderingContext2D (已包含 DPR 处理)
   */
  public applyTransform(ctx: CanvasRenderingContext2D): void {
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.translate(this.panX, this.panY);
    ctx.scale(this.scale, this.scale);
  }
}
