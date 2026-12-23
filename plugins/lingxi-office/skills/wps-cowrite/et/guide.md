# ET 操作指南

## 适用范围与初始化

由 `wps-cowrite/SKILL.md` 加载。使用活动文档上下文提供的 `link_id` 编辑已有表格。

### 执行方式

- 初始化、读写和验证都在 `python_cell_exec` 的同一持久会话中执行。没有此工具时说明限制。禁止通过 Bash、`python -c`、`python script.py` 或 subprocess 启动独立进程操作表格。
- 首次打开文档时单独执行初始化，后续代码块复用返回的 `wb`。数据修改会自动提交并尝试保存；保存失败时先核实已生效内容，不要重复执行写入。

### 初始化

```python
import os
import sys

sys.path.insert(0, os.path.join(os.environ["SKILL_PATH"], "wps-cowrite", "scripts"))
from cowrite_et import edit

wb, file_id = edit(file_id="<当前上下文的 link_id>")
```

将当前上下文的 `link_id` 原样传给 `file_id`，也接受完整的金山文档 `/l/` 链接。只有上下文明确提供真实工作表名称时才传 `active_sheet`，工作表 ID 不能当作名称。

## 编辑工作流

### 编辑已有文档

遇到本skill不支持的内容时，其他方式编辑时可能提示文件被占用，原因是表格已经在灵犀中打开，需要创建副本编辑

1. **读取与分析**。根据初始化摘要定位工作表、表头和列类型，读取任务涉及的完整区域，包括摘要省略的行。可用 `print(sheet.range("A1:D10"))` 预览。
2. **明确规则和写入位置**。核对用户描述中的全部条件、目标起点、列语义及增减方向。若数据存在未覆盖的组合，根据明确规则补全，仍有歧义时先确认。
3. **分步执行**。排序、移动、插入或删除前检查公式引用。复杂任务可在用户允许的位置添加中间列，完成后清理。
4. **格式和验证**。按用户要求及原有样式调整目标区域，按下方要求独立读回。

### 新增内容的放置位置

- 新增独立子表、汇总表或分析结果时，用户未指定位置则新建工作表，使用能说明内容的表名，不放入源工作表的空白区域。
- 用户明确指定目标工作表或区域时，按指定位置写入，并检查已有内容，避免覆盖。
- 对已有数据补充行列、公式或调整格式时，在对应源工作表的目标区域修改。

### 多文档操作

只操作上下文明确提供且用户要求处理的已有文档。先一次读完源文档所需数据并保存在 Python 变量里，再调用 `edit` 切换到目标文档。切换后使用新返回的 `wb`、工作表和区域对象。切换失败时先处理报错，避免重复操作源文档。写入后在目标文档验证。

### 写后验证

写入后在**下一次 `python_cell_exec` 调用**中独立读回目标区域，确认值、公式和必要格式，再报告成功。写入提示、进程退出码和 `used_range` 扩展不能代替读回。

可用下例核对数据和格式。
```python
print(sheet.range("A1:C10"))
```

#### 必检项

- [ ] 删除/插入行后，读取目标区域确认关键数据是否在预期位置
- [ ] 合并/复制大量数据后，打印最后几行确认数据完整，检查总行数是否与源数据一致
- [ ] 排序/筛选后，打印首行、末行和总行数，与操作前对比确认无遗漏
- [ ] **语义对应检查**：写入后抽查首行数据，确认每列的值与对应表头含义匹配
- [ ] 本次写入的数据来自外部时，确认目标子表末尾已注明可追溯的数据来源，且来源说明未被纳入数据区
- [ ] 涉及格式调整时，按“表格样式与单元格格式规范”验收。
- [ ] 主表日期保持日期类型；若使用文本日期修复图表分类轴，文本标签只存在于专用图表辅助表，并已重新检查系列数
- [ ] 用 print 输出每个结果区域的实际范围地址，供最终总结引用
- [ ] 通过 `chart_information()` 核对图表实际位置和系列数，确认没有遮挡已有数据或图表。

#### 常见陷阱

- 写计算公式使用 `range.formula`；`range.value` 中以 `=` 开头的字符串仍按文本存储。当前公式通道不支持可靠的动态数组自动溢出，可能被改写为隐式交集 `@`；需要 SEQUENCE/FILTER/SORT/UNIQUE 等溢出结果时先说明限制，不能把仅有首值当作完成。
- `used_range` 和新获取的整行/整列区域会反映已提交的数据；省略的行列维度按当前已用范围补齐。不要复用写入前取得的区域推断新的删除范围。
- 删除与排序连续执行后，独立读回完整数据行，确认排序结果及关联列保持一致。
- 透视表源区域每一列都必须有非空表头，包含公式列时也要填写该列表头。空表头会导致创建失败，调整目标位置无法解决。
- 本地文档和普通云文档支持多张透视表及确认删除后重建，可使用相同或不同数据源。创建独立透视结果时，模型应先调用 `wb.add_sheet()`，再显式传入新表的目标位置；云文档（含应用文档）必须明确指定目标单元格，空目标会在写入前拒绝；本地省略目标保留原自动选址行为，不保证新建 Sheet。本地用户要求同表时指定不重叠的位置并预留扩展空间；云文档当前一张工作表只放一张透视表。创建前校验重名及目标，创建后核对旧表的源、数据字段、区域和值；异常或状态不明时停止继续创建，不通过重新初始化绕过。应用文档保留原有首张、会话单次限制。静态残留和失联对象不会自动修复。
- 透视表刚创建时可能没有汇总内容；继续配置行、列和值字段，并独立读取结果区域。汇总函数和数据字段显示标题应在 `add_data_field` 时明确指定；已有数据字段（包括默认名称）若属性修改报能力限制，不重复重试，可对透视结果区域设置数字格式。
- 条件格式的 `priority` 是工作表级编号；从目标区域的 `get_format_conditions()` 获取实际编号，不把 `1` 当成“本区域第一条”。跨区域规则不直接删除，按用户指定区域使用 `clear_format_conditions()`。
- 图表创建及更新数据源时，未带表名的地址属于调用该方法的 Sheet；显式 `表名!区域` 则使用指定表。更新后应核对系列名和数据确实来自目标表，不只核对接口成功。
- 图表源区域包含表头并截止到实际数据末行，避免纳入末尾全空行；部分图表会因此把文本分类列误判为数据系列。单指标图需核对只有一个数值系列，分类标签未出现在系列名中；出现误判时先核对源值并缩小到有效范围，不重复创建。
- 图表目标区域重叠或现有位置无法确认时会抛错，不会创建新图。创建后必须查询数量与位置再报告成功。
- 图表创建或移动后若提示位置差异，报告实际锚点并核对显示；不要再创建一张图表，也不要直接把地址向右补一列。

