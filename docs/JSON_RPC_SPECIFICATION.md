# Straditize JSON-RPC 2.0 通信协议规范

本文档定义古气候图表数值化引擎 `straditize_core` 与前端（Web / Electron / Desktop UI）之间的 JSON-RPC 2.0 通信标准。

## 权威范围（请先读这段）

| 内容 | 权威来源 |
| :--- | :--- |
| 信封格式、错误码语义、传输方式（§1–§3） | **本文档**（已与 `protocol.py` / `errorCodes.ts` 对齐） |
| 逐方法的**参数名与返回字段** | **代码本身**：`straditize_core/rpc_methods/*.py` 中 `register_method` 的目标签名，以及 `session*.py` 的返回字典 |
| 前后端字段级对账 | `frontend/e2e/contract.spec.ts`（对真实 payload 断言 TS 声明） |
| 架构不变量与工作流语义 | `docs/ARCHITECTURE.md` |

**§4 是"示例目录"，不是全量清单。** 后端当前注册 **105** 个方法（2026-10-28 实测，
`rpc_methods/*.py` 中 `register_method` 的调用计数），§4 只逐一展开了其中 11 个。
拿 §4 当接口全集会漏掉绝大多数方法；新增或修改方法时请以代码与 `contract.spec.ts` 为准，
本文档按需补示例。

**例外：§4A 是全量清单。** 年代-深度模型与年代集合（`agedepth.*` 共 10 个、`ensemble.*` 共 2 个）
已逐一展开参数与返回字段，不再只是示例。

已核对并修正的偏差：
- 2026-09-29：§3 错误码表（`-32002` / `-32004` 原按旧语义书写）、§4.1 `core.loadImage`
  （参数、缺失的副作用与返回字段）、§4.7 `roi.update`（缺 `roi_id`）。
- 2026-10-28：新增 §4A（12 个年代方法全量）；方法总数 97 → 105；
  `agedepth.extractAndInspect` 的 `age_increases_downcore` 由前端写死 `true` 改为三态
  （`null` = 由追踪曲线判定），并新增 `metadata.age_direction_reason`。

---

## 1. 协议总览

- **协议版本**：JSON-RPC 2.0
- **传输方式**：
  1. **标准 I/O 管道 (stdio)**：适用于父子进程嵌入式通信（如 Electron 主进程 spawn Python 运行时），按换行符 `\n` 分隔每一条 JSON 消息。
  2. **本地 Localhost HTTP / SSE 服务**：适用于现代浏览器、Web 前端开发与调试。
     - RPC 端点：`POST http://127.0.0.1:8765/rpc`（包含 CORS 支持）
     - SSE 事件端点：`GET http://127.0.0.1:8765/events`（服务器向前端推送实时进度、状态通知）
     - 健康检查端点：`GET http://127.0.0.1:8765/health`
- **字符编码**：UTF-8

---

## 2. 消息封装标准

### 2.1 请求对象 (Request Object)

```json
{
  "jsonrpc": "2.0",
  "method": "core.loadImage",
  "params": {
    "image_path": "I:/path/to/diagram.png"
  },
  "id": "req-001"
}
```

- `jsonrpc`: 必须为 `"2.0"`
- `method`: 调用的过程名（字符串）
- `params`: 命名参数对象（`{}`）或位置参数数组（`[]`）
- `id`: 请求标识符（字符串、整数或 null）。若无 `id`，视为 Notification（无需响应）。

### 2.2 成功响应对象 (Success Response Object)

```json
{
  "jsonrpc": "2.0",
  "result": {
    "width": 1920,
    "height": 1080,
    "format": "PNG"
  },
  "id": "req-001"
}
```

### 2.3 错误响应对象 (Error Response Object)

```json
{
  "jsonrpc": "2.0",
  "error": {
    "code": -32602,
    "message": "Invalid params: missing required parameter 'image_path'",
    "data": null
  },
  "id": "req-001"
}
```

---

## 3. 标准错误码表

| 错误码 | 错误名称 | 触发场景说明 |
| :--- | :--- | :--- |
| `-32700` | **Parse error** | 客户端发送的不是有效 JSON 文本。 |
| `-32600` | **Invalid Request** | 缺少 `jsonrpc: "2.0"`，缺少 `method`，非对象类型或空 Batch 数组。 |
| `-32601` | **Method not found** | 调用的核心方法或系统方法未在服务端注册。 |
| `-32602` | **Invalid params** | 缺少必填参数、参数类型错误或参数超出合法取值范围。 |
| `-32603` | **Internal error** | 服务端内部未捕获的运行时异常。 |
| `-32001` | **STATE_ERROR** | 业务前置条件未满足（例如未加载图片直接执行识别列或数字化）。 |
| `-32002` | **CONFLICT_ERROR** | 命名 / 业务实体冲突（例如同一 ROI 内出现重复的属种列名或 ROI 名）。 |
| `-32003` | **ALGORITHM_ERROR** | 算法计算或提取失败、越界（例如整列落在 ROI 之外）。 |
| `-32004` | **FILE_ERROR** | 文件不存在、格式损坏或不可读。 |

> ⚠️ **本表以 `straditize_core/protocol.py` 与前端 `frontend/src/i18n/errorCodes.ts` 为准。**
> 这两处当前完全一致（`-32001` state / `-32002` conflict / `-32003` algorithm / `-32004` file）。
> 本文档此前把 `-32002` 记作 "File not found"、`-32004` 记作 "Export error"，那是**更早一版的
> 语义**——`protocol.py` 至今保留 `FILE_NOT_FOUND_ERROR` / `CALIBRATION_ERROR` / `EXPORT_ERROR`
> 三个仅作向后兼容的别名常量，但数值早已重新指派。照旧表把 `-32002` 渲染成"文件不存在"，
> 会把一次**命名冲突**误报成缺文件，正是历史上 `x_bounds` / `data_xlim` 那一类错位诊断。

---

## 4. 核心 RPC 方法定义（示例目录，非全量）

> 下面 9 个方法用于演示本协议的请求/返回形态与契约要点；后端实际注册 90 个应用 RPC。
> 需要某个方法的确切参数名时，读 `straditize_core/rpc_methods/` 中对应的 `register_method` 目标函数。

### 4.1 `core.loadImage`
加载图表原始图像到后端核心会话。

- **参数 (params)**：
  - `image_path` (string, 可选): 本地文件绝对路径或相对工作区路径。
  - `image_data` (string, 可选): `data:image/...;base64,...` 内联图像；适用于浏览器拖入的本地文件。
  - `sample_key` (string, 可选): 内置范例键（`hoya` / `verification` / `beginner` / `allen1999` / `rlgh3`）。
  - `file_name` (string, 可选): 仅作为元数据回显。
  - `page_number` (number, 可选, 默认 1): 多页 PDF 的页码（1 基）。
  - 以上**都不给**时，若会话中已有缓存的 PDF，则翻到该 PDF 的第 `page_number` 页
    （见 `session.load_image` 中 `cached_pdf_data` / `cached_pdf_path` 分支）。
    因此旧版本文档写的"三者必须给出其一"**已不成立**。
- **返回 (result)**：
  ```json
  {
    "success": true,
    "width": 2339,
    "height": 1654,
    "format": "PNG",
    "mode": "RGB",
    "image_path": "E:/software_dev/straditize/hoya-del-castillo.png",
    "image_url": "/image/current",
    "suggested_roi": { "xMin": 281, "xMax": 2199, "yMin": 298, "yMax": 1456 },
    "rois": [],
    "primary_roi_id": null,
    "active_roi_id": null,
    "pdf_info": null
  }
  ```
- **契约要点 ①（几何建议，不含深度）**：`suggested_roi` 是**几何区域建议**，**只给区域、不给深度**。
  历史上这里返回的是一个含 `depthTopValue/depthBottomValue/isCalibrated` 的
  `suggested_calibration`，等于替用户声称了一把并不存在的深度尺；该字段已删除。
  深度只能来自用户在 S4 的两点标定（`core.calibrateAxes`）。
- **契约要点 ②（有副作用，且返回体比上面这份示例更宽）**：`core.loadImage` **不是只读的**——
  它在返回前会按 `suggested_roi` **自动创建一个名为 `pollen` 的 ROI**，并重置
  `depth_grid` / `data_xlim` / `data_ylim`。因此返回体还包含 `success`、`image_url`、
  `rois`、`primary_roi_id`、`active_roi_id`、`pdf_info`（上面的示例按"尚未建 ROI"的
  初始形态书写，实际以 `session.load_image` 的返回字典为准）。前端 `RpcClient` 依赖
  `suggested_roi` 存在，缺失即抛错，不静默回退。

---

### 4.2 `core.extractForeground`
对当前加载的图表执行前景分割/二值化。

- **参数 (params)**：
  - `threshold` (number, 可选): 二值化阈值。如果不传，则根据 `mode` 自动计算。
  - `mode` (string, 可选, 默认 `"otsu"`): 分割模式，支持 `"otsu"`、`"binary"`、`"adaptive"`。
  - `extraction_mode` (string, 可选, 默认 `"standard"`): 决定**哪些像素算墨迹**（`mode` 选的是阈值算法，两层不同的事），规范值 5 个：`"standard"` / `"light-overlay-white"` / `"dark-ink-light"` / `"light-ink-dark"` / `"solid-over-shadow"`。
    别名（`light overlay on white background` / `dark ink on light background` / `light ink on dark background` /
    `solid over shadow` / `双层`）在入口归一化，见 `image.py::EXTRACTION_MODES`；未知值返回 `-32602`，
    **不静默回退**——回退会让人拿到错层取的读数，而返回体里的 `extraction_mode` 仍回显他传的名字。
    省略时按 `"standard"`（Otsu）重算，**不是**沿用会话当前模式；只有隐式重算路径
    （`_extract_foreground_from_settings`）才沿用会话值。`solid-over-shadow` 只取实心层，
    夸张包络单独存于 `shadow_mask`，由 `core.getShadowLayer` 取回、永不进入读数。
  - `return_overlay` (boolean, 可选, 默认 `false`): 为 `true` 时在返回体附带高对比度青色前景叠层 `overlay_png`。
  - `preview_only` (boolean, 可选, 默认 `false`): 为 `true` 时仅生成预览 `overlay_png` 与 `threshold`，不改写会话全局 `foreground_mask` / `threshold` 等持久化状态。
  - `target_colors` (string[] | string, 可选): 颜色引导提取的目标十六进制颜色列表（如 `["#2F9E2F"]`），非空时走 `guided` 分割只保留目标颜色附近的前景像素。
  - `texture_mode` (string, 可选, 默认 `"none"`): 形态学纹理处理模式，支持 `"none"`（关闭）、`"remove"`（去纹理：3×3 开运算抹掉点阵/短划/细斜线，保留实心块）、`"fill"`（填纹理：5×5 闭运算 + 按列孔洞填充，将点阵/短划/斜线桥接成实心区）。
