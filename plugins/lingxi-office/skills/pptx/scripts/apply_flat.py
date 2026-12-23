#!/usr/bin/env python3
"""把 pages/ 里改好的页面写回成真正的 pptx 文件（第四步写回用）。

成品制作区约定（<E> = edit/）：
  <E>/skeleton/        make_skeleton.py 搭的骨架（OOXML），写回的底，只读
  <E>/skeleton-flat/   骨架摊平结果，"改之前"，只读；slide-NN.xml 的 NN 是目标页码（只有编辑页）
  <E>/pages/           从 skeleton-flat/ 复制出来、模型改过的页面，"改之后"，文件名和骨架相同
  <E>/build/           本脚本生成：skeleton/ 的副本 + 所有改动，最后打包的就是它

原理：按元素 id 比对 skeleton-flat/ 和 pages/ 里同名的页，算出每页改了什么，只把这些改动
打到骨架的 slideN.xml 上，没改的地方一个字节都不动。每次 build 都先用 skeleton/ 覆盖 build/，
再把所有改动重新写一遍，改错了只要修 pages/ 再跑一遍。页数、页序由骨架决定，本脚本不增删页。

本脚本不删除制作区里的任何文件（平台禁止）。build/ 里上一次留下的多余文件
不在关系链上，打包时会被跳过；构建是否成功记在 build/.build-status 里。

支持的改动（其余一律报错，不会悄悄忽略）：
  1. 改文字：改 span 里的字；增减段落
  2. 删元素：从 pages 里删掉整个元素
  3. 换图片：改 img/embed 的 src（仅位图 png/jpg/gif/bmp/tif/emf/wmf）；改 crop；
     改 shape 的 <fill image=…>（图片填充的形状，按形状比例自动居中裁剪）
  4. 改位置尺寸：改 shape/img/embed/chart 的 x/y/w/h
  5. 复制元素：新元素写 copyOf="原元素id"，从原元素复制后再应用上面几种改动

用法：
  apply_flat("build", <E>)    从 skeleton/ 重建 build/ 并写入改动，列出每页改了什么
  命令行入口：pptx_cli.py apply-flat build --edit-dir <E>
"""

import copy
import glob
import hashlib
import json
import os
import posixpath
import re
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

from lxml import etree as LET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ooxml_flatten as F  # noqa: E402
import pack_pptx as PK  # noqa: E402

q = F.q
EMU = F.EMU_PER_PT
ELS = ("shape", "line", "img", "embed", "chart", "table", "object")
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_R = F.NS["r"]
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
RT_SLIDE, RT_NOTES, RT_CHART, RT_IMAGE = RT + "slide", RT + "notesSlide", RT + "chart", RT + "image"
CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
               "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff",
               "emf": "image/x-emf", "wmf": "image/x-wmf"}
SVG_EXT_URI = "{96DAC541-7B7A-43D3-8B79-37D633B846F1}"


class Unsupported(Exception):
    """authoring 里出现了本版写不回去的改动。"""


def local(tag):
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def same_num(a, b):
    fa, fb = fnum(a), fnum(b)
    if fa is None or fb is None:
        return a == b
    return abs(fa - fb) < 1e-6