| 场景         | 要点                                                               |
| ------------ | ------------------------------------------------------------------ |
| 数据清洗     | 优先使用公式：`=VALUE()` `=DATEVALUE()` `=TRIM()` `=CLEAN()`       |
| 合并单元格   | 只有左上角单元格有值，且 AutoFit 不可靠；先由非合并数据区 AutoFit 确定列宽，再估算并手动设置行高 |
| 破坏性操作   | 删除行/列、清空数据前，先告知用户影响范围，确认后再执行            |
| 关联行删除   | 先遍历标记所有待删除行号，再统一倒序删除                           |
| 排序         | 使用 `range.sort()` 原地排序，保留格式和公式                       |
| 空值与默认值 | 数值列用 0，文本列用空字符串；混用会导致公式出错                   |
| 百分比精度   | 公式中保留完整精度（如 `=B2/C2`），显示精度由 `number_format` 控制 |

## 数据与公式规范

- 写回计算结果时必须使用可随源数据重算的表格公式，如 `=SUM(B2:B9)`。公式无法实现的复杂算法、一次性分析、大规模数据处理和固定文本可用 Python 生成。纯读取或解释直接回答。
- 用户文字描述与公式或代码示例冲突时，以文字描述为准。
- 按单行或单列批量写入，连续公式也可用 `auto_fill`。写法见“数据读写”。

### 结构化引用

写聚合公式前先用 `sheet.list_objects()` 确认是否有超级表。有表时按实际表名和字段名使用 `TableName[Column]`，聚合公式必须放在表范围外。表内逐行计算可用 `[@Column]`。没有超级表时，会增长的数据可用整列引用，固定数据可用固定范围。

```python
# 正例：SalesTable 到第 9 行，B10 位于表外，新增数据行后聚合范围随表扩展
sheet.range("B10").formula = "=SUM(SalesTable[Revenue])"
# 反例：若 SalesTable 包含第 10 行，将同一公式写入 B10 会引用自身
```

## 表格样式与单元格格式规范

本节用于用户要求美化、重做或新增内容的目标区域。局部编辑沿用相邻区域样式。多子表统一、长表色带和逐表验收只适用于用户授权整表统一格式的场景。

**复制单元格样式时**，按源单元格逐条核对边框。若用 JSAPI 逐项复制，源边框的 `LineStyle` 为无边框（`-4142`）时，目标只设置该线型，跳过 `Weight` 和 `Color`。在本地 WPS 中，这两种赋值都会重新启用已关闭的对角线（`Borders.Item(5)` 和 `Borders.Item(6)`），可能显示为 X。若同时要求清空内容，操作后核对目标值为空，且两条对角线与源单元格一致。

### 字体、主题与格式层级

- 有统一的既有字体时沿用。用户未指定且无法确定主字体时，新建或重做的内容统一用微软雅黑。先对目标内容的完整范围设置字体，包括标题、表头、数据、汇总、说明和辅助区域，再区分字号、粗细和颜色。新增或扩展区域时补齐字体。
- 整表复用一种主色、至多一种强调色及中性色。标题 14 号加粗居中，表头和汇总 11 号加粗，数据区 11 号常规。表头填色并水平、垂直居中，文字与背景保持对比。汇总使用统一的强调样式，数据区用细线边框。
- 数值、日期保留真实类型并设置对应数字格式。图表日期轴误判时，仅专用图表辅助表可使用文本日期标签，见“图表”。完成数据和样式后按下文调整尺寸，检查内容是否截断。

### 多子表格式与验收清单

- [ ] 完成主表和辅助表后，登记所有相关 Sheet 内各子表的完整范围、表头、数据和汇总范围。后续新增或重建的辅助表也纳入。
- [ ] 核对各子表同类区域的字体、字号、对齐、边框、配色及汇总样式。同一业务字段采用相同的数字格式和对齐方式。
- [ ] 核对子表内结构连续、表间有空白隔离。确认标题、表头和数据完整显示，跨行合并处的行高变化未影响同一物理行的其他内容。
- [ ] 核对列宽自适应包含非合并表头和数据区，合并标题、备注和来源说明已按最终列宽设置行高。启用色带时，各子表使用相同配色和起始规则，范围仅含数据行。

```python
# 先登记所有子表，再统一循环格式化；辅助表不能遗漏
tables = [
    {"all": "A1:I54", "header": "A1:I1", "data": "A2:I54"},
    {"all": "L1:M16", "header": "L1:M1", "data": "L2:M16"},
]
header_fill = "#1F6F5C"
banded_fill = "#EDF3F2"
use_banded_rows = True  # 任一子表超过 50 行时，整个工作簿统一启用

for table in tables:
    whole = sheet.range(table["all"])
    whole.format.font.name = "微软雅黑"
    whole.format.font.size = 11
    whole.format.v_align = "center"
    whole.format.border.style = "thin"
    whole.format.border.type = "all"
    whole.format.border.color = "#D9E1E0"

    header = sheet.range(table["header"])
    header.format.font.bold = True
    header.format.font.color = "#FFFFFF"
    header.format.fill.color = header_fill
    header.format.h_align = "center"

    if use_banded_rows:
        data = sheet.range(table["data"])
        for row in range(data.row_from + 1, data.row_to + 1, 2):
            sheet.range(f"{data.col_from_letter}{row}:{data.col_to_letter}{row}").format.fill.color = banded_fill

    # 本例无合并标题，all 范围同时包含非合并表头和数据区
    whole.auto_fit("columns")
```

### 同一 Sheet 的子表隔离

