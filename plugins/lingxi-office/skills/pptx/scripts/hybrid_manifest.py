#!/usr/bin/env python3
"""混合做同款：汇总编辑、生成两条路线的产物。

  make_hybrid_manifest(<D>)
  命令行入口：pptx_cli.py hybrid-manifest --ppt-dir <D>
      两条路线都完成后运行：核对产物是否齐全，写 <D>/hybrid-manifest.json（拼接依据）。
      其中 merge_layout 是 assemble 合并用的页序：T<n> = edit/build 第 n 页，G<m> = 第 m 个生成页。

读取的文件（相对 <D>）：
  template_analysis.md                       「页面类型」表
  page-plan.md                               目标页表，列：目标页 | 大纲 | 页面角色 | 路线 | 来源页 | 选择理由 | …
  template/flat/slide-NN.xml                 模板摊平结果，用于核对来源页页码
  template/style_extract/style_report.json   生成路线已提取样式的页
  edit/build-manifest.json                   编辑路线 apply-flat build 的页码对照
  gen/slide_NN.html                          生成路线的页面，NN = 目标页码

退出码：0 通过；1 有错误。
"""

import glob
import json
import os
import re

ROLES = ("封面", "目录", "章节", "内容", "总结", "结尾")
FUNCTIONAL = ("封面", "目录", "章节", "总结", "结尾")
ROUTES = {"编辑": "edit", "生成": "gen"}
PENDING = "pending"  # hybrid-manifest.json 的作废标记：本次核对还没通过


def html_name(page):
    return "slide_%02d.html" % page


# ── Markdown 表格 ─────────────────────────────────────────────────────────────


def md_tables(text):
    """按出现顺序返回文中所有表格：[(表头, [行, …]), …]，单元格已去空白。"""
    tables, cur = [], None
    for line in text.splitlines():
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|") and len(s) > 1):
            cur = None
            continue
        cells = [c.strip() for c in s[1:-1].split("|")]
        if cur is None:
            cur = (cells, [])
            tables.append(cur)
        elif all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        else:
            cur[1].append(cells)
    return tables


def find_table(text, *must):
    """找第一张表头同时包含 must 中各关键字的表。"""
    for header, rows in md_tables(text):
        if all(any(h.startswith(m) for h in header) for m in must):
            return header, rows
    return None, None


def col(header, prefix):
    for i, h in enumerate(header):
        if h.startswith(prefix):
            return i
    return None


def norm_role(cell):
    """「关键页：封面」「封面页」「封面」→「封面」；不认识返回 None。"""
    s = re.split(r"[：:]", cell)[-1].strip()
    if s.endswith("页"):
        s = s[:-1]
    return s if s in ROLES else None


def int_list(cell):
    return [int(x) for x in re.findall(r"\d+", cell)]


# ── 读取输入 ──────────────────────────────────────────────────────────────────


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def template_roles(ppt_dir, errors):
    """template_analysis.md「页面类型」表 → {模板页码: 角色}。"""
    path = os.path.join(ppt_dir, "template_analysis.md")
    if not os.path.isfile(path):
        errors.append("缺少 template_analysis.md，先完成第一步模板解构")
        return {}
    header, rows = find_table(read_text(path), "页面类型", "页码")
    if header is None:
        errors.append("template_analysis.md 里没有「页面类型 | 页码」表")
        return {}
    by_page = {}
    for r in rows:
        role = norm_role(r[0]) if r else None
        if role is None:
            errors.append("template_analysis.md 页面类型表：不认识的页面类型「%s」" % (r[0] if r else ""))
            continue
        for p in int_list(r[1] if len(r) > 1 else ""):
            if p in by_page and by_page[p] != role:
                errors.append("template_analysis.md 页面类型表：模板第 %d 页同时标成了%s页和%s页" % (p, by_page[p], role))
            by_page[p] = role
    return by_page


def template_count(ppt_dir, errors):
    files = glob.glob(os.path.join(ppt_dir, "template", "flat", "slide-*.xml"))
    if not files:
        errors.append("template/flat/ 下没有 slide-NN.xml，先完成第一步的解压与摊平")
    return len(files)


def extracted_pages(ppt_dir):
    """style_report.json 里提取过的模板页码；没有报告返回 None。"""
    path = os.path.join(ppt_dir, "template", "style_extract", "style_report.json")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        return {p["slide"] for p in json.load(f).get("pages", [])}


