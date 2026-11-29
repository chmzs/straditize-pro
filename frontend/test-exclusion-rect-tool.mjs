import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ExclusionToolStrategy } from './src/core/tools/ExclusionToolStrategy.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// 1. ExclusionToolStrategy: short drag must not commit
{
  const strat = new ExclusionToolStrategy();
  let committed = null;
  const notices = [];
  const ctx = {
    data: { imageWidth: 2000, imageHeight: 1000 },
    viewport: { scale: 1 },
    requestRender: () => {},
    notifyNotice: (m) => notices.push(m),
    commitExclusionRect: (r) => {
      committed = r;
    },
  };
  assert.equal(strat.mode, 'exclusion');
  assert.equal(strat.onMouseDown({ button: 0 }, { x: 100, y: 100 }, { x: 100, y: 100 }, ctx), true);
  assert.equal(strat.hasActiveDrag(), true);
  strat.onMouseMove({}, { x: 101, y: 101 }, { x: 101, y: 101 }, { x: 1, y: 1 }, ctx);
  strat.onMouseUp({}, { x: 101, y: 101 }, { x: 101, y: 101 }, ctx);
  assert.equal(strat.hasActiveDrag(), false);
  assert.equal(committed, null, 'short drag must not commit exclusion rect');
  assert.equal(notices.length, 1);
}

// 2. ExclusionToolStrategy: valid drag commits clamped rounded rect
{
  const strat = new ExclusionToolStrategy();
  let committed = null;
  const ctx = {
    data: { imageWidth: 2000, imageHeight: 1000 },
    viewport: { scale: 1 },
    requestRender: () => {},
    notifyNotice: () => {},
    commitExclusionRect: (r) => {
      committed = r;
    },
  };
  strat.onMouseDown({ button: 0 }, { x: 300, y: 400 }, { x: 300, y: 400 }, ctx);
  strat.onMouseMove({}, { x: 120, y: 150 }, { x: 120, y: 150 }, { x: -180, y: -250 }, ctx);
  strat.onMouseUp({}, { x: 120, y: 150 }, { x: 120, y: 150 }, ctx);
  assert.deepEqual(committed, { x0: 120, y0: 150, x1: 300, y1: 400 });
}

// 3. InspectorBridge.onAddExclusionRect enters exclusion mode without fabricating region
{
  const bridgeSrc = fs.readFileSync(path.join(__dirname, 'src/services/InspectorBridge.ts'), 'utf8');
  const start = bridgeSrc.indexOf('onAddExclusionRect:');
  const end = bridgeSrc.indexOf('onDeleteExclusionRegion:', start);
  assert.ok(start !== -1 && end > start);
  const block = bridgeSrc.slice(start, end);
  assert.ok(block.includes("setToolMode('exclusion')"), 'must enter exclusion tool mode');
  assert.ok(!block.includes('exclusion_regions.push'), 'must not fabricate exclusion region on click');
  assert.ok(!block.includes("setToolMode('linefix')"), 'must not switch to linefix brush');
}

// 4. CleanupPanel renders exclusion list & delete button
{
  const panelSrc = fs.readFileSync(path.join(__dirname, 'src/components/steps/CleanupPanel.ts'), 'utf8');
  assert.ok(panelSrc.includes('btn-delete-exclusion'), 'CleanupPanel must render delete button for exclusion regions');
  assert.ok(panelSrc.includes('onDeleteExclusionRegion'), 'CleanupPanel must wire onDeleteExclusionRegion');
}

console.log('test-exclusion-rect-tool: all 4 assertions passed');
