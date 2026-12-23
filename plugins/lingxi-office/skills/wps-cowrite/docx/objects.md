# DOCX 图片、浮动 OLE、脚注/尾注与列表指南

本篇说明 `cowrite_docx.Document` 的图片插入与替换、脚注/尾注管理以及列表与多级编号能力。初始化与通用约定见 [DOCX 主指南](guide.md)。

> **索引约定**：段落索引、内联图索引、脚注/尾注索引 **全部从 `0` 开始**（0-based）；列表级别 `level` 为 `1` 至 `9`。

## 1. 能力总览

| 分类 | 接口 | 用途 |
| --- | --- | --- |
| 图片 | `list_images`、`insert_image`、`resize_image`、`set_image_wrap`、`delete_image`、`replace_image` | 列出图片（含浮动图）、插图、改尺寸、设环绕、删图与一键换图 |
| 浮动 OLE | `list_ole_objects`、`delete_ole_object` | 列出浮动嵌入式对象，按最新快照删除单个对象 |
| 脚注 / 尾注 | `list_notes`、`insert_note`、`update_note`、`delete_note`、`set_note_font` | 列出、按段落/选区插入、修改文字、删除及设置脚注字体 |
| 列表与多级编号 | `apply_list`、`set_list_number_format`、`restart_list`、`remove_list`、`list_blocks`、`read_list_info` | 应用项目符号/编号/多级列表、自定义编号格式、重新编号、移除与查询 |

---

## 2. 图片与浮动 OLE 操作

文档中看起来像图片的内容可能是嵌入的工作簿等 OLE 对象。`list_images()` 只列图片。用户指定的对象未列出时，先调用 `list_ole_objects()` 核对。普通图片用下方图片接口，浮动 OLE 按 2.4 处理。

### 2.1 `list_images` 与 `ImageInfo`

```text
list_images(*, include_floating: bool = True) -> list[ImageInfo]
```

`ImageInfo` 属性：

| 属性 | 类型 | 说明 |
| --- | --- | --- |
| `id` | `str` | 统一标识：内联图为 `"inline:<0-based>"`，环绕后的浮动图为 `"shape:<item>"` |
| `kind` | `"inline"` \| `"floating"` | 内联图片或浮动图片 |
| `index` | `int` | 同类型内的 0-based 序号 |
| `paragraph_index` | `int` \| `None` | 所在段落或锚点段落（0-based） |
| `width_pt` / `height_pt` | `float` \| `None` | 宽度、高度（磅） |
| `name` / `title` | `str` \| `None` | 浮动图名称或内联图标题 |
| `range` | `TextRange` \| `None` | 内联图在正文中的字符区间 |

后续 `resize_image`、`set_image_wrap`、`delete_image`、`replace_image` 的 `target` 参数均可传入：
- `list_images()` 返回的 `ImageInfo` 对象（**推荐**）；
- 统一 `id` 字符串（如 `"inline:0"`、`"shape:1"` 或浮动图名称如 `"Picture 1"`）；
- `int`（0-based 内联图序号）。

> **重要提示**：插入、删除或把内联图改为环绕模式后，图片序号与类型会发生变化（内联图设非 `"inline"` 环绕后会变为浮动图 `shape:*`）。每次连续操作前请重新调用 `list_images()` 获取最新对象。

### 2.2 `insert_image`：插入图片

```text
insert_image(
    source: str,
    *,
    after: int | None = None,
    before: int | None = None,
    target: TextRange | None = None,
    width_pt: float | None = None,
    height_pt: float | None = None,
) -> None
```

- `source`：支持**本地图片路径**（PNG / JPEG / GIF / BMP / WebP，≤ 10 MB，不支持 SVG；内部自动上传为可用直链，并在主链路不可用时回退文档附件上传）或 `http(s)://` 图片 URL。
- `after` / `before` / `target` 三者互斥；全部省略时追加到文档末尾。
- `width_pt` / `height_pt` 省略时按原图比例派生；内核按 `0.75 pt` 栅格对齐，回读允许 ±0.75 pt 偏差。

### 2.3 `resize_image`、`set_image_wrap`、`delete_image`、`replace_image`

```text
resize_image(
    target: ImageTarget,
    *,
    width_pt: float | None = None,
    height_pt: float | None = None,
    lock_aspect_ratio: bool | None = None,
) -> None

set_image_wrap(target: ImageTarget, wrap: ImageWrap) -> None
delete_image(target: ImageTarget) -> None

replace_image(
    target: ImageTarget,
    source: str,
    *,
    keep_size: bool = True,
    width_pt: float | None = None,
    height_pt: float | None = None,
) -> None
```

- `wrap` 允许值：`"inline"`（嵌入型）、`"square"`（四周型）、`"tight"`（紧密型）、`"through"`（穿越型）、`"top_bottom"`（上下型）、`"behind"`（衬于文字下方）、`"front"`（浮于文字上方）、`"none"`（无环绕）。
- `replace_image` 会**先校验并上传新图**再删除旧图，避免新图异常导致旧图误删；`keep_size=True` 时自动继承旧图宽高（显式传入 `width_pt`/`height_pt` 时以显式值为准）。

```python
# 插入架构图并调整尺寸
doc.insert_image("/path/to/arch_v1.png", after=5, width_pt=360)

# 查找并替换已有图片（保持原尺寸）
imgs = doc.list_images()
if imgs:
    doc.replace_image(imgs[0], "/path/to/arch_v2.png", keep_size=True)
```

### 2.4 删除浮动嵌入式 OLE

