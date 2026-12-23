#!/usr/bin/env python3
"""
PPTX CLI — 统一 PPTX 操作入口。

用法：
    # ── 查询 ──
    pptx_cli.py query        <pptx> [--slide N] [--include summary,texts,layouts,images,tables,charts]
    pptx_cli.py query-shape  <pptx> --slide N --shape-id N [--include text,style,layout]

    # ── 编辑 ──
    pptx_cli.py edit-text      <pptx> --slide N --shape-id N --operations '<json>'
    pptx_cli.py copy-shape     <pptx> --slide N --src-shape-id N [--left-cm X] [--top-cm Y] [--width-cm W] [--height-cm H]
    pptx_cli.py delete-shape   <pptx> --slide N --shape-id N
    pptx_cli.py move-shape     <pptx> --slide N --shape-id N [--left-cm X] [--top-cm Y] [--width-cm W] [--height-cm H]
    pptx_cli.py resize-shape   <pptx> --slide N --shape-id N [--width-cm W] [--height-cm H]
    pptx_cli.py slide-organize <pptx> --operations '<json>'
    pptx_cli.py export-image   <pptx> --slide N --shape-id N -o <output>
    pptx_cli.py replace-image  <pptx> --slide N --shape-id N --image <path>
    pptx_cli.py get-fonts      [--category chinese|latin] [--keyword ...]

    # ── 生成（通过服务端 API）──
    pptx_cli.py check-layout <html> [<html> ...] [--mode static|browser|full]
    pptx_cli.py html-to-pptx <html> [<html> ...] -o <output.pptx>
    pptx_cli.py screenshot   <html> [<html> ...] [-o <output_dir>] [--no-guide]
                               [--viewport-width W] [--viewport-height H]
                               [--load-timeout S] [--visual-ready-timeout S]
    pptx_cli.py check-visual <html> [<html> ...] [-o <output_dir>]

    # ── 内置模板 ──
    pptx_cli.py list-templates
    pptx_cli.py fetch-builtin-template <template_id> -o <dir>

    # ── 个人模板 ──
    pptx_cli.py list-user-templates
    pptx_cli.py fetch-template <theme_id> -o <dir>

    # ── 图片处理 ──
    pptx_cli.py image-grid <images...> -o <output> [--gap G] [--background-color COLOR]

    # ── 模板编辑工作流 ──
    pptx_cli.py export-screenshots <pptx> -o <output_dir> [--dpi 96|150|300]
    pptx_cli.py flatten <pptx|raw_dir> --template-dir <dir>
    pptx_cli.py shell-report <flat_dir> -o <report.json> [--pages 1,2,3] [--min-pages N]
    pptx_cli.py make-skeleton --template-dir <dir> --edit-dir <dir> --pages 1:1,2:5,4:5,7:27
    pptx_cli.py apply-flat build --edit-dir <dir>
    pptx_cli.py pack <build_dir> -o <output.pptx>

    # ── 生成流程：个人模板封面预览 ──
    pptx_cli.py cover-prepare --ppt-dir <dir>
    pptx_cli.py cover-build   --ppt-dir <dir>
    pptx_cli.py cover-screenshots --ppt-dir <dir>

    # ── 混合做同款 ──
    pptx_cli.py extract-style <pptx|raw_dir> -o <output_dir> --slides 3,5,9
    pptx_cli.py gen-part --ppt-dir <dir>
    pptx_cli.py hybrid-manifest --ppt-dir <dir>
    pptx_cli.py assemble --ppt-dir <dir> -o <output.pptx>
    pptx_cli.py stage plan|gen [--skill template_ppt|gen_ppt_plan|gen_ppt_build]

    # ── 异步任务管理 ──
    pptx_cli.py cancel-task <task_id>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).parent

# skill 耗时阶段，按执行顺序排列，须与宿主 skilldirective 的 _skillStages 一致。
# 生成流程在用户选方案处断轮，规划与实现各计一个 skill。
_SKILL_STAGES = {
    "template_ppt": ["plan", "edit", "gen", "assemble"],
    "gen_ppt_plan": ["plan"],
    "gen_ppt_build": ["gen"],
}
# 仅用流程专属命令标记阶段，避免其他 PPTX 流程被误计。
# template_ppt 的 plan 起点由 template_ppt.md 第一步显式执行 `stage plan` 标记
_SKILL_STAGE_STARTS = {
    "make-skeleton": ("template_ppt", "edit"),
    "hybrid-manifest": ("template_ppt", "assemble"),
}
# 命令成功即 skill 完成
_SKILL_ENDS = {
    "assemble": "template_ppt",
    "screenshot": "gen_ppt_plan",
    "html-to-pptx": "gen_ppt_build",
}


def _insert_scripts():
    if str(_SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS_DIR))


def _emit_metric(payload: dict) -> None:
    """刷新 stdout 后上报指标，保持输出顺序。"""
    from skill_directive import emit

    try:
        sys.stdout.flush()
    except OSError:
        pass
    emit("metric", payload)


def _report_metric(kind: str, **fields) -> dict:
    """向宿主上报耗时事件，ts 为毫秒时间戳；返回上报内容，供结束时补发。"""
    payload = {"kind": kind, "ts": int(time.time() * 1000), **fields}
    _emit_metric(payload)
    return payload


def _report_stage(skill: str, stage: str) -> dict:
    return _report_metric("stage", skill=skill, stage=stage, seq=_SKILL_STAGES[skill].index(stage) + 1)


def _exit_on_error(rc: int) -> None:
    """做同款脚本的入口函数返回退出码，非 0 时以该码退出。"""
    if rc:
        sys.exit(rc)


def _page_list(spec: str) -> list[int]:
    """argparse 类型："1,5,5,16" → [1, 5, 5, 16]，保留顺序和重复。"""
    try:
        pages = [int(p) for p in spec.split(",") if p.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError("页码用逗号分隔，如 1,5,5,16")
    if not pages:
        raise argparse.ArgumentTypeError("至少要列出一页")
    return pages


def _page_pairs(spec: str) -> list[tuple[int, int]]:
    """argparse 类型："1:1,2:2,4:6" → [(1, 1), (2, 2), (4, 6)]，即 [(目标页, 来源页)]。"""
    pairs = []
    for item in spec.split(","):
        if not item.strip():
            continue
        parts = item.split(":")
        try:
            if len(parts) != 2:
                raise ValueError
            pairs.append((int(parts[0]), int(parts[1])))
        except ValueError:
            raise argparse.ArgumentTypeError(
                "「%s」格式不对：每项写成 目标页:来源页，逗号分隔，如 1:1,2:2,4:6" % item.strip())
    if not pairs:
        raise argparse.ArgumentTypeError("至少要列出一页")
    return pairs


def _load_prs(path: str):
    _insert_scripts()
    from pptx import Presentation
    return Presentation(path)


def _get_slide(prs, slide_1based: int):
    """根据 1-based 页码获取 slide，并做越界检查。"""
    slides = list(prs.slides)
    idx = slide_1based - 1
    if idx < 0 or idx >= len(slides):
        print(f"[ERROR] 幻灯片编号超出范围（共 {len(slides)} 页）", file=sys.stderr)
        sys.exit(1)
    return slides[idx], idx


# ═══════════════════════════════════════════════════════════════════════════════
# 查询命令
# ═══════════════════════════════════════════════════════════════════════════════

def cmd_query(args: argparse.Namespace) -> None:
    _insert_scripts()
    from pptx import Presentation
    from analyze_pptx import query_slide

    prs = Presentation(args.pptx)
    include = [s.strip() for s in args.include.split(",")]

    slides = list(prs.slides)
    if args.slide is not None:
        idx = args.slide - 1
        if idx < 0 or idx >= len(slides):
            print(f"[ERROR] 幻灯片编号超出范围（共 {len(slides)} 页）", file=sys.stderr)
            sys.exit(1)
        slide_indices = [idx]
    else:
        slide_indices = list(range(len(slides)))

    result = {}
    for i in slide_indices:
        result[f"slide_{i + 1}"] = query_slide(slides[i], include)

    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_query_shape(args: argparse.Namespace) -> None:
    _insert_scripts()
    from analyze_pptx import query_shape

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    include = [s.strip() for s in args.include.split(",")]
    try:
        result = query_shape(slide, args.shape_id, include)
    except LookupError as e:
        print(f"[ERROR] shape_id={args.shape_id} 在第 {args.slide} 页中不存在", file=sys.stderr)
        sys.exit(1)
    except ValueError as e:
        print(f"[ERROR] {e}", file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


# ═══════════════════════════════════════════════════════════════════════════════
# 编辑命令
# ═══════════════════════════════════════════════════════════════════════════════

def cmd_edit_text(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import edit_text

    prs = _load_prs(args.pptx)
    _, slide_idx = _get_slide(prs, args.slide)
    operations = json.loads(args.operations)
    result = edit_text(prs, slide_idx, shape_id=args.shape_id, operations=operations)
    if result.get("success"):
        prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_copy_shape(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import copy_shape

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    new_id = copy_shape(
        slide,
        src_shape_id=args.src_shape_id,
        left_cm=args.left_cm,
        top_cm=args.top_cm,
        width_cm=args.width_cm,
        height_cm=args.height_cm,
    )
    prs.save(args.pptx)
    print(json.dumps({"success": True, "new_shape_id": new_id}, ensure_ascii=False, indent=2))


def cmd_delete_shape(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import delete_shape

    prs = _load_prs(args.pptx)
    _, slide_idx = _get_slide(prs, args.slide)
    result = delete_shape(prs, slide_idx, shape_id=args.shape_id)
    if result.get("success"):
        prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_move_shape(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import move_shape

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    result = move_shape(
        slide,
        shape_id=args.shape_id,
        left_cm=args.left_cm,
        top_cm=args.top_cm,
        width_cm=args.width_cm,
        height_cm=args.height_cm,
    )
    if result.get("success"):
        prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_resize_shape(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import resize_shape

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    result = resize_shape(
        slide,
        shape_id=args.shape_id,
        width_cm=args.width_cm,
        height_cm=args.height_cm,
    )
    if result.get("success"):
        prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_slide_organize(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import slide_organize

    prs = _load_prs(args.pptx)
    operations = json.loads(args.operations)
    result = slide_organize(prs, operations)
    if result.get("success"):
        prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_export_image(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import export_image

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    result = export_image(slide, shape_id=args.shape_id, output_path=args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_replace_image(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import replace_shape_image

    prs = _load_prs(args.pptx)
    slide, _ = _get_slide(prs, args.slide)
    result = replace_shape_image(slide, shape_id=args.shape_id, image_path=args.image)
    prs.save(args.pptx)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_get_fonts(args: argparse.Namespace) -> None:
    _insert_scripts()
    from edit_operations import get_available_fonts

    result = get_available_fonts(
        category=args.category,
        keyword=args.keyword,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_get_allowed_fonts(args: argparse.Namespace) -> None:
    _insert_scripts()
    from font_intersection import get_allowed_fonts

    result = get_allowed_fonts()
    print(json.dumps(result, ensure_ascii=False, indent=2))

# ═══════════════════════════════════════════════════════════════════════════════
# 模板索引
# ═══════════════════════════════════════════════════════════════════════════════

def cmd_list_templates(args: argparse.Namespace) -> None:
    """读取模板索引文件，随机排列后输出 JSON。"""
    import random

    index_path = _SCRIPTS_DIR.parent / "reference" / "templates" / "templates_index.json"
    if not index_path.exists():
        print(json.dumps({"error": f"模板索引文件不存在: {index_path}"}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)

    with open(index_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    templates = data.get("templates", [])
    random.shuffle(templates)

    result = {
        "version": data.get("version", 1),
        "count": len(templates),
        "templates": templates,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


def _print_error_and_exit(error: object) -> None:
    print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
    sys.exit(1)


def cmd_fetch_builtin_template(args: argparse.Namespace) -> None:
    """下载内置模板到 -o 目录，输出封面 HTML 与风格参考图路径。"""
    from builtin_template import fetch_builtin_template

    try:
        result = fetch_builtin_template(args.template_id, Path(args.output))
    except Exception as e:
        _print_error_and_exit(e)
    print(json.dumps(result, ensure_ascii=False))


def cmd_list_user_templates(args: argparse.Namespace) -> None:
    """列出当前用户解析完成的个人模板（只含 theme_id、theme_name）。"""
    from user_template import list_user_templates

    try:
        templates = list_user_templates()
    except Exception as e:
        _print_error_and_exit(e)
    print(json.dumps({"count": len(templates), "templates": templates}, ensure_ascii=False, indent=2))


def cmd_fetch_template(args: argparse.Namespace) -> None:
    """预取个人模板资源到 -o 目录，供后台执行；完成后由 await 取得本命令的输出与退出码。"""
    from user_template import fetch_template
    from transcoder_api import _get_output_path

    try:
        fetch_template(args.theme_id, Path(args.output))
    except Exception as e:
        _print_error_and_exit(e)
    print(json.dumps({"status": "ready", "dir": str(_get_output_path(Path(args.output)))}, ensure_ascii=False))


# ═══════════════════════════════════════════════════════════════════════════════
# 生成命令（通过服务端 API）— 内部自动轮询
# ═══════════════════════════════════════════════════════════════════════════════

def cmd_check_layout(args: argparse.Namespace) -> None:
    """提交异步布局检测任务 → 自动轮询 → 输出检测报告。"""
    from transcoder_api import check_layout

    result = check_layout(args.html_files, mode=args.mode)
    # check_layout 内部已在 stderr 打印 task_id
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_html_to_pptx(args: argparse.Namespace) -> None:
    """提交异步 PPTX 转换任务 → 自动轮询 → 下载文件。"""
    from transcoder_api import html_to_pptx

    result = html_to_pptx(args.html_files, output_path=args.output)
    # html_to_pptx 内部已在 stderr 打印 task_id
    if result.get("success"):
        print(f"pptx 已转换成功，保存路径为 {result['path']}（{result['size_kb']} KB）")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(1)


# ═══════════════════════════════════════════════════════════════════════════════
# 异步任务管理命令（底层 API，供模型直接调用）
# ═══════════════════════════════════════════════════════════════════════════════


def cmd_cancel_task(args: argparse.Namespace) -> None:
    """取消异步任务。"""
    from transcoder_api import cancel_task

    result = cancel_task(args.task_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_screenshot(args: argparse.Namespace) -> None:
    """提交异步截图任务 → 自动轮询 → 下载 ZIP → 解压 PNG。"""
    from transcoder_api import screenshot

    result = screenshot(
        args.html_files,
        output_dir=args.output or ".",
        viewport_width=args.viewport_width,
        viewport_height=args.viewport_height,
        load_timeout=args.load_timeout,
        visual_ready_timeout=args.visual_ready_timeout,
    )
    # screenshot 内部已在 stderr 打印 task_id
    if result.get("success") and not args.no_guide:
        guide = f"""截图已完成。展示给用户前，先调用 `view_image` 将本次全部截图一次性传入 `paths` 做视觉检查，`question` 填入：
