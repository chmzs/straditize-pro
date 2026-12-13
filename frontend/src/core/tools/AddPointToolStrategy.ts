import { ControlPoint, Point2D, ToolMode } from '../../types/pollen';
import { AddPointCommand } from '../Commands';
import { CoordinateSystem } from '../CoordinateSystem';
import { ToolContext, ToolStrategy } from './ToolStrategy';
import { roundPx } from '../axisStroke.ts';

export class AddPointToolStrategy implements ToolStrategy {
  public readonly mode: ToolMode = 'addPoint';

  private draggingAnchor: { taxaId: string; pointId: string } | null = null;

  public getDraggingAnchor(): { taxaId: string; pointId: string } | null {
    return this.draggingAnchor;
  }

  public onMouseDown(
    e: MouseEvent,
    _screenPt: Point2D,
    worldPt: Point2D,
    ctx: ToolContext
  ): boolean {
    if (e.button !== 0) return false;
    if (!ctx.isToolAllowed('addPoint')) return false;

    const activeCol = ctx.getActiveColumn();
    if (!activeCol) {
      ctx.notifyNotice('请先在画布上选中一列再按 A 加点');
      return true;
    }
    if (activeCol.isLocked) {
      ctx.notifyNotice(`列 [${activeCol.name}] 已锁定，请先解锁再添加控制点`);
      return true;
    }
    if (!ctx.isWithinDiagramBounds(worldPt)) {
      ctx.notifyNotice('请在图表区域内点击以添加控制点');
      return true;
    }
    {
      let targetY = roundPx(worldPt.y);

      // 磁力吸附到标准层位高度（仅在已完成 Y 轴标定时才有层位可言）
      const calib = CoordinateSystem.calibrationBounds(ctx.data.calibration);
      if (ctx.hoveredDepthHorizon !== null && calib) {
        const depthFraction =
          (ctx.hoveredDepthHorizon - calib.topValue) /
          (calib.bottomValue - calib.topValue || 1);
        const horizonY = roundPx(calib.topPx + depthFraction * (calib.bottomPx - calib.topPx));
        if (Math.abs(worldPt.y - horizonY) <= 10 / ctx.viewport.scale) {
          targetY = horizonY;
        }
      }

      const newPoint: ControlPoint = {
        id: `pt_${Date.now()}_${Math.random().toString(36).substring(2, 6)}`,
        x: roundPx(worldPt.x),
        y: targetY,
        type: 'manual',
        isManual: true,
        createdAt: Date.now(),
      };

      ctx.recordControlPointsBeforeEdit?.(activeCol.id);
      const cmd = new AddPointCommand(activeCol.id, newPoint, activeCol.name);
      cmd.execute(ctx.data);

      this.draggingAnchor = {
        taxaId: activeCol.id,
        pointId: newPoint.id,
      };
      ctx.data.selectedEntity = { type: 'point', colId: activeCol.id, pointId: newPoint.id };

      ctx.requestRender();
      ctx.notifyNotice(`已在 ${activeCol.name} 添加控制点 (y=${targetY} px)`);
      ctx.callbacks.onDataChange?.();
      return true;
    }
  }

  public onMouseMove(
    _e: MouseEvent,
    _screenPt: Point2D,
    worldPt: Point2D,
    _delta: { x: number; y: number },
    ctx: ToolContext
  ): boolean {
    if (this.draggingAnchor) {
      const col = ctx.data.columns.find((c) => c.id === this.draggingAnchor!.taxaId);
      if (col) {
        const pt = col.controlPoints.find((p) => p.id === this.draggingAnchor!.pointId);
        if (pt) {
          pt.x = roundPx(worldPt.x);
          pt.y = roundPx(worldPt.y);
          pt.isManual = true;
          col.controlPoints.sort((a, b) => a.y - b.y);
          ctx.requestRender();
        }
      }
      return true;
    }
    return false;
  }

  public onMouseUp(
    _e: MouseEvent,
    _screenPt: Point2D,
    _worldPt: Point2D,
    ctx: ToolContext
  ): boolean {
    if (this.draggingAnchor) {
      const col = ctx.data.columns.find((c) => c.id === this.draggingAnchor!.taxaId);
      if (col) {
        ctx.commitControlPoints(col.id);
        ctx.callbacks.onDataChange?.();
      }
      this.draggingAnchor = null;
      return true;
    }

    this.draggingAnchor = null;
    return false;
  }

  public onMouseLeave(_e: MouseEvent, _ctx: ToolContext): void {
    this.draggingAnchor = null;
  }

  public getCursor(_ctx: ToolContext): string {
    return 'crosshair';
  }
}