- 同一子表内部必须保持结构连续：标题（如有）、表头、数据区和汇总行之间不得插入用于视觉留白的空白行。有数据时，表头下一行必须是第一行数据；需要突出层级时使用行高、填充色、字体或边框，不得用空白行代替格式。
- 空白行只用于隔离两个不同子表，或按“外部数据来源标注”要求隔离数据区与来源说明；不得把子表内部的空白行误当作子表隔离。
- 写入前先规划每个子表的完整范围，禁止两个子表直接紧贴。
- 上下排列的子表之间至少保留 1 个完全空白行；左右排列的子表之间至少保留 1 个完全空白列；同时存在上下和左右关系时分别保留。
- 空白隔离行/列不得写入标题、备注、公式或其他内容；标题和备注属于对应子表范围。
- 编辑已有文档时保留已有隔离区域；新增独立子表默认新建工作表。用户指定在已有工作表新增子表时，应避开现有数据、公式、图表和合并区域，涉及插入行列时遵守“位置变更检查”。

### 外部数据来源标注

- 表格中的全部或部分数据来自外部检索、网页、公开报告或外部 API，就必须在对应子表末尾注明数据来源；不能只在最终回复中说明。
- 来源说明放在数据区和汇总行之后，并与数据区间隔 1 个空白行。来源说明不属于数据区，不得纳入排序、筛选、公式汇总、隔行色带或图表数据源。
- 来源必须包含 `系统/文档`、`数据日期或检索日期`、`具体引用`、`URL（如有）`。推荐格式为 `数据来源：[系统/文档]，[日期]，[具体引用]，[URL（如有）]`。
- “具体引用”应尽量定位到报告页码/章节、统计指标名称、网页标题或数据终端代码。存在多个来源时使用 `[1]`、`[2]` 分行列出；不得只写“网络搜索”，也不得编造来源或 URL。
- 若不同记录对应不同来源，应增加“来源”列或使用与记录对应的来源编号，使数据能够追溯。
- 来源文字使用小于或等于数据区的字号、灰色字体、左对齐，不使用表头背景色或隔行色带。
- 推荐把每行注释按数据区宽度合并，并开启自动换行。合并后的来源说明不得使用 AutoFit，应按“合并单元格的尺寸处理”计算并设置行高。
- 下一个子表的空白隔离行/列从来源说明结束后开始计算；来源说明属于其上方子表的附注。

示例：

```text
数据来源：[1] 国家统计局《年度数据》，2026-10-20，国内生产总值年度数据，https://example.com/a
          [2] 某行业协会《行业报告》，FY2025，第 45 页“市场规模”，https://example.com/b
```

### 对齐与数字格式

- 纯文字内容（说明、备注、名称等）左对齐；数值数据（整数、小数、金额、百分比、倍数等）右对齐；表格标题和表头居中对齐。
- 日期、时间作为数据时右对齐；编号、证件号、账号等虽然可能只包含数字，但属于标识符，应按文本保存并左对齐。
- 同一数据区域的垂直对齐方式保持一致，通常使用居中对齐。
- 写入数值后必须按业务语义显式设置 `number_format`，不能依赖默认格式：
  - 普通整数或金额使用千分位；财务负数使用括号、零值显示为 `-`，例如 `#,##0;(#,##0);-`。
  - 货币按实际币种添加符号，并在表头注明单位；美元可使用 `$#,##0;($#,##0);-`。
  - 百分比使用 `0.0%`，倍数使用 `0.0x`，日期在同一列使用统一格式（如 `yyyy-mm-dd`）。
  - 年份和各类标识符使用文本格式 `@`，避免千分位、科学计数法或精度丢失。
- 设置格式前先确认数据语义；不要只根据单元格当前显示内容猜测金额、百分比或日期。

```python
# 表头“订单日期”是标题，不是日期数据：居中
sheet.range("A1").value = "订单日期"
sheet.range("A1").format.h_align = "center"
# A2:A100 保存真实日期数据：右对齐并使用统一的日期格式
dates = sheet.range("A2:A100")
dates.format.h_align = "right"
dates.format.number_format = "yyyy-mm-dd"
```

### 行高、列宽与 AutoFit

- 表头和标题的行高要大于同表数据行的行高。
- 行高和列宽是 Sheet 级属性：修改一列会影响该列上的所有子表，修改一行也会影响该行上的所有子表。规划多个子表时，应避免把尺寸需求差异很大的内容放在相同行或列上。
- AutoFit 不支持合并单元格。调用前必须识别并排除合并区域，只对不含合并单元格的表头和数据区域调用 `auto_fit()`；不得对包含合并标题、备注或来源说明的完整子表直接调用。
- 每个子表完成最终的数据、公式、数据类型、数字格式、字体和字号设置后，必须对**非合并表头和非合并数据区一起**调用 `auto_fit("columns")` 确定列宽；列宽计算范围不得省略表头。没有独立标题行时，从表头所在的第一行开始；上方存在合并标题时，只排除合并标题，仍必须从表头行开始。不要由模型预估并逐列写入固定宽度。
- AutoFit 是一次性计算，不会监听后续变化。调用后若又改写表头或数据的值、公式、数据类型、`number_format`、字体、字号或自动换行状态，原结果即可能失效；必须对包含表头在内的受影响列重新执行 `auto_fit("columns")`，需要换行时再对受影响的数据行执行 `auto_fit("rows")`。
- AutoFit 只使用调用区域内的内容计算尺寸，但尺寸变化仍作用于对应的整行或整列。只需调整一个维度时，显式传 `rows` 或 `columns`。
- 检查表头和数据是否完整展示，必要时手动调整列宽；列宽确定后调用 `auto_fit("rows")` 调整行高。
- 长文本列先调整列宽，再开启 `wrap_text`，最后对其数据行调用 `auto_fit("rows")`。需要限制宽度时，在检查同列其他内容后，通过 `format.column_width` 手动调整。
- 只有用户明确指定、需要沿用现有模板，或 AutoFit 后有明确的局部微调需求时，才手动设置 `column_width`。
- 子表内同类、无需换行的数据行应使用一致的行高；包含多行或自动换行文本的行必须以完整显示为先，不能为了统一高度截断内容。
- 同一列同时包含数据表和长文本时，只依据数据表确定该列的最低宽度；长文本使用自动换行和行高自适应，不得为了长文本无限拉宽整列，也不得限宽后截断数据。

