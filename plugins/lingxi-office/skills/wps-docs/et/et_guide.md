---
name: et
description: "金山云端在线表格（.xlsx）与在线智能表格（.ksheet）的创建与编辑能力。两者共用同一套 API。涵盖数据读写、公式、格式美化、图表、条件格式、数据透视表、图片插入等功能。当用户提供金山云文档链接或 file_id 要求操作 .xlsx / .ksheet 文件，或需要从零创建在线表格时使用。"
---

# 输出要求

## 所有在线表格操作

1. **公式优先**：所有计算逻辑必须用表格公式实现（如 `=SUM(A1:A10)`），禁止 Python 在内存中算出结果后直接填入数字。Python 计算结果不会被用户认可
   - **例外**：公式无法实现的复杂算法、一次性分析、大规模数据处理、固定文本标题，可用 Python 计算后写入结果值
2. **交付到表格**：所有计算结果必须体现为单元格中的数值或公式，严禁在对话中直接输出计算结果
3. **指令优先于示例**：用户文字描述与其提供的公式/代码冲突时，以文字描述为准
4. **性能优先**：禁止逐个单元格写入，应按逐行或逐列批量写入，或使用 `auto_fill` 填充连续公式

## 关键：使用公式，不要硬编码值

**始终使用表格公式，而非在 Python 中计算后将结果硬编码写入。** 这样表格才能在源数据变化时自动重算。

```python
# ❌ 错误：Python 计算后硬编码
total = sum(values)
sheet.range("B10").value = total

# ✅ 正确：使用表格公式
sheet.range("B10").formula = "=SUM(B2:B9)"
sheet.range("C5").formula = "=(C4-C2)/C2"
```

### 结构化引用：写能随数据扩展的公式

写聚合公式前**必须**先探测超级表（对齐本地 xlsx 的 `ws.tables`）：

```python
print(sheet.list_objects())
# 例: [{'name': '表1', 'ref': '$A$1:$D$12', 'columns': ['季度', '产品', '单价', '销量']}]
```

如果存在超级表，聚合公式**必须使用结构化引用**而非固定 A1 范围。固定范围在用户加行后不会自动扩展，导致合计漏数据。

**硬性约束**：对超级表列做 `SUM/AVERAGE/COUNTIF/...` 时，公式格必须写在超级表区域**之外**（合计行不要包进表范围）。若把 `=SUM(Table[列])` 写在表内合计行，列引用会包含自身 → **循环引用**（常显示 0）。行内可用 `[@列]`。

```python
# 假设超级表 SalesTable 数据区为 A1:C9（不含合计行）
# ✅ 列聚合：结构化引用写在表外，加行后自动扩展
sheet.range("B10").formula = "=SUM(SalesTable[Revenue])"
sheet.range("C10").formula = "=SUM(SalesTable[Cost])"

# ✅ 行内计算可写在表内
sheet.range("D2").formula = "=SalesTable[@Revenue]-SalesTable[@Cost]"

# ❌ 固定范围，加行后漏数据
sheet.range("B10").formula = "=SUM(B2:B7)"

# ❌ 合计行包进超级表，再写列结构化合计 → 循环引用
# 表范围含第 10 行，且 B10="=SUM(SalesTable[Revenue])"
```

**规则**：
- 写公式前 `print(sheet.list_objects())`；有表 → 用返回的 `name` / `columns` 写 `TableName[Column]`，合计在表**外**
- 行内用 `[@Column]`，可写在表内
- **禁止**把 `=SUM(Table[列])` 等列聚合写进该超级表范围内
- 无超级表且数据会增长 → 使用整列引用 `=SUM(B:B)`
- 一次性固定数据 → 固定范围可以接受

## 表格样式与单元格格式规范

创建新文档时必须完整应用本节规范；编辑已有文档时，已有且统一的样式优先，新建或改写区域应沿用相邻区域的字体、配色和层级，除非用户明确要求整体重做样式。

### 整体风格

- 字体属于必设格式，不能依赖 WPS 的默认值，也不能只给标题或表头设置字体。具体按下方“字体统一（强制）”执行。
- 先确定一套工作簿级主题并持续复用：1 种主色、至多 1 种强调色，加中性色；全表有色样式通常不超过 2-3 种颜色。
- 多子表场景必须按下方“多子表格式统一（强制）”执行，不能只美化主表。
- 同一业务字段在主表和辅助表中重复出现时，应复用相同的数字格式和对齐方式。例如主表与图表辅助表中的“收盘”列必须使用相同的小数位、千分位和右对齐规则。
- 主表和普通辅助表默认保留原始数据类型：数值写为数值、日期写为日期，不能把带千分位、百分号或日期外观的显示文本复制进去；否则数字格式无法生效，并可能出现“数字以文本形式存储”的提示。仅当云端图表引擎把日期分类轴误判为数据系列时，才允许在专用图表辅助表中创建文本日期标签，具体按“图表”一节处理。
- 用字号、粗细、填充色和边框建立层级：标题 14 号加粗，表头 11 号加粗，汇总行/列 11 号加粗，数据区 11 号常规。
- 数据区使用克制的细线边框；禁止粗边框、彩色边框、过度填充和复杂的合并单元格布局。
- 数据写入并完成字体、字号设置后，按“行高、列宽与 AutoFit”一节调整尺寸；禁止用固定行高截断内容。

