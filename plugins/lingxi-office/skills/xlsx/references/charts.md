# 图表规范

创建或编辑 Excel 图表前阅读本文件。图表须使用 `TwoCellAnchor` 网格定位；禁止通过 `ws.add_chart()` 配合 `width` / `height` 定位。

## 图表选择

以下示例仅作参考指引，并非硬性规则：
- 类别对比或排名场景：优先选用排序条形图 / 柱状图。
- 时间趋势场景：优先选用折线图；若需要同时表达数值规模和累积、存量或构成变化，再使用面积图（见“面积图”章节）。
- 占比构成（部分‑整体关系）场景：可选用排序条形图、紧凑表格；若分类项很少，且重点只看大致占比，可使用饼图 / 环形图。
- 少量指标需要展示精确数值：优先使用表格，而非图表。
- 带参考背景的单一指标：使用 KPI 指标卡搭配微型趋势图（sparklines），而非完整图表。
应当优先选择能够最直观呈现目标核心结论的图表，即便该图表和上述示例不一致。

## 图表布局（TwoCellAnchor 网格系统）

使用 `TwoCellAnchor` 精确定位，**必须遵循网格布局规则防止重叠**。

### 网格布局规则（必须遵守）

将图表区域看作网格，先确定布局参数，再算每个图表的坐标：

```
布局参数（先确定再写代码）:
  DATA_END_ROW  = 数据区最后一行（0-indexed）
  CHART_START   = DATA_END_ROW + 2（图表起始行，留 1 行缓冲）
  COLS_PER_CHART = 7（每个图表占的列数，推荐 6-8）
  ROWS_PER_CHART = 15（每个图表占的行数，推荐 14-16）
  GAP_COLS = 1（列间距，必须 ≥ 1）
  GAP_ROWS = 2（行间距，必须 ≥ 2）

网格坐标计算公式:
  第 i 行第 j 列图表（i, j 从 0 开始）:
    from_col = j * (COLS_PER_CHART + GAP_COLS)
    from_row = CHART_START + i * (ROWS_PER_CHART + GAP_ROWS)
    to_col   = from_col + COLS_PER_CHART
    to_row   = from_row + ROWS_PER_CHART
```

**核心规则**：
1. 相邻图表的坐标范围**绝不允许重叠** — 即一个图表的 `to_col` 必须 ≤ 下一列图表的 `from_col`，`to_row` 必须 ≤ 下一行图表的 `from_row`
2. **图表区域内禁止存放任何数据** — 图表网格占据的整个矩形区域（从 `CHART_START` 行、第 0 列开始，到最后一个图表的 `to_row`、`to_col`）内不得写入辅助数据
3. 图表需要的辅助数据（如分布统计、饼图源数据等）必须放在**图表区域之外**：写在主数据表的右侧空列（确保不与图表列重叠），或写在单独的 sheet 中
4. **禁止隐藏图表引用的列**（除非用户明确要求）：`Reference` 指向的列（含图表辅助列、标签列）必须保持可见。Excel/WPS 在源列隐藏时图表常显示为空白

```python
# ❌ 禁止：隐藏图表数据源列会导致图表空白
ws.column_dimensions['Q'].hidden = True
ws.column_dimensions['R'].hidden = True

# ✅ 辅助列保持可见；若嫌碍眼，可仅缩窄列宽，或把辅助数据放到独立 sheet
ws.column_dimensions['Q'].width = 10
```

若用户明确要求「隐藏辅助列」，须先确认其查看器行为可接受，或改为独立 `图表数据` sheet 引用。

### 代码模板（6 个图表 2×3 网格）