逐张检查以下问题，列出存在问题的方案编号及具体位置：
- 内容溢出：文字或元素超出画布或所在区域被截断
- 文字可读性：文字与其实际下方的背景（色块、渐变、图片、装饰形状）对比不足，导致整段或部分文字难以辨认
有问题的页面回改 HTML 后，仅对改动的页面重新执行 screenshot 复查，同一页面最多检查并修复两轮。

检查通过后，按以下格式总结各方案展示给用户，每个方案仅包含两项，不附加任何额外说明：
1. 一行方案描述：`方案 N：{{方案风格}}——一句中文设计描述`
2. 紧接按系统提示词里的 `<delivery_format>` 规则输出截图
展示截图后，询问用户选择哪个方案。
[下一步] 用户选定风格方案后，读取 `gen_html_ppt.md` 进入生成阶段。
"""
        result["guide"] = guide
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result.get("success"):
        sys.exit(1)


_GRID_BATCH = 9


def _match_screenshots(html_files: list[str], png_paths: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """按传入 HTML 顺序匹配截图（slide_01.html → slide_01.png / slide_01.html.png）。"""
    by_name = {Path(p).name: p for p in png_paths}
    matched: list[tuple[str, str]] = []
    missing: list[str] = []
    for html in html_files:
        h = Path(html)
        png = by_name.get(f"{h.stem}.png") or by_name.get(f"{h.name}.png")
        if png:
            matched.append((h.stem, png))
        else:
            missing.append(h.name)
    return matched, missing


def _next_grid_index(out_dir: Path) -> int:
    """返回输出目录下 check_grid_N.png 的下一个可用序号，避免复查时覆盖之前的网格图。"""
    indices = [int(m.group(1)) for p in out_dir.glob("check_grid_*.png") if (m := re.fullmatch(r"check_grid_(\d+)\.png", p.name))]
    return max(indices, default=0) + 1


def cmd_check_visual(args: argparse.Namespace) -> None:
    """截图 → 按 9 页一批拼接网格图，供 view_image 做视觉检查。"""
    from image_grid import make_image_grid
    from transcoder_api import screenshot, _get_output_path

    out_dir = Path(args.output) if args.output else _get_output_path(Path(args.html_files[0]).parent.parent / "check")
    result = screenshot(args.html_files, output_dir=str(out_dir))
    # screenshot 内部已在 stderr 打印 task_id
    if not result.get("success"):
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(1)

    matched, missing = _match_screenshots(args.html_files, result.get("paths", []))
    if not matched:
        print(json.dumps({"error": "未获取到任何页面截图", "missing": missing}, ensure_ascii=False, indent=2))
        sys.exit(1)

    batches = [matched[i:i + _GRID_BATCH] for i in range(0, len(matched), _GRID_BATCH)]
    lines = [f"视觉检查网格已生成（共 {len(matched)} 页，{len(batches)} 张），每张按从左到右、从上到下排列："]
    for n, batch in enumerate(batches, _next_grid_index(out_dir)):
        grid = make_image_grid([png for _, png in batch], output_path=str(out_dir / f"check_grid_{n}.png"))
        if not grid.get("success"):
            print(json.dumps(grid, ensure_ascii=False, indent=2))
            sys.exit(1)
        pages = ", ".join(name for name, _ in batch)
        lines.append(f"- {grid['path']}（{grid['rows']}×{grid['cols']}）：{pages}")
    if missing:
        lines.append(f"以下页面截图缺失，未纳入网格：{', '.join(missing)}")
    print("\n".join(lines))


# ═══════════════════════════════════════════════════════════════════════════════
# 图片处理命令
# ═══════════════════════════════════════════════════════════════════════════════


def cmd_image_grid(args: argparse.Namespace) -> None:
    from image_grid import make_image_grid

    result = make_image_grid(
        args.images,
        output_path=args.output,
        gap=args.gap,
        background_color=args.background_color,
    )
    if result.get("success"):
        layout = f"{result['rows']}×{result['cols']}"
        print(f"图片网格 ({layout}) 已保存到 {result['path']}（{result['size_kb']} KB）")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(1)


# ═══════════════════════════════════════════════════════════════════════════════
# 模板编辑工作流
# ══════════════════════════════════════════════════════════════════════════════


def cmd_export_screenshots(args: argparse.Namespace) -> None:
    from export_screenshots import export_screenshots

    _exit_on_error(export_screenshots(args.pptx, args.output, dpi=args.dpi))


def _flatten_template(pptx: str, template_dir: str) -> int:
    """解压模板到 <template_dir>/raw/（已解压的模板目录直接复制），再摊平到 <template_dir>/flat/，返回退出码。"""
    import shutil
    import zipfile

    from ooxml_flatten import flatten_pptx

    src = Path(pptx)
    raw = Path(template_dir) / "raw"
    if src.is_dir():
        if not (src / "ppt" / "presentation.xml").is_file():
            print(f"[ERROR] 不是已解压的模板目录（缺少 ppt/presentation.xml）: {pptx}", file=sys.stderr)
            return 1
        if src.resolve() != raw.resolve():
            shutil.copytree(src, raw, dirs_exist_ok=True)
    elif zipfile.is_zipfile(pptx):
        with zipfile.ZipFile(pptx) as z:
            z.extractall(raw)
    else:
        print(f"[ERROR] 不是有效的 PPTX 文件: {pptx}", file=sys.stderr)
        return 1
    return flatten_pptx(str(raw), str(Path(template_dir) / "flat"))


def cmd_flatten(args: argparse.Namespace) -> None:
    """下游脚本按 raw/、flat/ 这两个目录名读取。"""
    _exit_on_error(_flatten_template(args.pptx, args.template_dir))


def cmd_shell_report(args: argparse.Namespace) -> None:
    from shell_report import shell_report

    _exit_on_error(shell_report(args.flat_dir, args.output, pages=args.pages, min_pages=args.min_pages))


def cmd_make_skeleton(args: argparse.Namespace) -> None:
    from make_skeleton import make_skeleton

    _exit_on_error(make_skeleton(args.template_dir, args.editing_dir, args.pages))


def cmd_apply_flat(args: argparse.Namespace) -> None:
    from apply_flat import apply_flat

    _exit_on_error(apply_flat(args.action, args.editing_dir))


def cmd_pack(args: argparse.Namespace) -> None:
    from pack_pptx import pack_pptx

    if not args.check_only and not args.output:
        print("[ERROR] pack 需要 -o/--output，或使用 --check-only", file=sys.stderr)
        raise SystemExit(2)
    _exit_on_error(pack_pptx(args.build_dir, None if args.check_only else args.output))


# ═══════════════════════════════════════════════════════════════════════════════
# 生成流程：个人模板封面预览（固定目录约定，不计入做同款耗时）
# ═══════════════════════════════════════════════════════════════════════════════


def _cover_dirs(ppt_dir: str) -> tuple[Path, Path, Path]:
    """返回 (cover_template/, template/, edit/)。"""
    cover = Path(ppt_dir) / "cover_template"
    return cover, cover / "template", cover / "edit"


def cmd_cover_prepare(args: argparse.Namespace) -> None:
    """摊平 <ppt-dir>/pptx_template/raw，以模板第 1 页搭封面骨架，并把 slide-01.xml 复制到 edit/pages/ 待编辑。"""
    import shutil

    from make_skeleton import make_skeleton

    _, template_dir, edit_dir = _cover_dirs(args.ppt_dir)
    _exit_on_error(_flatten_template(str(Path(args.ppt_dir) / "pptx_template" / "raw"), str(template_dir)))
    _exit_on_error(make_skeleton(str(template_dir), str(edit_dir), [(1, 1)]))
    pages = edit_dir / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    shutil.copy2(edit_dir / "skeleton-flat" / "slide-01.xml", pages / "slide-01.xml")
    print(f"待编辑封面：{pages / 'slide-01.xml'}")


def cmd_cover_build(args: argparse.Namespace) -> None:
    """把 edit/pages/ 的封面改动写回 build/，再打包为 <ppt-dir>/cover_template/slide_cover_01.pptx。"""
    from apply_flat import apply_flat
    from pack_pptx import pack_pptx

    cover, _, edit_dir = _cover_dirs(args.ppt_dir)
    _exit_on_error(apply_flat("build", str(edit_dir)))
    _exit_on_error(pack_pptx(str(edit_dir / "build"), str(cover / "slide_cover_01.pptx")))


def cmd_cover_screenshots(args: argparse.Namespace) -> None:
    """云端导出 slide_cover_01.pptx 截图到 cover_template/slide_001.png。

    与 export-screenshots 同一实现，输入输出路径固定。
    """
    from export_screenshots import export_screenshots

    cover, _, _ = _cover_dirs(args.ppt_dir)
    _exit_on_error(export_screenshots(str(cover / "slide_cover_01.pptx"), str(cover)))


# ═══════════════════════════════════════════════════════════════════════════════
# 混合做同款
# ═══════════════════════════════════════════════════════════════════════════════


def cmd_extract_style(args: argparse.Namespace) -> None:
    from extract_style import extract_style

    _exit_on_error(extract_style(args.pptx, args.output, args.slides))


def cmd_hybrid_manifest(args: argparse.Namespace) -> None:
    from hybrid_manifest import make_hybrid_manifest

    _exit_on_error(make_hybrid_manifest(args.ppt_dir))


def cmd_assemble(args: argparse.Namespace) -> None:
    from hybrid_assemble import assemble_pptx

    _exit_on_error(assemble_pptx(args.ppt_dir, args.output))


def cmd_gen_part(args: argparse.Namespace) -> None:
    from hybrid_assemble import make_gen_part

    _exit_on_error(make_gen_part(args.ppt_dir))


# ═══════════════════════════════════════════════════════════════════════════════
# argparse 注册
# ═══════════════════════════════════════════════════════════════════════════════

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pptx_cli.py",
        description="PPTX 统一操作入口",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ── 查询 ──────────────────────────────────────────────────────────────────
    p = sub.add_parser("query", help="查询幻灯片内容和布局")
    p.add_argument("pptx", help="PPTX 文件路径")
    p.add_argument("--slide", type=int, default=None, help="指定页码（从 1 开始），不指定则查全部")
    p.add_argument("--include", default="summary,texts,layouts",
                   help="查询内容（逗号分隔）：summary,texts,layouts,images,tables,charts")

    p = sub.add_parser("query-shape", help="查询指定元素的详细信息")
    p.add_argument("pptx", help="PPTX 文件路径")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("--include", default="text,style,layout",
                   help="查询内容（逗号分隔）：text,style,layout")

    # ── 编辑 ──────────────────────────────────────────────────────────────────
    p = sub.add_parser("edit-text", help="修改元素文字内容和格式")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("--operations", required=True,
                   help='操作列表 JSON 字符串，如 \'[{"action":"set_run_text","para_index":0,"run_index":0,"text":"新标题"}]\'')

    p = sub.add_parser("copy-shape", help="复制元素")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--src-shape-id", type=int, required=True, help="源元素 shape_id")
    p.add_argument("--left-cm", type=float, default=None, help="目标 X 坐标（cm）")
    p.add_argument("--top-cm", type=float, default=None, help="目标 Y 坐标（cm）")
    p.add_argument("--width-cm", type=float, default=None, help="目标宽度（cm）")
    p.add_argument("--height-cm", type=float, default=None, help="目标高度（cm）")

    p = sub.add_parser("delete-shape", help="删除元素")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")

    p = sub.add_parser("move-shape", help="移动元素或同时调整尺寸")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("--left-cm", type=float, default=None, help="X 坐标（cm）")
    p.add_argument("--top-cm", type=float, default=None, help="Y 坐标（cm）")
    p.add_argument("--width-cm", type=float, default=None, help="宽度（cm）")
    p.add_argument("--height-cm", type=float, default=None, help="高度（cm）")

    p = sub.add_parser("resize-shape", help="仅调整元素尺寸")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("--width-cm", type=float, default=None, help="宽度（cm）")
    p.add_argument("--height-cm", type=float, default=None, help="高度（cm）")

    p = sub.add_parser("slide-organize", help="页面增删/复制/排序")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--operations", required=True,
                   help='操作列表 JSON 字符串，如 \'[{"action":"delete","index":2},{"action":"copy","index":0,"position":1}]\'')

    p = sub.add_parser("export-image", help="导出元素中的图片")
    p.add_argument("pptx", help="PPTX 文件路径")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("-o", "--output", required=True, help="导出路径（扩展名决定格式）")

    p = sub.add_parser("replace-image", help="替换元素中的图片")
    p.add_argument("pptx", help="PPTX 文件路径（原地保存）")
    p.add_argument("--slide", type=int, required=True, help="页码（从 1 开始）")
    p.add_argument("--shape-id", type=int, required=True, help="元素 shape_id")
    p.add_argument("--image", required=True, help="新图片文件路径")

    p = sub.add_parser("get-fonts", help="查询系统可用字体")
    p.add_argument("--category", default=None, choices=["chinese", "latin"],
                   help="字体分类：chinese / latin，不指定则全部")
    p.add_argument("--keyword", default=None, help="按关键字筛选字体名")

    p = sub.add_parser("get-allowed-fonts", help="获取当前系统允许使用的字体列表（白名单 ∩ 系统已安装字体）")

    p = sub.add_parser("list-templates", help="获取模板索引（随机排列后输出 JSON）")

    p = sub.add_parser("fetch-builtin-template", help="下载内置模板（封面 HTML、风格参考图、assets）到工作区")
    p.add_argument("template_id", help="模板 id（list-templates 返回的 id）")
    p.add_argument("-o", "--output", required=True, help="模板下载目录")

    p = sub.add_parser("list-user-templates", help="列出当前用户的个人模板（theme_id、theme_name）")

    p = sub.add_parser("fetch-template", help="预取个人模板资源（raw/、shots/），供后台执行")
    p.add_argument("theme_id", help="模板 theme_id")
    p.add_argument("-o", "--output", required=True, help="模板资源目录")

    # ── 生成（通过服务端 API）─────────────────────────────────────────────────
    p = sub.add_parser("check-layout", help="检查 HTML 幻灯片跑版（通过服务端 API）")
    p.add_argument("html_files", nargs="+", help="HTML 文件路径列表")
    p.add_argument("--mode", default="full", choices=["static", "browser", "full"],
                   help="检测模式：static（静态）/ browser（浏览器）/ full（完整，默认）")

    p = sub.add_parser("html-to-pptx", help="HTML 幻灯片 → PPTX（通过服务端 API）")
    p.add_argument("html_files", nargs="+", help="HTML 文件路径列表（按顺序）")
    p.add_argument("-o", "--output", required=True, help="输出 PPTX 文件路径")

    p = sub.add_parser("screenshot", help="HTML 幻灯片截图为 PNG（通过服务端 API）")
    p.add_argument("html_files", nargs="+", help="HTML 文件路径列表")
    p.add_argument("-o", "--output", default=None, help="PNG 输出目录（默认当前目录）")
    p.add_argument("--viewport-width", type=int, default=1280, help="视口宽度（默认 1280）")
    p.add_argument("--viewport-height", type=int, default=720, help="视口高度（默认 720）")
    p.add_argument("--load-timeout", type=int, default=15, help="页面加载超时秒数（默认 15）")
    p.add_argument("--visual-ready-timeout", type=int, default=8, help="视觉就绪超时秒数（默认 8）")
    p.add_argument("--no-guide", action="store_true", help="不输出方案展示引导（做同款自检截图时使用）")

    p = sub.add_parser("check-visual", help="HTML 幻灯片截图并拼接为网格图，用于视觉检查（通过服务端 API）")
    p.add_argument("html_files", nargs="+", help="HTML 文件路径列表（按页面顺序）")
    p.add_argument("-o", "--output", default=None, help="截图与网格图输出目录（默认 HTML 所在目录同级的 check/）")

    # ── 异步任务管理 ──────────────────────────────────────────────────────────
    p = sub.add_parser("cancel-task", help="取消异步任务（供模型手动调用）")
    p.add_argument("task_id", help="任务 ID")

    # ── 模板编辑工作流 ──
    p = sub.add_parser("export-screenshots", help="云端导出 PPTX 逐页 PNG")
    p.add_argument("pptx", help="PPTX 文件路径")
    p.add_argument("-o", "--output", required=True, help="PNG 输出目录")
    p.add_argument("--dpi", type=int, choices=(96, 150, 300), default=150,
                   help="清晰度（默认 150）")

    p = sub.add_parser("flatten", help="解压模板并摊平为一页一个（raw/ 与 flat/）")
    p.add_argument("pptx", help="模板 PPTX 路径，或已解压的模板目录")
    p.add_argument("--template-dir", required=True, help="模板解析区，生成 raw/ 和 flat/")

    p = sub.add_parser("shell-report", help="检测 flat 页之间的共享元素")
    p.add_argument("flat_dir", help="flat 目录")
    p.add_argument("-o", "--output", required=True, help="报告输出路径")
    p.add_argument("--pages", type=_page_list, default=None, help="参与检测的页码，如 3,4,5")
    p.add_argument("--min-pages", type=int, default=None,
                   help="至少出现在几页才算重复（默认为检测页数的一半以上）")
    p = sub.add_parser("make-skeleton", help="按来源页生成成品骨架")
    p.add_argument("--template-dir", required=True, help="模板解析区")
    p.add_argument("--edit-dir", "--editing-dir", dest="editing_dir", required=True, help="成品制作区")
    p.add_argument("--pages", type=_page_pairs, required=True,
                   help="编辑页的 目标页:来源页，按目标页升序，如 1:1,2:2,4:6,7:6")

    p = sub.add_parser("apply-flat", help="把 flat 编辑结果写回 build/")
    p.add_argument("action", choices=["build"], help="build")
    p.add_argument("--edit-dir", "--editing-dir", dest="editing_dir", required=True, help="成品制作区")

    p = sub.add_parser("pack", help="检查包结构并打包 PPTX")
    p.add_argument("build_dir", help="build 目录")
    p.add_argument("-o", "--output", default=None, help="输出 PPTX 路径")
    p.add_argument("--check-only", action="store_true", help="只检查，不生成 PPTX")

    # ── 生成流程：个人模板封面预览 ──
    p = sub.add_parser("cover-prepare", help="个人模板封面预览：摊平模板、搭第 1 页骨架并复制到 edit/pages/")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录（内含 pptx_template/raw/）")

    p = sub.add_parser("cover-build", help="个人模板封面预览：写回 edit/pages/ 改动并打包 slide_cover_01.pptx")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录")

    p = sub.add_parser("cover-screenshots", help="个人模板封面预览：云端导出 slide_cover_01.pptx 截图到 cover_template/")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录")

    # ── 混合做同款 ──
    p = sub.add_parser("extract-style", help="提取模板指定页的配色/字体/布局/图片（style_report.json）")
    p.add_argument("pptx", help="模板 PPTX 路径，或已解压的模板目录")
    p.add_argument("-o", "--output", required=True, help="输出目录")
    p.add_argument("--slides", type=_page_list, required=True, help="模板页码，逗号分隔，如 3,5,9")

    p = sub.add_parser("hybrid-manifest", help="核对并汇总混合路线产物")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录")

    p = sub.add_parser("assemble", help="按 hybrid-manifest 合并编辑页与生成页，输出成品 PPTX")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录")
    p.add_argument("-o", "--output", required=True, help="成品 PPTX 路径")

    p = sub.add_parser("gen-part", help="生成路线：gen/slide_*.html 按模板画布尺寸导出 gen/gen_part.pptx")
    p.add_argument("--ppt-dir", required=True, help="任务工作目录")

    p = sub.add_parser("stage", help="标记进入耗时阶段，只上报指标，无业务动作")
    p.add_argument("name", choices=["plan", "gen"], help="阶段名")
    p.add_argument("--skill", choices=list(_SKILL_STAGES), default="template_ppt", help="所属 skill（默认 template_ppt）")

    # ── 图片处理 ──────────────────────────────────────────────────────────────
    p = sub.add_parser("image-grid", help="等比压缩图片并拼接为自适应网格（3×3 为上限）")
    p.add_argument("images", nargs="+", help="输入图片路径列表（最多 9 张，布局自动适配：1 张=1×1，2~3 张=单行，4 张=2×2，5~6 张=2×3，7~9 张=3×3）")
    p.add_argument("-o", "--output", required=True, help="输出图片保存路径")
    p.add_argument("--gap", type=int, default=10, help="单元格间距 px（默认 10）")
    p.add_argument("--background-color", default="#FFFFFF", help="背景色 HEX（默认 #FFFFFF）")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    commands = {
        "query": cmd_query,
        "query-shape": cmd_query_shape,
        "edit-text": cmd_edit_text,
        "copy-shape": cmd_copy_shape,
        "delete-shape": cmd_delete_shape,
        "move-shape": cmd_move_shape,
        "resize-shape": cmd_resize_shape,
        "slide-organize": cmd_slide_organize,
        "export-image": cmd_export_image,
        "replace-image": cmd_replace_image,
        "get-fonts": cmd_get_fonts,
        "get-allowed-fonts": cmd_get_allowed_fonts,
        "list-templates": cmd_list_templates,
        "fetch-builtin-template": cmd_fetch_builtin_template,
        "list-user-templates": cmd_list_user_templates,
        "fetch-template": cmd_fetch_template,
        "check-layout": cmd_check_layout,
        "html-to-pptx": cmd_html_to_pptx,
        "screenshot": cmd_screenshot,
        "check-visual": cmd_check_visual,
        "cancel-task": cmd_cancel_task,
        "image-grid": cmd_image_grid,
        "export-screenshots": cmd_export_screenshots,
        "flatten": cmd_flatten,
        "shell-report": cmd_shell_report,
        "make-skeleton": cmd_make_skeleton,
        "apply-flat": cmd_apply_flat,
        "pack": cmd_pack,
        "cover-prepare": cmd_cover_prepare,
        "cover-build": cmd_cover_build,
        "cover-screenshots": cmd_cover_screenshots,
        "extract-style": cmd_extract_style,
        "hybrid-manifest": cmd_hybrid_manifest,
        "assemble": cmd_assemble,
        "gen-part": cmd_gen_part,
    }
    if args.command == "stage":
        if args.name not in _SKILL_STAGES[args.skill]:
            parser.error(f"{args.skill} 无阶段 {args.name}")
        _report_stage(args.skill, args.name)
        return
    started = None
    if args.command in _SKILL_STAGE_STARTS:
        started = _report_stage(*_SKILL_STAGE_STARTS[args.command])

    try:
        commands[args.command](args)
    finally:
        # 开头那条可能被 | tail 等截掉，结束时（含失败退出）按原时间戳补发，宿主按阶段顺序忽略重复
        if started:
            _emit_metric(started)
    if args.command in _SKILL_ENDS:
        _report_metric("end", skill=_SKILL_ENDS[args.command])


if __name__ == "__main__":
    main()
