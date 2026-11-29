import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const { zhCN } = await import('./src/i18n/locales/zh-CN.ts');
const { en } = await import('./src/i18n/locales/en.ts');

// 1. Both locales define app.title and sidebar card labels without CJK in en
assert.ok(zhCN['app.title'] && en['app.title']);
assert.ok(!/[\u4e00-\u9fff]/.test(en['app.title']), `en app.title contains CJK: ${en['app.title']}`);

const sidebarKeys = Object.keys(zhCN).filter((k) => k.startsWith('sidebar.'));
assert.ok(sidebarKeys.length >= 25, `Expected >=25 sidebar.* keys, got ${sidebarKeys.length}`);
for (const k of sidebarKeys) {
  assert.ok(en[k], `Missing English translation for ${k}`);
  assert.ok(!/[\u4e00-\u9fff]/.test(en[k]), `en[${k}] contains CJK: ${en[k]}`);
}

// 2. Sidebar.ts uses t('sidebar.*') instead of hardcoded card labels
const sidebarSrc = readFileSync('./src/components/Sidebar.ts', 'utf8');
for (const forbidden of ['所属组:', 'X 刻度:', '基线范围:', '峰值（实测最大）:', '标定斜率（每像素）:', '锚点总数:']) {
  assert.ok(!sidebarSrc.includes(forbidden), `Hardcoded Chinese left in Sidebar.ts: ${forbidden}`);
}

// 3. i18n/index.ts syncs document.title
const i18nSrc = readFileSync('./src/i18n/index.ts', 'utf8');
assert.ok(i18nSrc.includes("document.title = t('app.title')"), 'i18n/index.ts must update document.title');

console.log('test-sidebar-i18n-and-title: all assertions passed');
