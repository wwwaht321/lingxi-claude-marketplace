"""把 PPTX 里的复杂组合合成为 SVG，供生成页整体引用（extract_style 使用）。

为什么要合成：Logo、图标、插画这类组合常由几十上百个形状、多层嵌套拼成，子形状坐标在组内坐标系里，
交给模型逐个还原必然错位、碎裂。由脚本一次算对坐标，模型只需按组合位置整体放置。

合成条件（should_compose）：顶层组合不含文字、不含图表或表格，且任意多边形的曲线段总数 ≥ MIN_CURVES。
门槛来自做同款模板集的实测：图形类组合（Logo、图标、插画）曲线段最少为 10，结构装饰（线条、边框、色块）
中位数为 0；取 8 时图形类全部命中，误合成的结构装饰视觉上无差别。

输出约定：
  - viewBox 固定为 "0 0 组合宽 组合高"（EMU），起点必须是 0：转换服务把内联 SVG 转成原生形状时会忽略
    viewBox 的起点偏移，起点非 0 时图形会被画到画布外
  - 所有坐标逐层套用组变换（含旋转、翻转）后写成绝对值，圆弧转成三次贝塞尔，不依赖 SVG transform
  - 分层输出：转换服务会丢掉内联 SVG 里的 <image>，所以图片不进 SVG。组合内元素按层叠顺序，连续的
    矢量元素合成一个 SVG 层，每张图片单独成一个图片层（按 srcRect 裁切、椭圆加透明遮罩、按显示尺寸
    降采样后做成位图，由页面用普通 <img> 引用）。不含图片的组合只有一个 SVG 层
  - 渐变描边多为细线，取各色标平均色近似
不支持的写法（渐变/图片/图案填充、特效、箭头、未实现的预设形状等）抛 Unsupported，调用方保持组合拆开，
不输出打了折扣的 SVG。
"""

import io
import math

A = "http://schemas.openxmlformats.org/drawingml/2006/main"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"

MIN_CURVES = 8
CURVE_TAGS = ("cubicBezTo", "quadBezTo", "arcTo")
DEFAULT_LINE_W = 9525  # 主题线条样式缺省 0.75pt
HAIRLINE_W = 6350  # 线宽 0 在 PowerPoint 里画成最细的发丝线，取 0.5pt
IMAGE_DPR = 2  # 内嵌图片保留显示尺寸 2 倍的分辨率


def q(ns, tag):
    return "{%s}%s" % (ns, tag)


def local(el):
    return el.tag.split("}")[-1]


class Unsupported(Exception):
    """组合里有本模块不能保真合成的写法。"""


# ---------- 合成条件 ----------

def analyze(grp):
    """→ {"curves": 曲线段数, "has_text": bool, "has_frame": bool}"""
    curves = sum(1 for el in grp.iter() if local(el) in CURVE_TAGS)
    has_text = any((t.text or "").strip() for t in grp.iter(q(A, "t")))
    has_frame = any(True for _ in grp.iter(q(P, "graphicFrame")))
    return {"curves": curves, "has_text": has_text, "has_frame": has_frame}


def should_compose(grp):
    a = analyze(grp)
    return not a["has_text"] and not a["has_frame"] and a["curves"] >= MIN_CURVES


# ---------- 仿射变换：m = (a, b, c, d, e, f)，x' = a·x + c·y + e，y' = b·x + d·y + f ----------

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m, n):
    """m ∘ n：先 n 后 m。"""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + c * b2, b * a2 + d * b2, a * c2 + c * d2, b * c2 + d * d2,
            a * e2 + c * f2 + e, b * e2 + d * f2 + f)


