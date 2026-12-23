#!/usr/bin/env python3
"""
视频背景色偏差门禁（色键流程）+ 素材质量预警
======================================
视频下载后、色键抠图前运行，一次给出三组结论：

1) 色偏门禁（HARD）：抽样若干帧的**边缘区域**像素，实测背景 hue
   （OpenCV H 0–179），与计划幕布色（`qa/screen-color.json` 的色族
   hue 窗中心或卡片 RGB）比较，环距超过容差（默认 15°）即判失败，
   须 redo-video，禁止带着偏色背景进色键。
2) 主体尺度（预警）：以「非背景色最大连通域」为主体，量其包围盒
   高度占画面比例（参考 70%–90%）；低于 `--subject-min-ratio`
   （默认 0.70）记 `subject-too-small` 预警。未检出主体（纯色画面或
   噪声级碎片）时跳过。
3) 背景纯度（预警）：边缘背景像素的色相离散度（环形标准差）与饱和度
   中位数；离散度超过 `--bg-hue-std-max`（默认 10）或饱和度中位数低于
   `--bg-sat-min`（默认 100）时记预警。

预警不改变退出码（0/1 仍由色偏门禁决定），但写入报告 `warnings` 字段，
须向用户展示并据此决定是否重拍。

用法：
  python check_screen_hue.py --video "{workspace}/downloads/idle.mp4" \
      --screen-color-json "{workspace}/qa/screen-color.json" \
      --json --out "{workspace}/qa/screen-hue-idle.json"

容差可调：--tolerance 15（OpenCV hue 环距度数）
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

try:
    import cv2
except ModuleNotFoundError:
    cv2 = None

try:
    from screen_palette import (
        SCREEN_PALETTE,
        hue_circular_distance,
        rgb_to_opencv_hsv,
    )
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from screen_palette import (
        SCREEN_PALETTE,
        hue_circular_distance,
        rgb_to_opencv_hsv,
    )

DEFAULT_SAMPLE_FRAMES = 5
DEFAULT_TOLERANCE = 15
DEFAULT_EDGE_RATIO = 0.08  # 每边取 8% 宽度的边缘环带
DEFAULT_SUBJECT_MIN_RATIO = 0.70  # 主体包围盒高度占比下限（低于记预警）
DEFAULT_BG_HUE_STD_MAX = 10.0  # 背景色相环形标准差上限（OpenCV H 度）
DEFAULT_BG_SAT_MIN = 100  # 背景饱和度中位数下限
SUBJECT_HUE_TOL = 25  # 主体判定时「背景色」的色相容差（与 chroma_quality 对齐）
SUBJECT_MIN_AREA_PX = 64  # 主体连通域最小面积（像素）
SUBJECT_MIN_AREA_RATIO = 0.005  # 主体连通域最小面积占比（低于视为噪声碎片）


def _planned_hue(data: dict) -> tuple[int, tuple[int, int]]:
    """从 screen-color.json 取计划 hue 中心与 hue 窗。"""
    family = data.get("family")
    if family and family in SCREEN_PALETTE:
        lo, hi = SCREEN_PALETTE[family]["hue_range"]
        return (lo + hi) // 2, (lo, hi)
    rgb = data.get("rgb")
    if rgb:
        h, _, _ = rgb_to_opencv_hsv(rgb)
        return h, (h, h)
    print("screen-color.json 缺少 family/rgb", file=sys.stderr)
    sys.exit(2)


def _circular_std(hues: np.ndarray, period: float = 180.0) -> float:
    """色相的环形标准差（OpenCV H 单位；越大表示背景越不纯）。"""
    angles = hues / period * 2.0 * np.pi
    r = float(np.hypot(np.cos(angles).mean(), np.sin(angles).mean()))
    if r <= 1e-9:
        return period / 2.0
    value = float(np.sqrt(max(0.0, -2.0 * np.log(min(r, 1.0))))) / (2.0 * np.pi) * period
    return max(0.0, value)  # 避免 -0.0 进入 JSON


def _read_sample_frames(video: Path, sample_frames: int) -> list[np.ndarray]:
    """按均匀索引抽样读取 BGR 帧（读取失败帧跳过）。"""
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        print(f"无法打开视频: {video}", file=sys.stderr)
        sys.exit(2)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    n = max(1, min(sample_frames, total if total else sample_frames))
    idxs = (
        [int(i * (total - 1) / max(1, n - 1)) for i in range(n)] if total > 1 else [0]
    )
    frames: list[np.ndarray] = []
    for fi in idxs:
        cap.set(cv2.CAP_PROP_POS_FRAMES, fi)
        ok, frame = cap.read()
        if ok:
            frames.append(frame)
    cap.release()
    return frames


def _edge_band_hsv(frame: np.ndarray, edge_ratio: float) -> np.ndarray:
    """边缘环带像素的 HSV 列表（(N,3)）。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h, w = hsv.shape[:2]
    e = max(2, int(min(h, w) * edge_ratio))
    bands = [
        hsv[:e, :, :],
        hsv[h - e :, :, :],
        hsv[:, :e, :],
        hsv[:, w - e :, :],
    ]
    return np.concatenate([b.reshape(-1, 3) for b in bands], axis=0)


