import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { localizeBackendDetail } from './src/i18n/backendDetailLocalizer.ts';

// 1. Known internal English RPC messages are localized to actionable Chinese messages
const localizedImg = localizeBackendDetail('No image loaded. Please call core.loadImage first.', 'zh-CN');
assert.ok(localizedImg.includes('还没有载入图谱'), `Expected Chinese prompt, got: ${localizedImg}`);
assert.ok(!localizedImg.includes('core.loadImage'), `Should hide internal RPC name: ${localizedImg}`);

const localizedEn = localizeBackendDetail('No image loaded. Please call core.loadImage first.', 'en');
assert.ok(!localizedEn.includes('core.loadImage'), `English prompt should hide internal RPC name: ${localizedEn}`);

// 2. Specific Chinese backend messages pass through untouched
const chineseDetail = "列 'col26' 墨迹像素为 0，请检查排除区。";
assert.equal(localizeBackendDetail(chineseDetail, 'zh-CN'), chineseDetail);

// 3. WorkflowController guards CLEANUP against zero-state (no image / no ROI)
const wfSrc = readFileSync('./src/services/WorkflowController.ts', 'utf8');
assert.ok(
  wfSrc.includes('if (!hasImage || rois.length === 0)'),
  'WorkflowController must guard STAGE.CLEANUP when image or ROI is missing'
);

console.log('test-error-localization: all assertions passed');
