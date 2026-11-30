import { expect, test } from './fixtures';
import { gotoStage, resetBaseline, rpc } from './helpers';

interface SampleHorizon {
  row_px: number;
  depth?: number | null;
  source: string;
}

interface DiagramState {
  rois: { id: string; xlim: [number, number]; ylim: [number, number] }[];
}

interface SamplesList {
  samples: SampleHorizon[];
}

test.describe('步骤 7 画布直接增/删层位水平线 (#84)', () => {
  test('画布添加 manual 层位 → 面板可见 → Ctrl+Z 撤销消失 → Alt+点击删除', async ({
    page,
  }) => {
    await resetBaseline(page);
    await gotoStage(page, 7);

    const state = await rpc<DiagramState>(page, 'straditize.getDiagramData');
    const listedBefore = await rpc<SamplesList>(page, 'samples.list');
    const roi = state.rois[0];
    const samplesBefore = (listedBefore.samples ?? []).length;

    const [rx0, rx1] = roi.xlim;
    const [ry0, ry1] = roi.ylim;
    const targetX = Math.round((rx0 + rx1) / 2);

    // 找一个避开现有层位线的 Y
    let targetY = Math.round((ry0 + ry1) / 2);
    while (
      (listedBefore.samples ?? []).some((s) => Math.abs(s.row_px - targetY) < 12) &&
      targetY < ry1 - 20
    ) {
      targetY += 15;
    }

    const screenPt = await page.evaluate(
      ({ wx, wy }) => {
        const s = (window as any).__straditize.getState();
        const box = document.getElementById('geology-canvas')!.getBoundingClientRect();
        return {
          x: box.left + wx * s.viewport.scale + s.viewport.panX,
          y: box.top + wy * s.viewport.scale + s.viewport.panY,
        };
      },
      { wx: targetX, wy: targetY }
    );

    // 1. Shift+点击图内插入 manual 层位
    await page.keyboard.down('Shift');
    await page.mouse.click(screenPt.x, screenPt.y);
    await page.keyboard.up('Shift');
    await expect
      .poll(async () => ((await rpc<SamplesList>(page, 'samples.list')).samples ?? []).length, {
        timeout: 10_000,
        message: '画布添加层位后 samples.length 应 +1',
      })
      .toBe(samplesBefore + 1);

    const afterAdd = await rpc<SamplesList>(page, 'samples.list');
    const added = (afterAdd.samples ?? []).find(
      (s) => s.source === 'manual' && Math.abs(s.row_px - targetY) <= 2
    );
    expect(added, '新增层位 source 应为 manual').toBeTruthy();
    await expect(page.locator('.step-panel[data-step="7"]')).toContainText(
      `${samplesBefore + 1}`
    );

    // 2. Ctrl+Z 撤销后层位数量回到改前
    await page.keyboard.press('Control+z');
    await expect
      .poll(async () => ((await rpc<SamplesList>(page, 'samples.list')).samples ?? []).length, {
        timeout: 10_000,
        message: 'Ctrl+Z 后应撤销画布新增的层位',
      })
      .toBe(samplesBefore);

    // 3. 再添加一次并用 Alt+Click 删除
    await page.keyboard.down('Shift');
    await page.mouse.click(screenPt.x, screenPt.y);
    await page.keyboard.up('Shift');
    await expect
      .poll(async () => ((await rpc<SamplesList>(page, 'samples.list')).samples ?? []).length, {
        timeout: 10_000,
      })
      .toBe(samplesBefore + 1);

    await page.keyboard.down('Alt');
    await page.mouse.click(screenPt.x, screenPt.y);
    await page.keyboard.up('Alt');
    await expect
      .poll(async () => ((await rpc<SamplesList>(page, 'samples.list')).samples ?? []).length, {
        timeout: 10_000,
        message: 'Alt+点击已有层位线后应删除',
      })
      .toBe(samplesBefore);
  });

  test.describe('等距网格生成撤销 (#256)', () => {
    test.use({ allowlists: { notice: [/已生成 \d+ 个层位/] } });

    test('步骤 7 等距网格生成层位后 Ctrl+Z 撤销恢复原表 (#256)', async ({ page }) => {
      await resetBaseline(page);
      await rpc(page, 'core.calibrateAxes', {
        y_marks: [
          { px: 400, value: 0 },
          { px: 1000, value: 100 },
        ],
        y_values: [0, 100],
        unit: 'cm',
      });
      await gotoStage(page, 7);

      const listedBefore = await rpc<SamplesList>(page, 'samples.list');
      const prevSamples = listedBefore.samples ?? [];

      await page.locator('#fold-grid-samples summary').click();
      await page.locator('#input-grid-step').fill('10');
      await page.locator('#btn-grid-samples').click();

      const confirmBtn = page.locator('#confirm-dialog-ok, .ui-modal__footer .ui-btn--danger');
      if ((await confirmBtn.count()) > 0 && (await confirmBtn.first().isVisible())) {
        await confirmBtn.first().click();
      }

      await expect
        .poll(
          async () =>
            await page.evaluate(() => (window as any).__straditize.getState().undo?.canUndo ?? false),
          { timeout: 10_000, message: 'fromDepthGrid 后 undo.canUndo 应为 true' }
        )
        .toBe(true);

      const afterGrid = await rpc<SamplesList>(page, 'samples.list');
      expect((afterGrid.samples ?? []).some((s) => s.source === 'grid')).toBe(true);

      await page.keyboard.press('Control+z');
      await expect
        .poll(async () => (await rpc<SamplesList>(page, 'samples.list')).samples ?? [], {
          timeout: 10_000,
          message: 'Ctrl+Z 后 samples.list 应逐字段恢复为改前快照',
        })
        .toEqual(prevSamples);
    });
  });
});