### 多子表格式统一（强制）

- 一个工作簿或同一 Sheet 中只要存在多个各自带表头的数据区域，就按多子表处理。主表、普通子表以及为图表、透视表、计算或排序创建的辅助数据表地位相同，辅助表不得保持无填充、无边框的裸数据样式。
- 必须先完成全部主表和辅助表的创建，再登记每个子表的完整范围、表头范围、数据范围及汇总范围，最后用同一套格式循环处理。禁止只为主表单独写格式代码；后续新增或重建辅助表时，必须立即加入登记并补齐统一格式。
- 所有子表的同类区域必须复用同一套样式：表头的字体、字号、粗细、文字颜色、背景色、对齐、边框保持一致；数据区的字体、字号、边框和垂直对齐保持一致；汇总行/列使用同一汇总样式。同义字段还必须使用一致的数字格式和水平对齐。
- 如果工作簿已启用隔行色带，则每个结构化子表的数据区都必须使用相同的色带颜色和 `start_with_fill`，不因辅助表行数少而省略。禁止出现“主表有色带、辅助表无色带”或不同子表各用一套主题。
- 完成图表、透视表或辅助计算区域后，必须再次按登记清单逐表核对，确认没有后创建但未格式化的子表，才能交付。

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
        sheet.range(table["data"]).apply_banded_rows(
            fill_color=banded_fill,
            start_with_fill=False,
        )

    # 本例无合并标题，all 范围同时包含非合并表头和数据区
    whole.auto_fit("columns")
```

### 字体统一（强制）

- 新建工作簿，或现有工作簿没有明确、统一的既有字体且用户未指定时，**所有新建内容必须显式设置 `font.name = "微软雅黑"`**。该规则同时适用于中文、英文、数字和符号。
- 字体设置必须覆盖每个 Sheet 的全部实际内容区域，包括表格标题、表头、数据区、汇总行/列、说明、数据来源以及图表或计算辅助表；禁止只设置标题、表头、当前 Sheet 或主表而遗漏其他区域。
- 应先对每个子表的完整范围统一设置字体名称，再分别设置标题、表头、汇总行的字号、粗细和颜色。后续新增或扩展区域时，必须对新增范围补设同一字体。
- 编辑已有工作簿时，若其字体已统一，则新建和改写区域沿用既有字体；若字体混乱且无法确定主字体，则本次新建或重做的完整子表统一使用“微软雅黑”。用户明确指定字体时，以用户要求为准。
- 同一工作簿不得无理由混用“微软雅黑”、宋体、等线、Calibri 等字体。字号、粗细和颜色可以用于建立层级，但字体名称仍应保持统一。

```python
# 对每个子表的完整范围先统一字体名称；范围应包含标题、表头、数据、汇总和来源说明
for table_range in ["A1:H102", "J1:M40"]:
    sheet.range(table_range).format.font.name = "微软雅黑"
