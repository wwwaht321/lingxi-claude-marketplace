#!/usr/bin/env python3
"""Agent-facing CLI for Lingxi docs, sessions and memory space."""
import argparse
import sys
from pathlib import Path

# Embedded and isolated Python runtimes may omit the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lingxi_docs
import lingxi_memory_space
import lingxi_session
from lingxi_http import CLIError


def main():
    parser = argparse.ArgumentParser(prog="lingxi-cli")
    commands = parser.add_subparsers()
    for module in (lingxi_docs, lingxi_session, lingxi_memory_space):
        module.register(commands)
    commands.add_parser("path", help="输出当前 Python CLI 入口路径").set_defaults(
        run=lambda args: print(Path(__file__).resolve()), action="path")
    args = parser.parse_args()
    if not getattr(args, "action", None):
        getattr(args, "group_help", parser.print_help)()
        return 0
    try:
        args.run(args)
    except CLIError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print("无法读取本地文件或解析服务响应", file=sys.stderr)
        return 5
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    sys.exit(main())
