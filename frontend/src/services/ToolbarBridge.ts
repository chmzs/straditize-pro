import { RpcClient } from './RpcClient';
import { compensationNote } from '../core/compensationNote';
import { GeologyCanvas } from '../components/GeologyCanvas';
import { Toolbar } from '../components/Toolbar';
import { Sidebar } from '../components/Sidebar';
import { Inspector } from '../components/Inspector';
import { PropertyPanel } from '../components/PropertyPanel';
import { ExportModal } from '../components/ExportModal';
import { ProjectManager } from '../core/ProjectManager';
import { undoStack, refreshUndoButtons } from '../core/undoRuntime';
import { pushDigitizedControlPointsUndo } from './InspectorBridge';
import { AgeDepthModal } from '../components/AgeDepthModal';
import { MetadataModal } from '../components/MetadataModal';
import { OcrReviewModal } from '../components/OcrReviewModal';
import { SettingsModal } from '../components/SettingsModal';
import { showConfirmDialog } from '../ui/confirm';
import { AboutModal } from '../components/AboutModal';
import { CleanupManager } from './CleanupManager';
import { WorkflowController } from './WorkflowController';
import { FileLoaderService } from './FileLoaderService';
import { ImageDisplayMode } from '../core/Viewport';
import { WorkflowStage } from '../types/workflow';
import { getLocale } from '../i18n';

export interface ToolbarBridgeParams {
  rpcClient: RpcClient;
  canvasComponent: GeologyCanvas;
  getSidebar: () => Sidebar | undefined;
  getInspector: () => Inspector | undefined;
  getToolbar: () => Toolbar | undefined;
  propertyPanel: PropertyPanel;
  exportModal: ExportModal;
  projectManager: ProjectManager;
  ageDepthModal: AgeDepthModal;
  metadataModal: MetadataModal;
  ocrReviewModal: OcrReviewModal;
  settingsModal: SettingsModal;
  aboutModal: AboutModal;
  cleanupManager: CleanupManager;
  workflowController: WorkflowController;
  fileLoader: FileLoaderService;
  setHudNotice: (text: string, duration?: number) => void;
  reportBackendFailure: (action: string, error: unknown) => void;
  updateFooter: () => void;
  toggleSidebar: () => void;
  toggleInspector: () => void;
  openOcrReviewModal: () => void;
  clearAutosaveTimer: () => void;
  autosaveKey: string;
}

export interface HistoryHandlersDeps {
  getCanvas: () => GeologyCanvas;
  cleanupManager: CleanupManager;
  getToolbar: () => Toolbar | undefined;
  reportBackendFailure: (action: string, error: unknown) => void;
}

/**
 * 撤销/重做的统一执行入口（顶栏按钮与键盘 Ctrl+Z / Ctrl+Y 共用）。
 */
export function createHistoryHandlers(deps: HistoryHandlersDeps): {
  onUndo: () => void;
  onRedo: () => void;
} {
  const syncButtons = (): void => {
    refreshUndoButtons({
      canUndo: undoStack.state.canUndo,
      canRedo: undoStack.state.canRedo,
    });
  };

  return {
    onUndo: () => {
      if (!undoStack.state.canUndo) return;
      void undoStack
        .undo()
        .then((ok) => {
          if (ok) deps.getToolbar()?.updateHistoryState();
          syncButtons();
        })
        .catch((err) => {
          syncButtons();
          deps.reportBackendFailure('撤销', err);
        });
    },
    onRedo: () => {
      if (!undoStack.state.canRedo) return;
      void undoStack
        .redo()
        .then((ok) => {
          if (ok) deps.getToolbar()?.updateHistoryState();
          syncButtons();
        })
        .catch((err) => {
          syncButtons();
          deps.reportBackendFailure('重做', err);
        });
    },
  };
}