```

### 表头与汇总行/列

- 表头必须设置背景色，与数据区形成明显区分，但不固定为某个色号；根据文档主题选择主色并在整个工作簿中统一使用。
- 深色表头使用白色或其他高对比度浅色文字，浅色表头使用深色文字；表头文字加粗、水平居中、垂直居中。
- 表格标题使用 14 号加粗字体并居中；不要仅依靠合并单元格制造层级。
- 汇总行/列必须与普通数据区区分，使用加粗字体，并结合统一的背景色；同一工作簿的汇总样式保持一致。
- 不要为了区分层级给每个区域分配不同颜色，优先复用主题色的深浅、粗细和边框。

### 同一 Sheet 的子表隔离

- 同一子表内部必须保持结构连续：标题（如有）、表头、数据区和汇总行之间不得插入用于视觉留白的空白行。有数据时，表头下一行必须是第一行数据；需要突出层级时使用行高、填充色、字体或边框，不得用空白行代替格式。
- 空白行只用于隔离两个不同子表，或按“外部数据来源标注”要求隔离数据区与来源说明；不得把子表内部的空白行误当作子表隔离。
- 写入前先规划每个子表的完整范围，禁止两个子表直接紧贴。
- 上下排列的子表之间至少保留 1 个完全空白行；左右排列的子表之间至少保留 1 个完全空白列；同时存在上下和左右关系时分别保留。
- 空白隔离行/列不得写入标题、备注、公式或其他内容；标题和备注属于对应子表范围。
- 编辑已有文档时保留已有隔离区域；新增子表时应避开现有数据、公式、图表和合并区域，涉及插入行列时遵守“位置变更检查”。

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
- 数据表的列宽不设置上限，确保表头和数据完整展示；列宽确定后调用 `auto_fit("rows")` 调整行高。
- 长文本列先调用 `auto_fit("columns", max_column_width=60)`，再开启 `wrap_text`，最后对其数据行调用 `auto_fit("rows")`。`60` 是信息类长文本的默认上限，不是所有数据列的全局限制。
- 只有用户明确指定、需要沿用现有模板，或 AutoFit 后有明确的局部微调需求时，才手动设置 `column_width`。
- 子表内同类、无需换行的数据行应使用一致的行高；包含多行或自动换行文本的行必须以完整显示为先，不能为了统一高度截断内容。
- 同一列同时包含数据表和长文本时，只依据数据表确定该列的最低宽度；长文本使用自动换行和行高自适应，不得为了长文本无限拉宽整列，也不得限宽后截断数据。

```python
# 无独立标题行：第 1 行就是表头，必须从第 1 行开始
sheet.range("A1:E100").auto_fit("columns")
# 第 1 行是合并标题、第 2 行是表头：排除合并标题，但必须包含第 2 行表头
sheet.range("A2:E100").auto_fit("columns")
# 长文本列：先 AutoFit 并限制最大宽度，再换行
description = sheet.range("F2:F100")
description.auto_fit("columns", max_column_width=60)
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
- 使用 `range.apply_banded_rows()` 添加镶边行。调用前先检查该区域是否已有等效的隔行样式或条件格式，避免重复添加规则。
- 所有子表使用同一组表头色、色带色和 `start_with_fill`。每个子表从自己的第一行数据重新开始交替，不按其在 Sheet 中的物理行号延续其他子表的奇偶状态。

仅当工作簿中存在超过 50 行的子表、需要启用隔行变色，且用户未指定配色时，从下列预设中选择一组。表头色和色带色必须成组使用，同一工作簿不要混用多套色带主题：

| 色带主题 | 表头色 | 隔行色带 |
| --- | --- | --- |
| 藏青 | `#203864` | `#EDEFF3` |
| 深灰 | `#404040` | `#F0F0F0` |
| 墨绿 | `#1F6F5C` | `#EDF3F2` |

```python
# 主表 A1:I54 与图表辅助表 K1:L54 使用同一套主题和色带
header_fill = "#203864"
banded_fill = "#EDEFF3"

for header_addr in ["A1:I1", "K1:L1"]:
    header = sheet.range(header_addr)
    header.format.fill.color = header_fill
    header.format.font.color = "#FFFFFF"
    header.format.font.bold = True
    header.format.h_align = "center"

for data_addr in ["A2:I54", "K2:L54"]:
    sheet.range(data_addr).apply_banded_rows(
        fill_color=banded_fill,
        start_with_fill=False,
    )

# 同一业务字段“收盘”在主表和辅助表中保持相同的数字格式与对齐方式
for close_addr in ["F2:F54", "L2:L54"]:
    close_values = sheet.range(close_addr)
    close_values.format.number_format = "#,##0.00"
    close_values.format.h_align = "right"
```

### 执行检查

- 格式化前确认工作簿主题，并登记所有 Sheet 中每个主表和辅助表的标题、表头、数据区及汇总区域；必须在图表、透视表和辅助计算区域创建完成后再做最终登记检查。
- 格式化后按登记清单逐个子表检查，禁止只检查主表：每个实际内容区域都已显式设置字体名称；新建工作簿默认全部为“微软雅黑”，不能只检查标题或表头。并确认主表和辅助表的字体、主题色、表头、色带起始规则及同义字段格式一致；同一子表的表头与首行数据紧邻、内部没有多余空白行；表头与汇总区域有明确区分；不同子表间存在空白隔离；文字/数值对齐正确；数字格式符合业务语义；文字、表头和数据没有因行高或列宽被截断。
- 检查每个子表的 `auto_fit("columns")` 范围均同时包含非合并表头和数据区，没有从表头下一行开始；AutoFit 范围不包含合并单元格，合并标题、备注和来源说明已经按最终列宽计算并设置行高。
- 检查合并区域所在物理行的高度变化没有破坏同一行上的其他子表。
- 若任一子表超过 50 行，额外检查整个工作簿的所有结构化子表均使用同一色带主题和起始规则，且镶边范围不含表头/汇总行。

---

# 在线表格创建与编辑

## 概述

在 金山云文档上创建、编辑在线表格（.xlsx）或智能表格（.ksheet）。两种文件类型共用同一套 API，操作方式完全一致。不涉及本地文件的上传/下载——云文档必须在云端直接操作。

> 本文档由 `wps-docs/SKILL.md` 路由加载。前置条件：已通过 SKILL.md 确认文件类型为 .xlsx 或 .ksheet。

