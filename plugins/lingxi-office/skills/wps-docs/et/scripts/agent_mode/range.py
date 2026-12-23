# 依赖说明（拼接执行时已在命名空间中）：
# - json, Literal, Any 等标准库来自 summary.py / _utils.py
# - _Context, _make_setattr_guard, ... 来自 _utils.py
# - Format 来自 formatting.py
# - ServerAPISheetDataSource, SummaryBuilder, format_range_address 来自 summary.py

# ============ Range ============

class Range:
    """单元格区域操作，用于读写数据和公式、设置字体/边框/填充等样式、合并单元格、添加条件格式。
    
    Note:
        通过 `sheet.range(addr)` 获取实例，addr 支持以下格式：
        - 单个单元格: "A1"
        - 区域: "A1:B10"
        - 整列: "A:A" 或 "A:C"
        - 整行: "1:1" 或 "1:10"

    Raises:
        Exception: 设置失败时抛出异常
    
    Example:
        # 获取区域并查看数据摘要
        rng = sheet.range("A1:D10")
        print(rng)  # 打印数据摘要
        
        # 读取数据
        data = rng.value  # 返回二维数组
        typed = rng.typed_value  # 返回二维数组：每格包含 value+type
        
        # 写入数据
        sheet.range("A1").value = "Hello"  # 单个值
        sheet.range("A1:B1").value = [["Name", "Age"]]  # 逐行写入
        sheet.range("C1:C2").value = [["Dept"], ["Tech"]]  # 逐列写入
        
        # 设置样式
        rng.format.font.bold = True
        rng.format.fill.color = '#203864'  # 示例主题色，可按文档内容选择其他颜色
        rng.format.h_align = 'center'
        
    """

    __setattr__ = _make_setattr_guard(
        frozenset(['_ctx', '_sheet_id', '_sheet_name', '_row_from', '_row_to',
                   '_col_from', '_col_to', '_range_kind', '_format', '_values',
                   'value', 'formula']),
        ['_values', 'value', 'formula']
    )

    def __init__(self, ctx: _Context, sheet_id: int, sheet_name: str,
                 row_from: int, row_to: int, col_from: int, col_to: int,
                 range_kind: Literal['cells', 'rows', 'columns'] = 'cells'):
        self._ctx = ctx
        self._sheet_id = sheet_id
        self._sheet_name = sheet_name
        self._row_from = row_from
        self._row_to = row_to
        self._col_from = col_from
        self._col_to = col_to
        self._range_kind = range_kind
        self._format = Format(self)

    @property
    def address(self) -> str:
        """区域地址，如 'A1:B10'。可用于日志输出或传递给其他方法。"""
        return _format_address(self._row_from, self._row_to, self._col_from, self._col_to)

    @property
    def row_from(self) -> int:
        """起始行号（1-based），可用于构建公式引用。"""
        return self._row_from + 1

    @property
    def row_to(self) -> int:
        """结束行号（1-based），可用于构建公式引用。"""
        return self._row_to + 1

    @property
    def col_from(self) -> int:
        """起始列号（1-based，1=A, 2=B），可用于构建公式引用。"""
        return self._col_from + 1

    @property
    def col_to(self) -> int:
        """结束列号（1-based），可用于构建公式引用。"""
        return self._col_to + 1

    @property
    def col_from_letter(self) -> str:
        """起始列字母（如 'A'），可用于构建公式引用。"""
        return _decimal_to_base26(self._col_from + 1)

    @property
    def col_to_letter(self) -> str:
        """结束列字母（如 'C'），可用于构建公式引用。"""
        return _decimal_to_base26(self._col_to + 1)

    @property
    def rows_count(self) -> int:
        """区域包含的行数。"""
        return self._row_to - self._row_from + 1

    @property
    def columns_count(self) -> int:
        """区域包含的列数。"""
        return self._col_to - self._col_from + 1

    @property
    def format(self) -> Format:
        """样式属性，用于设置字体、填充、边框、对齐等。"""
        return self._format

    @property
    def value(self) -> list[list]:
        """读写数据，空单元格返回''，写入时外层=行内层=列。
        
        Returns:
            list[list]: 二维数组，每个子数组代表一行。
                - 文本 → str
                - 数字 → int 或 float
                - 日期 → datetime 对象
                - 空单元格 → ''（空字符串，不是 None）
                - 错误值 → str（如 '#N/A'）
        
        写入时支持以下格式:
            - 单个值: sheet.range("A1").value = "Hello" 或 sheet.range("A1").value = 123
            - 逐行写入: sheet.range("A1:C1").value = [["姓名", "年龄", "部门"]]
            - 逐列写入: sheet.range("A1:A3").value = [["姓名"], ["张三"], ["李四"]]
        
        Important:
            **禁止使用矩形区域一次性写入多行多列数据**，必须逐行或逐列写入。
            
            错误: sheet.range("A1:C3").value = [["a","b","c"], ["d","e","f"], ["g","h","i"]]
            正确: 分多次逐行写入
                sheet.range("A1:C1").value = [["a", "b", "c"]]
                sheet.range("A2:C2").value = [["d", "e", "f"]]
                sheet.range("A3:C3").value = [["g", "h", "i"]]
        
        Note:
            1. 为兼容空值输入，写入 None（包括直接赋值或数组内的 None）时会按空字符串处理。
            2. 从表格读取的文本原样使用，禁止 upper()/lower()/strip()。
            3. **写入区域有数据时会被终止写入，需删除已有数据再重新写入，注意非用户需求不得修改用户原始数据,删除前确保选择区域正确**
        """
        return self._values

    @property
    def _values(self) -> list[list]:
        """读取区域数据，返回二维数组。同 value 属性。
        
        Returns:
            list[list]: 二维数组，数据类型见 value 属性说明。
        """
        range_data = self._ctx.read_range(
            self._sheet_id,
            self._row_from, self._row_to,
            self._col_from, self._col_to
        )
        if not isinstance(range_data, list):
            print(f"区域: {self._sheet_name}!{self.address} 数据为空")
            return []

        rows_count = self.rows_count
        cols_count = self.columns_count
        result = [['' for _ in range(cols_count)] for _ in range(rows_count)]

        for cell in range_data:
            row_idx = cell['rowFrom'] - self._row_from
            col_idx = cell['colFrom'] - self._col_from
            if 0 <= row_idx < rows_count and 0 <= col_idx < cols_count:
                result[row_idx][col_idx] = cell.get('understandableType', {}).get('value', '')

        return result
    
    @property
    def typed_value(self) -> list[list[dict]]:
        """读取区域数据，返回二维数组，并保留每个单元格的 `type` 与 `value`。
        
        Returns:
            list[list[dict]]: 二维数组（外层=行，内层=列），每个元素形如：
                - {"type": <str>, "value": <Any>}
            
            type 可能的值：
                - "double": 数值（整数或浮点数）
                - "date": 日期时间
                - "string": 文本字符串
                - "": 空单元格
        
        Notes:
            - 与 `value` 不同：`value` 只返回值本身，不保留类型信息
            - 当需要根据单元格类型做不同处理时使用（如只对日期列做格式转换，跳过文本行）

        Example:
            >>> tv = sheet.range("B2:B10").typed_value
            >>> for row in tv:
            ...     cell = row[0]
            ...     if cell['type'] == 'date':
            ...         pass  # 处理日期单元格
            ...     elif cell['type'] == 'double':
            ...         pass  # 处理数值单元格
            ...     else:
            ...         pass  # 跳过文本/空值等
        """
        return self.typed_values

    @property
    def typed_values(self) -> list[list[dict]]:
        """读取区域属性，返回二维数组，并保留每个单元格的 `type` 与 `value`。同 typed_value 属性。

        Returns:
            list[list[dict]]: 二维数组，数据类型见 typed_value 属性说明。
        """
        range_data = self._ctx.read_range(
            self._sheet_id,
            self._row_from, self._row_to,
            self._col_from, self._col_to
        )
        if not isinstance(range_data, list):
            print(f"区域: {self._sheet_name}!{self.address} 数据为空")
            return []

        rows_count = self.rows_count
        cols_count = self.columns_count
        result: list[list[dict]] = [
            [{'type': '', 'value': ''} for _ in range(cols_count)]
            for _ in range(rows_count)
        ]

        for cell in range_data:
            row_idx = cell['rowFrom'] - self._row_from
            col_idx = cell['colFrom'] - self._col_from
            if 0 <= row_idx < rows_count and 0 <= col_idx < cols_count:
                ut = cell.get('understandableType', {}) or {}
                result[row_idx][col_idx] = {
                    'type': ut.get('type', '') or '',
                    'value': ut.get('value', '') if ut.get('value', None) is not None else ''
                }

        return result

    @property
    def formula(self) -> list[list]:
        """读写公式，写入须以'='开头。

        Returns:
            list[list]: 二维数组，每个元素是公式字符串或空字符串。

        写入时支持以下格式:
            - 公式必须以 '=' 开头，如 "=SUM(A1:A10)"
            - 支持单个公式或二维数组

        Important:
            禁止公式引用目标单元格自身！写入公式会立即覆盖原值：
            错误: sheet.range("A1").formula = "=MID(A1,1,3)"  # A1原值已被覆盖
            正确: 先用 value 读取原值，Python处理后写回

            一维列表默认按行写入：['=A1','=A2'] 写入一行两列。
            按列写入需用二维列表：[['=A1'],['=A2']]

        Note:
            公式中引用的单元格地址应与用户指令一致。
            如用户说"根据B列计算"，公式应引用B列。

        Example:
            >>> sheet.range("C1").formula = "=A1+B1"
        """
        range_data = self._ctx.read_range(
            self._sheet_id,
            self._row_from, self._row_to,
            self._col_from, self._col_to
        )
        if not isinstance(range_data, list):
            print(f"区域: {self._sheet_name}!{self.address} 数据为空")
            return []

        rows_count = self.rows_count
        cols_count = self.columns_count
        result = [['' for _ in range(cols_count)] for _ in range(rows_count)]

        for cell in range_data:
            row_idx = cell['rowFrom'] - self._row_from
            col_idx = cell['colFrom'] - self._col_from
            if 0 <= row_idx < rows_count and 0 <= col_idx < cols_count:
                result[row_idx][col_idx] = cell.get('fmlaText', '')

        return result

    @formula.setter
    def formula(self, data: str | list) -> None:
        """
        写入公式

        Note:
            - 使用list写入时，注意list维度必须匹配目标范围。
            - 写入公式时，公式必须以 '=' 开头；跨sheet引用时，格式为 '2025年6月'!D:D。
            - 写入一维列表 `['=A1+B1','=A2+B2']` 时，默认按**行**写入。如需按列写入，请使用二维列表 `[['=A1+B1'],['=A2+B2']]`。
            - 禁止公式引用目标单元格自身！写入公式会立即覆盖原值，导致：
                * `=MID(A1,...)` 写入 A1 → 原值丢失，公式引用的是新值（公式结果），不是原文本
                * 正确做法：先用 `range.value` 读取原值，Python 处理后写回；或用辅助列存放公式结果
            - 当表格有保护区域且权限为 visible 时，公式写入会自动降级为值写入（通过 value.setter)
            - **写入区域已有数据时会被终止写入，需删除已有数据再重新写入，注意非用户需求不得修改用户原始数据,删除前确保选择区域正确**
        """
        # 检查是否有公式写入权限，如果没有则降级为值写入
        if not self._ctx.can_write_formula:
            self.value = data
            return

        if isinstance(data, (str, float, int, bool, dict)):
            data = [[data]]

        code = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