def apply(m, x, y):
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _xfrm(el):
    """spPr / grpSpPr 下的 a:xfrm → (off, ext, chOff, chExt, rot 度, flipH, flipV)。"""
    x = el.find(q(A, "xfrm")) if el is not None else None
    if x is None:
        raise Unsupported("形状缺少 xfrm")
    pair = lambda n, a, b: (float(n.get(a)), float(n.get(b))) if n is not None else None
    on = lambda v: v in ("1", "true")
    return (pair(x.find(q(A, "off")), "x", "y"), pair(x.find(q(A, "ext")), "cx", "cy"),
            pair(x.find(q(A, "chOff")), "x", "y"), pair(x.find(q(A, "chExt")), "cx", "cy"),
            float(x.get("rot") or 0) / 60000, on(x.get("flipH")), on(x.get("flipV")))


def box_matrix(off, ext, rot, flip_h, flip_v):
    """形状自身框内坐标（0..w, 0..h）→ 父坐标：绕框中心翻转、旋转，再平移到 off。"""
    w, h = ext
    cx, cy = off[0] + w / 2, off[1] + h / 2
    r = math.radians(rot)
    cos, sin = math.cos(r), math.sin(r)
    sx, sy = (-1 if flip_h else 1), (-1 if flip_v else 1)
    m = (1, 0, 0, 1, -w / 2, -h / 2)
    m = mul((sx, 0, 0, sy, 0, 0), m)
    m = mul((cos, sin, -sin, cos, 0, 0), m)
    return mul((1, 0, 0, 1, cx, cy), m)


def group_matrix(off, ext, choff, chext, rot, flip_h, flip_v, place=True):
    """组内坐标 → 父坐标。place=False 时不平移到 off（用于顶层组合：输出坐标以组合左上角为原点）。"""
    kx = ext[0] / chext[0] if chext and chext[0] else 1
    ky = ext[1] / chext[1] if chext and chext[1] else 1
    inner = (kx, 0, 0, ky, -choff[0] * kx if choff else 0, -choff[1] * ky if choff else 0)
    return mul(box_matrix(off if place else (0, 0), ext, rot, flip_h, flip_v), inner)


# ---------- 公式 ----------

def _env(w, h):
    ss, ls = min(w, h), max(w, h)
    return {"w": w, "h": h, "l": 0, "t": 0, "r": w, "b": h, "hc": w / 2, "vc": h / 2,
            "wd2": w / 2, "hd2": h / 2, "wd3": w / 3, "hd3": h / 3, "wd4": w / 4, "hd4": h / 4,
            "wd5": w / 5, "hd5": h / 5, "wd6": w / 6, "hd6": h / 6, "wd8": w / 8, "hd8": h / 8,
            "wd10": w / 10, "hd10": h / 10, "wd12": w / 12, "wd32": w / 32,
            "ss": ss, "ls": ls, "ssd2": ss / 2, "ssd4": ss / 4, "ssd6": ss / 6, "ssd8": ss / 8,
            "ssd16": ss / 16, "ssd32": ss / 32,
            "cd2": 10800000, "cd4": 5400000, "cd8": 2700000,
            "3cd4": 16200000, "3cd8": 8100000, "5cd8": 13500000, "7cd8": 18900000}


def _rad(v):
    return math.radians(v / 60000)


_OPS = {
    "val": lambda x, y, z: x,
    "*/": lambda x, y, z: x * y / z,
    "+-": lambda x, y, z: x + y - z,
    "+/": lambda x, y, z: (x + y) / z,
    "?:": lambda x, y, z: y if x > 0 else z,
    "abs": lambda x, y, z: abs(x),
    "at2": lambda x, y, z: math.degrees(math.atan2(y, x)) * 60000,
    "cat2": lambda x, y, z: x * math.cos(math.atan2(z, y)),
    "cos": lambda x, y, z: x * math.cos(_rad(y)),
    "max": lambda x, y, z: max(x, y),
    "min": lambda x, y, z: min(x, y),
    "mod": lambda x, y, z: math.sqrt(x * x + y * y + z * z),
    "pin": lambda x, y, z: x if y < x else (z if y > z else y),
    "sat2": lambda x, y, z: x * math.sin(math.atan2(z, y)),
    "sin": lambda x, y, z: x * math.sin(_rad(y)),
    "sqrt": lambda x, y, z: math.sqrt(x),
    "tan": lambda x, y, z: x * math.tan(_rad(y)),
}


