#!/usr/bin/env python3
"""帧序列 → 精灵图 webp：横向拼接，帧数多时折行成多行网格（同官方
idle.webp 的 4×8 规格）。lossless 编码保留 alpha，并输出 manifest。"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames-dir", required=True)
    ap.add_argument("-o", "--output", required=True,
                    help="输出 .webp 路径")
    ap.add_argument("--max-frames-per-row", type=int, default=8,
                    help="每行最多帧数；超过则折行（0 = 不折行，单行长条）")
    ap.add_argument("--fps", type=float, default=24.0)
    ap.add_argument("--loop", default="auto",
                    choices=["auto", "true", "false"])
    ap.add_argument("--json", dest="json_path", default="",
                    help="manifest 输出路径（默认 output 同名 _manifest.json）")
    args = ap.parse_args()

    src = Path(args.frames_dir)
    frames = sorted(p for p in src.iterdir() if p.suffix.lower() == ".png")
    if not frames:
        raise SystemExit(f"no PNG frames in {src}")

    arrays = [np.asarray(Image.open(p).convert("RGBA"))
              for p in frames]
    h, w = arrays[0].shape[:2]
    for a in arrays:
        if a.shape[:2] != (h, w):
            raise SystemExit("frames must share identical canvas size "
                             f"(got {a.shape[:2]} vs {(h, w)}); "
                             "run align_and_pack.py first")

    n = len(arrays)
    per_row = n if args.max_frames_per_row in (0, None) \
        else min(args.max_frames_per_row, n)
    rows = (n + per_row - 1) // per_row

    sheet = np.zeros((rows * h, per_row * w, 4), dtype=np.uint8)
    for i, a in enumerate(arrays):
        r, c = divmod(i, per_row)
        sheet[r * h:(r + 1) * h, c * w:(c + 1) * w] = a

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(sheet).save(
        out, format="WEBP", lossless=True, quality=100)

    # loop 语义：目录名或输出名含 happy/fail 等一次性动作则默认 false
    loop = None
    if args.loop == "true":
        loop = True
    elif args.loop == "false":
        loop = False
    else:
        loop = not any(k in out.stem.lower()
                       for k in ("happy", "fail", "once"))

    # rows 描述的是动作映射，不是物理网格行数。这个脚本只接收一个
    # 动作的帧目录，因此用一个 rows 条目表达“单动作跨多行”；物理行数
    # 另存为 gridRows，避免 build_pet_json 把每一行误当成不同动作。
    action_id = out.stem
    manifest = {
        "spritesheet": str(out),
        "frames": n,
        "frame_width": w,
        "frame_height": h,
        "columns": per_row,
        "rows": [{
            "id": action_id,
            "name": action_id,
            "row": 0,
            "frames": n,
            "fps": args.fps,
            "loop": loop,
        }],
        "gridRows": rows,
        "fps": args.fps,
        "loop": loop,
        "layout": "grid" if rows > 1 else "single-row",
    }
    json_path = Path(args.json_path) if args.json_path else \
        out.with_name(out.stem + "_manifest.json")
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    print(f"spritesheet: {out} ({per_row}x{rows} grid, {n} frames, "
          f"{w}x{h}/frame, loop={loop}) manifest -> {json_path}")


if __name__ == "__main__":
    main()
