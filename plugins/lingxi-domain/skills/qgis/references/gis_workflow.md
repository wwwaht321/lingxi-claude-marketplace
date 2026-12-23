# GIS 端到端工作流（5 阶段）

> 注：5 阶段版已被 10 阶段管线（gis_pipeline.md / gis_pipeline.py）覆盖并扩展，保留此文档作为快速入口。

## 5 阶段

```
GPS 提取配准 → 正射拼接 → 几何校准 → 影像镶嵌 → 面积测量
```

## 用法

```bash
# 一键全流程（推荐直接用 10 阶段版）
python3 scripts/gis_pipeline.py full ~/photos/ -o ~/output/

# 仅测量已有 GeoTIFF 面积
python3 scripts/uav_area_measurement.py mosaic.tif -o ./area_output --crs EPSG:4490

# 仅 GPS 提取 + KML 轨迹
python3 scripts/uav_photo_pipeline.py ~/photos/ -o ./uav_output --kml
```

## 与 10 阶段版的对应

| 5 阶段 | 10 阶段 |
|--------|--------|
| GPS 提取配准 | 阶段 3 |
| 正射拼接 | 阶段 4 |
| 几何校准 | 阶段 5 |
| 影像镶嵌 | 阶段 6 |
| 面积测量 | 阶段 9 |

10 阶段版额外增加：QA 校验（阶段 2）、NDVI（7）、变化检测（8）、制图发布（10），并内嵌 SkillsGeo 防护层与配准核验规则。
