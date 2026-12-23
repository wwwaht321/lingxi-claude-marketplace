---
name: qgis
version: 2.2.0
description: GIS/无人机摄影测量综合技能——10 阶段管线（QA→GPS配准→正射→几何校准→镶嵌→NDVI→变化检测→空间分析→制图发布）、WebODM 三维重建、PDAL 点云、S2 年合成时序、配准核验、图片控制点地理配准（无坐标规划图/扫描件挂 WGS84/UTM 坐标）、WebGIS 模式。触发词：qgis、gis、上地图、无人机照片、cad配准、空间分析、ndvi、变化检测、测绘管线、gis管线、遥感分析、点云、lidar、激光雷达、webodm、三维重建、s2时序、ndvi年合成、dsm、dtm、chm、白模、三维挤出、空间索引、智能匹配、地块筛选、webgis、gdb、园区、uihub、浮层、配准核验、红线、IoU、模板匹配、web mercator、3857、图片配准、地图配准、无坐标图、规划图配准、扫描图配准、控制点、仿射、georeferencing、世界文件、jgw、tfw、挂坐标、给图加经纬度、utm
---

# GIS 决策树

用户提到 GIS/无人机/遥感任务时，按意图路由：

├─ **无人机照片上地图** → EXIF GPS 提取 + 地理配准 + KML 轨迹
│  └─ 脚本 scripts/uav_photo_pipeline.py（extract_gps_batch / generate_geotiffs）
├─ **面积测量** → GeoTIFF 面积统计（CGCS2000 投影）
│  └─ 脚本 scripts/uav_area_measurement.py（measure_area_process）
├─ **端到端工作流（5阶段）** → GPS→正射→校准→镶嵌→面积
│  └─ 参考 references/gis_workflow.md，脚本 scripts/gis_workflow.py
├─ **10 阶段完整管线（SkillsGeo 增强版）** → 采集→QA→配准→正射→校准→镶嵌→NDVI→变化检测→空间分析→制图发布
│  ├─ 全管线 → `python3 scripts/gis_pipeline.py full ~/photos/ -o ~/output/`
│  ├─ 仅 NDVI → `python3 scripts/gis_pipeline.py ndvi mosaic.tif -o ndvi.tif`
│  ├─ 双时相变化检测 → `python3 scripts/gis_pipeline.py change ndvi_A.tif ndvi_B.tif -o change/`
│  └─ 制图发布 → `python3 scripts/gis_pipeline.py deliver workdir/ -o deliverable/`
│  参考 references/gis_pipeline.md；`delivery_checklist.json` 含制图排版 QA + 交付验收四连 B1-B4（B4 涉密审查），对齐 interactive-map-builder/references/delivery_sop.md
├─ **图片地理配准（无坐标图挂坐标）** → 规划图/扫描件/卫星截图用可辨识控制点 + 一阶仿射挂 WGS84/UTM 坐标
│  ├─ 辅助：make_control_point_grid 叠像素网格，人工量控制点 (col,row)
│  ├─ 出 4 套成果：WGS84 GeoTIFF（全仿射）/ UTM 米制版 / JPG+世界文件 / 可复算报告
│  ├─ QC：残差 RMSE、设计矩阵秩、图面比例尺 vs 仿射 GSD（偏差大则弃比例尺用控制点）
│  ├─ 脚本 scripts/image_georeference.py
│  └─ 参考 references/image_georeference.md（公众号「workbuddy 自动配准一张图」）
├─ **配准核验** → PDF红线/截图矢量 vs 影像底图，配准后可信度证明
│  ├─ SIFT 失败（时相差异大）→ 三级金字塔模板匹配（6m→3m→1m NCC）
│  ├─ Web Mercator 3857 → CGCS2000 必须逐像素重投影（中纬度 27% 放大坑）
│  ├─ 自证三件套：强峰唯一 / 错位归零 / 零点最优
│  ├─ 叠合判据：IoU ≥ 0.9 判同一地块；误差分层表述（位置存疑/面积硬结论）
│  └─ 参考 references/registration_verification.md
├─ **影像镶嵌** → 多景拼接/羽化/直方图匹配
│  └─ 参考 references/image_mosaic.md
├─ **影像几何校准** → 全国 0.5m 几何基准影像（CGCS2000 开放共享）
│  └─ 参考 references/geometric_baseline_imagery.md
├─ **WebODM 三维重建** → 无人机影像 → 点云/DSM/正射（.79:8300）
│  ├─ 上传 → `python3 scripts/webodm_api.py upload ~/photos/ -n 任务名`
│  ├─ 状态/下载 → `python3 scripts/webodm_api.py status <uuid>` / `download <uuid>`
│  └─ 客户端脚本 scripts/webodm_api.py（NodeODM REST 全生命周期）
├─ **PDAL 点云处理** → LAS/LAZ/PLY 滤波/去噪/裁剪/转 DSM
│  ├─ `python3 scripts/pdal_cloud.py info|compress|clean|rasterize|clip|diff|stats|convert`
│  └─ 参考 references/pdal_pointcloud.md（本机 PDAL 2.10.1 /opt/local/bin/pdal）
├─ **S2 NDVI 年合成时序** → Sentinel-2 免 Key 逐年 NDVI + 变化检测
│  └─ `python3 scripts/s2_bridge.py 某某市 ./out --years 2023..2025 --pipeline`
├─ **WebGIS 实战模式** → 白模挤出 / 二进制空间索引 / 智能匹配引擎 / UIHub 浮层调度
│  └─ 参考 references/webgis_patterns.md
├─ **CAD 配准** → 设计图纸坐标系对齐
├─ **空间分析 / 制图导出** → 缓冲区/叠加/统计，图例/比例尺/导出
├─ **格式转换** → ogr2ogr / gdal_translate；点云 → pdal_cloud.py convert
└─ **GDAL 环境** → DYLD_LIBRARY_PATH=/opt/local/lib + GDAL_DRIVER_PATH=/opt/local/lib/gdalplugins（GDAL 3.12 CLI，无 osgeo 绑定，Python 栅格用 PIL+numpy 后端）

## 数据流契约（10 阶段）

配准 GeoTIFF（CGCS2000，残差≤2px）→ 校准（≤0.5px）→ 镶嵌（无缝无色差）→ NDVI（Float32 -1~1）→ 变化图斑 → 统计报告（CGCS2000）。

## SkillsGeo 防护层

CRS 守卫（报面积前确认米制投影）/ 季节可比性（双时相同季）/ 不确定性报告（变化面积附阈值敏感性）/ 空间泄漏防护 / 制图诚实 / 数据不足拒绝编造。

## 交互红线

只做分析不出图时保持只读；改用户数据前备份；控制点/面积/坐标数字为 Protected Spans。
