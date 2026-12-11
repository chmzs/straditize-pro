/**
 * 年代-深度模型视觉检查与解译弹窗 (AgeDepthModal) 真实 E2E 门禁。
 *
 * 验证链条：
 * 1. 点击顶栏 #btn-age-depth-modal 打开年代-深度模型弹窗；
 * 2. 通过 #ad-select-sample 载入内置 Bacon 年代图谱（触发 agedepth.loadModelDiagram + /image/agedepth 真图像加载）；
 * 3. 验证 4 个标定点自动就位、#ad-calib-values 标定值面板可见（3000 -> 0 cal BP, 0 -> 150 cm）；
 * 4. 点击 #ad-btn-extract 执行真实逐行年代曲线与 95% 置信包络提取（agedepth.extractAndInspect），
 * 断言 #ad-status-msg 显示 "识别成功"、预览表格 #ad-mapping-tbody 渲染出层位年代与沉积速率；
 * 5. 点击 #ad-btn-apply 关联至花粉图谱，断言后端 ensemble.list 已注册 1000 条集合实现表，
 *    且 core.exportData 与 export.exportLipd 真实包含 age_est / age_min_95 / age_max_95 与 chronEnsembleTable。
 */
import { expect, test } from './fixtures';
import { gotoStage, resetBaseline, rpc } from './helpers';

// T4 会连续执行三次「回写至采样层位」+ 一次「添加花粉采样层位」，每次都会弹**成功**通知；
// 这些通知是本用例主动触发的预期输出，不是"静默兜底"，故在此声明豁免。
// 判定逻辑仍由下面的实质断言承担（回写后的层位数、表格数值、排序等）。
test.use({
  allowlists: {
    notice: [/已成功将年代深度模型预测值/, /已添加花粉采样层位/],
  },
});

