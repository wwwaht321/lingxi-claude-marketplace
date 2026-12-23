#!/usr/bin/env python3
"""把解压后的 PPTX 摊平成「一页一个、自带绝对样式」的中间格式。

解决的问题：解压出来的 ppt/slides/slideN.xml 是散装的——颜色写代号（bg1）、
字体写占位（+mn-ea）、组合里的元素用的是组内坐标、坐标单位是 EMU。
模型读不懂，也没法直接照着改。

本脚本做四件事：
  1. 换单位：EMU / 12700 = 磅(pt)，字号 / 100
  2. 拆组合：子元素坐标换算到页面坐标系；组不再是嵌套层级，但成员关系
     记在页面开头的 <groups> 清单和元素的 group 属性里，不丢
  3. 解颜色：schemeClr 代号 → 查 clrMap → 查主题 → 落成 rgba()
  4. 挪大块：custGeom 路径数据、媒体文件不塞进 XML，改成引用 assets/

输出：
  <out>/slide-01.xml ... 每页一个，自包含样式，可直接 Read
  <out>/index.json   导航用，列出每页的元素统计、文字预览、用到的资源
  <out>/assets/      共享资源，按内容哈希去重

用法：
  flatten_pptx(<解压目录>, <输出目录>)
  命令行入口：pptx_cli.py flatten <模板.pptx> --template-dir <dir>（解压到 <dir>/raw/，摊平到 <dir>/flat/）
"""

import copy
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import sys
import xml.etree.ElementTree as ET

EMU_PER_PT = 12700

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
}

R_EMBED = "{%s}embed" % NS["r"]
R_LINK = "{%s}link" % NS["r"]
R_ID = "{%s}id" % NS["r"]


def q(tag):
    """'a:off' -> '{完整命名空间}off'"""
    prefix, local = tag.split(":", 1)
    return "{%s}%s" % (NS[prefix], local)


def emu(v, default=0):
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def pt(v):
    """EMU 转磅，保留原始精度"""
    return emu(v) / EMU_PER_PT


def fmt(v):
    """去掉无意义的小数尾巴，但不丢精度"""
    if v is None:
        return None
    r = round(v, 4)
    if r == int(r):
        return str(int(r))
    return repr(r)


# ---------------------------------------------------------------- 包读取


class Package:
    """按 OOXML 的关系(rels)机制读取解压目录里的各个文件。"""

    def __init__(self, root):
        self.root = root
        self._parts = {}
        self._rels = {}

    def read(self, part):
        part = part.lstrip("/")
        if part not in self._parts:
            path = os.path.join(self.root, *part.split("/"))
            with open(path, "rb") as f:
                self._parts[part] = f.read()
        return self._parts[part]

    def exists(self, part):
        return os.path.exists(os.path.join(self.root, *part.lstrip("/").split("/")))

    def xml(self, part):
        return ET.fromstring(self.read(part))

    def rels(self, part):
        """返回 {rId: 目标 part 路径}，目标已解析成包内绝对路径。"""
        if part in self._rels:
            return self._rels[part]
        d = posixpath.dirname(part)
        relpath = posixpath.join(d, "_rels", posixpath.basename(part) + ".rels")
        table = {}
        if self.exists(relpath):
            for rel in self.xml(relpath):
                rid = rel.get("Id")
                target = rel.get("Target")
                if rel.get("TargetMode") == "External":
                    table[rid] = ("external", target)
                else:
                    table[rid] = ("internal", posixpath.normpath(posixpath.join(d, target)))
        self._rels[part] = table
        return table

    def rel_target(self, part, rid):
        mode, target = self.rels(part).get(rid, (None, None))
        return target if mode == "internal" else None


# ---------------------------------------------------------------- 颜色


class ColorResolver:
    """把 schemeClr 这类代号翻译成 rgba()。

    解析链：schemeClr val="bg1"
            -> slideMaster 的 <p:clrMap bg1="lt1"/>
            -> theme1.xml 的 <a:lt1>
    """

    def __init__(self, scheme, clrmap):
        self.scheme = scheme      # {'lt1': 'FFFFFF', 'accent1': '4472C4', ...}
        self.clrmap = clrmap      # {'bg1': 'lt1', 'tx1': 'dk1', ...}

    def resolve(self, holder):
        """holder 是包着颜色元素的节点，比如 <a:solidFill>。返回 'rgba(r, g, b, a)'。"""
        if holder is None:
            return None
        for child in holder:
            tag = child.tag.split("}")[-1]
            if tag == "srgbClr":
                return self._apply(child.get("val", "000000"), child)
            if tag == "sysClr":
                return self._apply(child.get("lastClr", "000000"), child)
            if tag == "schemeClr":
                name = child.get("val", "")
                mapped = self.clrmap.get(name, name)
                hexv = self.scheme.get(mapped) or self.scheme.get(name) or "000000"
                return self._apply(hexv, child)
            if tag == "prstClr":
                return self._apply(PRESET_COLORS.get(child.get("val", ""), "000000"), child)
        return None

    def _apply(self, hexv, node):
        hexv = (hexv or "000000").lstrip("#")
        if len(hexv) != 6:
            hexv = "000000"
        r, g, b = (int(hexv[i:i + 2], 16) for i in (0, 2, 4))
        alpha = 1.0
        for mod in node:
            t = mod.tag.split("}")[-1]
            val = mod.get("val")
            if val is None:
                continue
            if t == "alpha":
                alpha = int(val) / 100000
            elif t == "lumMod":
                f = int(val) / 100000
                r, g, b = (int(round(c * f)) for c in (r, g, b))
            elif t == "lumOff":
                f = int(val) / 100000
                r, g, b = (int(round(c + 255 * f)) for c in (r, g, b))
            elif t == "shade":
                f = int(val) / 100000
                r, g, b = (int(round(c * f)) for c in (r, g, b))
            elif t == "tint":
                f = int(val) / 100000
                r, g, b = (int(round(c * f + 255 * (1 - f))) for c in (r, g, b))
        clamp = lambda c: max(0, min(255, c))
        a = round(alpha, 4)
        a = int(a) if a == int(a) else a
        return "rgba(%d, %d, %d, %s)" % (clamp(r), clamp(g), clamp(b), a)