单元格读写、公式、格式、图表、条件格式、透视表、单元格图片等，通过 `python_cell_exec` 执行。首次操作前，**必须先单独执行一次初始化**（仅含 `edit` 或 `create` 调用，不要在同一代码块中写入数据操作代码）。

- 用户提供了云文档 file_id 或链接 → 使用 `edit`（编辑已有文档）
- 用户要求创建新的在线表格 → 使用 `create`（从零创建）

**编辑已有云文档**：

```python
import sys, os
sys.path.insert(0, os.path.join(os.getenv('SKILL_PATH'), 'wps-docs', 'et', 'scripts')) #这两步不可以省略
from et import edit
wb, file_id = edit(file_id="<云文档 file_id>")
```

**从零创建新文件**（默认存入当前会话目录）：

```python
import sys, os
sys.path.insert(0, os.path.join(os.getenv('SKILL_PATH'), 'wps-docs', 'et', 'scripts'))
from et import create
wb, file_id = create("<文件名>.xlsx")   # 在线表格
wb, file_id = create("<文件名>.ksheet") # 智能表格
```

> 用户要求创建"智能表格"或文件名以 `.ksheet` 结尾时，使用 `.ksheet` 后缀；其他情况默认 `.xlsx`。

**创建到根目录**：

```python
wb, file_id = create("<文件名>.xlsx", folder_id="0")
```

**创建到指定文件夹**：

```python
# 按路径
wb, file_id = create("<文件名>.xlsx", location="工作/项目A")

# 按 folder_id（可用 CLI 查找）
# python "$SKILL_PATH_BASH/wps-docs/scripts/wps_docs_cli.py" drive find-folder-by-path --path "工作/项目A"
wb, file_id = create("<文件名>.xlsx", folder_id="<folder_id>")
```

> `location` / `drive find-folder-by-path` 仅支持「我的云文档」。若路径不存在，**立即停止**，告知用户并询问是否需要通过 `drive create-folder --name "..."` 创建。**禁止**未经用户确认自行创建文件夹。

**多文件操作**（同一轮对话操作多个云文档）：

支持在一次对话中依次操作多个文件。每次调用 `edit` / `create` 时，系统会自动保存并关闭上一个文件，然后打开新文件。

```python
import sys, os
sys.path.insert(0, os.path.join(os.getenv('SKILL_PATH'), 'wps-docs', 'et', 'scripts'))
from et import edit, create

# 步骤 1：读取源文件
wb, fid_a = edit(file_id="<源文件 file_id>")
data = wb.sheet("Sheet1").range("A1:D100").value

# 步骤 2：切换到目标文件（源文件自动保存）
wb, fid_b = create("分析报告.xlsx")
wb.sheet("Sheet1").range("A1:D1").value = [["姓名", "部门", "金额", "占比"]]

# 步骤 3：需要时可以切回源文件
wb, _ = edit(file_id=fid_a)
# ...继续操作源文件...
```

**多文件操作规则**：
- 每次只能有一个活动文件，切换时旧文件自动保存并关闭
- 切换后必须使用新返回的 `wb` 对象，旧的 `wb` 不再可用
- 保存好每个文件的 `file_id`（如 `fid_a`、`fid_b`），用于后续切回
- 同一文件不要重复调用 `edit`/`create`，只需调用一次

> **重要**：每个文件只需调用一次 `edit` / `create`，同一文件不要重复调用。执行后返回的 `wb`（Workbook 实例）和 `file_id` 可直接使用。

初始化执行后会自动输出**表格摘要**（仅 `edit` 时）：各工作表的使用范围、行列数、数据预览。根据摘要了解表格结构和内容，后续分析基于此展开。

**初始化后的基本操作链路**：

```python
sheet = wb.sheet("Sheet1") #这一步不能遗漏，sheet需要初始化
sheet.range("A1:C1").value = [["姓名", "年龄", "部门"]]
rng = sheet.range("A1:C1")
rng.format.font.bold = True
rng.format.font.color = '#FFFFFF'
header_fill = '#203864'  # 示例主题色，可按文档内容选择其他颜色
rng.format.fill.color = header_fill
```

> 缓冲操作（value 赋值、format 设置等）会在读取数据、执行脚本时自动提交，代码块结束时无需手动处理。代码块发生普通异常时，系统会先尝试提交报错前已进入缓冲的值、格式和公式，再返回原始错误；报错后的语句不会执行。用户中断或执行超时时不会提交仍在缓冲中的操作。提交不是事务：条件格式等直接 API 操作可能已经生效，仍不能假设本代码块“全部成功”或“全部失败”。

## 工作流

### 编辑已有文档

1. **需求分析**：理解用户意图，设计处理方案（只输出分析，不写代码）
2. **任务规划**：分解为可验证的小步骤，复杂任务添加中间列放置中间结果
3. **执行任务**：按照规划生成代码并执行
4. **验证结果**：写入后读取结果进行检查（必须在单独的代码块中执行，推荐使用`print(sheet.range(addr)`验证数据和格式）
5. **格式美化**：设置表头样式和边框，对非合并表头与数据区一起执行 AutoFit