def eval_guides(env, *lists):
    for lst in lists:
        if lst is None:
            continue
        for gd in lst.findall(q(A, "gd")):
            f = (gd.get("fmla") or "").split()
            if not f or f[0] not in _OPS:
                raise Unsupported("公式未实现：%s" % gd.get("fmla"))
            args = [env[v] if v in env else float(v) for v in f[1:]] + [0, 0, 0]
            env[gd.get("name")] = _OPS[f[0]](*args[:3])
    return env


# ---------- 路径 ----------

class Path:
    """在形状自身坐标系里画，输出时整体套用变换矩阵。"""

    def __init__(self, m):
        self.m, self.cmds, self.cur, self.start = m, [], (0.0, 0.0), (0.0, 0.0)

    def _p(self, x, y):
        return "%.0f %.0f" % apply(self.m, x, y)

    def move(self, x, y):
        self.cmds.append("M" + self._p(x, y)); self.cur = self.start = (x, y)

    def line(self, x, y):
        self.cmds.append("L" + self._p(x, y)); self.cur = (x, y)

    def cubic(self, x1, y1, x2, y2, x, y):
        self.cmds.append("C%s %s %s" % (self._p(x1, y1), self._p(x2, y2), self._p(x, y))); self.cur = (x, y)

    def quad(self, x1, y1, x, y):
        self.cmds.append("Q%s %s" % (self._p(x1, y1), self._p(x, y))); self.cur = (x, y)

    def arc(self, wr, hr, st, sw):
        """DrawingML arcTo：从当前点沿椭圆走 sw；st/sw 为可视角（60000 分之一度），转成参数角后拆成贝塞尔。"""
        if wr <= 0 or hr <= 0:
            return
        th0, dth = _rad(st), _rad(sw)
        par = lambda th: math.atan2(wr * math.sin(th), hr * math.cos(th))
        t0 = par(th0)
        if abs(dth) >= 2 * math.pi - 1e-9:
            dt = math.copysign(2 * math.pi, dth)
        else:
            dt = par(th0 + dth) - t0
            if dth > 0 and dt <= 0: dt += 2 * math.pi
            if dth < 0 and dt >= 0: dt -= 2 * math.pi
        cx, cy = self.cur[0] - wr * math.cos(t0), self.cur[1] - hr * math.sin(t0)
        n = max(1, math.ceil(abs(dt) / (math.pi / 2) - 1e-9))
        step = dt / n
        for i in range(n):
            a1, a2 = t0 + step * i, t0 + step * (i + 1)
            k = 4 / 3 * math.tan((a2 - a1) / 4)
            x1, y1 = cx + wr * math.cos(a1), cy + hr * math.sin(a1)
            x2, y2 = cx + wr * math.cos(a2), cy + hr * math.sin(a2)
            self.cubic(x1 - k * wr * math.sin(a1), y1 + k * hr * math.cos(a1),
                       x2 + k * wr * math.sin(a2), y2 - k * hr * math.cos(a2), x2, y2)

    def close(self):
        self.cmds.append("Z"); self.cur = self.start

    def d(self):
        return " ".join(self.cmds)