- **返回 (result)**：
  ```json
  {
    "threshold": 168.0,
    "mode": "otsu",
    "foreground_pixels": 45281,
    "foreground_ratio": 0.052,
    "shape": [1311, 1946]
  }
  ```

---

### 4.2b `core.getShadowLayer` — 放大包络（显示层，**永不为读数**）

双图层图（同一属种画了实心曲线 + 淡色的「放大包络」）里，包络只用于**显示**：它让用户
看出图上标了几倍放大，但它**不是数据**——不参与 `px_to_value` 换算、不进入任何导出格式、
也不参与 QA 门禁。这条边界由本节声明，并由 `tests/unit/test_orphan_rpc_contracts.py` 钉住。

- **参数 (params)**：无
- **返回 (result)**：

  ```json
  {
    "available": true,
    "extraction_mode": "threshold",
    "overlay_png": "data:image/png;base64,...",
    "shadow_pixels": 18421,
    "solid_pixels": 60233,
    "layers": null
  }
  ```

  - `available`：本次会话有没有包络；没有时为 `false`，其余键**形状不变**；
  - `extraction_mode`：当前取墨模式，供界面说明这一层是在哪种取墨下得到的；
  - `overlay_png`：实心层 + 包络的双色叠加图，`available=false` 时为 `null`；
  - `shadow_pixels` / `solid_pixels`：像素计数（**不是地学量**，不要写进导出）；
  - `layers`：分层结构的原始描述，可为 `null`。
- **错误**：未载入图像 → `-32001 STATE_ERROR`（"No image loaded."）
- **消费者**：前端当前零引用。本方法属**对外接口**（脚本 / agent 需要查看包络时使用），
  由本节声明用途与返回形状；若日后接入界面，请同时更新"前端唯一数据源"那一句的核对。

---
### 4.2c 对外维护面：`core.reset` 与 `ensemble.add` / `ensemble.list`

这三个方法**前端不直接调用**，但都不是死代码：

- **`core.reset`** —— 整个会话回到出厂（把 `__init__` 再跑一遍：图像、分列、标定、
  清理几何、元数据、年代模型一起清）。与 `project.new` 的差别：后者**逐字段**清项目状态、
  保留图像；前者是更彻底的「出厂重置」。`session.server` 由 rpc_server 外部挂载，
  重置不碰它，所以同一个会话重置后仍可继续工作（重新载图即可）。返回 `{"reset": true}`。
- **`ensemble.add`** —— 导入一张集成表（Bacon MCMC 实现、代理汇总等）。**原生生产者是
  `agedepth.*`**（跑完年代模型后自动登记，见 `agedepth.py` 三处），本方法给外部
  脚本 / agent 补一条导入通道。同名**覆盖**而非追加（否则导出里会出现两张同名表）。
- **`ensemble.list`** —— 前端导出弹窗打开时就调它：**有表才启用**「集成表」勾选项，
  没表则禁用并显示「暂无原生或导入集成表」。所以"导出面板里有集成表选项"不等于
  "用户会看到一个空选项"——空态是禁用 + 有说明的。

判据：`tests/unit/test_orphan_rpc_contracts.py` 钉住`core.reset` 重置后会话仍可用（能重新载图）、
`ensemble.add` → `ensemble.list` 能看到、以及同名覆盖不重复。

---
### 4.3 `core.detectColumns`
在指定的图表数据区域内，自动探测或切分各花粉/环境指标列的像素边界。

- **参数 (params)**：
  - `data_xlim` ([x0, x1], 必填): 图表数据区水平像素范围 `[min_x, max_x]`。
  - `data_ylim` ([y0, y1], 必填): 图表数据区垂直像素范围 `[min_y, max_y]`。
- **返回 (result)**：
  各列边界对象列表：
  ```json
  [
    { "col_index": 0, "start": 315.0, "end": 445.0 },
    { "col_index": 1, "start": 445.0, "end": 580.0 },
    { "col_index": 2, "start": 580.0, "end": 710.0 }
  ]
  ```
  顶层**始终是数组**（前端按 `Array.isArray` 消费，不得改成对象）。

  若重分列导致某列原有的 `x_ticks` 标定失效，该列对象会额外带一个可选键
  `x_ticks_dropped`（其余列不带该键），用于向用户显式报告"标定已被清空"：

  ```json
  {
    "col_index": 0,
    "start": 319.0,
    "end": 497.0,
    "x_ticks_dropped": {
      "reason": "out_of_band",
      "px": [339.0, 477.0],
      "band": [309.0, 507.0]
    }
  }
  ```

  - `reason = "out_of_band"`：列数未变，但原刻度像素落在新列的允许区间（`band`，含左右各 10 px 放宽）之外。
  - `reason = "column_layout_changed"`：列数改变，整块标定回填被跳过；此时 `band` 是该列的**真实物理边界**（不含放宽）。

  该键在下述任一情况被移除：该列重新 `column.calibrateXTicks` 成功、
  `column.clearXTicks`、下一次分列该列未被丢弃。它**不写入工程包**
  （`project_save` 的列白名单不含此键）。

  **另一个可选键 `suspect_block`**（同样只在命中的列上出现，未命中列为 `null`）
  用于标记"这一列不是曲线，而是填满整列的色块"：

  ```json
  {
    "col_index": 20,
    "suspect_block": {
      "reason": "fills_whole_column",
      "cv": 0.008008,
      "fill_ratio": 0.97961,
      "mean_ink_width": 123.43,
      "column_width": 126
    }
  }
  ```

  判据是两个纯结构量同时成立（不依赖真值表，也不依赖绝对标度）：
  - `cv`：逐行墨迹宽度的变异系数。真实曲线随层位变化（实测 ≥0.32），
    色块宽度恒定（实测 ≤0.008），两者相差约 39 倍。
  - `fill_ratio`：均值墨迹宽 / 列宽。色块填满整列（实测 ≥0.98），
    曲线有留白（实测 ≤0.74）。

  命中该键的列**数据照原样返回**，只是附带"这不是曲线"的证据，供前端提示
  用户确认——按 §2 的"绝不返回替代数据"，此处不做静默剔除。

  注意：该键的输入源必须是灰度阈值二值化（`gray < 160`），**不能用
  `foreground_mask`**。Otsu 会把图版顶/底的整行浅灰边框线算成前景，把个别
  行的墨迹宽度人为拉满列宽，导致真实曲线的 `cv` 被压到 0.007 级别而误标
  （实测 `pollen_curves_riojaplot` 的 col6：灰度口径 0.4545，掩膜口径 0.0074）。

---

### 4.4 `core.digitize`
对指定列执行初步数值化采样，提取初始曲线/条带点集并生成锚定控制点。

- **参数 (params)**：
  - `col_index` (integer, 必填): 目标列索引。
  - `reader_type` (string, 可选, 默认 `null`): 数值化识别器类型。未传时取**该列自己声明的**
    `reader_type`（`column.update` 可写，工程包里持久化的也是它），列上也没有才按 `"area"`。
    **规范名五个**：`"area"` / `"line"` / `"bar"` / `"symbol"` / `"area_exaggerated"`。前四个是**画法名**，
    与 `plot_type`、`digitize_column` 共用同一套命名（`session_parts/digitize.py::PLOT_TYPES`）；
    `"area_exaggerated"` 是**读取策略名**，不是画法：同一列被画了两层时用它（贴轴的填充区
    = 真实值「内线」，其外侧一条独立细线或淡色填充 = 同一条数据放大 N 倍的「外线」）。
    采用**最外缘优先 + 真实物理截断回退内线模型**（详见 `docs/findings/exaggerated-reader-physical-model.md`）：
    - **常态（外线）**：提取最外侧轮廓并统一对齐像素角边界坐标系（若组级 `exagg_style="line"` 取像素角左右缘中点 `(sub_left+sub_right)/2.0`；若 `"area"` 取像素角最外右缘），
      `points[].source` 记为 `"exagg_{N}x"`（画布呈经典黄点，导出与数值计算由 `read_column_values` 统一自动 ÷ N）；
    - **真实物理截断（回退内线）**：当末段触及列右界，且满足物理溢出（`inner_width >= 0.45 * W_col` 或 `N * inner_dist >= 1.30 * (W_col - axis_offset)`）或右界削边贴壁（`len(runs) >= 2` 且完整内线存在、外段紧贴 `border_threshold - 2..border_threshold` 或 `5px` 内显著偏离 `N * inner_dist`）时，
      判定为真实截断，回退抓取内线实心黑块右缘像素角边界作为 1x 原值，`points[].source` 记为 `"main_1x"`
      （画布呈科技蓝点，数值已是 1x 原值，不再除以 N）；
    - **低丰度与零值保护**：正常大峰触碰右边界不削峰、低谷起伏与近零值 100% 保留为外线点，杜绝断崖式误判。
    历史别名 `"bars"` 只在入口归一化为 `"bar"`
    （见 `session_parts/digitize.py::normalize_reader_type`），不构成第五个规范名。
    未知值返回 `-32602` —— **不静默退化**：那会让柱状图读数只有真值一半，
    而返回体里的 `reader_type` 仍回显用户传的名字（元数据说谎，详见
    `docs/findings/bench-issues/bench-pollen.md` P-04）。
  - `reset_manual` (boolean, 可选, 默认 `false`): 为 `true` 时先清空该列手工增删改锚点记录（`manual_points` / `deleted_points`），再按最新前景掩膜完全重抽。
