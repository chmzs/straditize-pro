import type { Point2D, ToolMode } from '../../types/pollen';
import { hitTestSampleHorizon } from '../../components/canvas/SampleOverlay.ts';
import { showsSampleHorizons } from '../WorkflowStage.ts';
import type { ToolContext, ToolStrategy } from './ToolStrategy';
import { roundPx } from '../axisStroke.ts';

export class SelectToolStrategy implements ToolStrategy {
  public readonly mode: ToolMode = 'select';

  private draggingAnchor: { taxaId: string; pointId: string } | null = null;
  private hasDraggedAnchor: boolean = false;
  private dragInitialPointPos: Point2D | null = null;

  private draggingBoundary: {
    taxaId: string;
    type: 'start' | 'end';
  } | null = null;
  private dragInitialColumn: { startX: number; endX: number } | null = null;

  private geometryDrag: {
    id: string;
    handle: 'move' | 'start' | 'end' | 'thick0' | 'thick1';
    startWorld: Point2D;
    startRect: { x0: number; y0: number; x1: number; y1: number };
  } | null = null;

  public getDraggingAnchor(): { taxaId: string; pointId: string } | null {
    return this.draggingAnchor;
  }

  public getDraggingBoundary(): { taxaId: string; type: 'start' | 'end' } | null {
    return this.draggingBoundary;
  }

  public onMouseDown(
    e: MouseEvent,
    screenPt: Point2D,
    worldPt: Point2D,
    ctx: ToolContext
  ): boolean {
    if (e.button !== 0) return false;

    // 0. 步骤 7/8：Alt+点击已有采样层位线 → 删除；Shift+点击 → 在图内直接插入手工层位（#84）
    if (e.altKey && showsSampleHorizons(ctx.workflowStage)) {
      const hitSample = hitTestSampleHorizon(worldPt, ctx.data, ctx.viewport, ctx.workflowStage);
      if (hitSample) {
        ctx.callbacks.onSampleDelete?.(hitSample.index);
        return true;
      }
    }
    if (e.shiftKey && !e.altKey && showsSampleHorizons(ctx.workflowStage) && ctx.isWithinDiagramBounds(worldPt)) {
      const hitSample = hitTestSampleHorizon(worldPt, ctx.data, ctx.viewport, ctx.workflowStage);
      if (!hitSample) {
        ctx.callbacks.onSampleAdd?.(Math.round(worldPt.y));
        return true;
      }
    }

    // 1. 优先命中 Step 4 geometry
    const hitGeometry = ctx.findHitGeometry(worldPt);
    if (hitGeometry) {
      const cand = (ctx.data.line_candidates || []).find((c) => c.id === hitGeometry.id);
      ctx.setSelectedGeometryId(hitGeometry.id);
      if (cand?.geometry) {
        const g = cand.geometry;
        this.geometryDrag = {
          id: hitGeometry.id,
          handle: hitGeometry.handle,
          startWorld: worldPt,
          startRect: { x0: g.x0, y0: g.y0, x1: g.x1, y1: g.y1 },
        };
        ctx.updateCursor();
        ctx.requestRender();
        return true;
      }
    }

    // 2. 检查控制锚点
    const hitAnchor = ctx.findHitAnchor(screenPt);
    if (hitAnchor) {
      const col = ctx.data.columns.find((c) => c.id === hitAnchor.taxaId);
      if (
        (e.ctrlKey || e.metaKey) &&
        col &&
        ctx.data.selectedEntity?.type === 'point' &&
        ctx.data.selectedEntity.colId === hitAnchor.taxaId
      ) {
        const sorted = [...col.controlPoints].sort((a, b) => a.y - b.y);
        const anchorPointId = ctx.data.selectedEntity.pointId;
        const idxA = sorted.findIndex((p) => p.id === anchorPointId);
        const idxB = sorted.findIndex((p) => p.id === hitAnchor.pointId);
        if (idxA >= 0 && idxB >= 0) {
          const lo = Math.min(idxA, idxB);
          const hi = Math.max(idxA, idxB);
          const rangeIds = sorted.slice(lo, hi + 1).map((p) => p.id);
          ctx.setSelectedPointIds?.(rangeIds);
          ctx.notifyNotice(`已选中 ${rangeIds.length} 个连续控制点，按 X 键批量切换内/外点`);
          ctx.requestRender();
          return true;
        }
      }

      ctx.setSelectedPointIds?.([]);
      ctx.data.activeTaxaId = hitAnchor.taxaId;
      ctx.data.selectedEntity = { type: 'point', colId: hitAnchor.taxaId, pointId: hitAnchor.pointId };
      if (col?.isLocked) {
        this.draggingAnchor = null;
        this.hasDraggedAnchor = false;
        ctx.notifyNotice(`列 [${col.name}] 已锁定，请先解锁再拖动控制点`);
        ctx.callbacks.onTaxaChange?.(hitAnchor.taxaId);
        ctx.updateCursor();
        ctx.requestRender();
        return true;
      }
      this.draggingAnchor = hitAnchor;
      this.hasDraggedAnchor = false;
      const pt = col?.controlPoints.find((p) => p.id === hitAnchor.pointId);
      if (pt && col) {
        this.dragInitialPointPos = { x: pt.x, y: pt.y };
        ctx.recordControlPointsBeforeEdit?.(col.id);
      }
      ctx.callbacks.onTaxaChange?.(hitAnchor.taxaId);
      ctx.updateCursor();
      ctx.requestRender();
      return true;
    }

    // 3. 检查垂直分界标线 (startX / endX)
    const hitBoundary = ctx.findHitBoundary(screenPt);
    if (hitBoundary) {
      ctx.setSelectedPointIds?.([]);
      this.draggingBoundary = {
        taxaId: hitBoundary.taxaId,
        type: hitBoundary.type,
      };
      ctx.data.activeTaxaId = hitBoundary.taxaId;
      ctx.data.selectedEntity = { type: 'column', id: hitBoundary.taxaId, part: hitBoundary.type };
      const col = ctx.data.columns.find((c) => c.id === hitBoundary.taxaId);
      if (col) {
        this.dragInitialColumn = { startX: col.startX, endX: col.endX };
      }
      ctx.callbacks.onTaxaChange?.(hitBoundary.taxaId);
      ctx.updateCursor();
      return true;
    }

    // 4. 点击属种列区域
    const hitCol = ctx.findHitColumn(worldPt);
    if (hitCol) {
      ctx.setSelectedPointIds?.([]);
      ctx.data.activeTaxaId = hitCol.id;
      ctx.data.selectedEntity = { type: 'column', id: hitCol.id };
      ctx.notifyNotice(`已选中属种列: ${hitCol.name} (可直接在图上拉点修改)`);
      ctx.callbacks.onTaxaChange?.(hitCol.id);
      ctx.requestRender();
      return true;
    }

    // 5. 点击空白处取消选择
    ctx.setSelectedPointIds?.([]);
    ctx.data.selectedEntity = null;
    ctx.setSelectedGeometryId(null);
    ctx.updateCursor();
    ctx.requestRender();
    ctx.callbacks.onDataChange?.();
    return true;
  }

