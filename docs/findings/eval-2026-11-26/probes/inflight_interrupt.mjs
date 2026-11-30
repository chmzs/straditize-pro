/**
 * lane-G 探针 6：在途打断矩阵（动作在飞时立刻做另一个动作）
 *
 * 四个用例，每个都同时记：三源状态（步骤条 / 面板 / 动作条）+ 后端真相 + RPC 时序。
 *   1) 连点步骤 4 两次（间隔 50ms）——同一个目标步骤被并发推进两次
 *   2) 进步骤 5（自动扫候选线在飞）立刻切 6
 *   3) 进步骤 5 立刻切 4（#146 的原始序列）
 *   4) 列改名在飞（change 已派发、RPC 未回）时立刻切 6
 *
 * 点火式：`window.__lgI = {done, cases}`。前置：19 列已载入，停任一步骤。
 */
(() => {
  window.__lgI = { done: false, cases: [], err: null };

  const orig = window.__rawFetch || window.fetch;
  if (!window.__netInstalled) {
    window.__rawFetch = window.fetch;
    window.__net = [];
    window.fetch = async function (...a) {
      let m = '';
      try {
        const u = String(a[0]);
        if (u.includes('/rpc')) m = JSON.parse(a[1].body).method;
      } catch (e) {}
      const t0 = performance.now();
      const r = await window.__rawFetch.apply(this, a);
      if (m) window.__net.push({ m, ms: +(performance.now() - t0).toFixed(0) });
      return r;
    };
    window.__netInstalled = true;
  }

  const rpc = async (method, params = {}) => {
    const t0 = performance.now();
    const r = await orig('/rpc', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: Math.floor(Math.random() * 1e9), method, params }),
    });
    const j = await r.json();
    return { ms: +(performance.now() - t0).toFixed(0), ok: !j.error, result: j.result, err: j.error?.message };
  };

  const dom = () => ({
    s: +(document.querySelector('.workflow-step-btn.active-step')?.dataset.step ?? -1),
    p: +(document.querySelector('.step-panel')?.dataset.step ?? -1),
    b: +(document.querySelector('.workflow-action-bar__step')?.textContent?.trim() ?? -1),
  });
  const click = (n) =>
    [...document.querySelectorAll('.workflow-step-btn')].find((x) => x.dataset.step === String(n)).click();
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  const truth = async () => {
    const st = await rpc('core.getStatus');
    const col0 = await rpc('column.update', { col_index: 0, updates: {} });
    return {
      cols: st.result?.columns_count,
      calibrated: st.result?.is_calibrated,
      col0: col0.result?.column?.name,
      taxaN: st.result?.taxa?.length,
    };
  };

  /** 等三源同时等于 n（或超时）。 */
  const settle = async (n, timeout = 15000) => {
    const t0 = performance.now();
    for (let i = 0; i < timeout / 20; i++) {
      const d = dom();
      if (d.s === n && d.p === n && d.b === n) return +(performance.now() - t0).toFixed(0);
      await wait(20);
    }
    return null;
  };

  const startCase = async (from) => {
    click(from);
    await settle(from);
    await wait(150);
    window.__net = [];
  };
  const endCase = async (name, extra = {}) => ({
    name,
    ...extra,
    net: window.__net.slice(),
    dom: dom(),
    truth: await truth(),
  });

  (async () => {
    // --- 1) 连点步骤 4 两次 ---
    await startCase(3);
    click(4);
    await wait(50);
    click(4);
    const t1 = await settle(4);
    window.__lgI.cases.push(await endCase('1_double-click-4', { settleMs: t1 }));

    // --- 2) 进 5 后立刻切 6 ---
    await startCase(3);
    click(5);
    await wait(20);
    click(6);
    const t2 = await settle(6);
    window.__lgI.cases.push(await endCase('2_5-then-6', { settleMs: t2 }));

    // --- 3) 进 5 后立刻切 4 ---
    await startCase(3);
    click(5);
    await wait(20);
    click(4);
    const t3 = await settle(4);
    window.__lgI.cases.push(await endCase('3_5-then-4', { settleMs: t3 }));

    // --- 4) 改名在飞时切 6 ---
    await startCase(4);
    const inp = document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]');
    const before = inp.value;
    inp.focus();
    inp.value = 'RACE_NAME';
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
    click(6);
    const t4 = await settle(6);
    await wait(1500);
    const c4 = await endCase('4_rename-inflight-then-6', {
      settleMs: t4,
      nameBefore: before,
      uiAfter: document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]')?.value,
    });
    window.__lgI.cases.push(c4);

    // 收尾：把名字改回去，避免污染后续探针
    const inp2 = document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]');
    inp2.focus();
    inp2.value = before;
    inp2.dispatchEvent(new Event('input', { bubbles: true }));
    inp2.dispatchEvent(new Event('change', { bubbles: true }));
    inp2.blur();
    await wait(1200);

    window.__lgI.done = true;
  })().catch((e) => {
    window.__lgI.done = true;
    window.__lgI.err = String((e && e.stack) || e);
  });

  return 'started';
})()
