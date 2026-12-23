# PDAL 点云处理参考

本机已装 PDAL 2.10.1（`/opt/local/bin/pdal`），支持 LAS/LAZ/PLY/E57 等 30+ 种点云格式。

## 格式支持

| 类型 | 格式 | 用途 |
|------|------|------|
| 输入 | `.las` `.laz` `.ply` `.xyz` `.e57` `.pcd` `.csv` | 激光雷达/摄影测量输出 |
| 输出 | `.laz`(压缩) `.las` `.ply` `.xyz` `.pcd` | 通用交换 |
| 栅格 | `.tif` `.vrt` | 点云转 DEM/DSM |

## 核心命令

### 1. 点云信息
```bash
pdal info --summary input.laz    # 概览（点数、范围、维度）
pdal info --all input.laz        # 完整统计（各维度 min/max/mean）
pdal info --schema input.laz     # Schema（字段定义）
```

### 2. 格式转换
```bash
pdal translate input.las output.laz   # LAS → LAZ（压缩 60-70%）
pdal translate input.laz output.ply   # LAZ → PLY（可视化）
pdal translate input.ply output.las
```

### 3. 滤波
```bash
# 去噪 + 离群点
pdal translate input.las output.laz \
  filters.outlierremoval:mean_k=8,multiplier_mean_std=2.0 \
  filters.noise:stddev_threshold=1.0

# 地面/非地面分类（SMRF/PMF）
pdal translate input.las output.laz filters.smrf
```

### 4. 点云转栅格（DEM/DSM/CHM）
```bash
# writers.gdal 输出 DSM/DTM
pdal translate input.las dsm.tif writers.gdal:resolution=0.1:output_type=idw

# CHM = DSM - DTM（先分别出 DSM 与 DTM，再栅格差分）
```

### 5. 统计与裁剪
```bash
pdal info --breakout input.laz                            # 分类点数统计
pdal info --stats --dimensions=Z input.laz                # 高度统计
pdal translate input.las clipped.laz filters.crop:bbox="xmin,ymin,zmin,xmax,ymax,zmax"
pdal translate input.las clipped.laz filters.clipping:featurecollection=polygon.geojson
```

## JSON 管线

复杂操作写管线文件：
```json
{
  "pipeline": [
    { "type": "readers.las", "filename": "input.laz" },
    { "type": "filters.outlierremoval", "mean_k": 8, "multiplier_mean_std": 2.0 },
    { "type": "filters.smrf" },
    { "type": "writers.gdal", "filename": "dtm.tif", "resolution": 0.1, "output_type": "idw" }
  ]
}
```
```bash
pdal pipeline pipeline.json
```

## 农业环保应用

| 场景 | 管线 | 关键参数 |
|------|------|---------|
| 树高统计 | LAZ → CHM → 栅格统计 | CHM 分辨率 0.5m |
| 耕地坡度 | LAZ → DTM → 坡度栅格 | DTM 分辨率 0.1m |
| 秸秆还田检测 | 双时相点云差分 | 像素级高度变化 |
| 灌溉渠测量 | 矢量裁剪 + 断面分析 | 分类 2/3 点 |
| 建筑变化 | 双时相 DSM 差分 | 建筑分类 5-6 点 |