```python
from openpyxl.chart import BarChart, PieChart, LineChart
from openpyxl.drawing.spreadsheet_drawing import TwoCellAnchor

# 1. 确定布局参数
CHART_START = 19      # 数据区结束后 +2
COLS = 7              # 每图表占 7 列
ROWS = 15             # 每图表占 15 行
GAP_C = 1             # 列间距（图表之间留 1 列空白）
GAP_R = 2             # 行间距（图表之间留 2 行空白）

def place_chart(ws, chart, grid_row, grid_col):
    """将图表放入网格的 (grid_row, grid_col) 位置，0-indexed"""
    a = TwoCellAnchor()
    a._from.col = grid_col * (COLS + GAP_C)
    a._from.row = CHART_START + grid_row * (ROWS + GAP_R)
    a.to.col = a._from.col + COLS
    a.to.row = a._from.row + ROWS
    chart.anchor = a
    ws._charts.append(chart)

# 2. 创建图表并放入网格（图表之间自动留白）
#    第 0 行: chart1(0,0)  [1列空白]  chart2(0,1)
#    [2行空白]
#    第 1 行: chart3(1,0)  [1列空白]  chart4(1,1)
#    [2行空白]
#    第 2 行: chart5(2,0)  [1列空白]  chart6(2,1)
place_chart(ws, chart1, 0, 0)  # A20:G34
place_chart(ws, chart2, 0, 1)  # I20:O34  (H列空白)
place_chart(ws, chart3, 1, 0)  # A37:G51  (35-36行空白)
place_chart(ws, chart4, 1, 1)  # I37:O51
place_chart(ws, chart5, 2, 0)  # A54:G68
place_chart(ws, chart6, 2, 1)  # I54:O68
```

**关键点**：
- `anchor._from.col/row` 和 `anchor.to.col/row` 都是 **0-indexed**
- 第 1 行 = `row = 0`，A 列 = `col = 0`
- 占据行数 = `to.row - _from.row`
- **不要手动计算每个图表的坐标** — 用 `place_chart` 函数或等价的公式统一计算，避免算错

## 图表数据引用（Reference）

**关键原则**：`Reference` 的行列范围必须精确匹配数据区域，避免包含多余的表头或空行。

```python
from openpyxl.chart import Reference

# 假设数据结构：
# A1: 姓名  B1: 语文  C1: 数学  D1: 英语  E1: 总分
# A2: 张三  B2: 85    C2: 90    D2: 88    E2: 263
# A3: 李四  B3: 78    C3: 82    D3: 85    E3: 245
# ... (共 8 行数据，A2:E9)

# ✅ 正确：柱状图显示总分
data = Reference(ws, min_col=5, min_row=1, max_row=9)  # E1:E9（包含表头"总分"）
categories = Reference(ws, min_col=1, min_row=2, max_row=9)  # A2:A9（学生姓名，不含表头）
chart.add_data(data, titles_from_data=True)  # titles_from_data=True 会把 E1 作为系列名
chart.set_categories(categories)

# ✅ 正确：折线图显示三科成绩
data = Reference(ws, min_col=2, max_col=4, min_row=1, max_row=9)  # B1:D9（包含表头）
categories = Reference(ws, min_col=1, min_row=2, max_row=9)  # A2:A9（学生姓名）
chart.add_data(data, titles_from_data=True)  # B1:D1 作为系列名（语文、数学、英语）
chart.set_categories(categories)

# ❌ 错误：data 包含了姓名列
data = Reference(ws, min_col=1, max_col=4, min_row=1, max_row=9)  # 错误地包含了 A 列
chart.add_data(data, titles_from_data=True)  # 会把"姓名"也当成数据系列

# ❌ 错误：categories 包含了表头
categories = Reference(ws, min_col=1, min_row=1, max_row=9)  # 错误地包含了 A1
chart.set_categories(categories)  # 横轴会显示"姓名 张三 李四..."
```

**关键点**：
- `min_row=1` 且 `titles_from_data=True` → 第 1 行作为系列名（图例）
- `min_row=2` → 从第 2 行开始取数据
- `categories` 通常不包含表头（`min_row=2`）
- `data` 包含表头时设置 `titles_from_data=True`

### 图表引用自检（所有多系列图表必做）

添加数据系列后、保存工作簿前，必须按预期的“系列数 × 数据点数”检查图表对象，而不能只确认代码执行成功：

- 先明确数据方向：按列组织时使用默认方向，按行组织时才使用 `from_rows=True`；不要在两种方向之间混用 `Reference` 的行列范围。
- 检查每个 `Reference` 满足 `min_col <= max_col`、`min_row <= max_row`，且数据区域不包含分类标签列或不应作为数值的表头。
- `len(chart.ser)` 必须等于预期系列数；每个系列的 `val.numRef.f` 应是连续、正向的数据范围，不能出现 `B21:$A$21` 这类反向范围。
- 每个系列的数据点数量必须与 `cat.strRef.f` / `cat.numRef.f` 的分类数量一致；系列名称只能来自明确的表头或行标签。
- 对“月份为分类、期末资金与安全线为系列”这类图表，应得到 2 个系列、相同的 6 个分类，而不是每个月一个系列。发现系列数量或引用方向不符时，先修正 `Reference`，再重新核对各系列与分类的数量和范围。

