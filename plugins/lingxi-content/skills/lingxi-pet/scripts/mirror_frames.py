#!/usr/bin/env python3
"""水平镜像 RGBA 帧目录，并核对文件名、帧数与透明度。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image


IMAGE_SUFFIXES = {".png"}


def _frames(root: Path) -> list[Path]:
    return sorted(
        path for path in root.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
    )


def mirror_frames(src: Path, dst: Path) -> dict:
    src = src.expanduser().resolve()
    dst = dst.expanduser().resolve()
    if src == dst:
        raise ValueError("--src 与 --dst 不能相同")
    if not src.is_dir():
        raise ValueError(f"源帧目录不存在：{src}")
    source_frames = _frames(src)
    if not source_frames:
        raise ValueError(f"源帧目录没有 PNG：{src}")

    dst.mkdir(parents=True, exist_ok=True)
    stale = [path for path in _frames(dst) if path.name not in {p.name for p in source_frames}]
    if stale:
        raise ValueError(f"目标目录含 {len(stale)} 个同批次外的帧；请先清理或更换目录")

    alpha_frames = 0
    transparent_pixels = 0
    for source in source_frames:
        with Image.open(source) as image:
            rgba = image.convert("RGBA")
            alpha = rgba.getchannel("A")
            extrema = alpha.getextrema()
            if extrema[0] < 255:
                alpha_frames += 1
                transparent_pixels += sum(alpha.histogram()[:255])
            mirrored = rgba.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            mirrored.save(dst / source.name, format="PNG")

    output_frames = _frames(dst)
    expected_names = [path.name for path in source_frames]
    actual_names = [path.name for path in output_frames]
    if actual_names != expected_names:
        raise RuntimeError("镜像后文件名或帧数不一致")
    if alpha_frames == 0 or transparent_pixels == 0:
        raise ValueError("源序列没有透明像素，拒绝生成桌宠镜像帧")

    return {
        "ok": True,
        "src": str(src),
        "dst": str(dst),
        "frameCount": len(source_frames),
        "alphaFrameCount": alpha_frames,
        "namesPreserved": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", required=True, type=Path, help="缩放后的 running_left 帧目录")
    parser.add_argument("--dst", required=True, type=Path, help="cutout256/running_right")
    parser.add_argument("--json", dest="json_path", type=Path, help="可选审计 JSON")
    args = parser.parse_args()
    try:
        report = mirror_frames(args.src, args.dst)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    if args.json_path:
        args.json_path.parent.mkdir(parents=True, exist_ok=True)
        args.json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
