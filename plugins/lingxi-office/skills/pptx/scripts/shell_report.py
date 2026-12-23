#!/usr/bin/env python3
"""跨页重复检测：找出模板里在多页同一位置反复出现的元素，作为"共享元素"的候选。

背景、Logo、品牌字样、固定装饰这些共享元素，特征都是多页原样重复出现。
截图能看出它们的视觉角色，这份报告给出精确的位置和每页的元素 id，两条证据互相印证。

判断口径：位置尺寸、外观、文字都相同 → 同一个元素。不看 id（同一个 Logo 在每页的 id 都不一样），
也不看文字颜色（深色页和浅色页上的同一个 Logo 常常一白一黑）。
组合按一个整体比较（Logo 常常是十几块拼成的组合）。
带文字的重复元素也列出，但标为"须截图确认"：它可能是品牌字样，也可能是"单击此处添加标题"
这类待替换的占位符。

用法：
  shell_report(<flat_dir>, <out.json>, pages=[3, 4, 5, 8], min_pages=None)
  命令行入口：pptx_cli.py shell-report <flat_dir> -o <out.json> [--pages 3,4,5,8] [--min-pages N]

pages 只在这些页里检测（页码即 slide-NN.xml 的 NN），用于看完截图、确定哪些是内容页之后。
min_pages 缺省为"一半以上"：检测 N 页时取 N // 2 + 1（2 页时为 2）。少于 2 页时不做检测。
"""

import collections
import glob
import json
import os
import re
import xml.etree.ElementTree as ET

ELS = ("shape", "line", "img", "embed", "chart", "table", "object")


def r1(v):
    try:
        return round(float(v))
    except (TypeError, ValueError):
        return None


def text_of(e):
    return "".join(s.text or "" for s in e.iter("span")).strip()


def look_of(e):
    """外观签名：不含文字和位置。"""
    fill = e.find("fill")
    border = e.find("border")
    return (
        e.tag,
        e.get("type"),
        e.get("src"),
        e.get("geom"),
        tuple(sorted(fill.attrib.items())) if fill is not None else None,
        tuple(sorted(border.attrib.items())) if border is not None else None,
    )


def box_of(e):
    if e.tag == "line":
        return (r1(e.get("startX")), r1(e.get("startY")), r1(e.get("endX")), r1(e.get("endY")))
    return (r1(e.get("x")), r1(e.get("y")), r1(e.get("w")), r1(e.get("h")))


def units(slide):
    """一页拆成比较单位：不在组合里的元素各算一个；每个最外层组合整体算一个。"""
    groups = {g.get("id"): g for g in (slide.find("groups") if slide.find("groups") is not None else [])}

    def top(gid):
        while groups.get(gid) is not None and groups[gid].get("parent"):
            gid = groups[gid].get("parent")
        return gid

    members = collections.defaultdict(list)
    out = []
    for e in slide:
        if e.tag not in ELS:
            continue
        if e.get("group"):
            members[top(e.get("group"))].append(e)
        else:
            out.append({"ids": [e.get("id")], "box": box_of(e), "look": look_of(e),
                        "text": text_of(e), "tag": e.tag, "group": None})
    for gid, els in members.items():
        g = groups.get(gid)
        box = box_of(g) if g is not None else None
        # 签名里有 None 和元组混排，按 repr 排序才不会比较出错
        out.append({"ids": [e.get("id") for e in els], "box": box,
                    "look": ("group", len(els), tuple(sorted((look_of(e) for e in els), key=repr))),
                    "text": "".join(text_of(e) for e in els), "tag": "group", "group": gid})
    return out


def hint(u, width, height):
    if u["text"]:
        return "带文字：Logo/品牌字样，也可能是占位符或标题，须截图确认"
    x, y, w, h = u["box"] if u["tag"] != "line" and u["box"] and None not in u["box"] else (None,) * 4
    if x is None:
        return "线条/装饰"
    area = (w * h) / (width * height) if width and height else 0
    if area >= 0.6:
        return "背景级（铺满大部分画布）"
    near_edge = (x <= width * 0.12 or y <= height * 0.12 or
                 x + w >= width * 0.88 or y + h >= height * 0.88)
    if w <= width * 0.2 and h <= height * 0.2 and near_edge:
        return "角标/Logo 候选（小、贴边）"
    return "固定装饰"


