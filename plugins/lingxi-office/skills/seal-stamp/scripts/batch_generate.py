#!/usr/bin/env python3
"""批量篆刻印模生成器

从文本列表批量生成印章图片，支持多种预设风格组合。

Usage:
    python batch_generate.py --input names.txt --output-dir ./seals/
    python batch_generate.py --names "张三" "李四" "王五" --shape circle --style baiwen
"""

import argparse
import os
import sys
import subprocess

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
GENERATOR = os.path.join(SCRIPT_DIR, "generate_seal.py")


def generate_one(text, output, **kwargs):
    """调用 generate_seal.py 生成单个印章"""
    cmd = [sys.executable, GENERATOR, "--text", text, "--output", output]
    for key, value in kwargs.items():
        if value is not None and value is not False:
            flag = f"--{key.replace('_', '-')}"
            if isinstance(value, bool):
                cmd.append(flag)
            else:
                cmd.extend([flag, str(value)])
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f"  错误: {result.stderr.strip()}")
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description="批量篆刻印模生成器")
    parser.add_argument("--names", "-n", nargs="+", help="直接传入姓名/文字列表")
    parser.add_argument("--input", "-i", help="从文件读取（每行一个，支持制表符分隔: 名字\\t描述）")
    parser.add_argument("--output-dir", "-o", default="./seals", help="输出目录（默认 ./seals）")
    parser.add_argument("--shape", default="square", choices=["square", "circle", "ellipse"])
    parser.add_argument("--style", default="zhuwen", choices=["zhuwen", "baiwen"])
    parser.add_argument("--columns", type=int, default=0)
    parser.add_argument("--size", type=int, default=400)
    parser.add_argument("--font", default=None)
    parser.add_argument("--aging", type=float, default=0.3)
    parser.add_argument("--paper", action="store_true")
    parser.add_argument("--suffix", default="", help="文件名后缀")

    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    # 收集文字列表
    items = []
    if args.names:
        for name in args.names:
            items.append((name, name))
    elif args.input:
        with open(args.input, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 2:
                    items.append((parts[0], parts[1]))
                else:
                    items.append((parts[0], parts[0]))
    else:
        print("请通过 --names 或 --input 提供文字列表")
        sys.exit(1)

    # 批量生成
    kwargs = {
        "shape": args.shape,
        "style": args.style,
        "size": args.size,
        "font": args.font,
        "aging": args.aging,
        "paper": args.paper,
    }
    if args.columns > 0:
        kwargs["columns"] = args.columns

    success = 0
    for text, label in items:
        filename = f"{label}{args.suffix}.png"
        output = os.path.join(args.output_dir, filename)
        print(f"生成: {text} -> {filename}")
        if generate_one(text, output, **kwargs):
            success += 1

    print(f"\n完成: {success}/{len(items)} 个印章已生成到 {os.path.abspath(args.output_dir)}")


if __name__ == "__main__":
    main()