建议在构建脚本中保留最小断言，例如：

```python
assert len(chart.ser) == expected_series_count
for series in chart.ser:
    assert series.val and series.val.numRef and series.val.numRef.f
    assert series.cat and (series.cat.strRef or series.cat.numRef)
```

**饼图特殊说明**：
```python
# 饼图通常只有一个数据系列，不需要系列名
# ✅ 正确：data 和 categories 都不包含表头
data = Reference(ws, min_col=2, min_row=2, max_row=5)  # B2:B5（数值）
categories = Reference(ws, min_col=1, min_row=2, max_row=5)  # A2:A5（分类名）
pie_chart.add_data(data, titles_from_data=False)  # 饼图不需要系列名
pie_chart.set_categories(categories)

# ❌ 错误：data 包含表头会导致标签显示 "表头名, 分类名, 值, 百分比"
data = Reference(ws, min_col=2, min_row=1, max_row=5)  # B1:B5（包含表头）
pie_chart.add_data(data, titles_from_data=True)  # 错误！饼图标签会变成 "人数, 90分以上, 10, 100%"
```

## 条形/柱状图（BarChart）轴标题

openpyxl 将 **`x_axis` → catAx（分类轴）**、**`y_axis` → valAx（数值轴）**，与直觉上的「x=横轴数值、y=纵轴分类」**相反**。横向条形图（`type='bar'`）若按直觉写 `y_axis.title='公司'`，WPS 会出现**轴标题与数据对调**。

```python
# ❌ 错误：标题会标到对方的轴
chart1 = BarChart()
chart1.type = 'bar'
chart1.y_axis.title = '公司'
chart1.x_axis.title = '市值 (亿USD)'
```

```python
# ✅ 正确
from chart_labels import configure_bar_chart, set_bar_axis_titles

chart1 = BarChart()
chart1.title = '市值对比 (亿USD)'
configure_bar_chart(chart1, horizontal=True)  # axPos: 分类左、数值下
set_bar_axis_titles(chart1, category='公司', value='市值 (亿USD)')

data_ref = Reference(ws, min_col=7, min_row=5, max_row=DATA_END_ROW)
cat_ref = Reference(ws, min_col=2, min_row=DATA_START_ROW, max_row=DATA_END_ROW)
chart1.add_data(data_ref, titles_from_data=True)
chart1.set_categories(cat_ref)
# TwoCellAnchor 定位，禁止 add_chart + height/width
```

纵向柱状图用 `configure_bar_chart(chart, horizontal=False)` + 同一 `set_bar_axis_titles`。

## 散点图（ScatterChart）

**标准模式（默认）**：点旁编号/名称，**无图例**；含义用 `scatter.title` + 轴标题。

散点图须用 `$SKILL_PATH_BASH/xlsx/scripts/chart_labels.py`。**禁止**手写 `Series(Reference...)`、`scatter.legend`、`Marker` 循环。

| 易错点 | 说明 |
| :--- | :--- |
| `Series(Y, xvalues=X)` | 第一参数 = 纵轴，第二参数 = 横轴 |
| `axPos` 默认 `'l'` | 须 `x_axis.axPos='b'`、`y_axis.axPos='l'`，否则轴标题与数据对调 |
| `label_col=None` | 仅圆点，**无点旁编号** |
| `title='销售额'` / `scatter.legend` | **不要**；WPS 无法与点旁编号兼得 |
| `showCatName=True` | 散点图无 category 轴，**无效** |
| `DataLabel.txPr` / XML patch | WPS **不显示** |
| `scatter.style = 2` | 部分查看器强制连线，**禁止** |
| Y 含负值未设 `crosses` | 横轴默认在 **y=0** 交叉，刻度「跑到图中间」 |
| 未 `finalize_scatter_chart` | 可能连线、右侧 1～N 图例列表 |

```python
# ❌ 未使用 chart_labels；单系列 + 图例 → 点旁无编号
xvalues = Reference(ws, min_col=2, min_row=2, max_row=20)
yvalues = Reference(ws, min_col=3, min_row=2, max_row=20)
series = Series(yvalues, xvalues, title='销售额')
scatter.series.append(series)
scatter.legend = Legend()
scatter.legend.position = 'r'
wb.save(OUTPUT)  # ❌ 未 finalize
```

