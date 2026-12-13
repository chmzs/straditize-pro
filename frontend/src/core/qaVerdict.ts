/**
 * QA 结论的**唯一**判定入口。
 *
 * ## 为什么必须收口到一个函数
 *
 * 同一个"数据到底合不合格"的结论，界面上有两个渲染点：
 * ① 步骤 8 面板横幅 `#qa-banner`（`steps/QaPanel.ts`）；
 * ② 导出模态的「百分比总和自检」行（`ExportModal.ts`）。
 * 两处各写一套阈值，就是下一次分叉的源头：修好一处、另一处继续谎报。
 * 实测就是这样——面板横幅早已按后端 `violations_over` 判红，而导出模态那条
 * 自检行仍用前端自算的 `minSum >= 85 && maxSum <= 115`，于是同屏出现
 * 「门禁失败」与「质检达标」两个互相矛盾的结论。
 *
 * ## 判定的两条硬约束（都是"全绿陷阱"的形态）
 *
 * 1. **空集不得判通过。** 一行都没被检验时（`nChecked === 0`），"没有超标"是
 *    无信息的，不能等价于"合格"。旧实现把未初始化的哨兵 `minSum = 999999`
 *    直接拿去比较，`999999 >= 85 && 0 <= 115` 恒真，于是 0 层位质检也报"达标"，
 *    还把 `999999.0%` 当真实数值印给用户。
 * 2. **缺值不得冒充合格。** `maxSum === null` 表示"不知道"，不是 0。
 *
 * 判定只接受**已经算好的量**（谁算的由调用方负责，见下），本模块不做任何
 * 像素/表格读取，也不产生替代数据。
 */

import type {
  QaAgeDepthOutOfRange,
  QaAxisStrokeSuspect,
  QaDepthAnomaly,
  QaHorizonSummary,
  QaSummary,
} from '../types/pollen';

export type QaLevel = 'green' | 'yellow' | 'red';

export interface QaVerdictInput {
  /**
   * 总和超过 `100% + tolerance`（或 `maxSum`）的层位数。
   *
   * 面板侧来自后端 `qa.summarize().violations_over.length`（权威）：
   * 后端按同一 `tolerance` 逐层比对，前端不重算。
   */
  nOverHorizons: number;
  /** 总和低于 `minSum`（默认 90%）的非空层位数。 */
  nUnderHorizons?: number;
  /** 最大总和；`null` = 未知（不得当成 0）。 */
  maxSum: number | null;
  /** 容差（百分点），与后端 `qa.summarize` 的入参一致。 */
  tolerance: number;
  /** 总和下限（默认 90%）。 */
  minSum?: number;
  /** 总和上限（默认 105%）。 */
  maxSumThreshold?: number;
  /** 未在步骤 6 标定 X 刻度的列数（后端 `n_uncalibrated`）。 */
  nUncalibrated: number;
  /** **实际被检验**的层位数；0 表示空集，空集不得判通过。 */
  nChecked: number;
  /** 负深度层位数（深度轴 < 0）。 */
  nNegativeDepths?: number;
  /** 疑似轴粗偏小列数。 */
  nAxisStrokeSuspects?: number;
}

export interface QaVerdict {
  level: QaLevel;
  /** 一句话结论（用户看到的全部内容）。 */
  headline: string;
  /** 判定依据的量化细节；空串表示没有额外信息。 */
  detail: string;
}

/** 后端与前端共用的默认阈值（< 90% / > 105%）。 */
export const QA_DEFAULT_MIN_SUM = 90.0;
export const QA_DEFAULT_MAX_SUM = 105.0;
export const QA_DEFAULT_TOLERANCE = 5.0;

