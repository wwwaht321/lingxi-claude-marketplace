# 影像镶嵌技术参考

> 注：本文为重建版（原版随目录清理丢失），核心技术要点保留。

## 三种镶嵌方式

### 1. 简单拼接（gdalwarp 多输入）
```bash
DYLD_LIBRARY_PATH=/opt/local/lib \
gdalwarp -r cubic -overwrite -of GTiff a.tif b.tif c.tif mosaic.tif
```
适合同源同色差影像；重叠区后者覆盖前者。

### 2. 羽化镶嵌（feathering）
重叠区按距离权重线性过渡，消除接缝线。GDAL 无直接命令，用 `rasterio.merge` 的 `merge` + 自定义 `weight`，或 `gdalwarp` 后对接缝带做局部alpha混合。

### 3. 直方图匹配（色彩一致）
```python
from skimage.exposure import match_histograms
matched = match_histograms(image_b, reference, channel_axis=-1)
```
以一景为参考，把其它景的直方图匹配过去再拼接，解决色差。

## 常见问题

| 问题 | 处理 |
|------|------|
| 接缝色差 | 先直方图匹配再拼接 |
| 重叠区错位 | 先几何校准（gdalwarp -tps 到 CGCS2000）再镶嵌 |
| Nodata 黑边 | gdalwarp 加 `-dstnodata 0` + 后处理裁剪有效范围 |
| 分辨率不一致 | 统一重采样到最小 GSD（`-tr`） |
| 大内存占用 | gdalwarp 加 `-wm 512 -multi`（多线程+内存上限） |

## 与管线的关系

gis_pipeline.py 阶段 6（`stage6_image_mosaicking`）默认走简单拼接；色差明显时先按本文做直方图匹配预处理。