PRESET_COLORS = {"black": "000000", "white": "FFFFFF", "red": "FF0000",
                 "green": "008000", "blue": "0000FF", "yellow": "FFFF00"}


# ---------------------------------------------------------------- 坐标变换


class Xform:
    """把组合内部坐标映射回页面坐标。X = ax * x + bx，宽度 W = ax * w。

    ax 为负表示这一层被水平镜像过（组合上的 flipH）。负数会让算出来的宽度也是负的，
    在 _geom_attrs 里统一归一成「正的宽度 + flipH 标记」。
    """

    def __init__(self, ax=1.0, bx=0.0, ay=1.0, by=0.0):
        self.ax, self.bx, self.ay, self.by = ax, bx, ay, by

    def point(self, x, y):
        return self.ax * x + self.bx, self.ay * y + self.by

    def size(self, w, h):
        return self.ax * w, self.ay * h

    def enter_group(self, off, ext, choff, chext, flip_h=False, flip_v=False):
        """进入一个组合，返回给子元素用的新变换。

        组的外框(off/ext)在当前空间里；子元素的坐标在 chOff/chExt 这套内部空间里，
        两者要做一次线性映射。几个边界情况：
          - chExt 为 0：退化成 1:1（PPT 里确实有这种写法）
          - 组带 flipH/flipV：子元素要绕组的中线镜像
          - 外层已经镜像过：两次镜像抵消，所以用异或
        """
        # 先把组自己的外框换算到页面坐标，并归一成左上角 + 正的宽高
        ox, oy = self.point(off[0], off[1])
        w, h = self.size(ext[0], ext[1])
        if w < 0:
            ox, w = ox + w, -w
            flip_h = not flip_h
        if h < 0:
            oy, h = oy + h, -h
            flip_v = not flip_v

        sx = (w / chext[0]) if chext[0] else abs(self.ax)
        sy = (h / chext[1]) if chext[1] else abs(self.ay)

        if flip_h:
            ax, bx = -sx, ox + w + choff[0] * sx
        else:
            ax, bx = sx, ox - choff[0] * sx
        if flip_v:
            ay, by = -sy, oy + h + choff[1] * sy
        else:
            ay, by = sy, oy - choff[1] * sy
        return Xform(ax, bx, ay, by)


# ---------------------------------------------------------------- 主流程


