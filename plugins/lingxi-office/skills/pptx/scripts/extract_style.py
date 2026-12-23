"""提取 PPTX 指定页的配色/字体/布局/图片，输出 style_report.json，供 HTML 复刻。
# -*- coding: utf-8 -*-

用法:
    extract_style(<input.pptx>, <output_dir>, [1, 2, 3])
    命令行入口：pptx_cli.py extract-style <input.pptx> -o <output_dir> --slides 1,2,3

说明:
    - 坐标统一换算到宽 1280px 的 HTML 画布，高按模板比例（16:9 为 720）；画布尺寸见报告顶层 canvas
    - 字号、线宽在 pt 之外同时给出 px（与坐标同一比例），HTML 直接使用 px，不再自行换算
    - FREEFORM（任意多边形）解析 custGeom 路径，输出 svg_path_d（百分比坐标 0-100）
      供 HTML 内联 SVG 复刻；simple/shape_hint 标记 CSS 可还原的简单图形
    - 填充解析 XML 优先：solidFill/fillRef 的 schemeClr 携带的 lumMod/lumOff
      亮度修饰会应用到主题色上直接算出最终 hex（fill 字段），避免只报主题色名丢修饰
    - 背景按 slide → layout → master 取第一个声明了背景的层：图片写 bg_image，纯色/渐变写 bg_fill，
      来源层写 bg_from
    - 版式层、母版层上实际显示在页面上的形状写 inherited_shapes（很多模板把 Logo、色条、装饰放在
      版式/母版层）：母版在前、版式在后，每项带 from；跳过占位符和隐藏形状，遵守 showMasterSp
    - 主题色取第一个母版关联 theme part 的 clrScheme
    - 图片（picture 及组合图片层）烘焙成成品（见 picture_bake）：裁切、形状蒙版、翻转、旋转做进位图，
      并裁到画布内，pos 为最终框，页面按 pos 直接放置；无法烘焙时保留原图与 crop，用 bake_skipped 说明原因
    - 原样输出的图片（无需加工的图片、背景图、图片填充）分辨率不超过显示尺寸的 2 倍，保持原图比例，
      长边不缩到 1280 以下（见 picture_bake.limit_size）；平铺填充和无法烘焙的图片保留原图
"""
import os, re, hashlib, json, collections
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

import group_svg
import picture_bake

NS_A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
NS_R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
NS_P = 'http://schemas.openxmlformats.org/presentationml/2006/main'


# 本次提取的画布换算和资源状态，由 extract_style() 设置；下面的辅助函数直接读取
SCALE = PT_TO_PX = None   # EMU → HTML px；1pt 对应的 px
CANVAS_PX = None          # HTML 画布 (宽, 高)，图片烘焙时裁到其中
img_dir = None            # 图片输出目录
hash_map = {}             # 图片内容 hash → 已保存路径
tc = {}                   # 主题色（含 tx1/bg1 等别名）


def px(emu): return round(emu * SCALE, 1)


def save_blob(blob, ext):
    """按内容 hash 去重保存图片，返回路径。"""
    h = hashlib.md5(blob).hexdigest()[:10]
    if h in hash_map: return hash_map[h]
    p = os.path.join(img_dir, f"img_{h}.{ext}")
    open(p, 'wb').write(blob)
    hash_map[h] = p
    return p

# ---- 颜色修饰与 freeform 路径解析 ----
def _apply_lum_modifiers(hex_color, lum_mod=None, lum_off=None):
    """OOXML 亮度修饰（HSL）: L' = L×lumMod/100000 + lumOff/100000。"""
    if lum_mod is None and lum_off is None:
        return hex_color
    try:
        import colorsys
        h = hex_color.lstrip('#')
        if len(h) != 6:
            return hex_color
        r, g, b = int(h[0:2], 16)/255, int(h[2:4], 16)/255, int(h[4:6], 16)/255
        hue, lig, sat = colorsys.rgb_to_hls(r, g, b)
        if lum_mod is not None:
            lig *= int(lum_mod)/100000
        if lum_off is not None:
            lig += int(lum_off)/100000
        lig = max(0.0, min(1.0, lig))
        r2, g2, b2 = colorsys.hls_to_rgb(hue, lig, sat)
        return '#%02X%02X%02X' % (int(r2*255+0.5), int(g2*255+0.5), int(b2*255+0.5))
    except Exception:
        return hex_color

