#!/usr/bin/env python3
"""
帧/GIF/合图视觉门禁（草案）
==========================
检查透明 GIF 或已展开帧目录：空帧、四边透明/背景残留、尺寸跳动、可选首尾循环接缝。
强制指定 --batch-id，输出 qa/<batch>/review.json，供 Agent 对照 references/shared/qa-rubric.md。

接缝策略（默认）：score < 0.15 ok；0.15–0.28 仅 warning 不挡；≥ 0.28 才 error。
最终以目视为准。可用 --loop-warn / --loop-error 调整。

依赖：Pillow、numpy

用法：
  python inspect_frames.py --input hold.gif --out-dir ./qa --batch-id happy --check-loop
  python inspect_frames.py --input ./frames_dir --out-dir ./qa --batch-id happy
  python inspect_frames.py --spritesheet sheet.webp --frames 24 --columns 8 --row 0 --out-dir ./qa --batch-id happy
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageSequence


SAFE_BATCH_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_provenance(path: Path, source_type: str) -> dict[str, str]:
    resolved = path.resolve()
    source = {"type": source_type, "path": str(resolved)}
    if resolved.is_file():
        source["sha256"] = _sha256_file(resolved)
    return source


def _load_gif_frames(path: Path) -> list[Image.Image]:
    im = Image.open(path)
    return [f.copy().convert("RGBA") for f in ImageSequence.Iterator(im)]


def _load_dir_frames(path: Path) -> list[Image.Image]:
    files = sorted(
        p
        for p in path.iterdir()
        if p.suffix.lower() in {".png", ".webp", ".gif", ".jpg", ".jpeg"}
    )
    if not files:
        raise SystemExit(f"帧目录为空: {path}")
    out: list[Image.Image] = []
    for p in files:
        if p.suffix.lower() == ".gif":
            out.extend(_load_gif_frames(p))
        else:
            out.append(Image.open(p).convert("RGBA"))
    return out


def _load_spritesheet_row(
    path: Path, *, frames: int, columns: int, row: int, cell_w: int | None, cell_h: int | None
) -> list[Image.Image]:
    sheet = Image.open(path).convert("RGBA")
    if cell_w is None:
        cell_w = sheet.width // columns
    if cell_h is None:
        # 假定按行堆叠；行高 = 总高 / 行数（未知行数时用单行切）
        rows = max(1, (frames + columns - 1) // columns)
        # 若只取一行，优先用「整高即 cell」当单行 sheet
        if sheet.height <= cell_w * 2:
            cell_h = sheet.height
        else:
            cell_h = sheet.height // max(1, rows)
    out: list[Image.Image] = []
    for i in range(frames):
        c = i % columns
        r = row + i // columns
        box = (c * cell_w, r * cell_h, (c + 1) * cell_w, (r + 1) * cell_h)
        out.append(sheet.crop(box))
    return out


def _alpha_bbox(frame: Image.Image) -> tuple[int, int, int, int] | None:
    return frame.getchannel("A").getbbox()


def _opaque_ratio(frame: Image.Image) -> float:
    a = np.asarray(frame.getchannel("A"), dtype=np.float32)
    return float((a > 8).mean())


DEFAULT_EDGE_RATIO = 0.04
DEFAULT_EDGE_TRANSPARENT_MIN = 0.65
DEFAULT_EDGE_ALPHA_THRESHOLD = 8
DEFAULT_RESIDUE_DOMINANT_COLOR_MIN = 0.55


def _edge_mask(width: int, height: int, edge_ratio: float) -> np.ndarray:
    if not 0 < edge_ratio < 0.5:
        raise ValueError("edge_ratio 必须在 0 与 0.5 之间")
    band = max(1, int(round(min(width, height) * edge_ratio)))
    mask = np.zeros((height, width), dtype=bool)
    mask[:band, :] = True
    mask[-band:, :] = True
    mask[:, :band] = True
    mask[:, -band:] = True
    return mask


def _dominant_color(rgb: np.ndarray) -> tuple[list[int] | None, float]:
    if len(rgb) == 0:
        return None, 0.0
    # 量化到 16 级，以压缩视频的轻微色差不掩盖大块残留幕布。
    bins = (rgb.astype(np.uint16) // 16).astype(np.uint16)
    codes = (bins[:, 0] << 8) | (bins[:, 1] << 4) | bins[:, 2]
    unique, counts = np.unique(codes, return_counts=True)
    index = int(counts.argmax())
    code = int(unique[index])
    color = [((code >> shift) & 0xF) * 16 + 8 for shift in (8, 4, 0)]
    return color, float(counts[index] / len(rgb))


def _edge_transparency_metrics(
    frames: list[Image.Image],
    *,
    edge_ratio: float,
    alpha_threshold: int,
    transparent_min: float,
    residue_dominant_color_min: float,
) -> dict:
    per_frame: list[dict] = []
    low_transparency: list[int] = []
    residue_frames: list[int] = []
    for index, frame in enumerate(frames):
        rgba = np.asarray(frame.convert("RGBA"), dtype=np.uint8)
        height, width = rgba.shape[:2]
        mask = _edge_mask(width, height, edge_ratio)
        edge_alpha = rgba[:, :, 3][mask]
        transparent_ratio = float((edge_alpha <= alpha_threshold).mean())
        opaque_rgb = rgba[:, :, :3][mask][edge_alpha > alpha_threshold]
        dominant_rgb, dominant_ratio = _dominant_color(opaque_rgb)
        has_low_transparency = transparent_ratio < transparent_min
        background_residue = (
            has_low_transparency
            and dominant_ratio >= residue_dominant_color_min
        )
        if has_low_transparency:
            low_transparency.append(index)
        if background_residue:
            residue_frames.append(index)
        per_frame.append(
            {
                "index": index,
                "edgeTransparentRatio": round(transparent_ratio, 4),
                "opaqueEdgeDominantRgb": dominant_rgb,
                "opaqueEdgeDominantRatio": round(dominant_ratio, 4),
            }
        )

    ratios = [item["edgeTransparentRatio"] for item in per_frame]
    return {
        "edgeRatio": edge_ratio,
        "alphaThreshold": alpha_threshold,
        "transparentMin": transparent_min,
        "frameCount": len(frames),
        "edgeTransparentRatioMean": round(float(np.mean(ratios)), 4),
        "edgeTransparentRatioMin": round(float(np.min(ratios)), 4),
        "lowTransparencyFrames": low_transparency,
        "backgroundResidueFrames": residue_frames,
        "frames": per_frame,
    }


def _bbox_metrics(frames: list[Image.Image]) -> dict:
    heights: list[int] = []
    widths: list[int] = []
    for f in frames:
        bb = _alpha_bbox(f)
        if bb is None:
            continue
        widths.append(bb[2] - bb[0])
        heights.append(bb[3] - bb[1])
    if not heights:
        return {"count": 0}
    h = np.array(heights, dtype=np.float32)
    w = np.array(widths, dtype=np.float32)
    return {
        "count": int(len(heights)),
        "height_mean": float(h.mean()),
        "height_std": float(h.std()),
        "height_cv": float(h.std() / max(h.mean(), 1e-6)),
        "width_mean": float(w.mean()),
        "width_std": float(w.std()),
        "width_cv": float(w.std() / max(w.mean(), 1e-6)),
    }


# 接缝分数：越小越好。默认偏松——中间带只 warning，不挡 ok；很高才 error。
# 最终仍以 qa-rubric 目视首尾为准（量化不替代 adopt）。
DEFAULT_LOOP_WARN = 0.15
DEFAULT_LOOP_ERROR = 0.28


def _loop_seam_score(
    first: Image.Image,
    last: Image.Image,
    *,
    warn_max: float = DEFAULT_LOOP_WARN,
    error_max: float = DEFAULT_LOOP_ERROR,
) -> dict:
    """首尾帧 alpha 加权 RGB 差异 → status: ok | warn | fail。"""
    a = np.asarray(first.resize((64, 64)), dtype=np.float32)
    b = np.asarray(last.resize((64, 64)), dtype=np.float32)
    mask = (a[..., 3] > 8) | (b[..., 3] > 8)
    if not mask.any():
        return {
            "score": 1.0,
            "status": "fail",
            "note": "both_empty",
            "warn_max": warn_max,
            "error_max": error_max,
        }
    diff = np.abs(a[..., :3] - b[..., :3]).mean(axis=2)
    score = float(diff[mask].mean() / 255.0)
    if score >= error_max:
        status = "fail"
    elif score >= warn_max:
        status = "warn"
    else:
        status = "ok"
    return {
        "score": score,
        "status": status,
        "warn_max": warn_max,
        "error_max": error_max,
    }


def inspect_frames(
    frames: list[Image.Image],
    *,
    check_loop: bool = False,
    empty_ratio_max: float = 0.02,
    size_cv_max: float = 0.18,
    edge_ratio: float = DEFAULT_EDGE_RATIO,
    edge_transparent_min: float = DEFAULT_EDGE_TRANSPARENT_MIN,
    edge_alpha_threshold: int = DEFAULT_EDGE_ALPHA_THRESHOLD,
    residue_dominant_color_min: float = DEFAULT_RESIDUE_DOMINANT_COLOR_MIN,
    loop_warn_max: float = DEFAULT_LOOP_WARN,
    loop_error_max: float = DEFAULT_LOOP_ERROR,
) -> dict:
    errors: list[str] = []
    warnings: list[str] = []

    if len(frames) < 1:
        errors.append("no_frames")
        return {"ok": False, "errors": errors, "warnings": warnings, "frame_count": 0}

    empty_idx: list[int] = []
    for i, f in enumerate(frames):
        if _opaque_ratio(f) <= empty_ratio_max:
            empty_idx.append(i)
    if empty_idx:
        errors.append(f"empty_or_near_empty_frames:{empty_idx[:12]}")

    edge_metrics = _edge_transparency_metrics(
        frames,
        edge_ratio=edge_ratio,
        alpha_threshold=edge_alpha_threshold,
        transparent_min=edge_transparent_min,
        residue_dominant_color_min=residue_dominant_color_min,
    )
    if edge_metrics["lowTransparencyFrames"]:
        errors.append(
            "four_edge_transparency_low:"
            f"frames={edge_metrics['lowTransparencyFrames'][:12]},"
            f"min={edge_metrics['edgeTransparentRatioMin']:.3f},"
            f"required>={edge_transparent_min:.3f}"
        )
    if edge_metrics["backgroundResidueFrames"]:
        errors.append(
            "background_residue_on_opaque_edge:"
            f"frames={edge_metrics['backgroundResidueFrames'][:12]}"
        )

    metrics = _bbox_metrics(frames)
    if metrics.get("count", 0) == 0:
        errors.append("all_frames_transparent")
    else:
        if metrics["height_cv"] > size_cv_max or metrics["width_cv"] > size_cv_max:
            warnings.append(
                f"size_jitter_high:height_cv={metrics['height_cv']:.3f},width_cv={metrics['width_cv']:.3f}"
            )

    loop = None
    if check_loop:
        if len(frames) < 2:
            errors.append("loop_check_needs_2_frames")
        else:
            loop = _loop_seam_score(
                frames[0],
                frames[-1],
                warn_max=loop_warn_max,
                error_max=loop_error_max,
            )
            score = loop["score"]
            status = loop["status"]
            if status == "fail":
                errors.append(
                    f"loop_seam_fail:score={score:.3f}(>={loop_error_max});须目视确认或 redo"
                )
            elif status == "warn":
                warnings.append(
                    f"loop_seam_warn:score={score:.3f}(>={loop_warn_max});须目视首尾后再 adopt"
                )
            else:
                warnings.append(f"loop_seam_ok:score={score:.3f}")

    ok = len(errors) == 0
    return {
        "ok": ok,
        "frame_count": len(frames),
        "errors": errors,
        "warnings": warnings,
        "bbox_metrics": metrics,
        "four_edge_transparency": edge_metrics,
        "loop": loop,
        "policy": {
            "empty_ratio_max": empty_ratio_max,
            "size_cv_max": size_cv_max,
            "edge_ratio": edge_ratio,
            "edge_transparent_min": edge_transparent_min,
            "edge_alpha_threshold": edge_alpha_threshold,
            "residue_dominant_color_min": residue_dominant_color_min,
            "check_loop": check_loop,
            "loop_warn_max": loop_warn_max,
            "loop_error_max": loop_error_max,
            "note": "接缝量化：warn 不挡 ok；fail 才失败。最终对照 qa-rubric.md 目视确认",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Inspect GIF/frames/spritesheet for QA gate")
    ap.add_argument("--input", help="GIF 或帧目录")
    ap.add_argument("--spritesheet", help="spritesheet 图像")
    ap.add_argument("--frames", type=int, help="spritesheet 帧数")
    ap.add_argument("--columns", type=int, default=8)
    ap.add_argument("--row", type=int, default=0)
    ap.add_argument("--cell-w", type=int, default=None)
    ap.add_argument("--cell-h", type=int, default=None)
    ap.add_argument("--out-dir", required=True, help="QA 根目录；结果写入 <out-dir>/<batch-id>/review.json")
    ap.add_argument(
        "--batch-id",
        required=True,
        help="本次检查的批次 ID；用于隔离 QA 结果，禁止省略",
    )
    ap.add_argument("--check-loop", action="store_true", help="检查首尾帧接缝（三段 hold）")
    ap.add_argument(
        "--edge-ratio",
        type=float,
        default=DEFAULT_EDGE_RATIO,
        help=f"四边透明检查的边缘带宽比例（默认 {DEFAULT_EDGE_RATIO:g}）",
    )
    ap.add_argument(
        "--edge-transparent-min",
        type=float,
        default=DEFAULT_EDGE_TRANSPARENT_MIN,
        help=f"每帧四边至少透明的比例（默认 {DEFAULT_EDGE_TRANSPARENT_MIN:g}）",
    )
    ap.add_argument(
        "--edge-alpha-threshold",
        type=int,
        default=DEFAULT_EDGE_ALPHA_THRESHOLD,
        help=f"alpha ≤ 此值计为透明边缘（默认 {DEFAULT_EDGE_ALPHA_THRESHOLD}）",
    )
    ap.add_argument(
        "--loop-warn",
        type=float,
        default=DEFAULT_LOOP_WARN,
        help=f"接缝分数 ≥ 此值仅 warning（默认 {DEFAULT_LOOP_WARN}）",
    )
    ap.add_argument(
        "--loop-error",
        type=float,
        default=DEFAULT_LOOP_ERROR,
        help=f"接缝分数 ≥ 此值才 error/失败（默认 {DEFAULT_LOOP_ERROR}）",
    )
    ap.add_argument("--json-out", default=None, help="可选 review.json 路径；必须位于 <out-dir>/<batch-id>/ 下")
    args = ap.parse_args()

    if bool(args.input) == bool(args.spritesheet):
        print("须指定其一：--input 或 --spritesheet", file=sys.stderr)
        return 2
    batch_id = args.batch_id.strip()
    if not SAFE_BATCH_ID.fullmatch(batch_id):
        print("--batch-id 只能包含字母、数字、点、下划线和短横线，且不能以符号开头", file=sys.stderr)
        return 2

    if args.input:
        src = Path(args.input)
        if src.is_dir():
            frames = _load_dir_frames(src)
            source = _source_provenance(src, "frame-directory")
        else:
            frames = _load_gif_frames(src)
            source = _source_provenance(src, "gif")
    else:
        if not args.frames:
            print("--spritesheet 需要 --frames", file=sys.stderr)
            return 2
        src = Path(args.spritesheet)
        frames = _load_spritesheet_row(
            src,
            frames=args.frames,
            columns=args.columns,
            row=args.row,
            cell_w=args.cell_w,
            cell_h=args.cell_h,
        )
        source = _source_provenance(src, "spritesheet")

    report = inspect_frames(
        frames,
        check_loop=args.check_loop,
        edge_ratio=args.edge_ratio,
        edge_transparent_min=args.edge_transparent_min,
        edge_alpha_threshold=args.edge_alpha_threshold,
        loop_warn_max=args.loop_warn,
        loop_error_max=args.loop_error,
    )
    out_dir = Path(args.out_dir) / batch_id
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.json_out:
        out_path = Path(args.json_out).resolve()
        try:
            out_path.relative_to(out_dir.resolve())
        except ValueError:
            print("--json-out 必须位于 <out-dir>/<batch-id>/ 下", file=sys.stderr)
            return 2
    else:
        out_path = out_dir / "review.json"
    report["batchId"] = batch_id
    report["source"] = source
    report["checkedAt"] = datetime.now(timezone.utc).isoformat()
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    loop_status = (report.get("loop") or {}).get("status")
    print(
        json.dumps(
            {
                "review": str(out_path),
                "ok": report["ok"],
                "loop_status": loop_status,
                "warnings": report.get("warnings") or [],
                "errors": report.get("errors") or [],
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
