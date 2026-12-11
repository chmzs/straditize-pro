/**
 * 写回控制点时把 x 钳到**当前** 0 点下界。
 *
 * 为什么需要：前端 `col.controlPoints` 是镜像，里面的 x 是上一次 `core.digitize` /
 * 标定的产物。用户改标定（组斜率、轴粗）之后 0 点（`resolveColumnScale(col).px0`）
 * 会右移，旧 x 可能落在新 0 点左侧；后端现在拒绝这种点（读数不能为负，`-32602`），
 * 于是整列写回失败，导出面板与 data.csv 停在旧值。
 *
 * 这里只把**越界的陈旧值**抬到 0 点，`x >= zeroX` 时原样返回——用户亲手点/拖的
 * 位置不会被悄悄挪动。0 点本身是合法读数（丰度 0）。
 */
export function clampToZeroPoint(x: number, zeroX: number): number {
  if (!Number.isFinite(x) || !Number.isFinite(zeroX)) return x;
  return x < zeroX ? zeroX : x;
}

/**
 * 同一整数行（row = Math.round(y)）只保留唯一控制点：
 *   1. 若指定 `preferredId` 且命中同 row，则其绝对胜出；
 *   2. 否则人工点（`isManual === true`）优先于非人工/自动点；
 *   3. 同级别碰撞时较晚出现者胜出。
 * 结果按整数行升序排列，与后端 `set_control_points` 的 `ctrls[row]` 严格同构。
 */
export function deduplicateControlPointsByRow<
  T extends { id?: string; x: number; y: number; isManual?: boolean }
>(points: T[], preferredId?: string | null): T[] {
  const byRow = new Map<number, T>();
  for (const pt of points) {
    const row = Math.round(pt.y);
    const existing = byRow.get(row);
    if (!existing) {
      byRow.set(row, pt);
      continue;
    }
    if (preferredId && existing.id === preferredId && pt.id !== preferredId) {
      continue;
    }
    if (preferredId && pt.id === preferredId) {
      byRow.set(row, pt);
      continue;
    }
    const existingManual = existing.isManual === true;
    const nextManual = pt.isManual === true;
    if (existingManual && !nextManual) {
      continue;
    }
    byRow.set(row, pt);
  }
  return Array.from(byRow.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([, pt]) => pt);
}

/** 整列写回的载荷：先按整数行唯一去重，再行取整、x 钳到当前 0 点、manual 缺省为 true，可选携带 source。 */
export function controlPointsForWriteback(
  points: Array<{ id?: string; x: number; y: number; isManual?: boolean; source?: string }>,
  zeroX: number,
  preferredId?: string | null
): Array<{ row: number; x: number; manual: boolean; source?: string }> {
  const normalized = deduplicateControlPointsByRow(
    points.map((p) => ({ ...p, isManual: p.isManual !== false })),
    preferredId
  );
  return normalized.map((p) => {
    const entry: { row: number; x: number; manual: boolean; source?: string } = {
      row: Math.round(p.y),
      x: clampToZeroPoint(p.x, zeroX),
      manual: p.isManual !== false,
    };
    if (p.source) {
      entry.source = p.source;
    }
    return entry;
  });
}