def sha10(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


# ======================================================================
# 读 flat 页面：把一页整理成 {id: 元素} 和段落结构
# ======================================================================


def flat_elements(slide):
    out = {}
    for e in slide:
        if e.tag in ELS:
            out[e.get("id")] = e
    return out


def flat_paras(content):
    """<content> → [(段落属性, [(类型, span属性, 文字)])]"""
    paras = []
    for p in content.findall("p"):
        items = []
        for c in p:
            if c.tag == "span":
                items.append(("span", dict(c.attrib), c.text or ""))
            elif c.tag == "br":
                items.append(("br", {}, None))
        paras.append((dict(p.attrib), items))
    return paras


def shape_of(items):
    return [(k, a) for k, a, _ in items]


# ======================================================================
# 比对：一个元素改前 → 改后，算出改动；写不回去的直接报错
# ======================================================================


GEOM_KEYS = ("x", "y", "w", "h")
LINE_KEYS = ("startX", "startY", "endX", "endY")
IGNORED_ATTRS = {"id", "name", "copyOf", "inherit"}


def diff_element(old, new, eid):
    """返回改动列表 [(类型, 详情)]。old/new 都是 flat 元素。"""
    changes = []
    if old.tag != new.tag:
        raise Unsupported("id=%s 的元素类型从 %s 改成了 %s" % (eid, old.tag, new.tag))
    oa, na = dict(old.attrib), dict(new.attrib)

    geom = {}
    for k in GEOM_KEYS:
        if not same_num(oa.get(k), na.get(k)):
            if oa.get("inherit"):
                raise Unsupported("id=%s 是占位符，位置跟随%s，编辑路线不能挪（复制出来的也不能）；"
                                  "装不下请精简文字，或把这一页改走生成"
                                  % (eid, {"layout": "版式", "master": "母版"}.get(oa["inherit"], "版式")))
            if old.tag not in ("shape", "img", "embed", "chart") or oa.get(k) is None or na.get(k) is None:
                raise Unsupported("id=%s 的 %s 改了（%s → %s），这种元素的位置本版改不了"
                                  % (eid, k, oa.get(k), na.get(k)))
            geom[k] = fnum(na[k])
    if geom:
        changes.append(("geom", geom))
    for k in LINE_KEYS:
        if not same_num(oa.get(k), na.get(k)):
            raise Unsupported("id=%s 是线条，改端点坐标本版不支持" % eid)

    if old.tag in ("img", "embed"):
        if oa.get("src") != na.get("src"):
            changes.append(("image", na.get("src")))
        elif oa.get("fallback") != na.get("fallback"):
            raise Unsupported("id=%s 只改了 fallback；要换图请改 src" % eid)

    handled = set(GEOM_KEYS) | set(LINE_KEYS) | IGNORED_ATTRS
    if old.tag in ("img", "embed"):
        handled |= {"src", "fallback"}
    for k in sorted((set(oa) | set(na)) - handled):
        if oa.get(k) != na.get(k):
            raise Unsupported("id=%s 的属性 %s 改了（%s → %s），本版写不回去"
                              % (eid, k, oa.get(k), na.get(k)))

    # 子元素：填充、描边、裁剪、文字、表格
    a, b = old.find("fill"), new.find("fill")
    if canon(a) != canon(b):
        # 图片填充的形状（圆形、圆角框里的照片）只允许换图，颜色/渐变仍然不能改
        if old.tag == "shape" and is_image_fill(a) and is_image_fill(b):
            changes.append(("fill_image", b.get("image")))
        else:
            raise Unsupported("id=%s 的 <fill> 改了，本版不支持改颜色；"
                              "图片填充只能改 image 换图，不能改成颜色或从颜色改成图片" % eid)
    a, b = old.find("border"), new.find("border")
    if canon(a) != canon(b):
        raise Unsupported("id=%s 的 <border> 改了，本版不支持改描边" % eid)
    a, b = old.find("crop"), new.find("crop")
    if canon(a) != canon(b):
        if old.tag not in ("img", "embed"):
            raise Unsupported("id=%s 不是图片，不能改 crop" % eid)
        changes.append(("crop", dict(b.attrib) if b is not None else None))
    if old.tag == "table" and canon(old) != canon(new):
        raise Unsupported("id=%s 是表格，本版不支持改表格" % eid)

    a, b = old.find("content"), new.find("content")
    if a is None and b is not None:
        raise Unsupported("id=%s 原来没有文字，本版不支持给它新增文字" % eid)
    if a is not None and b is None:
        raise Unsupported("id=%s 的 <content> 被整个删掉了；要清空文字请保留 <content>，只删字" % eid)
    if a is not None:
        t = diff_text(a, b, eid)
        if t:
            changes.append(("text", t))
    return changes


def canon(e):
    if e is None:
        return None
    return ET.tostring(e, encoding="unicode").strip()


def is_image_fill(e):
    """<fill image="…"/>：只有 image 一个属性、没有子元素。"""
    return e is not None and set(e.attrib) == {"image"} and len(e) == 0


def diff_text(old, new, eid):
    """比对文字。只允许改字和增减段落，格式（字号颜色字体、对齐行距）不能动。"""
    if dict(old.attrib) != dict(new.attrib):
        raise Unsupported("id=%s 的 <content> 属性改了（垂直对齐/换行/自动调整），本版不支持" % eid)
    op, np_ = flat_paras(old), flat_paras(new)
    if not np_:
        raise Unsupported("id=%s 的 <content> 里至少要留一个 <p>" % eid)
    plan = []
    for i, (pattrs, items) in enumerate(np_):
        if i < len(op):
            tattrs, titems = op[i]
            src = i
        else:
            # 新增段落：复制最后一个有字的段落当样板
            src = max([j for j, (_, it) in enumerate(op) if it] or [len(op) - 1])
            tattrs, titems = op[src]
        if pattrs != tattrs:
            raise Unsupported("id=%s 第 %d 段的段落格式改了（%s → %s），本版只能改字"
                              % (eid, i + 1, tattrs, pattrs))
        mode = para_mode(titems, items, eid, i)
        if i < len(op) and mode == "same":
            continue
        plan.append({"para": i, "template": src, "new": i >= len(op), "mode": mode,
                     "texts": [t for k, _, t in items if k == "span"]})
    if len(np_) < len(op):
        plan.append({"drop_from": len(np_)})
    return plan


def para_mode(old_items, new_items, eid, i):
    if not new_items:
        return "same" if not old_items else "clear"
    if shape_of(old_items) == shape_of(new_items):
        if [t for *_, t in old_items] == [t for *_, t in new_items]:
            return "same"
        return "items"
    spans_old = [a for k, a, _ in old_items if k == "span"]
    spans_new = [(k, a) for k, a, _ in new_items]
    if not old_items:
        if all(k == "span" for k, _ in spans_new):
            return "fill"
    if len(spans_new) == 1 and spans_new[0][0] == "span" and spans_old and spans_new[0][1] == spans_old[0]:
        return "collapse"
    raise Unsupported(
        "id=%s 第 %d 段的文字分段或格式变了。本版只能：保持原来的分段只改字；"
        "或把整段合成一个 span（格式沿用第一段）。原结构 %s，现结构 %s"
        % (eid, i + 1, [a for _, a in shape_of(old_items)], [a for _, a in shape_of(new_items)]))


def diff_page(pristine, authoring, name):
    """一页的全部改动。返回 {"delete": [...], "copy": [(新id, 原id)], "edits": {id: [改动]}}"""
    for tag in ("background", "note"):
        if canon(pristine.find(tag)) != canon(authoring.find(tag)):
            raise Unsupported("%s 的 <%s> 改了，本版不支持" % (name, tag))
    old, new = flat_elements(pristine), flat_elements(authoring)
    for eid, e in new.items():
        if eid in old and e.get("group") != old[eid].get("group"):
            raise Unsupported("%s id=%s 的 group 归属改了，本版不支持" % (name, eid))

    # 层级顺序：保留下来的老元素，前后顺序必须不变
    keep_old = [i for i in old if i in new]
    keep_new = [i for i in new if i in old]
    if keep_old != keep_new:
        raise Unsupported("%s 里元素的前后顺序（上下层级）变了，本版不支持调整层级" % name)

    res = {"delete": [i for i in old if i not in new], "copy": [], "edits": {}}
    for eid, e in new.items():
        if eid in old:
            ch = diff_element(old[eid], e, eid)
            if ch:
                res["edits"][eid] = ch
            continue
        src = e.get("copyOf")
        if not src:
            raise Unsupported("%s 出现了新元素 id=%s，新元素必须写 copyOf=\"原元素id\"" % (name, eid))
        if src not in old:
            raise Unsupported("%s id=%s 的 copyOf=%s 在原页里找不到" % (name, eid, src))
        if not str(eid).isdigit():
            raise Unsupported("%s 新元素的 id 必须是数字（现在是 %s）" % (name, eid))
        if old[src].tag in ("chart", "table", "object"):
            raise Unsupported("%s id=%s：图表/表格不能用 copyOf 复制" % (name, eid))
        if e.get("group") != old[src].get("group"):
            raise Unsupported("%s id=%s 的 group 必须和被复制的 id=%s 一致" % (name, eid, src))
        res["copy"].append((eid, src))
        ch = diff_element(old[src], e, eid)
        if ch:
            res["edits"][eid] = ch
    return res


# ======================================================================
# 包层面：幻灯片、关系、类型登记
# ======================================================================


def parse(path):
    return LET.parse(path, LET.XMLParser(remove_blank_text=False))


def write(tree, path):
    tree.write(path, xml_declaration=True, encoding="UTF-8", standalone=True)


def resolve_target(src_part, target):
    """关系文件里的 Target → 包内路径。"""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(posixpath.dirname(src_part), target))


