# DOCX canvas
本指南旨在帮助灵犀协同的用户高效修改 Word 文档（.docx），借助内置能力获得更便捷、流畅的体验。

## 1. 能力总览与专题文档

| 分类 | 接口 | 用途 | 详细文档 |
| --- | --- | --- | --- |
| 初始化 | `Document` | 使用 `file_id` 或 `link_id` 绑定一个文档 | 本篇 |
| 正文读取 | `count`、`read_text`、`read_paragraphs`、`read_paragraph`、`find` | 查询段落数、读取全文、批量读取段落（含范围与结构）、读取指定段落、搜索文字 | 本篇 |
| 正文写入 | `update_text`、`delete`、`insert_inline`、`replace`、`insert` | 更新段落/选区、删除、行内插入、搜索替换和插入新段落 | 本篇 |
| 可编辑公式 | `insert_formula`、`list_formulas` | 传入 LaTeX，插入并核对原生结构化公式 | 本篇 |
| 格式读写 | `get_format`、`set_format` | 读取格式、局部设置段落（含分页控制）或字符格式 | 本篇 |
| 表格编辑 | `table_count`、`read_table`、`create_table`、`update_table_cell`、`update_table_row`、`insert_table_row`、`delete_table_row`、`insert_table_column`、`delete_table_column`、`merge_table_cells`、`split_table_cell` | 建表、表格读写、行列增删、合并与拆分单元格 | [表格指南](table.md) |
| 页面与页码 | `section_count`、`get_page_setup`、`set_page_setup`、`insert_break`、`read_header`、`read_footer`、`set_header`、`set_footer`、`remove_header_footer`、`set_header_footer_options`、`set_page_number` | 页面方向/纸张/页边距、分节与分页符、页眉页脚、页码与分节编号 | [版式与页码指南](layout.md) |
| 图片、注释与列表 | `list_images`、`insert_image`、`resize_image`、`set_image_wrap`、`delete_image`、`replace_image`、`list_notes`、`insert_note`、`update_note`、`delete_note`、`set_note_font`、`apply_list`、`set_list_number_format`、`restart_list`、`remove_list`、`list_blocks`、`read_list_info` | 插图/换图/缩放/环绕、脚注与尾注、项目符号/多级编号与重新编号 | [对象与列表指南](objects.md) |
| 浮动 OLE | `list_ole_objects`、`delete_ole_object` | 识别与删除单个嵌入对象，写后验证 | [对象与列表指南](objects.md) |

> **按需阅读**：仅编辑正文与段落/字符格式时读本篇即可。涉及表格、页面/页码、图片、OLE、脚注或列表时，执行前请先阅读对应的专题文档。

## 2. 初始化与通用约定

### 2.1 使用准备

```python
import os
import sys

sys.path.insert(0, os.path.join(os.environ["SKILL_PATH"], "wps-cowrite", "scripts"))
from cowrite_docx import cowrite_docx

doc = cowrite_docx.Document(file_id="EXAMPLE_FILE_ID")
```

### 2.2 创建文档对象