sheet.Activate();
'''
        formula_operations = []
        for i, row in enumerate(data):
            if not isinstance(row, list):
                row = [row]
            for j, v in enumerate(row):

                # 用 JSON 字符串字面量赋值，避免反引号模板字符串导致 ${}/` 注入
                tmpl = '''
let range{i}_{j} = sheet.Range({sheet_name_address});
range{i}_{j}.Formula2 = {cell_value};
'''
                value = _to_cell_value(v)
                address = _format_address(self._row_from + i, self._row_from + i, self._col_from + j, self._col_from + j)
                code += tmpl.format(
                    i=i,
                    j=j,
                    sheet_name_address=json.dumps(f"{address}", ensure_ascii=False),
                    cell_value=json.dumps(value, ensure_ascii=False),
                )

                # 记录公式位置信息（仅记录以 = 开头的公式）
                if str(value).strip().startswith('='):
                    formula_operations.append({
                        'rowFrom': self._row_from + i,
                        'rowTo': self._row_from + i,
                        'colFrom': self._col_from + j,
                        'colTo': self._col_from + j,
                        'formula': value,
                    })

        formula_info = None
        if formula_operations:
            formula_info = {
                'sheet_id': self._sheet_id,
                'operations': formula_operations,
            }
        self._ctx.queue_script(code.strip(), formula_info)

    @value.setter
    def value(self, data: str | list | None) -> None:
        """
        写入数据,插入图片需要通过insert_picture()方法

        Important:
            **禁止使用矩形区域一次性写入多行多列数据**，必须逐行或逐列写入:
            - 单个值: sheet.range("A1").value = "Hello"
            - 逐行写入: sheet.range("A1:C1").value = [["a", "b", "c"]]
            - 逐列写入: sheet.range("A1:A3").value = [["a"], ["b"], ["c"]]
            - 兼容空值: sheet.range("A1").value = None，等价于写入空字符串
        """
        self._values = data

    @_values.setter
    def _values(self, data: str | list | None) -> None:
        operations = []

        if data is None or isinstance(data, (str, float, int, bool, dict)):
            data = [[data]]
        if not isinstance(data, list):
            raise ValueError(f"不支持的数据类型: {type(data)}")

        # 检测是否是一维数组
        is_one_dimensional = False
        for row in data:
            if not isinstance(row, list):
                is_one_dimensional = True
                break
        if is_one_dimensional:
            # 如果 range 是单列（且不是单格），则按列写入（每个元素一行）
            # 否则按行写入（每个元素一列）
            is_single_column = self._col_from == self._col_to and self._row_to - self._row_from > 0
            if is_single_column:
                data = [[item] for item in data]
            else:
                data = [data]

        max_row = self._row_from
        max_col = self._col_from
        for i, row in enumerate(data):
            if not isinstance(row, list):
                row = [row]
            for j, v in enumerate(row):
                r = self._row_from + i
                c = self._col_from + j
                operations.append({
                    "opType": "formula",
                    "rowFrom": r, "rowTo": r,
                    "colFrom": c, "colTo": c,
                    "formula": _to_cell_value(v),
                })
                if r > max_row:
                    max_row = r
                if c > max_col:
                    max_col = c

        actual_addr = _format_address(self._row_from, max_row, self._col_from, max_col)
        range_addr = self.address
        if actual_addr != range_addr:
            exceeded = max_row > self._row_to or max_col > self._col_to
            hint = "数据超出了" if exceeded else "数据未填满"
            msg = (f"写入 {self._sheet_name}!{actual_addr} 数据成功"
                   f"（注意：{hint} range 指定范围 {range_addr}，实际写入范围为 {actual_addr}）")
        else:
            msg = f"写入 {self._sheet_name}!{actual_addr} 数据成功"
        self._ctx.buffer_write(self._sheet_id, operations, msg)

    def clear(self, contents: bool = True, formats: bool = True, comments: bool = True) -> dict:
        """清空区域内容、格式和评论。
        
        ⚠️ 警告：这是破坏性操作，会永久删除数据，无法撤销！
        
        Args:
            contents: 是否清空内容（值、公式），默认 True
            formats: 是否清空格式（字体、颜色、边框等），默认 True
            comments: 是否清空批注/备注，默认 True
        
        使用前检查:
            1. 确认区域范围正确（打印 address 属性确认）
            2. 不要对 used_range 或整列/整行调用 clear()，除非确实需要
            3. 如果只需清空部分数据，指定精确的单元格范围
            4. 只清除用户明确要求的内容，未提及的参数应设为 False
            5. 清理范围必须完整覆盖每个相交的合并区。只覆盖一部分时，返回失败及该合并区的完整地址。
               先用 print(sheet.range(...)) 预览目标及附近区域，确认完整合并地址。
               目标只覆盖其中一部分时，先确认整个合并区都在用户要求的清理范围内。
               清理后回读完整合并区，检查实际结果。
        
        Example:
            >>> # 只清格式，保留内容和批注
            >>> sheet.range("A1").clear(contents=False, formats=True, comments=False)
            >>> 
            >>> # 只清内容，保留格式和批注
            >>> sheet.range("A1:C10").clear(contents=True, formats=False, comments=False)
            >>> 
            >>> # 先预览并确认完整合并地址，再只清该合并区的内容
            >>> print(sheet.range("A1:E4"))
            >>> sheet.range("B2:D3").clear(contents=True, formats=False, comments=False)

            >>> # 清空单元格（内容+格式+批注）
            >>> sheet.range("A1:C10").clear()
        
        Returns:
            dict: 执行结果。部分覆盖合并区或检查达到上限时返回 success=False 和错误提示。
        """
        code = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
let range = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
'''
        if contents or formats or comments:
            # 只有接触范围边界的合并区可能未被完整覆盖。优先跳过明确不含合并区的边界段。
            code += '''
function checkMergeBoundaries() {
    if (range.MergeCells === false) {
        return null;
    }

    let top = range.Row;
    let left = range.Column;
    let height = range.Rows.Count;
    let width = range.Columns.Count;
    let bottom = top + height - 1;
    let right = left + width - 1;
    let remainingChecks = 128;

    function checkEdge(row, col, length, vertical) {
        if (length <= 0) {
            return null;
        }
        if (remainingChecks === 0) {
            return {mergeCheckLimit: true};
        }
        remainingChecks--;
        let cell = sheet.Cells(row, col);
        let segment = length === 1 ? cell : cell.Resize(
            vertical ? length : 1, vertical ? 1 : length);
        let merged = segment.MergeCells;
        if (merged === false) {
            return null;
        }
        // 混合范围的 MergeCells 也可能返回 undefined，继续缩小范围。
        if (length > 1) {
            let half = Math.floor(length / 2);
            return checkEdge(row, col, half, vertical) ||
                checkEdge(vertical ? row + half : row, vertical ? col : col + half,
                    length - half, vertical);
        }
        if (!merged) {
            return null;
        }
        let area = cell.MergeArea;
        if (area.Row < top || area.Column < left ||
            area.Row + area.Rows.Count - 1 > bottom ||
            area.Column + area.Columns.Count - 1 > right) {
            return {mergeConflict: area.Address()};
        }
        return null;
    }

    return checkEdge(top, left, width, false) ||
        (height > 1 && checkEdge(bottom, left, width, false)) ||
        checkEdge(top + 1, left, height - 2, true) ||
        (width > 1 && checkEdge(top + 1, right, height - 2, true));
}

let mergeIssue = checkMergeBoundaries();
if (mergeIssue) {
    return JSON.stringify(mergeIssue);
}
'''
        code += 'sheet.Activate();\n'
        if contents:
            code += 'range.ClearContents();\n'
        if formats:
            code += 'range.ClearFormats();\n'
        if comments:
            code += 'range.ClearComments();\n'
        code = code.strip()
        res = self._ctx.evaluate_script_v2(code)
        if res.get('success', True):
            result = _jsa_result(res)
            if isinstance(result, dict) and result.get('mergeConflict'):
                merged_address = result['mergeConflict'].replace('$', '')
                res = {
                    'success': False,
                    'error': f'在合并单元格{merged_address}中，clear需要完整范围{merged_address}',
                }
            elif isinstance(result, dict) and result.get('mergeCheckLimit'):
                res = {'success': False, 'error': '清理范围过大，请分块清理并完整覆盖每个合并区'}
        if not res.get('success', True):
            error_msg = res.get('error', '未知错误')
            print(f"清空区域失败: {error_msg}")
            return res
        print(f"清空区域: {self._sheet_name}!{self.address} 成功")
        return res

    def _apply_style(self, style_dict: dict) -> None:
        """内部方法：应用样式字典到缓冲区。"""
        xf = _style_to_xf(style_dict)
        self._ctx.buffer_write(self._sheet_id, [{
            "opType": "format",
            "rowFrom": self._row_from,
            "rowTo": self._row_to,
            "colFrom": self._col_from,
            "colTo": self._col_to,
            "xf": xf,
        }], f"应用样式{json.dumps(style_dict, ensure_ascii=False)}到 {self._sheet_name}!{self.address} 成功")

    def _apply_border(self, border_props: dict) -> None:
        """内部方法：应用边框到缓冲区。"""
        style_map = {'none': 0, 'thin': 1, 'dashed': 4, 'dotted': 5, 'double': 6}
        
        # 获取边框类型，默认为 'all'
        border_type = border_props.get('type', 'all')
        
        xf = {}
        
        # 如果设置了样式，应用到相应的边框
        if 'style' in border_props:
            line_style = style_map.get(border_props['style'], 1)
            if border_type in ('all', 'outer'):
                xf.update({
                    'dgLeft': line_style, 'dgRight': line_style,
                    'dgTop': line_style, 'dgBottom': line_style,
                })
            if border_type in ('all', 'inner'):
                xf.update({
                    'dgInsideVert': line_style, 'dgInsideHorz': line_style,
                })
        
        # 如果设置了颜色，应用到相应的边框
        if 'color' in border_props:
            color_obj = {'tint': 0, 'type': 2, 'value': _color_to_argb(border_props['color'])}
            if border_type in ('all', 'outer'):
                xf.update({
                    'clrLeft': color_obj, 'clrRight': color_obj,
                    'clrTop': color_obj, 'clrBottom': color_obj,
                })
            if border_type in ('all', 'inner'):
                xf.update({
                    'clrInsideVert': color_obj, 'clrInsideHorz': color_obj,
                })

        self._ctx.buffer_write(self._sheet_id, [{
            "opType": "format",
            "rowFrom": self._row_from,
            "rowTo": self._row_to,
            "colFrom": self._col_from,
            "colTo": self._col_to,
            "xf": xf,
        }], f"应用边框属性 {list(border_props.keys())} 到 {self._sheet_name}!{self.address} 成功")

    def merge(self) -> None:
        """
        合并区域内单元格。
        """
        self._ctx.buffer_write(self._sheet_id, [{
            "opType": "merge",
            "rowFrom": self._row_from,
            "rowTo": self._row_to,
            "colFrom": self._col_from,
            "colTo": self._col_to,
            "type": "MergeCenter",
        }], f"合并单元格 {self._sheet_name}!{self.address} 成功")

    def insert_rows(self, count: int = 1) -> None:
        """在指定位置插入行，原有数据向下移动。
        
        Args:
            count: 插入行数
        """
        script = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
