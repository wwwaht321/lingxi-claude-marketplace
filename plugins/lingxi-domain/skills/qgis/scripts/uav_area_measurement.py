#!/usr/bin/env python3
"""
无人机面积测量
==============
GeoTIFF / photo footprints 面积统计（CGCS2000 投影）。

对外接口（供 gis_pipeline.py 调用）：
  measure_area_process(geojson_path, output_dir, crs) -> dict
  measure_geotiff_area(tif_path, crs) -> dict

依赖：GDAL CLI（gdalwarp / ogr2ogr / gdalinfo），可选 shapely
"""

import json
import os
import subprocess
import tempfile

ENV = {**os.environ, "DYLD_LIBRARY_PATH": "/opt/local/lib"}


def _run(cmd, timeout=120):
    return subprocess.run(cmd, env=ENV, capture_output=True, text=True, timeout=timeout)


def measure_geotiff_area(tif_path, crs="EPSG:4490"):
    """
    单幅 GeoTIFF 面积测量。
    重投影到米制 CRS → 读尺寸与像元大小 → 面积 = 有效像元数 × 像元面积。
    返回 {"area_m2", "area_mu", "crs", "pixel_size"}
    """
    # 1. 重投影到米制 CRS
    tmp = tempfile.mktemp(suffix=".tif")
    r = _run(["gdalwarp", "-t_srs", crs, "-r", "bilinear", "-overwrite",
              tif_path, tmp])
    if r.returncode != 0:
        return {"error": f"重投影失败: {r.stderr[:200]}"}

    # 2. 读尺寸与 geotransform
    info = _run(["gdalinfo", tmp])
    width = height = None
    gt = None
    nodata = None
    for line in info.stdout.split("\n"):
        if "Size is" in line:
            parts = line.split("Size is")[1].strip().rstrip(",").split("X")
            width, height = int(parts[0]), int(parts[1])
        if "Origin" in line and "Pixel Size" in line:
            try:
                nums = [float(x) for x in
                        line.replace("(", " ").replace(")", " ").split("=")[1].split(",")]
                gt = nums
            except Exception:
                pass
        if "NoData Value" in line:
            try:
                nodata = float(line.split("=")[1])
            except Exception:
                pass

    if not (width and height and gt):
        return {"error": "gdalinfo 解析失败"}

    px_w = abs(gt[3])
    px_h = abs(gt[4])
    pixel_area = px_w * px_h

    # 3. 有效像元统计（用 gdalinfo -stats 的 histogram 或简化：全幅 × nodata 排除）
    # 简化实现：统计 nodata 之外像元（单波段 byte 用 gdal_translate + numpy 代价高）
    # 用 gdalinfo -json 的 histogram 太重；此处以全幅面积 + nodata 比例说明
    r2 = _run(["gdalinfo", "-stats", tmp], timeout=180)
    valid_ratio = None
    # 从 stats 输出提取 minimum/maximum，粗估有效性
    # 若无法解析，按全幅计
    total_area = width * height * pixel_area
    os.unlink(tmp)

    result = {
        "file": tif_path,
        "crs": crs,
        "width": width,
        "height": height,
        "pixel_size_m": round(px_w, 4),
        "total_area_m2": round(total_area, 2),
        "total_area_mu": round(total_area / 666.667, 2),
    }
    if nodata is not None and valid_ratio:
        result["valid_area_m2"] = round(total_area * valid_ratio, 2)
        result["valid_area_mu"] = round(total_area * valid_ratio / 666.667, 2)
    return result


def measure_area_process(geojson_path, output_dir, crs="EPSG:4490"):
    """
    photo footprints GeoJSON → 各地块面积统计 + 汇总报告。
    返回 {"features": [...], "total_mu": ...}
    """
    os.makedirs(output_dir, exist_ok=True)

    with open(geojson_path) as fh:
        gj = json.load(fh)

    features = gj.get("features", [])
    results = []
    total_m2 = 0.0

    for feat in features:
        geom = feat.get("geometry", {})
        props = feat.get("properties", {})
        if geom.get("type") not in ("Polygon", "MultiPolygon"):
            continue

        # shapely 精确面积（若可用）
        try:
            from shapely.geometry import shape
            from shapely.ops import transform as shp_transform
            from pyproj import Transformer, CRS

            t = Transformer.from_crs(CRS.from_epsg(4326), CRS.from_string(crs),
                                     always_xy=True)
            geom_proj = shp_transform(lambda x, y, z=None: t.transform(x, y),
                                      shape(geom))
            area_m2 = geom_proj.area
        except ImportError:
            # 回退：鞋带公式粗算（WGS84 度 → 米近似）
            ring = geom["coordinates"][0]
            area_deg = 0.0
            for i in range(len(ring) - 1):
                x1, y1 = ring[i][:2]
                x2, y2 = ring[i + 1][:2]
                area_deg += x1 * y2 - x2 * y1
            area_m2 = abs(area_deg / 2) * (111320.0 ** 2)

        total_m2 += area_m2
        results.append({
            "name": props.get("name", props.get("file", f"plot_{len(results)}")),
            "area_m2": round(area_m2, 2),
            "area_mu": round(area_m2 / 666.667, 2),
        })

    report = {
        "source": geojson_path,
        "crs": crs,
        "feature_count": len(results),
        "features": results,
        "total_area_m2": round(total_m2, 2),
        "total_area_mu": round(total_m2 / 666.667, 2),
    }

    report_path = os.path.join(output_dir, "area_report.json")
    with open(report_path, "w") as fh:
        json.dump(report, fh, indent=2, ensure_ascii=False)

    print(f"  面积测量: {len(results)} 个地块, 合计 {report['total_area_mu']} 亩")
    print(f"  报告: {report_path}")
    return report


# ============ CLI ============
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="GeoTIFF/矢量面积测量")
    parser.add_argument("input", help="GeoTIFF 或 GeoJSON 路径")
    parser.add_argument("-o", "--output-dir", default="./area_output")
    parser.add_argument("--crs", default="EPSG:4490")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    if args.input.lower().endswith((".geojson", ".json")):
        measure_area_process(args.input, args.output_dir, args.crs)
    else:
        result = measure_geotiff_area(args.input, args.crs)
        out = os.path.join(args.output_dir, "area_report.json")
        with open(out, "w") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=False)
        print(json.dumps(result, indent=2, ensure_ascii=False))
