// 真实模块测试：直接 import src/components/ocr/OcrMatchNotice.ts 的纯函数。
//
// 为什么这条判据放在这里而不是 Playwright 里：
// 「配对成功时不得出现提示」这个反向对照，在真实后端上**找不到样本**——实测两张
// 内置图都是 matched=false（fig3 22 列/22 标签、hoya 28 列/30 标签）。在后端没有
// 成功样本的情况下，唯一诚实的做法是：拿**构造的载荷**去喂真实渲染函数，断言
// matched=true → 空串、matched=false → 有内容。两者都跑同一个函数，所以"空串"
// 不可能是因为函数压根不渲染。
//
// 运行：node --experimental-strip-types test-ocr-match-notice.mjs
import assert from 'node:assert';

const { computeOcrMatchNotice, renderOcrMatchNotice } = await import(
  './src/components/ocr/OcrMatchNotice.ts'
);
const {
  findMatchedLabelForColumn,
  parseBatchTaxonNames,
  shiftColumnAssignments,
  collectNewCustomTaxaEntries,
  computeOcrCacheSignature,
} = await import('./src/components/ocr/OcrReviewTable.ts');

console.log('--- 运行 OCR 配对提示 真实模块测试 ---');

const labels = [{ id: 'label_001' }, { id: 'label_002' }];

// ---- 1. 配对成功 → 不提示（反向对照）--------------------------------------
const success = computeOcrMatchNotice(
  { matched: true, ambiguous: [], assigned: { label_001: 'roi_1_col01' } },
  labels,
  0
);
assert.equal(success.visible, false, 'matched=true 时不得显示提示');
assert.equal(renderOcrMatchNotice(success), '', 'matched=true 时必须渲染空串');

// ---- 2. 配对失败 → 必须提示，且文案说清三件事 -------------------------------
const failed = computeOcrMatchNotice(
  { matched: false, ambiguous: ['a', 'b', 'c'], assigned: {} },
  labels,
  2
);
assert.equal(failed.visible, true, 'matched=false 时必须有提示');
const html = renderOcrMatchNotice(failed);
assert.ok(html.includes('未能全部自动对应到列'), '文案必须说明没自动对上');
assert.ok(html.includes('识别到 <strong>2</strong> 个标签'), '文案必须报出识别到的标签数');
assert.ok(html.includes('3 个标签落在列边界上'), '文案必须报出歧义标签数');
assert.ok(html.includes('<strong>2</strong> 列完全没有识别到标签'), '文案必须报出无标签列数');
assert.ok(html.includes('输入'), '文案必须给出手工填写这条路径');
assert.ok(html.includes('采纳'), '文案必须说明勾选框会自动启用');
assert.ok(html.includes('data-ocr-match="failed"'), '必须带可断言的判定属性');

// ---- 3. 没有识别到任何标签 → 不提示（那是另一条错误路径，不该被冒充）--------
const empty = computeOcrMatchNotice({ matched: false, ambiguous: [], assigned: {} }, [], 0);
assert.equal(empty.visible, false, '零标签时不得显示本提示');
assert.equal(renderOcrMatchNotice(empty), '', '零标签时必须渲染空串');

// ---- 4. reconciliation 缺失 → 视为未配对，仍要提示 -------------------------
const noRecon = computeOcrMatchNotice(undefined, labels, 1);
assert.equal(noRecon.visible, true, '后端没给 reconciliation 时也应提示（不能静默）');