  public onMouseMove(
    _e: MouseEvent,
    _screenPt: Point2D,
    worldPt: Point2D,
    _delta: { x: number; y: number },
    ctx: ToolContext
  ): boolean {
    // A. 拖拽已有 geometry
    if (this.geometryDrag) {
      const drag = this.geometryDrag;
      const cand = (ctx.data.line_candidates || []).find((c) => c.id === drag.id);
      if (cand) {
        const dx = Math.round(worldPt.x - drag.startWorld.x);
        const dy = Math.round(worldPt.y - drag.startWorld.y);
        const r = drag.startRect;
        let next: { x0: number; y0: number; x1: number; y1: number };

        if (drag.handle === 'move') {
          next = { x0: r.x0 + dx, y0: r.y0 + dy, x1: r.x1 + dx, y1: r.y1 + dy };
        } else if (cand.axis === 'h') {
          if (drag.handle === 'start') next = { ...r, x0: r.x0 + dx };
          else if (drag.handle === 'end') next = { ...r, x1: r.x1 + dx };
          else if (drag.handle === 'thick0') next = { ...r, y0: r.y0 + dy };
          else next = { ...r, y1: r.y1 + dy };
        } else {
          if (drag.handle === 'start') next = { ...r, y0: r.y0 + dy };
          else if (drag.handle === 'end') next = { ...r, y1: r.y1 + dy };
          else if (drag.handle === 'thick0') next = { ...r, x0: r.x0 + dx };
          else next = { ...r, x1: r.x1 + dx };
        }

        if (cand.axis === 'h' && Math.abs(next.y1 - next.y0) < 1) {
          next = drag.handle === 'thick0' ? { ...next, y0: next.y1 - 1 } : { ...next, y1: next.y0 + 1 };
        }
        if (cand.axis === 'v' && Math.abs(next.x1 - next.x0) < 1) {
          next = drag.handle === 'thick0' ? { ...next, x0: next.x1 - 1 } : { ...next, x1: next.x0 + 1 };
        }

        cand.geometry = { type: 'rect', ...next };
        if (cand.axis === 'h') {
          cand.at = Math.round((next.y0 + next.y1) / 2);
          cand.span = [Math.min(next.x0, next.x1), Math.max(next.x0, next.x1)];
          cand.width = Math.abs(next.y1 - next.y0) + 1;
        } else {
          cand.at = Math.round((next.x0 + next.x1) / 2);
          cand.span = [Math.min(next.y0, next.y1), Math.max(next.y0, next.y1)];
          cand.width = Math.abs(next.x1 - next.x0) + 1;
        }
        ctx.requestRender();
      }
      return true;
    }

    // B. 拖拽锚点
    if (this.draggingAnchor) {
      this.hasDraggedAnchor = true;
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

    // C. 拖拽垂直边界 (startX / endX)
    if (this.draggingBoundary) {
      const { taxaId, type } = this.draggingBoundary;
      const colIndex = ctx.data.columns.findIndex((c) => c.id === taxaId);
      if (colIndex !== -1) {
        const targetCol = ctx.data.columns[colIndex];
        const newX = roundPx(worldPt.x);

        const MIN_COL_WIDTH = 4;
        if (type === 'start') {
          const minX = colIndex > 0 ? ctx.data.columns[colIndex - 1].startX + MIN_COL_WIDTH : 0;
          const maxX = targetCol.endX - MIN_COL_WIDTH;
          const clampedX = Math.max(minX, Math.min(maxX, newX));
          targetCol.startX = clampedX;
          if (targetCol.scaleCalib) {
            targetCol.scaleCalib.originX = clampedX;
          }
          if (colIndex > 0) {
            ctx.data.columns[colIndex - 1].endX = clampedX;
          }
        } else {
          const minX = targetCol.startX + MIN_COL_WIDTH;
          const nextCol = colIndex < ctx.data.columns.length - 1 ? ctx.data.columns[colIndex + 1] : undefined;
          const maxX = nextCol ? nextCol.endX - MIN_COL_WIDTH : ctx.data.imageWidth;
          const clampedX = Math.max(minX, Math.min(maxX, newX));
          targetCol.endX = clampedX;
          if (nextCol) {
            nextCol.startX = clampedX;
            if (nextCol.scaleCalib) {
              nextCol.scaleCalib.originX = clampedX;
            }
          }
        }
        ctx.requestRender();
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
    let handled = false;

    if (this.geometryDrag) {
      const drag = this.geometryDrag;
      const cand = (ctx.data.line_candidates || []).find((c) => c.id === drag.id);
      if (cand?.geometry) {
        const g = cand.geometry;
        ctx.commitGeometry(drag.id, cand.axis, { x0: g.x0, y0: g.y0, x1: g.x1, y1: g.y1 });
      }
      this.geometryDrag = null;
      handled = true;
    }

    if (this.draggingAnchor && this.hasDraggedAnchor && this.dragInitialPointPos) {
      const col = ctx.data.columns.find((c) => c.id === this.draggingAnchor!.taxaId);
      if (col) {
        ctx.commitControlPoints(col.id);
        ctx.callbacks.onDataChange?.();
      }
      handled = true;
    }

    if (this.draggingBoundary && this.dragInitialColumn) {
      const colIdx = ctx.data.columns.findIndex((c) => c.id === this.draggingBoundary!.taxaId);
      const col = colIdx >= 0 ? ctx.data.columns[colIdx] : undefined;
      if (
        col &&
        (col.startX !== this.dragInitialColumn.startX || col.endX !== this.dragInitialColumn.endX)
      ) {
        ctx.callbacks.onColumnBoundsCommit?.(
          col.col_index ?? colIdx,
          this.dragInitialColumn,
          { startX: col.startX, endX: col.endX }
        );
        // 拖动共享分割线时同步提交相邻列被联动的边界，防止邻列仍按旧边界越界识别
        if (this.draggingBoundary.type === 'start' && colIdx > 0) {
          const prevCol = ctx.data.columns[colIdx - 1];
          if (prevCol) {
            ctx.callbacks.onColumnBoundsCommit?.(
              prevCol.col_index ?? colIdx - 1,
              { startX: prevCol.startX, endX: this.dragInitialColumn.startX },
              { startX: prevCol.startX, endX: prevCol.endX }
            );
          }
        } else if (
          this.draggingBoundary.type === 'end' &&
          colIdx < ctx.data.columns.length - 1
        ) {
          const nextCol = ctx.data.columns[colIdx + 1];
          if (nextCol) {
            ctx.callbacks.onColumnBoundsCommit?.(
              nextCol.col_index ?? colIdx + 1,
              { startX: this.dragInitialColumn.endX, endX: nextCol.endX },
              { startX: nextCol.startX, endX: nextCol.endX }
            );
          }
        }
        ctx.callbacks.onDataChange?.();
      }
      handled = true;
    }

    this.draggingAnchor = null;
    this.draggingBoundary = null;
    this.dragInitialPointPos = null;
    this.dragInitialColumn = null;
    this.hasDraggedAnchor = false;
    ctx.updateCursor();
    return handled;
  }

  public onMouseLeave(_e: MouseEvent, _ctx: ToolContext): void {
    this.draggingAnchor = null;
    this.draggingBoundary = null;
    this.dragInitialPointPos = null;
    this.dragInitialColumn = null;
    this.hasDraggedAnchor = false;
    this.geometryDrag = null;
  }

  public getCursor(_ctx: ToolContext): string | null {
    if (this.draggingAnchor) return 'move';
    if (this.draggingBoundary) return 'col-resize';
    return null;
  }
}
