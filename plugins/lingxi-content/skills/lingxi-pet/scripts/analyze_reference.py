#!/usr/bin/env python3
"""基准图诊断：把真正不可用与可由用户决定的风险分开。

退出码只表示是否能继续让用户选择：
  0 = pass / warning
  1 = block（图片不可读或无法分离出可用主体）

``--expected`` 保留为旧调用兼容参数，不再影响判定。背景的具体色键应在
视频素材阶段决定，不能反过来要求基准图使用固定色板。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image


MIN_SIDE = 32
MAX_ANALYSIS_SIDE = 512
BACKGROUND_CLUSTER_DISTANCE = 42.0
FOREGROUND_DISTANCE = 48.0
MIN_FOREGROUND_AREA = 0.0015
MIN_COMPONENT_AREA = 0.0006
GROUP_COMPONENT_AREA = 0.015
GROUP_MERGE_RADIUS = 4


def _rgb_list(rgb: np.ndarray) -> list[float]:
    return [round(float(value), 1) for value in rgb.tolist()]


def _analysis_image(image: Image.Image) -> np.ndarray:
    """Keep component labelling bounded without changing geometry ratios."""
    image = image.convert("RGB")
    width, height = image.size
    longest = max(width, height)
    if longest > MAX_ANALYSIS_SIDE:
        scale = MAX_ANALYSIS_SIDE / float(longest)
        image = image.resize(
            (round(width * scale), round(height * scale)), Image.Resampling.BILINEAR
        )
    return np.asarray(image, dtype=np.float64)


def _edge_pixels(arr: np.ndarray) -> np.ndarray:
    height, width = arr.shape[:2]
    band = max(2, min(12, min(height, width) // 24))
    return np.concatenate(
        (
            arr[:band, :, :].reshape(-1, 3),
            arr[-band:, :, :].reshape(-1, 3),
            arr[band:-band, :band, :].reshape(-1, 3),
            arr[band:-band, -band:, :].reshape(-1, 3),
        )
    )


def _estimate_background(edge_pixels: np.ndarray) -> tuple[np.ndarray, float, float]:
    """Return a robust edge-background color, its support, and edge spread.

    Quantisation locates the densest edge color family first.  This avoids a
    foreground touching one edge pulling a global average toward the subject.
    """
    bins = (edge_pixels // 16).astype(np.int16)
    _, inverse, counts = np.unique(bins, axis=0, return_inverse=True, return_counts=True)
    cluster_index = int(np.argmax(counts))
    cluster = edge_pixels[inverse == cluster_index]
    candidate = np.median(cluster, axis=0)
    distances = np.linalg.norm(edge_pixels - candidate, axis=1)
    support = float((distances <= BACKGROUND_CLUSTER_DISTANCE).mean())
    spread = float(np.percentile(distances, 90))
    return candidate, support, spread


def _components(mask: np.ndarray, minimum_area: int) -> list[dict[str, int]]:
    """Find 8-connected foreground components without an optional CV dependency."""
    height, width = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    components: list[dict[str, int]] = []
    foreground = np.argwhere(mask)

    for y, x in foreground:
        if seen[y, x]:
            continue
        seen[y, x] = True
        queue: deque[tuple[int, int]] = deque([(int(y), int(x))])
        area = 0
        x0 = x1 = int(x)
        y0 = y1 = int(y)
        while queue:
            current_y, current_x = queue.popleft()
            area += 1
            x0 = min(x0, current_x)
            x1 = max(x1, current_x)
            y0 = min(y0, current_y)
            y1 = max(y1, current_y)
            for next_y in range(max(0, current_y - 1), min(height, current_y + 2)):
                for next_x in range(max(0, current_x - 1), min(width, current_x + 2)):
                    if not seen[next_y, next_x] and mask[next_y, next_x]:
                        seen[next_y, next_x] = True
                        queue.append((next_y, next_x))
        if area >= minimum_area:
            components.append({"area": area, "x0": x0, "x1": x1, "y0": y0, "y1": y1})
    return components


def _dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """仅为主体分组连接近邻区域；不改变面积、bbox 等原始几何指标。"""
    if radius <= 0:
        return mask.copy()
    height, width = mask.shape
    padded = np.pad(mask, radius, mode="constant", constant_values=False)
    merged = np.zeros_like(mask, dtype=bool)
    for dy in range(0, 2 * radius + 1):
        for dx in range(0, 2 * radius + 1):
            merged |= padded[dy : dy + height, dx : dx + width]
    return merged


def _empty_report(path: Path, message: str, *, width: int | None = None, height: int | None = None) -> dict:
    return {
        "decision": "block",
        "ok": False,
        "path": str(path),
        "width": width,
        "height": height,
        "blocking_errors": [message],
        "warnings": [],
        "errors": [message],
        "hint": "请替换为清晰、主体与背景可区分的基准图，再让用户确认。",
    }


def _bbox_report(components: list[dict[str, int]], width: int, height: int) -> dict:
    x0 = min(component["x0"] for component in components)
    x1 = max(component["x1"] for component in components)
    y0 = min(component["y0"] for component in components)
    y1 = max(component["y1"] for component in components)
    bbox_width = (x1 - x0 + 1) / float(width)
    bbox_height = (y1 - y0 + 1) / float(height)
    left = x0 / float(width)
    right = (width - 1 - x1) / float(width)
    top = y0 / float(height)
    bottom = (height - 1 - y1) / float(height)
    return {
        "bbox": {
            "x0": x0,
            "y0": y0,
            "x1": x1,
            "y1": y1,
            "width_ratio": round(bbox_width, 4),
            "height_ratio": round(bbox_height, 4),
            "area_ratio": round(bbox_width * bbox_height, 4),
        },
        "margins": {
            "left": round(left, 4),
            "right": round(right, 4),
            "top": round(top, 4),
            "bottom": round(bottom, 4),
        },
    }


def analyze(path: Path, *, expected: str | None = None, text_watermark: str = "unchecked") -> dict:
    """Return ``pass``, ``warning`` or ``block`` for one baseline candidate."""
    try:
        image = Image.open(path)
        image.load()
    except (OSError, ValueError) as exc:
        return _empty_report(path, f"图片不可读取：{exc}")

    width, height = image.size
    if width < MIN_SIDE or height < MIN_SIDE:
        return _empty_report(path, f"图片过小：{width}x{height}，最小边长为 {MIN_SIDE}", width=width, height=height)

    arr = _analysis_image(image)
    analysis_height, analysis_width = arr.shape[:2]
    background_rgb, edge_support, edge_spread = _estimate_background(_edge_pixels(arr))
    distances = np.linalg.norm(arr - background_rgb, axis=2)
    foreground_mask = distances > FOREGROUND_DISTANCE
    foreground_ratio = float(foreground_mask.mean())
    components = _components(
        foreground_mask,
        max(12, round(analysis_width * analysis_height * MIN_COMPONENT_AREA)),
    )
    grouped_components = _components(
        _dilate_mask(foreground_mask, GROUP_MERGE_RADIUS),
        max(12, round(analysis_width * analysis_height * MIN_COMPONENT_AREA)),
    )

    blocking_errors: list[str] = []
    if foreground_ratio < MIN_FOREGROUND_AREA or not components:
        blocking_errors.append("未检测到可用主体：主体与背景的像素差异不足")
    if edge_support < 0.28 and foreground_ratio > 0.92:
        blocking_errors.append("前景与背景无法可靠分离：画面边缘没有可识别的背景区域")

    aspect_ratio = width / float(height)
    aspect = {
        "recommended": "1:1",
        "width": width,
        "height": height,
        "ratio": round(aspect_ratio, 6),
        "ok": width == height,
    }
    if text_watermark not in {"unchecked", "absent", "present"}:
        raise ValueError("text_watermark 须为 unchecked、absent 或 present")
    warnings: list[str] = []
    if text_watermark == "present":
        blocking_errors.append("目视确认存在文字或水印，不能直接采用")
    elif text_watermark == "unchecked":
        warnings.append("尚未记录文字/水印目视结论；adopt 前必须明确确认")
    if not aspect["ok"]:
        warnings.append(f"画幅为 {width}x{height}，建议使用 1:1，以减少后续视频构图变化")
    if edge_support < 0.82 or edge_spread > BACKGROUND_CLUSTER_DISTANCE:
        warnings.append("背景边缘颜色不够稳定；后续视频可能难以保持干净的主体轮廓")

    foreground: dict[str, object] = {
        "detected": bool(components),
        "foreground_ratio": round(foreground_ratio, 4),
        "component_count": len(components),
        "grouped_component_count": len(grouped_components),
        "group_merge_radius": GROUP_MERGE_RADIUS,
        "analysis_width": analysis_width,
        "analysis_height": analysis_height,
    }
    if components:
        geometry = _bbox_report(components, analysis_width, analysis_height)
        foreground.update(geometry)
        bbox = geometry["bbox"]
        margins = geometry["margins"]
        assert isinstance(bbox, dict) and isinstance(margins, dict)
        if bbox["width_ratio"] < 0.38 or bbox["height_ratio"] < 0.42:
            warnings.append("主体在画面中偏小；桌宠缩小时可读性可能较低")
        if min(margins.values()) < 0.01:
            warnings.append("主体接近画面边缘；请视觉确认没有裁切重要部位")
        large_components = [
            component
            for component in grouped_components
            if component["area"] / float(analysis_width * analysis_height) >= GROUP_COMPONENT_AREA
        ]
        subject_mode = "group" if len(large_components) >= 2 else "single"
        foreground["suggested_subject_mode"] = subject_mode
        foreground["large_component_count"] = len(large_components)
        foreground["grouping"] = (
            "nearby-components-merged"
            if len(grouped_components) < len(components)
            else "unchanged"
        )
        if subject_mode == "group":
            warnings.append(
                "检测到多个独立的大前景组件；这可能代表多个主体，也可能是分离的肢体或道具。请目视确认角色人数；如按群组采用，后续视频应保留全部成员和相对位置，并作为一个桌宠整体动作"
            )
    else:
        foreground.update({"bbox": None, "margins": None, "suggested_subject_mode": None})

    decision = "block" if blocking_errors else ("warning" if warnings else "pass")
    if decision == "pass":
        hint = "主体与背景可分离；展示给用户确认后即可锁定为动作参考。"
    elif decision == "warning":
        hint = "这是可见风险而非自动否决。展示候选图和警告，由用户选择保留或重生成。"
    else:
        hint = "停止自动生成；展示当前候选及阻断原因，等待用户选择重生成或替换参考图。"

    report = {
        "decision": decision,
        "ok": decision != "block",
        "path": str(path),
        "width": width,
        "height": height,
        "aspectRatio": aspect,
        "background": {
            "estimated_rgb": _rgb_list(background_rgb),
            "edge_dominant_ratio": round(edge_support, 4),
            "edge_spread": round(edge_spread, 2),
        },
        "foreground": foreground,
        "manual_review": [] if text_watermark != "unchecked" else ["检查是否存在可见文字或水印"],
        "text_watermark": text_watermark,
        "blocking_errors": blocking_errors,
        "warnings": warnings,
        # Compatibility field contains only blocking errors; warnings stay separate.
        "errors": blocking_errors,
        "hint": hint,
    }
    if expected:
        report["deprecated_options"] = {
            "expected": expected,
            "message": "--expected 已废弃且不会影响基准图判定",
        }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="基准图三档诊断：pass / warning / block")
    parser.add_argument("--input", "-i", required=True)
    parser.add_argument(
        "--expected",
        choices=("green", "cyan", "magenta", "blue"),
        default=None,
        help="旧参数，保留兼容但忽略",
    )
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--text-watermark", choices=("unchecked", "absent", "present"), default="unchecked",
                        help="view_image 后记录文字/水印结论；present 会阻断直接采用")
    args = parser.parse_args()

    path = Path(args.input)
    if not path.is_file():
        print(f"文件不存在：{path}", file=sys.stderr)
        return 2

    report = analyze(path, expected=args.expected, text_watermark=args.text_watermark)
    if args.out_dir:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        (args.out_dir / "reference_review.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"[{report['decision'].upper()}] {path}")
        print(f"  hint: {report['hint']}")
        for message in report["blocking_errors"]:
            print(f"  block: {message}")
        for message in report["warnings"]:
            print(f"  warning: {message}")
        if expected:
            print("  note: --expected 已废弃且被忽略")

    return 1 if report["decision"] == "block" else 0


if __name__ == "__main__":
    raise SystemExit(main())