#### 需求分析要点

- 根据初始化时自动输出的表格摘要了解工作表结构、表头含义和数据类型
- 需要更详细的数据时，使用 `print(sheet.range("A1:D10"))` 预览特定区域
- 注意摘要中是否存在省略行提示，如有则先读取省略范围的完整数据
- **完整读取指令**：逐句检查用户描述，列出所有条件分支和目标，避免只实现部分条件而遗漏其余。当用户给出条件→结果的映射规则时，还需读取数据确认是否存在其他同类映射未在指令中列出——如果数据中有多种组合但用户只提了一部分，应主动问清或基于数据推断补全
- **确认输出位置和语义**：明确输出从哪行哪列开始（用户说"从 I3 开始"就是 I3，不是 I2）；明确每列应放什么内容
- **理解业务方向**：涉及增减、扣除、正负值时，先确认语义方向再动手（如"调整金额"是上调还是下调、"结余"是收入减支出还是相反）
- 需求有歧义时先确认，避免理解偏差导致任务失败

#### 任务规划要点

- 分解为可验证的小步骤
- 复杂任务添加中间列放置中间结果，任务完成后清理中间列
- **位置变更检查**：如果操作会改变单元格位置（排序、移动、插入、删除），必须先检查操作涉及的数据是否被公式引用

### 创建新文档

1. **需求分析**：理解用户意图，设计表格结构（只输出分析，不写代码）
2. **工作表管理**：建立符合需求的工作表结构
3. **数据写入**：按逐行或逐列方式写入数据
4. **添加公式**：实现数据间的计算关系
5. **添加图表和辅助表**：用户要求时必须添加图表；需要辅助数据表时在本步骤完成，不能留到格式化之后
6. **统一格式美化**（不可跳过）：登记全部主表和辅助表并循环应用同一主题，再对各子表的非合并表头与数据区一起执行 AutoFit
7. **最终检查**：按子表登记清单逐表检查格式，确认不存在后创建但未格式化的辅助表

#### 创建模式约束

- **默认工作表**：`.xlsx` 文件默认含 `Sheet1`；`.ksheet` 文件默认含 `工作表1`。可根据需求重命名或新建工作表
- **必须执行代码**：必须通过代码实际写入数据，不能只回复"已完成"而不执行
- **必须格式美化**：没有样式的表格不专业，数据写入后必须设置样式
- **默认预填充示例数据**：空表格对用户没有参考价值，应填入足够多的完整示例数据让用户理解表格用法。每行所有列都要有内容。只有用户明确说"空白模板"时才留空

#### 创建模式需求分析

在动手之前，先回答以下问题以确保正确理解需求：

1. 核心实体与行的关系：每一行代表什么？同一对象是否会出现多行？
2. 实体之间的归属关系：一对一还是一对多？
3. 计算与汇总的层级：个体、分组还是整体？
4. 验证表结构的现实合理性：同一行中的所有数据在现实场景中能否同时存在？
5. 用户使用场景：日常记录、数据分析、还是报告展示？

#### 工作表管理

- **分表规则**：数据量 30 行以上或有明确分类维度时分表（按时间、类别、功能维度）
- **单表场景**：数据量少于 30 行、结构简单、列数 10 列以内、无明显分类维度
- **命名规则**：默认的工作表（"Sheet1"或"工作表1"）应重命名为体现内容主题的名称。用 `wb.rename_sheet("Sheet1", "成绩表")` 重命名。

### 多文件操作

当用户需求涉及多个云文档（如"从 A 表提取数据写入 B 表"、"汇总多个文件"）时：

1. **规划文件操作顺序**：先确定需要读取哪些源文件、写入哪些目标文件，合理安排切换顺序以减少来回切换
2. **读取源数据**：`edit` 打开源文件 → 读取所需数据到 Python 变量 → 数据暂存在内存中
3. **写入目标文件**：`edit`/`create` 切换到目标文件（源文件自动保存）→ 用内存中的数据写入
4. **验证结果**：在目标文件中验证写入结果

**注意事项**：
- 切换文件后，旧的 `wb` 对象失效，必须使用新返回的 `wb`
- 从源文件读取的数据（Python 变量）在切换后仍然有效，可以直接写入新文件
- 文件切换有网络开销，应尽量减少不必要的来回切换——先一次性读完源文件所需数据，再切换到目标文件写入

## 验证清单

验证操作不要和写入操作放在同一代码块内，必须在**单独的代码块**中执行，推荐使用`print(sheet.range(addr))`,能够验证数据，格式。
```python
print(sheet.range("A1:C10"))
```

### 必检项

