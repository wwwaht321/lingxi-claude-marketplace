#!/usr/bin/env python3
"""
XLSX CLI — 统一 XLSX 脚本执行、工作簿处理与校验入口。

用法：
    xlsx_cli.py build  <script.py> [script_args...]
    xlsx_cli.py recalc <file.xlsx> [--timeout 30] [--strict]
    xlsx_cli.py audit  <file.xlsx>
    xlsx_cli.py render <file.xlsx> --range A1:D20 [--sheet Sheet1] [--outdir preview]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).parent


def _insert_scripts() -> None:
    scripts = str(_SCRIPTS_DIR)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)


def cmd_build(args: argparse.Namespace) -> None:
    script = Path(args.script)
    if not script.is_file():
        print(f"[ERROR] 脚本不存在：{script}", file=sys.stderr)
        sys.exit(1)

    conflicts = sorted(
        item.name for item in script.resolve().parent.iterdir()
        if (item.suffix == ".py" or item.is_dir() and (item / "__init__.py").is_file())
        and item.stem in sys.stdlib_module_names
    )
    if conflicts:
        print(f"[ERROR] 脚本目录存在与 Python 标准库同名的模块，请重命名：{', '.join(conflicts)}",
              file=sys.stderr)
        sys.exit(1)

    cmd = [sys.executable, str(script), *args.script_args]
    result = subprocess.run(cmd)
    sys.exit(result.returncode)


def cmd_recalc(args: argparse.Namespace) -> None:
    path = Path(args.xlsx)
    if not path.is_file():
        print(json.dumps({"error": f"File {path} does not exist"}, ensure_ascii=False))
        sys.exit(1)

    _insert_scripts()
    from recalc import recalc

    result = recalc(
        str(path),
        timeout=args.timeout,
        dynamic_array=args.dynamic_array,
        optimize=args.optimize,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if result.get("error"):
        sys.exit(1)
    if result.get("status") != "success":
        sys.exit(1)
    if args.strict and (
        result.get("warning")
        or result.get("dynamic_arrays_unsupported")
        or (args.dynamic_array == "preserve" and result.get("dynamic_arrays_preserved"))
    ):
        sys.exit(2)


def cmd_audit(args: argparse.Namespace) -> None:
    path = Path(args.xlsx)
    if not path.is_file():
        print(json.dumps({"error": f"File {path} does not exist"}, ensure_ascii=False))
        sys.exit(1)

    _insert_scripts()
    from audit import audit_formulas

    result = audit_formulas(str(path))
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if result.get("status") != "success":
        sys.exit(1)



def cmd_render(args: argparse.Namespace) -> None:
    _insert_scripts()
    from render import render_workbook

    sheets = args.sheet or [None]
    if len(sheets) != len(args.range):
        print("render 的 --sheet 与 --range 必须按顺序一一对应；省略 --sheet 时只允许一个区域。",
              file=sys.stderr)
        sys.exit(2)
    wps_state = {}
    results = [render_workbook(
        args.xlsx, outdir=args.outdir, sheet=sheet, region=region,
        timeout=args.timeout, workspace_roots=args.workspace_root,
        _wps_state=wps_state,
    ) for sheet, region in zip(sheets, args.range)]
    if len(results) == 1:
        result = results[0]
    else:
        result = {"success": all(item["success"] for item in results),
                  "results": results,
                  "data": {"images": [image for item in results if item["success"]
                                      for image in item["data"]["images"]]}}
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
    for item in results:
        if not item["success"]:
            continue
        for image in item["data"]["images"]:
            print(f"渲染已完成：{Path(image).resolve()}", file=sys.stderr, flush=True)
    sys.exit(0 if result["success"] else 1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xlsx_cli.py",
        description="XLSX 脚本执行、工作簿处理与校验",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_build = sub.add_parser("build", help="执行任务脚本（如 report.py）")
    p_build.add_argument("script", help="Python 脚本路径")
    p_build.add_argument("script_args", nargs=argparse.REMAINDER, help="传给脚本的参数")

    p_recalc = sub.add_parser("recalc", help="重算并校验 xlsx 公式")
    p_recalc.add_argument("xlsx", help="xlsx 文件路径")
    p_recalc.add_argument("--optimize", action="store_true",
                          help="启用支持列表中的公式优化，仅改计算视图，默认关闭")
    p_recalc.add_argument(
        "--strict",
        action="store_true",
        help="计算未充分验证时返回 2，发现错误或计算失败时返回 1",
    )
    p_recalc.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="重算超时秒数，默认 30",
    )
    p_recalc.add_argument(
        "--dynamic-array",
        choices=("encode", "materialize", "preserve"),
        default="encode",
        help="动态数组处理方式：encode（默认）编码并保留公式；materialize 写入静态结果；preserve 保留动态数组公式和缓存",
    )

    p_audit = sub.add_parser("audit", help="工作簿结构与数值格式审计（含公式、表格、冻结窗格和图表）")
    p_audit.add_argument("xlsx", help="xlsx 文件路径")

    p_render = sub.add_parser("render", help="导出工作表 PNG 预览并报告实际区域与图片路径")
    p_render.add_argument("xlsx", help="xlsx 文件路径")
    p_render.add_argument("--range", action="append", required=True,
                          help="请求区域，如 A1:D20；可重复，与 --sheet 按顺序一一对应")
    p_render.add_argument("--sheet", action="append",
                          help="工作表名称；可重复，与 --range 按顺序一一对应，省略时为第一张")
    p_render.add_argument("--outdir", default="preview", help="输出目录")
    p_render.add_argument("--timeout", type=int, default=180, help="每次渲染或授权的超时秒数")
    p_render.add_argument("--workspace-root", action="append", default=[],
                          help="macOS 目录授权用的已挂载工作区根目录，可重复")

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    commands = {
        "build": cmd_build,
        "recalc": cmd_recalc,
        "audit": cmd_audit,
        "render": cmd_render,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
