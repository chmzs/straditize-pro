import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { canAutoDetectCandidates } from './src/services/workflowGuards.ts';

const source = readFileSync(new URL('./src/services/WorkflowController.ts', import.meta.url), 'utf8');
assert.match(source, /if\s*\(\s*canAutoDetectCandidates\(this\.canvasComponent\.data\)\s*\)/);

assert.equal(canAutoDetectCandidates(null), false);
assert.equal(canAutoDetectCandidates({ imageSrc: '', rois: [] }), false);
assert.equal(canAutoDetectCandidates({ imageSrc: 'data:image/png;base64,AA==', rois: [] }), false);
assert.equal(canAutoDetectCandidates({ imageSrc: '', rois: [{ id: 'roi_1' }] }), false);
assert.equal(
  canAutoDetectCandidates({ imageSrc: 'data:image/png;base64,AA==', rois: [{ id: 'roi_1' }] }),
  true,
);

console.log('test-step5-zerostate-guard: all assertions passed');
