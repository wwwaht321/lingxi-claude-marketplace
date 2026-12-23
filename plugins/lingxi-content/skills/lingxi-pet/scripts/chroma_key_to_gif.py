#!/usr/bin/env python3
"""
HSV 色键去绿幕 + 分段导出 GIF
================================
将绿幕视频按时间段拆分为多段透明背景 GIF。
支持 CLI 调用，也可被 agent 作为模块导入。

依赖：
    pip install moviepy opencv-python Pillow numpy

    CLI 用法：
    # 单段导出
    python chroma_key_to_gif.py input.mp4 -o output.gif

    # 多段导出
    python chroma_key_to_gif.py input.mp4 --segments 0:2,2:6.5,11:15 -o phase1.gif phase2.gif phase3.gif

    # 对自适应减帧后的帧目录逐帧处理，并保留 decimate.json 的可变时长
    python chroma_key_to_gif.py decimated/ --frame-durations decimate.json -o output.gif

    # 从多帧边缘背景自动推导色键，并保留可审计参数
    python chroma_key_to_gif.py input.mp4 --auto-key -o output.gif

    # 自动 profile 通过后，必要时以手动参数重跑并落盘审计记录
    python chroma_key_to_gif.py input.mp4 --hue 145-12 --sat 80 --val 40 \
        --profile-out qa/chroma-manual.json -o output.gif

Agent 用法（作为模块导入）：
    from chroma_key_to_gif import chroma_key_video_to_gifs
    chroma_key_video_to_gifs("video.mp4", [
        {"name": "phase1", "start": 0, "end": 3},
        {"name": "phase2", "start": 3, "end": 7},
    ], output_dir="gifs/")
"""

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageFilter, ImageSequence

try:
    import cv2
except ModuleNotFoundError:  # 允许仅使用 mirror_gif 的轻量环境导入本模块
    cv2 = None

try:
    from chroma_quality import evaluate_frames as evaluate_key_quality
except ImportError:  # 同目录直跑 / 包内导入兼容
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from chroma_quality import evaluate_frames as evaluate_key_quality

# ═══════════════════════════════════════════════════════════════════════════════
#  默认参数
# ═══════════════════════════════════════════════════════════════════════════════

DEFAULT_HUE_RANGE = (35, 85)       # 绿幕色相范围（OpenCV H：0–179）
DEFAULT_SAT_MIN = 80               # 最小饱和度
DEFAULT_VAL_MIN = 80               # 最小明度
DEFAULT_BLUR_RADIUS = 5            # 边缘羽化模糊半径（奇数）
DEFAULT_MORPH_ITER = 2             # 形态学迭代次数
# 对「背景绿 mask」膨胀：把边缘绿溢像素划入透明区（切绿边）
# HARD：mask=255 表示背景；切绿边必须 dilate，禁止 erode（erode 会把绿边包进角色）
DEFAULT_DESPILL_DILATE_ITER = 2
DEFAULT_OUTPUT_SIZE = 480          # 输出尺寸（像素，正方形；贴齐默认 480p 源）
DEFAULT_OUTPUT_FPS = 24            # 输出帧率（保留原始帧率）
DEFAULT_ALPHA_THRESHOLD = 100      # GIF 二值化 alpha 阈值 (0-255)
DEFAULT_AUTO_KEY_SAMPLE_FRAMES = 9
DEFAULT_AUTO_KEY_EDGE_RATIO = 0.08
DEFAULT_AUTO_KEY_MIN_CONFIDENCE = 0.78
DEFAULT_RESIDUAL_WARN_RATIO = 0.005  # 残片自检：残留背景色占比建议阈值
DEFAULT_HOLE_WARN_RATIO = 0.02       # 残片自检：主体空洞占比建议阈值

# 旧名兼容（曾误用 erode 切绿边）
DEFAULT_ERODE_ITER = DEFAULT_DESPILL_DILATE_ITER


# ═══════════════════════════════════════════════════════════════════════════════
#  核心函数
# ═══════════════════════════════════════════════════════════════════════════════


def frame_sample_times(start: float, end: float, sample_fps: float) -> list[float]:
    """按目标帧数确定性采样，避免浮点累加漏帧或多帧。"""
    if sample_fps <= 0:
        raise ValueError("sample_fps 必须大于 0")
    if end <= start:
        raise ValueError("end 必须大于 start")
    frame_count = round((end - start) * sample_fps)
    if frame_count < 1:
        raise ValueError(
            f"片段过短，按 {sample_fps:g}fps 不能产出至少一帧: {start:g}:{end:g}"
        )
    return [start + i / sample_fps for i in range(frame_count)]


def _hue_mask(hue: np.ndarray, hue_range: tuple[int, int]) -> np.ndarray:
    """OpenCV H 范围掩码，支持红色等跨 0 的环绕范围。"""
    lower, upper = hue_range
    if not 0 <= lower <= 179 or not 0 <= upper <= 179:
        raise ValueError("hue_range 必须使用 OpenCV H 范围 0–179")
    if lower <= upper:
        return (hue >= lower) & (hue <= upper)
    return (hue >= lower) | (hue <= upper)


def _edge_pixels(frame_rgb: np.ndarray, edge_ratio: float) -> np.ndarray:
    if not 0 < edge_ratio < 0.5:
        raise ValueError("edge_ratio 必须在 0 与 0.5 之间")
    if frame_rgb.ndim != 3 or frame_rgb.shape[2] != 3:
        raise ValueError("自动色键输入帧必须为 RGB 三通道")
    height, width = frame_rgb.shape[:2]
    edge = max(1, int(round(min(height, width) * edge_ratio)))
    mask = np.zeros((height, width), dtype=bool)
    mask[:edge, :] = True
    mask[-edge:, :] = True
    mask[:, :edge] = True
    mask[:, -edge:] = True
    return frame_rgb[mask]