- **返回 (result)**：
  ```json
  {
    "col_index": 0,
    "reader_type": "area_exaggerated",
    "control_points_count": 16,
    "points": [
      { "row": 511, "x": 315.0, "y": 511.0, "source": "exagg_5x" },
      { "row": 512, "x": 317.5, "y": 512.0, "source": "main_1x" },
      "..."
    ],
    "unreadable_rows": []
  }
  ```
  `points[].source` 支持区分点位来源（`"exagg_{N}x"`、`"main_1x"` 或 `"manual"`）；
  `control_points` 中的点亦继承相应 `source` 标记，用于前端多色渲染与导出换算。
- **契约要点**：数字化是**纯像素几何**，不需要标定；但取数范围受 ROI 约束。
  若某列 `[start, end]` 与 ROI 的 X 范围**完全不相交**，本方法返回 `-32602`，
  而不是产出一整列静默的 0 —— 列落在取数区之外意味着"没有数据"，不等于"数据为零"。

---

### 4.5 `core.updateControlPoint`
针对指定列的单行执行控制点交互修改或删除，并由后端使用保形样条插值（PCHIP）重新全列平滑重构曲线。

- **参数 (params)**：
  - `col_index` (integer, 必填): 目标列索引。
  - `row` (integer, 必填): 图像垂直像素行（Y轴）。
  - `x` (number, 必填): 鼠标在图表上点击或拖拽到的目标水平像素 X 坐标。
  - `remove` (boolean, 可选, 默认 `false`): 为 `true` 时表示删除距离 `row` 最近的手动控制点；为 `false` 时为新增或移动控制点。
- **返回 (result)**：
  ```json
  {
    "col_index": 0,
    "action": "updated",
    "updated_row": 800,
    "control_points_count": 17,
    "points": [
      { "row": 511, "x": 315.0, "y": 511.0 },
      "...",
      { "row": 800, "x": 370.0, "y": 800.0 },
      "..."
    ]
  }
  ```

---

### 4.6 `core.calibrateAxes`
绑定图表的科学标定轴（垂直深度的标尺，各列 X 轴的物理百分比/浓度比例尺）。

- **参数 (params)**：
  - `y_marks` (array of objects, 必填): Y 轴上**用户亲自点选的两个参考点**，至少 2 个：
    `[{"pixel": 556.0, "val": 1500.0}, {"pixel": 1311.0, "val": 4500.0}]`。
    点序无所谓，后端按像素 Y 排序后记录为 `top_px/top_cm` 与 `bottom_px/bottom_cm`。
  - `x_marks` (array of objects, 可选): X 轴各列标定标记列表：`[{"col_index": 0, "pixel": 315.0, "val": 0.0}, {"col_index": 0, "pixel": 445.0, "val": 100.0}]`。
  - `unit` (string, 可选, 默认 `"cm"`): 深度/年代单位自由文本（`cm` / `m` / `mm` / `cal yr BP` / `ka`）。
    刻意不做枚举：强行枚举会迫使用户误报自己的坐标轴。数值可向下递增（深度）或向上递增（年代），
    方向由 `val` 本身决定。
  - `primary_axis` (string, 可选, 默认 `"depth"`): **Y 轴测的是什么**，只接受 `"depth"` / `"age"` / `"code"`，
    或 `custom:<标识符>`（如 custom:elev；标识符以字母开头，其后小写字母/数字/下划线/连字符，≤32 字符），
    非法值返回 `-32602`。回显与工程文件里存的是**归一后的裸标识符**（`elev`），
    再次提交时必须写回 `custom:elev` 形式（载入端两种都认）。这一项**不能由 `unit` 推断**：`cm`/`m` 只在常规写法下才暗示深度，
    `cal BP`/`ka` 只在常规写法下才暗示年代；猜错会把整根岩芯的样品放到"看起来合理但错误"的位置，
    且没有任何报错可察觉。
    - `"age"`：Y 读数是年代（配单位 `yrBP`，允许负年代如 -61 yrBP 表示 2011 AD），样品**深度由年代-深度模型反查**（`AgeDepthModel.predict_depth`，
      PCHIP 单调反演）。超出实测年龄范围的点会被标记；反查数量与范围随
      `mapped_samples.depth_provenance` 返回：
      `{"primary_axis":"age","depth_source":"…","inverse_extrapolated_count":N,"observed_age_range":[a,b]}`。
      此时若尚未载入年代-深度模型，反查无源，后端如实报 `STATE_ERROR`。
    - `"depth"`（默认）：Y 读数即深度（配单位 `cm`），行为与历史版本完全一致。
    - `"code"`：编号型，取值为从 1 开始的整数编号（1, 2, 3...，配单位 `#` 或无单位）。
    - 自定义（如 `"elev"` 配单位 `m`）：导出表首列以该标识符命名，R 出图标题自动为 `Elev (m)`。
- **返回 (result)**：
  ```json
  {
    "status": "calibrated",
    "y_scale": { "slope": 1.0, "intercept": -511.0 },
    "x_scales": {
      "0": { "slope": 0.7692, "intercept": -242.3 }
    },
    "primary_axis": "depth"
  }
  ```
  `primary_axis` 是**后端生效值**的回显，而非请求值的复制——请求非法时调用方据此发现。
- **契约要点**：本方法**只写深度轴**，绝不改动取数区域 (ROI)；反向亦然（见 `roi.update`）。
  两个 `pixel` 相同会返回 `-32602`。

---

### 4.7 `roi.update`
更新数据取数区域 (ROI)。ROI 仅框定**从哪里取数**（排除坐标轴、文字、聚类树），不携带任何深度含义。

- **参数 (params)**：
  - `roi_id` (string, 可选): 目标 ROI。**多 ROI（冻结契约 v1.3）下这是关键参数**；
    省略时作用于 `active_roi_id`，仍无则退回首个 ROI。
  - `name` (string, 可选): 改名。
  - 几何（两种写法等价，取其一）：
    - `x0` / `x1` / `y0` / `y1` (number): 像素边界；或
    - `x` / `y` / `w` / `h` (number): 左上角 + 宽高。
  - `xlim` / `ylim` (number[2], 可选): 直接给区间写法（与 `x0/x1` 同义）。
  - `visible` (boolean, 可选): 显隐。
  - `composition` (boolean, 可选): 是否花粉组成型 ROI。
  - `form_defaults` (object, 可选): 形态默认值。
  - `columns_stale` (boolean, 可选): 标记已有列结果是否失效。
- **返回 (result)**：
  ```json
  {
    "data_xlim": [315.0, 1946.0],
    "data_ylim": [511.0, 1311.0],
    "roi": [315.0, 511.0, 1946.0, 1311.0]
  }
  ```
  实际返回体另含 `success` 与 `rois` 列表；以上为最小形状。
- **契约要点**：**绝不改动 `core.calibrateAxes` 建立的深度轴**。历史上两者共用一个结构体，
  拖一下 ROI 手柄就静默改写了深度。此外 ROI 是线去除的检测范围：更新 ROI 会作废缓存的线掩膜，
  下一次数字化按新范围重算。

---

### 4.8 `algorithm.degrid`
在 ROI 内检测横线（坐标网格线）与竖线（轴线脊线、列基线）并发布**去线掩膜**。

- **参数 (params)**：
  - `strength` (string, 可选, 默认 `"medium"`): `"off"` / `"weak"` / `"medium"` / `"strong"`。
    `"off"` 会**主动清空**会话中的掩膜（不是只让前端停止绘制）。
  - `corrections` (array of objects, 可选): 用户人工修正笔迹，
    `[{"mode": "erase"|"restore", "radius": 6, "points": [[x, y], ...]}]`；`erase` 擦掉误标，`restore` 补回漏标。
  - `remove_vertical` (boolean, 可选, 默认 `true`): 是否同时剔除竖线。
- **返回 (result)**：
  ```json
  {
    "success": true,
    "strength": "medium",
    "remove_vertical": true,
    "max_thickness": 3,
    "horizontal_rows": [],
    "vertical_cols": [319, 320, 1774, 1775],
    "removed_lines_count": 4,
    "removed_pixels": 2900,
    "auto_pixels": 2900,
    "manual_restore_pixels": 0,
    "manual_erase_pixels": 0,
    "roi": [315, 511, 1946, 1311],
    "overlay_png": "data:image/png;base64,..."
  }
  ```
- **判定准则**：一条线必须同时**够长**（相对 ROI 跨度的形态学开运算）且**够薄**
  （垂直于线方向的墨迹厚度 ≤ `max_thickness`）。真实花粉实心轮廓被横线穿过时厚度达数十像素，
  因此被保留；旧实现按"整行占据率"删除整行，实测在内置 Hoya 图上把 *Pinus* 列 **99%** 的实心轮廓抹掉，
  而该图 ROI 内根本没有横向网格线。
- **契约要点**：`overlay_png` 是**唯一事实源**——前端 B 键透视画的
  就是这张图（白=保留墨迹，红=实际剔除像素），所见即数字化所用。
  掩膜存于会话（`grid_line_mask`），数字化时从墨迹中减去；原始 `foreground_mask` **不被就地修改**，
  分列检测仍看到完整墨迹。

---

### 4.9 `core.exportData`
将数值化并经过标定的完整数据矩阵导出为结构化表格（CSV 或 Parquet）。

- **参数 (params)**：
  - `format` (string, 可选, 默认 `"csv"`): `"csv"` 或 `"parquet"`。
  - `strict` (boolean, 可选, 默认 `false`): 严格模式。若为 `true`，则必须已完成坐标标定，否则返回错误码 `-32003`。
  - `output_path` (string, 可选): 导出文件保存的目标路径。若未提供且 format 为 csv，则在响应对象中返回 `csv_content` 字符串。
- **返回 (result)**：
  ```json
  {
    "format": "csv",
    "strict": true,
    "rows_count": 801,
    "columns_count": 4,
    "columns": ["depth", "col_0", "col_1", "col_2"],
    "data": [
      { "depth": 0.0, "col_0": 0.0, "col_1": 15.2, "col_2": 3.4 },
      "..."
    ],
    "file_path": "E:/software_dev/straditize/export.csv",
    "csv_content": null
  }
  ```

---

#### `dataset` 参数（2026-11-12，U-ROWS-01）