def rels_of(part):
    return PK.rels_path(part)


def rel_target_for(src_part, tgt_part):
    """关系文件里的 Target：从 src_part 所在目录到 tgt_part 的相对路径。"""
    return posixpath.relpath("/" + tgt_part, "/" + posixpath.dirname(src_part))


class Build:
    def __init__(self, work, dest):
        self.w = work
        self.dest = dest
        self.docs = {}      # part -> lxml tree（改过的才会写回）
        self.dirty = set()
        self.log = []

    # ---- 通用读写 ----

    def path(self, part):
        return os.path.join(self.dest, *part.split("/"))

    def exists(self, part):
        return os.path.isfile(self.path(part))

    def doc(self, part):
        if part not in self.docs:
            self.docs[part] = parse(self.path(part))
        return self.docs[part]

    def touch(self, part):
        self.dirty.add(part)

    def flush(self):
        for part in sorted(self.dirty):
            write(self.docs[part], self.path(part))
        self.dirty.clear()

    def rels_doc(self, part):
        rp = rels_of(part)
        if not self.exists(rp):
            root = LET.Element("{%s}Relationships" % NS_REL, nsmap={None: NS_REL})
            self.docs[rp] = LET.ElementTree(root)
            os.makedirs(os.path.dirname(self.path(rp)), exist_ok=True)
            self.touch(rp)
        return self.doc(rp)

    def add_rel(self, part, rtype, target_part):
        rd = self.rels_doc(part)
        used = {r.get("Id") for r in rd.getroot()}
        n = 1
        while "rIdRm%d" % n in used:
            n += 1
        rid = "rIdRm%d" % n
        LET.SubElement(rd.getroot(), "{%s}Relationship" % NS_REL,
                       {"Id": rid, "Type": rtype, "Target": rel_target_for(part, target_part)})
        self.touch(rels_of(part))
        return rid

    def ct(self):
        return self.doc("[Content_Types].xml")

    def ct_override(self, part):
        for o in self.ct().getroot():
            if local(o.tag) == "Override" and o.get("PartName") == "/" + part:
                return o
        return None

    def ct_add_override(self, part, ctype):
        if self.ct_override(part) is None:
            LET.SubElement(self.ct().getroot(), "{%s}Override" % NS_CT,
                           {"PartName": "/" + part, "ContentType": ctype})
            self.touch("[Content_Types].xml")

    def ct_ensure_default(self, ext, ctype):
        root = self.ct().getroot()
        for d in root:
            if local(d.tag) == "Default" and d.get("Extension", "").lower() == ext:
                return
        d = LET.Element("{%s}Default" % NS_CT, {"Extension": ext, "ContentType": ctype})
        # Default 要排在 Override 前面
        first = next((i for i, c in enumerate(root) if local(c.tag) == "Override"), len(root))
        root.insert(first, d)
        self.touch("[Content_Types].xml")

    def ct_remove(self, part):
        o = self.ct_override(part)
        if o is not None:
            o.getparent().remove(o)
            self.touch("[Content_Types].xml")

    def unique_part(self, part):
        """同目录下找一个没被占用的文件名：chart3.xml → chart7.xml。"""
        d, base = posixpath.split(part)
        stem, ext = posixpath.splitext(base)
        m = re.match(r"^(.*?)(\d+)$", stem)
        head = m.group(1) if m else stem
        existing = {posixpath.basename(p) for p in self.list_dir(d)}
        n = 1
        while "%s%d%s" % (head, n, ext) in existing:
            n += 1
        return posixpath.join(d, "%s%d%s" % (head, n, ext))

    def list_dir(self, d):
        full = self.path(d)
        if not os.path.isdir(full):
            return []
        return [posixpath.join(d, f) for f in os.listdir(full) if os.path.isfile(os.path.join(full, f))]

    def copy_part(self, src, dst):
        os.makedirs(os.path.dirname(self.path(dst)), exist_ok=True)
        shutil.copyfile(self.path(src), self.path(dst))
        o = self.ct_override(src)
        if o is not None:
            self.ct_add_override(dst, o.get("ContentType"))

    # ---- 幻灯片清单 ----

    def pres(self):
        return self.doc("ppt/presentation.xml")

    def pres_rels(self):
        return self.rels_doc("ppt/presentation.xml")

    def slide_list(self):
        """[(sldId 元素, rId, slide part)]，按当前顺序。"""
        rels = {}
        for r in self.pres_rels().getroot():
            t = r.get("Target", "")
            rels[r.get("Id")] = t.lstrip("/") if t.startswith("/") else posixpath.normpath(posixpath.join("ppt", t))
        lst = self.pres().getroot().find(q("p:sldIdLst"))
        return [(s, s.get("{%s}id" % NS_R), rels.get(s.get("{%s}id" % NS_R)))
                for s in (lst if lst is not None else [])]

    def duplicate_slide(self, src):
        """整页复制：新 slide 文件 + 关系 + 类型登记 + 页码清单。备注不复制，图表连同数据一起复制。"""
        dst = self.unique_part("ppt/slides/slide1.xml")
        self.copy_part(src, dst)
        self.ct_add_override(dst, CT_SLIDE)
        if self.exists(rels_of(src)):
            rd = copy.deepcopy(self.doc(rels_of(src)))
            for r in list(rd.getroot()):
                if r.get("TargetMode") == "External":
                    continue
                tgt = resolve_target(src, r.get("Target"))
                if r.get("Type") == RT_NOTES:
                    rd.getroot().remove(r)          # 备注页只能属于一页
                elif r.get("Type") == RT_CHART:
                    newc = self.duplicate_chart(tgt)  # 图表不共用，否则改一页另一页跟着变
                    r.set("Target", rel_target_for(dst, newc))
            self.docs[rels_of(dst)] = rd
            self.touch(rels_of(dst))
        rid = self.add_rel("ppt/presentation.xml", RT_SLIDE, dst)
        lst = self.pres().getroot().find(q("p:sldIdLst"))
        new_id = max([int(s.get("id")) for s in lst] + [255]) + 1
        LET.SubElement(lst, q("p:sldId"), {"id": str(new_id), "{%s}id" % NS_R: rid})
        self.touch("ppt/presentation.xml")
        return dst

    def duplicate_chart(self, chart):
        newc = self.unique_part(chart)
        self.copy_part(chart, newc)
        if self.exists(rels_of(chart)):
            rd = copy.deepcopy(self.doc(rels_of(chart)))
            for r in rd.getroot():
                if r.get("TargetMode") == "External":
                    continue
                tgt = resolve_target(chart, r.get("Target"))
                if self.exists(tgt):
                    nt = self.unique_part(tgt)
                    self.copy_part(tgt, nt)
                    r.set("Target", rel_target_for(newc, nt))
            self.docs[rels_of(newc)] = rd
            self.touch(rels_of(newc))
        return newc

    def add_media(self, src_file):
        ext = os.path.splitext(src_file)[1].lower().lstrip(".")
        if ext not in IMAGE_TYPES:
            raise Unsupported("图片格式 .%s 本版不支持（可用：%s）" % (ext, "/".join(sorted(IMAGE_TYPES))))
        part = "ppt/media/remake_%s.%s" % (sha10(src_file), ext)
        if not self.exists(part):
            os.makedirs(os.path.dirname(self.path(part)), exist_ok=True)
            shutil.copyfile(src_file, self.path(part))
        self.ct_ensure_default(ext, IMAGE_TYPES[ext])
        return part