def _color_choice_info(parent, host):
    """颜色选择元素（srgbClr/schemeClr/sysClr）→ dict：最终 color（含 lumMod/lumOff 修饰）、
    opacity、原始 theme 名与 theme_mods。解析失败返回 None。"""
    if parent is None:
        return None
    srgb = parent.find(f'{{{NS_A}}}srgbClr')
    if srgb is not None:
        out = {"color": '#' + (srgb.get('val') or '000000').upper()}
        a = srgb.find(f'{{{NS_A}}}alpha')
        if a is not None:
            out["opacity"] = round(int(a.get('val'))/100000, 3)
        return out
    sch = parent.find(f'{{{NS_A}}}schemeClr')
    if sch is not None:
        val = sch.get('val')
        mods, alpha = {}, None
        for ch in sch:
            tag = ch.tag.split('}')[-1]
            if tag in ('lumMod', 'lumOff'):
                mods[tag] = ch.get('val')
            elif tag == 'alpha':
                alpha = round(int(ch.get('val'))/100000, 3)
        out = {"theme": val}
        if mods:
            out["theme_mods"] = mods
        base = tc.get(val)
        if base and base != '?':
            out["color"] = _apply_lum_modifiers(base, mods.get('lumMod'), mods.get('lumOff'))
        if alpha is not None:
            out["opacity"] = alpha
        return out
    sysc = parent.find(f'{{{NS_A}}}sysClr')
    if sysc is not None and sysc.get('lastClr'):
        return {"color": '#' + sysc.get('lastClr').upper()}
    return None

def _parse_freeform_path(sh):
    """custGeom → SVG path d（百分比坐标 0-100，已解析 gdLst 变量），失败返回 None。"""
    try:
        cust = sh._element.find(f'.//{{{NS_A}}}custGeom')
        if cust is None:
            return None
        path_el = cust.find(f'{{{NS_A}}}pathLst/{{{NS_A}}}path')
        if path_el is None:
            return None
        coords = {}
        gd_lst = cust.find(f'{{{NS_A}}}gdLst')
        if gd_lst is not None:
            for gd in gd_lst.findall(f'{{{NS_A}}}gd'):
                name = gd.get('name') or ''
                if not re.match(r'p\d+[xy]\d+', name):
                    continue
                parts = (gd.get('fmla') or '').split()
                if len(parts) == 4 and parts[0] == '*/':
                    try:
                        coords[name] = round(int(parts[1]) / int(parts[3]) * 100, 1)
                    except Exception:
                        pass
        pw = int(path_el.get('w', '1'))
        ph = int(path_el.get('h', '1'))
        def _resolve(v, axis):
            if v in coords:
                return coords[v]
            try:
                return round(int(v) / (pw if axis == 'x' else ph) * 100, 2)
            except Exception:
                return 0
        def _pt(p):
            return f"{_resolve(p.get('x', '0'), 'x')} {_resolve(p.get('y', '0'), 'y')}"
        cmds = []
        for child in path_el:
            tag = child.tag.split('}')[-1]
            pts = child.findall(f'{{{NS_A}}}pt')
            if tag == 'moveTo' and pts:
                cmds.append(f"M {_pt(pts[0])}")
            elif tag == 'lnTo' and pts:
                cmds.append(f"L {_pt(pts[0])}")
            elif tag == 'cubicBezTo' and len(pts) == 3:
                cmds.append(f"C {_pt(pts[0])} {_pt(pts[1])} {_pt(pts[2])}")
            elif tag == 'quadBezTo' and len(pts) == 2:
                cmds.append(f"Q {_pt(pts[0])} {_pt(pts[1])}")
            elif tag == 'close':
                cmds.append("Z")
        return ' '.join(cmds) if cmds else None
    except Exception:
        return None

def _is_degenerate_path(d):
    """path 退化（所有数值坐标相同或全为 0）。"""
    nums = re.findall(r'[\d.]+', d or '')
    return len(set(nums)) <= 1

def _is_simple_freeform(d, w_px, h_px, slide_w=1280, slide_h=720):
    """CSS 可轻松还原的简单图形（命令数 ≤ 12 或大面积纯直线矩形）。"""
    cmd_types = [c for c in d.strip().split() if c.isalpha()]
    if len(cmd_types) <= 12:
        return True
    if all(c in ('M', 'L', 'Z') for c in cmd_types) and len(cmd_types) <= 6:
        if (w_px * h_px) / (slide_w * slide_h) >= 0.20:
            return True
    return False