export function computeQaVerdict(input: QaVerdictInput): QaVerdict {
  const {
    nOverHorizons,
    nUnderHorizons = 0,
    maxSum,
    tolerance,
    minSum = QA_DEFAULT_MIN_SUM,
    maxSumThreshold,
    nUncalibrated,
    nChecked,
    nNegativeDepths = 0,
    nAxisStrokeSuspects = 0,
  } = input;
  const upperLimit = maxSumThreshold ?? 100 + tolerance;

  if (nChecked <= 0) {
    return {
      level: 'yellow',
      headline: '无可校验层位：没有任何分区产出可检验的层位读数，不得判通过',
      detail: '先在步骤 5/6 完成分列与刻度标定，让剖面产出可检验的层位读数。',
    };
  }

  // ② 有层位总和越限（高标或低标）：硬失败，优先于未标定报红。
  if (nOverHorizons > 0 && nUnderHorizons > 0) {
    return {
      level: 'red',
      headline: `组分总和异常报警 (${nOverHorizons} 层 > ${upperLimit}%，${nUnderHorizons} 层 < ${minSum}%)`,
      detail:
        maxSum === null
          ? `已检验 ${nChecked} 个层位`
          : `已检验 ${nChecked} 个层位，最大总和 ${maxSum}%`,
    };
  }

  if (nOverHorizons > 0) {
    return {
      level: 'red',
      headline: `组分总和超标报警 (发现 ${nOverHorizons} 个层位总和 > ${upperLimit}%)`,
      detail:
        maxSum === null
          ? `已检验 ${nChecked} 个层位`
          : `已检验 ${nChecked} 个层位，最大总和 ${maxSum}%`,
    };
  }

  if (nUnderHorizons > 0) {
    return {
      level: 'red',
      headline: `组分总和低标报警 (发现 ${nUnderHorizons} 个层位总和 < ${minSum}%)`,
      detail:
        maxSum === null
          ? `已检验 ${nChecked} 个层位`
          : `已检验 ${nChecked} 个层位，最大总和 ${maxSum}%`,
    };
  }

  // ③ 没有越限计数、但已知最大和值越限（后端未必给出逐层清单时仍要拦住）。
  if (maxSum !== null && maxSum > upperLimit) {
    return {
      level: 'red',
      headline: `最大层位总和 ${maxSum}% 超出上限 (上限 ${upperLimit}%)`,
      detail: `已检验 ${nChecked} 个层位`,
    };
  }

  // ④ 有列没标定 / 负深度 / 轴粗漏墨：读数存在已知风险，"合格"尚不成立。
  if (nUncalibrated > 0 || nNegativeDepths > 0 || nAxisStrokeSuspects > 0) {
    const reasons: string[] = [];
    if (nUncalibrated > 0) reasons.push(`${nUncalibrated} 列未标定`);
    if (nNegativeDepths > 0) reasons.push(`${nNegativeDepths} 个负深度层位`);
    if (nAxisStrokeSuspects > 0) reasons.push(`${nAxisStrokeSuspects} 列疑似轴粗偏小`);
    return {
      level: 'yellow',
      headline: `存在待核查项 (${reasons.join('，')})`,
      detail: `已检验 ${nChecked} 个层位`,
    };
  }

  return {
    level: 'green',
    headline: `地学校验门禁通过：${nChecked} 个层位的组分总和都在 ${minSum}%–${upperLimit}% 内`,
    detail: maxSum === null ? `已检验 ${nChecked} 个层位` : `已检验 ${nChecked} 个层位，最大总和 ${maxSum}%`,
  };
}

/** 结论文案里是否含"通过/达标"这类**成功断言**（供测试与调用方统一判断）。 */
export function isPassingVerdict(verdict: QaVerdict): boolean {
  return verdict.level === 'green';
}

/* ------------------------------------------------------------------ *
 * 多分区聚合：QA 必须覆盖**所有"有列"的分区**，而不是只算当前 active 分区
 * ------------------------------------------------------------------ */