# ======================================================================
# 页面层面：按 id 找到 OOXML 元素并改
# ======================================================================


def cnvpr(node):
    for nv in ("p:nvSpPr", "p:nvCxnSpPr", "p:nvPicPr", "p:nvGraphicFramePr", "p:nvGrpSpPr"):
        n = node.find(q(nv))
        if n is not None:
            return n.find(q("p:cNvPr"))
    return None


class SlideEditor:
    def __init__(self, build, part, fl):
        self.b = build
        self.part = part
        self.fl = fl
        self.tree = build.doc(part)
        self.idx = {}
        fl.cur_part = part
        sp_tree = self.tree.getroot().find(".//" + q("p:cSld") + "/" + q("p:spTree"))
        self._walk(sp_tree, F.Xform(), False)

    def _walk(self, node, xf, alt):
        for ch in node:
            t = local(ch.tag)
            if t in ("sp", "cxnSp", "pic", "graphicFrame"):
                c = cnvpr(ch)
                if c is not None:
                    self.idx[c.get("id")] = (ch, xf, alt)
            elif t == "grpSp":
                c = cnvpr(ch)
                if c is not None:
                    self.idx.setdefault("grp:" + c.get("id"), (ch, xf, alt))
                self._walk(ch, self.fl._group_xform(ch, xf), alt)
            elif t == "AlternateContent":
                fb = [c for c in ch if local(c.tag) == "Fallback"]
                self._walk(fb[0] if fb else ch, xf, True)

    def node(self, eid):
        if eid not in self.idx:
            raise Unsupported("%s 里找不到 id=%s 的元素（flat 和原件对不上）" % (self.part, eid))
        node, xf, alt = self.idx[eid]
        if alt:
            raise Unsupported("%s id=%s 在兼容包装(AlternateContent)里，本版不支持修改" % (self.part, eid))
        return node, xf

    def dirty(self):
        self.b.touch(self.part)

    # ---- 删除 ----

    def delete(self, eid):
        node, _ = self.node(eid)
        parent = node.getparent()
        parent.remove(node)
        # 组里的元素删光了，组本身也删掉
        while local(parent.tag) == "grpSp" and not any(
                local(c.tag) in ("sp", "cxnSp", "pic", "graphicFrame", "grpSp") for c in parent):
            gp = parent.getparent()
            gp.remove(parent)
            parent = gp
        self.dirty()

    # ---- 复制元素 ----

    def copy(self, new_id, src_id):
        if new_id in self.idx or ("grp:" + new_id) in self.idx:
            raise Unsupported("%s 新元素 id=%s 已被占用，换一个数字" % (self.part, new_id))
        node, xf = self.node(src_id)
        clone = copy.deepcopy(node)
        cnvpr(clone).set("id", new_id)
        node.addnext(clone)
        self.idx[new_id] = (clone, xf, False)
        self.dirty()

    # ---- 位置尺寸 ----

    def geom(self, eid, new, full):
        """new: 改了的 {x,y,w,h}；full: 改后的完整 {x,y,w,h}（页面坐标，磅）。"""
        node, xf = self.node(eid)
        holder = node.find(q("p:spPr")) if local(node.tag) != "graphicFrame" else node
        x = holder.find(q("a:xfrm")) if holder is not None else None
        if x is None and holder is not None:
            x = holder.find(q("p:xfrm"))
        if x is None:
            raise Unsupported("%s id=%s 的位置继承自版式，本版不支持改位置" % (self.part, eid))
        off, ext = x.find(q("a:off")), x.find(q("a:ext"))
        # 组合里的元素要反算回组内坐标；组被镜像过时（ax<0）左边缘对应的是右边缘
        for key_pos, key_len, a, b, attr_pos, attr_len in (
                ("x", "w", xf.ax, xf.bx, "x", "cx"), ("y", "h", xf.ay, xf.by, "y", "cy")):
            if key_pos not in new and key_len not in new:
                continue
            L = full[key_len] / abs(a)
            P = (full[key_pos] - b) / a if a > 0 else (full[key_pos] + full[key_len] - b) / a
            if key_len in new:
                ext.set(attr_len, str(int(round(L * EMU))))
            if key_pos in new or a < 0:
                off.set(attr_pos, str(int(round(P * EMU))))
        self.dirty()

    # ---- 图片 ----

    def image(self, eid, src_file):
        node, _ = self.node(eid)
        blip = node.find(".//" + q("a:blip"))
        if blip is None:
            raise Unsupported("%s id=%s 里找不到图片" % (self.part, eid))
        self._set_blip(blip, src_file)
        self.dirty()

    def fill_image(self, eid, src_file, w, h):
        """换形状的图片填充。新图按形状比例居中裁剪（cover），不拉伸变形。"""
        node, _ = self.node(eid)
        sppr = node.find(q("p:spPr"))
        bf = sppr.find(q("a:blipFill")) if sppr is not None else None
        blip = bf.find(q("a:blip")) if bf is not None else None
        if blip is None:
            # flat 里的 <fill image> 也可能是组合的图片填充抄下来的（grpFill），那要改的是组
            raise Unsupported("%s id=%s 的图片填充继承自所在组合，本版不支持换" % (self.part, eid))
        self._set_blip(blip, src_file)
        if bf.find(q("a:stretch")) is not None:
            self._cover_crop(bf, src_file, w, h)
        self.dirty()

    def _set_blip(self, blip, src_file):
        media = self.b.add_media(src_file)
        rid = self.b.add_rel(self.part, RT_IMAGE, media)
        blip.set("{%s}embed" % NS_R, rid)
        if blip.get("{%s}link" % NS_R) is not None:
            del blip.attrib["{%s}link" % NS_R]
        # 原来是矢量图标的话，去掉 svg 那一层，否则软件还会显示旧的 svg
        ext_lst = blip.find(q("a:extLst"))
        if ext_lst is not None:
            for e in list(ext_lst):
                if e.get("uri") == SVG_EXT_URI:
                    ext_lst.remove(e)
            if len(ext_lst) == 0:
                blip.remove(ext_lst)

    @staticmethod
    def _cover_crop(bf, src_file, w, h):
        """按形状宽高比重写 srcRect：多出来的一边两头各裁一半。

        旧图的取景是按旧图比例调的，不能沿用：srcRect 是裁剪，stretch/fillRect 的（常为负的）
        内边距是把图铺到形状外再由形状裁掉。两者都清掉，新图恰好铺满形状外框。
        """
        sr = bf.find(q("a:srcRect"))
        if sr is not None:
            bf.remove(sr)
        fill_rect = bf.find(q("a:stretch") + "/" + q("a:fillRect"))
        if fill_rect is not None:
            fill_rect.attrib.clear()
        try:
            from PIL import Image
            with Image.open(src_file) as im:
                iw, ih = im.size
        except Exception:
            return      # 读不出尺寸（如 emf/wmf）就不裁，按原样铺满
        if not (w and h and iw and ih):
            return
        box, pic = w / h, iw / ih
        if abs(box - pic) / box < 0.01:
            return
        sr = LET.Element(q("a:srcRect"))
        if pic > box:   # 图更宽：裁左右
            cut = int(round((1 - box / pic) / 2 * 100000))
            sr.set("l", str(cut))
            sr.set("r", str(cut))
        else:           # 图更高：裁上下
            cut = int(round((1 - pic / box) / 2 * 100000))
            sr.set("t", str(cut))
            sr.set("b", str(cut))
        bf.find(q("a:blip")).addnext(sr)

    def crop(self, eid, crop):
        node, _ = self.node(eid)
        bf = node.find(q("p:blipFill"))
        if bf is None:
            raise Unsupported("%s id=%s 不是图片，不能改 crop" % (self.part, eid))
        sr = bf.find(q("a:srcRect"))
        if sr is None:
            sr = LET.Element(q("a:srcRect"))
            bf.find(q("a:blip")).addnext(sr)
        for k in ("l", "t", "r", "b"):
            if k in sr.attrib:
                del sr.attrib[k]
        if crop:
            for fk, ok in (("left", "l"), ("top", "t"), ("right", "r"), ("bottom", "b")):
                v = fnum(crop.get(fk))
                if v:
                    sr.set(ok, str(int(round(v * 1000))))
        self.dirty()

    # ---- 文字 ----

    def text(self, eid, plan, pristine_content):
        node, _ = self.node(eid)
        body = node.find(q("p:txBody"))
        if body is None:
            raise Unsupported("%s id=%s 没有文字框" % (self.part, eid))
        lst = self.fl._list_style(body, node, self.part)
        paras = body.findall(q("a:p"))
        # 核对：原件的分段和 flat 记录的分段必须一致，否则说明 flat 不是这份原件摊出来的
        expect = flat_paras(pristine_content)
        if len(expect) != len(paras):
            raise Unsupported("%s id=%s 段落数和 flat 对不上" % (self.part, eid))
        items_now = [self.fl.para_items(p, lst) for p in paras]
        for (_, fi), oi in zip(expect, items_now):
            if [(k, a, t) for k, a, t in fi] != [(i["kind"], i["attrs"], i["text"] if i["kind"] == "span" else None) for i in oi]:
                raise Unsupported("%s id=%s 的文字分段和 flat 对不上（flat 需要重新摊平？）" % (self.part, eid))

        originals = [copy.deepcopy(p) for p in paras]   # 新段落要照原样复制，不能照改过的复制
        last = paras[-1]
        for step in plan:
            if "drop_from" in step:
                for p in paras[step["drop_from"]:]:
                    body.remove(p)
                continue
            i = step["para"]
            if step["new"]:
                target = copy.deepcopy(originals[step["template"]])
                last.addnext(target)
                last = target
            else:
                target = paras[i]
            items = self.fl.para_items(target, lst)
            self._fill_para(target, items, step, paras)
        self.dirty()

    def _fill_para(self, para, items, step, paras):
        mode, texts = step["mode"], step["texts"]
        spans = [i for i in items if i["kind"] == "span"]
        if mode == "same":
            return
        if mode == "items":
            for it, t in zip(spans, texts):
                if it["text"] != t:      # 没变的 span 不碰，保持原件的 run 结构
                    self._set_nodes_text(it["nodes"], t)
            return
        if mode == "clear":
            for it in items:
                for n in it["nodes"]:
                    para.remove(n)
            return
        if mode == "collapse":
            first = spans[0]["nodes"][0]
            self._set_nodes_text([first], "".join(texts))
            for it in items:
                for n in it["nodes"]:
                    if n is not first and n.getparent() is para:
                        para.remove(n)
            return
        if mode == "fill":
            # 空段落填字：样式取自段落结束符（它记着这一段"如果有字"应该长什么样）
            end = para.find(q("a:endParaRPr"))
            r = LET.Element(q("a:r"))
            if end is not None:
                rpr = copy.deepcopy(end)
                rpr.tag = q("a:rPr")
                r.append(rpr)
            t = LET.SubElement(r, q("a:t"))
            t.text = "".join(texts)
            if end is not None:
                end.addprevious(r)
            else:
                para.append(r)
            return
        raise Unsupported("未知的文字改动方式 %s" % mode)

    @staticmethod
    def _set_nodes_text(nodes, text):
        first = nodes[0]
        t = first.find(q("a:t"))
        if t is None:
            t = LET.SubElement(first, q("a:t"))
        t.text = text
        for n in nodes[1:]:
            n.getparent().remove(n)


