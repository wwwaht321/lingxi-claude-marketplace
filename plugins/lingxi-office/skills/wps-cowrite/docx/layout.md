# DOCX 页面、分节、页眉页脚与页码指南

本篇说明 `cowrite_docx.Document` 的页面设置、分节与分页符、页眉页脚读写以及页码与分节编号能力。初始化与通用约定见 [DOCX 主指南](guide.md)。

> **约定**：节索引 `section` **从 `0` 开始**（0-based）；页面宽高、页边距与页眉页脚距离统一使用**磅（`pt`）**，厘米换算公式：`pt = cm * 28.35`（如 `2 cm ≈ 56.7 pt`，`2.54 cm = 72 pt`）。

## 1. 能力总览

| 分类 | 接口 | 用途 |
| --- | --- | --- |
| 分节与页面 | `section_count`、`get_page_setup`、`set_page_setup`、`insert_break` | 查节数、读写纸张方向/尺寸/边距、插入分节符或分页符 |
| 页眉页脚 | `read_header`、`read_footer`、`set_header`、`set_footer`、`remove_header_footer` | 读取、写入或移除指定节的页眉/页脚 |
| 页码与开关 | `set_header_footer_options`、`set_page_number` | 设置首页不同/奇偶页不同/分节断链、插入和配置页码及起始编号 |

## 2. 页面设置与分节

### 2.1 `section_count` 与 `get_page_setup`

```text
section_count() -> int
get_page_setup(*, section: int = 0) -> PageSetup
```

`PageSetup` 字段（全部为可选只读结果，长度单位 `pt`）：
`section`、`orientation`（`"portrait"` / `"landscape"`）、`page_width_pt`、`page_height_pt`、`top_margin_pt`、`bottom_margin_pt`、`left_margin_pt`、`right_margin_pt`、`header_distance_pt`、`footer_distance_pt`、`gutter_pt`、`different_first_page`、`different_odd_even`。

### 2.2 `set_page_setup`：修改页面设置

```text
set_page_setup(setup: PageSetupPatch, *, section: int = 0) -> None
```

`PageSetupPatch` 字段（均可选，至少提供一项）：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `orientation` | `"portrait"` \| `"landscape"` | 页面方向（纵向 / 横向） |
| `paper_size` | `"A4"` \| `"A3"` \| `"A5"` \| `"Letter"` \| `"Legal"` \| `"B5"` | 纸张预设，自动按当前或目标方向换算宽高 |
| `page_width_pt` / `page_height_pt` | `float` | 自定义页宽、页高（磅，优先于 `paper_size`） |
| `top_margin_pt` / `bottom_margin_pt` | `float` | 上、下页边距（磅，≥ 0） |
| `left_margin_pt` / `right_margin_pt` | `float` | 左、右页边距（磅，≥ 0） |
| `header_distance_pt` / `footer_distance_pt` | `float` | 页眉、页脚距边界距离（磅，≥ 0） |
| `gutter_pt` | `float` | 装订线宽度（磅，≥ 0） |

> **方向联动保护**：切换 `orientation`（纵向 ↔ 横向）时，封装会自动先读取原边距并写回未显式修改的那组边距，避免底层内核自动互换上下边距与左右边距。

```python
# 把第 1 节（附录）改为横向 A4，左右页边距设为 2 厘米（56.7 磅），上下边距保持原样
doc.set_page_setup(
    cowrite_docx.PageSetupPatch(
        orientation="landscape",
        paper_size="A4",
        left_margin_pt=56.7,
        right_margin_pt=56.7,
    ),
    section=1,
)
```

### 2.3 `insert_break`：插入分页符或分节符

```text
insert_break(
    kind: BreakKind,
    *,
    target: int | TextRange | None = None,
    position: Literal["before", "after"] = "after",
) -> None
```

| `kind` | 含义 |
| --- | --- |
| `"page"` | 分页符 |
| `"next_page_section"` | 下一页分节符（最常用于封面/正文、正文/横向附录分节） |
| `"continuous_section"` | 连续分节符 |
| `"even_page_section"` | 偶数页分节符 |
| `"odd_page_section"` | 奇数页分节符 |
| `"column"` | 分栏符 |
| `"line"` | 软回车（换行符） |

- `target` 为段落索引时按 `position`（`"before"` / `"after"`）插入；为 `TextRange` 时在区间处插入；为 `None` 时追加在末段后。

```python
# 在“附录”标题段前插入下一页分节符，将其独立为新节
paras = doc.read_paragraphs()
idx = next(p.index for p in paras if p.text.startswith("附录"))
doc.insert_break("next_page_section", target=idx, position="before")
```

## 3. 页眉与页脚

### 3.1 读取与设置

```text
read_header(*, section: int = 0, kind: HeaderFooterKind = "default") -> str
read_footer(*, section: int = 0, kind: HeaderFooterKind = "default") -> str
set_header(text: str, *, section: int = 0, kind: HeaderFooterKind = "default") -> None
set_footer(text: str, *, section: int = 0, kind: HeaderFooterKind = "default") -> None
remove_header_footer(*, section: int = 0, location: Literal["footer", "header"] = "footer", kind: HeaderFooterKind = "default") -> None
```

