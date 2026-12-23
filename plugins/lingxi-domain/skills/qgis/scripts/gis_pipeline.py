#!/usr/bin/env python3
"""
GIS 10 阶段完整管线（SkillsGeo 增强版）
========================================
端到端流水线：
  数据获取 → 质量校验 → GPS配准 → 正射拼接
      → 几何校准 → 影像镶嵌 → NDVI计算
      → 变化检测 → 空间分析 → 制图发布

用法示例：
  python3 gis_pipeline.py full ~/photos/drone/ -o ~/output/full/
  python3 gis_pipeline.py ndvi ~/output/mosaic.tif -o ~/output/ndvi/
  python3 gis_pipeline.py change ndvi_2024.tif ndvi_2025.tif -o ~/output/change/
  python3 gis_pipeline.py deliver ~/output/full/ -o ~/output/deliverable/
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from datetime import datetime


def _setup_gdal_env():
    """配置 GDAL 库路径（macOS 插件 rpath 修复）"""
    env_map = {
        "DYLD_LIBRARY_PATH": "/opt/local/lib",
        "GDAL_DRIVER_PATH": "/opt/local/lib/gdalplugins",
    }
    for k, v in env_map.items():
        if v and os.path.exists(v):
            os.environ[k] = v

_setup_gdal_env()


# ============ 阶段 1: 数据获取 ============
def stage1_data_acquisition(input_dir, output_dir):
    """标准化影像集 + 元数据 manifest"""
    print(f"\n[阶段1] 数据获取: {input_dir}")
    os.makedirs(output_dir, exist_ok=True)

    exts = ("*.jpg", "*.jpeg", "*.tif", "*.tiff", "*.png", "*.DNG", "*.NEF", "*.RAW")
    files = []
    for ext in exts:
        files.extend(Path(input_dir).glob(ext))
        files.extend(Path(input_dir).glob(ext.upper()))

    if not files:
        print("  [错误] 输入目录中没有影像文件")
        return None

    manifest = {
        "source_dir": str(input_dir),
        "acquired_at": datetime.now().isoformat(),
        "file_count": len(files),
        "files": [
            {"name": f.name, "size_bytes": f.stat().st_size}
            for f in sorted(files)
        ],
    }
    manifest_path = os.path.join(output_dir, "manifest.json")
    with open(manifest_path, "w") as fh:
        json.dump(manifest, fh, indent=2, ensure_ascii=False)
    print(f"  共 {len(files)} 个影像文件，manifest -> {manifest_path}")
    return manifest


# ============ 阶段 2: 数据质量检查 ============
def stage2_data_qa(input_dir, output_dir, gdal_bin="gdalinfo"):
    """影像质量校验：CRS / 波段 / 尺寸 / Nodata"""
    print(f"\n[阶段2] 数据质量检查: {input_dir}")
    os.makedirs(output_dir, exist_ok=True)
    qa_report = {"checks": [], "passed": True, "warnings": []}

    for f in sorted(Path(input_dir).iterdir()):
        if f.suffix.lower() not in (".tif", ".tiff"):
            continue
        try:
            r = subprocess.run([gdal_bin, "-stat", str(f)],
                               capture_output=True, text=True, timeout=30)
            info = r.stdout
            if "ERROR" in r.stderr or not info.strip():
                qa_report["checks"].append({"file": f.name, "status": "FAIL",
                                            "reason": r.stderr[:200]})
                qa_report["passed"] = False
            else:
                qa_report["checks"].append({"file": f.name, "status": "OK"})
        except FileNotFoundError:
            qa_report["warnings"].append(f"未找到 {gdal_bin}，跳过 GDAL 校验")
            break
        except subprocess.TimeoutExpired:
            qa_report["checks"].append({"file": f.name, "status": "TIMEOUT"})
            qa_report["passed"] = False

    report_path = os.path.join(output_dir, "qa_report.json")
    with open(report_path, "w") as fh:
        json.dump(qa_report, fh, indent=2, ensure_ascii=False)

    status = "✓ 通过" if qa_report["passed"] else "✗ 未通过"
    print(f"  QA 结果: {status} -> {report_path}")
    return qa_report


# ============ 阶段 3: GPS 配准 ============
def stage3_gps_georeference(input_dir, output_dir):
    """提取 EXIF GPS + 生成配准 GeoTIFF"""
    print(f"\n[阶段3] GPS 配准: {input_dir}")
    os.makedirs(output_dir, exist_ok=True)

    scripts_dir = _find_scripts()
    if scripts_dir:
        sys.path.insert(0, str(scripts_dir))

    records = None
    try:
        import uav_photo_pipeline as upp
        gps_json = os.path.join(output_dir, "gps_records.json")
        records = upp.extract_gps_batch(input_dir, gps_json)
        print(f"  提取 {len(records)} 条 GPS 记录")
    except ImportError:
        print("  [跳过] uav_photo_pipeline 不可用")
        records = []

    geotiffs = []
    try:
        import uav_area_measurement as uam
        geotiff_dir = os.path.join(output_dir, "geotiffs")
        geotiffs = uam.generate_geotiffs(input_dir, geotiff_dir, records)
        print(f"  生成 {len(geotiffs)} 个配准 GeoTIFF")
    except ImportError:
        print("  [跳过] uav_area_measurement 不可用")

    return {"records": records or [], "geotiffs": geotiffs}


# ============ 阶段 4: 正射拼接 ============
def stage4_ortho_mosaic(geotiff_dir, output_path):
    """多景 GeoTIFF 正射镶嵌（gdalwarp）"""
    print(f"\n[阶段4] 正射拼接: {geotiff_dir} -> {output_path}")
    tifs = sorted(Path(geotiff_dir).glob("*.tif")) + sorted(Path(geotiff_dir).glob("*.tiff"))
    if not tifs:
        print("  [错误] 没有 GeoTIFF")
        return None
    if len(tifs) == 1:
        shutil.copy2(str(tifs[0]), output_path)
        print(f"  单景直接复制: {output_path}")
        return output_path

    cmd = ["gdalwarp", "-r", "cubic", "-overwrite", "-of", "GTiff"] + \
          [str(t) for t in tifs] + [output_path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"  [错误] gdalwarp 失败: {r.stderr[:300]}")
        return None
    print(f"  镶嵌完成: {output_path} ({len(tifs)} 景)")
    return output_path


# ============ 阶段 5: 几何基准校准 ============
def stage5_geometric_calibration(input_tif, output_tif, crs="EPSG:4490"):
    """gdalwarp -tps 变换到目标 CRS（CGCS2000）"""
    print(f"\n[阶段5] 几何基准校准: {input_tif} -> {output_tif}")
    cmd = ["gdalwarp", "-tps", "-r", "cubic", "-t_srs", crs, input_tif, output_tif]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"  [错误] 校准失败: {r.stderr[:300]}")
        return input_tif
    print(f"  校准完成: {output_tif} (CRS={crs})")
    return output_tif


# ============ 阶段 6: 影像镶嵌 ============
def stage6_image_mosaicking(geotiff_dir, output_path):
    """多景 GeoTIFF 无缝镶嵌"""
    print(f"\n[阶段6] 影像镶嵌: {geotiff_dir} -> {output_path}")
    tifs = sorted(Path(geotiff_dir).glob("*.tif")) + sorted(Path(geotiff_dir).glob("*.tiff"))
    if not tifs:
        print("  [错误] 目录下没有 GeoTIFF")
        return None
    if len(tifs) == 1:
        shutil.copy2(str(tifs[0]), output_path)
        return output_path

    cmd = ["gdalwarp", "-r", "cubic", "-overwrite", "-of", "GTiff"] + \
          [str(t) for t in tifs] + [output_path]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        print(f"  [错误] 镶嵌失败: {r.stderr[:300]}")
        return None
    print(f"  镶嵌完成: {output_path} ({len(tifs)} 景)")
    return output_path


# ============ 阶段 7: NDVI 计算（GDAL/PIL 双后端） ============
def stage7_ndvi_calculation(input_tif, output_tif):
    """
    NDVI 计算
    多光谱：NDVI = (NIR − Red) / (NIR + Red)
    RGB 近似：NDVI ≈ Green × 0.5
    后端：osgeo 绑定优先（保留地理参考），无则 PIL+numpy
    """
    print(f"\n[阶段7] NDVI 计算: {input_tif} -> {output_tif}")
    import numpy as np

    bands = []
    backend = None
    geo_transform = None
    projection = None

    # 尝试 GDAL 后端
    try:
        from osgeo import gdal
        ds = gdal.Open(input_tif)
        if ds is not None:
            for i in range(1, ds.RasterCount + 1):
                band = ds.GetRasterBand(i)
                bands.append(band.ReadAsArray().astype(np.float32))
            geo_transform = ds.GetGeoTransform()
            projection = ds.GetProjection()
            ds = None
            backend = 'gdal'
    except (ImportError, Exception):
        pass

    # 回退 PIL 后端
    if not bands:
        from PIL import Image
        img = Image.open(input_tif)
        arr = np.array(img)
        if arr.ndim == 2:
            bands = [arr.astype(np.float32)]
        else:
            bands = [arr[:, :, c].astype(np.float32) for c in range(arr.shape[2])]
        backend = 'pil'

    if not bands:
        print("  [错误] 无法读取影像")
        return None

    n_bands = len(bands)
    if n_bands >= 4:
        nir, red = bands[3], bands[0]
        denom = nir + red
        denom[denom == 0] = 1
        ndvi = ((nir - red) / denom) * 255
        print(f"  4波段多光谱 NDVI（NIR-band4, R-band1）via {backend}")
    elif n_bands == 3:
        ndvi = (bands[1] * 0.5).astype(np.float32)
        print(f"  3波段 RGB 近似 NDVI（Green-band2）via {backend}")
    elif n_bands == 1:
        ndvi = bands[0].copy()
        print(f"  单波段近似（灰度直通）via {backend}")
    else:
        print(f"  [错误] 波段数 {n_bands} 不支持")
        return None

    ndvi_uint8 = np.clip(ndvi, 0, 255).astype(np.uint8)

    if backend == 'gdal':
        from osgeo import gdal
        h, w = ndvi_uint8.shape
        out = gdal.GetDriverByName("GTiff").Create(output_tif, w, h, 1,
                                                   gdal.GDT_Byte, options=["COMPRESS=LZW"])
        out.SetGeoTransform(geo_transform)
        out.SetProjection(projection)
        out.GetRasterBand(1).WriteArray(ndvi_uint8)
        out.FlushCache()
        out = None
    else:
        from PIL import Image
        Image.fromarray(ndvi_uint8).save(output_tif)

    print(f"  NDVI 输出: {output_tif}")
    return output_tif


# ============ 阶段 8: 变化检测（GDAL/PIL 双后端） ============
def stage8_change_detection(ndvi_a, ndvi_b, output_dir, threshold=10):
    """双时相 NDVI 变化检测：change = |NDVI_B - NDVI_A| > threshold"""
    print(f"\n[阶段8] 变化检测: {ndvi_a} vs {ndvi_b} (阈值={threshold})")
    os.makedirs(output_dir, exist_ok=True)

    import numpy as np
    backend = None
    geo_transform = None
    projection = None

    arr_a = arr_b = None
    try:
        from osgeo import gdal
        ds_a, ds_b = gdal.Open(ndvi_a), gdal.Open(ndvi_b)
        if ds_a and ds_b:
            arr_a = ds_a.GetRasterBand(1).ReadAsArray().astype(np.float32)
            arr_b = ds_b.GetRasterBand(1).ReadAsArray().astype(np.float32)
            geo_transform = ds_a.GetGeoTransform()
            projection = ds_a.GetProjection()
            ds_a = ds_b = None
            backend = 'gdal'
    except (ImportError, Exception):
        pass

    if arr_a is None:
        from PIL import Image
        arr_a = np.array(Image.open(ndvi_a)).astype(np.float32)
        arr_b = np.array(Image.open(ndvi_b)).astype(np.float32)
        backend = 'pil'

    if arr_a.shape != arr_b.shape:
        print(f"  [错误] 尺寸不匹配: {arr_a.shape} vs {arr_b.shape}")
        return None

    diff = np.abs(arr_b - arr_a)
    changed = (diff > threshold).astype(np.uint8) * 255

    change_tif = os.path.join(output_dir, "change_map.tif")
    if backend == 'gdal':
        from osgeo import gdal
        h, w = changed.shape
        out = gdal.GetDriverByName("GTiff").Create(change_tif, w, h, 1, gdal.GDT_Byte)
        out.SetGeoTransform(geo_transform)
        out.SetProjection(projection)
        out.GetRasterBand(1).WriteArray(changed)
        out.FlushCache()
        out = None
    else:
        from PIL import Image
        Image.fromarray(changed).save(change_tif)

    changed_pixels = int(np.sum(changed > 0))
    total_pixels = arr_a.size
    pct = changed_pixels / total_pixels * 100

    stats = {
        "image_a": ndvi_a, "image_b": ndvi_b, "threshold": threshold,
        "changed_pixels": changed_pixels, "total_pixels": total_pixels,
        "changed_pct": round(pct, 2), "output": change_tif, "backend": backend,
    }
    stats_path = os.path.join(output_dir, "change_stats.json")
    with open(stats_path, "w") as fh:
        json.dump(stats, fh, indent=2, ensure_ascii=False)

    print(f"  变化像素: {changed_pixels}/{total_pixels} ({pct:.1f}%) via {backend}")
    print(f"  变化图斑: {change_tif}")
    return stats


# ============ 阶段 9: 空间分析 ============
def stage9_spatial_analysis(input_dir, output_dir, crs="EPSG:4490"):
    """基于成果影像/矢量进行面积统计与空间分析"""
    print(f"\n[阶段9] 空间分析: {input_dir} -> {output_dir}")
    os.makedirs(output_dir, exist_ok=True)

    scripts_dir = _find_scripts()
    if scripts_dir:
        sys.path.insert(0, str(scripts_dir))

    results = {}
    try:
        import uav_area_measurement as uam
        footprints = os.path.join(input_dir, "photo_footprints.geojson")
        if os.path.exists(footprints):
            results["area_measurement"] = uam.measure_area_process(footprints, output_dir, crs)
            print(f"  面积测量完成")
    except (ImportError, Exception) as e:
        print(f"  [跳过] 面积测量: {e}")

    change_stats = os.path.join(input_dir, "change_stats.json")
    if os.path.exists(change_stats):
        with open(change_stats) as fh:
            stats = json.load(fh)
        results["change_area"] = {
            "changed_pct": stats.get("changed_pct"),
            "note": "相对面积百分比，绝对面积需结合像素分辨率计算"
        }
        print(f"  变化面积: {stats.get('changed_pct', '?')}%")

    summary_path = os.path.join(output_dir, "spatial_analysis.json")
    with open(summary_path, "w") as fh:
        json.dump(results, fh, indent=2, ensure_ascii=False, default=str)
    print(f"  分析汇总: {summary_path}")
    return results


# ============ 阶段 10: 制图发布 ============
def stage10_cartography_delivery(workdir, output_dir):
    """生成制图检查清单 + 成果目录归档"""
    print(f"\n[阶段10] 制图输出 + 发布检查: {workdir} -> {output_dir}")
    os.makedirs(output_dir, exist_ok=True)

    # 制图排版 QA（原有 7 项）—— 归入 cartography_qa，与交付验收四连分维度，不混排。
    cartography_qa = [
        {"item": "坐标系一致 (CGCS2000/EPSG:4490)", "status": "待验证"},
        {"item": "图例完整 (NDVI 分级 / 变化分类)", "status": "待验证"},
        {"item": "比例尺 + 指北针", "status": "待验证"},
        {"item": "注记 (地名/河流/道路)", "status": "待验证"},
        {"item": "色彩无障碍 (色盲可辨)", "status": "待验证"},
        {"item": "元数据 (时间/传感器/分辨率)", "status": "待验证"},
        {"item": "不确定性标注 (变化阈值敏感性)", "status": "待验证"},
    ]

    # 交付验收四连 —— 与 interactive-map-builder/references/delivery_sop.md 的 B1-B4 对齐。
    # 口径：AI 省重复代码，空间数据对不对、能不能外发，必须人过一遍。
    # 本管线产物是静态制图 (TIFF/PNG)，WebGIS/HTML 交付项用 applies_to 单独标注。
    delivery_acceptance = [
        {"group": "B1 数据正确性", "item": "抽样核对 20+ 点位落位，无系统偏移（对照已知地标/正射底图）", "status": "待人工核验", "applies_to": "全部"},
        {"group": "B1 数据正确性", "item": "NDVI 分级/变化检测结果与源数据一致，可按阈值/筛选手工复数", "status": "待人工核验", "applies_to": "全部"},
        {"group": "B1 数据正确性", "item": "属性/注记无错列、无静默空值、无重复记录", "status": "待人工核验", "applies_to": "全部"},
        {"group": "B2 换机打开", "item": "在另一台电脑/干净环境打开成果，能正常显示或交互，无缺字体图标、无控制台报错", "status": "待人工核验", "applies_to": "WebGIS/HTML 交付必查；静态 TIFF/PNG 用看图软件确认可打开即可"},
        {"group": "B3 底图联网", "item": "明确底图/瓦片是否需联网；离线或内网降级时业务仍可读并给出本地化提示；把『需联网/可离线』写进交付说明", "status": "待人工核验", "applies_to": "仅 WebGIS/交互交付适用；静态制图不适用"},
        {"group": "B4 涉密/不可外发", "item": "逐层过字段：坐标精度、监测点、耕地/永久基本农田红线、内部编号、个人信息等，判定能否外发", "status": "待人工核验", "applies_to": "全部"},
        {"group": "B4 涉密/不可外发", "item": "定脱敏策略（降精度/删列/留空/拆数据集）并记录到交付说明", "status": "待人工核验", "applies_to": "全部"},
        {"group": "B4 涉密/不可外发", "item": "交付渠道（本地双击/内网/公网）与数据密级匹配", "status": "待人工核验", "applies_to": "全部"},
    ]

    checklist = {
        "generated_at": datetime.now().isoformat(),
        "workdir": str(workdir),
        "sop_ref": "interactive-map-builder/references/delivery_sop.md (四连: B1数据正确性 / B2换机打开 / B3底图联网 / B4涉密审查)",
        "cartography_qa": cartography_qa,
        "delivery_acceptance": delivery_acceptance,
        "deliverables": [],
        "publish_ready": False,
        "publish_gate": "publish_ready 仅在 cartography_qa 全部通过 且 delivery_acceptance 全部『已通过』后手工置 True；B 组核验 AI 不替人做。",
    }

    for f in sorted(Path(workdir).rglob("*")):
        if f.is_file() and f.suffix.lower() in (".tif", ".tiff", ".geojson", ".json", ".png", ".pdf"):
            checklist["deliverables"].append({
                "name": str(f.relative_to(workdir)),
                "size_kb": f.stat().st_size // 1024,
            })

    # matplotlib 预览
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np

        candidates = list(Path(workdir).glob("final_mosaic.tif")) + list(Path(workdir).glob("*.tif"))
        if candidates:
            from PIL import Image
            arr = np.array(Image.open(str(candidates[0])))
            if arr.ndim == 3:
                arr = arr[:, :, 0]
            fig, ax = plt.subplots(figsize=(8, 6), dpi=100)
            ax.imshow(arr, cmap="gray")
            ax.set_title("Ortho Mosaic Preview", fontsize=10)
            ax.axis("off")
            preview_path = os.path.join(output_dir, "preview.png")
            fig.savefig(preview_path, bbox_inches="tight")
            plt.close(fig)
            checklist["deliverables"].append({"name": "preview.png",
                                              "size_kb": os.path.getsize(preview_path) // 1024})
            print(f"  预览图: {preview_path}")
    except ImportError:
        print("  [跳过] matplotlib 不可用")

    cl_path = os.path.join(output_dir, "delivery_checklist.json")
    with open(cl_path, "w") as fh:
        json.dump(checklist, fh, indent=2, ensure_ascii=False)
    print(f"  发布检查清单: {cl_path}")
    print(f"  成果文件: {len(checklist['deliverables'])} 个")
    print(f"  制图排版 QA: {len(cartography_qa)} 项待验证；交付验收四连: {len(delivery_acceptance)} 项待人工核验 (B1-B4)")
    return checklist


# ============ 完整管线 ============
def run_full_pipeline(input_dir, output_dir=None, crs="EPSG:4490"):
    """端到端 10 阶段管线"""
    if output_dir is None:
        output_dir = os.path.join(input_dir, "pipeline_output")
    os.makedirs(output_dir, exist_ok=True)

    print("=" * 72)
    print("  GIS 10 阶段完整管线（SkillsGeo 增强版）")
    print(f"  输入: {input_dir}\n  输出: {output_dir}\n  CRS : {crs}")
    print("=" * 72)

    stage1_data_acquisition(input_dir, os.path.join(output_dir, "stage1_manifest"))
    qa = stage2_data_qa(input_dir, os.path.join(output_dir, "stage2_qa"))
    if qa and not qa.get("passed", True):
        print("\n  ⚠ 质量校验未通过，管线继续但标记风险")

    gps_result = stage3_gps_georeference(input_dir, os.path.join(output_dir, "stage3_gps"))

    geotiff_dir = os.path.join(output_dir, "stage3_gps", "geotiffs")
    ortho_path = os.path.join(output_dir, "stage4_ortho.tif")
    if os.path.isdir(geotiff_dir) and any(Path(geotiff_dir).glob("*.tif*")):
        stage4_ortho_mosaic(geotiff_dir, ortho_path)
    else:
        print("\n[阶段4] [跳过] 无 GeoTIFF 可拼接")
        ortho_path = None

    calib_path = os.path.join(output_dir, "stage5_calibrated.tif")
    if ortho_path and os.path.isfile(ortho_path):
        stage5_geometric_calibration(ortho_path, calib_path, crs)
    else:
        print("\n[阶段5] [跳过]")
        calib_path = None

    mosaic_dir = os.path.join(output_dir, "stage6_mosaic")
    mosaic_path = os.path.join(mosaic_dir, "final_mosaic.tif")
    if calib_path and os.path.isfile(calib_path):
        os.makedirs(mosaic_dir, exist_ok=True)
        n = len(list(Path(geotiff_dir).glob("*.tif*"))) if os.path.isdir(geotiff_dir) else 1
        if n > 1:
            stage6_image_mosaicking(geotiff_dir, mosaic_path)
        else:
            shutil.copy2(calib_path, mosaic_path)
            print(f"\n[阶段6] 单景直接复制为镶嵌: {mosaic_path}")
    else:
        print("\n[阶段6] [跳过]")
        mosaic_path = None

    ndvi_path = os.path.join(output_dir, "stage7_ndvi.tif")
    if mosaic_path and os.path.isfile(mosaic_path):
        stage7_ndvi_calculation(mosaic_path, ndvi_path)
    else:
        print("\n[阶段7] [跳过]")
        ndvi_path = None

    change_dir = os.path.join(output_dir, "stage8_change")
    ndvi_b = next((f for f in Path(output_dir).glob("*.tif") if "ndvi_b" in f.name), None)
    if ndvi_path and os.path.isfile(ndvi_path) and ndvi_b:
        stage8_change_detection(ndvi_path, str(ndvi_b), change_dir)
    else:
        print("\n[阶段8] [跳过] 无双时相 NDVI")

    stage9_spatial_analysis(output_dir, os.path.join(output_dir, "stage9_analysis"), crs)
    stage10_cartography_delivery(output_dir, os.path.join(output_dir, "stage10_delivery"))

    print("\n" + "=" * 72)
    print("  ✓ 10 阶段管线完成")
    print(f"  全部产物: {output_dir}")
    print("=" * 72)


def _find_scripts():
    """定位 qgis 技能 scripts 目录"""
    candidates = [
        Path(os.environ.get("QGIS_SKILL_DIR", "")),
        Path(__file__).resolve().parent,
    ]
    for p in candidates:
        if p and (p / "uav_photo_pipeline.py").exists():
            return p
    return None


def main():
    parser = argparse.ArgumentParser(description="GIS 10 阶段完整管线（SkillsGeo 增强版）")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("full", help="完整 10 阶段管线")
    p.add_argument("input_dir")
    p.add_argument("-o", "--output-dir")
    p.add_argument("--crs", default="EPSG:4490")

    p = sub.add_parser("ndvi", help="NDVI 计算")
    p.add_argument("input_tif")
    p.add_argument("-o", "--output", required=True)

    p = sub.add_parser("change", help="双时相变化检测")
    p.add_argument("ndvi_a")
    p.add_argument("ndvi_b")
    p.add_argument("-o", "--output-dir", required=True)
    p.add_argument("--threshold", type=int, default=10)

    p = sub.add_parser("deliver", help="制图输出 + 发布检查")
    p.add_argument("workdir")
    p.add_argument("-o", "--output-dir", required=True)

    args = parser.parse_args()

    if args.command == "full":
        run_full_pipeline(args.input_dir, args.output_dir, args.crs)
    elif args.command == "ndvi":
        stage7_ndvi_calculation(args.input_tif, args.output)
    elif args.command == "change":
        stage8_change_detection(args.ndvi_a, args.ndvi_b, args.output_dir, args.threshold)
    elif args.command == "deliver":
        stage10_cartography_delivery(args.workdir, args.output_dir)


if __name__ == "__main__":
    main()
