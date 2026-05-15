import { PPTElement } from '../../types/slides';
/**
 * 将元素集合等比缩放并居中到指定幻灯片尺寸
 * @param elements 待适配的元素数组
 * @param rootWidthPt 原始内容宽度（磅）
 * @param rootHeightPt 原始内容高度（磅）
 * @param slideWidthInch 目标幻灯片宽度（英寸）
 * @param slideHeightInch 目标幻灯片高度（英寸）
 * @returns 缩放并居中后的元素数组
 */
declare function fitElementsToSlide(elements: PPTElement[], rootWidthPt: number, rootHeightPt: number, slideWidthInch: number, slideHeightInch: number): PPTElement[];
export { fitElementsToSlide };
