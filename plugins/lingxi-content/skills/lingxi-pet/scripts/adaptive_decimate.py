#!/usr/bin/env python3
"""自适应减帧：按内容变化量（SSIM 差异）而非时间均匀抽帧。

输入全帧 PNG 序列，输出最小帧集（相邻保留帧的累计差异 <= epsilon）
+ 每帧时长信息（JSON）。SSIM 不可用时使用 NumPy 平均绝对差，仍按内容变化自适应减帧。
"""
import argparse
import json
import math
import re
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

try:
    from skimage.metrics import structural_similarity as ssim
    HAS_SKIMAGE = True
except Exception:
    HAS_SKIMAGE = False

Image.MAX_IMAGE_PIXELS = None


def load_gray(path: Path) -> np.ndarray:
    im = Image.open(path).convert("L")
    w, h = im.size
    if max(w, h) > 512:  # 差异度量用低清即可，加速
        scale = 512 / max(w, h)
        im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))))
    return np.asarray(im, dtype=np.uint8)


def frame_diff(a: np.ndarray, b: np.ndarray) -> float:
    """相邻帧差异：1 - SSIM，范围 [0,1]，越大变化越大。"""
    if HAS_SKIMAGE:
        return float(1.0 - ssim(a, b))
    return float(np.abs(a.astype(int) - b.astype(int)).mean() / 255.0)


def greedy_select(diffs: list, epsilon: float, max_gap: int) -> list:
    """贪心选择：累计差异达到 epsilon 才收下当前帧；同时保证相邻保留帧
    间隔不超过 max_gap（对应 min-fps 下限）。首尾帧必选。"""
    n = len(diffs) + 1
    selected = [0]
    acc = 0.0
    for i in range(1, n):
        acc += diffs[i - 1]
        is_last = i == n - 1
        gap_ok = i - selected[-1] >= max_gap
        if acc >= epsilon or gap_ok or is_last:
            selected.append(i)
            acc = 0.0
    return selected


def uniform_select(n: int, stride: int) -> list:
    sel = list(range(0, n, stride))
    if n - 1 not in sel:
        sel.append(n - 1)
    return sel


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--frames-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--json", dest="json_path", required=True)
    ap.add_argument("--method", choices=["ssim", "uniform"], default="ssim")
    ap.add_argument("--epsilon", type=float, default=0.08,
                    help="相邻保留帧允许的最大累计差异 (1-SSIM)")
    ap.add_argument("--min-fps", type=float, default=8.0,
                    help="最低帧率下限，防止安静段帧间隔过大")
    ap.add_argument("--stride", type=int, default=3,
                    help="uniform 保底方案的抽取步长")
    ap.add_argument("--source-fps", type=float, default=24.0)
    ap.add_argument("--keep-indices", default="",
                    help="强制保留的帧序号，逗号分隔（细节帧如眨眼）")
    ap.add_argument(
        "--keep-times",
        default="",
        help="兼容参数：按秒指定强制保留点，逗号分隔；按 source-fps 四舍五入为帧号",
    )
    ap.add_argument("--keep-time-origin", choices=("sequence", "source"), default="sequence",
                    help="keep-times 的时间原点：sequence 为当前序列；source 为原视频（f_0001=0 秒）")
    args = ap.parse_args()
    if not math.isfinite(args.source_fps) or args.source_fps <= 0:
        ap.error("--source-fps 必须是正有限数")

    frames_dir = Path(args.frames_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    Path(args.json_path).parent.mkdir(parents=True, exist_ok=True)

    frames = sorted(p for p in frames_dir.iterdir()
                    if p.suffix.lower() == ".png")
    if not frames:
        raise SystemExit(f"no PNG frames in {frames_dir}")
    n = len(frames)
    keep = {int(x) for x in args.keep_indices.split(",") if x.strip()}
    requested_times = [float(x) for x in args.keep_times.split(",") if x.strip()]
    if any(not math.isfinite(t) or t < 0 for t in requested_times):
        ap.error("--keep-times 必须是非负有限秒数")
    keep_times = {round(t * args.source_fps) for t in requested_times}
    time_mapping = []
    if args.keep_time_origin == "source":
        source_positions = {}
        for index, path in enumerate(frames):
            if not re.fullmatch(r"f_\d{4,}", path.stem):
                ap.error("source 时间映射要求 f_NNNN 帧名，原视频首帧为 f_0001")
            source_positions[int(path.stem[2:]) - 1] = index
        mapped_indices = set()
        for t in requested_times:
            source_index = round(t * args.source_fps)
            if source_index not in source_positions:
                ap.error(f"原视频 {t:g}s 对应的 f_{source_index + 1:04d} 不在当前序列中；可能已裁去")
            index = source_positions[source_index]
            mapped_indices.add(index)
            time_mapping.append({"requested_time_sec": t, "frame_id": frames[index].stem,
                                 "sequence_index": index, "source_time_sec": source_index / args.source_fps})
        keep_times = mapped_indices
    keep.update(keep_times)
    keep = {i for i in keep if 0 <= i < n}

    if args.method == "ssim":
        grays = [load_gray(p) for p in frames]
        diffs = [frame_diff(grays[i], grays[i + 1]) for i in range(n - 1)]
        # 差异累计曲线贪心选择
        max_gap = max(1, int(round(args.source_fps / args.min_fps)))
        selected = greedy_select(diffs, args.epsilon, max_gap)
        metric = {
            "method": "ssim" if HAS_SKIMAGE else "mean-absolute-difference",
            "diffs": [round(d, 5) for d in diffs],
            "epsilon": args.epsilon,
            "max_gap_frames": max_gap,
        }
    else:
        selected = uniform_select(n, args.stride)
        metric = {"method": "uniform", "stride": args.stride}

    selected = sorted(set(selected) | keep | {0, n - 1})

    # Source coordinates preserve time gaps even when the input filenames skip frames.
    coordinates = ([int(path.stem[2:]) - 1 for path in frames]
                   if args.keep_time_origin == "source" else list(range(n)))
    span_frames = coordinates[-1] - coordinates[0] + 1
    durations = []
    for j, idx in enumerate(selected):
        if j + 1 < len(selected):
            gap = coordinates[selected[j + 1]] - coordinates[idx]
        else:  # 循环：回到首帧
            gap = coordinates[-1] + 1 - coordinates[idx]
        durations.append(round(gap / args.source_fps, 4))

    for idx in selected:
        shutil.copy2(frames[idx], out_dir / frames[idx].name)

    result = {
        "source_dir": str(frames_dir),
        "source_frame_count": n,
        "source_fps": args.source_fps,
        "selected_indices": selected,
        "selected_frame_count": len(selected),
        "frame_durations_sec": durations,
        "effective_fps": round(len(selected) / (span_frames / args.source_fps), 2),
        "forced_keep_indices": sorted(keep),
        "forced_keep_times_sec": ([round(item["source_time_sec"], 6) for item in time_mapping]
                                  if args.keep_time_origin == "source" else
                                  [round(index / args.source_fps, 6) for index in sorted(keep_times)]),
        "keep_time_origin": args.keep_time_origin,
        "forced_keep_time_mapping": time_mapping,
        "metric": metric,
        "fallback_used": not (HAS_SKIMAGE and args.method == "ssim"),
    }
    Path(args.json_path).write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"decimated {n} -> {len(selected)} frames "
          f"(effective {result['effective_fps']} fps) -> {out_dir}")


if __name__ == "__main__":
    main()