# ======================================================================
# 主流程
# ======================================================================


class Work:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.skeleton = os.path.join(self.root, "skeleton")
        self.sflat = os.path.join(self.root, "skeleton-flat")
        self.authoring = os.path.join(self.root, "pages")
        self.build = os.path.join(self.root, "build")
        self.manifest = os.path.join(self.root, "build-manifest.json")
        index = os.path.join(self.sflat, "index.json")
        if not os.path.isdir(self.skeleton) or not os.path.isfile(index):
            raise SystemExit("缺少骨架（skeleton/、skeleton-flat/）：先运行 make-skeleton 搭骨架")

        # 以 index.json 为准：重搭骨架后，skeleton-flat/ 里会留着上一次的多余文件
        self.order = []             # 骨架页序：[文件名]
        self.target = {}            # 文件名 -> 目标页码
        self.pristine = {}          # 文件名 -> slide 元素
        self.by_source = {}         # source part -> 文件名
        for s in json.load(open(index, encoding="utf-8"))["slides"]:
            if "page" not in s or "file" not in s:
                raise SystemExit("skeleton-flat/index.json 是旧版骨架（没有目标页码）：按 page-plan 重跑 make-skeleton")
            name = s["file"]
            root = ET.parse(os.path.join(self.sflat, name)).getroot()
            self.order.append(name)
            self.target[name] = s["page"]
            self.pristine[name] = root
            self.by_source[root.get("source")] = name

        self.pages = {}             # pages 文件名 -> slide 元素
        if os.path.isdir(self.authoring):
            for p in sorted(glob.glob(os.path.join(self.authoring, "*.xml"))):
                try:
                    root = ET.parse(p).getroot()
                except ET.ParseError as e:
                    raise SystemExit("pages/%s 不是合法的 XML：%s" % (os.path.basename(p), e))
                self.pages[os.path.basename(p)] = root

    def resolve_src(self, src):
        if os.path.isabs(src):
            p = src
        elif src.startswith("assets/"):
            p = os.path.join(self.sflat, *src.split("/"))
        else:
            p = os.path.join(self.root, *src.split("/"))
        if not os.path.isfile(p):
            raise Unsupported("图片文件不存在：%s（相对路径以 edit/ 为准，assets/ 开头的以 skeleton-flat/ 为准）" % src)
        return p


