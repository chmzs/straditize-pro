import { RpcClient } from './RpcClient';
import { setSplitConfirmed } from '../components/steps/NamingPanel';
import { setGroupCalibMark } from '../components/canvas/groupCalibMarks';
import { compensationNote, addCompensation } from '../core/compensationNote';
import { runBatchDigitize } from '../core/batchDigitize';
import { showConfirmDialog } from '../ui/confirm';
import { undoStack, refreshUndoButtons, pushSamplesUndo } from '../core/undoRuntime';
import {
  makeCollectionAddUndo,
  makeControlPointsUndo,
  makeRenameUndo,
  makeValueUndo,
  type SampleRowSnapshot,
} from '../core/undoActions';
import { controlPointsForWriteback } from '../core/controlPointWriteback';
import { resolveAxisStroke } from '../core/axisStroke';
import { GeologyCanvas } from '../components/GeologyCanvas';
import { Sidebar } from '../components/Sidebar';
import { Inspector } from '../components/Inspector';
import { Toolbar } from '../components/Toolbar';
import { ExportModal } from '../components/ExportModal';
import { OcrReviewModal } from '../components/OcrReviewModal';
import { CleanupManager } from './CleanupManager';
import { WorkflowController } from './WorkflowController';
import { DataRoi, Point2D, TaxaColumn } from '../types/pollen';
import { WorkflowStage } from '../types/workflow';

export function pushDigitizedControlPointsUndo(
  rpcClient: RpcClient,
  canvasComponent: GeologyCanvas,
  col: TaxaColumn,
  prevPoints: TaxaColumn['controlPoints'],
  onSyncUi: () => void
): void {
  const rois = canvasComponent.data.rois ?? [];
  const roi = rois.find((r) => r.id === col.roi_id);
  const group = roi?.x_groups?.find((g) => g.id === col.x_group_id);
  const zeroX = col.startX + resolveAxisStroke(col, group);
  const prevWriteback = controlPointsForWriteback(prevPoints, zeroX);
  const nextPoints = col.controlPoints.map((p) => ({ ...p }));
  const nextWriteback = controlPointsForWriteback(nextPoints, zeroX);
  const colIndex = col.col_index ?? canvasComponent.data.columns.indexOf(col);
  const colId = col.id;
  undoStack.push(
    makeControlPointsUndo(
      col.name,
      prevWriteback,
      nextWriteback,
      prevPoints,
      nextPoints,
      async (wb, uiPts) => {
        const res = await rpcClient.setControlPoints(colIndex, wb);
        const target = canvasComponent.data.columns.find((c) => c.id === colId);
        if (target) {
          target.controlPoints = uiPts.map((p) => ({ ...p }));
          if (res?.points) {
            target.curvePoints = res.points.map((p) => ({
              y: Number(p.row ?? p.y),
              x: Number(p.x),
            }));
          }
        }
        onSyncUi();
      },
      async () => {
        const fresh = await rpcClient.getDiagramData();
        const target = fresh.columns.find((c) => c.id === colId);
        return ((target?.controlPoints ?? []) as Array<{ row?: number; y?: number; x: number; manual?: boolean }>).map(
          (p) => ({
            row: Number(p.row ?? p.y),
            x: Number(p.x),
            manual: Boolean(p.manual),
          })
        );
      }
    )
  );
  refreshUndoButtons({
    canUndo: undoStack.state.canUndo,
    canRedo: undoStack.state.canRedo,
  });
}

export interface InspectorBridgeCallbacks {
  setHudNotice: (text: string, duration?: number) => void;
  reportBackendFailure: (action: string, error: unknown) => void;
  updateFooter: () => void;
  scheduleAutosave: () => void;
  flushPendingColumnBounds?: () => Promise<void>;
  applyDepthCalibration: (marks: Point2D[], values: number[], unit: string, primaryAxis?: string) => Promise<void>;
  startYCalibration: () => void;
  setInspectorCollapsed?: (collapsed: boolean) => void;
}

