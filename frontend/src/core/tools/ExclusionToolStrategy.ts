import type { Point2D, ToolMode } from '../../types/pollen';
import type { ToolContext, ToolStrategy } from './ToolStrategy';

export class ExclusionToolStrategy implements ToolStrategy {
  public readonly mode: ToolMode = 'exclusion';

  private dragRect: {
    startWorld: Point2D;
    endWorld: Point2D;
  } | null = null;

  public hasActiveDrag(): boolean {
    return this.dragRect !== null;
  }

  public onDeactivate(_ctx: ToolContext): void {
    this.dragRect = null;
  }

  public onMouseDown(
    e: MouseEvent,
    _screenPt: Point2D,
    worldPt: Point2D,
    ctx: ToolContext
  ): boolean {
    if (e.button !== 0) return false;
    this.dragRect = {
      startWorld: worldPt,
      endWorld: worldPt,
    };
    ctx.requestRender();
    return true;
  }

  public onMouseMove(
    _e: MouseEvent,
    _screenPt: Point2D,
    worldPt: Point2D,
    _delta: { x: number; y: number },
    ctx: ToolContext
  ): boolean {
    if (!this.dragRect) return false;
    this.dragRect.endWorld = worldPt;
    ctx.requestRender();
    return true;
  }

  public onMouseUp(
    _e: MouseEvent,
    _screenPt: Point2D,
    _worldPt: Point2D,
    ctx: ToolContext
  ): boolean {
    if (!this.dragRect) return false;
    const drag = this.dragRect;
    this.dragRect = null;

    const maxW = ctx.data.imageWidth || 8000;
    const maxH = ctx.data.imageHeight || 12000;
    const x0 = Math.max(0, Math.min(maxW, Math.round(Math.min(drag.startWorld.x, drag.endWorld.x))));
    const x1 = Math.max(0, Math.min(maxW, Math.round(Math.max(drag.startWorld.x, drag.endWorld.x))));
    const y0 = Math.max(0, Math.min(maxH, Math.round(Math.min(drag.startWorld.y, drag.endWorld.y))));
    const y1 = Math.max(0, Math.min(maxH, Math.round(Math.max(drag.startWorld.y, drag.endWorld.y))));

    const movedScreen = Math.hypot(x1 - x0, y1 - y0) * (ctx.viewport.scale || 1);
    if (movedScreen >= 6 && x1 - x0 >= 2 && y1 - y0 >= 2) {
      ctx.commitExclusionRect({ x0, y0, x1, y1 });
    } else {
      ctx.notifyNotice('拖拽距离太短，未划定排除区。请在图上按住左键拖出矩形。');
    }
    ctx.requestRender();
    return true;
  }

  public onMouseLeave(_e: MouseEvent, _ctx: ToolContext): void {
    this.dragRect = null;
  }

  public getCursor(_ctx: ToolContext): string {
    return 'crosshair';
  }

  public renderOverlay(ctx: CanvasRenderingContext2D, toolCtx: ToolContext): void {
    const drag = this.dragRect;
    if (!drag) return;
    const inv = 1 / (toolCtx.viewport.scale || 1);
    const x0 = Math.min(drag.startWorld.x, drag.endWorld.x);
    const x1 = Math.max(drag.startWorld.x, drag.endWorld.x);
    const y0 = Math.min(drag.startWorld.y, drag.endWorld.y);
    const y1 = Math.max(drag.startWorld.y, drag.endWorld.y);

    ctx.save();
    ctx.fillStyle = 'rgba(156, 163, 175, 0.35)';
    ctx.strokeStyle = 'rgba(107, 114, 128, 0.95)';
    ctx.lineWidth = 1.5 * inv;
    ctx.setLineDash([6 * inv, 4 * inv]);
    ctx.fillRect(x0, y0, Math.max(x1 - x0, inv), Math.max(y1 - y0, inv));
    ctx.strokeRect(x0, y0, Math.max(x1 - x0, inv), Math.max(y1 - y0, inv));
    ctx.restore();
  }
}
