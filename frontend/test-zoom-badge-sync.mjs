import assert from 'node:assert/strict';
import { Viewport } from './src/core/Viewport.ts';

// 模拟无 DOM 环境下的 window.devicePixelRatio
globalThis.window = { devicePixelRatio: 1 };

const vp = new Viewport();
const observed = [];
const unsubscribe = vp.subscribeScale((s) => observed.push(s));

// 1. fitToScreen 应触发订阅回调
vp.fitToScreen(1000, 800, 2000, 1600, 40);
assert.equal(observed.length, 1, 'fitToScreen should notify scale listener');
assert.ok(Math.abs(observed[0] - vp.scale) < 1e-9);

// 2. 相同参数再次 fitToScreen（scale 未变）不应重复触发
vp.fitToScreen(1000, 800, 2000, 1600, 40);
assert.equal(observed.length, 1, 'unchanged scale should not notify');

// 3. reset100 (Ctrl+1) 应触发订阅回调并回到 1.0
vp.reset100(1000, 800, 2000, 1600);
assert.equal(observed.length, 2, 'reset100 should notify scale listener');
assert.equal(observed[1], 1.0);

// 4. zoomAt 应触发订阅回调
vp.zoomAt({ x: 500, y: 400 }, 1.25);
assert.equal(observed.length, 3, 'zoomAt should notify scale listener');
assert.equal(observed[2], 1.25);

// 5. zoomStepAt 应触发订阅回调
vp.zoomStepAt({ x: 500, y: 400 }, true, false);
assert.equal(observed.length, 4, 'zoomStepAt should notify scale listener');
assert.equal(observed[3], 1.5);

// 6. focusWorldPoint 应触发订阅回调
vp.focusWorldPoint({ x: 100, y: 200 }, 1000, 800, 2.0);
assert.equal(observed.length, 5, 'focusWorldPoint should notify scale listener');
assert.equal(observed[4], 2.0);

// 7. 取消订阅后不再收到通知
unsubscribe();
vp.reset100(1000, 800, 2000, 1600);
assert.equal(observed.length, 5, 'unsubscribed listener should not be called');

console.log('test-zoom-badge-sync: all 7 assertions passed');
