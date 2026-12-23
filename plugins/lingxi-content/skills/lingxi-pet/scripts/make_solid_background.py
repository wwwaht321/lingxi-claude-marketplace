#!/usr/bin/env python3
"""
幕布纯色背景卡片生成（色键流程）
========================================
基准图 adopt 确认后调用：读取 `qa/screen-color.json`（由
`suggest_screen_color.py --from-image --json` 产出）或直接指定色族，
生成一张 1:1 纯色 PNG 背景卡片，作为视频提交 `reference_images[1]`
（prompt 中以 @图片2 指代），规范视频背景色号。

用法：
  python make_solid_background.py --screen-color-json "{workspace}/qa/screen-color.json" \
      --out "{workspace}/qa/screen-background.png" --size 512 --json

  # 也可直接指定色族（screen_palette 固定色板）
  python make_solid_background.py --family green --out bg.png

幂等：重复运行覆盖同一输出文件，内容不变。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

try:
    from screen_palette import SCREEN_PALETTE, rgb_to_opencv_hsv
except ImportError:  # 同目录直跑 / 包内导入兼容
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from screen_palette import SCREEN_PALETTE, rgb_to_opencv_hsv


def _resolve_rgb(args: argparse.Namespace) -> tuple[tuple[int, int, int], str, dict]:
    """解析目标 RGB：screen-color.json 优先，其次 --family，最后 --rgb。"""
    if args.screen_color_json:
        p = Path(args.screen_color_json)
        if not p.is_file():
            print(f"screen-color.json 不存在: {p}", file=sys.stderr)
            sys.exit(2)
        data = json.loads(p.read_text(encoding="utf-8"))
        rgb = tuple(int(x) for x in data["rgb"])
        family = data.get("family", "custom")
        return rgb, family, data

    if args.family:
        entry = SCREEN_PALETTE.get(args.family)
        if entry is None:
            print(
                f"未知色族 {args.family}，可选: {', '.join(SCREEN_PALETTE)}",
                file=sys.stderr,
            )
            sys.exit(2)
        return tuple(entry["rgb"]), args.family, dict(entry)

    if args.rgb:
        try:
            parts = [int(x) for x in args.rgb.split(",")]
        except ValueError:
            parts = None
        if parts is None or len(parts) != 3 or not all(0 <= x <= 255 for x in parts):
            print("--rgb 须为 R,G,B（0-255）", file=sys.stderr)
            sys.exit(2)
        return tuple(parts), "custom", {}

    print("须提供 --screen-color-json、--family 或 --rgb 之一", file=sys.stderr)
    sys.exit(2)


def main() -> int:
    ap = argparse.ArgumentParser(description="生成幕布纯色背景卡片 PNG（色键流程）")
    ap.add_argument("--screen-color-json", type=Path, default=None,
                    help="suggest_screen_color.py 产出的 screen-color.json 路径（优先）")
    ap.add_argument("--family", type=str, default=None,
                    help="固定色板色族：green / cyan / blue / magenta")
    ap.add_argument("--rgb", type=str, default=None,
                    help="直接指定 R,G,B（0-255），不推荐绕过色板")
    ap.add_argument("--out", type=Path, required=True, help="输出 PNG 路径")
    ap.add_argument("--size", type=int, default=512, help="输出边长（像素，正方形）")
    ap.add_argument("--json", action="store_true", help="输出 JSON 报告")
    args = ap.parse_args()

    if args.size < 64:
        print("--size 不得小于 64", file=sys.stderr)
        return 2

    rgb, family, meta = _resolve_rgb(args)
    hue, sat, val = rgb_to_opencv_hsv(rgb)

    # 高饱和度校验：色键要求背景 S/V >= 80（与 chroma_key_to_gif 默认值对齐）
    sat_ok = sat >= 80
    val_ok = val >= 80
    if not (sat_ok and val_ok):
        print(
            f"警告: 背景 RGB{rgb} 的 S={sat}/V={val} 低于色键阈值 80，抠图可能失败",
            file=sys.stderr,
        )

    img = Image.new("RGB", (args.size, args.size), rgb)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    img.save(args.out, format="PNG")

    report = {
        "status": "ok",
        "family": family,
        "rgb": list(rgb),
        "hex": "#{:02X}{:02X}{:02X}".format(*rgb),
        "opencv_hsv": [hue, sat, val],
        "keyable": sat_ok and val_ok,
        "size": args.size,
        "path": str(args.out),
        "hue_range": meta.get("hue_range"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    out_json = args.out.with_suffix(".json")
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"background card: {args.out} rgb={rgb} family={family} keyable={report['keyable']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
