# 依赖说明（拼接执行时已在命名空间中）：
# - json, Literal, Any, Optional 等标准库来自 summary.py / _utils.py
# - _Context, _SheetMeta, _make_setattr_guard 来自 _utils.py
# - Sheet 来自 sheet.py

# ============ 枚举常量 ============

# XlPivotFieldOrientation
_ORIENTATION_MAP = {
    'hidden': 0,      # 隐藏
    'row': 1,         # 行字段
    'column': 2,      # 列字段
    'page': 3,        # 筛选字段
    'data': 4,        # 数据字段
}
_ORIENTATION_REVERSE = {v: k for k, v in _ORIENTATION_MAP.items()}

# 汇总函数
_FUNCTION_MAP = {
    'sum': -4157,       # 求和
    'count': -4112,     # 计数
    'average': -4106,   # 平均值
    'max': -4136,       # 最大值
    'min': -4139,       # 最小值
    'product': -4149,   # 乘积
    'count_nums': -4113,  # 数值计数
    'stdev': -4155,     # 标准差
    'var': -4164,       # 方差
}
_FUNCTION_REVERSE = {v: k for k, v in _FUNCTION_MAP.items()}

# 排序方向
_SORT_ORDER_MAP = {
    'ascending': 1,   # 升序
    'descending': 2,  # 降序
}

# 版式类型 (XlLayoutRowType)
_LAYOUT_MAP = {
    'compact': 0,   # 压缩形式
    'tabular': 1,   # 表格形式
    'outline': 2,   # 大纲形式
}

# 分类汇总位置
_SUBTOTAL_LOCATION_MAP = {
    'top': 1,      # 顶部
    'bottom': 2,   # 底部
}


# ============ PivotItem ============

class PivotItem:
    """数据透视表数据项，用于控制字段中单个数据项的可见性。

    Note:
        通过 `pivot_field.pivot_items()` 获取实例列表。

    Example:
        field = pivot_table.pivot_field("地区")
        for item in field.pivot_items():
            print(item.name, item.visible)
        # 只显示 "华北" 和 "华南"
        for item in field.pivot_items():
            item.visible = item.name in ["华北", "华南"]
    """

    __setattr__ = _make_setattr_guard(
        frozenset(['_ctx', '_sheet_name', '_table_name', '_field_name',
                   '_name', '_position', '_visible', 'visible']),
        ['visible']
    )

    def __init__(self, ctx: _Context, sheet_name: str, table_name: str,
                 field_name: str, name: str, position: int, visible: bool):
        self._ctx = ctx
        self._sheet_name = sheet_name
        self._table_name = table_name
        self._field_name = field_name
        self._name = name
        self._position = position
        self._visible = visible

    @property
    def name(self) -> str:
        """数据项名称"""
        return self._name

    @property
    def position(self) -> int:
        """数据项位置"""
        return self._position

    @property
    def visible(self) -> bool:
        """数据项是否可见"""
        return self._visible

    @visible.setter
    def visible(self, value: bool):
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-field", fieldName=self._field_name, updateType="set_item_visible", itemName=self._name, booleanValue=bool(value))
            self._visible = bool(value)
            return

        code = (
            f'let sheet = Application.Worksheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});\n'
            f'let pvt = sheet.PivotTables({json.dumps(self._table_name, ensure_ascii=False)});\n'
            f'pvt.PivotFields({json.dumps(self._field_name, ensure_ascii=False)})'
            f'.PivotItems({json.dumps(self._name, ensure_ascii=False)})'
            f'.Visible = {str(value).lower()};\n'
            f'return "ok";'
        )
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            print(f"设置可见性失败: {res.get('error', '未知错误')}")
            return
        self._visible = value
        print(f"设置数据项 {self._field_name}.{self._name} 可见性: {value}")

    def __repr__(self) -> str:
        return f"PivotItem(name={self._name!r}, visible={self._visible})"


# ============ PivotField ============

