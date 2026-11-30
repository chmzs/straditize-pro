/**
 * 探针运行器（ego-browser nodejs 侧）。
 *
 * 用法（DSH 内）：
 *   ego_cli(script = 本文件全文, tab = <你的标签 targetId>)
 * 或拿到 ego-browser CLI 时：
 *   ego-browser nodejs --space default < probes/run_step_matrix.mjs
 *
 * 它做的事：把 `step_matrix.mjs` 的正文（一个页面侧表达式）读出来丢进 page.evaluate。
 * 之所以这么绕：ego 的 `page` 门面没有 fs，而页面侧脚本又要能被单步复跑，
 * 所以把「大段页面逻辑」留在 .mjs 正文里，运行器只负责读文件。
 */
const fs = await import('node:fs');
const path = await import('node:path');

const REL = 'docs/findings/eval-2026-11-26/probes/step_matrix.mjs';
const PROBE = process.env.LG_PROBE || REL;
// ego 运行时的 cwd 是用户家目录，不是仓库根；按候选根逐个试。
const ROOTS = ['E:/software_dev/straditize', 'e:/software_dev/straditize', process.cwd()];
let abs = path.isAbsolute(PROBE) ? PROBE : '';
if (!abs) {
  for (const r of ROOTS) {
    const c = path.join(r, PROBE);
    if (fs.existsSync(c)) { abs = c; break; }
  }
}
if (!abs) throw new Error(`找不到探针文件 ${PROBE}（候选根：${ROOTS.join(', ')}）`);
const src = fs.readFileSync(abs, 'utf8');
const out = await page.evaluate(src);

const stamp = new Date().toISOString().replace(/[:.]/g, '-');
const outFile = path.join(path.dirname(abs), `step_matrix-${stamp}.json`);
fs.writeFileSync(outFile, JSON.stringify(out, null, 1));
fs.writeFileSync(
  path.join(path.dirname(abs), 'step_matrix-latest.json'),
  JSON.stringify(out, null, 1)
);
console.log('@@DSH_RESULT@@' + JSON.stringify({ outFile, summary: out.summary, cells: out.cells.length, notes: out.notes }));
