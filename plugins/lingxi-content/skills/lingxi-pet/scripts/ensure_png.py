#!/usr/bin/env python3
"""Ensure a candidate image is a real PNG (magic bytes match the extension).

The image generation backend may return JPEG-encoded data. Saving it under a
``.png`` name works locally (viewers and Pillow sniff magic bytes), but the
video task upload endpoint verifies the file header against the extension and
rejects the file ("文件内容与扩展名不匹配或文件头无效"). Run this script on
every locally generated candidate image right after saving it, before showing
it to the user or submitting any video job.

Output is a JSON object on stdout:
  {"status": "ok", "path": ..., "format": "PNG"}
  {"status": "reencoded", "path": ..., "from": "JPEG"}
  {"status": "fail", "path": ..., "error": ...}

Exit code is 0 for "ok"/"reencoded" and 2 for "fail". The script is idempotent.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    print(json.dumps({"status": "fail", "error": "Pillow 未安装"}))
    sys.exit(2)


def _emit(payload: dict) -> int:
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if payload.get("status") in ("ok", "reencoded") else 2


def ensure_png(path: Path) -> dict:
    if not path.is_file():
        return {"status": "fail", "path": str(path), "error": "文件不存在"}

    try:
        with Image.open(path) as image:
            detected = (image.format or "").upper()
            if detected == "PNG":
                return {"status": "ok", "path": str(path), "format": "PNG"}
            # Re-encode to a real PNG: load pixels via a copy, save as PNG.
            image.load()
            rgb = image.convert("RGB")
            rgb.save(path, format="PNG")
            return {"status": "reencoded", "path": str(path), "from": detected or "UNKNOWN"}
    except Exception as exc:  # unreadable / truncated / not an image
        return {"status": "fail", "path": str(path), "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="校验候选图为真 PNG，必要时原地重编码")
    parser.add_argument("--path", required=True, help="候选图路径（可相对 workspace）")
    args = parser.parse_args(argv)

    return _emit(ensure_png(Path(args.path)))


if __name__ == "__main__":
    sys.exit(main())
