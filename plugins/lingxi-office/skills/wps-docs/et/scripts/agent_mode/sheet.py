# 依赖说明（拼接执行时已在命名空间中）：
# - json, Literal, Any 等标准库来自 summary.py / _utils.py
# - _Context, _SheetMeta, ... 来自 _utils.py
# - ServerAPISheetDataSource, SummaryBuilder, format_range_address 来自 summary.py
# - Range 来自 range.py
# - PivotTable 来自 pivot_table.py（在 sheet.py 之后加载，方法调用时才引用）

# ============ Sheet ============

class Sheet:
    """工作表操作，用于获取单元格区域和管理图表。
    
    Note:
        通过 `workbook.sheet(name)` 获取实例，类名为 Sheet。
        更多操作（读写数据、设置样式、合并单元格等）请通过 Range 对象进行。
    
    Raises:
        Exception: 设置失败时抛出异常

    Example:
        sheet = workbook.sheet("Sheet1")
        print(sheet.used_range)
        
        # 读写数据通过 Range 对象
        # 逐行写入
        sheet.range("A1:B1").value = [["Name", "Age"]]
        sheet.range("A2:B2").value = [["Alice", 25]]
        # 逐列写入
        sheet.range("C1:C2").value = [["Dept"], ["Tech"]]
        #图表信息
        chart_information = sheet.chart_information()
        


    Raises:
        ValueError: 无效的地址格式（range）或不支持的图表类型（add_chart）
        XLError: 权限不足
        Exception: API 请求执行错误
    """

    __setattr__ = _make_setattr_guard(
        frozenset(['_ctx', '_sheet_id', '_chart_information']),
        []  # Sheet 没有可写的 property
    )

    def __init__(self, ctx: _Context, meta: _SheetMeta):
        self._ctx = ctx
        self._sheet_id = meta.id
        self._chart_information: dict[int, dict[str, Any]] | None = None

    @property
    def _meta(self) -> _SheetMeta:
        # Sheet 可以跨刷新复用，不能持有被缓存替换掉的元数据快照。
        meta = self._ctx.get_sheet_by_id(self._sheet_id)
        if meta is None:
            raise ValueError(f"工作表已不存在: {self._sheet_id}")
        return meta

    @property
    def name(self) -> str:
        """只读的工作表名称。重命名必须使用 wb.rename_sheet(old_name, new_name)。"""
        return self._meta.name

    @property
    def id(self) -> int:
        """工作表 ID"""
        return self._sheet_id

    @property
    def used_range(self) -> Range:
        """已使用区域（包含数据、格式等的最小矩形），返回 Range 对象，可用 print() 查看数据摘要。"""
        self._ctx.flush()
        meta = self._meta
        return Range(
            self._ctx, meta.id, meta.name,
            meta.row_from, meta.row_to,
            meta.col_from, meta.col_to
        )

    def _parse_range(self, addr: str) -> tuple[int, int, int, int]:
        row_from, row_to, col_from, col_to = _parse_range(addr)
        if _INDEX_NONE in (row_from, row_to, col_from, col_to):
            self._ctx.flush()
        if row_from == _INDEX_NONE:
            row_from = self._meta.row_from
        if row_to == _INDEX_NONE:
            row_to = self._meta.row_to
        if col_from == _INDEX_NONE:
            col_from = self._meta.col_from
        if col_to == _INDEX_NONE:
            col_to = self._meta.col_to
        return row_from, row_to, col_from, col_to

    def range(self, addr: str) -> Range:
        """获取区域对象
        
        Args:
            addr: A1 格式地址，支持以下格式：
                - 单个单元格: 'A1', 'B2', 'AA100'
                - 矩形区域: 'A1:B10', 'C3:D5'
                - 整列: 'A:A', 'B:C'
                - 整行: '1:1', '2:5'
        
        格式要求:
            - 列字母必须大写（A-Z，支持多字母如AA、AB）
            - 行号必须是正整数
            - 区域用冒号分隔起止位置
            - 不支持逗号分隔的多区域（如 'A1:A5, B1:B5'），需分开调用
            - 错误示例: 'a1'(小写), 'A1,B1'(多区域), 'A1-B2'(错误分隔符)
        
        Returns:
            Range: 区域对象
        
        Example:
            >>> sheet.range('A1')           # 单个单元格
            >>> sheet.range('A1:C10')       # 矩形区域
            >>> sheet.range('A:A')          # 整列
        """
        raw_row_from, raw_row_to, raw_col_from, raw_col_to = _parse_range(addr)
        if raw_col_from == _INDEX_NONE and raw_col_to == _INDEX_NONE:
            range_kind = 'rows'
        elif raw_row_from == _INDEX_NONE and raw_row_to == _INDEX_NONE:
            range_kind = 'columns'
        else:
            range_kind = 'cells'

        row_from, row_to, col_from, col_to = self._parse_range(addr)
        return Range(
            self._ctx, self._meta.id, self._meta.name,
            row_from, row_to, col_from, col_to, range_kind=range_kind
        )

    @staticmethod
    def _rectangles_overlap(first: tuple[int, int, int, int],
                            second: tuple[int, int, int, int]) -> bool:
        """判断两个包含结束单元格的矩形区域是否重叠。"""
        first_row_from, first_row_to, first_col_from, first_col_to = first
        second_row_from, second_row_to, second_col_from, second_col_to = second
        return not (
            first_row_to < second_row_from
            or second_row_to < first_row_from
            or first_col_to < second_col_from
            or second_col_to < first_col_from
        )

    def _get_chart_bounds(self) -> list[dict]:
        """轻量读取当前工作表所有图表的实际单元格边界。"""
        self._ctx.flush()
        script = f'''
let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
let chartObjects = sheet.ChartObjects();
let items = [];
for (let i = 1; i <= chartObjects.Count; i++) {{
    let chartObject = chartObjects.Item(i);
    items.push({{
        index: i,
        name: chartObject.Name || "",
        topLeftCell: chartObject.TopLeftCell.Address(),
        bottomRightCell: chartObject.BottomRightCell.Address()
    }});
}}
return {{items: items}};
'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not isinstance(res, dict) or not res.get("success", True):
            error = res.get("error", "未知错误") if isinstance(res, dict) else str(res)
            raise RuntimeError(f"读取图表位置失败: {error}")

        info = _jsa_result(res)
        if not isinstance(info, dict) or not isinstance(info.get("items"), list):
            raise RuntimeError(f"读取图表位置失败: 返回格式异常 ({info})")

        bounds = []
        for item in info["items"]:
            if not isinstance(item, dict):
                raise RuntimeError("读取图表位置失败: 图表信息不是对象")
            top_left = item.get("topLeftCell", "")
            bottom_right = item.get("bottomRightCell", "")
            if not top_left or not bottom_right:
                raise RuntimeError(f"读取图表位置失败: 图表 {item.get('index')} 缺少边界")
            rect = self._parse_range(f"{top_left}:{bottom_right}")
            bounds.append({
                "index": int(item.get("index", 0)),
                "name": item.get("name", ""),
                "range": _format_address(rect[0], rect[1], rect[2], rect[3]),
                "rect": rect,
            })
        return bounds

    def _get_table_bounds(self) -> list[dict]:
        """轻量读取当前工作表所有超级表的完整边界。"""
        self._ctx.flush()
        script = f'''
