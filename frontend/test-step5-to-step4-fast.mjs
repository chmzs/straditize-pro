import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// 1. Toolbar.ts 点击步骤按钮不得在 onStepClick 之前提前高亮步骤条
const toolbarSrc = fs.readFileSync(path.join(__dirname, 'src/components/Toolbar.ts'), 'utf8');
const stepBtnStart = toolbarSrc.indexOf("querySelectorAll('.workflow-step-btn')");
const stepBtnEnd = toolbarSrc.indexOf("querySelector('#btn-fit')", stepBtnStart);
assert.ok(stepBtnStart !== -1 && stepBtnEnd > stepBtnStart);
const stepBtnBlock = toolbarSrc.slice(stepBtnStart, stepBtnEnd);
assert.ok(
  !stepBtnBlock.includes('this.setWorkflowStep('),
  'Toolbar step click must not pre-highlight step before WorkflowController settles'
);

// 2. ToolbarBridge.ts onStepClick 不得用切换前的 getCurrentStage() 发错误提示
const bridgeSrc = fs.readFileSync(path.join(__dirname, 'src/services/ToolbarBridge.ts'), 'utf8');
const onStepClickStart = bridgeSrc.indexOf('onStepClick:');
const onStepClickEnd = bridgeSrc.indexOf('onShutdown:', onStepClickStart);
assert.ok(onStepClickStart !== -1 && onStepClickEnd > onStepClickStart);
const onStepClickBlock = bridgeSrc.slice(onStepClickStart, onStepClickEnd);
assert.ok(
  !onStepClickBlock.includes('getCurrentStage()'),
  'ToolbarBridge.onStepClick must not read stale getCurrentStage() before async transition completes'
);

// 3. WorkflowController.ts STAGE.SPLIT 已有 columns 时必须跳过 getDiagramData() 与 loadNewDiagram()
const controllerSrc = fs.readFileSync(path.join(__dirname, 'src/services/WorkflowController.ts'), 'utf8');
const splitStart = controllerSrc.indexOf('targetStage === STAGE.SPLIT');
const cleanupStart = controllerSrc.indexOf('targetStage === STAGE.CLEANUP', splitStart);
assert.ok(splitStart !== -1 && cleanupStart > splitStart);
const splitBlock = controllerSrc.slice(splitStart, cleanupStart);
assert.ok(
  splitBlock.includes('(this.canvasComponent.data.columns ?? []).length === 0'),
  'STAGE.SPLIT must short-circuit getDiagramData/loadNewDiagram when columns already exist'
);

// 4. WorkflowController.ts STAGE.SPLIT 失败时必须同时恢复 #btn-wf-next 的文字，且 action bar 不重复渲染编号 (#137)
assert.ok(
  splitBlock.includes('prevNextText') && splitBlock.includes('wfNextBtn.textContent = prevNextText'),
  'STAGE.SPLIT catch block must restore wfNextBtn.textContent on failure'
);
const barStart = controllerSrc.indexOf('updateWorkflowBar(): void');
assert.ok(barStart !== -1);
const barBlock = controllerSrc.slice(barStart);
assert.ok(
  barBlock.includes('workflow.name${this.currentStage}') && !barBlock.includes('meta.stepName'),
  'workflowActionBar must render unnumbered workflow.name alongside workflow-action-bar__step'
);

console.log('test-step5-to-step4-fast: all 5 regression guards passed');