```python
# 无独立标题行：第 1 行就是表头，必须从第 1 行开始
sheet.range("A1:E100").auto_fit("columns")
# 第 1 行是合并标题、第 2 行是表头：排除合并标题，但必须包含第 2 行表头
sheet.range("A2:E100").auto_fit("columns")
# 长文本列：先 AutoFit，再换行
description = sheet.range("F2:F100")
description.auto_fit("columns")
sheet.range("F3:F100").format.wrap_text = True
# 所有列宽确定后，只调整数据区域行高
sheet.range("A2:F100").auto_fit("rows")
# 同一列上下排列数据表和信息表：列宽由数据表确定，信息表只换行并调整行高
sheet.range("A2:D100").auto_fit("columns")
notes = sheet.range("A105:D120")
notes.format.wrap_text = True
notes.auto_fit("rows")
```

### 合并单元格的尺寸处理

表格标题、长文本备注和数据来源常使用横向合并单元格。原生 AutoFit 对合并单元格的结果不可靠，统一按“先由非合并数据区 AutoFit 确定列宽，再保持列宽不变并计算行高”处理：

1. 先对下方非合并数据区调用 `auto_fit("columns")` 确定各列列宽；不得由模型预估列宽，也不得为了合并标题或备注扩大数据列宽。
2. 合并目标区域，并读取该区域各列的实际 `column_width`。
3. 用合并区域列宽之和减去约 2 个字符的左右留白，得到可用宽度。
4. 根据文本、字号和手动换行估算预期行数，再显式设置所占物理行的 `row_height`。
5. 设置后检查文字是否完整显示，以及行高变化是否影响同一物理行上的其他子表。

估算时采用以下口径；这是用于避免截断的近似值，不是像素级排版公式：

```text
可用宽度(字符) = 合并区域各列宽之和 - 2
文本显示宽度(字符) = 中文及全角字符数 + 英文、数字及半角符号数 × 0.5
字号折算后的文本宽度 = 文本显示宽度 × 当前字号 ÷ 11
预期行数 = ceil(字号折算后的文本宽度 ÷ 可用宽度)
单行行高(pt) = 当前字号 × 1.4
预期总行高(pt) = ceil(max(最小行高, 预期行数 × 单行行高 + 4))
```

- 文本包含手动换行符时，逐段计算预期行数后求和；每段至少占 1 行。
- 表格标题优先保持单行，不主动开启换行；单行标题的最小行高为 24pt。标题确实放不下时才开启换行并按公式增加行高。
- 长文本备注和数据来源固定使用数据表已经确定的宽度，开启自动换行后按公式设置行高。
- 尽量只做横向单行合并。已有区域跨多行合并时，预期总行高是所占物理行的高度之和；调整前必须检查这些行上的其他内容。

```python
# 1. 先由非合并数据区 AutoFit 确定列宽，再调整普通数据行高
sheet.range("A2:H100").auto_fit("columns")
sheet.range("A2:H100").auto_fit("rows")
print(sheet.range("A:H").format.column_width)
# 2. 短标题：合并宽度沿用数据表，手动设置单行标题高度
title = sheet.range("A1:H1")
title.merge()
title.value = "年度销售汇总"
title.format.font.size = 14
title.format.font.bold = True
title.format.h_align = "center"
title.format.v_align = "center"
title.format.wrap_text = False
sheet.range("1:1").format.row_height = 24
# 3. 合并备注示例：折算宽度 80、可用宽度 30、字号 11
#    行数 = ceil(80 / 30) = 3，总行高 = ceil(3 × 11 × 1.4 + 4) = 51pt
note = sheet.range("A102:H102")
note.merge()
note.value = "数据来源：……"
note.format.font.size = 11
note.format.wrap_text = True
note.format.h_align = "left"
note.format.v_align = "center"
sheet.range("102:102").format.row_height = 51
```

### 长表阅读效果

- 工作簿中任一子表的数据区超过 50 行时，默认在整个工作簿采用统一的隔行底色风格：所有结构化子表的数据区都应用色带，即使其中某个子表本身不超过 50 行。已有统一表格样式或用户要求另有约定时，保留既有约定。
- 必须检查工作簿中的全部 Sheet，不能只处理当前或第一个 Sheet；图表辅助数据表也属于结构化子表，必须纳入统一格式和镶边范围。
- 镶边范围只包含数据行，不包含标题、表头和汇总行；使用与工作簿主题协调的浅色，不得压过条件格式或正文内容。
- 用 `format.fill.color` 给目标数据区的隔行填色。先检查已有色带、填充和条件格式，避免覆盖用于表达业务含义的样式。
- 所有子表使用同一组表头色、色带色和起始规则。每个子表从自己的第一行数据重新开始交替，不按其在 Sheet 中的物理行号延续其他子表的奇偶状态。

仅当工作簿中存在超过 50 行的子表、需要启用隔行变色，且用户未指定配色时，从下列预设中选择一组。表头色和色带色必须成组使用，同一工作簿不要混用多套色带主题：

| 色带主题 | 表头色 | 隔行色带 |
| --- | --- | --- |
| 藏青 | `#203864` | `#EDEFF3` |
| 深灰 | `#404040` | `#F0F0F0` |
| 墨绿 | `#1F6F5C` | `#EDF3F2` |

---

## 常用操作

### 数据读写

```python
data = sheet.range("A1:C10").value            # 读取值（二维数组）
typed = sheet.range("A1:C10").typed_value     # 读取带类型 {type, value}
formulas = sheet.range("D2:D10").formula      # 读取公式

sheet.range("A1:C1").value = [["姓名", "年龄", "部门"]]  # 写入值
sheet.range("D2").formula = "=B2+C2"                       # 写入公式
```

#### 写入规范

- **逐行逐列写入**：批量写入时按逐行或逐列赋值，矩形区域一次性写入会导致数据错位

