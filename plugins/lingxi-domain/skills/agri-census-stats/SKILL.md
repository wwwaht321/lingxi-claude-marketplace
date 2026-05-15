---
name: agri-census-stats
description: |
  第四次全国农业普查统计分析技能。为县级农业普查工作提供全流程数据统计与分析能力，覆盖普查准备、数据采集审核、汇总分析、报告生成等环节。适用于：(1) 普查数据录入与清洗（Excel/CSV 普查表的数据校验、逻辑关系检查、异常值识别）；(2) 描述性统计与汇总分析（农业生产经营主体数量、农作物播种面积与产量、畜禽养殖规模、农业从业人员结构、农业设施装备等指标的分组汇总、占比计算、对比分析）；(3) 遥感影像统计分析（卫星遥感/无人机影像的农作物面积提取、种植结构分类、变化检测）；(4) 空间统计分析（按行政区划的空间分布、集聚分析、热力图）；(5) 普查公报与报告撰写（主要数据公报、专题分析报告、普查工作总结的 Word/PDF 输出）；(6) 可视化制图（统计图表、空间分布图、对比分析图、Excel 图表嵌入）；(7) 抽样调查设计与误差评估。触发场景：用户提到"农业普查""农普""第四次农业普查""普查统计""普查数据""普查分析""普查公报""普查报告""摸清三农家底""农业普查方案""普查表审核""遥感测量""农作物面积测量"等关键词；或用户提供普查数据文件（Excel/CSV）并要求统计分析、汇总、制表时。
---

# 第四次全国农业普查统计分析

为县级（明光市）第四次全国农业普查（2026年）提供全流程统计分析支撑。

## 普查背景

- **标准时点**：2026年12月31日24时，时期资料为2026年年度
- **依据**：《中华人民共和国统计法》《全国农业普查条例》《国务院关于开展第四次全国农业普查的通知》（国发〔2025〕9号）
- **领导小组**：组长刘国中（国务院副总理），办公室主任盛来运（国家统计局副局长）
- **技术特点**：卫星遥感 + 无人机 + 人工智能测量农作物面积；网上填报 + 手持终端现场采集；全面普查与抽样调查相结合
- **明光市基础**：17个乡镇街道、135个行政村，农技推广中心承担本地普查农业相关数据的统计与分析工作

## 普查对象与内容

| 对象类别 | 具体范围 |
|----------|----------|
| 农村住户 | 农村农业生产经营户、其他住户 |
| 城镇农业生产经营户 | 在城镇从事农业经营的户 |
| 农业生产经营单位 | 农业企业、合作社、家庭农场等 |
| 村民委员会 | 全市135个村（社区） |
| 乡镇人民政府 | 全市17个乡镇街道 |

**五大普查内容**：农业生产条件、粮食和大食物生产情况、农业新质生产力情况、乡村发展基本情况、农村居民生活情况

**行业范围**：农作物种植业、林业、畜牧业、渔业、农林牧渔服务业

## 工作流决策树

```
用户需求
├── 数据录入/清洗 → 数据清洗流程
├── 统计汇总 → 描述性统计 → 分组汇总
├── 遥感分析 → 遥感影像统计分析
├── 空间分析 → GIS空间统计
├── 图表制作 → 可视化输出
└── 报告撰写 → 公报/分析报告生成
```

## 1. 数据清洗流程

普查数据录入后，必须执行数据质量检查。

### 1.1 数据读取

```python
import pandas as pd

# 读取 Excel 普查表
df = pd.read_excel("普查数据.xlsx", sheet_name="农户表")
# 或 CSV
df = pd.read_csv("普查数据.csv", encoding="utf-8-sig")
```

### 1.2 基础校验

```python
# 必填字段检查
required_cols = ["乡镇", "村名", "户主姓名", "登记编码"]
missing = df[required_cols].isnull().sum()

# 重复记录检查
duplicates = df[df.duplicated(subset=["登记编码"], keep=False)]

# 数值范围检查（示例：播种面积不得为负）
invalid = df[df["播种面积"] < 0]

# 逻辑关系检查（示例：复种指数 = 播种总面积 / 耕地面积，合理范围 0.5-4.0）
df["复种指数"] = df["播种总面积"] / df["耕地面积"]
logic_error = df[(df["复种指数"] < 0.5) | (df["复种指数"] > 4.0)]
```

### 1.3 生成清洗报告

将校验结果整理为 Excel，标注异常记录行号和异常类型，供普查员复核。

## 2. 描述性统计与分组汇总

### 2.1 基础统计

```python
# 总量指标
total_households = len(df)
total_sown_area = df["播种面积"].sum()
total_output = df["产量"].sum()

# 均值与分布
df[["播种面积", "产量", "农业收入"]].describe()
```

### 2.2 分组汇总

```python
# 按乡镇汇总
town_stats = df.groupby("乡镇").agg(
    农户数=("登记编码", "count"),
    耕地面积合计=("耕地面积", "sum"),
    播种面积合计=("播种面积", "sum"),
    粮食产量合计=("粮食产量", "sum"),
    农业收入均值=("农业收入", "mean")
).reset_index()

# 按经营规模分组（示例：按耕地面积）
bins = [0, 10, 30, 50, 100, float("inf")]
labels = ["10亩以下", "10-30亩", "30-50亩", "50-100亩", "100亩以上"]
df["规模分组"] = pd.cut(df["耕地面积"], bins=bins, labels=labels)
scale_dist = df["规模分组"].value_counts().sort_index()
```