class PivotField:
    """数据透视表字段，用于控制字段的方向、汇总函数、排序和筛选。

    Note:
        通过 `pivot_table.pivot_field(name)` 或 `pivot_table.pivot_fields()` 获取实例。

    Example:
        field = pivot_table.pivot_field("销售额")
        field.orientation = "row"
        field.position = 1
        field.auto_sort("descending", "销售额")
    """

    __setattr__ = _make_setattr_guard(
        frozenset(['_ctx', '_sheet_name', '_table_name', '_name',
                   '_orientation', '_position', '_function', '_caption',
                   '_source_name', '_number_format',
                   'orientation', 'position', 'function', 'caption', 'number_format']),
        ['orientation', 'position', 'function', 'caption', 'number_format']
    )

    def __init__(self, ctx: _Context, sheet_name: str, table_name: str,
                 name: str, orientation: int = 0, position: int = 0,
                 function: int = 0, caption: str = '', source_name: str = '',
                 number_format: str = ''):
        self._ctx = ctx
        self._sheet_name = sheet_name
        self._table_name = table_name
        self._name = name
        self._orientation = orientation
        self._position = position
        self._function = function
        self._caption = caption
        self._source_name = source_name
        self._number_format = number_format

    def _field_js_ref(self) -> str:
        """生成访问当前字段的 JSA 代码片段"""
        return (
            f'Application.Worksheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)})'
            f'.PivotTables({json.dumps(self._table_name, ensure_ascii=False)})'
            f'.PivotFields({json.dumps(self._name, ensure_ascii=False)})'
        )

    @property
    def name(self) -> str:
        """字段名称"""
        return self._name

    @property
    def source_name(self) -> str:
        """原始数据源中的字段名称"""
        return self._source_name

    @property
    def orientation(self) -> str:
        """字段方向: 'hidden', 'row', 'column', 'page', 'data'"""
        return _ORIENTATION_REVERSE.get(self._orientation, 'hidden')

    @orientation.setter
    def orientation(self, value: str):
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "set_orientation", value)

        if value not in _ORIENTATION_MAP:
            raise ValueError(
                f"不支持的字段方向: {value}，"
                f"支持的方向: {', '.join(_ORIENTATION_MAP.keys())}"
            )
        xl_value = _ORIENTATION_MAP[value]
        code = f'{self._field_js_ref()}.Orientation = {xl_value};'
        self._ctx.queue_script(
            code,
            log_message=f"设置字段 {self._name} 方向: {value}"
        )
        self._orientation = xl_value

    @property
    def position(self) -> int:
        """字段在行/列中的位置"""
        return self._position

    @position.setter
    def position(self, value: int):
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "set_position", value)

        if value < 1:
            raise ValueError(f"位置必须大于 0，当前值: {value}")
        code = f'{self._field_js_ref()}.Position = {value};'
        self._ctx.queue_script(
            code,
            log_message=f"设置字段 {self._name} 位置: {value}"
        )
        self._position = value

    @property
    def function(self) -> str:
        """汇总函数: 'sum'(求和), 'count'(计数), 'average'(平均), 'max'(最大), 'min'(最小), 'product'(乘积), 'count_nums'(数值计数), 'stdev'(标准差), 'var'(方差)"""
        return _FUNCTION_REVERSE.get(self._function, 'sum')

    @function.setter
    def function(self, value: str):
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "set_function", value)

        if value not in _FUNCTION_MAP:
            raise ValueError(
                f"不支持的汇总函数: {value}，"
                f"支持的函数: {', '.join(_FUNCTION_MAP.keys())}"
            )
        xl_value = _FUNCTION_MAP[value]
        # WPS 会在修改 Function 后自动重命名数据字段（如 "销售额求和" → "平均值项:销售额"），
        # 所以用同一段脚本先修改再读回新名称，确保后续操作用的是正确的字段引用。
        code = (
            f'let f = {self._field_js_ref()};\n'
            f'f.Function = {xl_value};\n'
            f'return {{ name: f.Name, caption: f.Caption }};'
        )
        res = self._ctx.evaluate_script_v2(code)
        if not res.get('success', True):
            print(f"设置汇总函数失败: {res.get('error', '未知错误')}")
            return
        info = _jsa_result(res)
        self._function = xl_value
        old_name = self._name
        if isinstance(info, dict):
            self._name = info.get("name", self._name)
            self._caption = info.get("caption", self._caption)
        print(f"设置字段 {old_name} 汇总函数: {value}")

    @property
    def caption(self) -> str:
        """字段标题"""
        return self._caption

    @caption.setter
    def caption(self, value: str):
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "set_caption", value)

        code = f'{self._field_js_ref()}.Caption = {json.dumps(value, ensure_ascii=False)}; return "ok";'
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            print(f"设置标题失败: {res.get('error', '未知错误')}")
            return
        self._caption = value
        print(f"设置字段 {self._name} 标题: {value}")

    @property
    def number_format(self) -> str:
        """数字格式代码"""
        return self._number_format

    @number_format.setter
    def number_format(self, value: str):
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "set_number_format", value)

        code = f'{self._field_js_ref()}.NumberFormat = {json.dumps(value, ensure_ascii=False)};'
        self._ctx.queue_script(
            code,
            log_message=f"设置字段 {self._name} 数字格式: {value}"
        )
        self._number_format = value

    def auto_sort(self, order: str, field_name: str) -> None:
        """设置字段排序（同步执行，确保排序立即生效）

        Args:
            order: 排序方式，'ascending'(升序) 或 'descending'(降序)
            field_name: 排序依据的字段名称

        Example:
            >>> field.auto_sort("descending", "销售额")
        """
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "auto_sort", order=order, sortFieldName=field_name)

        if order not in _SORT_ORDER_MAP:
            raise ValueError(
                f"不支持的排序方式: {order}，"
                f"支持的方式: {', '.join(_SORT_ORDER_MAP.keys())}"
            )
        xl_order = _SORT_ORDER_MAP[order]
        code = f'{self._field_js_ref()}.AutoSort({xl_order}, {json.dumps(field_name, ensure_ascii=False)}); return "ok";'
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            print(f"排序失败: {res.get('error', '未知错误')}")
            return
        print(f"设置字段 {self._name} 排序: {order} by {field_name}")

    def clear_all_filters(self) -> None:
        """清除该字段的所有筛选"""
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "clear_all_filters")

        code = f'{self._field_js_ref()}.ClearAllFilters();'
        self._ctx.queue_script(
            code,
            log_message=f"清除字段 {self._name} 所有筛选"
        )

    def clear_label_filters(self) -> None:
        """清除该字段的标签筛选"""
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "clear_label_filters")

        code = f'{self._field_js_ref()}.ClearLabelFilters();'
        self._ctx.queue_script(
            code,
            log_message=f"清除字段 {self._name} 标签筛选"
        )

    def clear_value_filters(self) -> None:
        """清除该字段的值筛选"""
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "clear_value_filters")

        code = f'{self._field_js_ref()}.ClearValueFilters();'
        self._ctx.queue_script(
            code,
            log_message=f"清除字段 {self._name} 值筛选"
        )

    def delete(self) -> None:
        """将字段从当前透视布局移除，源字段仍可能保留在 pivot_fields() 中。

        已隐藏的字段无需再次移除；不删除源数据列或透视缓存字段。
        """
        if _sheet_tool_fn is not None:
            return _pivot_field_update(self, "delete")

        if _ORIENTATION_REVERSE.get(self._orientation) == 'data':
            code = f'{self._field_js_ref()}.Orientation = {_ORIENTATION_MAP["hidden"]}; return "ok";'
        else:
            code = f'{self._field_js_ref()}.Delete(); return "ok";'
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            print(f"删除字段失败: {res.get('error', '未知错误')}")
            return
        self._orientation = _ORIENTATION_MAP['hidden']
        print(f"删除字段 {self._name}")

    def pivot_items(self) -> list['PivotItem']:
        """获取该字段的所有数据项

        Returns:
            list[PivotItem]: 数据项列表
        """
        if _sheet_tool_fn is not None:
            result = _pivot_call(self, "get-pivot-tables", fieldName=self._source_name or self._name)
            items = result.get("items")
            if not isinstance(items, list):
                raise RuntimeError("透视字段工具返回缺少 items 列表")
            return [PivotItem(self._ctx, self._sheet_name, self._table_name, self._source_name or self._name, item["name"], item.get("position", 0), item.get("visible", True)) for item in items]

        script = f'''
let field = {self._field_js_ref()};
let items = [];
for (let i = 1; i <= field.PivotItems().Count; i++) {{
    let item = field.PivotItems(i);
    items.push({{
        name: item.Name,
        visible: item.Visible,
        position: item.Position
    }});
}}
return {{ items: items }};'''
        res = self._ctx.evaluate_script_v2(script.strip(), read_only=True)
        if not res.get('success', True):
            print(f"获取字段 {self._name} 数据项失败: {res.get('error', '未知错误')}")
            return []
        info = _jsa_result(res)
        if not isinstance(info, dict):
            return []
        items_data = info.get("items", [])
        return [
            PivotItem(
                ctx=self._ctx,
                sheet_name=self._sheet_name,
                table_name=self._table_name,
                field_name=self._name,
                name=item.get("name", ""),
                position=item.get("position", 0),
                visible=item.get("visible", True),
            )
            for item in items_data
            if isinstance(item, dict)
        ]

    def __repr__(self) -> str:
        return (
            f"PivotField(name={self._name!r}, "
            f"orientation={self.orientation!r}, position={self._position})"
        )


# ============ PivotTable ============