```python
# ✅ 正确：逐行赋值
sheet.range("A1:C1").value = [["姓名", "年龄", "部门"]]
sheet.range("A2:C2").value = [["张三", 25, "技术部"]]

# ❌ 错误：矩形区域一次性写入
sheet.range("A1:C3").value = [["a","b","c"], ["d","e","f"], ["g","h","i"]]
```

- **公式保护**：`.value` 读写会丢失公式！有公式的列要单独处理：

```python
formulas = sheet.range("D2:D100").formula  # 用 .formula 读公式
data = sheet.range("A2:C100").value        # 只对数据列用 .value
sheet.range("D2").formula = "=B2+C2"       # 用 .formula 写公式
```

- **长数字精度保护**：身份证号、银行账号等超过 15 位的纯数字，写入时加单引号前缀强制文本存储：

```python
sheet.range("B2").value = [["'" + invoice_no]]
```

- **百分比用字符串**：写入百分比永远用 `"X%"` 字符串，不写浮点数：

```python
sheet.range("A1").value = [["35%"]]
```

- **引号转义**：代码中字符串包含双引号时必须转义为 `\"`

#### 数据处理原则

- **数据只从表格读取**：禁止在代码中硬编码原始数据
- **先观察后处理**：处理数据前先打印样本，确认数据结构和类型
- **保持原始数据**：从表格读取的文本原样使用，避免 `.upper()` / `.lower()` / `.strip()` 等转换
- **区分类型处理**：日期和数值不做文本处理，只对字符串执行正则替换等操作。批量做日期/数字格式转换时，先用 `.typed_value` 检查每个单元格的 `type` 字段
- **删除操作倒序**：删除多行时从大行号往小行号删除，避免行号偏移

```python
for row in sorted(rows_to_delete, reverse=True):
    sheet.range(f"{row}:{row}").delete(shift='up')
```

- **保持工作表结构**：不要重命名或删除已有工作表，除非用户明确要求

### 格式设置

```python
rng = sheet.range("A1:C1")

# 字体
rng.format.font.bold = True
rng.format.font.color = '#FFFFFF'
rng.format.font.size = 12
rng.format.font.name = '微软雅黑'
rng.format.font.italic = True
rng.format.font.strikeout = True
rng.format.font.underline = True  # 单下划线；False 取消

# 填充
header_fill = '#203864'  # 示例主题色，可按文档内容选择其他颜色
rng.format.fill.color = header_fill

# 对齐
rng.format.h_align = 'center'       # left / center / right
rng.format.v_align = 'center'       # top / center / bottom

# 边框
rng.format.border.style = 'thin'    # thin / dashed / dotted / double / none
rng.format.border.type = 'all'      # all / outer / inner
rng.format.border.color = '#000000'

# 数字格式
rng.format.number_format = '#,##0.00'

# 自动换行
rng.format.wrap_text = True

# 非合并数据区：先确定列宽，再调整行高
sheet.range("A2:C20").auto_fit("columns")
sheet.range("A2:C20").auto_fit("rows")

# 合并单元格：不要调用 AutoFit，按最终列宽估算并手动设置行高
sheet.range("A1:C1").merge()
sheet.range("A1:C1").unmerge()  # 取消合并，保留左上角内容
```

### 冻结窗格

- `Application.ActiveWindow.FreezePanes` 是布尔开关，`true` 开启，`false` 取消。冻结行列数分别由 `SplitRow` 和 `SplitColumn` 表示。
- 本地文档已复现先设 `SplitRow=3`、`SplitColumn=3`，再开启冻结后变成只冻结首行和首列。执行后同时核对开关及实际行列数，三项均符合要求才报告成功。
- 本地环境若返回 `403 tool sheet.freeze is not enabled`，说明专用指令未启用。需要精确冻结时，可在 WPS 界面选择目标边界，例如选中 `D4`，通过「视图 → 冻结窗格」冻结前 3 行和 A–C 列。

### 排序与填充

```python
# 原地排序（保留格式和公式）
sheet.range("A1:D10").sort(key="B", order="desc", header=True)
# 多字段排序
sheet.range("A1:D10").sort(key="A", order="asc", key2="C", order2="desc")

# 自动填充
sheet.range("A2").auto_fill("A2:A10")
```

### 图表

```python
sheet.add_chart("column_clustered", "A1:D10", "F1:L15", "销售趋势")
info = sheet.chart_information()                    # 查看已有图表
sheet.update_chart_title(1, "新标题")               # 修改图表标题
sheet.update_chart_type(1, "line")                  # 修改图表类型
sheet.update_chart_data_source(1, "A1:D10")         # 修改数据源
sheet.update_chart_position(1, "F1:L15")            # 修改位置
sheet.update_chart_legend(1, True, "bottom")        # 修改图例
sheet.update_chart_axis_title(1, "category", "月份") # 修改轴标题
sheet.delete_chart(1)                               # 删除图表
```

- 数据源应为连续区域
- **创建图表后必须立即用 `chart_information(verbose=True)` 检查系列数**：确认首列被正确当作分类轴、系列数与预期一致（如单系列折线图应为 `seriesCount=1`）。不一致时立即修复，不要等用户报障。
- **日期列作分类轴的兼容处理**：默认保留主表真实日期，并先用真实日期数据源创建图表。只有 `chart_information(verbose=True)` 已确认日期列被误判为数据系列（例如单指标折线图出现 `seriesCount=2`）时，才创建专用图表辅助表：第一列写入文本日期标签（如 `'2026-08-20` 并设置 `number_format='@'`），其余指标列仍写为数值。禁止为了修复图表把主表日期列改成文本。
- 图表辅助表完成最终写入和格式设置后，先对辅助表重新执行列宽/行高 AutoFit，再用 `update_chart_data_source` 指向辅助表；随后重新检查系列数和图表布局。不要依赖修复前执行过的 AutoFit。
- 新建或移动图表前，读取候选区域，检查数据、公式、合并区域和超级表。用 `chart_information()` 检查已有图表的位置，选择空白且不重叠的区域。
- 先完成数据写入和行列尺寸调整，再创建或移动图表。操作后读回实际位置和系列数。

日期分类轴误判时的 few-shot：

