/**
 * #276 UI 前置门禁：无图像时步骤推进按钮必须禁用，且强行切换步骤时必须报错并停在原地。
 */
import { expect, test } from './fixtures';
import { backendRpc, resetBaseline, waitForDiagram } from './helpers';

test.describe('无图像前置门禁 (#276)', () => {
  test.use({
    allowlists: {
      consoleError: [/还没有载入图谱/, /Failed to load resource:.*404/],
      notice: [/还没有载入图谱/],
    },
  });

  test('空会话无图像时 #btn-wf-next 禁用，点步骤 2 提示载图且停在步骤 1；载图后恢复可进', async ({
    page,
  }) => {
    await page.goto('/');
    await backendRpc(page, 'core.reset', {});
    await page.reload();
    await expect(page.locator('#btn-wf-next')).toBeVisible({ timeout: 15_000 });

    // 1. 无图像时 #btn-wf-next 必须为 disabled
    await expect(page.locator('#btn-wf-next')).toBeDisabled();

    // 2. 通过顶栏步骤按钮尝试进入步骤 2，必须拦截并留在步骤 1
    const step2Btn = page.locator('.workflow-step-btn[data-step="2"]');
    if ((await step2Btn.count()) > 0) {
      await step2Btn.click();
      await expect(page.locator('.workflow-action-bar__step')).toHaveText('1');
    }

    // 3. 载入默认图谱后恢复可点击，且文案不含「多 ROI」与「+ +」
    await resetBaseline(page);
    await waitForDiagram(page);
    await expect(page.locator('#btn-wf-next')).toBeEnabled();
    const gotoStep2 = page.locator('#btn-goto-step2');
    if ((await gotoStep2.count()) > 0) {
      await expect(gotoStep2).not.toContainText('多 ROI');
    }
    await page.locator('#btn-wf-next').click();
    await expect(page.locator('.workflow-action-bar__step')).toHaveText('2');
    const createRoiBtn = page.locator('#btn-create-roi');
    if ((await createRoiBtn.count()) > 0) {
      await expect(createRoiBtn).not.toContainText('+ +');
    }
  });
});
