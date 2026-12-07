import { RpcClient } from './RpcClient';
import { GeologyCanvas } from '../components/GeologyCanvas';
import { Sidebar } from '../components/Sidebar';
import { Inspector } from '../components/Inspector';
import { Toolbar } from '../components/Toolbar';
// 直接取定义处，别从 `../main` 借道：那会让 main ↔ SidebarBridge 形成循环依赖
// （main 装配它、它又反过来 import main 的 re-export），运行时顺序一变就抛
// "Cannot access before initialization"。定义在 ProvenanceGate，main 只是转发。
import { reportBackendFailure } from './ProvenanceGate';
import { undoStack, refreshUndoButtons } from '../core/undoRuntime';
import { makeRenameUndo, makeValueUndo } from '../core/undoActions';
import { pushDigitizedControlPointsUndo } from './InspectorBridge';
import { compensationNote } from '../core/compensationNote';
import { runBatchDigitize } from '../core/batchDigitize';
import { showConfirmDialog } from '../ui/confirm';

export interface SidebarBridgeParams {
  rpcClient: RpcClient;
  canvasComponent: GeologyCanvas;
  getSidebar: () => Sidebar | undefined;
  getInspector: () => Inspector | undefined;
  getToolbar: () => Toolbar | undefined;
  updateFooter: () => void;
  scheduleAutosave: () => void;
  setSidebarCollapsed: (collapsed: boolean) => void;
  setHudNotice: (text: string, duration?: number) => void;
}