/**
 * 一个分区 `qa.summarize` 的返回。这是 `types/pollen.ts::QaSummary` 的**子集**：
 * 同一份后端契约，这里只声明聚合真正用到的字段（全字段表在 `QaSummary`，
 * 渲染层用它；两份不得再各自演进出不同的必填/可选口径，见 issue #16）。
 *
 * ## 必填 vs 可选的分界线是**后端的两条 return 路径**，不是"聚合读不读"
 *
 * `straditize_core/qa.py::compute_qa_summary` 有两条出口，两者的字段集**不同**：
 *
 * - 空集提前返回（`qa.py:38-52`：无层位 / 无列都会走到）：
 *   `sum` 给了（`:47`，`max: 0.0`）、`violations_over` 给了（`:49`，`[]`）、
 *   `empty_horizons` 给了（`:46`，`[]`）、`per_column_max` 给了（`:51`，`[]`），
 *   **但 `n_uncalibrated` / `uncalibrated_columns` 没给**。
 * - 正常返回（`qa.py:141-156`）：以上全部字段都给（`:149` / `:151` / `:148` / `:153`，
 *   未标定两字段 `:154-155`）。
 *
 * 于是：
 * - `violations_over` / `sum` / `shortfall` / `per_column_max` / `empty_horizons` 等
 *   **恒存在** ⇒ 声明为必填，聚合里不得用 `?.` 兜（缺字段是契约破损，必须报错，
 *   见 `assertQaScopeContract`）。
 * - `n_uncalibrated` / `uncalibrated_columns` **空集时确实没有** ⇒ 可选，`?.` 是对的。
 *
 * `shortfall` 曾经**没被声明**，聚合靠三处内联强转
 * （`(p.summary as { shortfall?: { mean?: number } }).shortfall?.mean ?? 0`）读取。
 * 那等于给「后端没给缺额」开了一条静默通道：缺字段的分区被 `?? 0` 当成"零缺额"或
 * 被 `filter` 悄悄排除出加权，而面板照旧印出「平均缺额 x.x%」（issue #17）。
 *
 * issue #14 之前 `violations_over` / `sum` 被声明为必填、实现却全程 `?.`，
 * 类型与实现互相矛盾。选"收紧实现"而不是"放宽类型"的实测理由：一份同时缺这两个字段
 * 的 payload 在旧实现下**判绿**（`nOverHorizons = 0`、`maxSum = null` 让两条越限分支
 * 都被跳过 ⇒ 「地学校验门禁通过：6 个层位的组分总和都在 100% ± 2% 内」）——
 * 把字段改成可选等于给这条"全绿陷阱"发合法身份证。
 */
export interface QaScopeSummary {
  ratio?: number;
  /** 层位总数；后端**恒返回**（空集 `qa.py:43`，正常 `:145`）。 */
  n_horizons: number;
  /** 有读数的层位数；后端**恒返回**（空集 `qa.py:44`，正常 `:146`）。 */
  n_horizons_with_data: number;
  /** 空层位数；后端**恒返回**（空集 `qa.py:45`，正常 `:147`）。 */
  n_horizons_empty: number;
  /**
   * 超标层位清单；后端**恒返回**（空集时为 `[]`，`qa.py:49` / `:151`）。
   *
   * 与 `types/pollen.ts::QaSummary` 的同一字段**共用 `QaHorizonSummary`**
   * （`qa.py:93-99` 的条目是 `{depth, sum}`）：聚合只读 `.length`，面板
   * （`steps/QaPanel.ts:58-66`）逐条渲染 `depth` / `sum`。同一个后端字段在两处
   * 各养一份形状（这里曾写 `unknown[]`、面板靠 `as QaHorizonSummary[]` 桥接）
   * 是分叉的入口（issue #17）。
   */
  violations_over: QaHorizonSummary[];
  violations_under?: QaHorizonSummary[];
  negative_depths?: Array<{ depth: number; row_px?: number }>;
  depth_anomalies?: QaDepthAnomaly[];
  agedepth_out_of_range?: QaAgeDepthOutOfRange[];
  axis_stroke_suspects?: QaAxisStrokeSuspect[];
  zero_only_columns?: Array<{ name: string; col_index: number }>;
  duplicate_column_names?: Array<{ name: string; count: number; col_indices: number[] }>;
  suspect_summary_columns?: Array<{ name: string; col_index: number }>;
  min_sum?: number;
  max_sum?: number;
  flags?: QaSummary['flags'];
  /** 空层位清单；后端**恒返回**（空集时为 `[]`，`qa.py:46` / `:148`）。 */
  empty_horizons: { depth: number | null; reason?: string }[];
  /** 各列峰值与声明刻度；后端**恒返回**（空集时为 `[]`，`qa.py:51` / `:153`）。 */
  per_column_max: {
    name: string;
    peak: number | null;
    declared_max: number;
    over: boolean;
    calibrated?: boolean;
  }[];
  /** 总和统计；后端**恒返回**，空集时 `max` 为 `0.0`（`qa.py:47` / `:149`）。 */
  sum: { max: number };
  /**
   * 缺额统计（每层 `100 - sum`）；后端**恒返回**（空集 `qa.py:50`，正常 `:152`）。
   *
   * 聚合按 `n_horizons_with_data` 加权只读 `mean`（与 `sum.max` 同一窄声明风格）。
   * 曾未声明、靠内联强转 + `?? 0` 读取，见本接口上方注释（issue #17）。
   */
  shortfall: { mean: number };
  /** 未标定列数；**仅正常返回路径给**（`qa.py:154`），空集提前返回没有 ⇒ 可选。 */
  n_uncalibrated?: number;
  /** 未标定列名；**仅正常返回路径给**（`qa.py:155`），空集提前返回没有 ⇒ 可选。 */
  uncalibrated_columns?: string[];
}