let range = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
for (let i = 0; i < {count}; i++) {{
    range.EntireRow.Insert();
}}
'''
        res = self._ctx.evaluate_script_v2(script)
        if not res.get('success', True):
            error_msg = res.get('error', '未知错误')
            print(f"插入行失败: {error_msg}")
            return
        print(f"插入行: {self._sheet_name}!{self.address} 成功")

    def insert_columns(self, count: int = 1) -> None:
        """在指定位置插入列，原有数据向右移动。

        Args:
            count: 插入列数
        """
        script = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
let range = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
for (let i = 0; i < {count}; i++) {{
    range.EntireColumn.Insert();
}}
'''
        res = self._ctx.evaluate_script_v2(script)
        if not res.get('success', True):
            error_msg = res.get('error', '未知错误')
            print(f"插入列失败: {error_msg}")
            return
        print(f"插入列: {self._sheet_name}!{self.address} 成功")

    def auto_fit(
        self,
        fit_type: Literal['columns', 'rows', 'both', 'auto'] = 'auto',
        max_column_width: int | float | None = None,
    ) -> bool:
        """根据当前区域内容自适应列宽和/或行高。

        Args:
            fit_type: 自适应类型
                - 'auto': 自动识别（默认）。整行区域调整行高，整列区域调整列宽，
                  普通单元格区域同时调整列宽和行高
                - 'columns': 强制自适应列宽
                - 'rows': 强制自适应行高
                - 'both': 先自适应列宽，再自适应行高
            max_column_width: 可选的最大列宽（字符单位），仅适用于包含列宽调整的模式。
                信息表可传 60；数据表通常不设置上限。

        Returns:
            bool: 是否执行成功。

        Note:
            AutoFit 只使用当前区域内的内容计算合适尺寸，但列宽和行高仍是 Sheet 级
            属性：修改一列会影响该列上的其他子表，修改一行也会影响该行上的其他子表。
            本方法不会自动开启换行，也不会强制统一行高。
            调整列宽时，调用范围应同时包含非合并表头和数据行；若第一行是表头，
            不得从第二行开始调用，否则较长的表头可能被截断。合并标题应排除在范围外。

        Example:
            >>> # 整列区域，自动识别为列宽自适应
            >>> sheet.range("A:D").auto_fit()
            >>>
            >>> # 整行区域，自动识别为行高自适应
            >>> sheet.range("1:10").auto_fit()
            >>>
            >>> # 普通区域，默认同时自适应列宽和行高
            >>> sheet.range("A1:H10").auto_fit()
            >>> # 信息表：先 AutoFit 并限宽，再换行并按最终列宽自适应行高
            >>> info = sheet.range("A1:D20")
            >>> info.auto_fit('columns', max_column_width=60)
            >>> info.format.wrap_text = True
            >>> info.auto_fit('rows')
        """
        valid_fit_types = ('auto', 'columns', 'rows', 'both')
        if not isinstance(fit_type, str) or fit_type not in valid_fit_types:
            raise ValueError(
                f"fit_type 必须是 auto、columns、rows 或 both，收到: {fit_type}"
            )
        if max_column_width is not None:
            if (
                isinstance(max_column_width, bool)
                or not isinstance(max_column_width, (int, float))
                or not math.isfinite(max_column_width)
                or max_column_width <= 0
            ):
                raise ValueError("max_column_width 必须是大于 0 的有限数字")

        if fit_type == 'auto':
            fit_type = {
                'rows': 'rows',
                'columns': 'columns',
                'cells': 'both',
            }[self._range_kind]

        fit_columns = fit_type in ('columns', 'both')
        fit_rows = fit_type in ('rows', 'both')
        if max_column_width is not None and not fit_columns:
            raise ValueError("max_column_width 仅适用于 columns、both 或包含列宽调整的 auto 模式")

        max_width_js = (
            json.dumps(float(max_column_width))
            if max_column_width is not None else 'null'
        )
        script = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