class PivotTable:
    """数据透视表对象，用于管理透视表的字段布局、刷新、样式和删除。

    Note:
        通过 `sheet.pivot_table_wizard()` 创建，或通过 `sheet.pivot_table(name)` 获取实例。

    Example:
        # 创建透视表
        pvt = sheet.pivot_table_wizard("A1:E100", table_destination="G1", table_name="销售分析")
        # 配置字段
        pvt.pivot_field("产品").orientation = "row"
        pvt.pivot_field("地区").orientation = "column"
        pvt.add_data_field("金额", caption="金额求和", function="sum")
        # 刷新
        pvt.refresh()

    Raises:
        ValueError: 参数无效
        Exception: API 请求执行错误
    """

    __setattr__ = _make_setattr_guard(
        frozenset(['_ctx', '_sheet_name', '_table_name', 'source_data']),
        ['source_data']
    )

    def __init__(self, ctx: _Context, sheet_name: str, table_name: str):
        self._ctx = ctx
        self._sheet_name = sheet_name
        self._table_name = table_name

    def _table_js_ref(self) -> str:
        """生成访问当前透视表的 JSA 代码片段"""
        return (
            f'Application.Worksheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)})'
            f'.PivotTables({json.dumps(self._table_name, ensure_ascii=False)})'
        )

    # ---------- 只读属性 ----------

    @property
    def name(self) -> str:
        """透视表名称"""
        return self._table_name

    def _get_property(self, prop_name: str) -> Any:
        """通用属性读取"""
        if _sheet_tool_fn is not None:
            key = {"SourceData":"sourceData", "RowGrand":"rowGrand", "ColumnGrand":"columnGrand"}[prop_name]
            return _pivot_metadata(self)[key]

        script = f'return {self._table_js_ref()}.{prop_name};'
        res = self._ctx.evaluate_script_v2(script, read_only=True)
        if not res.get('success', True):
            print(f"获取透视表属性 {prop_name} 失败: {res.get('error', '未知错误')}")
            return None
        return _jsa_result(res)

    @property
    def source_data(self) -> str:
        """数据源引用，A1 格式，如 'Sheet1!A1:B14'"""
        raw = self._get_property("SourceData") or ""
        return _r1c1_to_a1(raw) if raw else ""

    @source_data.setter
    def source_data(self, value: str):
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_source_data", value=value)
            return

        ref = self._table_js_ref()
        code = (
            f'{ref}.SourceData = {json.dumps(value, ensure_ascii=False)};\n'
            f'{ref}.RefreshTable();\n'
            f'return "ok";'
        )
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            raise Exception(f"设置数据源失败: {res.get('error', '未知错误')}")
        print(f"透视表 {self._table_name} 数据源已更新为: {value}")

    @property
    def location(self) -> str:
        """透视表左上角单元格地址"""
        if _sheet_tool_fn is not None:
            return _pivot_metadata(self)["location"]

        script = f'return {self._table_js_ref()}.TableRange2.Cells(1, 1).Address();'
        res = self._ctx.evaluate_script_v2(script, read_only=True)
        if not res.get('success', True):
            print(f"获取透视表位置失败: {res.get('error', '未知错误')}")
            return ""
        return _jsa_result(res) or ""

    @property
    def row_grand(self) -> bool:
        """是否显示行总计"""
        val = self._get_property("RowGrand")
        return bool(val) if val is not None else True

    @property
    def column_grand(self) -> bool:
        """是否显示列总计"""
        val = self._get_property("ColumnGrand")
        return bool(val) if val is not None else True

    @property
    def table_range(self) -> str:
        """透视表完整区域地址（含页字段）"""
        if _sheet_tool_fn is not None:
            return _pivot_metadata(self)["tableRange"]

        script = f'return {self._table_js_ref()}.TableRange2.Address();'
        res = self._ctx.evaluate_script_v2(script, read_only=True)
        if not res.get('success', True):
            print(f"获取透视表区域失败: {res.get('error', '未知错误')}")
            return ""
        result = _jsa_result(res)
        return result if isinstance(result, str) else ""

    # ---------- 字段访问 ----------

    def _get_fields_by_category(self, method: str) -> list['PivotField']:
        """获取指定类别的字段列表"""
        if _sheet_tool_fn is not None:
            return _pivot_fields(self, method)

        script = f'''
let pvt = {self._table_js_ref()};
let fields = [];
for (let i = 1; i <= pvt.{method}().Count; i++) {{
    let f = pvt.{method}(i);
    fields.push({{
        name: f.Name,
        orientation: f.Orientation,
        position: f.Position,
        function: f.Function,
        caption: f.Caption,
        sourceName: f.SourceName,
        numberFormat: f.NumberFormat
    }});
}}
return {{ fields: fields }};'''
        res = self._ctx.evaluate_script_v2(script.strip(), read_only=True)
        if not res.get('success', True):
            print(f"获取透视表 {method} 失败: {res.get('error', '未知错误')}")
            return []
        info = _jsa_result(res)
        if not isinstance(info, dict):
            return []
        fields = [
            PivotField(
                ctx=self._ctx,
                sheet_name=self._sheet_name,
                table_name=self._table_name,
                name=f.get("name", ""),
                orientation=f.get("orientation", 0),
                position=f.get("position", 0),
                function=f.get("function", 0),
                caption=f.get("caption", ""),
                source_name=f.get("sourceName", ""),
                number_format=f.get("numberFormat", ""),
            )
            for f in info.get("fields", [])
            if isinstance(f, dict)
        ]
        return fields

    def pivot_fields(self) -> list['PivotField']:
        """获取所有字段

        Returns:
            list[PivotField]: 所有字段列表
        """
        return self._get_fields_by_category("PivotFields")

    def pivot_field(self, name: str) -> 'PivotField':
        """按名称获取单个字段

        Args:
            name: 字段名称

        Returns:
            PivotField: 字段对象

        Raises:
            ValueError: 字段不存在
        """
        if _sheet_tool_fn is not None:
            fields = _pivot_fields(self)
            found = [f for f in fields if f.name == name]
            if not found:
                found = [f for f in fields if f.source_name == name]
            if len(found) != 1:
                raise ValueError(f"透视字段 {name!r} 不存在或名称不唯一")
            return found[0]

        script = f'''
let f = {self._table_js_ref()}.PivotFields({json.dumps(name, ensure_ascii=False)});
return {{
    name: f.Name,
    orientation: f.Orientation,
    position: f.Position,
    function: f.Function,
    caption: f.Caption,
    sourceName: f.SourceName,
    numberFormat: f.NumberFormat
}};'''
        res = self._ctx.evaluate_script_v2(script.strip(), read_only=True)
        if not res.get('success', True):
            raise ValueError(f"字段 '{name}' 不存在或获取失败: {res.get('error', '未知错误')}")
        info = _jsa_result(res)
        if not isinstance(info, dict):
            raise ValueError(f"字段 '{name}' 不存在或获取失败")
        return PivotField(
            ctx=self._ctx,
            sheet_name=self._sheet_name,
            table_name=self._table_name,
            name=info.get("name", name),
            orientation=info.get("orientation", 0),
            position=info.get("position", 0),
            function=info.get("function", 0),
            caption=info.get("caption", ""),
            source_name=info.get("sourceName", ""),
            number_format=info.get("numberFormat", ""),
        )

    def row_fields(self) -> list['PivotField']:
        """获取行字段列表（按 position 升序）"""
        fields = self._get_fields_by_category("RowFields")
        fields.sort(key=lambda f: f.position)
        return fields

    def column_fields(self) -> list['PivotField']:
        """获取列字段列表（按 position 升序）"""
        fields = self._get_fields_by_category("ColumnFields")
        fields.sort(key=lambda f: f.position)
        return fields

    def data_fields(self) -> list['PivotField']:
        """获取数据字段列表（值区域，按 position 升序）"""
        fields = self._get_fields_by_category("DataFields")
        fields.sort(key=lambda f: f.position)
        return fields

    def page_fields(self) -> list['PivotField']:
        """获取页字段列表（筛选器，按 position 升序）"""
        fields = self._get_fields_by_category("PageFields")
        fields.sort(key=lambda f: f.position)
        return fields

    # ---------- 更新操作 ----------

    def add_data_field(self, field_name: str,
                       caption: str = '',
                       function: str = 'sum') -> None:
        """添加数据字段到值区域

        Args:
            field_name: 源字段名称
            caption: 值区域显示的标题（如 "金额求和"），留空则使用默认标题
            function: 汇总函数，支持 'sum', 'count', 'average', 'max', 'min',
                      'product', 'count_nums', 'stdev', 'var'，默认 'sum'

        Example:
            >>> pvt.add_data_field("金额", caption="金额求和", function="sum")
            >>> pvt.add_data_field("数量", function="count")
        """
        if _sheet_tool_fn is not None:
            if function not in _FUNCTION_MAP:
                raise ValueError("不支持的汇总函数")
            _pivot_call(self, "update-pivot-table", updateType="add_data_field", fieldName=field_name, caption=caption, function=function)
            return

        if function not in _FUNCTION_MAP:
            raise ValueError(
                f"不支持的汇总函数: {function}，"
                f"支持的函数: {', '.join(_FUNCTION_MAP.keys())}"
            )
        xl_func = _FUNCTION_MAP[function]
        pvt_ref = self._table_js_ref()
        caption_arg = f', {json.dumps(caption, ensure_ascii=False)}' if caption else ''
        code = f'{pvt_ref}.AddDataField({pvt_ref}.PivotFields({json.dumps(field_name, ensure_ascii=False)}){caption_arg}, {xl_func}); return "ok";'
        res = self._ctx.evaluate_script_v2(code)
        if res is not None and not res.get('success', True):
            print(f"添加数据字段失败: 字段 '{field_name}' 可能不存在于数据源中，请检查数据源的列标题")
            return
        print(f"添加数据字段: {field_name} ({function})")

    def add_fields(self,
                   row_fields: list[str] | None = None,
                   column_fields: list[str] | None = None,
                   page_fields: list[str] | None = None) -> None:
        """批量添加行/列/页字段

        Args:
            row_fields: 行字段名称列表
            column_fields: 列字段名称列表
            page_fields: 页字段名称列表

        Example:
            >>> pvt.add_fields(row_fields=["产品", "地区"], column_fields=["月份"])
        """
        if _sheet_tool_fn is not None:
            args = {k:v for k,v in {"rowFields":row_fields,"columnFields":column_fields,"pageFields":page_fields}.items() if v}
            if not args:
                raise ValueError("至少提供一个行、列或页字段")
            _pivot_call(self, "update-pivot-table", updateType="add_fields", **args)
            return

        pvt_ref = self._table_js_ref()
        args = []
        if row_fields:
            arr = json.dumps(row_fields, ensure_ascii=False)
            args.append(arr)
        else:
            args.append('undefined')
        if column_fields:
            arr = json.dumps(column_fields, ensure_ascii=False)
            args.append(arr)
        else:
            args.append('undefined')
        if page_fields:
            arr = json.dumps(page_fields, ensure_ascii=False)
            args.append(arr)
        else:
            args.append('undefined')
        code = f'{pvt_ref}.AddFields({", ".join(args)});'
        self._ctx.queue_script(
            code,
            log_message=f"批量添加字段: row={row_fields}, col={column_fields}, page={page_fields}"
        )

    def refresh(self) -> None:
        """用源数据刷新透视表

        Example:
            >>> pvt.refresh()
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="refresh")
            return

        code = f'{self._table_js_ref()}.RefreshTable();'
        self._ctx.queue_script(code, log_message=f"刷新透视表: {self._table_name}")

    def clear_all_filters(self) -> None:
        """清除透视表的所有筛选

        Example:
            >>> pvt.clear_all_filters()
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="clear_all_filters")
            return

        code = f'{self._table_js_ref()}.ClearAllFilters();'
        self._ctx.queue_script(
            code,
            log_message=f"清除透视表 {self._table_name} 所有筛选"
        )

    # ---------- 样式设置 ----------

    def set_table_style(self, style_name: str) -> None:
        """设置透视表样式

        Args:
            style_name: 样式名称，格式 "PivotStyle{类别}{编号}"
                类别: Light(浅色) / Medium(中等) / Dark(深色)，各 28 种
                编号: 1-28，每 7 个一组循环配色：
                    1,8,15,22=黑  2,9,16,23=蓝  3,10,17,24=橙
                    4,11,18,25=灰  5,12,19,26=黄  6,13,20,27=浅蓝  7,14,21,28=绿
                编号段决定视觉特征（以 Medium 为例）：
                    1-7: 填充表头 + 条纹行 + 底部边框
                    8-14: 填充表头 + 条纹行 + 汇总行边框
                    15-21: 填充表头 + 条纹行 + 外边框
                    22-28: 填充表头 + 填充表尾 + 条纹行
                推荐: PivotStyleLight16

        Example:
            >>> pvt.set_table_style("PivotStyleLight16")
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_table_style", value=style_name)
            return

        code = f'{self._table_js_ref()}.TableStyle2 = {json.dumps(style_name, ensure_ascii=False)};'
        self._ctx.queue_script(
            code,
            log_message=f"设置透视表样式: {style_name}"
        )

    def row_axis_layout(self, layout: str) -> None:
        """设置行区域版式

        Args:
            layout: 版式类型，'compact'(压缩形式) / 'tabular'(表格形式) / 'outline'(大纲形式)

        Example:
            >>> pvt.row_axis_layout("tabular")
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="row_axis_layout", value=layout)
            return

        if layout not in _LAYOUT_MAP:
            raise ValueError(
                f"不支持的版式类型: {layout}，"
                f"支持的类型: {', '.join(_LAYOUT_MAP.keys())}"
            )
        xl_layout = _LAYOUT_MAP[layout]
        code = f'{self._table_js_ref()}.RowAxisLayout({xl_layout});'
        self._ctx.queue_script(
            code,
            log_message=f"设置透视表版式: {layout}"
        )

    def subtotal_location(self, location: str) -> None:
        """设置分类汇总位置

        Args:
            location: 位置，'top'(顶部) 或 'bottom'(底部)

        Example:
            >>> pvt.subtotal_location("top")
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="subtotal_location", value=location)
            return

        if location not in _SUBTOTAL_LOCATION_MAP:
            raise ValueError(
                f"不支持的汇总位置: {location}，"
                f"支持的位置: {', '.join(_SUBTOTAL_LOCATION_MAP.keys())}"
            )
        xl_loc = _SUBTOTAL_LOCATION_MAP[location]
        code = f'{self._table_js_ref()}.SubtotalLocation({xl_loc});'
        self._ctx.queue_script(
            code,
            log_message=f"设置分类汇总位置: {location}"
        )

    def set_grand_total_name(self, name: str) -> None:
        """设置总计标题文字

        Args:
            name: 总计标题文字（如 "合计"）

        Example:
            >>> pvt.set_grand_total_name("合计")
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_grand_total_name", value=name)
            return

        code = f'{self._table_js_ref()}.GrandTotalName = {json.dumps(name, ensure_ascii=False)};'
        self._ctx.queue_script(
            code,
            log_message=f"设置总计标题: {name}"
        )

    def set_merge_labels(self, merge: bool) -> None:
        """设置是否合并分组标签。

        两级行字段的 tabular 版式已验证可用；其他层级和版式应核对实际显示。

        Args:
            merge: True 合并，False 不合并

        Example:
            >>> pvt.row_axis_layout("outline")
            >>> pvt.set_merge_labels(True)
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_merge_labels", booleanValue=merge)
            return

        code = f'{self._table_js_ref()}.MergeLabels = {str(merge).lower()};'
        self._ctx.queue_script(
            code,
            log_message=f"设置合并标签: {merge}"
        )

    def set_row_grand(self, show: bool) -> None:
        """设置是否显示行总计

        Args:
            show: True 显示，False 隐藏

        Example:
            >>> pvt.set_row_grand(False)
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_row_grand", booleanValue=show)
            return

        code = f'{self._table_js_ref()}.RowGrand = {str(show).lower()};'
        self._ctx.queue_script(
            code,
            log_message=f"设置行总计显示: {show}"
        )

    def set_column_grand(self, show: bool) -> None:
        """设置是否显示列总计

        Args:
            show: True 显示，False 隐藏

        Example:
            >>> pvt.set_column_grand(False)
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="set_column_grand", booleanValue=show)
            return

        code = f'{self._table_js_ref()}.ColumnGrand = {str(show).lower()};'
        self._ctx.queue_script(
            code,
            log_message=f"设置列总计显示: {show}"
        )

    # ---------- 计算字段 ----------

    def add_calculated_field(self, name: str, formula: str) -> None:
        """添加计算字段

        Args:
            name: 计算字段名称
            formula: 公式表达式（如 "= 利润 / 销售额"）

        Example:
            >>> pvt.add_calculated_field("利润率", "= 利润 / 销售额")
        """
        if _uses_local_jsapi("pivot"):
            raise FeatureUnavailableError("本地计算字段暂不支持独立添加后再按名称引用；当前运行时仅验证在同一脚本中将 CalculatedFields().Add 返回对象直接加入数据区。未执行写入。")
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="add_calculated_field", fieldName=name, formula=formula)
            return

        code = (
            f'{self._table_js_ref()}.CalculatedFields().Add('
            f'{json.dumps(name, ensure_ascii=False)}, '
            f'{json.dumps(formula, ensure_ascii=False)});'
        )
        self._ctx.queue_script(
            code,
            log_message=f"添加计算字段: {name}"
        )

    # ---------- 删除操作 ----------

    def delete(self) -> None:
        """删除整个数据透视表（清除透视表占据的全部区域）

        Example:
            >>> pvt.delete()
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "delete-pivot-table")
            return

        code = f'{self._table_js_ref()}.TableRange2.Clear();'
        self._ctx.queue_script(
            code,
            log_message=f"删除透视表: {self._table_name}"
        )

    def clear_table(self) -> None:
        """清空透视表（移除所有字段、筛选和排序，重置为初建状态）

        Example:
            >>> pvt.clear_table()
        """
        if _sheet_tool_fn is not None:
            _pivot_call(self, "update-pivot-table", updateType="clear_table")
            return

        code = f'{self._table_js_ref()}.ClearTable();'
        self._ctx.queue_script(
            code,
            log_message=f"清空透视表: {self._table_name}"
        )

    def __repr__(self) -> str:
        return f"PivotTable(name={self._table_name!r}, sheet={self._sheet_name!r})"


