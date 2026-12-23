#!/usr/bin/env python3
"""搭骨架：按 page-plan 的编辑页，从模板拼出编辑路线的初版。

  make_skeleton(<T>, <E>, [(1, 1), (2, 5), (4, 5), (7, 16)])
  命令行入口：pptx_cli.py make-skeleton --template-dir <T> --edit-dir <E> --pages 1:1,2:5,4:5,7:16

pages 列出每个编辑页的「目标页:来源页」，按目标页升序；来源页即 flat/slide-NN.xml 的 NN，
同一来源页写几次就用几次，没列出的模板页删掉。目标页之间的空号是生成页，不在骨架里。生成：
  <T>/raw/            解压出的模板原件
  <E>/skeleton/       骨架的 OOXML：raw/ 的副本 + 复制页、页序、删页，只含编辑页、页码紧凑。
                      apply-flat build 以它为底写入改动
  <E>/skeleton-flat/  骨架摊平结果：slide-NN.xml 的 NN 就是目标页码（如 slide-01、02、04、07），
                      内容和来源页一样；根元素的 template 属性记着它来自模板哪一页；
                      index.json 每页的 page 是目标页码、file 是文件名、index 是骨架包内第几页

每次都从 <T>/raw/ 重新搭，可以重跑。本脚本不删除制作区里的文件（平台禁止）：先在系统临时目录里
搭好再覆盖到 skeleton/，上一次留下的多余文件不在关系链上，打包时会被跳过。
"""

import contextlib
import glob
import io
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import apply_flat as A  # noqa: E402
import ooxml_flatten as F  # noqa: E402
import pack_pptx as PK  # noqa: E402


def flat_name(n):
    return "slide-%02d.xml" % n


def assemble(raw, dest, pages):
    """在 dest 里按 pages 拼出骨架。返回 [(成品页码, 模板页码, slide part, 是否复制页)] 和删掉的模板页码。"""
    shutil.copytree(raw, dest)
    b = A.Build(None, dest)
    before = PK.reachable(PK.Pkg(dest))
    template = [p for _, _, p in b.slide_list()]

    # 1. 同一模板页第一次出现用原页，之后每出现一次复制一页
    rows, used = [], set()
    for n, m in enumerate(pages, 1):
        part = template[m - 1]
        if part in used:
            rows.append((n, m, b.duplicate_slide(part), True))
        else:
            used.add(part)
            rows.append((n, m, part, False))
    b.flush()

    # 2. 页序与删页
    slides = b.slide_list()
    by_part = {p: (s, rid) for s, rid, p in slides}
    final = [part for _, _, part, _ in rows]
    if final != [p for _, _, p in slides]:
        lst = b.pres().getroot().find(A.q("p:sldIdLst"))
        for s in list(lst):
            lst.remove(s)
        for p in final:
            lst.append(by_part[p][0])
        b.touch("ppt/presentation.xml")
    removed = [p for p in by_part if p not in final]
    if removed:
        rids = {by_part[p][1] for p in removed}
        prels = b.pres_rels().getroot()
        for r in list(prels):
            if r.get("Id") in rids:
                prels.remove(r)
        b.touch(A.rels_of("ppt/presentation.xml"))
    b.flush()

    # 3. 去掉模板备注：内容已换，原演讲稿不应进入成品
    for part in final:
        rp = A.rels_of(part)
        if not b.exists(rp):
            continue
        root = b.doc(rp).getroot()
        notes = [r for r in root if r.get("Type") == A.RT_NOTES]
        for r in notes:
            root.remove(r)
        if notes:
            b.touch(rp)
    b.flush()

    # 4. 去掉模板动画和切换：幻灯片、版式、母版都可能带，切换常包在 mc:AlternateContent 里
    anim = (A.q("p:timing"), A.q("p:transition"))
    for part in sorted(PK.reachable(PK.Pkg(dest))):
        if not (part.endswith(".xml") and part.startswith(
                ("ppt/slides/slide", "ppt/slideLayouts/slideLayout", "ppt/slideMasters/slideMaster"))):
            continue
        root = b.doc(part).getroot()
        drop = [c for c in root if c.tag in anim or (
            isinstance(c.tag, str) and A.local(c.tag) == "AlternateContent"
            and next(c.iter(*anim), None) is not None)]
        for c in drop:
            root.remove(c)
        if drop:
            b.touch(part)
    b.flush()

    # 5. 去掉模板音频
    r_prefix = "{%s}" % A.NS_R
    audio = (A.q("a:audioFile"), A.q("a:wavAudioFile"))
    for part in final:
        root = b.doc(part).getroot()
        pics = [p for p in root.iter(A.q("p:pic")) if next(p.iter(*audio), None) is not None]
        if not pics:
            continue
        rids = set()
        for pic in pics:
            rids |= {v for el in pic.iter() for k, v in el.attrib.items() if k.startswith(r_prefix)}
            pic.getparent().remove(pic)
        rids -= {v for el in root.iter() for k, v in el.attrib.items() if k.startswith(r_prefix)}
        rels = b.doc(A.rels_of(part)).getroot()
        for r in list(rels):
            if r.get("Id") in rids:
                rels.remove(r)
        b.touch(part)
        b.touch(A.rels_of(part))
    b.flush()

    # 6. 清理："原来能走到、现在走不到"的文件（被删掉的页、它的备注、只有它用的图）
    #    只从类型登记里摘掉；它们不在关系链上，打包时自动跳过
    after = PK.reachable(PK.Pkg(dest))
    for part in sorted(before - after):
        b.ct_remove(part)
    b.flush()
    return rows, [i for i, p in enumerate(template, 1) if p in removed]