export interface QaScopePart {
  roiId: string;
  roiName: string;
  columnCount: number;
  summary: QaScopeSummary;
}

export interface QaScopeSkip {
  roiId: string;
  roiName: string;
}

export interface QaAggregate {
  level: QaLevel;
  headline: string;
  detail: string;
  /** 「已校验 2 个分区（dirty, clean）」 */
  scopeLabel: string;
  /** 「跳过 1 个无列分区（empty）」；没有跳过时为空串 */
  skippedLabel: string;
  nChecked: number;
  nHorizons: number;
  nHorizonsEmpty: number;
  nOverHorizons: number;
  nUnderHorizons: number;
  nNegativeDepths: number;
  nAxisStrokeSuspects: number;
  maxSum: number | null;
  /** 各分区"非空层位平均缺额"的加权平均（按被检层位数加权）；无数据时为 null。 */
  shortfallMean: number | null;
  nUncalibrated: number;
  parts: QaScopePart[];
  skipped: QaScopeSkip[];
}

function scopeNames(parts: { roiName: string }[]): string {
  return parts.map((p) => p.roiName).join(', ');
}

/**
 * 后端**两条 return 路径都给**的层位计数（空集 `qa.py:43-45`，正常 `:145-147`）。
 *
 * 抽成一张表是为了让 `assertQaScopeContract` 的报错文案与字段名一一对应，
 * 新增同类字段时只改这一处，不会漏掉某个 reduce 里的 `?? 0`（issue #16）。
 */
const QA_COUNT_FIELDS = ['n_horizons', 'n_horizons_with_data', 'n_horizons_empty'] as const;

/**
 * 后端**两条 return 路径都给**、且聚合直接当数值参与计算的**嵌套单值**字段：
 *
 * - `sum.max` —— 空集 `qa.py:47`（`max: 0.0`）、正常 `:149`；
 * - `shortfall.mean` —— 空集 `qa.py:50`、正常 `:152`。
 *
 * 与 `QA_COUNT_FIELDS` 同一写法（一张表 + 一个循环），报错文案里的字段路径与被读的
 * 位置一一对应；新增同类字段只改这一处，不会留某处 `?.` 没被覆盖（issue #17）。
 *
 * 读的是 `qa.summarize` 的 HTTP 响应体（未经 tsc 校验的 JSON），所以走
 * `readJsonPath` 而不是直接属性访问：缺 `sum` 对象时要报出**具名契约错误**，
 * 而不是 `Cannot read properties of undefined` 这种看不出字段名的 TypeError。
 */
const QA_SCALAR_FIELDS = ['sum.max', 'shortfall.mean'] as const;

/** 按 `a.b` 路径读未受检 JSON；任何一层不是对象就返回 `undefined`。 */
function readJsonPath(root: unknown, path: string): unknown {
  return path.split('.').reduce<unknown>((node, key) => {
    if (node === null || typeof node !== 'object') return undefined;
    return (node as Record<string, unknown>)[key];
  }, root);
}