def _detect_shape_hint(d, w_px, h_px):
    """根据 path 命令模式推断形状类型，返回 hint 字符串或 None。"""
    if d is None:
        return None
    cmd_types = [c for c in d.strip().split() if c.isalpha()]
    n_c = cmd_types.count('C')
    n_l = cmd_types.count('L')
    if n_c == 0:
        return None
    aspect = max(w_px, h_px) / max(min(w_px, h_px), 1)
    if n_l >= n_c:
        return 'rounded_rect'
    if aspect <= 1.3:
        return 'circle'
    return 'ellipse'

def get_blip(el, host_part):
    blip = el.find(f'.//{{{NS_A}}}blip')
    if blip is None: return None
    rid = blip.get(f'{{{NS_R}}}embed')
    if not rid or rid not in host_part.rels: return None
    part = host_part.rels[rid].target_part
    ext = (getattr(part, 'ext', None) or 'png').lstrip('.')
    return part.blob, ext

def _picture_shape(el):
    """图片的裁切形状 → (路径 d 列表, 框宽, 框高)，坐标在形状自身框内（EMU）；矩形返回 None。
    不支持的预设形状由 group_svg 抛 Unsupported。"""
    spPr = el.find(f'{{{NS_P}}}spPr')
    x = spPr.find(f'{{{NS_A}}}xfrm') if spPr is not None else None
    ext = x.find(f'{{{NS_A}}}ext') if x is not None else None
    if ext is None:
        return None
    w, h = float(ext.get("cx") or 0), float(ext.get("cy") or 0)
    if not w or not h:
        return None
    cg, pg = spPr.find(f'{{{NS_A}}}custGeom'), spPr.find(f'{{{NS_A}}}prstGeom')
    if cg is not None:
        geo = group_svg.cust_geom(cg, w, h, group_svg.IDENTITY)
    elif pg is not None and pg.get("prst") != "rect":
        geo = group_svg.prst_geom(pg, w, h, group_svg.IDENTITY)
    else:
        return None
    paths = [d for d, can_fill, _ in geo if can_fill]
    return (paths, w, h) if paths else None

def _check_stretch(el):
    """只支持默认的拉伸填满；平铺、fillRect 内缩不烘焙。"""
    bf = el.find(f'{{{NS_P}}}blipFill')
    if bf is None:
        return
    if bf.find(f'{{{NS_A}}}tile') is not None:
        raise picture_bake.Unsupported("图片为平铺填充")
    fr = bf.find(f'{{{NS_A}}}stretch/{{{NS_A}}}fillRect')
    if fr is not None and any(fr.get(k) not in (None, "0") for k in ("l", "t", "r", "b")):
        raise picture_bake.Unsupported("图片填充框有内缩（fillRect）")

def _blip_opacity(el):
    """blip 的 alphaModFix（图片整体透明度）→ 0..1，没有时为 1。"""
    a = el.find(f'.//{{{NS_A}}}blip/{{{NS_A}}}alphaModFix')
    return int(a.get("amt") or 100000) / 100000 if a is not None else 1.0

def picture_info(sh, blip, info):
    """图片烘焙成成品，返回写入报告的字段，并把 info 的 pos 改成最终框、去掉已做进位图的几何字段。
    完全在画布外的图片返回 offcanvas；无法烘焙时保留原图与 crop、opacity，用 bake_skipped 说明原因。"""
    blob, ext = blip
    try:
        crop = (sh.crop_left, sh.crop_top, sh.crop_right, sh.crop_bottom)
    except Exception:
        crop = None
    opacity = _blip_opacity(sh._element)
    try:
        if not info.get("pos"):
            raise picture_bake.Unsupported("图片缺少位置")
        _check_stretch(sh._element)
        r = picture_bake.bake(blob, ext, info["pos"], CANVAS_PX, crop, _picture_shape(sh._element),
                              info.get("flip", ""), info.get("rotation", 0), opacity)
    except (picture_bake.Unsupported, group_svg.Unsupported) as e:
        out = {"picture": save_blob(blob, ext), "bake_skipped": str(e)}
        if crop:
            out["crop"] = [round(v, 3) for v in crop]
        if opacity < 1:
            out["opacity"] = round(opacity, 3)
        return out
    for k in ("flip", "rotation", "geom", "vertices"):
        info.pop(k, None)
    if r is None:
        return {"offcanvas": True}
    info["pos"] = r["pos"]
    out = {"picture": save_blob(r["blob"], r["ext"]), "baked": True}
    if r["clipped"]:
        out["clipped"] = r["clipped"]
    return out