- [ ] 删除/插入行后，读取目标区域确认关键数据是否在预期位置
- [ ] 合并/复制大量数据后，打印最后几行确认数据完整，检查总行数是否与源数据一致
- [ ] 排序/筛选后，打印首行、末行和总行数，与操作前对比确认无遗漏
- [ ] **语义对应检查**：写入后抽查首行数据，确认每列的值与对应表头含义匹配
- [ ] 数据来自外部时，确认每个相关子表末尾已注明可追溯的数据来源，且来源说明未被纳入数据区
- [ ] 非合并数据区已在最终的值、类型和格式确定后执行 `auto_fit("columns")`，没有无依据地逐列手动设置；若 AutoFit 后又改写内容或格式，已对受影响范围重新执行；AutoFit 范围不含合并单元格
- [ ] 合并标题、备注和来源说明已按 AutoFit 后的最终列宽手动设置行高
- [ ] 主表日期保持日期类型；若使用文本日期修复图表分类轴，文本标签只存在于专用图表辅助表，并已重新检查系列数
- [ ] 用 print 输出每个结果区域的实际范围地址，供最终总结引用
- [ ] 所有图表操作结束后调用 `validate_chart_layout()`，确认返回结果的 `ok` 为 `True`

### 常见陷阱

| 场景         | 要点                                                               |
| ------------ | ------------------------------------------------------------------ |
| 数据清洗     | 优先使用公式：`=VALUE()` `=DATEVALUE()` `=TRIM()` `=CLEAN()`       |
| 合并单元格   | 只有左上角单元格有值，且 AutoFit 不可靠；先由非合并数据区 AutoFit 确定列宽，再估算并手动设置行高 |
| 破坏性操作   | 删除行/列、清空数据前，先告知用户影响范围，确认后再执行            |
| 关联行删除   | 先遍历标记所有待删除行号，再统一倒序删除                           |
| 排序         | 使用 `range.sort()` 原地排序，保留格式和公式                       |
| 空值与默认值 | 数值列用 0，文本列用空字符串；混用会导致公式出错                   |
| 百分比精度   | 公式中保留完整精度（如 `=B2/C2`），显示精度由 `number_format` 控制 |

## 最佳实践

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

### 清理合并单元格

调用 `clear()` 前，先确认目标是否包含合并单元格。清理范围必须完整覆盖每个相交的合并区，只覆盖其中一部分时，`clear()` 会在写入前停止，返回 `success=false`，并提示完整地址（如「在合并单元格B2:D3中，clear需要完整范围B2:D3」）。

先用 `print(sheet.range(...))` 预览目标及附近区域，从输出中读取 `B2:D3` 这类完整地址。`range.address` 只显示传入的范围。预览可能漏掉空白合并区。收到 `clear()` 的合并区提示后，按提示核对实际范围。目标只覆盖合并区的一部分时，先确认整个合并区都在用户要求的清理范围内，再按完整地址清理。多个分散的合并区分别调用，避免用一个大矩形清到中间的无关单元格。

例如，用户只要求清空合并单元格的内容：

```python
print(sheet.range("A1:E4"))  # 从预览中确认合并地址为 B2:D3
```

确认后，在下一次调用中执行：

```python
sheet.range("B2:D3").clear(contents=True, formats=False, comments=False)
```

提示「清理范围过大」时，本次没有执行清理。将目标拆成更小的范围，每块仍须完整覆盖相交的合并区。清理后，在单独的代码块中回读目标范围，确认要清理的内容、格式或批注已按预期处理。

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
```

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
- `add_chart()` 和 `update_chart_position()` 会自动检查目标区域；如果与已有图表或数据重叠，将抛出 `ValueError`，必须另选位置，禁止绕过检查
- 数据占用包括单元格值、公式（即使显示为空）、单元格图片、合并区域和超级表的完整结构范围；只有无内容且不属于合并区域或超级表的空白单元格才能被图表覆盖
- 先完成数据写入以及行高、列宽调整，再创建或移动图表，避免后续尺寸变化改变图表实际位置
- 所有图表操作完成后必须调用 `sheet.validate_chart_layout()`，确认图表之间、图表与数据之间都没有重叠

日期分类轴误判时的 few-shot：

```python
# 主表 A 列保持真实日期类型，不改写为文本
main_dates = sheet.range("A2:A47")
main_dates.format.number_format = "yyyy-mm-dd"
main_dates.format.h_align = "right"

# 仅在确认系列数异常后，建立专用图表辅助表；日期标签为文本，收盘价仍为数值
sheet.range("K1:L3").value = [
    ["日期标签", "收盘"],
    ["'2026-08-24", 3211.43],
    ["'2026-08-25", 3168.52],
]
sheet.range("K2:K3").format.number_format = "@"
sheet.range("L2:L3").format.number_format = "#,##0.00"

# 必须在最终写值、类型和格式确定后 AutoFit
sheet.range("K1:L3").auto_fit("columns")
sheet.range("K1:L3").auto_fit("rows")

