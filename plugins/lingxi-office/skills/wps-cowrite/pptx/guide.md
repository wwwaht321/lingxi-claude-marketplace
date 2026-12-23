# 演示文稿（PPTX）

协作用户修改正在浏览的演示文稿。

## 1. 执行方式

用 Python 执行工具（`python_cell_exec`）运行：

```python
import os
import sys

sys.path.insert(0, os.path.join(os.environ["SKILL_PATH"], "wps-cowrite", "scripts"))
import cowrite_pptx

with cowrite_pptx.open(file_id="上下文中的 file_id") as deck:    # 只有 link_id 时写 link_id=...
    s = deck.slide(3)
    s.title.set_text("2026 年度经营回顾", fit="shrink")
    card = s.add_shape("rounded_rect", (60, 140, 400, 200), fill="#EEF3FB", line=None)
    s.anim.add(card, "fade")
    check = deck.verify([s])
print(check)
```

## 2. 写法规则

- **读写操作都写在 `with deck:` 块里**，块结束时按书写顺序执行。块内新建的页、形状可以继续调用。
- **读取结果在块结束后才有值**：`print`、`if`、循环判断都放到块外。块内只能把读取结果传给后面的接口，可以取下标、取字段、做加减乘除。
- **先读后改分两次执行**：第一次只读，看到结果再写修改。
- 一个脚本里可以有多个 `with deck:` 块，前面块里的页、形状对象在后面的块里继续可用。
- 读取结果是 list / dict，`print(x)` 或 `json.dumps(x, ensure_ascii=False, indent=1)` 输出。

## 3. 错误与提醒

| 情况 | 文档状态 | 怎么做 |
| --- | --- | --- |
| `PptxArgError`（颜色格式、box 缺字段、取值拼错、未知参数……） | 整个 `with` 块都没有执行，**文档不变** | 按提示改正，重跑这一块 |
| `PptxApiError` | **不回滚**：出错步骤之前的修改已生效（`e.applied` 是已生效的步数），报错写明第几步、哪个接口 | 先读取现状，只补做没完成的部分，不要整块重跑 |
| `PptxApiError` 提示无法确定停在哪一步 | 同上（写超时时操作可能已生效） | 先读取现状确认已完成的操作并剔除，**切勿对含新增/删除的整块直接重跑**；仅对未完成且仍复现引擎异常的步骤，再用 `cowrite_pptx.open(..., debug=True)` 定位出错行 |
| `[cowrite_pptx] 提醒：…`（越界、重叠、文本溢出、保存未确认等） | 修改已执行 | 也收集在 `deck.warnings` 里，写完后逐条处理 |

## 4. 通用约定

- **单位**：磅。**参数名** snake_case：`ea_font`、`line_spacing`、`min_size`。
- **定位**：
  - 页用页 id、形状用形状 id（来自读取结果）。协同编辑时页码可能会变，跨轮次用 id定位修改：`deck.slide(id=…)`、`slide.shape(形状id)`。
  - `deck.slide(3)` 在这一行执行时绑定到当时的第 3 页，之后插入、删除页不会让它指错。
  - 本次新建的页可以一直用；之后的脚本要找回它，先 `slide.tag('名称')`，再 `deck.slide(tag='名称')`。

## 5. 对象

```python
deck = cowrite_pptx.open(...)   # Deck：整份演示文稿，方法见 deck.md
s = deck.slide(3)               # Slide：一页，方法见 slide.md
sh = s.shape(12)                # Shape：页上的一个形状（文本框、图片、表格、自选图形……），方法见 shape.md
sh.table                        # Table：表格形状的行列操作，见 shape.md 的「表格」
sh.chart                        # Chart：已有图表查询与样式编辑，见 chart.md（不支持改数据源或新建图表）
s.anim                          # Anim：本页动画，见 anim.md
```

### 5.1 属性

读取属性同样在块结束后才有值；标「会先执行」的属性读取时会先执行块内此前的操作。

```python
deck.size -> Size                # 页面尺寸
deck.warnings -> list[str]       # 已执行的操作产生的提醒（越界、重叠、文本溢出等）

slide.id -> int                  # 页 id，跨轮次不变；会先执行
slide.index -> int               # 当前页码
slide.title -> Shape             # 标题占位符；本页没有时对它的操作报「形状不存在」，可先看 outline 或用 if s.title: 判断（会先执行）
slide.body -> Shape              # 正文占位符，用法同 title
slide.notes -> str               # 备注文字，没有时为 ''；赋值即写入，同 set_notes
slide.background -> dict         # 本页背景 {index, id, followMaster, visible, type?, color?, transparency?}
slide.transition -> Transition   # 切换效果
slide.anim -> Anim               # 本页动画

shape.id -> int                  # 形状 id；会先执行
shape.name -> str
shape.kind -> Kind
shape.box -> Box
shape.text -> str                # 全部文字，不截断；赋值等同 set_text
shape.info -> ShapeInfo          # 带 style（首字样式）以及 fill / line 外观信息
shape.table -> Table             # 仅表格形状
shape.chart -> Chart             # 仅已有图表形状，见 chart.md
```