def plan_all(w):
    """算出全部改动，不碰任何文件。pages 的每一页都和骨架里同名的页比。"""
    plans, errors = {}, []
    for name, page in w.pages.items():
        base = w.pristine.get(name)
        if base is None:
            errors.append("pages/%s 不在骨架里（骨架的编辑页：%s），用 rm 删掉这个文件"
                          % (name, ",".join(str(w.target[n]) for n in w.order)))
            continue
        if (page.get("template"), page.get("source")) != (base.get("template"), base.get("source")):
            errors.append("pages/%s 和骨架同名页的来源不一致（骨架重搭过？），重新从 skeleton-flat/ 复制" % name)
            continue
        try:
            d = diff_page(base, page, "pages/" + name)
        except Unsupported as e:
            errors.append(str(e))
            continue
        d["source"] = base.get("source")
        d["template"] = base.get("template")
        plans[name] = d
    return plans, errors


def run_build(w, dest):
    plans, errors = plan_all(w)
    if errors:
        return plans, None, errors

    # 平台禁止脚本删除制作区里的文件，所以不清空 build/，而是用骨架整体覆盖回去。
    # 上一次构建留下的多余文件（新图片）不在关系链上，打包时会被跳过。
    shutil.copytree(w.skeleton, dest, dirs_exist_ok=True)
    b = Build(w, dest)
    before = PK.reachable(PK.Pkg(dest))
    scratch = tempfile.mkdtemp(prefix="remake_fl_")
    fl = F.Flattener(F.Package(dest), scratch)   # 只借用它的坐标换算和文字分段逻辑，不输出文件

    try:
        # 1. 逐页写改动
        for name, d in sorted(plans.items()):
            ed = SlideEditor(b, d["source"], fl)
            page = w.pages[name]
            new_els = flat_elements(page)
            old_els = flat_elements(w.pristine[name])
            for new_id, src_id in d["copy"]:
                ed.copy(new_id, src_id)
            for eid, changes in d["edits"].items():
                ref = old_els.get(eid) if eid in old_els else old_els[new_els[eid].get("copyOf")]
                for kind, detail in changes:
                    if kind == "geom":
                        full = {k: fnum(new_els[eid].get(k)) for k in GEOM_KEYS}
                        ed.geom(eid, detail, full)
                    elif kind == "image":
                        ed.image(eid, w.resolve_src(detail))
                    elif kind == "fill_image":
                        ed.fill_image(eid, w.resolve_src(detail),
                                      fnum(new_els[eid].get("w")), fnum(new_els[eid].get("h")))
                    elif kind == "crop":
                        ed.crop(eid, detail)
                    elif kind == "text":
                        ed.text(eid, detail, ref.find("content"))
            for eid in d["delete"]:
                ed.delete(eid)
        b.flush()

        # 2. 清理："原来能走到、现在走不到"的文件（比如换掉的图片）
        #    只从类型登记里摘掉，文件留在 build/ 里；它们不在关系链上，打包时自动跳过
        after = PK.reachable(PK.Pkg(dest))
        gone = sorted(before - after)
        for part in gone:
            b.ct_remove(part)
        b.flush()
    except Unsupported as e:
        return plans, None, [str(e)]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    # 3. 页码对照：page 是 build 包内第几页（页序就是骨架的页序），target 是目标页码
    rows = []
    for i, name in enumerate(w.order, 1):
        base = w.pristine[name]
        edited = name in plans
        rows.append({"page": i, "target": w.target[name], "part": base.get("source"),
                     "from": ("pages/" if edited else "skeleton-flat/") + name,
                     "kind": "edited" if edited else "unchanged",
                     "source": base.get("source"), "template": base.get("template")})
    manifest = {"slides": rows, "gc": gone}
    return plans, manifest, []


