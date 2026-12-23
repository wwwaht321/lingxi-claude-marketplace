#!/usr/bin/env python3
"""
s2-timeseries → GIS 管线桥接
============================
把 s2-timeseries 的年合成 NDVI 输出接入 gis_pipeline 阶段 7/8。

用法：
  python3 s2_bridge.py 某某市 ./s2_out --years 2023..2025
  python3 s2_bridge.py 某某市 ./s2_out --years 2024..2025 --pipeline \
    --ndvi-in ./s2_out/ndvi_max_2024.tif \
    --ndvi-b ./s2_out/ndvi_max_2025.tif \
    --change-out ./s2_out/change
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

VENV_PYTHON = os.environ.get(
    "S2_VENV_PYTHON",
    str(Path.home() / "lingxi-claw/tools/cn-remote-sensing-map/.venv/bin/python"))
S2_SCRIPT = os.environ.get(
    "S2_SCRIPT",
    str(Path.home() / "Library/Application Support/WPS 灵犀/serverdir/user_skills/s2-timeseries/scripts/s2_timeseries.py"))
PIPELINE_SCRIPT = str(Path(__file__).resolve().parent / "gis_pipeline.py")


def run_s2_timeseries(location, output_dir, years=None, bbox=None,
                      season="growing", k_months=3, max_cloud=60,
                      threshold=0.1, res=None, dry_run=False):
    """调用 s2-timeseries 脚本"""
    cmd = [VENV_PYTHON, S2_SCRIPT, location, output_dir]
    if years:
        cmd += ["--years", years]
    if bbox:
        cmd += ["--bbox", bbox]
    cmd += ["--season", season, "--k-months", str(k_months),
            "--max-cloud", str(max_cloud), "--thr", str(threshold)]
    if res:
        cmd += ["--res", str(res)]
    if dry_run:
        cmd.append("--dry-run")

    print(f"$ {' '.join(cmd)}")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run(cmd, env=env, timeout=7200)
    return r.returncode == 0


def feed_pipeline(ndvi_a, ndvi_b, change_out_dir, threshold=10):
    """把 s2 年合成 NDVI 喂给管线阶段 8（变化检测）"""
    os.makedirs(change_out_dir, exist_ok=True)
    print(f"\n[阶段8] 变化检测: {Path(ndvi_a).name} vs {Path(ndvi_b).name}")
    r = subprocess.run(
        [sys.executable, PIPELINE_SCRIPT, "change", ndvi_a, ndvi_b,
         "-o", change_out_dir, "--threshold", str(threshold)],
        capture_output=True, text=True, timeout=300)
    if r.returncode == 0:
        print(r.stdout[-500:])
        return True
    print(f"  [错误] {r.stderr[:300]}")
    return False


def main():
    parser = argparse.ArgumentParser(description="s2-timeseries → GIS 管线桥接")
    parser.add_argument("location", help="地名/bbox 中心点")
    parser.add_argument("output_dir")
    parser.add_argument("--years", help="年份范围，如 2023..2025")
    parser.add_argument("--bbox", help="xmin,ymin,xmax,ymax")
    parser.add_argument("--season", default="growing", choices=["growing", "full"])
    parser.add_argument("--k-months", type=int, default=3)
    parser.add_argument("--max-cloud", type=int, default=60)
    parser.add_argument("--threshold", type=float, default=0.1)
    parser.add_argument("--res", type=float)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--pipeline", action="store_true",
                        help="跑完 s2 后自动接入管线变化检测")
    parser.add_argument("--ndvi-in", help="阶段 8 第一时相 NDVI")
    parser.add_argument("--ndvi-b", help="阶段 8 第二时相 NDVI")
    parser.add_argument("--change-out", help="变化检测输出目录")

    args = parser.parse_args()

    ok = run_s2_timeseries(args.location, args.output_dir,
                           years=args.years, bbox=args.bbox,
                           season=args.season, k_months=args.k_months,
                           max_cloud=args.max_cloud, threshold=args.threshold,
                           res=args.res, dry_run=args.dry_run)
    if not ok:
        print("\n[失败] s2-timeseries 执行出错")
        sys.exit(1)
    if args.dry_run:
        print("\n[完成] dry-run 模式")
        return

    print(f"\n[完成] s2-timeseries 产物在 {args.output_dir}/")

    if args.pipeline:
        if not args.ndvi_in or not args.ndvi_b:
            print("[跳过] 未指定 --ndvi-in / --ndvi-b")
            return
        change_out = args.change_out or os.path.join(args.output_dir, "pipeline_change")
        feed_pipeline(args.ndvi_in, args.ndvi_b, change_out)


if __name__ == "__main__":
    main()
