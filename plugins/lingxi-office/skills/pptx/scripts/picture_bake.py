"""把模板图片烘焙成可直接放置的成品位图（extract_style 使用）。

为什么要烘焙：转换服务（html-to-pptx）对图片有两处不可靠——
  - 与画布部分相交的 <img> 会走截图分支，而截图时不内联根节点自身的 src，输出成破图，出界 1px 也会触发；
  - 外层容器 overflow:hidden 裁图转换后不生效，图片按自身完整尺寸输出。
所以报告里的图片在脚本里一次做成成品：模型按 pos 放一个 <img>，不再写裁切、翻转、旋转和负偏移。

烘焙顺序与 PowerPoint 的绘制顺序一致：
  srcRect 裁切（负值为向外留白）→ 拉伸到显示比例 → 几何形状蒙版、透明度 → 翻转 → 旋转 → 裁到画布内。
分辨率按显示尺寸的 IMAGE_DPR 倍，不超过原图。不需要加工的图片原样输出，但同样按 limit_size 限分辨率。
"""

import io
import math
import re

from PIL import Image, ImageDraw

IMAGE_DPR = 2  # 与 group_svg 一致：保留显示尺寸 2 倍的分辨率
JPEG_QUALITY = 92
CURVE_STEPS = 16  # 贝塞尔曲线展开成折线的段数


class Unsupported(Exception):
    """图片不能烘焙（格式无法解码、平铺填充等），调用方保留原始字段。"""


def _flatten(d):
    """group_svg 输出的路径 d（M/L/C/Q/Z，绝对坐标）→ 每个子路径一组折线顶点。"""
    toks = re.findall(r"[MLCQZ]|-?\d+(?:\.\d+)?", d)
    polys, cur, i = [], [], 0
    num = lambda k: float(toks[k])
    while i < len(toks):
        t = toks[i]
        if t == "M":
            if len(cur) > 2:
                polys.append(cur)
            cur = [(num(i + 1), num(i + 2))]
            i += 3
        elif t == "L":
            cur.append((num(i + 1), num(i + 2)))
            i += 3
        elif t == "C":
            (x0, y0), x1, y1, x2, y2, x3, y3 = cur[-1], *(num(i + k) for k in range(1, 7))
            for s in range(1, CURVE_STEPS + 1):
                u = s / CURVE_STEPS
                a, b, c, e = (1 - u) ** 3, 3 * (1 - u) ** 2 * u, 3 * (1 - u) * u * u, u ** 3
                cur.append((a * x0 + b * x1 + c * x2 + e * x3, a * y0 + b * y1 + c * y2 + e * y3))
            i += 7
        elif t == "Q":
            (x0, y0), x1, y1, x2, y2 = cur[-1], *(num(i + k) for k in range(1, 5))
            for s in range(1, CURVE_STEPS + 1):
                u = s / CURVE_STEPS
                a, b, c = (1 - u) ** 2, 2 * (1 - u) * u, u * u
                cur.append((a * x0 + b * x1 + c * x2, a * y0 + b * y1 + c * y2))
            i += 5
        else:  # Z
            i += 1
    if len(cur) > 2:
        polys.append(cur)
    return polys


def _encode(im, alpha, prefer_jpeg):
    buf = io.BytesIO()
    if alpha or not prefer_jpeg:
        im.save(buf, format="PNG", optimize=True)
        return buf.getvalue(), "png"
    im.convert("RGB").save(buf, format="JPEG", quality=JPEG_QUALITY)
    return buf.getvalue(), "jpeg"


# 限尺寸只处理这些位图格式；EMF/WMF 是矢量，动图缩放会丢帧，都原样保留
_LIMITABLE_FORMATS = {"JPEG", "PNG", "BMP", "TIFF", "GIF", "WEBP"}
# 限尺寸后长边不小于画布宽：生成页可能把模板素材放得比原位置大，小图缩了省不了多少像素
MIN_LONG_SIDE = 1280


def limit_size(blob, ext, w, h):
    """原样输出的图片限分辨率：不超过显示尺寸 w×h（页面像素）的 IMAGE_DPR 倍，保持原图比例。

    两个方向用同一个缩放系数，取能让两个方向都不低于 IMAGE_DPR 倍的那个；只缩小不放大，
    长边不缩到 MIN_LONG_SIDE 以下。模板里常有远超显示需要的原图（如 8001×4500 的背景），
    原样交给转换服务会拖垮浏览器。缩小不到一半像素、重新编码后反而更大时保留原图。
    不超限、尺寸无效或格式不处理时返回原图字节。返回 (blob, ext)。"""
    if not blob or not w or not h or w <= 0 or h <= 0:
        return blob, ext
    try:
        im = Image.open(io.BytesIO(blob))
    except Exception:
        return blob, ext
    if im.format not in _LIMITABLE_FORMATS or getattr(im, "is_animated", False):
        return blob, ext
    W, H = im.size
    k = max(IMAGE_DPR * w / W, IMAGE_DPR * h / H, MIN_LONG_SIDE / max(W, H))
    if k >= 1:
        return blob, ext
    try:
        im.load()
    except Exception:
        return blob, ext
    prefer_jpeg = im.format == "JPEG"
    alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if alpha else "RGB")
    im = im.resize((max(1, round(W * k)), max(1, round(H * k))), Image.LANCZOS)
    data, out_ext = _encode(im, alpha, prefer_jpeg)
    if k * k > 0.5 and len(data) >= len(blob):
        return blob, ext
    return data, out_ext