```python
# ❌ 手写循环只设 title — WPS 点旁无文字
for row in range(DATA_START, CHART_DATA_END + 1):
    ...
wb.save(OUTPUT)  # ❌ 未 finalize
```

```python
# ✅ 标准写法：点旁编号，无图例
import os, sys
sys.path.insert(0, os.path.join(os.getenv('SKILL_PATH'), 'xlsx', 'scripts'))
from chart_labels import configure_scatter_chart, add_scatter_xy_series, finalize_scatter_chart

scatter = ScatterChart()
scatter.title = '广告投入 vs 销售额'
configure_scatter_chart(scatter)
scatter.x_axis.title = '广告投入 (万元)'
scatter.y_axis.title = '销售额 (万元)'

add_scatter_xy_series(
    scatter, ws,
    x_col=2, y_col=3, min_row=DATA_START, max_row=DATA_END,
    label_col=1,           # A 列 → 点旁 1、2、3… 或公司名
)
# ... TwoCellAnchor 定位 ...
ws._charts.append(scatter)
wb.save(OUTPUT)
finalize_scatter_chart(OUTPUT)  # save 后必须
```

**公司名对标图**（列号按实际表替换）：

```python
scatter.title = 'PE(TTM) vs 营收增速(%) — 估值与成长性对标'
scatter.x_axis.title = 'PE(TTM)'
scatter.y_axis.title = '营收增速(%)'
add_scatter_xy_series(
    scatter, ws, x_col=18, y_col=19, min_row=DATA_START, max_row=DATA_END,
    label_col=17,
)
```

`label_col` 与 `min_row..max_row` 逐行对应。点旁标签走 `showSerName`（每点一个 series），**建议 ≤30 点**。

**无编号**（仅趋势圆点，仍无图例）：`label_col=None` — 少用，多数业务图需要 `label_col`。

**标题约定**：`"A vs B"` → 横轴（X / xVal）= A，纵轴（Y / yVal）= B。

**轴刻度（避免横轴跑到图中间）**：
- Y 含负值（如负增速）时，WPS 默认在 **y=0** 画横轴 → 横轴刻度浮在图中央
- `add_scatter_xy_series` 默认 `auto_scale=True`：按数据留 10% 边距；**数据全为正时 Y 轴不会显示负数**（默认 `y_floor_zero=True`，且边距下界钳在 0）
- 负 Y（如负增速）时自动 `x_axis.crosses='min'`（横轴贴底）
- 需要 Y 轴紧贴数据、不从 0 起：传 `y_floor_zero=False`（仍不会出现负刻度）
- 数据全为正且 X 从 0 起：`x_floor_zero=True`（默认已开）

**散点图自检（写完后必做）**：
- [ ] 已用 `add_scatter_xy_series(..., label_col=...)`，**未**手写只设 `series.title` 的循环
- [ ] 已调用 `configure_scatter_chart` + `finalize_scatter_chart(OUTPUT)`（在 `wb.save` 之后）
- [ ] `x_col` / `y_col` 与轴标题一致；禁止 `scatter.style = 2`
- [ ] 抽 1～2 点验算坐标（如 PE 高应在横轴右侧、增速高应在纵轴上方）
- [ ] 保存后重新读取图表配置，核对点标记、点旁标签、图例关闭及系列无连线设置；配置检查不等同于查看器实际显示效果验证
- [ ] 有负 Y 值时横轴在**图底部**，不在 y=0 中间
- [ ] 图表引用的列（含 `label_col` / `x_col` / `y_col`）**未隐藏**

`chart_labels.py` 通过 `SKILL_PATH` 加载（与 `recalc` 相同），`python_cell_exec` 环境**始终可用**，禁止绕过 helper 手写 `DataLabelList` 或 `for`+`series.title` 循环。

## 面积图（AreaChart）

仅当面积的高度和填充范围表达有意义的业务量时使用；不要将填充仅作为折线图的视觉装饰。

### 适用场景与选型

