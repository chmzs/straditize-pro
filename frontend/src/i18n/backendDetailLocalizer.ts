export type DetailLocale = 'zh-CN' | 'en';

const BACKEND_DETAIL_ZH: Array<[RegExp, string]> = [
  [
    /No image loaded\.\s*Please call core\.loadImage first\.?/i,
    '还没有载入图谱，请先在步骤 1 载入图片。',
  ],
  [
    /No digitized columns available\.\s*Please call core\.digitize first\.?/i,
    '还没有已数字化的属种列，请先在步骤 5 或步骤 7 完成数字化。',
  ],
  [
    /No digitized data available to export\.?/i,
    '当前没有可导出的数字化数据，请先完成分列与数字化。',
  ],
  [
    /No depth grid available\.\s*Provide 'depths' or call core\.applyDepthGrid first\.?/i,
    '当前没有采样深度网格，请先在步骤 7 提取或导入采样层位。',
  ],
];

const BACKEND_DETAIL_EN: Array<[RegExp, string]> = [
  [
    /No image loaded\.\s*Please call core\.loadImage first\.?/i,
    'No image loaded yet. Please load an image in Step 1 first.',
  ],
  [
    /No digitized columns available\.\s*Please call core\.digitize first\.?/i,
    'No digitized columns available. Please digitize columns in Step 5 or Step 7 first.',
  ],
  [
    /No depth grid available\.\s*Provide 'depths' or call core\.applyDepthGrid first\.?/i,
    'No depth grid available. Please extract or import sample horizons in Step 7 first.',
  ],
];

export function localizeBackendDetail(detail: string, locale: DetailLocale = 'zh-CN'): string {
  const trimmed = detail.trim();
  if (!trimmed) return '';
  const rules = locale === 'en' ? BACKEND_DETAIL_EN : BACKEND_DETAIL_ZH;
  for (const [pattern, replacement] of rules) {
    if (pattern.test(trimmed)) {
      return trimmed.replace(pattern, replacement);
    }
  }
  return trimmed;
}