```text
Document(link_id: str | None = None, *, file_id: str | None = None) -> Document
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `file_id` | `str` | 二选一 | 无 | 文件 id，上下文提供 `file_id` 时使用 |
| `link_id` | `str` | 二选一 | 无 | 文档访问链接 id，上下文只提供 `link_id` 时使用 |

```python
doc = cowrite_docx.Document(file_id="EXAMPLE_FILE_ID")
doc = cowrite_docx.Document(link_id="EXAMPLE_LINK_ID")
```

返回绑定该文档的 `Document` 对象。会话有效期间，同一文件无须反复绑定。

### 2.3 索引、范围与数值

| 项目 | 约定 |
| --- | --- |
| 所有对象索引 | **统一从 `0` 开始**（段落、节、表格、表格行列、内联图、脚注/尾注均 0-based），空段落也计入编号 |
| 节索引 | 从 `0` 开始；节是文档的分节，不是页码或标题章节编号 |
| 字符范围 | 使用 `cowrite_docx.TextRange(start, end)`，范围为 `[start, end)`，包含起点、不包含终点 |
| 范围单位 | 使用接口返回的文档字符偏移；不保证等同于 Python 字符串下标或 `len()` 的计数 |
| 有效索引 | 非负整数；不接受负索引、布尔值或超出文档范围的索引 |
| 数值参数 | 接受有限的 `int`、`float`，不接受布尔值、NaN 或无穷值 |
| 长度单位 | 字号、缩进、段间距、字符间距、页面尺寸/边距和图片尺寸均使用磅（`pt`，`1 cm ≈ 28.35 pt`）；缩放使用百分数 |
| 颜色 | 使用 `#RRGGBB`，十六进制字母不区分大小写；读取结果统一为大写 |
| 文本读写 | 使用普通文本和换行 `\n`；段落读取只返回正文，空段返回空字符串 |

优先直接使用 `find()` 或 `read_paragraph()` 返回的范围。文档内容发生变化后，应重新获取段落位置和字符范围。

### 2.4 注意事项

- 格式设置只修改显式提供的字段。`None` 表示保持原样；布尔字段的 `False` 表示取消相应效果；允许取 `0` 的数值字段可用 `0` 显式归零。
- 由于文本修改会**影响后续内容的位置**，请务必遵循“自后向前”的顺序逐步进行修改。每次执行修改后，后续索引位置将随之变化，因此禁止再用原先未更新的索引操作下一步。若后续操作仍需定位到相关内容，必须**重新获取最新的字符范围**以确保准确性。
- 为确保用户能够实时看到修改结果，应将用户需求合理拆分完成，逐步执行相关命令（如每次执行涉及段落不超过 5 个，避免可能的超长循环执行），避免采用后台异步方式，以提升用户体验。
- 初次操作文档时，建议先通过 `print(*doc.read_paragraphs(), sep="\n")` 一次获取全文的段落索引、大纲级别、样式、字符范围和正文，以便全面把握用户需求和文档结构；只需纯文字时可用 `read_text`。修改后需要确认个别段落时使用 `read_paragraph`，不要逐段循环读取全文。
- **正文与页眉页脚隔离（划词歧义边界）**：`read_text()`、`read_paragraphs()`、`read_paragraph()`、`find()` 和 `replace()` **均只覆盖正文，不包含也不修改页眉与页脚**；而上下文提供的 `selected_text` **无法区分所选文字来自正文还是页眉/页脚**。遇到以下情况需特别排查（页眉页脚接口见 [版式与页码指南](layout.md)）：
  - **正文查不到划词**：`find(selected_text)` 返回 `[]` 时，先检查各节 `read_header()` / `read_footer()`，不要直接断定文档中不存在该文字。
  - **正文与页眉/页脚存在重复文字**：公司名、文档标题、机密/版权标识等常在正文和页眉/页脚同时出现。即使 `find()` 在正文中恰好唯一命中，也不能直接认定用户选中的是正文；应同步核对页眉/页脚，若两处均存在且用户未指明区域，**先向用户确认修改范围**（仅正文、仅页眉/页脚，或全部修改），避免误改正文或漏改页眉/页脚。
  - **“全文/全部替换”需求**：`replace(..., all=True)` 只替换正文，不会改动页眉/页脚；若需连同页眉/页脚一起替换，须额外遍历各节调用 `set_header()` / `set_footer()`。

## 3. 正文读取

### 3.1 `read_text`：读取正文全文

```python
text = doc.read_text()
```

**参数：**无。

**返回：**正文纯文本字符串（`str`），段落之间使用普通换行 `\n`，不包含页眉和页脚和格式信息。

### 3.2 `read_paragraphs`：批量读取段落（含范围与结构）

