#!/usr/bin/env python3
"""
无人机照片处理管线
==================
EXIF GPS 提取 → KML 轨迹 → 地理配准 GeoTIFF。

对外接口（供 gis_pipeline.py 调用）：
  extract_gps_batch(image_dir, output_json) -> list[dict]
  generate_geotiffs(image_dir, output_dir, gps_records) -> list[str]
  export_kml(gps_records, output_kml)

依赖：Pillow（EXIF）、可选 pyproj（WGS84→CGCS2000）
"""

import json
import os
import struct
from pathlib import Path
from datetime import datetime


# ============ EXIF GPS 提取 ============
def _dms_to_deg(dms, ref):
    """(度, 分, 秒) 元组 → 十进制度"""
    try:
        d, m, s = dms
        val = float(d) + float(m) / 60 + float(s) / 3600
        return -val if ref in ("S", "W") else val
    except (TypeError, ValueError):
        return None


def extract_gps(image_path):
    """单张照片提取 EXIF GPS，返回 dict 或 None"""
    from PIL import Image
    from PIL.ExifTags import GPSTAGS

    try:
        img = Image.open(image_path)
        exif = img._getexif()
        if not exif:
            return None
        gps_info = exif.get(34853)  # GPSInfo tag
        if not gps_info:
            return None
        gps = {GPSTAGS.get(k, k): v for k, v in gps_info.items()}

        lat = _dms_to_deg(gps.get("GPSLatitude"), gps.get("GPSLatitudeRef"))
        lon = _dms_to_deg(gps.get("GPSLongitude"), gps.get("GPSLongitudeRef"))
        if lat is None or lon is None:
            return None

        alt = gps.get("GPSAltitude")
        dt = exif.get(306) or gps.get("GPSDateStamp")  # DateTimeOriginal / GPS 日期

        return {
            "file": os.path.basename(image_path),
            "lat": round(lat, 7),
            "lon": round(lon, 7),
            "alt": float(alt) if alt else None,
            "datetime": str(dt) if dt else None,
        }
    except Exception:
        return None


def extract_gps_batch(image_dir, output_json=None):
    """批量提取 GPS，返回记录列表；可选落盘 JSON"""
    exts = (".jpg", ".jpeg", ".tif", ".tiff", ".png", ".dng")
    records = []
    for f in sorted(Path(image_dir).iterdir()):
        if f.suffix.lower() in exts:
            rec = extract_gps(str(f))
            if rec:
                records.append(rec)

    print(f"  GPS 提取: {len(records)} / {len(list(Path(image_dir).iterdir()))} 张含定位")

    if output_json:
        os.makedirs(os.path.dirname(output_json) or ".", exist_ok=True)
        with open(output_json, "w") as fh:
            json.dump(records, fh, indent=2, ensure_ascii=False)
        print(f"  GPS 记录: {output_json}")

    return records


# ============ GeoTIFF 生成 ============
def _write_geotiff_with_gdal(src_path, dst_path, lon, lat, alt):
    """有 osgeo 绑定时：写入地理参考的 GeoTIFF"""
    from osgeo import gdal
    import numpy as np
    from PIL import Image

    arr = np.array(Image.open(src_path))
    if arr.ndim == 2:
        bands, dtype = 1, arr.dtype
    else:
        bands, dtype = arr.shape[2], arr.dtype

    # 像元大小按拍摄高度估算（俯拍，FOV 按 84° 常见消费级相机）
    gsd_m = (2 * (alt or 100) * 0.72) / max(arr.shape[0], arr.shape[1]) if alt else 0.1
    gsd_deg = gsd_m / 111320.0  # 米 → 度（纬向近似）

    h, w = arr.shape[:2]
    driver = gdal.GetDriverByName("GTiff")
    out = driver.Create(dst_path, w, h, bands, gdal.GDT_Byte, options=["COMPRESS=LZW"])
    out.SetGeoTransform([lon - gsd_deg * w / 2, gsd_deg, 0,
                         lat + gsd_deg * h / 2, 0, -gsd_deg])
    out.SetProjection('WGS84')
    for b in range(bands):
        band_arr = arr if bands == 1 else arr[:, :, b]
        out.GetRasterBand(b + 1).WriteArray(band_arr)
    out.FlushCache()
    out = None


