#!/usr/bin/env python3
"""归一化与对齐：统一画布 + 主体包围盒公共中心对齐 + 可选 alpha 时域平滑。

精灵图必须每帧同尺寸、主体位置对齐，否则动画会"跳"。
- 取全体帧主体包围盒中心的均值作为公共中心，逐帧平移居中。
- 主体超帧时全体帧统一等比缩小（禁止单帧独立缩放，会造成比例抖动）。
- --smooth-alpha 对 alpha 通道做时域移动平均，缓解逐帧分割的边缘闪烁。
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None


def alpha_bbox(arr: np.ndarray) -> tuple:
    """返回 alpha>10 的包围盒 (x0, y0, x1, y1)。"""
    mask = arr[:, :, 3] > 10
    if not mask.any():
        return None
    ys, xs = np.where(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cutout-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--frame-size", type=int, default=256,
                    help="统一画布边长（正方形帧）")
    ap.add_argument("--smooth-alpha", action="store_true", default=True)
    ap.add_argument("--no-smooth-alpha", dest="smooth_alpha",
                    action="store_false")
    ap.add_argument("--smooth-window", type=int, default=3,
                    help="alpha 时域平滑窗口（奇数）")
    ap.add_argument("--margin", type=int, default=8,
                    help="主体与画布边缘的最小留白像素")
    ap.add_argument("--json", dest="json_path", default="")
    args = ap.parse_args()

    src = Path(args.cutout_dir)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    frames = sorted(p for p in src.iterdir() if p.suffix.lower() == ".png")
    if not frames:
        raise SystemExit(f"no PNG frames in {src}")

    arrays = []
    boxes = []
    for fp in frames:
        arr = np.asarray(Image.open(fp).convert("RGBA"), dtype=np.uint8)
        arrays.append(arr)
        bbox = alpha_bbox(arr)
        if bbox is None:
            raise SystemExit(f"frame {fp.name} has no visible subject")
        boxes.append(bbox)

    # 公共中心 = 各帧包围盒中心的均值（防单帧抖动带偏）
    centers = np.array(
        [[(b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0] for b in boxes])
    common_center = centers.mean(axis=0)

    # 统一缩放比例：以最大所需画布（含 margin）为准，全体帧同比例
    need_w = max((b[2] - b[0]) for b in boxes)
    need_h = max((b[3] - b[1]) for b in boxes)
    scale = min(1.0, (args.frame_size - 2 * args.margin) / max(need_w, need_h))

    # 可用画布内主体最大包围盒（缩放后）
    half = (args.frame_size / 2.0) - args.margin

    alpha_window = max(1, args.smooth_window)
    n = len(arrays)
    alphas = [a[:, :, 3].astype(np.float32) for a in arrays]

    if args.smooth_alpha and alpha_window > 1:
        # 时域移动平均（循环边界，适配 loop 动画）
        smoothed = []
        radius = alpha_window // 2
        for i in range(n):
            win = [alphas[(i + k) % n] for k in range(-radius, radius + 1)]
            smoothed.append(np.mean(win, axis=0).astype(np.float32))
        alphas = smoothed

    placed = []
    for i, arr in enumerate(arrays):
        b = boxes[i]
        im = Image.fromarray(arr)
        if scale < 1.0:
            new_w = max(1, round(arr.shape[1] * scale))
            new_h = max(1, round(arr.shape[0] * scale))
            im = im.resize((new_w, new_h), Image.LANCZOS)
        a = np.asarray(im).copy()
        if args.smooth_alpha and alpha_window > 1:
            # 平滑后的 alpha 缩放回当前帧尺寸
            sm = Image.fromarray(alphas[i].astype(np.uint8)).resize(
                (a.shape[1], a.shape[0]), Image.BILINEAR)
            a[:, :, 3] = np.asarray(sm)

        # 平移量：把缩放后的主体中心移到画布中心（主体中心随公共中心校正）
        cx = common_center[0] * scale
        cy = common_center[1] * scale
        # 主体实际中心
        bxs = np.where(a[:, :, 3] > 10)
        act_cx = (bxs[1].min() + bxs[1].max() + 1) / 2.0
        act_cy = (bxs[0].min() + bxs[0].max() + 1) / 2.0
        # 目标：主体中心与公共中心对齐，并整体平移到画布中心

        canvas = np.zeros((args.frame_size, args.frame_size, 4),
                          dtype=np.uint8)
        H, W = a.shape[:2]
        # 图像贴到 (x0,y0) 后公共中心落位 = (cx+x0, cy+y0)，令其等于画布中心
        x0 = round(args.frame_size / 2.0 - cx)
        y0 = round(args.frame_size / 2.0 - cy)
        # 裁剪到画布
        sx0, sy0 = max(0, -x0), max(0, -y0)
        dx0, dy0 = max(0, x0), max(0, y0)
        cw = min(W - sx0, args.frame_size - dx0)
        ch = min(H - sy0, args.frame_size - dy0)
        if cw > 0 and ch > 0:
            canvas[dy0:dy0 + ch, dx0:dx0 + cw] = \
                a[sy0:sy0 + ch, sx0:sx0 + cw]

        out_path = out / frames[i].name
        Image.fromarray(canvas).save(out_path)
        placed.append({"frame": frames[i].name,
                       "subject_center": [float(act_cx), float(act_cy)]})

    drift = float(np.std(
        [[p["subject_center"][0], p["subject_center"][1]]
         for p in placed])) if placed else 0.0
    stats = {
        "cutout_dir": str(src),
        "out_dir": str(out),
        "frame_size": args.frame_size,
        "frame_count": len(frames),
        "uniform_scale": round(float(scale), 4),
        "common_center": [round(float(common_center[0]), 1),
                          round(float(common_center[1]), 1)],
        "alpha_smooth": args.smooth_alpha,
        "alpha_smooth_window": alpha_window,
        "center_drift_std_px": round(drift, 2),
    }
    if args.json_path:
        Path(args.json_path).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_path).write_text(
            json.dumps(stats, ensure_ascii=False, indent=2),
            encoding="utf-8")
    print(f"aligned {len(frames)} frames to {args.frame_size}x"
          f"{args.frame_size}, scale={scale:.2f}, "
          f"drift={drift:.1f}px -> {out}")


if __name__ == "__main__":
    main()
