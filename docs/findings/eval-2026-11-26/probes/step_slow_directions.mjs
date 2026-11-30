/**
 * lane-G 探针 2：慢方向对 4 的 RPC 级归因（fetch 包装计时）
 *
 * 针对探针 1 里 7 个「进入步骤 4」方向 8.1–9.3s 的耗时：逐步记录
 *   - 三源（步骤条 / 面板 / 动作条）到位时刻；
 *   - 期间全部 `/rpc` 调用及其耗时（页面侧包装 window.fetch）。
 *
 * 点火式：结果落 `window.__lgM2 = {done, rows}`。
 * 前置：工程已载入（19 列），页面停任一步骤。
 */
(() => {
  window.__lgM2 = { done: false, rows: null, err: null };

  const orig = window.fetch;
  if (!window.__netInstalled) {
    window.__net = [];
    window.fetch = async function (...args) {
      const t0 = performance.now();
      let method = '';
      try {
        const url = String(args[0]);
        if (url.includes('/rpc')) method = JSON.parse(args[1].body).method;
      } catch (e) {}
      const r = await orig.apply(this, args);
      if (method) window.__net.push({ method, ms: +(performance.now() - t0).toFixed(0) });
      return r;
    };
    window.__netInstalled = true;
  }

  const dom = () => ({
    s: +(document.querySelector('.workflow-step-btn.active-step')?.dataset.step ?? -1),
    p: +(document.querySelector('.step-panel')?.dataset.step ?? -1),
    b: +(document.querySelector('.workflow-action-bar__step')?.textContent?.trim() ?? -1),
  });
  const click = (n) =>
    [...document.querySelectorAll('.workflow-step-btn')].find((x) => x.dataset.step === String(n)).click();
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const settleTo = async (target, timeout = 15000) => {
    const t0 = performance.now();
    for (let i = 0; i < timeout / 20; i++) {
      const d = dom();
      if (d.s === target && d.p === target && d.b === target) return +(performance.now() - t0).toFixed(0);
      await wait(20);
    }
    return null;
  };

  (async () => {
    const PAIRS = [
      [1, 4], [2, 4], [3, 4], [5, 4], [6, 4], [7, 4], [8, 4],
      [4, 3], [6, 5], [7, 3], [4, 5], [1, 7],
    ];
    const rows = [];
    for (const [from, to] of PAIRS) {
      click(from);
      const setAt = await settleTo(from);
      await wait(120);
      window.__net = [];
      const t0 = performance.now();
      const tl = { s: null, p: null, b: null };
      click(to);
      let all = null;
      for (let i = 0; i < 800; i++) {
        const d = dom();
        const t = +(performance.now() - t0).toFixed(0);
        if (tl.s === null && d.s === to) tl.s = t;
        if (tl.p === null && d.p === to) tl.p = t;
        if (tl.b === null && d.b === to) tl.b = t;
        if (d.s === to && d.p === to && d.b === to) { all = t; break; }
        await wait(20);
      }
      rows.push({
        from, to, setAt, total: all,
        at: tl,
        lag: all === null ? null : all - Math.min(tl.s ?? all, tl.p ?? all, tl.b ?? all),
        net: window.__net.slice(),
        final: dom(),
      });
      await wait(80);
    }
    window.__lgM2 = { done: true, rows, err: null };
  })().catch((e) => {
    window.__lgM2 = { done: true, rows: null, err: String((e && e.stack) || e) };
  });

  return 'started';
})()
