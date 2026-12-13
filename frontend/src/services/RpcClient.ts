import { BackendStatus, JsonRpcRequest, JsonRpcResponse } from '../types/rpc';
import { tError } from '../i18n/errorCodes';
import { t } from '../i18n';
import { Column, ColumnGroup, ControlPoint, CleanupResult, DataRoi, DepthCalibration, DiagramData, LineMaskStroke, Tick } from '../types/pollen';
import { PollenGlossary } from '../core/PollenGlossary';

/**
 * 会改变**列标度**的写入方法：写完必须广播 `onScaleMutated`。
 *
 * 订阅方是 `app/scaleSync.ts`：它会拉一次 `getDiagramData` 并把后端算好的
 * `x_ticks` / `scaleCalib` / `scale_provenance` 逐列回填到前端镜像。不广播的后果是
 * 界面与导出预览继续按"未标定"处理（组斜率写入会把 `x_ticks` 清成 null，
 * `resolveColumnScale` 于是判 `calibrated=false`）——用户看到"已标定 · 0.1613 %/px"，
 * 打开导出面板却整表 NA（B / U-NA-01 的另一半）。
 *
 * 放在 `call` 里而不是各包装方法：会写标度的入口不止一个
 * （`roiGroupUpdate` → `roi.groupUpdate`、`calibrateColumnXTicks`、`clearColumnXTicks`），
 * 而包装方法与实际调用点会漂移（`onCalibrateXTicks` 至今只有声明、没有调用点）。
 */
const SCALE_MUTATING_METHODS = new Set<string>([
  'roi.groupUpdate',
  'column.calibrateXTicks',
  'column.clearXTicks',
  // 列级轴粗（`axis_stroke_px`）与列级形态覆盖都走 `column.update`：前者直接改
  // 0 点，后者改绘制分支。不广播的话，拖完绿线 / 点完侧栏形态图标后，右侧面板的
  // 「仅本列」与侧栏仍显示旧值，直到下一次无关的数据变化才刷新。
  'column.update',
]);

/** 后端 ocr.getTaxaDict 的返回结构 */
export interface TaxaDictEntry {
  zh: string;
  latin: string;
  group: string;
  family: string;
}

export interface TaxaDictSummary {
  success: boolean;
  path: string;
  exists: boolean;
  builtin_pollen_count: number;
  builtin_npp_count: number;
  custom: TaxaDictEntry[];
  custom_count: number;
}

/** 后端 ocr.parseTaxaText 的返回结构 */
export interface TaxaParseResult {
  success: boolean;
  entries: Array<{ zh_name: string; latin_name: string; group: string }>;
  count: number;
  /** 'figure_caption' 表示识别为期刊图版说明，'list' 为普通名单 */
  format: 'figure_caption' | 'list';
}

/** 后端 ocr.saveCustomTaxa 的返回结构 */
export interface TaxaSaveResult {
  success: boolean;
  path: string;
  added: number;
  skipped: string[];
  custom_count: number;
  entries: TaxaDictEntry[];
}

/**
 * 干净的初始状态工厂（不预置任何属种列、控制点或示例数据）。
 * 真实数据一律来自后端；前端不再持有任何可充当"结果"的替代数据源。
 *
 * 注意 `calibration.isCalibrated` 为 false 且四个端点为 null：未标定就是未标定，
 * 前端绝不填 0/150 这类占位刻度（那会让用户以为深度轴已经生效）。
 */
function createEmptyDiagramData(): DiagramData {
  return {
    imageSrc: '',
    imageWidth: 0,
    imageHeight: 0,
    rois: [],
    primary_roi_id: '',
    active_roi_id: '',
    roi: { id: '', name: 'pollen', name_source: 'default', composition: true, visible: true, xlim: [0, 0], ylim: [0, 0], columns_stale: false, form_defaults: null, xMin: 0, xMax: 0, yMin: 0, yMax: 0 },
    calibration: {
      isCalibrated: false,
      top_px: null,
      top_cm: null,
      bottom_px: null,
      bottom_cm: null,
      unit: 'cm',
    },
    line_candidates: [],
    selected_candidate_ids: [],
    line_strokes: [],
    exclusion_regions: [],
    samples: [],
    columns: [],
    activeTaxaId: '',
    selectedEntity: null,
  };
}

export interface SystemConfig {
  remote_access_enabled: boolean;
  has_remote_password?: boolean;
  remote_password?: string;
  allowed_hosts: string[];
  locale: string;
  theme: string;
  llm_base_url?: string;
  llm_api_key?: string;
  llm_model?: string;
  llm_prompt_template?: string;
  rpc_endpoint?: string;
  webmcp_endpoint?: string;
  server_bound_host?: string;
  server_bound_port?: number;
  is_desktop_mode?: boolean;
  connected?: boolean;
  /** Rscript 绝对路径；空串 = 回到自动探测（`system.updateConfig` 里 `""` 表示清除）。 */
  rscript_path?: string;
}

const SESSION_SYNC_CHANNEL = 'straditize-session-sync';

/** 与后端 MUTATING_RPC_METHODS 对齐：所有会修改服务端会话状态的 RPC。 */
const MUTATING_RPC_METHODS = new Set<string>([
  'agedepth.extractAndInspect',
  'agedepth.generateEnsemble',
  'agedepth.loadModelDiagram',
  'agedepth.runBaconModeling',
  'agedepth.runLocalBacon',
  'agedepth.syncToSamples',
  'agedepth.updateModel',
  'algorithm.applyLineRemoval',
  'algorithm.clearCleanupEdits',
  'algorithm.degrid',
  'algorithm.deleteLineGeometry',
  'algorithm.detectColumns',
  'algorithm.detectLineCandidates',
  'algorithm.extractHorizonConsensus',
  'algorithm.extractTurningPoints',
  'algorithm.setGeometryStatus',
  'algorithm.setLineThickness',
  'algorithm.upsertLineGeometry',
  'column.add',
  'column.calibrateXTicks',
  'column.clearAll',
  'column.clearPoints',
  'column.clearXTicks',
  'column.redigitizeAll',
  'column.remove',
  'column.setControlPoints',
  'column.update',
  'core.applyDepthGrid',
  'core.batchSetTaxa',
  'core.calibrateAxes',
  'core.detectColumns',
  'core.digitize',
  'core.extractForeground',
  'core.loadImage',
  'core.reset',
  'core.updateControlPoint',
  'ensemble.add',
  'history.redo',
  'history.undo',
  'image.load',
  'image.rotate',
  'image.switchPdfPage',
  'metadata.extractFromPdf',
  'metadata.fetchByDoi',
  'metadata.parseExternalText',
  'metadata.update',
  'naming.renameColumn',
  'naming.snapLabels',
  'ocr.applyLabels',
  'point.add',
  'point.move',
  'point.remove',
  'project.load',
  'project.new',
  'project.setName',
  'roi.create',
  'roi.groupCreate',
  'roi.groupRemove',
  'roi.groupUpdate',
  'roi.remove',
  'roi.setActive',
  'roi.setPrimary',
  'roi.update',
  'samples.clear',
  'samples.extractConsensus',
  'samples.fromDepthGrid',
  'samples.pasteDepths',
  'samples.set',
]);

export interface ExternalSessionMutationEvent {
  epoch: number | null;
  method: string;
  reason: 'broadcast' | 'conflict';
}