`core.exportData` / `export.csv` / `export.data` 接受可选 `dataset`，它选择**行集**（不是格式化方式）：

| 值 | 行源（唯一口径） |
| :--- | :--- |
| 不传（`null`） | 既有行为：有 `samples` 按采样层位，否则各列逐行点并集。`data.csv` / 工程包走这条路 |
| `union_points` | **`control_points` 全部 row 去重排序**（面板「真实物理拐点共振层位 [推荐]」）；取值经 `extract_grid_values` |
| `depth_grid` | 按 `depth_calib` + `depth_interval` 切格；无标定/无网格时 `-32001 STATE_ERROR` |
| `turning_points` | 每个**控制点**一行（`taxon/type/depth/value/x/y`）；行源是 `control_points`，**不是** `column_points` |

非法值 → `-32602`，错误信息列出允许值。

行集大小是定义的一部分：同一会话下三者行数必然不同（实测 298 / 21 / 896）。前端导出面板的下拉与本参数一一对应，且面板只渲染本接口返回的数据——不得由前端另算一套。

#### `curvePoints` / `curveError`：画布的稠密曲线（2026-11-16）

画布与导出**必须画/读同一条曲线**。`straditize.getDiagramData` 的每列新增两个字段，取点走与导出完全相同的 `_ensure_export_column_points()`（控制点优先 > 现场数字化 > 等距采样）：

| 字段 | 含义 |
| :--- | :--- |
| `curvePoints` | `[{y, x}]`，逐行读数（= 导出 CSV 用的 column_points）。**主渲染只用它** |
| `curveError` | 取不到稠密点时的原因（null = 正常）。画布写「本列无法取数：<原因>」 |

两条硬约束：

1. **没有回退**：稠密点缺失时不得画控制点折线替代（取不到就报错停在原地）；前端判据 `frontend/test-dense-curve.mjs` 断言缺数时 `strokes.length === 0` 且写明原因。
2. **负值归 0**：近零行的墨迹落在 0 点左侧属像素量化，`px_to_value` 的 `max(0.0, val)` 保留，表里写恰好 `0.0`，不产生用户可见告警。

编辑闭环：`setControlPoints` / `point.add` 后由 `update_control_point` 按锚点重建整列曲线（Pchip），**不得在重建后再丢弃 column_points** —— 实测那样会让导出读出 0.0。

### 4.10 `column.calibrateXTicks` 与 `column.clearXTicks`
步骤 6 属种列 X-轴标尺标定与清空。

- **`column.calibrateXTicks`**：
  - **参数 (params)**：
    - `col_index` (int | str, 必填): 目标列全局序号或列 id（如 `"roi_1_col01"`）。
    - `ticks` (array of `{px: float, value: float}`, 必填): 恰好 2 个端点刻度齿。
    - `unit` (string, 可选): 单位（未传保持原值）。
    - `plot_type` (string, 可选): 图表形态，取值 `"area"` / `"line"` / `"bar"` / `"symbol"`（与 §4.4 的 `READER_TYPES` 共用同一套**单数**命名）。未传保持原值。
      当前实现**不校验**该值：未知字符串会被原样存储，也不参与任何计算分支（数值化分支看 §4.4 的 `reader_type`），
      见 `docs/findings/spec-enum-audit.md` D-4。
    - `scale_type` (string, 可选): `"linear"` 或 `"log"`（未传保持原值）。大小写与首尾空白会被归一化（`LOG` 与 `log` 等价）；
      其它取值返回 `-32602`，**不静默按线性换算**（见 `xscale.py::normalize_scale_type`）。
    - `exaggeration_mult` (float | null, 可选): 局部放大倍数。**唯一的键**——`exaggerationMult` /
      `exaggeration_multiplier` 作为入参别名仍被接受并立刻归一，`has_exaggeration` 与 `mult_source`
      已删除（布尔由「是否为 null」推出）。<=1 或非数值一律视为未放大。见 `xscale.store_exaggeration`。
  - **返回 (result)**：`{"col_index": 0, "x_ticks": [...], "px_per_unit": 2.5, "column": {...}}`

- **`column.clearXTicks`**：
  - **参数 (params)**：`{"col_index": 0}`
  - **返回 (result)**：`{"col_index": 0, "x_ticks": null, "cleared": true}`

---

### 4.10b `straditize.getDiagramData` — 列的标度溯源 `scale_provenance`
前端渲染工作区所读的权威状态。除既有字段外，每个列对象携带一个
**可选**键 `scale_provenance`，回答"这一列的 X 标度数字是谁给的"：

```json
{
  "col_index": 0,
  "name": "Pinus",
  "startX": 319, "endX": 497,
  "x_ticks": null,
  "startValue": 0.0, "tickValue": 20.0, "maxPercent": 20.0,
  "scale_provenance": { "calibrated": false, "source": "legacy" }
}
```

- `calibrated`：**唯一权威判据**。`false` 表示该列尚未由用户真实标定，
  上面的 `startValue`/`tickValue` 是图版默认占位值，**不是量出来的读数**。
- `source` 取值与 `resolve_column_scale` 的优先级链一致：
  | source | 含义 |
  | :--- | :--- |
  | `x_ticks` | 用户标定的两个真实刻度端点（唯一可信来源） |
  | `group` | 由所属 X 组的 `tick_layout` + 列的 `x_values` 推出 |
  | `x_scales` | 会话级 `x_scales` 斜率/截距 |
  | `legacy` | 遗留三件套字段（`startValue`/`tickValue`/`tickEndX`），未标定 |
  | `default` | 完全无标度信息时的内置默认值 |

- **`x_group_id`（2026-10-31 起载荷携带）**：该列所属 X 组的 id（`roi.x_groups[].id`）。
  在此之前**整个列载荷没有这个字段**，前端读到 `undefined` 只能把每列都当成默认组，
  于是分组界面永远显示错误归属、用户无法判断哪列在哪组。分组功能依赖它，删掉即断。

> 为什么需要这个键：`getDiagramData` 始终会填上 `startValue`/`tickValue`
> （历史契约与前端渲染都依赖它们存在）。因此"界面上显示 20"并不蕴含
> "后端认为该列量程是 20%"。`scale_provenance` 把这一区别显式化，
> 使前端可以把未标定列的数值渲染成"建议值（来源：图版默认）"而非裸数字。
> 该键**不写入工程包**（`project_save` 的列白名单不含它）。

---

### 4.10b-2 列级轴粗 `axis_stroke_px`（U-ROWS-02，2026-11-10）

0 点的定义是**硬约定**（ARCHITECTURE §6.4）：

```
abs_px0（绿线 / 0 点） = startX（红线 / 列切分线） + axis_stroke_px
```

`axis_stroke_px` 的解析优先级由 `xscale.resolve_axis_stroke` 唯一给出：
**列级覆盖 > 组级初值 > 缺省 5**。组的 `axis_stroke_px` 是分列时实测的中位数
（或用户在组属性里手填）；列的 `axis_stroke_px` **只放用户显式覆盖**
（`column.update` 的 `updates.axis_stroke_px`，`None` = 清除覆盖回到组值）。

- **`getDiagramData` 载荷**：每列携带 `axis_stroke_px`（可为 `null`），
  见 `rpc_methods/system.py` 的 `_payload_column`。
- **工程包 `stradpro.json` 的列段**：自 2026-11-10 起同样写 `axis_stroke_px`
  （`project.py` 的 `_build_columns_export`），载入端 `_restore_columns` 一并恢复。
  - **老包缺该键 ⇒ 视为未覆盖（`null`）⇒ 回落组值**，与修复前行为一致，向后兼容。
  - 修复前两端都不写这个字段，列级覆盖一进包就丢：载入后 0 点从 `start+4` 漂到
    `start+6`（实测用户包 Pinus 列 `tickEndX` 264→266），整列读数按
    `value_per_px` 系统性偏移（0.16129×2 = 0.3226），而界面完全正常。
- **载入期自检**：`project.load` 比较"包里的 `tickEndX`"与"当前解析出的 `abs_px1`"，
  只在 `scale_provenance.source == "group_slope"` 时比较（其它分支的 `abs_px1`
  不由轴粗决定）。不一致时**不阻断载入**，而是在**下一次 `project.save`** 的
  `manifest.json` 里写一条 `warnings[]`：

```json
{
  "kind": "axis_stroke_tick_end_mismatch",
  "col_index": 0, "column_id": "roi_1_col01", "column_name": "Pinus",
  "column_axis_stroke_px": null, "effective_axis_stroke_px": 6.0,
  "startX": 319.0, "tickEndX_in_package": 324.0, "tickEndX_expected": 326.0,
  "offset_px": -2.0,
  "note": "工程包里的 tickEndX 与该列当前生效的轴粗对不上：0 点可能已整体平移…"
}
```

  `warnings` 键**只在非空时出现**（键存在 ⇔ 真的有问题），因此"没有该键"本身
  就是一个可判定的绿灯。

> 为什么自检放在**载入**而不是保存：保存端写出去的 `tickEndX` 就是
> `scale.abs_px1`，拿它和 `start + 轴粗 + 1` 比是循环论证，永远相等，红不了。
> 只有"包里的 `tickEndX`"这个来自文件的值才可能和当前轴粗矛盾。


---

### 4.11 `roi.groupCreate` / `roi.groupUpdate` / `roi.groupRemove`
ROI 内列分组管理（设计 2026-09-29 v2）。

- **`roi.groupCreate`**：
  - **参数 (params)**：`{"roi_id": "roi_1", "name": "默认组", "unit": "%", "plot_type": "area", "scale_type": "linear", "tick_layout": [{"rel": 0.0}, {"rel": 1.0}]}`
  - **返回 (result)**：`{"roi_id": "roi_1", "group": {...}, "groups_count": 2}`

- **`roi.groupUpdate`**：
  - **参数 (params)**：`{"roi_id": "roi_1", "group_id": "roi_1_grp1", "updates": {"unit": "‰"}}`
  - **返回 (result)**：`{"roi_id": "roi_1", "group": {...}}`