def cust_geom(cg, w, h, m):
    """custGeom → [(d, 可填充, 可描边)]。"""
    env = eval_guides(_env(w, h), cg.find(q(A, "avLst")), cg.find(q(A, "gdLst")))
    out = []
    for path in cg.find(q(A, "pathLst")).findall(q(A, "path")):
        pw, ph = float(path.get("w") or w or 1), float(path.get("h") or h or 1)
        kx, ky = (w / pw if pw else 1), (h / ph if ph else 1)
        vx = lambda v: env[v] if v in env else float(v) * kx
        vy = lambda v: env[v] if v in env else float(v) * ky
        va = lambda v: env[v] if v in env else float(v)
        pts = lambda c: [(vx(p.get("x")), vy(p.get("y"))) for p in c.findall(q(A, "pt"))]
        pa = Path(m)
        for c in path:
            t = local(c)
            if t == "moveTo": pa.move(*pts(c)[0])
            elif t == "lnTo": pa.line(*pts(c)[0])
            elif t == "cubicBezTo":
                (x1, y1), (x2, y2), (x, y) = pts(c); pa.cubic(x1, y1, x2, y2, x, y)
            elif t == "quadBezTo":
                (x1, y1), (x, y) = pts(c); pa.quad(x1, y1, x, y)
            elif t == "arcTo": pa.arc(vx(c.get("wR")), vy(c.get("hR")), va(c.get("stAng")), va(c.get("swAng")))
            elif t == "close": pa.close()
        if pa.cmds:
            out.append((pa.d(), path.get("fill") != "none", path.get("stroke") not in ("0", "false")))
    return out


def _adj(geom, name, default):
    for gd in geom.findall(q(A, "avLst") + "/" + q(A, "gd")):
        if gd.get("name") == name:
            f = (gd.get("fmla") or "").split()
            if len(f) == 2 and f[0] == "val":
                return float(f[1])
    return default


def prst_geom(geom, w, h, m):
    """常用预设形状 → [(d, 可填充, 可描边)]；其余预设形状不支持。"""
    prst, pa, ss = geom.get("prst"), Path(m), min(w, h)
    if prst == "rect":
        pa.move(0, 0); pa.line(w, 0); pa.line(w, h); pa.line(0, h); pa.close()
    elif prst == "roundRect":
        r = ss * min(max(_adj(geom, "adj", 16667), 0), 50000) / 100000
        pa.move(0, r); pa.arc(r, r, 10800000, 5400000); pa.line(w - r, 0); pa.arc(r, r, 16200000, 5400000)
        pa.line(w, h - r); pa.arc(r, r, 0, 5400000); pa.line(r, h); pa.arc(r, r, 5400000, 5400000); pa.close()
    elif prst == "ellipse":
        pa.move(0, h / 2); pa.arc(w / 2, h / 2, 10800000, 21600000); pa.close()
    elif prst in ("line", "straightConnector1"):
        pa.move(0, 0); pa.line(w, h)
        return [(pa.d(), False, True)]
    elif prst == "triangle":
        x = w * min(max(_adj(geom, "adj", 50000), 0), 100000) / 100000
        pa.move(x, 0); pa.line(w, h); pa.line(0, h); pa.close()
    elif prst == "rtTriangle":
        pa.move(0, 0); pa.line(w, h); pa.line(0, h); pa.close()
    elif prst == "diamond":
        pa.move(w / 2, 0); pa.line(w, h / 2); pa.line(w / 2, h); pa.line(0, h / 2); pa.close()
    elif prst == "arc":
        # 预设形状 arc：外框内切椭圆上从 adj1 到 adj2 的一段弧（可视角，顺时针）
        st, end = _adj(geom, "adj1", 16200000), _adj(geom, "adj2", 0)
        sw = (end - st) % 21600000 or 21600000
        th = _rad(st)
        t0 = math.atan2(w / 2 * math.sin(th), h / 2 * math.cos(th))
        sx, sy = w / 2 + w / 2 * math.cos(t0), h / 2 + h / 2 * math.sin(t0)
        fill = Path(m)
        fill.move(sx, sy); fill.arc(w / 2, h / 2, st, sw); fill.line(w / 2, h / 2); fill.close()
        pa.move(sx, sy); pa.arc(w / 2, h / 2, st, sw)
        return [(fill.d(), True, False), (pa.d(), False, True)]
    else:
        raise Unsupported("预设形状未实现：%s" % prst)
    return [(pa.d(), True, True)]