```text
read_paragraphs(start: int = 0, end: int | None = None) -> list[ParagraphInfo]
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `start` | `int` | 否 | `0` | 起始段落索引（包含） |
| `end` | `int` 或 `None` | 否 | `None` | 结束段落索引（不包含）；`None` 表示读到文末，超出段落数时按文末处理 |

**返回：**`ParagraphInfo` 列表，每项包含段落索引、正文、可用的字符范围、大纲级别和样式名。

一次调用即可读取整篇文档的结构化内容，无需逐段读取，适合了解文档结构、定位标题与章节、选取段落范围。文档很长时可用 `start`、`end` 分段读取。表格单元格中的文字同样按段落返回；空段落、表格行尾等没有可编辑文字的段落 `range` 为 `None`。

```python
for paragraph in doc.read_paragraphs():
    print(paragraph)
# [3] level=1 style=标题 1 range=203-218 | 一、思想根基
# [4] level=0 style=正文 range=219-226 | 儒家由孔子创立……

headings = [p for p in doc.read_paragraphs() if p.level]  # 大纲级别 1-9 的标题段落
```

部分文档的标题只通过加粗、字号等字符格式呈现，大纲级别仍为 `0`。
需要据此识别标题时，可结合段落文字特征，或对少量候选段落使用 `get_format` 确认。

### 3.3 `read_paragraph`：读取指定段落

```text
read_paragraph(index: int) -> ParagraphInfo
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `index` | `int` | 是 | 无 | 从 `0` 开始的段落索引 |

**返回：**`ParagraphInfo`，包含段落索引 `index`、文字 `text`、可用的字符范围 `range`、大纲级别 `level` 和样式名 `style`。

```python
print(doc.read_paragraph(1))
# 依次打印段落索引、大纲级别、样式、可用范围和正文
```

### 3.4 `find`：搜索指定文字

```text
find(text: str) -> list[TextRange]
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | `str` | 是 | 无 | 非空搜索文字 |

**返回：**全部命中的 `TextRange` 列表；未命中返回 `[]`，不抛出 `NotFoundError`。返回的范围可直接用于字符格式读取或设置。

仅搜索正文，不包含页眉和页脚。查找词的首尾空白参与匹配。不支持正则表达式或大小写匹配选项。

```python
hits = doc.find("目标文字")
if hits:
    formatting = doc.get_format(hits[0], kind="character")
```

### 3.5 `count`：查询正文段落数

```text
count() -> int
```

**参数：**无。

**返回：**当前正文段落总数（`int`），包含空段落。

## 4. 正文写入

### 4.1 `replace`：搜索替换

```text
replace(old: str, new: str, *, all: bool = False) -> None
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `old` | `str` | 是 | 无 | 非空待替换文字 |
| `new` | `str` | 是 | 无 | 替换后的文字；`""` 表示删除命中文字 |
| `all` | `bool` | 否 | `False` | 为 `False` 时要求唯一命中；为 `True` 时替换全部命中 |

**返回：**成功返回 `None`。

| 命中情况 | 行为 |
| --- | --- |
| 零处命中 | 抛出 `NotFoundError`，包括 `all=True` 的情况 |
| 一处命中 | 替换该处 |
| 多处命中且 `all=False` | 抛出 `AmbiguousMatchError` |
| 多处命中且 `all=True` | 替换全部命中 |

仅替换正文，不包含页眉与页脚（如需同步替换页眉/页脚，请配合 [版式与页码指南](layout.md) 中的 `read_header`/`set_header`、`read_footer`/`set_footer`）。查找词含首尾空白时，按命中的字符区间从后向前替换。多处替换进行到一半时如遇失败，请重新读取确认已生效的内容。

```python
doc.replace("旧术语", "新术语")
doc.replace("待统一术语", "统一术语", all=True)
doc.replace("待删除文字", "")
```

### 4.2 `insert`：插入新段落

