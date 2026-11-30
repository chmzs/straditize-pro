/**
 * lane-G 探针 4a：改动后 <1s 刷新（autosave 1000ms 防抖未到）
 *
 * 时序（页内定时器，精确到 ms）：
 *   T+0    把列 0 名字改成 `NEWER_31`（走真实的 change 事件 → onRenameTaxa → column.rename RPC）
 *   T+150  location.reload()   ← 距离改动 150ms，autosave 的 1000ms 防抖必然未触发
 * 结果：后端是否收到改名？localStorage 草稿是否仍是旧内容？（由后续读取断言）
 */
(() => {
  const inp = document.querySelector('input[data-action="inline-rename"][data-col-id="roi_1_col01"]');
  if (!inp) return 'no-input';
  window.__lgDraftMark = { fired: true, at: Date.now(), draftBefore: localStorage.getItem('straditize_autosave_draft_v2')?.length };
  inp.focus();
  inp.value = 'NEWER_31';
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  inp.dispatchEvent(new Event('change', { bubbles: true }));
  inp.blur();
  setTimeout(() => location.reload(), 150);
  return 'fired';
})()
