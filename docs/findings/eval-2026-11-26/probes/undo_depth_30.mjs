/**
 * lane-G 探针 5：撤销栈深度与语义（30 个可撤销动作 → 逐步撤销 → 新动作清空重做栈）
 *
 * ## 为什么用按钮而不是 Ctrl+Z
 * 实测（本 lane 方向 2/3 证据）：`Ctrl+Z` 走的是画布遗留的 `history`（只回放前端镜像），
 * `#btn-undo` 才走 `undoStack`（真逆操作 + 后端复核）。要测**栈**的容量与语义，
 * 必须走按钮；键盘那条路径单独作为缺陷记录。
 *
 * ## 后端真相怎么便宜地读
 * `column.update(col_index=0, updates={})` 是写通道的空更新，回传该列完整对象（含 name），
 * ~30ms 且不改变任何状态。`straditize.getDiagramData` 每次 1.4MB、写后首建 ~8s，不能逐步用。
 *
 * 点火式：`window.__lgU2 = {done, ...}`。
 * 前置：列 `roi_1_col01` 当前名 `Picea_30`，撤销栈空。
 */
(() => {
  window.__lgU2 = { done: false, err: null, rows: null };

  const rpc = async (method, params = {}) => {
    const r = await fetch('/rpc', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: Math.floor(Math.random() * 1e9), method, params }),
    });
    const j = await r.json();
    return { ok: !j.error, result: j.result, err: j.error?.message };
  };
  const name0 = async () => (await rpc('column.update', { col_index: 0, updates: {} })).result?.column?.name;
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  const undoBtn = () => document.getElementById('btn-undo');
  const redoBtn = () => document.getElementById('btn-redo');
  const st = () => ({
    uDis: undoBtn()?.disabled ?? null,
    rDis: redoBtn()?.disabled ?? null,
    uTitle: undoBtn()?.title ?? null,
    rTitle: redoBtn()?.title ?? null,
  });

  const input = () => document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]');

  const doRename = async (name) => {
    const inp = input();
    inp.focus();
    inp.value = name;
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
    inp.blur();
    for (let i = 0; i < 100; i++) {
      await wait(50);
      if ((await name0()) === name) return true;
    }
    return false;
  };

  const clickUndo = async () => {
    const before = st();
    const t0 = performance.now();
    undoBtn().click();
    // 栈条目被消耗 → title 变化或 disabled；最多等 20s（一次 undo 内含 1.4MB 重建）
    for (let i = 0; i < 400; i++) {
      await wait(50);
      const now = st();
      if (now.uTitle !== before.uTitle || (now.uDis && !before.uDis)) {
        return { ms: +(performance.now() - t0).toFixed(0), settled: true, st: now };
      }
      if (now.rTitle !== before.rTitle) {
        return { ms: +(performance.now() - t0).toFixed(0), settled: true, st: now };
      }
    }
    return { ms: +(performance.now() - t0).toFixed(0), settled: false, st: st() };
  };

  (async () => {
    const start = { name: await name0(), st: st() };

    // ---- 1. 连续 30 个可撤销动作 ----
    const pushRows = [];
    const tPush = performance.now();
    for (let i = 1; i <= 30; i++) {
      const nm = `D${i}`;
      const ok = await doRename(nm);
      pushRows.push({ i, nm, ok });
      if (!ok) break;
    }
    const pushMs = +(performance.now() - tPush).toFixed(0);
    const afterPush = { name: await name0(), st: st() };

    // ---- 2. 逐步撤销，每步比对后端真相 ----
    const undoRows = [];
    for (let k = 1; k <= 31; k++) {
      const before = await name0();
      const r = await clickUndo();
      await wait(120);
      const after = await name0();
      undoRows.push({ k, before, after, changed: after !== before, ...r });
      if (!r.settled && st().uDis) break;
      if (st().uDis && k > 1) break;
    }
    const afterUndoAll = { name: await name0(), st: st() };

    // ---- 3. 撤销后再做新动作 → 重做栈是否清空 ----
    const redoBefore = st();
    await doRename('AFTER_UNDO');
    const redoAfter = st();

    // ---- 4. 撤销到底后按钮不再发 RPC？ ----
    const netLen0 = (window.__net || []).length;
    for (let i = 0; i < 3; i++) {
      if (undoBtn()?.disabled) undoBtn().click();
      await wait(300);
    }
    const netLen1 = (window.__net || []).length;

    window.__lgU2 = {
      done: true,
      err: null,
      rows: { pushRows, undoRows },
      summary: {
        start,
        pushMs,
        pushed: pushRows.filter((p) => p.ok).length,
        afterPush,
        undoSteps: undoRows.length,
        undoChanged: undoRows.filter((u) => u.changed).length,
        undoMsMedian: (() => {
          const a = undoRows.map((u) => u.ms).sort((x, y) => x - y);
          return a.length ? a[Math.floor(a.length / 2)] : null;
        })(),
        finalName: await name0(),
        afterUndoAll,
        redoBefore,
        redoAfter,
        disabledClickRpcDelta: netLen1 - netLen0,
      },
    };
  })().catch((e) => {
    window.__lgU2 = { done: true, err: String((e && e.stack) || e), rows: null };
  });

  return 'started';
})()