def _solid_entry(ci, extra=None):
    """_color_choice_info → 报告字段：fill(最终 hex)/fill_theme/fill_theme_mods/fill_opacity。"""
    if not ci:
        return None
    out = {}
    if extra:
        out.update(extra)
    if "theme" in ci:
        out["fill_theme"] = ci["theme"]
    if "theme_mods" in ci:
        out["fill_theme_mods"] = ci["theme_mods"]
    if ci.get("color"):
        out["fill"] = ci["color"]
    if "opacity" in ci:
        out["fill_opacity"] = ci["opacity"]
    return out if ("fill" in out or "fill_theme" in out) else None

def _limited_blip(blob, ext, box, bf=None):
    """图片填充按显示框 box=(宽, 高)（页面像素）限分辨率；平铺填充（<a:tile>）缩放会改变平铺块大小，原样保留。"""
    if not box or (bf is not None and bf.find(f'{{{NS_A}}}tile') is not None):
        return blob, ext
    return picture_bake.limit_size(blob, ext, *box)

def _props_fill(props, host, box=None):
    """spPr / bgPr 里直接声明的填充 → 报告字段。显式 noFill 返回 {}，没有可用声明返回 None。
    box 为填充显示框 (宽, 高)，图片填充按它限分辨率。"""
    if props.find(f'{{{NS_A}}}noFill') is not None:
        return {}
    sf = props.find(f'{{{NS_A}}}solidFill')
    if sf is not None:
        e = _solid_entry(_color_choice_info(sf, host))
        if e:
            return e
    gf = props.find(f'{{{NS_A}}}gradFill')
    if gf is not None:
        stops = []
        for gs in gf.findall(f'.//{{{NS_A}}}gs'):
            ci = _color_choice_info(gs, host)
            stops.append(ci.get("color") if ci and ci.get("color") else '?')
        if stops:
            return {"grad": stops}
    bf = props.find(f'{{{NS_A}}}blipFill')
    if bf is not None:
        r = get_blip(bf, host)
        if r:
            return {"picfill": save_blob(*_limited_blip(*r, box, bf))}
    return None

def fill_info(sh, host, box=None):
    """返回填充描述 dict 或 None。XML 优先（保留 lumMod/lumOff/alpha），
    fillRef（p:style 主题样式引用）其次，python-pptx API 兜底。box 为形状显示框 (宽, 高)。"""
    if not hasattr(sh, "fill"):
        return None
    spPr = None
    for child in sh._element:
        if child.tag.split('}')[-1] == 'spPr':
            spPr = child
            break
    if spPr is not None:
        f = _props_fill(spPr, host, box)
        if f is not None:
            return f or None
    # fillRef 回退：p:style 引用的主题填充常自带 schemeClr+lumMod/lumOff
    fill_ref = sh._element.find(f'.//{{{NS_A}}}fillRef')
    if fill_ref is not None:
        e = _solid_entry(_color_choice_info(fill_ref, host), extra={"fill_from": "fillRef"})
        if e and "fill" in e:
            return e
    # API 兜底（旧行为）
    try:
        t = sh.fill.type
    except Exception:
        return None
    if t is None: return None
    ts = str(t)
    if "SOLID" in ts:
        try: return {"fill": '#' + str(sh.fill.fore_color.rgb)}
        except Exception:
            try: return {"fill_theme": str(sh.fill.fore_color.theme_color)}
            except Exception: return {"fill": "?"}
    if "GRADIENT" in ts:
        stops = []
        for s in sh.fill.gradient_stops:
            try: stops.append('#' + str(s.color.rgb))
            except Exception: stops.append('?')
        return {"grad": stops}
    if "PICTURE" in ts:
        r = get_blip(sh._element, host)
        if r: return {"picfill": save_blob(*_limited_blip(*r, box))}
    if "GROUP" in ts or "BACKGROUND" in ts:
        return None
    return None

def line_info(sh):
    """线条（轮廓）信息：宽度/虚线样式/颜色，XML 直读。

    不走 python-pptx 的 line._parent._sp 路径——Connector 代理上没有 _sp，
    会导致颜色静默丢失（上游 pptx_colors.get_line_info 的已知问题）。
    """
    try:
        spPr = getattr(sh._element, 'spPr', None)
        if spPr is None:
            return None
        ln = spPr.find(f'{{{NS_A}}}ln')
        if ln is None:
            return None
        if ln.find(f'{{{NS_A}}}noFill') is not None:
            return None  # 显式无轮廓
        out = {}
        w = ln.get('w')
        if w:
            out["line_w_pt"] = round(int(w) / 12700.0, 2)  # EMU → pt
            out["line_w_px"] = px(int(w))
        dash = ln.find(f'{{{NS_A}}}prstDash')
        if dash is not None:
            out["line_dash"] = dash.get('val') or 'solid'
        sf_l = ln.find(f'{{{NS_A}}}solidFill')
        if sf_l is not None:
            ci = _color_choice_info(sf_l, None)
            if ci:
                if ci.get("color"): out["line_color"] = ci["color"]
                if "theme" in ci: out["line_color_theme"] = ci["theme"]
                if "theme_mods" in ci: out["line_color_theme_mods"] = ci["theme_mods"]
                if "opacity" in ci: out["line_opacity"] = ci["opacity"]
        return out or None
    except Exception:
        return None