sheet.update_chart_data_source(1, "K1:L3")
sheet.chart_information(verbose=True)  # 单指标图应确认 seriesCount=1
layout = sheet.validate_chart_layout()
print(layout)
```

```python
check = sheet.check_chart_position("F1:L15")
if check["ok"]:
    sheet.add_chart("column_clustered", "A1:D10", "F1:L15", "销售趋势")

layout = sheet.validate_chart_layout()
print(layout)
```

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

### 条件格式——类型选择与限制

- `add_format_condition` 仅 `cell_value`（数值/日期比较）和 `text`（文本匹配）两种类型已在云端验证可靠，应优先选用。
- **不要使用 `expression` 类型**：接口会返回"添加成功"且规则可读回，但实际不触发、不渲染（静默失效）。依赖公式/相对引用的条件格式需求（如"与上一行对比""与其他单元格对比"），应改用辅助列 + `cell_value` 规则实现：先用公式（如 `=(B4-B3)/B3`）在辅助列算出比较基准，再对辅助列套 `cell_value` 规则（阈值直接传数值，百分比传小数）。

### 插入图片

```python
# 网络图片（必须落到单个单元格）
sheet.range("A1").insert_picture("url", "https://example.com/chart.png",
    target_row_from=0, target_row_to=0, target_col_from=0, target_col_to=0)

# 本地图片（同样只能是单个单元格）
sheet.range("A20").insert_picture("local", r"C:\Users\...\chart.png",
    target_row_from=19, target_row_to=19, target_col_from=0, target_col_to=0)
```

行列索引均从 0 开始。支持两种来源：
- `url`：http(s) 图片地址
- `local`：本地文件路径

注意：单元格图片只能插入**单个单元格**；若 `from/to` 跨区域，会自动收拢到左上角单元格。

### 数据透视表

#### 创建

- **空表头检查**：创建前必须检查数据源表头行是否存在空单元格，空表头会导致创建失败
- **放置位置**：用户未指定时必须新建工作表放置透视表，禁止放在源数据所在的工作表
- **数据类型**：创建前先用 `.typed_value` 检查值字段的数据类型，文本字段不能用 `sum`
- **字段与样式**：创建后必须配置字段布局并设置样式（默认使用 `set_table_style("PivotStyleLight16")`）
- **"值"标签美化**：当添加了多个数据字段时，必须将"值"字段 Caption 改为更具描述性的名称

#### 字段调整

修改字段方向时，先将所有需要的字段设置到目标区域（row/column/data），然后只将确实多余的字段设为 hidden。严禁将用户要求展示的字段设为 hidden。"值"是自动生成的虚拟字段，不要将其设为 hidden。

## 异常处理

- **permissionDenied**：立即停止，告知用户无法编辑
- **ET 代码块报错后的恢复**：普通错误发生时，系统会尝试提交报错前的缓冲操作，但报错后的语句不会执行；用户中断或超时时则会丢弃尚未提交的缓冲。修正错误后禁止不检查状态就重跑整个代码块。先复用当前 `file_id` 和工作簿，读取目标区域，并通过 `get_format_conditions()`、`chart_information()` 等接口检查直接 API 操作是否已经生效；再只重试未生效的值、公式、格式或其他操作。重试应拆成较小代码块，每个成功代码块之后用单独代码块验证，避免重复创建文件、条件格式、图表或覆盖已有数据。
- **连续调用工具失败三次**：终止任务，报告失败原因
- **缺少必要 API**：明确告知用户，尝试其他方式可能导致不可预期的结果

---

# API 速查

以下为所有可用的属性和方法，**严禁使用下方未列出的任何属性或方法**。
如需查看完整签名和参数说明，可调用 `generate_full_outline(["Sheet"])` 获取指定类的详细文档。

## Workbook

```
wb.sheets() -> list[Sheet]                     # 列出全部工作表
wb.sheet(name) -> Sheet                         # 按名取表
wb.add_sheet(name, exists='override') -> Sheet  # 新建表（同名策略：override/new_name/ignore/error）
wb.rename_sheet(old_name, new_name) -> Sheet    # 重命名
wb.delete_sheet(name)                           # 删除工作表
```

## Sheet

```
sheet.range(addr) -> Range                      # 获取区域对象
sheet.used_range -> Range                       # (只读) 已使用区域
sheet.name -> str                               # (只读) 工作表名称
```

## Sheet — 图表

```
sheet.add_chart(chart_type, source_address, rect_address, title, plot_by='columns')
sheet.check_chart_position(rect_address, ignore_chart_index=None) -> dict
sheet.validate_chart_layout() -> dict
sheet.chart_information(verbose=True) -> dict
sheet.delete_chart(index)
sheet.update_chart_title(index, title)
sheet.update_chart_data_source(index, source_address, plot_by='columns')
sheet.update_chart_position(index, rect_address)
sheet.update_chart_type(index, chart_type)
sheet.update_chart_legend(index, has_legend, position='bottom')
sheet.update_chart_axis_title(index, axis_type, title, visible=True)
```

## Sheet — 超链接

```
sheet.hyperlinks() -> list[Hyperlink]            # 列出当前表全部单元格超链接
sheet.hyperlink_count() -> int                   # 超链接数量
```

说明：
- 摘要中会展示每表超链接数量及最多 10 条位置/地址/显示文本
- 不包含形状超链接与 `=HYPERLINK()` 公式
- 站内跳转只需 `sub_address`（如 `sheet.range("N4").add_hyperlink(sub_address="成绩表!A1", text="跳转到A1")`），外链用 `address`

## Range — 超链接

```
range.hyperlinks() -> list[Hyperlink]
range.add_hyperlink(address=None, text=None, screen_tip=None, sub_address=None) -> Hyperlink
range.clear_hyperlinks()                        # 清除区域超链接，并去掉蓝字下划线外观
```

## Hyperlink

```
hl.cell_address   # (只读) 所在单元格
hl.address        # (读写) 跳转地址
hl.text           # (读写) 显示文本
hl.sub_address    # (读写) 文档内子地址
hl.screen_tip     # (读写) 悬停提示
hl.delete()       # 删除超链接，并去掉蓝字下划线外观（保留文字）
```

## Sheet — 超级表 / 数据透视表

```
sheet.list_objects() -> list[dict]   # [{name, ref, columns}, ...]；无表返回 []
sheet.pivot_table_wizard(source_address, table_destination='',
    table_name='', row_grand=True, column_grand=True) -> PivotTable