def preset_polygon(geom, w, h):
    """多边形类预设形状的顶点（形状自身坐标，未翻转），按 OOXML presetShapeDefinitions 的公式计算；
    不是多边形的预设形状返回 None。供报告输出 vertices，页面用 clip-path: polygon 还原。"""
    prst = geom.get("prst")
    ss = min(w, h) or 1
    pin = lambda lo, v, hi: min(max(v, lo), hi)
    hc, vc = w / 2, h / 2
    if prst == "triangle":
        x1 = w * pin(0, _adj(geom, "adj", 50000), 100000) / 100000
        return [(x1, 0), (w, h), (0, h)]
    if prst == "rtTriangle":
        return [(0, 0), (w, h), (0, h)]
    if prst == "diamond":
        return [(hc, 0), (w, vc), (hc, h), (0, vc)]
    if prst == "parallelogram":
        x2 = ss * pin(0, _adj(geom, "adj", 25000), 100000 * w / ss) / 100000
        return [(0, h), (x2, 0), (w, 0), (w - x2, h)]
    if prst == "trapezoid":
        x2 = ss * pin(0, _adj(geom, "adj", 25000), 50000 * w / ss) / 100000
        return [(0, h), (x2, 0), (w - x2, 0), (w, h)]
    if prst == "pentagon":
        swd2 = hc * _adj(geom, "hf", 105146) / 100000
        shd2 = vc * _adj(geom, "vf", 110557) / 100000
        svc = vc * _adj(geom, "vf", 110557) / 100000
        dx1, dx2 = swd2 * math.cos(math.radians(18)), swd2 * math.cos(math.radians(306))
        dy1, dy2 = shd2 * math.sin(math.radians(18)), shd2 * math.sin(math.radians(306))
        return [(hc - dx1, svc - dy1), (hc, 0), (hc + dx1, svc - dy1), (hc + dx2, svc - dy2), (hc - dx2, svc - dy2)]
    if prst == "hexagon":
        x1 = ss * pin(0, _adj(geom, "adj", 25000), 50000 * w / ss) / 100000
        dy1 = vc * _adj(geom, "vf", 115470) / 100000 * math.sin(math.radians(60))
        return [(0, vc), (x1, vc - dy1), (w - x1, vc - dy1), (w, vc), (w - x1, vc + dy1), (x1, vc + dy1)]
    if prst == "octagon":
        x1 = ss * pin(0, _adj(geom, "adj", 29289), 50000) / 100000
        return [(0, x1), (x1, 0), (w - x1, 0), (w, x1), (w, h - x1), (w - x1, h), (x1, h), (0, h - x1)]
    if prst == "homePlate":
        x1 = w - ss * pin(0, _adj(geom, "adj", 50000), 100000 * w / ss) / 100000
        return [(0, 0), (x1, 0), (w, vc), (x1, h), (0, h)]
    if prst == "chevron":
        x1 = ss * pin(0, _adj(geom, "adj", 50000), 100000 * w / ss) / 100000
        return [(0, 0), (w - x1, 0), (w, vc), (w - x1, h), (0, h), (x1, vc)]
    return None


# ---------- 填充 / 描边 ----------

_DASH = {"dash": (4, 3), "sysDash": (3, 1), "sysDot": (1, 1), "dot": (1, 3), "lgDash": (8, 3),
         "dashDot": (4, 3, 1, 3), "sysDashDot": (3, 1, 1, 1), "lgDashDot": (8, 3, 1, 3),
         "sysDashDotDot": (3, 1, 1, 1, 1, 1), "lgDashDotDot": (8, 3, 1, 3, 1, 3)}


