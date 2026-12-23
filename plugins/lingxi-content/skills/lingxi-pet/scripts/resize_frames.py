#!/usr/bin/env python3
"""Uniform resize for a cutout frame sequence (pipeline step 8).

All frames are resized to the target frame size (default 256x256) with ONE
shared Lanczos scale factor, so the subject cannot "breathe" between frames.
This step only resizes: no bbox alignment, no alpha smoothing/hardening --
the chroma-key output is the final frame product and its feathered alpha must
travel through unchanged except for the geometric resample.

- Frames must share the same pixel size (video frames do); a non-square
  sequence is centered onto a transparent target-size canvas after the
  uniform resize.
- Output PNGs keep the input file names under ``--out-dir`` (write them to
  ``cutout256/``; never into the user directory). ``--out-dir`` must differ
  from ``--frames-dir`` (no in-place overwrite).

Output JSON: frame count, input/output size, scale factor, out dir.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def _emit(payload: dict, json_path: Path | None = None) -> int:
    text = json.dumps(payload, ensure_ascii=False)
    print(text)
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(text + "\n", encoding="utf-8")
    return 0 if payload.get("status") == "ok" else 2


def resize_sequence(frames_dir: Path, out_dir: Path, *, frame_size: int = 256) -> dict:
    if frames_dir.resolve() == out_dir.resolve():
        raise ValueError("--out-dir 不能与 --frames-dir 相同（避免原地覆盖输入帧）")

    files = sorted(
        p for p in frames_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".png"
    )
    if not files:
        raise ValueError(f"目录中没有 PNG 帧: {frames_dir}")

    sizes = set()
    for fp in files:
        with Image.open(fp) as im:
            sizes.add(im.size)
    if len(sizes) != 1:
        raise ValueError(f"帧尺寸不一致: {sorted(sizes)}（视频帧应同尺寸）")
    in_w, in_h = sizes.pop()

    scale = frame_size / max(in_w, in_h)
    out_w = max(1, round(in_w * scale))
    out_h = max(1, round(in_h * scale))

    out_dir.mkdir(parents=True, exist_ok=True)
    for fp in files:
        with Image.open(fp) as im:
            frame = im.convert("RGBA")
            if (out_w, out_h) != (in_w, in_h):
                frame = frame.resize((out_w, out_h), Image.LANCZOS)
            if (out_w, out_h) != (frame_size, frame_size):
                canvas = Image.new("RGBA", (frame_size, frame_size), (0, 0, 0, 0))
                canvas.paste(frame, ((frame_size - out_w) // 2, (frame_size - out_h) // 2))
                frame = canvas
            frame.save(out_dir / fp.name, format="PNG")

    return {
        "status": "ok",
        "frames": len(files),
        "input_size": [in_w, in_h],
        "output_size": [frame_size, frame_size],
        "scale": round(scale, 6),
        "out_dir": str(out_dir),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="统一缩放（全体帧同一比例 Lanczos 等比缩放，RGBA 直通不改 alpha）")
    ap.add_argument("--frames-dir", required=True, help="输入帧序列目录（cutout/{jobId}）")
    ap.add_argument("--out-dir", required=True, help="输出目录（cutout256/{jobId}）")
    ap.add_argument("--frame-size", type=int, default=256, help="目标帧边长（默认 256）")
    ap.add_argument("--json", dest="json_path", default="", help="将 JSON 报告写入指定路径")
    args = ap.parse_args(argv)
    json_path = Path(args.json_path) if args.json_path else None

    if args.frame_size <= 0:
        return _emit({"status": "fail", "error": "--frame-size 必须大于 0"}, json_path)

    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        return _emit({"status": "fail", "error": f"目录不存在: {frames_dir}"}, json_path)

    try:
        payload = resize_sequence(frames_dir, Path(args.out_dir), frame_size=args.frame_size)
    except ValueError as exc:
        return _emit({"status": "fail", "error": str(exc)}, json_path)
    return _emit(payload, json_path)


if __name__ == "__main__":
    sys.exit(main())