def _pivot_call(obj, action: str, **params) -> dict:
    if _uses_local_jsapi("pivot"):
        if action in ("get-pivot-tables", "delete-pivot-table"):
            return _local_pivot_call(obj, action, params)
        if action == "update-pivot-table" and params.get("updateType") == "add_data_field":
            return _local_pivot_add_data_field(obj, params)
    meta = obj._ctx.get_sheet_by_name(obj._sheet_name)
    if meta is None:
        raise ValueError(f"工作表 {obj._sheet_name!r} 不存在")
    args = {"worksheet_id": meta.id, **params}
    if obj._table_name:
        args["tableName"] = obj._table_name
    return obj._ctx.execute_sheet_tool(action, args, write=action != "get-pivot-tables")


def _pivot_tables(ctx, sheet_name: str) -> list:
    result = _pivot_call(PivotTable(ctx, sheet_name, ""), "get-pivot-tables")
    tables = result.get("tables")
    if not isinstance(tables, list) or any(not isinstance(t, dict) or not t.get("name") for t in tables):
        raise RuntimeError("透视表工具返回缺少 tables 列表或名称")
    return tables


def _pivot_metadata(table) -> dict:
    matches = [item for item in _pivot_tables(table._ctx, table._sheet_name) if item["name"] == table._table_name]
    if len(matches) != 1:
        raise ValueError(f"数据透视表 {table._table_name!r} 不存在或名称不唯一")
    return matches[0]


