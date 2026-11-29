import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { syncCanvasDpr } from './src/components/ocr/OcrCropperCanvas.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

// 1. syncCanvasDpr scales backing store by DPR and sets matching transform
{
  let transformArgs = null;
  const fakeCanvas = {
    width: 0,
    height: 0,
    getBoundingClientRect: () => ({ width: 581, height: 89 }),
  };
  const fakeCtx = {
    setTransform: (...args) => {
      transformArgs = args;
    },
  };
  const res = syncCanvasDpr(fakeCanvas, fakeCtx, 2);
  assert.equal(fakeCanvas.width, 1162);
  assert.equal(fakeCanvas.height, 178);
  assert.deepEqual(transformArgs, [2, 0, 0, 2, 0, 0]);
  assert.deepEqual(res, { width: 581, height: 89, dpr: 2 });
}

// 2. Both renderCropCanvas and renderRotatedPreview in OcrCropperCanvas.ts use syncCanvasDpr
{
  const src = fs.readFileSync(path.join(__dirname, 'src/components/ocr/OcrCropperCanvas.ts'), 'utf8');
  const cropIdx = src.indexOf('public renderCropCanvas()');
  const rotIdx = src.indexOf('public renderRotatedPreview()');
  assert.ok(cropIdx !== -1 && rotIdx > cropIdx);
  assert.ok(src.slice(cropIdx, rotIdx).includes('syncCanvasDpr('));
  assert.ok(src.slice(rotIdx).includes('syncCanvasDpr('));
}

console.log('test-ocr-canvas-dpr: all assertions passed');