def _edge_stats(frame: np.ndarray, edge_ratio: float) -> dict | None:
    """单帧边缘统计：hue 中位数 / 饱和度中位数 / 色相环形标准差。"""
    band = _edge_band_hsv(frame, edge_ratio)
    mask = (band[:, 1] >= 60) & (band[:, 2] >= 60)  # 忽略低饱和噪点
    sel = band[mask]
    if len(sel) < 32:
        return None  # 边缘几乎无高饱和像素（如接近黑背景），跳过该帧
    return {
        "hue_median": int(np.median(sel[:, 0])),
        "sat_median": int(np.median(sel[:, 1])),
        "hue_std": _circular_std(sel[:, 0].astype(np.float64)),
    }


def _subject_metrics(
    frame: np.ndarray, ref_hue: int, hue_tol: int = SUBJECT_HUE_TOL
) -> dict | None:
    """单帧主体（非背景色最大连通域）包围盒与占比；未检出返回 None。"""
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0].astype(np.int16)
    dist = np.abs(hue - int(ref_hue))
    dist = np.minimum(dist, 180 - dist)
    bg = (hsv[:, :, 1] >= 60) & (hsv[:, :, 2] >= 60) & (dist <= hue_tol)
    fg = (~bg).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    num, _labels, stats, _centroids = cv2.connectedComponentsWithStats(
        fg, connectivity=8
    )
    if num <= 1:
        return None
    areas = stats[1:, cv2.CC_STAT_AREA]
    idx = int(np.argmax(areas)) + 1
    area = int(stats[idx, cv2.CC_STAT_AREA])
    frame_h, frame_w = fg.shape[:2]
    min_area = max(SUBJECT_MIN_AREA_PX, int(frame_h * frame_w * SUBJECT_MIN_AREA_RATIO))
    if area < min_area:
        return None
    bbox = [
        int(stats[idx, cv2.CC_STAT_LEFT]),
        int(stats[idx, cv2.CC_STAT_TOP]),
        int(stats[idx, cv2.CC_STAT_WIDTH]),
        int(stats[idx, cv2.CC_STAT_HEIGHT]),
    ]
    return {
        "bbox": bbox,
        "height_ratio": bbox[3] / frame_h,
        "area_ratio": (bbox[2] * bbox[3]) / (frame_h * frame_w),
    }


def _subject_summary(per_frame: list[dict | None], min_ratio: float) -> dict:
    """多帧聚合主体指标：高度占比取中位数，低于阈值记预警。"""
    detected = [m for m in per_frame if m is not None]
    if not detected:
        return {"detected": False, "warning": None}
    heights = [m["height_ratio"] for m in detected]
    areas = [m["area_ratio"] for m in detected]
    height_ratio = float(np.median(heights))
    return {
        "detected": True,
        "frames_detected": len(detected),
        "frames_sampled": len(per_frame),
        "height_ratio": round(height_ratio, 4),
        "area_ratio": round(float(np.median(areas)), 4),
        "height_ratios": [round(v, 4) for v in heights],
        "warning": "subject-too-small" if height_ratio < min_ratio else None,
    }