def _pivot_fields(table, method="PivotFields") -> list:
    categories = {"RowFields": "row", "ColumnFields": "column", "DataFields": "data", "PageFields": "page"}
    args = {"category": categories[method]} if method in categories else {}
    result = _pivot_call(table, "get-pivot-tables", **args)
    fields = result.get("fields")
    if not isinstance(fields, list):
        raise RuntimeError("透视表工具返回缺少 fields 列表")
    return [PivotField(table._ctx, table._sheet_name, table._table_name,
        f["name"], f.get("orientation", 0), f.get("position", 0), f.get("function", 0),
        f.get("caption", ""), f.get("sourceName", f["name"]), f.get("numberFormat", "")) for f in fields]


def _pivot_field_snapshot(field, *, allow_missing=False):
    method = "DataFields" if field._orientation == 4 else "PivotFields"
    source = field._source_name or field._name
    matches = [item for item in _pivot_fields(field, method)
        if item.source_name == source or item.name == field._name]
    if not matches and allow_missing:
        return None
    if len(matches) != 1:
        raise RuntimeError("透视字段未能唯一读回，请重新获取字段对象")
    return matches[0]


def _pivot_field_remove(field):
    current = _pivot_field_snapshot(field)
    if current._orientation != 0:
        _pivot_call(field, "update-pivot-field", fieldName=current._source_name or current._name,
            updateType="set_orientation", value="hidden")
        current = _pivot_field_snapshot(field, allow_missing=True)
        if current is not None and current._orientation != 0:
            raise RuntimeError("移除字段后读回仍在透视布局中；请先核实，不要重复操作")
    field._orientation = 0
    field._position = current._position if current is not None else 0
    print(f"字段 {field._name} 已不在透视布局中；源字段仍可保留在 pivot_fields() 中")


