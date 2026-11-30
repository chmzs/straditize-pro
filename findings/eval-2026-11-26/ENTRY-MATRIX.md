# 约束 × 入口 矩阵（2026-12-01）

> 用途：本仓的多数缺陷不是"某个函数写错了"，而是**同一条约束有多个入口/多条路径，只在一处实现**。
> 修 bug 前先查本表对应行，确认要改的是"入口"还是"公共校验"，避免继续逐个补。
>
> 纪律：本表只收**实测过**的行。每行必须能指向一个可复跑探针或 issue 评论。未验证的想法写在"待验"节。

## 一、已验证的约束矩阵

| # | 约束（唯一真源） | 入口清单 | 守 | 不守 | issue | 判据探针 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| C1 | **列名在有效区内唯一** | `naming.renameColumn` / `ocr.applyLabels` / `core.batchSetTaxa` | renameColumn（−32002 拒绝） | applyLabels、batchSetTaxa（都接受 `["Dup","Dup"]`） | #265 | `hunt-r13.py` C 项 + 评论 |
| C2 | **掩膜变更 → 读数必须跟随** | `algorithm.applyLineRemoval` / `algorithm.degrid` / `algorithm.setLineThickness` | apply_line_removal（写 `_points_invalidated`）；setLineThickness（重算，15/29 行变） | **degrid**（0/29 行变，只 `_record_history`） | #264 | `hunt-r12.py` A 项 |
| C3 | **导出前校验 X 标度**（全列未标定 → −32003） | `_ensure_export_column_points`（判"有点"）/ `_assert_export_column_scale`（判"有标度"） | 前者全通道生效 | 后者只在 `_export_dataset_frame`，五通道都绕过 | #255 | 手测五通道（issue 内附表） |
| C4 | **写后端 → 必须有撤销登记或 `NON_UNDOABLE`** | 17 个真实调用点（画布/桥接/面板） | 9 处（`makeValueUndo` 等） | 8 处（`samples.*` 5 处 + `agedepth.syncToSamples` 等） | #256 | 静态审计 + UI 实测（`grid-samples` depth 仍 0） |
| C5 | **写后端 → `session_epoch` 递增** | 23 个写方法 | **23/23 全守** | — | — | `hunt-r6.py` |
| C6 | **写样本 → `samples_epoch` 递增** | `samples.set/pasteDepths/fromDepthGrid/extractConsensus/clear` | **5/5 全守** | — | — | 手测（r5 轮） |
| C7 | **`horizon_id` 是稳定主键** | `samples.set`（重排+重编）/ `syncToSamples`（下标 join） | — | **两处都不守** | #267（根因）、#260（表象） | 手测（乱序入参 → ID 全变） |
| C8 | **存/取往返保真** | `project.save` / `project.load` | 列几何、ROI、样本、标定、点集 | **倍率**（列级 5 → 载入成组级 5，同组另一列读数 ÷5） | #261 | `hunt-r9.py`（当前 FAIL 1 字段） |
| C9 | **倍率单真源（组级）** | 写入（`column.update` 可写列级）/ 读取（列级 > 组级）/ 载入（迁移提组级） | — | **三者口径不一致** | #261 | 同上 |
| C10 | **`plot_type` 生效** | 预览 `plotting.py`（守）/ 导出脚本 `export_docs.py`（硬编码 `plot.poly+plot.line`）/ 组级写入（`col.pop("plot_type")` 删列级） | 预览 | 导出脚本 + 组级写入 | #263 | `hunt-r11.py` B1/C 项 |
| C11 | **词表解析正确** | `ocr.parseTaxaText` | — | 逗号分隔两词被**拼成一条**（zh=Pinus / latin=Betula）；重复名不去重 | #265 | `hunt-r13.py` B 项 |
| C13 | **QA 聚合与导出同源**（同一行集、同一列集） | `qa.summarize` 的行值（已同源） | **列集不同源**：未标定列在导出是 `NA`、在 QA 有读数并计入 `sum`/`empty` | #272 | `hunt-r18.py` |
| C14 | **标签↔列配对可回溯** | `naming.snapLabels` | **`assigned` 以 `label.id` 为键**；缺 id 时多条塌成 1 条仍报 `matched:true` | #273 | 手测（3 标签 → 1 条映射） |
| C12 | **状态可观测**（模型是否存在） | `getDiagramData` / `core.getStatus` / `export.getReadiness` | — | **三处都无模型字段**，只有 `project.save/load` 返回里有 | #266 | `hunt-r14.py` C 项（标 BLOCKED） |