/**
 * 后端契约核查：`qa.summarize` 的返回一旦缺少聚合要读的字段，就在这里变成
 * **点名该字段与该分区**的异常，而不是让 `?.` 兜成 0 / null。
 *
 * 为什么必须报错而不是兜底：缺 `violations_over` ⇒ `nOverHorizons = 0`，
 * 缺 `sum` ⇒ `maxSum = null`，两条越限分支（②③）双双被跳过，于是**判绿** ——
 * 实测旧实现拿到这样的 payload 会输出「地学校验门禁通过：6 个层位的组分总和都在
 * 100% ± 2% 内」。契约破损冒充"合格"是本模块存在的理由的反面（issue #14）。
 *
 * `empty_horizons` / `per_column_max` 聚合本身不读，但同样在这里校验：校验点必须落在
 * **HTTP 响应体进入前端的这个唯一入口**上。它们是下游 `steps/QaPanel` 渲染异常清单与
 * 列峰值表的输入（同一批对象原样传下去），缺失时面板会说「未发现空层位」/
 * 「暂无列刻度信息」—— 把"后端没给"说成"确实没有"。与其让每个渲染分支各写一次
 * `?? []` 永远不报错，不如在这里一次性炸掉（issue #16）。
 */
function assertQaScopeContract(part: QaScopePart): void {
  const who = part.roiName || part.roiId;
  const summary: QaScopeSummary | undefined = part.summary;
  if (!summary || typeof summary !== 'object') {
    throw new Error(`qa.summarize 未返回汇总对象（违反契约）：分区 ${who}`);
  }
  if (!Array.isArray(summary.violations_over)) {
    throw new Error(`qa.summarize 返回缺少 summary.violations_over（违反契约）：分区 ${who}`);
  }
  if (!Array.isArray(summary.empty_horizons)) {
    throw new Error(`qa.summarize 返回缺少 summary.empty_horizons（违反契约）：分区 ${who}`);
  }
  if (!Array.isArray(summary.per_column_max)) {
    throw new Error(`qa.summarize 返回缺少 summary.per_column_max（违反契约）：分区 ${who}`);
  }
  for (const path of QA_SCALAR_FIELDS) {
    if (typeof readJsonPath(summary, path) !== 'number') {
      throw new Error(`qa.summarize 返回缺少 summary.${path}（违反契约）：分区 ${who}`);
    }
  }
  for (const field of QA_COUNT_FIELDS) {
    if (typeof summary[field] !== 'number') {
      throw new Error(`qa.summarize 返回缺少 summary.${field}（违反契约）：分区 ${who}`);
    }
  }
  /*
   * `violations_over` 的**逐条**形状：聚合只读 `.length`，但面板逐条渲染
   * `depth` / `sum`（`steps/QaPanel.ts:58-66`）。只查"是不是数组"时，一条缺 `sum`
   * 的记录会让面板印出 `Σ = undefined%` 而聚合计数照旧正常——两层都看不出问题。
   * 所以缺键必须点名字段**与索引**（两端都给 `depth` / `sum`，见 `qa.py:93-99`）。
   */
  summary.violations_over.forEach((entry: unknown, i: number) => {
    for (const key of ['depth', 'sum'] as const) {
      if (entry === null || typeof entry !== 'object' || !(key in entry)) {
        throw new Error(
          `qa.summarize 返回的 summary.violations_over[${i}] 缺少 ${key}（违反契约）：分区 ${who}`
        );
      }
    }
  });
}

/**
 * 把"每个有列分区各自的 QA 汇总"合并成**一个**结论。
 *
 * 三条规则（横幅与导出模态自检共用，不许再各写一份）：
 *
 * 1. **任一分区超标 > 0 ⇒ 红。** 曾经只对 active 分区算，于是"选中哪个分区"
 *    决定门禁结论：把 active 从脏分区切到干净分区，同一份数据从红变绿，而脏分区
 *    的 788 个超标层位一颗都没算。
 * 2. **空集（所有分区都没层位）⇒ 不得判通过**，交 `computeQaVerdict` 的黄条。
 * 3. 全部合格 ⇒ 绿。
 *
 * 先过 `assertQaScopeContract`：缺字段是契约破损，抛错，绝不按 0 / null 兜成"合格"。
 *
 * 范围必须写进结论文案：用户看到的"通过"必须能对应到"校验了哪几个分区"。
 */
