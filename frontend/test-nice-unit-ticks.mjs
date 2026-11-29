import assert from 'node:assert/strict';
import { niceUnitTickStep } from './src/core/unitTickStep.ts';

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

console.log('test-nice-unit-ticks: all assertions passed');