- **单系列面积图**：用于累计销售额、账户余额、库存/在途量、累计用户数、发电量或访问量等连续序列，重点是“规模有多大”和“规模如何变化”，而不只是拐点位置。
- **堆积面积图**：用于展示总量的时间变化及 2–5 个互斥部分的贡献，例如各产品线营收、各渠道流量、各能源来源发电量。各系列必须使用相同单位、非负值，并按稳定的业务逻辑排序。
- **使用前提**：横轴是有自然顺序的连续时间；纵轴从零或业务上合理的基线开始；数据频率一致，且没有会使填充区域难以解释的频繁缺口或正负切换。
- **避免使用**：需要精确比较多条独立趋势、系列会相互遮挡、存在负值、类别没有连续顺序，或仅需强调增长率/变化率时。优先改用折线图、分组柱状图、瀑布图或小倍数图。
- **避免误导**：不要使用 100% 堆积面积图表达绝对规模；系列超过 5 个时，拆分、聚合为“其他”，或改用小倍数折线图。

### 创建与兼容性注意事项

- 使用 `AreaChart`；在 `add_data()` 添加所有数据系列后再设置样式。
- 对每个系列显式设置填充色和描边线。
- 颜色数量必须不少于数据系列数量。

```python
from openpyxl.chart import AreaChart, Reference
from openpyxl.drawing.line import LineProperties

area = AreaChart()
data = Reference(ws, min_col=2, max_col=3, min_row=1, max_row=13)
categories = Reference(ws, min_col=1, min_row=2, max_row=13)
area.add_data(data, titles_from_data=True)
area.set_categories(categories)

# 堆积面积图可设为 "stacked"；比例构成才使用 "percentStacked"
area.grouping = "stacked"

colors = ["4472C4", "ED7D31", "A5A5A5", "FFC000", "5B9BD5"]
if len(area.ser) > len(colors):
    raise ValueError("请为每个面积图系列提供颜色")

for index, series in enumerate(area.ser):
    color = colors[index]
    series.graphicalProperties.solidFill = color
    series.graphicalProperties.line = LineProperties(solidFill=color, w=12700)
```

## 环形图（DoughnutChart）

### 适用场景与选型

- 仅用于分类很少、互斥且总和代表整体的比例构成；通常不超过 6 个主要切片。
- 用于读者只需了解大致占比时；若需要准确比较类别、展示排名，优先使用排序条形图或紧凑表格。
- 不将多个时间点或多组数据塞入同一环形图；时间趋势使用折线图，多个结构快照使用并列图表或表格。

### 创建与兼容性注意事项

- 使用 `DoughnutChart`，数据引用和分类引用的范围必须一一对应；分类数量应与颜色数量一致。
- `DataPoint` 不是 `Series` 的方法。必须从 `openpyxl.chart.marker` 导入并实例化，禁止调用 `donut.ser[0].DataPoint()`。
- 环形图默认没有数据标签对象。设置标签前，先创建 `DataLabelList()` 并赋给 `donut.dataLabels`，再配置 `showVal`、`showPercent` 或 `showCatName`。
- 必须为每个切片创建 `DataPoint(idx=...)` 并显式设置 `solidFill`。否则在部分渲染器中，切片可能不可见或出现颜色串色。
- 保存后重新读取图表配置，核对切片数量、颜色顺序与分类顺序一致，标签设置符合要求，源数据的值和占比正确。

```python
from openpyxl.chart import DoughnutChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.marker import DataPoint

first_data_row, last_data_row = 2, 9
donut = DoughnutChart()
data = Reference(ws, min_col=2, min_row=first_data_row, max_row=last_data_row)
categories = Reference(ws, min_col=1, min_row=first_data_row, max_row=last_data_row)
donut.add_data(data, titles_from_data=False)
donut.set_categories(categories)
donut.holeSize = 55

# 默认没有 dataLabels；先实例化再配置
donut.dataLabels = DataLabelList()
donut.dataLabels.showPercent = True
donut.dataLabels.showCatName = True
donut.dataLabels.showVal = False

# 每个切片显式配色；颜色数量须不少于切片数量
colors = ["4472C4", "ED7D31", "A5A5A5", "FFC000", "5B9BD5", "70AD47", "264478", "9E480E"]
slice_count = last_data_row - first_data_row + 1
if slice_count > len(colors):
    raise ValueError("请为每个环形图切片提供颜色")

series = donut.ser[0]
series.data_points = []
for index in range(slice_count):
    point = DataPoint(idx=index)
    point.graphicalProperties.solidFill = colors[index]
    series.data_points.append(point)
```