def _child_xf(grp, xf):
    """组合的组内坐标 → 页面坐标：在上层映射 xf=(sx, sy, tx, ty) 基础上叠加本组 off/ext/chOff/chExt。"""
    x = grp._element.find(f'{{{NS_P}}}grpSpPr/{{{NS_A}}}xfrm')
    if x is None:
        return xf
    get = lambda tag, a, b: (lambda n: (int(n.get(a)), int(n.get(b))) if n is not None else None)(x.find(f'{{{NS_A}}}{tag}'))
    off, ext, choff, chext = get("off", "x", "y"), get("ext", "cx", "cy"), get("chOff", "x", "y"), get("chExt", "cx", "cy")
    if not (off and ext and choff and chext) or not chext[0] or not chext[1]:
        return xf
    kx, ky = ext[0] / chext[0], ext[1] / chext[1]
    sx, sy, tx, ty = xf
    return (sx * kx, sy * ky, sx * (off[0] - choff[0] * kx) + tx, sy * (off[1] - choff[1] * ky) + ty)

def geom_info(sh):
    """旋转、翻转，以及非矩形的预设形状名；多边形类预设形状再给出已按翻转处理的顶点百分比，
    页面用 clip-path: polygon(...) 还原（旋转另用 transform: rotate，作用在 clip-path 之后）。"""
    el, out = sh._element, {}
    props = el.find(f'{{{NS_P}}}grpSpPr') if sh.shape_type == MSO_SHAPE_TYPE.GROUP else el.find(f'{{{NS_P}}}spPr')
    x = props.find(f'{{{NS_A}}}xfrm') if props is not None else None
    if x is None:
        return out
    rot = int(x.get("rot") or 0) / 60000
    if rot:
        out["rotation"] = round(rot, 2)
    fh, fv = x.get("flipH") in ("1", "true"), x.get("flipV") in ("1", "true")
    if fh or fv:
        out["flip"] = ("h" if fh else "") + ("v" if fv else "")
    g = props.find(f'{{{NS_A}}}prstGeom')
    if g is None or g.get("prst") == "rect":
        return out
    out["geom"] = g.get("prst")
    ext = x.find(f'{{{NS_A}}}ext')
    w, h = (int(ext.get("cx")), int(ext.get("cy"))) if ext is not None else (0, 0)
    pts = group_svg.preset_polygon(g, w, h) if w and h else None
    if pts:
        out["vertices"] = [[round((w - px_ if fh else px_) / w * 100, 1), round((h - py_ if fv else py_) / h * 100, 1)]
                           for px_, py_ in pts]
    return out

