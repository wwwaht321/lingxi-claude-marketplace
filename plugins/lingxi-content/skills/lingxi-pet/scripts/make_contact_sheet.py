#!/usr/bin/env python3
"""
Contact sheet（草案）
====================
把 GIF / 帧目录 / spritesheet 某一行 / source video 拼成总览图，便于一次验收（对照 qa-rubric）。

依赖：Pillow

用法：
  python make_contact_sheet.py --input hold.gif --out ./qa/happy/contact-sheet.png
  python make_contact_sheet.py --input ./frames --out ./qa/happy/contact-sheet.png --max-frames 24
  python make_contact_sheet.py --spritesheet a.webp --frames 16 --columns 8 --row 0 --out ./qa/happy/contact-sheet.png
  python make_contact_sheet.py --source idle=idle.mp4 --source working=working.mp4 --source running_left=running_left.mp4 --source happy=happy.mp4 --source fail=fail.mp4 --out ./qa/source-contact-sheet.png
  python make_contact_sheet.py --video idle.mp4 --sample-times 0,3.75,3.875,3.958 --out ./qa/idle/seam-preview.png
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageSequence


def _load_gif(path: Path) -> list[Image.Image]:
    im = Image.open(path)
    return [f.copy().convert("RGBA") for f in ImageSequence.Iterator(im)]


def _load_dir(path: Path) -> list[Image.Image]:
    files = sorted(
        p for p in path.iterdir() if p.suffix.lower() in {".png", ".webp", ".gif", ".jpg", ".jpeg"}
    )
    frames: list[Image.Image] = []
    for p in files:
        if p.suffix.lower() == ".gif":
            frames.extend(_load_gif(p))
        else:
            frames.append(Image.open(p).convert("RGBA"))
    return frames


def _load_sheet(path: Path, frames: int, columns: int, row: int) -> list[Image.Image]:
    sheet = Image.open(path).convert("RGBA")
    cell_w = sheet.width // columns
    cell_h = sheet.height if sheet.height <= cell_w * 2 else sheet.height // max(1, (frames + columns - 1) // columns)
    out: list[Image.Image] = []
    for i in range(frames):
        c = i % columns
        r = row + i // columns
        out.append(sheet.crop((c * cell_w, r * cell_h, (c + 1) * cell_w, (r + 1) * cell_h)))
    return out


def _uniform_indices(total: int, limit: int) -> list[int]:
    if total <= 0:
        return []
    if limit < 1:
        raise ValueError("max_frames 必须至少为 1")
    if total <= limit:
        return list(range(total))
    if limit == 1:
        return [0]
    return [round(i * (total - 1) / (limit - 1)) for i in range(limit)]


def _load_video(
    path: Path,
    *,
    max_frames: int,
    sample_times: list[float] | None = None,
) -> list[Image.Image]:
    import cv2

    capture = cv2.VideoCapture(str(path))
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        frames = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if not capture.isOpened() or fps <= 0 or frames <= 0:
            raise ValueError(f"无法读取视频时长: {path}")
        duration = frames / fps
        if sample_times is None:
            count = max(1, max_frames)
            times = [(i + 0.5) * duration / count for i in range(count)]
        else:
            times = sample_times
        if any(t < 0 or t >= duration for t in times):
            raise ValueError(f"采样时间必须落在 [0, {duration:g}) 内: {path}")
        images = []
        for t in times:
            capture.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, frame = capture.read()
            if not ok:
                raise ValueError(f"无法读取视频采样帧 {t:g}s: {path}")
            images.append(Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGBA)))
        return images
    finally:
        capture.release()


def _load_visual_source(
    path: Path,
    *,
    max_frames: int,
    sample_times: list[float] | None = None,
) -> list[Image.Image]:
    if path.is_dir():
        frames = _load_dir(path)
    elif path.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv"}:
        return _load_video(path, max_frames=max_frames, sample_times=sample_times)
    else:
        frames = _load_gif(path)
    return [frames[i] for i in _uniform_indices(len(frames), max_frames)]


def make_contact_sheet(
    frames: list[Image.Image],
    *,
    columns: int = 8,
    pad: int = 4,
    bg: tuple[int, int, int, int] = (40, 40, 40, 255),
    label: bool = True,
    background: str = "checkerboard",
) -> Image.Image:
    if not frames:
        raise ValueError("no frames")
    cell_w = max(f.width for f in frames)
    cell_h = max(f.height for f in frames)
    cols = max(1, min(columns, len(frames)))
    rows = int(math.ceil(len(frames) / cols))
    label_h = 14 if label else 0
    sheet = Image.new(
        "RGB",
        (cols * (cell_w + pad) + pad, rows * (cell_h + pad + label_h) + pad),
        (245, 245, 245) if background == "light" else bg[:3],
    )
    draw = ImageDraw.Draw(sheet)
    if background == "checkerboard":
        for y in range(0, sheet.height, 8):
            for x in range(0, sheet.width, 8):
                color = (205, 205, 205) if (x // 8 + y // 8) % 2 else (245, 245, 245)
                draw.rectangle((x, y, x + 7, y + 7), fill=color)
    for i, fr in enumerate(frames):
        r, c = divmod(i, cols)
        x = pad + c * (cell_w + pad)
        y = pad + r * (cell_h + pad + label_h)
        # 底部对齐放入 cell
        ox = x + (cell_w - fr.width) // 2
        oy = y + label_h + (cell_h - fr.height)
        base = sheet.crop((ox, oy, ox + fr.width, oy + fr.height)).convert("RGBA")
        preview = Image.alpha_composite(base, fr.convert("RGBA")).convert("RGB")
        sheet.paste(preview, (ox, oy))
        if label:
            draw.text((x + 2, y), str(i), fill=(220, 220, 220) if background == "dark" else (100, 100, 100))
    return sheet


def make_grouped_contact_sheet(
    groups: list[tuple[str, list[Image.Image]]],
    *,
    columns: int = 6,
    thumbnail_size: int = 112,
    pad: int = 6,
    background: str = "checkerboard",
) -> Image.Image:
    """将多条 source 的小型总览按 source 名纵向合并，供一次展示确认。"""
    if not groups:
        raise ValueError("no source groups")
    if thumbnail_size < 16:
        raise ValueError("thumbnail_size 不能小于 16")
    rendered: list[tuple[str, Image.Image]] = []
    for label, frames in groups:
        if not frames:
            raise ValueError(f"source 无帧: {label}")
        thumbs: list[Image.Image] = []
        for frame in frames:
            thumb = frame.copy()
            thumb.thumbnail((thumbnail_size, thumbnail_size), Image.Resampling.LANCZOS)
            thumbs.append(thumb)
        rendered.append((label, make_contact_sheet(thumbs, columns=columns, pad=pad, background=background)))

    header_h = 18
    width = max(image.width for _, image in rendered) + pad * 2
    height = sum(header_h + image.height + pad for _, image in rendered) + pad
    output = Image.new("RGB", (width, height), (28, 28, 28))
    draw = ImageDraw.Draw(output)
    y = pad
    for label, image in rendered:
        draw.text((pad, y), label, fill=(235, 235, 235))
        y += header_h
        output.paste(image, (pad, y))
        y += image.height + pad
    return output


def _parse_source(value: str) -> tuple[str, Path]:
    label, separator, raw_path = value.partition("=")
    if not separator or not label.strip() or not raw_path.strip():
        raise ValueError("--source 格式必须为 source_id=path")
    return label.strip(), Path(raw_path.strip())


def _parse_sample_times(value: str | None) -> list[float] | None:
    if value is None:
        return None
    result = [float(part.strip()) for part in value.split(",") if part.strip()]
    if not result:
        raise ValueError("--sample-times 至少需要一个秒数")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Build a contact sheet for visual QA")
    ap.add_argument("--input", help="GIF 或帧目录")
    ap.add_argument("--spritesheet")
    ap.add_argument("--video", help="单个 source video；可配合 --sample-times 做低清切点预检")
    ap.add_argument(
        "--source",
        action="append",
        help="重复指定 source_id=GIF/目录/视频，将多个 source 合并为一张小型总览图",
    )
    ap.add_argument("--frames", type=int)
    ap.add_argument("--columns", type=int, default=8)
    ap.add_argument("--row", type=int, default=0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max-frames", type=int, default=48, help="过多则均匀抽样")
    ap.add_argument("--max-per-source", type=int, default=12, help="--source 每条 source 最多抽样帧数")
    ap.add_argument("--thumbnail-size", type=int, default=112, help="--source 总览的单帧最大边长")
    ap.add_argument("--sample-times", help="--video 的逗号分隔秒数，例如 0,1.92,2,2.08")
    ap.add_argument("--sheet-columns", type=int, default=8, help="contact sheet 列数")
    ap.add_argument("--background", choices=("checkerboard", "light", "dark"), default="checkerboard", help="仅预览底色；输出不透明 RGB，原始透明素材不变")
    args = ap.parse_args()

    if args.thumbnail_size < 16:
        print("--thumbnail-size 不能小于 16", file=sys.stderr)
        return 2
    source_modes = int(bool(args.input)) + int(bool(args.spritesheet)) + int(bool(args.video)) + int(bool(args.source))
    if source_modes != 1:
        print("须且只能指定其一：--input、--spritesheet、--video 或 --source", file=sys.stderr)
        return 2

    if args.source:
        try:
            groups = [
                (label, _load_visual_source(path, max_frames=args.max_per_source))
                for label, path in (_parse_source(value) for value in args.source)
            ]
        except (ValueError, OSError) as exc:
            print(f"--source 读取失败: {exc}", file=sys.stderr)
            return 2
        img = make_grouped_contact_sheet(
            groups,
            columns=args.sheet_columns,
            thumbnail_size=args.thumbnail_size,
            background=args.background,
        )
    elif args.video:
        try:
            frames = _load_video(
                Path(args.video),
                max_frames=args.max_frames,
                sample_times=_parse_sample_times(args.sample_times),
            )
        except (ValueError, OSError) as exc:
            print(f"--video 读取失败: {exc}", file=sys.stderr)
            return 2
        thumbs: list[Image.Image] = []
        for frame in frames:
            thumb = frame.copy()
            thumb.thumbnail((args.thumbnail_size, args.thumbnail_size), Image.Resampling.LANCZOS)
            thumbs.append(thumb)
        img = make_contact_sheet(thumbs, columns=args.sheet_columns, background=args.background)
    elif args.input:
        if args.sample_times:
            print("--sample-times 仅适用于 --video", file=sys.stderr)
            return 2
        p = Path(args.input)
        frames = _load_dir(p) if p.is_dir() else _load_gif(p)
    else:
        if not args.frames:
            print("--spritesheet 需要 --frames", file=sys.stderr)
            return 2
        frames = _load_sheet(Path(args.spritesheet), args.frames, args.columns, args.row)
        if args.sample_times:
            print("--sample-times 仅适用于 --video", file=sys.stderr)
            return 2

    if not args.source and not args.video:
        frames = [frames[i] for i in _uniform_indices(len(frames), args.max_frames)]
        img = make_contact_sheet(frames, columns=args.sheet_columns, background=args.background)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