```text
insert(
    text: str,
    *,
    after: int | None = None,
    before: int | None = None,
    paragraph: ParagraphFormat | None = None,
    character: CharacterFormat | None = None,
) -> None
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | `str` | 是 | 无 | 非空插入文字；其中的换行形成新段落 |
| `after` | `int` 或 `None` | 否 | `None` | 在指定段落索引之后插入；索引从 `0` 开始 |
| `before` | `int` 或 `None` | 否 | `None` | 在指定段落索引之前插入；索引从 `0` 开始 |
| `paragraph` | `ParagraphFormat` 或 `None` | 否 | `None` | 应用于所有新增段落的显式段落格式 |
| `character` | `CharacterFormat` 或 `None` | 否 | `None` | 应用于所有新增段落的显式字符格式 |

**返回：**成功返回 `None`，不返回新增段落的索引或范围。

`before` 和 `after` 互斥，两者均未指定时默认追加到文尾。
文字中使用普通换行 `\n` 分段，连续换行和末尾换行形成的空段落会保留。空字符串不合法；仅含换行的非空字符串可用于插入空段落。
新增段落完整继承锚点段落的格式，包括段落样式、大纲级别和字符格式。
锚点是 `before` 或 `after` 指定的段落；两者均未指定时为最后一段。用户没有指定格式时，禁止擅自改变插入内容的格式。
应选择与插入内容同类的相邻段落作锚点：插入正文时，用 `before=` 下一段正文或 `after=` 上一段正文；插入标题时，以相邻的同级标题为锚点。不要以标题为锚点插入正文，否则新段落也会成为标题。

```python
doc.insert("文首正文", before=0)
doc.insert("第一段之后的新正文", after=0)
doc.insert("第二段之前的新正文", before=1)
doc.insert("新增第一段\n新增第二段")  # 默认追加到文尾
doc.insert(
    "带指定格式的新正文",
    paragraph=cowrite_docx.ParagraphFormat(alignment="left"),
    character=cowrite_docx.CharacterFormat(font_size_pt=12, bold=True),
)
```

### 4.3 `update_text`：更新段落或选区文字

```text
update_text(target: int | TextRange, text: str, *, expected_text: str | None = None) -> None
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `target` | `int` 或 `TextRange` | 是 | 无 | 从 `0` 开始的段落索引，或读取、搜索返回的选区 |
| `text` | `str` | 是 | 无 | 更新后的纯文字；允许空字符串 |
| `expected_text` | `str` 或 `None` | 否 | `None` | 写入前比对的原文字；不匹配时抛出 `ConflictError`，本次不执行写入 |

**返回：**成功返回 `None`。

段落目标更新该段正文；普通换行 `\n` 可将它拆为多段。`update_text(index, "")` 清空文字并保留空段。选区目标替换指定文字，支持跨段更新；全文或末段选区也可直接更新，文档结尾由封装自动维护。
为保留格式，只改写发生变化的文字。未改动的文字保留自己的字体、字号、加粗、颜色等字符格式；新增/替换文字按写入点继承格式，紧邻改动处的少量文字可能随改动一同改写。混合格式文字整体改写时，没有逐字对应的格式映射保证。拆段或合段时，段落格式由底层编辑行为继承。
`expected_text` 直接传入原正文或 `read_paragraph().text`；比较时统一换行形式，其余文字和空白精确匹配。
多片段更新不是事务，后续写入失败时不自动回滚或重试，需重新读取现状。

```python
doc.update_text(3, "更新后的段落文字")
paragraph = doc.read_paragraph(3)
doc.update_text(3, new_text, expected_text=paragraph.text)

selection = doc.find("待扩写的原文")[0]  # 调用方先确认命中唯一
doc.update_text(selection, expanded_text, expected_text="待扩写的原文")
```

### 4.4 `delete`：删除选区或完整段落

```text
delete(target: int | TextRange, *, expected_text: str | None = None) -> None
```

`target` 和 `expected_text` 的类型与约定同 `update_text()`。成功返回 `None`。

