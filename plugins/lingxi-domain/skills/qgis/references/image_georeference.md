# 图片地理配准（控制点仿射）

来源：公众号「workbuddy 自动配准一张图」（2026-12）。核心：把一张**没有坐标**的图（规划图 / 扫描件 / 卫星截图 / 照片地图）用可辨识控制点配准到真实地理坐标，产出 GIS 直接拖入即带坐标的成果。区别于本技能其他配准（无人机 EXIF GPS、矢量红线模板匹配）——这里是**纯控制点 + 仿射变换**。

---

## 一、适用场景

| 输入 | 典型形态 | 目标 |
|------|---------|------|
| 规划图 / 总图 | 无坐标系栅格，靠图面比例尺或城市位置定位 | 挂上 WGS84/UTM 坐标 |
| 扫描件 | 纸质图扫描成 PNG/JPG | 转带坐标 GeoTIFF |
| 卫星/照片截图 | 裁切图无原地理参考 | 恢复经纬度 |

判断准则：**图上有可辨识的固定地物（城市中心、路口、控线交点），且能在地图服务查到其真实经纬度** → 用本方法。若只有影像现势底图可对齐 → 改用 `registration_verification.md`（SIFT/模板匹配）。

## 二、技术路线（控制点 → 仿射 → 多套成果）

```
① 量控制点像素坐标 (col,row)      ← 辅助：make_control_point_grid 叠像素网格
② 取控制点真实经纬度             ← 腾讯/高德/百度 驻地数据（≥4 点，分布要拉开）
③ 最小二乘解 6 参数一阶仿射
       lon = X0 + Xres·col + Xrot·row
       lat = Y0 + Yrot·col + Yres·row
④ QC：残差 RMSE / 最大误差 / 设计矩阵秩 / 条件数；图面比例尺 vs 仿射 GSD 偏差
⑤ 出 4 套成果（GDAL CLI，无 osgeo 绑定）
```

## 三、操作

```bash
# 1) 先生成对照网格，人工量出各控制点像素坐标（col,row，0 起、指像素中心）
python3 scripts/image_georeference.py spec.json -o ./out --grid 200

# 2) 配准出全部成果
python3 scripts/image_georeference.py spec.json -o ./out --name <前缀>
# 跳过 UTM：--no-utm；指定前缀：--name
```

控制点输入 `spec.json`：
```json
{
  "image": "/abs/path/map.png",
  "control_points": [
    {"name": "成都", "col": 350.0, "row": 440.0, "lon": 104.0665, "lat": 30.5728}
  ],
  "scale_bar": {"label_km": 100, "bar_pixels": 90}   // 可选，仅图面比例尺 QC
}
```

## 四、成果清单（GIS 直接加载）

| 文件 | 说明 |
|------|------|
| `{name}_wgs84.tif` | **主成果**，EPSG:4326，全仿射（旋转项保留） |
| `{name}_utm{zone}{n/s}.tif` | 投影版 UTM（EPSG:326xx 北 / 327xx 南，自动选带），单位=米，便于量面积 |
| `{name}.jpg + .jgw + .prj` | 世界文件版，拖入 ArcGIS/QGIS 即带坐标 |
| `georeference_report.json` / `_summary.txt` | 控制点/系数/变换参数/RMSE，可复算 |

## 五、实现要点（无 osgeo 绑定，纯 GDAL CLI）

- **全仿射走世界文件**：GTiff/JPEG 驱动读同基名 `.tfw`/`.jgw`（含 B/D 旋转项），`gdal_translate -a_srs EPSG:4326` 把全仿射嵌入 GeoTIFF。
- **世界文件 6 行 ↔ 仿射系数**（注意 0.5 像元偏移）：
  `A=Xres, D=Xrot, B=Yrot, E=Yres, P=X0+0.5(A+D), Q=Y0+0.5(B+E)`。
- **UTM 自动选带**：`zone=(lon+180)//6+1`（>60 归 1），北 `32600+zone` / 南 `32700+zone`；`gdalwarp -s_srs 4326 -t_srs EPSG:xxxxx -r bilinear` 重投影出米制栅格。
- 经纬度残差转米：`东向 ≈ Δlon·111320·cos(lat_ref)`，`北向 ≈ Δlat·110574`。

## 六、坑与 QC 红线

1. **图面比例尺不可信**：原图制图误差常见比例尺与实际距离差 1～2 倍。脚本会自动算 `图面 GSD / 仿射 GSD` 比值，偏离 1 时**以控制点真实坐标为准、弃用比例尺**（原文即如此处理）。
2. **控制点要拉开**：4 点挤一角 / 近似共线时设计矩阵退化成条带，旋转项解不稳。`report.design_rank` < 3 或 `condition` 很大 → 换点。
3. **精度表述要分层**：705×880 规划图 RMSE ~2 km、最大 ~3 km 属可接受；小区域图（园区）应把控制点换到更密的可辨识地物，RMSE 目标 < 数十米。
4. **旋转项验证**：`gdalinfo` 看顶边 lat 是否随 col 变化（Xrot>0 时增大）；只当纯比例尺/平移时 Xrot、Yrot≈0。
5. **坐标数字 = Protected Spans**：控制点经纬度、系数、RMSE 交付前不得篡改，来源写清（哪个地图服务、哪个驻地）。
6. 改用户原图前备份；出 UTM 米制版专供量面积，WGS84 版专供叠合其他地理数据，**两套别混用**。

## 七、与其他技能/管线衔接

- 配准好的 GeoTIFF 可进 `gis_pipeline.py` 后续阶段（NDVI/变化检测/空间分析）。
- 无人机照片本身带 EXIF GPS 时用 `uav_photo_pipeline.py`，不必走控制点。
- 需要交互选点/出图 → `interactive-map-builder` 技能。