- **`roi.groupRemove`**：
  - **参数 (params)**：`{"roi_id": "roi_1", "group_id": "roi_1_grp2"}`
  - **返回 (result)**：`{"roi_id": "roi_1", "removed_group_id": "roi_1_grp2", "fallback_group_id": "roi_1_grp1", "reassigned_columns_count": 3, "groups_count": 1}`

---

### 4.11b " + BT + "export.exportLipd" + BT + " / " + BT + "export.exportXlsx" + BT + " — 浏览器下载必须给 " + BT + "base64" + BT + "

两个「文件型」导出共用同一套返回契约（2026-11-16 起 LiPD 与 XLSX 对齐）：

| 模式 | 返回 |
| :--- | :--- |
| 浏览器下载（不传 " + BT + "output_path" + BT + "） | " + BT + "base64" + BT + "（非空字符串）+ " + BT + "size_bytes" + BT + "；" + BT + "output_path: null" + BT + " |
| 写盘（传 " + BT + "output_path" + BT + "） | " + BT + "output_path" + BT + "（绝对路径）+ " + BT + "size_bytes" + BT + "；" + BT + "base64: null" + BT + " |

" + BT + "export.exportLipd" + BT + " 额外保留 " + BT + "lipd" + BT + "（JSON-LD 字典）供元数据核对；包体是 " + BT + "export_lipd_package" + BT + " 生成的 **zip**（" + BT + "PK\x03\x04" + BT + " 头），与 " + BT + "export.tar" + BT + " 同源。

**缺陷案底**：LiPD 曾两条分支都只回 " + BT + "lipd" + BT + "、写盘还写纯 JSON 文本，前端 " + BT + "if (res && res.base64)" + BT + " 恒不成立且无 else —— 点按钮既不下载也不报错。前端现已改为 " + BT + "requireExportBase64(res, label)" + BT + "：拿不到就抛错，消息里带后端实际返回的键名。

### 4.12 `project.save` — 工程包导出（含占位表标记）

请求：`{output_path?, format?: "tar" | "json"}`。`output_path` 缺省时 tar 以 base64 返回。

响应（tar 分支）：

```json
{
  "success": true,
  "size": 12345,
  "path": "out/project.tar",
  "data_csv_placeholder": false,
  "data_csv_placeholder_reason": null
}
```

- `data.csv` 的真实导出失败时，后端仍产出工程包（保底不报错），但**必须显式标记**：
  `manifest.json` 增加 `data_csv_placeholder`（含 `reason` / `notice` /
  `zeros_are_not_measurements`），tar 里紧跟一份 `data.csv.PLACEHOLDER.md`，
  响应体同时带上面两个字段。
- 占位表里每个数值都是 `0.00`，既不表示「未观测」也不表示「观测到 0」。README 里那句
  `unobserved taxa are strictly 0.0` 只描述**正常导出**的约定，不能用来解释占位表。
- `json` 分支不产 `data.csv`，故不带这两个字段。

> 相关约定：`line_removal.strength` 是**枚举**——`weak` / `medium` / `strong`，或省略。
> 工程包是用户可手改的文本，因此写入（`_build_project_json`）、读取（`project_load`）、
> 运行时（`_extraction_mask`）三个边界都把非法值收敛成 `null`（读写两侧另加 `logger.warning`），
> 不做「数字 → 预设」映射。2026-11-06 的实测里，一个 `strength=0.6` 正是通过这条链让
> `normalize_grid_line_strength` 抛错、并被占位表保底吞掉的。
> 回归钉子：`tests/unit/test_degrid_strength_validation.py`。

## 4A. 年代-深度模型与年代集合（`agedepth.*` / `ensemble.*`）

> 本节是全量清单，不是示例：后端 `rpc_methods/agedepth.py` 注册的 14 个方法逐一在此展开。
> 其余方法族仍遵循 §4 的"示例目录"定位。
>
> 权威来源仍是代码；本节任何字段与 `straditize_core/session_parts/agedepth.py` 的返回字典
> 不一致时，以代码为准。

### 4A.0 通用约定

| 项 | 约定 |
| :--- | :--- |
| 深度单位 | 固定 `cm`，不做换算 |
| 年代单位 | 固定 `cal yrBP`，不做换算 |
| 原图为 `ka` | 调用方须自行乘 1000（如 0–12 ka 填 0 / 12000） |
| 原图为 AD/CE | 须自行换成 BP（`BP = 1950 − AD`），否则年代方向相反 |
| 未校正 ¹⁴C BP | 不是时间轴；本族方法不做校正曲线 |
| 状态错误码 | 未载图调用 `extractAndInspect` → `STATE_ERROR`；无模型调用 `generateEnsemble` → `CALIBRATION_ERROR` |
| **数值精度** | 年龄、深度、速率**原样输出，不做任何四舍五入**；未定义值为 `null` |

**为什么不做四舍五入**：任何一种舍入规则都是在替使用者猜精度，猜错的后果与 bug 无异：

| 曾用的规则 | 后果（实测于 `bacon_lithology.jpg`） |
| :--- | :--- |
| 年龄 `round(x, 2)` | 三行连续层位都显示 `0.37`；405 层的不同值 399 → 356 |
| 区间宽度 `Math.round` | 317 个不同宽度 → 97，表格看起来像编的 |
| 速率 `toFixed(1)` | 0.04 ka/cm 打成 `0.0 yr/cm`，读成「完全不沉积」 |

序列化直接发出计算结果。展示精度由使用方决定——前端 `formatNumber` 就是 `String(value)`。

### 4A.1 `agedepth.loadModelDiagram`

载入待识别的年代-深度图像。三种来源互斥。

- **参数 (params)**：
  ```json
  {"image_path": "D:/data/fig.png", "base64_data": null, "sample_key": null}
  ```
  | 字段 | 类型 | 说明 |
  | :--- | :--- | :--- |
  | `image_path` | string \| null | 本地绝对路径 |
  | `base64_data` | string \| null | Data URL 或裸 base64；前缀 `data:...;base64,` 会被剥掉 |
  | `sample_key` | string \| null | 内置范例：`"bacon"` → `szek-bacon.png`，`"lithology"` → `lithology-bacon.jpg`，`"allen1999"` → `allen1999-bacon.jpg`，`"rlgh3"` → `rlgh3-bacon.jpg`。**优先于前两者** |
- **返回 (result)**：`{"status": "loaded", "width": 761, "height": 998, "has_model": false}`
- **错误**：路径不存在或未给任何来源 → `FILE_NOT_FOUND_ERROR`
- **副作用**：替换 `age_depth_image`；`has_model` 反映**上一次**会话是否留有模型，不重置它

### 4A.2 `agedepth.extractAndInspect`

识别图中年代-深度曲线与置信带，并生成花粉样品层的年龄映射与年代集合。**本族唯一做图像识别的入口。**

- **参数 (params)**：
  ```json
  {
    "depth_px": [100.0, 865.0],
    "depth_vals": [0.0, 150.0],
    "age_px": [142.0, 731.5],
    "age_vals": [0.0, 9.0],
    "roi_box": null,
    "depth_range": [0.0, 450.0],
    "depth_log": false,
    "age_log": false,
    "exclude_boxes": [[120, 700, 300, 760]],
    "age_increases_downcore": null,
    "age_is_calendar_year": true,
    "curve_channel": "auto",
    "rate_columns": [],
    "calib_markers": [{"kind": "ageA", "x": 142.0, "y": 880.0}],
    "axis_orientation": "x_age_y_depth"
  }
  ```

  | 字段 | 类型 | 必填 | 说明 |
  | :--- | :--- | :--- | :--- |
  | `depth_px` / `depth_vals` | number[2] | ✅ | 深度轴两点标定（`x_age_y_depth` 为像素 y ↔ 深度值；`x_depth_y_age` 为像素 x ↔ 深度值） |
  | `age_px` / `age_vals` | number[2] | ✅ | 年龄轴两点标定（`x_age_y_depth` 为像素 x ↔ 年龄值；`x_depth_y_age` 为像素 y ↔ 年龄值） |
  | `roi_box` | number[4] \| null | | `[x0,y0,x1,y1]` 搜索窗；省略时由坐标轴框线自动推定 |
  | `depth_range` | number[2] \| null | | 只提取该深度段（科学单位）。输出恒为**原生逐行采样**：重采样步长参数已删除——它只稀释输出网格、不影响速率与插值源（两者一直用原生采样），保留入口徒增误解 |
  | `depth_log` / `age_log` | bool | | 轴是否取对数 |
  | `exclude_boxes` | number[4][] \| null | | 橡皮擦矩形，光栅化为掩膜 |
  | `age_increases_downcore` | **bool \| null** | | 见下方专述 |
  | `age_is_calendar_year` | bool | | `false` 表示未校正 ¹⁴C，**跳过**年代集合生成 |
  | `curve_channel` | `"auto"` \| `"chroma"` \| `"darkness"` | | 定位中值线的响应通道 |
  | `rate_columns` | string[] | | 需输出沉积速率的列，白名单外忽略 |
  | `calib_markers` | object[] \| null | | 四点标定标记，仅存档进 `calib_state` |
  | `axis_orientation` | `"x_age_y_depth"` \| `"x_depth_y_age"` | | 坐标轴方向；默认 `"x_age_y_depth"`（X=年龄、Y=深度），`"x_depth_y_age"` 为 X=深度、Y=年龄 |

- **`age_increases_downcore` 三态语义（2026-10-28 起）**：

  | 取值 | 行为 |
  | :--- | :--- |
  | `null`（**推荐默认**） | 由**追踪出的曲线本体**判定方向：取整条轨迹两两斜率的中位数，符号定方向。理由随 `metadata.age_direction_reason` 返回 |
  | `true` | 强制"向下年代变老"。若与曲线矛盾 → `ValueError` |
  | `false` | 强制"向下年代变新"。若与曲线矛盾 → `ValueError` |

  > **为什么不由标定推**：四点标定只说明每个轴的像素含义。沿曲线 `d(age)/dy = (d(age)/dx)·(dx/dy)`，
  > 而 `dx/dy` 属于曲线本身。实测反例 `bacon_szek.png`：轴 3000→0 向**右**变旧、深度向下增大，
  > 按轴符号推会得出"向下变新"，但该曲线从 x=803 走到 x=110，年龄实际**向下变老**。
  > 历史实现把该参数写死为 `true`，使所有"向上变老"的轴（典型 Bacon 顶轴 0→9 ka BP）100% 识别失败。