class Painter:
    def __init__(self, color_fn, px_per_emu=None):
        self.color_fn = color_fn  # holder → (hex, alpha) | None
        self.px_per_emu = px_per_emu  # HTML 画布上每 EMU 的像素数，用于给内嵌图片降采样

    def color(self, holder, what):
        c = self.color_fn(holder)
        if c is None:
            raise Unsupported("%s颜色无法解析" % what)
        return c

    def mean_color(self, grad):
        stops = [self.color(gs, "渐变色标") for gs in grad.iter(q(A, "gs"))]
        if not stops:
            raise Unsupported("渐变没有色标")
        rgb = [sum(int(hexv[i:i + 2], 16) for hexv, _ in stops) / len(stops) for i in (1, 3, 5)]
        return "#%02X%02X%02X" % tuple(round(v) for v in rgb), sum(a for _, a in stops) / len(stops)

    def fill(self, props, style, gfill):
        """→ (hex, alpha) 或 None（无填充）。"""
        if props is not None:
            if props.find(q(A, "noFill")) is not None:
                return None
            if props.find(q(A, "solidFill")) is not None:
                return self.color(props.find(q(A, "solidFill")), "填充")
            if props.find(q(A, "grpFill")) is not None:
                return gfill
            for t in ("gradFill", "blipFill", "pattFill"):
                if props.find(q(A, t)) is not None:
                    raise Unsupported("不支持的填充：%s" % t)
        ref = style.find(q(A, "fillRef")) if style is not None else None
        if ref is not None and ref.get("idx") not in ("0", None):
            return self.color(ref, "填充")
        return None

    def stroke(self, props, style):
        """→ (hex, alpha, 线宽 EMU, dash) 或 None。"""
        ln = props.find(q(A, "ln")) if props is not None else None
        ref = style.find(q(A, "lnRef")) if style is not None else None
        has_ref = ref is not None and ref.get("idx") not in ("0", None)
        if ln is not None:
            for end in ("headEnd", "tailEnd"):
                e = ln.find(q(A, end))
                if e is not None and e.get("type") not in (None, "none"):
                    raise Unsupported("不支持的线端箭头")
            if ln.find(q(A, "noFill")) is not None:
                return None
            if ln.find(q(A, "pattFill")) is not None:
                raise Unsupported("不支持的描边填充：pattFill")
            if ln.find(q(A, "solidFill")) is not None:
                c = self.color(ln.find(q(A, "solidFill")), "描边")
            elif ln.find(q(A, "gradFill")) is not None:
                # 渐变描边多是细线，渐变几乎不可见，取各色标平均色近似
                c = self.mean_color(ln.find(q(A, "gradFill")))
            elif has_ref:
                c = self.color(ref, "描边")
            else:
                return None
            w = float(ln.get("w") if ln.get("w") is not None else DEFAULT_LINE_W)
            if w <= 0:
                w = HAIRLINE_W
            dash = ln.find(q(A, "prstDash"))
            return c + (w, dash.get("val") if dash is not None else None)
        if has_ref:
            return self.color(ref, "描边") + (DEFAULT_LINE_W, None)
        return None


def _paint_attrs(fill, stroke):
    out = []
    if fill is None:
        out.append('fill="none"')
    else:
        out.append('fill="%s"' % fill[0])
        if fill[1] < 1: out.append('fill-opacity="%.3g"' % fill[1])
    if stroke is None:
        out.append('stroke="none"')
    else:
        # 线宽是绝对值：PowerPoint 缩放组合时线宽不变，不能乘组变换的缩放比例
        hexv, alpha, sw, dash = stroke
        out.append('stroke="%s" stroke-width="%.0f"' % (hexv, sw))
        if alpha < 1: out.append('stroke-opacity="%.3g"' % alpha)
        if dash in _DASH:
            out.append('stroke-dasharray="%s"' % " ".join("%.0f" % (v * sw) for v in _DASH[dash]))
    return " ".join(out)


# ---------- 遍历 ----------