def stamp_template(sflat, rows, targets):
    """给骨架每一页的根元素写上 template：它来自模板哪一页。重搭骨架后靠它认出来源变了的页。

    targets[n-1] 是骨架第 n 页的目标页码；index.json 每页补上 page（目标页）和 template。
    """
    for n, m, part, _ in rows:
        p = os.path.join(sflat, flat_name(targets[n - 1]))
        root = ET.parse(p).getroot()
        if root.get("source") != part:
            raise SystemExit("目标页 %d 摊平结果对不上（%s ≠ %s）" % (targets[n - 1], root.get("source"), part))
        root.set("template", flat_name(m))
        F.write_slide(root, p)
    ip = os.path.join(sflat, "index.json")
    index = json.load(open(ip, encoding="utf-8"))
    by_no = {n: m for n, m, _, _ in rows}
    for s in index["slides"]:
        s["page"] = targets[s["index"] - 1]
        s["template"] = flat_name(by_no[s["index"]])
    with open(ip, "w", encoding="utf-8", newline="\n") as f:
        json.dump(index, f, ensure_ascii=False, indent=2)
        f.write("\n")


def check_leftovers(editing_dir, sflat, rows, targets):
    """重搭骨架后：上一次留下的多余页面文件、来源变了的 pages 页，逐个提示。"""
    want = {flat_name(targets[n - 1]): (flat_name(m), part) for n, m, part, _ in rows}
    pages = ",".join(map(str, targets))
    notes = []
    for p in sorted(glob.glob(os.path.join(sflat, "slide-*.xml"))):
        name = os.path.basename(p)
        if name not in want:
            notes.append("skeleton-flat/%s 是上一次骨架留下的，已作废（本次编辑页：%s）" % (name, pages))
    for p in sorted(glob.glob(os.path.join(editing_dir, "pages", "*.xml"))):
        name = os.path.basename(p)
        if name not in want:
            notes.append("pages/%s 不是本次的编辑页（本次编辑页：%s），用 rm 删掉这个文件" % (name, pages))
            continue
        try:
            root = ET.parse(p).getroot()
        except ET.ParseError:
            continue
        if (root.get("template"), root.get("source")) != want[name]:
            notes.append("pages/%s 的来源变了（现在是模板 %s），重新从 skeleton-flat/ 复制，原来的修改作废"
                         % (name, want[name][0]))
    return notes


def check_pages(pages, total):
    """pages：[(目标页, 来源页)]。返回错误列表。"""
    errors = []
    targets = [t for t, _ in pages]
    if any(t < 1 for t in targets):
        errors.append("目标页必须从 1 开始：%s" % ",".join(map(str, targets)))
    elif targets != sorted(set(targets)):
        errors.append("目标页必须按升序排列且不重复：%s" % ",".join(map(str, targets)))
    bad = sorted({m for _, m in pages if not 1 <= m <= total})
    if bad:
        errors.append("这些来源页不存在（模板共 %d 页）：%s" % (total, ",".join(map(str, bad))))
    return errors


def make_skeleton(template_dir, editing_dir, pages):
    """按 pages 从模板解析区 template_dir（内含 raw/）搭出骨架，写到 editing_dir，返回退出码。

    pages：每个编辑页的 (目标页, 来源页)，按目标页升序，如 [(1, 1), (2, 5), (4, 5), (7, 16)]。
    """
    template_dir = os.path.abspath(template_dir)
    editing_dir = os.path.abspath(editing_dir)
    raw = os.path.join(template_dir, "raw")
    skel = os.path.join(editing_dir, "skeleton")
    sflat = os.path.join(editing_dir, "skeleton-flat")
    if not os.path.isfile(os.path.join(raw, "ppt", "presentation.xml")):
        print("缺少 raw/（解压出的原件）：%s" % raw)
        return 1
    total = len(A.Build(None, raw).slide_list())
    errors = check_pages(pages, total)
    if errors:
        for e in errors:
            print("--pages 有误：" + e)
        return 1
    targets = [t for t, _ in pages]
    sources = [m for _, m in pages]

    tmp = tempfile.mkdtemp(prefix="remake_skel_")
    try:
        rows, removed = assemble(raw, os.path.join(tmp, "pkg"), sources)
        shutil.copytree(os.path.join(tmp, "pkg"), skel, dirs_exist_ok=True)
    except A.Unsupported as e:
        print("错误：" + str(e))
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    with contextlib.redirect_stdout(io.StringIO()):
        rc = F.flatten_pptx(skel, sflat, names=[flat_name(t) for t in targets])
    if rc != 0:
        print("骨架摊平失败：%s" % skel)
        return 1
    stamp_template(sflat, rows, targets)

    print("骨架 %d 个编辑页（模板共 %d 页）：" % (len(rows), total))
    for n, m, _, dup in rows:
        print("  目标页 %2d ← 模板 %s%s" % (targets[n - 1], flat_name(m), "（复制）" if dup else ""))
    if removed:
        print("删除的模板页 %d 个：%s" % (len(removed), ",".join(map(str, removed))))
    print("已生成 skeleton/ 和 skeleton-flat/（%s）" % "、".join(flat_name(t) for t in targets))
    for note in check_leftovers(editing_dir, sflat, rows, targets):
        print("提示：" + note)
    return 0