整数目标会删除完整段落，`TextRange` 目标删除选中文字；覆盖全文的选区会清空正文，并保留一个空段落。文档结尾自动维护。
文档至少保留一个段落，按索引删除唯一段落会在写入前抛出 `CapabilityError`。清空唯一段落的内容可使用 `update_text(index, "")`。

```python
doc.delete(3)
doc.delete(selection, expected_text=selected_text)
```

### 4.5 `insert_inline`：在光标处插入文字

```text
insert_inline(text: str, *, at: int) -> None
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `text` | `str` | 是 | 无 | 非空单行文字；多段文字使用 `insert()` 或 `update_text()` |
| `at` | `int` | 是 | 无 | 插入位置，使用读取或搜索返回的范围端点 |

**返回：**成功返回 `None`。不创建新段落，新增文字按插入点继承字符格式。

```python
selection = doc.find("插入位置前的唯一文字")[0]
doc.insert_inline("补充说明", at=selection.end)
```

编辑选区时直接使用读取、搜索返回的位置；不要用全文字符串的下标推算文档位置。

### 4.6 插入和读取可编辑公式

用户要求可编辑公式时，使用 `insert_formula(latex, ...)`，只传 LaTeX 数学表达式。使用 Python 原始字符串 `r"..."`，避免反斜杠被转义。上下标用 `_`、`^` 和花括号。

```python
# 以下为四个独立示例。段落索引从 0 开始，每次插入后重新定位后续目标。
formula = doc.insert_formula(r"S = \sum_{i=1}^{n} a_i", after=5)
doc.insert_formula(r"A = \frac{x_1+x_2}{2}", before=2)
doc.insert_formula(r"c = \sqrt{a^2+b^2}", after=3)
doc.insert_formula(r"M = \begin{bmatrix}a & b \\ c & d\end{bmatrix}")
print(doc.list_formulas())
```

| 插入位置 | 参数 |
|---|---|
| 指定正文段落后另起一段 | `after=i` |
| 指定正文段落前另起一段 | `before=i` |
| 在已有段落末尾插入 | `paragraph_index=i`，引擎可能自动换行，段尾已有公式时改用独立段落 |
| 追加到文末 | 省略位置参数，末段为空时复用该段 |

三个位置参数互斥。插入后索引和字符范围可能变化，继续编辑前重新定位。`list_formulas()` 返回按顺序排列的 `FormulaInfo`，包含 0-based 的 `index`、`paragraph_index`、文字 `text`、字符范围 `range` 和 `math_type`（0 独立，1 行内）。

支持常用上下标、求和、乘积、积分、分式、根式、矩阵和部分希腊字母与运算符。复合求和项请用花括号分组。矩阵用 `&` 分列、`\\` 分行，支持 `matrix`、`pmatrix`、`bmatrix`、`Bmatrix` 和 `vmatrix`。不执行任意 TeX，未支持的命令会在写入前报错，不得回退为普通文字或自行执行 JSAPI。

成功返回的对象已经过回读校验。列表的 `text` 是 WPS 读取的数学元素文字，可能含结构分隔符，并非 LaTeX 源码。若写入报错，先核对公式列表及目标段落，禁止盲目重试或批量删除已有公式。

## 5. 格式读写

格式接口面向正文，目标可以是段落索引或字符范围。

| 目标 | 读取段落格式 | 读取字符格式 | 设置段落格式 | 设置字符格式 |
| --- | --- | --- | --- | --- |
| 段落索引 `int` | 该段落 | 该段落的字符格式信息 | 该段落 | 该段落中的文字 |
| `TextRange` | 不支持 | 所选字符范围的格式信息 | 选区涉及的段落 | 所选字符 |

### 5.1 `get_format`：读取格式

```text
get_format(
    target: int | TextRange,
    *,
    kind: Literal["paragraph", "character"],
) -> FormatReading
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `target` | `int` 或 `TextRange` | 是 | 无 | 段落索引或正文字符范围；`kind="paragraph"` 时只能使用段落索引 |
| `kind` | `"paragraph"`、`"character"` | 是 | 无 | 读取段落格式或字符格式 |