def _group_fill(painter, grpSpPr, inherited):
    """组合自己的填充，供子形状的 <a:grpFill/> 使用；未声明时沿用上层。"""
    if grpSpPr is None:
        return inherited
    if grpSpPr.find(q(A, "noFill")) is not None:
        return None
    if grpSpPr.find(q(A, "solidFill")) is not None:
        return painter.color(grpSpPr.find(q(A, "solidFill")), "组合填充")
    for t in ("gradFill", "blipFill", "pattFill"):
        if grpSpPr.find(q(A, t)) is not None:
            raise Unsupported("不支持的组合填充：%s" % t)
    return inherited


def _picture(pic, part, m, painter):
    blip = pic.find(".//" + q(A, "blip"))
    rid = blip.get(q(R, "embed")) if blip is not None else None
    if not rid:
        raise Unsupported("图片不是内嵌图片")
    img = part.related_part(rid)
    blob, ctype = img.blob, img.content_type
    props = pic.find(q(P, "spPr"))
    geom = props.find(q(A, "prstGeom")) if props is not None else None
    shape = geom.get("prst") if geom is not None else "rect"
    if shape not in ("rect", "ellipse"):
        raise Unsupported("图片裁成了不支持的形状：%s" % shape)
    _, ext, _, _, _, _, _ = _xfrm(props)
    src = pic.find(".//" + q(A, "srcRect"))
    cropped = src is not None and any(src.get(k) not in (None, "0") for k in ("l", "t", "r", "b"))
    # 裁切、形状遮罩、降采样都直接做进位图：不依赖转换服务对 SVG clipPath 的支持，也避免内联 HTML 过大
    from PIL import Image, ImageDraw
    if ctype not in ("image/png", "image/jpeg", "image/gif"):
        raise Unsupported("组合内图片格式不支持：%s" % ctype)
    im = Image.open(io.BytesIO(blob))
    changed = cropped or shape == "ellipse"
    if cropped:
        W, H = im.size
        l, t, r, b = (float(src.get(k) or 0) / 100000 for k in ("l", "t", "r", "b"))
        im = im.crop((max(0, round(W * l)), max(0, round(H * t)),
                      min(W, round(W * (1 - r))), min(H, round(H * (1 - b)))))
    if painter.px_per_emu:
        tw = math.ceil(ext[0] * math.hypot(m[0], m[1]) * painter.px_per_emu * IMAGE_DPR)
        th = math.ceil(ext[1] * math.hypot(m[2], m[3]) * painter.px_per_emu * IMAGE_DPR)
        size = (min(im.size[0], max(tw, 1)), min(im.size[1], max(th, 1)))
        if size != im.size:
            im, changed = im.resize(size, Image.LANCZOS), True
    if changed:
        alpha = shape == "ellipse" or im.mode in ("RGBA", "LA", "P")
        im = im.convert("RGBA" if alpha else "RGB")
        if shape == "ellipse":
            mask = Image.new("L", im.size, 0)
            ImageDraw.Draw(mask).ellipse((0, 0, im.size[0] - 1, im.size[1] - 1), fill=255)
            im.putalpha(Image.composite(im.getchannel("A"), mask, mask))
        buf = io.BytesIO()
        im.save(buf, format="PNG" if alpha else "JPEG", quality=90)
        blob, ctype = buf.getvalue(), ("image/png" if alpha else "image/jpeg")
    # 图片层用 <img> 放置，只能表达轴对齐的框：翻转做进位图，旋转不支持
    a, b_, c, d, e, f = m
    if abs(b_) > 1e-9 or abs(c) > 1e-9:
        raise Unsupported("组合内图片有旋转")
    if a < 0 or d < 0:
        im = Image.open(io.BytesIO(blob)) if not changed else im
        if a < 0: im = im.transpose(Image.FLIP_LEFT_RIGHT)
        if d < 0: im = im.transpose(Image.FLIP_TOP_BOTTOM)
        alpha = im.mode in ("RGBA", "LA", "P")
        im = im.convert("RGBA" if alpha else "RGB")
        buf = io.BytesIO()
        im.save(buf, format="PNG" if alpha else "JPEG", quality=90)
        blob, ctype = buf.getvalue(), ("image/png" if alpha else "image/jpeg")
    (x0, y0), (x1, y1) = apply(m, 0, 0), apply(m, ext[0], ext[1])
    return {"blob": blob, "ext": "png" if ctype == "image/png" else ("jpg" if ctype == "image/jpeg" else ctype.split("/")[-1]),
            "box": (min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))}


