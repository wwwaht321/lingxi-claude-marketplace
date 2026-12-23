"""Chart：已有图表的查询与样式/类型/元素编辑（shape.chart）。

重要限制：仅支持修改已有图表的呈现样式、图表类型、标题、图例、坐标轴、数据标签与趋势线；
WPS 在线/本地引擎当前不支持通过脚本修改图表底层数据源，也不支持创建带自定义数据的新图表。
"""

from __future__ import annotations

from typing import Any

from . import _args as A
from ._errors import PptxArgError
from ._script import Value

_UNSET: Any = object()

CHART_TYPES = (
    "column", "column_stacked", "column_100",
    "bar", "bar_stacked", "bar_100",
    "line", "line_stacked", "line_markers",
    "pie", "doughnut",
    "area", "area_stacked",
    "scatter", "scatter_lines", "radar",
)
LEGEND_POSITIONS = ("bottom", "top", "left", "right", "corner")
AXIS_TYPES = ("category", "value")
LABEL_POSITIONS = ("center", "above", "below", "left", "right", "outside_end", "inside_end", "inside_base", "best_fit")
TRENDLINE_KINDS = ("linear", "exponential", "logarithmic", "polynomial", "power", "moving_avg")


def _series_sel(series: Any, what: str) -> Any:
    if series == "all":
        return "all"
    if isinstance(series, (list, tuple)):
        if not series:
            raise PptxArgError("%s 的 series 不能为空" % what)
        return [A.num(i, what + " 的 series", lo=1, integer=True) for i in series]
    return A.num(series, what + " 的 series", lo=1, integer=True)


