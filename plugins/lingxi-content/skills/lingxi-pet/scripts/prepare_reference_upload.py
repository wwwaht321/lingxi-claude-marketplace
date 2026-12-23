#!/usr/bin/env python3
"""Prepare a video-compatible copy of an adopted reference image.

The adopted image remains the visual source of truth.  A copy is written only
when the upload endpoint needs a PNG or requires the shortest edge to be at
least 300 pixels.  The copy stays inside the workspace and is never written
to the pet's ``user/`` directory.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import uuid
from pathlib import Path

from PIL import Image


MIN_VIDEO_REFERENCE_SIDE = 300


def _workspace_path(path: Path, workspace: Path) -> Path:
    candidate = path.expanduser()
    if not candidate.is_absolute():
        candidate = workspace / candidate
    candidate = candidate.resolve(strict=True)
    candidate.relative_to(workspace)
    if not candidate.is_file():
        raise ValueError("基准图不是普通文件")
    return candidate


def _png_dimensions(path: Path) -> tuple[bool, int, int]:
    try:
        with Image.open(path) as image:
            return (image.format == "PNG", image.width, image.height)
    except OSError as exc:
        raise ValueError(f"无法读取基准图：{exc}") from exc


def _derived_path(source: Path, workspace: Path) -> Path:
    token = hashlib.sha256(source.read_bytes()).hexdigest()[:16]
    return workspace / "reference" / "upload" / f"{source.stem}-{token}-video.png"


def _atomic_save(image: Image.Image, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + f".{uuid.uuid4().hex}.tmp")
    image.save(temporary, format="PNG")
    os.replace(temporary, target)


def prepare_reference_upload(source: Path, workspace: Path, *, min_side: int = MIN_VIDEO_REFERENCE_SIDE) -> dict:
    """Return the original PNG when usable, otherwise create an upload copy."""
    if isinstance(min_side, bool) or not isinstance(min_side, int) or min_side < 1:
        raise ValueError("min_side 必须是正整数")
    workspace = workspace.expanduser().resolve(strict=True)
    source = _workspace_path(source, workspace)
    is_png, width, height = _png_dimensions(source)
    reasons = []
    if not is_png:
        reasons.append("format")
    if min(width, height) < min_side:
        reasons.append("min_side")
    if not reasons:
        return {
            "source": str(source), "path": str(source), "adapted": False,
            "sourceSize": [width, height], "uploadSize": [width, height], "reasons": [],
        }

    target = _derived_path(source, workspace)
    with Image.open(source) as image:
        image.load()
        scale = max(1.0, min_side / min(image.width, image.height))
        target_size = (round(image.width * scale), round(image.height * scale))
        if target_size != image.size:
            image = image.resize(target_size, Image.Resampling.LANCZOS)
        # PNG retains alpha if the original had it; this is an upload-format
        # conversion, not a change to the adopted character reference.
        if image.mode not in {"RGB", "RGBA", "L", "LA"}:
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
        _atomic_save(image, target)
    return {
        "source": str(source), "path": str(target), "adapted": True,
        "sourceSize": [width, height], "uploadSize": list(target_size), "reasons": reasons,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="为视频提交准备基准图兼容副本，不改写已采用原图")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--min-side", type=int, default=MIN_VIDEO_REFERENCE_SIDE)
    args = parser.parse_args(argv)
    try:
        result = prepare_reference_upload(args.source, args.workspace, min_side=args.min_side)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