class Flattener:
    def __init__(self, pkg, outdir, keep_geom=True):
        self.pkg = pkg
        self.outdir = outdir
        self.assets = os.path.join(outdir, "assets")
        self.keep_geom = keep_geom
        self.warnings = []
        self._asset_cache = {}
        self._ph_cache = {}
        self._lst_cache = {}
        self._load_presentation()

    # -- 准备阶段 --

    def _load_presentation(self):
        pres = self.pkg.xml("ppt/presentation.xml")
        sz = pres.find(q("p:sldSz"))
        self.width = pt(sz.get("cx")) if sz is not None else 960.0
        self.height = pt(sz.get("cy")) if sz is not None else 540.0

        rels = self.pkg.rels("ppt/presentation.xml")
        self.slides = []
        lst = pres.find(q("p:sldIdLst"))
        if lst is not None:
            for sld in lst.findall(q("p:sldId")):
                target = rels.get(sld.get(R_ID), (None, None))[1]
                if target:
                    self.slides.append({"slideId": sld.get("id"), "part": target})

        # 主题 + 颜色映射表都挂在母版上
        master = None
        for rid, (mode, target) in rels.items():
            if mode == "internal" and "slideMasters/" in target:
                master = target
                break
        scheme, clrmap, fonts = {}, {}, {}
        if master:
            m = self.pkg.xml(master)
            cm = m.find(q("p:clrMap"))
            if cm is not None:
                clrmap = dict(cm.attrib)
            for rid, (mode, target) in self.pkg.rels(master).items():
                if mode == "internal" and "theme/" in target:
                    scheme, fonts = self._read_theme(target)
                    break
        self.colors = ColorResolver(scheme, clrmap)
        self.fonts = fonts
        self.master = master

        # 全局默认字号/字色，页面上没写就用它
        self.default_text = self._read_default_text_style(pres)

    def _read_theme(self, part):
        t = self.pkg.xml(part)
        scheme = {}
        cs = t.find(".//" + q("a:clrScheme"))
        if cs is not None:
            for child in cs:
                name = child.tag.split("}")[-1]
                for c in child:
                    ct = c.tag.split("}")[-1]
                    if ct == "srgbClr":
                        scheme[name] = c.get("val")
                    elif ct == "sysClr":
                        scheme[name] = c.get("lastClr", "000000")
        fonts = {}
        fs = t.find(".//" + q("a:fontScheme"))
        if fs is not None:
            for key, tag in (("mj", "a:majorFont"), ("mn", "a:minorFont")):
                node = fs.find(q(tag))
                if node is None:
                    continue
                for slot, el in (("lt", "a:latin"), ("ea", "a:ea"), ("cs", "a:cs")):
                    e = node.find(q(el))
                    if e is not None and e.get("typeface"):
                        fonts["+%s-%s" % (key, slot)] = e.get("typeface")
        return scheme, fonts

    def _read_default_text_style(self, pres):
        node = pres.find(q("p:defaultTextStyle"))
        out = {"fontSize": 18.0, "color": "rgba(0, 0, 0, 1)"}
        if node is None:
            return out
        lvl1 = node.find(q("a:lvl1pPr"))
        if lvl1 is None:
            return out
        d = lvl1.find(q("a:defRPr"))
        if d is None:
            return out
        if d.get("sz"):
            out["fontSize"] = int(d.get("sz")) / 100
        c = self.colors.resolve(d.find(q("a:solidFill")))
        if c:
            out["color"] = c
        return out

    # -- 资源落盘 --

    def _stash(self, part, subdir, ext=None):
        """把包里的一个文件复制到 assets/，按内容去重。返回引用路径。

        缓存键用的是内容哈希而不是来源路径：PPT 里同一张图被重复插入时，
        会存成 image5.png、image30.png 等好几份，内容却完全一样。
        按路径去重的话这些副本会全部落盘。
        """
        data = self.pkg.read(part)
        digest = hashlib.sha1(data).hexdigest()[:10]
        if digest in self._asset_cache:
            return self._asset_cache[digest]
        if ext is None:
            ext = os.path.splitext(part)[1] or ".bin"
        # 文件名带上第一次见到它时的原始名字，出问题时好回溯
        stem = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.splitext(os.path.basename(part))[0])
        name = "%s-%s%s" % (stem, digest, ext)
        dest_dir = os.path.join(self.assets, subdir)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, name)
        if not os.path.exists(dest):
            with open(dest, "wb") as f:
                f.write(data)
        ref = "assets/%s/%s" % (subdir, name)
        self._asset_cache[digest] = ref
        return ref

    def _stash_bytes(self, data, subdir, ext):
        digest = hashlib.sha1(data).hexdigest()[:10]
        name = "%s%s" % (digest, ext)
        dest_dir = os.path.join(self.assets, subdir)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, name)
        if not os.path.exists(dest):
            with open(dest, "wb") as f:
                f.write(data)
        return "assets/%s/%s" % (subdir, name)

    # -- 每页 --

    def flatten_slide(self, i):
        info = self.slides[i]
        part = info["part"]
        root = self.pkg.xml(part)
        self.cur_part = part
        self._groups = []
        self._gstack = []
        self._gfill = []

        out = ET.Element("slide", {
            "index": str(i + 1),
            "slideId": info["slideId"],
            "source": part,
            "width": fmt(self.width),
            "height": fmt(self.height),
        })

        bg = self._background(root, part)
        if bg is not None:
            out.append(bg)

        tree = root.find(".//" + q("p:cSld") + "/" + q("p:spTree"))
        if tree is None:
            tree = root.find(".//" + q("p:spTree"))
        if tree is not None:
            self._walk(tree, Xform(), out, part)

        # 组合清单放在页面开头，模型先看到有哪些组，再往下读元素
        if self._groups:
            gs = ET.Element("groups")
            for rec in self._groups:
                ET.SubElement(gs, "group", {k: v for k, v in rec.items() if v is not None})
            out.insert(0, gs)

        notes = self._notes(part)
        if notes:
            n = ET.SubElement(out, "note")
            n.text = notes
        return out

    def _background(self, root, part):
        bg = root.find(".//" + q("p:bg"))
        src_part = part
        if bg is None:
            # 页面没写背景就往版式、母版上找
            for rid, (mode, target) in self.pkg.rels(part).items():
                if mode == "internal" and "slideLayouts/" in target:
                    lay = self.pkg.xml(target)
                    bg = lay.find(".//" + q("p:bg"))
                    src_part = target
                    if bg is None and self.master:
                        bg = self.pkg.xml(self.master).find(".//" + q("p:bg"))
                        src_part = self.master
                    break
        if bg is None:
            return None

        # <p:bg> 里的填充还隔着一层 <p:bgPr>，直接拿 <p:bg> 去找填充会扑空。
        # 另一种写法是 <p:bgRef idx="...">，那是指向主题的索引，不是填充，本版不支持。
        bgPr = bg.find(q("p:bgPr"))
        if bgPr is None:
            ref = bg.find(q("p:bgRef"))
            if ref is not None:
                self.warnings.append(
                    "背景用的是主题索引 <p:bgRef idx=\"%s\">，本版未解析：%s"
                    % (ref.get("idx"), src_part))
            return None

        fill = self._fill(bgPr, src_part)
        if fill is None:
            return None
        el = ET.Element("background", {"from": src_part})
        el.append(fill)
        return el

    def _notes(self, part):
        for rid, (mode, target) in self.pkg.rels(part).items():
            if mode == "internal" and "notesSlides/" in target:
                node = self.pkg.xml(target)
                texts = [t.text or "" for t in node.iter(q("a:t"))]
                joined = "".join(texts).strip()
                return joined or None
        return None

    def _walk(self, node, xf, parent, part):
        """遍历形状树。遇到组合就递归，把坐标系换算掉。

        组合本身不再是输出里的一层嵌套——元素全部平铺。但「谁和谁原本是一组」
        这条信息不能丢：子元素带上 group="<组的id>"，组的清单记在页面开头的
        <groups> 里。删一个元素时，同组的要不要一起删，模型据此判断。
        """
        for child in node:
            tag = child.tag.split("}")[-1]
            if tag in ("sp", "cxnSp", "pic", "graphicFrame", "grpSp") and self._hidden(child):
                # 隐藏元素（含整个隐藏组合）放映和截图里都看不见，输出了只会和截图对不上；
                # 写回不受影响：改前改后的 flat 里都没有它，原件里原样保留
                continue
            el = None
            if tag == "sp":
                el = self._shape(child, xf, part)
            elif tag == "cxnSp":
                el = self._line(child, xf, part)
            elif tag == "pic":
                el = self._pic(child, xf, part)
            elif tag == "graphicFrame":
                el = self._frame(child, xf, part)
            elif tag == "grpSp":
                self._enter_group(child, xf, part)
                self._walk(child, self._group_xform(child, xf), parent, part)
                self._gstack.pop()
                self._gfill.pop()
                continue
            if el is not None:
                if self._gstack:
                    el.set("group", self._gstack[-1])
                parent.append(el)
                continue
            elif tag == "AlternateContent":
                # WPS/PowerPoint 的兼容包装，取 Fallback 分支
                fb = None
                for sub in child:
                    if sub.tag.split("}")[-1] == "Fallback":
                        fb = sub
                if fb is not None:
                    self._walk(fb, xf, parent, part)
                else:
                    self._walk(child, xf, parent, part)

    def _enter_group(self, grp, xf, part):
        """登记一个组合：id、名字、在页面上的外框、嵌套时的父组，以及组的填充色。

        不记组的 flipH/flipV/rot：这些已经折算进每个子元素的绝对坐标了，
        再留在组上，写回时照着重建会把子元素翻转两次。
        """
        attrs = self._name_attrs(grp)
        gid = attrs.get("id") or "g%d" % len(self._groups)
        rec = {"id": gid}
        if attrs.get("name"):
            rec["name"] = attrs["name"]
        if self._gstack:
            rec["parent"] = self._gstack[-1]
        box = self._geom_attrs(grp.find(q("p:grpSpPr")), xf)
        for k in ("flipH", "flipV", "rot"):
            box.pop(k, None)
        rec.update(box)

        # 组可以有自己的填充色，子元素写 <a:grpFill/> 表示"我用组的颜色"。
        # 这条继承链不跟下去的话，那些子元素在输出里就完全没有颜色。
        gpr = grp.find(q("p:grpSpPr"))
        fill = None
        if gpr is not None:
            if gpr.find(q("a:grpFill")) is not None:
                fill = self._gfill[-1] if self._gfill else None   # 组自己也继承上一层
            else:
                fill = self._fill(gpr, part)
        if fill is not None and fill.get("color"):
            rec["fill"] = fill.get("color")
        self._gfill.append(fill)

        self._groups.append(rec)
        self._gstack.append(gid)

    def _group_xform(self, grp, xf):
        pr = grp.find(q("p:grpSpPr"))
        x = pr.find(q("a:xfrm")) if pr is not None else None
        if x is None:
            return xf
        off = x.find(q("a:off"))
        ext = x.find(q("a:ext"))
        choff = x.find(q("a:chOff"))
        chext = x.find(q("a:chExt"))
        if None in (off, ext, choff, chext):
            return xf
        if x.get("rot") and int(x.get("rot")) % 21600000:
            # 旋转需要三角换算，本版不支持；镜像已经在 enter_group 里处理了
            self.warnings.append("组合带旋转，子元素坐标未做角度补偿：%s" % self.cur_part)
        return xf.enter_group(
            (pt(off.get("x")), pt(off.get("y"))),
            (pt(ext.get("cx")), pt(ext.get("cy"))),
            (pt(choff.get("x")), pt(choff.get("y"))),
            (pt(chext.get("cx")), pt(chext.get("cy"))),
            flip_h=x.get("flipH") == "1",
            flip_v=x.get("flipV") == "1",
        )

    # -- 各类元素 --

    def _geom_attrs(self, spPr, xf, inherit_from=None):
        """提取位置尺寸并换算到页面坐标。

        inherit_from：元素节点。spPr 里没写 xfrm 时，按占位符从版式、母版继承位置
        （版式和母版上的占位符都在页面坐标系里，不受组合变换影响），
        并标上 inherit="layout|master"：这个位置跟随版式，编辑时不能挪。
        """
        x = spPr.find(q("a:xfrm")) if spPr is not None else None
        if x is None and spPr is not None:
            x = spPr.find(q("p:xfrm"))
        if x is None and inherit_from is not None:
            x, origin = self._inherited_xfrm(inherit_from, self.cur_part)
            out = self._xfrm_attrs(x, Xform())
            if out:
                out["inherit"] = origin
            return out
        return self._xfrm_attrs(x, xf)

    # -- 占位符继承：页面 → 版式（先按 idx，再按类型）→ 母版（按类型） --

    # 母版只有 title/body/dt/ftr/sldNum 几种占位符，其余类型都归到 body 上找
    PH_MASTER_TYPE = {"ctrTitle": "title", "title": "title", "dt": "dt", "ftr": "ftr",
                      "sldNum": "sldNum"}

    @staticmethod
    def _placeholder_of(node):
        for nv in ("p:nvSpPr", "p:nvPicPr", "p:nvGraphicFramePr"):
            n = node.find(q(nv))
            if n is not None:
                pr = n.find(q("p:nvPr"))
                return pr.find(q("p:ph")) if pr is not None else None
        return None

    def _rel_part(self, part, kind):
        for _, (mode, target) in self.pkg.rels(part).items():
            if mode == "internal" and kind in target:
                return target
        return None

    def _placeholders(self, part):
        """part 里的占位符：[(ph 节点, 元素节点)]，按文档顺序。"""
        cache = self._ph_cache
        if part not in cache:
            tree = self.pkg.xml(part).find(".//" + q("p:spTree"))
            cache[part] = [] if tree is None else [
                (ph, n) for n in tree.iter() if n.tag in (q("p:sp"), q("p:pic"))
                for ph in [self._placeholder_of(n)] if ph is not None]
        return cache[part]

    @staticmethod
    def _own_xfrm(node):
        spPr = node.find(q("p:spPr"))
        return spPr.find(q("a:xfrm")) if spPr is not None else None

    def _ph_chain(self, node, part):
        """页面占位符在版式、母版里对应的占位符：(版式 part, 版式占位符, 母版 part, 母版占位符, 母版类型)。

        版式先按 idx、再按类型找；母版按类型找（见 PH_MASTER_TYPE）。找不到的项为 None。
        """
        ph = self._placeholder_of(node)
        if ph is None:
            return None, None, None, None, None
        ph_type = ph.get("type", "obj")
        layout = self._rel_part(part, "slideLayouts/")
        if layout is None:
            return None, None, None, None, None
        cands = self._placeholders(layout)
        hit = next((n for p, n in cands if p.get("idx", "0") == ph.get("idx", "0")), None)
        if hit is None:
            hit = next((n for p, n in cands if p.get("type", "obj") == ph_type), None)
        if hit is not None:
            ph_type = self._placeholder_of(hit).get("type", "obj")
        want = self.PH_MASTER_TYPE.get(ph_type, "body")
        master = self._rel_part(layout, "slideMasters/")
        mhit = None
        if master is not None:
            mhit = next((n for p, n in self._placeholders(master)
                         if self.PH_MASTER_TYPE.get(p.get("type", "obj"), "body") == want), None)
        return layout, hit, master, mhit, want

    def _inherited_xfrm(self, node, part):
        """没写 xfrm 的占位符实际生效的 xfrm，返回 (xfrm, "layout"|"master")；找不到返回 (None, None)。"""
        layout, hit, master, mhit, _ = self._ph_chain(node, part)
        if hit is not None:
            x = self._own_xfrm(hit)
            if x is not None:
                return x, "layout"
        if master is None or mhit is None:
            return None, None
        return self._own_xfrm(mhit), "master"

    def _xfrm_attrs(self, x, xf):
        out = {}
        if x is not None:
            off = x.find(q("a:off"))
            ext = x.find(q("a:ext"))
            px = py = 0.0
            w = h = 0.0
            if off is not None:
                px, py = xf.point(pt(off.get("x")), pt(off.get("y")))
            if ext is not None:
                w, h = xf.size(pt(ext.get("cx")), pt(ext.get("cy")))
            flip_h = x.get("flipH") == "1"
            flip_v = x.get("flipV") == "1"
            # 外层组合镜像过的话，宽高会是负数：归一成左上角 + 正宽高，镜像记到标记上
            if w < 0:
                px, w = px + w, -w
                flip_h = not flip_h
            if h < 0:
                py, h = py + h, -h
                flip_v = not flip_v
            if off is not None:
                out["x"], out["y"] = fmt(px), fmt(py)
            if ext is not None:
                out["w"], out["h"] = fmt(w), fmt(h)
            if x.get("rot"):
                out["rot"] = fmt(int(x.get("rot")) / 60000)
            if flip_h:
                out["flipH"] = "true"
            if flip_v:
                out["flipV"] = "true"
        return out

    @staticmethod
    def _cnvpr(node):
        for cand in ("p:nvSpPr", "p:nvCxnSpPr", "p:nvPicPr", "p:nvGraphicFramePr",
                     "p:nvGrpSpPr"):
            nv = node.find(q(cand))
            if nv is not None:
                return nv.find(q("p:cNvPr"))
        return None

    def _hidden(self, node):
        c = self._cnvpr(node)
        return c is not None and c.get("hidden") in ("1", "true")

    def _name_attrs(self, node):
        out = {}
        c = self._cnvpr(node)
        if c is not None:
            out["id"] = c.get("id", "")
            if c.get("name"):
                out["name"] = c.get("name")
        return out

    def _shape(self, sp, xf, part):
        spPr = sp.find(q("p:spPr"))
        attrs = self._name_attrs(sp)
        attrs.update(self._geom_attrs(spPr, xf, sp))
        attrs["type"] = self._shape_type(sp, spPr, attrs)
        el = ET.Element("shape", {k: v for k, v in attrs.items() if v is not None})

        fill = self._fill(spPr, part)
        if fill is not None:
            el.append(fill)
        border = self._border(spPr, part)
        if border is not None:
            el.append(border)
        body = sp.find(q("p:txBody"))
        if body is not None:
            content = self._text(body, sp)
            if content is not None:
                el.append(content)
        return el

    def _shape_type(self, sp, spPr, attrs):
        if spPr is None:
            return "rect"
        cust = spPr.find(q("a:custGeom"))
        if cust is not None:
            if self.keep_geom:
                blob = ET.tostring(cust, encoding="utf-8")
                attrs["geom"] = "@" + self._stash_bytes(blob, "geom", ".xml")
            return "custom"
        prst = spPr.find(q("a:prstGeom"))
        if prst is not None:
            return prst.get("prst", "rect")
        nv = sp.find(q("p:nvSpPr"))
        if nv is not None:
            cn = nv.find(q("p:cNvSpPr"))
            if cn is not None and cn.get("txBox") == "1":
                return "text"
        return "rect"

    def _line(self, cxn, xf, part):
        spPr = cxn.find(q("p:spPr"))
        g = self._geom_attrs(spPr, xf)
        attrs = self._name_attrs(cxn)

        # 连接线在 PPT 里用「左上角 + 宽高 + 翻转 + 旋转」表示，读起来要在脑子里
        # 转半天。这里全部折算进两个端点，输出的坐标就是屏幕上的实际位置。
        x0 = float(g.get("x") or 0)
        y0 = float(g.get("y") or 0)
        w = float(g.get("w") or 0)
        h = float(g.get("h") or 0)
        sx, sy, ex, ey = x0, y0, x0 + w, y0 + h
        if g.get("flipH") == "true":
            sx, ex = ex, sx
        if g.get("flipV") == "true":
            sy, ey = ey, sy
        if g.get("rot"):
            ang = math.radians(float(g["rot"]))
            cx, cy = x0 + w / 2, y0 + h / 2
            cos, sin = math.cos(ang), math.sin(ang)
            rot = lambda px, py: (cx + (px - cx) * cos - (py - cy) * sin,
                                  cy + (px - cx) * sin + (py - cy) * cos)
            (sx, sy), (ex, ey) = rot(sx, sy), rot(ex, ey)
        attrs.update({"startX": fmt(sx), "startY": fmt(sy),
                      "endX": fmt(ex), "endY": fmt(ey)})

        # 连接符不一定是直线：肘形(bentConnector)、弧形(curvedConnector)都走这个标签，
        # 不记下来的话折角就丢了
        prst = spPr.find(q("a:prstGeom")) if spPr is not None else None
        kind = prst.get("prst", "line") if prst is not None else "line"
        if kind not in ("line", "straightConnector1"):
            attrs["type"] = kind
        el = ET.Element("line", attrs)
        border = self._border(spPr, part)
        if border is not None:
            el.append(border)
        return el

    def _pic(self, pic, xf, part):
        spPr = pic.find(q("p:spPr"))
        attrs = self._name_attrs(pic)
        attrs.update(self._geom_attrs(spPr, xf, pic))

        blipfill = pic.find(q("p:blipFill"))
        blip = blipfill.find(q("a:blip")) if blipfill is not None else None
        svg_ref = None
        raster_ref = None
        if blip is not None:
            rid = blip.get(R_EMBED) or blip.get(R_LINK)
            target = self.pkg.rel_target(part, rid) if rid else None
            if target:
                raster_ref = self._stash(target, "media")
            svg = blip.find(".//" + q("asvg:svgBlip"))
            if svg is not None:
                srid = svg.get(R_EMBED)
                starget = self.pkg.rel_target(part, srid) if srid else None
                if starget:
                    svg_ref = self._stash(starget, "media")

        # 矢量图标单独标出来：它和普通照片的编辑方式不一样
        if svg_ref:
            attrs["src"] = svg_ref
            if raster_ref:
                attrs["fallback"] = raster_ref
            el = ET.Element("embed", {k: v for k, v in attrs.items() if v is not None})
        else:
            if raster_ref:
                attrs["src"] = raster_ref
            el = ET.Element("img", {k: v for k, v in attrs.items() if v is not None})

        if blipfill is not None:
            crop = blipfill.find(q("a:srcRect"))
            if crop is not None and crop.attrib:
                ET.SubElement(el, "crop", {
                    "left": fmt(emu(crop.get("l"), 0) / 1000),
                    "top": fmt(emu(crop.get("t"), 0) / 1000),
                    "right": fmt(emu(crop.get("r"), 0) / 1000),
                    "bottom": fmt(emu(crop.get("b"), 0) / 1000),
                })
        if blip is not None:
            alpha = blip.find(".//" + q("a:alphaModFix"))
            if alpha is not None and alpha.get("amt"):
                el.set("alpha", fmt(int(alpha.get("amt")) / 100000))
        return el

    def _frame(self, frame, xf, part):
        attrs = self._name_attrs(frame)
        attrs.update(self._geom_attrs(frame, xf))
        data = frame.find(".//" + q("a:graphicData"))
        uri = data.get("uri", "") if data is not None else ""

        if data is not None and data.find(q("c:chart")) is not None:
            rid = data.find(q("c:chart")).get(R_ID)
            target = self.pkg.rel_target(part, rid) if rid else None
            attrs["kind"] = "chart"
            if target:
                attrs["src"] = target
                # 图表的数据源（Excel）一并记下来，改数据时要用
                for _, (mode, t2) in self.pkg.rels(target).items():
                    if mode == "internal" and t2.endswith((".xlsx", ".xls")):
                        attrs["data"] = t2
                        break
            return ET.Element("chart", {k: v for k, v in attrs.items() if v is not None})

        tbl = data.find(q("a:tbl")) if data is not None else None
        if tbl is not None:
            el = ET.Element("table", {k: v for k, v in attrs.items() if v is not None})
            for tr in tbl.findall(q("a:tr")):
                row = ET.SubElement(el, "tr")
                for tc in tr.findall(q("a:tc")):
                    cell = ET.SubElement(row, "td")
                    body = tc.find(q("a:txBody"))
                    if body is not None:
                        c = self._text(body, tc)
                        if c is not None:
                            cell.append(c)
            return el

        attrs["kind"] = uri.rsplit("/", 1)[-1] or "unknown"
        self.warnings.append("未识别的 graphicFrame（%s）原样保留引用：%s" % (attrs["kind"], part))
        return ET.Element("object", {k: v for k, v in attrs.items() if v is not None})

    # -- 填充 / 描边 --

    def _fill(self, holder, part):
        if holder is None:
            return None
        for child in holder:
            tag = child.tag.split("}")[-1]
            if tag == "noFill":
                return None
            if tag == "grpFill":
                # "我的填充跟着所在的组走"——把组的颜色抄下来，元素就自包含了
                g = self._gfill[-1] if self._gfill else None
                return copy.deepcopy(g) if g is not None else None
            if tag == "solidFill":
                c = self.colors.resolve(child)
                return ET.Element("fill", {"color": c}) if c else None
            if tag == "gradFill":
                el = ET.Element("fill", {"type": "gradient"})
                for gs in child.findall(".//" + q("a:gs")):
                    c = self.colors.resolve(gs)
                    if c:
                        ET.SubElement(el, "stop", {
                            "pos": fmt(int(gs.get("pos", "0")) / 1000),
                            "color": c,
                        })
                return el
            if tag == "blipFill":
                blip = child.find(q("a:blip"))
                if blip is None:
                    continue
                rid = blip.get(R_EMBED) or blip.get(R_LINK)
                target = self.pkg.rel_target(part, rid) if rid else None
                if target:
                    return ET.Element("fill", {"image": self._stash(target, "media")})
        return None

    def _border(self, holder, part):
        if holder is None:
            return None
        ln = holder.find(q("a:ln"))
        if ln is None:
            return None
        if ln.find(q("a:noFill")) is not None:
            return None
        attrs = {}
        if ln.get("w"):
            attrs["width"] = fmt(int(ln.get("w")) / EMU_PER_PT)
        c = self.colors.resolve(ln.find(q("a:solidFill")))
        if c:
            attrs["color"] = c
        dash = ln.find(q("a:prstDash"))
        if dash is not None and dash.get("val"):
            attrs["dash"] = dash.get("val")
        if not attrs:
            return None
        return ET.Element("border", attrs)

    # -- 文字 --

    def _resolve_font(self, name):
        """把 +mn-ea 这类占位换成主题里的真实字体名。"""
        if name and name.startswith("+"):
            return self.fonts.get(name, name)
        return name

    def _pick_font(self, rpr):
        """按 ea → latin → cs 取第一个能解析出真实字体名的 typeface。

        主题里 ea/cs 字体常常是空的，这时 +mj-ea 解析不出来，要接着看 latin。
        """
        fallback = None
        for slot in ("a:ea", "a:latin", "a:cs"):
            e = rpr.find(q(slot))
            if e is not None and e.get("typeface"):
                font = self._resolve_font(e.get("typeface"))
                if not font.startswith("+"):
                    return font
                fallback = fallback or font
        return fallback

    # 母版 <p:txStyles> 里各类占位符的默认文字样式
    TX_STYLE = {"title": "p:titleStyle", "body": "p:bodyStyle",
                "dt": "p:otherStyle", "ftr": "p:otherStyle", "sldNum": "p:otherStyle"}

    def _list_style(self, body, owner=None, part=None):
        """形状每一级列表的默认字号/字色/字体/行距/对齐。

        这层很容易漏——run 上不写 sz 时，真正生效的就是这里的值，
        漏了会把 10.5 号字当成全局默认的 18 号。

        普通形状只看自带的 <a:lstStyle>。占位符（owner 带 p:ph）的样式大多写在上层，
        按 母版 txStyles → 母版占位符 → 版式占位符 → 形状自带 逐层叠加，越往后优先级越高。
        part 是 owner 所在的页面，默认取当前页。
        """
        own = self._parse_list_style(body.find(q("a:lstStyle")))
        if owner is None or self._placeholder_of(owner) is None:
            return own
        out = {}
        for layer in self._inherited_list_styles(owner, part or self.cur_part) + [own]:
            for lvl, d in layer.items():
                out.setdefault(lvl, {}).update(d)
        return out

    def _inherited_list_styles(self, owner, part):
        """占位符从母版、版式继承来的列表样式，按优先级从低到高排列。"""
        layout, hit, master, mhit, want = self._ph_chain(owner, part)
        if layout is None:
            return []
        key = (layout, id(hit), master, id(mhit), want)
        cache = self._lst_cache
        if key not in cache:
            layers = []
            if master is not None:
                styles = self.pkg.xml(master).find(".//" + q("p:txStyles"))
                tag = self.TX_STYLE.get(want)
                if styles is not None and tag:
                    layers.append(self._parse_list_style(styles.find(q(tag))))
                if mhit is not None:
                    layers.append(self._parse_list_style(self._own_list_style(mhit)))
            if hit is not None:
                layers.append(self._parse_list_style(self._own_list_style(hit)))
            cache[key] = layers
        return cache[key]

    @staticmethod
    def _own_list_style(node):
        body = node.find(q("p:txBody"))
        return body.find(q("a:lstStyle")) if body is not None else None

    def _parse_list_style(self, ls):
        """<a:lstStyle> / <p:titleStyle> 这类节点 → {级别: 样式}。"""
        out = {}
        if ls is None:
            return out
        for node in ls:
            m = re.match(r"\{.*\}lvl(\d)pPr$", node.tag)
            if not m:
                continue
            lvl = int(m.group(1)) - 1
            d = {}
            spc = node.find(q("a:lnSpc"))
            if spc is not None:
                pct = spc.find(q("a:spcPct"))
                if pct is not None:
                    d["lineSpacing"] = "multiple:%s" % fmt(int(pct.get("val")) / 100000)
            if node.get("algn"):
                d["align"] = node.get("algn")
            dr = node.find(q("a:defRPr"))
            if dr is not None:
                if dr.get("sz"):
                    d["fontSize"] = int(dr.get("sz")) / 100
                c = self.colors.resolve(dr.find(q("a:solidFill")))
                if c:
                    d["color"] = c
                font = self._pick_font(dr)
                if font:
                    d["fontFamily"] = font
                # 写了 b="0" / i="0" 也要记下：上层是粗体时，这一层要能把它关掉
                if dr.get("b") in ("0", "1"):
                    d["bold"] = "true" if dr.get("b") == "1" else ""
                if dr.get("i") in ("0", "1"):
                    d["italic"] = "true" if dr.get("i") == "1" else ""
            out[lvl] = d
        return out

    def _text(self, body, owner):
        paras = body.findall(q("a:p"))
        if not paras:
            return None

        lst = self._list_style(body, owner)
        content = ET.Element("content")
        bodyPr = body.find(q("a:bodyPr"))
        if bodyPr is not None:
            if bodyPr.get("anchor"):
                content.set("vAlign", bodyPr.get("anchor"))
            if bodyPr.get("wrap"):
                content.set("wrap", bodyPr.get("wrap"))
            if bodyPr.find(q("a:spAutoFit")) is not None:
                content.set("autoFit", "shape")
            elif bodyPr.find(q("a:normAutofit")) is not None:
                content.set("autoFit", "text")

        has_text = False
        for para in paras:
            p = ET.SubElement(content, "p")
            pPr = para.find(q("a:pPr"))
            lvl = int(pPr.get("lvl", "0")) if pPr is not None else 0
            # 形状自带的默认值：run 和段落都没写时用它
            lbase = lst.get(lvl) or lst.get(0) or {}
            if lbase.get("align"):
                p.set("align", lbase["align"])
            if lbase.get("lineSpacing"):
                p.set("lineSpacing", lbase["lineSpacing"])
            if pPr is not None:
                if pPr.get("algn"):
                    p.set("align", pPr.get("algn"))
                if lvl:
                    p.set("level", str(lvl))
                if pPr.get("marL") and pPr.get("marL") != "0":
                    p.set("indent", fmt(int(pPr.get("marL")) / EMU_PER_PT))
                ls = pPr.find(q("a:lnSpc"))
                if ls is not None:
                    spc = ls.find(q("a:spcPct"))
                    if spc is not None:
                        p.set("lineSpacing", "multiple:%s" % fmt(int(spc.get("val")) / 100000))
                    else:
                        spc = ls.find(q("a:spcPts"))
                        if spc is not None:
                            p.set("lineSpacing", "exact:%s" % fmt(int(spc.get("val")) / 100))
                if pPr.find(q("a:buNone")) is not None:
                    p.set("bullet", "none")
                elif pPr.find(q("a:buChar")) is not None:
                    p.set("bullet", pPr.find(q("a:buChar")).get("char", "•"))
                elif pPr.find(q("a:buAutoNum")) is not None:
                    p.set("bullet", "number")

            for item in self.para_items(para, lst):
                if item["kind"] == "br":
                    ET.SubElement(p, "br")
                    continue
                span = ET.SubElement(p, "span", item["attrs"])
                span.text = item["text"]
                if span.text:
                    has_text = True
        # 只有一个空段落的普通形状不算文字框；占位符保留，模型往空段落里填字即可写回
        if (not has_text and len(content) == 1 and len(content[0]) == 0
                and self._placeholder_of(owner) is None):
            return None
        return content

    def para_base(self, para, lst):
        """一个段落里文字的默认样式：形状 lstStyle 对应级别，再叠加段落自己的 defRPr。"""
        pPr = para.find(q("a:pPr"))
        lvl = int(pPr.get("lvl", "0")) if pPr is not None else 0
        base = dict(lst.get(lvl) or lst.get(0) or {})
        if pPr is not None:
            dr = pPr.find(q("a:defRPr"))
            if dr is not None:
                if dr.get("sz"):
                    base["fontSize"] = int(dr.get("sz")) / 100
                c = self.colors.resolve(dr.find(q("a:solidFill")))
                if c:
                    base["color"] = c
        return base

    def para_items(self, para, lst):
        """把一个 <a:p> 拆成文字段，格式完全相同的相邻 run 合并成一段。

        PPT 会把一句话拆成好几个 run（中英文混排、改过一次字号又改回来都会拆），
        合并后模型改字时少踩坑。每段记下它对应原件里的哪几个节点（nodes），
        写回脚本靠这个把改动落到正确的 run 上——所以摊平和写回必须共用这一个函数。

        返回 [{"kind": "span"|"br", "attrs": {...}, "text": str, "nodes": [节点...]}]
        """
        base = self.para_base(para, lst)
        items = []
        for node in para:
            t = node.tag.split("}")[-1]
            if t == "br":
                items.append({"kind": "br", "attrs": {}, "text": None, "nodes": [node]})
                continue
            if t not in ("r", "fld"):
                continue
            txt = node.find(q("a:t"))
            text = (txt.text if txt is not None else "") or ""
            attrs = self._run_props(node.find(q("a:rPr")), base)
            if t == "fld":
                attrs["field"] = node.get("type", "")
            prev = items[-1] if items else None
            if (prev is not None and prev["kind"] == "span" and "field" not in attrs
                    and prev["attrs"] == attrs):
                prev["text"] += text
                prev["nodes"].append(node)
            else:
                items.append({"kind": "span", "attrs": attrs, "text": text, "nodes": [node]})
        return items

    def _run_props(self, rPr, base=None):
        """算出一段文字最终生效的样式。

        优先级：run 上写死的 > 段落 defRPr > 列表样式（_list_style，占位符含版式/母版继承）> 全局默认。
        """
        base = base or {}
        out = {}
        size = base.get("fontSize", self.default_text["fontSize"])
        color = base.get("color", self.default_text["color"])
        if base.get("fontFamily"):
            out["fontFamily"] = base["fontFamily"]
        if base.get("bold"):
            out["bold"] = "true"
        if base.get("italic"):
            out["italic"] = "true"
        if rPr is not None:
            if rPr.get("sz"):
                size = int(rPr.get("sz")) / 100
            c = self.colors.resolve(rPr.find(q("a:solidFill")))
            if c:
                color = c
            font = self._pick_font(rPr)
            if font:
                out["fontFamily"] = font
            if rPr.get("b") == "1":
                out["bold"] = "true"
            elif rPr.get("b") == "0":
                out.pop("bold", None)
            if rPr.get("i") == "1":
                out["italic"] = "true"
            elif rPr.get("i") == "0":
                out.pop("italic", None)
            if rPr.get("u") and rPr.get("u") != "none":
                out["underline"] = rPr.get("u")
            if rPr.get("strike") and rPr.get("strike") != "noStrike":
                out["strike"] = "true"
        out["fontSize"] = fmt(size)
        out["color"] = color
        return out