```python
# 主表 A 列保持真实日期类型，不改写为文本
main_dates = sheet.range("A2:A47")
main_dates.format.number_format = "yyyy-mm-dd"
main_dates.format.h_align = "right"

# 仅在确认系列数异常后，建立专用图表辅助表；日期标签为文本，收盘价仍为数值
for row_index, row in enumerate([
    ["日期标签", "收盘"],
    ["'2026-08-24", 3211.43],
    ["'2026-08-25", 3168.52],
], start=1):
    sheet.range(f"K{row_index}:L{row_index}").value = [row]
sheet.range("K2:K3").format.number_format = "@"
sheet.range("L2:L3").format.number_format = "#,##0.00"

# 必须在最终写值、类型和格式确定后 AutoFit
sheet.range("K1:L3").auto_fit("columns")
sheet.range("K1:L3").auto_fit("rows")

sheet.update_chart_data_source(1, "K1:L3")
sheet.chart_information(verbose=True)  # 单指标图应确认 seriesCount=1
```

### 数据校验（下拉列表）

使用 Range 的数据校验方法完成下拉选项的增查改删，保持在当前 `python_cell_exec` 会话中执行。

```python
status = sheet.range("F2:F101")
status.add_data_validation(
    ["未开始", "进行中", "已完成", "阻塞"],
    error_title="状态无效",
    error_text="请从下拉列表选择状态",
)
```

在下一次调用中独立读回：

```python
print(sheet.range("F2:F101").get_data_validations())
```

- 目前创建和更新只支持固定文本选项的 `List` 下拉。选项非空，拼接后的总长度不超过255字符，不能包含英文逗号、双引号或换行，首项不能以等号开头；其他校验类型和公式引用型选项不在本次接入范围。
- 已有规则时 `add_data_validation` 拒绝覆盖。先查询，再对完整的原规则区域调用 `update_data_validation(["新选项", ...])`；不传错误标题和提示时保留原值，传空字符串可清空提示。
- 查询返回 `type`、`items`、`formula1`、`applies_to`、`error_title`、`error_text`；无规则返回 `[]`。公式引用型列表的 `items` 为 `None`，可通过 `formula1` 识别。
- 查询区域可能截断规则的显示范围；需要定位已有规则完整作用域时，用明确的完整列范围查询，例如 `sheet.range("F1:F1048576").get_data_validations()`。
- 仅在用户要求删除下拉时调用 `delete_data_validations()`。删除保留单元格值；目标区域只覆盖规则的一部分时会拒绝，无规则时返回 `False`。
- 创建、更新和删除均自动读回验证，并检查其他规则保留；报错后先查询实际状态，不重复写入。
- 对预留空行设置下拉会扩展 `used_range`，不能据此将这些空行计为数据记录。

### 工作表移动与按名称排序

仅在用户要求调整标签顺序时执行。移动保留原工作表及内容，不通过复制、删除重建实现。

```python
wb.move_sheet("汇总", before="明细")
wb.move_sheet("明细", after="汇总")  # before/after 必须且只能指定一个

names = sorted([s.name for s in wb.sheets()], key=str.casefold)
wb.reorder_sheets(names)  # 完整名称列表，不得重复、遗漏或增加
print([s.name for s in wb.sheets()])
```

- 上例按名称忽略大小写排序；不自动按数字大小或中文拼音排序。
- 移动和重排先提交待写内容，写后刷新并核对顺序及工作表ID。中途失败可能已有部分移动，先查询实际顺序，不重复执行整批。
- `range.unmerge()` 取消与区域相交的完整合并块；只选中合并块的一部分也会拆开整个块。保留左上角值，不自动填充其他单元格；有合并块时返回 `True`，没有时返回 `False`。写后验证合并状态。

### 条件格式

```python
# 数值条件：大于 100 时标红
sheet.range("B2:B20").add_format_condition("cell_value", operator="greater", formula1="100",
    format_style={"interior": {"color": "#ffeef0"}, "font": {"color": "#d1242f", "bls": True}})

# 文本匹配：包含"减少"时高亮（文本判断用 text 类型，不要用 cell_value）
sheet.range("H2:H100").add_format_condition("text", operator="string_conclude", formula1="减少",
    format_style={"interior": {"color": "#FFF2CC"}, "font": {"color": "#d1242f"}})

# 查看 / 删除 / 清除
rules = sheet.range("A1:D20").get_format_conditions()
sheet.range("A1:D20").delete_format_condition(priority=1)
sheet.range("A1:D20").clear_format_conditions()
```

#### 类型选择与限制

- 常规比较优先使用 `cell_value`（数值/日期比较）和 `text`（文本匹配）。本地与普通云文档的八种数值运算符已验证；创建后查询规则，并抽查命中与未命中单元格的实际显示。
- 本地文档暂不支持 `top10` 和 `above_average` 条件格式；调用会在写入前报错。不要重复尝试，改用辅助列计算排名或平均值，再使用 `cell_value` 规则。
- 本地和普通云文档的 `expression` 已验证能触发并渲染。每次指定单个连续区域，公式按目标区域左上角编写；支持已验证的相对、绝对、混合和跨工作表引用，创建后核对实际命中与未命中。封装会恢复本地操作前的工作表、选区及活动单元格；若报选区恢复失败，先核实规则是否已创建，不要重复写入。应用文档尚未专项验证。

### 数据透视表

#### 创建

- **空表头检查**：创建前必须检查数据源表头行是否存在空单元格，空表头会导致创建失败
- **放置位置**：用户未指定时必须新建工作表放置透视表，禁止放在源数据所在的工作表
- **数据类型**：创建前先用 `.typed_value` 检查值字段的数据类型，文本字段不能用 `sum`
- **字段与样式**：创建后必须配置字段布局并设置样式（默认使用 `set_table_style("PivotStyleLight16")`）
- **值字段标题**：创建时使用明确的 `caption`；后续修改应通过 `data_fields()` 获取真实数据字段，不要用同源隐藏字段代替，也不要修改自动生成的“值”虚拟字段。

#### 当前限制

