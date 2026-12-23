# edit_docx() API 参考

通过 `bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" edit` 对现有 `.docx` 做文本替换。内部流程：解包 → 合并相邻同样式 run → 文本替换 → 重打包 → 校验。

## 基本用法

编辑用户原始文件前，先复制编辑副本，后续 input/output 都使用编辑目录内文件：

```bash
mkdir -p output/docx_edit
cp "/path/to/input.docx" "output/docx_edit/input_edit.docx"
```

```bash
bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" edit output/docx_edit/input_edit.docx -o output/docx_edit/output.docx \
  --replace "旧公司名称=新公司名称" \
  --replace "2024年=2025年"
```

## 参数

| 参数 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `input_docx` | `str` | — | 输入文件完整路径 |
| `output_docx` | `str` | — | 输出文件完整路径 |
| `replacements` | `list[dict]` | — | 替换规则列表，每项含 `"from"` 和 `"to"` |
| `parts` | `list[str] \| None` | `None` | 要处理的 XML 部件（支持 glob），默认 `document.xml` + `header*.xml` + `footer*.xml` |
| `match_mode` | `str` | `"literal"` | `"literal"` 精确匹配 或 `"regex"` 正则匹配 |
| `ignore_case` | `bool` | `False` | 是否忽略大小写 |

## 返回值

```python
{
    "ok": True,
    "input_path": "...",
    "output_path": "...",
    "match_mode": "literal",
    "ignore_case": False,
    "files_modified": ["word/document.xml"],
    "replacements_applied": [
        {"from": "旧公司名称", "to": "新公司名称", "count": 3},
    ],
    "validation": {"ok": True, "errors": [], "warnings": []},
}
```

## 正则替换示例

```bash
bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" edit output/docx_edit/input_edit.docx -o output/docx_edit/output.docx \
  --replace "Q([1-4]) 2024=Q\1 2025" --regex --ignore-case
```

## 低层 XML 编辑

如果 `edit` 替换命中数为 0，通常是目标文本被 Word 拆成了多个 XML run。模板填充需要新增段落、扩展表格或处理固定结构时，也使用低层工具链；`edit_docx()` 本身只做文本替换。

```bash
set -e
# 解包（合并相邻同样式 run，提高命中率）
bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" unpack output/docx_edit/input_edit.docx -o output/docx_edit/input_unpacked

# 用 file(read) / file(edit) 工具直接修改 XML 文件
# 重打包（自动校验，失败会报错）
bash "$SKILL_PATH_BASH/docx/scripts/docx.sh" pack output/docx_edit/input_unpacked -o output/docx_edit/output.docx
```

`unpack` 仅接受新目录或空目录，非空目录会报错并保持原内容。重新生成后的低层修改使用新的解包目录；失败后的恢复按 [重建与低层修改的衔接](../edit-docx.md#重建与低层修改的衔接) 执行。

重点文件：

- `word/document.xml`：正文
- `word/header*.xml`：页眉
- `word/footer*.xml`：页脚
- `word/styles.xml`：样式
- `word/numbering.xml`：自动编号定义
- `word/_rels/document.xml.rels`：正文引用的部件关系

制作模板副本时，检查正文中的 `w:sectPr`、表格 `w:tblGrid` / `w:gridSpan` / `w:vMerge`、行高及其规则、编号和页眉页脚引用。扩展段落或行时保留适当的结构及样式，核对引用关系和实际写入位置。`pack` 的校验检查文件与 XML 的可解析性，模板对照和视觉检查按 [做同款指南](../reference-docx.md#5-对照成品并完成页面验收) 执行。

### 中文字体设置

低层处理指定中文字体时，明确设置 `w:eastAsia`，处理本次设置范围内冲突的 `w:eastAsiaTheme`，保留所需的西文字体。字体设置应作用于实际使用的标题、正文等样式，而非只改 `Normal`。`python-docx` 的 `font.name` 只设置 `ascii` / `hAnsi`，不能代替中文字体设置；使用 helper 创建时见 [中文字体设置](helpers-api.md#中文字体设置)。

## 规则

- `edit_docx()` 是基础文本替换工具，不负责批注、修订和复杂域代码
- 解包时会合并相邻的同样式 run，提高文本替换命中率
- 对于被 Word 拆成复杂片段的文本，退回 `unpack_docx()` 手动处理
- `pack_docx()` 会自动修复常见的 XML 空白属性和 `durableId` 溢出问题