**返回：**`FormatReading`，包含查询类型 `kind`、查询目标 `target` 和格式字段映射 `values`。字段与取值见 6.6。

只返回当前可获得的字段；缺失字段会省略，`values` 也可能为空。明确识别到混合状态时，相应字段可返回 `"mixed"`；缺失不等同于 `False`、`0` 或默认值。不返回完整的逐段字符格式片段列表。

```python
paragraph_format = doc.get_format(0, kind="paragraph")
font_format = doc.get_format(0, kind="character")
bold = font_format.values.get("bold")  # True、False、"mixed" 或 None
```

### 5.2 `set_format`：局部设置格式

```text
set_format(
    target: int | TextRange,
    *,
    paragraph: ParagraphFormat | None = None,
    character: CharacterFormat | None = None,
) -> None
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `target` | `int` 或 `TextRange` | 是 | 无 | 段落索引或正文字符范围，作用范围见本节表格 |
| `paragraph` | `ParagraphFormat` 或 `None` | 条件必填 | `None` | 段落格式补丁（含分页控制） |
| `character` | `CharacterFormat` 或 `None` | 条件必填 | `None` | 字符格式补丁 |

`paragraph` 与 `character` 可单独提供，也可同时提供；合计必须至少包含一个值不为 `None` 的格式字段。

**返回：**成功返回 `None`。未传入或值为 `None` 的字段保持原样。

```python
# 设置小标题与下段同页、段中不分页
doc.set_format(
    3,
    paragraph=cowrite_docx.ParagraphFormat(
        keep_with_next=True,
        keep_together=True,
        space_before_pt=12,
    ),
    character=cowrite_docx.CharacterFormat(font_family="黑体", font_size_pt=14, bold=True),
)
```

### 5.3 设置与查询单个段落的四边框

```python
# begin、end 取自当前文档的选区。若直接操作第 2 段，可将 target 设为 1。
target = cowrite_docx.TextRange(begin, end)
doc.set_paragraph_border(target, line_style="double", color="#FF0000")
borders = doc.get_paragraph_border(target)
print(borders)
```

| 参数 | 含义与取值 |
| --- | --- |
| `target` | 从 0 开始的段落索引，或位于同一段的非空 `TextRange(start, end)`。只选中部分文字也会设置整段。允许包含该段末尾的段落标记。跨段或无法定位时停止写入。 |
| `line_style` | `"single"` 单实线（默认）、`"double"` 双实线、`"dotted"` 点线、`"dashed"` 短间隔虚线、`"triple"` 三实线。 |
| `color` | 可选，六位十六进制 `#RRGGBB`。红色 `"#FF0000"`，蓝色 `"#0000FF"`，黑色 `"#000000"`。 |
| `line_width_pt` | 可选，单位为磅。支持 0.25、0.5、0.75、1、1.5、2.25、3、4.5、6。例如 1 磅传 `line_width_pt=1`。 |

除 `target` 外均用关键字传参。用户未指定颜色或线宽时省略对应参数，由文档引擎决定实际值。若只提供文字，先确认唯一命中，再用对应范围。不要默认选取多个匹配中的第一处。

设置成功返回 `None`。写完调用 `get_paragraph_border(target)`，核对 `top`（上）、`left`（左）、`bottom`（下）、`right`（右）四项是否都满足用户要求。每项包含 `line_style`、`color` 和 `line_width_pt`。无边框时线型为 `"none"`，未知线型保留原始编号。自动色为 `"auto"`，无法确定的线宽为 `None`。


## 6. 公共类型与完整字段

### 6.1 `TextRange`：正文字符范围

```text
TextRange(start: int, end: int) -> TextRange
```

| 参数 / 属性 | 类型 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- | --- |
| `start` | `int` | 是 | 无 | 起始偏移，包含此位置；必须大于等于 `0` |
| `end` | `int` | 是 | 无 | 结束偏移，不包含此位置；必须大于 `start` |

