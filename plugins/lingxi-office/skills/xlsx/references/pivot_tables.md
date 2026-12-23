# 数据透视表

仅在用户明确要求创建、读取、刷新、修改或删除数据透视表时使用。不要因为源数据适合汇总就主动创建透视表。

实现位于 `scripts/pivot_ooxml.py`，通过 OOXML 写入标准 `pivotCache` / `pivotTable` 部件，并同时生成静态预览区域。加载方式：

运行环境需要 `openpyxl` 和 `lxml`；优先使用技能提供的 Python 运行时，不要在系统 Python 中另行复制透视表 XML。

```python
import os, sys
sys.path.insert(0, os.path.join(os.getenv("SKILL_PATH"), "xlsx", "scripts"))
from pivot_ooxml import (
    create_pivot_table, inspect_pivot_tables, sync_pivot_table,
    update_pivot_table, delete_pivot_table, clear_pivot_table,
)
```

## 接口

```python
create_pivot_table(path, *, source_sheet, source_range,
    row_fields=None, column_fields=None, value_fields,
    aggregations=None, page_fields=None, page_filters=None,
    pivot_sheet="透视表", pivot_name=None, pivot_location="A5",
    row_grand=True, column_grand=True, number_format=None,
    table_style="PivotStyleLight16", row_layout="outline",
    subtotal_location="bottom", merge_labels=False,
    grand_total_name="总计", value_captions=None,
    value_number_formats=None, sort_by=None,
    sort_order="descending")

inspect_pivot_tables(path, *, pivot_name=None, pivot_sheet=None) -> list[dict]
sync_pivot_table(path, *, pivot_name, pivot_sheet=None)
update_pivot_table(path, *, pivot_name, pivot_sheet=None, **fields)
delete_pivot_table(path, *, pivot_name, pivot_sheet=None)
clear_pivot_table(path, *, pivot_name, pivot_sheet=None)
```

`value_fields` 必填；`row_fields`、`column_fields`、`page_fields` 可为空。聚合支持 `sum`、`count`、`count_nums`、`average`、`max`、`min`、`product`、`stdev`、`var`，默认使用 `sum`。`value_captions`、`value_number_formats` 与值字段一一对应。暂不支持高级筛选、日期分组和计算字段。

筛选使用 `page_filters={字段: 值或值列表}`；日期筛选值可传 `date`、`datetime`、日期文本或 Excel 序列数。排序使用值字段 caption 配合 `sort_by` 和 `sort_order`（`ascending` / `descending`）；`sort_by` 仅在 `row_fields` 恰好包含一个字段时可用，无行字段或多个行字段时传入会报错。

示例：

```python
create_pivot_table(
    path, source_sheet="数据", source_range="A1:F100",
    pivot_sheet="透视", pivot_location="A5",
    row_fields=["销售人员"], value_fields=["销售额", "订单编号"],
    aggregations=["sum", "count"],
    value_captions=["销售额", "订单数"],
    page_fields=["订单状态"], page_filters={"订单状态": "已完成"},
    sort_by="销售额", sort_order="descending",
    value_number_formats=["¥#,##0", "#,##0"],
)
```

## 操作规则

- 透视表修改必须先复制用户文件，在副本上执行；除非用户明确要求，不直接覆盖原文件。
- 不要用 `openpyxl` 读取或编辑透视表对象，也不要手工解压读取内部结构；统一使用上述接口。普通预览单元格可用 `openpyxl` 验收。
- 创建后验收两部分：读取预览区域的数值、顺序和格式；再用 `inspect_pivot_tables` 核对数据源、字段、聚合、筛选和排序。
- `pivot_location` 指透视表主体左上角。存在筛选字段时，每个字段占用主体上方一行，并留一行分隔，完整占用范围不得覆盖源数据、其他单元格或透视表。创建或变更布局时遇到重叠会报错，应选择有足够空白的位置。
- `inspect_pivot_tables` 的 `style` 保留可回写的原始名称，`style_display` 提供展示名称，例如“透视表样式浅色 16”。构建时为表头、小计和总计设置足够的列宽与行高，交付前核对金额显示完整。
- `style_details` 提供标题、行列条纹等开关的中文描述；文件中保存了样式定义时，`elements` 列出表头、总计、条纹等区域的字体颜色、背景色、字体和边框，并附中文 `description`。RGB 直接显示色值，主题色、索引色及色调保留原始引用。仅有内置样式名称时，`color_status="unresolved"` 并通过 `color_note` 说明原因，不能仅根据名称断言具体颜色或已验证渲染效果。
- `sync_pivot_table` 只刷新创建时固定的源数据范围，不改变布局；固定范围内仅修改数据值时使用它。
- 新增数据超出固定范围，或字段增删、改名、调序时，删除旧透视表后按新范围重新创建。
- `update_pivot_table` 中传 `None` 保留原轴，传空列表清除该轴；`clear_pivot_table` 清空布局但保留对象与缓存。
- 同一工作表可放置多张透视表，但区域不得重叠；每张透视表使用独立缓存。