def shape_info(sh, host, depth=0, xf=(1, 1, 0, 0)):
    """xf：本形状所在坐标系 → 页面坐标的映射，组合子形状的 pos 由此换算成页面坐标。"""
    info = {"name": sh.name, "type": str(sh.shape_type), "depth": depth}
    try:
        sx, sy, tx, ty = xf
        info["pos"] = [px(sh.left * sx + tx), px(sh.top * sy + ty), px(sh.width * sx), px(sh.height * sy)]
    except Exception:
        info["pos"] = None
    info.update(geom_info(sh))
    if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
        r = get_blip(sh._element, host)
        if r: info.update(picture_info(sh, r, info))
    else:
        fi = fill_info(sh, host, info["pos"][2:] if info.get("pos") else None)
        if fi: info.update(fi)
        li = line_info(sh)
        if li: info.update(li)
    if sh.shape_type == MSO_SHAPE_TYPE.FREEFORM:
        d = _parse_freeform_path(sh)
        if d and not _is_degenerate_path(d):
            w = info["pos"][2] if info["pos"] and info["pos"][2] else 0
            h = info["pos"][3] if info["pos"] and info["pos"][3] else 1
            info["svg_path_d"] = d  # 百分比坐标 0-100，配合 pos 用内联 SVG 定位复刻
            info["ff_simple"] = _is_simple_freeform(d, w, h)
            hint = _detect_shape_hint(d, w, h)
            if hint:
                info["shape_hint"] = hint
    if sh.has_text_frame:
        paras = []
        for p in sh.text_frame.paragraphs:
            runs = []
            for r in p.runs:
                if not r.text.strip(): continue
                fmt = {}
                if r.font.name: fmt["font"] = r.font.name
                if r.font.size:
                    fmt["pt"] = round(r.font.size.pt, 1)
                    fmt["px"] = round(r.font.size.pt * PT_TO_PX, 1)
                fmt["bold"] = bool(r.font.bold)
                # 文字颜色 XML 优先：rPr/solidFill 直读，schemeClr 的 lumMod/lumOff
                # 修饰直接算出最终 hex；避免 python-pptx API 对 schemeClr 只报主题名丢修饰
                ci = None
                rPr = r._r.find(f'{{{NS_A}}}rPr')
                if rPr is not None:
                    sf_r = rPr.find(f'{{{NS_A}}}solidFill')
                    if sf_r is not None:
                        ci = _color_choice_info(sf_r, host)
                if ci is not None:
                    if ci.get("color"): fmt["color"] = ci["color"]
                    if "theme" in ci: fmt["color_theme"] = ci["theme"]
                    if "theme_mods" in ci: fmt["color_theme_mods"] = ci["theme_mods"]
                    if "opacity" in ci: fmt["color_opacity"] = ci["opacity"]
                else:
                    try:
                        if r.font.color and r.font.color.rgb: fmt["color"] = '#' + str(r.font.color.rgb)
                    except Exception:
                        try: fmt["color"] = "theme:" + str(r.font.color.theme_color)
                        except Exception: pass
                runs.append({"t": r.text, **fmt})
            if runs:
                paras.append({"align": str(p.alignment), "runs": runs})
        if paras: info["paras"] = paras
    if sh.shape_type == MSO_SHAPE_TYPE.GROUP and hasattr(sh, "shapes"):
        cxf = _child_xf(sh, xf)
        info["children"] = [shape_info(c, host, depth + 1, cxf) for c in sh.shapes]
    return info

def _svg_color(holder):
    ci = _color_choice_info(holder, None)
    return (ci["color"], ci.get("opacity", 1)) if ci and ci.get("color") else None

def save_svg(svg):
    """合成 SVG 按内容 hash 去重保存；文件名前缀 group_ 是上传前自动内联的识别标记（见 transcoder_api）。"""
    h = hashlib.md5(svg.encode("utf-8")).hexdigest()[:10]
    p = os.path.join(img_dir, f"group_{h}.svg")
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write(svg)
    return p

def top_shape_info(sh, host):
    """顶层形状的报告项。达到合成条件的组合（Logo、图标、插画）由脚本合成，不再展开子形状：
    不含图片时输出一个 svg；含图片时输出 layers，按层叠顺序由下到上，每层是 svg（铺满组合框）
    或 picture（位图及其 pos）。合成条件与做法见 group_svg。
    遇到不支持的写法时保持展开，并用 svg_skipped 说明原因。"""
    if sh.shape_type != MSO_SHAPE_TYPE.GROUP or not group_svg.should_compose(sh._element):
        return shape_info(sh, host)
    try:
        layers, n = group_svg.compose(sh._element, host, _svg_color, SCALE)
    except group_svg.Unsupported as e:
        info = shape_info(sh, host)
        info["svg_skipped"] = str(e)
        return info
    pos = [px(sh.left), px(sh.top), px(sh.width), px(sh.height)]
    info = {"name": sh.name, "type": str(sh.shape_type), "depth": 0, "pos": pos, "composed": n}
    if len(layers) == 1 and "svg" in layers[0]:
        info["svg"] = save_svg(layers[0]["svg"])
        return info
    info["layers"] = []
    for layer in layers:
        if "svg" in layer:
            info["layers"].append({"svg": save_svg(layer["svg"]), "pos": pos})
            continue
        # 图片层的裁切、形状、翻转已由 group_svg 做进位图，这里只裁到画布内
        x, y, w, h = layer["box"]
        lpos = [px(sh.left + x), px(sh.top + y), px(w), px(h)]
        try:
            r = picture_bake.bake(layer["picture"], layer["ext"], lpos, CANVAS_PX)
        except picture_bake.Unsupported as e:
            info["layers"].append({"picture": save_blob(layer["picture"], layer["ext"]), "pos": lpos,
                                   "bake_skipped": str(e)})
            continue
        if r is None:
            continue
        entry = {"picture": save_blob(r["blob"], r["ext"]), "pos": r["pos"], "baked": True}
        if r["clipped"]:
            entry["clipped"] = r["clipped"]
        info["layers"].append(entry)
    return info

