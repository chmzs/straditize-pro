/**
 * lane-G 探针 1：步骤往返组合矩阵（8×8 全序对 56 个方向）
 *
 * 目的：量化「点一下步骤后，三处状态（步骤条 / 面板 / 动作条）何时到位、是否分裂」。
 * 第 1 轮只有「3→4 慢 850ms」「5→4 卡 6–10s」两条零散观测，缺结构性全表。
 *
 * ## 这条探针是本文件的**页面侧脚本**，不是 node 脚本
 * 由 `probes/run_step_matrix.mjs`（ego-browser nodejs 侧）读出本文件正文并 `page.evaluate`。
 * 也可手工注入：`ego_js` 的 expression 直接传本文件全文（本文件整体是一个表达式）。
 *
 * ## 三源定义（每条断言都取三处）
 *   s = 步骤条 `button.workflow-step-btn.active-step` 的 `data-step`
 *   p = 步骤面板 `.step-panel` 的 `data-step`（面板是逐步骤挂载的，缺省 = -1）
 *   b = 动作条 `.workflow-action-bar__step` 文本
 * 后端真相另取 `core.getStatus`（列数/标定/图像），用于判「切步骤有没有动数据」。
 *
 * 判据：
 *   lag      = 三源最晚到位时刻 - 最早到位时刻（0 = 同时到位，无分裂）
 *   timedOut = 12s 内三源未同时等于目标步骤（真分裂，需人工复核）
 *
 * 前置：已导入 Zhou2024QSR 工程（19 列），停任一步骤。
 *
 * ## 为什么是"点火 + 轮询"而不是直接返回结果
 * 整轮 56 个方向要跑 2–5 分钟，超过 `page.evaluate` 的单次等待上限（实测约 30s，
 * 超时后 evaluate 静默返回 null）。所以本表达式只**点火**并立刻返回 `'started'`，
 * 结果落在 `window.__lgMatrix = {done, out, err}`，由运行器轮询。
 */
(() => {
  window.__lgMatrix = { done: false, out: null, err: null };
  (async () => {
  const TIMEOUT = 12000;
  const stepBtn = (n) =>
    [...document.querySelectorAll('.workflow-step-btn')].find(
      (b) => b.dataset.step === String(n)
    ) || null;

  const dom = () => ({
    s: +(document.querySelector('.workflow-step-btn.active-step')?.dataset.step ?? -1),
    p: +(document.querySelector('.step-panel')?.dataset.step ?? -1),
    b: +(document.querySelector('.workflow-action-bar__step')?.textContent?.trim() ?? -1),
  });

  const rpc = async (method, params = {}) => {
    const t0 = performance.now();
    const r = await fetch('/rpc', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: Math.floor(Math.random() * 1e9), method, params }),
    });
    const j = await r.json();
    return { ms: +(performance.now() - t0).toFixed(0), ok: !j.error, result: j.result, err: j.error?.message };
  };

  /** 等到三源同时等于 target，记录各源单独到位时刻。 */
  const settle = (target) =>
    new Promise((res) => {
      const t0 = performance.now();
      const rec = { s: null, p: null, b: null, allAt: null };
      const tick = () => {
        const d = dom();
        const t = +(performance.now() - t0).toFixed(0);
        for (const k of ['s', 'p', 'b']) if (rec[k] === null && d[k] === target) rec[k] = t;
        if (rec.allAt === null && d.s === target && d.p === target && d.b === target) {
          rec.allAt = t;
        }
        if (rec.allAt !== null || t > TIMEOUT) {
          rec.final = d;
          rec.timedOut = rec.allAt === null;
          rec.lag = rec.allAt === null ? null : Math.max(rec.s, rec.p, rec.b) - Math.min(rec.s, rec.p, rec.b);
          res(rec);
          return;
        }
        setTimeout(tick, 25);
      };
      tick();
    });

  const clickStep = (n) => {
    const b = stepBtn(n);
    if (!b) throw new Error(`步骤按钮 ${n} 不存在`);
    b.click();
  };

  const cols = async () => {
    const r = await rpc('core.getStatus');
    return r.result ? r.result.columns_count : null;
  };

  const out = { startedAt: new Date().toISOString(), port: location.port, colsBefore: await cols(), cells: [], notes: [] };

  for (let from = 1; from <= 8; from++) {
    for (let to = 1; to <= 8; to++) {
      if (from === to) continue;
      // --- 置位到 from（多给一次重试：上一次进入步骤 5 的自动扫线可能还在飞） ---
      let pre = dom();
      if (pre.s !== from || pre.p !== from || pre.b !== from) {
        clickStep(from);
        const st = await settle(from);
        if (st.timedOut) {
          out.notes.push(`置位失败 ${from}（来自 ${JSON.stringify(dom())}）`);
        }
      }
      const colsA = await cols();
      // --- 测量 from → to ---
      const t0 = performance.now();
      clickStep(to);
      const r = await settle(to);
      const total = +(performance.now() - t0).toFixed(0);
      const colsB = await cols();
      out.cells.push({
        from,
        to,
        total,
        lag: r.lag,
        timedOut: r.timedOut,
        at: { s: r.s, p: r.p, b: r.b },
        final: r.final,
        cols: [colsA, colsB],
      });
      await new Promise((res) => setTimeout(res, 60));
    }
  }

  // 汇总
  const cells = out.cells;
  out.summary = {
    n: cells.length,
    timedOut: cells.filter((c) => c.timedOut).length,
    split: cells.filter((c) => c.lag !== null && c.lag > 0).length,
    sameTick: cells.filter((c) => c.lag === 0).length,
    maxTotal: cells.reduce((a, c) => (c.total > a.total ? c : a), cells[0]),
    colsDrift: cells.filter((c) => c.cols[0] !== c.cols[1]).map((c) => `${c.from}->${c.to}:${c.cols.join('→')}`),
  };
  return out;
  })()
    .then((o) => { window.__lgMatrix = { done: true, out: o, err: null }; })
    .catch((e) => { window.__lgMatrix = { done: true, out: null, err: String((e && e.stack) || e) }; });
  return 'started';
})()
