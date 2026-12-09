export interface PasteDepthsParseResult {
  depths: number[];
  invalidCount: number;
  duplicateCount: number;
}

const STRICT_NUMBER_RE = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/;

export function parsePasteDepthsText(raw: string): PasteDepthsParseResult {
  const tokens = raw
    .split(/[\r\n,;]+/)
    .map((token) => token.trim())
    .filter((token) => token.length > 0);

  const nums: number[] = [];
  let invalidCount = 0;

  for (const token of tokens) {
    if (!STRICT_NUMBER_RE.test(token)) {
      invalidCount += 1;
      continue;
    }
    const value = Number(token);
    if (!Number.isFinite(value)) {
      invalidCount += 1;
      continue;
    }
    nums.push(value);
  }

  const depths = Array.from(new Set(nums)).sort((a, b) => a - b);
  const duplicateCount = nums.length - depths.length;
  return { depths, invalidCount, duplicateCount };
}

export const MAX_SEQ_COUNT = 5000;

/**
 * 生成等差数列（对应 R 的 `seq(start, end, by = step)`），用于快速生成均匀采样层位。
 *
 * 自动根据 `start` 与 `end` 的大小决定步长方向，并消除二进制浮点累加尾差。
 */
export function generateNumericSequence(start: number, end: number, step: number): number[] {
  if (!Number.isFinite(start) || !Number.isFinite(end) || !Number.isFinite(step) || step === 0) {
    throw new Error('起始值、结束值必须为有效数字，且步长不能为 0');
  }
  const absStep = Math.abs(step);
  const signedStep = start <= end ? absStep : -absStep;
  const eps = absStep * 1e-9;
  const count = Math.floor((Math.abs(end - start) + eps) / absStep) + 1;
  if (count > MAX_SEQ_COUNT) {
    throw new Error(`生成数量 (${count}) 超过上限 ${MAX_SEQ_COUNT}，请调大步长`);
  }
  const out: number[] = [];
  for (let i = 0; i < count; i++) {
    const val = start + i * signedStep;
    out.push(Number(val.toFixed(8)));
  }
  return out;
}
