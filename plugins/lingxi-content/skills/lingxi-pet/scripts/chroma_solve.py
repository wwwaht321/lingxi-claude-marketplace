#!/usr/bin/env python3
"""
色键参数自动求解（阴影残留 + 主体空洞双指标）
============================================
对减帧后的帧序列做小网格搜索（hue 窗固定为计划色环；搜索 sat × val），
按「保守优先」（sat+val 降序）找到第一个「残留达标且空洞达标」的组合；
全部组合无解时判 no-solution，建议直接走 rembg 回退（不再人工试错）。

用法：
  python chroma_solve.py --frames-dir "{workspace}/decimated/idle" \
    --hue-range 75-105 \
    --frame-durations "{workspace}/qa/idle/decimate.json" \
    --grid-out "{workspace}/qa/idle/chroma-grid.png" \
    --profile-out "{workspace}/qa/chroma-idle-solved.json" \
    --out-dir "{workspace}/cutout/idle"

退出码：0 = 找到解；1 = 无解（建议 rembg）；2 = 输入/环境错误。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    from chroma_key_to_gif import (
        _frame_paths,
        chroma_key_remove,
        extract_png_sequence,
        load_frame_durations,
        parse_hue_range,
    )
    from chroma_quality import evaluate_frames, hole_metrics, residual_metrics
except ImportError:  # 同目录直跑 / 包内导入兼容
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from chroma_key_to_gif import (
        _frame_paths,
        chroma_key_remove,
        extract_png_sequence,
        load_frame_durations,
        parse_hue_range,
    )
    from chroma_quality import evaluate_frames, hole_metrics, residual_metrics

try:
    import cv2
except ModuleNotFoundError:  # pragma: no cover - dependency-gated
    cv2 = None


# 搜索网格（保守优先排序：sat+val 降序，同和时 sat 高者优先）
GRID_SAT = (90, 80, 70, 60, 50)
GRID_VAL = (80, 70, 60, 50, 40, 30)
# 对比图展示档（3 列 × 2 行：列 = sat 90/70/50，行 = val 80/40）
GRID_DISPLAY = ((90, 80), (70, 80), (50, 80), (90, 40), (70, 40), (50, 40))

DEFAULT_SAMPLES = 9
DEFAULT_RESIDUAL_MAX = 0.005
DEFAULT_HOLE_MAX = 0.02
DEFAULT_SIZE = 480


def _search_combos() -> list[tuple[int, int]]:
    combos = [(sat, val) for sat in GRID_SAT for val in GRID_VAL]
    combos.sort(key=lambda sv: (-(sv[0] + sv[1]), -sv[0]))
    return combos


def _uniform_indices(total: int, want: int) -> list[int]:
    if total <= 0:
        return []
    if want >= total:
        return list(range(total))
    return [round(i * (total - 1) / (want - 1)) for i in range(want)]


def _load_sample_frames(paths: list[Path], indices: list[int]) -> list[np.ndarray]:
    frames = []
    for idx in indices:
        frames.append(np.asarray(Image.open(paths[idx]).convert("RGB")))
    return frames


def render_grid(
    mid_frame: np.ndarray,
    hue_range: tuple[int, int],
    out_path: str | Path,
    *,
    best: dict | None = None,
) -> Path:
    """把固定 6 档参数的抠图结果渲染为单张 3×2 网格对比图。"""
    cell = 240
    label_h = 26
    cols = 3
    rows = 2
    canvas = Image.new("RGB", (cell * cols, (cell + label_h) * rows), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    for idx, (sat, val) in enumerate(GRID_DISPLAY):
        rgba = chroma_key_remove(
            mid_frame, hue_range=hue_range, sat_min=sat, val_min=val
        )
        img = Image.fromarray(rgba)
        white = Image.new("RGB", img.size, (255, 255, 255))
        white.paste(img, mask=img.split()[3])
        thumb = white.resize((cell, cell), Image.LANCZOS)
        r, c = divmod(idx, cols)
        x0, y0 = c * cell, r * (cell + label_h)
        canvas.paste(thumb, (x0, y0))
        res = residual_metrics(rgba, hue_range)
        hole = hole_metrics(rgba)
        star = "* " if best and best["sat"] == sat and best["val"] == val else ""
        label = (
            f"{star}s{sat} v{val}  res {res['residual_ratio'] * 100:.2f}%  "
            f"hole {hole['hole_ratio'] * 100:.2f}%"
        )
        draw.text((x0 + 6, y0 + cell + 5), label, fill=(20, 20, 20), font=font)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        description="色键参数自动求解（阴影残留 + 主体空洞双指标；hue 窗固定为计划色环）"
    )
    ap.add_argument(
        "--frames-dir", type=Path, required=True,
        help="减帧后的帧目录（decimated/{jobId}）",
    )
    ap.add_argument(
        "--hue-range", required=True,
        help="计划色环 'min-max'（取自 screen-color.json 的 chroma_hue_arg）",
    )
    ap.add_argument(
        "--frame-durations", type=Path, default=None,
        help="adaptive_decimate JSON（全帧输出时保留可变帧时长）",
    )
    ap.add_argument(
        "--samples", type=int, default=DEFAULT_SAMPLES,
        help=f"评估采样帧数（默认 {DEFAULT_SAMPLES}）",
    )
    ap.add_argument(
        "--residual-max", type=float, default=DEFAULT_RESIDUAL_MAX,
        help=f"残留占比上限（默认 {DEFAULT_RESIDUAL_MAX}）",
    )
    ap.add_argument(
        "--hole-max", type=float, default=DEFAULT_HOLE_MAX,
        help=f"空洞占比上限（默认 {DEFAULT_HOLE_MAX}）",
    )
    ap.add_argument("--grid-out", type=Path, default=None, help="3×2 参数对比图输出路径")
    ap.add_argument("--profile-out", type=Path, default=None, help="求解审计 JSON 输出路径")
    ap.add_argument(
        "--out-dir", type=Path, default=None,
        help="用最优参数全帧输出 RGBA PNG 序列的目录（可选）",
    )
    ap.add_argument("--size", type=int, default=DEFAULT_SIZE, help=f"全帧输出尺寸（默认 {DEFAULT_SIZE}）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if cv2 is None:
        print("缺少 opencv-python：pip install opencv-python", file=sys.stderr)
        return 2
    if not args.frames_dir.is_dir():
        print(f"帧目录不存在: {args.frames_dir}", file=sys.stderr)
        return 2
    try:
        hue_range = parse_hue_range(args.hue_range)
        paths = _frame_paths(args.frames_dir)
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    frame_durations_sec = None
    if args.frame_durations:
        try:
            frame_durations_sec = load_frame_durations(args.frame_durations)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[错误] 无法读取 --frame-durations: {exc}", file=sys.stderr)
            return 2
        if len(frame_durations_sec) != len(paths):
            print(
                f"[错误] --frame-durations 有 {len(frame_durations_sec)} 项，"
                f"但帧目录有 {len(paths)} 帧",
                file=sys.stderr,
            )
            return 2

    indices = _uniform_indices(len(paths), args.samples)
    sample_frames = _load_sample_frames(paths, indices)

    combos = _search_combos()
    table: list[dict] = []
    best: dict | None = None
    for sat, val in combos:
        keyed = [
            chroma_key_remove(f, hue_range=hue_range, sat_min=sat, val_min=val)
            for f in sample_frames
        ]
        agg = evaluate_frames(keyed, hue_range)
        ok = (
            agg["residual_ratio_max"] <= args.residual_max
            and agg["hole_ratio_max"] <= args.hole_max
        )
        row = {
            "sat": sat,
            "val": val,
            "residual_ratio": agg["residual_ratio_max"],
            "hole_ratio": agg["hole_ratio_max"],
            "max_blob_px": agg["max_blob_px_max"],
            "max_hole_px": agg["max_hole_px_max"],
            "ok": ok,
        }
        table.append(row)
        if ok:
            best = row
            break

    verdict = "solved" if best else "no-solution"
    profile = {
        "version": 1,
        "mode": "chroma-solve",
        "source": {
            "framesDir": str(args.frames_dir.resolve()),
            "frameCount": len(paths),
            "sampleCount": len(indices),
            "sampleIndices": indices,
        },
        "key": {"hueRange": [int(hue_range[0]), int(hue_range[1])]},
        "search": {
            "satGrid": list(GRID_SAT),
            "valGrid": list(GRID_VAL),
            "residualMax": args.residual_max,
            "holeMax": args.hole_max,
            "evaluatedCombos": len(table),
        },
        "verdict": verdict,
        "best": best,
        "table": table,
        "createdAt": datetime.now(timezone.utc).isoformat(),
    }

    if args.profile_out:
        args.profile_out.parent.mkdir(parents=True, exist_ok=True)
        args.profile_out.write_text(
            json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if args.grid_out:
        mid = sample_frames[len(sample_frames) // 2]
        grid_path = render_grid(mid, hue_range, args.grid_out, best=best)
        if not args.json:
            print(f"  -> 参数对比图: {grid_path}")

    if args.out_dir and best:
        result = extract_png_sequence(
            args.frames_dir,
            args.out_dir,
            target_size=args.size,
            hue_range=hue_range,
            sat_min=best["sat"],
            val_min=best["val"],
            frame_durations_sec=frame_durations_sec,
        )
        if not args.json:
            print(f"  -> PNG 序列: {result['out_dir']}（{result['frames']} 帧）")

    if args.json:
        print(json.dumps(profile, ensure_ascii=False, indent=2))
    elif best:
        print(
            f"chroma_solve: solved  sat={best['sat']} val={best['val']}  "
            f"residual={best['residual_ratio'] * 100:.2f}%  "
            f"hole={best['hole_ratio'] * 100:.2f}%"
        )
    else:
        print(
            f"chroma_solve: no-solution（已评估 {len(table)} 组合均未达标）"
            "  -> 建议直接走 rembg 回退（rembg_batch.py / rembg_cutout.py），不再人工试错"
        )
    return 0 if best else 1


if __name__ == "__main__":
    raise SystemExit(main())