# ---------------------------------------------------------------- 输出


def slide_summary(el, index):
    """一页的导航信息。

    这里只记客观事实——元素数量、文字预览、用了哪些资源。
    页面角色（封面/目录/章节页/内容页）不在这里猜：模板里的文字都是占位文案，
    关键词匹配基本命中不了，看截图判断才靠谱。
    """
    counts = {}
    for child in el.iter():
        tag = child.tag
        if tag in ("shape", "line", "img", "embed", "chart", "table", "object"):
            counts[tag] = counts.get(tag, 0) + 1
    groups = el.find("groups")
    texts = [s.text for s in el.iter("span") if s.text and s.text.strip()]
    preview = " / ".join(t.strip() for t in texts[:6])
    assets = sorted({a for e in el.iter() for a in
                     (e.get("src"), e.get("fallback"), e.get("image"))
                     if a and a.startswith("assets/")})
    return {
        "index": index,
        "slideId": el.get("slideId"),
        "source": el.get("source"),
        "counts": counts,
        "groups": [] if groups is None else [
            {"id": g.get("id"), "name": g.get("name"),
             "parent": g.get("parent"),
             "members": [e.get("id") for e in el.iter()
                         if e.get("group") == g.get("id")]}
            for g in groups],
        "textCount": len(texts),
        "preview": preview[:160],
        "assets": assets,
        "hasNote": el.find("note") is not None,
    }