### 2.3 结构分析

```python
# 农作物种植结构
crop_structure = df.groupby("作物类型")["播种面积"].sum()
crop_pct = (crop_structure / crop_structure.sum() * 100).round(2)

# 农业从业人员年龄结构
age_bins = [0, 30, 45, 60, float("inf")]
age_labels = ["30岁以下", "30-45岁", "45-60岁", "60岁以上"]
df["年龄段"] = pd.cut(df["从业人员年龄"], bins=age_bins, labels=age_labels)
age_dist = df["年龄段"].value_counts(normalize=True).mul(100).round(2)
```

## 3. 遥感影像统计分析

**依赖**：rasterio, numpy, geopandas（见 gis-data 技能）

### 3.1 农作物面积提取

```python
import rasterio
import numpy as np

# 读取分类后遥感影像（假设已分类：1=水稻, 2=小麦, 3=玉米, 0=非农）
with rasterio.open("classification.tif") as src:
    data = src.read(1)
    transform = src.transform
    pixel_area = abs(transform[0] * transform[4])  # 每个像元的实际面积（平方米）

# 各类面积统计（像元数 * 像元面积）
classes = {1: "水稻", 2: "小麦", 3: "玉米"}
results = {}
for code, name in classes.items():
    count = np.sum(data == code)
    area_m2 = count * pixel_area
    area_mu = area_m2 / 666.67  # 转换为亩
    results[name] = {"像元数": int(count), "面积(亩)": round(area_mu, 2)}

print(pd.DataFrame(results).T)
```

### 3.2 多时相变化检测

```python
# 两期影像对比
with rasterio.open("2025_class.tif") as src1, rasterio.open("2026_class.tif") as src2:
    d1 = src1.read(1)
    d2 = src2.read(1)

change = d2 - d1  # 正值=增加，负值=减少，0=未变
# 统计变化矩阵
from collections import Counter
change_counts = Counter(change.flatten())
```

## 4. 空间统计分析

**依赖**：geopandas, folium（见 gis-data 技能）

```python
import geopandas as gpd
import folium

# 加载乡镇边界
towns = gpd.read_file("明光市乡镇边界.shp")
# 按乡镇汇总数据并连接到空间数据
towns_stats = towns.merge(town_stats, left_on="乡镇名", right_on="乡镇")

# 空间分布图
m = folium.Map(location=[32.8, 117.9], zoom_start=10)
folium.Choropleth(
    geo_data=towns_stats.to_json(),
    data=towns_stats,
    columns=["乡镇", "粮食产量合计"],
    key_on="feature.properties.乡镇名",
    fill_color="YlGn",
    fill_opacity=0.7,
    legend_name="粮食产量（吨）"
).add_to(m)
m.save("粮食产量分布图.html")
```

## 5. 可视化输出

### 5.1 统计图表（matplotlib）

```python
import matplotlib.pyplot as plt

# 种植结构饼图
fig, ax = plt.subplots(figsize=(8, 6))
crop_pct.plot(kind="pie", ax=ax, autopct="%1.1f%%", startangle=90)
ax.set_ylabel("")
ax.set_title("农作物种植结构")
plt.tight_layout()
plt.savefig("种植结构饼图.png", dpi=200)
```

### 5.2 Excel 嵌入图表

```python
from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference

wb = Workbook()
ws = wb.active
# ... 写入数据后 ...

chart = BarChart()
chart.title = "各乡镇粮食产量"
chart.x_axis.title = "乡镇"
chart.y_axis.title = "产量（吨）"
data = Reference(ws, min_col=2, min_row=1, max_row=len(town_stats)+1)
cats = Reference(ws, min_col=1, min_row=2, max_row=len(town_stats)+1)
chart.add_data(data, titles_from_data=True)
chart.set_categories(cats)
chart.shape = 4
chart.width = 25
chart.height = 15
ws.add_chart(chart, "A" + str(len(town_stats)+3))
```

## 6. 普查公报与报告生成

使用 docx 技能或 xlsx 技能生成交付物，参考 `references/report-templates.md`。

**主要数据公报结构**：
1. 概述（普查背景、对象范围、方法）
2. 农业生产经营主体数量与结构
3. 农业用地与农作物生产
4. 农业设施装备与新技术应用
5. 乡村发展与农村居民生活
6. 主要数据表（按乡镇分列）

## 参考文档

- **报告模板与公报格式**：`references/report-templates.md`
- **遥感统计分析详细指南**：`references/remote-sensing-guide.md`

## 质量控制要点

1. **数据真实性**：所有统计结果可追溯到原始普查表，保留审核痕迹
2. **逻辑一致性**：总量 = 分组之和（允许四舍五入误差 0.1%）
3. **历史可比性**：与第三次农普（2016年）主要指标对照，标注变化幅度
4. **保密性**：不对外泄露可识别单个普查对象身份的数据
5. **遥感精度**：面积测量结果标注分类精度和置信区间