sheet.Activate();
let target = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
let fitColumns = {json.dumps(fit_columns)};
let fitRows = {json.dumps(fit_rows)};
let maxColumnWidth = {max_width_js};

if (fitColumns) {{
    target.Columns.AutoFit();
    if (maxColumnWidth !== null) {{
        for (let col = {self._col_from + 1}; col <= {self._col_to + 1}; col++) {{
            if (sheet.Columns(col).ColumnWidth > maxColumnWidth) {{
                sheet.Columns(col).ColumnWidth = maxColumnWidth;
            }}
        }}
    }}
}}

if (fitRows) {{
    target.Rows.AutoFit();
}}
return "ok";
'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not isinstance(res, dict) or not res.get('success', True):
            error = res.get('error', '未知错误') if isinstance(res, dict) else str(res)
            print(f"自适应行高/列宽失败: {self._sheet_name}!{self.address}，{error}")
            return False

        fitted_label = {
            'columns': '列宽',
            'rows': '行高',
            'both': '列宽和行高',
        }[fit_type]
        print(f"自适应{fitted_label}: {self._sheet_name}!{self.address} 成功")
        return True

    def delete(self, shift: Literal['up', 'left'] = 'up') -> None:
        """删除区域(shift='up'|'left')，删多行须从大行号往小行号倒序删除。
        
        Args:
            shift: 删除后单元格移动方向。
                - 'up': 下方单元格上移（默认，用于删除行）
                - 'left': 右侧单元格左移（用于删除列）
        
        Note:
            删除多行时必须从大行号往小行号倒序删除！
            否则删除第一行后，后续行号会偏移，导致删错行。
        
        Example:
            >>> # 删除单行
            >>> sheet.range("5:5").delete(shift='up')
            >>> 
            >>> # 删除多行（必须倒序！）
            >>> rows_to_delete = [3, 5, 7, 10]
            >>> for row in sorted(rows_to_delete, reverse=True):
            ...     sheet.range(f"{row}:{row}").delete(shift='up')
        """
        shift_val = 'etShiftUp' if shift == 'up' else 'etShiftToLeft'
        
        # 构建一个通用的日志
        log_msg = f"删除 {self._sheet_name} 表区域 {self.address} 成功"

        self._ctx.queue_delete(
            self._sheet_id,
            self._row_from, self._row_to,
            self._col_from, self._col_to,
            shift_val,
            log_msg
        )
        print(f"删除区域: {self._sheet_name}!{self.address} 成功")

    def auto_fill(self, target: Union[str, 'Range']) -> Any:
        """
        用源区域的内容自动填充目标区域（常用于公式填充）,目标区域必须包含源区域。
        
        Args:
            target: 目标区域，支持字符串地址（如 "A1:A10"）或 Range 对象
        """
        # 处理 target 参数
        if isinstance(target, Range):
            target_addr = target.address
            target_range = target
        else:
            target_addr = target
            row_from, row_to, col_from, col_to = _parse_range(target_addr)
            target_range = Range(self._ctx, self._sheet_id, self._sheet_name, row_from, row_to, col_from, col_to)

        script = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
