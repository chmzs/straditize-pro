# 变更记录（CHANGELOG）

## [2.7.0] - 2026-12-31

### ✨ 新增功能 (Added)
- **尺度自适应 2D 骨架混合折线读取器（PR #285）**：
  - 新增 [line_reader_2d.py](straditize_core/line_reader_2d.py)，并在 [digitize.py](straditize_core/session_parts/digitize.py) `_read_column_profile` 的 `line` 描边分支接入：保留旧 Viterbi 行中心结果作为主干，仅对不可信行（零位卡死 / 右界平台 / 宽横切尖峰）在同源掩膜与灰度带上启用 2D 骨架候选修复；
  - 线宽由欧氏距离变换估计（骨架处中位距离 ×2 = `W_stroke`），按相对平顶度（弃用绝对像素阈值）选择 Sato 尖脊增强或 Sauvola 局部自适应阈值，并施加 `2.5×W_stroke` 孤立单行连续性限幅（连续多行真实尖峰放行）；
  - 仅服务描边图，实心填充继续走 `_band_is_filled` 顶边/右缘逻辑，横线/轴线完全复用 Step 5 清理结果与 `band_axis_offsets`；RPC 与前端字段无变更。
- **QA 10 项诊断、双栏侧栏与自定义基线/单位体系**：
  - Step 8 QA 侧栏升级为 10 项诊断双栏布局，默认总和门禁区间更新为 `< 90% / > 105%`（`QA_DEFAULT_TOLERANCE = 5.0`），支持异常幅值排序、批量轴粗修正与 `* Percent` 汇总列提示；
  - Step 6 支持自定义 `zero_value` 基线、5 种常用单位预设、Counts 取整与 `exclude_from_sum`，并聚合组/列 `axis_stroke_px` 微调（修改后自动重标定组斜率）；
  - Step 7 精度统一至 `0.1px`，取消「进入即自动识别」（改由侧栏/单列按钮触发），新增顶部轴粗微调条与轮廓显隐开关；层位粘贴支持轴感知标签与 `seq(start, end, step)` 生成器；跨列 bar/symbol 高度与平顶粘连切分自适应分辨率。

### ⚡ 体验与优化 (Changed)
- **前景提取提速与类型收口**：拆分 `auto_foreground_mask` 并按图像对象身份缓存，目标色掩膜改用等价 HSV 判据，4000×2400 图谱提取耗时由 ~9.2s 降至 ~0.9s；`StepContext` 移除 `[key: string]: any` 并收口 17 处隐性缺口。
- **年代-深度模型工作流精简**：持久化 `control_points`，支持粘贴外部 `rbacon` 表直接同步控制点（免图像标定），并在黑白/灰度图上桥接蓝色 `14C` 概率块遮挡的 95% 包络线。

### 🐛 问题修复 (Fixed)
- **修复宽 Y 轴描边误判与近零空心曲线（PR #285）**：
  - `_axis_ink_offsets` 支持在高分辨率细柱列（`height >= 20`、`lead <= 0.10 * width`、`column_coverage[lead] < 0.25`）上安全剥离最宽至 6px 的 Y 轴墨迹，并新增 `_effective_baseline_tol` 同步基线锚定容差；
  - `_band_is_filled` 拒绝近零空心描边曲线被误归为实心填充，同时保留实心剪影及 1x 填充 + 5x/10x 外轮廓夸张线。
- **修复连续性守卫与 Step 5 清理后横线残留鬼影（PR #285）**：
  - 统一 `_continuity_guard` 以 `_edge_in_chain` 判定，避免未替换行微小同向漂移绕过孤立跳变限幅；跳过空白/Step 5 已清零行作为连续性锚点，并在 Sato/Sauvola 前用背景灰度回填已清零空行。
- **修复折线曲线在列缺口处被邻列轴头吸到列右缘**：
  - [digitize.py](straditize_core/session_parts/digitize.py) 候选代价新增「右边界杂块」判据（贴列右缘 4px 内 **且** 连通域 ≤ 本列最大连通域 5% → +45 惩罚）。教程图 col0(line) 第 270–282 行原本读到 x=560（列右缘 562）的 7×13px 邻列 Alnus 轴头，填充右缘只有 ~445，读数虚高 25%；
  - 同一处把垂直参考线扫描范围放回整幅列宽（原实现少扫右缘 3px，边界上的邻列轴拿不到惩罚），并把窄竖线上限 `_VREF_MAX_RUN_PX` 由 5 → 8px（实测邻列轴粗 7px）。