## 二、已验证"干净"的点（改动时别弄坏）

| 检查 | 结论 | 探针 |
| :--- | :--- | :--- |
| 三导出通道逐格一致 | `export.csv` == `tar/data.csv` == LiPD `data/R1.csv`（含 5× 夸大列） | `hunt-r10.py` |
| 批量与单列数字化等价 | `column.redigitizeAll` 与逐列 `digitize` 0/29 行差 | 手测 |
| 清理幂等 | 同强度二次 `degrid` 读数 diff = 0 | `hunt-r12.py` C |
| 锚点窗口局部性 | 改 1 个锚点：仅 49/807 行变，窗口外 0 行 | `hunt-r5b.py` |
| 区间长度校验（模型侧） | `updateModel` 报 `-32602 age_lower count (2) does not match depths (3)` | `hunt-r14.py` D |
| 样本区间落库/清空/幂等 | 传入区间原样落库；不传时旧值清空；连调两次逐字段相等 | `hunt-r8.py` |
| 灰度边缘半格 | +0.5px 未重复加（s1 `|abs|max=0.0264` ≈ 0.08px） | `drive_synth.py` |
| 深度网格 vs 导出 | `applyDepthGrid` + `extractGridValues` 与 `export.csv` 在"depth 与 row_px 自洽"时**逐格相等**；网格取值与样本行集无关 | `hunt-r16.py`（3/3 PASS） |
| 四个联动入口 | `clearXTicks` → 读数变 `NA`；删中间列 → 其余列读数与点集不错位；`core.reset` → columns/samples/taxa 全清；改 Y 标定 → 百分比不变、录入 depth 不变 | `hunt-r17.py`（4/4 PASS） |
| 导出 R 脚本可执行 | `Rscript plot.R` rc=0，生成 `stratigraphic_diagram.svg` | 手测 |
| QA 旗标口径 | `FLAG_AXIS_BLIND`（空行 span 为负 → 归 empty；轴粗≥10 → `zero_point_suspect` 跳过）、`FLAG_EXAGG_RATIO`（单层列整列 skipped）均与文档一致 | 手测 |
| 工程包 `data.csv` | 与 `export.csv` 同行集（29=29），`plot_strat.R` 读的正是它 | 手测（附注：`data_csv_placeholder=True` 的触发阈值**未查清**，列观察项） |
| `export.exportXlsx` 结构 | sheet = `[meta_info, R1, readme]`；数据表 `R1` 列集与 `export.csv` 一致、5 行逐格相等；sheet 名不暴露内部 `roi_*` id | `hunt-r15.py`（PASS） |
| LiPD 包结构 | 5 条目：`bagit.txt`（BagIt 0.97）+ `manifest-md5.txt` + `tagmanifest-md5.txt` + `data/R1.csv` + `data/*.jsonld`（JSON-LD 元数据） | 手测（**字段完整性未逐项核对**，列待验） |

## 三、待验（有怀疑但没实测，**不要当结论用**）

| 怀疑 | 怎么验 |
| :--- | :--- |
| ~~`core.extractGridValues` / `applyDepthGrid`~~ | 已验（见"已验证干净"）：自洽 fixture 下与导出逐格相等 |
| `export.exportXlsx` 的 sheet 结构（多表/空表/列集） | 解 xlsx，比对 sheet 名与列集 == `export.csv` |
| LiPD 元数据**字段**完整性（JSON-LD 里 datasetName / geo / pub / 变量定义是否齐） | 解 `data/*.jsonld`，与 LiPD 1.3/2.0 规范逐字段比对 |
| `data_csv_placeholder` 的触发条件 | 扫 samples 数量 × 列点数量矩阵，找 True 的边界 |

## 四、给修 bug 的人：三条操作建议

1. **先定位约束，再看入口数量**：本表里每条"不守"都不是孤例，修的时候一并收敛到公共校验（例如列名唯一 → `_assert_unique_column_name`；掩膜变更 → 单一 `invalidate_columns_after_mask_change`）。
2. **不要改断言去适配现状**：#255/#261/#264 都能靠"改测试期望"变绿，但那是把错误固化。
3. **每修一条，把对应探针的 FAIL 变 PASS，并确认同族其它行没被带红**（探针清单见各 issue 的"复跑"节）。
