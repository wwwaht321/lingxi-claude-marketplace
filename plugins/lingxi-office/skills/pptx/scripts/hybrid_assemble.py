#!/usr/bin/env python3
"""混合做同款：生成路线导出 gen_part.pptx；按 hybrid-manifest.json 把两条路线的 PPTX 合成一份成品。

  make_gen_part(<D>)
  命令行入口：pptx_cli.py gen-part --ppt-dir <D>
      生成路线最后一步：gen/slide_*.html 按文件名（即目标页码）顺序转换 → gen/gen_part.pptx，
      输出画布按模板尺寸。

  assemble_pptx(<D>, <out.pptx>)
  命令行入口：pptx_cli.py assemble --ppt-dir <D> -o <out.pptx>
      先跑 hybrid-manifest 通过后再运行。按 merge_layout 合并
      （T<n> = edit/edit_part.pptx 第 n 页，G<m> = gen/gen_part.pptx 第 m 页）并校验。
      只有一条路线时，直接把那一份拷贝为成品。

读取的文件（相对 <D>）：
  hybrid-manifest.json        hybrid-manifest 的输出
  page-plan.md                只看修改时间：比清单新说明规划改过，需要重跑 hybrid-manifest
  template/raw/ppt/presentation.xml  模板画布尺寸，生成页按它转换
  edit/build-manifest.json    只看修改时间：比清单新说明重新 build 过，需要重跑 hybrid-manifest
  edit/edit_part.pptx         编辑路线的产物
  gen/slide_NN.html           生成页
  gen/gen_part.pptx           生成路线的产物

退出码：0 成功；1 有错误。
"""

import glob
import json
import os
import shutil
import sys

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

from pptx_merge import MergeOptions, Package, PresentationXML, merge, resolve_slide_order, validate  # noqa: E402

EDIT_PART = os.path.join("edit", "edit_part.pptx")
GEN_PART = os.path.join("gen", "gen_part.pptx")


class AssembleError(Exception):
    pass


def slide_count(path):
    return len(resolve_slide_order(Package.load(path)))


def slide_size(path):
    return PresentationXML(Package.load(path).parts["ppt/presentation.xml"]).sld_size()


EMU_PER_INCH = 914400


def template_size(ppt_dir):
    """模板画布尺寸（EMU），取自 template/raw/ppt/presentation.xml。"""
    path = os.path.join(ppt_dir, "template", "raw", "ppt", "presentation.xml")
    if not os.path.isfile(path):
        raise AssembleError("缺少 template/raw/ppt/presentation.xml，先完成第一步的解压与摊平")
    with open(path, "rb") as f:
        size = PresentationXML(f.read()).sld_size()
    if not all(size):
        raise AssembleError("template/raw/ppt/presentation.xml 里读不到画布尺寸 <p:sldSz>")
    return size


SIZE_TOLERANCE = 0.01  # 宽、高相对差都在 1% 以内视为同一画布（转换服务会把 13.333 英寸写成 13.33）


def ratio_name(size):
    w, h = size
    if not h:
        return "未知比例"
    for name, r in (("16:9", 16 / 9), ("16:10", 16 / 10), ("4:3", 4 / 3)):
        if abs(w / h - r) / r <= SIZE_TOLERANCE:
            return name
    return "宽高比 %.2f" % (w / h)


def same_canvas(a, b):
    """两个画布尺寸（EMU）的宽、高相对差都在容差内。"""
    return all(a) and all(b) and all(abs(x - y) / x <= SIZE_TOLERANCE for x, y in zip(a, b))


def check_canvas(es, gs):
    """编辑页、生成页画布在容差内一致时返回相差的 EMU 描述，超出容差时报错。"""
    if es == gs:
        return None
    if same_canvas(es, gs):
        return "生成页画布 %dx%d 与编辑页 %dx%d 相差不到 1%%，按编辑页尺寸合并" % (gs + es)
    if all(es) and all(gs) and ratio_name(es) == ratio_name(gs):
        raise AssembleError(
            "生成页画布 %dx%d 与编辑页 %dx%d 比例相同、尺寸不同：转换服务没有按模板尺寸输出"
            "（服务端可能还不支持 _slide_width/_slide_height）。停止合并，告知用户" % (gs + es))
    raise AssembleError(
        "画布比例不一致：编辑页 %s（%dx%d EMU），生成页 %s（%dx%d EMU）。合并不会缩放内容，"
        "停止合并，告知用户模板画布比例与生成页不一致" % ((ratio_name(es),) + es + (ratio_name(gs),) + gs))


def load_manifest(ppt_dir):
    path = os.path.join(ppt_dir, "hybrid-manifest.json")
    if not os.path.isfile(path):
        raise AssembleError("缺少 hybrid-manifest.json，先运行 hybrid-manifest 并通过")
    stamp = os.path.getmtime(path)
    for rel in ("page-plan.md", os.path.join("edit", "build-manifest.json")):
        p = os.path.join(ppt_dir, rel)
        if os.path.isfile(p) and os.path.getmtime(p) > stamp:
            raise AssembleError("%s 在 hybrid-manifest.json 之后改过，先重跑 hybrid-manifest" % rel.replace(os.sep, "/"))
    with open(path, encoding="utf-8") as f:
        manifest = json.load(f)
    # hybrid-manifest 开始核对时把旧清单覆盖成 pending，通过后才写入完整清单
    if manifest.get("status") == "pending":
        raise AssembleError("hybrid-manifest.json 上一次核对没有通过，先修好并重跑 hybrid-manifest")
    return manifest


