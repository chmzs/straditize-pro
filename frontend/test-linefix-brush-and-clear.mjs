import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { LineFixToolStrategy } from './src/core/tools/LineFixToolStrategy.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// 1. LineFixToolStrategy: radius is configurable and clamped to [2, 60]
{
  const strat = new LineFixToolStrategy();
  assert.equal(strat.brushRadiusScreen, 12);
  strat.setBrushRadiusScreen(6);
  assert.equal(strat.brushRadiusScreen, 6);
  strat.setBrushRadiusScreen(1);
  assert.equal(strat.brushRadiusScreen, 2);
  strat.setBrushRadiusScreen(120);
  assert.equal(strat.brushRadiusScreen, 60);
}

// 2. CleanupManager.clearLineFixStrokes must switch tool mode back to 'select'
{
  const mgrSrc = fs.readFileSync(path.join(__dirname, 'src/services/CleanupManager.ts'), 'utf8');
  const start = mgrSrc.indexOf('clearLineFixStrokes()');
  const end = mgrSrc.indexOf('runCleanupAction(', start);
  assert.ok(start !== -1 && end > start);
  const block = mgrSrc.slice(start, end);
  assert.ok(block.includes("setToolMode('select')"), 'clearLineFixStrokes must return to select mode');
}

// 3. CleanupPanel renders brush radius slider wired to onSetLineFixBrushRadius
{
  const panelSrc = fs.readFileSync(path.join(__dirname, 'src/components/steps/CleanupPanel.ts'), 'utf8');
  assert.ok(panelSrc.includes('inp-linefix-radius'));
  assert.ok(panelSrc.includes('onSetLineFixBrushRadius'));
}

console.log('test-linefix-brush-and-clear: all 3 assertions passed');