test.describe('AgeDepthModal (年代-深度模型与不确定性集合模块) E2E', () => {
  test.beforeEach(async ({ page }) => {
    await resetBaseline(page);
  });

  test('T1 载入 Bacon 年代图 → 四点标定与曲线/包络提取 → 生成 1000 集合并关联花粉导出', async ({
    page,
  }) => {
    await gotoStage(page, 7);

    // 先在主会话完成 Y 轴深度标定（0 -> 150 cm）并提取采样层位，以便年代模型映射花粉样品
    await rpc(page, 'core.calibrateAxes', {
      y_marks: [
        { pixel: 511, val: 0 },
        { pixel: 1311, val: 150 },
      ],
      unit: 'cm',
    });
    await rpc(page, 'samples.set', {
      samples: [
        { row_px: 600, depth: 16.6875, source: 'manual' },
        { row_px: 900, depth: 72.9375, source: 'manual' },
      ],
    });
    // #255：导出门禁要求至少 1 列完成 X 刻度标定
    const diag = await rpc<{ rois?: Array<{ id: string; x_groups?: Array<{ id: string }> }> }>(
      page,
      'straditize.getDiagramData',
      {}
    );
    const roi0 = diag.rois?.[0];
    const grp0 = roi0?.x_groups?.[0];
    if (roi0 && grp0) {
      await rpc(page, 'roi.groupUpdate', {
        roi_id: roi0.id,
        group_id: grp0.id,
        updates: { value_per_px: 1.0 },
      });
    }

    // 1. 打开年代-深度模型弹窗
    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    // 2. 点击【Hoya Bacon 范例】载入真实年代图谱
    await dialog.locator('#ad-select-sample').selectOption('bacon');

    // 等待 /image/agedepth 图像加载完成并种子化 4 个标定点
    await expect(dialog.locator('#ad-current-source-label')).toHaveText('范例: BACON', {
      timeout: 10_000,
    });
    await expect(dialog.locator('#ad-calib-values')).toBeVisible();
    await expect(dialog.locator('#ad-calib-hint')).toContainText('四点已落位');

    // 3. 点击【③ 运行识别并叠加视觉校对】触发真实提取
    await dialog.locator('#ad-btn-extract').click();

    const statusMsg = dialog.locator('#ad-status-msg');
    await expect(statusMsg).toContainText('识别成功', { timeout: 20_000 });

    // 断言映射预览表渲染出真实深度与年代行
    const tbodyRows = dialog.locator('#ad-mapping-tbody tr');
    expect(await tbodyRows.count()).toBeGreaterThan(0);

    // 断言解译质量诊断卡片可见且显示质量评级
    const qcCard = dialog.locator('#ad-quality-card');
    await expect(qcCard).toBeVisible();
    await expect(dialog.locator('#ad-qc-badge')).toContainText('质量优良');

    // 4. 点击【确认无误，关联至花粉图谱】
    await dialog.locator('#ad-btn-apply').click();
    await expect(dialog).toHaveCount(0);

    // 5. 断言后端 ensemble.list 已生成 Bacon_Ensemble_1000 集合表
    const ensList = await rpc<{ count: number; tables: Array<{ name: string; rows: number }> }>(
      page,
      'ensemble.list'
    );
    expect(ensList.count).toBeGreaterThanOrEqual(1);
    expect(ensList.tables.map((t) => t.name)).toContain('Bacon_Ensemble_1000');

    // 6. 断言后端 core.exportData 独立导出 age_depth 数据集包含 age, age_lower, age_upper 列（数据三表解耦契约）
    const csvExport = await rpc<{ columns: string[]; data: Array<Record<string, number>> }>(
      page,
      'core.exportData',
      { dataset: 'age_depth', format: 'csv' }
    );
    expect(csvExport.columns.some((c) => c === 'age' || c === 'age_est')).toBe(true);
    expect(csvExport.columns.some((c) => c === 'age_lower' || c === 'age_min_95')).toBe(true);
    expect(csvExport.columns.some((c) => c === 'age_upper' || c === 'age_max_95')).toBe(true);
    const ageVal = csvExport.data[0].age ?? csvExport.data[0].age_est;
    expect(ageVal).toBeGreaterThan(0);

    // 7. 断言后端 export.exportLipd 包含 chronMeasurementTable 与 chronEnsembleTable
    const lipdRes = await rpc<{ success: boolean; lipd: any }>(page, 'export.exportLipd', {
      include_age_depth: true,
    });
    expect(lipdRes.success).toBe(true);
    const chronData = lipdRes.lipd.chronData[0];
    expect(chronData.chronMeasurementTable[0].columns.length).toBeGreaterThanOrEqual(4);
    expect(chronData.chronEnsembleTable[0].tableName).toBe('Bacon_Ensemble_1000');
  });

  test('T2 Bchron 阶梯范例载入 + Tab 2 实测年代数据表增行与地质事件参数交互', async ({ page }) => {
    await gotoStage(page, 3);

    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    // 1. 点击【Allen 1999 范例】载入第二张内置年代图谱
    await dialog.locator('#ad-select-sample').selectOption('allen1999');
    await expect(dialog.locator('#ad-current-source-label')).toHaveText('范例: ALLEN1999', {
      timeout: 10_000,
    });

    // 2. 切换到 Tab 2（测年数据与 Bacon / geoChronR 向导）
    await dialog.locator('#ad-tab-btn-modeling').click();
    const modelingPanel = dialog.locator('#ad-tab-panel-modeling');
    await expect(modelingPanel).toBeVisible();

    // 3. 验证测年表增行交互
    const initialRows = await modelingPanel.locator('#ad-dating-tbody tr').count();
    await modelingPanel.locator('#btn-ad-add-date-row').click();
    expect(await modelingPanel.locator('#ad-dating-tbody tr').count()).toBe(initialRows + 1);

    // 4. 勾选沉积间断 (Hiatus)、瞬时沉积层 (Slump) 与碳储库校正 (ΔR)，验证参数框展开
    await modelingPanel.locator('#ad-chk-hiatus').check();
    await expect(modelingPanel.locator('#ad-hiatus-box')).toBeVisible();
    await modelingPanel.locator('#ad-inp-hiatus-depth').fill('45.0');

    await modelingPanel.locator('#ad-chk-slump').check();
    await expect(modelingPanel.locator('#ad-slump-box')).toBeVisible();

    await modelingPanel.locator('#ad-chk-dr').check();
    await expect(modelingPanel.locator('#ad-dr-box')).toBeVisible();

    // 5. 切换分段厚度胶囊 (2 cm 高密)
    await modelingPanel.locator('.ad-btn-thick[data-thick="2"]').click();
    await expect(modelingPanel.locator('#ad-val-thick')).toHaveText('2 cm');

    await dialog.locator('#ad-close-btn').click();
    await expect(dialog).toHaveCount(0);
  });

  test.describe('T3 专用子组（放行重置弹窗）', () => {
    test.use({ allowlists: { notice: [/确定要重置当前图谱的全部操作吗/] } });

    test('T3 空状态重置防崩溃测试与浮动工具条主题适配', async ({ page }) => {
      // 1. 在未载入底图的空状态下触发顶栏重置
      const resetBtn = page.locator('#btn-reset-all');
      if (await resetBtn.isVisible()) {
        await resetBtn.click();
        const confirmOk = page.locator('#ui-confirm-ok');
        if (await confirmOk.isVisible()) {
          await confirmOk.click();
        }
      }

      // 确认未炸出 rpc-error-modal
      await expect(page.locator('#rpc-error-modal')).toHaveCount(0);

      // 2. 打开年代-深度弹窗，验证浮动工具栏主题结构已正规化
      await page.locator('#btn-age-depth-modal').click();
      const dialog = page.locator('.agedepth-dialog');
      await expect(dialog).toBeVisible();

      const floatToolbar = dialog.locator('#ad-floating-toolbar');
      await expect(floatToolbar).toBeVisible();
      await expect(floatToolbar.locator('.ad-fmode-btn')).toHaveCount(4);

      await dialog.locator('#ad-close-btn').click();
      await expect(dialog).toHaveCount(0);
    });
  });

  test('T4 拐点表双向编辑、刷新花粉层位表与只读共识层位验证', async ({ page }) => {
    await gotoStage(page, 3);

    // 1. 打开年代-深度弹窗并载入 Bacon 范例
    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    await dialog.locator('#ad-select-sample').selectOption('bacon');
    await expect(dialog.locator('#ad-current-source-label')).toHaveText('范例: BACON', {
      timeout: 10_000,
    });

    // 2. 运行提取
    await dialog.locator('#ad-btn-extract').click();
    await expect(dialog.locator('#ad-status-msg')).toContainText('识别成功', {
      timeout: 20_000,
    });

    // 3. 切到 Tab 2【结果表】：花粉层位表应为只读（无输入框），且提供「↻ 从拐点刷新」按钮
    await dialog.locator('#ad-tab-btn-table').click();
    const tablePanel = dialog.locator('#ad-tab-panel-table');
    await expect(tablePanel).toBeVisible();
    await expect(tablePanel.locator('#ad-tbl-btn-refresh-samples')).toBeVisible();
    expect(await tablePanel.locator('#ad-full-table-tbody input.ad-tbl-input').count()).toBe(0);

    // 4. 切到「拐点表」验证双向可编辑性
    await tablePanel.locator('#ad-tbl-view-points').click();
    const editableInputs = tablePanel.locator('input.ad-tbl-input');
    await expect(editableInputs.first()).toBeVisible({ timeout: 15_000 });
    expect(await editableInputs.count()).toBeGreaterThan(2);

    const fullRows = tablePanel.locator('#ad-full-table-tbody tr');
    const rowCount = await fullRows.count();
    expect(rowCount).toBeGreaterThan(2);

    // 5. 编辑第一行拐点的深度为 0、年代为 -58，点击「✓ 应用表修改」更新画布与像素坐标
    const firstRow = fullRows.first();
    const pxBefore = await firstRow.locator('.ad-point-px-cell').textContent();
    const firstDepthInput = firstRow.locator('.ad-input-point-depth');
    await firstDepthInput.fill('0');
    await firstDepthInput.press('Tab');
    const firstAgeInput = firstRow.locator('.ad-input-point-age');
    await firstAgeInput.fill('-58');
    await tablePanel.locator('#ad-tbl-btn-apply-points').click();
    await expect(tablePanel.locator('#ad-table-sync-status')).toContainText(/已将 \d+ 个拐点坐标应用到画布曲线/, {
      timeout: 10_000,
    });
    const pxAfter = await firstRow.locator('.ad-point-px-cell').textContent();
    expect(pxAfter).not.toBe(pxBefore);

    // 6. 测试添加新拐点
    await tablePanel.locator('#ad-tbl-btn-add-point').click();
    expect(await tablePanel.locator('#ad-full-table-tbody tr').count()).toBe(rowCount + 1);

    // 7. 测试按深度升序排序
    await tablePanel.locator('#ad-tbl-btn-sort').click();

    // 8. 切回共识层位对照表并点击「↻ 刷新对照表」，同时断言下方沉积速率剖面图仍然正常渲染（未消失）
    await tablePanel.locator('#ad-tbl-view-samples').click();
    await tablePanel.locator('#ad-tbl-btn-refresh-samples').click();
    await expect(tablePanel.locator('#ad-table-sync-status')).toContainText(/已根据当前年代深度关系刷新 \d+ 个共识层位/, {
      timeout: 10_000,
    });
    const sedRateDrawn = await tablePanel.locator('#ad-sedrate-canvas').evaluate((el) => {
      const c = el as HTMLCanvasElement;
      const ctx = c.getContext('2d');
      if (!ctx || c.width === 0 || c.height === 0) return false;
      const data = ctx.getImageData(0, 0, c.width, c.height).data;
      for (let i = 3; i < data.length; i += 4) {
        if (data[i] > 0) return true;
      }
      return false;
    });
    expect(sedRateDrawn, '应用表修改并切换至共识层位对照表后，下方沉积速率图不得消失').toBe(true);

    // 9. 应用年代模型并关闭弹窗（统一提交保存模型 + 回写层位）
    await dialog.locator('#ad-btn-apply').click();
    await expect(dialog).toHaveCount(0);
  });

  test('T5 表格：只读花粉层位 8 列、格式位数、表头排序只重排显示', async ({ page }) => {
    await gotoStage(page, 3);
    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    await dialog.locator('#ad-select-sample').selectOption('bacon');
    await expect(dialog.locator('#ad-current-source-label')).toHaveText('范例: BACON', {
      timeout: 10_000,
    });
    await dialog.locator('#ad-btn-extract').click();
    await expect(dialog.locator('#ad-status-msg')).toContainText('识别成功', {
      timeout: 20_000,
    });

    await dialog.locator('#ad-tab-btn-table').click();
    const panel = dialog.locator('#ad-tab-panel-table');
    await expect(panel).toBeVisible();
    const rows = panel.locator('#ad-full-table-tbody tr');
    const rowCount = await rows.count();
    expect(rowCount).toBeGreaterThan(10);

    // ① 速率三项与置信区间列数契约（只读 8 列：层位 ID, depth, age, age_upper, age_lower, accrate_cmyr, accrate_cmyr_upper, accrate_cmyr_lower）
    expect(await panel.locator('thead th').count()).toBe(8);
    const rateLowerTexts = await panel
      .locator('#ad-full-table-tbody tr td:nth-child(8)')
      .allTextContents();
    const rateLowerWithNumbers = rateLowerTexts.filter((t) => /[\d.]/.test(t)).length;
    expect(
      rateLowerWithNumbers,
      `accrate_cmyr_lower 列大多有数值，实际 ${rateLowerWithNumbers}/${rateLowerTexts.length}：${rateLowerTexts.slice(0, 3)}`,
    ).toBeGreaterThan(rowCount * 0.5);
    const rateUpperTexts = await panel
      .locator('#ad-full-table-tbody tr td:nth-child(7)')
      .allTextContents();
    expect(rateUpperTexts.filter((t) => /[\d.]/.test(t)).length).toBeGreaterThan(rowCount * 0.5);

    // ② 格式下拉：选 2 位小数后深度单元格必须正好 2 位小数；回到原始值则不再统一
    await panel.locator('#ad-tbl-fmt-digits').selectOption('2');
    const two = await panel
      .locator('.ad-sample-cell-depth')
      .evaluateAll((els) => els.map((el) => (el.textContent || '').trim()).slice(0, 5));
    for (const v of two) {
      expect(v, `深度显示应为 2 位小数，实际 "${v}"`).toMatch(/^-?\d+\.\d{2}$/);
    }
    await panel.locator('#ad-tbl-fmt-digits').selectOption('');
    const raw = await panel
      .locator('.ad-sample-cell-depth')
      .evaluateAll((els) => els.map((el) => (el.textContent || '').trim()).slice(0, 5));
    for (const v of raw) {
      expect(v, `原始值模式应为规范化全精度，实际 "${v}"`).toBe(String(Number(v)));
    }

    // ③ 表头排序只重排显示：data-idx 仍是 0..n-1 的排列，且方向可切换
    const idxOf = () =>
      panel
        .locator('.ad-sample-cell-depth')
        .evaluateAll((els) => els.map((el) => Number(el.getAttribute('data-idx'))));
    const before = await idxOf();
    expect(before).toEqual([...before].sort((a, b) => a - b));

    await panel.locator('th[data-sort="age"]').click();
    const asc = await idxOf();
    expect(
      [...asc].sort((a, b) => a - b),
      '排序只是显示置换：data-idx 必须仍是 0..n-1 的排列',
    ).toEqual(before);
    const agesOf = () =>
      panel
        .locator('.ad-sample-cell-age')
        .evaluateAll((els) => els.map((el) => Number((el.textContent || '').trim())));
    const ascAges = await agesOf();
    for (let i = 1; i < ascAges.length; i++) {
      expect(ascAges[i], `升序：第 ${i} 行不应小于上一行`).toBeGreaterThanOrEqual(ascAges[i - 1]);
    }

    await panel.locator('th[data-sort="age"]').click();
    const descAges = await agesOf();
    for (let i = 1; i < descAges.length; i++) {
      expect(descAges[i], `降序：第 ${i} 行不应大于上一行`).toBeLessThanOrEqual(descAges[i - 1]);
    }
    expect(descAges, '降序显示值必须与升序不同（否则方向没切换）').not.toEqual(ascAges);
    expect(
      [...(await idxOf())].sort((a, b) => a - b),
      '降序后 data-idx 仍是 0..n-1 的排列',
    ).toEqual(before);
    await expect(panel.locator('th[data-sort="age"] .ad-sort-ind')).toHaveText('▼');

    // ④ 排序后直接点击底部「应用年代模型」完成保存与关闭
    await dialog.locator('#ad-btn-apply').click();
    await expect(dialog).toHaveCount(0);
  });

  test.describe('T6 拖拽载图（放行"非图片"拒绝提示）', () => {
    // 非图片被拒绝时控制器会 notifyError，这是**故意**触发的用户可见报错，
    // 按 fixtures.ts 的约定在此声明豁免，而不是把断言删掉。
    test.use({ allowlists: { notice: [/不是图片文件/] } });

    test('T6 空白区文案承诺的拖拽必须真的能载图', async ({ page }) => {
    // 空白区一直写着「直接将 Bacon / Bchron / OxCal 年代图拖拽至此处」，但代码里
    // 从未有 dragover/drop 监听 —— 拖进来毫无反应。本用例钉住"文案成真"。
    // 判别力：修复前拖拽完全不触发 onImageLoaded，来源标签会停在「未载入」。
    await gotoStage(page, 3);
    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    const label = dialog.locator('#ad-current-source-label');
    await expect(label).toHaveText('未载入');

    const W = 257;
    const H = 199;
    const dataTransfer = await page.evaluateHandle(
      ([w, h]) =>
        new Promise<DataTransfer>((resolve) => {
          const c = document.createElement('canvas');
          c.width = w as number;
          c.height = h as number;
          const g = c.getContext('2d')!;
          g.fillStyle = '#fff';
          g.fillRect(0, 0, c.width, c.height);
          g.fillStyle = '#000';
          for (let i = 0; i < 25; i++) g.fillRect(6 + i * 9, 12, 4, 150);
          c.toBlob((blob) => {
            const file = new File([blob!], 'probe-agedepth-257x199.png', {
              type: 'image/png',
            });
            const dt = new DataTransfer();
            dt.items.add(file);
            resolve(dt);
          }, 'image/png');
        }),
      [W, H]
    );

    // 监听器挂在 #ad-canvas-container 上，空白区是它的子元素，事件会冒泡上去。
    await dialog.locator('#ad-empty-drop-zone').dispatchEvent('drop', { dataTransfer });

    // 来源标签必须变成文件名 —— 这是"拖拽真的走到了 handleCustomImageFile"的证据。
    await expect(label, '拖拽后来源标签应显示文件名').toHaveText(
      'probe-agedepth-257x199.png',
      { timeout: 10_000 }
    );
    // 空白区应让位给画布
    await expect(dialog.locator('#ad-empty-drop-zone')).toBeHidden();
    // 拖拽时的高亮必须复位（否则边框停在强调色上，像一直处于拖拽态）
    await expect
      .poll(async () =>
        dialog
          .locator('#ad-canvas-container')
          .evaluate((el) => (el as HTMLElement).style.borderColor)
      )
      .toBe('');

    // 非图片必须如实拒绝并保持原图不变（不静默吞掉）
    const badTransfer = await page.evaluateHandle(() => {
      const dt = new DataTransfer();
      dt.items.add(new File(['not an image'], 'notes.txt', { type: 'text/plain' }));
      return dt;
    });
    await dialog.locator('#ad-canvas-container').dispatchEvent('drop', {
      dataTransfer: badTransfer,
    });
    await expect(label, '非图片不得替换当前图谱').toHaveText(
      'probe-agedepth-257x199.png'
    );

    // 硬关闭弹窗（本用例没跑提取，应用按钮无意义）
    await dialog.locator('#ad-close-btn').click();
    await expect(dialog).toHaveCount(0);
    });
  });

  test('T7 年代-深度画布通用快捷键与撤销重做 (Ctrl+Z / Ctrl+Y / F / S / Esc)', async ({ page }) => {
    await gotoStage(page, 7);
    await page.locator('#btn-age-depth-modal').click();
    const dialog = page.locator('.agedepth-dialog');
    await expect(dialog).toBeVisible();

    // 载入 Bacon 图谱
    await dialog.locator('#ad-select-sample').selectOption('bacon');
    await expect(dialog.locator('#ad-calib-values')).toBeVisible();

    // 运行识别提取控制点
    await dialog.locator('#ad-btn-extract').click();
    await expect(dialog.locator('#ad-status-msg')).toContainText('识别成功', { timeout: 20_000 });

    const btnUndo = dialog.locator('#ad-btn-undo');
    const btnRedo = dialog.locator('#ad-btn-redo');
    const hud = dialog.locator('#ad-canvas-hud');
    const canvas = dialog.locator('#ad-inspection-canvas');

    // 初始状态：不可撤销、不可重做
    await expect(btnUndo).toBeDisabled();
    await expect(btnRedo).toBeDisabled();

    // 按 A 切换到加点模式
    await page.keyboard.press('a');
    await expect(dialog.locator('.ad-fmode-btn[data-fmode="add"]')).toHaveClass(/active/);

    // 点击画布添加控制点
    const box = await canvas.boundingBox();
    expect(box).not.toBeNull();
    if (box) {
      await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    }

    // 添加后：可撤销，HUD 提示已添加
    await expect(btnUndo).toBeEnabled();
    await expect(hud).toContainText('已在均值线添加控制点');

    // 按 Ctrl+Z 撤销
    await page.keyboard.press('Control+z');
    await expect(hud).toContainText('已撤销: 添加控制点');
    await expect(btnRedo).toBeEnabled();

    // 按 Ctrl+Y 重做
    await page.keyboard.press('Control+y');
    await expect(hud).toContainText('已重做: 添加控制点');
    await expect(btnUndo).toBeEnabled();

    // 按 F 适屏
    await page.keyboard.press('f');
    await expect(hud).toContainText('视图: 适应屏幕居中 (F)');

    // 按 S 切换回微调模式 (S)
    await page.keyboard.press('s');
    await expect(dialog.locator('.ad-fmode-btn[data-fmode="adjust"]')).toHaveClass(/active/);

    // 按 Escape 触发全局模态关闭退出（因前面已编辑控制点，应弹出未保存确认框）
    await page.keyboard.press('Escape');
    const confirmDiscardBtn = page.locator('#ui-confirm-ok');
    await expect(confirmDiscardBtn).toBeVisible({ timeout: 5_000 });
    await confirmDiscardBtn.click();
    await expect(dialog).toHaveCount(0);
  });
});