- **返回 (result)**：
  ```json
  {
    "status": "extracted",
    "inspection": { "...": "见 §4A.3 的 inspection 字段" },
    "mapped_samples": { "horizon_id": ["H0001", "H0002"], "depths": [0.0, 5.0], "age_est": [], "age_lower": [], "age_upper": [],
                        "px_y": [], "px_x_curve": [], "rate": {} },
    "generated_ensemble": {"name": "Bacon_Ensemble_1000", "columns_count": 1002,
                           "rows_count": 30, "diagnostics": {}}
  }
  ```
  `mapped_samples` 与 `generated_ensemble` 可能为 `null`（无样品层位 / 已跳过集合）。

- **错误**：未载图 → `STATE_ERROR`；可用行数 < 5、通道观测比例 < 0.35、方向与曲线矛盾 → `ValueError`

### 4A.3 `agedepth.getInspection`

返回当前会话的年代模型检查数据，**不做识别、不改状态**。

- **参数 (params)**：无
- **返回 (result)**：
  ```json
  {"has_model": true, "has_image": true, "image_width": 761, "image_height": 998,
   "calib_state": {"depth_px": [], "age_px": [], "depth_vals": [], "age_vals": [],
                   "depth_unit": "cm", "age_unit": "cal yrBP", "cal_curve": "IntCal20",
                   "depth_range": null, "resample_step": null, "depth_log": false,
                   "age_log": false, "exclude_boxes": [], "calib_markers": null, "notes": ""},
   "inspection": { "depths": [], "ages": [], "age_lower": [], "age_upper": [],
                   "sed_rate": [], "sed_rate_se": [], "sed_window_depth": 32.0,
                   "px_points": {"y": [], "x_curve": [], "x_lower": [], "x_upper": []},
                   "decimation_step": 2, "metadata": {} }}
  ```
  无模型且无图像时只返回 `{"has_model": false, "has_image": false}`。

- **`inspection.sed_rate` / `sed_rate_se`（2026-10-29 新增）**：分窗回归沉积速率
  （`depth_unit`/年）及其标准误，**由后端按与 `depths` 相同的 stride 附带到同一行**，
  未定义处为 `null`。速率单元因此与表格行严格对齐——前端早期版本拿花粉样品的速率数组
  按模型行号取值，两副不同的深度网格互相错位，每行显示的是别的层位的速率。
  `sed_window_depth` 是回归窗口厚度（`depth_unit`）。前端任何改动曲线形状的操作
  （就地编辑数值、加点/删点/拖控制点）都会作废这三个字段，表格回退为按当前值重算的
  邻位差分（单位随之标注为 `yr/cm`），避免把陈旧拟合值显示成活数。

- **`inspection.metadata` 字段**：

  | 键 | 类型 | 说明 |
  | :--- | :--- | :--- |
  | `curve_type` / `envelope_type` | string | 固定 `"median"` / `"95_hpd"` |
  | `depth_unit` / `age_unit` | string | 固定 `"cm"` / `"cal yrBP"` |
  | `calibration_curve` | string | 校正曲线名 |
  | `notes` | string | 备注 |
  | `curve_channel` | `"chroma"` \| `"darkness"` | 实际用于定位中值线的通道 |
  | `curve_channel_reason` | string | 通道选择理由（含自动判定时的行数比） |
  | `observed_row_fraction` | number | 观测行占轨迹跨度比例；其余为插值 |
  | `roi_source` | string | 搜索窗来源，如 `"axis rule extents (117, 69, 737, 979)"` |
  | `age_increases_downcore` | bool | 最终采用的年代方向 |
  | `age_direction_reason` | string | 方向判定理由（含中位斜率与采样对一致率） |
  | `axis_orientation` | `"x_age_y_depth"` \| `"x_depth_y_age"` | 坐标轴方向；`"x_depth_y_age"` 时 `px_points` 返回 `x`/`y_curve`/`y_lower`/`y_upper` |

- **`decimation_step` 语义**：`inspection` 与 `px_points` 内所有并行数组以**同一 stride** 抽稀，
  故可用同一索引 `i` 访问全部字段。任何一方单独抽稀都会让读数错位。

### 4A.4 `agedepth.updateModel`

用表格编辑后的数据整体替换会话模型。这是"图上微调 → 落盘"的唯一入口。

- **参数 (params)**：
  ```json
  {"depths": [0.0, 50.0], "ages": [0.0, 3200.0],
   "age_lower": [0.0, 2900.0], "age_upper": [0.0, 3500.0],
   "metadata": {"notes": "手工校正"}}
  ```
  `depths` 与 `ages` 长度必须一致且 ≥ 2；`age_lower` / `age_upper` 若给出，长度也须一致。
- **返回 (result)**：`{"success": true, "inspection": {...}, "mapped_samples": {...}}`
- **副作用**：按深度升序重排后重建模型；若有 `calib_state` 则重算 `px_points`；
  若 `age_is_calendar_year` 为真，同时覆盖 `age_ensemble` 集合表
- **注意**：本方法接收**浮点年龄**。前端曾把年龄取整后再传入，在 0→9 ka 轴上（65.5 px/ka）
  会把连续曲线压成个位数条柱状台阶——上游必须保留原始精度。

### 4A.5 `agedepth.generateEnsemble`

从当前模型生成年代集合表并挂载到会话。

- **参数 (params)**：`{"n_ensembles": 1000, "name": "My_Ensemble"}`
- **返回 (result)**：
  ```json
  {"success": true, "table_name": "My_Ensemble",
   "columns": ["depth", "age", "age_lower", "age_upper", "... (+997 cols)"],
   "rows_count": 30, "total_ensembles": 2}
  ```
  **`columns` 被截断为前 5 项加一条汇总串**，不是完整列名。
- **错误**：无模型 → `CALIBRATION_ERROR`

### 4A.6 `agedepth.generateBaconScript`

生成可直接运行的 rbacon R 脚本。

- **参数 (params)**：`{"dates": [...], "core_name": "MyCore", "thickness": 5.0, "cc": 1, "hiatus_depths": null, "slumps": null, "d_r": null, "d_std": null, "acc_mean": null, "mem_mean": 0.7, "seed": 42}`
- **返回 (result)**：**纯字符串**（R 脚本全文），不是对象
- `dates` 元素形如 `{"depth": 10.0, "age": 1200, "error": 30}`
- `seed`：整数随机种子（默认 `42`，与 Python 侧 ensemble 的 `random_seed` 同源），以 `set.seed(N)` 写入脚本头部以保证 MCMC 可复现。
- `cc`：`0` = Non-14C（不做 ¹⁴C 校正），`1` = IntCal20，`2` = Marine20，`3` = SHCal20。
  **Python 侧不校验该值**：它原样写进生成的 rbacon 脚本（`Bacon(..., cc=N, ...)`，见
  `age_depth_model.py:1483`），其余整数的含义以 rbacon 文档为准——本层只保证透传，不替 rbacon 解释语义。

### 4A.7 `agedepth.generateGeoChronRScript`

生成 geoChronR（LiPD 输入）R 脚本。

- **参数 (params)**：`{"lipd_file_name": "site.lpd", "site_name": "PollenSite", "thickness": 5.0, "hiatus_depths": null}`
- **返回 (result)**：**纯字符串**（R 脚本全文）

### 4A.8 `agedepth.checkREnvironment`

探测本机 R 与年代学包。只读。

- **参数 (params)**：无
- **返回 (result)**：`{"has_r": true, "rscript_path": "...", "has_rbacon": true, "has_geochronr": false, "r_version": "R version 4.5.0 ..."}`
- 找不到 Rscript 时 `rscript_path` 与 `r_version` 为 `null`

### 4A.9 `agedepth.runLocalBacon`

调用本机 rbacon 执行 MCMC，成功时**替换**当前模型并挂载集合表。

- **参数 (params)**：`{"dates": [...], "core_name": "MyCore", "thickness": 5.0, "cc": 1, "hiatus_depths": null, "slumps": null, "d_r": null, "d_std": null, "depth_min": 0.0, "depth_max": 150.0, "depth_step": 1.0}`
- **返回 (result)**：rbacon 原始结果合并下列键
  ```json
  {"success": true, "depths": [], "ages": [], "age_lower": [], "age_upper": [],
   "inspection": {...}, "mapped_samples": {...},
   "generated_ensemble": {"name": "Bacon_Native_Ensemble_1000",
                          "columns_count": 1002, "rows_count": 30}}
  ```
- **失败返回**（不抛错）：`{"success": false, "has_local_r": false, "has_rbacon": false, "error": "..."}`

### 4A.10 `agedepth.runBaconModeling`

按优先级自动选择后端：本机 rbacon → WebR 增量包 → 报缺依赖。**前端应优先调它，而不是直接调 `runLocalBacon`。**

- **参数 (params)**：同 `runLocalBacon`
- **返回 (result)**，三种形态之一：
  | 分支 | 返回 |
  | :--- | :--- |
  | 本机 rbacon 可用 | 同 `runLocalBacon` 的成功结构 |
  | WebR 增量包已装 | `{"success": true, "backend": "webr", "code": "AGEDEPTH_WEBR_READY", "message": "...", "component_status": {...}}` |
  | 均不可用 | `{"success": false, "need_installation": true, "has_local_r": false, "has_rbacon": false, "r_version": null, "component_status": {...}, "code": "AGEDEPTH_NO_RBACON", "message": "..."}` |

  > `success: true` 而 `backend: "webr"` 表示**尚未计算**，只是算力就绪；不要当成"模型已生成"。

### 4A.11 `ensemble.add`

导入外部集合表（Bacon MCMC 实现或代用指标汇总）。同名表会被覆盖。

- **参数 (params)**：`{"name": "Bacon_MCMC", "columns": ["depth", "age"], "data": [[0.0, 0.0], [10.0, 800.0]]}`
- **返回 (result)**：`{"success": true, "ensemble_count": 2, "tables": ["age_ensemble", "Bacon_MCMC"]}`

### 4A.12 `ensemble.list`

