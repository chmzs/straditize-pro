import assert from 'node:assert/strict';
import { runBatchDigitize } from './src/core/batchDigitize.ts';

function makeCol(id, name) {
  return { id, name, startX: 0, endX: 50, controlPoints: [] };
}

// 1. 全量完成：依次回调进度并写回每列 controlPoints
{
  const cols = [makeCol('c1', 'Pinus'), makeCol('c2', 'Betula'), makeCol('c3', 'Abies')];
  const events = [];
  const summary = await runBatchDigitize({
    columns: cols,
    showBanner: false,
    digitizeOne: async (taxaId) => ({
      points: [{ id: `pt_${taxaId}`, x: 10, y: 20, type: 'peak' }],
      brokenRows: 1,
      ambiguousRows: 0,
    }),
    onProgress: (done, total, name) => events.push(`${done}/${total}:${name}`),
  });
  assert.equal(summary.completed, 3);
  assert.equal(summary.total, 3);
  assert.equal(summary.aborted, false);
  assert.equal(summary.brokenRows, 3);
  assert.equal(cols[0].controlPoints[0].id, 'pt_c1');
  assert.equal(cols[2].controlPoints[0].id, 'pt_c3');
  assert.ok(events.includes('3/3:Abies'));
}

// 2. 中途取消：第 2 列完成后中止，第 3 列不执行，前 2 列保留
{
  const cols = [makeCol('c1', 'Pinus'), makeCol('c2', 'Betula'), makeCol('c3', 'Abies')];
  const signal = { aborted: false };
  const visited = [];
  const summary = await runBatchDigitize({
    columns: cols,
    signal,
    showBanner: false,
    digitizeOne: async (taxaId) => {
      visited.push(taxaId);
      if (taxaId === 'c2') {
        signal.aborted = true;
      }
      return {
        points: [{ id: `pt_${taxaId}`, x: 12, y: 24, type: 'peak' }],
        brokenRows: 0,
        ambiguousRows: 0,
      };
    },
  });
  assert.deepEqual(visited, ['c1', 'c2']);
  assert.equal(summary.completed, 2);
  assert.equal(summary.aborted, true);
  assert.equal(cols[0].controlPoints.length, 1);
  assert.equal(cols[1].controlPoints.length, 1);
  assert.equal(cols[2].controlPoints.length, 0);
}

console.log('test-batch-digitize: ALL PASSED');