export function aggregateQaScope(
  parts: QaScopePart[],
  skipped: QaScopeSkip[],
  tolerance: number,
  minSum: number = QA_DEFAULT_MIN_SUM,
  maxSumThreshold?: number
): QaAggregate {
  parts.forEach(assertQaScopeContract);

  const nChecked = parts.reduce((sum, p) => sum + p.summary.n_horizons_with_data, 0);
  const nHorizons = parts.reduce((sum, p) => sum + p.summary.n_horizons, 0);
  const nHorizonsEmpty = parts.reduce((sum, p) => sum + p.summary.n_horizons_empty, 0);
  const nOverHorizons = parts.reduce((sum, p) => sum + p.summary.violations_over.length, 0);
  const nUnderHorizons = parts.reduce(
    (sum, p) => sum + (p.summary.violations_under?.length ?? 0),
    0
  );
  const nNegativeDepths = parts.reduce(
    (sum, p) => sum + (p.summary.negative_depths?.length ?? 0),
    0
  );
  const nAxisStrokeSuspects = parts.reduce(
    (sum, p) => sum + (p.summary.axis_stroke_suspects?.length ?? 0),
    0
  );
  /* `n_uncalibrated` / `uncalibrated_columns` 是**唯二**允许可选的字段：
     空集提前返回（`qa.py:39-52`）确实不给它们。 */
  const nUncalibrated = parts.reduce(
    (sum, p) =>
      sum + (p.summary.n_uncalibrated ?? p.summary.uncalibrated_columns?.length ?? 0),
    0
  );

  const maxes = parts
    .map((p) => p.summary.sum.max)
    .filter((v): v is number => typeof v === 'number' && Number.isFinite(v));
  const maxSum = maxes.length > 0 ? Math.max(...maxes) : null;

  /* `shortfall.mean` 是必填（空集 `qa.py:50`、正常 `:152` 都给），
     所以这里既不 `?.` 也不 `?? 0`：缺字段在 `assertQaScopeContract` 就已抛错。
     加权口径不变 —— 按各分区**被检层位数**加权，无被检层位的分区不参与。 */
  const weighted = parts.filter((p) => p.summary.n_horizons_with_data > 0);
  const weightedTotal = weighted.reduce((s, p) => s + p.summary.n_horizons_with_data, 0);
  const shortfallMean =
    weightedTotal > 0
      ? weighted.reduce(
          (s, p) => s + p.summary.shortfall.mean * p.summary.n_horizons_with_data,
          0
        ) / weightedTotal
      : null;

  const verdict = computeQaVerdict({
    nOverHorizons,
    nUnderHorizons,
    maxSum,
    tolerance,
    minSum,
    maxSumThreshold,
    nUncalibrated,
    nChecked,
    nNegativeDepths,
    nAxisStrokeSuspects,
  });

  const scopeLabel =
    parts.length === 0
      ? '没有可校验的分区（所有分区都没有列）'
      : `已校验 ${parts.length} 个分区（${scopeNames(parts)}）`;
  const skippedLabel =
    skipped.length === 0 ? '' : `跳过 ${skipped.length} 个无列分区（${scopeNames(skipped)}）`;

  return {
    level: verdict.level,
    headline: verdict.headline,
    detail: verdict.detail,
    scopeLabel,
    skippedLabel,
    nChecked,
    nHorizons,
    nHorizonsEmpty,
    nOverHorizons,
    nUnderHorizons,
    nNegativeDepths,
    nAxisStrokeSuspects,
    maxSum,
    shortfallMean,
    nUncalibrated,
    parts,
    skipped,
  };
}

/** 横幅/自检行显示的唯一文案：结论 + 范围（+ 跳过的分区）。 */
export function aggregateHeadline(agg: QaAggregate): string {
  return [agg.headline, agg.scopeLabel, agg.skippedLabel].filter(Boolean).join(' ｜ ');
}
