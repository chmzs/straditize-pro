import './style.css';
import { RpcClient } from './services/RpcClient';
import { HistoryManager } from './core/HistoryManager';
import { undoStack, refreshUndoButtons, bindUndoButtons, pushSamplesUndo } from './core/undoRuntime';
import { roundPx } from './core/axisStroke';

/** 后端 `controlPoints` 的读取形态（row 可能是 y 的别名，见 types/pollen.ts）。 */
interface ControlPointLike {
  row?: number;
  y?: number;
  x: number;
  manual?: boolean;
  source?: string;
}

/** 用后端权威 `control_points` 对齐前端锚点数组，保证画布圆点与后端曲线 1:1 同源无悬空。 */
function reconcileControlPoints(
  existing: ControlPoint[],
  serverPts: Array<{ row: number; x: number; manual?: boolean; source?: string }>,
  colId: string
): ControlPoint[] {
  const byRow = new Map<number, ControlPoint>();
  for (const pt of existing) {
    const r = Math.round(pt.y);
    const prev = byRow.get(r);
    if (!prev || (pt.isManual === true && prev.isManual !== true)) {
      byRow.set(r, pt);
    }
  }
  return serverPts.map((sp, i) => {
    const r = Math.round(sp.row);
    const matched = byRow.get(r);
    const isManual = sp.manual !== undefined ? Boolean(sp.manual) : Boolean(matched?.isManual);
    return {
      id: matched?.id ?? `cp_srv_${colId}_${r}_${i}`,
      x: Number(sp.x),
      y: r,
      type: isManual ? 'manual' : matched?.type && matched.type !== 'manual' ? matched.type : 'peak',
      isManual,
      ...(sp.source ? { source: sp.source } : {}),
      ...(matched?.createdAt ? { createdAt: matched.createdAt } : {}),
    };
  });
}
import {
  makeCalibrationUndo,
  makeCollectionAddUndo,
  makeControlPointsUndo,
  makeValueUndo,
  type ControlPointWriteback,
} from './core/undoActions';
import { GeologyCanvas } from './components/GeologyCanvas';
import { setGroupCalibMark, getGroupCalibMark } from './components/canvas/groupCalibMarks';
import { resolveColumnGroup } from './core/columnGroup';
import { resolveAxisStroke } from './core/axisStroke';
import { handleTickPicked } from './components/steps/XTicksPanel';
import { setSplitConfirmed } from './components/steps/NamingPanel';
import { setQaAggregateConsumer } from './components/steps/QaPanel';
import { Toolbar } from './components/Toolbar';
import { Sidebar } from './components/Sidebar';
import { PropertyPanel } from './components/PropertyPanel';
import { ExportModal } from './components/ExportModal';
import { ProjectManager } from './core/ProjectManager';
import { calUnitLabel } from './core/calUnit';
import { Inspector } from './components/Inspector';
import { ResizeRoiCommand } from './core/Commands';
import { AgeDepthModal } from './components/AgeDepthModal';
import { MetadataModal } from './components/MetadataModal';
import { OcrReviewModal } from './components/OcrReviewModal';
import { SettingsModal } from './components/SettingsModal';
import { AboutModal } from './components/AboutModal';
import { AuthModal } from './components/AuthModal';
import {
  ControlPoint,
  DataRoi,
  DiagramCalibration,
  DiagramData,
  Point2D,
} from './types/pollen';
import { onLocaleChange, applyLocaleToDocument, t } from './i18n';
import { STAGE } from './core/WorkflowStage';
import { WorkflowStage, WORKFLOW_STAGES } from './types/workflow';
import { ShortcutService } from './services/ShortcutService';
import { FileLoaderService } from './services/FileLoaderService';
import { WorkflowController } from './services/WorkflowController';
import { CleanupManager } from './services/CleanupManager';
import { createInspectorCallbacks } from './services/InspectorBridge';
import { createHistoryHandlers, createToolbarCallbacks } from './services/ToolbarBridge';
import { createSidebarCallbacks } from './services/SidebarBridge';
import { registerWebMcpAndInspectionHandles } from './services/WebMcpBridge';
import { applyTheme, createFooterDom, createHudDom, createWorkspaceDom } from './app/dom';
import { installModalEscape } from './app/modalEsc';
import { createFooterUpdater } from './app/footer';
import { setupDraftRecovery } from './app/draftRecovery';
import { setupScaleSync } from './app/scaleSync';
import { notifyError } from './ui/feedback';
import { refreshOpenExportModal } from './components/ExportModal';
import { installBeforeUnloadGuard } from './app/lifecycle';
import {
  showProvenanceGate,
  reportBackendFailure,
  ensureDataProvenance,
  mountProvenanceBanner,
} from './services/ProvenanceGate';
import { installDiagRecorder } from './devtools/diagRecorder';
import { ErrorReporter } from './services/ErrorReporter';
export { reportBackendFailure };

