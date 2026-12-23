#!/usr/bin/env python3
"""Prune frames from a frame sequence directory (in-script cleanup).

All frame-level cleanup (keeping a re-cut loop window, discarding rejected
frames) MUST go through this script so
the operation is recorded as one auditable action. By default selected files
are moved into a recoverable trash directory; ``--permanent`` is an explicit
opt-in for hosts that allow irreversible deletion. Running ``rm`` per file in
the agent loop breaks the pipeline into pieces and bypasses the report.

Selection flags can be combined and are applied in this order:
  1. ``--drop-first N``  — delete the first N files of the current sequence
     (sorted by name).
  2. ``--keep-frames f_0004,f_0009`` — keep only these frame ids (delete rest).
  3. ``--keep-range f_0039:f_0071`` — keep only ids within [start, end]
     (inclusive, lexicographic order of the ids as given), delete the rest.
  4. ``--drop-frames f_0001,f_0002`` — delete exactly these frame ids.

By default selected files are moved to a recoverable trash directory next to
``--frames-dir``. ``--permanent`` is an explicit opt-in for hosts that allow
permanent deletion. Only ``*.png`` files directly inside ``--frames-dir`` are
targeted (no recursion). Output JSON: counts and full file lists of what was
moved/deleted, for auditability.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

FRAME_NAME = re.compile(r"^f_\d{4,}\.(png|PNG)$")


def _emit(payload: dict, json_path: Path | None = None) -> int:
    text = json.dumps(payload, ensure_ascii=False)
    print(text)
    if json_path is not None:
        json_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.write_text(text + "\n", encoding="utf-8")
    return 0 if payload.get("status") == "ok" else 2


def _default_trash_dir(frames_dir: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return frames_dir.parent / ".prune-trash" / f"{frames_dir.name}-{stamp}"


def _resolve_trash_dir(frames_dir: Path, requested: str | None) -> Path:
    trash_dir = Path(requested) if requested else _default_trash_dir(frames_dir)
    frames_root = frames_dir.resolve()
    trash_root = trash_dir.resolve()
    try:
        trash_root.relative_to(frames_root)
    except ValueError:
        return trash_dir
    raise ValueError("--trash-dir 不能位于 --frames-dir 内，避免回收目录被再次处理")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="序列帧清理（脚本内执行，默认可恢复移动）")
    ap.add_argument("--frames-dir", required=True, help="帧序列目录（仅处理其中 f_NNNN.png）")
    ap.add_argument("--drop-first", type=int, default=0, metavar="N",
                    help="删除当前序列（按文件名排序）的前 N 帧")
    ap.add_argument("--keep-frames", default="", help="仅保留这些帧 id，逗号分隔，如 f_0004,f_0009")
    ap.add_argument("--keep-range", default="", metavar="START:END",
                    help="仅保留此闭区间的帧 id，如 f_0039:f_0071")
    ap.add_argument("--drop-frames", default="", help="精确删除这些帧 id，逗号分隔")
    ap.add_argument("--dry-run", action="store_true", help="只报告将删除的文件，不实际删除")
    ap.add_argument("--json", dest="json_path", default="", help="将 JSON 报告写入指定路径")
    ap.add_argument(
        "--trash-dir",
        default="",
        help="可恢复删除的目标目录；省略时使用 frames-dir 旁的 .prune-trash",
    )
    ap.add_argument(
        "--permanent",
        action="store_true",
        help="永久删除而不是移入回收目录（需宿主允许，谨慎使用）",
    )
    args = ap.parse_args(argv)
    json_path = Path(args.json_path) if args.json_path else None

    frames_dir = Path(args.frames_dir)
    if not frames_dir.is_dir():
        return _emit({"status": "fail", "error": f"目录不存在: {frames_dir}"}, json_path)

    current = sorted(p for p in frames_dir.iterdir() if p.is_file() and FRAME_NAME.match(p.name))
    if not current:
        return _emit({"status": "fail", "error": "目录中没有 f_NNNN.png 帧文件"}, json_path)

    to_delete: set[Path] = set()

    if args.drop_first > 0:
        to_delete.update(current[: args.drop_first])

    if args.keep_frames:
        keep_ids = {x.strip() for x in args.keep_frames.split(",") if x.strip()}
        keep_ids = {i if i.endswith(".png") else i + ".png" for i in keep_ids}
        to_delete.update(p for p in current if p.name not in keep_ids)

    if args.keep_range:
        start, sep, end = args.keep_range.partition(":")
        start, end = start.strip(), end.strip()
        if not sep or not re.fullmatch(r"f_\d{4,}", start) or not re.fullmatch(r"f_\d{4,}", end):
            return _emit({"status": "fail", "error": "--keep-range 需要 START:END 帧标识形式，如 f_0003:f_0057"}, json_path)
        available = {p.stem for p in current}
        if start not in available or end not in available:
            return _emit({"status": "fail", "error": "--keep-range 的起止帧必须存在于指定目录"}, json_path)
        if int(start[2:]) > int(end[2:]):
            return _emit({"status": "fail", "error": "--keep-range 起始帧不能晚于结束帧"}, json_path)
        to_delete.update(p for p in current if not (int(start[2:]) <= int(p.stem[2:]) <= int(end[2:])))

    if args.drop_frames:
        drop_ids = {x.strip() for x in args.drop_frames.split(",") if x.strip()}
        drop_ids = {i if i.endswith(".png") else i + ".png" for i in drop_ids}
        to_delete.update(p for p in current if p.name in drop_ids)

    if len(to_delete) == len(current):
        return _emit({"status": "fail", "error": "筛选后没有保留帧，已拒绝清空序列"}, json_path)

    if not to_delete:
        return _emit({
            "status": "ok",
            "frames_dir": str(frames_dir),
            "deletion_mode": "permanent" if args.permanent else "trash",
            "deleted": [],
            "deleted_count": 0,
            "remaining_count": len(current),
            "note": "无匹配删除项",
        }, json_path)

    trash_dir: Path | None = None
    moved: dict[str, str] = {}
    if not args.dry_run:
        if args.permanent:
            for p in sorted(to_delete):
                p.unlink()
        else:
            try:
                trash_dir = _resolve_trash_dir(frames_dir, args.trash_dir or None)
            except ValueError as exc:
                return _emit({"status": "fail", "error": str(exc)}, json_path)
            trash_dir.mkdir(parents=True, exist_ok=True)
            for p in sorted(to_delete):
                destination = trash_dir / p.name
                shutil.move(str(p), str(destination))
                moved[p.name] = str(destination)

    remaining = [p.name for p in current if p not in to_delete]
    payload = {
        "status": "ok",
        "frames_dir": str(frames_dir),
        "dry_run": bool(args.dry_run),
        "deletion_mode": "permanent" if args.permanent else "trash",
        "deleted": [p.name for p in sorted(to_delete)],
        "deleted_count": len(to_delete),
        "remaining": remaining,
        "remaining_count": len(remaining),
    }
    if trash_dir is not None:
        payload["trash_dir"] = str(trash_dir)
        payload["moved"] = moved
    return _emit(payload, json_path)


if __name__ == "__main__":
    sys.exit(main())