sheet.Activate();
let source_range = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
let target_range = sheet.Range({json.dumps(target_addr, ensure_ascii=False)});
source_range.AutoFill(target_range);
'''
        res = self._ctx.evaluate_script_v2(script)
        if not res.get('success', True):
            error_msg = res.get('error', '未知错误')
            print(f"自动填充失败: {error_msg}")
            return res
        # 轮询检查填充结果，最大重试5次
        max_retries = 5
        retry_count = 0
        poll_interval = 1  # 1秒间隔
        
        target_data = None
        while retry_count < max_retries:
            try:
                time.sleep(poll_interval)
                # 获取目标区域的数据
                target_data = target_range.value
                
                # 获取源区域的数据
                source_data = self.value
                
                # 检查目标区域中除去源区域后是否有新数据
                if target_data and source_data:
                    # 计算目标区域和源区域的有效数据单元格数
                    target_filled = sum(1 for row in target_data for cell in row if str(cell).strip())
                    source_filled = sum(1 for row in source_data for cell in row if str(cell).strip())
                    
                    # 如果目标区域的数据量大于源区域，说明填充成功
                    if target_filled > source_filled:
                        print(f"自动填充: {self.address} 到 {target_addr} 成功")
                        break
            except Exception as e:
                print(f"数据检测异常")
            
            retry_count += 1
        
        if retry_count >= max_retries:
            print(f"填充区域{self.address}数据为空，请检查是否符合预期")
            return res
        
        # 生成填充结果摘要
        if target_data:
            summary = self._generate_autofill_summary(target_range, target_data)
            print(f"自动填充结果摘要: {summary}")

        print(f"自动填充: {self.address} 到 {target_addr} 成功")
        return res

    def _generate_autofill_summary(self, target_range: 'Range', data: list[list]) -> str:
        """
        生成自动填充结果的摘要。
        
        包含：
        1. 填充成功提示
        2. 头尾值（防止数值错误）
        3. 公式报错信息（如果有）
        
        Args:
            target_range: 填充的目标区域
            
        Returns:
            结果摘要字符串
        """
        try:
            rows_count = len(data)
            cols_count = len(data[0]) if data else 0
            total_cells = rows_count * cols_count
            
            # 错误值列表
            error_values = ['#N/A', '#VALUE!', '#DIV/0!', '#REF!', '#NAME?', '#NUM!', '#NULL!', '#SPILL!']
            
            # 将二维数组展平为一维列表（按行优先）
            flat_data = []
            cell_addresses = []
            error_cells = []
            
            for i in range(rows_count):
                for j in range(cols_count):
                    value = data[i][j]
                    row_num = target_range.row_from + i
                    col_num = target_range.col_from + j
                    col_letter = _decimal_to_base26(col_num)
                    addr = f"{col_letter}{row_num}"
                    
                    flat_data.append(value)
                    cell_addresses.append(addr)
                    
                    # 检查是否是错误值
                    if value in error_values:
                        error_cells.append((addr, value))
            
            # 构建摘要
            summary_parts = []
            
            # 1. 基本信息
            summary_parts.append(f"填充结果 (共{total_cells}个单元格):")
            
            # 2. 头尾值（防止数值错误）
            if total_cells <= 5:
                # 少于等于5个单元格，显示全部
                value_items = [f"{addr}={val}" for addr, val in zip(cell_addresses, flat_data)]
                summary_parts.append("  值: " + ", ".join(value_items))
            else:
                # 多于5个单元格，显示前2个和后2个
                head_items = [f"{cell_addresses[i]}={flat_data[i]}" for i in range(2)]
                tail_items = [f"{cell_addresses[i]}={flat_data[i]}" for i in range(-2, 0)]
                summary_parts.append("  值: " + ", ".join(head_items) + " ... " + ", ".join(tail_items))
            
            # 3. 错误信息（如果有）
            if error_cells:
                error_count = len(error_cells)
                summary_parts.append(f"  ⚠️ 发现 {error_count} 个公式错误:")
                
                # 按错误类型分组统计
                error_types = {}
                for addr, err_val in error_cells:
                    error_types[err_val] = error_types.get(err_val, 0) + 1
                
                # 显示错误类型统计
                error_type_strs = [f"{err_type}({count}个)" for err_type, count in error_types.items()]
                summary_parts.append(f"    错误类型: {', '.join(error_type_strs)}")
                
                # 显示前3个错误位置
                error_examples = [f"{addr}={val}" for addr, val in error_cells[:3]]
                if len(error_cells) > 3:
                    error_examples.append(f"... 还有{len(error_cells)-3}个错误")
                summary_parts.append(f"    错误位置: {', '.join(error_examples)}")
            
            return "\n".join(summary_parts)
            
        except Exception as e:
            return f"填充结果摘要生成失败: {str(e)}"

    def apply_banded_rows(self, fill_color: str = '#F2F2F2',
                          start_with_fill: bool = False) -> bool:
        """为区域添加隔行底色，供单个子表的数据区超过 50 行时使用。

        使用条件格式按相对于区域首行的奇偶行着色，后续修改区域内的数据不会丢失镶边效果。

        Args:
            fill_color: 镶边行背景色。``#F2F2F2`` 仅为未指定主题时的默认兜底色，
                并非固定值。建议与表头主题成组传入。
            start_with_fill: 是否从区域第一行开始着色；默认从第二行开始。

        Returns:
            bool: 是否添加成功。

        Example:
            >>> # 藏青表头 #203864 + 色带 #EDEFF3
            >>> sheet.range("A2:H101").apply_banded_rows('#EDEFF3')
            >>> # 深灰表头 #404040 + 色带 #F0F0F0
            >>> sheet.range("A2:H101").apply_banded_rows('#F0F0F0')
            >>> # 墨绿表头 #1F6F5C + 色带 #EDF3F2
            >>> sheet.range("A2:H101").apply_banded_rows('#EDF3F2')

        Note:
            ET 生成表格时仅对超过 50 行的数据区启用；API 保持通用，不会拒绝
            用户对较短区域的显式调用。调用区域应只包含数据行，表头、标题和
            汇总行应使用各自的固定样式，不应包含在镶边区域内。重复调用会重复
            添加条件格式规则。
        """
        if not isinstance(start_with_fill, bool):
            raise ValueError("start_with_fill 必须是 bool")

        first_row = self._row_from + 1
        shaded_remainder = 0 if start_with_fill else 1
        formula = f"=MOD(ROW()-{first_row},2)={shaded_remainder}"
        return self.add_format_condition(
            "expression",
            formula1=formula,
            format_style={"interior": {"color": fill_color}},
            lastone=True,
        )

    def add_format_condition(self,
                            condition_type: Literal['cell_value', 'expression', 'top10',
                                                   'unique', 'duplicate', 'text', 'blanks', 'time_period',
                                                   'above_average', 'no_blanks', 'errors', 'no_errors'],
                            operator: Literal['between', 'not_between', 'equal', 'not_equal',
                                            'greater', 'less', 'greater_equal', 'less_equal',
                                            'string_conclude', 'string_exclude', 'string_begins_with',
                                            'string_ends_with', 'today', 'yesterday', 'last_7_days',
                                            'this_week', 'last_week', 'last_month', 'tomorrow',
                                            'next_week', 'next_month', 'this_month',
                                            'top10', 'top10_percent', 'last10', 'last10_percent',
                                            'above_average', 'below_average'] | None = None,
                            formula1: str | None = None,
                            formula2: str | None = None,
                            format_style: dict | None = None,
                            rank: str | None = None,
                            lastone: bool = False) -> bool:
        """添加条件格式，参数的必填与依赖关系说明如下——请严格按要求传参，否则会抛出 ValueError。

        Note:
            **参数逻辑依赖关系说明（必填参数/可选参数/忽略参数规则）**:
            **1. 数值与逻辑判断 (需 `operator` + `formula1`)**

            * **`condition_type="cell_value"`**
                * **必填**: `operator`, `formula1`
                * **可选**: `formula2` (仅当 `operator` 为 `"between"` 或 `"not_between"` 时必填)
                * **允许的 Operator**:
                    * `equal`, `not_equal` (等于/不等于)
                    * `greater`, `less`, `greater_equal`, `less_equal` (大于/小于等)
                    * `between`, `not_between` (介于/不介于)

            **2. 文本内容判断 (需 `operator` + `formula1`)**

            * **`condition_type="text"`**
                * **必填**: `operator`, `formula1` (即文本内容)
                * **允许的 Operator**:
                    * `string_conclude` (包含)
                    * `string_exclude` (不包含)
                    * `string_begins_with` (开头是)
                    * `string_ends_with` (结尾是)

            **3. 时间/日期判断 (需 `operator`)**

            * **`condition_type="time_period"`**
                * **必填**: `operator`
                * **忽略**: `formula1`, `formula2`
                * **允许的 Operator**:
                    * `today`, `yesterday`, `tomorrow`
                    * `this_week`, `last_week`, `next_week`
                    * `this_month`, `last_month`, `next_month`
                    * `last_7_days`

            **4. 排名与统计 (需 `operator` + `rank` 或仅 `operator`)**

            * **`condition_type="top10"`**
                * **必填**: `operator`, `rank` (例如 "10" 或 "5")
                * **允许的 Operator**:
                    * `top10` (前 N 个), `top10_percent` (前 N%)
                    * `last10` (后 N 个), `last10_percent` (后 N%)
            * **`condition_type="above_average"`**
                * **必填**: `operator`
                * **允许的 Operator**: `above_average` (高于平均), `below_average` (低于平均)

            **5. 状态与公式 (无需 Operator)**

            * **`condition_type="expression"`**: 自定义公式。必填 `formula1` (例如 `"=A1>5"`)。
            * **状态标记**: 以下类型**不需要** `operator`、`formula` 或 `rank`，仅需指定类型：
                * `"unique"` (唯一值), `"duplicate"` (重复值)
                * `"blanks"` (空值), `"no_blanks"` (非空值)
                * `"errors"` (错误值), `"no_errors"` (无错误值)

            #### 样式参数 (`format_style`)

            * 如果为 `None`，使用默认样式（浅红背景+深红文字）。
            * 自定义字典结构：
                ```python
                {
                    "interior": {"color": "#HEXCODE"}, # 背景色
                    "font": {
                    "color": "#HEXCODE"             # 字体色
                    "bls": True/False,             # 加粗
                    "italic": True/False,           # 斜体
                    "strikeout": True/False,        # 删除线
                    "uls": 0,                      # 下划线类型
                    "sss": 0,                      # 上下标类型
                    "themeFont": 2,                 # 字体类型
                    }    
                    
                }
                ```

            #### 优先级 (`lastone`)

            * 当工作表中存在多个条件格式规则时，优先级确定求值的顺序。
            * 默认新添加的条件格式优先级为最高，设置 `lastone` 为 `True` 则新添加的条件格式优先级为最低
        """
        type_map = {
            'cell_value': 'valueRange',
            'expression': 'expression',
            'text': 'containsValue',
            'unique': 'containsValue',
            'duplicate': 'containsValue',
            'blanks': 'containsValue',
            'no_blanks': 'containsValue',
            'errors': 'containsValue',
            'no_errors': 'containsValue',
            'time_period': 'timePeriod',
            'top10': 'rankAverage',
            'above_average': 'rankAverage',
        }

        # 运算符映射（下划线转驼峰）
        operator_map = {
            # cell_value 运算符
            'between': 'between',
            'not_between': 'notBetween',
            'equal': 'equal',
            'not_equal': 'notEqual',
            'greater': 'greater',
            'less': 'less',
            'greater_equal': 'greaterEqual',
            'less_equal': 'lessEqual',
            # text 运算符
            'string_conclude': 'stringConclude',
            'string_exclude': 'stringExclude',
            'string_begins_with': 'stringBeginsWith',
            'string_ends_with': 'stringEndsWith',
            # time_period 运算符
            'today': 'today',
            'yesterday': 'yesterday',
            'last_7_days': 'last7Days',
            'this_week': 'thisWeek',
            'last_week': 'lastWeek',
            'last_month': 'lastMonth',
            'tomorrow': 'tomorrow',
            'next_week': 'nextWeek',
            'next_month': 'nextMonth',
            'this_month': 'thisMonth',
            # rankAverage 运算符
            'top10': 'top10',
            'top10_percent': 'top10%',
            'last10': 'last10',
            'last10_percent': 'last10%',
            'above_average': 'aboveAverage',
            'below_average': 'belowAverage',
        }

        # 自动 operator 映射（对于某些 condition_type，operator 是固定的）
        auto_operator_map = {
            'unique': 'uniqueValues',
            'duplicate': 'duplicateValues',
            'blanks': 'blanksCondition',
            'no_blanks': 'noBlanksCondition',
            'errors': 'errors',
            'no_errors': 'noErrors',
        }

        # 获取 API 的 type 值
        api_type = type_map.get(condition_type)
        if not api_type:
            raise ValueError(f"不支持的条件类型: {condition_type}")

        # 构建 rule 字典
        rule = {
            "type": api_type,
            "ranges": [{
                "rowFrom": self._row_from,
                "rowTo": self._row_to,
                "colFrom": self._col_from,
                "colTo": self._col_to,
            }],
            "lastone": lastone,
        }

        # 处理 operator
        if condition_type in auto_operator_map:
            # 自动设置固定的 operator
            rule["operator"] = auto_operator_map[condition_type]
        elif condition_type == 'expression':
            # expression 类型不需要 operator 字段
            pass
        elif operator:
            # 使用用户提供的 operator
            api_operator = operator_map.get(operator)
            if not api_operator:
                raise ValueError(f"不支持的运算符: {operator}")
            rule["operator"] = api_operator
        else:
            raise ValueError(f"条件类型 '{condition_type}' 需要提供 operator 参数")

        # 处理 formula1
        if condition_type == 'top10':
            # rankAverage 类型不使用 formula1
            pass
        elif formula1 is not None:
            rule["formula1"] = formula1

        # 处理 formula2（仅 between/notBetween 需要）
        if operator in ('between', 'not_between') and formula2 is not None:
            rule["formula2"] = formula2

        # 处理 rank（仅 rankAverage 类型需要）
        if api_type == 'rankAverage':
            if rank is not None:
                rule["rank"] = rank
            elif formula1 is not None:
                # 兼容旧用法：如果用户传了 formula1，自动转为 rank
                rule["rank"] = formula1

        # 处理样式
        if format_style is None:
            # 使用默认样式：GitHub diff 风格
            format_style = {
                'interior': {'color': '#ffeef0'},  # 浅粉红背景
                'font': {'color': '#d1242f'}       # 深红字体
            }

        # 转换样式为 API 格式
        xf = {}

        if 'font' in format_style:
            font = format_style['font']
            font_xf = {}
            if 'color' in font:
                font_xf['color'] = {
                    'tint': 0,
                    'type': 2,
                    'value': _color_to_argb(font['color'])
                }
            # 新 API 已支持字体样式字段：bold/italic/strikeout/uls/sss/themeFont
            if 'bls' in font:
                font_xf['bls'] = bool(font['bls'])
            if 'italic' in font:
                font_xf['italic'] = bool(font['italic'])
            if 'strikeout' in font:
                font_xf['strikeout'] = bool(font['strikeout'])
            if 'uls' in font:
                font_xf['uls'] = int(font['uls'])
            if 'sss' in font:
                font_xf['sss'] = int(font['sss'])
            if 'themeFont' in font:
                font_xf['themeFont'] = int(font['themeFont'])
            if font_xf:
                xf['font'] = font_xf

        if 'interior' in format_style:
            interior = format_style['interior']
            xf['fill'] = {
                'type': 1,
                'back': {
                    'type': 2,
                    'value': _color_to_argb(interior['color'])
                },
                'fore': {
                    'type': 255
                }
            }

        rule["xf"] = xf

        # 执行 API 调用
        self._ctx._wait_for_rate_limit('createCFRule')
        res = self._ctx.execute({
            "command": "http.et.createCFRule",
            "param": {
                "sheetId": self._sheet_id,
                "rule": rule
            }
        })

        try:
            result = res.get('result', None)
            if result == 'ok':
                print(f"添加条件格式成功: {res}")
                return True
            else:
                error = res.get('error', '未知错误')
                print(f"添加条件格式失败: {error}")
                return False
        except Exception as e:
            print(f"添加条件格式异常: {str(e)}")
            return False

    def get_format_conditions(self) -> list[dict]:
        """获取条件格式，返回条件格式列表。如无条件格式，返回空列表。
        
        Returns:
            list[dict]: 条件格式列表
            Each dictionary contains:
                - `type`: 条件类型
                - `operator`: 运算符
                - `formula1`: 第一个公式或值
                - `formula2`: 第二个公式或值
                - `priority`: 优先级，值越小，优先级越高
                - `applies_to`: 应用范围
                - `number_format`: 数字格式
                - `rank`: 排名值
                - `percent`: 是否使用百分比
                - `top_bottom`: 前/后
                - `dupe_unique`: 唯一/重复
                - `above_below`: 高于/低于
                - `font`: 字体样式字典
                - `interior`: 填充样式字典
        """
        # Type 映射（API 格式 -> 用户友好格式）
        type_map = {
            'valueRange': 'cell_value',
            'expression': 'expression',
            'colorScale': 'color_scale',
            'dataBar': 'databar',
            'rankAverage': 'top10',
            'iconSet': 'icon_set',
            'containsValue': 'text',  # 也用于 unique, blanks, errors 等
            'timePeriod': 'time_period',
        }
        
        # Operator 映射（某些特殊 operator 需要映射为 type）
        operator_to_type_map = {
            'uniqueValues': 'unique',
            'duplicateValues': 'duplicate',
            'blanksCondition': 'blanks',
            'noBlanksCondition': 'no_blanks',
            'errors': 'errors',
            'noErrors': 'no_errors',
        }
        
        # Operator 映射
        operator_map = {
            # cell_value 运算符
            'between': 'between',
            'notBetween': 'not_between',
            'equal': 'equal',
            'notEqual': 'not_equal',
            'greater': 'greater',
            'less': 'less',
            'greaterEqual': 'greater_equal',
            'lessEqual': 'less_equal',
            # text 运算符
            'stringConclude': 'string_conclude',
            'stringExclude': 'string_exclude',
            'stringBeginsWith': 'string_begins_with',
            'stringEndsWith': 'string_ends_with',
            # time_period 运算符
            'today': 'today',
            'yesterday': 'yesterday',
            'last7Days': 'last_7_days',
            'thisWeek': 'this_week',
            'lastWeek': 'last_week',
            'lastMonth': 'last_month',
            'tomorrow': 'tomorrow',
            'nextWeek': 'next_week',
            'nextMonth': 'next_month',
            'thisMonth': 'this_month',
            # rankAverage 运算符
            'top10': 'top10',
            'top10%': 'top10_percent',
            'last10': 'last10',
            'last10%': 'last10_percent',
            'aboveAverage': 'above_average',
            'belowAverage': 'below_average',
        }
        
        self._ctx._wait_for_rate_limit('getCFRule')
        result = self._ctx.execute({
            "command": "http.et.getCFRule",
            "param": {
                "sheetId": self._sheet_id,
            }
        })
        if result['result'] != 'ok':
            return []
        
        rules = result['detail']['rules']
        if not rules:
            return []

        formatted_rules = []
        for rule in rules:
            formatted = {}
            
            # 转换 type
            raw_type = rule.get('type', '')
            raw_operator = rule.get('operator', '')
            
            # 某些 operator 实际上是 type
            if raw_operator in operator_to_type_map:
                formatted['type'] = operator_to_type_map[raw_operator]
            else:
                formatted['type'] = type_map.get(raw_type, raw_type)
            
            # operator（排除那些实际是 type 的 operator）
            if raw_operator and raw_operator not in operator_to_type_map:
                formatted['operator'] = operator_map.get(raw_operator, raw_operator)
            
            # formula1, formula2
            if rule.get('formula1'):
                formatted['formula1'] = rule['formula1']
            if rule.get('formula2'):
                formatted['formula2'] = rule['formula2']
            
            # priority
            if 'priority' in rule:
                formatted['priority'] = rule['priority']
            
            # applies_to
            if rule.get('ranges'):
                rng = rule['ranges'][0]
                formatted['applies_to'] = _format_address(
                    rng['rowFrom'], rng['rowTo'],
                    rng['colFrom'], rng['colTo']
                )
            
            # font 样式
            xf = rule.get('xf', {})
            if xf.get('font'):
                font_xf = xf['font']
                font = {}
                if font_xf.get('color') and font_xf['color'].get('rgbValue'):
                    font['color'] = font_xf['color']['rgbValue']
                if font_xf.get('bls'):
                    font['bold'] = font_xf['bls']
                if font_xf.get('italic'):
                    font['italic'] = font_xf['italic']
                if font_xf.get('strikeout'):
                    font['strikeout'] = font_xf['strikeout']
                if font_xf.get('uls'):
                    font['uls'] = font_xf['uls']
                if font_xf.get('sss'):
                    font['sss'] = font_xf['sss']
                if font_xf.get('themeFont'):
                    font['themeFont'] = font_xf['themeFont']
                if font:
                    formatted['font'] = font
            
            # interior 样式（fill）
            if xf.get('fill') and xf['fill'].get('back') and xf['fill']['back'].get('rgbValue'):
                formatted['interior'] = {'color': xf['fill']['back']['rgbValue']}
            
            # rank（用于 top10 类型）
            if rule.get('rank'):
                formatted['rank'] = rule['rank']
            
            formatted_rules.append(formatted)
        
        return formatted_rules

    def delete_format_condition(self, priority: int) -> bool:
        """根据优先级删除条件格式。

        Args:
            priority: 条件格式优先级（可通过 get_format_conditions 获取）

        Returns:
            bool: 是否删除成功
        """
        res = self._ctx.execute({
            "command": "http.et.clearCFRule",
            "param": {
                "sheetId": self._sheet_id,
                "rule": {"priority": priority}
            }
        })
        try:
            print(f"删除条件格式成功")
            return res.get('result') == 'ok'
        except Exception as e:
            print(f"删除条件格式异常: {str(e)}")
            return False

    def clear_format_conditions(self) -> bool:
        """清除所有条件格式。

        Returns:
            bool: 是否清除成功
        """
        res = self._ctx.execute({
            "command": "http.et.batchClearCFRule",
            "param": {
                "sheetId": self._sheet_id,
                "ranges": [{
                    "rowFrom": self._row_from,
                    "rowTo": self._row_to,
                    "colFrom": self._col_from,
                    "colTo": self._col_to,
                }]
            }
        })
        try:
            print(f"清除条件格式成功: {res}")
            return res.get('result') == 'ok'
        except Exception as e:
            print(f"清除条件格式异常: {str(e)}")
            return False

    def __repr__(self) -> str:
        """查看区域数据摘要 (推荐) -- `print(range_object)`
        Note:
            - **功能**: 打印区域的详细摘要，包括维度、行列数、以及带有样式/格式标记的文本预览。
            - **核心优势**: 相比 `range.value` 仅返回纯数据，`print(range)` 会返回包含**合并单元格状态**、**单元格样式标记**（如 `<STY>`）及**数字格式标记**（如 `<NUMFMT>`）的富文本摘要。
            - **使用场景**: 在“理解文档”阶段，**必须**优先使用此方式来同时检查数据内容和格式规则，避免因忽视格式（如日期显示格式、货币单位）而导致解析错误。
        """
        # 与 range.value 对齐：预览前先提交缓冲写入，避免看到旧快照。
        self._ctx.flush()
        used_range_str = format_range_address(
            self._row_from, self._col_from,
            self._row_to, self._col_to
        )
        range_data = ServerAPISheetDataSource(
            sheet_id=self._sheet_id,
            sheet_name=self._sheet_name,
            used_range_str=used_range_str,
        )
        builder = SummaryBuilder(token_budget=4096, max_rows=50)
        return builder.build_range_summary(range_data)

    def sort(
        self,
        key: str | int = 1,
        order: Literal['asc', 'desc'] = 'asc',
        key2: str | int | None = None,
        order2: Literal['asc', 'desc'] = 'asc',
        key3: str | int | None = None,
        order3: Literal['asc', 'desc'] = 'asc',
        header: bool = True,
        match_case: bool = False,
    ) -> None:
        """对区域进行原地排序，保留格式和公式。
        
        Args:
            key: 第一排序字段。可以是列号（1-based）或列字母（如 "A"）
            order: 第一字段排序方向，'asc' 升序，'desc' 降序
            key2: 第二排序字段（可选）
            order2: 第二字段排序方向
            key3: 第三排序字段（可选）
            order3: 第三字段排序方向
            header: 第一行是否为表头，默认 True
            match_case: 是否区分大小写，默认 False
        
        Note:
            - 原地排序会保留单元格格式（百分比、日期等）和公式
            - 比 DataFrame 排序更安全，不会丢失格式

        Example:
            >>> # 按 B 列降序排序（第一行是标题）
            >>> sheet.range("A1:D10").sort(key="B", order="desc", header=True)
            >>>
            >>> # 多字段排序：先按 A 列升序，再按 B 列降序
            >>> sheet.range("A1:D10").sort(key="A", order="asc", key2="B", order2="desc")
        """
        # 转换 order 参数
        order_map = {'asc': 'xlAscending', 'desc': 'xlDescending'}
        order1_val = order_map.get(order, 'xlAscending')
        order2_val = order_map.get(order2, 'xlAscending')
        order3_val = order_map.get(order3, 'xlAscending')
        
        # 转换 header 参数
        header_val = 'xlYes' if header else 'xlNo'
        
        # 转换 key 为 Range 引用（如果是数字，转为对应列的第一个单元格）
        def key_to_range(k):
            if k is None:
                return 'null'
            if isinstance(k, int):
                col_letter = _decimal_to_base26(k)
                return f'sheet.Range("{col_letter}{self._row_from + 1}")'
            else:
                # 假设是列字母
                return f'sheet.Range("{k}{self._row_from + 1}")'
        
        key1_ref = key_to_range(key)
        key2_ref = key_to_range(key2)
        key3_ref = key_to_range(key3)
        
        script = f'''
            let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
            sheet.Activate();
            let range = sheet.Range({json.dumps(self.address, ensure_ascii=False)});
            range.Sort({key1_ref}, {order1_val}, {key2_ref}, null, {order2_val}, {key3_ref}, null, {header_val}, null, {str(match_case).lower()});
        '''
        self._ctx.queue_script(script.strip(), log_message=f"排序区域: {self._sheet_name}!{self.address} 成功")

    def insert_picture(self,
                       tag:Literal['local','url'],
                       path:str,
                       target_row_from: int,
                       target_row_to: int,
                       target_col_from: int,
                       target_col_to: int):
        """插入图片到指定单元格（单元格图片只能落在单个单元格）。

        Args:
            tag: 图片来源类型
                - ``local``: 本地文件路径（自动上传后插入）
                - ``url``: http(s) 图片地址
            path: 本地路径或 URL，取决于 tag
            target_row_from: 目标行索引（从 0 开始）；若与 to 不同，仅使用 from
            target_row_to: 保留参数，单元格图片忽略跨行
            target_col_from: 目标列索引（从 0 开始）；若与 to 不同，仅使用 from
            target_col_to: 保留参数，单元格图片忽略跨列
        """
        if not path or not isinstance(path, str):
            raise ValueError("图片 path 不能为空")

        # 单元格图片要求单个单元格；跨区域会空成功，统一收拢到左上角
        row = target_row_from
        col = target_col_from
        if target_row_to != row or target_col_to != col:
            print(
                f"提示: 单元格图片只能插入单个单元格，已使用 "
                f"{self._sheet_name}!{_format_address(row, row, col, col)}"
            )

        # 统一走 tag=url + 顶层 exArgs(ksDownloadUrl)；本地先上传换成云端 url。
        if tag == "local":
            image_url = _resolve_local_image_url(path)
        elif tag == "url":
            if path.startswith(("file://", "file:")) or _looks_like_filesystem_path(path):
                raise ValueError(
                    "tag=url 不支持本地路径或 file://。"
                    "请改用 tag='local' 并传入本地文件路径"
                )
            if not path.startswith(("http://", "https://")):
                raise ValueError(f"tag=url 需要 http(s) 地址，收到: {path}")
            image_url = path
        else:
            raise ValueError(f"不支持的图片来源类型: {tag}，仅支持 'local' 或 'url'")

        cell_pic_info = {
            "width": -1,
            "height": -1,
            "tag": "url",
            "url": image_url,
        }
        ex_args = [{"type": "ksDownloadUrl", "data": {"url": image_url}}]

        # 先刷掉缓冲，再单独执行 picture（必须带顶层 exArgs，不宜与普通写入混批）
        self._ctx.flush()
        addr = _format_address(row, row, col, col)
        # 与普通写入一致：目标格已有数据/图片时中止，需先 clear 再插
        if self._ctx._has_data_in_write_area(self._sheet_id, [{
            "opType": "picture",
            "rowFrom": row,
            "rowTo": row,
            "colFrom": col,
            "colTo": col,
        }]):
            raise Exception(
                f"插入图片被终止：目标区域 {self._sheet_name}!{addr} 已存在数据或图片。"
                f"如需覆盖，请先清除该单元格再插入；非用户需求不得修改用户原始数据，删除前确保选择区域正确"
            )

        result = self._ctx.execute({
            "command": "http.et.updateRangeData",
            "param": {
                "sheetId": self._sheet_id,
                "rangeData": [{
                    "opType": "picture",
                    "rowFrom": row,
                    "rowTo": row,
                    "colFrom": col,
                    "colTo": col,
                    "cellPicInfo": cell_pic_info,
                }],
            },
            "exArgs": ex_args,
        })
        # core/execute 以 result=="ok" 为准；顶层 code 不可靠，不能当失败依据
        if not isinstance(result, dict) or result.get("result") != "ok":
            raise RuntimeError(f"插入图片失败: {result}")

        # 单元格图片落成后公式栏为 =DISPIMG(...)；用 JS 回读一次即可
        if self._verify_cell_picture(row, col):
            print(f"在 {self._sheet_name}!{addr} 插入图片成功")
            return
        print(
            f"警告: 插入后回读未确认到单元格图片（{self._sheet_name}!{addr}）。请检查该图片的可达性"
        )

    def _verify_cell_picture(self, row: int, col: int) -> bool:
        """JS 回读公式，确认是否为 DISPIMG 单元格图片。"""
        script = f'''