export class RpcClient {
  private endpoint: string;
  /**
   * 后端是否可达。只由 probeBackend() 与 call() 的传输结果维护。
   * 为 false 时一律抛错，绝不返回替代数据。
   */
  private backendOnline: boolean = false;
  private isDesktopMode: boolean = false;
  private requestId: number = 1;
  private currentDiagramData: DiagramData;
  /** 状态订阅者列表。用列表而非单一槽位：横幅与顶栏胶囊都需要同一份状态，互相覆盖会导致胶囊长期停留在旧值。 */
  private statusListeners: Array<(status: BackendStatus) => void> = [];
  private authToken: string | null = null;
  private onAuthRequiredListeners: Array<() => void> = [];
  private needsAuthentication: boolean = false;
  private knownSessionEpoch: number | null = null;
  private mutatingQueue: Promise<unknown> = Promise.resolve();
  private readonly tabId: string = `tab_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
  private syncChannel: BroadcastChannel | null = null;
  private externalMutationListeners: Array<(event: ExternalSessionMutationEvent) => void> = [];

  constructor(endpoint?: string) {
    if (typeof window !== 'undefined') {
      try {
        let savedToken =
          sessionStorage.getItem('straditize_auth_token') ||
          localStorage.getItem('straditize_auth_token') ||
          null;
        if (!savedToken && document.cookie) {
          const match = document.cookie.match(/(?:^|;\s*)straditize_auth_token=([^;]+)/);
          if (match) savedToken = decodeURIComponent(match[1]);
        }
        this.authToken = savedToken;
      } catch {
        this.authToken = null;
      }
    }
    if (endpoint) {
      this.endpoint = endpoint;
    } else if (typeof window !== 'undefined' && window.location.origin && window.location.origin.startsWith('http')) {
      this.endpoint = `${window.location.origin}/rpc`;
    } else {
      this.endpoint = 'http://127.0.0.1:8765/rpc';
    }
    this.currentDiagramData = createEmptyDiagramData();
    if (typeof BroadcastChannel !== 'undefined') {
      try {
        this.syncChannel = new BroadcastChannel(SESSION_SYNC_CHANNEL);
        this.syncChannel.addEventListener('message', (event: MessageEvent) => {
          const msg = event.data as {
            type?: string;
            sourceTabId?: string;
            epoch?: number;
            method?: string;
          } | null;
          if (!msg || msg.type !== 'session_mutated' || msg.sourceTabId === this.tabId) {
            return;
          }
          if (typeof msg.epoch === 'number') {
            this.knownSessionEpoch = msg.epoch;
          }
          this.notifyExternalSessionMutated({
            epoch: typeof msg.epoch === 'number' ? msg.epoch : null,
            method: msg.method || 'unknown',
            reason: 'broadcast',
          });
        });
      } catch {
        this.syncChannel = null;
      }
    }
  }

  public onExternalSessionMutated(
    listener: (event: ExternalSessionMutationEvent) => void
  ): () => void {
    this.externalMutationListeners.push(listener);
    return () => {
      this.externalMutationListeners = this.externalMutationListeners.filter((l) => l !== listener);
    };
  }

  private notifyExternalSessionMutated(event: ExternalSessionMutationEvent): void {
    for (const listener of this.externalMutationListeners) {
      try {
        listener(event);
      } catch (err) {
        console.warn('External session mutation listener failed:', err);
      }
    }
  }

  /** 当前会话图谱的浏览器可直接访问的 URL（由后端提供，前端不再自带示例图片副本） */
  private imageUrl(): string {
    const base = `${this.endpoint.replace(/\/rpc$/, '')}/image/current?full=1&t=${Date.now()}`;
    return this.authToken ? `${base}&auth=${encodeURIComponent(this.authToken)}` : base;
  }

  public signUrl(url: string): string {
    if (!this.authToken) return url;
    const delim = url.includes('?') ? '&' : '?';
    return `${url}${delim}auth=${encodeURIComponent(this.authToken)}`;
  }

  public setStatusCallback(callback: (status: BackendStatus) => void): void {
    this.statusListeners.push(callback);
    callback(this.getStatus());
  }

  public getStatus(): BackendStatus {
    return {
      connected: this.backendOnline,
      isMock: false,
      endpoint: this.endpoint,
      latencyMs: this.backendOnline ? 5 : 0,
      isDesktopMode: this.isDesktopMode,
    };
  }

  /**
   * 探测真实 JSON-RPC 后端
   */
  public async probeBackend(preferredUrl?: string): Promise<BackendStatus> {
    const candidates: string[] = [];
    if (preferredUrl) {
      candidates.push(preferredUrl);
    }
    if (typeof window !== 'undefined' && window.location && window.location.origin && window.location.origin.startsWith('http')) {
      const originRpc = window.location.origin + "/rpc";
      if (!candidates.includes(originRpc)) {
        candidates.push(originRpc);
      }
    }
    const defaultRpc = 'http://127.0.0.1:8765/rpc';
    if (!candidates.includes(defaultRpc)) {
      candidates.push(defaultRpc);
    }

    for (const url of candidates) {
      try {
        const controller = new AbortController();
        const timeoutId = setTimeout(() => controller.abort(), 2500);

        // 优先带上已有 authToken（如果有的话）
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (this.authToken) {
          headers['X-Straditize-Auth'] = this.authToken;
        }

        const requestPayload: JsonRpcRequest = {
          jsonrpc: '2.0',
          id: ++this.requestId,
          method: 'system.ping',
          params: {},
        };

        const res = await fetch(url, {
          method: 'POST',
          headers,
          body: JSON.stringify(requestPayload),
          signal: controller.signal,
        });

        clearTimeout(timeoutId);

        // 关键：如果后端返回 401 Unauthorized（未认证远程客户端），说明后端在线！只是需要输入密码
        if (res.status === 401) {
          this.endpoint = url;
          this.backendOnline = true;
          this.needsAuthentication = true;
          this.triggerAuthRequired();
          this.notifyStatus();
          return this.getStatus();
        }

        if (res.ok) {
          const data: JsonRpcResponse = await res.json();
          if (data && !data.error) {
            this.endpoint = url;
            this.backendOnline = true;
            try {
              const statusUrl = url.replace(/\/rpc$/, '/status');
              const statusHeaders: Record<string, string> = {};
              if (this.authToken) {
                statusHeaders['X-Straditize-Auth'] = this.authToken;
              }
              const sRes = await fetch(this.signUrl(statusUrl), { headers: statusHeaders });
              if (sRes.ok) {
                const sData = await sRes.json();
                if (sData && typeof sData.is_desktop_mode === 'boolean') {
                  this.isDesktopMode = sData.is_desktop_mode;
                }
                if (sData && sData.auth_required) {
                  if (this.authToken) {
                    this.setAuthToken('');
                  }
                  this.needsAuthentication = true;
                  this.triggerAuthRequired();
                } else {
                  this.needsAuthentication = false;
                }
              }
            } catch {
              // ignore
            }
            this.notifyStatus();
            return this.getStatus();
          }
        }
      } catch {
        // Continue to next candidate
      }
    }

    this.backendOnline = false;
    this.notifyStatus();
    return this.getStatus();
  }

  public async authenticate(password: string): Promise<boolean> {
    const authUrl = this.endpoint.replace(/\/rpc$/, '/api/auth');
    try {
      const res = await fetch(authUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      const data = await res.json();
      if (res.ok && data && data.authenticated) {
        this.setAuthToken(data.token || '');
        this.needsAuthentication = false;
        return true;
      }
      return false;
    } catch {
      return false;
    }
  }

  public isAuthNeeded(): boolean {
    return this.needsAuthentication;
  }

  public setAuthToken(token: string): void {
    this.authToken = token || null;
    if (typeof window !== 'undefined') {
      try {
        if (token) {
          sessionStorage.setItem('straditize_auth_token', token);
          localStorage.setItem('straditize_auth_token', token);
          document.cookie = `straditize_auth_token=${encodeURIComponent(token)}; path=/; max-age=2592000; SameSite=Lax`;
        } else {
          sessionStorage.removeItem('straditize_auth_token');
          localStorage.removeItem('straditize_auth_token');
          document.cookie = 'straditize_auth_token=; path=/; max-age=0';
        }
      } catch {
        // ignore
      }
    }
  }

  public onAuthRequired(listener: () => void): () => void {
    this.onAuthRequiredListeners.push(listener);
    return () => {
      this.onAuthRequiredListeners = this.onAuthRequiredListeners.filter((l) => l !== listener);
    };
  }

  private triggerAuthRequired(): void {
    for (const listener of this.onAuthRequiredListeners) {
      try {
        listener();
      } catch (e) {
        console.error('Error in onAuthRequired listener:', e);
      }
    }
  }

  private notifyStatus(): void {
    const status = this.getStatus();
    for (const listener of this.statusListeners) {
      listener(status);
    }
  }

  /**
   * 通用 JSON-RPC 2.0 请求方法
   */
  /**
   * 后端「不可达」时的统一处理：标记离线、通知界面，然后【抛错】。
   *
   * 这里刻意不返回任何替代数据。历史实现会切换为 Mock 并返回前端编造的结果
   * （随机抖动的曲线、固定名单的属种名、等分切割的分列边界），用户无法分辨，
   * 可能直接当成科研成果导出。对科研数据工具而言，宁可中断也不能给假数据。
   */
  private raiseBackendLost(method: string, reason: unknown): never {
    console.warn(`Backend unreachable for ${method} (no substitute data returned):`, reason);
    const wasOnline = this.backendOnline;
    this.backendOnline = false;
    this.notifyStatus();
    throw new Error(t(wasOnline ? 'error.backendLost' : 'error.backendOffline'));
  }

  public async call<TParams = unknown, TResult = unknown>(
    method: string,
    params?: TParams
  ): Promise<TResult> {
    // === 路径 A：未连接后端 —— 直接报错，绝不返回替代数据 ===
    if (!this.backendOnline) {
      this.raiseBackendLost(method, new Error('backend not probed / offline'));
    }

    // === 路径 B：真实后端（唯一的数据来源）===
    const isMutating = MUTATING_RPC_METHODS.has(method);
    const executeRpc = async (): Promise<TResult> => {
      let effectiveParams: unknown = params;
      if (isMutating && this.knownSessionEpoch !== null) {
        if (params === undefined || params === null) {
          effectiveParams = { _expected_epoch: this.knownSessionEpoch };
        } else if (typeof params === 'object' && !Array.isArray(params)) {
          effectiveParams = { ...(params as Record<string, unknown>), _expected_epoch: this.knownSessionEpoch };
        }
      }

      // ---- 1. 传输层：DNS/连接/超时失败 → 标记离线并抛错 ----
      let response: Response;
      try {
        const payload: JsonRpcRequest<unknown> = {
          jsonrpc: '2.0',
          id: ++this.requestId,
          method,
          params: effectiveParams,
        };
        const headers: Record<string, string> = { 'Content-Type': 'application/json' };
        if (this.authToken) {
          headers['X-Straditize-Auth'] = this.authToken;
        }
        response = await fetch(this.endpoint, {
          method: 'POST',
          headers,
          body: JSON.stringify(payload),
        });
      } catch (err) {
        this.raiseBackendLost(method, err);
      }

      // ---- 2. HTTP 层：非 2xx 视为服务不可用 → 报错并标记离线 ----
      if (!response.ok) {
        if (response.status === 401) {
          this.triggerAuthRequired();
          throw new Error('需要远程访问密码 (Authentication required)');
        }
        this.raiseBackendLost(method, new Error(`HTTP ${response.status} ${response.statusText}`));
      }

      // ---- 3. 解析层：响应不是合法 JSON-RPC → 报错并标记离线 ----
      // 解析失败 ≠ 连接断开：后端可能返回了非法 JSON（典型：pandas NaN 直出成
      // 字面量 `NaN`，JSON 规范不允许）。复用 raiseBackendLost 会把人引去查网络，
      // 所以这里单独给错误，并带上响应片段供定位；同时**不**把客户端标记为离线。
      let rpcRes: JsonRpcResponse<TResult>;
      let rawBody = '';
      try {
        rawBody = await response.text();
        rpcRes = JSON.parse(rawBody) as JsonRpcResponse<TResult>;
      } catch {
        throw new Error(
          `后端响应不是合法 JSON（${method}）：${rawBody.slice(0, 160) || '<空响应>'}`
        );
      }

      // ---- 4. 业务层：后端已明确应答错误 → 冒泡给调用方，绝不静默返回假数据 ----
      if (rpcRes.error) {
        // 面向用户的叙述按当前语言渲染；后端英文原文仅作为技术细节进 console
        const rpcError = new Error(tError(rpcRes.error.code, rpcRes.error.message));
        // `code` / `data` 必须跟着冒泡：同一个 `-32003` 在不同前置条件下指向**不同的
        // 补救步骤**（深度标定 → 步骤 3；列刻度 → 步骤 6），只看本地化文案里的
        // 「标定」二字分不出来。原先这里只抛一句 message，调用方拿不到结构化判别依据，
        // 只能去猜关键词（ExportModal 正在这么做，实测就把用户引去了错误的步骤）。
        (rpcError as Error & { code?: number; data?: unknown }).code = rpcRes.error.code;
        (rpcError as Error & { code?: number; data?: unknown }).data = rpcRes.error.data;
        const errData = rpcRes.error.data as { kind?: string; current_epoch?: number } | undefined;
        if (errData?.kind === 'epoch_conflict') {
          if (typeof errData.current_epoch === 'number') {
            this.knownSessionEpoch = errData.current_epoch;
          }
          this.notifyExternalSessionMutated({
            epoch: typeof errData.current_epoch === 'number' ? errData.current_epoch : null,
            method,
            reason: 'conflict',
          });
        }
        throw rpcError;
      }
      // ---- 5. 跨标签同步与标度变更广播 ----
      const resObj = rpcRes.result as { session_epoch?: unknown } | null | undefined;
      if (resObj && typeof resObj === 'object' && typeof resObj.session_epoch === 'number') {
        this.knownSessionEpoch =
          isMutating || this.knownSessionEpoch === null
            ? resObj.session_epoch
            : Math.max(this.knownSessionEpoch, resObj.session_epoch);
      } else if (isMutating) {
        this.knownSessionEpoch = (this.knownSessionEpoch ?? 0) + 1;
      }
      if (isMutating) {
        this.syncChannel?.postMessage({
          type: 'session_mutated',
          sourceTabId: this.tabId,
          epoch: this.knownSessionEpoch,
          method,
        });
      }
      if (SCALE_MUTATING_METHODS.has(method)) {
        this.notifyScaleMutated();
      }
      return rpcRes.result as TResult;
    };

    if (isMutating) {
      const queued = this.mutatingQueue.then(executeRpc, executeRpc);
      this.mutatingQueue = queued.catch(() => {});
      return queued;
    }
    return executeRpc();
  }

  // 对外便捷方法
  public async getDiagramData(): Promise<DiagramData> {
    const raw = await this.call<void, any>('straditize.getDiagramData');
    // 后端把取数区域与深度标定分两个键返回（`roi` / `calibration`），
    // 线掩膜修正笔迹是顶层 `line_strokes` —— 这里只做结构映射，
    // 不补任何默认值：缺字段就是缺字段，不能替后端编一个刻度出来。
    const data = raw as DiagramData & {
      primaryRoiId?: string;
      activeRoiId?: string;
      cleanup?: { roi_id?: string; stats?: Record<string, number>; legend?: Record<string, string> };
    };
    data.rois = data.rois ?? [];
    data.primary_roi_id = data.primary_roi_id ?? data.primaryRoiId ?? (data.rois[0]?.id || '');
    data.active_roi_id = data.active_roi_id ?? data.activeRoiId ?? (data.rois[0]?.id || '');
    // 这四个平铺数组是画布几何叠加层的唯一来源。曾经后端不下发它们，
    // 这里的 `?? []` 就变成"每次刷新把用户的几何清空"——必须由后端保证有值。
    data.line_candidates = data.line_candidates ?? [];
    data.selected_candidate_ids = data.selected_candidate_ids ?? [];
    data.line_strokes = data.line_strokes ?? [];
    data.exclusion_regions = data.exclusion_regions ?? [];
    data.samples = data.samples ?? [];
    // 面板统计数字同样只认后端。
    if (data.cleanup?.stats) {
      data.cleanup_stats = data.cleanup.stats;
    }

    const activeRoi = data.rois.find((r) => r.id === data.active_roi_id) || data.rois[0];
    if (activeRoi) {
      const x0 = activeRoi.xlim?.[0] ?? activeRoi.xMin ?? 0;
      const x1 = activeRoi.xlim?.[1] ?? activeRoi.xMax ?? 0;
      const y0 = activeRoi.ylim?.[0] ?? activeRoi.yMin ?? 0;
      const y1 = activeRoi.ylim?.[1] ?? activeRoi.yMax ?? 0;
      data.roi = {
        ...activeRoi,
        xMin: x0,
        xMax: x1,
        yMin: y0,
        yMax: y1,
      };
    } else {
      data.roi = data.roi ?? {
        id: '',
        name: 'pollen',
        name_source: 'default',
        composition: true,
        visible: true,
        xlim: [0, 0],
        ylim: [0, 0],
        columns_stale: false,
        form_defaults: null,
        xMin: 0,
        xMax: 0,
        yMin: 0,
        yMax: 0,
      };
    }
    data.calibration = data.calibration ?? {
      isCalibrated: false,
      top_px: null,
      top_cm: null,
      bottom_px: null,
      bottom_cm: null,
      unit: 'cm',
    };
    this.currentDiagramData = data;
    this.knownSessionEpoch = typeof data.session_epoch === 'number' ? data.session_epoch : 0;
    return data;
  }

  /**
   * 把当前取数区域 (ROI) 推送给后端。
   *
   * 后端的分列、去线与数字化都以 ROI 为范围；不推送的话，用户在画布上拖框
   * 只会改前端显示，后端仍在旧范围上算（历史实现就是这样，直到 S2→S3 才对齐）。
   */
  public async updateRoi(roi: DataRoi): Promise<void> {
    await this.call('roi.update', {
      // 显式带上 roi_id：后端在**没收到** roi_id 时改的是它自己的 active_roi_id。
      // 前端镜像与后端指针一旦错位（切换活动区失败、撤销恢复旧快照、另一个标签页
      // 改了活动区……），省略 roi_id 就会把用户眼前这个框的拖拽写进另一个 ROI，
      // 而界面上看不出任何异常。手柄拖拽只该作用在用户正在看的那个 ROI 上。
      ...(roi.id ? { roi_id: roi.id } : {}),
      x0: Math.round(roi.xMin),
      x1: Math.round(roi.xMax),
      y0: Math.round(roi.yMin),
      y1: Math.round(roi.yMax),
    });
  }

  /**
   * 属种列改名（步骤 5）。
   *
   * 这是**唯一**会把名字写进后端 `session.taxa_names` 的通道（`rpc_methods/naming.py`），
   * 而 `detect_columns` 每次重新分列都从 `taxa_names` 还原列名
   * （`session.py:901-908`）。不走它，用户改的名字只活在前端内存里：重分列、
   * 重载、导出都会回到 `colNN`，而后端那道 ROI 内重名校验也永远不会执行。
   *
   * `col_index` 传列 **id**（如 `roi_1_col01`）而不是下标：下标会随重分列漂移。
   * 后端接受 id（`naming.validate_column_unique_name` 同时支持 int 与 id 字符串）。
   */
  public async renameColumn(colId: string | number, name: string): Promise<void> {
    await this.call('naming.renameColumn', { col_index: colId, name });
  }

  /**
   * 两点式 X 轴（列标度）标定：两个真实刻度端点（像素 + 读数）。
   *
   * `x_ticks` 是标度的唯一事实源；后端会做「恰好两个端点 / 像素不等 /
   * 落在这列的物理范围内」三道校验，越界或同像素都返回 -32602。
   * 列寻址用后端权威序号 `col_index`（也接受列 id）。
   */
  /**
   * 标度类变更（标定 / 清空）落库后的全局通知。
   *
   * 前端**不推导标度**：`scale_provenance` 与 `scaleCalib` 都由后端
   * `resolve_column_scale` 算好后整包下发（见 `CoordinateSystem.resolveColumnScale`）。
   * 本地只改 `x_ticks` 之后若不重拉，取值器读到的仍是旧 provenance——
   * 表现为"刚标定完却显示未标定"或反之。所以这里发通知，由 `main.ts` 重拉。
   */
  public onScaleMutated?: () => void;

  private notifyScaleMutated(): void {
    try {
      this.onScaleMutated?.();
    } catch {
      // 通知失败不得影响 RPC 结果
    }
  }

  public async calibrateColumnXTicks(
    colIndex: number | string,
    ticks: Array<{ px?: number; value: number }>,
    unit?: string,
    plot_type?: string,
    scaleType?: string,
    exaggerationMult?: number | null
  ): Promise<{ x_ticks: [Tick, Tick]; px_per_unit: number }> {
    const params: Record<string, any> = { col_index: colIndex, ticks };
    if (unit !== undefined) params.unit = unit;
    if (plot_type !== undefined) params.plot_type = plot_type;
    if (scaleType !== undefined) params.scale_type = scaleType;
    if (exaggerationMult !== undefined) params.exaggeration_mult = exaggerationMult;

    const res = await this.call<
      Record<string, any>,
      { x_ticks: [Tick, Tick]; px_per_unit: number }
    >('column.calibrateXTicks', params);
    if (!res?.x_ticks) {
      throw new Error(tError(-32603, 'column.calibrateXTicks returned no x_ticks'));
    }
    this.notifyScaleMutated();
    return res;
  }

  /** 清空某列的 X 标度，回到「未标定」。后端对未标定列是幂等空操作。 */
  public async clearColumnXTicks(colIndex: number): Promise<{ cleared: boolean }> {
    const res = await this.call<
      { col_index: number },
      { col_index: number; x_ticks: null; cleared: boolean }
    >('column.clearXTicks', { col_index: colIndex });
    this.notifyScaleMutated();
    return res;
  }


  /**
   * 两点式 Y 轴标定：用户在画布上点选的两个参考点 + 其真实值。
   *
   * 返回后端建立的像素↔数值映射；前端据此填充 `data.calibration`。
   * 点序无所谓，后端会按像素 Y 排序。
   */
  public async calibrateDepthAxis(
    marks: Array<{ pixel: number; value: number }>,
    unit: string,
    primaryAxis: string = 'age'
  ): Promise<{ canvas: DepthCalibration }> {
    const res = await this.call<
      { y_marks: Array<{ pixel: number; val: number }>; unit: string; primary_axis: string },
      { status: string; y_scale: { slope: number; intercept: number }; primary_axis?: string; unit?: string }
    >('core.calibrateAxes', {
      y_marks: marks.map((m) => ({ pixel: m.pixel, val: m.value })),
      unit,
      primary_axis: primaryAxis,
    });
    if (!res?.y_scale) {
      throw new Error(tError(-32603, 'core.calibrateAxes returned no y_scale'));
    }
    const ordered = [...marks].sort((a, b) => a.pixel - b.pixel);
    const resolvedUnit = (res.unit ?? unit ?? '').trim();
    return {
      canvas: {
        isCalibrated: true,
        top_px: ordered[0].pixel,
        top_cm: ordered[0].value,
        bottom_px: ordered[ordered.length - 1].pixel,
        bottom_cm: ordered[ordered.length - 1].value,
        unit: resolvedUnit || undefined,
        // Trust the backend's echo, not our own request: a rejected override must not be
        // displayed as if it had been accepted.
        primaryAxis: res.primary_axis || primaryAxis,
        marks: ordered.map((m) => ({ pixel: m.pixel, val: m.value })),
      },
    };
  }

  // ===================== Step 4：清理 geometry 契约 =====================

  /**
   * 新增或移动/缩放一条干扰线 geometry，返回重算后的**完整**清理状态。
   *
   * 前端不自行合成掩膜：所有叠加层像素与统计数字都来自这一次调用的返回。
   */
  public async upsertLineGeometry(params: {
    roi_id?: string;
    axis: 'h' | 'v';
    candidate_id?: string | null;
    geometry: { x0: number; y0: number; x1: number; y1: number };
    status?: 'candidate' | 'removed';
  }): Promise<CleanupResult> {
    return this.callCleanup('algorithm.upsertLineGeometry', {
      roi_id: params.roi_id,
      axis: params.axis,
      candidate_id: params.candidate_id ?? undefined,
      geometry: { type: 'rect', ...params.geometry },
      selected: params.status === 'removed',
      status: params.status,
    });
  }

  /** 确认（removed）或撤回（candidate）一条 geometry。 */
  public async setGeometryStatus(
    candidateId: string,
    status: 'candidate' | 'removed'
  ): Promise<CleanupResult> {
    return this.callCleanup('algorithm.setGeometryStatus', {
      candidate_id: candidateId,
      status,
    });
  }

  /** 删除一条 geometry。 */
  public async deleteLineGeometry(candidateId: string): Promise<CleanupResult> {
    return this.callCleanup('algorithm.deleteLineGeometry', { candidate_id: candidateId });
  }

  /**
   * 把几何的像素厚度统一改成 `thickness`。
   *
   * 不给 `candidateId` = 改该 ROI 内全部几何；中心行不动，只向两侧撑宽/收窄，
   * 保证原本压对行的线改完仍压对行。
   */
  public async setLineThickness(
    thickness: number,
    candidateId?: string,
    roiId?: string
  ): Promise<CleanupResult> {
    const params: Record<string, unknown> = { thickness };
    if (candidateId) params.candidate_id = candidateId;
    if (roiId) params.roi_id = roiId;
    return this.callCleanup('algorithm.setLineThickness', params);
  }

  /** 清空本步（本 ROI）的全部 geometry / 排除区 / 笔迹。 */
  public async clearCleanupEdits(roiId?: string): Promise<CleanupResult> {
    return this.callCleanup('algorithm.clearCleanupEdits', { roi_id: roiId });
  }

  /** 重新合成当前清理掩膜，用于数据刷新后重建叠加层与统计。 */
  public async refreshCleanup(roiId?: string): Promise<CleanupResult> {
    return this.callCleanup('algorithm.applyLineRemoval', { roi_id: roiId });
  }

  /**
   * 提交线掩膜人工修正笔迹（擦掉误标 / 补回漏标）。
   *
   * 笔迹属于**当前清理模型**：后端会把它们栅格化成 `manual_erase_mask` /
   * `manual_restore_mask` 并参与最终掩膜合成，所以必须走
   * `algorithm.applyLineRemoval` 落库，不存在"前端本地擦掉就算数"的捷径。
   */
  public async setLineStrokes(strokes: LineMaskStroke[], roiId?: string): Promise<CleanupResult> {
    return this.callCleanup('algorithm.applyLineRemoval', { roi_id: roiId, strokes });
  }

  /**
   * 调用清理类 RPC 并校验返回契约。
   *
   * 缺 `overlay_png` 或 `stats` 一律抛错：这两样是面板与画布的唯一数据来源，
   * 静默兜底会让界面显示"已完成"而实际什么都没发生。
   */
  private async callCleanup(method: string, params: Record<string, unknown>): Promise<CleanupResult> {
    const res = await this.call<Record<string, unknown>, CleanupResult>(method, params);
    if (!res || typeof res !== 'object') {
      throw new Error(tError(-32603, `${method} returned an unexpected payload`));
    }
    if (typeof res.overlay_png !== 'string' || !res.overlay_png) {
      throw new Error(tError(-32603, `${method} returned no overlay_png`));
    }
    if (!res.stats || typeof res.stats !== 'object') {
      throw new Error(tError(-32603, `${method} returned no stats`));
    }
    return res;
  }

  /**
   * 重置：同步清空后端会话的列、控制点、标尺标定与撤销栈。
   * 前端画布状态由 GeologyCanvas.resetAllOperations() 负责复位。
   */
  public async resetProjectState(): Promise<void> {
    // 前端镜像状态同步清空，确保后续 RPC 调用不会读到旧列
    this.currentDiagramData.columns = [];
    this.currentDiagramData.activeTaxaId = '';

    // 后端清空失败必须冒泡：否则前端显示"已归零"而后端仍保留旧列，
    // 后续所有 col_index 都会指向错误的数据。
    await this.call('project.new', {});
  }

  /**
   * 加载内置范例图谱
   */
  public async loadSampleDiagram(key: string): Promise<DiagramData> {
    // 内置范例只提供「输入」：后端解析内置图片并把会话切到该图；
    // 图片由后端 /image/current 提供给浏览器，前端不再自带示例图副本，
    // 分列与数字化结果一律由真实算法产生。
    const backendResult = await this.call<Record<string, unknown>, any>('core.loadImage', {
      sample_key: key,
    });
    this.applyLoadedImage(backendResult, this.imageUrl());
    return this.currentDiagramData;
  }

  /**
   * 依据后端 core.loadImage 的返回值重建前端状态。
   *
   * `core.loadImage` 只给几何 ROI 建议（`suggested_roi`）—— 图像几何只有后端掌握，
   * 前端不得自造。深度标定此时必然为空：它要等用户在 S4 亲手点两个 Y 轴参考点。
   */
  private applyLoadedImage(backendResult: any, imageSrc: string): void {
    const suggested = backendResult?.suggested_roi;
    if (!suggested) {
      throw new Error(tError(-32603, 'core.loadImage returned no suggested_roi'));
    }
    const rois = backendResult.rois ?? [];
    const primaryId = backendResult.primary_roi_id ?? (rois[0]?.id || 'roi_1');
    const activeId = backendResult.active_roi_id ?? (rois[0]?.id || 'roi_1');
    this.currentDiagramData = {
      imageSrc,
      imageWidth: backendResult.width ?? 0,
      imageHeight: backendResult.height ?? 0,
      rois,
      primary_roi_id: primaryId,
      active_roi_id: activeId,
      line_candidates: [],
      selected_candidate_ids: [],
      line_strokes: [],
      exclusion_regions: [],
      samples: [],
      roi: {
        id: activeId,
        name: 'pollen',
        name_source: 'default',
        composition: true,
        visible: true,
        xlim: [suggested.xMin, suggested.xMax],
        ylim: [suggested.yMin, suggested.yMax],
        columns_stale: false,
        form_defaults: null,
        xMin: suggested.xMin,
        xMax: suggested.xMax,
        yMin: suggested.yMin,
        yMax: suggested.yMax,
      },
      calibration: {
        isCalibrated: false,
        top_px: null,
        top_cm: null,
        bottom_px: null,
        bottom_cm: null,
        unit: 'cm',
      },
      columns: [],
      activeTaxaId: '',
      selectedEntity: { type: 'roi' },
    };
  }

  /**
   * 用户打开或拖拽本地图片时，通知后端并生成/获取分列
   */
  public async loadCustomImage(
    imageSrc: string,
    width: number,
    height: number,
    fileName: string = 'Custom Diagram',
    pageNumber: number = 1
  ): Promise<DiagramData> {
    // 图像必须由后端真正载入成功才算数，且初始 ROI 建议由后端给出。
    // 历史实现在后端载图失败时沿用前端自造的建议布局继续工作，
    // 用户会在一个后端并不知情的图像/ROI 上继续操作。
    const isDataUrl = imageSrc.startsWith('data:');
    const payload: Record<string, unknown> = {
      file_name: fileName,
      width,
      height,
      page_number: pageNumber,
    };
    if (isDataUrl) {
      payload.image_data = imageSrc;
    } else {
      payload.image_path = imageSrc;
    }

    const backendResult = await this.call<Record<string, unknown>, any>('core.loadImage', payload);
    // 新载入图像：仅保留图谱元数据与后端建议 ROI，严禁自动切列或数字化，
    // 严格停在 S1 等待用户界定有效区。本地上传图沿用用户自己的 data URL 显示。
    const lowerFile = fileName.toLowerCase();
    const isPdf = imageSrc.startsWith('data:application/pdf') || lowerFile.endsWith('.pdf');
    const isTiff =
      imageSrc.startsWith('data:image/tiff') ||
      lowerFile.endsWith('.tif') ||
      lowerFile.endsWith('.tiff');
    const effectiveSrc = isPdf || isTiff ? this.imageUrl() : imageSrc;
    this.applyLoadedImage(backendResult, effectiveSrc);
    return this.currentDiagramData;
  }

  /**
   * 步骤 2：用户在 Step 1 显式确认有效区 (ROI) 后，调用后端在纯数据区内进行垂直基线推导分列
   */
  public async detectColumnsInRoi(roi: DataRoi): Promise<Column[]> {
    this.currentDiagramData.roi = { ...roi };

    {
      // 参数名必须与后端 session.detect_columns(data_xlim, data_ylim) 一致。
      // 历史上前端发的是 x_bounds/y_bounds，后端一律回 INVALID_PARAMS，
      // 而静默兜底又把它换成"等分切割"结果，于是缺陷被掩盖了很久。
      const res = await this.call<{ data_xlim: [number, number]; data_ylim: [number, number]; roi_id?: string }, any[]>(
        'core.detectColumns',
        {
          data_xlim: [Math.round(roi.xMin), Math.round(roi.xMax)],
          data_ylim: [Math.round(roi.yMin), Math.round(roi.yMax)],
          roi_id: roi.id,
        }
      );

      if (Array.isArray(res) && res.length > 0) {
        const palette = ['#38bdf8', '#34d399', '#fbbf24', '#a78bfa', '#f472b6', '#fb7185', '#2dd4bf', '#818cf8'];
        const cols: Column[] = res.map((c, i) => {
          const colNum = String(i + 1).padStart(2, '0');
          const defaultName = `col${colNum}`;
          const colName = c.name || defaultName;
          return {
            id: `taxa_${c.col_index ?? i}`,
            name: colName,
            species: c.species || colName,
            color: palette[i % palette.length],
            startX: c.startX ?? c.start,
            endX: c.endX ?? c.end,
            unit: '%',
            isLocked: Boolean(c.isLocked ?? c.is_locked ?? false),
            visible: true,
            controlPoints: [],
            scale_type: c.scale_type || 'linear',
            plot_type: c.plot_type || 'area',
            exaggeration_mult: c.exaggeration_mult ?? null,
          };
        });
        this.currentDiagramData.columns = cols;
        this.currentDiagramData.activeTaxaId = cols[0]?.id || '';
        return cols;
      }
    }

    // 后端未返回任何列边界：如实报错。
    // 历史实现在此把 ROI 等分切割当作"识别出的分列边界"返回，用户确认 ROI 后
    // 即使后端失败也会看到"分列完成"，是典型的伪造科学结果。
    throw new Error(tError(-32603, 'core.detectColumns returned no column bounds'));
  }

  public async detectDeskew(): Promise<{ has_skew: boolean; suggested_rotation_angle: number }> {
    // 探测失败必须冒泡：返回 "没有倾斜" 会让用户以为已核查过，从而带着歪斜的图谱继续工作。
    const res = await this.call<void, { has_skew: boolean; suggested_rotation_angle: number }>('image.detectDeskew');
    if (!res || typeof res.has_skew !== 'boolean') {
      throw new Error(tError(-32603, 'image.detectDeskew returned an unexpected payload'));
    }
    return res;
  }

  /**
   * 获取当前词汇表概况：内置花粉 + 内置 NPP 条数，以及用户自定义条目。
   */
  public async getTaxaDict(): Promise<TaxaDictSummary> {
    const res = await this.call<void, TaxaDictSummary>('ocr.getTaxaDict');
    if (!res || !Array.isArray(res.custom)) {
      throw new Error(tError(-32603, 'ocr.getTaxaDict returned an unexpected payload'));
    }
    return res;
  }

  /**
   * 解析粘贴的词汇表文本（后端为唯一解析实现）。
   *
   * 支持三种形态：期刊图版说明（`a) Genus species; b) ...`，含硬换行与
   * `c), d)` 多键前缀）、`中文名,拉丁名[,分组]`、单列名称。
   */
  public async parseTaxaText(text: string): Promise<TaxaParseResult> {
    const res = await this.call<{ text: string }, TaxaParseResult>('ocr.parseTaxaText', { text });
    if (!res || !Array.isArray(res.entries)) {
      throw new Error(tError(-32603, 'ocr.parseTaxaText returned an unexpected payload'));
    }
    return res;
  }

  /**
   * 保存用户自定义属种词汇表（追加或覆盖）。
   *
   * 传 `rawText` 时由后端解析（图版说明也能直接贴），传 `entries` 时按结构写入。
   */
  public async saveCustomTaxa(
    payload: { rawText?: string; entries?: Array<{ zh_name?: string; latin_name?: string; group?: string }> },
    options: { mode?: 'append' | 'replace'; clear?: boolean } = {}
  ): Promise<TaxaSaveResult> {
    const res = await this.call<
      { entries?: unknown; raw_text?: string; mode: string; clear: boolean },
      TaxaSaveResult
    >('ocr.saveCustomTaxa', {
      entries: payload.entries,
      raw_text: payload.rawText,
      mode: options.mode || 'append',
      clear: options.clear ?? false,
    });
    // 前后端共用同一份词汇表。后端返回的 `entries` 是操作后的【全量】自定义集合，
    // 所以这里按 replace 重建：追加模式下等价于并集，覆盖/清空模式下才能真正
    // 删掉前端残留的旧条目（否则被后端清掉的词仍会被侧边栏"批量导入"纠出来）。
    const names = (res.entries || [])
      .map((e) => (e.latin || e.zh || '').trim())
      .filter(Boolean);
    PollenGlossary.setCustomTaxa(names, 'replace');
    return res;
  }

  /**
   * 仅对指定列上方局部区域重跑一次 OCR 识别。
   */
  public async rescanOcrColumn(
    columnId: string,
    labelRowBbox: [number, number, number, number],
    angleDeg: number
  ): Promise<{ success: boolean; column_id: string; label: unknown | null }> {
    return this.call<
      { column_id: string; label_row_bbox: [number, number, number, number]; angle_deg: number },
      { success: boolean; column_id: string; label: unknown | null }
    >('ocr.rescanColumn', {
      column_id: columnId,
      label_row_bbox: labelRowBbox,
      angle_deg: angleDeg,
    });
  }

  /**
   * 拉取持久化的用户自定义词汇并注入前端纠错词典（会话启动时调用）。
   *
   * 同样按 replace 重建：启动时前端状态虽为初始态，但语义上后端才是权威。
   */
  public async syncCustomTaxaToGlossary(): Promise<number> {
    const summary = await this.getTaxaDict();
    const names = summary.custom
      .map((item) => (item.latin || item.zh || '').trim())
      .filter(Boolean);
    return PollenGlossary.setCustomTaxa(names, 'replace');
  }

  public async rotateImage(angle: number): Promise<{ success: boolean; width: number; height: number }> {
    // 旋转失败必须冒泡，否则调用方会以为图已转正、继续在错误朝向上标定。
    const res = await this.call<{ angle: number }, { success: boolean; width: number; height: number }>('image.rotate', { angle });
    if (!res || typeof res.success !== 'boolean') {
      throw new Error(tError(-32603, 'image.rotate returned an unexpected payload'));
    }
    return res;
  }

  public async updateControlPoint(
    colIndex: number,
    row: number,
    x: number,
    remove: boolean = false
  ): Promise<boolean> {
    const res = await this.call<{ col_index: number; row: number; x: number; remove?: boolean }>(
      'core.updateControlPoint',
      { col_index: colIndex, row, x, remove }
    );
    return !!res;
  }

  /**
   * 整列同步锚点（画布上一次编辑结束）。
   *
   * 画布上的拖动/删除/微调只改前端模型，必须经这里落到后端 `control_points`；
   * 否则导出面板与 data.csv 读到的还是上一次数字化时的点。
   */
  public async setControlPoints(
    colIndex: number,
    points: Array<{ row: number; x: number; manual?: boolean; source?: string }>
  ): Promise<{
    col_index: number;
    control_points?: Array<{ row: number; x: number; manual?: boolean; source?: string }>;
    points: Array<{ row?: number; y?: number; x: number; source?: string }>;
  } | null> {
    const res = await this.call<
      { col_index: number; points: Array<{ row: number; x: number; manual?: boolean; source?: string }> },
      {
        col_index: number;
        control_points?: Array<{ row: number; x: number; manual?: boolean; source?: string }>;
        points: Array<{ row?: number; y?: number; x: number; source?: string }>;
      }
    >('column.setControlPoints', { col_index: colIndex, points });
    return res;
  }

  /**
   * `core.digitize`，同时带回补偿明细（行数）。
   *
   * 后端返回 `broken_rows` / `ambiguous_rows` 两份行号，此前前端一个消费者都没有：
   * 用户看到的是曲线，看不到"这几百行是补出来的"。调用方用
   * `core/compensationNote.ts` 把它翻成一句话放进 HUD。
   */
  public async digitizeColumnWithStats(
    taxaId: string,
    opts?: { resetManual?: boolean }
  ): Promise<{
    points: ControlPoint[];
    curvePoints: Array<{ x: number; y: number }>;
    brokenRows: number;
    ambiguousRows: number;
  }> {
    const colIndex = this.currentDiagramData.columns.findIndex((c) => c.id === taxaId);
    const res = await this.call<
      { col_index: number; reset_manual?: boolean },
      {
        points: Array<{ row?: number; y?: number; x: number }>;
        control_points?: ControlPoint[];
        broken_rows?: number[];
        ambiguous_rows?: number[];
      }
    >('core.digitize', {
      col_index: Math.max(0, colIndex),
      reset_manual: Boolean(opts?.resetManual),
    });
    const points = this.pickControlPoints(res as any);
    const curvePoints = Array.isArray(res.points)
      ? res.points.map((p) => ({
          y: Number(p.row ?? p.y),
          x: Number(p.x),
        }))
      : [];
    return {
      points,
      curvePoints,
      brokenRows: (res.broken_rows ?? []).length,
      ambiguousRows: (res.ambiguous_rows ?? []).length,
    };
  }

  public async digitizeColumn(taxaId: string): Promise<ControlPoint[]> {
    return (await this.digitizeColumnWithStats(taxaId)).points;
  }

  public async redigitizeAllColumns(resetManual: boolean = false): Promise<{
    success: boolean;
    columns_count: number;
    skipped_locked_count?: number;
  }> {
    return await this.call<
      { reset_manual?: boolean },
      { success: boolean; columns_count: number; skipped_locked_count?: number }
    >(
      'column.redigitizeAll',
      { reset_manual: resetManual }
    );
  }

  public async clearColumnPoints(taxaId: string): Promise<{
    success: boolean;
    col_index: number;
  }> {
    const colIndex = this.currentDiagramData.columns.findIndex((c) => c.id === taxaId);
    return await this.call<{ col_index: number }, { success: boolean; col_index: number }>(
      'column.clearPoints',
      { col_index: Math.max(0, colIndex) }
    );
  }

  private pickControlPoints(res: {
    points?: ControlPoint[];
    control_points?: ControlPoint[];
  }): ControlPoint[] {
    // 采用后端显著性抽稀后的关键控制拐点 (15~32 个波峰波谷)
    if (res.control_points && res.control_points.length > 0) {
      return res.control_points;
    }
    // 后端未返回有效控制点时如实报错，绝不越权前端启发式降采样造数 (ARCHITECTURE §2)
    throw new Error('后端未返回有效控制点(control_points)，数字化无法继续');
  }

  public async exportData(format: 'csv' | 'json' = 'csv'): Promise<string> {
    const res = await this.call<{ format: 'csv' | 'json'; strict: boolean }, string | { csv_content: string }>(
      'core.exportData',
      { format, strict: false }
    );
    if (typeof res === 'string') return res;
    if (res && 'csv_content' in res) return res.csv_content;
    // 严禁在前端自行合成导出内容：那会在后端导出失败时交给用户一份
    // "看起来正常"的 CSV，属于伪造科学结果。前端不再保留任何导出实现。
    throw new Error(tError(-32603, 'core.exportData returned an unexpected payload'));
  }

  // === 后端非 JSON-RPC 的 HTTP 端点 ===
  // `/api/upload` 与 `/shutdown` 不返回 JSON-RPC 信封，但**必须**集中在这里：
  // 调用点各自裸写 fetch 时，错误处理就会各写一套。实测有调用点不查 `ok`，
  // 把错误响应当成功解析，再把 undefined 当路径喂给下一个 RPC。

  /** 后端 origin（去掉 `/rpc` 后缀）。非 RPC 端点都挂在同一 origin 下。 */
  private baseUrl(): string {
    return this.endpoint.replace(/\/rpc$/, '');
  }

  /**
   * 上传文件到后端 `/api/upload`，返回后端落盘后的绝对路径。
   *
   * 契约：成功是 2xx + `{path | saved_path}`；失败是**非 2xx**（不是 JSON-RPC
   * 的 `200 + body.error`）。所以这里必须显式检查 `ok` —— 漏掉就会把错误页当
   * JSON 解析、`path` 取到 `undefined`，然后被原样喂给 `component.installOfflineZip`，
   * 表现为"上传好像成功了，但后端说没这个文件"。
   */
  public async uploadFile(file: File): Promise<string> {
    const formData = new FormData();
    formData.append('file', file);

    let res: Response;
    try {
      const headers: Record<string, string> = {};
      if (this.authToken) {
        headers['X-Straditize-Auth'] = this.authToken;
      }
      res = await fetch(this.signUrl(`${this.baseUrl()}/api/upload`), {
        method: 'POST',
        headers,
        body: formData,
      });
    } catch (err) {
      this.raiseBackendLost('api.upload', err);
    }
    if (!res.ok) {
      throw new Error(tError(-32603, `upload failed: HTTP ${res.status} ${res.statusText}`));
    }

    let json: any;
    try {
      json = await res.json();
    } catch (err) {
      throw new Error(tError(-32603, `upload returned a non-JSON body: ${String(err)}`));
    }
    const path = json?.path ?? json?.saved_path;
    if (typeof path !== 'string' || path.length === 0) {
      throw new Error(tError(-32603, 'upload returned no file path'));
    }
    return path;
  }

  /**
   * 请求后端进程退出（`POST /shutdown`）。
   *
   * 这是**进程控制，不是数据 RPC**，所以不走 `call()`。后端收到请求后立即关闭
   * 监听，连接被重置属于正常路径 —— 调用方只能忽略这个异常。这里显式吞掉并
   * 写明理由，是为了把"为什么可以不处理错误"固定在一处，而不是让每个调用点
   * 各写一个来路不明的空 catch。
   */
  public async requestShutdown(): Promise<void> {
    try {
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (this.authToken) {
        headers['X-Straditize-Auth'] = this.authToken;
      }
      await fetch(this.signUrl(`${this.baseUrl()}/shutdown`), {
        method: 'POST',
        headers,
        body: JSON.stringify({ action: 'shutdown' }),
      });
    } catch {
      // 预期内：后端已开始关闭，连接重置/拒绝均属正常。
    }
  }

  // === 冻结契约 v1.3 多 ROI RPC 核心方法 ===
  public async roiCreate(params: { name?: string; x0?: number; x1?: number; y0?: number; y1?: number; composition?: boolean }): Promise<{ roi: DataRoi; rois_count: number }> {
    return this.call('roi.create', params);
  }

  public async roiUpdate(params: { roi_id?: string; name?: string; xlim?: [number, number]; ylim?: [number, number]; visible?: boolean; composition?: boolean; form_defaults?: any; columns_stale?: boolean; x0?: number; x1?: number; y0?: number; y1?: number }): Promise<{ roi: DataRoi }> {
    return this.call('roi.update', params);
  }

  public async roiRemove(roiId: string): Promise<{ success: boolean; removed_column_ids: string[] }> {
    return this.call('roi.remove', { roi_id: roiId });
  }

  public async roiList(): Promise<{ rois: DataRoi[]; primary_roi_id: string; active_roi_id: string }> {
    return this.call('roi.list', undefined);
  }

  public async roiSetActive(roiId: string): Promise<{ active_roi_id: string }> {
    return this.call('roi.setActive', { roi_id: roiId });
  }

  public async roiSetPrimary(roiId: string): Promise<{ primary_roi_id: string }> {
    return this.call('roi.setPrimary', { roi_id: roiId });
  }

  public async roiGroupCreate(
    roiId: string,
    params: {
      name?: string;
      unit?: string;
      plot_type?: string;
      scale_type?: string;
      exaggeration_mult?: number | null;
      tick_layout?: Array<{ rel: number }>;
    }
  ): Promise<{ roi_id: string; group: ColumnGroup; groups_count: number }> {
    return this.call('roi.groupCreate', { roi_id: roiId, ...params });
  }

  public async roiGroupUpdate(
    roiId: string,
    groupId: string,
    updates: Partial<ColumnGroup>
  ): Promise<{ roi_id: string; group: ColumnGroup }> {
    return this.call('roi.groupUpdate', { roi_id: roiId, group_id: groupId, updates });
  }

  public async roiGroupRemove(
    roiId: string,
    groupId: string
  ): Promise<{
    roi_id: string;
    removed_group_id: string;
    fallback_group_id: string;
    reassigned_columns_count: number;
    groups_count: number;
  }> {
    return this.call('roi.groupRemove', { roi_id: roiId, group_id: groupId });
  }

  public async detectColumns(roiId?: string): Promise<Column[]> {
    return this.call('algorithm.detectColumns', roiId ? { roi_id: roiId } : undefined);
  }

  public async updateColumn(
    colIndex: number,
    updates: Partial<Column>
  ): Promise<{ column: Column; updated_group?: ColumnGroup }> {
    return this.call('column.update', { col_index: colIndex, updates });
  }

  public async removeColumn(colIndex: number | string): Promise<{ success: boolean; removed: number }> {
    return this.call('column.remove', { col_index: colIndex });
  }

  public async clearAllColumns(): Promise<{ success: boolean; count: number }> {
    return this.call('column.clearAll', {});
  }

  public async getSystemConfig(): Promise<SystemConfig> {
    return this.call<void, SystemConfig>('system.getConfig');
  }

  public async checkUpdate(): Promise<{
    ok: boolean;
    latest_tag?: string;
    html_url?: string;
    error_kind?: string;
    message?: string;
  }> {
    return this.call('system.checkUpdate', {});
  }

  public async updateSystemConfig(
    updates: Partial<SystemConfig> & { allowed_hosts?: string[] | string }
  ): Promise<{ success: boolean; config: SystemConfig; message?: string }> {
    return this.call<unknown, { success: boolean; config: SystemConfig; message?: string }>(
      'system.updateConfig',
      updates
    );
  }

  public async getLogInfo(): Promise<{ log_dir: string; log_file: string; file_size_bytes: number }> {
    return this.call('system.getLogInfo');
  }

  public async openLogDir(): Promise<{ success: boolean; log_dir: string }> {
    return this.call('system.openLogDir');
  }

  public async logClientError(params: {
    message: string;
    stack?: string;
    url?: string;
    context?: Record<string, unknown>;
  }): Promise<{ logged: boolean }> {
    return this.call('system.logClientError', params);
  }
}