export function createSidebarCallbacks(p: SidebarBridgeParams) {
  const runSingleRedigitize = async (taxaId: string, resetManual: boolean): Promise<void> => {
    const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
    if (!col) return;
    if (col.isLocked) {
      p.setHudNotice(`列 [${col.name}] 已锁定，请先解锁再操作。`, 3000);
      return;
    }
    const prevPoints = col.controlPoints.map((pt) => ({ ...pt }));
    try {
      const { points, curvePoints, brokenRows, ambiguousRows } = await p.rpcClient.digitizeColumnWithStats(col.id, {
        resetManual,
      });
      if (points.length > 0) {
        col.controlPoints = points;
        if (curvePoints && curvePoints.length > 0) {
          col.curvePoints = curvePoints;
        }
        pushDigitizedControlPointsUndo(p.rpcClient, p.canvasComponent, col, prevPoints, () => {
          p.canvasComponent.requestRender();
          p.getSidebar()?.updateData(p.canvasComponent.data);
          p.getInspector()?.updateData(p.canvasComponent.data);
          p.updateFooter();
          p.scheduleAutosave();
        });
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        const verb = resetManual ? '已重置识别' : '轮廓与拐点已重新识别';
        p.setHudNotice(
          `属种 [${col.name}] ${verb}。` + compensationNote({ brokenRows, ambiguousRows }),
          compensationNote({ brokenRows, ambiguousRows }) ? 6000 : 3000
        );
      }
    } catch (err) {
      reportBackendFailure(resetManual ? '属种重置识别' : '属种轮廓重识别', err);
    }
  };

  const runBatchRedigitize = async (taxaIds: string[], resetManual: boolean): Promise<void> => {
    if (!taxaIds || taxaIds.length === 0) return;
    const allTargets = taxaIds
      .map((tid) => p.canvasComponent.data.columns.find((c) => c.id === tid))
      .filter((c): c is NonNullable<typeof c> => Boolean(c));
    const targets = allTargets.filter((c) => !c.isLocked);
    const skippedLocked = allTargets.length - targets.length;
    if (targets.length === 0) {
      if (skippedLocked > 0) {
        p.setHudNotice(`所选 ${skippedLocked} 列均已锁定，未执行操作。`, 3000);
      }
      return;
    }
    const actionLabel = resetManual ? '重置识别' : '重新识别';
    const lockNote = skippedLocked > 0 ? `（已跳过 ${skippedLocked} 个锁定列）` : '';
    try {
      const summary = await runBatchDigitize({
        columns: targets,
        digitizeOne: (tid) => p.rpcClient.digitizeColumnWithStats(tid, { resetManual }),
        onProgress: (done, total, name) => {
          p.setHudNotice(`正在${actionLabel}第 ${done}/${total} 列：${name}`, 2500);
        },
        onColumnDone: () => {
          p.canvasComponent.requestRender();
        },
      });
      p.canvasComponent.requestRender();
      p.getSidebar()?.updateData(p.canvasComponent.data);
      p.getInspector()?.updateData(p.canvasComponent.data);
      const note = compensationNote({
        brokenRows: summary.brokenRows,
        ambiguousRows: summary.ambiguousRows,
      });
      if (summary.aborted) {
        p.setHudNotice(
          `已中止批量${actionLabel}：已完成 ${summary.completed}/${summary.total} 列（已完成的列已保留）。`,
          5000
        );
      } else {
        p.setHudNotice(
          `已为所选 ${summary.completed} 列批量${actionLabel}轮廓与拐点${lockNote}。` + note,
          note ? 6000 : 3500
        );
      }
    } catch (err) {
      reportBackendFailure(`批量${actionLabel}轮廓与拐点`, err);
    }
  };

  return {
    onSelectTaxa: (taxaId: string) => {
      p.canvasComponent.setActiveTaxa(taxaId);
      p.canvasComponent.scrollToColumn(taxaId);
      p.updateFooter();
    },
    onToggleVisible: (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (col) {
        col.visible = !col.visible;
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
      }
    },
    onToggleLock: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
      const nextLocked = !Boolean(col.isLocked);
      try {
        await p.rpcClient.updateColumn(colIndex, { isLocked: nextLocked });
        col.isLocked = nextLocked;
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.scheduleAutosave();
        p.setHudNotice(
          nextLocked
            ? `已锁定列 [${col.name}]（批量重识别将自动跳过，画布防误改）。`
            : `已解锁列 [${col.name}]。`,
          3000
        );
      } catch (err) {
        reportBackendFailure(nextLocked ? '锁定列' : '解锁列', err);
      }
    },
    onUpdateTaxaColor: (taxaId: string, color: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (col) {
        col.color = color;
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
      }
    },
    onChangePlotType: (taxaId: string, plotType: any) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      // 必须落库。旧实现只改本地镜像 `col.plotType`，下一次 `getDiagramData`
      // 回填就把它抹掉（用户看到的正是「点了形态又变回去」）。
      // `null` = 清除列级覆盖、回到组级形态（组是单一事实源）。
      const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
      const colId = col.id;
      const prevPlotType = col.plot_type ?? null;
      const applyPlotType = async (pt: typeof plotType): Promise<void> => {
        await p.rpcClient.updateColumn(colIndex, { plot_type: pt });
        const fresh = await p.rpcClient.getDiagramData();
        p.canvasComponent.loadNewDiagram(fresh);
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.updateFooter();
        p.scheduleAutosave();
      };
      void (async () => {
        try {
          await p.rpcClient.updateColumn(colIndex, { plot_type: plotType });
        } catch (err) {
          reportBackendFailure('保存属种形态', err);
          p.getSidebar()?.updateData(p.canvasComponent.data);
          return;
        }
        col.plot_type = plotType;
        undoStack.push(
          makeValueUndo(
            plotType
              ? `切换形态 ${col.name} → ${plotType}`
              : `重置形态 ${col.name} 跟随组`,
            prevPlotType,
            plotType,
            applyPlotType,
            async () => {
              const fresh = await p.rpcClient.getDiagramData();
              const target = fresh.columns.find((c) => c.id === colId);
              return (target?.plot_type ?? null) as typeof plotType;
            }
          )
        );
        refreshUndoButtons({
          canUndo: undoStack.state.canUndo,
          canRedo: undoStack.state.canRedo,
        });
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.setHudNotice(
          plotType
            ? `已将属种 [${col.name}] 图形形态切换为: ${String(plotType).toUpperCase()}`
            : `属种 [${col.name}] 已改为跟随组形态`
        );
      })();
    },
    onRenameTaxa: (taxaId: string, newName: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      const prevName = col.name ?? '';
      col.name = newName;
      col.species = newName;
      p.canvasComponent.requestRender();
      p.getInspector()?.updateData(p.canvasComponent.data);
      p.getToolbar()?.updateHistoryState();
      p.updateFooter();
      p.scheduleAutosave();
      void (async () => {
        try {
          await p.rpcClient.renameColumn(taxaId, newName);
          p.getToolbar()?.updateHistoryState();
          // U3：把改名登记为**可撤销动作**（逆操作 = 用同一个 renameColumn 写回旧名）。
          // 只有后端确认写入成功后才 push；逆操作自己刷后端状态，verify 也读后端。
          if (prevName && prevName !== newName) {
            const refreshFromBackend = async () => {
              const fresh = await p.rpcClient.getDiagramData();
              p.canvasComponent.loadNewDiagram(fresh);
              p.getSidebar()?.updateData(p.canvasComponent.data);
              p.getInspector()?.updateData(p.canvasComponent.data);
              p.updateFooter();
            };
            undoStack.push(
              makeRenameUndo(
                'column',
                taxaId,
                prevName,
                newName,
                async (name) => {
                  await p.rpcClient.renameColumn(taxaId, name);
                  await refreshFromBackend();
                },
                async () => {
                  const fresh = await p.rpcClient.getDiagramData();
                  const col = (fresh.columns || []).find((c) => c.id === taxaId);
                  return col?.name ?? '';
                }
              )
            );
          }
          refreshUndoButtons({
            canUndo: undoStack.state.canUndo,
            canRedo: false,
          });
          p.setHudNotice(`属种已更名为: ${newName}`);
        } catch (err) {
          col.name = prevName;
          col.species = prevName;
          (document.activeElement as HTMLElement | null)?.blur?.();
          p.canvasComponent.requestRender();
          p.getSidebar()?.updateData(p.canvasComponent.data);
          p.getInspector()?.updateData(p.canvasComponent.data);
          reportBackendFailure('属种改名', err);
        }
      })();
    },
    onToggleCollapse: (collapsed: boolean) => {
      p.setSidebarCollapsed(collapsed);
    },
    onInsertGapColumn: (afterTaxaId: string) => {
      const cols = p.canvasComponent.data.columns;
      const maxW = p.canvasComponent.data.imageWidth || 8000;
      const curIdx = cols.findIndex((c) => c.id === afterTaxaId);
      const insertAt = curIdx !== -1 ? curIdx + 1 : cols.length;
      const refCol = curIdx !== -1 ? cols[curIdx] : cols[cols.length - 1];
      const rawStartX = refCol ? refCol.endX : p.canvasComponent.data.roi.xMin;
      const width = Math.min(60, Math.max(20, refCol ? refCol.endX - refCol.startX : 60));
      const startX = Math.min(rawStartX, maxW - width);
      const endX = Math.min(startX + width, maxW);

      const newCol = {
        id: `col_${Date.now()}_gap`,
        name: `Gap_Col_${insertAt + 1}`,
        color: '#94a3b8',
        startX: startX,
        endX: endX,
        unit: '%',
        visible: true,
        isLocked: false,
        controlPoints: [],
        plot_type: 'area' as const,
        scale_type: 'linear' as const,
      };
      cols.splice(insertAt, 0, newCol);
      p.canvasComponent.setActiveTaxa(newCol.id);
      p.canvasComponent.requestRender();
      p.getSidebar()?.updateData(p.canvasComponent.data);
      p.getInspector()?.updateData(p.canvasComponent.data);
      p.getToolbar()?.updateHistoryState();
      p.updateFooter();
      p.setHudNotice(`已插入空白间隔列: ${newCol.name}`);
    },
    onDigitizeColumn: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      const prevPoints = col.controlPoints.map((pt) => ({ ...pt }));
      try {
        const { points, curvePoints, brokenRows, ambiguousRows } = await p.rpcClient.digitizeColumnWithStats(col.id);
        if (points.length > 0) {
          col.controlPoints = points;
          if (curvePoints && curvePoints.length > 0) {
            col.curvePoints = curvePoints;
          }
          pushDigitizedControlPointsUndo(p.rpcClient, p.canvasComponent, col, prevPoints, () => {
            p.canvasComponent.requestRender();
            p.getSidebar()?.updateData(p.canvasComponent.data);
            p.getInspector()?.updateData(p.canvasComponent.data);
            p.updateFooter();
            p.scheduleAutosave();
          });
          p.canvasComponent.requestRender();
          p.getSidebar()?.updateData(p.canvasComponent.data);
          p.getInspector()?.updateData(p.canvasComponent.data);
          p.setHudNotice(
            `属种 [${col.name}] 轮廓与拐点已重新识别。`
            + compensationNote({ brokenRows, ambiguousRows }),
            compensationNote({ brokenRows, ambiguousRows }) ? 6000 : 3000
          );
        }
      } catch (err) {
        reportBackendFailure('属种轮廓重识别', err);
      }
    },
    onRedigitizeColumn: async (taxaId: string) => {
      await runSingleRedigitize(taxaId, false);
    },
    onResetDigitizeColumn: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      if (col.isLocked) {
        p.setHudNotice(`列 [${col.name}] 已锁定，请先解锁再重置。`, 3000);
        return;
      }
      const confirmed = await showConfirmDialog(
        '重置识别',
        `确定清空属种 [${col.name}] 所有手工增删改的锚点，并按当前提取参数重新识别吗？`,
        {
          confirmText: '确认重置',
          cancelText: '取消',
          destructive: true,
        }
      );
      if (!confirmed) return;
      await runSingleRedigitize(taxaId, true);
    },
    onClearColumnPoints: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      if (col.isLocked) {
        p.setHudNotice(`列 [${col.name}] 已锁定，请先解锁再清空控制点。`, 3000);
        return;
      }
      const confirmed = await showConfirmDialog(
        '清空控制点（转纯手动）',
        `确定清空属种 [${col.name}] 的全部控制点吗？清空后可直接按 A 键手动描点。`,
        {
          confirmText: '确认清空',
          cancelText: '取消',
          destructive: true,
        }
      );
      if (!confirmed) return;
      try {
        await p.rpcClient.clearColumnPoints(col.id);
        col.controlPoints = [];
        col.curvePoints = [];
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.updateFooter();
        p.scheduleAutosave();
        p.setHudNotice(`已清空 [${col.name}] 的控制点，请按 A 键手动描点，完成后可点击锁图标锁定。`, 4500);
      } catch (err) {
        reportBackendFailure('清空列控制点', err);
      }
    },
    onExtractTurningPoints: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col) return;
      const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
      const prevPoints = col.controlPoints.map((pt) => ({ ...pt }));
      try {
        const res = await p.rpcClient.call<
          { col_index?: number },
          { success?: boolean; columns_updated?: number[]; message?: string }
        >('algorithm.extractTurningPoints', { col_index: colIndex });
        if (res?.success !== true) {
          throw new Error(res?.message || 'algorithm.extractTurningPoints 未返回 success=true');
        }
        const fresh = await p.rpcClient.getDiagramData();
        const freshCol = fresh.columns?.find((c: any) => c.id === col.id);
        if (freshCol && freshCol.controlPoints) {
          col.controlPoints = freshCol.controlPoints;
        }
        pushDigitizedControlPointsUndo(p.rpcClient, p.canvasComponent, col, prevPoints, () => {
          p.canvasComponent.requestRender();
          p.getSidebar()?.updateData(p.canvasComponent.data);
          p.getInspector()?.updateData(p.canvasComponent.data);
          p.updateFooter();
          p.scheduleAutosave();
        });
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.setHudNotice(`已为属种 [${col.name}] 自动提取峰谷控制点（手工点保留）。`);
      } catch (err) {
        reportBackendFailure('自动提取峰谷', err);
      }
    },
    onRedigitizeAllColumns: async (resetManual: boolean = false) => {
      if (resetManual) {
        try {
          const res = await p.rpcClient.redigitizeAllColumns(true);
          if (res && res.success) {
            const freshData = await p.rpcClient.getDiagramData();
            p.canvasComponent.loadNewDiagram(freshData);
            p.getSidebar()?.updateData(p.canvasComponent.data);
            p.getInspector()?.updateData(p.canvasComponent.data);
            const lockNote =
              res.skipped_locked_count && res.skipped_locked_count > 0
                ? `（已跳过 ${res.skipped_locked_count} 个锁定列）`
                : '';
            p.setHudNotice(`已重设 ${res.columns_count} 列的轮廓线与拐点${lockNote}。`, 4000);
          }
        } catch (err) {
          reportBackendFailure('重设所有列轮廓与拐点', err);
        }
        return;
      }
      const allCols = [...p.canvasComponent.data.columns];
      const cols = allCols.filter((c) => !c.isLocked);
      const skippedLocked = allCols.length - cols.length;
      if (cols.length === 0) {
        if (skippedLocked > 0) {
          p.setHudNotice(`全部 ${skippedLocked} 列均已锁定，未执行重识别。`, 3500);
        }
        return;
      }
      const lockNote = skippedLocked > 0 ? `（已跳过 ${skippedLocked} 个锁定列）` : '';
      try {
        const summary = await runBatchDigitize({
          columns: cols,
          digitizeOne: (tid) => p.rpcClient.digitizeColumnWithStats(tid),
          onProgress: (done, total, name) => {
            p.setHudNotice(`正在数字化第 ${done}/${total} 列：${name}`, 2500);
          },
          onColumnDone: () => {
            p.canvasComponent.requestRender();
          },
        });
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        const note = compensationNote({
          brokenRows: summary.brokenRows,
          ambiguousRows: summary.ambiguousRows,
        });
        if (summary.aborted) {
          p.setHudNotice(
            `已中止批量数字化：已完成 ${summary.completed}/${summary.total} 列（已完成的列已保留）。`,
            5000
          );
        } else {
          p.setHudNotice(
            `已重设 ${summary.completed} 列的轮廓线与拐点${lockNote}。` + note,
            note ? 6000 : 4000
          );
        }
      } catch (err) {
        reportBackendFailure('重设所有列轮廓与拐点', err);
      }
    },
    onDeleteColumn: async (taxaId: string) => {
      const col = p.canvasComponent.data.columns.find((c) => c.id === taxaId);
      if (!col || p.canvasComponent.data.columns.length <= 1) return;
      const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
      try {
        await p.rpcClient.removeColumn(colIndex);
        const fresh = await p.rpcClient.getDiagramData();
        p.canvasComponent.loadNewDiagram(fresh);
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.updateFooter();
        p.setHudNotice(`已删除属种列 [${col.name}]。`);
      } catch (err) {
        reportBackendFailure('删除列', err);
      }
    },
    onBatchChangePlotType: async (taxaIds: string[], plotType: any) => {
      if (!taxaIds || taxaIds.length === 0) return;
      try {
        for (const tid of taxaIds) {
          const col = p.canvasComponent.data.columns.find((c) => c.id === tid);
          if (!col) continue;
          const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
          await p.rpcClient.updateColumn(colIndex, { plot_type: plotType });
          col.plot_type = plotType;
        }
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        const typeName = plotType ? String(plotType).toUpperCase() : '跟随组';
        p.setHudNotice(`已将所选 ${taxaIds.length} 列形态批量切换为: ${typeName}`, 3000);
      } catch (err) {
        reportBackendFailure('批量切换形态', err);
      }
    },
    onBatchDigitizeColumns: async (taxaIds: string[]) => {
      if (!taxaIds || taxaIds.length === 0) return;
      const targets = taxaIds
        .map((tid) => p.canvasComponent.data.columns.find((c) => c.id === tid))
        .filter((c): c is NonNullable<typeof c> => Boolean(c));
      if (targets.length === 0) return;
      try {
        const summary = await runBatchDigitize({
          columns: targets,
          digitizeOne: (tid) => p.rpcClient.digitizeColumnWithStats(tid),
          onProgress: (done, total, name) => {
            p.setHudNotice(`正在数字化第 ${done}/${total} 列：${name}`, 2500);
          },
          onColumnDone: () => {
            p.canvasComponent.requestRender();
          },
        });
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        const note = compensationNote({
          brokenRows: summary.brokenRows,
          ambiguousRows: summary.ambiguousRows,
        });
        if (summary.aborted) {
          p.setHudNotice(
            `已中止批量取数：已完成 ${summary.completed}/${summary.total} 列（已完成的列已保留）。`,
            5000
          );
        } else {
          p.setHudNotice(
            `已完成 ${summary.completed} 列批量数字化取数。` + note,
            note ? 6000 : 3500
          );
        }
      } catch (err) {
        reportBackendFailure('批量取数', err);
      }
    },
    onBatchRedigitizeColumns: async (taxaIds: string[]) => {
      await runBatchRedigitize(taxaIds, false);
    },
    onBatchResetDigitizeColumns: async (taxaIds: string[]) => {
      if (!taxaIds || taxaIds.length === 0) return;
      const confirmed = await showConfirmDialog(
        '批量重置识别',
        `确定清空所选 ${taxaIds.length} 列所有手工增删改的锚点，并按当前提取参数重新识别吗？`,
        {
          confirmText: '确认批量重置',
          cancelText: '取消',
          destructive: true,
        }
      );
      if (!confirmed) return;
      await runBatchRedigitize(taxaIds, true);
    },
    onBatchExtractTurningPoints: async (taxaIds: string[]) => {
      if (!taxaIds || taxaIds.length === 0) return;
      let successCount = 0;
      try {
        for (const tid of taxaIds) {
          const col = p.canvasComponent.data.columns.find((c) => c.id === tid);
          if (!col) continue;
          const colIndex = col.col_index ?? p.canvasComponent.data.columns.indexOf(col);
          const res = await p.rpcClient.call<
            { col_index?: number },
            { success?: boolean; columns_updated?: number[]; message?: string }
          >('algorithm.extractTurningPoints', { col_index: colIndex });
          if (res?.success === true) successCount++;
        }
        const fresh = await p.rpcClient.getDiagramData();
        for (const tid of taxaIds) {
          const col = p.canvasComponent.data.columns.find((c) => c.id === tid);
          const freshCol = fresh.columns?.find((c: any) => c.id === tid);
          if (col && freshCol && freshCol.controlPoints) {
            col.controlPoints = freshCol.controlPoints;
          }
        }
        p.canvasComponent.requestRender();
        p.getSidebar()?.updateData(p.canvasComponent.data);
        p.getInspector()?.updateData(p.canvasComponent.data);
        p.setHudNotice(`已为所选 ${successCount} 列批量自动提取峰谷控制点（手工点保留）。`, 3500);
      } catch (err) {
        reportBackendFailure('批量提取峰谷', err);
      }
    },
  };
}