def bake(blob, ext, pos, canvas, crop=None, shape=None, flip="", rotation=0.0, opacity=1.0):
    """烘焙一张图片。

    blob/ext：原图字节与扩展名；pos：[x, y, w, h] 页面像素（旋转前的框）；canvas：(画布宽, 画布高)；
    crop：(l, t, r, b) 各边裁掉的比例，负值为向外留白；shape：(路径 d 列表, 框宽, 框高)，
    路径坐标在形状自身框内（0..框宽, 0..框高，单位任意）；flip："h"/"v"/"hv"；rotation：顺时针度数；
    opacity：图片整体不透明度（blip 的 alphaModFix），0..1。

    返回 {"blob", "ext", "pos", "clipped"}：pos 为最终的轴对齐框（已在画布内），clipped 为四边被画布裁掉的
    页面像素（没裁时为 None）。不需要任何处理时返回原图（超过显示尺寸 IMAGE_DPR 倍的按 limit_size 缩小）；
    图片完全在画布外时返回 None。"""
    x, y, w, h = pos
    cw, ch = canvas
    crop = tuple(crop or (0, 0, 0, 0))
    has_crop = any(abs(v) > 1e-4 for v in crop)
    rotation = (rotation or 0) % 360
    faded = opacity is not None and opacity < 0.999
    inside = x >= -0.05 and y >= -0.05 and x + w <= cw + 0.05 and y + h <= ch + 0.05
    if not (has_crop or shape or flip or rotation or faded or not inside):
        blob, ext = limit_size(blob, ext, w, h)
        return {"blob": blob, "ext": ext, "pos": [x, y, w, h], "clipped": None}
    if w <= 0 or h <= 0:
        raise Unsupported("图片框尺寸为 0")
    if not blob:
        raise Unsupported("图片数据为空")

    try:
        im = Image.open(io.BytesIO(blob))
        im.load()
    except Exception as e:
        raise Unsupported("图片格式无法解码：%s" % ext) from e
    prefer_jpeg = im.format == "JPEG"
    src_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA")

    # srcRect 裁切：比例相对原图，负值表示向外扩出透明边
    W, H = im.size
    l, t, r, b = crop
    x0, y0, x1, y1 = W * l, H * t, W * (1 - r), H * (1 - b)
    if x1 - x0 < 1 or y1 - y0 < 1:
        raise Unsupported("裁切后没有剩余像素")
    padded = x0 < 0 or y0 < 0 or x1 > W or y1 > H
    if has_crop:
        box = tuple(round(v) for v in (x0, y0, x1, y1))
        out = Image.new("RGBA", (box[2] - box[0], box[3] - box[1]), (0, 0, 0, 0))
        out.paste(im, (-box[0], -box[1]))
        im = out

    # 拉伸到显示比例（PowerPoint 默认 stretch 填满框），分辨率取显示尺寸的 IMAGE_DPR 倍且不超过原图
    s = min(IMAGE_DPR, max(im.size[0] / w, im.size[1] / h))
    size = (max(1, round(w * s)), max(1, round(h * s)))
    if size != im.size:
        im = im.resize(size, Image.LANCZOS)

    masked = False
    if shape:
        paths, gw, gh = shape
        polys = [p for d in paths for p in _flatten(d)]
        if polys and gw and gh:
            kx, ky = size[0] / gw, size[1] / gh
            mask = Image.new("L", size, 0)
            draw = ImageDraw.Draw(mask)
            for p in polys:
                draw.polygon([(px * kx, py * ky) for px, py in p], fill=255)
            im.putalpha(Image.composite(im.getchannel("A"), mask, mask))
            masked = True
    if faded:
        k = max(0.0, opacity)
        im.putalpha(im.getchannel("A").point(lambda v: round(v * k)))

    if "h" in flip:
        im = im.transpose(Image.FLIP_LEFT_RIGHT)
    if "v" in flip:
        im = im.transpose(Image.FLIP_TOP_BOTTOM)

    # 旋转：绕框中心顺时针，输出外接框
    if rotation:
        im = im.rotate(-rotation, resample=Image.BICUBIC, expand=True)
        cx, cy = x + w / 2, y + h / 2
        w, h = im.size[0] / s, im.size[1] / s
        x, y = cx - w / 2, cy - h / 2

    # 裁到画布内
    vx0, vy0, vx1, vy1 = max(x, 0), max(y, 0), min(x + w, cw), min(y + h, ch)
    if vx1 - vx0 < 0.5 or vy1 - vy0 < 0.5:
        return None
    clipped = [round(vx0 - x, 1), round(vy0 - y, 1), round(x + w - vx1, 1), round(y + h - vy1, 1)]
    if any(v > 0.05 for v in clipped):
        kx, ky = im.size[0] / w, im.size[1] / h
        box = (math.floor((vx0 - x) * kx), math.floor((vy0 - y) * ky),
               math.ceil((vx1 - x) * kx), math.ceil((vy1 - y) * ky))
        im = im.crop((max(0, box[0]), max(0, box[1]), min(im.size[0], box[2]), min(im.size[1], box[3])))
        x, y, w, h = vx0, vy0, vx1 - vx0, vy1 - vy0
    else:
        clipped = None

    alpha = src_alpha or padded or masked or faded or bool(rotation)
    data, out_ext = _encode(im, alpha, prefer_jpeg)
    return {"blob": data, "ext": out_ext, "pos": [round(float(v), 1) for v in (x, y, w, h)], "clipped": clipped}
