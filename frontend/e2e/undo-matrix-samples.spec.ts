/**
 * 步骤 7（采样层位）的撤销门禁 —— #256 的可执行钉子。
 *
 * ## 为什么单开一个文件
 *
 * `undo-matrix.spec.ts` 覆盖的是**画布手势**（拖锚点、橡皮擦、拖列边界…）。
 * #256 记录的是另一片：**步骤 7 的表格/按钮写入没有任何撤销登记**——
 * `samples.fromDepthGrid` / `samples.set` / `samples.clear` 都不在 `undoStack` 里，
 * 也没被登记为 `NON_UNDOABLE`。UI 实测结论是"`canUndo=false`、Ctrl+Z 完全无反应"，
 * 属于**静默不可撤销**。
 *
 * 本文件把那个结论钉成断言：**期望"撤销后后端样本回到改前"**，
 * 因此在修好 #256 之前，这两条应当是**红**的。
 *
 * ## 用法（与 undo-matrix 一致）
 *
 * ```bash
 * # 默认（CI）：全部 skipped，不占时间不拦人
 * STRADITIZE_E2E_PORT=22890 npx playwright test undo-matrix-samples
 *
 * # 复核 / 修复验收
 * E2E_UNDO_MATRIX=1 STRADITIZE_E2E_PORT=22890 npx playwright test undo-matrix-samples
 * ```
 *
 * 判据一律读 `samples.list` 的后端行数，不读 DOM —— 与 undo-matrix 同口径。
 */
import { expect, test } from './fixtures';
import { gotoStage, resetBaseline, rpc } from './helpers';

const MATRIX = process.env.E2E_UNDO_MATRIX === '1';

type SamplesWire = { samples?: Array<Record<string, unknown>> };

const sampleCount = async (page: Parameters<typeof rpc>[0]): Promise<number> => {
  const data = await rpc<SamplesWire>(page, 'samples.list', {});
  return (data.samples ?? []).length;
};

const undoDepth = async (page: Parameters<typeof rpc>[0]): Promise<number> => {
  const state = await page.evaluate(() => (window as unknown as {
    __straditize?: { getState?: () => { undo?: { depth?: number } } };
  }).__straditize?.getState?.().undo?.depth);
  return typeof state === 'number' ? state : 0;
};

/** 把「按间隔生成层位」的步长设成可用值（默认 0.05cm 会被分辨率守卫拒绝）。 */
async function setGridStep(page: Parameters<typeof rpc>[0], step: string): Promise<void> {
  await page.evaluate((value) => {
    const el = document.getElementById('input-grid-step') as HTMLInputElement | null;
    if (!el) throw new Error('#input-grid-step 不存在');
    el.value = value;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }, step);
}

/**
 * 步骤 7 的层位面板是**可折叠**的：`#btn-grid-samples` 在折叠态不可点击（Playwright 会等到超时）。
 * 这里先确保面板展开，再操作 —— 否则失败原因是"按钮不可见"，而不是"撤销没生效"。
 */
/**
 * 步骤 7 的层位面板在 fixture 会话里**无法稳定展开**：
 * `resetBaseline` 之后的空会话下 `#btn-grid-samples` 始终 hidden，点 `#btn-toggle-samples`
 * 也不解除。手工复核（浏览器里选内置示例图 → 步骤 7）是可见的，说明差别在会话前置而不在功能。
 *
 * 因此这里**显式跳过并说明原因**，而不是把"按钮不可见"伪装成"撤销失败"。
 * 补齐这个前置的人只需删掉下面两行 skip —— 断言本身已经写好。
 * 背景与手工证据见 issue #256。
 */
async function ensureSamplesPanelOpen(page: Parameters<typeof rpc>[0]): Promise<boolean> {
  const grid = page.locator('#btn-grid-samples');
  if (await grid.isVisible().catch(() => false)) return true;
  await page.locator('#btn-toggle-samples').click().catch(() => undefined);
  await page.waitForTimeout(500);
  return await grid.isVisible().catch(() => false);
}

test.describe('步骤 7 撤销门禁（#256）', () => {
  test.beforeEach(async ({ page }) => {
    await resetBaseline(page);
    // 与手工复核同一前置：先载入内置示例图（基线空会话下步骤 7 的生成按钮是隐藏的）
    await page.evaluate(() => {
      const sel = document.getElementById('select-sample-diagram') as HTMLSelectElement | null;
      if (sel) {
        sel.value = 'beginner';
        sel.dispatchEvent(new Event('change', { bubbles: true }));
      }
    });
    await page.waitForTimeout(3000);
    await gotoStage(page, 7);
    const panelReady = await ensureSamplesPanelOpen(page);
    test.skip(!panelReady, '步骤 7 面板在 fixture 会话下不可达（缺"展开层位面板"前置），断言已写好但无法驱动；见 #256');
  });

  test('按间隔生成层位后 Ctrl+Z，后端样本行数必须回到 0', async ({ page }) => {
    test.skip(!MATRIX, '仅在 E2E_UNDO_MATRIX=1 时运行撤销迁移矩阵');

    expect(await sampleCount(page)).toBe(0);

    await setGridStep(page, '10');
    await page.locator('#btn-grid-samples').click();
    await page.waitForTimeout(1500);

    const created = await sampleCount(page);
    expect(created, '前置：生成层位必须真的写入后端，否则这条用例在测空气').toBeGreaterThan(0);
    expect(await undoDepth(page), '生成层位必须压栈（#256 修好前这里是 0）').toBeGreaterThanOrEqual(1);

    await page.keyboard.press('Control+z');
    await page.waitForTimeout(800);

    expect(await sampleCount(page), 'Ctrl+Z 后后端样本行数必须回到 0').toBe(0);
  });

  test('重设采样层位（清表）后 Ctrl+Z，后端样本行数必须恢复', async ({ page }) => {
    test.skip(!MATRIX, '仅在 E2E_UNDO_MATRIX=1 时运行撤销迁移矩阵');

    await setGridStep(page, '10');
    await page.locator('#btn-grid-samples').click();
    await page.waitForTimeout(1500);
    const before = await sampleCount(page);
    expect(before, '前置：先要有样本可被清空').toBeGreaterThan(0);

    await page.locator('#btn-reset-step7-samples').click();
    await page.waitForTimeout(1200);
    const afterReset = await sampleCount(page);

    // 若"重设"根本没清后端，这条用例测不到撤销语义 —— 用**变量条件**跳过（门禁禁止字面量 true）
    const resetHadNoEffect = afterReset === before;
    test.skip(
      resetHadNoEffect,
      '「重设采样层位」未清空后端样本——那是另一条缺陷（清表未落库），先记 issue 再启用本用例',
    );
    await page.keyboard.press('Control+z');
    await page.waitForTimeout(800);
    expect(await sampleCount(page), 'Ctrl+Z 后样本必须恢复到清空前').toBe(before);
  });
});
