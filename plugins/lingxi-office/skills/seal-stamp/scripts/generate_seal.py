#!/usr/bin/env python3
"""篆刻印模生成器 - Seal Stamp Generator

生成中国篆刻风格的印章图片，支持方形/圆形/椭圆、朱文/白文。

Dependencies: Pillow
Usage:
    python generate_seal.py --text "王五之印" --output seal.png
    python generate_seal.py --text "李四" --shape circle --style baiwen --output seal.png
    python generate_seal.py --text "大吉祥" --columns 1 --output seal.png
"""

import argparse
import math
import os
import random
import sys

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except ImportError:
    print("需要 Pillow 库: pip install Pillow")
    sys.exit(1)

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(SKILL_DIR, "assets")

DEFAULT_FONT_CANDIDATES = [
    "SimSun", "Microsoft YaHei", "STSong", "STKaiti", "STFangsong",
    "STZhongsong", "FangSong", "KaiTi", "NSimSun",
    "PingFang SC", "Heiti SC", "Songti SC", "STSongti-SC-Regular",
    "Hiragino Sans GB",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
]


def find_font(font_path=None, size=80):
    if font_path and os.path.isfile(font_path):
        try:
            return ImageFont.truetype(font_path, size)
        except Exception:
            pass
    asset_fonts = []
    if os.path.isdir(ASSETS_DIR):
        for f in os.listdir(ASSETS_DIR):
            if f.lower().endswith(('.ttf', '.otf', '.ttc')):
                asset_fonts.append(os.path.join(ASSETS_DIR, f))
    for fp in asset_fonts:
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            continue
    for name in DEFAULT_FONT_CANDIDATES:
        try:
            return ImageFont.truetype(name, size)
        except (OSError, IOError):
            if os.path.isfile(name):
                try:
                    return ImageFont.truetype(name, size)
                except Exception:
                    continue
            continue
    print("警告: 未找到中文字体。请将 TTF/OTF 字体放入 assets/ 目录。")
    return ImageFont.load_default()


def split_text_columns(text, columns):
    n = len(text)
    rows = math.ceil(n / columns)
    rows_text = [text[i * columns: (i + 1) * columns] for i in range(rows)]
    cols = []
    for c in range(columns - 1, -1, -1):
        col = ""
        for row in rows_text:
            if c < len(row):
                col += row[c]
        cols.append(col)
    return cols


def auto_columns(text):
    n = len(text)
    if n <= 2:
        return 1
    if n <= 6:
        return 2
    if n <= 9:
        return 3
    return max(2, math.ceil(n / 3))


def add_aging_effect(img, intensity=0.5):
    pixels = img.load()
    w, h = img.size
    num_holes = int(w * h * 0.008 * intensity)
    for _ in range(num_holes):
        x, y = random.randint(0, w - 1), random.randint(0, h - 1)
        r = random.randint(0, max(1, int(2 * intensity)))
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                if 0 <= x + dx < w and 0 <= y + dy < h and dx * dx + dy * dy <= r * r:
                    pixels[x + dx, y + dy] = (0, 0, 0, 0)
    return img.filter(ImageFilter.GaussianBlur(radius=max(0.3, 0.5 * intensity)))


def add_cracks(img, num_cracks=2, color=(0, 0, 0, 60)):
    draw = ImageDraw.Draw(img)
    w, h = img.size
    for _ in range(num_cracks):
        x0, y0 = random.randint(int(w * 0.1), int(w * 0.9)), random.randint(int(h * 0.1), int(h * 0.9))
        length = random.randint(int(min(w, h) * 0.15), int(min(w, h) * 0.5))
        pts = [(x0, y0)]
        cx, cy = x0, y0
        for __ in range(random.randint(3, 8)):
            a = random.uniform(-math.pi, math.pi)
            sl = length / 8
            cx = max(0, min(w - 1, cx + int(sl * math.cos(a))))
            cy = max(0, min(h - 1, cy + int(sl * math.sin(a))))
            pts.append((cx, cy))
        if len(pts) >= 2:
            draw.line(pts, fill=color, width=1)
    return img


