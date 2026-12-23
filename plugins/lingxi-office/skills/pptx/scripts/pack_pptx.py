#!/usr/bin/env python3
"""把 build/ 目录打包成 pptx，打包前检查包结构，避免成品一打开就提示"需要修复"。

打包用白名单：只收顺着关系链(_rels)从包根能走到的文件，外加 [Content_Types].xml。
工作目录里混进来的截图、说明文字、脚本等一律不会被打进去。

打包前检查（任一"错误"都不打包）：
  - 每条关系指向的文件都存在
  - 每个要打包的文件都登记了类型
  - [Content_Types].xml 里登记的文件都存在
  - 页码清单(sldIdLst)里的 id 不重复、范围合法、都能找到对应的页
  - 备注页和幻灯片一一对应（复制页时最容易在这里出错）
  - 同一页里元素 id 不重复（警告）
  - 同一个图表被多页共用（警告：改一页另一页也会跟着变）

用法：
  pack_pptx(<build_dir>, <out.pptx>)
  pack_pptx(<build_dir>)                 只检查，不打包
  命令行入口：pptx_cli.py pack <build_dir> -o <out.pptx> | --check-only
"""

import collections
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
NS_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

RT_SLIDE = NS_R + "/slide"
RT_NOTES = NS_R + "/notesSlide"
RT_CHART = NS_R + "/chart"


def rels_path(part):
    """part 的关系文件路径。包根的关系文件是 _rels/.rels。"""
    if part == "":
        return "_rels/.rels"
    return posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")


class Pkg:
    def __init__(self, root):
        self.root = root

    def path(self, part):
        return os.path.join(self.root, *part.split("/"))

    def exists(self, part):
        return os.path.isfile(self.path(part))

    def xml(self, part):
        return ET.parse(self.path(part)).getroot()

    def rels(self, part):
        """[(rId, 类型, 目标part或None, 是否外部)]"""
        rp = rels_path(part)
        if not self.exists(rp):
            return []
        base = posixpath.dirname(part)
        out = []
        for r in self.xml(rp):
            tgt = r.get("Target", "")
            if r.get("TargetMode") == "External":
                out.append((r.get("Id"), r.get("Type"), None, True))
                continue
            if tgt.startswith("/"):
                full = tgt.lstrip("/")
            else:
                full = posixpath.normpath(posixpath.join(base, tgt))
            out.append((r.get("Id"), r.get("Type"), full, False))
        return out


def reachable(pkg):
    """顺着关系链从包根能走到的所有 part（不含 .rels 本身）。"""
    seen, queue = set(), [""]
    while queue:
        part = queue.pop()
        for _, _, tgt, ext in pkg.rels(part):
            if ext or tgt is None or tgt in seen:
                continue
            seen.add(tgt)
            if pkg.exists(tgt):
                queue.append(tgt)
    return seen


def check(pkg):
    errors, warns = [], []
    parts = reachable(pkg)

    # 1. 关系目标存在
    for part in [""] + sorted(parts):
        if part and not pkg.exists(part):
            continue
        for rid, _, tgt, ext in pkg.rels(part):
            if not ext and tgt and not pkg.exists(tgt):
                errors.append("%s 的关系 %s 指向不存在的文件 %s" % (part or "包根", rid, tgt))

    # 2/3. 类型登记
    ct = pkg.xml("[Content_Types].xml")
    defaults = {d.get("Extension", "").lower() for d in ct.findall("{%s}Default" % NS_CT)}
    overrides = {o.get("PartName", "").lstrip("/") for o in ct.findall("{%s}Override" % NS_CT)}
    for part in sorted(parts):
        if not pkg.exists(part):
            continue
        ext = part.rsplit(".", 1)[-1].lower() if "." in part else ""
        if part not in overrides and ext not in defaults:
            errors.append("%s 没有登记类型（[Content_Types].xml 里既无 Override 也无 Default）" % part)
    for o in sorted(overrides):
        if not pkg.exists(o):
            # 打包时只保留实际打进包的登记，这类条目会被去掉，不影响成品
            warns.append("[Content_Types].xml 登记了不存在的文件 %s（打包时去掉）" % o)

    # 4. 页码清单
    pres = "ppt/presentation.xml"
    if pkg.exists(pres):
        prels = {rid: tgt for rid, _, tgt, _ in pkg.rels(pres)}
        lst = pkg.xml(pres).find("{%s}sldIdLst" % NS_P)
        ids = []
        for s in (lst if lst is not None else []):
            sid = int(s.get("id", "0"))
            rid = s.get("{%s}id" % NS_R)
            ids.append(sid)
            if not (256 <= sid <= 2147483647):
                errors.append("页码清单里的 id=%d 超出合法范围 [256, 2147483647]" % sid)
            if rid not in prels:
                errors.append("页码清单里 id=%d 的 r:id=%s 在 presentation.xml.rels 里找不到" % (sid, rid))
        dup = [k for k, v in collections.Counter(ids).items() if v > 1]
        if dup:
            errors.append("页码清单里 id 重复：%s" % dup)

    # 5/6/7. 逐页检查
    slides = sorted(p for p in parts if p.startswith("ppt/slides/slide") and p.endswith(".xml"))
    notes_owner = collections.defaultdict(list)
    chart_owner = collections.defaultdict(list)
    for s in slides:
        if not pkg.exists(s):
            continue
        for _, typ, tgt, ext in pkg.rels(s):
            if ext:
                continue
            if typ == RT_NOTES:
                notes_owner[tgt].append(s)
            elif typ == RT_CHART:
                chart_owner[tgt].append(s)
        cids = [c.get("id") for c in pkg.xml(s).iter("{%s}cNvPr" % NS_P)]
        dup = [k for k, v in collections.Counter(cids).items() if v > 1]
        if dup:
            warns.append("%s 里元素 id 重复：%s" % (s, dup[:5]))
    for n, owners in sorted(notes_owner.items()):
        if len(owners) > 1:
            errors.append("备注页 %s 被 %d 页共用：%s" % (n, len(owners), owners))
            continue
        back = [tgt for _, typ, tgt, ext in pkg.rels(n) if typ == RT_SLIDE and not ext]
        if back != owners:
            errors.append("备注页 %s 反向指向 %s，但引用它的是 %s" % (n, back, owners))
    for c, owners in sorted(chart_owner.items()):
        if len(owners) > 1:
            warns.append("图表 %s 被 %d 页共用：%s（改一页另一页也会变）" % (c, len(owners), owners))

    return parts, errors, warns


