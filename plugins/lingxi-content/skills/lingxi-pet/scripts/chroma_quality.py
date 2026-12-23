#!/usr/bin/env python3
"""
色键质量量化（残留背景色 + 主体空洞）
====================================
供 chroma_key_to_gif 的残片自检与 chroma_solve 的参数求解共用。
输入均为色键后的 RGBA 帧（numpy uint8，H×W×4）。

指标口径：
- 残留（residual）：色键后仍可见（alpha ≥ alpha_min）且色相接近幕布中心
  （环距 < hue_tol）、饱和度/明度达到下限的像素——即没抠干净的背景、
  阴影或边缘色溢。hue_tol 默认 25（与选色安全环距 MIN_SAFE_HUE_DIST
  一致：角色色距中心 ≥25°，不会被误报）。
- 空洞（hole）：主体包围盒内部、未接触包围盒边界的透明连通域——即角色
  被误抠掉的部分（眼睛、深色区域等）。接触边界的透明域属于外部背景，
  不计入。

依赖：opencv-python、numpy
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

try:
    import cv2
except ModuleNotFoundError:  # pragma: no cover - dependency-gated
    cv2 = None


DEFAULT_ALPHA_MIN = 50       # alpha ≥ 此值计为“可见/不透明”
DEFAULT_RESIDUAL_SAT = 40    # 残留像素最低饱和度
DEFAULT_RESIDUAL_VAL = 30    # 残留像素最低明度
DEFAULT_HUE_TOL = 25         # 距幕布中心的色相容差（度，OpenCV H）


def _require_cv2() -> None:
    if cv2 is None:
        raise RuntimeError("chroma_quality 需要 opencv-python：pip install opencv-python")


def _circular_hue_dist(hue: np.ndarray, center: int) -> np.ndarray:
    """像素色相与中心的环形距离（OpenCV H 0–179）。"""
    d = np.abs(hue.astype(np.int16) - int(center))
    return np.minimum(d, 180 - d)


def residual_metrics(
    rgba: np.ndarray,
    hue_range: tuple[int, int],
    *,
    alpha_min: int = DEFAULT_ALPHA_MIN,
    sat_min: int = DEFAULT_RESIDUAL_SAT,
    val_min: int = DEFAULT_RESIDUAL_VAL,
    hue_tol: int = DEFAULT_HUE_TOL,
) -> dict[str, Any]:
    """残留背景色量化：占比 + 最大连通域面积（像素）。"""
    _require_cv2()
    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]
    hsv = cv2.cvtColor(np.ascontiguousarray(rgb), cv2.COLOR_RGB2HSV)
    center = (int(hue_range[0]) + int(hue_range[1])) // 2
    mask = (
        (alpha >= alpha_min)
        & (_circular_hue_dist(hsv[:, :, 0], center) < hue_tol)
        & (hsv[:, :, 1] >= sat_min)
        & (hsv[:, :, 2] >= val_min)
    )
    total = int(mask.size)
    count = int(mask.sum())
    max_blob = 0
    if count:
        num, _, stats, _ = cv2.connectedComponentsWithStats(
            mask.astype(np.uint8), connectivity=8
        )
        if num > 1:
            max_blob = int(stats[1:, cv2.CC_STAT_AREA].max())
    return {
        "residual_px": count,
        "residual_ratio": round(count / total, 6) if total else 0.0,
        "max_blob_px": max_blob,
    }


def hole_metrics(
    rgba: np.ndarray,
    *,
    alpha_min: int = DEFAULT_ALPHA_MIN,
) -> dict[str, Any]:
    """主体空洞量化：包围盒内部、未接触边界的透明连通域占比。"""
    _require_cv2()
    alpha = rgba[:, :, 3]
    subject = (alpha >= alpha_min).astype(np.uint8)
    ys, xs = np.where(subject)
    if len(ys) == 0:
        return {
            "hole_px": 0,
            "hole_ratio": 0.0,
            "max_hole_px": 0,
            "subject_px": 0,
            "bbox": None,
        }
    y0, y1 = int(ys.min()), int(ys.max())
    x0, x1 = int(xs.min()), int(xs.max())
    sub = subject[y0 : y1 + 1, x0 : x1 + 1]
    bbox_area = int(sub.size)
    transparent = (sub == 0).astype(np.uint8)
    hole_px = 0
    max_hole = 0
    h, w = sub.shape
    if transparent.any():
        num, _, stats, _ = cv2.connectedComponentsWithStats(transparent, connectivity=8)
        for i in range(1, num):
            x, y, ww, hh, area = (
                int(stats[i, cv2.CC_STAT_LEFT]),
                int(stats[i, cv2.CC_STAT_TOP]),
                int(stats[i, cv2.CC_STAT_WIDTH]),
                int(stats[i, cv2.CC_STAT_HEIGHT]),
                int(stats[i, cv2.CC_STAT_AREA]),
            )
            if x == 0 or y == 0 or x + ww == w or y + hh == h:
                continue  # 接触包围盒边界 → 外部背景延伸，不算空洞
            hole_px += area
            max_hole = max(max_hole, area)
    return {
        "hole_px": hole_px,
        "hole_ratio": round(hole_px / bbox_area, 6) if bbox_area else 0.0,
        "max_hole_px": max_hole,
        "subject_px": int(subject.sum()),
        "bbox": [x0, y0, x1, y1],
    }


def evaluate_frames(
    frames: Sequence[np.ndarray],
    hue_range: tuple[int, int],
    *,
    alpha_min: int = DEFAULT_ALPHA_MIN,
    sat_min: int = DEFAULT_RESIDUAL_SAT,
    val_min: int = DEFAULT_RESIDUAL_VAL,
    hue_tol: int = DEFAULT_HUE_TOL,
) -> dict[str, Any]:
    """多帧聚合：各指标取最差帧（max），并保留逐帧精简结果。"""
    if not frames:
        raise ValueError("evaluate_frames 需要至少一帧")
    per_frame: list[dict[str, Any]] = []
    for frame in frames:
        residual = residual_metrics(
            frame,
            hue_range,
            alpha_min=alpha_min,
            sat_min=sat_min,
            val_min=val_min,
            hue_tol=hue_tol,
        )
        hole = hole_metrics(frame, alpha_min=alpha_min)
        per_frame.append(
            {
                "residual_ratio": residual["residual_ratio"],
                "max_blob_px": residual["max_blob_px"],
                "hole_ratio": hole["hole_ratio"],
                "max_hole_px": hole["max_hole_px"],
            }
        )
    return {
        "frames": len(frames),
        "residual_ratio_max": max(p["residual_ratio"] for p in per_frame),
        "max_blob_px_max": max(p["max_blob_px"] for p in per_frame),
        "hole_ratio_max": max(p["hole_ratio"] for p in per_frame),
        "max_hole_px_max": max(p["max_hole_px"] for p in per_frame),
        "per_frame": per_frame,
    }