let sheet = Sheets.Item({json.dumps(self._sheet_name, ensure_ascii=False)});
let cell = sheet.Cells({row + 1}, {col + 1});
let formula = "";
try {{ formula = String(cell.Formula || ""); }} catch (e) {{}}
return formula;
'''
        try:
            res = self._ctx.evaluate_script_v2(script.strip())
            formula = _jsa_result(res)
            return isinstance(formula, str) and "DISPIMG" in formula.upper()
        except Exception:
            return False

    def hyperlinks(self) -> list['Hyperlink']:
        """获取当前区域内的单元格超链接。

        Returns:
            list[Hyperlink]: 超链接列表
        """
        return list_hyperlinks(self._ctx, self._sheet_name, self.address)

    def add_hyperlink(
        self,
        address: str | None = None,
        text: str | None = None,
        screen_tip: str | None = None,
        sub_address: str | None = None,
    ) -> 'Hyperlink':
        """向当前区域添加超链接。

        Args:
            address: 跳转地址（外链 URL 或 mailto: 等）；站内跳转可省略
            text: 显示文本，默认与 address 相同
            screen_tip: 鼠标悬停提示
            sub_address: 文档内子地址，如 ``Sheet2!A1``；站内跳转时单独传入即可

        Returns:
            Hyperlink: 新建的超链接对象

        Raises:
            ValueError: address 与 sub_address 均未提供

        Example:
            >>> sheet.range("A1").add_hyperlink("https://www.wps.cn", text="WPS 官网")
            >>> sheet.range("N4").add_hyperlink(sub_address="成绩表!A1", text="跳转到A1")
        """
        if not address and not sub_address:
            raise ValueError("address 与 sub_address 至少提供一个：外链用 address，站内跳转用 sub_address")
        cell_addr = self.address
        sheet_js = json.dumps(self._sheet_name, ensure_ascii=False)
        cell_js = json.dumps(cell_addr, ensure_ascii=False)
        script = f'''