### 5.2 常用读取

整稿或多页读取在 `deck` 上调用，单页读取在 `slide` 上调用；完整参数说明见 [deck.md](deck.md)、[slide.md](slide.md)：

```python
# 整稿 / 多页（Deck）
deck.outline(slides=None, shapes=True, text=True, notes=False, max_text=300) -> {'size': Size, 'count': int, 'slides': list[SlideInfo]}
#   结构大纲与形状列表；slides 可限定单页或多页，如 slides=[4] 或 slides=[s]
deck.extract(slides=None, notes=True, tables=True, format='json') -> Union[list, str]
#   提取全文、表格和备注（文字不截断）；format='md' 返回 Markdown
deck.find(slide=None, text=None, kind=None, placeholder=None, name=None, max_text=300) -> list[ShapeInfo]
#   按条件跨页查找形状

# 单页（Slide）
slide.info(text=True, notes=False, max_text=300) -> SlideInfo           # 本页结构（版式、标题、形状列表）
slide.shapes(deep=False, max_text=300) -> list[ShapeInfo]               # 本页形状列表；deep=True 平铺组合内部
slide.find(text=None, kind=None, placeholder=None, name=None, max_text=300) -> list[ShapeInfo]
slide.tables() -> list[ShapeInfo]                                       # 本页全部表格（含单元格内容）
```

### 5.3 公共类型

各文档里同名的参数、类型含义相同，不再重复说明。

```python
BoxArg = Union[tuple[l, t, w, h], Box]       # 传入的位置尺寸；可以直接传读取到的 box
Box  = {'l': float, 't': float, 'w': float, 'h': float}
Size = {'w': float, 'h': float}
Color = str                                  # '#RRGGBB'

SlideSel = Union[int, Slide, list[Union[int, Slide]], Literal['all']]
# 页的选择（参数 slides）：页码（从 1 开始）、Slide 或它们的列表；None 或 'all' 为全部页
Target = Union[Shape, int, Slide, list, Literal['all']]
# 作用范围（参数 target）：形状、页（Slide 或页码）、它们的列表，或 'all'（全文）

max_text: int = 300                          # 每段文字的最大长度，超出截断并加 …；0 不截断

Kind = Literal['text', 'shape', 'picture', 'table', 'group', 'chart', 'line', 'media', 'diagram', 'ole']
# text 有文字的形状（文本框、带字的自选图形、占位符）  shape 没有文字的自选图形
# picture 图片  table 表格  group 组合  chart 图表  line 线条、箭头  media 音频、视频
# diagram SmartArt  ole 嵌入对象，如公式、Visio、Excel 表

ShapeInfo = {                                # 形状信息；Optional 字段不适用时不出现，用 .get() 读取
    'id': int, 'name': str, 'kind': Kind,
    'box': Box,                              # 旋转前的外框
    'rot': Optional[float],                  # 旋转角度，0 到 360
    'placeholder': Optional[int],            # 占位符类型：1 标题、3 居中标题、2 正文、4 副标题、7 对象；其余为页码、页脚、日期等
    'text': Optional[str],                   # 按 max_text 截断
    'table': Optional[{'rows': int, 'cols': int}],
    'cells': Optional[list[list[str]]],      # 表格各单元格文字，按行排列
    'items': Optional[list[ShapeInfo]],      # 组合内部的形状
    'slide': Optional[{'index': int, 'id': int}],   # 仅 find 的结果：所在页
    'style': Optional[{'font': str, 'eaFont': str, 'size': float, 'bold': bool, 'color': Color}],  # 仅 shape.info：首字样式
    'fill': Optional[{'visible': bool, 'type'?: str, 'color'?: Color, 'transparency'?: float}],    # 仅 shape.info
    'line': Optional[{'visible': bool, 'color'?: Color, 'weight'?: float}],                        # 仅 shape.info
}

SlideInfo = {
    'index': int, 'id': int,
    'layout': str,                           # 版式名
    'title': Optional[str],                  # 标题文字，无标题时为 None
    'anim': Optional[int],                   # 本页动画条数，没有动画时不出现
    'shapes': Optional[list[ShapeInfo]],     # shapes=False 时不出现
    'notes': Optional[str],                  # notes=True 时出现
}

Transition = {'index': int, 'id': int, 'effect': str, 'duration': Optional[float],
              'advanceAfter': Optional[float], 'advanceOnClick': Optional[bool]}   # 取值见 slide.md 的 set_transition
```

## 6. 强制规则