// ---- 5. 状态色只用语义 token，不得出现裸 hex / emoji ------------------------
assert.ok(html.includes('--status-warning'), '必须使用语义状态色 --status-warning');
assert.ok(!/#[0-9a-fA-F]{3,8}\b/.test(html), `提示里不得出现裸 hex 颜色: ${html}`);
// 覆盖性 emoji 检测（BMP + 常见符号区）
assert.ok(
  !/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(html),
  '提示里不得用 emoji 充当语义'
);

// ---- 6. 填表匹配不得抢占已归属其他列的标签 ----------------------------------
const col1 = { id: 'col_1', startX: 166, endX: 211 };
const col2 = { id: 'col_2', startX: 211, endX: 319 };
const assignedLabels = [
  {
    id: 'label_001',
    ocr_text: 'Pinus',
    suggested_name: 'Pinus',
    suggested_zh: '松属',
    group: '针叶树木 (Conifer)',
    confidence: 0.99,
    status: 'auto',
    bbox: [[220, 100]],
    anchor_x: 220,
    anchor_y: 100,
    associated_column_id: 'col_2',
    associated_column_index: 1,
  },
  {
    id: 'label_002',
    ocr_text: 'BoundaryLabel',
    suggested_name: 'Tsuga',
    suggested_zh: '铁杉属',
    group: '针叶树木 (Conifer)',
    confidence: 0.95,
    status: 'auto',
    bbox: [[205, 100]],
    anchor_x: 205, // 故意落在 col1 区间内，但后端已明确归属 col_3
    anchor_y: 100,
    associated_column_id: 'col_3',
    associated_column_index: 2,
  },
];
assert.equal(
  findMatchedLabelForColumn(assignedLabels, col1, 0),
  undefined,
  'Col 1 漏识时必须保持未匹配（保留默认 col01），不得抢占已归属其他列的标签'
);
assert.equal(
  findMatchedLabelForColumn(assignedLabels, col2, 1)?.suggested_name,
  'Pinus',
  'Col 2 必须精确命中归属自身的 Pinus'
);

console.log('✔ OCR 配对提示与防错位填表 6 组断言全部通过');

// ---- 7. 局部选中上下移（1）--------------------------------------------------
const shiftCols = [
  { id: 'c1', name: 'col01', startX: 0, endX: 50 },
  { id: 'c2', name: 'col02', startX: 50, endX: 100 },
  { id: 'c3', name: 'col03', startX: 100, endX: 150 },
  { id: 'c4', name: 'col04', startX: 150, endX: 200 },
  { id: 'c5', name: 'col05', startX: 200, endX: 250 },
];
const shiftLabels = [
  { id: 'l1', ocr_text: 'Picea', suggested_name: 'Picea', suggested_zh: '', group: '', confidence: 1, status: 'auto', bbox: [], anchor_x: 10, anchor_y: 10, associated_column_id: 'c1', associated_column_index: 0, accepted: true },
  { id: 'l2', ocr_text: 'Pinus', suggested_name: 'Pinus', suggested_zh: '', group: '', confidence: 1, status: 'auto', bbox: [], anchor_x: 60, anchor_y: 10, associated_column_id: 'c2', associated_column_index: 1, accepted: true },
  { id: 'l3', ocr_text: 'Tsuga', suggested_name: 'Tsuga', suggested_zh: '', group: '', confidence: 1, status: 'auto', bbox: [], anchor_x: 110, anchor_y: 10, associated_column_id: 'c3', associated_column_index: 2, accepted: true },
  { id: 'l4', ocr_text: 'Betula', suggested_name: 'Betula', suggested_zh: '', group: '', confidence: 1, status: 'auto', bbox: [], anchor_x: 160, anchor_y: 10, associated_column_id: 'c4', associated_column_index: 3, accepted: true },
  { id: 'l5', ocr_text: 'Corylus', suggested_name: 'Corylus', suggested_zh: '', group: '', confidence: 1, status: 'auto', bbox: [], anchor_x: 210, anchor_y: 10, associated_column_id: 'c5', associated_column_index: 4, accepted: true },
];
// 只选中中间 c2, c3, c4（索引 1, 2, 3）下移 1 格
assert.equal(shiftColumnAssignments(shiftLabels, shiftCols, [1, 2, 3], 1), true);
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[0], 0)?.suggested_name, 'Picea', '未选中的 c1 不动');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[1], 1), undefined, 'c2 应空出');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[2], 2)?.suggested_name, 'Pinus', 'Pinus 应下移到 c3');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[3], 3)?.suggested_name, 'Tsuga', 'Tsuga 应下移到 c4');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[4], 4)?.suggested_name, 'Corylus', '未选中的 c5 不动');