def _iter_pictures(shapes):
    """报告里的全部图片条目（含组合子形状与图片层），用于汇总输出。"""
    for s in shapes:
        if "picture" in s or "offcanvas" in s:
            yield s
        for layer in s.get("layers", []):
            if "picture" in layer:
                yield layer
        yield from _iter_pictures(s.get("children", []))

def picture_slots(shapes):
    """收集页面层图片的 (路径, 位置)，用于继承层去重：同一张图放在别处时两张都会显示，不能只按内容去重。"""
    slots = set()
    for s in shapes:
        for k in ("picture", "picfill"):
            if k in s: slots.add((s[k], tuple(s["pos"] or ())))
        if "children" in s: slots |= picture_slots(s["children"])
    return slots

def find_background(slide):
    """背景取 slide → layout → master 中第一个声明了 <p:bg> 的层：下层一旦声明就覆盖上层，
    不再往上找。返回 {"from": 层名, "image": 图片路径} 或 {"from": 层名, "fill"/"grad": …}，无背景返回 None。
    <p:bgRef> 指向主题背景样式，这里取它携带的颜色作近似。"""
    layout = slide.slide_layout
    for name, layer in (("slide", slide), ("layout", layout), ("master", layout.slide_master)):
        bg = layer._element.find(f'{{{NS_P}}}cSld/{{{NS_P}}}bg')
        if bg is None:
            continue
        out = {"from": name}
        bgPr = bg.find(f'{{{NS_P}}}bgPr')
        if bgPr is not None:
            f = _props_fill(bgPr, layer.part, CANVAS_PX) or {}
            if "picfill" in f:
                out["image"] = f["picfill"]
            else:
                out.update(f)
        else:
            ref = bg.find(f'{{{NS_P}}}bgRef')
            if ref is not None:
                out.update(_solid_entry(_color_choice_info(ref, layer.part), extra={"fill_from": "bgRef"}) or {})
        return out
    return None

def _shows_master_shapes(el):
    """<p:sld>/<p:sldLayout> 的 showMasterSp：缺省为显示，"0"/"false" 表示不显示上层的形状。"""
    return el.get("showMasterSp") not in ("0", "false")

def _is_hidden(sh):
    c = sh._element.find(f'.//{{{NS_P}}}cNvPr')
    return c is not None and c.get("hidden") in ("1", "true")

def inherited_shapes(slide):
    """页面上实际显示的版式层、母版层形状，按 z-order 由下到上（母版在前，版式在后）。
    占位符（标题、正文、日期、页脚、页码）不会原样显示在页面上，跳过；隐藏形状跳过。
    页面 showMasterSp=0 时版式、母版形状都不显示；版式 showMasterSp=0 时母版形状不显示。"""
    if not _shows_master_shapes(slide._element):
        return []
    layout = slide.slide_layout
    layers = [("layout", layout)]
    if _shows_master_shapes(layout._element):
        layers.insert(0, ("master", layout.slide_master))
    out = []
    for name, layer in layers:
        for sh in layer.shapes:
            if sh.is_placeholder or _is_hidden(sh):
                continue
            out.append((name, sh, layer.part))
    return out


