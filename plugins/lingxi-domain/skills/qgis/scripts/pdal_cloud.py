#!/usr/bin/env python3
"""
PDAL 点云处理工具
=================
封装 PDAL CLI：info/compress/clean/rasterize/clip/diff/stats/convert。

依赖：PDAL ≥ 2.x（/opt/local/bin/pdal），PDAL 2.10.1 实测
用法：
  python3 pdal_cloud.py info scan.laz
  python3 pdal_cloud.py compress raw.las
  python3 pdal_cloud.py clean scan.laz -o clean.laz
  python3 pdal_cloud.py rasterize scan.laz -o dsm.tif --res 0.1
  python3 pdal_cloud.py clip scan.laz -b 118.0,32.0,118.005,32.005 -o clip.laz
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

PDAL = "pdal"
ENV = {**os.environ, "DYLD_LIBRARY_PATH": "/opt/local/lib"}


def _run_pdal(args, timeout=300):
    cmd = [PDAL] + args
    print(f"  $ {' '.join(cmd[:6])}{'...' if len(cmd) > 6 else ''}")
    try:
        r = subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            print(f"  [错误] {r.stderr[:500]}")
            return None
        return r.stdout
    except FileNotFoundError:
        print(f"  [错误] 找不到 {PDAL}，请安装 PDAL")
        return None
    except subprocess.TimeoutExpired:
        print(f"  [超时] 超过 {timeout}s")
        return None


def cmd_info(args):
    print(f"\n[PDAL info] {args.input}")
    out = _run_pdal(["info", "--all", args.input])
    if out:
        print(out[:2000])


def cmd_compress(args):
    print(f"\n[PDAL compress] {args.input}")
    out = args.output or str(Path(args.input).with_suffix(".laz"))
    if _run_pdal(["translate", args.input, out, "--overwrite"]) is not None:
        size_in = Path(args.input).stat().st_size
        size_out = Path(out).stat().st_size if Path(out).exists() else 0
        print(f"  压缩率: {(1 - size_out / size_in) * 100:.0f}%" if size_in else "")
        print(f"  输出: {out}")
        return out


def cmd_clean(args):
    print(f"\n[PDAL clean] {args.input}")
    out = args.output or str(Path(args.input).with_name(
        Path(args.input).stem + "_clean.laz"))
    if _run_pdal(["translate", args.input, out,
                  "filters.outlierremoval:mean_k=8,multiplier_mean_std=2.0",
                  "filters.noise:stddev_threshold=1.0", "--overwrite"],
                 timeout=600) is not None:
        print(f"  输出: {out}")
        return out


def cmd_rasterize(args):
    """点云转 DSM/栅格（简化：translate --resolution，失败则落 JSON 管线）"""
    print(f"\n[PDAL rasterize] {args.input} → {args.output}")
    out = _run_pdal(["translate", args.input, args.output,
                     "--resolution", str(args.res), "--overwrite"], timeout=600)
    if out is None:
        pipeline = {"pipeline": [
            {"type": "readers.las", "filename": args.input},
            {"type": "filters.smrf"},  # 地面分类
            {"type": "writers.gdal", "filename": args.output,
             "resolution": args.res, "output_type": "idw"},
        ]}
        pipe_file = Path(args.output).with_suffix(".json")
        pipe_file.write_text(json.dumps(pipeline, indent=2))
        print(f"  回退 JSON 管线: {pipe_file}")
        _run_pdal(["pipeline", str(pipe_file)], timeout=600)
    print(f"  DSM 输出: {args.output} (分辨率 {args.res}m)")
    return args.output


def cmd_clip(args):
    print(f"\n[PDAL clip] {args.input}")
    out = args.output or str(Path(args.input).with_name(
        Path(args.input).stem + "_clip.laz"))
    if args.bbox:
        xmin, ymin, xmax, ymax = [float(x) for x in args.bbox.split(",")]
        filt = (f"filters.crop:bbox=\"{xmin},{ymin},0,{xmax},{ymax},10000\"")
    elif args.feature:
        filt = f"filters.clipping:featurecollection={args.feature}"
    else:
        print("  [错误] 需要 --bbox 或 --feature")
        return None
    if _run_pdal(["translate", args.input, out, filt, "--overwrite"]) is not None:
        print(f"  裁剪输出: {out}")
        return out


def cmd_diff(args):
    """双时相 DSM 差分（gdal_calc 思路：gdalwarp 对齐后 numpy 差分）"""
    print(f"\n[PDAL diff] {args.dsm_a} vs {args.dsm_b}")
    out = args.output or "chm_diff.tif"
    try:
        import numpy as np
        from osgeo import gdal
        a = gdal.Open(args.dsm_a)
        b = gdal.Open(args.dsm_b)
        arr = (b.GetRasterBand(1).ReadAsArray().astype(np.float32)
               - a.GetRasterBand(1).ReadAsArray().astype(np.float32))
        drv = gdal.GetDriverByName("GTiff").Create(out, a.RasterXSize, a.RasterYSize,
                                                   1, gdal.GDT_Float32)
        drv.SetGeoTransform(a.GetGeoTransform())
        drv.SetProjection(a.GetProjection())
        drv.GetRasterBand(1).WriteArray(arr)
        drv.FlushCache()
        drv = None
    except ImportError:
        from PIL import Image
        import numpy as np
        arr = (np.array(Image.open(args.dsm_b)).astype(np.float32)
               - np.array(Image.open(args.dsm_a)).astype(np.float32))
        Image.fromarray(np.clip(arr + 128, 0, 255).astype(np.uint8)).save(out)
    print(f"  差分结果: {out}（正值=增长，负值=降低）")
    return out


def cmd_stats(args):
    print(f"\n[PDAL stats] {args.input}")
    out = _run_pdal(["info", "--breakout", args.input])
    if out:
        print(out[:2000])


def cmd_convert(args):
    print(f"\n[PDAL convert] {args.input} → {args.output}")
    if _run_pdal(["translate", args.input, args.output, "--overwrite"]) is not None:
        print(f"  转换完成: {args.output}")
        return args.output


def main():
    parser = argparse.ArgumentParser(description="PDAL 点云处理工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info"); p.add_argument("input")
    p = sub.add_parser("compress"); p.add_argument("input"); p.add_argument("-o", "--output")
    p = sub.add_parser("clean"); p.add_argument("input"); p.add_argument("-o", "--output")
    p = sub.add_parser("rasterize"); p.add_argument("input")
    p.add_argument("-o", "--output", required=True)
    p.add_argument("--res", type=float, default=0.1)
    p = sub.add_parser("clip"); p.add_argument("input"); p.add_argument("-o", "--output")
    p.add_argument("-b", "--bbox"); p.add_argument("-f", "--feature")
    p = sub.add_parser("diff"); p.add_argument("dsm_a"); p.add_argument("dsm_b")
    p.add_argument("-o", "--output")
    p = sub.add_parser("stats"); p.add_argument("input")
    p = sub.add_parser("convert"); p.add_argument("input"); p.add_argument("output")

    args = parser.parse_args()
    {"info": cmd_info, "compress": cmd_compress, "clean": cmd_clean,
     "rasterize": cmd_rasterize, "clip": cmd_clip, "diff": cmd_diff,
     "stats": cmd_stats, "convert": cmd_convert}[args.cmd](args)


if __name__ == "__main__":
    main()