def read_plan(ppt_dir, errors):
    """page-plan.md 目标页表 → [{page, role, route, source, reason}, …]。"""
    path = os.path.join(ppt_dir, "page-plan.md")
    if not os.path.isfile(path):
        errors.append("缺少 page-plan.md，先完成第三步配对规划")
        return []
    header, rows = find_table(read_text(path), "目标页", "路线")
    if header is None:
        errors.append("page-plan.md 里没有含「目标页」「路线」列的目标页表")
        return []
    idx = {k: col(header, k) for k in ("目标页", "页面角色", "路线", "来源页", "选择理由")}
    missing = [k for k, v in idx.items() if v is None]
    if missing:
        errors.append("page-plan.md 目标页表缺少列：%s" % "、".join(missing))
        return []

    def cell(r, k):
        i = idx[k]
        return r[i] if i < len(r) else ""

    plan = []
    for r in rows:
        page = int_list(cell(r, "目标页"))
        if len(page) != 1:
            errors.append("page-plan.md：目标页「%s」不是单个页码" % cell(r, "目标页"))
            continue
        page = page[0]
        role = norm_role(cell(r, "页面角色"))
        if role is None:
            errors.append("目标页 %d：页面角色「%s」只能是 %s 之一" % (page, cell(r, "页面角色"), "/".join(ROLES)))
        route = ROUTES.get(cell(r, "路线").strip())
        if route is None:
            errors.append("目标页 %d：路线「%s」只能写「编辑」或「生成」" % (page, cell(r, "路线")))
        source = int_list(cell(r, "来源页"))
        if len(source) != 1:
            errors.append("目标页 %d：来源页「%s」必须是单个模板页码" % (page, cell(r, "来源页")))
            source = [None]
        reason = cell(r, "选择理由").strip()
        if not reason or reason in ("-", "—", "无"):
            errors.append("目标页 %d：选择理由不能为空" % page)
        plan.append({"page": page, "role": role, "route": route, "source": source[0], "reason": reason})
    if not plan and not errors:
        errors.append("page-plan.md 目标页表是空的")
    return plan


# ── 规划读取与最终校验 ────────────────────────────────────────────────────────


def check_plan(ppt_dir):
    """读并校验规划，返回 (plan, errors)。"""
    errors = []
    by_page = template_roles(ppt_dir, errors)
    total = template_count(ppt_dir, errors)
    plan = read_plan(ppt_dir, errors)
    extracted = extracted_pages(ppt_dir)
    has_role = {role: sorted(p for p, r in by_page.items() if r == role) for role in ROLES}

    pages = [row["page"] for row in plan]
    if pages and pages != list(range(1, len(pages) + 1)):
        errors.append("目标页必须从 1 开始连续编号、按顺序排列，现在是 %s" % ",".join(map(str, pages)))

    for row in plan:
        page, role, route, src = row["page"], row["role"], row["route"], row["source"]
        if role is None or route is None or src is None:
            continue
        if total and not 1 <= src <= total:
            errors.append("目标页 %d：来源页 %d 超出模板页数 %d" % (page, src, total))
            continue
        src_role = by_page.get(src)
        same = has_role[role]
        if route == "edit":
            if role in FUNCTIONAL and not same:
                errors.append("目标页 %d：模板没有%s页，功能页没有同角色来源时走生成" % (page, role))
            elif src_role is None:
                errors.append("目标页 %d：来源页 %d 不在 template_analysis.md 的页面类型表里" % (page, src))
            elif src_role != role:
                errors.append("目标页 %d（%s）：编辑路线只能整页继承同角色页，来源页 %d 是%s页" % (page, role, src, src_role))
        else:
            if role in FUNCTIONAL and same:
                errors.append("目标页 %d：模板有%s页（第 %s 页），功能页必须走编辑"
                              % (page, role, ",".join(map(str, same))))
            if role == "内容" and src_role != "内容":
                errors.append("目标页 %d：外壳参考页 %d 必须是模板内容页" % (page, src))
            if extracted is None:
                errors.append("缺少 template/style_extract/style_report.json，先完成第一步的样式提取")
            elif src not in extracted:
                errors.append("目标页 %d：外壳参考页 %d 没有提取样式，已提取的页：%s"
                              % (page, src, ",".join(map(str, sorted(extracted))) or "无"))
    return plan, errors


def print_errors(errors):
    print("错误（%d 处）：" % len(errors))
    for e in dict.fromkeys(errors):
        print("  - " + e)


# ── 产物汇总 ──────────────────────────────────────────────────────────────────


