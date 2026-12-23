"""
Image Grid — 图片等比压缩 + 自适应网格拼接。

将传入的图片等比压缩（不裁剪，保持原始宽高比），
按自适应网格排列拼接为一张大图。

网格布局规则（3×3 为上限）：
  枚举所有放得下全部图片的行列组合，选显示最小的那张图面积最大的布局；
  平分时依次取总显示面积大、空格少、列数多的。

用法：
    pptx_cli.py image-grid <images...> -o <output> [--gap G] [--background-color COLOR]
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image

# 画布总尺寸（1920×1080 = 1280×720 的 1.5 倍）
_GRID_WIDTH = 1920
_GRID_HEIGHT = 1080
_MAX_SIDE = 3
_MAX_IMAGES = _MAX_SIDE * _MAX_SIDE


def _cell_size(rows: int, cols: int, gap: int) -> tuple[int, int]:
    """单元格尺寸：gap 出现在单元格之间和画布外缘。"""
    return (_GRID_WIDTH - (cols + 1) * gap) // cols, (_GRID_HEIGHT - (rows + 1) * gap) // rows


def _fitted_area(w: int, h: int, cell_w: int, cell_h: int) -> int:
    """图片等比缩进单元格后的显示面积（thumbnail 只缩小不放大）。"""
    s = min(cell_w / w, cell_h / h, 1.0)
    return max(1, round(w * s)) * max(1, round(h * s))


def _optimal_grid(sizes: list[tuple[int, int]], gap: int) -> tuple[int, int] | None:
    """按图片宽高比选行列数（3×3 为上限），单元格放不下时返回 None。

    评分依次比较：显示最小的那张图的面积、总显示面积、空格数（少优先）、列数（多优先）。
    """
    n = len(sizes)
    best, best_key = None, None
    for cols in range(1, min(n, _MAX_SIDE) + 1):
        rows = math.ceil(n / cols)
        if rows > _MAX_SIDE:
            continue
        cell_w, cell_h = _cell_size(rows, cols, gap)
        if cell_w <= 0 or cell_h <= 0:
            continue
        areas = [_fitted_area(w, h, cell_w, cell_h) for w, h in sizes]
        key = (min(areas), sum(areas), n - rows * cols, cols)
        if best_key is None or key > best_key:
            best, best_key = (rows, cols), key
    return best


def make_image_grid(
    image_paths: list[str],
    output_path: str,
    gap: int = 10,
    background_color: str = "#FFFFFF",
) -> dict[str, Any]:
    """
    将图片等比压缩后拼接为自适应网格。

    参数：
        image_paths      - 图片路径列表（最多 9 张，不足时从左上角开始排列，空位留白）
        output_path      - 输出图片保存路径（扩展名决定格式，推荐 .png）
        gap              - 单元格间距（像素，默认 10）
        background_color - 背景色 HEX（默认 #FFFFFF）

    返回：
        成功: {"success": True, "path": "...", "size_kb": ..., "rows": ..., "cols": ...}
        失败: {"error": "..."}
    """
    if not image_paths:
        return {"error": "未传入图片路径"}

    if len(image_paths) > _MAX_IMAGES:
        return {"error": f"最多支持 {_MAX_IMAGES} 张图片，传入 {len(image_paths)} 张"}

    # 解析背景色
    bg_color = background_color.lstrip("#")
    try:
        bg_rgb = tuple(int(bg_color[i : i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return {"error": f"无效的背景色: {background_color}"}

    # 先打开全部图片：布局要按各图宽高比来选
    images = []
    for img_path in image_paths:
        try:
            images.append(Image.open(img_path))
        except Exception as e:
            return {"error": f"无法打开图片 {img_path}: {e}"}

    grid = _optimal_grid([img.size for img in images], gap)
    if grid is None:
        return {"error": f"gap 过大，无法容纳单元格（gap={gap}）"}
    rows, cols = grid
    cell_w, cell_h = _cell_size(rows, cols, gap)

    # 创建画布
    canvas = Image.new("RGB", (_GRID_WIDTH, _GRID_HEIGHT), bg_rgb)

    for i, img in enumerate(images):
        row, col = divmod(i, cols)

        # 转为 RGBA 确保后续合成正确处理透明通道
        if img.mode != "RGBA":
            img = img.convert("RGBA")

        # 等比缩放（不裁剪，保持原始宽高比，适配到 cell_w × cell_h 内）
        img.thumbnail((cell_w, cell_h), Image.LANCZOS)

        # 计算居中粘贴位置：外缘 gap + 列/行偏移 + 单元格内居中偏移
        x = gap + col * (cell_w + gap) + (cell_w - img.width) // 2
        y = gap + row * (cell_h + gap) + (cell_h - img.height) // 2

        # 合成：RGBA 图层铺到 RGB 画布上，透明部分透出背景色
        paste_layer = Image.new("RGBA", img.size, bg_rgb + (255,))
        paste_layer.alpha_composite(img)
        canvas.paste(paste_layer, (x, y), paste_layer)

    # 保存
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, quality=95)
    size_kb = round(out.stat().st_size / 1024, 1)

    return {
        "success": True,
        "path": str(out),
        "size_kb": size_kb,
        "rows": rows,
        "cols": cols,
    }