列出会话内所有集合表。只读。

- **参数 (params)**：无
- **返回 (result)**：`{"count": 1, "tables": [{"name": "age_ensemble", "columns": ["depth", "ens_0001", "..."], "rows": 30}]}`

### 4A.13 `agedepth.exportBaconPackage`

一键导出符合 Bacon 规范的标准工程包（`core.csv`、`run_core.R`，及可选深度层位 `core_depths.txt` 的 ZIP 压缩包）。

- **参数 (params)**：`{"dates": [...], "core_name": "MyCore", "thickness": 5.0, "cc": 1, "hiatus_depths": null, "hiatus_max": null, "slumps": null, "d_r": null, "d_std": null}`
- **返回 (result)**：`{"core_name": "MyCore", "filename": "MyCore_bacon_package.zip", "core_csv": "...", "core_r": "...", "zip_base64": "...", "size_bytes": 1024}`

### 4A.14 `agedepth.syncToSamples`

将当前年代-深度模型的预测年龄（均值 age_est 及 95% 置信区间 age_lower / age_upper）双向回写并挂载至 Step 7 采样层位（`self.samples`）。

- **参数 (params)**：`{"mapped_samples": {"depths": [...], "age_est": [...], "age_lower": [...], "age_upper": [...]}}`（可选）
- **返回 (result)**：`{"samples": [...], "count": 2}`

### 4A.15 `mapped_samples` 的速率字段（沉积速率计算方式）

`extractAndInspect` / `updateModel` / `runLocalBacon` 返回的 `mapped_samples` 带三组速率。
它们都源自同一条年代模型曲线，差别只在**求导方式**，混用会得到不同数字。

**先决条件**：模型曲线由 `(depth, age)` 点经 PAVA 保序回归（年龄不随深度倒退）后，
用 **PCHIP 分段三次 Hermite 插值**（`scipy.interpolate.PchipInterpolator`）构成 $f(d)$。

| 字段 | 公式 | 单位 | 用途 |
| :--- | :--- | :--- | :--- |
| `acc_rate_yr_per_depth` | $\lvert f'(d)\rvert$ | `yr/cm` | 每厘米耗时；花粉累积量研究要这个 |
| `sed_rate_depth_per_yr` | $1 / \lvert f'(d)\rvert$ | `cm/yr` | 常规"沉积速率" |
| `volume_ar_cm_per_yr` | 同 `sed_rate_depth_per_yr` | `cm/yr` | 单位面积下 `cm3 cm-2 yr-1` 量纲等于 `cm/yr`，**不是独立测量** |
| `interval_acc_rate_yr_per_depth` | $\lvert \Delta age / \Delta depth \rvert$ | `yr/cm` | 相邻样品层位的割线斜率 |
| `interval_sed_rate_depth_per_yr` | $1 / \lvert \Delta age / \Delta depth \rvert$ | `cm/yr` | 同上取倒 |
| `sed_rate_yr_per_cm` | 同 `acc_rate_yr_per_depth` | `yr/cm` | **遗留键，同名不同义**，勿按字面理解为"每年多少厘米" |

**全部速率都是「每真实年」，不随年龄轴量级变化（2026-10-28 修正）**：

提取出的年龄数值随用户标定的量级走——`0..9` 的 ka 轴给出 0–9 的数值——而 `age_unit`
是提取时传入的标签，`0..9` 与 `0..9000` 的标签都可能是 `cal BP`。所以 `predict_age`
从**年龄跨度自身**推断换算系数（`age_span / depth_span < 0.35` → 视为 ka），并在返回里
以 `years_per_age_unit` 如实曝出。

修正前直接把 `ka/cm` 斜率取倒，导出的 `sed_rate (cm per yr)` 列在 ka 轴上**大 1000 倍**
（实测 `bacon_lithology.jpg`：导出 960.5，真值 0.96）。速率列名也因此从
`acc_rate ({age_unit} per {depth_unit})` 改为 `acc_rate (yr per {depth_unit})`——
标签必须描述真实单位，不能套用年龄轴标签。

**为什么两种求导并存**：解析导数 $\lvert f'(d)\rvert$ 是曲线上某点的瞬时斜率；
`interval_*` 是相邻两层位之间的平均斜率。花粉一粒计数代表一段沉积区间而非瞬间，
多数场景下 `interval_*` 更诚实。两者数值**不相等**，本文档不宣称哪个"对"，由使用者按语义选。

**不提供的量**：

| 量 | 原因 |
| :--- | :--- |
| MAR（`g cm-2 yr-1`） | 需干容重，图上读不出，须调用方自行从体积速率换算 |
| 点估计速率的置信区间 | 单条中值曲线求导无法给出；不确定度须由 `generate_age_ensemble` 逐成员求导取后验 |
| 未校正 ¹⁴C 年代下的速率 | `age_is_calendar_year=false` 时本族不产出年代数据 |

**序列化约束（2026-10-28 修正）**：

1. **未定义速率一律为 `null`，绝不写成 `0`**。PCHIP 导数在平台段可为精确 0，
   此时累积率未定义，其倒数同理。写成 `0.0` 等于声称"完全不沉积"，与实情相反。
2. **速率原样输出，不做舍入**。曾用 4 位小数，在速率 < 0.01 时破坏
   `acc_rate × sed_rate = 1` 的互倒数关系（实测最差 5.3%、32 个层位中 21 个不成立）；
   现直接发出计算值，互倒数精确成立，调用方可用两列相乘校验。

### 4A.16 `mapped_samples.sedimentation` —— 带误差棒的速率（推荐使用）

上表五个字段都是「单条中值曲线的逐点导数」。那不适合作为最终报告值：逐点导数把逐像素
追踪噪声直接放大进速率、不附任何不确定度、且在保序回归压平的段上退化为未定义。

`extractAndInspect` / `updateModel` / `runLocalBacon` 的 `mapped_samples.sedimentation`
提供一个可出具的替代量：**滑动窗口内对 (depth, age) 做普通最小二乘**，斜率取倒得速率，
斜率的**解析标准误**经 $\delta(1/b) = se(b)/b^2$ 传播。

**计算式**

$$\text{age} = a + b\cdot\text{depth},\quad
\text{sed} = \frac{1}{b \cdot s},\quad
se(\text{sed}) = \frac{se(b)\cdot s}{(b s)^2}$$

其中 $s$ = `years_per_age_unit`（见下）。

**返回结构**

| 键 | 类型 | 说明 |
| :--- | :--- | :--- |
| `depths` | number[] | 报告层位 |
| `sed_rate` | (number\|null)[] | **`cm/yr`**，未定义处为 `null` |
| `sed_rate_se` | (number\|null)[] | 速率误差棒，单位同上（取 OLS 与包络两者较大值） |
| `sed_rate_se_ols` | (number\|null)[] | 仅 OLS 的标准误，供审计：它系统性偏小 |
| `acc_rate` / `acc_rate_se` | (number\|null)[] | 倒数形式，`yr/cm` |
| `status` | string[] | `ok` / `extrapolated` / `non_positive_slope` / `too_few_horizons` / `zero_depth_spread` |
| `window_depth` | number | 实际使用的窗口**厚度**（深度单位） |
| `window_per_horizon` | number[] | 每个层位实际落入窗口的层位数 |
| `age_scale_inferred` | string | `years` 或 `ka (inferred from magnitude)` |
| `years_per_age_unit` | number | `1.0` 或 `1000.0` |
| `rate_units` / `method` | object / string | 单位与算法自述 |

**窗口是「深度厚度」，不是层位数**。层位密度是重采样产物，不是信息量：native 追踪每
0.2 cm 一行，按「20 层」取窗只有 4 cm 厚，薄到 PCHIP 曲线局部线性、OLS 残差归零，
于是报出 `se = 0.0`（假的"无限确信"），还放过了 126 cm 处 0.96 cm/yr 的异常尖峰。
现在窗口由厚度控制：从 `3 × 中位层距` 起按 1.5 倍加宽，直到速率相对不确定度达标，
上限为观测跨度的 20%（`max_window_fraction`）。也可用 `window=<厚度>` 直接指定。

**为什么 `sed_rate_se` 不取 OLS**：曲线是穿过数字化点的**光滑插值**，窗口内残差只反映
插值的曲率，不反映追踪噪声，所以 OLS 标准误系统性偏小。真实不确定度来自提取的 95%
包络：窗口两端的半宽按平方和合成，除以窗口厚度得斜率误差。两者取较大值上报，同时在
`sed_rate_se_ols` 里保留 OLS 值，便于核对。

**`years_per_age_unit` 是必需的**：年龄轴可能是 `0..9000 cal BP` 也可能是 `0..9 ka`，
两者标签都是 `cal BP`，无法从字符串判断量级。本字段从年龄跨度自身推断并如实返回。
实测：同一岩芯按「年」与「按 ka」各建一次模型，`sed_rate` 完全一致（0.040130 cm/yr）；
若省略该换算，两者会相差整 1000 倍。

**实测精度参考**（`bacon_lithology.jpg`，0–9 ka BP，160 cm）：窗口自动定在 31.7 cm，
`sed_rate` 中位 0.026 cm/yr，误差棒中位约 41%——这张图的 95% 带相对年龄跨度较宽，
速率本来就约束不强。**41% 是诚实的答案**，不是算法缺陷。

**什么时候某个层位是 `null`**：窗口内斜率 ≤ 0（年代不随深度前进）、窗口内层位不足 3 个、
深度无跨度。这三种情况如实报 `null` + `status` 原因，不给数字。注意「整体下移一段年代」
不算倒置——窗口内斜率仍为正，仍会给出速率。

**两个速率并存时的取舍**：逐点导数（§4A.13 表）反映局部变化，适合看曲线形态；
`sedimentation` 的分窗速率是**可报告值**，因为每个数都带误差棒。学术引用请用后者。

**导出列**：在 `mapped_samples` 之外，导出表格可勾选三个分窗列
（`windowed_sed_rate` / `windowed_sed_rate_se` / `windowed_acc_rate`），列名为
`sed_rate_windowed (cm per yr)` 等。估算被拒绝（层位不足）时这些列**不出现**，
而不是填占位值。

---

## 5. 服务端启动与调用示例