// 再在 [1, 2, 3] 上移 1 格
assert.equal(shiftColumnAssignments(shiftLabels, shiftCols, [1, 2, 3], -1), true);
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[1], 1)?.suggested_name, 'Pinus', '上移后 c2 恢复 Pinus');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[2], 2)?.suggested_name, 'Tsuga', '上移后 c3 恢复 Tsuga');
assert.equal(findMatchedLabelForColumn(shiftLabels, shiftCols[3], 3), undefined, '上移后末尾选中槽位 c4 空出');

// ---- 8. 批量粘贴解析（2）--------------------------------------------------
assert.deepEqual(
  parseBatchTaxonNames('1. Picea, 2) Pinus;\nTsuga，Betula\tCorylus'),
  ['Picea', 'Pinus', 'Tsuga', 'Betula', 'Corylus'],
  '批量粘贴必须支持序号剥离与多种分隔符'
);

// ---- 9. 未收录/手改学名入词典收集（3）--------------------------------------
const dictLabels = [
  { id: 'd1', ocr_text: 'Myricaria', suggested_name: 'Myricaria', suggested_zh: '', group: '未分类', confidence: 0.9, status: 'unrecognized', bbox: [], anchor_x: 10, anchor_y: 10, associated_column_id: 'c1', associated_column_index: 0 },
  { id: 'd2', ocr_text: 'Pinus', suggested_name: 'Pinus', suggested_zh: '松属', group: 'Conifer', confidence: 0.99, status: 'auto', bbox: [], anchor_x: 60, anchor_y: 10, associated_column_id: 'c2', associated_column_index: 1 },
  { id: 'd3', ocr_text: '--', suggested_name: 'col03', suggested_zh: '', group: '未分类', confidence: 0.0, status: 'unrecognized', bbox: [], anchor_x: 110, anchor_y: 10, associated_column_id: 'c3', associated_column_index: 2 },
  { id: 'd4', ocr_text: 'Betula_err', suggested_name: 'Betula_err', suggested_zh: '', group: 'Broadleaved', confidence: 0.7, status: 'confirm', bbox: [], anchor_x: 160, anchor_y: 10, user_override_name: 'Arenaria', associated_column_id: 'c4', associated_column_index: 3 },
];
const customCandidates = collectNewCustomTaxaEntries(dictLabels, shiftCols);
assert.deepEqual(
  customCandidates.map((e) => e.latin_name),
  ['Myricaria', 'Arenaria'],
  '只收集未收录或手改的有效学名，忽略已收录项与 col03 占位符'
);
const selectedOnly = collectNewCustomTaxaEntries(dictLabels, shiftCols, new Set(['c4']));
assert.deepEqual(
  selectedOnly.map((e) => e.latin_name),
  ['Arenaria'],
  '传入 selectedColIds 时必须仅收集勾选行，不得顺带收录未勾选行'
);

// ---- 10. 会话级缓存签名稳定性与失效条件 ------------------------------------
const baseData = {
  imageWidth: 2000,
  imageHeight: 900,
  columns: [
    { id: 'c1', name: 'col01', startX: 100, endX: 150 },
    { id: 'c2', name: 'col02', startX: 150, endX: 220 },
  ],
};
const renamedData = {
  ...baseData,
  columns: [
    { id: 'c1', name: 'Picea', startX: 100, endX: 150 },
    { id: 'c2', name: 'Pinus', startX: 150, endX: 220 },
  ],
};
const reSplitData = {
  ...baseData,
  columns: [{ id: 'c1', name: 'col01', startX: 100, endX: 220 }],
};
assert.equal(
  computeOcrCacheSignature(baseData),
  computeOcrCacheSignature(renamedData),
  '仅修改列名后，缓存签名必须保持一致，重开弹窗才能还原上次结果'
);
assert.notEqual(
  computeOcrCacheSignature(baseData),
  computeOcrCacheSignature(reSplitData),
  '重新分列或换图后，缓存签名必须变化并失效'
);

console.log('✔ OCR 配对提示与 1+2+3+4 工具断言全部通过');