let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
let listObjects = sheet.ListObjects;
let items = [];
for (let i = 1; i <= listObjects.Count; i++) {{
    let listObject = listObjects.Item(i);
    items.push({{
        name: listObject.Name || "",
        range: listObject.Range.Address()
    }});
}}
return {{items: items}};
'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not isinstance(res, dict) or not res.get("success", True):
            error = res.get("error", "未知错误") if isinstance(res, dict) else str(res)
            raise RuntimeError(f"读取超级表位置失败: {error}")

        info = _jsa_result(res)
        if not isinstance(info, dict) or not isinstance(info.get("items"), list):
            raise RuntimeError(f"读取超级表位置失败: 返回格式异常 ({info})")

        bounds = []
        for item in info["items"]:
            if not isinstance(item, dict) or not item.get("range"):
                raise RuntimeError("读取超级表位置失败: 超级表缺少边界")
            rect = self._parse_range(item["range"])
            bounds.append({
                "name": item.get("name", ""),
                "range": _format_address(rect[0], rect[1], rect[2], rect[3]),
                "rect": rect,
            })
        return bounds

    def _find_occupied_cells(self, rect: tuple[int, int, int, int]) -> list[dict]:
        """读取矩形内会被图表遮挡的值、公式、图片和合并区域。"""
        row_from, row_to, col_from, col_to = rect
        cells = self._ctx.read_range(
            self._meta.id, row_from, row_to, col_from, col_to
        )
        # getRangeData 对完全空白区域可能返回 rangeData: null。
        if cells is None:
            return []
        if not isinstance(cells, list):
            raise RuntimeError(
                f"读取图表候选区域失败: rangeData 返回格式异常 ({type(cells).__name__})"
            )

        occupied = []
        seen_addresses = set()
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            cell_text = cell.get("cellText")
            formula = cell.get("fmlaText")
            understandable = cell.get("understandableType") or {}
            understandable_value = (
                understandable.get("value") if isinstance(understandable, dict) else None
            )
            is_picture = bool(cell.get("isCellPic"))
            cell_row_from = int(cell.get("rowFrom", row_from))
            cell_row_to = int(cell.get("rowTo", cell_row_from))
            cell_col_from = int(cell.get("colFrom", col_from))
            cell_col_to = int(cell.get("colTo", cell_col_from))
            is_merged = (
                cell_row_from != cell_row_to or cell_col_from != cell_col_to
            )
            has_value = (
                cell_text not in (None, "")
                or understandable_value not in (None, "")
            )
            has_formula = formula not in (None, "")
            if not (has_value or has_formula or is_picture or is_merged):
                continue

            address = _format_address(
                cell_row_from, cell_row_to, cell_col_from, cell_col_to
            )
            if address in seen_addresses:
                continue
            seen_addresses.add(address)
            kinds = []
            if has_value:
                kinds.append("value")
            if has_formula:
                kinds.append("formula")
            if is_picture:
                kinds.append("picture")
            if is_merged:
                kinds.append("merged")
            occupied.append({"address": address, "kinds": kinds})
        return occupied

    @staticmethod
    def _format_position_conflicts(result: dict) -> str:
        """将位置检查结果转换为简短、可执行的错误信息。"""
        if result.get("error"):
            return f"图表位置 {result.get('rect', '')} 检查失败: {result['error']}"

        parts = []
        for conflict in result.get("conflicts", []):
            if conflict.get("type") == "chart":
                label = conflict.get("name") or f"图表 {conflict.get('index')}"
                parts.append(f"与{label}（{conflict.get('range')}）重叠")
            elif conflict.get("type") == "data":
                cells = conflict.get("cells", [])
                preview = ", ".join(cells[:10])
                count = conflict.get("count", len(cells))
                suffix = "..." if count > 10 else ""
                parts.append(
                    f"遮挡 {count} 个数据单元格"
                    f"（{preview}{suffix}）"
                )
            elif conflict.get("type") == "table":
                label = conflict.get("name") or "超级表"
                parts.append(f"遮挡{label}的结构范围（{conflict.get('range')}）")
        detail = "；".join(parts) or "存在未知冲突"
        return f"图表位置 {result.get('rect', '')} 不可用: {detail}"

    def check_chart_position(self, rect_address: str,
                             ignore_chart_index: int | None = None) -> dict:
        """检查候选区域是否与已有图表或单元格数据重叠。

        Args:
            rect_address: 图表候选区域，如 ``"F1:L15"``。
            ignore_chart_index: 移动已有图表时忽略该图表自身的索引（1-based）。

        Returns:
            dict: ``ok`` 表示是否可用，``conflicts`` 列出图表和数据冲突；
            读取失败时 ``ok`` 为 ``False`` 并包含 ``error``。

        Note:
            数据占用包括值、公式（即使显示为空）、单元格图片和合并区域。
            检查失败时不会放行。
        """
        try:
            rect = self._parse_range(rect_address)
            normalized_address = _format_address(rect[0], rect[1], rect[2], rect[3])
        except Exception as e:
            return {
                "ok": False,
                "rect": rect_address,
                "conflicts": [],
                "error": f"区域地址无效: {e}",
            }

        try:
            charts = self._get_chart_bounds()
            tables = self._get_table_bounds()
            if ignore_chart_index is not None and not any(
                chart["index"] == ignore_chart_index for chart in charts
            ):
                return {
                    "ok": False,
                    "rect": normalized_address,
                    "conflicts": [],
                    "error": f"图表索引 {ignore_chart_index} 不存在",
                }

            conflicts = []
            for chart in charts:
                if chart["index"] == ignore_chart_index:
                    continue
                if self._rectangles_overlap(rect, chart["rect"]):
                    conflicts.append({
                        "type": "chart",
                        "index": chart["index"],
                        "name": chart["name"],
                        "range": chart["range"],
                    })

            for table in tables:
                if self._rectangles_overlap(rect, table["rect"]):
                    conflicts.append({
                        "type": "table",
                        "name": table["name"],
                        "range": table["range"],
                    })

            occupied = self._find_occupied_cells(rect)
            if occupied:
                occupied_preview = occupied[:20]
                conflicts.append({
                    "type": "data",
                    "count": len(occupied),
                    "cells": [cell["address"] for cell in occupied_preview],
                    "details": occupied_preview,
                    "truncated": len(occupied) > len(occupied_preview),
                })
            return {
                "ok": not conflicts,
                "rect": normalized_address,
                "conflicts": conflicts,
                "error": None,
            }
        except Exception as e:
            return {
                "ok": False,
                "rect": normalized_address,
                "conflicts": [],
                "error": str(e),
            }

    def validate_chart_layout(self) -> dict:
        """检查当前工作表所有图表之间以及图表与数据之间的重叠。"""
        try:
            charts = self._get_chart_bounds()
            tables = self._get_table_bounds()
            conflicts = []
            for pos, chart in enumerate(charts):
                for other in charts[pos + 1:]:
                    if self._rectangles_overlap(chart["rect"], other["rect"]):
                        conflicts.append({
                            "type": "chart",
                            "chart_index": chart["index"],
                            "chart_range": chart["range"],
                            "other_index": other["index"],
                            "other_range": other["range"],
                        })

                for table in tables:
                    if self._rectangles_overlap(chart["rect"], table["rect"]):
                        conflicts.append({
                            "type": "table",
                            "chart_index": chart["index"],
                            "chart_range": chart["range"],
                            "name": table["name"],
                            "range": table["range"],
                        })

                occupied = self._find_occupied_cells(chart["rect"])
                if occupied:
                    occupied_preview = occupied[:20]
                    conflicts.append({
                        "type": "data",
                        "chart_index": chart["index"],
                        "chart_range": chart["range"],
                        "count": len(occupied),
                        "cells": [cell["address"] for cell in occupied_preview],
                        "details": occupied_preview,
                        "truncated": len(occupied) > len(occupied_preview),
                    })
            return {
                "ok": not conflicts,
                "chart_count": len(charts),
                "conflicts": conflicts,
                "error": None,
            }
        except Exception as e:
            return {
                "ok": False,
                "chart_count": 0,
                "conflicts": [],
                "error": str(e),
            }

    def add_chart(self,
                  chart_type: str,
                  source_address: str,
                  rect_address: str,
                  title: str,
                  plot_by: Literal['rows', 'columns'] = 'columns') -> Any:
        """添加图表；写入前自动检查目标区域是否遮挡已有图表或数据。
        
        Args:
            chart_type: 图表类型，支持 31 种细分类型（见下方列表）。
            source_address: 数据源地址（如 `"A1:D5"` 或跨表 `"'数据表'!A1:D5"`）。
                - 对于柱形图/条形图/折线图，第一行为图例，第一列为分类轴标签。
                - 对于饼图，需要两列数据：分类名和对应的值。
            rect_address: 图表摆放位置（如 `"F1:L10"`）。
            title: 图表标题
            plot_by: 数据组织方式，'rows'(按行) 或 'columns'(按列)，默认 'columns'
        
        Note:
            #### 支持的图表类型

            **柱形图（Column）**
            * `"column_clustered"` - 簇状柱形图（最常用）
            * `"column_stacked"` - 堆积柱形图
            * `"column_stacked_100"` - 百分比堆积柱形图

            **条形图（Bar）**
            * `"bar_clustered"` - 簇状条形图
            * `"bar_stacked"` - 堆积条形图
            * `"bar_stacked_100"` - 百分比堆积条形图

            **折线图（Line）**
            * `"line"` - 折线图
            * `"line_stacked"` - 堆积折线图
            * `"line_stacked_100"` - 百分比堆积折线图
            * `"line_markers"` - 带数据标记的折线图
            * `"line_markers_stacked"` - 带数据标记的堆积折线图
            * `"line_markers_stacked_100"` - 带数据标记的百分比堆积折线图

            **饼图（Pie）**
            * `"pie"` - 饼图
            * `"pie_of_pie"` - 复合饼图
            * `"bar_of_pie"` - 复合条饼图
            * `"doughnut"` - 圆环图

            **面积图（Area）**
            * `"area"` - 面积图
            * `"area_stacked"` - 堆积面积图
            * `"area_stacked_100"` - 百分比堆积面积图

            **散点图（Scatter）**
            * `"scatter"` - 散点图
            * `"scatter_smooth"` - 带平滑线和数据标记点的散点图
            * `"scatter_smooth_no_markers"` - 带平滑线的散点图
            * `"scatter_lines"` - 带直线和数据标记点的散点图
            * `"scatter_lines_no_markers"` - 带直线的散点图
            * `"bubble"` - 气泡图

            **雷达图（Radar）**
            * `"radar"` - 雷达图
            * `"radar_markers"` - 带数据标记的雷达图
            * `"radar_filled"` - 填充雷达图

            **股票图（Stock）**
            * `"stock_hlc"` - 盘高-盘低-收盘图
            * `"stock_ohlc"` - 开盘-盘高-盘低-收盘图
            * `"stock_vhlc"` - 成交量-盘高-盘低-收盘图
            * `"stock_vohlc"` - 成交量-开盘-盘高-盘低-收盘图

        Example:
            >>> # 使用当前工作表数据
            >>> sheet.add_chart("column_clustered", "A1:D5", "F1:L10", "销售对比")
            >>> # 使用其他工作表数据
            >>> sheet.add_chart("line", "'数据表'!A1:B10", "F1:L10", "趋势图")
        """
        # 图表类型映射：chart_type_string -> (chartType_id, chartStyle_id)
        chart_type_map = {
            # 柱形图
            'column_clustered': (51, 201),
            'column_stacked': (52, 297),
            'column_stacked_100': (53, 297),
            # 条形图
            'bar_clustered': (57, 216),
            'bar_stacked': (58, 297),
            'bar_stacked_100': (59, 297),
            # 折线图
            'line': (4, 227),
            'line_stacked': (63, 227),
            'line_stacked_100': (64, 227),
            'line_markers': (65, 332),
            'line_markers_stacked': (66, 332),
            'line_markers_stacked_100': (67, 332),
            # 饼图
            'pie': (5, 251),
            'pie_of_pie': (68, 333),
            'bar_of_pie': (71, 333),
            'doughnut': (-4120, 251),
            # 面积图
            'area': (1, 276),
            'area_stacked': (76, 276),
            'area_stacked_100': (77, 276),
            # 散点图
            'scatter': (-4169, 240),
            'scatter_smooth': (72, 240),
            'scatter_smooth_no_markers': (73, 240),
            'scatter_lines': (74, 240),
            'scatter_lines_no_markers': (75, 240),
            'bubble': (15, 269),
            # 雷达图
            'radar': (-4151, 317),
            'radar_markers': (81, 317),
            'radar_filled': (82, 317),
            # 股票图
            'stock_hlc': (88, 322),
            'stock_ohlc': (89, 322),
            'stock_vhlc': (90, 322),
            'stock_vohlc': (91, 322),
        }

        if chart_type not in chart_type_map:
            raise ValueError(f"不支持的图表类型: {chart_type}，支持的类型: {', '.join(chart_type_map.keys())}")
        chart_type_id, chart_style_id = chart_type_map[chart_type]

        plot_by_types = {
            'rows': 1,      # xlRows
            'columns': 2,   # xlColumns
        }
        plot_by_id = plot_by_types.get(plot_by, 2)

        position_check = self.check_chart_position(rect_address)
        if not position_check["ok"]:
            raise ValueError(self._format_position_conflicts(position_check))

        code = f'''let sheet = Sheets.Item({json.dumps(self.name, ensure_ascii=False)});
sheet.Activate();
let range = sheet.Range({json.dumps(rect_address, ensure_ascii=False)});
sheet.Shapes.AddChart2({chart_style_id}, {chart_type_id}, range.Left, range.Top, range.Width, range.Height);
let count = sheet.Shapes.Count;
let chart = Application.ActiveSheet.Shapes.Item(count).Chart;
chart.SetSourceData(Application.Range({json.dumps(source_address, ensure_ascii=False)}), {plot_by_id});
chart.SetElement(msoElementChartTitleAboveChart);
chart.ChartTitle.Text = {json.dumps(title, ensure_ascii=False)};
chart.HasLegend = true;
chart.Legend.Position = xlLegendPositionBottom;
'''
        self._ctx.queue_script(code.strip(), log_message=f"添加图表: {chart_type} 到 sheet: {self.name} 区域: {rect_address} 成功")
    
    def delete_chart(self,index: int):
        """删除图表
        Args:
            index: 图表索引
        """
        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        sheet.ChartObjects({index}).Delete();
        '''
        self._ctx.queue_script(script.strip(), log_message=f"删除图表: {index} 到 sheet: {self.name}")#走jsa,一套缓存逻辑就够了,不用像server api区分写和删
    
    def update_chart_title(self, index: int, title: str):
        """修改图表标题
        Args:
            index: 图表索引
            title: 新的图表标题
        """
        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chart = sheet.ChartObjects({index}).Chart;
        if (chart.HasTitle) {{
            chart.ChartTitle.Text = {json.dumps(title, ensure_ascii=False)};
        }} else {{
            chart.SetElement(msoElementChartTitleAboveChart);
            chart.ChartTitle.Text = {json.dumps(title, ensure_ascii=False)};
        }}
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表标题: {index} 到 sheet: {self.name}")
    
    def update_chart_data_source(self, index: int, source_address: str, plot_by: Literal['rows', 'columns'] = 'columns'):
        """修改图表数据源
        Args:
            index: 图表索引
            source_address: 新的数据源地址（如 "A1:D5" 或跨表 "'数据表'!A1:D5"）
            plot_by: 数据组织方式，'rows'(按行) 或 'columns'(按列)，默认 'columns'
        """
        plot_by_types = {
            'rows': 1,      # xlRows
            'columns': 2,   # xlColumns
        }
        plot_by_id = plot_by_types.get(plot_by, 2)
        
        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chart = sheet.ChartObjects({index}).Chart;
        chart.SetSourceData(Application.Range({json.dumps(source_address, ensure_ascii=False)}), {plot_by_id});
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表数据源: {index} 到 sheet: {self.name}")
    
    def update_chart_position(self, index: int, rect_address: str):
        """修改图表位置
        Args:
            index: 图表索引
            rect_address: 新的图表摆放位置（如 "F1:L10"）

        注意：不支持跨工作表移动图表。
        """
        position_check = self.check_chart_position(
            rect_address, ignore_chart_index=index
        )
        if not position_check["ok"]:
            raise ValueError(self._format_position_conflicts(position_check))

        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chartObj = sheet.ChartObjects({index});
        let range = sheet.Range({json.dumps(rect_address, ensure_ascii=False)});
        chartObj.Left = range.Left;
        chartObj.Top = range.Top;
        chartObj.Width = range.Width;
        chartObj.Height = range.Height;
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表位置: {index} 到 sheet: {self.name}")
    
    def update_chart_type(self, index: int, chart_type: str):
        """修改图表类型
        Args:
            index: 图表索引
            chart_type: 新的图表类型，支持 31 种细分类型（同 add_chart 方法）
        """
        # 图表类型映射：chart_type_string -> (chartType_id, chartStyle_id)
        chart_type_map = {
            # 柱形图
            'column_clustered': (51, 201),
            'column_stacked': (52, 297),
            'column_stacked_100': (53, 297),
            # 条形图
            'bar_clustered': (57, 216),
            'bar_stacked': (58, 297),
            'bar_stacked_100': (59, 297),
            # 折线图
            'line': (4, 227),
            'line_stacked': (63, 227),
            'line_stacked_100': (64, 227),
            'line_markers': (65, 332),
            'line_markers_stacked': (66, 332),
            'line_markers_stacked_100': (67, 332),
            # 饼图
            'pie': (5, 251),
            'pie_of_pie': (68, 333),
            'bar_of_pie': (71, 333),
            'doughnut': (-4120, 251),
            # 面积图
            'area': (1, 276),
            'area_stacked': (76, 276),
            'area_stacked_100': (77, 276),
            # 散点图
            'scatter': (-4169, 240),
            'scatter_smooth': (72, 240),
            'scatter_smooth_no_markers': (73, 240),
            'scatter_lines': (74, 240),
            'scatter_lines_no_markers': (75, 240),
            'bubble': (15, 269),
            # 雷达图
            'radar': (-4151, 317),
            'radar_markers': (81, 317),
            'radar_filled': (82, 317),
            # 股票图
            'stock_hlc': (88, 322),
            'stock_ohlc': (89, 322),
            'stock_vhlc': (90, 322),
            'stock_vohlc': (91, 322),
        }
        
        if chart_type not in chart_type_map:
            raise ValueError(f"不支持的图表类型: {chart_type}，支持的类型: {', '.join(chart_type_map.keys())}")
        chart_type_id, chart_style_id = chart_type_map[chart_type]
        
        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chart = sheet.ChartObjects({index}).Chart;
        chart.ChartType = {chart_type_id};
        chart.ChartStyle = {chart_style_id};
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表类型: {index} 到 sheet: {self.name}")
    
    def update_chart_legend(self, index: int, has_legend: bool, position: str = 'bottom'):
        """修改图表图例
        Args:
            index: 图表索引
            has_legend: 是否显示图例
            position: 图例位置，可选值: 'top', 'bottom', 'left', 'right', 'center'
        """
        position_map = {
            'top': -4160,      # xlLegendPositionTop
            'bottom': -4107,   # xlLegendPositionBottom
            'left': -4131,     # xlLegendPositionLeft
            'right': -4152,    # xlLegendPositionRight
            'center': -4108,   # xlLegendPositionCenter
        }
        position_id = position_map.get(position, -4107)  # 默认底部
        
        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chart = sheet.ChartObjects({index}).Chart;
        chart.HasLegend = {str(has_legend).lower()};
        if ({str(has_legend).lower()}) {{
            chart.Legend.Position = {position_id};
        }}
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表图例: {index} 到 sheet: {self.name}")
    
    def update_chart_axis_title(self, index: int, axis_type: Literal['category', 'value'], title: str, visible: bool = True):
        """修改指定坐标轴的显示方式与轴标题。

        **作用范围（每次只动一条轴）**  
        ``axis_type`` 为 ``category`` 时只处理分类轴(X轴)，为 ``value`` 时只处理数值轴(Y轴)
        不会同时隐藏两条轴；另一条轴需再调一次本方法

        Args:
            index: 图表索引（1-based，同 ``chart_information``）
            axis_type: ``category`` 或 ``value``
            title: 轴标题；``visible=True`` 且为空则只开轴、不强制设标题
            visible: 是否显示该坐标轴；``False`` 时关闭该轴及其轴标题
        """
        axis_map = {
            'category': 1,  # xlCategory
            'value': 2,     # xlValue
        }
        axis_id = axis_map.get(axis_type, 1)
        vis_js = 'true' if visible else 'false'
        title_js = json.dumps(title, ensure_ascii=False)

        script = f'''
        let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
        let chart = sheet.ChartObjects({index}).Chart;
        let axisId = {axis_id};
        let xlPrimary = 1;
        let vis = {vis_js};
        let t = {title_js};
        if (vis) {{
            chart.HasAxis(axisId, xlPrimary, true);
        }} else {{
            chart.HasAxis(axisId, xlPrimary, false);
        }}
        let axis = chart.Axes(axisId);
        if (axis) {{
            axis.Visible = vis;
            if (vis) {{
                if (t.length > 0) {{
                    axis.HasTitle = true;
                    axis.AxisTitle.Caption = t;
                    axis.AxisTitle.Text = t;
                }}
            }} else {{
                axis.HasTitle = false;
            }}
        }}
        '''
        self._ctx.queue_script(script.strip(), log_message=f"修改图表坐标轴标题: {index} 到 sheet: {self.name}")


    def chart_information(self, verbose: bool = True) -> dict[int, dict[str, Any]] | None:
        """获取当前工作表所有图表对象信息。
        """
        script = f'''