def create_paper_texture(w, h, color=(248, 240, 220)):
    img = Image.new("RGBA", (w, h), color + (255,))
    draw = ImageDraw.Draw(img)
    for _ in range(w * h // 8):
        x, y = random.randint(0, w - 1), random.randint(0, h - 1)
        r = random.randint(-12, 12)
        draw.point((x, y), fill=tuple(max(0, min(255, color[i] + r)) for i in range(3)) + (255,))
    return img


def _render_char_on_arc(img, ch, px, py, rot_deg, font, color):
    bbox = font.getbbox(ch)
    cw, ch_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tmp = Image.new("RGBA", (cw + 4, ch_h + 4), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    td.text((-bbox[0] + 2, -bbox[1] + 2), ch, fill=color, font=font)
    rotated = tmp.rotate(rot_deg, resample=Image.BICUBIC, expand=True)
    img.paste(rotated, (int(px - rotated.width / 2), int(py - rotated.height / 2)), rotated)


def draw_text_arc_inward(img, chars, cx, cy, radius, start_angle, end_angle, font,
                         color, is_ellipse=False, rx=None, ry=None):
    """沿弧线绘制文字，文字顶部朝内（面向圆心）。
    适用于圆形篆刻印和公章（文字底边朝外、顶边朝内）。
    chars 从左到右阅读 → 需要反转顺序以匹配角度递增方向。
    """
    n = len(chars)
    if n == 0:
        return
    # 反转字符顺序：左边的字放到大角度(弧线左端)，右边的字放到小角度(弧线右端)
    chars = list(reversed(chars))
    while end_angle <= start_angle:
        end_angle += 2 * math.pi
    step = (end_angle - start_angle) / n

    for i, ch in enumerate(chars):
        theta = start_angle + step * (i + 0.5)
        if is_ellipse and rx and ry:
            px = cx + rx * math.cos(theta)
            py = cy - ry * math.sin(theta)
        else:
            px = cx + radius * math.cos(theta)
            py = cy - radius * math.sin(theta)
        img_angle = math.atan2(py - cy, px - cx)
        rot_deg = math.degrees(img_angle) - (-90) + 180
        _render_char_on_arc(img, ch, px, py, rot_deg, font, color)


def draw_text_arc_outward(img, chars, cx, cy, radius, start_angle, end_angle, font,
                          color, is_ellipse=False, rx=None, ry=None):
    """沿弧线绘制文字，文字顶部朝外。
    chars 从左到右阅读 → 反转顺序匹配角度方向。
    """
    n = len(chars)
    if n == 0:
        return
    chars = list(reversed(chars))
    while end_angle <= start_angle:
        end_angle += 2 * math.pi
    step = (end_angle - start_angle) / n

    for i, ch in enumerate(chars):
        theta = start_angle + step * (i + 0.5)
        if is_ellipse and rx and ry:
            px = cx + rx * math.cos(theta)
            py = cy - ry * math.sin(theta)
        else:
            px = cx + radius * math.cos(theta)
            py = cy - radius * math.sin(theta)
        img_angle = math.atan2(py - cy, px - cx)
        rot_deg = math.degrees(img_angle) - (-90)
        _render_char_on_arc(img, ch, px, py, rot_deg, font, color)


def generate_square_seal(text, size, font, style, columns, padding_ratio, aging,
                         border_width, border_margin, invert, output):
    cols = split_text_columns(text, columns)
    num_cols = len(cols)
    max_rows = max(len(c) for c in cols)
    border = int(size * border_margin)
    inner_size = int((size - 2 * border) * (1 - padding_ratio * 2))
    cell_w = inner_size // max(num_cols, 1)
    cell_h = inner_size // max(max_rows, 1)
    char_size = min(cell_w, cell_h)
    char_font = find_font(font, int(char_size * 0.78)) if not isinstance(font, ImageFont.FreeTypeFont) else font

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    seal_color = (200, 30, 20, 255) if style == "baiwen" else (0, 0, 0, 0)
    text_color = (0, 0, 0, 0) if style == "baiwen" else (200, 30, 20, 255)

    if style == "baiwen":
        draw.rectangle([border, border, size - border, size - border], fill=seal_color)
    draw.rectangle([border, border, size - border, size - border],
                    fill=None, outline=seal_color if style == "baiwen" else (200, 30, 20, 255),
                    width=border_width)

    line_color = (0, 0, 0, 0) if style == "baiwen" else (200, 30, 20, 255)
    if num_cols > 1 and max_rows > 1:
        for c in range(1, num_cols):
            x = border + int(c * inner_size / num_cols)
            draw.line([(x, border), (x, size - border)], fill=line_color, width=max(1, border_width // 2))
        for r in range(1, max_rows):
            y = border + int(r * inner_size / max_rows)
            draw.line([(border, y), (size - border, y)], fill=line_color, width=max(1, border_width // 2))

    pad_x = (inner_size - cell_w * num_cols) / 2 + border
    pad_y = (inner_size - cell_h * max_rows) / 2 + border
    for ci, col_text in enumerate(cols):
        for ri, ch in enumerate(col_text):
            cx = pad_x + ci * cell_w + cell_w / 2
            cy = pad_y + ri * cell_h + cell_h / 2
            bb = char_font.getbbox(ch)
            cw, cch = bb[2] - bb[0], bb[3] - bb[1]
            draw.text((cx - cw / 2 - bb[0], cy - cch / 2 - bb[1]), ch, fill=text_color, font=char_font)

    if aging > 0:
        img = add_aging_effect(img, intensity=aging)
        if aging > 0.3:
            img = add_cracks(img, num_cracks=random.randint(1, max(1, int(aging * 3))))
    if invert:
        r, g, b, a = img.split()
        new_img = Image.new("RGBA", img.size, (200, 30, 20, 255))
        new_img.putalpha(a.point(lambda x: 255 if x < 64 else 0))
        img = new_img
    img.save(output, "PNG")
    return output


def generate_circle_seal(text, size, font, style, aging, border_width, output):
    radius = size // 2 - border_width - 4
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = size // 2, size // 2
    seal_color = (200, 30, 20, 255)
    inner_r = int(radius * 0.45)

    if style == "baiwen":
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=seal_color)
        draw.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], fill=(0, 0, 0, 0))
    else:
        draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius],
                      fill=None, outline=seal_color, width=border_width)
        draw.ellipse([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r],
                      fill=None, outline=seal_color, width=max(1, border_width // 2))

    chars = list(text)
    n = len(chars)
    text_r = (radius + inner_r) // 2
    arc_len = 2 * math.pi * text_r
    font_size = max(14, min(int(arc_len / n * 0.7), int(radius * 0.35)))
    char_font = find_font(font, font_size) if not isinstance(font, ImageFont.FreeTypeFont) else font

    start_angle = math.radians(30)
    end_angle = math.radians(150)
    text_color = seal_color if style == "zhuwen" else (0, 0, 0, 0)
    draw_text_arc_inward(img, chars, cx, cy, text_r, start_angle, end_angle,
                         char_font, text_color)

    if aging > 0:
        img = add_aging_effect(img, intensity=aging)
        if aging > 0.3:
            img = add_cracks(img, num_cracks=random.randint(1, max(1, int(aging * 2))))
    img.save(output, "PNG")
    return output


def generate_ellipse_seal(text, size, font, style, aging, border_width, output):
    w, h = size, int(size * 0.6)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    cx, cy = w // 2, h // 2
    seal_color = (200, 30, 20, 255)
    rx = w // 2 - border_width - 2
    ry = h // 2 - border_width - 2

    if style == "baiwen":
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=seal_color)
        irx, iry = int(rx * 0.55), int(ry * 0.3)
        draw.ellipse([cx - irx, cy - iry, cx + irx, cy + iry], fill=(0, 0, 0, 0))
    else:
        draw.ellipse([cx - rx, cy - ry, cx + rx, cy + ry],
                      fill=None, outline=seal_color, width=border_width)

    chars = list(text)
    n = len(chars)
    text_rx, text_ry = rx * 0.78, ry * 0.78
    arc_len = math.pi * (text_rx + text_ry) / 2
    font_size = max(12, min(int(arc_len / n * 0.7), int(min(w, h) * 0.2)))
    char_font = find_font(font, font_size) if not isinstance(font, ImageFont.FreeTypeFont) else font

    start_angle = math.radians(20)
    end_angle = math.radians(160)
    text_color = seal_color if style == "zhuwen" else (0, 0, 0, 0)
    draw_text_arc_inward(img, chars, cx, cy, 0, start_angle, end_angle,
                         char_font, text_color, is_ellipse=True, rx=text_rx, ry=text_ry)

    star_r = min(w, h) // 6
    pts = []
    for i in range(10):
        a = math.radians(-90 + i * 36)
        r = star_r if i % 2 == 0 else star_r * 0.4
        pts.append((cx + int(r * math.cos(a)), cy + int(r * math.sin(a))))
    draw.polygon(pts, fill=seal_color)

    if aging > 0:
        img = add_aging_effect(img, intensity=aging)
    img.save(output, "PNG")
    return output


def main():
    p = argparse.ArgumentParser(description="篆刻印模生成器")
    p.add_argument("--text", "-t", required=True)
    p.add_argument("--output", "-o", default="seal.png")
    p.add_argument("--shape", "-s", choices=["square", "circle", "ellipse"], default="square")
    p.add_argument("--style", choices=["zhuwen", "baiwen"], default="zhuwen")
    p.add_argument("--columns", "-c", type=int, default=0)
    p.add_argument("--size", type=int, default=400)
    p.add_argument("--font", "-f", default=None)
    p.add_argument("--aging", type=float, default=0.3)
    p.add_argument("--border-width", type=int, default=8)
    p.add_argument("--padding-ratio", type=float, default=0.08)
    p.add_argument("--border-margin", type=float, default=0.06)
    p.add_argument("--paper", action="store_true")
    p.add_argument("--paper-size", type=int, default=None)
    p.add_argument("--invert", action="store_true")
    args = p.parse_args()
    char_font = find_font(args.font, int(args.size * 0.18))

    if args.shape == "square":
        cols = args.columns if args.columns > 0 else auto_columns(args.text)
        generate_square_seal(args.text, args.size, char_font, args.style, cols,
                             args.padding_ratio, args.aging, args.border_width,
                             args.border_margin, args.invert, args.output)
    elif args.shape == "circle":
        generate_circle_seal(args.text, args.size, char_font, args.style,
                             args.aging, args.border_width, args.output)
    elif args.shape == "ellipse":
        generate_ellipse_seal(args.text, args.size, char_font, args.style,
                              args.aging, args.border_width, args.output)

    if args.paper:
        ps = args.paper_size or int(args.size * 1.5)
        ph = int(ps * 0.7) if args.shape == "ellipse" else ps
        paper = create_paper_texture(ps, ph)
        seal = Image.open(args.output).convert("RGBA")
        paper.paste(seal, ((paper.width - seal.width) // 2, (paper.height - seal.height) // 2), seal)
        paper.convert("RGB").save(args.output, "PNG")

    print(f"印章已生成: {os.path.abspath(args.output)}")


if __name__ == "__main__":
    main()