- 本地文档已验证同源/异源、同表/跨表多透视表，以及同位置/换表删除后重建。普通云文档已验证跨工作表多透视表、删除其中一张及同位置换源重建；同一工作表创建第二张后的字段配置仍有上游异常，因此云文档只允许跨工作表并存。带 appid 的应用文档尚未完成这组验证，保留原有首张限制。
- 云文档（含应用文档）不允许省略目标位置，避免上游自动建表后返回失败并留下对象。创建请求无论成功或失败都会使工作表元数据缓存失效；失败后查询实际状态，勿重试创建或绕过 pending 保护。
- 名称不可重复；本地目标表已有透视表时须指定新目标单元格。创建失败或旧表状态变化后暂停继续创建，不能盲目重试。创建成功后仍需配置字段并独立读取结果，不把空对象当完成。
- 本地 `add_calculated_field()` 暂不支持独立添加后再引用，会在写入前明确拒绝。底层虽可在同一次脚本内创建并加入数据区，但后续按名称查询、完整字段枚举仍不可靠；不要承诺支持完整计算字段流程，也不要用静态值冒充透视结果。已有计算字段时完整 `pivot_fields()` 查询可能被拒绝，不代表没有透视表或没有字段。
- 本地 `clear_label_filters()`、`clear_value_filters()` 已通过真实活动筛选的清除测试；合并标签及样式已验证保存结构和两级行字段的实际显示效果。其他布局组合应独立核对，不把调用成功视为显示验证。
- 多数据字段会自动生成“值”虚拟字段；查询保留它的名称、标题、方向和位置，`source_name`、`number_format` 返回空字符串表示不适用。不要修改或删除该虚拟字段，应通过 `data_fields()` 调整实际数据字段；普通字段属性异常仍会报错，不会被忽略。
- 样式写入可保存，但底层样式属性读回可能为空，不能据此重复设置或重建。
- 查询失败、写后读回不一致时先核实实际状态，不要盲目重试创建或删除。

#### 字段调整

修改字段方向时，先将所有需要的字段设置到目标区域（row/column/data），然后只将确实多余的字段设为 hidden。严禁将用户要求展示的字段设为 hidden。"值"是自动生成的虚拟字段，不要将其设为 hidden。

## 异常处理

- **permissionDenied**：立即停止，告知用户无法编辑
- **保存失败**：先读回目标区域，确认已经生效的修改。只重试尚未生效的操作。
- **代码报错或中断**：部分修改可能已生效。重试前先读取目标区域，并按需用 `get_format_conditions()` 或 `chart_information()` 核对。只重试尚未生效的修改，分小块执行并独立验证。
- **连续调用工具失败三次**：终止任务，报告失败原因
- **缺少必要 API**：明确告知用户，尝试其他方式可能导致不可预期的结果

## API 速查

以下为所有可用的属性和方法，**严禁使用下方未列出的任何属性或方法**。
如需查看完整签名和参数说明，可在持久会话中执行 `from cowrite_et import generate_full_outline`，再用 `print(generate_full_outline(["Sheet"]))` 查看指定类。


### Workbook

```
wb.sheets() -> list[Sheet]                     # 列出全部工作表
wb.sheet(name) -> Sheet                         # 按名取表
wb.add_sheet(name, exists='error', confirm_override=False) -> Sheet  # 新建表（同名策略：error/new_name/ignore/override；覆盖需 confirm_override=True）
wb.rename_sheet(old_name, new_name) -> Sheet    # 重命名
wb.move_sheet(name, before=None, after=None)     # 移动，before/after 二选一
wb.reorder_sheets(names)                         # 按完整名称列表重排
wb.delete_sheet(name)                           # 删除工作表
```

### Sheet

```
sheet.range(addr) -> Range                      # 获取区域对象
sheet.used_range -> Range                       # (只读) 已使用区域
sheet.name -> str                               # (只读) 工作表名称
```

#### 图表

```
sheet.add_chart(chart_type, source_address, rect_address, title, plot_by='columns')
sheet.chart_information(verbose=True) -> dict
sheet.delete_chart(index)
sheet.update_chart_title(index, title)
sheet.update_chart_data_source(index, source_address, plot_by='columns')
sheet.update_chart_position(index, rect_address)
sheet.update_chart_type(index, chart_type)
sheet.update_chart_legend(index, has_legend, position='bottom')
sheet.update_chart_axis_title(index, axis_type, title, visible=True)
```

#### 超链接

```
sheet.hyperlinks() -> list[Hyperlink]            # 列出当前表全部单元格超链接
sheet.hyperlink_count() -> int                   # 超链接数量
```

说明：
- 摘要中会展示每表超链接数量及最多 10 条位置/地址/显示文本
- 不包含形状超链接与 `=HYPERLINK()` 公式
- 站内跳转只需 `sub_address`（如 `sheet.range("N4").add_hyperlink(sub_address="成绩表!A1", text="跳转到A1")`），外链用 `address`

#### 超级表与数据透视表

```
sheet.list_objects() -> list[dict]   # [{name, ref, columns}, ...]；无表返回 []
sheet.pivot_table_wizard(source_address, table_destination='',
    table_name='', row_grand=True, column_grand=True) -> PivotTable
sheet.pivot_tables() -> list[PivotTable]
sheet.pivot_table(name_or_index) -> PivotTable
```

### Range

#### 超链接

```
range.hyperlinks() -> list[Hyperlink]
range.add_hyperlink(address=None, text=None, screen_tip=None, sub_address=None) -> Hyperlink
range.clear_hyperlinks()                        # 清除区域超链接，并去掉蓝字下划线外观
```

#### 数据读写

```
range.value                                     # (读写) 二维数组，空单元格返回''
range.typed_value                               # (只读) 带类型 [{type, value}]
range.formula                                   # (读写) 公式，须以'='开头
```

#### 格式

字体仅 `size` 和 `underline` 支持读取，其余标注为只写的属性不要读回。不要直接覆盖 WPS 正在编辑的本地文件来补写格式。

