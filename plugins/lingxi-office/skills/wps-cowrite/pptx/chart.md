# Chart：已有图表

`shape.chart` 的方法，仅用于 `kind == 'chart'` 的已有图表形状。

> **重要能力边界**：
> - **支持**：读取已有图表的类型、系列（含点值）、标题、图例与坐标轴；修改已有图表的**类型、系列配色/线宽、标题、图例、坐标轴刻度与网格线、数据标签、趋势线**。
> - **不支持**：**新建图表**以及**修改图表底层数据源（数值、分类、增删系列）**。WPS 在线/本地引擎当前不提供可写入的 `ChartData.Workbook`，遇到新建图表或修改图表数值的需求时，直接如实告知用户当前引擎限制，严禁尝试删除原图表重建。
> - 若个别本地宿主版本对某些图表属性返回引擎错误，按实际报错告知用户未完成项，不要重复盲试。

## 读取

```python
# 读取图表全景信息（values=False 跳过读取各系列数据点值，速度更快）
shape.chart.info(*, values: bool = True) -> {
    'id': int,
    'chartType': str | int, 'chartTypeId': int,
    'hasTitle': bool, 'title'?: str,
    'hasLegend': bool, 'legendPosition'?: str | int,
    'series': list[{'index': int, 'name'?: str, 'values'?: list, 'trendlines'?: int}],
    'axes'?: list[{'axis': 'category' | 'value', 'hasTitle'?: bool, 'title'?: str, 'min'?: float, 'max'?: float, 'majorGridlines'?: bool}],
}
```

## 修改样式与元素

```python
# 更改图表类型（不改数据）。支持常用类型名或 XlChartType 整型值
shape.chart.set_type(chart_type: Union[str, int]) -> Chart
#   常用名称：'column'、'column_stacked'、'column_100'、'bar'、'bar_stacked'、'bar_100'、
#            'line'、'line_stacked'、'line_markers'、'pie'、'doughnut'、
#            'area'、'area_stacked'、'scatter'、'scatter_lines'、'radar'

# 设置第 index 个系列（1 起）的配色或线宽
#   传 color 时自动按图表类型作用到填充（柱/饼/面积）或线条（折线/散点）；也可用 fill_color / line_color 显式分别指定
shape.chart.set_series(index: int, *, color: Optional[Color] = None, fill_color: Optional[Color] = None,
                       line_color: Optional[Color] = None, line_weight: Optional[float] = None) -> Chart

# 设置图表标题显隐、文案与字体；传 text=None 或 visible=False 隐藏标题
shape.chart.set_title(text: Optional[str] = ..., *, visible: Optional[bool] = None,
                      font: Optional[str] = None, size: Optional[float] = None,
                      bold: Optional[bool] = None, color: Optional[Color] = None) -> Chart

# 设置图例显隐、位置与字号
shape.chart.set_legend(visible: Optional[bool] = None, *,
                       position: Optional[Literal['bottom', 'top', 'left', 'right', 'corner']] = None,
                       size: Optional[float] = None) -> Chart

# 设置坐标轴（'value' 数值轴 / 'category' 分类轴）的标题、刻度范围与网格线
#   title=None 隐藏轴标题；min / max / major_unit 可传数值或 'auto' 恢复自动刻度
shape.chart.set_axis(axis: Literal['category', 'value'] = 'value', *, title: Optional[str] = ...,
                     min: Union[float, Literal['auto'], None] = None, max: Union[float, Literal['auto'], None] = None,
                     major_unit: Union[float, Literal['auto'], None] = None,
                     major_gridlines: Optional[bool] = None, minor_gridlines: Optional[bool] = None,
                     reverse: Optional[bool] = None) -> Chart

# 逐点开启或关闭数据标签，并设置显示内容、位置与样式（series 为 'all'、1 起序号或序号列表）
shape.chart.set_data_labels(series: Union[int, list[int], Literal['all']] = 'all', *, visible: bool = True,
                            value: Optional[bool] = None, category: Optional[bool] = None,
                            percentage: Optional[bool] = None, series_name: Optional[bool] = None,
                            position: Optional[Literal['center', 'above', 'below', 'left', 'right', 'outside_end', 'inside_end', 'inside_base', 'best_fit']] = None,
                            number_format: Optional[str] = None, size: Optional[float] = None,
                            bold: Optional[bool] = None, color: Optional[Color] = None) -> Chart

# 给指定系列添加趋势线 / 清除趋势线
shape.chart.add_trendline(series: int = 1, kind: Literal['linear', 'exponential', 'logarithmic', 'polynomial', 'power', 'moving_avg'] = 'linear', *,
                          display_equation: Optional[bool] = None, display_r_squared: Optional[bool] = None,
                          name: Optional[str] = None, order: Optional[int] = None, period: Optional[int] = None) -> Chart
shape.chart.clear_trendlines(series: Union[int, list[int], Literal['all']] = 'all') -> Chart
```