def page_no(name):
    return int(re.search(r"(\d+)", name).group(1))


def fmt_ids(x):
    if x["group"]:
        return "组合 %s（%s）" % (x["group"], "、".join(x["ids"]))
    return "、".join(x["ids"])


def shell_report(flat_dir, out, pages=None, min_pages=None):
    """检测 flat_dir 里的跨页重复元素，报告写到 out，返回退出码。

    pages：只在这些页里检测（页码即 slide-NN.xml 的 NN），缺省全部；
    min_pages：至少在几页出现才算重复，缺省为检测页数的一半以上（N // 2 + 1）。
    """
    files = sorted(glob.glob(os.path.join(flat_dir, "slide-*.xml")))
    if not files:
        print("%s 里没有 slide-*.xml" % flat_dir)
        return 1
    if pages:
        wanted = set(pages)
        have = {page_no(os.path.basename(f)) for f in files}
        unknown = sorted(wanted - have)
        if unknown:
            print("--pages 里这些页不存在：%s" % ",".join(map(str, unknown)))
            return 1
        files = [f for f in files if page_no(os.path.basename(f)) in wanted]
    pages = [(os.path.basename(f), ET.parse(f).getroot()) for f in files]
    width = float(pages[0][1].get("width") or 960)
    height = float(pages[0][1].get("height") or 540)
    all_names = [n for n, _ in pages]
    nums = lambda names: ",".join(str(page_no(n)) for n in names)
    # 缺省门槛对齐文档的记入规则"出现在一半以上的页"
    min_pages = min_pages if min_pages is not None else len(pages) // 2 + 1

    ident = collections.defaultdict(list)   # 同位置、同外观、同文字
    bgs = collections.defaultdict(list)
    for name, root in pages:
        bg = root.find("background")
        bgs[ET.tostring(bg.find("fill"), encoding="unicode").strip() if bg is not None and bg.find("fill") is not None else "（无背景）"].append(name)
        for u in units(root):
            ident[(u["tag"], u["box"], u["look"], u["text"])].append((name, u))

    repeated = []
    for key, occ in (ident.items() if len(pages) >= 2 else ()):
        names = sorted({n for n, _ in occ})
        if len(names) < min_pages:
            continue
        u = occ[0][1]
        repeated.append({"hint": hint(u, width, height), "tag": u["tag"], "box": u["box"],
                         "text": u["text"][:40], "has_text": bool(u["text"]),
                         "pages": names, "missing": [n for n in all_names if n not in names],
                         "ids": {n: {"group": x["group"], "ids": x["ids"]} for n, x in occ}})
    repeated.sort(key=lambda r: -len(r["pages"]))

    report = {
        "pages": all_names, "canvas": [width, height],
        "min_pages": min_pages if len(pages) >= 2 else None,
        "background": [{"fill": k, "pages": v} for k, v in sorted(bgs.items(), key=lambda kv: -len(kv[1]))],
        "repeated": repeated,
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("检测 %d 页：%s；画布 %gx%g" % (len(pages), nums(all_names), width, height))
    if len(pages) < 2:
        print("只有 1 页，无法跨页比较，未做重复检测；共享元素按截图判断。")
        print("完整结果：%s" % out)
        return 0
    for b in report["background"]:
        print("背景：%s  → %s" % (" ".join(b["fill"].split())[:90], nums(b["pages"])))
    print("门槛：至少出现在 %d/%d 页" % (min_pages, len(pages)))
    print("跨页重复 %d 项（按出现页数排序，前 20 项）：" % len(repeated))
    for i, r in enumerate(repeated[:20], 1):
        print("[%d] %d/%d 页  %-6s box=%s  %s%s" % (
            i, len(r["pages"]), len(pages), r["tag"], r["box"], r["hint"],
            ("  「%s」" % r["text"]) if r["text"] else ""))
        print("    出现：%s%s" % (nums(r["pages"]), ("   没有：%s" % nums(r["missing"])) if r["missing"] else ""))
        print("    各页 id：%s" % "；".join("%s %s" % (n[:-4], fmt_ids(x)) for n, x in sorted(r["ids"].items())))
    print("完整结果：%s" % out)
    return 0