def extract_style(pptx, output_dir, slides):
    """提取 pptx 第 slides 页（1 开始）的样式，写 output_dir/style_report.json 和 images/。返回退出码。"""
    global SCALE, PT_TO_PX, CANVAS_PX, img_dir, hash_map, tc
    os.makedirs(output_dir, exist_ok=True)
    hash_map = {}
    tc = {}
    prs = Presentation(pptx)
    SCALE = 1280.0 / prs.slide_width
    PT_TO_PX = 12700 * SCALE  # 1pt = 12700 EMU；模板宽 13.333in 时为 4/3，10in 时为 16/9
    CANVAS_PX = (1280, round(prs.slide_height * SCALE))
    CANVAS = {
        "slide_emu": [prs.slide_width, prs.slide_height],
        "slide_inches": [round(prs.slide_width / 914400, 4), round(prs.slide_height / 914400, 4)],
        "html_px": [1280, round(prs.slide_height * SCALE)],
        "pt_to_px": round(PT_TO_PX, 4),
    }

    img_dir = os.path.join(output_dir, "images")
    os.makedirs(img_dir, exist_ok=True)

    # ---- 主题色（theme part）----
    theme_xml = None
    for rid, rel in prs.slide_masters[0].part.rels.items():
        if 'theme' in rel.reltype:
            theme_xml = rel.target_part.blob.decode('utf-8', 'ignore'); break
    if theme_xml:
        m = re.search(r'<a:clrScheme.*?</a:clrScheme>', theme_xml, re.S)
        if m:
            for key in ("dk1","lt1","dk2","lt2","accent1","accent2","accent3","accent4","accent5","accent6"):
                mm = re.search(rf'<a:{key}>(.*?)</a:{key}>', m.group(0), re.S)
                if mm:
                    c = re.search(r'srgbClr val="([0-9A-Fa-f]{6})"', mm.group(1))
                    s = re.search(r'sysClr[^>]*lastClr="([0-9A-Fa-f]{6})"', mm.group(1))
                    tc[key] = '#' + (c.group(1) if c else (s.group(1) if s else '?'))
    # schemeClr 别名映射：tx1→dk1、bg1→lt1、tx2→dk2、bg2→lt2
    # （clrScheme 槽位名与引用色名不一致，不映射则 _color_choice_info 拿不到 base、丢最终 hex）
    for _alias, _real in (("tx1","dk1"),("bg1","lt1"),("tx2","dk2"),("bg2","lt2")):
        if _real in tc:
            tc.setdefault(_alias, tc[_real])
    print("主题色:", tc)

    report = []
    for idx in slides:
        slide = prs.slides[idx - 1]
        rep = {"slide": idx, "shapes": [], "inherited_shapes": []}

        bg = find_background(slide)
        if bg:
            rep["bg_from"] = bg.pop("from")
            if "image" in bg:
                rep["bg_image"] = bg["image"]
            elif bg:
                rep["bg_fill"] = bg

        for sh in slide.shapes:
            if _is_hidden(sh):  # 放映和截图里都看不见，和版式层、母版层的过滤一致
                continue
            rep["shapes"].append(top_shape_info(sh, slide.part))

        # 版式层、母版层的常驻元素（Logo、色条、装饰）。页面层在同一位置放了同一张图的不重复列出；
        # 版式常把母版的形状原样复制一份，位置外观都相同的只保留一份
        slide_imgs = picture_slots(rep["shapes"])
        seen = set()
        for name, sh, part in inherited_shapes(slide):
            info = top_shape_info(sh, part)
            if info.get("picture") and (info["picture"], tuple(info["pos"] or ())) in slide_imgs:
                continue
            sig = json.dumps({k: v for k, v in info.items() if k not in ("name", "depth")},
                             sort_keys=True, ensure_ascii=False)
            if sig in seen:
                continue
            seen.add(sig)
            info["from"] = name
            rep["inherited_shapes"].append(info)
        report.append(rep)

        kinds = collections.Counter(s["from"] for s in rep["inherited_shapes"])
        bg_desc = ("图片" if "bg_image" in rep else "渐变" if "grad" in rep.get("bg_fill", {})
                   else "纯色" if rep.get("bg_fill") else "无")
        tops = rep["shapes"] + rep["inherited_shapes"]
        pics = list(_iter_pictures(tops))
        print("第 %d 页：背景 %s%s；页面形状 %d；继承形状 母版 %d、版式 %d；合成组合 %d 个（分层 %d 个）；"
              "图片 %d 张（裁到画布内 %d 张）%s%s" % (
            idx, bg_desc, "（来自 %s）" % rep["bg_from"] if "bg_from" in rep else "",
            len(rep["shapes"]), kinds["master"], kinds["layout"],
            sum(1 for s in tops if "svg" in s or "layers" in s), sum(1 for s in tops if "layers" in s),
            len(pics), sum(1 for p in pics if "clipped" in p),
            "".join("；%s 未合成：%s" % (s["name"], s["svg_skipped"]) for s in tops if "svg_skipped" in s),
            "".join("；%s 图片未烘焙：%s" % (p.get("name", "图片层"), p["bake_skipped"])
                    for p in pics if "bake_skipped" in p)))

    with open(os.path.join(output_dir, "style_report.json"), "w", encoding="utf-8") as f:
        json.dump({"canvas": CANVAS, "theme": tc, "pages": report}, f, ensure_ascii=False, indent=1)
    print("提取完成, 图片数:", len(hash_map))
    print("模板画布 %.3f×%.3f in → HTML 画布 %d×%d px；字号 1pt = %.4f px（报告中的 px 已换算）"
          % (CANVAS["slide_inches"][0], CANVAS["slide_inches"][1], CANVAS["html_px"][0], CANVAS["html_px"][1], PT_TO_PX))
    return 0
