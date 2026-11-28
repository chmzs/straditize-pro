import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const draftSrc = readFileSync('./src/app/draftRecovery.ts', 'utf8');
const mainSrc = readFileSync('./src/main.ts', 'utf8');

// 1. Draft recovery banner must not sit at top: 48px (which overlaps the workflow step pills)
assert.ok(!draftSrc.includes('top: 48px'), 'draftRecovery banner must not overlap workflow bar at top: 48px');
assert.ok(draftSrc.includes('top: 96px'), 'draftRecovery banner should sit below workflow bar');

// 2. Draft recovery and startup reload both restore workflow stage and project name
assert.ok(
  draftSrc.includes('restoreStageForData?.(data)'),
  'draftRecovery must restore workflow stage after restoreDraft'
);
assert.ok(
  mainSrc.includes('restoreStageForData:'),
  'main.ts must wire restoreStageForData with inferProjectStage'
);
assert.ok(
  mainSrc.includes('const restoredStage = inferProjectStage(initialData)'),
  'main.ts must infer and restore workflow stage on reload when backend already has data'
);

console.log('test-draft-recovery-stage: all assertions passed');
