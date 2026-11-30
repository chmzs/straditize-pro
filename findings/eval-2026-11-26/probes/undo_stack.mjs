/**
 * lane-G 探针 3：撤销栈容量与语义（30 个可撤销动作 → 逐步撤销 → 新动作清空重做栈）
 *
 * ## 为什么用"列改名"作为可撤销动作
 * `frontend/src/core/undoRuntime.ts` 是唯一装配点，目前**只有四类动作**会
 * `undoStack.push`：Y 轴标定（main.ts）、清理应用（CleanupManager）、ROI 改名
 * （InspectorBridge）、列改名（SidebarBridge）。列改名是唯一能低成本重复 30 次的，
 * 其余三类要么需要锚点前置数据（#165 堵死），要么不可批量。
 *
 * ## 后端真相怎么便宜地读
 * `straditize.getDiagramData` 每次 1.4MB、写后首次重建 ~8s，不能用作逐步复核。
 * 改用 `column.update(col_index=0, updates={})`：它是写通道的**空更新**，回传该列
 * 完整对象（含 `name`），实测 ~20ms，且不改变任何状态。
 *
 * 点火式：结果落 `window.__lgU = {done, rows, summary}`。
 * 前置：工程已载入（19 列），列 `roi_1_col01` 名为 `Picea`。
 */
(() => {
  window.__lgU = { done: false, rows: null, summary: null, err: null };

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

  /** 便宜的列名真相（空更新回显）。 */
  const backendName = async (idx = 0) => {
    const r = await rpc('column.update', { col_index: idx, updates: {} });
    return r.result && r.result.column ? r.result.column.name : `<err:${r.err}>`;
  };

  const undoBtn = () => document.getElementById('btn-undo');
  const redoBtn = () => document.getElementById('btn-redo');
  const btnState = () => ({
    undoDisabled: undoBtn()?.disabled ?? null,
    redoDisabled: redoBtn()?.disabled ?? null,
    undoTitle: undoBtn()?.title ?? null,
    redoTitle: redoBtn()?.title ?? null,
  });

  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  const renameInput = () =>
    document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]') ||
    document.querySelector('input[data-action="inline-rename"]');

  const doRename = async (newName) => {
    const inp = renameInput();
    if (!inp) throw new Error('找不到列名输入框');
    inp.focus();
    inp.value = newName;
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
    inp.blur();
    // 等后端落库：轮询回显
    for (let i = 0; i < 100; i++) {
      await wait(60);
      if ((await backendName(0)) === newName) return true;
    }
    return false;
  };

  const keyUndo = () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', code: 'KeyZ', ctrlKey: true, bubbles: true, cancelable: true }));
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'z', code: 'KeyZ', ctrlKey: true, bubbles: true, cancelable: true }));
  };

  (async () => {
    const base = await backendName(0);
    const rows = [];

    // ---- 阶段 1：连续 30 个可撤销动作 ----
    const tRename0 = performance.now();
    for (let i = 1; i <= 30; i++) {
      const name = `Picea_${i}`;
      const t0 = performance.now();
      const ok = await doRename(name);
      rows.push({ phase: 'push', i, name, ok, ms: +(performance.now() - t0).toFixed(0), btn: btnState() });
      if (!ok) break;
    }
    const renameTotal = +(performance.now() - tRename0).toFixed(0);

    // ---- 阶段 2：逐步撤销 30 次，每步读后端真相 ----
    const undoRows = [];
    for (let k = 1; k <= 32; k++) {
      const before = await backendName(0);
      const st0 = btnState();
      const t0 = performance.now();
      keyUndo();
      // 等到按钮可用状态或名字变化，最多 20s（每次 undo 内含一次 1.4MB 重建）
      let after = before;
      let changed = false;
      for (let i = 0; i < 330; i++) {
        await wait(60);
        after = await backendName(0);
        if (after !== before) { changed = true; break; }
        if (i > 20 && undoBtn()?.disabled === true) break;
      }
      const ms = +(performance.now() - t0).toFixed(0);
      undoRows.push({ phase: 'undo', k, before, after, changed, ms, btnBefore: st0, btnAfter: btnState() });
      if (!changed && undoBtn()?.disabled === true && k > 1) break;
    }

    // ---- 阶段 3：撤销后做新动作，重做栈是否清空 ----
    const redoBefore = btnState();
    const okNew = await doRename('Picea_AFTER_UNDO');
    const redoAfterNew = btnState();
    const nameAfterNew = await backendName(0);

    // ---- 阶段 4：重做键在栈清空后是否还会发 RPC ----
    const netMark = (window.__net || []).length;
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'y', code: 'KeyY', ctrlKey: true, bubbles: true, cancelable: true }));
    await wait(1200);
    const netAfterRedo = (window.__net || []).length;

    window.__lgU = {
      done: true,
      rows,
      undoRows,
      summary: {
        base,
        renameTotal,
        pushed: rows.filter((r) => r.ok).length,
        undoChanged: undoRows.filter((r) => r.changed).length,
        undoCount: undoRows.length,
        finalName: await backendName(0),
        redoBefore, okNew, redoAfterNew, nameAfterNew,
        redoRpcDelta: netAfterRedo - netMark,
      },
      err: null,
    };
  })().catch((e) => {
    window.__lgU = { done: true, rows: null, summary: null, err: String((e && e.stack) || e) };
  });

  return 'started';
})()