class Chart:
    def __init__(self, shape: Any) -> None:
        self.shape = shape
        self._s = shape._s

    def info(self, *, values: bool = True) -> Value:
        """读取已有图表的类型、标题、图例、系列（含点值）与坐标轴信息。"""

        return self._s.get(self._s.call("chartInfo", self.shape, {"values": A.flag(values, "chart.info 的 values")}), "chart.info")

    def set_type(self, chart_type: str | int) -> "Chart":
        """更改已有图表类型（如 'line'、'column'、'bar'、'pie'、'area'、'scatter' 或 XlChartType 数值）；不改数据。"""

        if isinstance(chart_type, bool) or not isinstance(chart_type, (str, int)):
            raise PptxArgError("set_type 的 chart_type 须为类型名或 XlChartType 数值，实际是 %r" % (chart_type,))
        if isinstance(chart_type, str):
            A.choice(chart_type, CHART_TYPES, "set_type 的 chart_type")
        self._s.do(self._s.call("chartSetType", self.shape, chart_type), "chart.set_type")
        return self

    def set_series(
        self,
        index: int,
        *,
        color: str | None = None,
        fill_color: str | None = None,
        line_color: str | None = None,
        line_weight: float | None = None,
    ) -> "Chart":
        """设置指定系列（1 起）的颜色或线宽。传 color 时按图表类型自动作用于填充（柱/饼/面积）或线条（折线/散点）。"""

        idx = A.num(index, "set_series 的 index", lo=1, integer=True)
        o: dict[str, Any] = {}
        if color is not None:
            o["color"] = A.color(color, "set_series 的 color")
        if fill_color is not None:
            o["fillColor"] = A.color(fill_color, "set_series 的 fill_color")
        if line_color is not None:
            o["lineColor"] = A.color(line_color, "set_series 的 line_color")
        if line_weight is not None:
            o["lineWeight"] = A.num(line_weight, "set_series 的 line_weight", lo=0.25, hi=50)
        if not o:
            raise PptxArgError("set_series 至少给出 color、fill_color、line_color、line_weight 之一")
        self._s.do(self._s.call("chartSetSeries", self.shape, idx, o), "chart.set_series")
        return self

    def set_title(
        self,
        text: Any = _UNSET,
        *,
        visible: bool | None = None,
        font: str | None = None,
        size: float | None = None,
        bold: bool | None = None,
        color: str | None = None,
    ) -> "Chart":
        """设置图表标题显隐、文案与字体样式；传 text=None 或 visible=False 隐藏标题。"""

        o: dict[str, Any] = {}
        if text is not _UNSET:
            if text is not None and not isinstance(text, str) and not A.lazy(text):
                raise PptxArgError("set_title 的 text 须为字符串或 None，实际是 %r" % (text,))
            o["text"] = text
        if visible is not None:
            o["visible"] = A.flag(visible, "set_title 的 visible")
        if font is not None:
            if not isinstance(font, str) or not font.strip():
                raise PptxArgError("set_title 的 font 须为非空字符串")
            o["font"] = font
        if size is not None:
            o["size"] = A.num(size, "set_title 的 size", lo=1, hi=200)
        if bold is not None:
            o["bold"] = A.flag(bold, "set_title 的 bold")
        if color is not None:
            o["color"] = A.color(color, "set_title 的 color")
        if not o:
            raise PptxArgError("set_title 至少给出一项参数")
        self._s.do(self._s.call("chartSetTitle", self.shape, o), "chart.set_title")
        return self

    def set_legend(
        self,
        visible: bool | None = None,
        *,
        position: str | None = None,
        size: float | None = None,
    ) -> "Chart":
        """设置图例显隐、位置（'bottom'/'top'/'left'/'right'/'corner'）与字号。"""

        o: dict[str, Any] = {}
        if visible is not None:
            o["visible"] = A.flag(visible, "set_legend 的 visible")
        if position is not None:
            o["position"] = A.choice(position, LEGEND_POSITIONS, "set_legend 的 position")
        if size is not None:
            o["size"] = A.num(size, "set_legend 的 size", lo=1, hi=200)
        if not o:
            raise PptxArgError("set_legend 至少给出 visible、position、size 之一")
        self._s.do(self._s.call("chartSetLegend", self.shape, o), "chart.set_legend")
        return self

    def set_axis(
        self,
        axis: str = "value",
        *,
        title: Any = _UNSET,
        min: Any = None,  # noqa: A002
        max: Any = None,  # noqa: A002
        major_unit: Any = None,
        major_gridlines: bool | None = None,
        minor_gridlines: bool | None = None,
        reverse: bool | None = None,
    ) -> "Chart":
        """设置坐标轴（'value' 数值轴 / 'category' 分类轴）的标题、刻度范围与网格线。min/max/major_unit 可传数字或 'auto'。"""

        ax = A.choice(axis, AXIS_TYPES, "set_axis 的 axis")
        o: dict[str, Any] = {}
        if title is not _UNSET:
            if title is not None and not isinstance(title, str) and not A.lazy(title):
                raise PptxArgError("set_axis 的 title 须为字符串或 None")
            o["title"] = title
        for py_k, js_k in (("min", "min"), ("max", "max"), ("major_unit", "majorUnit")):
            val = locals()[py_k]
            if val is not None:
                o[js_k] = "auto" if val == "auto" else A.num(val, "set_axis 的 " + py_k)
        if major_gridlines is not None:
            o["majorGridlines"] = A.flag(major_gridlines, "set_axis 的 major_gridlines")
        if minor_gridlines is not None:
            o["minorGridlines"] = A.flag(minor_gridlines, "set_axis 的 minor_gridlines")
        if reverse is not None:
            o["reverse"] = A.flag(reverse, "set_axis 的 reverse")
        if not o:
            raise PptxArgError("set_axis 至少给出一项坐标轴设置")
        self._s.do(self._s.call("chartSetAxis", self.shape, ax, o), "chart.set_axis")
        return self

    def set_data_labels(
        self,
        series: Any = "all",
        *,
        visible: bool = True,
        value: bool | None = None,
        category: bool | None = None,
        percentage: bool | None = None,
        series_name: bool | None = None,
        position: str | None = None,
        number_format: str | None = None,
        size: float | None = None,
        bold: bool | None = None,
        color: str | None = None,
    ) -> "Chart":
        """逐点开启或关闭数据标签，并设置显示项、位置与格式。"""

        sel = _series_sel(series, "set_data_labels")
        o: dict[str, Any] = {"visible": A.flag(visible, "set_data_labels 的 visible")}
        if visible:
            for py_k, js_k in (
                ("value", "value"),
                ("category", "category"),
                ("percentage", "percentage"),
                ("series_name", "seriesName"),
                ("bold", "bold"),
            ):
                v = locals()[py_k]
                if v is not None:
                    o[js_k] = A.flag(v, "set_data_labels 的 " + py_k)
            if position is not None:
                o["position"] = A.choice(position, LABEL_POSITIONS, "set_data_labels 的 position")
            if number_format is not None:
                if not isinstance(number_format, str):
                    raise PptxArgError("set_data_labels 的 number_format 须为字符串")
                o["numberFormat"] = number_format
            if size is not None:
                o["size"] = A.num(size, "set_data_labels 的 size", lo=1, hi=200)
            if color is not None:
                o["color"] = A.color(color, "set_data_labels 的 color")
        self._s.do(self._s.call("chartSetDataLabels", self.shape, sel, o), "chart.set_data_labels")
        return self

    def add_trendline(
        self,
        series: int = 1,
        kind: str = "linear",
        *,
        display_equation: bool | None = None,
        display_r_squared: bool | None = None,
        name: str | None = None,
        order: int | None = None,
        period: int | None = None,
    ) -> "Chart":
        """给指定系列添加趋势线（linear/exponential/logarithmic/polynomial/power/moving_avg）。"""

        idx = A.num(series, "add_trendline 的 series", lo=1, integer=True)
        o: dict[str, Any] = {"kind": A.choice(kind, TRENDLINE_KINDS, "add_trendline 的 kind")}
        if display_equation is not None:
            o["displayEquation"] = A.flag(display_equation, "add_trendline 的 display_equation")
        if display_r_squared is not None:
            o["displayRSquared"] = A.flag(display_r_squared, "add_trendline 的 display_r_squared")
        if name is not None:
            o["name"] = str(name)
        if order is not None:
            o["order"] = A.num(order, "add_trendline 的 order", lo=2, hi=6, integer=True)
        if period is not None:
            o["period"] = A.num(period, "add_trendline 的 period", lo=2, integer=True)
        self._s.do(self._s.call("chartAddTrendline", self.shape, idx, o), "chart.add_trendline")
        return self

    def clear_trendlines(self, series: Any = "all") -> "Chart":
        """清除指定或全部系列的趋势线。"""

        sel = _series_sel(series, "clear_trendlines")
        self._s.do(self._s.call("chartClearTrendlines", self.shape, sel), "chart.clear_trendlines")
        return self