export function createToolbarCallbacks(p: ToolbarBridgeParams) {
  // 缩放读数有两个消费者：顶栏徽标（`Toolbar.updateScale`）与页脚（`updateFooter` →
  // `app/footer.ts:32` 现读 `viewport.scale`）。两者各自快照，**必须同一次调用里一起刷新**。
  // 曾经 4 个缩放回调只刷新徽标，页脚于是冻在上一个值（T-01）。
  const syncZoomReadouts = (): void => {
    p.getToolbar()?.updateScale(p.canvasComponent.viewport.scale);
    p.updateFooter();
  };
  const historyHandlers = createHistoryHandlers({
    getCanvas: () => p.canvasComponent,
    cleanupManager: p.cleanupManager,
    getToolbar: p.getToolbar,
    reportBackendFailure: p.reportBackendFailure,
  });

  const resolveActiveGroupExtractOpts = (): {
    target_colors: string[] | null;
    exclude_colors: string[] | null;
    texture_mode: string | null;
  } => {
    const data = p.canvasComponent.data;
    const activeCol = data.columns?.find((c) => c.id === data.activeTaxaId) || data.columns?.[0];
    const activeRoi = data.rois?.find((r) => r.id === (activeCol?.roi_id || data.active_roi_id)) || data.rois?.[0];
    const activeGroup = activeRoi?.x_groups?.find((g) => g.id === (activeCol?.x_group_id || activeRoi?.default_group_id));
    return {
      target_colors: activeGroup?.target_colors?.length ? activeGroup.target_colors : null,
      exclude_colors: activeGroup?.exclude_colors?.length ? activeGroup.exclude_colors : null,
      texture_mode: activeGroup?.texture_mode && activeGroup.texture_mode !== 'none' ? activeGroup.texture_mode : null,
    };
  };

  return {
    onFit: () => {
      p.canvasComponent.fitToScreen();
      syncZoomReadouts();
    },
    onReset100: () => {
      p.canvasComponent.resetZoom100();
      syncZoomReadouts();
    },
    onZoomIn: () => {
      const rect = p.canvasComponent.canvas.getBoundingClientRect();
      p.canvasComponent.viewport.zoomAt({ x: rect.width / 2, y: rect.height / 2 }, 1.25);
      p.canvasComponent.requestRender();
      syncZoomReadouts();
    },
    onZoomOut: () => {
      const rect = p.canvasComponent.canvas.getBoundingClientRect();
      p.canvasComponent.viewport.zoomAt({ x: rect.width / 2, y: rect.height / 2 }, 0.8);
      p.canvasComponent.requestRender();
      syncZoomReadouts();
    },
    onUndo: historyHandlers.onUndo,
    onRedo: historyHandlers.onRedo,
    onDigitize: async () => {
      const activeCol = p.canvasComponent.getActiveColumn();
      if (!activeCol) return;
      const prevPoints = activeCol.controlPoints.map((pt) => ({ ...pt }));
      try {
        const { points, curvePoints, brokenRows, ambiguousRows } = await p.rpcClient.digitizeColumnWithStats(activeCol.id);
        if (points.length > 0) {
          activeCol.controlPoints = points;
          if (curvePoints && curvePoints.length > 0) {
            activeCol.curvePoints = curvePoints;
          }
          pushDigitizedControlPointsUndo(p.rpcClient, p.canvasComponent, activeCol, prevPoints, () => {
            p.canvasComponent.requestRender();
            p.getSidebar()?.updateData(p.canvasComponent.data);
            p.getInspector()?.updateData(p.canvasComponent.data);
            p.updateFooter();
          });
          p.canvasComponent.requestRender();
          p.getSidebar()?.updateData(p.canvasComponent.data);
          const note = compensationNote({ brokenRows, ambiguousRows });
          if (note) {
            p.setHudNotice(`属种 ${activeCol.name} 轮廓已重新识别。${note}`, 6000);
          }
        }
      } catch (err) {
        p.reportBackendFailure('属种轮廓重识别', err);
      }
    },
    onExport: async (format: 'csv' | 'json') => {
      const tbName = p.getToolbar()?.getProjectName();
      if (tbName && !p.canvasComponent.data.project_name) {
        p.canvasComponent.data.project_name = tbName;
      } else if (p.canvasComponent.data.project_name && !tbName) {
        p.getToolbar()?.setProjectName(p.canvasComponent.data.project_name);
      }
      p.exportModal.updateData(p.canvasComponent.data);
      p.projectManager.updateData(p.canvasComponent.data);
      if (p.canvasComponent.data.project_name) {
        p.exportModal.setProjectName(p.canvasComponent.data.project_name);
      }
      const cols = p.canvasComponent.data.columns || [];
      const hasPoints = cols.some((c) => c.controlPoints && c.controlPoints.length > 0);

      if (cols.length === 0 || !hasPoints) {
        p.setHudNotice(
          getLocale() === 'en'
            ? 'Notice: Please complete Step 5 columns & extraction before exporting. Opening readiness checklist.'
            : '提示：当前图谱尚未切分属种列或提取数据，已为您打开导出就绪清单。请先完成 Step 5 分列与提取再导出。',
          5000
        );
        p.exportModal.open('', format);
        return;
      }

      // 未标定时 `core.exportData` 必然 -32003：不必先发一条注定失败的请求再吞掉它。
      // 直接开面板，由面板的 caption 说明"需要步骤 3 的深度标定"（用户看到同一句话，
      // 但只花一次取数，也不会在控制台里留下一条被吞的 RPC 失败）。
      const calibratedNow = Boolean(
        (p.canvasComponent.data as { calibration?: { isCalibrated?: boolean } }).calibration
          ?.isCalibrated
      );
      if (!calibratedNow) {
        p.exportModal.open('', format);
        return;
      }

      try {
        const exportContent = await p.rpcClient.exportData(format);
        p.exportModal.open(exportContent, format);
      } catch (err) {
        // **面板必须先出现**：取数失败表示"这份数据暂时导不出"，不是"点了没反应"。
        // 旧实现在这里直接 return，用户点「导出」后界面毫无变化（实测：未标定时
        // 后端回 -32003，`[RPC failure] 数据导出: 导出需要深度标定…` 之后
        // `.wpd-export-dialog` 根本没被创建，面板里连"为什么"都无从显示）。
        // 现在仍打开面板：面板自己会再取一次行集，并把原因写进
        // `#wpd-rowset-caption`（见 `ExportModal.updateFullDisplay` 的 CALIBRATION 分支）。
        p.exportModal.open('', format);
        p.reportBackendFailure('数据导出', err);
      }
    },
    onSaveProject: async () => {
      // 旧实现是"发出去就报成功"（void + 立刻 setHudNotice）：后端失败也照样显示
      // "已打包导出"，用户无法区分存了没存。现在必须等结果再说话。
      try {
        const tbName = p.getToolbar()?.getProjectName();
        if (tbName && !p.canvasComponent.data.project_name) {
          p.canvasComponent.data.project_name = tbName;
        }
        p.projectManager.updateData(p.canvasComponent.data);
        const ok = await p.projectManager.saveProjectFile();
        if (ok) {
          p.setHudNotice('工程包已保存（stradpro.json + data.csv + R 脚本）。', 4000);
        } else {
          p.setHudNotice('保存工程包失败：详见错误提示。', 8000);
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        p.setHudNotice(`保存工程包失败：${msg}`, 8000);
        (p as any).reportBackendFailure?.('保存工程包', err);
      }
    },
    onOpenProjectFile: (file: File) => {
      p.projectManager.openProjectFile(file);
    },
    onProjectNameChange: (name: string) => {
      const trimmed = name.trim();
      p.canvasComponent.data.project_name = trimmed || undefined;
      p.projectManager.setProjectName(trimmed || undefined);
      p.exportModal.setProjectName(trimmed);
      p.rpcClient.call('project.setName', { name: trimmed || null }).catch(() => {});
    },
    /**
     * 【重置全部操作】归零前端与后端。
     *
     * ## 为什么必须先 `await` 后端再动清理掩膜（B-07）
     *
     * 旧实现三步各自为政：`resetAllOperations()`（同步改前端）→
     * `void resetProjectState()`（**未 await**，`project.new` 还在飞）→
     * `void recomposeCleanupState(...)`（立刻用旧 roi id 去算掩膜）。
     *
     * `project.new` 会把后端 `rois` 清空（`session_parts/project.py:139`
     * 之前调 `_init_rois()`），此时再拿 `roi_1` 调
     * `algorithm.applyLineRemoval` 必定 `-32001 前置状态缺失：未找到 ROI 'roi_1'`
     * ——已实测，是**必然**失败而非偶发竞态。红框里的因果关系完全是错位的：
     * 用户以为重置失败，实际重置成功、错的是这条重建掩膜的调用。
     *
     * 修法不是 try/catch 吞掉（`docs/ARCHITECTURE.md` §2 禁止静默兜底），而是：
     *
     * 1. 后端归零**先**做并 await —— 失败即冒泡，绝不假装重置成功；
     * 2. 归零后后端本就**没有 ROI**，此时不存在"该重算的清理掩膜"
     *    （`project.new` 已清空 candidates / strokes / regions），
     *    所以整条 `recomposeCleanupState` 调用**删掉**，而不是加守卫；
     * 3. 前端画布的建议框写回后端（`roi.update` 在无 ROI 时会创建 pollen），
     *    再用后端权威数据重建镜像 —— 否则 `data.rois` 会残留归零前的旧列表，
     *    画布上照样画出已不存在的 ROI。
     */
    onResetAll: async () => {
      const confirmed = await showConfirmDialog(
        '重置全部操作',
        '确定要重置当前图谱的全部操作吗？将清空全部分列、控制点、刻度齿、深度标尺、ROI 边界与撤销历史（不可撤销），底图图片本身会完整保留。重置后从步骤 1（载入）重新开始。',
        { confirmText: '确认重置', destructive: true }
      );
      if (!confirmed) return;

      // 1. 后端归零：这一步失败就没有"已重置"可言，冒泡并停住。
      try {
        await p.rpcClient.resetProjectState();
      } catch (err) {
        p.reportBackendFailure('重置全部操作', err);
        return;
      }

      // 2. 前端画布复位（纯本地状态；此时后端已确认归零）
      p.canvasComponent.resetAllOperations();

      p.clearAutosaveTimer();
      try {
        localStorage.removeItem(p.autosaveKey);
      } catch {
        // ignore
      }

      // 3. 把画布的建议框写回后端，并按后端权威状态重建镜像。
      //    归零后 `getDiagramData` 的 `rois` 为空，若只改前端就会留下
      //    "前端有 ROI、后端没有" 的分裂态（后续任何 roi_id 都会 -32001）。
      if (p.canvasComponent.data.imageSrc) {
        const box = p.canvasComponent.data.roi;
        try {
          await p.rpcClient.roiUpdate({
            x0: box.xMin,
            x1: box.xMax,
            y0: box.yMin,
            y1: box.yMax,
          });
          const fresh = await p.rpcClient.getDiagramData();
          p.canvasComponent.loadNewDiagram(fresh);
        } catch (err) {
          p.reportBackendFailure('重建数据有效区', err);
          return;
        }
      }

      p.exportModal.updateData(p.canvasComponent.data);
      p.projectManager.updateData(p.canvasComponent.data);
      p.workflowController.setCurrentStage(1);
      p.workflowController.updateWorkflowBar();
      p.getSidebar()?.updateData(p.canvasComponent.data);
      p.getInspector()?.updateData(p.canvasComponent.data);
      p.getToolbar()?.updateHistoryState();
      p.getToolbar()?.updateScale(p.canvasComponent.viewport.scale);
      p.getToolbar()?.updateFilterState(
        p.canvasComponent.viewport.imageMode,
        p.canvasComponent.viewport.showBinaryOverlay
      );
      p.updateFooter();
      // 上面的 `loadNewDiagram` 会经 `onDataChange` 重新排一次自动存档，
      // 刚清掉的草稿会在 1 秒后以"空草稿"回来 —— 再清一次定时器把它按住。
      p.clearAutosaveTimer();
      p.setHudNotice('已重置：本图全部分列、控制点与标尺已清空，请从步骤 1 重新框选数据有效区。', 5000);
    },
    onOpenCalibrationModal: () => {
      p.propertyPanel.openCalibrationModal();
    },
    onOpenMetadataModal: () => {
      p.metadataModal.open();
    },
    onOpenOcrReviewModal: p.openOcrReviewModal,
    onOpenAgeDepthModal: () => {
      p.ageDepthModal.open(p.canvasComponent.data);
    },
    onOpenSettings: () => {
      p.settingsModal.open();
    },
    onOpenAbout: () => {
      p.aboutModal.open();
    },
    onToggleRpcConfig: () => {
      p.settingsModal.open();
    },
    onOpenFile: (file: File) => {
      void p.fileLoader.handleOpenFile(file);
    },
    onLoadSample: (sampleKey: string) => {
      void p.fileLoader.handleLoadSample(sampleKey);
    },
    onChangeImageMode: (mode: ImageDisplayMode) => {
      p.canvasComponent.viewport.imageMode = mode;
      p.canvasComponent.requestRender();
      p.getToolbar()?.updateFilterState(mode, p.canvasComponent.viewport.showBinaryOverlay);
      p.setHudNotice(`底图滤镜模式切换为: ${mode}`);
    },
    onToggleBinaryOverlay: () => {
      const active = p.canvasComponent.viewport.toggleBinaryOverlay();
      p.canvasComponent.requestRender();
      p.getToolbar()?.updateFilterState(p.canvasComponent.viewport.imageMode, active);
      const {
        target_colors: targetColors,
        exclude_colors: excludeColors,
        texture_mode: textureMode,
      } = resolveActiveGroupExtractOpts();
      if (active) {
        void p.rpcClient
          .call<
            {
              return_overlay: boolean;
              preview_only: boolean;
              target_colors: string[] | null;
              exclude_colors: string[] | null;
              texture_mode: string | null;
            },
            { threshold?: number; overlay_png?: string }
          >('core.extractForeground', {
            return_overlay: true,
            preview_only: true,
            target_colors: targetColors,
            exclude_colors: excludeColors,
            texture_mode: textureMode,
          })
          .then((res) => {
            if (res?.overlay_png) {
              p.canvasComponent.setLineOverlay(res.overlay_png);
            }
            if (typeof res?.threshold === 'number') {
              p.getToolbar()?.setBinaryThreshold(res.threshold);
            }
          })
          .catch(() => {});
      }
      p.setHudNotice(
        active
          ? '透视遮罩: [开启] (拖动右侧滑块仅预览阈值效果，需在步骤 6 组「阈值」填入后重新识别生效)'
          : '透视遮罩: [关闭]'
      );
    },
    onChangeBinaryThreshold: (threshold: number | null) => {
      const {
        target_colors: targetColors,
        exclude_colors: excludeColors,
        texture_mode: textureMode,
      } = resolveActiveGroupExtractOpts();
      void p.rpcClient
        .call<
          {
            threshold: number | null;
            mode: string;
            return_overlay: boolean;
            preview_only: boolean;
            target_colors: string[] | null;
            exclude_colors: string[] | null;
            texture_mode: string | null;
          },
          { threshold?: number; overlay_png?: string }
        >('core.extractForeground', {
          threshold,
          mode: threshold === null ? 'otsu' : 'binary',
          return_overlay: true,
          preview_only: true,
          target_colors: targetColors,
          exclude_colors: excludeColors,
          texture_mode: textureMode,
        })
        .then((res) => {
          if (res?.overlay_png) {
            p.canvasComponent.setLineOverlay(res.overlay_png);
          }
          if (typeof res?.threshold === 'number') {
            p.getToolbar()?.setBinaryThreshold(res.threshold);
            p.setHudNotice(
              threshold === null
                ? `预览已恢复自动 Otsu 阈值 (${Math.round(res.threshold)})`
                : `透视预览阈值: ${Math.round(res.threshold)}（仅预览，在步骤 6 组「阈值」填入后重新识别生效）`
            );
          }
        })
        .catch((err) => {
          p.setHudNotice(`阈值更新失败: ${err instanceof Error ? err.message : String(err)}`);
        });
    },
    onToggleCleanupFill: () => {
      const active = p.canvasComponent.viewport.toggleCleanupFill();
      p.canvasComponent.requestRender();
      p.getToolbar()?.updateCleanupFillState(active);
      p.setHudNotice(active ? '线块填充: [已开启]' : '线块填充: [仅显边框]');
    },
    onToggleTicks: () => {
      const active = p.canvasComponent.viewport.toggleTicks();
      p.canvasComponent.requestRender();
      p.getToolbar()?.updateTicksState(active);
      p.setHudNotice(active ? '单位刻度线: [已开启]' : '单位刻度线: [已关闭]');
    },
    onToggleSamples: () => {
      const active = p.canvasComponent.viewport.toggleSamples();
      p.canvasComponent.requestRender();
      p.getToolbar()?.updateSamplesState(active);
      p.setHudNotice(active ? '采样层位线: [已开启]' : '采样层位线: [已关闭]');
    },
    onTogglePollenCurves: () => {
      const active = p.canvasComponent.viewport.togglePollenCurves();
      p.canvasComponent.requestRender();
      p.getToolbar()?.updatePollenCurvesState(active);
      p.setHudNotice(active ? '曲线/柱条填充: [已开启]' : '曲线/柱条填充: [已隐藏，仅显拐点]');
    },
    onSelectToolMode: (mode: any) => {
      p.canvasComponent.setToolMode(mode);
      p.getToolbar()?.setToolMode(mode);
      const desc = p.canvasComponent.toolModeManager.getToolDescription(mode);
      const footerModeEl = document.getElementById('footer-tool-mode');
      if (footerModeEl) {
        footerModeEl.innerHTML = `模式: <strong>${desc.name} (${desc.shortcut})</strong>`;
      }
      p.setHudNotice(`工具模式切换: ${desc.name} (${desc.shortcut}) - ${desc.hint}`);
    },
    onToggleSidebar: () => {
      p.toggleSidebar();
    },
    onToggleInspector: () => {
      p.toggleInspector();
    },
    onStepClick: (step: number) => {
      void p.workflowController.advanceToWorkflowStage(step as WorkflowStage);
    },
    onShutdown: () => {
      void p.rpcClient.requestShutdown();
    },
  };
}
