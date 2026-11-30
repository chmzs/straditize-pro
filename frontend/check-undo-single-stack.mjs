#!/usr/bin/env node
/**
 * 静态门禁（#194 / #256）：
 * 1. 禁止同一文件/handler 内同时出现 `recordControlPointsBeforeEdit` 与 `history.push`（防双推）；
 * 2. 主画布与桥接层（AgeDepthCanvas.ts / HistoryManager.ts 之外）禁止再调用 `history.push`；
 * 3. Step 7 / 样本层位写后端调用点（`samples.*`、`agedepth.syncToSamples`）必须出现在
 *    `undoStack.push` / `pushSamplesUndo` 邻域，或已在 `NON_UNDOABLE` 登记表中。
 */
import fs from 'node:fs';
import path from 'node:path';

const srcRoot = path.resolve(import.meta.dirname, 'src');
const violations = [];

const undoActionsPath = path.join(srcRoot, 'core/undoActions.ts');
const undoActionsText = fs.readFileSync(undoActionsPath, 'utf8');
const nonUndoableMatch = undoActionsText.match(/export const NON_UNDOABLE\s*=\s*\[([\s\S]*?)\]\s*as const/);
const nonUndoableSet = new Set(
  nonUndoableMatch
    ? Array.from(nonUndoableMatch[1].matchAll(/['"]([^'"]+)['"]/g), (m) => m[1])
    : []
);

const TRACKED_SAMPLE_WRITE_RPCS = new Set([
  'samples.set',
  'samples.fromDepthGrid',
  'samples.pasteDepths',
  'samples.extractConsensus',
  'samples.clear',
  'agedepth.syncToSamples',
]);

function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walk(full);
    } else if (entry.name.endsWith('.ts')) {
      const rel = path.relative(srcRoot, full).replace(/\\/g, '/');
      const text = fs.readFileSync(full, 'utf8');
      if (rel !== 'core/HistoryManager.ts' && rel !== 'components/agedepth/AgeDepthCanvas.ts') {
        const hasRecord = /\brecordControlPointsBeforeEdit\b/.test(text);
        const hasHistoryPush = /\bhistory\.push\s*\(/.test(text);
        if (hasRecord && hasHistoryPush) {
          violations.push(`${rel}: 同时出现 recordControlPointsBeforeEdit 与 history.push（双推违禁）`);
        } else if (hasHistoryPush) {
          violations.push(`${rel}: 存在遗留 history.push 调用（主画布应统一走 undoStack）`);
        }
      }
      if (rel === 'services/RpcClient.ts' || rel === 'types/rpc.ts' || rel === 'core/undoRuntime.ts') {
        continue;
      }
      const lines = text.split(/\r?\n/);
      const callPat = /\bcall(?:<[^>]*>)?\(\s*['"]([^'"]+)['"]/g;
      for (let i = 0; i < lines.length; i++) {
        for (const m of lines[i].matchAll(callPat)) {
          const method = m[1];
          if (!TRACKED_SAMPLE_WRITE_RPCS.has(method) || nonUndoableSet.has(method)) {
            continue;
          }
          const lo = Math.max(0, i - 50);
          const hi = Math.min(lines.length, i + 51);
          const neighborhood = lines.slice(lo, hi).join('\n');
          if (!/\b(?:undoStack\.push|pushSamplesUndo)\s*\(/.test(neighborhood)) {
            violations.push(
              `${rel}:${i + 1}: 写后端调用 '${method}' 既未在 undoStack.push/pushSamplesUndo 邻域，也未列入 NON_UNDOABLE`
            );
          }
        }
      }
    }
  }
}

walk(srcRoot);

if (violations.length > 0) {
  console.error('✘ 撤销单栈门禁失败：\n  - ' + violations.join('\n  - '));
  process.exit(1);
}
console.log('✔ 撤销单栈门禁通过：无双推、无主画布 history.push 残留、样本写后端点均已登记');