def pack(pkg, parts, out):
    files = ["[Content_Types].xml", "_rels/.rels"]
    for p in sorted(parts):
        if pkg.exists(p):
            files.append(p)
            rp = rels_path(p)
            if pkg.exists(rp):
                files.append(rp)
    files = list(dict.fromkeys(files))
    # 平台禁止脚本删除文件：不先删旧的 pptx，以 "w" 模式打开会直接覆盖
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types_for(pkg, set(files)))
        for f in files[1:]:
            z.write(pkg.path(f), f)
    return files


OVERRIDE_RE = re.compile(r'<Override\b[^>]*?PartName="([^"]+)"[^>]*?/>\s*')


def content_types_for(pkg, packed):
    """[Content_Types].xml 里只保留实际打进包的文件的登记。

    build/ 里可能留着被删页、上一次构建的复制页等不在关系链上的文件，它们不打包，
    对应的登记也要去掉，否则成品里会有"登记了但找不到"的条目。其余内容逐字保留。
    """
    text = open(pkg.path("[Content_Types].xml"), encoding="utf-8").read()
    return OVERRIDE_RE.sub(lambda m: m.group(0) if m.group(1).lstrip("/") in packed else "", text)


def pack_pptx(build_dir, out=None):
    """检查 build_dir 的包结构，通过后打包到 out；out 为空时只检查。返回退出码。"""
    pkg = Pkg(os.path.abspath(build_dir))
    if not pkg.exists("[Content_Types].xml"):
        print("%s 不是解压后的 pptx 目录（找不到 [Content_Types].xml）" % build_dir)
        return 1
    # apply-flat build 会在 build/.build-status 里记录结果；没成功的不打包
    status_file = os.path.join(pkg.root, ".build-status")
    if os.path.isfile(status_file):
        status = open(status_file, encoding="utf-8").read().strip()
        if status != "ok":
            print("build/ 的状态是 %s（上一次 apply-flat build 没有成功），不打包。" % status)
            return 1

    parts, errors, warns = check(pkg)
    for w in warns:
        print("警告：" + w)
    for e in errors:
        print("错误：" + e)
    if errors:
        print("包结构有 %d 处错误，未打包。" % len(errors))
        return 1
    print("包结构检查通过（%d 个文件在关系链上）" % len(parts))

    if not out:
        return 0

    files = pack(pkg, parts, out)
    all_files = set()
    for dp, _, fn in os.walk(pkg.root):
        for f in fn:
            all_files.add(os.path.relpath(os.path.join(dp, f), pkg.root).replace(os.sep, "/"))
    skipped = sorted(all_files - set(files))
    print("已打包 %d 个文件 -> %s（%.1f MB）"
          % (len(files), out, os.path.getsize(out) / 1048576))
    if skipped:
        print("未打包 %d 个不在关系链上的文件：%s%s"
              % (len(skipped), skipped[:5], " …" if len(skipped) > 5 else ""))
    return 0
