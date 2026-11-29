import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.window = { devicePixelRatio: 1 };
const { Viewport } = await import('./src/core/Viewport.ts');

// 1. Viewport.focusWorldPoint zooms to targetScale and centers the world point
const vp = new Viewport();
vp.scale = 0.2;
vp.panX = 60;
vp.panY = 160;
vp.focusWorldPoint({ x: 941, y: 316 }, 1200, 800, 2.0);
assert.equal(vp.scale, 2.0);
assert.equal(vp.panX, 1200 / 2 - 941 * 2.0);
assert.equal(vp.panY, 800 / 2 - 316 * 2.0);

// 2. GeologyCanvas.onDoubleClick must call focusWorldPoint when an anchor is hit
const src = readFileSync('./src/components/GeologyCanvas.ts', 'utf8');
const idx = src.indexOf('private onDoubleClick(');
assert.ok(idx !== -1, 'onDoubleClick not found');
const body = src.slice(idx, idx + 600);
assert.ok(
  body.includes('this.focusWorldPoint({ x: pt.x, y: pt.y }'),
  'onDoubleClick must invoke this.focusWorldPoint({ x: pt.x, y: pt.y }, ...)'
);

console.log('test-dblclick-focus-anchor: all assertions passed');
