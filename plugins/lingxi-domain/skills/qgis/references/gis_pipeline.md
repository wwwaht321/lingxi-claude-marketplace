# GIS 10 阶段完整管线（SkillsGeo 增强版）

基于 SkillsGeo 平台三大技能包 + qgis 技能，形成「采集→校验→配准→正射→校准→镶嵌→NDVI→变化检测→分析→制图发布」端到端管线。

## 管线全景

```
[1] 数据获取 ──→ [2] 质量校验 ──→ [3] GPS配准 ──→ [4] 正射拼接
                                                          │
       [10] 制图发布 ←── [9] 空间分析 ←── [8] 变化检测 ←── [7] NDVI ←── [6] 镶嵌 ←── [5] 几何校准
```

## 各阶段说明

### 阶段 1: 数据获取 (Data Acquisition)
| 项目 | 说明 |
|------|------|
| 输入 | 无人机影像目录 / 天地图 WMTS URL / 资源卫星数据 |
| 输出 | 标准化影像集 + 元数据 manifest.json |
| 工具 | `gdal_translate` / `wget` 天地图 / WebODM 重建 |
| SkillsGeo 对应 | `muend/geoai-skills` → `geo-data-engineering` |
| 关键校验 | 分辨率、波段数、云量、时间一致性 |

### 阶段 2: 数据质量检查 (Data QA)
| 项目 | 说明 |
|------|------|
| 输入 | 阶段 1 输出 |
| 输出 | QA 报告 + 通过/不通过标记 |
| 工具 | `gdalinfo`（波段/CRS/尺寸）+ Python 检查 |
| SkillsGeo 对应 | `danmaps/gis-agent-skills` → `/analysis-readiness-check` + `/data-smells-summary` |
| 关键校验 | CRS 合法性、无全零波段、像素值域合理、无 Nodata 溢出 |

### 阶段 3: GPS 配准 (GPS Georeference)
| 项目 | 说明 |
|------|------|
| 输入 | 带 EXIF GPS 的 JPEG/RAW + KML 轨迹 |
| 输出 | 地理配准 GeoTIFF + 残差报告 |
| 工具 | `uav_photo_pipeline.extract_gps_batch` + GDAL |
| SkillsGeo 对应 | `muend/geoai-skills` → `remote-sensing-analysis`（传感器可比性） |
| 关键校验 | GPS 精度 ≤ 5m、配准残差 ≤ 2px |

### 阶段 4: 正射拼接 (Ortho Mosaic)
| 项目 | 说明 |
|------|------|
| 输入 | 多张配准 GeoTIFF |
| 输出 | 正射影像 GeoTIFF |
| 工具 | WebODM（高精度）/ `gdalwarp` 多输入（快速） |
| SkillsGeo 对应 | `isaaccorley/geospatial-skills` → `gdal` skill |
| 关键校验 | 无缝隙、无错位、分辨率一致 |

### 阶段 5: 几何基准校准 (Geometric Calibration)
| 项目 | 说明 |
|------|------|
| 输入 | 正射影像 + 全国几何基准影像（CGCS2000） |
| 输出 | 校准后影像 |
| 工具 | `gdalwarp -tps`（GCP 多项式）/ 仿射变换 |
| SkillsGeo 对应 | `muend/geoai-skills` → `terrain-hydrology`（基准一致性） |
| 关键校验 | 控制点残差 ≤ 0.5px、均匀分布 |

### 阶段 6: 影像镶嵌 (Image Mosaicking)
| 项目 | 说明 |
|------|------|
| 输入 | 多景校准后 GeoTIFF |
| 输出 | 无缝镶嵌影像 + 覆盖率报告 |
| 工具 | `gdalwarp` 多输入 / `rasterio.merge` / `skimage.match_histograms` |
| SkillsGeo 对应 | `danmaps/gis-agent-skills` → `/post-run-validation` |
| 关键校验 | 无色差、无缝隙、Nodata 处理正确 |

### 阶段 7: NDVI 计算 (Vegetation Index)
| 项目 | 说明 |
|------|------|
| 输入 | 多光谱影像（含红光+近红外）或 RGB 近似 |
| 输出 | NDVI 栅格 |
| 工具 | Python NumPy 波段运算（GDAL/PIL 双后端） |
| SkillsGeo 对应 | `muend/geoai-skills` → `remote-sensing-analysis`（季节可比性） |
| 公式 | NDVI = (NIR − Red) / (NIR + Red)；RGB 近似 NDVI ≈ Green × 0.5 |
| 农业应用 | 长势监测、地膜覆盖识别、秸秆还田检测 |

### 阶段 8: 变化检测 (Change Detection)
| 项目 | 说明 |
|------|------|
| 输入 | 双时相 NDVI 栅格 |
| 输出 | 变化图斑 GeoTIFF + 变化面积统计 |
| 工具 | NumPy 像素差分 + 阈值分割 |
| SkillsGeo 对应 | `muend/geoai-skills` → `change-detection`（季节/传感器可比性 + 不确定性） |
| 关键校验 | 两时相季节一致、传感器一致、注册精度 < 0.5px |

