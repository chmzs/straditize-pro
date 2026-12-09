import assert from 'node:assert/strict';
import { niceUnitTickStep, unitTickPositions } from './src/core/unitTickStep.ts';

// 1. 0.4 %/px => cellPx=2.5px: at 100% zoom, 18 / 2.5 = 7.2 => step 10 (25px screen gap)
assert.equal(niceUnitTickStep(2.5, 1.0), 10);

// 2. At 28% zoom (typical full-diagram view): 18 / (2.5 * 0.28) = 25.7 => step 50 (35px screen gap)
assert.equal(niceUnitTickStep(2.5, 0.28), 50);

// 3. At 800% zoom (close-up inspection): 18 / (2.5 * 8) = 0.9 => step 1
assert.equal(niceUnitTickStep(2.5, 8.0), 1);

// 4. Coarse scale where 1 unit is already >= 18px (e.g., 25px/unit at 100% zoom) => step 1
assert.equal(niceUnitTickStep(25, 1.0), 1);

// 5. Resulting screen spacing is always >= minScreenGapPx
for (const cellPx of [0.5, 1, 2.5, 5, 12, 40]) {
  for (const scale of [0.25, 0.5, 1.0, 2.0]) {
    const step = niceUnitTickStep(cellPx, scale, 18);
    assert.ok(
      step * cellPx * scale >= 18 - 1e-9,
      `screen spacing must be >= 18px for cellPx=${cellPx}, scale=${scale}, got step=${step}`
    );
  }
}

// 6. 计数型刻度（图上标 200/400/800）：一个单位只占 0.25px，
//    `niceUnitTickStep` 应把步长抬到 100 单位 / 25px，列内必须真的画出蓝线。
//    回归点：绘制侧曾用硬门槛 `cellPx > 0.5` 拦掉这类列，表现是"标定完不显示刻度线"。
{
  const positions = unitTickPositions(100, 350, 0.25, 1.0);
  assert.ok(positions.length > 0, 'cellPx=0.25 必须画出刻度线（旧门槛会返回 0 条）');
  for (let i = 1; i < positions.length; i += 1) {
    assert.ok(
      (positions[i] - positions[i - 1]) * 1.0 >= 18 - 1e-9,
      '相邻蓝线屏幕间距必须 >= 18px'
    );
  }
  for (const x of positions) {
    assert.ok(x > 100 && x <= 350.5, `刻度位置 ${x} 必须落在 (0点, 列右缘] 内`);
  }
}

// 7. 列窄于一个步长时返回空（不是错误：本列确实放不下一根完整的刻度间距）
assert.deepEqual(unitTickPositions(100, 110, 0.25, 1.0), []);

// 8. 退化输入不抛异常、不画线
assert.deepEqual(unitTickPositions(100, 350, 0, 1.0), []);
assert.deepEqual(unitTickPositions(100, 350, Number.NaN, 1.0), []);
assert.deepEqual(unitTickPositions(300, 100, 0.25, 1.0), []);

console.log('test-nice-unit-ticks: all assertions passed');