```
range.format.font.bold / .italic / .strikeout   # (只写) 字体样式
range.format.font.color / .name                  # (只写) 字体颜色/名称
range.format.font.size                           # (读写) 字号
range.format.font.underline                      # (读写) 下划线：设置 True/False；混合区域读取为 None
range.format.fill.color                         # (只写) 背景色
range.format.border.style / .type / .color      # (只写) 边框线型/类型/颜色
range.format.h_align / .v_align                 # (只写) 水平/垂直对齐
range.format.number_format                      # (只写) 数字格式
range.format.wrap_text                          # (只写) 自动换行
range.format.column_width                       # (读写) 列宽
range.format.row_height                         # (读写) 行高
```

#### 操作

```
range.merge()                                   # 合并单元格
range.unmerge() -> bool                          # 取消相交的完整合并块
range.clear(contents=True, formats=True, comments=True)
range.delete(shift='up')                        # 删除区域
range.insert_rows(count=1)                      # 插入行
range.insert_columns(count=1)                   # 插入列
range.auto_fit(fit_type="auto")                  # auto / columns / rows
range.sort(key, order='asc', key2=None, order2='asc',
           key3=None, order3='asc', header=True, match_case=False)
range.auto_fill(target_addr)                    # 自动填充
```

#### 数据校验（下拉列表）

```python
range.add_data_validation(items, error_title='', error_text='') -> bool
range.get_data_validations() -> list[dict]
range.update_data_validation(items, error_title=None, error_text=None) -> bool
range.delete_data_validations() -> bool
```

#### 工作表移动与按名称排序

仅在用户要求调整标签顺序时执行。移动保留原工作表及内容，不通过复制、删除重建实现。

```python
wb.move_sheet("汇总", before="明细")
wb.move_sheet("明细", after="汇总")  # before/after 必须且只能指定一个

names = sorted([s.name for s in wb.sheets()], key=str.casefold)
wb.reorder_sheets(names)  # 完整名称列表，不得重复、遗漏或增加
print([s.name for s in wb.sheets()])
```

- 上例按名称忽略大小写排序；不自动按数字大小或中文拼音排序。
- 移动和重排先提交待写内容，写后刷新并核对顺序及工作表ID。中途失败可能已有部分移动，先查询实际顺序，不重复执行整批。
- `range.unmerge()` 取消与区域相交的完整合并块；只选中合并块的一部分也会拆开整个块。保留左上角值，不自动填充其他单元格；有合并块时返回 `True`，没有时返回 `False`。写后验证合并状态。

### 条件格式

```
range.add_format_condition(condition_type, operator=None,
    formula1=None, formula2=None, format_style=None, rank=None, lastone=False)
range.get_format_conditions() -> list[dict]
range.delete_format_condition(priority)
range.clear_format_conditions()
```

#### 属性

```
range.address -> str                            # (只读) 区域地址
range.row_from / .row_to -> int                 # (只读) 起止行号（1-based）
range.col_from / .col_to -> int                 # (只读) 起止列号（1-based）
range.col_from_letter / .col_to_letter -> str   # (只读) 起止列字母
range.rows_count / .columns_count -> int        # (只读) 行数/列数
```

### Hyperlink

```
hl.cell_address   # (只读) 所在单元格
hl.address        # (读写) 跳转地址
hl.text           # (读写) 显示文本
hl.sub_address    # (读写) 文档内子地址
hl.screen_tip     # (读写) 悬停提示
hl.delete()       # 删除超链接，并去掉蓝字下划线外观（保留文字）
```

### PivotTable / PivotField / PivotItem

#### PivotTable

```
pvt.pivot_fields() -> list[PivotField]
pvt.pivot_field(name) -> PivotField
pvt.row_fields() / column_fields() / data_fields() / page_fields()
pvt.add_data_field(field_name, caption='', function='sum')
pvt.add_fields(row_fields, column_fields, page_fields)
pvt.refresh()
pvt.set_table_style(style_name)
pvt.row_axis_layout(layout)                     # compact/tabular/outline
pvt.add_calculated_field(name, formula)
pvt.clear_all_filters()
pvt.clear_table()                               # 清空透视表（重置为初建状态）
pvt.delete()
pvt.subtotal_location(location)                 # top/bottom
pvt.set_grand_total_name(name)                  # 设置总计标题文字
pvt.set_merge_labels(merge)                     # 合并分组标签；两级行字段的 tabular 版式已验证
pvt.set_row_grand(show)                         # 显示/隐藏行总计
pvt.set_column_grand(show)                      # 显示/隐藏列总计

pvt.source_data  # (读写) 数据源地址
pvt.name         # (只读) 透视表名
pvt.location     # (只读) 左上角地址
pvt.table_range  # (只读) 完整范围
```

#### PivotField

```
field.orientation   # (读写) hidden/row/column/page/data
field.position      # (读写) 字段位置
field.function      # (读写) 汇总函数
field.caption       # (读写) 当前字段的标题，不会自动修改同源的独立数据字段
field.number_format # (读写) 数字格式；本地数据字段可修改，云/应用文档仍受能力限制
field.auto_sort(order, field_name)  # order: "ascending" / "descending"
field.clear_all_filters()
field.pivot_items() -> list[PivotItem]
field.delete()
```

`pivot_field("金额")` 通常返回可用源字段；先检查 `orientation`。值区域的“金额合计”应通过 `data_fields()` 识别，它与隐藏源字段是不同对象。创建汇总时使用 `add_data_field("金额", caption="金额合计（元）", function="sum")` 指定标题；本地文档支持通过 `data_fields()` 返回的真实数据字段修改 `caption`、`number_format`、`function` 和移出布局，修改后对象会同步实际名称；遇到定位失败时重新查询，不改隐藏源字段冒充生效。云文档和应用文档的已有数据字段后续修改仍受能力限制，数字格式可设置在实际结果区域。

排序应对行字段或列字段调用，例如 `pvt.pivot_field("产品").auto_sort("descending", "金额合计")`；不支持 `asc/desc` 缩写。`field.delete()` 表示从透视布局移除，已隐藏字段无需再移除；源字段仍可出现在 `pivot_fields()` 中，以 `orientation` 和行/列/值/筛选字段集合验证，不以源字段列表消失作为成功条件。

#### PivotItem

```
item.name      # (只读) 数据项名称
item.position  # (只读) 位置序号
item.visible   # (读写) 是否可见
```
