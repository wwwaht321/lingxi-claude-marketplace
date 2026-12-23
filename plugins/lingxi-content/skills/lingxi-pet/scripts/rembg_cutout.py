#!/usr/bin/env python3
"""批量 rembg 抠图：对帧目录逐帧语义分割，输出透明 PNG 序列。

默认模型 isnet-general-use，缓存遵循 rembg 的 U2NET_HOME（默认 ~/.u2net）。
回退前运行 bootstrap.py --profile rembg --prepare-model，下载并验证可加载。
session 只加载一次，禁止逐帧重建。

并行：--workers N 用线程池并发处理帧（onnxruntime session 并发推理线程
安全；每帧独立，输出按帧名落盘，与串行结果逐字节一致）。--workers 1
保持纯串行，行为与旧版完全相同。多视频并行用 rembg_batch.py。
"""
import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import os

from PIL import Image
from rembg import remove, new_session
from dependency_profiles import DEFAULT_MODEL

Image.MAX_IMAGE_PIXELS = None


def process_frame(session, args, fp: Path, out_dir: Path) -> dict:
    t1 = time.time()
    im = Image.open(fp)
    out = remove(
        im, session=session,
        alpha_matting=args.alpha_matting,
        alpha_matting_foreground_threshold=args.fg_threshold,
        alpha_matting_background_threshold=args.bg_threshold,
        alpha_matting_erode_size=args.erode,
    )
    out.save(out_dir / fp.name)
    return {"frame": fp.name, "seconds": round(time.time() - t1, 2)}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--alpha-matting", action="store_true", default=True)
    ap.add_argument("--no-alpha-matting", dest="alpha_matting",
                    action="store_false")
    ap.add_argument("--fg-threshold", type=int, default=240)
    ap.add_argument("--bg-threshold", type=int, default=15)
    ap.add_argument("--erode", type=int, default=10)
    ap.add_argument("--workers", type=int, default=1,
                    help="帧级并发线程数；1=串行（默认）。单进程共享一份模型，"
                         "内存几乎不随 workers 增长")
    ap.add_argument("--json", dest="json_path", default="")
    args = ap.parse_args()

    frames_dir = Path(args.frames_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    frames = sorted(p for p in frames_dir.iterdir()
                    if p.suffix.lower() == ".png")
    if not frames:
        raise SystemExit(f"no PNG frames in {frames_dir}")
    if args.workers < 1:
        raise SystemExit("--workers must be >= 1")

    t0 = time.time()
    session = new_session(args.model)

    done: dict[str, dict] = {}
    failed: list[str] = []
    if args.workers == 1:
        for i, fp in enumerate(frames, 1):
            try:
                entry = process_frame(session, args, fp, out_dir)
            except Exception as exc:
                print(f"[{i}/{len(frames)}] {fp.name} FAILED: {exc}",
                      file=sys.stderr, flush=True)
                failed.append(fp.name)
                continue
            done[fp.name] = entry
            print(f"[{i}/{len(frames)}] {fp.name} {entry['seconds']}s",
                  flush=True)
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(process_frame, session, args, fp, out_dir): fp
                       for fp in frames}
            ordered = sorted(futures.items(), key=lambda kv: kv[1].name)
            for i, (fut, fp) in enumerate(ordered, 1):
                try:
                    entry = fut.result()
                except Exception as exc:
                    print(f"[{i}/{len(frames)}] {fp.name} FAILED: {exc}",
                          file=sys.stderr, flush=True)
                    failed.append(fp.name)
                    continue
                done[fp.name] = entry
                print(f"[{i}/{len(frames)}] {fp.name} {entry['seconds']}s",
                      flush=True)

    total = time.time() - t0
    stats = {
        "frames_dir": str(frames_dir),
        "out_dir": str(out_dir),
        "model": args.model,
        "alpha_matting": args.alpha_matting,
        "fg_threshold": args.fg_threshold,
        "bg_threshold": args.bg_threshold,
        "erode_size": args.erode,
        "workers": args.workers,
        "frame_count": len(frames),
        "failed": failed,
        "total_seconds": round(total, 1),
        "avg_seconds_per_frame": round(total / len(frames), 2),
        "frames": [done[name] for name in sorted(done)],
    }
    if args.json_path:
        Path(args.json_path).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_path).write_text(
            json.dumps(stats, ensure_ascii=False, indent=2),
            encoding="utf-8")
    print(f"cutout done: {len(done)}/{len(frames)} frames, {total:.1f}s total, "
          f"{stats['avg_seconds_per_frame']}s/frame -> {out_dir}")
    # onnxruntime 原生线程在解释器 teardown 时可能触发
    # "recursive_mutex lock failed" 崩溃（帧已全部落盘、仅退出段失败），
    # 因此正常路径用 os._exit 跳过 C++ 析构。
    sys.stdout.flush()
    sys.stderr.flush()
    if failed:
        print(f"failed frames: {', '.join(sorted(failed))}", file=sys.stderr)
        os._exit(1)
    os._exit(0)


if __name__ == "__main__":
    main()