def print_plan(w, plans, manifest):
    for name in sorted(plans):
        d = plans[name]
        print("pages/%s（目标页 %d，来自模板 %s）" % (name, w.target[name], d["template"]))
        groups = {}
        for eid, ch in d["edits"].items():
            for kind, _ in ch:
                groups.setdefault(kind, []).append(eid)
        label = {"text": "改文字", "geom": "改位置尺寸", "image": "换图片",
                 "fill_image": "换填充图", "crop": "改裁剪"}
        if d["copy"]:
            print("  复制元素  " + "  ".join("%s←%s" % c for c in d["copy"]))
        for k in ("text", "geom", "image", "fill_image", "crop"):
            if k in groups:
                print("  %s  id=%s  （%d 处）" % (label[k], " ".join(groups[k]), len(groups[k])))
        if d["delete"]:
            print("  删元素  id=%s  （%d 个）" % (" ".join(d["delete"]), len(d["delete"])))
        if not (d["copy"] or d["edits"] or d["delete"]):
            print("  （没有改动）")
    if manifest:
        print()
        print("编辑页（按目标页）：")
        for r in manifest["slides"]:
            print("  目标页 %2d  %-28s %s" % (r["target"], r["from"],
                                          {"edited": "改过", "unchanged": "未改动"}[r["kind"]]))


