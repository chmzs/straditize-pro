import assert from 'node:assert/strict';
import { register } from 'node:module';

const RESOLVE_HOOK = String.raw`
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

function typesStub(absPath) {
  const src = readFileSync(absPath, 'utf8');
  const consts = [...src.matchAll(/^export const (\w+) = (.+);$/gm)].map((m) => ({
    name: m[1],
    decl: 'export const ' + m[1] + ' = ' + m[2] + ';',
  }));
  const constNames = new Set(consts.map((c) => c.name));
  const typeNames = [...src.matchAll(/export (?:interface|type) (\w+)/g)].map((m) => m[1]);
  return [
    ...consts.map((c) => c.decl),
    ...typeNames.filter((n) => !constNames.has(n)).map((n) => 'export const ' + n + ' = undefined;'),
  ].join('\n');
}

export async function resolve(specifier, context, nextResolve) {
  if (specifier.startsWith('.') && !/\.[cm]?[jt]sx?$/.test(specifier)) {
    const guess = new URL(specifier + '.ts', context.parentURL);
    if (guess.pathname.includes('/src/types/')) {
      return {
        url: 'data:text/javascript,' + encodeURIComponent(typesStub(fileURLToPath(guess))),
        shortCircuit: true,
      };
    }
  }
  try {
    return await nextResolve(specifier, context);
  } catch (err) {
    if (!specifier.startsWith('.')) throw err;
    for (const suffix of ['.ts', '/index.ts']) {
      try {
        return await nextResolve(specifier + suffix, context);
      } catch (ignored) {}
    }
    throw err;
  }
}
`;

register('data:text/javascript,' + encodeURIComponent(RESOLVE_HOOK));

const { draftToProjectPayload, normalizeProject } = await import('./src/core/ProjectManager.ts');

// 1. 构造携带全部关键契约字段与一个未来未知字段的载荷，校验 normalizeProject 零丢字段透传
const richRawPayload = {
  imageSrc: '/image/current',
  imageWidth: 1000,
  imageHeight: 600,
  session_epoch: 7,
  samples_epoch: 3,
  isDesktopMode: true,
  active_roi_id: 'roi_1',
  primary_roi_id: 'roi_1',
  roi: { xMin: 50, xMax: 950, yMin: 40, yMax: 560 },
  rois: [
    {
      id: 'roi_1',
      name: 'Main',
      xMin: 50,
      xMax: 950,
      yMin: 40,
      yMax: 560,
      xlim: [50, 950],
      ylim: [40, 560],
      default_group_id: 'grp_1',
      x_groups: [
        {
          id: 'grp_1',
          name: 'Pollen %',
          unit: '%',
          plot_type: 'area',
          scale_type: 'linear',
          threshold: 145,
          target_colors: ['#2E9E2E'],
          exclude_colors: ['#FDD9B4'],
          texture_mode: 'fill',
          axis_stroke_px: 3.0,
          exaggeration_mult: 5,
          exagg_style: 'line',
          tick_layout: [{ rel: 0 }, { rel: 1 }],
        },
      ],
    },
  ],
  calibration: {
    isCalibrated: true,
    top_px: 40,
    top_cm: 0,
    bottom_px: 560,
    bottom_cm: 200,
    unit: 'cm',
    primaryAxis: 'depth',
  },
  columns: [
    {
      id: 'taxa_0',
      col_index: 0,
      roi_id: 'roi_1',
      x_group_id: 'grp_1',
      name: 'Pinus',
      startX: 100,
      endX: 220,
      unit: '%',
      is_locked: true,
      axis_stroke_px: 4.0,
      exaggeration_mult: 5,
      scale_provenance: { calibrated: true, source: 'group_slope' },
      suspect_block: { reason: 'fills_whole_column', cv: 0.004, fill_ratio: 0.99 },
      x_ticks_dropped: { reason: 'out_of_band', px: [90, 230], band: [100, 220] },
      curvePoints: [{ y: 60, x: 130 }, { y: 120, x: 170 }],
      curveError: null,
      _future_col_flag: 'keep-me',
      controlPoints: [
        {
          id: 'pt_0_60',
          x: 130,
          y: 60,
          isManual: false,
          source: 'main_1x',
          _future_pt_meta: 42,
        },
        {
          id: 'pt_0_120',
          x: 170,
          y: 120,
          isManual: true,
          source: 'exagg_5x',
        },
      ],
    },
  ],
};

const norm = normalizeProject(richRawPayload, null);
assert.ok(norm, 'normalizeProject must return DiagramData');
assert.equal(norm.session_epoch, 7, 'root session_epoch must pass through');
assert.equal(norm.samples_epoch, 3, 'root samples_epoch must pass through');
assert.equal(norm.isDesktopMode, true, 'root isDesktopMode must pass through');

const col = norm.columns[0];
assert.equal(col.isLocked, true, 'snake_case is_locked must normalize to isLocked=true');
assert.equal(col.axis_stroke_px, 4.0, 'column axis_stroke_px must pass through');
assert.deepEqual(col.scale_provenance, { calibrated: true, source: 'group_slope' });
assert.equal(col.suspect_block?.reason, 'fills_whole_column');
assert.equal(col.x_ticks_dropped?.reason, 'out_of_band');
assert.equal(col.curvePoints?.length, 2);
assert.equal(col._future_col_flag, 'keep-me', 'unknown future column keys must pass through');

assert.equal(col.controlPoints[0].source, 'main_1x', 'auto main_1x blue point source must survive normalizeProject');
assert.equal(col.controlPoints[0]._future_pt_meta, 42, 'unknown future point keys must pass through');
assert.equal(col.controlPoints[1].source, 'exagg_5x', 'manual exagg_5x point source must survive normalizeProject');

// 2. 草稿恢复往返（DiagramData -> draftToProjectPayload -> normalizeProject）不得丢失组与点字段
const { projectData } = draftToProjectPayload(norm);
const roundtripped = normalizeProject(projectData, null);
assert.ok(roundtripped, 'draft roundtrip must succeed');

const rtGroup = roundtripped.rois?.[0]?.x_groups?.[0];
assert.equal(rtGroup?.threshold, 145, 'group threshold must survive draft roundtrip');
assert.deepEqual(rtGroup?.target_colors, ['#2E9E2E'], 'group target_colors must survive draft roundtrip');
assert.deepEqual(rtGroup?.exclude_colors, ['#FDD9B4'], 'group exclude_colors must survive draft roundtrip');
assert.equal(rtGroup?.texture_mode, 'fill', 'group texture_mode must survive draft roundtrip');
assert.equal(rtGroup?.exagg_style, 'line', 'group exagg_style must survive draft roundtrip');

const rtCol = roundtripped.columns[0];
assert.equal(rtCol.isLocked, true, 'column isLocked must survive draft roundtrip');
assert.equal(rtCol.axis_stroke_px, 4.0, 'column axis_stroke_px must survive draft roundtrip');
assert.equal(rtCol.controlPoints[0].source, 'main_1x', 'main_1x source must survive draft roundtrip');
assert.equal(rtCol.controlPoints[1].source, 'exagg_5x', 'exagg_5x source must survive draft roundtrip');

console.log('test-project-roundtrip-contract: ALL PASSED');