async function bootstrap() {
  // 开发诊断记录器：默认关闭，仅 ?diag=1 或 localStorage['straditize.diag']==='1' 时启用。
  // 必须在任何 RPC 之前安装，否则会漏掉启动阶段的 getDiagramData 往返。
  installDiagRecorder();
  const appContainer = document.getElementById('app');
  if (!appContainer) throw new Error('Missing #app container');

  applyLocaleToDocument();

  applyTheme();

  const rpcClient = new RpcClient();
  ErrorReporter.install(rpcClient);
  let authModalInstance: AuthModal | null = null;
  rpcClient.onAuthRequired(() => {
    const gate = document.getElementById('provenance-gate');
    if (gate) gate.remove();
    if (!authModalInstance) {
      authModalInstance = new AuthModal(rpcClient, () => {
        authModalInstance = null;
        window.location.reload();
      });
      authModalInstance.show();
    }
  });

  await ensureDataProvenance(rpcClient);
  if (rpcClient.isAuthNeeded()) return;

  mountProvenanceBanner(rpcClient);

  let initialData: DiagramData;
  try {
    initialData = await rpcClient.getDiagramData();
  } catch (err) {
    console.error('[bootstrap] 初始工程数据获取失败:', err);
    showProvenanceGate((err as Error).message || t('error.unknown')).then(() => window.location.reload());
    return;
  }

  try {
    const synced = await rpcClient.syncCustomTaxaToGlossary();
    if (synced > 0) {
      console.info(`[bootstrap] 已载入 ${synced} 条用户自定义属种词汇`);
    }
  } catch (err) {
    console.warn('[bootstrap] 自定义词汇表同步失败（不影响主流程）:', err);
  }

  const history = new HistoryManager(500);
  history.reset(initialData.columns, initialData.activeTaxaId, initialData.calibration, initialData.roi);

  const AUTOSAVE_KEY = 'straditize_autosave_draft_v2';
  let autosaveTimer: number | null = null;
  function scheduleAutosave() {
    if (autosaveTimer) clearTimeout(autosaveTimer);
    autosaveTimer = window.setTimeout(() => {
      try {
        const epoch = (canvasComponent.data as { session_epoch?: number }).session_epoch;
        const draft = {
          timestamp: Date.now(),
          session_epoch: typeof epoch === 'number' ? epoch : 0,
          data: canvasComponent.data,
        };
        localStorage.setItem(AUTOSAVE_KEY, JSON.stringify(draft));
      } catch {
        // ignore quota error
      }
    }, 1000);
  }

  installBeforeUnloadGuard(history);

  let sidebar: any = null;
  let inspector: any = null;
  let toolbar: any = null;

  const { workspace, canvasWrapper, leftDrawerTab, rightDrawerTab, updateDrawers } =
    createWorkspaceDom();

  const SIDEBAR_COLLAPSED_KEY = 'straditize_sidebar_collapsed';
  const INSPECTOR_COLLAPSED_KEY = 'straditize_inspector_collapsed';

  const initialSidebarCollapsed = localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === 'true';
  const initialInspectorCollapsed = localStorage.getItem(INSPECTOR_COLLAPSED_KEY) === 'true';

  function setSidebarCollapsed(collapsed: boolean) {
    if (sidebar) sidebar.setCollapsed(collapsed);
    leftDrawerTab.style.display = collapsed ? 'flex' : 'none';
    if (toolbar) toolbar.setSidebarActive(!collapsed);
    localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(collapsed));
    setHudNotice(collapsed ? t('hud.sidebarCollapsed') : t('hud.sidebarExpanded'), 2000);
    canvasComponent.handleResize();
  }

  function setInspectorCollapsed(collapsed: boolean) {
    if (inspector) inspector.setCollapsed(collapsed);
    rightDrawerTab.style.display = collapsed ? 'flex' : 'none';
    if (toolbar) toolbar.setInspectorActive(!collapsed);
    localStorage.setItem(INSPECTOR_COLLAPSED_KEY, String(collapsed));
    setHudNotice(collapsed ? t('hud.inspectorCollapsed') : t('hud.inspectorExpanded'), 2000);
    canvasComponent.handleResize();
  }

  function toggleSidebar() {
    setSidebarCollapsed(!sidebar?.getIsCollapsed());
  }

  function toggleInspector() {
    setInspectorCollapsed(!inspector?.getIsCollapsed());
  }

  leftDrawerTab.addEventListener('click', () => setSidebarCollapsed(false));
  rightDrawerTab.addEventListener('click', () => setInspectorCollapsed(false));

  const hud = createHudDom();
  canvasWrapper.appendChild(hud);
  // 全局 Esc 关闭最上层模态（各模态自己手写 backdrop，没有统一基类）
  installModalEscape();

  let hudTimer: number | null = null;
  const getDefaultHudText = () =>
    canvasComponent.workflowStage === STAGE.CLEANUP ? t('hud.cleanup') : t('hud.default');

  /**
   * 有新内容就把淡化动画**重头放一遍**（恢复完全不透明，6 秒后再淡）。
   *
   * 不做 `classList.add/is-dim` + 定时器：DOM 重建会换掉 `#canvas-hud` 节点，旧节点上的
   * class 随节点一起消失（实测出现过"class 加上了、页面上没变"）。动画跟着元素走，
   * 重放靠 `animation: none` → 强制回流 → 复原，节点重建后也自然重新计时。
   */
  function wakeHud(): void {
    const hud = document.getElementById('canvas-hud');
    if (!hud) return;
    hud.style.animation = 'none';
    // 强制回流，否则同一帧内改回 animation 不会重启动画
    void hud.offsetWidth;
    hud.style.animation = '';
  }

  function setHudNotice(text: string, duration: number = 3000) {
    const hudTextEl = document.getElementById('hud-text');
    if (!hudTextEl) return;
    hudTextEl.textContent = text;

    wakeHud();

    if (hudTimer) clearTimeout(hudTimer);
    hudTimer = window.setTimeout(() => {
      hudTextEl.textContent = getDefaultHudText();
      hudTimer = null;
    }, duration);
  }

  // 启动即排一次淡化：默认帮助文本不该永久压在图上。
  wakeHud();

  const footer = createFooterDom(initialData);

  const cleanupManager = new CleanupManager(
    rpcClient,
    null as any, // 稍后绑入 canvasComponent
    () => sidebar,
    () => inspector,
    () => toolbar,
    {
      setHudNotice,
      reportBackendFailure,
      updateFooter: () => updateFooter(),
    }
  );

  const historyHandlers = createHistoryHandlers({
    getCanvas: () => canvasComponent,
    cleanupManager,
    getToolbar: () => toolbar,
    reportBackendFailure,
  });

  let columnBoundsCommitQueue: Promise<void> = Promise.resolve();
  let columnBoundsCommitVersion = 0;

  const commitSampleHorizons = async (
    undoLabel: string,
    errorTitle: string,
    buildNext: (
      prev: Array<{ row_px: number; depth?: number | null; source: string; [k: string]: unknown }>
    ) => Array<{ row_px: number; depth?: number | null; source: string; [k: string]: unknown }> | null
  ): Promise<void> => {
    type SampleRow = { row_px: number; depth?: number | null; source: string; [k: string]: unknown };
    const syncSamples = (samples: SampleRow[], epoch?: number): void => {
      canvasComponent.data.samples = samples as typeof canvasComponent.data.samples;
      if (typeof epoch === 'number') {
        (canvasComponent.data as { samples_epoch?: number }).samples_epoch = epoch;
      }
      canvasComponent.requestRender();
      inspector?.updateData(canvasComponent.data);
      updateFooter();
      scheduleAutosave();
    };
    try {
      const latest = (await rpcClient.call('samples.list', {})) as {
        samples?: SampleRow[];
        samples_epoch?: number;
      };
      const prevSamples = (latest.samples || []).map((s) => ({ ...s }));
      const nextSamples = buildNext(prevSamples);
      if (!nextSamples) return;
      const res = (await rpcClient.call('samples.set', {
        samples: nextSamples,
        ...(typeof latest.samples_epoch === 'number' ? { expected_epoch: latest.samples_epoch } : {}),
      })) as { samples?: SampleRow[]; samples_epoch?: number };
      const applied = (res.samples ?? nextSamples).map((s) => ({ ...s }));
      syncSamples(applied, res.samples_epoch);
      pushSamplesUndo(undoLabel, prevSamples, applied, rpcClient, syncSamples);
    } catch (err) {
      notifyError(`${errorTitle}：${err instanceof Error ? err.message : String(err)}`);
    }
  };

  const canvasComponent = new GeologyCanvas(canvasWrapper, initialData, history, {
    onUndo: historyHandlers.onUndo,
    onRedo: historyHandlers.onRedo,
    onAxisStrokeCommit: (colIndex, strokePx, previousStroke) => {
      const col = canvasComponent.data.columns.find((c) => (c.col_index ?? -1) === colIndex);
      const colId = col?.id ?? '';
      const applyStroke = async (stroke: number): Promise<void> => {
        await rpcClient.updateColumn(colIndex, { axis_stroke_px: stroke });
        const fresh = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(fresh);
        sidebar?.updateData(canvasComponent.data);
        inspector?.updateData(canvasComponent.data);
        updateFooter();
        scheduleAutosave();
      };
      void (async () => {
        try {
          await rpcClient.updateColumn(colIndex, { axis_stroke_px: strokePx });
          inspector?.updateData(canvasComponent.data);
        } catch (err) {
          // 后端拒绝（列落在 ROI 外 / 轴粗越界）：把画布回滚到拖之前，
          // 否则界面会停在"拖了但没生效"的假象上。
          if (col) col.axis_stroke_px = previousStroke;
          canvasComponent.render();
          notifyError(
            `调整 0 点（轴线粗）失败：${err instanceof Error ? err.message : String(err)}`
          );
          return;
        }
        undoStack.push(
          makeValueUndo(
            `轴线粗 ${previousStroke}px → ${strokePx}px（列 ${col?.name ?? colIndex}）`,
            previousStroke,
            strokePx,
            applyStroke,
            async () => {
              const fresh = await rpcClient.getDiagramData();
              const target = fresh.columns.find((c) =>
                colId ? c.id === colId : (c.col_index ?? -1) === colIndex
              );
              return Number(target?.axis_stroke_px ?? previousStroke);
            }
          )
        );
        refreshUndoButtons({
          canUndo: undoStack.state.canUndo,
          canRedo: undoStack.state.canRedo,
        });
      })();
    },
    onAddColumnCommit: (newCol) => {
      setSplitConfirmed(false);
      const prevCount = Math.max(0, canvasComponent.data.columns.length - 1);
      const payload = {
        name: newCol.name,
        species: newCol.species,
        startX: newCol.startX,
        endX: newCol.endX,
        scale_type: newCol.scale_type ?? 'linear',
        startValue: 0,
        tickValue: 100,
        tickEndX: newCol.endX,
      };
      let currentColIdx: number | null = null;
      const syncFromBackend = async (): Promise<void> => {
        const fresh = await rpcClient.getDiagramData();
        canvasComponent.loadNewDiagram(fresh);
        sidebar?.updateData(canvasComponent.data);
        inspector?.updateData(canvasComponent.data);
        updateFooter();
        scheduleAutosave();
      };
      void (async () => {
        try {
          const res = await rpcClient.call<{ column: Record<string, unknown> }, { col_index: number }>(
            'column.add',
            { column: payload }
          );
          currentColIdx = res.col_index;
          await syncFromBackend();
          const nextCount = canvasComponent.data.columns.length;
          undoStack.push(
            makeCollectionAddUndo(
              `新增列 ${newCol.name}`,
              async () => {
                if (currentColIdx === null) return;
                await rpcClient.removeColumn(currentColIdx);
                currentColIdx = null;
                await syncFromBackend();
              },
              async () => {
                const recreated = await rpcClient.call<
                  { column: Record<string, unknown> },
                  { col_index: number }
                >('column.add', { column: payload });
                currentColIdx = recreated.col_index;
                await syncFromBackend();
              },
              async () => (await rpcClient.getDiagramData()).columns.length,
              prevCount,
              nextCount
            )
          );
          refreshUndoButtons({
            canUndo: undoStack.state.canUndo,
            canRedo: undoStack.state.canRedo,
          });
        } catch (err) {
          notifyError(`新增列落库失败：${err instanceof Error ? err.message : String(err)}`);
        }
      })();
    },
    onColumnBoundsCommit: (colIndex, prevBounds, nextBounds) => {
      setSplitConfirmed(false);
      const col = canvasComponent.data.columns.find(
        (c, idx) => (c.col_index ?? idx) === colIndex
      );
      const colId = col?.id ?? '';
      const hadDigitizedData =
        (col?.curvePoints?.length ?? 0) > 0 || (col?.controlPoints?.length ?? 0) > 0;
      const myVersion = ++columnBoundsCommitVersion;
      const applyBounds = async (
        bounds: { startX: number; endX: number },
        syncVersion?: number
      ): Promise<void> => {
        await rpcClient.updateColumn(colIndex, {
          startX: bounds.startX,
          endX: bounds.endX,
        });
        if (hadDigitizedData) {
          await rpcClient.call('core.digitize', { col_index: colIndex });
        }
        // 双列共享边界连续提交时，只在队列最后一条落库后刷新全图，
        // 避免前一条的旧快照把后一条刚拖好的邻列位置覆盖回去。
        if (syncVersion === undefined || syncVersion === columnBoundsCommitVersion) {
          const fresh = await rpcClient.getDiagramData();
          canvasComponent.loadNewDiagram(fresh);
          sidebar?.updateData(canvasComponent.data);
          inspector?.updateData(canvasComponent.data);
          updateFooter();
          scheduleAutosave();
        }
      };
      const task = columnBoundsCommitQueue.then(async () => {
        try {
          await applyBounds(nextBounds, myVersion);
          undoStack.push(
            makeValueUndo(
              `调整列边界 ${col?.name ?? colIndex}`,
              { ...prevBounds },
              { ...nextBounds },
              (b) => applyBounds(b),
              async () => {
                const fresh = await rpcClient.getDiagramData();
                const target = fresh.columns.find((c, idx) =>
                  colId ? c.id === colId : (c.col_index ?? idx) === colIndex
                );
                return {
                  startX: roundPx(target?.startX ?? 0),
                  endX: roundPx(target?.endX ?? 0),
                };
              },
              (a, b) => roundPx(a.startX) === roundPx(b.startX) && roundPx(a.endX) === roundPx(b.endX)
            )
          );
          refreshUndoButtons({
            canUndo: undoStack.state.canUndo,
            canRedo: undoStack.state.canRedo,
          });
          scheduleAutosave();
        } catch (err) {
          if (col) {
            col.startX = prevBounds.startX;
            col.endX = prevBounds.endX;
            canvasComponent.requestRender();
          }
          notifyError(`调整列边界失败：${err instanceof Error ? err.message : String(err)}`);
        }
      });
      columnBoundsCommitQueue = task.catch(() => undefined);
    },
    onSampleAdd: (rowPx) => {
      const targetRow = Math.round(rowPx);
      void commitSampleHorizons(
        `画布添加层位 (${targetRow} px)`,
        '添加层位失败',
        (prev) => [...prev, { row_px: targetRow, depth: null, source: 'manual' }]
      );
    },
    onSampleDelete: (index) => {
      void commitSampleHorizons(
        '画布删除层位',
        '删除层位失败',
        (prev) => (index >= 0 && index < prev.length ? prev.filter((_, i) => i !== index) : null)
      );
    },
    // 列点编辑落库：拖动结束 / 删除锚点 / 微调去抖后把整列锚点推给后端。
    // 失败必须冒泡（后端会因 data_ylim 缺失等拒绝），不许只在控制台留一行。
    onControlPointsCommit: (colIndex, points) => {
      const undoPayload = canvasComponent.consumeControlPointsUndoPayload(colIndex);
      void (async () => {
        const applyControlPoints = async (
          writeback: ControlPointWriteback[],
          uiPoints?: typeof undoPayload extends infer P
            ? P extends { prevControlPoints: infer U }
              ? U
              : never
            : never
        ): Promise<void> => {
          const res = await rpcClient.setControlPoints(colIndex, writeback);
          const col = canvasComponent.data.columns[colIndex];
          if (col) {
            if (res?.control_points) {
              col.controlPoints = reconcileControlPoints(
                uiPoints ?? col.controlPoints,
                res.control_points,
                col.id
              );
            } else if (uiPoints) {
              col.controlPoints = uiPoints.map((p) => ({ ...p }));
            }
            if (res?.points) {
              col.curvePoints = res.points.map((p) => ({
                y: Number(p.row ?? p.y),
                x: Number(p.x),
                ...(p.source ? { source: p.source } : {}),
              }));
            }
            canvasComponent.requestRender();
            sidebar?.updateData(canvasComponent.data);
            inspector?.updateData(canvasComponent.data);
            updateFooter();
            scheduleAutosave();
          }
        };

        try {
          const res = await rpcClient.setControlPoints(colIndex, points);
          const col = canvasComponent.data.columns[colIndex];
          if (col) {
            if (res?.control_points) {
              col.controlPoints = reconcileControlPoints(col.controlPoints, res.control_points, col.id);
              if (undoPayload) {
                undoPayload.nextControlPoints = col.controlPoints.map((p) => ({ ...p }));
              }
            }
            if (res?.points) {
              col.curvePoints = res.points.map((p) => ({
                y: Number(p.row ?? p.y),
                x: Number(p.x),
                ...(p.source ? { source: p.source } : {}),
              }));
            }
            canvasComponent.requestRender();
          }
          if (col && undoPayload) {
            undoStack.push(
              makeControlPointsUndo(
                col.name,
                undoPayload.prevWriteback,
                points,
                undoPayload.prevControlPoints,
                undoPayload.nextControlPoints,
                (wb, uiPts) => applyControlPoints(wb, uiPts),
                async () => {
                  const fresh = await rpcClient.getDiagramData();
                  const target = fresh.columns.find((c) => c.id === col.id);
                  return ((target?.controlPoints ?? []) as ControlPointLike[]).map((p) => ({
                    row: Number(p.row ?? p.y),
                    x: Number(p.x),
                    manual: Boolean(p.manual),
                    ...(p.source ? { source: p.source } : {}),
                  }));
                }
              )
            );
            refreshUndoButtons({
              canUndo: undoStack.state.canUndo,
              canRedo: undoStack.state.canRedo,
            });
          }
        } catch (err) {
          if (undoPayload) {
            const col = canvasComponent.data.columns[colIndex];
            if (col) {
              col.controlPoints = undoPayload.prevControlPoints.map((p) => ({ ...p }));
              canvasComponent.requestRender();
              sidebar?.updateData(canvasComponent.data);
              inspector?.updateData(canvasComponent.data);
              updateFooter();
            }
          }
          notifyError(
            `控制点同步失败（col ${colIndex}）：${err instanceof Error ? err.message : String(err)}`
          );
        }
      })();
    },
    onGeometryCommit: cleanupManager.handleGeometryCommit,
    onGeometryDelete: cleanupManager.handleGeometryDelete,
    onGeometrySelected: cleanupManager.handleGeometrySelected,
    onExclusionRectCommit: cleanupManager.handleExclusionRectCommit,
    onTaxaChange: (taxaId) => {
      sidebar?.updateData(canvasComponent.data);
      if (taxaId) {
        sidebar?.scrollToActiveColumn();
      }
      inspector?.updateData(canvasComponent.data);
      updateFooter();
    },
    onDataChange: () => {
      // 导出面板开着时立刻重拉：改过锚点后不必关掉重开（P0-B）。
      refreshOpenExportModal();
      sidebar?.updateData(canvasComponent.data);
      inspector?.updateData(canvasComponent.data);
      toolbar?.updateHistoryState();
      updateFooter();
      scheduleAutosave();
    },
    onDiagramReloaded: () => {
      const data = canvasComponent.data;
      const hasRoi = (data.rois || []).length > 0;
      const hasCleanup =
        (data.line_candidates || []).length > 0 || (data.exclusion_regions || []).length > 0;
      if (hasRoi && hasCleanup) {
        void cleanupManager.recomposeCleanupState('重载后重算清理掩膜');
      }
    },
    onRoiCommitted: (roi) => {
      void cleanupManager.enqueueRoiCommit(roi);
    },
    // 步骤 6：画布点了刻度齿 → 交给步骤 6 面板判定"距 0 点多少"。
    onTickPicked: (pt) => handleTickPicked(pt),
    onYCalibPicked: (marks) => {
      const cal = canvasComponent.data.calibration;
      if (marks.length === 1) {
        cal.top_px = marks[0].y;
        cal.bottom_px = null;
        cal.isCalibrated = false;
        inspector?.updateData(canvasComponent.data);
        canvasComponent.requestRender();
      } else if (marks.length >= 2) {
        const topPx = marks[0].y;
        const botPx = marks[1].y;
        cal.top_px = topPx;
        cal.bottom_px = botPx;
        inspector?.updateData(canvasComponent.data);
        canvasComponent.requestRender();
        if (cal.top_cm !== null && cal.top_cm !== undefined && cal.bottom_cm !== null && cal.bottom_cm !== undefined) {
          // 图上选完两点后的自动复标：单位原样透传，缺就送空串（后端 `calibrate_axes`
          // 的 `if unit:` 会保留既有 depth_unit）。这里曾把缺单位补成 cm —— Y 轴若是
          // ka，缺一次单位就把 cm 种进模型（#111 的实际写回入口）。
          void applyDepthCalibration(marks, [Number(cal.top_cm), Number(cal.bottom_cm)], cal.unit ?? '');
        } else {
          setHudNotice(`已拾取两点像素行 (Y1=${roundPx(topPx)}px, Y2=${roundPx(botPx)}px)。在右侧侧栏填入对应真实数值后点【应用标定】。`, 5000);
        }
      }
    },
    onLineFixStroke: (stroke) => {
      void cleanupManager.appendLineFixStroke(stroke);
    },
    onHoverInfo: (info) => {
      const cursorEl = document.getElementById('footer-cursor');
      const depthEl = document.getElementById('footer-depth');
      const pollenEl = document.getElementById('footer-pollen');

      if (info) {
        if (cursorEl) cursorEl.innerHTML = `${t('footer.coords')}: <code>X:${info.worldX} Y:${info.worldY}</code>`;
        if (depthEl) {
          // 单位显示走唯一入口：缺单位显示"单位未定"，不再打出 `undefined`（更不再猜 cm）。
          const unit = calUnitLabel(canvasComponent.data.calibration);
          if (info.horizonDepth !== undefined && info.horizonDepth !== null) {
            depthEl.innerHTML = `${t('footer.depth')}: <code>${info.depth !== undefined ? info.depth + ' ' + unit : '--'}</code> <strong style="color: var(--accent-blue); margin-left: 6px;">[${t('footer.horizon')}: ${info.horizonDepth} ${unit}]</strong>`;
          } else {
            depthEl.innerHTML = `${t('footer.depth')}: <code>${info.depth !== undefined ? info.depth + ' ' + unit : '--'}</code>`;
          }
        }
        if (pollenEl) {
          pollenEl.innerHTML = `${t('footer.abundance')}: <code>${info.percent !== undefined ? info.percent + '%' : '--'}</code>`;
        }
      }
    },
    onFilterChange: (mode, binaryOverlay) => {
      toolbar?.updateFilterState(mode, binaryOverlay);
    },
    onDropFile: (file) => {
      void fileLoader.handleOpenFile(file);
    },
    onStatusNotice: (text) => {
      setHudNotice(text, 2500);
    },
    onOverlayError: (overlayId, error) => {
      const detail = error instanceof Error ? error.message : String(error);
      console.error(`[overlay] ${overlayId} 渲染失败:`, error);
      setHudNotice(`叠加层 ${overlayId} 渲染失败：${detail}`, 8000);
    },
    onOpenCalibration: () => {
      propertyPanel.openCalibrationModal();
    },
    onOpenFileDialog: () => {
      (document.getElementById('file-input-image') as HTMLInputElement | null)?.click();
    },
    onToggleHelp: () => {
      shortcutService.toggleHelpPanel();
    },
    onToolModeChange: (mode) => {
      ErrorReporter.log('info', 'ToolMode', `Tool mode changed to: ${mode}`);
      const desc = canvasComponent.toolModeManager.getToolDescription(mode);
      const footerModeEl = document.getElementById('footer-tool-mode');
      if (footerModeEl) {
        footerModeEl.innerHTML = `${t('footer.mode')}: <strong>${desc.name} (${desc.shortcut})</strong>`;
      }
    },
  });

  (cleanupManager as any).canvasComponent = canvasComponent;

  const workflowController = new WorkflowController(
    rpcClient,
    canvasComponent,
    canvasWrapper,
    () => toolbar,
    () => sidebar,
    () => inspector,
    () => exportModal,
    {
      setHudNotice,
      reportBackendFailure,
      updateFooter: () => updateFooter(),
      getRoiCommitPromise: () => cleanupManager.getRoiCommitPromise(),
      onStageChange: (stage) => {
        sidebar?.setWorkflowStage(stage);
        try {
          sessionStorage.setItem('straditize-workflow-stage', String(stage));
        } catch {
          // ignore sessionStorage errors
        }
      },
    }
  );

  const shortcutService = new ShortcutService(canvasWrapper, {
    toggleSidebar,
    toggleInspector,
    openSettings: () => settingsModal.open(),
  });

  onLocaleChange(() => {
    applyLocaleToDocument();
    toolbar?.render();
    workflowController.updateWorkflowBar();
    updateFooter();
    updateDrawers();
    shortcutService.renderHelpPanelContent();
    const hudTextEl = document.getElementById('hud-text');
    if (hudTextEl && !hudTimer) {
      hudTextEl.textContent = getDefaultHudText();
    }
  });

  sidebar = new Sidebar(
    canvasComponent.data,
    createSidebarCallbacks({
      rpcClient,
      canvasComponent,
      getSidebar: () => sidebar,
      getInspector: () => inspector,
      getToolbar: () => toolbar,
      updateFooter: () => updateFooter(),
      scheduleAutosave: () => scheduleAutosave(),
      setSidebarCollapsed,
      setHudNotice,
    })
  );

  const applySuggestedStrokeToCol = async (colIndex: number, suggestedPx: number): Promise<void> => {
    const res = await rpcClient.updateColumn(colIndex, { axis_stroke_px: suggestedPx });
    const targetCol = canvasComponent.data.columns.find((c) => c.col_index === colIndex);
    if (targetCol) {
      targetCol.axis_stroke_px = res?.column?.axis_stroke_px ?? suggestedPx;
    }
    if (res?.updated_group?.id) {
      const rois = canvasComponent.data.rois || (canvasComponent.data.roi ? [canvasComponent.data.roi] : []);
      for (const r of rois) {
        const grp = r.x_groups?.find((g) => g.id === res.updated_group?.id);
        if (grp) {
          Object.assign(grp, res.updated_group);
          if ('calib_mark' in res.updated_group) {
            setGroupCalibMark(grp.id, res.updated_group.calib_mark ?? null);
          }
          break;
        }
      }
    }
  };

  setQaAggregateConsumer((agg, refreshQa) => {
    sidebar?.setQaAggregate(agg, {
      onFocusSampleRow: (rowPx: number) => {
        canvasComponent.scrollToSampleRow(rowPx);
      },
      onApplySuggestedStroke: async (colIndex: number, suggestedPx: number, colName: string) => {
        try {
          await applySuggestedStrokeToCol(colIndex, suggestedPx);
          canvasComponent.requestRender();
          inspector?.updateData(canvasComponent.data);
          setHudNotice(`已将「${colName}」单列轴线粗设为 ${suggestedPx}px 并重算标定斜率`);
          refreshQa();
        } catch (err) {
          reportBackendFailure('应用建议轴粗', err);
        }
      },
      onApplyAllSuggestedStrokes: async (
        items: Array<{ colIndex: number; suggestedPx: number; colName: string }>
      ) => {
        try {
          for (const item of items) {
            await applySuggestedStrokeToCol(item.colIndex, item.suggestedPx);
          }
          canvasComponent.requestRender();
          inspector?.updateData(canvasComponent.data);
          setHudNotice(`已批量修正 ${items.length} 列的轴线粗并重算标定斜率`);
          refreshQa();
        } catch (err) {
          reportBackendFailure('批量应用建议轴粗', err);
        }
      },
      onExcludeGroupFromSum: async (roiId: string, groupId: string, colName: string) => {
        try {
          const res = await rpcClient.roiGroupUpdate(roiId, groupId, { exclude_from_sum: true });
          const rois = canvasComponent.data.rois || (canvasComponent.data.roi ? [canvasComponent.data.roi] : []);
          const targetRoi = rois.find((r) => r.id === roiId);
          const grp = targetRoi?.x_groups?.find((g) => g.id === groupId);
          if (grp) {
            Object.assign(grp, res?.group ?? { exclude_from_sum: true });
          }
          inspector?.updateData(canvasComponent.data);
          setHudNotice(`已将「${colName}」所属组设为不计入 100% 总和（保留 % 单位）`);
          refreshQa();
        } catch (err) {
          reportBackendFailure('设置不计入总和', err);
        }
      },
    });
  });

  function interpolate1D(xTarget: number, xs: number[], ys: number[]): number | null {
    if (xs.length === 0 || ys.length === 0 || xs.length !== ys.length) return null;
    if (xs.length === 1) return ys[0];
    const isAscending = xs[xs.length - 1] > xs[0];
    const xMin = isAscending ? xs[0] : xs[xs.length - 1];
    const xMax = isAscending ? xs[xs.length - 1] : xs[0];

    if (xTarget <= xMin) {
      return isAscending ? ys[0] : ys[xs.length - 1];
    }
    if (xTarget >= xMax) {
      return isAscending ? ys[xs.length - 1] : ys[0];
    }

    for (let i = 0; i < xs.length - 1; i++) {
      const x0 = xs[i];
      const x1 = xs[i + 1];
      if ((xTarget >= x0 && xTarget <= x1) || (xTarget >= x1 && xTarget <= x0)) {
        const dx = x1 - x0;
        if (Math.abs(dx) < 1e-9) return ys[i];
        const t = (xTarget - x0) / dx;
        return ys[i] + t * (ys[i + 1] - ys[i]);
      }
    }
    return null;
  }

  const ageDepthModal = new AgeDepthModal(
    document.body,
    canvasComponent.data,
    rpcClient,
    (extractedModel) => {
      canvasComponent.data.age_depth_model = extractedModel;
      const depths = extractedModel.depths || [];
      const ages = extractedModel.ages || [];
      const ageLower = extractedModel.age_lower || extractedModel.age_min || [];
      const ageUpper = extractedModel.age_upper || extractedModel.age_max || [];

      if (depths.length >= 2 && ages.length >= 2 && canvasComponent.data.samples) {
        const rawAxis = (canvasComponent.data.calibration?.primaryAxis ?? 'age').trim().toLowerCase();
        const isAgeAxis = rawAxis === 'age';

        for (const sample of canvasComponent.data.samples) {
          if (sample.depth !== null && sample.depth !== undefined) {
            if (isAgeAxis) {
              const sampleAgeVal = sample.age ?? sample.depth;
              let estDepth = interpolate1D(sampleAgeVal, ages, depths);
              if (estDepth !== null && estDepth <= 0) {
                estDepth = 0;
                const ageAtZero = interpolate1D(0, depths, ages);
                sample.age = ageAtZero !== null ? ageAtZero : sampleAgeVal;
              } else {
                sample.age = sampleAgeVal;
              }
              if (estDepth !== null) {
                (sample as any).depth_est = Math.round(estDepth * 100) / 100;
              }
            } else {
              const clampedDepth = Math.max(0, sample.depth);
              sample.age = interpolate1D(clampedDepth, depths, ages);
              if (ageLower.length === depths.length) {
                sample.age_lower = interpolate1D(clampedDepth, depths, ageLower);
                sample.age_min = sample.age_lower;
              }
              if (ageUpper.length === depths.length) {
                sample.age_upper = interpolate1D(clampedDepth, depths, ageUpper);
                sample.age_max = sample.age_upper;
              }
            }
          }
        }
      }

      sidebar?.updateData(canvasComponent.data);
      inspector?.updateData(canvasComponent.data);
      updateFooter();
      scheduleAutosave();
      canvasComponent.requestRender();
      setHudNotice('年代-深度模型已成功对接至 Y 轴与采样层位。', 4500);
    },
    (samples?: DiagramData['samples'], samplesEpoch?: number) => {
      if (Array.isArray(samples)) {
        canvasComponent.data.samples = samples;
      }
      if (typeof samplesEpoch === 'number') {
        (canvasComponent.data as { samples_epoch?: number }).samples_epoch = samplesEpoch;
      }
      sidebar?.updateData(canvasComponent.data);
      inspector?.updateData(canvasComponent.data);
      updateFooter();
      scheduleAutosave();
      canvasComponent.requestRender();
    }
  );

  const metadataModal = new MetadataModal(
    document.body,
    rpcClient,
    () => {
      setHudNotice('图谱元数据已保存。');
    }
  );

  const ocrReviewModal = new OcrReviewModal(
    document.body,
    canvasComponent.data,
    rpcClient,
    () => {
      sidebar?.updateData(canvasComponent.data);
      inspector?.updateData(canvasComponent.data);
      toolbar?.updateHistoryState();
      canvasComponent.requestRender();
      updateFooter();
      scheduleAutosave();
      setHudNotice('已应用 OCR 识别结果，属种列名已更新。');
    }
  );

  const openOcrReviewModal = (): void => {
    void ocrReviewModal.open(canvasComponent.data);
  };

  const settingsModal = new SettingsModal(
    document.body,
    rpcClient,
    () => {
      setHudNotice(t('settings.saved'), 3500);
      toolbar?.updateStatus(rpcClient.getStatus());
    }
  );

  const aboutModal = new AboutModal(document.body, rpcClient);

  ErrorReporter.registerStateExtractor(() => ({
    stage: workflowController.getCurrentStage(),
    primary_roi_id: canvasComponent.data.primary_roi_id,
    active_taxa_id: canvasComponent.data.activeTaxaId,
    rois_count: canvasComponent.data.rois.length,
    columns_count: canvasComponent.data.columns.length,
    samples_count: canvasComponent.data.samples.length,
    tool_mode: canvasComponent.getToolMode(),
  }));

  function inferProjectStage(projectData: DiagramData): WorkflowStage {
    const hasSamples = (projectData.samples || []).length > 0;
    const hasControlPoints = (projectData.columns || []).some(
      (c) => (c.controlPoints || []).length > 0
    );
    if (hasSamples || hasControlPoints) {
      return STAGE.SPEARS_AND_SAMPLES;
    }
    const hasCalibratedColumns = (projectData.columns || []).some(
      (c) => c.x_ticks && c.x_ticks.length > 0
    );
    if (hasCalibratedColumns) {
      return STAGE.CALIBRATE_COLUMNS;
    }
    const hasColumns = (projectData.columns || []).length > 0;
    if (hasColumns) {
      return STAGE.CLEANUP;
    }
    const hasYCalib = Boolean(
      projectData.calibration?.isCalibrated ||
        projectData.calibration?.top_px != null ||
        projectData.calibration?.bottom_px != null
    );
    if (hasYCalib) {
      return STAGE.SPLIT;
    }
    const hasRois =
      (projectData.rois || []).length > 0 ||
      ((projectData.roi?.xMax ?? 0) > (projectData.roi?.xMin ?? 0));
    if (hasRois) {
      return STAGE.Y_CALIB;
    }
    if (projectData.imageSrc) {
      return STAGE.ROI;
    }
    return STAGE.LOAD;
  }

  const onProjectLoad = (projectData: DiagramData) => {
    ErrorReporter.log('info', 'Project', `已载入项目包: ${projectData.project_name || 'untitled'}`);
    if (projectData.rois && Array.isArray(projectData.rois)) {
      for (const r of projectData.rois) {
        for (const g of r.x_groups || []) {
          if (g.id && g.calib_mark) {
            setGroupCalibMark(g.id, g.calib_mark);
          }
        }
      }
    }
    // 对未存 calib_mark 但列携带真实标定端点的旧工程，从列反向注册恢复到其所属组
    if (projectData.columns && Array.isArray(projectData.columns)) {
      const rois = projectData.rois || (projectData.roi ? [projectData.roi] : []);
      for (const col of projectData.columns) {
        const roiOfCol = rois.find((r: any) => r.id === col.roi_id) || rois[0];
        const g = resolveColumnGroup(col, roiOfCol as any) as any;
        if (g?.id && !getGroupCalibMark(g.id, g)) {
          const groupSlope = Number(g.value_per_px);
          const zeroX = col.startX + resolveAxisStroke(col, g);
          const colTickVal = (col as any).tickValue;
          const colTickEndX = (col as any).tickEndX;
          const isSlopeUnitVector =
            Number.isFinite(colTickVal) &&
            Number.isFinite(colTickEndX) &&
            Math.abs(colTickEndX - (zeroX + 1.0)) < 1e-3 &&
            Math.abs(colTickVal - Math.abs(groupSlope)) < 1e-3;
          if (
            !isSlopeUnitVector &&
            Number.isFinite(colTickVal) &&
            colTickVal > 0 &&
            Number.isFinite(colTickEndX) &&
            colTickEndX > zeroX
          ) {
            const mark = {
              px: Number(colTickEndX),
              reading: Number(colTickVal),
              dist: Number(colTickEndX) - zeroX,
              col_id: col.id,
            };
            g.calib_mark = mark;
            setGroupCalibMark(g.id, mark);
          }
        }
      }
    }
    canvasComponent.loadNewDiagram(projectData);
    history.reset(projectData.columns, projectData.activeTaxaId, projectData.calibration, projectData.roi);
    const initialStage = inferProjectStage(projectData);
    workflowController.setCurrentStage(initialStage);
    workflowController.updateWorkflowBar();
    sidebar?.updateData(canvasComponent.data);
    inspector?.updateData(canvasComponent.data);
    toolbar?.updateHistoryState();
    toolbar?.updateScale(canvasComponent.viewport.scale);
    toolbar?.setProjectName(projectData.project_name || '');
    exportModal.updateData(canvasComponent.data);
    exportModal.setProjectName(projectData.project_name || '');
    projectManager.updateData(canvasComponent.data);
    projectManager.setProjectName(projectData.project_name || undefined);
    updateFooter();
    void cleanupManager.recomposeCleanupState('载入项目后重算清理掩膜');
    const stageMeta = WORKFLOW_STAGES[initialStage];
    setHudNotice(
      `已载入项目包 (.tar)：属种列、刻度齿与控制点已恢复，当前进入步骤 ${initialStage}：${stageMeta.stepName}。`,
      4500
    );
  };

  const projectManager = new ProjectManager(
    canvasComponent.data,
    rpcClient,
    onProjectLoad
  );

  const exportModal = new ExportModal(
    document.body,
    canvasComponent.data,
    rpcClient,
    projectManager,
    (name: string) => {
      canvasComponent.data.project_name = name || undefined;
      toolbar?.setProjectName(name);
      rpcClient.call('project.setName', { name: name || null }).catch(() => {});
    }
  );

  const propertyPanel = new PropertyPanel(
    document.body,
    canvasComponent.data,
    rpcClient,
    (newCal: DiagramCalibration) => {
      canvasComponent.data.calibration = newCal;
      canvasComponent.requestRender();
      inspector?.updateData(canvasComponent.data);
      updateFooter();
    },
    (roi: DataRoi) => {
      new ResizeRoiCommand(canvasComponent.data.roi, roi).execute(canvasComponent.data);
      canvasComponent.requestRender();
      void cleanupManager.commitRoi(roi);
    },
    onProjectLoad
  );

  const fileLoader = new FileLoaderService(
    rpcClient,
    canvasComponent,
    history,
    () => sidebar,
    () => toolbar,
    () => inspector,
    {
      setHudNotice,
      reportBackendFailure,
      updateWorkflowBar: () => workflowController.updateWorkflowBar(),
      updateFooter: () => updateFooter(),
      setCurrentStage: (st) => workflowController.setCurrentStage(st as WorkflowStage),
      openProjectFile: (file) => projectManager.openProjectFile(file),
    }
  );

  function startYCalibration(): void {
    workflowController.setCurrentStage(STAGE.Y_CALIB);
    workflowController.updateWorkflowBar();
    canvasComponent.clearYCalibMarks();
    canvasComponent.setToolMode('ycalib');
    setHudNotice('请在图上依次点击 Y 轴上两个已知刻度所在的行，数值将实时填入侧栏。', 7000);
  }

  let depthCalibQueue: Promise<void> = Promise.resolve();

  function applyDepthCalibration(
    marks: Point2D[],
    values: number[],
    unit: string,
    primaryAxis: string = 'age',
    recordUndo = true
  ): Promise<void> {
    const task = depthCalibQueue.then(() =>
      applyDepthCalibrationImpl(marks, values, unit, primaryAxis, recordUndo)
    );
    depthCalibQueue = task.catch(() => undefined);
    return task;
  }

  async function applyDepthCalibrationImpl(
    marks: Point2D[],
    values: number[],
    unit: string,
    primaryAxis: string = 'age',
    recordUndo = true
  ): Promise<void> {
    const cal = canvasComponent.data.calibration;
    // 撤销用的"改前快照"取**后端权威值**，不取前端镜像：镜像由 `res.canvas` 拼成，
    // 未必带 `isCalibrated`（实测撤销按钮 title 始终是静态文案 ⇒ 没入栈 ⇒ 守卫误判"未标定"）。
    const calBefore = (await rpcClient.getDiagramData()).calibration;
    try {
      const res = await rpcClient.calibrateDepthAxis(
        [
          { pixel: marks[0].y, value: values[0] },
          { pixel: marks[1].y, value: values[1] },
        ],
        unit,
        primaryAxis
      );
      const previous = { ...cal };
      canvasComponent.data.calibration = { ...res.canvas, depthInterval: cal.depthInterval, depthGridEnabled: cal.depthGridEnabled };
      canvasComponent.setYCalibMarks(marks);
      // U2：标定登记为可撤销动作。逆操作 = 用**改前的五点**重新标一次（同一个
      // applyDepthCalibration 通道，recordUndo=false 防止递归压栈）；verify 读后端。
      if (recordUndo) {
        const snap = (o: any) => ({
          isCalibrated: Boolean(o?.isCalibrated ?? o?.is_calibrated),
          topPx: Number(o?.top_px ?? o?.topPx ?? 0),
          topValue: Number(o?.top_cm ?? o?.topValue ?? 0),
          bottomPx: Number(o?.bottom_px ?? o?.bottomPx ?? 0),
          bottomValue: Number(o?.bottom_cm ?? o?.bottomValue ?? 0),
          unit: String(o?.unit ?? unit),
          primaryAxis: String(o?.primaryAxis ?? o?.primary_axis ?? primaryAxis),
        });
        const prevSnap = snap(calBefore ?? previous);
        const nextSnap = snap(res.canvas);
        // 逐框填值会触发多次提交，其中有"值与后端相同"的空转提交（prev === next）。
        // 空转不入栈：否则栈顶是一条 no-op，撤销时"写回同样的值"，用户看到的就是"点了没反应"。
        const sameCal =
          prevSnap.topPx === nextSnap.topPx &&
          prevSnap.topValue === nextSnap.topValue &&
          prevSnap.bottomPx === nextSnap.bottomPx &&
          prevSnap.bottomValue === nextSnap.bottomValue &&
          prevSnap.unit === nextSnap.unit &&
          (prevSnap.primaryAxis ?? 'age') === (nextSnap.primaryAxis ?? 'age');
        // 「标定前本来没标定」这种情况**没有逆操作**：后端没有"清除标定"的 RPC，
        // 用 0/0 去反标只会造出一组伪造读数。按设计不入栈（撤销按钮回落到旧行为）。
        if (!sameCal && prevSnap.isCalibrated) {
          undoStack.push(
            makeCalibrationUndo(
              prevSnap,
              nextSnap,
              (patch) =>
                applyDepthCalibration(
                  [
                    { x: marks[0].x, y: patch.topPx },
                    { x: marks[1].x, y: patch.bottomPx },
                  ],
                  [patch.topValue, patch.bottomValue],
                  patch.unit,
                  patch.primaryAxis,
                  false
                ),
              async () => snap((await rpcClient.getDiagramData()).calibration)
            )
          );
        }
      }
      if (workflowController.getCurrentStage() === 3) {
        canvasComponent.setToolMode('ycalib');
      } else {
        canvasComponent.setToolMode('select');
      }
      canvasComponent.requestRender();
      inspector?.updateData(canvasComponent.data);
      updateFooter();
      setHudNotice(
        `Y 轴已标定: Y1=${res.canvas.top_px}px → ${res.canvas.top_cm} ${unit}，` +
          `Y2=${res.canvas.bottom_px}px → ${res.canvas.bottom_cm} ${unit}`,
        6000
      );
    } catch (err) {
      reportBackendFailure('Y 轴两点标定', err);
    }
  }

  inspector = new Inspector(
    canvasComponent.data,
    history,
    createInspectorCallbacks(
      rpcClient,
      canvasComponent,
      () => sidebar,
      () => toolbar,
      () => inspector,
      () => exportModal,
      () => ocrReviewModal,
      cleanupManager,
      workflowController,
      {
        setHudNotice,
        reportBackendFailure,
        updateFooter: () => updateFooter(),
        scheduleAutosave: () => scheduleAutosave(),
        flushPendingColumnBounds: async () => {
          canvasComponent.flushPendingColumnNudge();
          await columnBoundsCommitQueue;
        },
        applyDepthCalibration,
        startYCalibration,
        setInspectorCollapsed,
      }
    )
  );

  toolbar = new Toolbar(
    history,
    rpcClient.getStatus(),
    createToolbarCallbacks({
      rpcClient,
      canvasComponent,
      getSidebar: () => sidebar,
      getInspector: () => inspector,
      getToolbar: () => toolbar,
      propertyPanel,
      exportModal,
      projectManager,
      ageDepthModal,
      metadataModal,
      ocrReviewModal,
      settingsModal,
      aboutModal,
      cleanupManager,
      workflowController,
      fileLoader,
      setHudNotice,
      reportBackendFailure,
      updateFooter: () => updateFooter(),
      toggleSidebar,
      toggleInspector,
      openOcrReviewModal,
      clearAutosaveTimer: () => {
        if (autosaveTimer) {
          clearTimeout(autosaveTimer);
          autosaveTimer = null;
        }
      },
      autosaveKey: AUTOSAVE_KEY,
    })
  );

  toolbar.setViewControlsHost(workflowController.getViewControlsBar());

  rpcClient.setStatusCallback((status) => {
    toolbar?.updateStatus(status);
  });

  const clientStatus = rpcClient.getStatus();
  if (clientStatus.isDesktopMode ?? initialData.isDesktopMode) {
    toolbar.setDesktopMode(true);
  }

  workspace.appendChild(sidebar.getElement());
  workspace.appendChild(canvasWrapper);
  workspace.appendChild(inspector.getElement());

  appContainer.appendChild(toolbar.getElement());
  appContainer.appendChild(workspace);
  appContainer.appendChild(footer);

  if (initialSidebarCollapsed) setSidebarCollapsed(true);
  if (initialInspectorCollapsed) setInspectorCollapsed(true);

  const STAGE_STORAGE_KEY = 'straditize-workflow-stage';
  if (initialData.imageSrc || (initialData.columns ?? []).length > 0) {
    try {
      const savedStageRaw = sessionStorage.getItem(STAGE_STORAGE_KEY);
      const savedStage = savedStageRaw ? Number(savedStageRaw) : NaN;
      if (Number.isInteger(savedStage) && savedStage >= STAGE.LOAD && savedStage <= STAGE.QA) {
        workflowController.setCurrentStage(savedStage as WorkflowStage);
      }
    } catch {
      // ignore sessionStorage errors
    }
    if (initialData.project_name) {
      toolbar.setProjectName(initialData.project_name);
      projectManager.setProjectName(initialData.project_name);
    }
  }
  workflowController.updateWorkflowBar();
  bindUndoButtons(() => ({
    canUndo: history.canUndo(),
    canRedo: history.canRedo(),
  }));

  // 页脚刷新：实现移到 app/footer.ts（纯读，12 处回调共用）。
  const updateFooter = createFooterUpdater({ getCanvas: () => canvasComponent });

  // 缩放读数有两个消费者：顶栏徽标与页脚（页脚现读 `viewport.scale`，见 `app/footer.ts:32`）。
  // 两者必须**同一次调用里一起刷新**，否则一条缩放路径只要漏掉页脚，页脚就会永久冻在
  // 上一个值（T-01：载图后徽标 44%、页脚停在 100%；点 1:1 也不修）。
  const syncZoomReadouts = (): void => {
    toolbar?.updateScale(canvasComponent.viewport.scale);
    updateFooter();
  };

  canvasComponent.viewport.subscribeScale(() => {
    syncZoomReadouts();
  });

  canvasComponent.canvas.addEventListener('wheel', () => {
    syncZoomReadouts();
  });

  window.addEventListener('resize', () => {
    canvasComponent.handleResize();
  });

  requestAnimationFrame(() => {
    canvasComponent.handleResize();
    canvasComponent.fitToScreen();
    syncZoomReadouts();
  });

  syncZoomReadouts();
  toolbar?.updateFilterState(canvasComponent.viewport.imageMode, canvasComponent.viewport.showBinaryOverlay);

  setupDraftRecovery({
    projectManager,
    history,
    getCanvas: () => canvasComponent,
    cleanupManager,
    getSidebar: () => sidebar,
    getInspector: () => inspector,
    getToolbar: () => toolbar,
    restoreStageForData: (data) => {
      workflowController.setCurrentStage(inferProjectStage(data));
      workflowController.updateWorkflowBar();
    },
    updateFooter,
    setHudNotice,
    reportBackendFailure,
    autosaveKey: AUTOSAVE_KEY,
  });

  // 标度变更：**只局部同步标度字段**，不重建整棵数据。
  //
  // 试过整表 `loadNewDiagram(fresh)`：代价是选中列被清空（`activeTaxaId` 重置），
  // 而标定后面板正依赖选中列；批量标定还会在循环中途打断步骤 6 面板的检测缓存
  // （实测 col03/col04 被判"未检测到刻度尺"）。
  // 这里只把后端算好的 `x_ticks` / `scaleCalib` / `scale_provenance` 填回同名列对象，
  // 前端不推导、也不重建。
  setupScaleSync({
    rpcClient,
    getCanvas: () => canvasComponent,
    getSidebar: () => sidebar,
    getInspector: () => inspector,
    updateFooter,
    setHudNotice,
  });

  // 跨标签页失效同步（#183）：另一标签页修改后端状态后，清空本窗口陈旧撤销栈并拉取最新数据。
  let externalSyncInFlight = false;
  rpcClient.onExternalSessionMutated((event) => {
    if (externalSyncInFlight) return;
    externalSyncInFlight = true;
    history.reset([], '');
    undoStack.clear();
    void rpcClient
      .getDiagramData()
      .then((fresh) => {
        canvasComponent.loadNewDiagram(fresh);
        sidebar?.updateData(fresh);
        inspector?.updateData(fresh);
        toolbar?.updateHistoryState();
        workflowController.updateWorkflowBar();
        updateFooter();
        const prefix =
          event.reason === 'conflict'
            ? '检测到其他窗口已抢先修改数据，已阻止覆盖并同步最新状态'
            : '检测到其他标签页修改了数据，已自动同步最新状态（撤销栈已重置）';
        setHudNotice(prefix, 5000);
      })
      .catch((err) => {
        reportBackendFailure('跨标签状态同步', err);
      })
      .finally(() => {
        externalSyncInFlight = false;
      });
  });

  registerWebMcpAndInspectionHandles({
    rpcClient,
    canvasComponent,
    getSidebar: () => sidebar,
    getInspector: () => inspector,
    getToolbar: () => toolbar,
    workflowController,
    propertyPanel,
    updateFooter: () => updateFooter(),
    scheduleAutosave: () => scheduleAutosave(),
    setHudNotice,
  });

  // 点击任何按钮后立即失焦，避免残留焦点导致按空格（平移视口）时误触发该按钮的原生 click
  window.addEventListener('click', (e) => {
    const btn = (e.target as HTMLElement)?.closest('button');
    if (btn) {
      btn.blur();
    }
  });

  console.log('Straditize Modern Frontend Initialized Successfully');
}

window.addEventListener('DOMContentLoaded', () => {
  bootstrap().catch((err) => {
    console.error('Failed to bootstrap Straditize frontend:', err);
  });
});