sheet.pivot_tables() -> list[PivotTable]
sheet.pivot_table(name_or_index) -> PivotTable
```

## Range — 数据读写

```
range.value                                     # (读写) 二维数组，空单元格返回''
range.typed_value                               # (只读) 带类型 [{type, value}]
range.formula                                   # (读写) 公式，须以'='开头
```

## Range — 格式

```
range.format.font.bold / .italic / .strikeout   # (读写) 字体样式
range.format.font.color / .name / .size         # (读写) 字体颜色/名称/大小
range.format.fill.color                         # (只写) 背景色
range.format.border.style / .type / .color      # (只写) 边框线型/类型/颜色
range.format.h_align / .v_align                 # (只写) 水平/垂直对齐
range.format.number_format                      # (只写) 数字格式
range.format.wrap_text                          # (只写) 自动换行
range.format.column_width                       # (读写) 列宽
range.format.row_height                         # (读写) 行高
```

## Range — 操作

```
range.merge()                                   # 合并单元格
range.clear(contents=True, formats=True, comments=True)  # 必须覆盖每个相交的完整合并区
range.delete(shift='up')                        # 删除区域
range.insert_rows(count=1)                      # 插入行
range.insert_columns(count=1)                   # 插入列
range.auto_fit(fit_type='auto', max_column_width=None) -> bool
                                                # 自适应列宽/行高；支持 both
range.sort(key, order='asc', key2=None, order2='asc',
           key3=None, order3='asc', header=True, match_case=False)
range.auto_fill(target_addr)                    # 自动填充
```

## Range — 条件格式

```
range.apply_banded_rows(fill_color='#F2F2F2', start_with_fill=False) -> bool
range.add_format_condition(condition_type, operator=None,
    formula1=None, formula2=None, format_style=None, rank=None, lastone=False)
range.get_format_conditions() -> list[dict]
range.delete_format_condition(priority)
range.clear_format_conditions()
```

## Range — 图片

```
range.insert_picture(tag, path, target_row_from, target_row_to,
                     target_col_from, target_col_to)
```

## Range — 属性

```
range.address -> str                            # (只读) 区域地址
range.row_from / .row_to -> int                 # (只读) 起止行号（1-based）
range.col_from / .col_to -> int                 # (只读) 起止列号（1-based）
range.col_from_letter / .col_to_letter -> str   # (只读) 起止列字母
range.rows_count / .columns_count -> int        # (只读) 行数/列数
```

## PivotTable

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
pvt.set_merge_labels(merge)                     # 合并标签（需 outline 版式）
pvt.set_row_grand(show)                         # 显示/隐藏行总计
pvt.set_column_grand(show)                      # 显示/隐藏列总计

pvt.source_data  # (读写) 数据源地址
pvt.name         # (只读) 透视表名
pvt.location     # (只读) 左上角地址
pvt.table_range  # (只读) 完整范围
```

## PivotField

```
field.orientation   # (读写) hidden/row/column/page/data
field.position      # (读写) 字段位置
field.function      # (读写) 汇总函数
field.caption       # (读写) 字段标题
field.number_format # (读写) 数字格式
field.auto_sort(order, field_name)
field.clear_all_filters()
field.pivot_items() -> list[PivotItem]
field.delete()
```

## PivotItem

```
item.name      # (只读) 数据项名称
item.position  # (只读) 位置序号
item.visible   # (读写) 是否可见
```