### 6.2 `ParagraphInfo`：段落读取结果

| 属性 | 类型 | 说明 |
| --- | --- | --- |
| `index` | `int` | 从 `0` 开始的段落索引 |
| `text` | `str` | 段落正文，可直接传给编辑接口；空段返回 `""` |
| `range` | `TextRange` 或 `None` | 仅覆盖正文文字的范围；空段或不可定位时为 `None` |
| `level` | `int` 或 `None` | 大纲级别：`0` 表示正文，`1` 至 `9` 表示标题级别；无法读取时为 `None` |
| `style` | `str` 或 `None` | 段落样式名，例如 `"正文"`、`"标题 1"`；无法读取时为 `None` |

### 6.3 `LineSpacing`：行距参数

```text
LineSpacing(mode: SpacingMode, value: float | None = None) -> LineSpacing
```

| `mode` | 含义 | `value` 要求 | 示例 |
| --- | --- | --- | --- |
| `"single"` | 单倍行距 | 不传或为 `None` | `cowrite_docx.LineSpacing("single")` |
| `"one_and_half"` | 1.5 倍行距 | 不传或为 `None` | `cowrite_docx.LineSpacing("one_and_half")` |
| `"double"` | 双倍行距 | 不传或为 `None` | `cowrite_docx.LineSpacing("double")` |
| `"at_least"` | 最小行距 | 必填，磅数，大于 `0` | `cowrite_docx.LineSpacing("at_least", 18)` |
| `"exact"` | 固定行距 | 必填，磅数，大于 `0` | `cowrite_docx.LineSpacing("exact", 20)` |
| `"multiple"` | 指定倍数 | 必填，倍率，大于 `0` | `cowrite_docx.LineSpacing("multiple", 1.25)` |

### 6.4 `ParagraphFormat`：段落格式参数

以下字段均为可选参数，默认值均为 `None`。创建后返回 `ParagraphFormat` 对象，用于 `insert()` 或 `set_format()` 的 `paragraph` 参数。

| 参数 | 类型 | 默认值 | 说明与取值 |
| --- | --- | --- | --- |
| `alignment` | `str` 或 `None` | `None` | 对齐方式：`"left"` / `"center"` / `"right"` / `"justify"` / `"distributed"` |
| `left_indent_pt` | `float` 或 `None` | `None` | 左缩进，磅；允许正数、负数和 `0` |
| `right_indent_pt` | `float` 或 `None` | `None` | 右缩进，磅；允许正数、负数和 `0` |
| `first_line_indent_pt` | `float` 或 `None` | `None` | 首行缩进，磅；负值表示悬挂缩进，`0` 表示归零 |
| `space_before_pt` | `float` 或 `None` | `None` | 段前间距，磅；大于等于 `0` |
| `space_after_pt` | `float` 或 `None` | `None` | 段后间距，磅；大于等于 `0` |
| `line_spacing` | `LineSpacing` 或 `None` | `None` | 行距设置，见 6.3 |
| `keep_with_next` | `bool` 或 `None` | `None` | 是否与下一段同页（常用于小标题防孤立在页尾） |
| `keep_together` | `bool` 或 `None` | `None` | 是否段中不分页 |
| `page_break_before` | `bool` 或 `None` | `None` | 是否段前分页 |
| `widow_control` | `bool` 或 `None` | `None` | 是否启用孤行控制 |

### 6.5 `CharacterFormat`：字符格式参数

以下字段均为可选参数，默认值均为 `None`。创建后返回 `CharacterFormat` 对象，用于 `insert()`、`set_format()` 或 `set_note_font()`。