1. **先读后写**：修改前先单独执行一次 `deck.outline()`，基于读到的 id 定位，不要猜页码或形状。
2. **一轮修改写在一个块里**：修改和收尾的校验写在同一个 `with` 块，`print` 放到块后；不要改一处读一次。需要读的信息尽量一次读全（`outline`、`extract`、`audit` 都可以一次读多页）。
3. **最小化修改**：只改用户要求的内容。改写文本用 `set_text` 或 `deck.replace`，保留原有格式。**`set_text` 会整框覆盖，严禁在仅划选框内部分段落时只传入选中段**；框内局部改写优先使用 `deck.replace(..., target=shape)`，但 `replace` 会替换框内**全部**匹配项——若框内存在重复文字且只需改其中一处，应扩大查找上下文确保唯一，或用 `set_text` 传入该框完整各段文本（未改动段落会自动跳过并保留原格式）。
4. **不越界、不重叠**：新增或移动形状后，在同一块里调用 `deck.verify` 并修正；放多个元素时先用 `slide.area` 加 `deck.divide`/`deck.grid` 规划区域，再用 `shape.place` 放入，元素间距至少 10 磅。用户明确要求叠放时除外。
5. **写后验证**：回读改过的内容；若修改目标为框内局部选区，回读 `shape.text` 时必须核对总段落数与未选中内容完好无损；排版类修改再用 `deck.snapshot` 截图看效果。
6. **整稿操作用 `'all'`**：如全文换字体用 `deck.style('all', font=...)`，不要逐页循环。
7. **不能重新生成的对象只移动、不删除**：嵌入对象（公式等）、图表、SmartArt、带动画的形状删掉后无法恢复。看起来重复或叠在一起的图片，先用 `slide.anim.list()` 确认是不是分步出现的动画。

## 7. 文档索引

| 要做的事 | 读 |
| --- | --- |
| 读整稿结构、全稿字体与母版主题、跨页查找形状、提取全文 | [deck.md](deck.md) 的「读取」 |
| 读一页的结构、形状、表格、背景 | [slide.md](slide.md) 的「读取」 |
| 新建、复制、移动、删除、拆分页 | [deck.md](deck.md) 的「页」、[slide.md](slide.md) 的「页操作」 |
| 备注、背景、切换效果 | [slide.md](slide.md) 的「页操作」「切换效果」、[deck.md](deck.md) 的「整稿修改」 |
| 新建文本框、自选图形、线条与连接符、表格、图片 | [slide.md](slide.md) 的「新建」 |
| 改文字、局部/整框文字样式；整稿替换、换字体、按色值换配色 | [shape.md](shape.md) 的「文字」、[deck.md](deck.md) 的「整稿修改」 |
| 改填充色/渐变、重命名、旋转、同页/跨页复制、组合与解组 | [shape.md](shape.md) 的「通用」、[slide.md](slide.md) 的「页操作」 |
| 改表格（含拆分合并单元格）、图片 | [shape.md](shape.md) 的「表格」「图片」 |
| 查询与修改已有图表样式/类型/标题/图例/轴/数据标签/趋势线 | [chart.md](chart.md)（不支持新建图表与改数据源） |
| 分区、放置、对齐、分布，检查越界和重叠 | [deck.md](deck.md) 的「排版」、[shape.md](shape.md) 的「通用」 |
| 动画 | [anim.md](anim.md) |
| 导出 PDF / 图片、截图自检、保存文本到本地 | [deck.md](deck.md) 的「输出」 |
| 用户要求优化排版、调整布局，或说某页太乱、被挡住、太挤 | [layout-optimize.md](layout-optimize.md) |

查接口：
- `print(cowrite_pptx.help())` 列出全部接口的签名和一句话说明；`print(cowrite_pptx.help('Shape'))` 只看一个类；`print(cowrite_pptx.help('shape.place'))` 看一个接口的完整说明。

## 8. 回复用户

围绕「改成了什么样、去哪看、还要做什么」组织回复：

1. **结论先行**：一两句话交代已完成和未完成的修改。
2. **按页指代**：用页码和可见内容指代，不出现形状 id、坐标、接口名、代码或 JSON。
3. **说清内容变化**：文字、数据、图片有增删、改写、合并时，简述具体变化，不用「核心内容未变」这类模糊表述；文字一字未动时才可以写「文字未改，仅调整位置和大小」。
4. **按类型说明**：
   - 动画分步：页码、总步数、每步出现什么，提醒从当前页放映预览。
   - 拆分页面：原页拆成了第几到第几页，后续页码顺延了几页。
   - 转换形式：调整前后的呈现形式。
   - 补充内容：新增的配图、小结或标题，并注明图片来源（生成或搜索）。
5. **单独提示后续操作**：需要放映预览的效果、页码变化、未确认的保存或截图，以及需要用户补充的素材。
6. **未实现项**：用非技术语言说明原因，给出替代做法。