def write_slide(el, path):
    ET.indent(el, space="  ")
    data = ET.tostring(el, encoding="unicode")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(data)
        f.write("\n")


def flatten_pptx(input_dir, output_dir, names=None):
    """摊平解压后的 pptx 目录，返回退出码（0 成功，2 输入不是解压后的 pptx）。

    names：按包内页序给出每页的输出文件名；缺省为 slide-01.xml、slide-02.xml …
    先清空输出目录，避免上一次多出来的页混进来。
    """
    if not os.path.exists(os.path.join(input_dir, "ppt", "presentation.xml")):
        print("找不到 %s/ppt/presentation.xml，确认这是解压后的 pptx 目录" % input_dir,
              file=sys.stderr)
        return 2

    if os.path.isdir(output_dir):
        try:
            shutil.rmtree(output_dir)
        except PermissionError:
            # 平台禁止删除工作目录里的文件（系统临时目录可以删）；删不掉就直接覆盖同名文件
            print("输出目录不能清空（平台禁止删除），直接覆盖同名文件")
    os.makedirs(output_dir, exist_ok=True)

    pkg = Package(input_dir)
    fl = Flattener(pkg, output_dir)

    total = len(fl.slides)
    if names is None:
        names = ["slide-%02d.xml" % (i + 1) for i in range(total)]
    elif len(names) != total:
        print("文件名 %d 个，页面 %d 页，对不上" % (len(names), total), file=sys.stderr)
        return 2
    summaries = []
    for i in range(total):
        el = fl.flatten_slide(i)
        write_slide(el, os.path.join(output_dir, names[i]))
        summary = slide_summary(el, i + 1)
        summary["file"] = names[i]
        summaries.append(summary)

    index = {
        "schema": "flat/1.0",
        "input": os.path.abspath(input_dir),
        "width": fl.width,
        "height": fl.height,
        "slideCount": total,
        "slides": summaries,
        "warnings": sorted(set(fl.warnings)),
    }
    with open(os.path.join(output_dir, "index.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("已摊平 %d/%d 页 -> %s" % (len(summaries), total, output_dir))
    if fl.warnings:
        print("提示 %d 条：" % len(set(fl.warnings)))
        for w in sorted(set(fl.warnings)):
            print("  - " + w)
    return 0