export function createInspectorCallbacks(
  rpcClient: RpcClient,
  canvasComponent: GeologyCanvas,
  getSidebar: () => Sidebar | undefined,
  getToolbar: () => Toolbar | undefined,
  getInspector: () => Inspector | undefined,
  getExportModal: () => ExportModal | undefined,
  getOcrReviewModal: () => OcrReviewModal | undefined,
  cleanupManager: CleanupManager,
  workflowController: WorkflowController,
  callbacks: InspectorBridgeCallbacks
) {
  const syncSamplesData = (samples: unknown, samplesEpoch?: number): void => {
    if (Array.isArray(samples)) {
      canvasComponent.data.samples = samples as typeof canvasComponent.data.samples;
    }
    if (typeof samplesEpoch === 'number') {
      (canvasComponent.data as { samples_epoch?: number }).samples_epoch = samplesEpoch;
    }
    getInspector()?.updateData(canvasComponent.data);
    canvasComponent.requestRender();
    callbacks.updateFooter();
    callbacks.scheduleAutosave();
  };

  return {
    // 步骤面板要用的 HUD 提示：`InspectorCallbacks` 上声明，落到 main.setHudNotice。
    setHudNotice: (text: string, duration?: number) => {
      callbacks.setHudNotice(text, duration);
    },
    onSyncSamples: syncSamplesData,
    onSetToolMode: (mode: any) => {
      canvasComponent.setToolMode(mode);
      getToolbar()?.setToolMode(mode);
    },
    onFocusWorldPoint: (worldPt: { x: number; y: number }, targetScale?: number) => {
      canvasComponent.focusWorldPoint(worldPt, targetScale);
    },
    onFocusSampleRow: (rowPx: number) => {
      canvasComponent.scrollToSampleRow(rowPx);
    },
    onStartSampleIdOcr: (onPicked: (bbox: [number, number, number, number]) => void) => {
      canvasComponent.startSampleIdOcrPick(onPicked);
    },
    onFitToScreen: () => {
      canvasComponent.fitToScreen();
    },
    onToggleCollapse: (collapsed: boolean) => {
      callbacks.setInspectorCollapsed?.(collapsed);
    },
    onDigitizeActiveColumn: async () => {
      const activeCol = canvasComponent.getActiveColumn();
      if (!activeCol) return;
      const prevPoints = activeCol.controlPoints.map((p) => ({ ...p }));
      try {
        const { points, curvePoints, brokenRows, ambiguousRows } = await rpcClient.digitizeColumnWithStats(activeCol.id);
        if (points.length > 0) {
          activeCol.controlPoints = points;
          if (curvePoints && curvePoints.length > 0) {
            activeCol.curvePoints = curvePoints;
          }
          pushDigitizedControlPointsUndo(rpcClient, canvasComponent, activeCol, prevPoints, () => {
            canvasComponent.requestRender();
            getSidebar()?.updateData(canvasComponent.data);
            getInspector()?.updateData(canvasComponent.data);
            callbacks.updateFooter();
            callbacks.scheduleAutosave();
          });
          canvasComponent.requestRender();
          getSidebar()?.updateData(canvasComponent.data);
          getInspector()?.updateData(canvasComponent.data);
          callbacks.setHudNotice(
            `属种 ${activeCol.name} 轮廓已重新识别。`
            + compensationNote({ brokenRows, ambiguousRows }),
            compensationNote({ brokenRows, ambiguousRows }) ? 6000 : 3000
          );
        }
      } catch (err) {
        callbacks.reportBackendFailure('属种轮廓重识别', err);
      }
    },
    onDataChange: () => {
      canvasComponent.requestRender();
      getSidebar()?.updateData(canvasComponent.data);
      getInspector()?.updateData(canvasComponent.data);
      getToolbar()?.updateHistoryState();
      callbacks.updateFooter();
    },
    onSelectTaxa: (taxaId: string) => {
      canvasComponent.setActiveTaxa(taxaId);
      callbacks.updateFooter();
    },
    onRedigitizeColumn: async () => {
      const activeCol = canvasComponent.getActiveColumn();
      if (!activeCol) return;
      const prevPoints = activeCol.controlPoints.map((p) => ({ ...p }));
      try {
        const { points, curvePoints, brokenRows, ambiguousRows } = await rpcClient.digitizeColumnWithStats(activeCol.id);
        if (points.length > 0) {
          activeCol.controlPoints = points;
          if (curvePoints && curvePoints.length > 0) {
            activeCol.curvePoints = curvePoints;
          }
          pushDigitizedControlPointsUndo(rpcClient, canvasComponent, activeCol, prevPoints, () => {
            canvasComponent.requestRender();
            getSidebar()?.updateData(canvasComponent.data);
            getInspector()?.updateData(canvasComponent.data);
            callbacks.updateFooter();
            callbacks.scheduleAutosave();
          });
          canvasComponent.requestRender();
          getSidebar()?.updateData(canvasComponent.data);
          getInspector()?.updateData(canvasComponent.data);
          callbacks.setHudNotice(
            `属种 ${activeCol.name} 轮廓已重新识别。`
            + compensationNote({ brokenRows, ambiguousRows }),
            compensationNote({ brokenRows, ambiguousRows }) ? 6000 : 3000
          );
        }
      } catch (err) {
        callbacks.reportBackendFailure('属种轮廓重识别', err);
      }
    },
    onOpenDataViewer: () => {
      const modal = getExportModal();
      if (modal) {
        modal.updateData(canvasComponent.data);
        modal.open();
      }
    },
    onOpenOcrReviewModal: () => {
      void getOcrReviewModal()?.open(canvasComponent.data);
    },
    onToggleLayerVisibility: (layer: string, visible: boolean) => {
      if (layer === 'ghost') {
        canvasComponent.viewport.showGhosting = visible;
        canvasComponent.requestRender();
        callbacks.setHudNotice(visible ? '绿色原位半透明对比层已开启' : '绿色对比层已关闭');
      }
    },
    onStartLineFix: (mode: 'erase' | 'restore') => {
      if (!canvasComponent.isToolAllowed('linefix')) {
        callbacks.setHudNotice('线掩膜修正从步骤 4 (清理) 起可用。', 4000);
        return;
      }
      canvasComponent.setLineFixMode(mode);
      canvasComponent.setToolMode('linefix');
      getToolbar()?.updateFilterState(
        canvasComponent.viewport.imageMode,
        canvasComponent.viewport.showBinaryOverlay
      );
      const screenRadius = canvasComponent.getLineFixBrushRadius();
      const worldRadius = Math.max(2, Math.round(screenRadius / (canvasComponent.viewport.scale || 1)));
      callbacks.setHudNotice(
        mode === 'erase'
          ? `擦除笔（半径 ${screenRadius} 屏幕px ≈ ${worldRadius} 图px）：按住左键涂抹被误标成线的数据区，松手即重算。`
          : `补线笔（半径 ${screenRadius} 屏幕px ≈ ${worldRadius} 图px）：按住左键涂抹算法漏掉的线，松手即重算。`,
        6000
      );
    },
    onSetLineFixBrushRadius: (radiusScreen: number) => {
      canvasComponent.setLineFixBrushRadius(radiusScreen);
      (canvasComponent.data as unknown as Record<string, unknown>).linefix_brush_radius =
        canvasComponent.getLineFixBrushRadius();
    },
    onClearLineFix: () => {
      void cleanupManager.clearLineFixStrokes();
    },
    onStartYCalibration: () => {
      callbacks.startYCalibration();
    },
    onAdvanceWorkflowStage: (targetStage: number) => {
      void workflowController.advanceToWorkflowStage(targetStage as WorkflowStage);
    },
    onSelectRoi: async (roiId: string) => {
      try {
        await rpcClient.call('roi.setActive', { roi_id: roiId });
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        getSidebar()?.updateData(canvasComponent.data);
        getInspector()?.updateData(canvasComponent.data);
        canvasComponent.requestRender();
      } catch (err) {
        callbacks.reportBackendFailure('切换有效区', err);
      }
    },
    onCreateRoi: async () => {
      try {
        const prevCount = (canvasComponent.data.rois ?? []).length;
        const res = await rpcClient.call<any, any>('roi.create', { composition: true });
        if (res?.roi) {
          let createdRoiId: string | null = res.roi.id;
          const reloadUi = async (): Promise<void> => {
            const freshData = await rpcClient.getDiagramData();
            canvasComponent.loadNewDiagram(freshData);
            getSidebar()?.updateData(canvasComponent.data);
            getInspector()?.updateData(canvasComponent.data);
            canvasComponent.requestRender();
            callbacks.updateFooter();
            callbacks.scheduleAutosave();
          };
          await rpcClient.call('roi.setActive', { roi_id: res.roi.id });
          await reloadUi();
          const nextCount = (canvasComponent.data.rois ?? []).length;
          undoStack.push(
            makeCollectionAddUndo(
              `新建有效区 ${res.roi.name}`,
              async () => {
                if (!createdRoiId) return;
                await rpcClient.call('roi.remove', { roi_id: createdRoiId });
                createdRoiId = null;
                await reloadUi();
              },
              async () => {
                const recreated = await rpcClient.call<any, any>('roi.create', { composition: true });
                if (recreated?.roi?.id) {
                  createdRoiId = recreated.roi.id;
                  await rpcClient.call('roi.setActive', { roi_id: createdRoiId });
                }
                await reloadUi();
              },
              async () => ((await rpcClient.getDiagramData()).rois ?? []).length,
              prevCount,
              nextCount
            )
          );
          refreshUndoButtons({
            canUndo: undoStack.state.canUndo,
            canRedo: undoStack.state.canRedo,
          });
          callbacks.setHudNotice(`已新建并选中有效区: ${res.roi.name}`);
        }
      } catch (err) {
        callbacks.reportBackendFailure('新建有效区', err);
      }
    },
    onSetPrimaryRoi: async (roiId: string) => {
      try {
        await rpcClient.call('roi.setPrimary', { roi_id: roiId });
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        getInspector()?.updateData(canvasComponent.data);
        callbacks.setHudNotice(`已将 ${roiId} 设为主有效区 (对应导出 data.csv)`);
      } catch (err) {
        callbacks.reportBackendFailure('设置主有效区', err);
      }
    },
    onDeleteRoi: async (roiId: string) => {
      // 删除会**级联删掉该 ROI 下的全部列**且不可撤销（`session_parts/roi.py:283-309`）。
      // 后端为此要求显式 `confirm_drop_columns: true`，旧前端永远只发 `{ roi_id }`，
      // 于是这条删除对"有列的 ROI"**永远做不到**：用户只拿到一条 -32002 报错，
      // 界面上没有任何可以"确认"的地方。
      //
      // "有多少列会被连带删掉"**必须问后端**：这是破坏性操作的边界，不能拿前端镜像
      // 里可能缺失/过期的 `col.roi_id` 去数（实测镜像里该字段可能为空，数出 0 就会
      // 直接跳过确认、把 -32002 死路留在原地）。
      let doomed: Array<{ id: string; name?: string }> = [];
      try {
        const fresh = await rpcClient.getDiagramData();
        doomed = ((fresh.columns ?? []) as Array<{ id: string; name?: string; roi_id?: string }>).filter(
          (c) => c.roi_id === roiId
        );
      } catch (err) {
        // 拿不到边界就不许"猜着删"：明确报错并停在原地。
        callbacks.reportBackendFailure('读取待删除列清单', err);
        return;
      }

      if (doomed.length > 0) {
        const roiName = (canvasComponent.data.rois || []).find((r) => r.id === roiId)?.name || roiId;
        const names = doomed.slice(0, 3).map((c) => c.name || c.id).join('、');
        const more = doomed.length > 3 ? ` 等（共 ${doomed.length} 列）` : '';
        const ok = await showConfirmDialog(
          '删除有效区并连带删除列',
          `有效区「${roiName}」下有 ${doomed.length} 列：${names}${more}。删除该有效区会把这些列一并删除，且无法撤销。`,
          { confirmText: `删除 ${doomed.length} 列并删除有效区`, destructive: true }
        );
        // 取消 = **一发请求都不发**（不能"先试着删、失败了再问"）。
        if (!ok) return;
      }
      try {
        await rpcClient.call('roi.remove', {
          roi_id: roiId,
          confirm_drop_columns: doomed.length > 0,
        });
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        getSidebar()?.updateData(canvasComponent.data);
        getInspector()?.updateData(canvasComponent.data);
        canvasComponent.requestRender();
        callbacks.setHudNotice(`已删除有效区: ${roiId}`);
      } catch (err) {
        callbacks.reportBackendFailure('删除有效区', err);
      }
    },
    onRenameActiveRoi: async (newName: string) => {
      try {
        const rois = canvasComponent.data.rois || [];
        if (rois.length === 0) {
          const x0 = canvasComponent.data.roi?.xMin || 315;
          const x1 = canvasComponent.data.roi?.xMax || (canvasComponent.data.imageWidth ? Math.round(canvasComponent.data.imageWidth * 0.85) : 1946);
          const y0 = canvasComponent.data.roi?.yMin || 511;
          const y1 = canvasComponent.data.roi?.yMax || (canvasComponent.data.imageHeight ? Math.round(canvasComponent.data.imageHeight * 0.85) : 1311);
          await rpcClient.call('roi.create', {
            name: newName,
            x0,
            x1,
            y0,
            y1,
            composition: true,
          });
        } else {
          const activeId = canvasComponent.data.active_roi_id || rois[0]?.id;
          if (!activeId) return;
          const prevName = (rois.find((r) => r.id === activeId)?.name ?? '') as string;
          await rpcClient.call('roi.update', { roi_id: activeId, name: newName });
          // U3b：ROI 改名同样登记为可撤销动作（逆操作 = 用同一个 roi.update 写回旧名）
          if (prevName && prevName !== newName) {
            undoStack.push(
              makeRenameUndo(
                'roi',
                activeId,
                prevName,
                newName,
                async (name) => {
                  await rpcClient.call('roi.update', { roi_id: activeId, name });
                  const fresh = await rpcClient.getDiagramData();
                  canvasComponent.loadNewDiagram(fresh);
                  getSidebar()?.updateData(canvasComponent.data);
                  getInspector()?.updateData(canvasComponent.data);
                },
                async () => {
                  const fresh = await rpcClient.getDiagramData();
                  const roi = (fresh.rois || []).find((r) => r.id === activeId);
                  return roi?.name ?? '';
                }
              )
            );
          }
        }
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        getSidebar()?.updateData(canvasComponent.data);
        getInspector()?.updateData(canvasComponent.data);
        refreshUndoButtons({
          canUndo: undoStack.state.canUndo,
          canRedo: undoStack.state.canRedo,
        });
        callbacks.setHudNotice(`有效区已更名为: ${newName}`);
      } catch (err) {
        callbacks.reportBackendFailure('重命名有效区', err);
      }
    },
    onUpdateRoiComposition: async (composition: boolean) => {
      const activeId = canvasComponent.data.active_roi_id || canvasComponent.data.rois?.[0]?.id;
      if (!activeId) return;
      try {
        await rpcClient.call('roi.update', { roi_id: activeId, composition });
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        getInspector()?.updateData(canvasComponent.data);
      } catch (err) {
        callbacks.reportBackendFailure('更新有效区组分属性', err);
      }
    },
    onDetectLineCandidates: async (options?: {
      includeHorizontal?: boolean;
      includeVertical?: boolean;
    }) => {
      // 缺省两项都按 `true` 处理：不传 `options` 的调用方（老路径）行为不变。
      const includeHorizontal = options?.includeHorizontal ?? true;
      const includeVertical = options?.includeVertical ?? true;
      await cleanupManager.runCleanupAction('检测候选线', async () => {
        const res = await rpcClient.call<any, any>('algorithm.detectLineCandidates', {
          roi_id: cleanupManager.activeCleanupRoiId(),
          include_horizontal: includeHorizontal,
          include_vertical: includeVertical,
        });
        const composed = await rpcClient.refreshCleanup(cleanupManager.activeCleanupRoiId());
        canvasComponent.setSelectedGeometryId(null);
        const candidates: any[] = res?.candidates ?? composed.candidates ?? [];
        const count = candidates.length;
        // 按 `kind` 分类（A=横线，B/C=竖线），不按 `axis` 猜。
        const verticalCount = candidates.filter((cand) => cand?.kind !== 'A').length;
        const scope = `横线 ${count - verticalCount} 条 / 竖线 ${verticalCount} 条`;
        callbacks.setHudNotice(
          `已检测 ${count} 条候选干扰线（${scope}，橙色=待确认）。在图上点选/拖动修正，确认后才会真正去除。`,
          5000
        );
        return composed;
      });
    },
    onAddLineGeometry: async (axis: 'h' | 'v') => {
      canvasComponent.setSelectedGeometryId(null);
      canvasComponent.setToolMode(axis === 'h' ? 'drawLineH' : 'drawLineV');
      callbacks.setHudNotice(
        axis === 'h'
          ? '请在图上按住左键，横向拖出一段作为干扰线（拖出的厚度即线宽）。'
          : '请在图上按住左键，竖向拖出一段作为干扰线（拖出的宽度即线宽）。',
        6000
      );
    },
    onEditLineGeometry: async (candidateId: string) => {
      const cand = canvasComponent.data.line_candidates?.find((item) => item.id === candidateId);
      if (!cand) return;
      canvasComponent.setSelectedGeometryId(candidateId);
      canvasComponent.scrollToCandidate(candidateId);
      callbacks.setHudNotice(
        `已选中 ${cand.axis === 'h' ? '横向' : '竖向'}几何：拖动整体移动，拖端点手柄改范围，Delete 删除。`,
        6000
      );
    },
    onAddExclusionRect: () => {
      canvasComponent.setToolMode('exclusion');
      getToolbar()?.updateFilterState(
        canvasComponent.viewport.imageMode,
        canvasComponent.viewport.showBinaryOverlay
      );
      callbacks.setHudNotice(
        '请在图上按住左键拖出要排除的干扰遮挡区域（完成后可随时在右侧删除）。',
        6000
      );
    },
    onDeleteExclusionRegion: cleanupManager.handleExclusionDelete,
    onToggleCandidateSelection: async (candId: string, selected: boolean) => {
      await cleanupManager.runCleanupAction('更新候选线选择', () =>
        rpcClient.setGeometryStatus(candId, selected ? 'removed' : 'candidate')
      );
      callbacks.setHudNotice(selected ? '已确认该几何：数字化将剔除这块像素。' : '已撤回为待确认：不再剔除。');
    },
    onGeometryCommit: cleanupManager.handleGeometryCommit,
    onGeometryDelete: cleanupManager.handleGeometryDelete,
    onConfirmAllCandidates: async () => {
      const cands = canvasComponent.data.line_candidates || [];
      const pending = cands.filter((c) => c.status !== 'removed');
      if (pending.length === 0) return;
      for (const c of pending) {
        await cleanupManager.runCleanupAction('批量确认候选线', () =>
          rpcClient.setGeometryStatus(c.id, 'removed')
        );
      }
      callbacks.setHudNotice(`已将全部 ${pending.length} 条候选干扰线确认为实际剔除。`);
    },
    onRevertAllCandidates: async () => {
      const cands = canvasComponent.data.line_candidates || [];
      const removed = cands.filter((c) => c.status === 'removed');
      if (removed.length === 0) return;
      for (const c of removed) {
        await cleanupManager.runCleanupAction('批量撤回候选线', () =>
          rpcClient.setGeometryStatus(c.id, 'candidate')
        );
      }
      callbacks.setHudNotice(`已将全部 ${removed.length} 条干扰线撤回为待确认。`);
    },
    onRedigitizeAllColumns: async (resetManual: boolean = false) => {
      if (resetManual) {
        try {
          const res = await rpcClient.redigitizeAllColumns(true);
          if (res && res.success) {
            const freshData = await rpcClient.getDiagramData();
            for (const freshCol of freshData.columns || []) {
              const col = canvasComponent.data.columns.find((c) => c.id === freshCol.id);
              if (col) {
                col.controlPoints = freshCol.controlPoints || [];
                if (freshCol.curvePoints && freshCol.curvePoints.length > 0) {
                  col.curvePoints = freshCol.curvePoints;
                }
              }
            }
            canvasComponent.requestRender();
            getSidebar()?.updateData(canvasComponent.data);
            getInspector()?.updateData(canvasComponent.data);
            callbacks.setHudNotice(`已重设全部 ${res.columns_count} 列的轮廓线与拐点。`, 4000);
          }
        } catch (err) {
          callbacks.reportBackendFailure('重设所有列轮廓与拐点', err);
        }
        return;
      }
      const cols = [...canvasComponent.data.columns];
      if (cols.length === 0) return;
      try {
        const summary = await runBatchDigitize({
          columns: cols,
          digitizeOne: (tid) => rpcClient.digitizeColumnWithStats(tid),
          onProgress: (done, total, name) => {
            callbacks.setHudNotice(`正在数字化第 ${done}/${total} 列：${name}`, 2500);
          },
          onColumnDone: () => {
            canvasComponent.requestRender();
          },
        });
        canvasComponent.requestRender();
        getSidebar()?.updateData(canvasComponent.data);
        getInspector()?.updateData(canvasComponent.data);
        const note = compensationNote({
          brokenRows: summary.brokenRows,
          ambiguousRows: summary.ambiguousRows,
        });
        if (summary.aborted) {
          callbacks.setHudNotice(
            `已中止批量数字化：已完成 ${summary.completed}/${summary.total} 列（已完成的列已保留）。`,
            5000
          );
        } else {
          callbacks.setHudNotice(
            `已重设全部 ${summary.completed} 列的轮廓线与拐点。` + note,
            note ? 6000 : 4000
          );
        }
      } catch (err) {
        callbacks.reportBackendFailure('重设所有列轮廓与拐点', err);
      }
    },
    onClearCleanupEdits: async () => {
      await cleanupManager.runCleanupAction('清空清理编辑', async () => {
        const roiId = cleanupManager.activeCleanupRoiId();
        const res = await rpcClient.clearCleanupEdits(roiId);
        canvasComponent.setSelectedGeometryId(null);
        canvasComponent.data.line_strokes = [];
        canvasComponent.data.exclusion_regions = (
          canvasComponent.data.exclusion_regions || []
        ).filter((e) => e.roi_id != null && e.roi_id !== roiId);
        callbacks.setHudNotice('已清空本步的全部几何、排除区与笔迹。');
        return res;
      });
    },
    onSetLineThickness: async (thickness: number, candidateId?: string) => {
      await cleanupManager.runCleanupAction('统一几何厚度', () =>
        rpcClient.setLineThickness(thickness, candidateId, cleanupManager.activeCleanupRoiId())
      );
      callbacks.setHudNotice(
        candidateId
          ? `已把选中几何的厚度统一改为 ${thickness}px。`
          : `已把本有效区全部几何的厚度统一改为 ${thickness}px（中心行未移动）。`,
        5000
      );
    },
    onCalibrateXTicks: async (
      colIndex: number,
      val1Raw: string,
      val2Raw: string
    ) => {
      const col = canvasComponent.data.columns.find((c) => c.col_index === colIndex);
      if (!col) {
        callbacks.reportBackendFailure('标定列 X 刻度', new Error(`载荷里找不到列 ${colIndex}`));
        return;
      }
      const val1 = Number.parseFloat(val1Raw);
      const val2 = Number.parseFloat(val2Raw);
      if (!Number.isFinite(val1) || !Number.isFinite(val2)) {
        callbacks.reportBackendFailure(
          '标定列 X 刻度',
          new Error(`两个端点读数都必须填数字，当前收到「${val1Raw}」「${val2Raw}」。`)
        );
        return;
      }
      // 端点像素**不传**：由后端自检（轴线右缘 + 检测末齿）。
      // 读数语义在前端、端点几何在后端——各管一段，谁都不替对方编。
      const unit = col.unit || '%';
      const colId = col.id;
      const prevTicks = col.x_ticks ? col.x_ticks.map((t) => ({ px: Number(t.px), value: Number(t.value) })) : null;
      const applyXTicks = async (
        ticks: Array<{ px: number; value: number }> | null
      ): Promise<void> => {
        if (ticks && ticks.length >= 2) {
          await rpcClient.calibrateColumnXTicks(colIndex, ticks, unit);
        } else {
          await rpcClient.clearColumnXTicks(colIndex);
        }
        const fresh = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(fresh);
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
      };
      try {
        const res = await rpcClient.calibrateColumnXTicks(
          colIndex,
          [{ value: val1 }, { value: val2 }],
          unit
        );
        col.x_ticks = res.x_ticks;
        // 就地同步后端派生字段（取值器只读这两个，见 CoordinateSystem.resolveColumnScale）。
        // 端点用**后端返回值**里的 x_ticks：前端已经没有端点可猜了。
        const [rt0, rt1] = res.x_ticks;
        col.scaleCalib = {
          originX: Number(rt0.px),
          originVal: Number(rt0.value),
          calibX: Number(rt1.px),
          calibVal: Number(rt1.value),
          unit,
        };
        col.scale_provenance = { calibrated: true, source: 'x_ticks' };
        const nextTicks = res.x_ticks.map((t) => ({ px: Number(t.px), value: Number(t.value) }));
        undoStack.push(
          makeValueUndo(
            `标定列 X 刻度 ${col.name}`,
            prevTicks,
            nextTicks,
            applyXTicks,
            async () => {
              const fresh = await rpcClient.getDiagramData();
              const target = fresh.columns.find((c) => c.id === colId);
              return target?.x_ticks
                ? target.x_ticks.map((t) => ({ px: Number(t.px), value: Number(t.value) }))
                : null;
            }
          )
        );
        refreshUndoButtons({
          canUndo: undoStack.state.canUndo,
          canRedo: undoStack.state.canRedo,
        });
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
        callbacks.setHudNotice(
          `列 ${col.name} 已标定：X=${res.x_ticks[0].px}px → ${res.x_ticks[0].value}${unit}，` +
            `X=${res.x_ticks[1].px}px → ${res.x_ticks[1].value}${unit}`
        );
      } catch (err) {
        callbacks.reportBackendFailure('标定列 X 刻度', err);
      }
    },
    onClearXTicks: async (colIndex: number) => {
      const col = canvasComponent.data.columns.find((c) => c.col_index === colIndex);
      if (!col) {
        callbacks.reportBackendFailure('清空列 X 刻度', new Error(`载荷里找不到列 ${colIndex}`));
        return;
      }
      const colId = col.id;
      const unit = col.unit || '%';
      const prevTicks = col.x_ticks ? col.x_ticks.map((t) => ({ px: Number(t.px), value: Number(t.value) })) : null;
      const applyXTicks = async (
        ticks: Array<{ px: number; value: number }> | null
      ): Promise<void> => {
        if (ticks && ticks.length >= 2) {
          await rpcClient.calibrateColumnXTicks(colIndex, ticks, unit);
        } else {
          await rpcClient.clearColumnXTicks(colIndex);
        }
        const fresh = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(fresh);
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
      };
      try {
        const res = await rpcClient.clearColumnXTicks(colIndex);
        col.x_ticks = null;
        if (res.cleared) {
          undoStack.push(
            makeValueUndo(
              `清空列 X 刻度 ${col.name}`,
              prevTicks,
              null,
              applyXTicks,
              async () => {
                const fresh = await rpcClient.getDiagramData();
                const target = fresh.columns.find((c) => c.id === colId);
                return target?.x_ticks
                  ? target.x_ticks.map((t) => ({ px: Number(t.px), value: Number(t.value) }))
                  : null;
              }
            )
          );
          refreshUndoButtons({
            canUndo: undoStack.state.canUndo,
            canRedo: undoStack.state.canRedo,
          });
          callbacks.setHudNotice(`列 ${col.name} 的 X 标度已清空（回到未标定）`);
        }
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
      } catch (err) {
        callbacks.reportBackendFailure('清空列 X 刻度', err);
      }
    },
    onPickGroupColor: (onPicked: (hex: string) => void) => {
      callbacks.setHudNotice('请在画布上点击要提取的目标颜色像素（Esc 取消）', 5000);
      canvasComponent.startColorPick(onPicked);
    },
    onPreviewGroupForeground: (opts: {
      threshold?: number | null;
      target_colors?: string[] | null;
      exclude_colors?: string[] | null;
      texture_mode?: 'none' | 'remove' | 'fill' | null;
      column_indices?: number[] | null;
      onCoverage?: (items: Array<{ col_index: number; name: string; coverage: number }>) => void;
    }) => {
      const wantOverlay =
        Boolean(canvasComponent.viewport.showBinaryOverlay) ||
        canvasComponent.viewport.imageMode === 'binary';
      const wantCoverage = Boolean(opts.onCoverage && opts.column_indices && opts.column_indices.length > 0);
      if (!wantOverlay && !wantCoverage) {
        return;
      }
      const thresh = opts.threshold ?? null;
      void rpcClient
        .call<
          {
            threshold: number | null;
            mode: string;
            return_overlay: boolean;
            preview_only: boolean;
            target_colors: string[] | null;
            exclude_colors: string[] | null;
            texture_mode: string | null;
            preview_columns: number[] | null;
          },
          {
            threshold?: number;
            overlay_png?: string;
            column_coverage?: Array<{ col_index: number; name: string; coverage: number }>;
          }
        >('core.extractForeground', {
          threshold: thresh,
          mode: thresh === null ? 'otsu' : 'binary',
          return_overlay: wantOverlay,
          preview_only: true,
          target_colors: opts.target_colors?.length ? opts.target_colors : null,
          exclude_colors: opts.exclude_colors?.length ? opts.exclude_colors : null,
          texture_mode: opts.texture_mode && opts.texture_mode !== 'none' ? opts.texture_mode : null,
          preview_columns: opts.column_indices?.length ? opts.column_indices : null,
        })
        .then((res) => {
          if (wantOverlay && res?.overlay_png) {
            canvasComponent.setLineOverlay(res.overlay_png);
          }
          if (opts.onCoverage && Array.isArray(res?.column_coverage)) {
            opts.onCoverage(res.column_coverage);
          }
        })
        .catch(() => {});
    },
    onClearAllXTicks: async () => {
      const cols = canvasComponent.data.columns || [];
      const calibratedCols = cols.filter((c) => c.x_ticks && c.x_ticks.length > 0 && c.col_index != null);
      const rois = canvasComponent.data.rois || [];
      let resetGroupsCount = 0;

      for (const roi of rois) {
        for (const group of roi.x_groups || []) {
          if (group.value_per_px != null) {
            resetGroupsCount++;
          }
        }
      }

      if (calibratedCols.length === 0 && resetGroupsCount === 0) {
        callbacks.setHudNotice('当前没有任何已标定 X 刻度的列或组');
        return;
      }

      try {
        // 1. 清空所有组的组级刻度与画布标记
        for (const roi of rois) {
          if (!roi.id) continue;
          for (const group of roi.x_groups || []) {
            if (!group.id) continue;
            setGroupCalibMark(group.id, null);
            group.calib_mark = null;
            if (group.value_per_px != null) {
              group.value_per_px = undefined;
              await rpcClient.roiGroupUpdate(roi.id, group.id, { value_per_px: null, calib_mark: null });
            }
          }
        }

        // 2. 清空列级刻度
        for (const col of calibratedCols) {
          await rpcClient.clearColumnXTicks(col.col_index!);
          col.x_ticks = null;
        }

        callbacks.setHudNotice('已清空全部列与组的 X 刻度标定（回到未标定状态）');
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
      } catch (err) {
        callbacks.reportBackendFailure('清空全部列刻度', err);
      }
    },
    onClearAllColumns: async () => {
      try {
        await rpcClient.clearAllColumns();
        setSplitConfirmed(false);
        canvasComponent.data.columns = [];
        canvasComponent.data.activeTaxaId = '';
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.scheduleAutosave();
        callbacks.setHudNotice('已清空全部属种列', 2000);
      } catch (err) {
        callbacks.reportBackendFailure('清空全部列', err);
      }
    },
    onConfirmSplitColumns: async () => {
      await callbacks.flushPendingColumnBounds?.();
      if ((canvasComponent.data.columns ?? []).length === 0) {
        callbacks.reportBackendFailure('确认分列', new Error('当前没有任何属种列，请先点击「开始分列」或按 C 添加列。'));
        return;
      }
      try {
        const freshData = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(freshData);
        setSplitConfirmed(true);
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
        callbacks.setHudNotice(
          `已确认并应用 ${canvasComponent.data.columns.length} 个属种列划分，可执行「扫描匹配 taxa 名」或进入步骤 5。`,
          4000
        );
      } catch (err) {
        callbacks.reportBackendFailure('确认分列', err);
      }
    },
    onRedetectColumns: async () => {
      const rois = canvasComponent.data.rois ?? [];
      const activeRoi =
        rois.find((r) => r.id === canvasComponent.data.active_roi_id) || rois[0];
      if (!activeRoi) {
        callbacks.reportBackendFailure('开始分列', new Error('未找到有效的数据区域 (ROI)，请先在步骤 2 框选。'));
        return;
      }
      const targets = rois.length > 0 ? rois : [activeRoi];
      try {
        callbacks.setHudNotice('正在基于有效区自动分列，请稍候...', 3000);
        for (const r of targets) {
          const xlim = r.xlim || [canvasComponent.data.roi.xMin, canvasComponent.data.roi.xMax];
          const ylim = r.ylim || [canvasComponent.data.roi.yMin, canvasComponent.data.roi.yMax];
          if (!xlim || !ylim || xlim[1] <= xlim[0] || ylim[1] <= ylim[0]) {
            throw new Error(`ROI ${r.name || r.id || '(未命名)'} 尺寸无效，请先在步骤 2 框选。`);
          }
          await rpcClient.detectColumnsInRoi({
            ...r,
            xMin: xlim[0],
            xMax: xlim[1],
            yMin: ylim[0],
            yMax: ylim[1],
          });
        }
        const freshData = await rpcClient.getDiagramData();
        setSplitConfirmed(false);
        canvasComponent.loadNewDiagram(freshData);
        callbacks.setHudNotice(
          `已完成自动分列（共 ${freshData.columns.length} 列）。请在画布调整边界或增删列，完成后点击「确认分列」。`,
          5000
        );
        canvasComponent.requestRender();
        getInspector()?.updateData(canvasComponent.data);
        getSidebar()?.updateData(canvasComponent.data);
        getToolbar()?.updateHistoryState();
        callbacks.updateFooter();
        callbacks.scheduleAutosave();
      } catch (err) {
        callbacks.reportBackendFailure('开始分列', err);
      }
    },
    onExtractConsensusHorizons: async (params?: {
      mode?: string;
      adaptive_window?: boolean;
      tolerance_px?: number;
      min_taxa_support?: number;
    }) => {
      try {
        const cols = canvasComponent.data.columns || [];
        // 批量数字化会把每一列的补偿行数累加成一条提示：逐列弹 HUD 会刷屏，
        // 而一条都不弹就是静默改数据。
        let compensation = { brokenRows: 0, ambiguousRows: 0 };
        for (const col of cols) {
          if (!col.controlPoints || col.controlPoints.length === 0) {
            const { points, curvePoints, brokenRows, ambiguousRows } = await rpcClient.digitizeColumnWithStats(col.id);
            if (points.length > 0) {
              col.controlPoints = points;
              if (curvePoints && curvePoints.length > 0) {
                col.curvePoints = curvePoints;
              }
            }
            compensation = addCompensation(compensation, { brokenRows, ambiguousRows });
          }
        }
        const latest = (await rpcClient.call('samples.list', {})) as {
          samples?: SampleRowSnapshot[];
        };
        const prevSamples = (latest?.samples || []).map((s) => ({ ...s }));
        const callParams = {
          mode: params?.mode ?? 'dual',
          adaptive_window: params?.adaptive_window ?? true,
          tolerance_px: params?.tolerance_px ?? 2.5,
          min_taxa_support: params?.min_taxa_support ?? 1,
        };
        const res = await rpcClient.call<any, any>('samples.extractConsensus', callParams);
        if (res?.samples) {
          syncSamplesData(res.samples, res.samples_epoch);
          pushSamplesUndo(
            `提取共识采样层位（${res.samples.length} 层）`,
            prevSamples,
            res.samples as SampleRowSnapshot[],
            rpcClient,
            syncSamplesData
          );
          const modeLabel = callParams.mode === 'peaks' ? '仅波峰' : callParams.mode === 'dual' ? '双轨极性分离' : '混合兼容';
          const tolLabel = callParams.adaptive_window ? '自适应容差' : `容差 ${callParams.tolerance_px}px`;
          callbacks.setHudNotice(
            `已提取 ${res.samples.length} 个跨属种拐点共识采样层位（${modeLabel} · ${tolLabel}）。`
            + compensationNote(compensation),
            4000
          );
        }
      } catch (err) {
        callbacks.reportBackendFailure('提取采样层位', err);
      }
    },
    onClearHorizons: async () => {
      try {
        const res = await rpcClient.call<Record<string, never>, { samples_epoch?: number }>('samples.clear', {});
        canvasComponent.data.samples = [];
        if (typeof res?.samples_epoch === 'number') {
          (canvasComponent.data as { samples_epoch?: number }).samples_epoch = res.samples_epoch;
        }
        getInspector()?.updateData(canvasComponent.data);
        canvasComponent.requestRender();
        callbacks.setHudNotice('已清空全部采样层位');
      } catch (err) {
        callbacks.reportBackendFailure('清空层位', err);
      }
    },
    onPreviewYCalibrationPx: (topPx: number | null, bottomPx: number | null) => {
      canvasComponent.data.calibration.top_px = topPx;
      canvasComponent.data.calibration.bottom_px = bottomPx;
      const existingMarks = canvasComponent.getYCalibMarks();
      const railX = Math.max(20, canvasComponent.data.roi.xMin - 24);
      const nextMarks: Point2D[] = [];
      if (topPx !== null) {
        nextMarks.push({ x: existingMarks[0]?.x ?? railX, y: topPx });
      }
      if (bottomPx !== null) {
        nextMarks.push({ x: existingMarks[1]?.x ?? railX, y: bottomPx });
      }
      canvasComponent.setYCalibMarks(nextMarks);
    },
    onSubmitYCalibration: (topPx: number, topValue: number, bottomPx: number, bottomValue: number, unit: string, primaryAxis?: string) => {
      const existingMarks = canvasComponent.getYCalibMarks();
      const railX = Math.max(20, canvasComponent.data.roi.xMin - 24);
      void callbacks.applyDepthCalibration(
        [
          { x: existingMarks[0]?.x ?? railX, y: topPx },
          { x: existingMarks[1]?.x ?? railX, y: bottomPx },
        ],
        [topValue, bottomValue],
        unit,
        primaryAxis
      );
    },
    onClearYCalibration: () => {
      canvasComponent.setYCalibMarks([]);
      canvasComponent.data.calibration = {
        top_px: null,
        top_cm: null,
        bottom_px: null,
        bottom_cm: null,
        unit: canvasComponent.data.calibration?.unit ?? '',
        primaryAxis: canvasComponent.data.calibration?.primaryAxis ?? 'age',
        isCalibrated: false,
      };
      canvasComponent.requestRender();
      getInspector()?.updateData(canvasComponent.data);
      getSidebar()?.updateData(canvasComponent.data);
      callbacks.updateFooter();
      callbacks.setHudNotice('Y 轴标定已重设（清空回到未标定）');
    },
    onRoiCommitted: (roi: DataRoi) => {
      void cleanupManager.commitRoi(roi);
    },
    onDeleteSelectedPoint: (colId: string, pointId: string) => {
      const col = canvasComponent.data.columns.find((c) => c.id === colId);
      if (!col) return;
      canvasComponent.recordControlPointsBeforeEdit(col.id);
      col.controlPoints = col.controlPoints.filter((p) => p.id !== pointId);
      canvasComponent.commitControlPoints(col.id);
      canvasComponent.requestRender();
    },
    rpcClient,
  };
}
