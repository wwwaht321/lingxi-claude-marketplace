import { PPTChartElement } from '../../types/slides';
import { ResolveContext } from './types';
declare function isEChartsContainer(element: Element): boolean;
/**
 * 尝试将 ECharts 容器解析为 PPTChartElement。
 * 若图表类型不受支持，返回 null 以回退到截图。
 */
declare function resolveChartElement(element: Element, ctx: ResolveContext): PPTChartElement | null;
export { isEChartsContainer, resolveChartElement };