STATUS_FILE = ".build-status"


def set_status(build_dir, status):
    """build/.build-status：building / ok / failed。它不在关系链上，不会被打包。"""
    os.makedirs(build_dir, exist_ok=True)
    with open(os.path.join(build_dir, STATUS_FILE), "w", encoding="utf-8") as f:
        f.write(status)


def read_status(build_dir):
    p = os.path.join(build_dir, STATUS_FILE)
    return open(p, encoding="utf-8").read().strip() if os.path.isfile(p) else None


def cmd_build(w):
    # 先标成"构建中"：中途出错时 build/ 可能只写了一半，打包看到标记就会拒绝
    set_status(w.build, "building")
    plans, manifest, errors = run_build(w, w.build)
    if errors:
        set_status(w.build, "failed")
        with open(w.manifest, "w", encoding="utf-8") as f:
            json.dump({"status": "failed", "errors": errors}, f, ensure_ascii=False, indent=2)
        for e in errors:
            print("错误：" + e)
        print("\n构建失败，build/ 已标记为失败，打包会拒绝使用它。请修改 pages/ 后重跑。")
        return 1
    manifest["status"] = "ok"
    with open(w.manifest, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    set_status(w.build, "ok")
    print_plan(w, plans, manifest)
    print("\n已写入 build/，页码对照见 build-manifest.json")
    return 0


def apply_flat(command, editing_dir):
    """command 只能是 build；editing_dir 是成品制作区（内含 skeleton/ skeleton-flat/ pages/）。返回退出码。"""
    w = Work(editing_dir)
    if not w.pages:
        print("pages/ 里还没有页面。先从 skeleton-flat/ 复制要改的页进来。")
        return 1
    return cmd_build(w)
