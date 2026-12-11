// 控制点写回：x 必须钳到**当前** 0 点（resolveColumnScale(col).px0）。
//
// 缺陷背景：前端镜像里的 x 来自上一次标定；用户改标定后 0 点右移，旧 x 落在新 0 点
// 左侧，后端拒绝（-32602 读数不能为负）→ 整列写回失败，导出停在旧值。
// e2e 实测现场：「该列 0 点在 x=324，你给的点（row 511, x=319）在它左侧」。
//
// 判别力（反向验证）：
//   - 把 clampToZeroPoint 改成恒等函数 → 第 1 组变红；
//   - 把 controlPointsForWriteback 的行号取整改回原值 → 第 4 组变红。
//
// 运行：node --experimental-strip-types test-control-point-writeback.mjs
import assert from 'node:assert';

const { clampToZeroPoint, controlPointsForWriteback, deduplicateControlPointsByRow } = await import(
  './src/core/controlPointWriteback.ts'
);

console.log('--- 控制点写回 0 点钳制测试 ---');

const ZERO = 324;

// 1. 陈旧值（标定前的 x）必须抬到 0 点
assert.equal(clampToZeroPoint(319, ZERO), 324, '319 在 0 点左侧，必须抬到 324');
// 2. 恰在 0 点：允许（丰度 0 是合法读数）
assert.equal(clampToZeroPoint(324, ZERO), 324);
// 3. 用户点/拖的位置（≥ 0 点）原样返回，不被悄悄挪动
assert.equal(clampToZeroPoint(400, ZERO), 400);
assert.equal(clampToZeroPoint(324.5, ZERO), 324.5);
// 4. 整列载荷：行取整、x 钳制、manual 缺省 true
const payload = controlPointsForWriteback(
  [
    { x: 319, y: 511.4 },
    { x: 400, y: 520.6, isManual: false },
  ],
  ZERO
);
assert.deepEqual(payload, [
  { row: 511, x: 324, manual: true },
  { row: 521, x: 400, manual: false },
]);
// 5. 保留可选 source 字段（夸大列内/外点切换写回依赖它）
const payloadWithSource = controlPointsForWriteback(
  [
    { x: 350, y: 100, isManual: true, source: 'main_1x' },
    { x: 380, y: 120, isManual: false, source: 'exagg_5x' },
  ],
  ZERO
);
assert.deepEqual(payloadWithSource, [
  { row: 100, x: 350, manual: true, source: 'main_1x' },
  { row: 120, x: 380, manual: false, source: 'exagg_5x' },
]);
// 6. 非有限值不参与钳制（避免 NaN 传成 NaN 之外的东西）
assert.ok(Number.isNaN(clampToZeroPoint(Number.NaN, ZERO)));

// 7. 同行去重不变量：无论数组前后顺序，人工点优先于自动点；指定 preferredId 时胜出旧人工点
const deduped1 = deduplicateControlPointsByRow([
  { id: 'manual_new', x: 420, y: 150, isManual: true },
  { id: 'auto_old', x: 350, y: 150.2, isManual: false },
  { id: 'auto_top', x: 325, y: 100, isManual: false },
]);
assert.equal(deduped1.length, 2);
assert.equal(deduped1[0].id, 'auto_top');
assert.equal(deduped1[1].id, 'manual_new');
assert.equal(deduped1[1].x, 420);

const deduped2 = deduplicateControlPointsByRow(
  [
    { id: 'm1', x: 380, y: 200, isManual: true },
    { id: 'm2', x: 410, y: 200, isManual: true },
  ],
  'm1'
);
assert.equal(deduped2.length, 1);
assert.equal(deduped2[0].id, 'm1');
assert.equal(deduped2[0].x, 380);

const dedupPayload = controlPointsForWriteback(
  [
    { id: 'm', x: 450, y: 180, isManual: true },
    { id: 'a', x: 340, y: 180, isManual: false },
  ],
  ZERO
);
assert.deepEqual(dedupPayload, [{ row: 180, x: 450, manual: true }]);

console.log('OK：写回载荷已按当前 0 点钳制且同行去重优先级正确');
