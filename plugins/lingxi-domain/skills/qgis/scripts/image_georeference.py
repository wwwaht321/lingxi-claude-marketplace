#!/usr/bin/env python3
"""
图片地理配准（image georeferencing）
====================================
把一张没有坐标的图片（规划图 / 扫描件 / 卫星截图 / 照片地图）配准到真实地理坐标。

方法（与公众号「workbuddy 自动配准一张图」同路线）：
  1. 在图上挑 N 个可辨识的控制点（如城市中心），量出它们的像素坐标 (col, row)；
     其真实经纬度取自地图服务（腾讯/高德/百度）的驻地数据。
  2. 用最小二乘解 一阶仿射变换（6 参数，含轻微旋转/倾斜）：
         lon = X0 + Xres*col + Xrot*row
         lat = Y0 + Yrot*col + Yres*row
  3. 计算残差 RMSE / 最大误差作为精度 QC；
  4. 输出 4 套成果（可复算、带坐标、GIS 直接拖入）：
       {name}_wgs84.tif      主成果  EPSG:4326 全仿射（旋转项保留）
       {name}_utm{zone}[n|s].tif  投影版  UTM（EPSG:326/327xx），单位=米，便于量面积
       {name}.jpg + .jgw + .prj   世界文件版，直接加载 GIS 即带坐标
       georeference_report.json   控制点/系数/变换参数/RMSE，可复算
  5. 可选：生成一张带像素坐标网格的对照图，方便人工量控制点像素位置。

控制点输入 JSON（--spec）：
  {
    "image": "/abs/path/map.png",
    "control_points": [
      {"name": "成都", "col": 350.0, "row": 440.0, "lon": 104.0665, "lat": 30.5728}
    ],
    "scale_bar": {"label_km": 100, "bar_pixels": 90}   // 可选，仅用于图面比例尺 QC
  }

  col/row 为像素坐标（0 起，指像素中心；半像素偏移在内部统一处理）。

依赖：Pillow、numpy、本机 GDAL 3.x CLI（gdal_translate / gdalwarp），无 osgeo 绑定。
环境变量：DYLD_LIBRARY_PATH=/opt/local/lib  GDAL_DRIVER_PATH=/opt/local/lib/gdalplugins

用法：
  python3 image_georeference.py spec.json -o ./out
  python3 image_georeference.py spec.json -o ./out --grid step=25 --grid-out ctrlgrid.png
  python3 image_georeference.py spec.json -o ./out --no-utm
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np

GDAL_ENV = {
    **os.environ,
    "DYLD_LIBRARY_PATH": "/opt/local/lib",
    "GDAL_DRIVER_PATH": "/opt/local/lib/gdalplugins",
}
GDAL = "/opt/local/bin"

# WGS84 地理坐标 .prj（JPG 世界文件版固定用这套）
WGS84_PRJ = (
    'GEOGCS["GCS_WGS_1984",'
    'DATUM["D_WGS_1984",SPHEROID["WGS_1984",6378137.0,298.257223563]],'
    'PRIMEM["Greenwich",0.0],'
    'UNIT["Degree",0.0174532925199433]]'
)


def _m_per_deg_lat(lat_deg):
    """纬向 1 度对应的米数（随纬度收缩的近似）。"""
    # 子午线半弧长 / 180 * cos^... 简化：赤道 111320 的纬向收缩
    return 111320.0 * (0.5 + np.cos(np.radians(lat_deg)) / 2)


def _m_per_deg_lon(lat_deg):
    """经向 1 度对应的米数。"""
    return 111320.0 * np.cos(np.radians(lat_deg))


# ============ 控制点读取 ============
def load_spec(spec):
    """spec 为 JSON 字符串 / dict / 文件路径。返回 dict(image, control_points, scale_bar)。"""
    if isinstance(spec, (str, Path)) and (Path(spec).exists() or spec.strip().startswith("{")):
        raw = open(spec).read() if (Path(spec).exists()) else spec
        spec = json.loads(raw)
    if not isinstance(spec, dict):
        raise ValueError("spec 必须是 JSON 对象或 .json 文件路径")
    cps = spec.get("control_points")
    if not cps or len(cps) < 4:
        raise ValueError("需要至少 4 个控制点（含旋转项的最小良态系统）")
    for i, c in enumerate(cps):
        for k in ("col", "row", "lon", "lat"):
            if k not in c:
                raise ValueError(f"控制点 {i}（{c.get('name','?')}）缺少字段 {k}")
    return spec


def control_point_matrix(cps):
    """col/row/lon/lat → 两个 N×3 设计矩阵 + 观测量向量。"""
    col = np.array([c["col"] for c in cps], float)
    row = np.array([c["row"] for c in cps], float)
    lon = np.array([c["lon"] for c in cps], float)
    lat = np.array([c["lat"] for c in cps], float)
    D = np.column_stack([np.ones_like(col), col, row])  # [1, col, row]
    return D, lon, lat, col, row


# ============ 仿射求解 ============
def solve_affine(cps):
    """
    最小二乘解 6 参数仿射。
    返回 dict：geotransform、系数、残差(m)、RMSE(m)、max_err(m)、condition、corner_extents。
    """
    D, lon, lat, col, row = control_point_matrix(cps)

    # 良态检查：设计矩阵秩 + 控制点分布是否退化成一条线
    rank = np.linalg.matrix_rank(D, tol=1e-9)
    x0 = np.linalg.lstsq(D, lon, rcond=None)[0]   # [X0, Xres, Xrot]
    y0 = np.linalg.lstsq(D, lat, rcond=None)[0]   # [Y0, Yrot, Yres]
    X0, Xres, Xrot = x0
    Y0, Yrot, Yres = y0
    geo_transform = [X0, Xres, Xrot, Y0, Yrot, Yres]

    # 残差（米）
    lon_hat = X0 + Xres * col + Xrot * row
    lat_hat = Y0 + Yrot * col + Yres * row
    lat_ref = float(np.mean(lat))
    ml = _m_per_deg_lon(lat_ref)
    ma = _m_per_deg_lat(lat_ref)
    res = np.hypot((lon - lon_hat) * ml, (lat - lat_hat) * ma)
    rmse = float(np.sqrt(np.mean(res ** 2)))
    max_err = float(res.max())

    return {
        "geotransform": geo_transform,
        "X0": X0, "Xres": Xres, "Xrot": Xrot,
        "Y0": Y0, "Yrot": Yrot, "Yres": Yres,
        "residuals_m": [round(float(v), 3) for v in res],
        "rmse_m": round(rmse, 3),
        "max_err_m": round(max_err, 3),
        "rank": int(rank),
        "condition": _condition_ratio(D),
        "cp": [dict(name=c.get("name", ""), col=float(c["col"]), row=float(c["row"]),
                    lon=float(c["lon"]), lat=float(c["lat"])) for c in cps],
    }


def _condition_ratio(D):
    try:
        s = np.linalg.svd(D, compute_uv=False)
        return round(float(s.max() / s.min()), 1) if s.min() > 0 else float("inf")
    except np.linalg.LinAlgError:
        return float("inf")


def frame_extents(geo_transform, width, height):
    """全框（含旋转项）四角经纬度与 min/max。"""
    X0, Xres, Xrot, Y0, Yrot, Yres = geo_transform
    corners = {
        "TL": (X0, Y0),
        "TR": (X0 + width * Xres, Y0 + width * Yrot),
        "BL": (X0 + height * Xrot, Y0 + height * Yres),
        "BR": (X0 + width * Xres + height * Xrot, Y0 + width * Yrot + height * Yres),
    }
    lons = [c[0] for c in corners.values()]
    lats = [c[1] for c in corners.values()]
    return {
        "corners": {k: {"lon": round(a, 5), "lat": round(b, 5)} for k, (a, b) in corners.items()},
        "lon_min": round(min(lons), 5), "lon_max": round(max(lons), 5),
        "lat_min": round(min(lats), 5), "lat_max": round(max(lats), 5),
    }


def utm_epsg(lon, lat):
    """由图幅中心经纬度自动选 UTM 带（EPSG:326xx 北 / 327xx 南）。"""
    zone = int((lon + 180) // 6) + 1
    if zone > 60:
        zone = 1
    south = lat < 0
    epsg = (327 if south else 326) * 100 + zone
    return zone, "s" if south else "n", epsg


# ============ 世界文件 / .prj ============
def write_world_file(out_jpg, geo_transform):
    """写与 out_jpg 同基名的世界文件（.jgw）+ WGS84 .prj。世界文件支持全仿射（B/D 旋转项）。"""
    X0, Xres, Xrot, Y0, Yrot, Yres = geo_transform
    A, D, B, E = Xres, Xrot, Yrot, Yres
    P = X0 + 0.5 * (A + D)
    Q = Y0 + 0.5 * (B + E)
    wf = out_jpg.with_suffix(".jgw")
    wf.write_text("\n".join(f"{v:.12f}" for v in (A, D, B, E, P, Q)) + "\n")
    out_jpg.with_suffix(".prj").write_text(WGS84_PRJ)
    return wf


# ============ 成果输出 ============
def _run_gdal(cmd, ok_msg):
    r = subprocess.run(cmd, env=GDAL_ENV, capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError(f"GDAL 失败: {' '.join(cmd)}\n{r.stderr}")
    print(f"  {ok_msg}")
    return r


def georeference(spec_path, out_dir, name=None, make_utm=True):
    """主流程。返回成果清单 dict。"""
    spec = load_spec(spec_path)
    image = Path(spec["image"])
    if not image.exists():
        raise FileNotFoundError(image)
    if name is None:
        name = image.stem
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    from PIL import Image
    with Image.open(image) as im:
        im = im.convert("RGB")
        width, height = im.size
        # 落地 JPG（GIS 世界文件版）
        jpg = out_dir / f"{name}.jpg"
        im.save(jpg, quality=92)

    aff = solve_affine(spec["control_points"])
    ext = frame_extents(aff["geotransform"], width, height)
    zone, hemi, epsg = utm_epsg((ext["lon_min"] + ext["lon_max"]) / 2,
                                 (ext["lat_min"] + ext["lat_max"]) / 2)

    # ① 世界文件版：JPG + .jgw + .prj
    wf = write_world_file(jpg, aff["geotransform"])

    # ② 主成果 WGS84 GeoTIFF（读 .jgw 嵌入全仿射 + SRS）
    wgs84_tif = out_dir / f"{name}_wgs84.tif"
    _run_gdal([f"{GDAL}/gdal_translate", "-of", "GTiff", "-a_srs", "EPSG:4326",
               str(jpg), str(wgs84_tif)], "WGS84 GeoTIFF（全仿射）")

    # ③ UTM 投影版（重投影，米制，便于量面积）
    utm_tif = out_dir / f"{name}_utm{zone}{hemi}.tif"
    if make_utm:
        _run_gdal([f"{GDAL}/gdalwarp", "-s_srs", "EPSG:4326", "-t_srs", f"EPSG:{epsg}",
                   "-r", "bilinear", str(wgs84_tif), str(utm_tif)],
                  f"UTM{zone}{hemi.upper()} GeoTIFF（EPSG:{epsg}）")

    # ④ 图面比例尺 QC（可选）
    scale_qc = None
    sb = spec.get("scale_bar")
    if sb:
        m_per_px_map = sb["label_km"] * 1000.0 / max(sb["bar_pixels"], 1)
        m_per_px_aff = abs(aff["Xres"]) * _m_per_deg_lon((ext["lat_min"] + ext["lat_max"]) / 2)
        ratio = m_per_px_map / m_per_px_aff if m_per_px_aff else float("inf")
        scale_qc = {
            "drawn_m_per_px": round(m_per_px_map, 4),
            "affine_m_per_px": round(m_per_px_aff, 4),
            "ratio": round(ratio, 3),
            "verdict": ("图面比例尺与仿射 GSD 一致" if abs(ratio - 1) < 0.15
                        else "图面比例尺与实际距离偏差大，配准以控制点真实坐标为准（弃用比例尺）"),
        }

    # ⑤ 可复算报告
    report = {
        "image": str(image), "size": [width, height],
        "control_points": aff["cp"],
        "affine": {k: aff[k] for k in ("X0", "Xres", "Xrot", "Y0", "Yrot", "Yres")},
        "geotransform": [round(v, 9) for v in aff["geotransform"]],
        "rmse_m": aff["rmse_m"], "max_err_m": aff["max_err_m"],
        "residuals_m": aff["residuals_m"],
        "design_rank": aff["rank"], "condition": aff["condition"],
        "frame_extents": ext,
        "utm": {"zone": zone, "hemisphere": hemi, "epsg": epsg, "file": str(utm_tif)},
        "srs": {"wgs84": "EPSG:4326"},
        "scale_bar_qc": scale_qc,
        "outputs": {
            "wgs84_tif": str(wgs84_tif), "utm_tif": str(utm_tif) if make_utm else None,
            "world_file": str(wf), "jpg": str(jpg), "prj": str(jpg.with_suffix('.prj')),
        },
    }
    rj = out_dir / "georeference_report.json"
    rj.write_text(json.dumps(report, ensure_ascii=False, indent=2))

    # ⑥ 人读摘要
    summary = [
        f"图片地理配准 — {name}",
        f"尺寸 {width}×{height}  控制点 {len(aff['cp'])} 个  设计矩阵秩 {aff['rank']}",
        f"仿射系数 X0={aff['X0']:.6f} Xres={aff['Xres']:.6e} Xrot={aff['Xrot']:.6e}"
        f"  Y0={aff['Y0']:.6f} Yrot={aff['Yrot']:.6e} Yres={aff['Yres']:.6e}",
        f"精度 RMSE={aff['rmse_m']/1000:.3f} km  最大误差={aff['max_err_m']/1000:.3f} km",
        f"图幅 {ext['lon_min']}°–{ext['lon_max']}°E, {ext['lat_min']}°–{ext['lat_max']}°N",
        f"成果：{report['outputs']['wgs84_tif']}",
        f"      {report['outputs']['world_file']} (+.prj)   {report['outputs']['utm_tif']}",
    ]
    (out_dir / "georeference_summary.txt").write_text("\n".join(summary) + "\n")

    print("\n" + "\n".join(summary))
    print(f"报告: {rj}")
    return report


# ============ 控制点对照网格（人工量像素坐标的辅助） ============
def make_control_point_grid(image_path, cp_list=None, out_png="ctrlgrid.png",
                            step=50, mark_cp=True):
    """在图上叠像素坐标网格 + 标注，方便人工读控制点 (col,row)。
    step：网格间隔像素数。cp_list：可选控制点 dict（同 spec 内结构，只取 col/row/name）。
    """
    from PIL import Image, ImageDraw, ImageFont
    im = Image.open(image_path).convert("RGB")
    w, h = im.size
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 14)
    except Exception:
        font = ImageFont.load_default()
    color = (255, 0, 128, 255)
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=color, width=1)
        d.text((x + 2, 2), str(x), fill=(255, 255, 0, 255), font=font)
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=color, width=1)
        d.text((2, y + 2), str(y), fill=(255, 255, 0, 255), font=font)
    if mark_cp and cp_list:
        for c in cp_list:
            x, y = int(c["col"]), int(c["row"])
            d.ellipse([x - 8, y - 8, x + 8, y + 8], outline=(0, 255, 0, 255), width=2)
            d.text((x + 10, y - 14), f"({x},{y}) {c.get('name','')}",
                   fill=(0, 255, 0, 255), font=font)
    out = Image.alpha_composite(im.convert("RGBA"), ov).convert("RGB")
    out.save(out_png)
    print(f"  对照网格: {out_png}（步长 {step}px）")
    return out_png


# ============ CLI ============
if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="图片地理配准（控制点仿射 → GeoTIFF/UTM/世界文件）")
    ap.add_argument("spec", help="控制点 JSON 文件或 JSON 字符串")
    ap.add_argument("-o", "--out-dir", default="./geo_out", help="输出目录")
    ap.add_argument("--name", help="成果前缀（默认用图片名）")
    ap.add_argument("--no-utm", action="store_true", help="跳过 UTM 投影版")
    ap.add_argument("--grid", metavar="STEP", help="生成对照网格，STEP=网格间隔像素")
    ap.add_argument("--grid-out", default="ctrlgrid.png", help="对照网格输出路径")
    args = ap.parse_args()

    spec = load_spec(args.spec)
    rep = georeference(spec, args.out_dir, name=args.name, make_utm=not args.no_utm)
    if args.grid:
        make_control_point_grid(spec["image"], spec.get("control_points"),
                                args.grid_out, step=int(args.grid))
    print("\n配准完成。")