| 参数 | 类型 | 默认值 | 说明与取值 |
| --- | --- | --- | --- |
| `font_family` | `str` 或 `None` | `None` | 非空字体名称，例如 `"宋体"` |
| `font_size_pt` | `float` 或 `None` | `None` | 字号，磅；大于 `0` |
| `bold` | `bool` 或 `None` | `None` | 是否加粗 |
| `italic` | `bool` 或 `None` | `None` | 是否斜体 |
| `underline` | `str` 或 `None` | `None` | `"none"` / `"single"` / `"words"` / `"double"` / `"dotted"` / `"thick"` / `"dashed"` / `"dot_dash"` / `"wavy"` |
| `strike_through` | `bool` 或 `None` | `None` | 是否单删除线 |
| `double_strike_through` | `bool` 或 `None` | `None` | 是否双删除线 |
| `superscript` | `bool` 或 `None` | `None` | 是否上标 |
| `subscript` | `bool` 或 `None` | `None` | 是否下标 |
| `color` | `str` 或 `None` | `None` | 字色：`#RRGGBB` 或 `"auto"` |
| `highlight` | `str` 或 `None` | `None` | 高亮：16 种预设色（见下表）或 `"none"` |
| `character_spacing_pt` | `float` 或 `None` | `None` | 字符间距，磅；正值加宽、负值紧缩，`0` 表示正常间距 |
| `scale_percent` | `float` 或 `None` | `None` | 字符宽度缩放百分数；大于 `0`，`100` 表示原始宽度 |

高亮支持以下 16 种颜色及 `"none"`，其他 RGB 高亮色会抛出 `CapabilityError`：

| 高亮颜色 | 值 | 高亮颜色 | 值 |
| --- | --- | --- | --- |
| 黑色 | `#000000` | 蓝色 | `#0000FF` |
| 青色 | `#00FFFF` | 亮绿色 | `#00FF00` |
| 洋红色 | `#FF00FF` | 红色 | `#FF0000` |
| 黄色 | `#FFFF00` | 白色 | `#FFFFFF` |
| 深蓝色 | `#000080` | 蓝绿色 | `#008080` |
| 深绿色 | `#008000` | 紫色 | `#800080` |
| 深红色 | `#800000` | 橄榄色 | `#808000` |
| 灰色 | `#808080` | 浅灰色 | `#C0C0C0` |

### 6.6 `FormatReading`：格式读取结果

| 属性 | 类型 | 说明 |
| --- | --- | --- |
| `kind` | `"paragraph"`、`"character"` | 本次查询的格式类别 |
| `target` | `int` 或 `TextRange` | 本次查询使用的目标 |
| `values` | `Mapping[str, str \| int \| float \| bool]` | 实际可获得的格式字段；未提供的字段省略，可能为空映射 |

- `kind="paragraph"` 可能包含：`alignment`、`left_indent_pt`、`right_indent_pt`、`first_line_indent_pt`、`space_before_pt`、`space_after_pt`、`line_spacing_pt`（只读磅值）、`outline_level`（只读）、`keep_with_next`、`keep_together`、`page_break_before`、`widow_control`。
- `kind="character"` 可能包含：`font_family`、`font_size_pt`、`bold`、`italic`、`underline`、`strike_through`、`double_strike_through`、`superscript`、`subscript`、`color`、`highlight`、`character_spacing_pt`、`scale_percent`。
- 布尔与颜色字段在混合状态下可返回 `"mixed"`（不能作为写入值）。

## 7. 异常说明

| 异常 | 含义 |
| --- | --- |
| `DocumentError` | 文档操作异常的公共基类，可用于统一捕获下列异常 |
| `InvalidArgumentError` | 参数类型、取值、索引或范围不合法；也属于 `ValueError` |
| `NotFoundError` | 替换或指定对象查找未命中；`find()` 未命中仍返回空列表 |
| `AmbiguousMatchError` | 默认替换遇到多处命中，需要显式设置 `all=True` |
| `ConflictError` | 当前目标文字与 `expected_text` 不一致，本次修改尚未写入 |
| `CapabilityError` | 请求超出支持范围（含当前服务端暂不支持文字 JSAPI 等），或无法可靠定位目标 |
| `CLIError` | 文档访问、认证、连接或操作请求失败 |