def _circular_hue_distance(hues: np.ndarray, center: int) -> np.ndarray:
    return np.abs(((hues.astype(np.int16) - center + 90) % 180) - 90)


def estimate_chroma_profile(
    frames_rgb: list[np.ndarray],
    *,
    edge_ratio: float = DEFAULT_AUTO_KEY_EDGE_RATIO,
    min_confidence: float = DEFAULT_AUTO_KEY_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """从多帧四边区域推导 HSV 色键；低置信度只返回拒绝 profile。"""
    if cv2 is None:
        raise RuntimeError("--auto-key 需要 opencv-python")
    if not frames_rgb:
        raise ValueError("自动色键至少需要一帧")
    if not 0 < min_confidence <= 1:
        raise ValueError("min_confidence 必须在 0 与 1 之间")

    edge_hsv: list[np.ndarray] = []
    per_frame_hsv: list[np.ndarray] = []
    for frame in frames_rgb:
        edge_rgb = _edge_pixels(frame, edge_ratio)
        hsv = cv2.cvtColor(edge_rgb.reshape((-1, 1, 3)), cv2.COLOR_RGB2HSV).reshape((-1, 3))
        edge_hsv.append(hsv)
        per_frame_hsv.append(hsv)

    all_hsv = np.concatenate(edge_hsv, axis=0)
    # 先排除接近灰黑的边缘像素，避免主体阴影成为“背景主色”。
    colorful = (all_hsv[:, 1] >= 32) & (all_hsv[:, 2] >= 32)
    candidate_pool = all_hsv[colorful]
    if candidate_pool.size == 0:
        return {
            "version": 1,
            "autoKey": {
                "accepted": False,
                "confidence": 0.0,
                "reason": "edge_has_no_colorful_background",
                "sampleFrameCount": len(frames_rgb),
                "edgeRatio": edge_ratio,
            },
        }

    hue_hist = np.bincount(candidate_pool[:, 0], minlength=180)
    center = int(hue_hist.argmax())
    seed_distance = _circular_hue_distance(candidate_pool[:, 0], center)
    seed = candidate_pool[seed_distance <= 18]
    if seed.size == 0:
        seed = candidate_pool
    hue_spread = float(np.percentile(_circular_hue_distance(seed[:, 0], center), 90))
    half_width = max(8, min(28, int(math.ceil(hue_spread + 6))))
    hue_range = ((center - half_width) % 180, (center + half_width) % 180)
    sat_min = max(24, min(240, int(np.percentile(seed[:, 1], 5)) - 20))
    val_min = max(24, min(240, int(np.percentile(seed[:, 2], 5)) - 20))

    def _matches(hsv: np.ndarray) -> np.ndarray:
        return _hue_mask(hsv[:, 0], hue_range) & (hsv[:, 1] >= sat_min) & (hsv[:, 2] >= val_min)

    coverage = float(_matches(all_hsv).mean())
    per_frame_coverage = [float(_matches(hsv).mean()) for hsv in per_frame_hsv]
    min_frame_coverage = min(per_frame_coverage)
    saturation_score = min(1.0, float(np.median(seed[:, 1])) / 120.0)
    confidence = 0.60 * coverage + 0.25 * min_frame_coverage + 0.15 * saturation_score
    accepted = (
        confidence >= min_confidence
        and coverage >= 0.72
        and min_frame_coverage >= 0.58
        and hue_spread <= 20.0
    )
    reasons: list[str] = []
    if coverage < 0.72:
        reasons.append("edge_background_not_dominant")
    if min_frame_coverage < 0.58:
        reasons.append("edge_background_unstable")
    if hue_spread > 20.0:
        reasons.append("edge_hue_spread_too_wide")
    if confidence < min_confidence:
        reasons.append("confidence_below_threshold")

    rgb_samples: list[np.ndarray] = []
    for frame in frames_rgb:
        pixels = _edge_pixels(frame, edge_ratio)
        hsv = cv2.cvtColor(pixels.reshape((-1, 1, 3)), cv2.COLOR_RGB2HSV).reshape((-1, 3))
        rgb_samples.append(pixels[_matches(hsv)])
    matched_rgb = np.concatenate([p for p in rgb_samples if len(p)], axis=0)
    dominant_rgb = [int(v) for v in np.median(matched_rgb, axis=0).round()]

    return {
        "version": 1,
        "autoKey": {
            "accepted": accepted,
            "confidence": round(confidence, 4),
            "reason": "ok" if accepted else ",".join(reasons),
            "sampleFrameCount": len(frames_rgb),
            "edgeRatio": edge_ratio,
            "edgeCoverage": round(coverage, 4),
            "minFrameEdgeCoverage": round(min_frame_coverage, 4),
            "hueSpread": round(hue_spread, 4),
        },
        "key": {
            "hueRange": [int(hue_range[0]), int(hue_range[1])],
            "satMin": int(sat_min),
            "valMin": int(val_min),
            "dominantRgb": dominant_rgb,
        },
    }


def auto_key_profile_from_video(
    video_path: str,
    *,
    start: float,
    end: float,
    sample_frames: int = DEFAULT_AUTO_KEY_SAMPLE_FRAMES,
    edge_ratio: float = DEFAULT_AUTO_KEY_EDGE_RATIO,
    min_confidence: float = DEFAULT_AUTO_KEY_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """从 source video 均匀抽取边缘帧，生成可审计的自动色键 profile。"""
    if sample_frames < 1:
        raise ValueError("sample_frames 必须至少为 1")
    if end <= start:
        raise ValueError("自动色键的结束时间必须大于开始时间")
    from moviepy import VideoFileClip

    clip = VideoFileClip(video_path)
    try:
        probe_times = [start + (i + 0.5) * (end - start) / sample_frames for i in range(sample_frames)]
        frames = [clip.get_frame(t) for t in probe_times]
    finally:
        clip.close()
    profile = estimate_chroma_profile(
        frames,
        edge_ratio=edge_ratio,
        min_confidence=min_confidence,
    )
    profile["source"] = {
        "path": str(Path(video_path).resolve()),
        "sampleTimes": [round(t, 6) for t in probe_times],
    }
    return profile


def _frame_paths(frames_dir: str | Path) -> list[Path]:
    path = Path(frames_dir)
    frames = sorted(
        p for p in path.iterdir()
        if p.is_file() and p.suffix.lower() in {".png", ".webp"}
    )
    if not frames:
        raise ValueError(f"帧目录为空（仅支持 PNG/WebP）: {path}")
    return frames


def load_frame_durations(path: str | Path) -> list[float]:
    """读取 adaptive_decimate.py 的 frame_durations_sec，并校验长度。"""
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    durations = payload.get("frame_durations_sec") or payload.get("durations")
    if not isinstance(durations, list) or not durations:
        raise ValueError(f"帧时长 JSON 缺少非空 frame_durations_sec: {path}")
    parsed = [float(value) for value in durations]
    if any(value <= 0 for value in parsed):
        raise ValueError("帧时长必须全部大于 0")
    return parsed


def auto_key_profile_from_frames(
    frames_dir: str | Path,
    *,
    sample_frames: int = DEFAULT_AUTO_KEY_SAMPLE_FRAMES,
    edge_ratio: float = DEFAULT_AUTO_KEY_EDGE_RATIO,
    min_confidence: float = DEFAULT_AUTO_KEY_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """从减帧目录抽样生成 profile，避免减帧后重新回读 source video。"""
    paths = _frame_paths(frames_dir)
    count = min(sample_frames, len(paths))
    indices = np.linspace(0, len(paths) - 1, count, dtype=int).tolist()
    frames = [np.asarray(Image.open(paths[index]).convert("RGB")) for index in indices]
    profile = estimate_chroma_profile(
        frames,
        edge_ratio=edge_ratio,
        min_confidence=min_confidence,
    )
    profile["source"] = {
        "path": str(Path(frames_dir).resolve()),
        "sampleFrameIndices": indices,
        "samplePaths": [str(paths[index].resolve()) for index in indices],
    }
    return profile


def write_chroma_profile(profile: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def manual_chroma_profile(
    video_path: str,
    segments: list[tuple[float, float]],
    *,
    output_paths: list[str],
    hue_range: tuple[int, int],
    sat_min: int,
    val_min: int,
    fps: float,
    size: int,
    blur_radius: int,
    despill_dilate: int,
    alpha_threshold: int,
) -> dict[str, Any]:
    """Build an auditable profile for the explicit/manual parameter path."""
    return {
        "version": 1,
        "mode": "manual",
        "source": {
            "path": str(Path(video_path).resolve()),
            "segments": [
                {"start": round(start, 6), "end": round(end, 6)}
                for start, end in segments
            ],
        },
        "outputs": [str(Path(path).resolve()) for path in output_paths],
        "key": {
            "hueRange": [int(hue_range[0]), int(hue_range[1])],
            "satMin": int(sat_min),
            "valMin": int(val_min),
        },
        "processing": {
            "outputFps": fps,
            "outputSize": size,
            "blurRadius": blur_radius,
            "despillDilateIterations": despill_dilate,
            "alphaThreshold": alpha_threshold,
        },
    }

def chroma_key_remove(img_rgb: np.ndarray,
                      hue_range: tuple[int, int] = DEFAULT_HUE_RANGE,
                      sat_min: int = DEFAULT_SAT_MIN,
                      val_min: int = DEFAULT_VAL_MIN,
                      blur_radius: int = DEFAULT_BLUR_RADIUS,
                      morph_iter: int = DEFAULT_MORPH_ITER,
                      despill_dilate_iter: int = DEFAULT_DESPILL_DILATE_ITER,
                      erode_iter: int | None = None) -> np.ndarray:
    """
    基于 HSV 色键去除纯色背景。

    参数：
        img_rgb      : RGB 格式的 numpy 数组 (H, W, 3)
        hue_range    : 背景色相范围 (min, max)，OpenCV H 标度（0–179；可环绕 0）
        sat_min      : 最小饱和度阈值
        val_min      : 最小明度阈值
        blur_radius  : 边缘羽化高斯模糊半径（建议奇数）
        morph_iter   : 形态学开/闭运算迭代次数
        despill_dilate_iter : 对背景 mask 膨胀次数（切绿边；默认 2）
        erode_iter   : 已废弃别名；若传入则覆盖 despill_dilate_iter（语义已改为 dilate）

    返回：
        RGBA 格式的 numpy 数组 (H, W, 4)
    """
    if cv2 is None:
        raise RuntimeError(
            "chroma_key_to_gif 需要 opencv-python；仅 GIF 镜像可不安装该依赖。",
        )
    if erode_iter is not None:
        despill_dilate_iter = erode_iter

    hsv = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2HSV)

    # mask: 255 = 背景（幕布色），0 = 前景（角色）
    hue = _hue_mask(hsv[:, :, 0], hue_range)
    mask = (hue & (hsv[:, :, 1] >= sat_min) & (hsv[:, :, 2] >= val_min)).astype(np.uint8) * 255

    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=morph_iter)

    # 膨胀背景 mask：边缘绿溢划入透明区。禁止 erode——会把绿边包进角色。
    if despill_dilate_iter > 0:
        mask = cv2.dilate(mask, kernel, iterations=despill_dilate_iter)

    mask_float = mask.astype(np.float32) / 255.0
    mask_blurred = cv2.GaussianBlur(mask_float, (blur_radius, blur_radius), 0)

    alpha = ((1.0 - mask_blurred) * 255).clip(0, 255).astype(np.uint8)

    rgba = cv2.cvtColor(img_rgb, cv2.COLOR_RGB2RGBA)
    rgba[:, :, 3] = alpha
    return rgba


def _key_frame_array(
    frame_rgb: np.ndarray,
    *,
    target_size: int,
    hue_range: tuple[int, int],
    sat_min: int,
    val_min: int,
    blur_radius: int,
    morph_iter: int,
    despill_dilate_iter: int,
) -> Image.Image:
    """对单帧 RGB 数组做色键并缩放到目标尺寸；返回 RGBA Image。"""
    rgba = chroma_key_remove(
        frame_rgb,
        hue_range=hue_range,
        sat_min=sat_min,
        val_min=val_min,
        blur_radius=blur_radius,
        morph_iter=morph_iter,
        despill_dilate_iter=despill_dilate_iter,
    )
    return Image.fromarray(rgba).resize((target_size, target_size), Image.LANCZOS)


def _key_frame_from_file(
    path: str | Path,
    *,
    target_size: int,
    hue_range: tuple[int, int],
    sat_min: int,
    val_min: int,
    blur_radius: int,
    morph_iter: int,
    despill_dilate_iter: int,
) -> Image.Image:
    """读单帧文件 → 色键 → 缩放到目标尺寸；返回 RGBA Image。"""
    frame = np.asarray(Image.open(path).convert("RGB"))
    return _key_frame_array(
        frame,
        target_size=target_size,
        hue_range=hue_range,
        sat_min=sat_min,
        val_min=val_min,
        blur_radius=blur_radius,
        morph_iter=morph_iter,
        despill_dilate_iter=despill_dilate_iter,
    )


def _uniform_sample_indices(total: int, want: int) -> set[int]:
    """在 [0, total) 上均匀取 want 个索引（含首尾）。"""
    if total <= 0 or want <= 0:
        return set()
    if want >= total:
        return set(range(total))
    return {round(i * (total - 1) / (want - 1)) for i in range(want)}


def rgba_to_gif_frames(rgba_image: Image.Image,
                       alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD) -> Image.Image:
    """
    将 RGBA 图像转换为 GIF 兼容的 P 模式图像。

    GIF 只支持二值透明度。策略（最稳妥）：
    1. alpha 高斯模糊后按阈值二值化，减少锯齿
    2. 透明区 RGB 预填黑，避免绿边残色占用调色板
    3. 不透明像素量化到最多 255 色，再整体 +1，腾出 index 0
    4. index 0 专留透明色 RGB(0,0,0)；保存时配合 transparency=0

    这样不会出现 ADAPTIVE 把透明区黑像素散落到非 0 索引、导致背景变实心黑的问题，
    也不会把角色身上的纯黑不透明像素误标为透明。
    """
    rgba = rgba_image.convert("RGBA")
    r, g, b, a = rgba.split()
    a_blur = a.filter(ImageFilter.GaussianBlur(radius=1))
    a_arr = np.asarray(a_blur)
    opaque = a_arr > alpha_threshold

    rgb = np.stack(
        [np.asarray(r), np.asarray(g), np.asarray(b)],
        axis=-1,
    ).copy()
    rgb[~opaque] = (0, 0, 0)
    rgb_img = Image.fromarray(rgb, mode="RGB")

    # 量化到 255 色（暂用 index 0–254），随后整体平移腾出 index 0
    img_p = rgb_img.convert("P", palette=Image.ADAPTIVE, colors=255)
    src_pal = img_p.getpalette() or []
    pixels = np.asarray(img_p, dtype=np.uint16)

    out = np.zeros(pixels.shape, dtype=np.uint8)
    if opaque.any():
        # clip 防御极端情况下 palette 长度异常
        out[opaque] = np.clip(pixels[opaque] + 1, 1, 255).astype(np.uint8)

    new_pal = [0, 0, 0]  # index 0：透明色
    new_pal.extend(src_pal[: 255 * 3])
    while len(new_pal) < 768:
        new_pal.append(0)

    result = Image.fromarray(out, mode="P")
    result.putpalette(new_pal[:768])
    return result


def extract_gif(video_path: str, start: float, end: float,
                output_path: str,
                sample_fps: float = DEFAULT_OUTPUT_FPS,
                target_size: int = DEFAULT_OUTPUT_SIZE,
                hue_range: tuple[int, int] = DEFAULT_HUE_RANGE,
                sat_min: int = DEFAULT_SAT_MIN,
                val_min: int = DEFAULT_VAL_MIN,
                blur_radius: int = DEFAULT_BLUR_RADIUS,
                morph_iter: int = DEFAULT_MORPH_ITER,
                despill_dilate_iter: int = DEFAULT_DESPILL_DILATE_ITER,
                erode_iter: int | None = None,
                alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
                source_fps: float = DEFAULT_OUTPUT_FPS,
                frame_durations_sec: list[float] | None = None):
    """从视频中提取一个片段，去绿幕后导出为 GIF。"""
    if erode_iter is not None:
        despill_dilate_iter = erode_iter
    if Path(video_path).is_dir():
        return extract_gif_from_frames(
            video_path,
            start=start,
            end=end,
            output_path=output_path,
            target_size=target_size,
            hue_range=hue_range,
            sat_min=sat_min,
            val_min=val_min,
            blur_radius=blur_radius,
            morph_iter=morph_iter,
            despill_dilate_iter=despill_dilate_iter,
            alpha_threshold=alpha_threshold,
            source_fps=source_fps,
            frame_durations_sec=frame_durations_sec,
        )
    from moviepy import VideoFileClip

    clip = VideoFileClip(video_path)
    # GIF89a delay 精度为 10ms；显式量化，避免 int(41.6)=41 再被 PIL 存成 40 的隐性偏差
    duration_ms = max(10, round(1000 / sample_fps / 10) * 10)
    sample_times = frame_sample_times(start, end, sample_fps)

    palette_frames = []
    for t in sample_times:
        frame = clip.get_frame(t)
        rgba = chroma_key_remove(frame,
                                hue_range=hue_range,
                                sat_min=sat_min,
                                val_min=val_min,
                                blur_radius=blur_radius,
                                morph_iter=morph_iter,
                                despill_dilate_iter=despill_dilate_iter)
        img = Image.fromarray(rgba).resize((target_size, target_size), Image.LANCZOS)
        palette_frames.append(rgba_to_gif_frames(img, alpha_threshold))

    clip.close()

    if not palette_frames:
        print(f"  [警告] {start}s~{end}s 内未提取到任何帧")
        return

    palette_frames[0].save(
        output_path,
        save_all=True,
        append_images=palette_frames[1:],
        duration=duration_ms,
        loop=0,
        transparency=0,
        disposal=2,
        optimize=True,
    )

    size_kb = os.path.getsize(output_path) / 1024
    print(f"  -> {os.path.basename(output_path)}  ({size_kb:.1f} KB, {len(palette_frames)} 帧, {end - start:.1f}s)")


def extract_gif_from_frames(
    frames_dir: str | Path,
    *,
    start: float = 0.0,
    end: float | None = None,
    output_path: str,
    target_size: int = DEFAULT_OUTPUT_SIZE,
    hue_range: tuple[int, int] = DEFAULT_HUE_RANGE,
    sat_min: int = DEFAULT_SAT_MIN,
    val_min: int = DEFAULT_VAL_MIN,
    blur_radius: int = DEFAULT_BLUR_RADIUS,
    morph_iter: int = DEFAULT_MORPH_ITER,
    despill_dilate_iter: int = DEFAULT_DESPILL_DILATE_ITER,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    source_fps: float = DEFAULT_OUTPUT_FPS,
    frame_durations_sec: list[float] | None = None,
) -> None:
    """对 PNG/WebP 帧目录逐帧色键；保留减帧输出，不重新从视频采样。"""
    if source_fps <= 0:
        raise ValueError("source_fps 必须大于 0")
    paths = _frame_paths(frames_dir)
    if frame_durations_sec is not None and len(frame_durations_sec) != len(paths):
        raise ValueError(
            f"帧时长数量 {len(frame_durations_sec)} 与帧数量 {len(paths)} 不一致"
        )
    total_duration = (
        sum(frame_durations_sec)
        if frame_durations_sec is not None
        else len(paths) / source_fps
    )
    actual_end = total_duration if end is None else end
    if start < 0 or actual_end <= start:
        raise ValueError("帧目录片段需要满足 0 <= start < end")
    first = max(0, int(math.floor(start * source_fps + 1e-9)))
    last = min(len(paths), int(math.ceil(actual_end * source_fps - 1e-9)))
    selected = paths[first:last]
    if not selected:
        raise ValueError(f"帧目录片段没有匹配帧: {start}:{actual_end}")

    durations = (
        frame_durations_sec[first:last]
        if frame_durations_sec is not None
        else [1.0 / source_fps] * len(selected)
    )
    palette_frames: list[Image.Image] = []
    for path in selected:
        img = _key_frame_from_file(
            path,
            target_size=target_size,
            hue_range=hue_range,
            sat_min=sat_min,
            val_min=val_min,
            blur_radius=blur_radius,
            morph_iter=morph_iter,
            despill_dilate_iter=despill_dilate_iter,
        )
        palette_frames.append(rgba_to_gif_frames(img, alpha_threshold))

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    durations_ms = [max(10, round(float(value) * 1000 / 10) * 10) for value in durations]
    palette_frames[0].save(
        output,
        save_all=True,
        append_images=palette_frames[1:],
        duration=durations_ms,
        loop=0,
        transparency=0,
        disposal=2,
        optimize=True,
    )
    size_kb = output.stat().st_size / 1024
    print(f"  -> {output.name}  ({size_kb:.1f} KB, {len(palette_frames)} 帧, {sum(durations):.2f}s)")


def extract_png_sequence(
    input_path: str | Path,
    out_dir: str | Path,
    *,
    start: float = 0.0,
    end: float | None = None,
    target_size: int = DEFAULT_OUTPUT_SIZE,
    hue_range: tuple[int, int] = DEFAULT_HUE_RANGE,
    sat_min: int = DEFAULT_SAT_MIN,
    val_min: int = DEFAULT_VAL_MIN,
    blur_radius: int = DEFAULT_BLUR_RADIUS,
    morph_iter: int = DEFAULT_MORPH_ITER,
    despill_dilate_iter: int = DEFAULT_DESPILL_DILATE_ITER,
    sample_fps: float = DEFAULT_OUTPUT_FPS,
    source_fps: float = DEFAULT_OUTPUT_FPS,
    frame_durations_sec: list[float] | None = None,
    residual_check: bool = True,
    residual_samples: int = 9,
) -> dict[str, Any]:
    """对视频或 PNG/WebP 帧目录逐帧色键，直接输出 RGBA PNG 序列。

    与 GIF 路径的差别：不经过 GIF 调色板量化与 alpha 二值化，保留色键
    原始羽化 alpha；帧目录输入时沿用原文件名。
    返回 {"frames": n, "out_dir": str, "residual": {...} | None}。
    """
    out = Path(out_dir)
    input_path = Path(input_path)
    if input_path.is_dir() and out.resolve() == input_path.resolve():
        raise ValueError("--out-dir 不能与输入帧目录相同")
    out.mkdir(parents=True, exist_ok=True)
    keyed_samples: list[np.ndarray] = []
    count = 0

    if input_path.is_dir():
        if source_fps <= 0:
            raise ValueError("source_fps 必须大于 0")
        paths = _frame_paths(input_path)
        if frame_durations_sec is not None and len(frame_durations_sec) != len(paths):
            raise ValueError(
                f"帧时长数量 {len(frame_durations_sec)} 与帧数量 {len(paths)} 不一致"
            )
        total_duration = (
            sum(frame_durations_sec)
            if frame_durations_sec is not None
            else len(paths) / source_fps
        )
        actual_end = total_duration if end is None else end
        if start < 0 or actual_end <= start:
            raise ValueError("帧目录片段需要满足 0 <= start < end")
        first = max(0, int(math.floor(start * source_fps + 1e-9)))
        last = min(len(paths), int(math.ceil(actual_end * source_fps - 1e-9)))
        selected = paths[first:last]
        if not selected:
            raise ValueError(f"帧目录片段没有匹配帧: {start}:{actual_end}")
        sample_idx = _uniform_sample_indices(len(selected), residual_samples)
        for idx, path in enumerate(selected):
            img = _key_frame_from_file(
                path,
                target_size=target_size,
                hue_range=hue_range,
                sat_min=sat_min,
                val_min=val_min,
                blur_radius=blur_radius,
                morph_iter=morph_iter,
                despill_dilate_iter=despill_dilate_iter,
            )
            img.save(out / path.name)
            if residual_check and idx in sample_idx:
                keyed_samples.append(np.asarray(img))
            count += 1
    else:
        from moviepy import VideoFileClip

        clip = VideoFileClip(str(input_path))
        try:
            actual_end = clip.duration if end is None else end
            if start < 0 or actual_end <= start:
                raise ValueError("视频片段需要满足 0 <= start < end")
            sample_times = frame_sample_times(start, actual_end, sample_fps)
            sample_idx = _uniform_sample_indices(len(sample_times), residual_samples)
            for idx, t in enumerate(sample_times):
                frame = clip.get_frame(t)
                img = _key_frame_array(
                    frame,
                    target_size=target_size,
                    hue_range=hue_range,
                    sat_min=sat_min,
                    val_min=val_min,
                    blur_radius=blur_radius,
                    morph_iter=morph_iter,
                    despill_dilate_iter=despill_dilate_iter,
                )
                img.save(out / f"f_{idx + 1:04d}.png")
                if residual_check and idx in sample_idx:
                    keyed_samples.append(np.asarray(img))
                count += 1
        finally:
            clip.close()

    residual = (
        evaluate_key_quality(keyed_samples, hue_range) if keyed_samples else None
    )
    return {"frames": count, "out_dir": str(out), "residual": residual}


def chroma_key_video_to_gifs(
    video_path: str,
    segments: list[dict],
    output_dir: str,
    sample_fps: float = DEFAULT_OUTPUT_FPS,
    target_size: int = DEFAULT_OUTPUT_SIZE,
    hue_range: tuple[int, int] = DEFAULT_HUE_RANGE,
    sat_min: int = DEFAULT_SAT_MIN,
    val_min: int = DEFAULT_VAL_MIN,
    blur_radius: int = DEFAULT_BLUR_RADIUS,
    morph_iter: int = DEFAULT_MORPH_ITER,
    despill_dilate_iter: int = DEFAULT_DESPILL_DILATE_ITER,
    erode_iter: int | None = None,
    alpha_threshold: int = DEFAULT_ALPHA_THRESHOLD,
    source_fps: float = DEFAULT_OUTPUT_FPS,
    frame_durations_sec: list[float] | None = None,
) -> list[str]:
    """
    Agent 友好接口：一次性将视频按多段去绿幕导出为 GIF。

    参数：
        video_path   : 输入视频路径
        segments     : 分段列表，每项 {"name": str, "start": float, "end": float}
        output_dir   : 输出目录
        其余参数同 extract_gif

    返回：
        生成的 GIF 文件路径列表
    """
    if erode_iter is not None:
        despill_dilate_iter = erode_iter
    os.makedirs(output_dir, exist_ok=True)
    results = []

    for seg in segments:
        out_path = os.path.join(output_dir, f"{seg['name']}.gif")
        extract_gif(
            video_path=video_path,
            start=seg["start"],
            end=seg["end"],
            output_path=out_path,
            sample_fps=sample_fps,
            target_size=target_size,
            hue_range=hue_range,
            sat_min=sat_min,
            val_min=val_min,
            blur_radius=blur_radius,
            morph_iter=morph_iter,
            despill_dilate_iter=despill_dilate_iter,
            alpha_threshold=alpha_threshold,
            source_fps=source_fps,
            frame_durations_sec=frame_durations_sec,
        )
        results.append(out_path)

    return results


def mirror_gif(input_path: str, output_path: str) -> None:
    """水平镜像一条已抠像 GIF，保留透明像素与逐帧时长。

    默认跑动只生成向左源视频；此函数产出向右动作，避免第二条视频请求。
    """
    with Image.open(input_path) as source:
        frames: list[Image.Image] = []
        durations: list[int] = []
        for frame in ImageSequence.Iterator(source):
            mirrored = frame.convert("RGBA").transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            frames.append(rgba_to_gif_frames(mirrored))
            durations.append(max(10, int(frame.info.get("duration") or 100)))

    if not frames:
        raise ValueError(f"GIF 无帧，无法镜像: {input_path}")
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    frames[0].save(
        output_path,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        transparency=0,
        disposal=2,
        optimize=True,
    )
    print(f"  -> 镜像 {os.path.basename(input_path)} → {os.path.basename(output_path)}")


# ═══════════════════════════════════════════════════════════════════════════════
#  CLI
# ═══════════════════════════════════════════════════════════════════════════════

def parse_hue_range(text: str) -> tuple[int, int]:
    parts = text.replace(":", "-").split("-")
    if len(parts) != 2:
        raise ValueError(f"色相范围格式错误: {text}，应为 'min-max'，如 '35-85'")
    return int(parts[0]), int(parts[1])

def parse_segments(text: str) -> list[tuple[float, float]]:
    segments = []
    for part in text.split(","):
        pair = part.strip().split(":")
        if len(pair) != 2:
            raise ValueError(f"分段格式错误: '{part}'，应为 'start:end'，如 '0:2'")
        segments.append((float(pair[0]), float(pair[1])))
    return segments

def main():
    parser = argparse.ArgumentParser(
        description="HSV 色键去绿幕 + 分段导出 GIF",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    parser.add_argument("input", help="输入视频路径或 PNG/WebP 帧目录")
    parser.add_argument(
        "-o", "--output", nargs="+",
        help="输出 GIF 路径（与 --out-dir 至少提供一个）",
    )
    parser.add_argument(
        "--out-dir",
        help="直接输出 RGBA PNG 序列的目录（保留完整羽化 alpha；推荐主路径）",
    )
    parser.add_argument("--segments", type=str, default=None, help="时间段: '0:2,2:6.5,11:15'")
    parser.add_argument(
        "--source-fps",
        type=float,
        default=DEFAULT_OUTPUT_FPS,
        help="帧目录输入时的源帧率，用于把 --segments 秒数映射到帧；默认 24",
    )
    parser.add_argument(
        "--frame-durations",
        help="帧目录对应的 adaptive_decimate JSON；读取 frame_durations_sec 以保留可变帧时长",
    )
    parser.add_argument("--hue", type=str, default=None, help="色相范围 'min-max'（OpenCV H 0–179）")
    parser.add_argument(
        "--auto-key",
        action="store_true",
        help="从 source video 多帧四边背景推导色键；低置信度时停止，不静默采用",
    )
    parser.add_argument(
        "--auto-key-samples",
        type=int,
        default=DEFAULT_AUTO_KEY_SAMPLE_FRAMES,
        help=f"--auto-key 抽取的背景样本帧数（默认 {DEFAULT_AUTO_KEY_SAMPLE_FRAMES}）",
    )
    parser.add_argument(
        "--auto-key-edge-ratio",
        type=float,
        default=DEFAULT_AUTO_KEY_EDGE_RATIO,
        help=f"--auto-key 每边取样宽度比例（默认 {DEFAULT_AUTO_KEY_EDGE_RATIO:g}）",
    )
    parser.add_argument(
        "--auto-key-min-confidence",
        type=float,
        default=DEFAULT_AUTO_KEY_MIN_CONFIDENCE,
        help=f"--auto-key 最低置信度（默认 {DEFAULT_AUTO_KEY_MIN_CONFIDENCE:g}）",
    )
    parser.add_argument(
        "--profile-out",
        help="色键参数审计 JSON 输出路径；auto-key 或手动模式均可显式指定",
    )
    parser.add_argument("--sat", type=int, default=DEFAULT_SAT_MIN)
    parser.add_argument("--val", type=int, default=DEFAULT_VAL_MIN)
    parser.add_argument("--blur", type=int, default=DEFAULT_BLUR_RADIUS)
    parser.add_argument(
        "--dilate",
        type=int,
        default=DEFAULT_DESPILL_DILATE_ITER,
        help="背景 mask 膨胀次数，用于切绿边（默认 2；0=关闭）",
    )
    parser.add_argument("--size", type=int, default=DEFAULT_OUTPUT_SIZE)
    parser.add_argument("--fps", type=float, default=DEFAULT_OUTPUT_FPS)
    parser.add_argument("--alpha-threshold", type=int, default=DEFAULT_ALPHA_THRESHOLD)
    parser.add_argument(
        "--mirror-output",
        help="将唯一的透明 GIF 输出水平镜像到此路径（用于 running_left → running_right）",
    )

    args = parser.parse_args()

    if not args.output and not args.out_dir:
        print("[错误] 需要 -o（GIF 输出）或 --out-dir（PNG 序列输出）至少一个", file=sys.stderr)
        sys.exit(2)
    if args.out_dir and args.segments:
        print("[错误] --out-dir 不支持 --segments（PNG 直出仅单段）", file=sys.stderr)
        sys.exit(2)
    if args.out_dir and args.mirror_output:
        print("[错误] --mirror-output 仅适用于 GIF 输出", file=sys.stderr)
        sys.exit(2)

    input_path = Path(args.input)
    if not input_path.is_file() and not input_path.is_dir():
        print(f"[错误] 输入视频或帧目录不存在: {args.input}")
        sys.exit(1)
    frame_durations_sec = None
    if args.frame_durations:
        try:
            frame_durations_sec = load_frame_durations(args.frame_durations)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"[错误] 无法读取 --frame-durations: {exc}", file=sys.stderr)
            sys.exit(2)
    if input_path.is_dir() and args.source_fps <= 0:
        print("[错误] 帧目录输入时 --source-fps 必须大于 0", file=sys.stderr)
        sys.exit(2)
    if frame_durations_sec is not None:
        if not input_path.is_dir():
            print("[错误] --frame-durations 只能与帧目录输入一起使用", file=sys.stderr)
            sys.exit(2)
        frame_count = len(_frame_paths(input_path))
        if len(frame_durations_sec) != frame_count:
            print(
                f"[错误] --frame-durations 有 {len(frame_durations_sec)} 项，但帧目录有 {frame_count} 帧",
                file=sys.stderr,
            )
            sys.exit(2)

    if args.auto_key and args.hue:
        print("[错误] --auto-key 与 --hue 不能同时使用；自动色键失败后请先人工确认再改用 --hue", file=sys.stderr)
        sys.exit(2)
    hue_range = parse_hue_range(args.hue) if args.hue else DEFAULT_HUE_RANGE

    if args.segments:
        segments = parse_segments(args.segments)
        if args.output and len(segments) != len(args.output):
            print(f"[错误] 分段数量 ({len(segments)}) 与输出文件数量 ({len(args.output)}) 不匹配")
            sys.exit(1)
    else:
        if args.output and len(args.output) != 1:
            print("[错误] 未指定 --segments 时只能提供 1 个输出文件")
            sys.exit(1)
        if input_path.is_dir():
            frame_count = len(_frame_paths(input_path))
            duration = (
                sum(frame_durations_sec)
                if frame_durations_sec is not None
                else frame_count / args.source_fps
            )
            segments = [(0, duration)]
        else:
            from moviepy import VideoFileClip

            clip = VideoFileClip(args.input)
            segments = [(0, clip.duration)]
            clip.close()

    if args.mirror_output and (not args.output or len(args.output) != 1):
        print("[错误] --mirror-output 仅支持唯一 GIF 输出")
        sys.exit(1)

    if args.auto_key:
        profile_path = Path(args.profile_out) if args.profile_out else Path(args.output[0]).parent / "chroma-profile.json"
        if input_path.is_dir():
            profile = auto_key_profile_from_frames(
                args.input,
                sample_frames=args.auto_key_samples,
                edge_ratio=args.auto_key_edge_ratio,
                min_confidence=args.auto_key_min_confidence,
            )
        else:
            profile = auto_key_profile_from_video(
                args.input,
                start=min(start for start, _ in segments),
                end=max(end for _, end in segments),
                sample_frames=args.auto_key_samples,
                edge_ratio=args.auto_key_edge_ratio,
                min_confidence=args.auto_key_min_confidence,
            )
        profile["processing"] = {
            "outputFps": args.fps,
            "outputSize": args.size,
            "blurRadius": args.blur,
            "despillDilateIterations": args.dilate,
            "alphaThreshold": args.alpha_threshold,
            "sourceFps": args.source_fps,
        }
        profile["source"]["inputKind"] = "frames-directory" if input_path.is_dir() else "video"
        if args.frame_durations:
            profile["source"]["frameDurationsPath"] = str(Path(args.frame_durations).resolve())
        written_profile = write_chroma_profile(profile, profile_path)
        print(f"  -> chroma profile: {written_profile}")
        if not profile["autoKey"]["accepted"]:
            print(
                "[错误] 自动色键置信度不足，未生成 GIF；请检查 source contact sheet 后人工选择色键。"
                f" reason={profile['autoKey']['reason']} confidence={profile['autoKey']['confidence']}",
                file=sys.stderr,
            )
            sys.exit(2)
        key = profile["key"]
        hue_range = (int(key["hueRange"][0]), int(key["hueRange"][1]))
        args.sat = int(key["satMin"])
        args.val = int(key["valMin"])
    elif args.profile_out:
        manual_profile = manual_chroma_profile(
            args.input,
            segments,
            output_paths=args.output if args.output else [args.out_dir],
            hue_range=hue_range,
            sat_min=args.sat,
            val_min=args.val,
            fps=args.fps,
            size=args.size,
            blur_radius=args.blur,
            despill_dilate=args.dilate,
            alpha_threshold=args.alpha_threshold,
        )
        manual_profile["source"]["inputKind"] = "frames-directory" if input_path.is_dir() else "video"
        if args.frame_durations:
            manual_profile["source"]["frameDurationsPath"] = str(Path(args.frame_durations).resolve())
        manual_profile["processing"]["sourceFps"] = args.source_fps
        written_profile = write_chroma_profile(manual_profile, args.profile_out)
        print(f"  -> manual chroma profile: {written_profile}")

    if args.out_dir:
        start, end = segments[0]
        result = extract_png_sequence(
            args.input, args.out_dir,
            start=start, end=end,
            target_size=args.size,
            hue_range=hue_range, sat_min=args.sat, val_min=args.val,
            blur_radius=args.blur, despill_dilate_iter=args.dilate,
            sample_fps=args.fps, source_fps=args.source_fps,
            frame_durations_sec=frame_durations_sec,
            residual_check=True,
        )
        print(f"  -> PNG 序列: {result['out_dir']}（{result['frames']} 帧，保留羽化 alpha）")
        residual = result.get("residual")
        if residual:
            over = (
                residual["residual_ratio_max"] > DEFAULT_RESIDUAL_WARN_RATIO
                or residual["hole_ratio_max"] > DEFAULT_HOLE_WARN_RATIO
            )
            warn = "  [警告] 残留/空洞超过建议阈值：建议 chroma_solve 复检或 rembg 回退" if over else ""
            print(
                f"  [残片自检] frames={residual['frames']} "
                f"residual={residual['residual_ratio_max'] * 100:.2f}% "
                f"max_blob={residual['max_blob_px_max']}px "
                f"hole={residual['hole_ratio_max'] * 100:.2f}% "
                f"max_hole={residual['max_hole_px_max']}px{warn}"
            )

    if args.output:
        for i, ((start, end), out_path) in enumerate(zip(segments, args.output)):
            print(f"[分段 {i + 1}: {start}s ~ {end}s]")
            extract_gif(
                video_path=args.input, start=start, end=end, output_path=out_path,
                sample_fps=args.fps, target_size=args.size,
                hue_range=hue_range, sat_min=args.sat, val_min=args.val,
                blur_radius=args.blur, despill_dilate_iter=args.dilate,
                alpha_threshold=args.alpha_threshold,
                source_fps=args.source_fps,
                frame_durations_sec=frame_durations_sec,
            )

        if args.mirror_output:
            mirror_gif(args.output[0], args.mirror_output)

    print("\n完成！")

if __name__ == "__main__":
    main()