### 阶段 9: 空间分析 + 面积测量 (Spatial Analysis)
| 项目 | 说明 |
|------|------|
| 输入 | 变化图斑 / 矢量边界 |
| 输出 | 面积统计报告（按地块/按类别） |
| 工具 | `uav_area_measurement` / shapely+pyproj（回退鞋带公式） |
| SkillsGeo 对应 | `muend/geoai-skills` → `spatial-statistics` + `mcda-suitability-analysis` |
| 农业应用 | 灌溉面积统计、耕地确权、种植结构变化 |

### 阶段 10: 制图输出 + 发布检查 (Cartography & Delivery)
| 项目 | 说明 |
|------|------|
| 输入 | 全部分析成果 |
| 输出 | PDF 图件 + `delivery_checklist.json`（制图排版 QA + 交付验收四连） + 成果目录 |
| 工具 | matplotlib / 检查脚本 |
| SkillsGeo 对应 | `danmaps/gis-agent-skills` → `/agol-publish-checklist` + `muend/geoai-skills` → `cartography-geoviz` |
| 制图排版 QA | 坐标系、比例尺、图例、指北针、注记、色彩无障碍、元数据完整、不确定性标注 |
| 交付验收四连 | 对齐 `interactive-map-builder/references/delivery_sop.md`：**B1 数据正确性**（抽样 20+ 点位无系统偏移 / 结果可手工复数 / 无错列空值）· **B2 换机打开**（另一台电脑双击可显 / WebGIS 交互控件仍可用）· **B3 底图联网**（仅 WebGIS；静态制图不适用）· **B4 涉密·不可外发**（逐层过字段 / 脱敏策略 / 交付渠道与密级匹配）|
| 发布门 | `publish_ready` 仅当制图 QA 全部通过 且 四连全部「已通过」后手工置 True；B 组 AI 不替人核验 |

## 数据流契约

| 节点 | 产物格式 | 坐标系统 | 精度 |
|------|---------|---------|------|
| 阶段 1→2 | JPEG/TIFF + manifest.json | WGS84 (EPSG:4326) | — |
| 阶段 2→3 | 通过 QA 的影像集 | WGS84 | — |
| 阶段 3→4 | 配准 GeoTIFF | CGCS2000 (EPSG:4490) | 残差 ≤ 2px |
| 阶段 4→5 | 正射 GeoTIFF | 任意 | — |
| 阶段 5→6 | 校准 GeoTIFF | CGCS2000 | 残差 ≤ 0.5px |
| 阶段 6→7 | 镶嵌 GeoTIFF | CGCS2000 | — |
| 阶段 7→8 | NDVI Float32 | CGCS2000 | — |
| 阶段 8→9 | 变化图斑 + 统计 | CGCS2000 | — |
| 阶段 9→10 | 图件 + 报告 | CGCS2000 | — |

## SkillsGeo 防护层（方法层规则）

| 防护 | 触发阶段 | 规则 |
|------|---------|------|
| CRS 守卫 | 3/4/5/6 | 报告面积/距离前 MUST 确认投影 CRS 的米制单位 |
| 季节可比性 | 7/8 | 双时相 MUST 同季节，不同季节禁用像素差分 |
| 不确定性报告 | 8/9 | 变化面积 MUST 附阈值敏感性分析 |
| 泄漏防护 | 9 | 空间验证 MUST 用空间块随机（非随机行） |
| 制图诚实 | 10 | 图例/分类 MUST 如实标注不确定性 |
| 安全失败 | 全部 | 数据不足 → 缩小结论范围或拒绝，不编造 |

## 农业环保应用映射

| 场景 | 管线裁剪 | 关键阶段 |
|------|---------|---------|
| 灌溉面积统计 | 1→2→3→4→6→9 | 跳过 NDVI/变化 |
| 地膜覆盖监测 | 1→2→3→4→6→7→8→9 | 双时相 NDVI 变化 |
| 种植结构变化 | 1→2→3→4→6→7→8→9→10 | 全管线 + 制图 |
| 面源污染排查 | 1→2→3→4→6 + 水文分析 | 叠加流域矢量 |
| 农作物估产 | 1→2→3→4→6→7→9 | NDVI 分类 + 面积 |
| 秸秆还田检测 | 1→2→3→4→6→7→8 | 近红外变化 |

## 脚本位置

- 管线主脚本：`scripts/gis_pipeline.py`（10 阶段编排，GDAL/PIL 双后端）
- 无人机脚本：`scripts/uav_photo_pipeline.py`、`scripts/uav_area_measurement.py`
- WebODM API：`scripts/webodm_api.py`（三维重建/点云/DSM）
- PDAL 点云：`scripts/pdal_cloud.py`（LAS/LAZ 处理/DEM 生成）
- S2 桥接：`scripts/s2_bridge.py`（Sentinel-2 NDVI 年合成时序）

## 扩展能力（3 个缺口补齐）

| 能力 | 工具 | 说明 |
|------|------|------|
| 三维重建 | `webodm_api.py` | WebODM API 客户端（.79:8300），任务全生命周期 |
| 点云处理 | `pdal_cloud.py` + PDAL 2.10.1 | LAS/LAZ 滤波/去噪/裁剪/转 DSM，30+ 格式 |
| 卫星 NDVI 时序 | `s2_bridge.py` + s2-timeseries | Sentinel-2 免 Key 逐年 NDVI 合成 + 双时相变化检测 |