let sheet = Application.Worksheets.Item({sheet_js});
let anchor = sheet.Range({cell_js});
sheet.Hyperlinks.Add(
    anchor,
    {_js_nullable(address)},
    {_js_nullable(sub_address)},
    {_js_nullable(screen_tip)},
    {_js_nullable(text)}
);
{_JS_NORM_ADDR}
let target = normAddr({cell_js});
let hls = sheet.Hyperlinks;
let info = null;
for (let i = 1; i <= hls.Count; i++) {{
    let hl = hls.Item(i);
    if (normAddr(hl.Range.Address()) === target) {{
        info = {{
            index: i,
            cell: hl.Range.Address(),
            address: hl.Address || "",
            text: hl.TextToDisplay || "",
            subAddress: hl.SubAddress || "",
            screenTip: hl.ScreenTip || ""
        }};
        break;
    }}
}}
if (!info) {{
    return JSON.stringify({{error: "添加超链接后未找到对应链接"}});
}}
return JSON.stringify(info);
'''
        res = self._ctx.evaluate_script_v2(script.strip())
        if not res.get('success', True):
            raise Exception(f"添加超链接失败: {res.get('error', '未知错误')}")
        info = _jsa_result(res)
        if isinstance(info, dict) and info.get('error'):
            raise Exception(f"添加超链接失败: {info['error']}")
        if not isinstance(info, dict):
            raise Exception("添加超链接失败: 返回数据格式异常")
        hl = _hyperlink_from_info(self._ctx, self._sheet_name, info)
        dest = address or sub_address or ""
        print(f"添加超链接成功: {self._sheet_name}!{cell_addr} -> {dest}")
        return hl

    def clear_hyperlinks(self) -> None:
        """清除当前区域内的所有超链接，并去掉蓝色下划线等超链接外观（保留单元格文字）。"""
        sheet_js = json.dumps(self._sheet_name, ensure_ascii=False)
        cell_js = json.dumps(self.address, ensure_ascii=False)
        # xlUnderlineStyleNone=-4142, xlColorIndexAutomatic=-4105
        code = f'''
let sheet = Application.Worksheets.Item({sheet_js});
let range = sheet.Range({cell_js});
range.ClearHyperlinks();
range.Font.Underline = -4142;
range.Font.ColorIndex = -4105;
'''
        self._ctx.queue_script(code.strip(), log_message=f"清除超链接: {self._sheet_name}!{self.address}")
