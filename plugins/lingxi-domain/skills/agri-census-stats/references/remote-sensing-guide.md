# 遥感统计分析详细指南

## 遥感数据源

| 数据源 | 分辨率 | 用途 | 获取方式 |
|--------|--------|------|----------|
| GF-1/2（高分一号/二号） | 2m/8m | 中高精度作物分类 | 自然资源部 |
| GF-6（高分六号） | 2m/8m | 农作物遥感专用星 | 自然资源部 |
| Sentinel-2 | 10m | 欧洲免费数据，多时相 | ESA Copernicus |
| Landsat-8/9 | 30m | 粗尺度趋势分析 | USGS |
| 无人机影像 | cm级 | 设施农业/样方核查 | 自行采集 |

## 工作流程

### 第1步：数据预处理

```python
import rasterio
from rasterio.mask import mask
import geopandas as gpd
import numpy as np

boundary = gpd.read_file("明光市边界.shp")
with rasterio.open("raw.tif") as src:
    cropped, transform = mask(src, boundary.geometry.values, crop=True)
    profile = src.profile
    profile.update(height=cropped.shape[1], width=cropped.shape[2], transform=transform)

with rasterio.open("cropped.tif", "w", **profile) as dst:
    dst.write(cropped)
```

### 第2步：植被指数计算

```python
# NDVI = (NIR - RED) / (NIR + RED)
with rasterio.open("cropped.tif") as src:
    nir = src.read(4).astype(float)
    red = src.read(3).astype(float)
    ndvi = np.nan_to_num((nir - red) / (nir + red), nan=0)

profile = src.profile
profile.update(count=1, dtype="float32")
with rasterio.open("ndvi.tif", "w", **profile) as dst:
    dst.write(ndvi.astype("float32"), 1)
```

### 第3步：多时相分类

利用不同生长季的遥感影像提取作物信息：
- 春季（4-5月）：冬小麦灌浆期，NDVI 高
- 夏季（7-8月）：水稻、玉米生长旺盛期
- 秋季（9-10月）：秋收作物

```python
# 简化阈值分类
def simple_classify(ndvi, green_th=0.4, bare_th=0.2):
    result = np.zeros_like(ndvi, dtype=np.uint8)
    result[ndvi >= green_th] = 1       # 植被
    result[(ndvi >= bare_th) & (ndvi < green_th)] = 2  # 裸地
    result[ndvi < bare_th] = 3         # 水体
    return result

# 精确分类建议使用 scikit-learn 随机森林/支持向量机
```

### 第4步：面积统计

```python
import rasterio
import numpy as np
import pandas as pd

with rasterio.open("classification.tif") as src:
    data = src.read(1)
    transform = src.transform

pixel_area_m2 = abs(transform[0] * transform[4])
pixel_area_mu = pixel_area_m2 / 666.67  # 转亩

classes = {
    1: "水稻", 2: "小麦", 3: "玉米",
    4: "大豆", 5: "设施农业", 0: "非农用地"
}

stats = []
for code, name in classes.items():
    count = int(np.sum(data == code))
    stats.append({
        "类别": name, "像元数": count,
        "面积(亩)": round(count * pixel_area_mu, 2),
        "面积(公顷)": round(count * pixel_area_m2 / 10000, 2),
        "占比(%)": round(count / data.size * 100, 2)
    })

result_df = pd.DataFrame(stats)
```

### 第5步：按乡镇分区统计

```python
from rasterio.mask import mask
import geopandas as gpd

towns = gpd.read_file("明光市乡镇边界.shp")
all_stats = []

for _, row in towns.iterrows():
    with rasterio.open("classification.tif") as src:
        cropped, _ = mask(src, [row.geometry], crop=True)
        for code, name in classes.items():
            count = int(np.sum(cropped[0] == code))
            if count > 0:
                all_stats.append({
                    "乡镇": row["乡镇名"], "作物": name,
                    "面积(亩)": round(count * pixel_area_mu, 2)
                })

zonal_df = pd.DataFrame(all_stats)
pivot = zonal_df.pivot(index="乡镇", columns="作物", values="面积(亩)").fillna(0)
pivot["合计"] = pivot.sum(axis=1)
```

### 第6步：变化检测（与第三次农普对比）

```python
with rasterio.open("三普_2016_class.tif") as s1, \
     rasterio.open("四普_2026_class.tif") as s2:
    d1, d2 = s1.read(1), s2.read(1)

# 变化面积统计
change_stats = {}
for i in classes:
    for j in classes:
        if i != j and i > 0 and j > 0:
            count = int(np.sum((d1 == i) & (d2 == j)))
            if count > 0:
                area = round(count * pixel_area_mu, 2)
                change_stats[f"{classes[i]}->{classes[j]}"] = area
```

## 精度验证

```python
from sklearn.metrics import accuracy_score, classification_report

sample = pd.read_excel("样方验证点.xlsx")  # 含经纬度、实际类别、遥感分类
accuracy = accuracy_score(sample["实际类别"], sample["遥感分类"])
print(f"总体分类精度: {accuracy:.2%}")
print(classification_report(sample["实际类别"], sample["遥感分类"]))
```

## 遥感与普查数据比对

```python
comparison = pd.merge(
    remote_area, census_area,
    on=["乡镇", "作物"], suffixes=("_遥感", "_普查")
)
comparison["差异(亩)"] = comparison["面积(亩)_遥感"] - comparison["面积(亩)_普查"]
comparison["差异率(%)"] = (comparison["差异(亩)"] / comparison["面积(亩)_普查"] * 100).round(2)
```

## 常见问题

| 问题 | 处理方式 |
|------|----------|
| 云层遮挡 | 多时相合成（取最大 NDVI）或替补影像 |
| 混合像元 | 亚像元分解（线性光谱混合模型）或提高分辨率 |
| 水稻与水体混淆 | 使用雷达数据（SAR）辅助区分 |
| 不同影像分辨率不一致 | 统一重采样到最低分辨率 |
| 边缘效应 | 裁剪后向外缓冲1个像元 |