# ── 生成路线：导出 gen_part.pptx ──────────────────────────────────────────────


def build_gen_part(ppt_dir):
    """gen/slide_*.html 按文件名顺序转换为 gen/gen_part.pptx，画布按模板尺寸。"""
    from transcoder_api import html_to_pptx

    htmls = sorted(glob.glob(os.path.join(ppt_dir, "gen", "slide_*.html")))
    if not htmls:
        raise AssembleError("gen/ 下没有 slide_*.html，先完成生成页")
    size = template_size(ppt_dir)
    out = os.path.join(ppt_dir, GEN_PART)
    print("转换 %d 个生成页 → %s" % (len(htmls), GEN_PART.replace(os.sep, "/")))
    result = html_to_pptx(htmls, output_path=out, slide_size=(size[0] / EMU_PER_INCH, size[1] / EMU_PER_INCH))
    if not result.get("success"):
        raise AssembleError("生成页转换失败：%s" % json.dumps(result, ensure_ascii=False))
    n = slide_count(out)
    if n != len(htmls):
        raise AssembleError("gen_part.pptx 有 %d 页，生成页有 %d 页" % (n, len(htmls)))
    print("已导出 %s：%s" % (GEN_PART.replace(os.sep, "/"), "、".join(os.path.basename(p) for p in htmls)))
    return 0


# ── 合并：读取两条路线的产物 ──────────────────────────────────────────────────


def load_part(ppt_dir, rel, count, hint):
    """检查路线产物存在且页数与清单一致，返回绝对路径；hint 是对应路线的补救步骤。"""
    path = os.path.join(ppt_dir, rel)
    name = rel.replace(os.sep, "/")
    if not os.path.isfile(path):
        raise AssembleError("缺少 %s，%s" % (name, hint))
    n = slide_count(path)
    if n != count:
        raise AssembleError("%s 有 %d 页，清单里有 %d 页；%s" % (name, n, count, hint))
    return path


# ── 合并 ──────────────────────────────────────────────────────────────────────


def check_validate(out):
    rep = validate(Package.load(out))
    for w in rep.warnings:
        print("警告：" + w)
    if not rep.ok:
        raise AssembleError("成品校验发现 %d 个问题：\n  - %s" % (len(rep.errors), "\n  - ".join(rep.errors)))


def assemble(ppt_dir, out):
    manifest = load_manifest(ppt_dir)
    slides = manifest.get("slides", [])
    edit = [s for s in slides if s["route"] == "edit"]
    gen = [s for s in slides if s["route"] == "gen"]
    if not slides:
        raise AssembleError("hybrid-manifest.json 里没有页面")

    edit_part = load_part(ppt_dir, EDIT_PART, len(edit), "按编辑路线第五步重新打包") if edit else None
    gen_part = load_part(ppt_dir, GEN_PART, len(gen), "按生成路线第五步重新导出") if gen else None

    out_dir = os.path.dirname(os.path.abspath(out))
    os.makedirs(out_dir, exist_ok=True)
    if edit_part and gen_part:
        canvas_note = check_canvas(slide_size(edit_part), slide_size(gen_part))
        if canvas_note:
            print(canvas_note)
        result = merge(edit_part, gen_part, out, MergeOptions(layout=manifest["merge_layout"]))
        for w in result.warnings:
            # 容差内的尺寸差已在上面说明，merge 的同类警告不再重复
            if not (canvas_note and w.startswith("画布尺寸不一致")):
                print("警告：" + w)
    else:
        shutil.copyfile(edit_part or gen_part, out)

    check_validate(out)

    print("\n成品：%s（共 %d 页，编辑 %d 页，生成 %d 页）" % (out, slide_count(out), len(edit), len(gen)))
    if edit_part and gen_part:
        print("合并页序：%s" % manifest["merge_layout"])
        for s, line in zip(slides, result.order):
            print("  %s  ← 目标页 %d %s" % (line, s["page"], "编辑" if s["route"] == "edit" else "生成"))
    return 0


def assemble_pptx(ppt_dir, output):
    """按 hybrid-manifest.json 合并编辑页与生成页，成品写到 output。返回退出码。"""
    if not os.path.isdir(ppt_dir):
        print("目录不存在：%s" % ppt_dir)
        return 1
    try:
        return assemble(ppt_dir, output)
    except AssembleError as e:
        print("错误：%s" % e)
        return 1


def make_gen_part(ppt_dir):
    """生成路线导出 gen/gen_part.pptx。返回退出码。"""
    if not os.path.isdir(ppt_dir):
        print("目录不存在：%s" % ppt_dir)
        return 1
    try:
        return build_gen_part(ppt_dir)
    except AssembleError as e:
        print("错误：%s" % e)
        return 1