def _pivot_field_update(field, kind: str, value=None, **extra):
    if _uses_local_jsapi("pivot") and not field._source_name and field._orientation in (1, 2):
        raise FeatureUnavailableError("这是自动生成的值虚拟字段，源字段名和数字格式不适用；请修改 data_fields() 中的实际数据字段。")
    if field._orientation == 4 and not _uses_local_jsapi("pivot"):
        raise FeatureUnavailableError("CLI 字段工具无法区分值区域数据字段与同源隐藏字段（包括默认名）；为避免改错对象已停止。请在 add_data_field 时指定汇总函数和标题，数字格式设置到实际结果区域。")
    if kind == "auto_sort":
        if extra.get("order") not in _SORT_ORDER_MAP:
            raise ValueError("排序方式只支持 ascending 或 descending，不支持 asc/desc 缩写")
        if field._orientation not in (1, 2):
            raise ValueError("auto_sort 应在行字段或列字段上调用，不能对隐藏源字段或值字段排序")
        if not isinstance(extra.get("sortFieldName"), str) or not extra["sortFieldName"].strip():
            raise ValueError("排序依据字段名称不能为空")
    if _uses_local_jsapi("pivot") and field._orientation == 4:
        return _local_pivot_data_update(field, kind, value, **extra)
    if kind == "delete":
        return _pivot_field_remove(field)
    if kind == "set_orientation" and value not in _ORIENTATION_MAP:
        raise ValueError("不支持的字段方向")
    if kind == "set_function" and value not in _FUNCTION_MAP:
        raise ValueError("不支持的汇总函数")
    if kind == "set_position" and (type(value) is not int or value < 1):
        raise ValueError("字段位置必须为正整数")
    args = {"fieldName": field._name if field._orientation == 4 else (field._source_name or field._name), "updateType": kind, **extra}
    if value is not None:
        args["value"] = str(value)
    _pivot_call(field, "update-pivot-field", **args)
    if kind in ("set_caption", "set_number_format", "set_function"):
        current = _pivot_field_snapshot(field)
        attr = {"set_caption": "_caption", "set_number_format": "_number_format", "set_function": "_function"}[kind]
        expected = _FUNCTION_MAP[value] if kind == "set_function" else value
        if getattr(current, attr) != expected:
            raise RuntimeError("字段属性更新后读回不一致；请先核实，不要重复操作")
        field._name = current._name
        field._caption = current._caption
        field._number_format = current._number_format
        field._function = current._function
        if current._orientation == 0:
            print(f"已更新隐藏源字段 {field._name}；不会修改值区域中独立数据字段的标题或数字格式")
        return None
    cached = {"set_orientation": ("_orientation", _ORIENTATION_MAP.get(value)),
        "set_position": ("_position", value)}
    if kind in cached:
        name, item = cached[kind]
        setattr(field, name, item)
    return None


def _validate_pivot_source(sheet, source_address):
    source_name, address = source_address.rsplit("!", 1)
    if source_name.startswith("'") and source_name.endswith("'"):
        source_name = source_name[1:-1].replace("''", "'")
    meta = sheet._ctx.get_sheet_by_name(source_name)
    if meta is None:
        raise ValueError(f"透视表源工作表不存在: {source_name}")
    row, _, col, last_col = _parse_range(address)
    if min(row, col, last_col) < 0:
        raise ValueError("透视表源区域须明确包含表头行和列范围")
    header_address = _format_address(row, row, col, last_col)
    values = Sheet(sheet._ctx, meta).range(header_address).value
    headers = values[0] if values else []
    missing = [_format_address(row, row, c, c) for c in range(col, last_col + 1)
        if c - col >= len(headers) or headers[c - col] is None or str(headers[c - col]).strip() == ""]
    if missing:
        raise ValueError(f"透视表源区域存在空表头: {source_name}!{', '.join(missing)}；请补齐表头或缩小源区域")


def _pivot_create(
    sheet, source_address, table_destination, table_name, row_grand, column_grand
):
    ctx = sheet._ctx
    ctx.flush()
    local = _uses_local_jsapi("pivot")
    checked = _uses_checked_pivot_creation()
    if checked and getattr(ctx, "_pivot_creation_pending", False):
        raise FeatureUnavailableError(
            "上次透视表创建结果尚未确认，已停止继续创建；请先核实实际状态，不要重复写入。"
        )
    if not checked and getattr(ctx, "_pivot_creation_attempted", False):
        raise FeatureUnavailableError(
            "本会话已尝试创建透视表；当前工具存在跨表覆盖风险，对象失联或删除后也不能据此安全重建，已停止再次创建。"
        )
    if not local and (
        not isinstance(table_destination, str)
        or not table_destination.rsplit("!", 1)[-1].strip()
    ):
        raise ValueError("云文档透视表必须显式指定目标单元格，例如 '目标工作表!A3'；未执行创建")
    if "!" not in source_address:
        source_address = "'" + sheet.name.replace("'", "''") + "'!" + source_address
    _validate_pivot_source(sheet, source_address)
    target = sheet._meta
    if "!" in table_destination:
        target_name, table_destination = table_destination.rsplit("!", 1)
        if target_name.startswith("'") and target_name.endswith("'"):
            target_name = target_name[1:-1].replace("''", "'")
        target = ctx.get_sheet_by_name(target_name)
        if target is None:
            raise ValueError("透视表目标工作表不存在")
    metas = ctx.get_sheets(refresh=True)
    targets = [meta for meta in metas if meta.id == target.id]
    if len(targets) != 1:
        raise FeatureUnavailableError("无法确认目标工作表，已停止创建透视表")
    target = targets[0]
    before = {}
    if checked:
        before = _pivot_creation_state(ctx, metas)
        if not local and any(item["sheet"] == target.name for item in before.values()):
            raise FeatureUnavailableError(
                "当前云文档同一工作表多透视表的字段配置仍有异常，请新建工作表放置另一张透视表。"
            )
        _local_pivot_check_destination(
            before, target.name, table_destination, table_name
        )
    else:
        for meta in metas:
            if _pivot_tables(ctx, meta.name):
                raise FeatureUnavailableError(
                    f"当前工作簿的工作表 {meta.name!r} 已有透视表；当前工具跨工作表也可能覆盖或污染已有透视表，已停止创建，不支持用分表规避。"
                )
    params = {
        "worksheet_id": target.id,
        "sourceAddress": source_address,
        "rowGrand": True if row_grand is None else bool(row_grand),
        "columnGrand": True if column_grand is None else bool(column_grand),
    }
    if table_destination:
        params["tableDestination"] = table_destination
    if table_name:
        params["tableName"] = table_name
    if checked:
        ctx._pivot_creation_pending = True
    else:
        ctx._pivot_creation_attempted = True
    try:
        result = ctx.execute_sheet_tool("create-pivot-table", params, write=True)
    finally:
        # A failed response can still leave a new sheet or pivot on the server.
        ctx.invalidate_sheets_cache()
    name = result.get("name")
    if not isinstance(name, str) or not name:
        raise RuntimeError("创建透视表后未返回实际名称，请先查询再决定是否重试")
    matches = [item for item in _pivot_tables(ctx, target.name) if item["name"] == name]
    if len(matches) != 1:
        raise RuntimeError(
            "创建透视表后未能在目标工作表唯一读回，请先核实状态，不要重复创建"
        )
    if checked:
        after = _pivot_creation_state(ctx, metas)
        if (target.name, name) in before or any(
            after.get(key) != state for key, state in before.items()
        ):
            raise RuntimeError(
                "创建后已有透视表状态发生变化；请核实实际内容，已停止继续创建，不会自动重试或回滚。"
            )
        created = after.get((target.name, name))
        if created is None:
            raise RuntimeError("创建后透视表状态无法确认；请核实，不要重复创建")
        if any(
            old["sheet"] == target.name
            and _pivot_ranges_overlap(created["tableRange"], old["tableRange"])
            for old in before.values()
        ):
            raise RuntimeError(
                "创建后的实际透视表区域与已有透视表重叠；请核实，已停止继续创建"
            )
        ctx._pivot_creation_pending = False
    print(f"创建数据透视表成功: {name}")
    return PivotTable(ctx, target.name, name)