def _write_geotiff_with_gdal_translate(src_path, dst_path, lon, lat):
    """无 osgeo 绑定时：PIL 转 TIFF + gdal_translate -a_ullr 挂坐标"""
    import subprocess
    # PIL 先转普通 TIFF
    from PIL import Image
    Image.open(src_path).save(dst_path)
    # 用 gdal_translate 挂地理参考（按中心点 + 固定 0.1m GSD 估算，后续可精化）
    # 简化：只挂中心点坐标为左上角（单点定位模式，注明精度限制）
    env = {**os.environ, "DYLD_LIBRARY_PATH": "/opt/local/lib"}
    subprocess.run(
        ["gdal_translate", "-a_srs", "EPSG:4326",
         "-a_ullr", str(lon), str(lat), str(lon + 0.0001), str(lat - 0.0001),
         dst_path, dst_path + ".geo.tif"],
        env=env, capture_output=True, timeout=60)
    if os.path.exists(dst_path + ".geo.tif"):
        os.replace(dst_path + ".geo.tif", dst_path)


def generate_geotiffs(image_dir, output_dir, gps_records=None):
    """按 GPS 记录批量生成配准 GeoTIFF，返回成功路径列表"""
    os.makedirs(output_dir, exist_ok=True)
    if gps_records is None:
        gps_records = extract_gps_batch(image_dir)

    results = []
    for rec in gps_records:
        src = Path(image_dir) / rec["file"]
        if not src.exists():
            continue
        dst = Path(output_dir) / (Path(rec["file"]).stem + ".tif")
        try:
            has_gdal_bindings = False
            try:
                from osgeo import gdal  # noqa
                has_gdal_bindings = True
            except ImportError:
                pass

            if has_gdal_bindings:
                _write_geotiff_with_gdal(str(src), str(dst), rec["lon"], rec["lat"], rec.get("alt"))
            else:
                _write_geotiff_with_gdal_translate(str(src), str(dst), rec["lon"], rec["lat"])
            results.append(str(dst))
        except Exception as e:
            print(f"  [警告] {rec['file']} 配准失败: {e}")

    print(f"  GeoTIFF 生成: {len(results)} 个 -> {output_dir}")
    return results


# ============ KML 轨迹导出 ============
def export_kml(gps_records, output_kml):
    """GPS 记录 → KML 轨迹文件"""
    placemarks = []
    for rec in gps_records:
        placemarks.append(
            f"  <Placemark>\n"
            f"    <name>{rec['file']}</name>\n"
            f"    <Point><coordinates>{rec['lon']},{rec['lat']}"
            f"{',' + str(rec['alt']) if rec.get('alt') else ''}</coordinates></Point>\n"
            f"  </Placemark>"
        )
    kml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<kml xmlns="http://www.opengis.net/kml/2.2">\n<Document>\n'
        + "\n".join(placemarks) +
        "\n</Document>\n</kml>"
    )
    with open(output_kml, "w") as fh:
        fh.write(kml)
    print(f"  KML 轨迹: {output_kml} ({len(gps_records)} 点)")
    return output_kml


# ============ CLI ============
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="无人机照片 GPS 提取与配准")
    parser.add_argument("image_dir")
    parser.add_argument("-o", "--output-dir", default="./uav_output")
    parser.add_argument("--kml", action="store_true", help="导出 KML 轨迹")
    args = parser.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    records = extract_gps_batch(args.image_dir,
                                os.path.join(args.output_dir, "gps_records.json"))
    if args.kml and records:
        export_kml(records, os.path.join(args.output_dir, "trajectory.kml"))
    geotiffs = generate_geotiffs(args.image_dir,
                                 os.path.join(args.output_dir, "geotiffs"), records)
    print(f"\n完成: {len(geotiffs)} 个配准 GeoTIFF")