def _background_summary(
    edge_stats: list[dict], hue_std_max: float, sat_min: int
) -> dict:
    """背景纯度聚合：色相离散度取最差帧，饱和度取中位数。"""
    if not edge_stats:
        return {"hue_std_max": None, "hue_stds": [], "sat_median": None, "warnings": []}
    stds = [s["hue_std"] for s in edge_stats]
    sats = [s["sat_median"] for s in edge_stats]
    std_max = max(stds)
    sat_med = float(np.median(sats))
    warnings: list[str] = []
    if std_max > hue_std_max:
        warnings.append("background-hue-dispersion")
    if sat_med < sat_min:
        warnings.append("background-saturation-low")
    return {
        "hue_std_max": round(std_max, 2),
        "hue_stds": [round(v, 2) for v in stds],
        "sat_median": round(sat_med, 1),
        "warnings": warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="视频背景色偏差门禁 + 素材质量预警（色键流程）"
    )
    ap.add_argument(
        "--video",
        type=Path,
        required=True,
        help="source video 路径（jobs.json 的 local_path）",
    )
    ap.add_argument(
        "--screen-color-json",
        type=Path,
        required=True,
        help="qa/screen-color.json（幕布色决策产物）",
    )
    ap.add_argument(
        "--tolerance",
        type=int,
        default=DEFAULT_TOLERANCE,
        help="hue 环距容差（度，OpenCV H）",
    )
    ap.add_argument("--sample-frames", type=int, default=DEFAULT_SAMPLE_FRAMES)
    ap.add_argument("--edge-ratio", type=float, default=DEFAULT_EDGE_RATIO)
    ap.add_argument(
        "--subject-min-ratio",
        type=float,
        default=DEFAULT_SUBJECT_MIN_RATIO,
        help="主体包围盒高度占比下限（低于记预警，默认 0.70）",
    )
    ap.add_argument(
        "--bg-hue-std-max",
        type=float,
        default=DEFAULT_BG_HUE_STD_MAX,
        help="背景色相环形标准差上限（OpenCV H 度，默认 10）",
    )
    ap.add_argument(
        "--bg-sat-min",
        type=int,
        default=DEFAULT_BG_SAT_MIN,
        help="背景饱和度中位数下限（默认 100）",
    )
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out", type=Path, default=None, help="报告落盘路径（JSON）")
    args = ap.parse_args()

    if cv2 is None:
        print("缺少 opencv-python：pip install opencv-python", file=sys.stderr)
        return 2
    if not args.video.is_file():
        print(f"视频不存在: {args.video}", file=sys.stderr)
        return 2
    if not args.screen_color_json.is_file():
        print(f"screen-color.json 不存在: {args.screen_color_json}", file=sys.stderr)
        return 2

    data = json.loads(args.screen_color_json.read_text(encoding="utf-8"))
    planned_hue, hue_range = _planned_hue(data)
    frames = _read_sample_frames(args.video, args.sample_frames)
    edge_stats = [s for s in (_edge_stats(f, args.edge_ratio) for f in frames) if s]
    hues = [s["hue_median"] for s in edge_stats]
    created_at = datetime.now(timezone.utc).isoformat()

    if not hues:
        report = {
            "status": "fail",
            "reason": "no-saturated-edge-pixels",
            "video": str(args.video),
            "planned_hue": planned_hue,
            "tolerance": args.tolerance,
            "subject": {"detected": False, "warning": None},
            "background": _background_summary([], args.bg_hue_std_max, args.bg_sat_min),
            "warnings": [],
            "created_at": created_at,
        }
    else:
        dists = [hue_circular_distance(h, planned_hue) for h in hues]
        max_dist = max(dists)
        ref_hue = int(np.median(hues))
        subject = _subject_summary(
            [_subject_metrics(f, ref_hue) for f in frames], args.subject_min_ratio
        )
        background = _background_summary(
            edge_stats, args.bg_hue_std_max, args.bg_sat_min
        )
        warnings: list[str] = []
        if subject.get("warning"):
            warnings.append(subject["warning"])
        warnings.extend(background["warnings"])
        report = {
            "status": "pass" if max_dist <= args.tolerance else "fail",
            "reason": None if max_dist <= args.tolerance else "hue-deviation",
            "video": str(args.video),
            "planned_hue": planned_hue,
            "planned_hue_range": list(hue_range),
            "measured_hues": hues,
            "distances": dists,
            "max_distance": max_dist,
            "tolerance": args.tolerance,
            "subject": subject,
            "background": background,
            "warnings": warnings,
            "created_at": created_at,
        }

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    if args.json:
        print(text)
    else:
        line = f"screen-hue check: {report['status']} ({report.get('reason') or 'ok'})"
        if report["warnings"]:
            line += " | warnings: " + ", ".join(report["warnings"])
        print(line)
    return 0 if report["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