# Function is only defined for data fields; hidden fields have no layout position.
_LOCAL_PIVOT_FIELD_READER = """
function readField(f) {
    var o = {name:f.Name, orientation:f.Orientation, caption:f.Caption};
    if (typeof o.name!=="string" || !o.name || typeof o.orientation!=="number")
        throw new Error("Pivot field identity is missing");
    var virtual = (o.orientation===1 || o.orientation===2) && p.DataFields().Count>1
        && o.name===p.DataPivotField.Name && o.orientation===p.DataPivotField.Orientation;
    o.sourceName = virtual ? "" : f.SourceName;
    o.numberFormat = virtual ? "" : f.NumberFormat;
    o.position = o.orientation===0 ? 0 : f.Position;
    o.function = o.orientation===4 ? f.Function : 0;
    return o;
}
"""


def _local_pivot_script(obj, body, *, write=False):
    code = (
        'if(typeof RuntimeOptions!=="undefined")RuntimeOptions.ThrowExceptionOnError=true;'
        "var s=Application.ActiveWorkbook.Worksheets.Item("
        + json.dumps(obj._sheet_name, ensure_ascii=False)
        + ");"
        + _LOCAL_PIVOT_FIELD_READER
        + body
    )
    response = obj._ctx.evaluate_script_v2(code, read_only=not write)
    if not isinstance(response, dict):
        raise RuntimeError("本地透视表脚本执行失败：无有效响应")
    if not response.get("success", True):
        raise RuntimeError(
            "本地透视表脚本执行失败：" + str(response.get("error", "未知错误"))
        )
    result = _jsa_result(response)
    if not isinstance(result, dict):
        raise RuntimeError("本地透视表脚本缺少有效结果；请核实状态，不要重复写入")
    return result


def _local_pivot_call(obj, action, params):
    if not obj._table_name:
        return _local_pivot_script(
            obj,
            """
var tables=[], count=s.PivotTables().Count;
if(typeof count!=="number")throw new Error("Missing pivot count");
for(var i=1;i<=count;i++){
    var p=s.PivotTables(i);
    tables.push({name:p.Name,sourceData:p.SourceData,rowGrand:p.RowGrand,
        columnGrand:p.ColumnGrand,location:p.TableRange2.Cells(1,1).Address(),
        tableRange:p.TableRange2.Address()});
}
return JSON.stringify({tables:tables,count:count});
""",
        )
    prefix = (
        "var p=s.PivotTables(" + json.dumps(obj._table_name, ensure_ascii=False) + ");"
    )
    if action == "delete-pivot-table":
        result = _local_pivot_script(
            obj,
            prefix
            + """
var before=s.PivotTables().Count;
p.TableRange2.Clear();
var count=s.PivotTables().Count;
return JSON.stringify({deleted:count===before-1});
""",
            write=True,
        )
        if result.get("deleted") is not True:
            raise RuntimeError("删除透视表后数量未减少；请先核实，不要重复删除")
        return result
    if params.get("fieldName"):
        field_name = json.dumps(params["fieldName"], ensure_ascii=False)
        return _local_pivot_script(
            obj,
            prefix
            + "var f=p.PivotFields("
            + field_name
            + ");"
            + """
var items=[],count=f.PivotItems().Count;
if(typeof count!=="number")throw new Error("Missing pivot item count");
for(var i=1;i<=count;i++){var x=f.PivotItems(i);items.push({name:x.Name,position:x.Position,visible:x.Visible});}
return JSON.stringify({items:items});
""",
        )
    method = {
        "row": "RowFields",
        "column": "ColumnFields",
        "data": "DataFields",
        "page": "PageFields",
    }.get(params.get("category"), "PivotFields")
    # Calculated fields cannot yet be reliably enumerated by this runtime.
    guard = (
        'if(p.CalculatedFields().Count>0)throw new Error("本地计算字段的完整字段查询暂不支持；不能将查询失败视为字段不存在");'
        if method == "PivotFields"
        else ""
    )
    return _local_pivot_script(
        obj,
        prefix
        + guard
        + f"""
var fields=[],count=p.{method}().Count;
if(typeof count!=="number")throw new Error("Missing pivot field count");
for(var i=1;i<=count;i++)fields.push(readField(p.{method}(i)));
"""
        + (
            "fields.sort(function(a,b){return a.position-b.position;});"
            if method != "PivotFields"
            else ""
        )
        + "return JSON.stringify({fields:fields});",
    )


