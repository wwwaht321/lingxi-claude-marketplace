# DOCX 表格编辑指南

本篇说明 `cowrite_docx.Document` 的表格读写、新建、行列增删及单元格合并/拆分能力。初始化与通用约定见 [DOCX 主指南](guide.md)。

> **索引约定**：`table_index`、行号 `row`、列号 `col` **全部从 `0` 开始**（0-based）。

## 1. 能力总览

| 接口 | 用途 |
| --- | --- |
| `table_count()` | 查询文档中的表格总数 |
| `read_table(table_index)` | 读取表格行列数及各行单元格文本 |
| `create_table(rows, cols, ...)` | 在指定正文段落前后或文末建表，支持表题、表头、数据与边框 |
| `update_table_cell(table_index, row, col, text)` | 更新或清空单个单元格文字 |
| `update_table_row(table_index, row, values, ...)` | 批量更新指定行的连续单元格文字 |
| `insert_table_row(table_index, ...)` | 插入行（支持 `before`/`after`/表尾追加），可选同时填内容 |
| `delete_table_row(table_index, row)` | 删除指定行 |
| `insert_table_column(table_index, ...)` | 插入列（支持 `before`/`after`/最右追加），可选同时填内容 |
| `delete_table_column(table_index, col)` | 删除指定列 |
| `merge_table_cells(table_index, start_row, start_col, end_row, end_col)` | 合并矩形区域单元格 |
| `split_table_cell(table_index, row, col, rows=..., cols=...)` | 拆分单个单元格为多行多列 |

## 2. 读取与新建表格

### 2.1 `table_count` 与 `read_table`

```text
table_count() -> int
read_table(table_index: int) -> TableInfo
```

`TableInfo` 属性：

| 属性 | 类型 | 说明 |
| --- | --- | --- |
| `index` | `int` | 0-based 表格索引 |
| `rows` | `int` | 行数 |
| `cols` | `int` | 列数 |
| `cells` | `tuple[tuple[str, ...], ...]` | 按行排列的单元格纯文本（`create_table` 返回值中 `cells` 为空元组） |

```python
print("表格总数:", doc.table_count())
table = doc.read_table(0)
print(table)
```

### 2.2 `create_table`：按段落定位建表或追加到文末

```text
create_table(
    rows: int,
    cols: int,
    *,
    before: int | None = None,
    after: int | None = None,
    headers: Sequence[str] | None = None,
    data: Sequence[Sequence[str]] | None = None,
    caption: str | None = None,
    borders: bool = True,
) -> TableInfo
```

- `rows`、`cols` 须为正整数；传入 `headers` 时其长度须等于 `cols`，传入 `data` 时每行长度须等于 `cols`，且 `(1 if headers else 0) + len(data) <= rows`。
- `before` 和 `after` 二选一，传入当前正文段落的 0-based 索引，空段落也计数。省略时追加到文末。定位建表的表题须为单行。
- 用户要求在选区后建表时，用 `read_paragraphs()` 的范围定位选区覆盖的最后一段，传 `after`。选区为左闭右开区间，结束位置正好落在下一段开头时，不包含下一段。选区前建表传首段的 `before`。不得用首个同名段落代替目标或擅自改为文末追加。
- 表头计入总行数，缺少的行自动补空。返回 `TableInfo` 含核实后的表格索引和行列数。插入后段落和已有表格索引可能变化，继续编辑前重新读取。
- 重复文本、空段落等无法直接定位时，会临时插入唯一标记并在建表后清理。若报错，先回读位置、表题及表格数量，不能直接重试或按序号删除已有表格。

```python
# 选区覆盖的最后一个段落已确定为 selected_last，保留后面的正文和空段落。
tbl = doc.create_table(
    3, 4, after=selected_last.index,
    headers=["序号", "操作项", "完成情况", "备注"],
)
print(doc.read_table(tbl.index))
```

```python
tbl = doc.create_table(
    3,
    3,
    caption="表1 预算表",
    headers=["项目", "Q1", "Q2"],
    data=[["研发", "120", "150"], ["市场", "80", "95"]],
    borders=True,
)
```

## 3. 单元格与整行写入

### 3.1 `update_table_cell`

```text
update_table_cell(table_index: int, row: int, col: int, text: str) -> None
```

`text=""` 时清空该单元格文字。

### 3.2 `update_table_row`

```text
update_table_row(
    table_index: int,
    row: int,
    values: Sequence[str],
    *,
    start_col: int = 0,
) -> None
```

从第 `start_col` 列起依次写入 `values` 中的各格文本。

```python
doc.update_table_cell(0, 1, 1, "130")
doc.update_table_row(0, 2, ["市场部", "85", "100"])
```

## 4. 行列增删

### 4.1 `insert_table_row` / `delete_table_row`

```text
insert_table_row(
    table_index: int,
    *,
    after: int | None = None,
    before: int | None = None,
    values: Sequence[str] | None = None,
) -> int

delete_table_row(table_index: int, row: int) -> None
```

- `before` 与 `after` 互斥；均省略时追加到表格末尾。
- 返回新插入行的 0-based 行索引；传入 `values` 时会在插入后立即填充该行单元格。

```python
# 在预算表末尾加一行“合计”并填入数据
new_row = doc.insert_table_row(0, values=["合计", "215", "250"])

# 在第 0 行前插入一行总标题
title_row = doc.insert_table_row(0, before=0, values=["2026 年度预算"])

# 删除最后一行
doc.delete_table_row(0, new_row)
```

### 4.2 `insert_table_column` / `delete_table_column`

```text
insert_table_column(
    table_index: int,
    *,
    after: int | None = None,
    before: int | None = None,
    values: Sequence[str] | None = None,
) -> int

delete_table_column(table_index: int, col: int) -> None
```

- `before` 与 `after` 互斥；均省略时追加到最右侧。
- 返回新插入列的 0-based 列索引；传入 `values` 时按行从第 0 行起依次填充。

## 5. 合并与拆分单元格

### 5.1 `merge_table_cells`

```text
merge_table_cells(
    table_index: int,
    start_row: int,
    start_col: int,
    end_row: int,
    end_col: int,
) -> None
```

合并 `[start_row..end_row, start_col..end_col]`（两端均包含，0-based）的矩形单元格区域，至少覆盖 2 个单元格。

```python
# 把第 0 行前 3 个单元格合并
doc.merge_table_cells(0, 0, 0, 0, 2)
```

### 5.2 `split_table_cell`

```text
split_table_cell(
    table_index: int,
    row: int,
    col: int,
    *,
    rows: int = 1,
    cols: int = 1,
) -> None
```

将指定单元格拆分为 `rows` 行 `cols` 列（要求 `rows * cols > 1`）。

```python
# 将第 0 行第 0 列拆分为 1 行 3 列
doc.split_table_cell(0, 0, 0, rows=1, cols=3)
```

## 6. 操作注意事项

- **批量增删行列从后向前执行**：删除多行或多列时，按索引从大到小删除，避免前面删除导致后续索引偏移。
- **合并/拆分后重读表结构**：`merge_table_cells` 和 `split_table_cell` 会改变该行的实际单元格数量；后续若需继续编辑该行或邻近单元格，先调用 `read_table(table_index)` 核对现状。
- **正文文本接口不用于改表结构**：表格内增删行列或修改单元格请使用本篇表格接口，不要用 `update_text()` / `delete()` 直接修改包含表格标记的段落。