- **修复 Step 7 绿线拖拽拦截 Shift/Alt 层位手势与 Step 6 离标字号（PR #285）**：
  - [GeologyCanvas.ts](frontend/src/components/GeologyCanvas.ts) 在 `!e.shiftKey && !e.altKey` 时才允许 `allowZeroDrag`，避免 Step 7 `Shift+点击` 添加层位或 `Alt+点击` 删除层位被绿线拖拽吞掉；
  - [XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 为 `#chk-grp-include-in-sum` 补齐 `font-size: var(--font-size-xs)`，消除 `13.3333px` 离标字号。
- **修复 Y 轴 `primary_axis` 重载被压回 `depth` 与取色崩溃**：统一收口至 `axis_semantics.py`，恢复 Step 6 取色/阈值/排除色整条链路。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- 新增 [test_line_reader_2d.py](tests/unit/test_line_reader_2d.py) 覆盖低清模糊窄尖峰、右界平顶、粗线平顶、零位、轴/横线复用、Sato/Sauvola 分支、2× 降采样兜底、填充跳过、连续性孤立跳变 vs 连续尖峰、宽轴剥离与近零空心曲线（PR #285）；
- 全面修复 `0669704` 与 `00c6e0c` 后遗留的 11 条 E2E 基准失败及 `export-preview-download-rows.spec.ts` / `test_export_r_requires_data.py` 时序与超时抖动，CI 四项门禁（Frontend Build & Unit Tests、Backend Lint & Pytest、E2E Shard 1/2、E2E Shard 2/2）全部恢复绿灯。

## [2.6.1] - 2026-12-08

### ✨ 新增功能 (Added)
- **导出出图大画幅布局与原图叠加质检**：
  - [ExportModal.ts](frontend/src/components/ExportModal.ts) 与 [style.css](frontend/src/style.css) 将导出弹窗扩至 `min(96vw, 1420px) × min(93vh, 920px)`，压缩底部坐标/量程设置条并移除冗余说明占位，使地层图预览区自动吃满剩余高度且无外层滚动条；
  - 新增「叠加原图」对比层，支持正片叠底（白底透明）/ 半透明覆盖 / 差值高亮混合模式、透明度滑块与 `Shift+拖拽/滚轮`（或「调原图对齐」模式）单独对齐底层原图后双层同步缩放平移，像素级核对数字化质量。
- **OCR 审校高频提效工具集**：
  - [OcrReviewTable.ts](frontend/src/components/ocr/OcrReviewTable.ts) 与 [OcrReviewModal.ts](frontend/src/components/OcrReviewModal.ts) 新增可选行范围上下移（`↑`/`↓`，支持局部勾选仅移动中间错位行）、批量粘贴属种名清单（自动剥离序号与多种分隔符）、未收录/手改学名一键记入本地词典并即时转绿，以及单列局部重识（[engine.py](straditize_core/ocr/engine.py) `recognize_single_column` / `ocr.rescanColumn`）；
  - 新增同一底图与分列结构的弹窗会话级状态记忆（自动还原选框、角度、识别结果与手改内容，切图或重分列自动失效），并将顶部未完全配对提示压缩为可折叠单行摘要（[OcrMatchNotice.ts](frontend/src/components/ocr/OcrMatchNotice.ts)）。
- **分辨率分级自适应折线追踪（1+2+3）**：
  - [curve.py](straditize_core/curve.py) 与 [digitize.py](straditize_core/session_parts/digitize.py) 新增 `classify_column_resolution`（按列宽/高度自动分 `low`/`medium`/`high` 三档），为 `low` 窄列启用 2× 横向双三次上采样定位、全级别灰度加权亚像素重心 `subpixel_line_centroid`、斜坡 1px 锯齿保峰平滑 `smooth_subpixel_slope_jitter` 及自适应拐点最小峰距（45px 低清抗锯齿斜坡 MAE `< 0.35px`、尖峰零削峰）。

### ⚡ 体验与优化 (Changed)
- **复杂纹饰填充提取升级（`patterned_fill_4cols.jpg` 实测 4/4 全填实）**：
  - [image.py](straditize_core/image.py) `apply_texture_morphology(mode="fill")` 改用原图右缘空白连通守卫的封闭孔洞填充 `_fill_enclosed_band_holes`，替代固定 `max_size=450` 限制，使纯黑、横条纹、棋盘格（485px²）及稀疏人字纹（3528px²）内部空洞全部填实为 `0/243` 且不淹没列外空白。

### 🐛 问题修复 (Fixed)
- **修复 45° 斜向标签全列左移错位与前端填表抢占**：
  - [engine.py](straditize_core/ocr/engine.py) `order_preserving_align` 改为基于列区间与左缘外扩连续代价函数，消除 45° 旋转框 3px 外扩导致的整表左移 1 格问题；[OcrReviewTable.ts](frontend/src/components/ocr/OcrReviewTable.ts) 抽出 `findMatchedLabelForColumn` 禁止未匹配列抢占已归属其他列的标签或被人工移位解绑的标签。
- **修复 OCR 互换列名或顺移应用时误报重名冲突**：
  - [ocr.py](straditize_core/session_parts/ocr.py) `ocr_apply_labels` 改为两阶段校验（先全部写入模拟副本，再统一校验最终态列名唯一性），解决互换或整体顺移邻列名称时被旧名误拦的问题。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- 同步刷新受亚像素重心与 2× 追踪精度提升影响的黄金快照（[digitize_golden.json](tests/unit/fixtures/digitize_golden.json)、[diagram_payload_golden.json](tests/unit/fixtures/diagram_payload_golden.json)）；
- 修复 [ocr-match-notice.spec.ts](frontend/e2e/ocr-match-notice.spec.ts) 因表格新增勾选列导致的列下标偏移，改用语义类名 `.ocr-raw-text-cell`，本地 MS Edge E2E 3/3 通过；
- 新增纹饰四列实测回归、OCR 局部移位/缓存指纹、分辨率分级 2× 追踪与互换列名不冲突单测。

## [2.6.0] - 2026-12-08

### ✨ 新增功能 (Added)
- **年代-深度手动描点模式与标定态持久化**：
  - [agedepth.py](straditize_core/session_parts/agedepth.py) `agedepth.updateModel` 支持接收并持久化 4 点标定态 `calib_state` 与像素曲线 `px_points`，无需先跑自动识别即可直接手绘并保存年代-深度模型；
  - [AgeDepthTemplate.ts](frontend/src/components/agedepth/AgeDepthTemplate.ts)、[AgeDepthModal.ts](frontend/src/components/AgeDepthModal.ts) 与 [AgeDepthController.ts](frontend/src/components/agedepth/AgeDepthController.ts) 在步骤 ③ 新增「手动描点」入口，完成四点标定后点击 `>= 2` 个点即可实时拟合、同步后端并应用。
- **列级锁定（🔒）与清空转纯手动模式**：
  - [digitize.py](straditize_core/session_parts/digitize.py)、[core.py](straditize_core/session_parts/core.py) 与 [project.py](straditize_core/session_parts/project.py) 支持列级 `is_locked` 持久化，锁定列在单列/批量重识别与重置时自动跳过且拒绝误改；新增 `column.clearPoints` 清空单列全部点进入纯手动描点并支持按手绘锚点重建曲线；
  - [Sidebar.ts](frontend/src/components/Sidebar.ts)、[SidebarBridge.ts](frontend/src/services/SidebarBridge.ts) 及画布工具策略增加列锁图标与「清空」按钮，画布上拦截对锁定列的加/删/拖点操作。
- **组级纹理处理（`texture_mode`）与背景排除色（`exclude_colors`）**：
  - [image.py](straditize_core/image.py) 新增 `remove`（8-连通 `<20px` 去孤立点阵/短划，完整保留 1–2px 连续细黑轮廓）、`fill`（5×5 闭运算 + 去稀疏点阵 + 有界 `<=450px²` 网格填充，不再淹没封闭列框空白区）与 `guided_exclude_color_mask`（带亮度保护踢掉浅橙/浅黄气候事件带，保留穿过色带的黑线）；
  - [XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 在 Step 6 组参数区新增「排除色 + 吸管排除」及「纹理（无/去纹理/填纹理）」控件。
- **Step 6 组级局部二值预览与有效行覆盖率预警**：
  - [core.py](straditize_core/session_parts/core.py) `core.extractForeground` 新增 `preview_columns` 参数，将预览遮罩裁切到当前组列带并返回逐列有效墨迹行占比 `column_coverage`；
  - [XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 与 [InspectorBridge.ts](frontend/src/services/InspectorBridge.ts) 在调组参数时实时显示覆盖率，任意列 `< 70%` 当场点名预警。
- **OCR 框选画布列序号标记层**：
  - [OcrCropperCanvas.ts](frontend/src/components/ocr/OcrCropperCanvas.ts)、[OcrReviewModal.ts](frontend/src/components/OcrReviewModal.ts) 与 [OcrReviewTable.ts](frontend/src/components/ocr/OcrReviewTable.ts) 在顶部框选画布叠加可开关的 `1..N` 列序号胶囊（绿=自动、橙=待确认、红=未识别），并支持下方表格悬停联动高亮。

### ⚡ 体验与优化 (Changed)
- **折线图全局 Viterbi 连续曲线追踪器**：
  - [digitize.py](straditize_core/session_parts/digitize.py) 新增 `_read_line_viterbi_profile`，自动识别并惩罚列内垂直虚线/实线参考线，跳过横贯分区横线与空心散点干扰，基准列 `scan_col23_line` 控制点噪点由 116 降至 71。
- **拐点提取保峰去噪**：
  - [curve.py](straditize_core/curve.py) 为高显著度相邻尖峰启用 `min_distance=2` 防吞峰，新增 `prune_slope_noise` 在严守 `P95 <= 1.95px`、法向误差 `<= 1.8px` 与零削峰前提下裁剪斜坡冗余过渡点（实测难图降噪 13%–16%）。
- **年代-深度自动追踪升级（Issue `#282`）**：
  - [age_depth_tracer.py](straditize_core/age_depth_tracer.py) 在黑白/灰度图上屏蔽离散蓝色 `14C` 概率块（同时保护穿过蓝块的深黑/红色主曲线像素），并新增分离式 95% 虚线包络左右界定向追踪。
- **符号图纵向粘连拆分与手工区间防插点**：
  - [digitize.py](straditize_core/session_parts/digitize.py) 新增 `_read_symbol_profile` 拆分纵向粘连符号；相邻两手工锚点之间重识别不再补插自动黄点，并抑制 `±2px` 近邻重复点。

### 🐛 问题修复 (Fixed)
- **修复夸大列蓝色内点（`main_1x`）网页刷新/重载后变黄**：
  - [ProjectManager.ts](frontend/src/core/ProjectManager.ts) 补齐并全面改为透传归一化（`normalizeProject` 与 `draftToProjectPayload`），不再丢弃 `source`、`isLocked`、`axis_stroke_px`、组级参数等权威字段；[project.py](straditize_core/session_parts/project.py) 与 [system.py](straditize_core/rpc_methods/system.py) 完整落盘并恢复自动与手工 `main_1x`/`exagg_*` 标签。
- **修复纯手动年代模型无 CI 包络时重载崩溃**：
  - [project.py](straditize_core/session_parts/project.py) 恢复 `px_points` 时严格判 `is not None`，消除 `x_min: null` 被转成 0 维 `nan` 数组触发的 `IndexError`，并补齐 `x_depth_y_age` 方向恢复。
- **修复 Step 4 自动分列拖动微调未生效竞态**：
  - [main.ts](frontend/src/main.ts) 为列边界更新引入单列串行队列并在确认分列前 flush 待写微调，叠加 `MIN_COL_WIDTH=4` 防反转。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- 新增前后端双端往返契约门禁 [test-project-roundtrip-contract.mjs](frontend/test-project-roundtrip-contract.mjs) 与 [test_roundtrip_contract_gate.py](tests/unit/test_roundtrip_contract_gate.py)，以及 [test_manual_modes_and_column_lock.py](tests/unit/test_manual_modes_and_column_lock.py)，收录难图样张 [patterned_fill_4cols.jpg](tests/unit/fixtures/hard_diagrams/patterned_fill_4cols.jpg)；
- [ci.yml](.github/workflows/ci.yml) 将 Playwright E2E 拆分为 2 个并行 shard（`--shard=1/2`、`2/2`），将 CI 总耗时由 ~30 分钟压降至 ~15–18 分钟。

## [2.5.1] - 2026-12-04

### ✨ 新增功能 (Added)
- **Step 7–8 夸大列内/外点手工切换与双通道编码**：
  - [GeologyCanvas.ts](frontend/src/components/GeologyCanvas.ts)、[SelectToolStrategy.ts](frontend/src/core/tools/SelectToolStrategy.ts) 与 [digitize.py](straditize_core/session_parts/digitize.py) 新增 `X` 键（Step 7–8 生效）单点及 `Ctrl+左键` 连续区间批量切换控制点 `main_1x`（内点 1×）↔ `exagg_Nx`（外点 N×），仅改 `source` 时保留原墨迹 `x` 坐标，按相邻锚点中点同步邻域行并支持撤销/失败回滚；
  - [pollenCurves.ts](frontend/src/components/canvas/pollenCurves.ts) 为夸大列采用双通道编码：填充色区分 `source`（蓝色 `main_1x` / 黄色 `exagg_Nx`），轮廓色区分来源态（黑色=自动、品红=人工），并在内外点交界处绘制水平虚线分界标。
- **采样层位线鲜红实线高亮与 QA/层位列表点击定位**：
  - [SampleOverlay.ts](frontend/src/components/canvas/SampleOverlay.ts) 与 [GeologyCanvas.ts](frontend/src/components/GeologyCanvas.ts) 支持将选中层位线以 `2.5px` 鲜红实线（`#ef4444`）突出显示并垂直居中；
  - [SamplesPanel.ts](frontend/src/components/steps/SamplesPanel.ts) 与 [QaPanel.ts](frontend/src/components/steps/QaPanel.ts) 打通列表点击跳转定位，[session_parts/qa.py](straditize_core/session_parts/qa.py) 与 [qa.py](straditize_core/qa.py) 为 `violations_over` 与 `empty_horizons` 补齐 `row_px` 字段。
- **组级目标色引导提取与吸管取色**：
  - [roi.py](straditize_core/session_parts/roi.py)、[core.py](straditize_core/session_parts/core.py) 与 [XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 新增 `target_colors` 组级颜色引导提取与画布吸管取色（[GeologyCanvas.ts](frontend/src/components/GeologyCanvas.ts)），在保留实心主曲线的同时剥离黑色点阵与外轮廓干扰，并联动底栏「透视」预览。
- **侧边栏单列/批量「重置识别」**：
  - [digitize.py](straditize_core/session_parts/digitize.py) `core.digitize` 支持 `reset_manual=True` 清空单列手工增删改锚点并重抽；[Sidebar.ts](frontend/src/components/Sidebar.ts) 与 [SidebarBridge.ts](frontend/src/services/SidebarBridge.ts) 新增单列「重置」与「批量重置」按钮及确认弹窗。
- **共识层位删除记忆**：
  - [samples.py](straditize_core/session_parts/samples.py) 新增 `deleted_sample_rows` 记忆手工删掉的 `auto` 共识层位，重提共识时自动跳过；点击「清空全部层位」后一并重置。

### ⚡ 体验与优化 (Changed)
- **Step 4 工作流解耦与 5 按钮明确分工**：
  - [WorkflowController.ts](frontend/src/services/WorkflowController.ts) 取消从 Step 3 切入 Step 4 时的自动分列；[NamingPanel.ts](frontend/src/components/steps/NamingPanel.ts) 重构为 `开始分列` → 画布调整 → `确认分列` → `扫描匹配 taxa 名`（确认后解锁）→ `进入干扰清理(步骤 5)` → `重置步骤4`（仅清空不重建）。
- **画布编辑防误触与精调优化**：
  - [GeologyCanvas.ts](frontend/src/components/GeologyCanvas.ts) 将控制点方向键水平微调步长减小为 `1/3px`（垂直保持 `1px` 整行），释放左键双击（不再触发视口缩放/自适应居中），并省出快捷键 `C`。
- **重新数字化保留手工增删**：
  - [digitize.py](straditize_core/session_parts/digitize.py) 新增 `deleted_points` 抑制表（`±2px` 容差，随列重排迁移），普通重识别保留手工增/微调点（曲线真正经过手工点）并避开手工删除点；`reset_manual=True` 时彻底重置。
- **Step 8 QA 联动与刷新**：[QaPanel.ts](frontend/src/components/steps/QaPanel.ts) 点击「重新执行 QA 诊断」强制跳过缓存重算，异常列表联动显示 Y 轴属性（年代/深度）与单位。
- **透视预览隔离、高对比配色与 Step 6 紧凑布局**：
  - [core.py](straditize_core/session_parts/core.py) 与 [ToolbarBridge.ts](frontend/src/services/ToolbarBridge.ts) 将底栏「透视」滑条改为纯预览模式（`preview_only=True`），不污染全局掩膜与阈值；[image.py](straditize_core/image.py) 叠层改为高对比半透明青色 `(6, 182, 212, 175)`；
  - [Toolbar.ts](frontend/src/components/Toolbar.ts) 修复底栏搬迁后关闭透视时滑条未同步隐藏的问题；[XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 收紧 Step 6 组参数控件高度与排版，「放大」精简为 `×1` / `5×` 快捷按钮。

### 🐛 问题修复 (Fixed)
- **修复中间插入列改名失败与排序错位**：[core.py](straditize_core/session_parts/core.py) `column_add` 写入唯一 `id`/`roi_id` 并按 `startX` 自动重排迁移索引；[naming.py](straditize_core/rpc_methods/naming.py) 兼容 `taxa_<idx>`/`col_<idx>` 寻址。
- **修复 `bar` 图形编辑、共识双线与稠密粘连拆分**：
  - [digitize.py](straditize_core/session_parts/digitize.py) 为 `bar`/`symbol` 列实现离散柱条同步（删点清零整根柱条、改点平顶同步、不注入 0 轴假点），并在 `_extract_bar_centers_map` 中对粘连高块按局部波峰拆分多柱；
  - [core.py](straditize_core/session_parts/core.py) 修复 `bar` 列共识层位出现双线与空白区多余假线问题，确保仅在真实 `bar` 中心产出唯一共识层位。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- 新增后端单测 [test_exagg_source_toggle.py](tests/unit/test_exagg_source_toggle.py)、[test_bar_control_point_edit.py](tests/unit/test_bar_control_point_edit.py)、[test_column_add_order.py](tests/unit/test_column_add_order.py)、[test_redigitize_preserves_manual_and_deleted.py](tests/unit/test_redigitize_preserves_manual_and_deleted.py)、[test_bar_consensus_single_horizon.py](tests/unit/test_bar_consensus_single_horizon.py)、[test_bar_merged_split.py](tests/unit/test_bar_merged_split.py) 与 [test_threshold_preview_isolation.py](tests/unit/test_threshold_preview_isolation.py)，更新 `qa_summary_golden.json` 与 `digitize_golden.json`；
- [ci.yml](.github/workflows/ci.yml) 拆分为 `frontend`（`ubuntu-latest`）、`backend`（`windows-latest`）、`e2e`（`windows-latest`）三路并行并启用 npm 缓存；
- 全量后端测试、`pixi run lint`、`npm --prefix frontend run build` 与 `npm --prefix frontend test` 全部通过。

## [2.5.0] - 2026-12-03

### ✨ 新增功能 (Added)
- **全局二值透视阈值滑块与组级阈值覆写**：
  - 底栏「透视」按钮旁新增实时阈值滑块（`#inp-binary-threshold`）与「自动」复位按钮，拖动后防抖重算 `core.extractForeground(return_overlay=True)` 并实时刷新前景掩膜叠加层；
  - [roi.py](straditize_core/session_parts/roi.py)、[core.py](straditize_core/session_parts/core.py) 与 [XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 新增 `ColumnGroup.threshold`（`0..255` 或 `null` 跟随全局），[digitize.py](straditize_core/session_parts/digitize.py) 通过 `_extraction_mask_for_column` 按组局部二值化，在不破坏其他正常组的前提下完整提取低饱和度浅灰绿列。
- **更新内置示例与完整工程 Demo**：
  - [straditize_core/assets/](straditize_core/assets/) 统一命名并收录 **Allen 1999 Monticchio**（`allen1999-monticchio.jpg`、`allen1999-bacon.jpg`、`allen1999_monticchio.tar`）与 **RLGH3**（`rlgh3-pollen.png`、`rlgh3-bacon.jpg`、`rlgh3_pollen.tar`），同步归档原真值 CSV 至 `tests/data/figures/bench/data/`；
  - 下线 `gahai`/`ngamring` 示例与 `bchron_stepped.png` 下拉项（测试夹具迁入 `tests/data/figures/age_models/`），清理 `tests/data/figures/plates/` 与无用测试数据。

### ⚡ 体验与优化 (Changed)
- **OCR 属种词典扩展与顺序对齐增强**：扩充 `pollen_harmonization.json`（+1,389 属种），[dictionary.py](straditize_core/ocr/dictionary.py) 增加 ASCII 护栏，[engine.py](straditize_core/ocr/engine.py) 增加分块 DBNet 检测、波谷切分、漏列重扫与保序 DP 对齐。
- **出图样式规范**：[strat_plot.py](straditize_core/strat_plot.py) 与 [export_docs.py](straditize_core/session_parts/export_docs.py) 导出图的 `bar`/`line` 轮廓统一改为纯黑加粗（`lwd=1.5`）。
- **主图换图自动重置年代深度状态**：[FileLoaderService.ts](frontend/src/services/FileLoaderService.ts) 在本地选图与切换范例前调用 `project.new` 清空上一工程的年代深度底图与模型结果。

### 🐛 问题修复 (Fixed)
- **修复删列右边界继承与竖线清理截断**：[core.py](straditize_core/session_parts/core.py) `column_remove` 删除同 ROI 相邻假列时自动把 `endX` 继承给前一列；[cleanup.py](straditize_core/session_parts/cleanup.py) `_geometry_mask` 为 `axis == "v"` 补齐实心填充内部横向连通性保留，解决删除竖向干扰线后曲线在竖线处截断的问题。
- **修复年代-深度提取多方向与多面板问题**：
  - [age_depth_tracer.py](straditize_core/age_depth_tracer.py) 修复 `x_depth_y_age` 模式下 `px_y_lower`/`px_y_upper` 上下界像素颠倒，限制未封边坐标框外缘过冲避免吞入顶部 `Log of Objective` MCMC 面板，并增加未追踪连续断档与 `chroma` 弱虚线自适应阈值恢复；
  - [agedepth.py](straditize_core/session_parts/agedepth.py) 提取 `_fill_known_sample_ages` 在 `primary_axis == 'age'` 时保留样本已知年代，避免外推层位 `age` 列显示为空。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- **测试基线迁移与门禁通过**：将 33 个单测、E2E 用例（`step1-load.spec.ts`、`ocr-match-notice.spec.ts`）与黄金快照基线迁移至 `rlgh3-pollen.png`，补齐 `test_group_threshold_override.py`、`test_vertical_line_removal_preserves_filled_curve_connectivity`、`TestMultiPanelAndAgeAxisRecovery` 等回归测试；`pixi run lint`、`pixi run test`、`npm --prefix frontend run build`、`npm --prefix frontend test` 全部通过。

## [2.4.2] - 2026-12-03

### ✨ 新增功能 (Added)
- **步骤 6 组级轴线粗统一应用**：[XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 新增「应用至全部组」按钮，一键将当前组实测 `axis_stroke_px` 同步至当前 ROI 所有分组。
- **年代-深度模块完整支持 `X=深度, Y=年代`（标准 Bacon 布局）**：
  - 后端 [age_depth_model.py](straditize_core/age_depth_model.py)、[agedepth.py](straditize_core/session_parts/agedepth.py) 与 [age_depth_tracer.py](straditize_core/age_depth_tracer.py) 透传并持久化 `axis_orientation`（`x_age_y_depth` / `x_depth_y_age`），`to_inspection_data()` 与 `mapped_samples` 按朝向输出对应像素轨道；
  - 前端 [AgeDepthController.ts](frontend/src/components/agedepth/AgeDepthController.ts)、[AgeDepthCanvas.ts](frontend/src/components/agedepth/AgeDepthCanvas.ts) 与 [AgeDepthModal.ts](frontend/src/components/AgeDepthModal.ts) 打通朝向切换、标定坐标互转、RDP 控制点重拟合、测年点拾取及工程还原，标定清单动态提示横/纵轴向与不限顺序说明。

### ⚡ 体验与优化 (Changed)
- **独立导出 CSV 增加 UTF-8 BOM**：[ExportModal.ts](frontend/src/components/ExportModal.ts) 单独下载的 `*_matrix.csv` 添加 `\ufeff` 前缀，避免 Windows Excel 双击直开时 `μm`/中文列名乱码；归档包内 `data.csv` 保持纯 UTF-8 以兼容 R `read.csv()`。
- **步骤 7 画布层位防误触**：[SelectToolStrategy.ts](frontend/src/core/tools/SelectToolStrategy.ts) 移除空白区裸左键自动插层位，统一改为 `Shift+点击` 添加、`Alt+点击` 删除。
- **分组与编辑体验优化**：[XTicksPanel.ts](frontend/src/components/steps/XTicksPanel.ts) 选列期间锁定属性卡防误改默认组，且「仅本列」轴粗覆盖限定在当前组并标注列名；[Sidebar.ts](frontend/src/components/Sidebar.ts) 行内改名输入时若列清单未变仅原地同步高亮，消除光标回跳开头与拖选/粘贴中断问题。

### 🐛 问题修复 (Fixed)
- **修复 `bar` 图形提取与共识层位合并问题**：
  - [digitize.py](straditize_core/session_parts/digitize.py) `bar` 列统一改用 `_extract_bar_centers_map` 提取柱心控制点，消除每根柱子生成两个拐点与零值谷底蓝点；[pollenCurves.ts](frontend/src/components/canvas/pollenCurves.ts) 上限化 `barThickness`；
  - [core.py](straditize_core/session_parts/core.py) 共识层位识别支持「一个 bar 就是一个层位」：优先读取 `bar`/`symbol` 列既有控制点、禁止同列不同柱体合并、不受 `min_taxa_support` 过滤，并将簇中心锚定至 bar 柱心。
- **修复误标 `5×` 改回 `1×` 与手工点删后复活**：[digitize.py](straditize_core/session_parts/digitize.py) 在非放大倍率下清除残留 `area_exaggerated` 并继承组级 `plot_type`，且 `set_control_points` 同步清理已删除的手工点记录防止重数字化复活。
- **修复多 ROI 合并、跨步状态与边界提交**：[roi.py](straditize_core/session_parts/roi.py) 修复 `merge_groups` 的 `roi_id` / `default_group_id` 同步；[SelectToolStrategy.ts](frontend/src/core/tools/SelectToolStrategy.ts) 与 [main.ts](frontend/src/main.ts) 修复拖动列分割线后漏提交相邻列与未重数字化问题；[WorkflowController.ts](frontend/src/services/WorkflowController.ts) 与 [CleanupManager.ts](frontend/src/services/CleanupManager.ts) 修复步骤回退保留清理状态及默认关闭二值叠层。
- **修复年代深度反演单调方向耦合**：[age_depth_tracer.py](straditize_core/age_depth_tracer.py) 修复 `ascending` 与 `depth_increases_downward` 耦合导致的反向报错。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- **补齐回归测试与基线**：新增 `test_11_x_depth_y_age_bacon_orientation`、`test_bar_column_preserves_every_bar_as_horizon`、`test_deleted_manual_point_does_not_resurrect_after_redigitize`、`test_cleanup_pipeline.py` 与 `test_roi_group_clear_calibration.py`，同步更新 `project_save_golden.json` 与 `digitize_golden.json`。
- **全量门禁通过**：`pixi run lint`（ruff + consistency_check + check_rpc_spec_drift + check_tracked_ignored）、`npm --prefix frontend run build`、`npm --prefix frontend test` 及后端 pytest 套件全部通过。

## [2.4.1] - 2026-12-02

### 🐛 问题修复 (Fixed)
- **修复多列分段/多形态切片出图触发 `par(fig)` 越界崩溃**：`rioja::strat.plot` 内部写死 `par(fig = figCnvt(orig.fig, c(x1, min(x1 + 0.4, 0.9), ...)))`，当右侧切片起点 `xLeft >= 0.90` 时会因 `x2 <= x1` 报错；现将 [strat_plot.py](straditize_core/strat_plot.py) 的 `x_right` 上限收紧至 `0.89`、超列数时按比例缩放间距并钳位每片 `xLeft <= 0.885`，同时修复 [plotting.py](straditize_core/session_parts/plotting.py) 在首列为 `horizon_id` 时属种列索引切片未跳过 `depth`/`age` 的问题。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- **发布流程规范化**：新增 [docs/release-checklist.md](docs/release-checklist.md) 明确发版前复盘、四处版本号同步、`CHANGELOG.md` 体例及 tag/Release 流程。
- **修复 E2E 测试对齐 `horizon_id` 首列口径**：更新 `step7-paste-depths.spec.ts`、`export-preview-download-rows.spec.ts`、`export.spec.ts`、`journey.spec.ts` 按列名 `depth` 解析导出矩阵（7 条 E2E 实跑通过，GitHub Actions `CI Quality Gate` 全绿）。
- **新增出图回归测试**：`test_many_columns_and_horizon_id_never_trigger_par_fig_error` 验证 25 列 + `horizon_id` + 右侧分段/多形态切片真 R 渲染通过。

## [2.4.0] - 2026-12-02

### 🔧 破坏性变更 (Breaking)
- **数据三表物理完全解耦与命名统一**：
  - 主数据矩阵（`data.csv`）与导出预览表始终以 4 位定长 `horizon_id`（`H0001..H9999`）为首列主键、次列为物理 Y 轴（`depth` 或 `age`），彻底剥离年代衍生列（`age_est` / `age_lower` / `age_upper` / `sed_rate`）。
  - 年代-深度表统一为 `age_depth.csv`（禁止连字符 `age-depth`），列结构固定为 `horizon_id,depth,age,age_lower,age_upper,sed_rate`。
  - 蒙特卡洛集合矩阵统一为 `age_ensemble.csv`（`.tar` / `.zip`）与 `age_ensemble` sheet（`.xlsx`），列名统一为 `horizon_id,depth,ens_0001,ens_0002,...`，`depth` 保留 4 位小数与主表精确 Join；严禁将 `ensemble_tables` 写入工程 JSON。
- **工程归档主向量文件更名为 `stradpro.json`**：`.tar` / `.zip` 工程包内的核心向量模型文件由 `straditize.json` 统一更名为 `stradpro.json`，并同步更新前端工程校验、后端读写与全部文档规范。

### ✨ 新增功能 (Added)
- **年代深度模型 RDP 分段线性拐点与区间继承**：
  - 中值曲线与 95% 置信包络改用 Ramer-Douglas-Peucker（RDP）提取真实几何拐点并生成可控手柄；
  - 自动继承主图深度标定区间（支持 `rangeManualOverride` 保护），新增顶栏「更换图像」按钮（支持替换底图并重置区间覆写标记）。
- **完整 RPC 接口全量索引**：`docs/JSON_RPC_SPECIFICATION.md` 新增 §4B，1:1 对齐 `protocol.ALL_RPC_METHODS` 全部 116 个后端接口。

### ⚡ 体验与优化 (Changed)
- **通量计算与网格提取向量化**：`extract_grid_values` 改用向量化实现，通量计算异常不再静默吞掉而是显式报错；`digitization_date` 默认值自动设为当天日期。
- **界面规范统一与过时项清理**：
  - 浏览器标签页标题移除硬编码版本号（`Straditize Pro - ...`），`exporter_xlsx.py` `readme` sheet 移除硬编码 `v2.0` 与过时首列描述；
  - 年代深度弹窗移除与三表解耦冲突的「导出速率列（写入花粉数据集）」过时区块，「更换图像」按钮统一为 `ui-btn--secondary ui-btn--xs` 并对齐顶栏垂直居中。
- **工程文档体系治理**：清理 68 个一次性诊断/归档文档与临时截图，`docs/ARCHITECTURE.md` 移除已归档至 `legacy` 分支的 `straditize/` 目录项并同步 `assets/tutorials/`、统一桌面模式与 `axis_stroke_px` 规则。

### 🐛 问题修复 (Fixed)
- **修复等距网格提取字段读取错误**：`core.extractGridValues` 前端读取 `res.data`（原误读不存在的 `res.records`）。
- **修复 `.xlsx` 多表导出漂移**：`export_multi_xlsx` 的 `age_depth` sheet 改用 `get_age_depth_dataframe()` 补齐 `age` 与 `sed_rate`，`age_ensemble` sheet 自动补齐 `horizon_id` 首列。
- **修复 `.tar` 载入恢复**：`project_load` 载入 `.tar` 时自动从 `age_ensemble.csv` 恢复 `ensemble_tables` 并从 `control_points` 回填 `column_points`。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- **全量门禁 100% 通过**：`pixi run test`（1238 passed, 5 skipped, 80 subtests passed）、`pixi run lint`（ruff + consistency_check + check_rpc_spec_drift + check_tracked_ignored）、`npm --prefix frontend run build`、`npm --prefix frontend test` 及 `pixi run test-contract`（6 passed）全部通过。

## [2.3.0] - 2026-12-01

### 🔧 破坏性变更 (Breaking)
- **出图统一切换为纯 `rioja::strat.plot()`，移除 `riojaPlot` 依赖**：本机出图与导出脚本 `plot_strat.R`
  现统一使用 CRAN `rioja::strat.plot()`（同步兼容 webR），缺 `rioja` 时硬失败并提示 `install.packages("rioja")`。
  应用内渲染通过 Base R `strwrap()` / `bquote(italic(...))` 保留长标签折行与斜体、通过 `strwidth()` 自适应边距防裁切、
  通过连续同形态切片 `add = TRUE` 保留逐列 `area/bar/line/symbol` 与主色 `darkgreen` / 夸大 `#cce0cc`。
  同步删除 `RIOJAPLOT_ONLY_KEYS`、`plot.render` 响应里的 `unsupported` 字段与对应 warning。
- **合并 `serve` 与 `app` 启动模式**：移除独立 `serve` 子命令，统一由桌面应用入口启动（默认带顶栏退出按钮）；开发脚本 `support/dev_up.py` 改用 `--no-lock` 跳过单实例锁实现多开。

### ✨ 新增功能 (Added)
- **离散符号（`symbol`）读取器与细柱条（`bar`）横向投影优化 (#133)**：
  - 新增 `symbol` 连通域质心存在度读取器，支持跳过连续曲线 RDP 采样、直接按符号质心生成控制点；
  - `bar` 读取器改用基线相对阈值过滤（`c_start + axis_stroke_px + 0.5`）与伸出长度加权质心行，消除 1–2 px 细柱抗锯齿分裂。
- **可中止的逐列批量数字化进度条 (#277)**：步骤 7/侧栏批量数字化与全部重提改为逐列异步进度浮层，支持「当前列完成后中止」并保留已完成列结果。
- **45° 倾斜斜体属种表头 OCR 与复合学名解析**：放宽旋转后细斜体字高连通域阈值（`bh >= 5`），补充欧洲花粉属词典、斜体形近容错与双名/`-type`/`spp.` 结构化匹配（`pollen_area_riojaplot.png` 命中率 `0/20 → 20/20`）。
- **年代-深度模型状态可观测性 (#266)**：`core.getStatus` 与 `export.getReadiness` 显式返回 `age_depth_model` 存在性与深度/年龄范围。
- **教程与真值基准体系扩展**：新增 `docs/tutorials/05_symbol_and_bar_diagrams.md`（柱状与离散符号图）、`06_benchmark_riojaplot.md`（RiojaPlot Abernethy 真值复现基准）并在 `README.md` 补充实测精度表。

### ⚡ 性能与体验优化 (Changed)
- **单列数字化 `O(N²)` → `O(N)` 33× 加速 (#277)**：`count_axis_pileups` 向量化，[`prune_axis_pileups`](straditize_core/curve.py) 改用双向链表与局部区间增量误差缓存，2000×3000 锯齿合成图单列耗时由 `16.250 s` 降至 `0.486 s`。
- **ROI 纵向边界自动框定修复 (#6)**：`_axis_spine_region` 改用 `>= 0.45 * H` 纵轴 p90 聚类与最长连续段截取，剔除底端 X 轴基线与框外杂线（`Zhou2024` `[303,1851] → [316,1835]`、`Han2026` `[266,744] → [238,864]`，均 0 px 误差）。
- **工作流与状态防呆 (#275, #276, #278)**：拦截 `0×0` 零面积 ROI 分列与数字化；无图或无效 ROI 时禁用推进按钮；Bacon 年代脚本注入 `set.seed(42)` 与参数头保证可复现。

### 🐛 问题修复 (Fixed)
- **QA `group_slope` 模式下「标度: 0.8 超刻度」误报修复**：`qa.py` 改按列右缘换算满量程上限，不再把 1 px 斜率当成 `declared_max`。
- **导出五通道 X 标定门禁统一 (#255)**：未标定列在全部 5 个导出通道统一以 `JsonRpcError(-32003)` 显式拦截。
- **未标定列不参与 QA 聚合 (#272)**：QA 摘要排除未标定列且返回 `peak = null`（界面显示 `--`）。
- **年代-深度与样本主键对齐 (#260, #267, #270)**：`sync_to_samples` 按 `horizon_id` 主键连接并校验数组长度；暴露 `depth_basis` 与 `depth_mismatches` 诊断。
- **去线掩膜与手工点撤销链修复 (#254, #256, #258, #264)**：步骤 7 样本操作接入单栈 `undoStack`；`degrid` 与列几何变更自动作废受影响点集并保护撤销快照；锚点回退恢复窗内原始数字化点。
- **OCR 逗号列表解析与标签按索引吸附 (#265, #273)**：修复 `applyLabels` 逗号拆分/去重/编号剥离与 `snapLabels` 缺省 `id` 折叠问题。
- **R 出图子进程工作目录收敛**：`render_strat_diagram` 与 `render_with_rioja` 显式指定 `cwd = out.parent`，防止仓库根目录残留 `Rplots.pdf`。

### 🛡️ 工程门禁与测试 (Engineering & CI/CD)
- **后端单测与黄金基线同步**：全量后端 1230+ 项测试、`check_tracked_ignored.py`、`check_rpc_spec_drift.py` 与前端 `tsc` / UI 一致性 / 元素 ID / 单栈撤销门禁全部接入并保持全绿。
- **隐私工作区隔离**：`.gitignore` 新增 `private_ip/` 屏蔽本地论文、专利与软著筹备文档。

### 专题技术记录 (Technical Deep Dives)

#### 1. `group_slope` 标定下的 `declared_max` 与轴粗守恒验证
- **现象**：`group_slope` 模式下 `ColumnScale.val1` 存的是 `1 px` 斜率（如 `0.8046%/px`），`qa.py` 直接读 `scale.declared_max` 导致所有峰值 `> 0.8%` 的列误报「超刻度」。
- **修复**：`qa.py` 在 `scale.source == "group_slope"` 时通过 `scale.px_to_value(endX)` 计算列右缘满量程；实测 `pollen_area_riojaplot.png` 在 `axis_stroke_px = 1` 下，45 行百分比总和由 `100.01%–109.75%` 降至 `88.15%–98.65%`，空白列由 `0.402%` 归零至 `0.000%`。

#### 2. `prune_axis_pileups` 双向链表增量缓存优化 (#277)
- **根因**：`cProfile` 实测 `hunt-r19` 单列 `16.250 s` 中 `97.4%`（`15.830 s`）耗在 `prune_axis_pileups` 每删一点就重扫全表与全列 `np.interp`。
- **方案**：`count_axis_pileups` 向量化后，用双向链表仅对受删除影响的局部区间 `[lo, hi]` 重算插值误差与 `over_tol_count`，单列降至 `0.486 s`（`prune_axis_pileups` 降至 `0.090 s`）。

#### 3. 45° 倾斜斜体属种 OCR 与复合学名匹配
- **根因**：45° 旋转拉平后细斜体字高 `bh = 6.0–7.8 px`，原 `bh >= 8` 过滤把所有属种名全部丢弃。
- **方案**：阈值放宽至 `bw >= 12, bh >= 5, area >= 20`（保持 `3 px` 裁剪防跨列合并），配合 `_match_compound_taxon`（仅限 `cls == "pollen"` 且空格次词小写开头），20 属种全部命中。

## [2.1.0] - 2026-11-20

### ✨ 新增功能 (Added)
- **项目名称自定义与全流程持久化**：顶栏（Toolbar）与导出面板（ExportModal）新增项目名称输入框，实时双向同步内存与后端 `project.setName` RPC；所有导出下载产物（`.tar`, `.csv`, `.xlsx`, `.zip`）动态采用自定义前缀。
- **柱状图（Bar）单峰中心提取与去噪**：对柱状图提取水平方波物理正中行（`best_rows[len // 2]`）作为单点几何中心，杜绝单柱双点；基线 0 值处控制点 100% 滤除。
- **自适应双轨共识层位提取 (PR #124, #128)**：极性分离（波峰/波谷独立聚类），局部密度自适应容差 `tol(y) ∈ [1.2, 3.5]px`，自适应区分连续曲线与离散样品。
- **等距网格层位提取 (PR #52, #49)**：步骤 7 提供独立等距网格采样入口（`samples.fromDepthGrid`）。
- **离散拐点长表导出 (PR #122, #123)**：新增 `dataset="turning_points"` 长表格式标准导出出口。
- **QA 质量诊断三旗标体系 (PR #116, #91)**：新增轴盲区（`FLAG_AXIS_BLIND`）、截断（`FLAG_TRUNCATED`）与夸大倍率（`FLAG_EXAGG_RATIO`）诊断旗标。
- **属种列多选与批量数字化 (PR #129, #130, #126)**：侧边栏支持 Shift/Ctrl 批量选中，支持批量切换读取方式与批量重新数字化。
- **ROI 角点快速微调聚焦与快捷键**：步骤 2 支持 `1`（左上角）、`2`（右下角）、`F`（整屏适应）与面板快捷按钮组。
- **画布快捷键与倍率操作 (#106, #107)**：支持 `Alt + 方向键` 视口平移与方向键微调；步骤 6 放大倍数旁增加 `×1` 按钮。
- **一键自包含出图包 ZIP 导出 (PR #66)**：包含数据 CSV、R 绘图脚本、SVG 产物与说明文档。

### ⚡ 体验与优化 (Changed)
- **画布与侧栏双向平滑联动滚动 (#131)**：点击图中列，侧栏平滑滚动并将对应属种卡片居中高亮。
- **全系统色彩定义对齐与光晕视觉 (#108)**：步骤 6 组按钮与画布组线同色对齐，属种卡片增加同色彩点与色条，选中组提供光晕高亮。
- **步骤 7 界面重构与概念解耦 (PR #125, #103)**：单列属性收敛至左侧侧栏，步骤 7 右侧锁定层位发现，真实样品与等距网格彻底解耦。
- **出图包默认采用无损矢量 SVG 与 Cairo (PR #115, #105)**：R 脚本默认输出 cairo SVG，字形轮廓化，补齐面状填充 `plot.poly = TRUE`。
- **分段出图与列量程统一口径 (PR #75)**：统一 normalize、混排与全 fixed（自动等宽）三情景。
- **列名防叠字渲染 (PR #65)**：画布标签按设备物理像素间距排布，超低缩放比下不再叠字。
- **HUD 状态反馈优化 (PR #64, #78)**：HUD 闲置 6 秒后自动平滑淡化；数字化补偿过程透明化提示。

### 🐛 问题修复 (Fixed)
- **步骤 7 侧栏点选列恢复展示单列检查器**：修复步骤 7 侧栏点选属种列时未同步设置 `selectedEntity` 导致右侧单列属性面板未挂载、列删除（`#btn-col-delete`）与重新取数（`#btn-col-digitize`）操作不可达的问题。
- **峰谷自动提取控制点无损合并**：修复 `algorithm.extractTurningPoints` 在重新检测峰谷时初始化空字典导致未标为 manual 的已有控制点被全部抹除的缺陷；重构为在现有控制点字典基础上合并新峰谷点并保护手工点。
- **导出面板触发通道精准化**：修复步骤 8 QA 面板【打开导出面板】按钮由于 CSS 选择器包含宽松的 `[title*="导出"]` 误命中顶栏项目名称输入框导致导出模态框无法弹出的问题，严格收敛为针对 `#btn-export-csv` 的精准调用。
- **侧边栏属种卡片静态重复 ID 消除**：移除侧栏属种卡片循环中生成的静态重复 ID（`btn-col-delete`, `btn-col-digitize`, `btn-extract-turning-points`），完全迁移至 class 委托，保证单列检查器中相关 ID 的全局唯一性。
- **工程导入前缀项目名丢失修复**：解析 `*_project_*.tar` 归档文件名自动恢复真实项目前缀（杜绝 `original.png` 黑名单退化为 `straditize`）；并在 `straditize.json` 补充 `project_name` 持久化字段。
- **组级形态与单位无损继承 (Bar / Line / Symbol / %)**：修复工程载入期列级被硬编码默认写入 `"area"` 覆盖组形态的缺陷，恢复组形态向列无损穿透。
- **工程导入去线掩膜丢失修复**：载入工程后按原项目已确认的干扰线（`status == "removed"`）、排除区与笔迹无条件重建派生掩膜，杜绝横竖干扰线复活。
- **R 脚本出图形态与百分比归一化修复**：当列组单位为 `%` 时，自动在导出的 `plot_strat.R` 脚本注入 `style$scale.percent <- TRUE`，统一按 0–100% 相同物理比例绘制；修正 R 导出模板硬编码 `plot.poly = TRUE, plot.line = TRUE` 导致柱状图误画面积和外围包络线的缺陷，按列动态下发 `plot.poly`, `plot.bar`, `plot.line`, `plot.symb`。
- **导出 CSV 行尾换行符收敛为 LF (PR #123)**：强制全出口使用 `\n`，消除 Windows 下重复转译为 `\r\r\n` 的数据污染事故。
- **假插值宽表彻底裁撤 (PR #122, #123)**：废弃猜测性假插值；未标定列明确输出为 `null` 而非虚构数值。
- **工程重开行数塌陷修复 (#121, PR #123)**：修复重载工程因内存态未落盘导致数据行从 625 行塌陷至 344 行的缺陷，提供自动重算补齐保障。
- **导出表首列跟随轴性质修正 (#114, PR #116)**：主轴为年代时表头正确标为 `Age`，不再硬编码 `Depth`。
- **导出预览表格纵向滚动修复 (#102, PR #123)**：修复模态框溢出样式隐藏滚动条问题，恢复大表流畅滚动。
- **贴轴拐点去堆叠防抖 (#127, PR #130)**：允许去堆叠包含等值点，显著度阈值提至 2.5px，消除 1px 轴粗量化抖动伪峰。
- **检视行集口径收敛为 `[y0, y1)` (PR #77, #60)**：ROI 下边界行属图框而非层位，全流程采用右开区间，消除列底虚假零值与负值报错。
- **夸大列断线补偿与峰值计算 (PR #55, #56)**：断裂行按「内线 × 倍率」补偿；修复侧边栏峰值未除倍率导致的虚高显示。
- **0 点几何与轴线粗度纠偏 (PR #62, #67, #72)**：0 点定义为「列左缘 + 轴粗」，面积与柱条填充从 0 点起画，不再包裹轴线。
- **排除区墨迹掩膜联动 (PR #53)**：掩膜变动后自动作废逐行点集并重新计算。
- **清除 `core.reset` 惰性属性残留 (PR #71)**：修复重置会话时旧工程属性污染下一张图的缺陷。
- **消除 `'cm'` 假兜底与类型谎言 (#117, PR #130)**：标定与层位单位放开可选，消除 11 处非空假设。
- **设置页 Rscript 路径保护 (#104, PR #115)**：修复保存配置时未改动误发清空指令抹掉路径的缺陷。
- **ROI 局部坐标更新校验 (PR #74)**：修复单坐标更新被静默忽略的问题，半截参数显式拒绝。

### 🛡️ 质量门禁与安全 (Engineering & CI/CD)
- **发布流水线质量门禁（Pre-Release Quality Gate）**：`build-release.yml` 引入前置阻塞式门禁 Job，全量前后端测试与 Lint 未 100% 通过前严禁启动构建与发布。
- **CI 自动化与类型检查强化**：CI 全面接入 `test:e2e:typecheck` 与 417 个 DOM 元素 ID 双向静态扫描。
- **换行符物理门禁**：增加 `test_csv_file_has_no_carriage_return` 测试，从字节层锁死 LF 规范。

### 详细专题记录 (Technical Deep Dives)

### 导出 CSV 行尾换行符全平台统一收敛为 LF（PR #123）

- **契约**：无论 Windows / Linux / macOS，所有 CSV 导出（包括单表导出、多 ROI tar 归档与 LiPD 序列化）一律显式指定 `lineterminator="\n"`。
- **根因**：历史 `test_csv_line_endings.py` 曾出现将 `\r\n` 二次翻译为 `\r\r\n` 的事故，根因是文本模式缺 `newline=""`。本次彻底规范为标准 LF。
- **判据**：新增 `test_csv_file_has_no_carriage_return` 机械级门禁（`count(b"\r") == 0 and count(b"\n") == n`）；golden 基线只在 digest/size 字段漂移且大小减少量精确等于物理行数。

### 自适应双轨共识层位提取与步骤 7 界面重构（PR #124, #128, #103）

- **算法**：波峰与波谷极性分离并独立聚类，防止削峰填谷；$\le 1\text{px}$ 抖动点无损融合；局部密度自适应容差 `tol(y) ∈ [1.2, 3.5]px`，在密集区防过度合并，稀疏区消除离散孤点。
- **交互**：步骤 7 右侧锁定真实样品层位发现，将等距网格独立成明确二级入口（#103），彻底剔除单列多余倍率输入。

### 属种列多选与批量数字化操作（PR #129, #130, #126）

- **多选支持**：左侧侧边栏全面接入 `Shift + 单击`（范围连选）与 `Ctrl + 单击`（离散多选）；
- **批量操作**：支持对选中的多个属种列批量修改绘图读取方式（area / bar / line），并支持一键批量重新数字化取数。

### 贴轴拐点去堆叠包含等值点与 2.5px 防抖（PR #130, #127）

- **算法防抖**：贴轴拐点去堆叠边界判定允许包含等值点；拐点显著度门限由 1.5px 提高至 2.5px，彻底消除了扫描图版由于 1px 轴线粗度量化带来的虚假高频抖动。

### 界面交互联动：侧栏平滑滚动聚焦与画布组线同色对齐（#108, #131）

- **双向滚动**：点击画布中任意属种列，左侧侧边栏平滑滚动并将对应卡片居中，伴随高亮提示（#131）；
- **色彩对齐**：侧边栏卡片增加所属组同色圆点标识与微型色条，步骤 6 组按钮提供同色发光光晕（#108）。

### 步骤 2 ROI 角点快速微调聚焦与 1/2/F 快捷键

- **快速对齐**：新增快捷键 `1`（聚焦左上角，方便对齐顶部与首列）、`2`（聚焦右下角，方便对齐底部与末列）、`F`（整屏居中适应）；面板同步提供无 emoji 语义的标准按钮。

### 深度与年代标尺单位放开可选（消除 cm 假兜底，#117）

- **类型与契约**：`DepthCalibration.unit` 与 `DepthHorizon.unit` 严格放开为可选类型，消除全仓 11 处对非空 string 假设的谎言，导出表头、出图与各界面真实呈现用户填写的物理单位。

### 设置页不再抹掉 Rscript 路径（#104）+ 出图包的脚本改 svg 且补填充（#105）

**#104 配置被静默清空**：设置页保存时**无条件**发送 `rscript_path`。两种无关情形都会被后端读成「用户要清空」——配置还没加载出原值、或类型里缺该字段读到 `undefined`——于是 `config.json` 里已存的路径被抹掉。

- `SystemConfig` 补 `rscript_path?: string`（原先前端靠 `as any` 读，类型上根本没有这个字段）；
- 保存判定抽成纯函数 `services/configUpdates.ts::rscriptPathUpdate(initial, current)`：**未改动不发**、**清空照发**（后端约定 `""` = 回到自动探测）、首尾空白不算修改；
- 判据 `frontend/test-rscript-path-update.mjs`（已接进 `npm test` 链）：五条覆盖未改动/新填/改路径/清空/空白。

**#105 出图包里的图与预览是两张脸**：`plot_strat.R` 用 R 原生 `pdf()`，无 cairo、字体不嵌入、没传 `plot.poly` 所以无填充、`title` 传了两次叠印。

- 默认设备改 `grDevices::svg()`（cairo，字形轮廓，不依赖字体），默认输出名 `plot_strat.svg`；
- 两个 `strat.plot` 调用补 `plot.poly = TRUE`；`title` 只传第一次（`add = TRUE` 那次去掉，避免叠印）；
- 实测：合成工程导出 → 解压 → `Rscript plot_strat.R` → rc=0，`plot_strat.svg` 42 524 B、75 个 `<path>`、0 个 `<text>`。
### 分段拼接与「列量程」统一口径（三情景），不再静默失效

- **缺陷**：分段只看「组数 ≥2」，与 `plot_scale_mode`（normalize / fixed）互不知情。用户把某列标成 `fixed` 后，图上仍按百分比归一画——设置看起来生效、实际没有。
- **三情景**（用户拍板）：A 只有 normalize → **不分段**，单块归一；B 混排 → `% 块` + 侧段（fixed 列各成段，按自身量程）；C 全部 fixed → 没有 `% 块`，所有列进侧段。没有显式 `plot_scale_mode` 时保留「按组切段」老口径。
- **情景 C 的列等宽**：`graph.widths` 在这条路径上不生效（设进 style 与当直接参数传都无效，产物字节不变），改为**每列自成一个段**——段宽按 `avail / 列数` 定，单列段铺满，于是所有列等宽（实测 28 列落在 66–79px，差异来自轴线检测噪声）。
- **两处连带修复**（实测撞出来的）：① R 侧整表 `minmax` 预处理与段内子集冲突（`number of rows of minmax should equal number of curves`），有段时跳过；② 首段与后续段一样显式传 `minmax`；③ R 侧允许「没有 % 块」。
- **判据**：`tests/unit/test_plot_scale_mode_segments.py` 四条（A 无段键 / B 只有 fixed 列进段 / C 每列独占一段 / 无 `plot_scale_mode` 时退回组口径）；渲染被打桩，不需要 R，CI 不会 skip。
- **反向验证**：把 `_fixed_cols` 短路成 `[]` → 2 failed；把「每列一段」短路 → 1 failed。
### 行集口径钉成 `[y0, y1)`：下边界行不算被检视的层位（issue #60，取代 PR #70）

- **口径**（用户 2026-11-18 拍板 A）：ROI 的下边界行是图框/轴齿，不是层位。QA 的「被检视层位」、导出的行集、控制点的插值域一律 `[y0, y1)`。
- **根因**：`_roi_mask` 按右开区间给掩膜（`mask[y0:y1]`），而 `_read_column_profile` 却扫到 `y1`（`mask[y0:y1+1]`、`range(y0, y1+1)`）。那一行掩膜恒 `False` → 逐行逻辑退化为 `feat_x = c_start`，整列底部凭空多一个「读数落在列左缘」的点（issue #60 原文：读数回落列左缘、整列锚点同步报「读数不能为负」）。
- **修法**：四处同口径——`_read_column_profile` 的带切片与行循环、`set_control_points` 的插值域与窗口上界（`patch_high`）、`_digitize_column` 的端点锚点、`update_control_point` 的端点锚点。末端锚点一律取 `y1 - 1`（最后一行的实测点）：留在 `y1` 会让每次同步都被判成「删掉 y1 那枚、加上 y1-1 那枚」，凭空多一个 ±25 行窗口。
- **为什么不是 PR #70 的闭区间**：#70 把掩膜改成闭区间，让那一行「有墨」——但用户判定图框行不是层位，闭区间等于把一个图框行算成一个层位，E2E `qa-banner-truth` 因此红（`n_horizons_with_data: 801` 而非 0）。本条按 A 走，改动量更小且不改语义。
- **判据**：`test_digitize_reads_only_inside_the_roi`（末点 `y1` → `y1-1`，新增 `len(points) == y1-y0`）、`test_export_csv_multi_roi`（`(801,k)` → `(800,k)`）、`test_window_never_leaves_data_ylim`（末行 `y1` → `y1-1`）、`tests/integration/test_rpc.py`（`len(points) == y1-y0`）。改的都是口径，不是容差。
- **金基线**：`digitize` / `export_data` / `qa_payload` / `diagram_payload` / `project_save` 五条按新行集与锚点集重生成；逐列核对 `point_count 637→636`、`last_point 869→868`。
- **回归面**：`pytest tests/unit tests/integration` → **977 passed, 5 skipped**（唯一 fail 是 `test_06_frontend_bundle_readiness`：worktree 没有 `frontend/dist`，CI 先 build，属环境不属代码）。

### 数字化补偿不再静默：HUD 报出「补回多少行 / 判不准多少行」

- **现象**：`core.digitize` 一直返回 `broken_rows`（外线断开、按「内线 × 放大倍数」补回的行）与 `ambiguous_rows`（内线太窄、判不准、读数保持原样）。真机 `recon-20261117` 四列分别是 139 / 254 / 87 / 298 行——界面一个字都没有，用户看到的曲线里有多少格是补出来的无从得知。
- **根因**：前端 `RpcClient.digitizeColumn` 的返回类型只声明 `points` / `control_points`，两份行号到前端即丢；`git grep 'ambiguous_rows|broken_rows' frontend/src` 零命中。属"静默替用户改数据"。
- **修法**：`digitizeColumn` 拆成 `digitizeColumnWithStats`（带回 `brokenRows` / `ambiguousRows`）+ 兼容旧签名的薄包装；三个调用点（检查器"重新识别"两条、工具栏"数字化"、步骤 7 批量数字化）把计数翻成一句话进 HUD。批量路径按列累加，只报一条总数（逐列刷屏等于没提示）。
- **文案**：`frontend/src/core/compensationNote.ts`——0/0 时返回空串（不报"补偿 0 行"，否则真提示会被常驻噪声淹没）；有补偿时"补回"与"判不准"必须分开写，因为后者读数未被修改。
- **判据**：`frontend/test-compensation-note.mjs`（5 项：0/0 空串、只有补回、只有判不准、两者都有且顺序固定、累加）；已挂进 `npm test`。
- **未覆盖（留待下一步）**：QA 横幅还没汇总这两份计数。要做需要后端把逐列计数存到会话态（`qa.summarize` 载荷加 `compensation` 字段），否则刷新页面后计数随 digitize 响应一起消失。

### `roi.update` 半截坐标参数不再静默忽略（issue #13 剩余部分）

- **现场复核**：issue 原文说的「`y0/y1` 完全被忽略」在当前 main **已不成立**——实测 `roi_update(y0=511, y1=1300)` 会把 `ylim` 改成 `[511, 1300]`，`x0/x1` 同理（`roi.py:242-257` 两条路径都在）。
- **仍然存在的缺陷**：只给一半（`y0=511` 不给 `y1`、或只给 `x0`）时返回 `success: True`、ROI 原地不动——静默忽略，与 issue「接口形状不一致 + 静默」同源。
- **修法**：`roi_update` 入口先校验成对性，半截参数抛 `-32602`，消息点名「要成对给，或改用 `xlim`/`ylim`」。
- **判据**：`tests/unit/test_roi_update_partial_pair.py`（四个方向各一条：只给 `x0`/`x1`/`y0`/`y1` 都拒绝，且拒绝后坐标一字未变；负向对照：成对给与列表形式行为不变）。
- **反向验证**：把成对性校验短路（`if False:`）→ 4 failed。
### `core.reset` 清掉「惰性属性」残留（samples / manual_points / tick_band / `_points_invalidated`）

- **根因**：`core.reset` 的实现是重跑 `Session.__init__()`（`rpc_methods/system.py:94`），而上述四个属性**只在首次用到时创建**，`__init__` 里没有 → reset 后它们作为「额外属性」留到下一张图。
- **后果**（`samples` 最直接）：`export_data` 直接拿 `samples` 当 depth 列，换图后导出仍写上一张图的层位；`manual_points` 按 col_index 存，换图后索引指向别的列。
- **修法**：reset 结束后 `session.__dict__.pop(attr, None)` 显式删除（4 个属性、一行循环）。用「删」而不是「置空」——新会话本来就没有它们，删掉才能与 `Session()` 逐属性一致（`hasattr` 守卫两侧都已存在），也不会改动 `project_load` 的既有状态快照。
- **判据**：`tests/unit/test_core_reset_clears_state.py` 用**对比新会话属性集**的方式判定（`RESIDUE == []`），所以将来再新增惰性属性这条会自己变红，不用逐条列举。
- **反向验证**：把清理循环改成空元组 → 判据 1 failed。
- **回归面**：`project_load` / `project_save` / `export_data` / `lipd` 四条 golden **6 passed**（未改基线与 `__init__`，因此无字节漂移）。
### 出图逐列形态：`plot_type` → `plot.poly/bar/line/symb` 逻辑向量

- **缺陷**：画布上每列可选 `area / bar / line / symbol`，但 R 模板只有 `silhouette/bar/line` 三个**全局** flag——画布改了形态，出图仍是老样子。
- **做法**：`plot_type.<列名>` 写进 settings（每列都写，默认 `area`），R 侧拼成与列数等长的逻辑向量传给 `riojaPlot`——`.riojaPlot2:401` 本来就是 `plot.line[i]` 逐列取值，所以向量天然支持。缺 key 的列退回全局开关，老脚本字节不变。
- **判据**：`tests/unit/test_plot_column_types.py`（settings 每列都有 key；脚本含向量接线；把一列改 `line`、另一列改 `symbol` 后产物字节必须变化）。
- **实测**：col01 改 `line`、col28 改 `symbol` → 596 547 B → 587 863 B，图上 col01 变细线、col28 变点。
- **反向验证**：把四处 `plot.poly = poly_v...` 换成标量 → 判据变红（1 failed）。

### 导出 CSV 统一 LF 行尾（issue #58）

- **根因**：`pandas.DataFrame.to_csv()` 在 Windows 上 `lineterminator=None` → 用 `os.linesep` = CRLF。自制解析器按 `split('\n')` 切时把 `\r` 吃进**最后一个列名**（列名本身干净，脏的是行尾），出图包脚本里的 `intersect()` 因此静默丢列。
- **改动**：全部写出点显式 `lineterminator="\n"`（`export.py` 4 处，含出图包 zip 那处；`plotting.py` 1 处；`exporter_lipd.py` 1 处）。
- **门禁**：`tests/unit/test_csv_lf_terminator.py`（运行时：`export_data()['csv']` 不含 `\r`、行数 = `rows_count+1`；源码级：每个 `to_csv(` 都传 `lineterminator`）+ `test_csv_line_endings.py` 契约改为「一个 CR 都不许有」+ `test_export_bundle_zip` 的断言从「只看 header」改成「整份字节不含 `\r`」——`splitlines()` 会在 `\r\n` 处切开，只看 header 抓不到 CRLF，这是原判据的漏洞。
- **反向验证**：去掉任一处的 `lineterminator` → 对应判据变红（实测）。

### 出图整包：`export.bundleZip`（data.csv + plot_strat.R + plot_strat.jpg + README.txt）

- **现场缺陷**：导出面板的「R 脚本」只给一个 `.R`，里面写着 `if (file.exists('data.csv'))` —— 用户手里没有 csv 时**整段绘图被静默跳过**，拿到一张 3448 B 的空 PDF，且无任何报错。
- **形态**：新增 RPC `export.bundleZip`，一次交付四个文件，解压后 `Rscript plot_strat.R` 直接出图；`export.r` 保留不动（旧调用方不受影响），两者共用 `export_docs.strat_plot_script_lines` 这一份生成器（S5 教训：不许各写一套模板）。
- **脚本三条契约**：① 无参可跑（`csv_path`/`out_path` 有默认值，命令行仍可覆盖）；② 缺 `data.csv` 当场 `stop()` 并给中文提示；③ 表头去掉尾部 `\r` —— 列名带 `\r` 时 `read.csv` 后 `intersect()` 匹配不上，整列被静默丢掉。
- **前端**：按钮由「R 脚本」改为「出图包」，调 `export.bundleZip` 后按 `application/zip` 下载；仍在后端取脚本，前端不自造替代脚本。
- **门禁**：`tests/unit/test_export_bundle_zip.py`（zip 条目恰好四个 / 表头无 `\r` / 脚本无参可跑且缺文件 `stop` / jpg 是真 JPEG / README 写明 `NA` ≠ 0）。
- **实测**：解压后 `Rscript plot_strat.R` → rc=0、PDF 4489 B；删掉 `data.csv` 再跑 → rc=1、`Error: 找不到 data.csv：请把它与脚本放在同一目录。`
### 导出弹窗版面返工：footer 钉住、单滚动容器、字号归位、预览不再顶掉设置

- **根因**：出图预览、y 轴范围、列量程三块原来是 `.ui-modal` 里 body 与 footer 的**兄弟节点**，预览一出现就把 footer 顶出视口（1366×768 实测 footer 底边 1156px > 768px，y 轴范围与列量程也被挤出首屏）。
- **结构**：body 拆两段 —— `.wpd-export-main`（左表格 + 右 270px 控制栏，横向）与 `.wpd-export-extras`（y 轴范围 + 列量程 + 全宽出图预览）。footer 留在 `grid-template-rows: auto minmax(0,1fr) auto` 的第三行，任何时候完整可见。
- **单滚动容器**：纵向滚动只发生在 `.ui-modal__body`；`.wpd-table-wrapper` 改为只横向滚动（29 列），`.wpd-right-controls` 不再自己滚 —— 嵌套滚动条消失。
- **尺寸**：`.wpd-export-dialog` 由固定 `86vh` 改为 `height: auto; max-height: calc(100dvh - 48px)`；出图预览框由 `46vh` 改为 `min(34vh, 360px)`（1366×768 下约 261px）。
- **字号**：弹窗内所有内联字号改走 `var(--font-size-xs|sm|md|lg|xl)`，`9.5px / 10.5px` 等离标值清零；Chromium 给 `code` 的默认 13px、给 `input` 的默认 13.33px 一并归到 `--font-size-sm`。
- **文案密度**：出图工具行只留「适应窗口 / 1:1 / 100%」，手势说明进 `title` 与 meta 行（单行 + 省略号）；列量程说明从 5 行压到 2 行，「A 列 20% / B 列 5%」的例子进 `summary` 的 `title`。
- **门禁**：新增 `frontend/e2e/export-modal-density.spec.ts`（footer 完整在视口内、body 内单滚动容器、字号集合 ⊆ {10,11,12,14,16}px、工具行单行、预览出现后设置项仍可达；1366×768 与 1280×720 各一遍）。`test-ui-consistency.mjs` 的弹窗方向契约改为两层：`.wpd-modal-body` column + `.wpd-export-main` row。
- **待裁决（本轮只报不改）**：`docs/UI_DESIGN_SYSTEM.md:192` 要求 footer 最多三个动作，导出弹窗 footer 现有 8 个（历史遗留，早于本轮改动）。

### 混合量纲（二）：组单位可编辑 + 导出按单位画

- **组单位可编辑**（`frontend/src/components/steps/XTicksPanel.ts`）：步骤 6 组卡片原来只显示「单位: %」不可改，28 列因此全是 `%`（炭屑、花粉浓度也被标成百分比）。现为文本输入（默认 `%`，带 `%` / `‰` / `counts` / `粒/g` 等候选），写入 `roi.groupUpdate{unit}`。
- **顺带修掉一个静默无操作**：`patchGroup` 原先直接用 `state.selectedGroupId`，而它只在点过组 Tab 后才有值 —— 首屏点「形态 / 尺度」是**看着能点、点了什么都不发生**。现按渲染时同一套回退规则解析生效组。
- **写入端校验**（`roi.py::_normalize_group_unit`）：`unit` 去空白，空串当场 `-32602`（空单位会让下游无法判「是不是百分比」，三个出口只能各自猜）。
- **manifest / README 记量纲**：随包 `manifest.json` 新增 `column_units`（按 ROI，同名不同 ROI 不互相覆盖）与 `group_units`（按组）；`README.txt` 增「Units」段并写明「非 % 列按自身量程画」。`data.csv` **一个字节都没动**。
- **随包 `plot_strat.R` 按单位画**：非 % 列不再硬写 `scale.percent = TRUE`，改为单独一次 `strat.plot(..., scale.percent = FALSE, add = TRUE)`（rioja 的 `scale.percent` 是整表开关，混排只能分两次画）。全 % 的工程生成的脚本与以前完全一致。
- **测试**：`tests/unit/test_group_unit_editable.py`（4 条：落库 / 列载荷 / LiPD / 空串拒绝）与 `tests/unit/test_export_script_units.py`（6 条：脚本参数、manifest、README、三处字符串一致、全 % 零回归、生成脚本真能被 R 跑通）。反向验证：`is_percent_unit` 恒 `True` → 1 条红；`_normalize_group_unit` 恒返回 `%` → 4 条红。
- **未做**：独立单表模板 `export_r()` 仍写 `scale.percent = TRUE`（拿不到逐列量纲，属已知剩余出口）；`plot_scale_mode` 的 UI 未接。

### 混合量纲：每列可退出「默认缩放」（`plot_scale_mode`）

- **开关**：`plot.render` 的 `settings.plot_scale_mode = {列名: "normalize" | "fixed"}`，默认 `{}`（全部列走百分比基准 = 历史行为，脚本与产物一字不变）。`fixed` = 该列按自身量程画、不与其他列共用缩放基准，用于炭屑 / 花粉浓度这类绝对值列。
- **语义（写清，别让用户误以为共用一把尺）**：`normalize` = rioja `scale.percent` 的**逐列归一**——每列各自按**本列最大值**归一后画满宽（花粉图惯例）。A 列 max 20%、B 列 max 5%，归一后两者都画满宽；若想要「所有列共用固定 0–100 轴」，那是 `fixed` + 显式量程，不是 `normalize`。`fixed` = 按该列自身 min..max 画。
- **R 侧**：settings.tsv 里逐列写 `scale_mode.<列名>`；任一行 `fixed` 时走 riojaPlot 的 `scale.minmax`——先把 `normalize` 列按本列最大值缩到 0–100（复刻 rioja 的 `scale.percent` 算法，观感与纯 percent 模式一致），矩阵里这些列填 0/100、`fixed` 列填该列自身 min/max。riojaPlot 里 `scale.percent` 与 `scale.minmax` 是 if/else 互斥分支，混排只能靠这个矩阵表达。全部 `normalize` 时仍走原百分比路径，产物不变。
- **校验**：取值不是 `normalize` / `fixed` → `-32602`；列名不在导出表里 → `-32602` 并列出可用列（拼错的列名会让开关静默不生效，用户以为调过了而图上什么都没变）。
- **降级**：只有 `rioja` 时 `plot_scale_mode` 进 `unsupported`，提示里点名「每列独立量程」未应用。
- **测试**：`tests/unit/test_plot_render.py` 新增 9 条（默认不出现 scale_mode 行 / 翻开关只多一行且该行不同 / 非法取值拒绝 / 未知列名拒绝 / PDF 与 JPEG 产物字节随开关变化）。反向验证：让 `resolve_settings` 恒忽略该键 → 10 条红。
- **UI（按组，默认跟随单位）**：导出弹窗「列量程（按组）」折叠块，每行一个组（组名 · 单位 · 列数）+ 三态下拉「跟随单位 / 强制按列归一 / 强制自身量程」。`unit` 是唯一事实源，覆盖只做例外；覆盖按组展开成列名发给后端（后端只认列名）。只发「与默认不同」的项，纯 % 工程的出图请求与以前一字不差。
- **导出侧**：见下一节（已按裁决实施方案 A+B）。

### 一键出图：图直接回来，不再只给一个隐藏目录里的路径

- **产物去向**：`plot.render` 默认**不落盘**，图以 `data_url` 交回前端（导出弹窗里直接预览 + 「下载图片」浏览器下载事件）。旧行为默认写 `~/.straditize/plots`，用户点完按钮只拿到一句路径，人还得自己去那个目录找 —— 那不是出图。只有显式传 `output_path` 才写文件。
- **格式**：只有两种，前后端同一份枚举 —— `jpeg`（默认；quality 95，cairo 设备）与 `pdf`（矢量，适合排版放大）。曾同时支持 `jpg` / `png` / `webp` / `svg`：四份冗余枚举要在前端下拉、RPC 校验、文档与测试四处各维护一遍，且没有一种带来 jpeg/pdf 之外的用途。现在请求 `svg` / `png` / `jpg` / `webp` 一律 `-32602` 并点名可用的两个值，**不静默回落成 jpeg**（回落会让用户以为拿到了矢量图）。
- **画图默认启用常用开关**（对齐 riojaPlot shiny 的常用组合）：Style = Silhouette %（`scale.percent` + `plot.poly`）、show bar（`plot.bar`）、Exaggeration Show（`plot.exag`，3× 、alpha 0.15）、Rev. Y（`y.rev`）、列名斜体（`labels.italicise`）+ 45°（`srt.xlabel`）+ 超 20 字符折行（`labels.break.long` / `labels.break.n=20`）、底部刻度轴（`plot.bottom.axis`）。Min/max（`scale.minmax` + 每列 min/max 矩阵）可选；它与百分比刻度在 riojaPlot 里是 if/else 互斥分支，开启时自动关掉百分比刻度并在 `settings` 里回显，不静默吞掉。
- **排版**：轴与标签字号默认放大 2 倍（`cex.* = riojaPlot 默认 × font_scale`，`font_scale` 可调）；列名 +45° 斜排（斜体）并显式下移绘图区顶端（`yTop=0.86`）、抬升底边（`yBottom=0.15`）；轴线与刻度齿加粗到 `lwd=4`；齿长保持帮助页默认 `tcl=-0.3` —— riojaPlot 内部 `spc <- -tclx` 把「标签离轴距离」与齿长绑死，把 `tcl` 调大只会让**齿穿过数字**（实测 -1.3 时 10/20/30 被齿线穿过），解决「字号变大后列名顶到画布边、x 轴刻度与面板底边挤在一行」的实测问题。
- **引擎与降级**：优先 `riojaPlot`（Italicise / Break long / Exaggeration / Min-max / 旋转只有它有），缺包时回退 `rioja::strat.plot` 并在 `unsupported` + `warnings` 里逐条列出没生效的开关，不静默降级。
- **契约**：`plot.render` 返回值新增 `data_url` / `mime` / `settings` / `warnings` / `unsupported`；`path` 默认 `None`（只有显式落盘才有值）；`format` 默认由 `pdf` 改为 `jpeg`。未知设置键 → `-32602`（不当没看见）。
- **y 轴标题**：按帮助页用 `yvar.name`（`name of the variable to use for primary y-axis`）—— 它是 chron 数据框的**列名**，把该列命名成想要的标题即可（`names(y_df) <- ylabel`），不再用 `style$ylabel`（后者在 `y.rev` 下会被算到画布外，此前 `Depth` 一直不显示就是这个原因）。
- **y 轴范围三格（可选）**：`settings.y_axis = {min, max, interval}`，默认 `None`（留空 = 自动范围）。规则：三项都填才写进 R 设置并传给 `riojaPlot` 的 `ymin/ymax/yinterval`；只填 1~2 项 → **整套忽略**并在 `warnings` 里说明「需要三项都填才生效」，不做半生效；三项齐全但 `min>=max` / `interval<=0` / `(max-min)/interval > 200` / 非数字 → 当场 `-32602` 拒绝。前端在同一位置给三格输入 + 当场提示。
- **测试**：`tests/unit/test_plot_render.py` 共 22 条（含 y 轴三格的 ①合法写入 ②非法拒绝 ③留空自动，以及「旁路校验则非法用例必须变红」的反向验证），新增「默认不落盘且返回 data URL」「显式 output_path 才写文件」「JPEG/PNG 魔术字节」「未知设置键报错」「默认开关逐个断言」。
### 出图预览：可缩放平移、默认填充全貌、显式关闭、下载只有 jpeg / pdf

- **默认填充显示全貌**：预览框固定 `46vh` 高 + `object-fit: contain`，长图缩进框内，不再把弹窗撑爆；另有「适应窗口 / 1:1」两个按钮，双击复位。
- **缩放与平移**：滚轮以**光标**为锚点缩放（按 contain 之后的画面矩形解算锚点，不是以框中心缩放 —— 后者放大长图时目标会飘走）；左键拖拽平移走 pointer capture，指针移出框不断线。
- **关闭预览**：右上角「✕ 关闭预览」隐藏预览框、`removeAttribute('src')` 并清空 `lastPlot` 与元信息 —— data URL 是几十万字符的字符串，留着就是泄漏。
- **下载按所选扩展名**：预览固定 JPEG（PDF 塞不进 `<img>`，塞进去只会得到碎图 + 控制台报错）；选 PDF 下载时按 PDF **现场重出**再存，绝不把 jpeg 字节存成 `.pdf`。
- **测试**：新增 `frontend/e2e/export-plot-preview.spec.ts` 5 条（默认 contain + 46vh 上限、关闭后 `src` 清空、格式集合 = {jpeg,pdf} 且两种字节头正确、光标锚点漂移 ≤1px、拖拽/双击/1:1/适应窗口），反向验证逐条写在文件头；`test_plot_render.py` 增加「枚举精确等于 `(jpeg, pdf)`」「svg/png/jpg/webp 被拒且消息点名」「`format=pdf` 交回真 `%PDF` 字节」。

### 出图：砍掉 riojaPlot 网页兜底；剪贴板在非安全上下文不再崩

- **删除「riojaPlot 网页」按钮**（`#btn-wpd-riojaplot-web`）及其 handler：该站不支持一键上传，只能把 CSV 手动上传，产品决定不再提供这条兜底路线。同步删除后端 `RIOJA_PLOT_URL`、错误载荷里的 `rioja_plot_url` 字段，并把「R 缺失」提示收敛到可执行的补救（装 R / `install.packages('rioja')` / 设置页填 Rscript 路径）；`SettingsModal` 两处文案同步。
- **修剪贴板崩溃**：点该按钮时若 `navigator.clipboard` 不存在（局域网 http 访问属非安全上下文），旧代码 `await navigator.clipboard.writeText(...)` 直接抛 `Cannot read properties of undefined (reading 'writeText')`，而它与「开网页」串在同一个 `try` 里 —— 用户看到「打开 riojaPlot 网页失败」，实际网页根本没开。新增 `frontend/src/ui/clipboard.ts`：`copyText()` 先判空、失败回退 `execCommand('copy')`，两者都失败返回 `false` 由调用方如实提示；「复制当前数据」按钮改用它，失败时说「请手动全选复制」。
- **测试**：`test_plot_render.py` 的失败提示断言改为钉「仍给可执行补救」且「不再出现 shinyapps」。

### 步骤 6 只做手动标定

- **点齿不再吸附自动检测的齿**：`XTicksPanel` 删掉 ±6px 吸附与「此处没有检测到刻度齿」拒绝，落点即标定位置，再点覆盖；仅 0 点及左侧拒绝（ARCHITECTURE §6.4:254 早就写着不拿检测齿当锚点）。
- **未标定列不画刻度齿**：画布刻度间距改由组级 `value_per_px` 派生（`1/|斜率|`），删掉「用户确认值 > 实测刻距 > 不画」回退链 —— 那条链让算法测出的刻距在你没标定时就以蓝线呈现。
- **下架自动刻度检测**：`algorithm.detectXTicks` / `algorithm.measureRuler` 从 RPC 注册表、`protocol.py`、前端 `RpcMethod`、MCP 工具表移除；`ruler.py`、`detect_xticks`、`_locate_tick_band`、`measure_ruler_geometry` 实现体删除；`calibrate_column_xticks` 不再用检测兜底端点（缺 px 直接 `-32602`）。
- **测试**：删 6 个只测检测实现的单元测试与 4 个只断言吸附的 e2e spec；新增 `step6-manual-calib.spec.ts` 钉「落点即标定位置 / 0 点左侧拒绝 / 斜率 = 读数 ÷ (落点 − 0 点)」。
- **文档**：ARCHITECTURE §6.4 组参数改为组级 `value_per_px`，蓝线依据改为斜率派生，并写明检测下架的理由。
## [2.0.6] - 2026-11-15

基线 `v2.0.5..HEAD`。三条是「同一事实有多个来源」，一条是界面文案的第二批，另含演示片配音。

### 会说错的话

- **关于面板里的版本号写死 `2.0.0`**：`docs/index.html` 的徽章早前也这么错过（`e896bff`），这处更严重——`handleCheckUpdate` 拿它跟 GitHub Release 的 `tag_name` 做**不等比较**，于是 2.0.1–2.0.6 全部被判成"发现新版本"，用户点了更新毫无作用。现改为**构建期注入**：唯一真值行是 `frontend/vite.config.ts` 的 `JSON.parse(readFileSync('./package.json')).version`，经 `define: __APP_VERSION__` 进产物；更新检查改语义化比较（`2.0.10 > 2.0.9`、同版本不报新版本、本地构建领先时走第三分支而不是谎称"已最新"）。并加**静态门禁**：`frontend/src` 下出现当前版本字面量即红（版本从 `package.json` 读，门禁自身不含字面量）。`e906156`
- **步骤 1 的标题有两个来源**：`LoadPanel.ts` 的模块导出 `title` 与渲染进 DOM 的 `step-title` 各写一遍，且它是八个步骤里**唯一不走 `t('stepN.title')`** 的面板。现统一到新词条 `step1.title`（`1. 载入` / `1. Load`），删掉无消费方的导出。判据打在渲染后的 DOM 上：`.step-title` **有且仅有一个**且文本等于官方名（只断言"包含正确文本"会让双标题悄悄通过）。`165ff38`
- **重名提示是禁令语气而非规则陈述**：`严禁重名` → `同一有效区内的列名必须唯一，未改名`，与后端 `naming.py:70`、`roi.py:40` 的措辞同源，并把回滚事实写进文案；断言同步且新增"必须含唯一性表述"。`866eb9e`

### 界面文案（第二批）

- metadata 解析提示去冗余「成功」；agedepth 同步提示去「成功」并**回显真实写入行数**（断言改 `/已将 \d+ 行…/`，既禁止"没有数字"又不绑定某次运行的行数）。`f586793` `a1148a0`
- 术语对齐：四处用户可见的「地质图谱」→「图谱」（拖拽提示、粘贴通知、载入 HUD、`ctx.fillText` 解码提示）；`FileLoaderService.ts:309` 的**样张专名**保留并记入 backlog（改名要连带 e2e 与文档）。`ef9ff0a`

### 素材

- **演示片配 Yunyang 解说，镜头改为配音驱动**：逐句 TTS（`narration.json` 单一事实源，字幕与语音读同一字符串）→ 用 `ffprobe` 实测每句时长 → 镜头时长 = 该镜句子音频总时长 + 留白，转场与推镜按新时长重算。成片 1920×1080 / 30fps / **102.9 s** / 29.3 MB，**video 与 audio 两条流时长差 0.0023 s**；21 句「音频起止 ↔ 字幕窗口」对照中不同步的句子数 = 0。新增 OCR / 元信息 / 年代-深度三镜；⑥ 改为两拍因果（框太小 ⇒ 检测为空 → 补下边界 ⇒ 28/28 检出），不再把「25/28」单独放大成卖点；⑧ 改竖版裁切构图，空表与顶部横幅裁出画外、不再用色块盖数据。`ae44a1d` `979202c`

## [2.0.5] - 2026-11-15

基线 `v2.0.4..HEAD`。两条功能、两类文案修正。

### 使用体验

- **步骤 4 的「检测横线 / 检测竖线」可分开开关**：面板上两个勾选框，默认都勾。关掉某类是**在生成阶段不生成**（不是生成后过滤），关竖线时连逐列扫描那段也不跑。状态在会话内保持，只影响下一次检测——已检出的候选不会因取消勾选而消失，但列表里仍有该类候选时界面会说明「如需只看横线请重新检测」。`dd33b8d` `7d67a39`
- **步骤 4 的编辑进撤销栈**：确认删除干扰线、重跑检测、添加排除区、清空清理，都成为一格撤销（一次用户动作 = 一格）。快照补齐 `line_candidates / exclusion_regions / line_strokes` 三类状态，恢复后候选 id 与原来一致（避免 id 重铸撞号）。`9b1578f`
- 列右缘**不做**与左缘同类的候选抑制：实测 `end[i] == start[i+1]` 逐列成立（内部右缘与下一列左轴同址），按检测器几何删也只动 `[end−1, end]`、0/808 行读数变化。改加一条**前提钉子**（相邻列共址 ≤2px），一旦分列产出间隙列就变红、逼后人重新决策。`8d94c6d`

### 文案：删掉与产品不符的说法

- **站点/README/教程去 AI 腔**：199 个改动块、296 行；净删修饰语 160、商业空洞词 55。同时删掉 9 条与产品不符的说法——`500+ 拉丁古生物词典` 实为 **183** 条（`ocr/dictionary.py` 实测）、`极速 120 FPS` 无 benchmark 出处、`内存 1GB 以内` 无出处（真实是 `8000×12000 px` 尺寸闸门）、`Σ% ≈ 100%` 实为**上界 ≤102%**（`qa.py:18` 容差 2.0）、`亚像素级` 实为四舍五入到 **0.01°**（`image.py:2056`）、`缩短至 5 分钟` 无计时证据、`100% 满足评议复现` 无判据、旧版`易崩溃`无出处、`1 秒恢复水平`无出处。`bc15b40`
- **删除一条与不变量冲突的失实承诺**：`PropertyPanel` 曾写「前端自带 Mock 引擎，无后端也能导出数据」，而 `RpcClient.ts:180` 恒 `isMock:false`、`:360` 明写不返回替代数据。`127923c`
- **界面文案**：关于面板、载入空态、步骤切换 HUD、各类 toast、i18n 六条词条、QA 绿色结论、重置确认框，统一去感叹号、去「直通/交付出口」这类黑话，并把术语对齐为「步骤 N」与「刻度齿」。`6ca2fe0` 等 12 个提交

### 工程

- `test-step4-orientation.mjs`（9 条）接进 `npm --prefix frontend test`——之前是"写了门禁但门禁不执行"。`8f279dd`

### 说明

- 演示片的 Yunyang 配音版与参赛材料重打包属于素材提交，在本版之后入库；不影响本版安装包内容。

## [2.0.4] - 2026-11-14

基线 `v2.0.3..HEAD`。六条都是「界面/计算把不该给的结果给了用户」，每条都有真图或真数据回归钉子。

### 会错的数据

- **整列墨迹被步骤 4 擦光时，取数返回全 0 而不报错**：801 个点、`x` 全等于列左缘、响应里没有任何警告。现在按 `raw 有墨 且 kept 无墨` 判据**拒绝取数**（`-32001`），文案点名被删的墨迹像素数与三个排查方向。刻意不按"读数全 0"或"擦除比例"判——前者会误杀"某层没有花粉"这种合法读数，后者会误杀一条干扰线、一块污点这类正常清理。`1fe6e73`
- **步骤 4 的自动干扰线检测专挑列轴**：hoya 上 21 条候选里 18 条竖线**全部落在列左缘 ±2px**，确认后会静默扣掉 16880 个墨迹像素、让 col02/col15/col22 各有 101/294/255 行读数整体偏 1px。现在按列结构（`columns[].start ±2px`）排除，不再提出。判别力证据：同一张图同一组参数、只把 `columns` 换成 `None`，14 条竖线**仍被提出**——抑制来自列结构，不是调阈值。`69691b3`

### 功能失效

- **虚线轴线测不出，导致 15/28 列没有 0 点锚**：窄列的竖轴是 4px 实 / 4px 虚的**点划线**（占空比 50%），与"85% 连续贯穿"判据天然不相容。整图只有 11 个灰度级、该 x 上非 0 即 255，所以三档阈值（170/190/210）× 两档采样（132/264 行）**通过列数一格不动**——不是灰度问题。现按"贯穿率 ≥0.35 且 ≥4× 左侧背景"兜底，hoya 28/28、rioja 16→18，已命中的列值一个没动。`91e43da`
- **重跑"检测干扰线"会静默作废用户已确认的擦除**：几何幂等但状态不幂等，旧 id 作废、确认永久消失。现按"轴向+矩形一致"带回确认并返回计数。`c65f1d4`

### 使用体验

- **多分区列区间重叠时，点齿被判成"没有检测到刻度齿"**：`columnAtX` 取全局数组第一个命中，后建分区的列永远被先建分区抢走。现在先扫活动有效区，只在别区命中时明确说是哪个分区。`f092545`
- **有效区没盖住印刷轴行时，面板只说"未找到刻度尺"**：现在报出实测的轴行 y 与"下边界要下移到哪"，例：「有效区下边界 y=1300 未覆盖印刷轴行 y≈1307（26/29 列在区内测不到轴线）…请下移到 1307 以下后重新检测」。`y` 取 payload 众数，全 null 时退回不带 y 的版本，不编数字。`af3be61` `151f296` `652a9b6`
- **步骤 4 的列轴擦除告警此前只存在于后端**：`warnings` 前端零消费，等于没修。现在面板顶部列出列名 + 覆盖比例 + 建议，并弹 warning toast（多列聚合、按集合签名去重）；「添加排除区」也改走统一状态回灌，不再丢掉 `stats` 与 `warnings`。`57b6fac`

### 工程与素材

- **8 步工作流演示片**：1920×1080 / 30fps / 67s / 20.8 MB，Remotion 工程在 `media/workflow-demo/`（`src/scenario.ts` 是唯一配置，附重渲命令）；网页动图换成真实动效版（1152×648 / 20fps / 4.2 MB，首尾帧 RGB 差 0.2 实测无缝）。`5eee4e4` `44f00e6` `23d3d3d`
- **站点 Release 徽章改动态**：此前写死 `v2.0.0`，连发三个版本没人改，页面自相矛盾。`e896bff`
- 参赛材料按当前产品状态整体重做（16 张实拍 + fig1–fig7 + 14 页 PDF），目录按仓库策略不入库，审计物在 `competition_materials/REFRESH_2026-11-14.md`。

## [2.0.3] - 2026-11-14

基线 `v2.0.2..HEAD`。两条都是「界面给不出该给的信息」类缺陷，均有真图/真数据回归钉子。

### 会错的数据

- **Y 已标定、但一列 X 刻度都没标时，导出给一张整表空白却不报错**：28 个值列全空，`export.py` 过了深度守卫后直接取表，没有任何列刻度检查；面板 caption 走的是「来源（N 行）· 预览」，用户看不出卡在步骤 6。现在后端拒绝导出（`-32003`，`data.reason=column_scale`），文案点名「28 列都没有 X 轴标度，请先完成步骤 6 的刻度齿标定」；面板按 `data.reason` 三分支指向正确步骤。**只要有一列已标定就照常导出**（该列真值、其余列整列 `NA`），不会因"有列没标定"整体拒绝。`4c287b6`

### 功能失效（一直被教程图掩盖）

- **刻度齿自动检测对「ROI 之下还有全宽暗行」的图版永远交白卷**：`find_axis_row` 取「底部 30% 内最靠下的达标行」，在 `hoya-del-castillo.png` 上取到**整幅图外框下边** `y=1375`（ROI 的 `y1` 只有 1311），齿搜索带落进纯白区 → 28 列全 0 齿、`median=None`。根因是整条调用链从不传 ROI 的 y 范围。现在 28/28 列测出刻齿（`median=11.0px`，col02 21 齿 @10px、col01/col28 各 7 齿 @26px），步骤 6 才第一次在这张内置样本上可用。修复只夹采样范围、不改阈值；不传 y 范围时与原实现逐字节等价。`39d4f73`

### 已知边界（未修）

- `_find_axis_x` 的 85% 判据对「数据区上方留白多」的图版仍偏紧：hoya 只有 13/28 列测出 `axis_x`。界面上这一点是**明示**的——面板写「轴线粗细无法自动测量（这几列的左边不是灰度均匀的竖轴）… 当前按 5px 估算」，不会静默算错。要覆盖全部 28 列需另定判据（按 ROI 高度归一化或改分母），不在本次范围。

### 工程门禁

- 之前 29 个刻度尺测试全部用合成图（ROI=全图）或默认全图 ROI 的真图，「轴线被图版外框抢走」这个情形在结构上不可能出现。新增 `tests/unit/test_ruler_roi_y_range.py`：hoya 真图 + 真实 ROI 钉 `median==11.0`、`>=2齿的列==28`，并保留 beginner 的 `124.5 / 4 列 / all_regular=True` 作零回归钉子；两条金丝雀分别验证 `find_axis_row` 与 `_find_axis_x` 的 clamp 都不可省。`39d4f73`
- 教程步骤 6 配图与两张 GIF 在修复后重录：画面从「0/28 (0%)」变成「检测: 28 列 · 刻距 11px · 刻距不均」，图注改为「先看自动检出，再点一个刻度齿填其数字」；`step7`/`step8` 与 hero 图随画布新增齿标一并更新，其余 13 张重录后字节未变（未产生伪更新）。`ea07d97` `01b0ac7` `c8d26ae` `db711ee` `419e8f5` `f8fdf8c` `2db92a8`
- 教程素材：15 个既有配图与 3 个 GIF 全部重拍（旧图停在 2026-09-30 的界面），新增「多分区侧栏」「删除有效区确认框」「未标定导出面板」三张；同时修掉录制脚本 4 个缺陷——step6 选择器全失效且静默跳过、B 键遮罩截的是关闭态、OCR 只开框不跑识别、年代模型不等加载就截。`f5404f4` `8990c27` `0fe9984` `b29a16d`

## [2.0.2] - 2026-11-14

基线 `v2.0.1..HEAD`。只列用户能感知的变化，每条末尾可 `git show <hash>` 复核。

### 会丢 / 会错的数据

- **删除有列的分区以前根本做不到**：后端对「该分区下有列且未显式确认」返回 `-32002`，而前端永远只发 `{roi_id}`、界面上也没有确认入口——用户只拿到一条报错。现在删除前会问后端「将连带删掉多少列」并弹应用内确认框，取消则零写请求。`2caf20f`

### 使用体验

- **工程包导出被业务拒绝时，命令行给一行可读错误**：未标定的工程包跑 `straditize … --project x.tar --output y.csv` 以前抛 `JsonRpcError` 的 traceback，现在打印「导出需要深度标定：请先完成步骤 3 的 Y 轴两点标定」并退出 1，自动化能区分「还差步骤」与「工具坏了」。`f59d774`

### 发行包（三平台四产物）

- **Windows 安装包此前构建出来了却没进 Release**：NSIS 产物写在 `dist/` 子目录，而发布步骤用非递归 glob `release_assets/*`，于是 v2.0.1 的 Release 只有 zip、网页却在宣传 `.exe`。现在发布前先摊平目录，再按 6 个模式逐个校验产物，缺一个即红。`a2df1f8`
- **安装包版本号不再写死 2.0.0**：makensis 由 CI 传 `/DPRODUCT_VERSION=<tag>`，v2.0.1 的发版曾因此产出名为 v2.0.0 的 Setup.exe。`a2df1f8`
- **补上 macOS Intel（x86_64）发行包**：新增 `macos-15-intel` 构建（`macos-13` 已退役），产物 `straditize-v2.0.2-macos-x64.tar.gz`；`pixi.toml` 增加 `osx-64` 平台并重解析锁文件。`a85e8b0` `5de945a`
- **发布 tag 不再取分支名**：`workflow_dispatch` 下 `github.ref_name` 是 `main`，曾因此建出 tag 叫 `main` 的假 Release 并抢走 `/releases/latest`；现在优先取手动输入且必须是 `v<数字>`，否则直接失败。`a85e8b0`
- **网页与 README 的下载区补全为三平台六产物**（Windows Setup/便携、macOS arm64/x64、Linux deb/rpm/tar.gz），并删掉对并不存在的 `.exe` 的旧宣传。`989406e` `a85e8b0`

### 工程门禁

- **UI 一致性门禁扫描范围补 `.mjs`**：`e2e/discovery/*.mjs` 里有一处 emoji 漏扫。`7397815`
- 未标定导出的守卫用例覆盖全部五个出口并补「标定后仍出数」正对照；CLI 拒绝路径新增用例。`e98f440` `f59d774`

## [2.0.1] - 2026-11-13

基线 `v2.0.0..HEAD`。完整改动：`git log v2.0.0..HEAD`（本轮 231 个提交，含大量重构与测试补充）。
下面只列用户能感知的行为变化；每条末尾是可直接 `git show <hash>` 复核的提交。

### 会丢 / 会错的数据

- **工程包真的存下清理编辑**：排除区与擦除/补回笔迹此前保存即丢（涂 38559px，重开归 0），现已写入并读回，重算后四项统计逐值相等。`436317b`
- **列级轴粗进包**：此前重开整列系统性偏 2px 当量（793 行各差 0.3225），并新增载入期自检，把"包里的刻度尾端与当前轴粗对不上"写进 `manifest.warnings`。`436317b`
- **控制点记住"谁给的"**：用户手工补/改的点不再在重开后变成算法点、也不再被重新分列覆盖（新增手工点表 + 按横坐标归属 + 重建时保护）。`436317b`
- **多分区不再撞 id**：载入工程包后新建分区曾拿到同一个 id，于是删"空分区"会连带删掉真实列（4→0）；现在删有列的分区必须显式确认，未确认则拒绝且零变化。`436317b`
- **多分区时 CSV 不再整表空**：同一份会话里 CSV 走"按列名索引"，同名列互相覆盖，与 XLSX/LiPD/TAR 分叉（实测 0/5040 个数据格有值），现四处收敛到同一个取数入口。`436317b`
- **CSV 行尾修成单个换行**：曾因文本模式的换行二次翻译变成 CRCRLF，下游把行数读成两倍。`9b231df`

### 判定与诚实性

- **校验不再只看当前分区**：所有"有列"的分区都进 QA 判定，横幅与导出自检共用同一结论（此前漏检其余分区）。`48423af`
- **就绪清单删掉三个无法证伪的硬编码指标**：「data.csv = 主分区」不再由写死的常量宣称，改由真实字节比对证明。`cd8fa94`
- **「后端忙」不再被判成「后端未连接」**：探测一次超时（2.5s）就亮闸门，而后端重活时 `system.ping` 实测 4.1–4.3s，用户被迫在控件明明可用时点「重新连接」；改为退避重试、仍不通才亮闸门。`dcd90fa`
- **保存项目不再乐观报成功**：按钮等后端结果再说话，失败照常冒泡到用户。`242b1a3`
- **步骤 6 标定进度与列徽标同源计数**：用组斜率标过的列不再被算成"未标定"。`4fe476a`
- **Esc 关闭最上层模态**（一处全局监听，不猜无关闭按钮的阻断式遮罩）。`fb3c7f3`
- **左栏列面板跟随活动分区**：多分区时不再把别的分区的列列出来。`4c2865f`

### 撤销

- **撤销改为"按动作注册逆操作"**：此前快照里不含的动作被撤销时永不命中——用户看到按钮可按、按了没效果，还白占一格历史。`4d07aa1`
- **已覆盖四类动作**：列改名（含重做）、分区改名、Y 轴两点标定（快照取后端权威值，逐次撤回上一次标定）、单笔人工清理笔迹。`dc447c0` `6d40831` `b365b3b` `9d89c07`
- **删除类明确不可撤销**：不再伪装成可撤销（移除三处把删除推进旧历史的入栈）。`e8ec5ac`
- **撤销按钮由单一入口决定可用性**（动作栈优先，旧历史兜底），不再各面板各算一套。`8866a37`

### 导出

- **未标定不再导出替代数据**：未完成步骤 3 的 Y 轴两点标定时后端直接拒绝导出（`-32003`，文案指明去补标定），不再返回一张整表 `NA` 的表；点「导出」照常打开面板，由行集说明栏交代原因，入口不再静默消失。`d4568e7` `9cd7c5d` `50cd656`
- **导出预览与导出文件同源**：面板表格改为渲染后端 `export.csv` 的真实输出，删掉前端自建插值表与「等距合成控制点」兜底（同一格曾与导出结果差 11.8 倍）。`ac2628c`
- **导出就绪判据统一**：面板计数改用与列徽标同一判据（用组斜率标过的列算已标定）。`f5be588`
- **CSV 收敛到与其它产物同一取数入口**；`data.csv` = 主分区那一张表，各分区另有 `data/<分区名>.csv`；单分区（分区名＝默认）时输出逐字节不变。`436317b`
- **未命名分区按序号命名**：`data_roi_<序号>`（从 1 起），已命名的分区保留名字；载图自动建的分区标为默认，单分区包内命名稳定为 `data_roi_1.csv`。`346ae89` `abfaead`
- **XLSX 打开时停在数据页**，不再落在元信息表。`afbb787`
- **缺测填充默认改为 `NA`**（缺测 ≠ 0），保存失败的文案统一为「工程包」。`667e635`
- **随包 README 补上缺测语义三分句**（窗口内 `0.0` / 整列 `NA` / 未标定不出数），与工程包同一份来源，消除两处写入点分叉。`53d99d1` `a407d0b`
- **随包 `plot_strat.R` 不再把 `NA` 静默填 0**：此前"未测"会被画成"零丰度"，现保留 `NA`。`436317b`

### 开发基座

- **`pixi run doctor`** 一键环境自检（端口 / 单实例锁 / pytest 入口 / `dist` 新鲜度 / ego 锁 / 磁盘），只读，19 项 PASS-WARN-FAIL。`a5c84e0`
- **`pixi run dev`** 一条命令起后端 + 前端热更新，端口不静默漂移；并把 `support/` 纳入 ruff 门禁。`a5c84e0` `25aac46`

### 已知限制

1. **多分区只保正确性，本轮不再增强**：深度标定是**全图共用**一把尺，分区不能各自标定深度；导出仍以主分区为准。
2. **缺测表示法因格式而异**：CSV 文本为 `NA`，XLSX 为空单元格（已写进随包 README，避免"缺测 vs 真 0"误读）。
3. **`reader_types` 已进工程包，但后端暂未读取**：逐列读法在重开后仍回落默认。
4. **撤销不覆盖分区拖动**（ROI 边界调整不在逆操作范围内）。