let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
let chartobjects = sheet.ChartObjects();
let chartsInfo = [];
let xlCategory = 1;
let xlValue = 2;

for (let i = 1; i <= chartobjects.Count; i++) {{
    let chartObj = chartobjects.Item(i);
    let chart = chartObj.Chart;

    let axes = {{
        categoryAxis: {{ visible: null, hasTitle: null, title: "" }},
        valueAxis: {{ visible: null, hasTitle: null, title: "" }},
    }};

    let categoryAxis = chart.Axes(xlCategory);
    if (categoryAxis) {{
        axes.categoryAxis.visible = categoryAxis.Visible;
        axes.categoryAxis.hasTitle = categoryAxis.HasTitle;
        if (categoryAxis.HasTitle && categoryAxis.AxisTitle) {{
            axes.categoryAxis.title = categoryAxis.AxisTitle.Text || categoryAxis.AxisTitle.Caption || "";
        }}
    }}

    let valueAxis = chart.Axes(xlValue);
    if (valueAxis) {{
        axes.valueAxis.visible = valueAxis.Visible;
        axes.valueAxis.hasTitle = valueAxis.HasTitle;
        if (valueAxis.HasTitle && valueAxis.AxisTitle) {{
            axes.valueAxis.title = valueAxis.AxisTitle.Text || valueAxis.AxisTitle.Caption || "";
        }}
    }}

    let seriesDetails = [];
    let seriesCount = chart.SeriesCollection().Count;
    for (let j = 1; j <= seriesCount; j++) {{
        let s = chart.SeriesCollection(j);
        seriesDetails.push({{
            index: j,
            name: s.Name || "",
            values: s.Values,
            xValues: s.XValues,
        }});
    }}
    
    chartsInfo.push({{
        index: i,
        name: chartObj.Name,
        chartTitle: chart.HasTitle ? chart.ChartTitle.Text : "",
        topLeftCell: chartObj.TopLeftCell.Address(),
        bottomRightCell: chartObj.BottomRightCell.Address(),
        chartType: chart.ChartType,
        hasLegend: chart.HasLegend,
        axes: axes,
        seriesCount: seriesCount,
        seriesDetails: seriesDetails
    }});
}}