- `kind` 取值：`"default"`（主页眉/主页脚）、`"first"`（首页，需开启首页不同）、`"even"`（偶数页，需开启奇偶页不同）。
- `set_header` / `set_footer` 会自动断开本节及下一节的“链接到上一节”，只修改目标节，不影响相邻节；`text=""` 清空文字（若需连同页码域彻底删除，使用 `remove_header_footer`）。

```python
# 把所有节页眉里的“甲公司”替换为“乙公司”
for sec in range(doc.section_count()):
    for kind in ("default", "first", "even"):
        text = doc.read_header(section=sec, kind=kind)
        if "甲公司" in text:
            doc.set_header(text.replace("甲公司", "乙公司"), section=sec, kind=kind)
```

### 3.2 与正文边界说明（重复内容与划词歧义）

正文读写接口（`read_text`、`read_paragraphs`、`read_paragraph`、`find`、`replace`）均**不包含也不修改页眉与页脚**；
同时，上下文传入的 `selected_text` 不携带区域标识，无法区分用户划选的是正文还是页眉/页脚。

实际协作中常见三类易误解边界：

| 现象 | 潜在误判 | 正确处理方式 |
| --- | --- | --- |
| 划词仅存在于页眉/页脚 | `find(selected_text)` 返回 `[]`、`replace()` 报 `NotFoundError`，误以为文档里没有该文字 | 排查各节 `read_header()` / `read_footer()`，确认命中后走页眉/页脚接口修改 |
| 正文与页眉/页脚存在重复文字（如公司名、标题、密级标识） | `find()` 在正文中恰好唯一命中，误以为用户选中的就是正文，导致**误改正文、页眉/页脚未动** | 同步检查正文与各节页眉/页脚；若同时存在且用户未指明位置，**先向用户确认改哪一处** |
| 用户要求“全文/全部替换” | 只调 `replace(old, new, all=True)`，页眉和页脚里的相同文字被漏改 | 在 `replace(..., all=True)` 之外，遍历所有节检查并更新页眉/页脚 |

## 4. 页码与分节编号

### 4.1 `set_header_footer_options`：页眉页脚版式开关

```text
set_header_footer_options(
    *,
    section: int = 0,
    different_first_page: bool | None = None,
    different_odd_even: bool | None = None,
    link_header_to_previous: bool | None = None,
    link_footer_to_previous: bool | None = None,
    kind: HeaderFooterKind = "default",
) -> None
```

- `different_first_page`：开启/关闭目标节的“首页不同”。
- `different_odd_even`：开启/关闭文档“奇偶页不同”。
- `link_header_to_previous` / `link_footer_to_previous`：控制本节（`section >= 1`）是否继承上一节的页眉或页脚。

### 4.2 `set_page_number`：插入与配置页码

```text
set_page_number(
    *,
    section: int = 0,
    location: Literal["footer", "header"] = "footer",
    kind: HeaderFooterKind = "default",
    alignment: Literal["left", "center", "right"] = "center",
    style: Literal["arabic", "upper_roman", "lower_roman", "upper_letter", "lower_letter"] | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    replace: bool = True,
    restart_from: int | None = None,
    isolate_section: bool = True,
) -> None
```

| 参数 | 说明 |
| --- | --- |
| `location` | `"footer"`（页脚，默认）或 `"header"`（页眉） |
| `alignment` | `"left"` / `"center"` / `"right"` |
| `style` | 页码数字样式：`"arabic"`（1,2,3）、`"upper_roman"`（I,II,III）、`"lower_roman"`（i,ii,iii）、`"upper_letter"`（A,B,C）、`"lower_letter"`（a,b,c）；标准页码（不带自定义前后缀）下最稳定 |
| `prefix` / `suffix` | 自定义包裹文字，例如 `prefix="第 ", suffix=" 页"` 生成“第 1 页” |
| `replace` | 配合自定义前后缀使用，`True` 先清空原页眉/页脚再插入，`False` 追加 |
| `isolate_section` | 默认 `True`，写入前自动断开与相邻节的继承链接，避免串改封面或其他节 |
| `restart_from` | 本节重新起编的起始页码（如 `1` 表示正文从第 1 页开始）。**该项通过通用文字 JSAPI 执行器写入；若当前文档服务暂不支持文字 JSAPI，将抛出 `CapabilityError`**（页码本身在此前已完成写入） |

```python
# 典型场景：封面（第 0 节）不显示页码，正文（第 1 节）页脚居中显示“第 X 页”
doc.set_header_footer_options(section=0, different_first_page=True)
doc.remove_header_footer(section=0, location="footer")
doc.set_page_number(
    section=1,
    location="footer",
    alignment="center",
    style="arabic",
    prefix="第 ",
    suffix=" 页",
)
# 如需在支持文字 JSAPI 的环境里令第 1 节从 1 重新起编，追加传入 restart_from=1
```