### 5.1 启动方式
```bash
# 1. 以 Stdio 模式运行（由前端主进程作为子进程启动）
pixi run python -m straditize_core.rpc_server --stdio

# 2. 以 Localhost HTTP/SSE 服务模式运行（默认端口 8765）
pixi run python -m straditize_core.rpc_server --http --port 8765
```

### 5.2 前端 JavaScript / TypeScript 调用示例
```typescript
async function rpcCall(method: string, params: Record<string, any> = {}) {
  const response = await fetch("http://127.0.0.1:8765/rpc", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      jsonrpc: "2.0",
      method,
      params,
      id: Date.now()
    })
  });
  const data = await response.json();
  if (data.error) {
    throw new Error(`RPC Error [${data.error.code}]: ${data.error.message}`);
  }
  return data.result;
}

// 示例调用：加载图像并提取列
const imageInfo = await rpcCall("core.loadImage", { image_path: "path/to/img.png" });
const columns = await rpcCall("core.detectColumns", { data_xlim: [300, 1800], data_ylim: [500, 1300] });
```

### 4.10c `straditize.getDiagramData` — ROI 标识的两种拼写

`primaryRoiId` / `activeRoiId` 是**权威拼写**；`primary_roi_id` / `active_roi_id` 是**兼容别名**，
两者在同一载荷里同时存在且值相等（`tests/unit/test_diagram_payload_roi_keys.py` 钉住）。

之所以要同时给：`roi.list` 返回的是 snake（`primary_roi_id`），而本载荷曾只有 camel，
外部读者各按一种拼写读，读到不存在的那个就得到 `undefined`，把"值没变"误判成"功能没生效"
（本轮实测产生过两次假警报：一次前端 e2e、一次独立黑盒核验）。

新增标识字段时：**两种拼写同批加**，不要只加一种；判定"某动作是否生效"必须读与本动作
同一来源的那个键，不要跨方法混读。

---

## 4B. 完整 RPC 方法全量索引（与 `protocol.ALL_RPC_METHODS` 1:1 对齐）

> 共 116 个注册方法（`agedepth.*` 与 `ensemble.*` 详见 §4A）。

| 方法名 | 说明 |
| :--- | :--- |
| `agedepth.checkREnvironment` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.exportBaconPackage` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.extractAndInspect` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.generateBaconScript` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.generateEnsemble` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.generateGeoChronRScript` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.getInspection` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.loadModelDiagram` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.runBaconModeling` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.runLocalBacon` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.syncToSamples` | 年代-深度建模家族接口（详见 §4A） |
| `agedepth.updateModel` | 年代-深度建模家族接口（详见 §4A） |
| `algorithm.applyLineRemoval` | 执行横/竖线清理并生成前景掩膜 |
| `algorithm.clearCleanupEdits` | 清空手工擦除/恢复涂抹掩膜 |
| `algorithm.degrid` | 自动去网格线（Radon/频域检测） |
| `algorithm.deleteLineGeometry` | 删除单条候选横/竖线几何 |
| `algorithm.detectColumns` | 按前景掩膜自动探测列分割边界 |
| `algorithm.detectLineCandidates` | 探测 ROI 内横/竖线候选列表 |
| `algorithm.extractHorizonConsensus` | 提取多列拐点共识采样层位 |
| `algorithm.extractTurningPoints` | 提取列拐点控制点（含 bar/symbol 中心） |
| `algorithm.setGeometryStatus` | 更新候选线状态（removed/kept） |
| `algorithm.setLineThickness` | 更新指定候选线线宽 |
| `algorithm.upsertLineGeometry` | 新增或更新手工线几何 |
| `column.add` | 新增属种列 |
| `column.calibrateXTicks` | 列级两点 X 轴刻度标定 |
| `column.clearAll` | 清空全部列数据 |
| `column.clearXTicks` | 清空列级 X 轴刻度 |
| `column.redigitizeAll` | 批量重提全部分列数据 |
| `column.remove` | 删除指定属种列 |
| `column.setControlPoints` | 批量写入列控制点（含手工点） |
| `column.update` | 更新列属性（边界/名称/axis_stroke_px/plot_type 等） |
| `component.getStatus` | 查询可选扩展组件安装状态 |
| `component.install` | 安装可选扩展组件 |
| `component.installOfflineZip` | 离线 ZIP 安装扩展组件 |
| `component.uninstall` | 卸载可选扩展组件 |
| `core.applyDepthGrid` | 应用等距深度网格 |
| `core.batchSetTaxa` | 批量设置属种名称 |
| `core.calibrateAxes` | 步骤 3 Y 轴深度/年代两点标定 |
| `core.detectColumns` | 在当前 ROI 内探测分列 |
| `core.digitize` | 对指定列执行数字化提取 |
| `core.exportData` | 统一数据导出（JSON/CSV/Excel） |
| `core.extractForeground` | 前景二值化提取（支持 otsu / binary / adaptive 与夸大模式） |
| `core.extractGridValues` | 按指定深度序列插值提取网格矩阵 |
| `core.getShadowLayer` | 获取夸大线外侧包络阴影层用于展示（详见 §4.2b） |
| `core.getStatus` | 获取会话状态摘要（含 age_depth_model） |
| `core.loadImage` | 载入图谱图像/PDF/内置样例 |
| `core.reset` | 重置整个会话到初始空状态 |
| `core.updateControlPoint` | 增删改单列控制点并重算插值曲线 |
| `ensemble.add` | 蒙特卡洛集合家族接口（详见 §4A） |
| `ensemble.list` | 蒙特卡洛集合家族接口（详见 §4A） |
| `export.bundleZip` | 导出图文完整 ZIP 包（含三表与 R 脚本） |
| `export.csv` | 导出主表 CSV 文本 |
| `export.exportLipd` | 导出 FAIR LiPD v1.3 JSON-LD 包 |
| `export.exportXlsx` | 导出多 Sheet Excel 报告 |
| `export.getReadiness` | 获取导出前就绪审计与行集摘要 |
| `export.r` | 导出 R ggplot2/rioja 绘图脚本 |
| `export.tar` | 导出多 ROI POSIX UStar TAR 数据归档 |
| `history.redo` | 后端历史栈重做 |
| `history.undo` | 后端历史栈撤销 |
| `image.detectDeskew` | 检测图像倾斜角 |
| `image.getVisualSlice` | 获取图像局部区域切片预览 |
| `image.load` | 载入图谱图像（同 core.loadImage） |
| `image.rotate` | 旋转图谱图像 |
| `image.switchPdfPage` | 切换多页 PDF 页码 |
| `initialize` | MCP 协议初始化握手 |
| `metadata.extractFromPdf` | 从 PDF 提取文献元数据 |
| `metadata.fetchByDoi` | 按 DOI 联网检索 Crossref 元数据 |
| `metadata.get` | 获取当前工程 FAIR/LiPD 元数据 |
| `metadata.parseExternalText` | 解析外部 AI/文本元数据回填 |
| `metadata.update` | 更新工程 FAIR/LiPD 元数据 |
| `naming.renameColumn` | 重命名指定列属种名称 |
| `naming.snapLabels` | 将 OCR 识别标签吸附匹配到各列 |
| `notifications/initialized` | MCP 客户端初始化完成通知 |
| `ocr.applyLabels` | 批量应用 OCR 属种识别结果 |
| `ocr.getTaxaDict` | 获取花粉/硅藻科属词典 |
| `ocr.parseTaxaText` | 解析逗号/换行分隔的属种清单文本 |
| `ocr.recognizeLabels` | 识别表头标签（支持 45° 斜体） |
| `ocr.saveCustomTaxa` | 保存用户自定义属种词典条目 |
| `ping` | MCP 协议心跳检测 |
| `plot.detectR` | 检测本地 Rscript 可用性与 rioja 包 |
| `plot.render` | 调用 Rscript 渲染高分辨率地层图 |
| `point.add` | 在指定列添加或更新单个控制点并重建曲线 |
| `point.move` | 移动单个控制点位置 |
| `point.remove` | 删除单个控制点 |
| `project.load` | 载入 `.straditize` JSON 或 `.tar` 工程归档 |
| `project.new` | 新建空白工程 |
| `project.save` | 保存工程归档（`.tar`，三表解耦） |
| `project.setName` | 设置工程名称 |
| `qa.summarize` | 执行地质 QA 审计（和门/空层/超刻度/逐行旗标） |
| `roi.create` | 新建 ROI 取数区 |
| `roi.groupCreate` | 新建 X 轴标尺组 |
| `roi.groupRemove` | 删除 X 轴标尺组 |
| `roi.groupUpdate` | 更新 X 轴标尺组属性（含 value_per_px/axis_stroke_px） |
| `roi.list` | 列出全部 ROI 及其分组 |
| `roi.remove` | 删除指定 ROI |
| `roi.setActive` | 设置当前活动 ROI |
| `roi.setPrimary` | 设置主 ROI |
| `roi.update` | 更新 ROI 边界/名称/composition |
| `samples.clear` | 清空采样层位表 |
| `samples.extractConsensus` | 从多列拐点提取共识层位并写入 samples |
| `samples.fromDepthGrid` | 按等距深度网格生成 samples |
| `samples.list` | 列出当前采样层位表（含偏差诊断） |
| `samples.pasteDepths` | 粘贴深度列表生成 samples |
| `samples.set` | 整体覆盖写入采样层位表（保留 horizon_id） |
| `shutdown` | 统一桌面模式下优雅退出后台服务 |
| `straditize.getDiagramData` | 获取前端工作区渲染所需的完整状态载荷 |
| `system.getConfig` | 读取服务端持久化配置 |
| `system.getLogInfo` | 读取结构化日志文件信息 |
| `system.logClientError` | 上报前端未捕获异常到服务端日志 |
| `system.openLogDir` | 在系统文件管理器打开日志目录 |
| `system.ping` | HTTP/JSON-RPC 存活探针 |
| `system.updateConfig` | 更新服务端持久化配置 |
| `tools/call` | MCP 工具调用入口 |
| `tools/list` | MCP 工具列表查询 |
| `webmcp.callTool` | WebMCP 内部工具调用桥 |
| `webmcp.listTools` | WebMCP 工具列表桥 |