`list_ole_objects() -> list[OleObjectInfo]` 仅列出 `Shapes` 中类型 7 的嵌入对象，不含链接对象或内联对象。每项含 `id`、`name` 和可选的 `left_pt`、`top_pt`、`width_pt`、`height_pt`。位置是形状的相对坐标，不能仅凭坐标推断页码。

删除会移除嵌入内容。仅在用户明确要求移除该对象且目标唯一时执行。用刚查询到的对象调用 `delete_ole_object(target)`，不能传裸序号或自行构造对象。

```python
# 示例中的名称应替换成已核对的目标名称
matches = [obj for obj in doc.list_ole_objects() if obj.name == "Object 6"]
if len(matches) != 1:
    raise ValueError("无法唯一定位待删除的嵌入对象")
doc.delete_ole_object(matches[0])
```

接口写前重新核对目标，写后检查删除回执和剩余形状。形状编号会重排。遇到错误先重新查询，禁止按旧编号重试、批量删除、隐藏对象或叠放图片。若用户要求换图并保留原布局，当前 `replace_image` 只支持普通图片，不能先删掉 OLE 再尝试补图。

---

## 3. 脚注与尾注

所有注释接口通过 `kind: Literal["footnote", "endnote"] = "footnote"` 统一操作。

```text
list_notes(*, kind: NoteKind = "footnote") -> list[NoteInfo]
insert_note(target: int | TextRange, text: str, *, kind: NoteKind = "footnote") -> NoteInfo
update_note(index: int, text: str, *, kind: NoteKind = "footnote") -> None
delete_note(index: int, *, kind: NoteKind = "footnote") -> None
set_note_font(index: int, character: CharacterFormat, *, kind: NoteKind = "footnote") -> None
```

- `NoteInfo` 属性：`index`（0-based）、`kind`、`text`、`range`（引用标记在正文中的 `TextRange`）。
- `insert_note` 的 `target` 支持段落索引 `int`（插在段尾）或 `TextRange`（插在选区末尾），返回新建的 `NoteInfo`。
- `set_note_font` 仅支持 `kind="footnote"`（传入 `"endnote"` 将抛出 `CapabilityError`）；支持字段为 `font_family`、`font_size_pt`、`bold`、`italic`、`underline`、`strike_through`、`color`（`color` 仅支持主指南中的 16 种预设色或 `"auto"`）。

```python
# 给包含“同比增长 30%”的区间添加脚注并设置小五号宋体
hits = doc.find("同比增长 30%")
note = doc.insert_note(hits[0], "数据来源：2026 年度财务审计报告", kind="footnote")
doc.set_note_font(note.index, cowrite_docx.CharacterFormat(font_family="宋体", font_size_pt=9))

# 修改与删除
doc.update_note(note.index, "数据来源：2026 年度经审计财务报告")
```

---

## 4. 列表与多级编号

### 4.1 `apply_list`：应用列表或多级编号

```text
apply_list(
    paragraphs: Sequence[int | tuple[int, int]],
    *,
    style: ListStyle = "decimal_outline",
    template_index: int | None = None,
    continue_previous: bool | None = None,
) -> list[ListInfo]
```

- `paragraphs`：传纯段落索引列表（如 `[4, 5, 6]`，默认全部 1 级）或 `(段落索引, 级别 1-9)` 元组列表（如 `[(4, 1), (5, 2), (6, 3)]`）。
- **必须把同一连续列表的所有段落放在同一次 `apply_list()` 调用里**，以保证多级编号自动续接。
- 常用预设 `style`：

| `style` | 实际编号效果（1 / 2 / 3 级示例） |
| --- | --- |
| `"decimal_outline"`（默认） | `1.` / `1.1.` / `1.1.1.` |
| `"chinese_outline"` | `一、` / `（一）` / `1．` |
| `"chinese_number_outline"` | `一、` / `1．` / `（1）` |
| `"paren_outline"` | `（一）` / `1．` / `（1）` |
| `"chapter_outline"` | `第一章 ` / `一、` / `1．` |
| `"bullet"` | 圆点项目符号（●） |
| `"number"` | 常规单级数字编号（`1.` / `2.` / `3.`） |
| `"chinese_number"` | 单级中文数字编号（`一、` / `二、` / `三、`） |

```python
# 把第 4、5、6 段设为 1. / 1.1. / 1.1.1. 三级编号
res = doc.apply_list([(4, 1), (5, 2), (6, 3)], style="decimal_outline")
```

### 4.2 自定义编号格式、重新编号、移除与查询

```text
set_list_number_format(
    paragraph: int,
    *,
    number_format: str,
    number_style: ListNumberStyle | int = "arabic",
    level: int = 1,
    font_family: str | None = None,
) -> None

restart_list(paragraph: int) -> None
remove_list(target: int | TextRange) -> None
list_blocks() -> list[ListBlock]
read_list_info(paragraph: int) -> ListInfo
```

- `number_style` 支持预设：`"arabic"`、`"upper_roman"`、`"lower_roman"`、`"upper_letter"`、`"lower_letter"`、`"chinese"`（中文数字一二三）、`"chinese_legal"`（壹贰叁）、`"circled"`（带圈数字）、`"bullet"`，也接受非负整数枚举值。
- `number_format` 中的 `%1`、`%2` 表示第 1 级、第 2 级编号占位符（如 `"%1、"` 生成“一、”，“%1.%2” 生成“1.1”）。

```python
# 将第 4 段所在列表 1 级改为中文“一、二、三”
doc.set_list_number_format(4, number_style="chinese", number_format="%1、", level=1)

# 从第 7 段重新从 1 开始编号
doc.restart_list(7)

# 移除第 8 段的列表格式
doc.remove_list(8)
```
