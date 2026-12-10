import { DiagramData } from '../../types/pollen';
import type { InspectorCallbacks } from '../Inspector';

/**
 * 步骤面板的运行期上下文。
 *
 * **不带 `[key: string]: any`**：那个索引签名让「面板调用了一个从未被注入的方法」
 * 在编译期完全隐形。2026-12-10 的事故就是这么来的——步骤 6 取色按钮的
 * `ctx.setHudNotice(...)` 与阈值预览里的 `ctx.data.columns` 都是 undefined，
 * 一点色就抛 `is not a function` / `Cannot read properties of undefined`，
 * 取色、阈值、排除色整条链路静默失效。
 *
 * 单一事实源 = `InspectorCallbacks`（`Inspector.bindEvents` 正是把它展开后注入面板）。
 * 面板用到而未声明的成员会直接编译失败，不会再把缺陷放行到用户机器上。
 */
export interface StepContext extends InspectorCallbacks {}

export interface StepPanelModule {
  step: number;
  title?: string;
  render: (data: DiagramData) => string;
  mount: (root: HTMLElement, ctx: StepContext) => void;
}

// 自动扫描 steps 目录下的所有 *Panel.ts
const modules = import.meta.glob<StepPanelModule>('./*Panel.ts', { eager: true });

const stepRegistry = new Map<number, StepPanelModule>();

for (const path in modules) {
  const mod = modules[path];
  if (typeof mod.step === 'number' && typeof mod.render === 'function' && typeof mod.mount === 'function') {
    stepRegistry.set(mod.step, mod);
  }
}

export function getStepPanel(step: number): StepPanelModule | undefined {
  return stepRegistry.get(step);
}

export function getAllStepPanels(): StepPanelModule[] {
  return Array.from(stepRegistry.values());
}