def _walk(node, m, part, painter, gfill, out):
    for el in node:
        t = local(el)
        if t in ("nvGrpSpPr", "grpSpPr", "extLst"):
            continue
        if t == "grpSp":
            gp = el.find(q(P, "grpSpPr"))
            off, ext, choff, chext, rot, fh, fv = _xfrm(gp)
            _walk(el, mul(m, group_matrix(off, ext, choff, chext, rot, fh, fv)), part, painter,
                  _group_fill(painter, gp, gfill), out)
        elif t in ("sp", "cxnSp"):
            props, style = el.find(q(P, "spPr")), el.find(q(P, "style"))
            ef = props.find(q(A, "effectLst")) if props is not None else None
            if ef is not None and len(ef):
                raise Unsupported("不支持的特效")
            off, ext, _, _, rot, fh, fv = _xfrm(props)
            sm = mul(m, box_matrix(off, ext, rot, fh, fv))
            cg, pg = props.find(q(A, "custGeom")), props.find(q(A, "prstGeom"))
            if cg is not None:
                geo = cust_geom(cg, ext[0], ext[1], sm)
            elif pg is not None:
                geo = prst_geom(pg, ext[0], ext[1], sm)
            else:
                raise Unsupported("形状没有几何定义")
            fill, stroke = painter.fill(props, style, gfill), painter.stroke(props, style)
            for d, can_fill, can_stroke in geo:
                f, s = (fill if can_fill else None), (stroke if can_stroke else None)
                if f is None and s is None:
                    continue
                out.append(("vec", '<path d="%s" %s/>' % (d, _paint_attrs(f, s))))
        elif t == "pic":
            off, ext, _, _, rot, fh, fv = _xfrm(el.find(q(P, "spPr")))
            out.append(("img", _picture(el, part, mul(m, box_matrix(off, ext, rot, fh, fv)), painter)))
        elif t == "graphicFrame":
            raise Unsupported("组合内有图表或表格")
        elif el.tag == q(MC, "AlternateContent"):
            raise Unsupported("组合内有兼容性替代内容")
        else:
            raise Unsupported("组合内有未处理的元素：%s" % t)


def compose(grp, part, color_fn, px_per_emu=None):
    """顶层组合 → (图层列表, 绘制元素数)。坐标以组合左上角为原点、单位 EMU。

    图层按层叠顺序由下到上：{"svg": 文本}（viewBox 即整个组合框）或
    {"picture": 位图字节, "ext": 扩展名, "box": (x, y, w, h)}。
    px_per_emu 给出时，图片按显示尺寸的 IMAGE_DPR 倍降采样。"""
    gp = grp.find(q(P, "grpSpPr"))
    off, ext, choff, chext, rot, fh, fv = _xfrm(gp)
    if rot:
        raise Unsupported("顶层组合有旋转")
    painter = Painter(color_fn, px_per_emu)
    out = []
    _walk(grp, group_matrix(off, ext, choff, chext, rot, fh, fv, place=False), part, painter,
          _group_fill(painter, gp, None), out)
    if not out:
        raise Unsupported("组合内没有可见元素")
    layers, run = [], []

    def flush():
        if run:
            layers.append({"svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %.0f %.0f">\n%s\n</svg>\n'
                                  % (ext[0], ext[1], "\n".join(run))})
            run.clear()

    for kind, item in out:
        if kind == "vec":
            run.append(item)
        else:
            flush()
            layers.append({"picture": item["blob"], "ext": item["ext"], "box": item["box"]})
    flush()
    return layers, len(out)