def cmd_manifest(ppt_dir):
    # 先作废上一次的清单：本次不通过时 assemble 不会拿旧清单去合并。
    # 平台（桌面端）禁止脚本删除文件，所以不删，覆盖成 pending
    out = os.path.join(ppt_dir, "hybrid-manifest.json")
    if os.path.isfile(out):
        with open(out, "w", encoding="utf-8") as f:
            json.dump({"status": PENDING}, f)
    plan, errors = check_plan(ppt_dir)
    if errors:
        print_errors(errors)
        print("\n规划本身不通过，先修 page-plan.md")
        return 1
    edit = [r for r in plan if r["route"] == "edit"]
    gen = [r for r in plan if r["route"] == "gen"]

    # 编辑路线：build-manifest 按目标页码和 page-plan 的编辑页逐页对应，来源页对得上
    by_target = {}
    if edit:
        path = os.path.join(ppt_dir, "edit", "build-manifest.json")
        if not os.path.isfile(path):
            errors.append("缺少 edit/build-manifest.json，编辑路线还没有成功 build")
        else:
            with open(path, encoding="utf-8") as f:
                bm = json.load(f)
            build_rows = bm.get("slides", [])
            if bm.get("status") != "ok":
                errors.append("edit/build-manifest.json 状态不是 ok，重新执行 apply-flat build")
            elif any("target" not in b for b in build_rows):
                errors.append("edit/build-manifest.json 是旧版骨架 build 的（没有目标页码）：按 page-plan 重跑 make-skeleton 和 apply-flat build")
            else:
                by_target = {b["target"]: b for b in build_rows}
                plan_edit = {r["page"] for r in edit}
                for r in edit:
                    want = "slide-%02d.xml" % r["source"]
                    b = by_target.get(r["page"])
                    if b is None:
                        errors.append("目标页 %d：编辑路线 build 里没有这一页；make-skeleton 的 --pages 补上 %d:%d，重跑 make-skeleton 和 build"
                                      % (r["page"], r["page"], r["source"]))
                    elif b.get("template") != want:
                        errors.append("目标页 %d：build 来自模板 %s，page-plan 写的是 %s；改正 --pages 后重跑 make-skeleton 和 build"
                                      % (r["page"], b.get("template"), want))
                for t in sorted(set(by_target) - plan_edit):
                    errors.append("目标页 %d：编辑路线 build 里有这一页，但 page-plan 里它不是编辑页；--pages 去掉它，重跑 make-skeleton 和 build" % t)

    # 生成路线：每个生成页都有 HTML；gen-part 导出全部 slide_*.html，多出来的会错开 gen_part 的页序
    gen_dir = os.path.join(ppt_dir, "gen")
    if gen:
        if not os.path.isfile(os.path.join(gen_dir, "design.css")):
            errors.append("缺少 gen/design.css")
        for r in gen:
            if not os.path.isfile(os.path.join(gen_dir, html_name(r["page"]))):
                errors.append("目标页 %d：缺少 gen/%s" % (r["page"], html_name(r["page"])))
    want_html = {html_name(r["page"]) for r in gen}
    for p in sorted(glob.glob(os.path.join(gen_dir, "slide_*.html"))):
        if os.path.basename(p) not in want_html:
            errors.append("gen/%s 不是生成页，用 rm 删掉这个文件，再按生成路线第五步重新导出" % os.path.basename(p))

    if errors:
        print_errors(errors)
        return 1

    slides, layout = [], []
    for r in plan:
        item = {"page": r["page"], "role": r["role"], "route": r["route"]}
        if r["route"] == "edit":
            b = by_target[r["page"]]
            item.update({"build_index": b["page"], "build_part": b.get("part"), "template_page": r["source"]})
            layout.append("T%d" % b["page"])
        else:
            k = gen.index(r) + 1
            item.update({"gen_index": k, "html": "gen/" + html_name(r["page"]), "shell_ref": r["source"]})
            layout.append("G%d" % k)
        slides.append(item)
    manifest = {
        "status": "ok",
        "pages": len(plan),
        "merge_layout": ",".join(layout),
        "edit": {"build_dir": "edit/build", "count": len(edit)},
        "gen": {"dir": "gen", "css": "gen/design.css", "count": len(gen)},
        "slides": slides,
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print("\n已写入 hybrid-manifest.json：共 %d 页，编辑 %d 页，生成 %d 页" % (len(plan), len(edit), len(gen)))
    for s in slides:
        where = ("edit/build 第 %d 页（%s）" % (s["build_index"], s["build_part"])
                 if s["route"] == "edit" else "%s（第 %d 个生成页）" % (s["html"], s["gen_index"]))
        print("  第 %2d 页  %-2s  %s  %s" % (s["page"], "编辑" if s["route"] == "edit" else "生成", s["role"], where))
    print("合并页序：%s" % manifest["merge_layout"])
    return 0


def make_hybrid_manifest(ppt_dir):
    """核对任务工作目录 ppt_dir 里两条路线的产物，写 hybrid-manifest.json。返回退出码。"""
    if not os.path.isdir(ppt_dir):
        print("目录不存在：%s" % ppt_dir)
        return 1
    return cmd_manifest(ppt_dir)