return {{
    count: chartobjects.Count,
    charts: chartsInfo
}};
'''  
# 接口优化统一处理后，现在拿到的信息格式如下：
# {
#   "success": true,
#   "data": {
#     "result": {"charts": [...], "count": N},  // Go 侧已统一提取 return 内容到 result 层
#     "logs": []
#   }
# }
        try:
            res = self._ctx.evaluate_script_v2(script.strip())
            if res is None or not isinstance(res, dict):
                print(f"获取图表信息失败: 脚本返回无效结果 (res={res})")
                print(f"脚本返回信息：{res}")
                return None
            if not res.get("success", True):
                print(f"获取图表信息失败: {res.get('error', '未知错误')}")
                print(f"脚本返回信息：{res}")
                return None
            data = res.get("data")
            if not isinstance(data, dict):
                print(f"获取图表信息失败: data 格式异常 ({type(data).__name__})")
                print(f"脚本返回信息：{res}")
                return None
            
            
            result = data.get("result")
            if result is None:
                print("获取图表信息失败: data 中无 result 字段")
                print(f"脚本返回信息：{res}")
                return None
            if isinstance(result, str):
                try:
                    result = json.loads(result)
                except Exception as e:
                    print(f"获取图表信息失败: result JSON 解析异常 ({e})")
                    print(f"脚本返回信息：{res}")
                    return None
            if not isinstance(result, dict):
                print(f"获取图表信息失败: result 不是对象 ({type(result).__name__})")
                print(f"脚本返回信息：{res}")
                return None
            
            
            # Go 侧已统一将 return 内容提取到 result 层，直接使用 result
            info = result
            if not isinstance(info, dict):
                print(f"获取图表信息失败: 图表数据不是对象 ({type(info).__name__ if info is not None else 'None'})")
                print(f"脚本返回信息：{res}")
                return None
            chart_count = info.get("count", 0)
            charts = info.get("charts", [])
            # 无图表时返回的return 字段{"charts":[],"count":0}}
            if not charts or chart_count == 0:
                print(f"{self.name} 没有图表")
                self._chart_information = {}
                return {}
            
            if verbose:#这个参数是保证判断插入图表是否遮盖已有图表，不多打印图表信息，不增加多余的上下文
                print(f"获取图表信息成功: {self.name} 有 {chart_count} 个图表")
            
            chart_map: dict[int, dict[str, Any]] = {}
            for chart in charts:
                if not isinstance(chart, dict):
                    continue
                idx = chart.get("index")
                if idx is not None:
                    chart_map[int(idx)] = {
                        "index": int(idx),
                        "name": chart.get("name", ""),
                        "topLeftCell": chart.get("topLeftCell", ""),
                        "bottomRightCell": chart.get("bottomRightCell", ""),
                    }  # 产品要求图表完全不遮盖
                if verbose:
                    series_meta = [
                        {
                            "index": sd.get("index"),
                            "name": sd.get("name", ""),
                        }
                        for sd in (chart.get("seriesDetails") or [])
                        if isinstance(sd, dict)
                    ]
                    print(
                        "chart: "
                        f"index={chart.get('index', 'N/A')}, "
                        f"name={chart.get('name', 'N/A')}, "
                        f"chartTitle={chart.get('chartTitle', 'N/A')}, "
                        f"topLeftCell={chart.get('topLeftCell', 'N/A')}, "
                        f"bottomRightCell={chart.get('bottomRightCell', 'N/A')}, "
                        f"chartType={chart.get('chartType', 'N/A')}, "
                        f"hasLegend={chart.get('hasLegend', 'N/A')}, "
                        f"axes={chart.get('axes', {})}, "
                        f"seriesCount={chart.get('seriesCount', 'N/A')}, "
                        f"series={series_meta}"
                    )
            self._chart_information = chart_map
            return chart_map

        except Exception as e:
            print(f"获取图表信息异常: {type(e).__name__}: {e}")
            return None
    
    def pivot_table_wizard(self,
                          source_address: str,
                          table_destination: str = '',
                          table_name: str = '',
                          row_grand: bool = True,
                          column_grand: bool = True) -> 'PivotTable':
        """在工作表上创建数据透视表

        Args:
            source_address: 数据源地址（如 "A1:E100"），支持跨表引用（如 "'Sheet1'!A1:E100"）
            table_destination: 透视表放置位置（如 "G1"），留空则自动放置
            table_name: 透视表名称，留空则自动命名
            row_grand: 是否显示行总计，默认 True
            column_grand: 是否显示列总计，默认 True

        Returns:
            PivotTable: 创建后的透视表对象

        Raises:
            Exception: 创建失败

        Example:
            >>> pvt = sheet.pivot_table_wizard("A1:E100", "G1", "销售分析")
            >>> pvt.pivot_field("产品").orientation = "row"
            >>> pvt.add_data_field("金额", caption="金额求和", function="sum")
        """
        self._ctx.flush()
        row_grand = bool(row_grand) if row_grand is not None else True
        column_grand = bool(column_grand) if column_grand is not None else True

        # 数据源地址没有 sheet 前缀时，自动补上当前 sheet 名，
        # 避免 PivotTableWizard 因 Application.Range 解析不到 sheet 而返回 undefined
        if '!' not in source_address:
            source_address = f"'{self.name}'!{source_address}"

        sheet_name_js = json.dumps(self.name, ensure_ascii=False)
        src_js = json.dumps(source_address, ensure_ascii=False)
        dest_js = (
            f'destSheet.Range({json.dumps(table_destination, ensure_ascii=False)})'
            if table_destination else 'undefined'
        )
        name_js = (
            json.dumps(table_name, ensure_ascii=False)
            if table_name else 'undefined'
        )
        rg_js = 'true' if row_grand else 'false'
        cg_js = 'true' if column_grand else 'false'

        script = f'''
