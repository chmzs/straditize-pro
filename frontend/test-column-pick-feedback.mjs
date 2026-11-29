import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const src = fs.readFileSync(path.join(__dirname, 'src/components/steps/XTicksPanel.ts'), 'utf8');

// 1. btn-confirm-column-pick must be disabled with explanatory title when 0 columns picked
assert.ok(
  src.includes("columnPick.ids.length === 0 ? 'disabled' : ''"),
  'confirm button must be disabled when 0 columns are picked'
);
assert.ok(
  src.includes('请先在画布上点选至少一列'),
  'confirm button must explain why it is disabled / notify when 0 columns are picked'
);

// 2. Handler must notify instead of silently returning when picked.length === 0
const idx = src.indexOf('if (picked.length === 0)');
assert.ok(idx !== -1);
const snippet = src.slice(idx, idx + 120);
assert.ok(snippet.includes('notify('), 'empty pick handler must notify instead of silent return');

console.log('test-column-pick-feedback: all assertions passed');
