import assert from 'node:assert/strict';
import { hitTestSampleHorizon } from './src/components/canvas/SampleOverlay.ts';
import { SelectToolStrategy } from './src/core/tools/SelectToolStrategy.ts';
import { STAGE } from './src/core/WorkflowStage.ts';

const vp = { scale: 2, showSamples: true }; // 4 screen px == 2 world px

const baseData = {
  rois: [{ id: 'r1', xlim: [100, 500], ylim: [50, 400] }],
  active_roi_id: 'r1',
  columns: [],
  samples: [
    { row_px: 120, depth: 10, source: 'auto' },
    { row_px: 200, depth: 20, source: 'manual' },
  ],
};

// 1. Visibility gates
assert.equal(
  hitTestSampleHorizon({ x: 250, y: 120 }, baseData, vp, STAGE.CLEANUP),
  null,
  'step 5 should not hit sample horizons'
);
vp.showSamples = false;
assert.equal(
  hitTestSampleHorizon({ x: 250, y: 120 }, baseData, vp, STAGE.SPEARS_AND_SAMPLES),
  null,
  'hidden samples should not hit'
);
vp.showSamples = true;

// 2. X bounds and ±4 screen px tolerance (2 world px at scale=2)
assert.equal(
  hitTestSampleHorizon({ x: 50, y: 120 }, baseData, vp, STAGE.SPEARS_AND_SAMPLES),
  null,
  'outside ROI X should not hit'
);
assert.equal(
  hitTestSampleHorizon({ x: 250, y: 123 }, baseData, vp, STAGE.SPEARS_AND_SAMPLES),
  null,
  '3 world px (> 4/2 = 2) should miss'
);
const hit = hitTestSampleHorizon({ x: 250, y: 121.5 }, baseData, vp, STAGE.SPEARS_AND_SAMPLES);
assert.ok(hit, '1.5 world px (<= 2) should hit');
assert.equal(hit.index, 0);

// 3. SelectToolStrategy: bare blank click clears selection (does NOT add); Shift+click adds, Alt+click deletes
const strategy = new SelectToolStrategy();
const added = [];
const deleted = [];

const makeCtx = (stage, hitCol = null) => ({
  data: { ...baseData, selectedEntity: null },
  viewport: vp,
  workflowStage: stage,
  toolMode: 'select',
  requestRender: () => {},
  notifyNotice: () => {},
  updateCursor: () => {},
  setSelectedGeometryId: () => {},
  findHitGeometry: () => null,
  findHitAnchor: () => null,
  findHitBoundary: () => null,
  findHitColumn: () => hitCol,
  isWithinDiagramBounds: (pt) =>
    pt.x >= 100 && pt.x <= 500 && pt.y >= 50 && pt.y <= 400,
  callbacks: {
    onSampleAdd: (rowPx) => added.push(rowPx),
    onSampleDelete: (idx) => deleted.push(idx),
  },
});

// Bare blank click in Step 7 (no Shift) -> must NOT add sample (prevents accidental clicks)
strategy.onMouseDown(
  { button: 0, altKey: false, shiftKey: false },
  { x: 0, y: 0 },
  { x: 250, y: 310.4 },
  makeCtx(STAGE.SPEARS_AND_SAMPLES)
);
assert.deepEqual(added, [], 'bare blank click must not insert sample');

// Shift+Click in blank space in Step 7 -> adds sample
strategy.onMouseDown(
  { button: 0, altKey: false, shiftKey: true },
  { x: 0, y: 0 },
  { x: 250, y: 310.4 },
  makeCtx(STAGE.SPEARS_AND_SAMPLES)
);
assert.deepEqual(added, [310]);

// Click inside a column -> selects column, does NOT add sample
strategy.onMouseDown(
  { button: 0, altKey: false, shiftKey: false },
  { x: 0, y: 0 },
  { x: 250, y: 310 },
  makeCtx(STAGE.SPEARS_AND_SAMPLES, { id: 'c1', name: 'Pinus' })
);
assert.deepEqual(added, [310], 'clicking inside a column must not insert sample');

// Shift+Click inside a column -> inserts sample at worldPt.y
strategy.onMouseDown(
  { button: 0, altKey: false, shiftKey: true },
  { x: 0, y: 0 },
  { x: 250, y: 325.2 },
  makeCtx(STAGE.SPEARS_AND_SAMPLES, { id: 'c1', name: 'Pinus' })
);
assert.deepEqual(added, [310, 325]);

// Alt+Click on existing sample -> deletes even inside column
strategy.onMouseDown(
  { button: 0, altKey: true },
  { x: 0, y: 0 },
  { x: 250, y: 201 },
  makeCtx(STAGE.SPEARS_AND_SAMPLES, { id: 'c1', name: 'Pinus' })
);
assert.deepEqual(deleted, [1]);

console.log('test-sample-overlay-hit-test: all assertions passed');