let destSheet = Application.Worksheets.Item({sheet_name_js});
let pvt = destSheet.PivotTableWizard(1, Application.Range({src_js}), {dest_js}, {name_js}, {rg_js}, {cg_js});
if (!pvt) return {{ error: "PivotTableWizard returned undefined" }};
let actualSheet = pvt.TableRange2.Worksheet.Name;
return {{ name: pvt.Name, sheet: actualSheet, location: pvt.TableRange2.Cells(1, 1).Address() }};'''

        res = self._ctx.evaluate_script_v2(script.strip())
        if not res.get('success', True):
            hint = f"创建数据透视表失败: {res.get('error', '未知错误')}"
            if table_destination:
                hint += f"，目标位置 {table_destination} 可能已被其他透视表占用，请先删除或选择其他位置"
            raise Exception(hint)
        info = _jsa_result(res)
        if isinstance(info, dict) and "error" in info:
            hint = f"创建数据透视表失败: {info['error']}"
            if table_destination:
                hint += f"，目标位置 {table_destination} 可能已被其他透视表占用，请先删除或选择其他位置"
            raise Exception(hint)
        pvt_name = info.get("name", table_name or "数据透视表1") if isinstance(info, dict) else (table_name or "数据透视表1")
        actual_sheet = info.get("sheet", self.name) if isinstance(info, dict) else self.name
        print(f"创建数据透视表成功: {pvt_name}")
        return PivotTable(self._ctx, actual_sheet, pvt_name)

    def list_objects(self) -> list[dict]:
        """列出当前工作表上的超级表（ListObject），等价于本地 xlsx 的 ws.tables。

        Returns:
            list[dict]: 每项含 ``name``（表名）、``ref``（区域如 ``$A$1:$D$12``）、
            ``columns``（列名列表）。无表或接口失败时返回 ``[]``（不抛错）。

        Note:
            写聚合公式前应 ``print(sheet.list_objects())``：有表则用结构化引用
            ``TableName[列]``（合计写在表外）；空列表再考虑整列或固定范围。

        Example:
            >>> for t in sheet.list_objects():
            ...     print(t["name"], t["ref"], t["columns"])
            >>> # [{'name': '表1', 'ref': '$A$1:$D$12', 'columns': ['季度', '产品', ...]}]
        """
        self._ctx.flush()
        script = f'''
