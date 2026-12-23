#!/usr/bin/env python3
"""Select an official pet's canonical reference, falling back to idle media."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image


# A file explicitly named reference/baseline is a character contract.  Idle is
# animation media and therefore only a fallback when no such contract exists.
CANONICAL_NAMES = ("reference.png", "reference.webp", "baseline.png", "baseline.webp")


def _save_first_image_frame(source: Path, target: Path) -> None:
    with Image.open(source) as image:
        image.seek(0)
        image.load()
        # Official idle sprites commonly have transparent padding.  Composite
        # only the exported candidate; source media is never modified.
        if "A" in image.getbands():
            background = Image.new("RGBA", image.size, "white")
            background.alpha_composite(image.convert("RGBA"))
            image = background.convert("RGB")
        else:
            image = image.convert("RGB")
        target.parent.mkdir(parents=True, exist_ok=True)
        image.save(target, format="PNG")


def select_official_reference(official_dir: Path, workspace: Path) -> dict:
    official_dir = official_dir.expanduser().resolve(strict=True)
    workspace = workspace.expanduser().resolve(strict=True)
    if not official_dir.is_dir():
        raise ValueError("official-dir 不是目录")
    if not workspace.is_dir():
        raise ValueError("workspace 不是目录")
    selected = next((official_dir / name for name in CANONICAL_NAMES if (official_dir / name).is_file()), None)
    target = workspace / "reference" / "candidates" / "official-reference.png"
    if selected:
        _save_first_image_frame(selected, target)
        return {"source": str(selected), "candidate": str(target), "kind": "official_reference"}
    idle_webp = official_dir / "idle.webp"
    if idle_webp.is_file():
        _save_first_image_frame(idle_webp, target)
        return {"source": str(idle_webp), "candidate": str(target), "kind": "idle_fallback"}
    idle_mov = official_dir / "idle.mov"
    if idle_mov.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            ["ffmpeg", "-y", "-i", str(idle_mov), "-frames:v", "1", str(target)],
            capture_output=True, text=True, check=False,
        )
        if completed.returncode == 0 and target.is_file():
            return {"source": str(idle_mov), "candidate": str(target), "kind": "idle_fallback"}
        # 失败时保留候选残片用于诊断；后续重试的 ffmpeg -y 会覆盖它。
        # 不让清理权限错误取代真正的提帧错误。
        detail = completed.stderr.strip().splitlines()[-1] if completed.stderr.strip() else "ffmpeg 未能提取首帧"
        raise ValueError(f"无法从 idle.mov 提取基准图：{detail}")
    raise ValueError("official/ 中未找到 reference/baseline 或 idle 素材")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="优先取官方基准图，缺失时才从 idle 素材提首帧")
    parser.add_argument("--official-dir", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = select_official_reference(args.official_dir, args.workspace)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