def _local_pivot_data_update(field, kind, value=None, **extra):
    if kind == "set_orientation" and value not in _ORIENTATION_MAP:
        raise ValueError("不支持的字段方向")
    if kind == "set_function" and value not in _FUNCTION_MAP:
        raise ValueError("不支持的汇总函数")
    if kind == "set_position" and (type(value) is not int or value < 1):
        raise ValueError("字段位置必须为正整数")
    props = {
        "set_caption": "Caption",
        "set_number_format": "NumberFormat",
        "set_function": "Function",
        "set_position": "Position",
        "set_orientation": "Orientation",
    }
    if kind not in props and kind != "delete":
        raise FeatureUnavailableError(
            "本地数据字段仅支持标题、格式、汇总函数、位置及方向修改和移除"
        )
    expected = (
        _FUNCTION_MAP[value]
        if kind == "set_function"
        else _ORIENTATION_MAP[value]
        if kind == "set_orientation"
        else value
    )
    removing = kind == "delete" or (kind == "set_orientation" and expected == 0)
    body = (
        "var p=s.PivotTables("
        + json.dumps(field._table_name, ensure_ascii=False)
        + ");"
        "var matches=[],n=p.DataFields().Count;"
        "for(var i=1;i<=n;i++){var x=p.DataFields(i);"
        "if(x.Name==="
        + json.dumps(field._name, ensure_ascii=False)
        + " && x.SourceName==="
        + json.dumps(field._source_name or field._name, ensure_ascii=False)
        + ")matches.push(x);}"
        'if(matches.length!==1)throw new Error("数据字段无法唯一定位，请重新获取对象");'
        "var f=matches[0];"
    )
    if removing:
        body += "f.Orientation=0;return JSON.stringify({removed:p.DataFields().Count===n-1});"
    else:
        prop = props[kind]
        body += (
            "f." + prop + "=" + json.dumps(expected, ensure_ascii=False) + ";"
            "if(f."
            + prop
            + "!=="
            + json.dumps(expected, ensure_ascii=False)
            + ')throw new Error("数据字段属性写后不一致，请核实，不要重试");'
            "return JSON.stringify({field:readField(f)});"
        )
    result = _local_pivot_script(field, body, write=True)
    if removing:
        if result.get("removed") is not True:
            raise RuntimeError("数据字段移除后读回不一致；请核实，不要重试")
        field._orientation, field._position = 0, 0
        return
    info = result.get("field")
    if not isinstance(info, dict) or not info.get("name"):
        raise RuntimeError("修改后缺少数据字段，请重新查询，不要重复写入")
    for attr, key in [
        ("_name", "name"),
        ("_caption", "caption"),
        ("_number_format", "numberFormat"),
        ("_function", "function"),
        ("_orientation", "orientation"),
        ("_position", "position"),
    ]:
        setattr(field, attr, info[key])


def _local_pivot_add_data_field(table, params):
    function = _FUNCTION_MAP[params["function"]]
    body = (
        "var p=s.PivotTables("
        + json.dumps(table._table_name, ensure_ascii=False)
        + ");"
        "var count=p.DataFields().Count;var f=p.AddDataField(p.PivotFields("
        + json.dumps(params["fieldName"], ensure_ascii=False)
        + "),"
        + (
            json.dumps(params["caption"], ensure_ascii=False)
            if params.get("caption")
            else "undefined"
        )
        + ","
        + str(function)
        + ");"
        "if(p.DataFields().Count!==count+1 || f.Function!=="
        + str(function)
        + ')throw new Error("添加数据字段后读回不一致，请核实，不要重试");'
        "return JSON.stringify({field:readField(f)});"
    )
    return _local_pivot_script(table, body, write=True)


def _pivot_ranges_overlap(left, right):
    r1, r2, c1, c2 = _parse_range(left)
    y1, y2, x1, x2 = _parse_range(right)
    if min(r1, r2, c1, c2, y1, y2, x1, x2) < 0:
        raise RuntimeError("无法确认透视表区域边界，已停止创建")
    return r1 <= y2 and y1 <= r2 and c1 <= x2 and x1 <= c2


def _local_pivot_check_destination(before, sheet_name, destination, table_name):
    if table_name and any(
        name.casefold() == table_name.casefold() for _, name in before
    ):
        raise ValueError("透视表名称已存在，请使用不同名称")
    existing = [item for item in before.values() if item["sheet"] == sheet_name]
    if existing and not destination:
        raise ValueError("目标工作表已有透视表，请明确指定新的目标单元格")
    if destination:
        r1, r2, c1, c2 = _parse_range(destination)
        if min(r1, r2, c1, c2) < 0 or r1 != r2 or c1 != c2:
            raise ValueError("透视表目标位置必须是单个单元格")
        if any(
            _pivot_ranges_overlap(destination, item["tableRange"]) for item in existing
        ):
            raise ValueError("透视表目标单元格位于已有透视表区域内，已停止创建")


def _local_pivot_creation_state(ctx, metas):
    if not metas:
        raise RuntimeError("无法读取工作表，已停止创建透视表")
    names = json.dumps([meta.name for meta in metas], ensure_ascii=False)
    result = _local_pivot_script(
        PivotTable(ctx, metas[0].name, ""),
        "var names=" + names + ";var tables=[];"
        "for(var i=0;i<names.length;i++){var sheet=Application.ActiveWorkbook.Worksheets.Item(names[i]);"
        'var count=sheet.PivotTables().Count;if(typeof count!=="number")throw new Error("Missing pivot count");'
        "for(var j=1;j<=count;j++){var p=sheet.PivotTables(j);var fields=[];"
        "for(var k=1;k<=p.DataFields().Count;k++)fields.push(readField(p.DataFields(k)));"
        "tables.push({sheet:names[i],name:p.Name,sourceData:p.SourceData,tableRange:p.TableRange2.Address(),"
        "values:p.TableRange2.Value2,dataFields:fields});}}return JSON.stringify({tables:tables});",
    )
    tables = result.get("tables")
    if not isinstance(tables, list):
        raise RuntimeError("无法确认已有透视表状态，已停止创建")
    state = {}
    for item in tables:
        if not isinstance(item, dict) or not all(
            key in item
            for key in (
                "sheet",
                "name",
                "sourceData",
                "tableRange",
                "values",
                "dataFields",
            )
        ):
            raise RuntimeError("已有透视表状态缺少字段，已停止创建")
        key = (item["sheet"], item["name"])
        if key in state:
            raise RuntimeError("已有透视表身份不唯一，已停止创建")
        state[key] = item
    return state


def _uses_checked_pivot_creation():
    return (
        _uses_local_jsapi("pivot")
        or getattr(_client, "supports_multiple_pivots", False) is True
    )


def _pivot_creation_state(ctx, metas):
    if _uses_local_jsapi("pivot"):
        return _local_pivot_creation_state(ctx, metas)
    return _tool_pivot_creation_state(ctx, metas)


def _tool_pivot_creation_state(ctx, metas):
    if not metas:
        raise RuntimeError("无法读取工作表，已停止创建透视表")
    state = {}
    for meta in metas:
        for item in _pivot_tables(ctx, meta.name):
            if not all(key in item for key in ("name", "sourceData", "tableRange")):
                raise RuntimeError("已有透视表元信息缺少字段，已停止创建")
            table = PivotTable(ctx, meta.name, item["name"])
            fields = _pivot_fields(table, "DataFields")
            key = (meta.name, item["name"])
            if key in state:
                raise RuntimeError("已有透视表身份不唯一，已停止创建")
            state[key] = {
                "sheet": meta.name,
                "name": item["name"],
                "sourceData": item["sourceData"],
                "tableRange": item["tableRange"],
                "values": Sheet(ctx, meta).range(item["tableRange"]).value,
                "dataFields": [
                    {
                        "name": f.name,
                        "sourceName": f.source_name,
                        "orientation": f._orientation,
                        "function": f._function,
                        "caption": f.caption,
                        "numberFormat": f.number_format,
                    }
                    for f in fields
                ],
            }
    return state