try {{
  let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
  let objs = sheet.ListObjects;
  let n = objs.Count;
  let items = [];
  for (let i = 1; i <= n; i++) {{
    let lo = objs.Item(i);
    let cols = [];
    try {{
      let lc = lo.ListColumns;
      for (let j = 1; j <= lc.Count; j++) {{
        cols.push(lc.Item(j).Name);
      }}
    }} catch (e2) {{}}
    let ref = '';
    try {{ ref = lo.Range.Address(); }} catch (e3) {{}}
    items.push({{ name: lo.Name, ref: ref, columns: cols }});
  }}
  return {{ ok: true, count: n, items: items }};
}} catch (e) {{
  return {{ ok: false, error: String(e), items: [] }};
}}'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not res.get('success', True):
            print(f"获取超级表列表失败: {res.get('error', '未知错误')}")
            return []
        info = _jsa_result(res)
        if not isinstance(info, dict):
            return []
        if info.get('ok') is False:
            print(f"获取超级表列表失败: {info.get('error', '未知错误')}")
            return []
        items = info.get('items') or []
        return [t for t in items if isinstance(t, dict) and t.get('name')]

    def pivot_tables(self) -> list['PivotTable']:
        """获取当前工作表的所有数据透视表

        Returns:
            list[PivotTable]: 透视表列表

        Example:
            >>> for pvt in sheet.pivot_tables():
            ...     print(pvt.name)
        """
        script = f'''
let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
let tables = [];
for (let i = 1; i <= sheet.PivotTables().Count; i++) {{
    let pvt = sheet.PivotTables(i);
    tables.push({{ name: pvt.Name }});
}}
return {{ count: sheet.PivotTables().Count, tables: tables }};'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not res.get('success', True):
            print(f"获取数据透视表列表失败: {res.get('error', '未知错误')}")
            return []
        info = _jsa_result(res)
        if not isinstance(info, dict):
            return []
        return [
            PivotTable(self._ctx, self.name, t.get("name", ""))
            for t in info.get("tables", [])
            if isinstance(t, dict)
        ]

    def pivot_table(self, name_or_index: 'str | int') -> 'PivotTable':
        """按名称或索引获取单个数据透视表

        Args:
            name_or_index: 透视表名称（str）或索引（int, 从 1 开始）

        Returns:
            PivotTable: 透视表对象

        Raises:
            ValueError: 透视表不存在

        Example:
            >>> pvt = sheet.pivot_table("数据透视表1")
            >>> pvt = sheet.pivot_table(1)
        """
        if isinstance(name_or_index, int):
            key_js = str(name_or_index)
        else:
            key_js = json.dumps(name_or_index, ensure_ascii=False)
        script = f'''
let sheet = Application.Worksheets.Item({json.dumps(self.name, ensure_ascii=False)});
let pvt = sheet.PivotTables({key_js});
return {{ name: pvt.Name }};'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not res.get('success', True):
            raise ValueError(f"数据透视表 '{name_or_index}' 不存在或获取失败: {res.get('error', '未知错误')}")
        info = _jsa_result(res)
        if not isinstance(info, dict):
            raise ValueError(f"数据透视表 '{name_or_index}' 不存在或获取失败")
        return PivotTable(self._ctx, self.name, info.get("name", ""))

    def insert_chart_is_legality(self, rect_address: str) -> bool:
        """兼容旧调用；检查图表候选区域是否会遮挡已有图表或数据。"""
        return self.check_chart_position(rect_address)["ok"]

    def hyperlinks(self) -> list['Hyperlink']:
        """获取当前工作表的所有单元格超链接。

        Returns:
            list[Hyperlink]: 超链接列表

        Note:
            不包含形状超链接与 `=HYPERLINK()` 公式生成的链接。

        Example:
            >>> for hl in sheet.hyperlinks():
            ...     print(hl.cell_address, hl.address, hl.text)
        """
        return list_hyperlinks(self._ctx, self.name)

    def hyperlink_count(self) -> int:
        """获取当前工作表超链接数量。

        Returns:
            int: 超链接条数
        """
        return hyperlink_count(self._ctx, self.name)
