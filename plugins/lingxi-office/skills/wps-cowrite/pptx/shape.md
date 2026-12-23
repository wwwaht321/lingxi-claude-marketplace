# Shape：形状

`shape` 的方法，`shape` 由 `slide.shape(...)`、`slide.title`、新建接口等取得。文本框、表格、图片、自选图形都是形状，按类别用对应的小节。属性和公共类型见 [guide.md](guide.md) 的「对象」。

## 通用

```python
shape.set_box(l: Optional[float] = None, t: Optional[float] = None, w: Optional[float] = None, h: Optional[float] = None, group: bool = True) -> Shape   # 可只给部分

# 把形状放进一个区域，按类别处理：
#   图片、组合、图表等：保持比例缩放到区域内，align / valign 决定位置，默认居中；fit='stretch' 拉伸填满
#   文本框：位置和尺寸设为该区域，放不下时缩字（fit 同 set_text，默认 'shrink'，min_size 为下限）
#   表格：宽度设为区域宽度，高度由内容决定
shape.place(box: BoxArg, fit: Optional[Literal['contain', 'stretch', 'shrink', 'grow', 'none']] = None, align: Optional[Literal['left', 'center', 'right']] = None,
            valign: Optional[Literal['top', 'middle', 'bottom']] = None, min_size: Optional[float] = None) -> dict
#   返回 {'id', 'kind', 'box', 'scale'?, 'overflow'?, 'fontSize'?, 'ink'?}：overflow 是仍放不下的磅数，ink 是文字实际占的区域

shape.order(where: Literal['front', 'back', 'forward', 'backward']) -> Shape    # 叠放层级
shape.border(color: Optional[Color] = None, weight: Optional[float] = None, visible: Optional[bool] = None) -> Shape   # visible=False 去掉边框
shape.fill(color: Optional[Color] = ..., *, transparency: Optional[float] = None,
           gradient: Union[tuple[Color, Color], dict, None] = None, picture: Optional[str] = None) -> Shape
#   已有形状填充：纯色 fill('#0EA5E9', transparency=0.25)；无填充 fill(None)；
#   双色渐变 gradient=('#1E3A8A', '#60A5FA') 或 {'from', 'to', 'style'?, 'variant'?}；图片填充 picture=本地路径或链接
shape.round_corners() -> Shape                                                  # 改为圆角矩形
shape.rename(name: str) -> Shape                                                # 重命名已有形状
shape.rotate(angle: float) -> Shape                                             # 绝对旋转角度（度，自动保持原左上角坐标）

# 复制已有形状（同页默认偏移 (16, 16) 磅；传 to_slide 可跨页搬运形状/图片/表格/图表，默认原坐标）；返回新 Shape 句柄
shape.duplicate(*, to_slide: Optional[Slide] = None, offset: Optional[tuple[float, float]] = None, name: Optional[str] = None) -> Shape

# 解散组合形状（组合成组见 slide.md 的 slide.group），返回解出的各子形状信息列表
shape.ungroup() -> list[ShapeInfo]

# 删除形状。嵌入对象（公式等）、图表、SmartArt、带动画的形状默认不删并报错：它们删掉后无法重新生成，只想挪开时用 set_box 或 place
shape.remove(force: bool = False) -> None                                       # 确认要删时传 force=True
```

`group` 见 [deck.md](deck.md) 的「视觉组」；分区、对齐、检查见 [deck.md](deck.md) 的「排版」。

## 文字

```python
# 整框重写文字，逐段保留原有格式（未改动段落跳过，改动段落保留该段首字格式）；\n 和列表的每项都是一个段落。也可写 shape.text = '...'
# 框内局部改写（单段或跨多段选区）优先逐段调用 deck.md 的 deck.replace(..., target=shape)；若必须用 set_text，务必包含整框未选中段落，否则未传入内容会被删除
shape.set_text(text: Union[str, list[str]], fit: Optional[Literal['none', 'shrink', 'grow']] = None, min_size: Optional[float] = None) -> Shape
#   fit：'none'（默认）放不下时给提醒；'shrink' 各段按同一比例缩小字号直到放得下，min_size 为下限（默认 10）；'grow' 增高文本框

# 写成项目符号列表
shape.bullets(items: list[Union[str, dict]], numbered: Optional[bool] = None, level: Optional[int] = None,
              fit: Optional[str] = None, min_size: Optional[float] = None) -> Shape
#   items 每项是字符串或 {'text': ..., 'level': 2}（级别 1–5）；numbered=True 用编号；level 是没写级别的项的默认级别；fit、min_size 同 set_text

# 设置文字样式：默认作用于整框全部文字（含表格单元格、组合内部）；
# 传入 paragraph / match / range 时只修改目标单段或部分字符（run 级），其余文字和段落原样保留：
#   paragraph：1 起段落号或列表，如 paragraph=2 或 paragraph=[1, 3]
#   match：框内要高亮/改样式的子串，如 match='2026'；occurrence='all'（默认）或 1 起序号（如 1 只改第 1 处）；match_case=True 区分大小写
#   range：(start, length) 1 起字符起止长度（与 match 互斥，可与 paragraph 组合）
shape.style(*, paragraph: Union[int, list[int], None] = None, match: Optional[str] = None,
            occurrence: Union[int, Literal['all']] = 'all', match_case: bool = False,
            range: Optional[tuple[int, int]] = None, **style) -> Shape
```

### 样式参数

`shape.style`、`deck.style`、`slide.add_text`、`slide.add_shape`、`shape.table.style` 共用，没给的项不改：

```python
font: str                      # 字体名。只给 font 时，中文和西文都用该字体
ea_font: str                   # 单独设置中文字体。「中文用微软雅黑、西文用 Arial」写作 font='Arial', ea_font='微软雅黑'
size: float                    # 字号
bold: bool; italic: bool; underline: bool
color: Color                   # 文字颜色
align: Literal['left', 'center', 'right', 'justify', 'distribute']
line_spacing: Union[float, str]   # 数字为倍数（1.5），'20pt' 为固定磅值
space_before: float; space_after: float   # 段前、段后间距
inset: Union[float, tuple, dict]  # 文本框内边距：一个数为四边相同；(上下, 左右)、(上, 右, 下, 左)；{'l': 0} 只改一边
```

文字的实际左缘是 `box.l` 加左内边距。模板原有的框和新建的框内边距常常不同，同一列混用时先统一 `inset`，`box.l` 相同时文字才会对齐。

## 表格

新建见 [slide.md](slide.md) 的 `add_table`。已有表格通过 `shape.table` 操作，行列号从 1 开始：

```python
shape.table.cells() -> list[list[str]]                                  # 各单元格文字，按行排列，不截断
shape.table.set_cells(data: list[list], r: int = 1, c: int = 1) -> Table   # 从第 r 行第 c 列起写入，None 表示跳过该格
shape.table.set_cell(r: int, c: int, value: str) -> Table
shape.table.merge(r1: int, c1: int, r2: int, c2: int) -> Table          # 合并 (r1, c1) 到 (r2, c2)，被合并格的文字拼接到一起
shape.table.merged_ranges() -> list[{'r1': int, 'c1': int, 'r2': int, 'c2': int}]   # 查询所有合并单元格区间（1 起）
shape.table.unmerge(r: int, c: int, rows: Optional[int] = None, cols: Optional[int] = None) -> Table
#   拆分 (r, c) 处的合并单元格；省略 rows / cols 时自动按原合并区间拆回单格

# 设置一片单元格的样式，没给的项不改；其余文字样式见「样式参数」（inset 为单元格内边距）
shape.table.style(rows: Union[int, str, None] = None, cols: Union[int, str, None] = None, fill: Optional[str] = None,
                  border: Union[dict, Literal['none'], None] = None, valign: Optional[Literal['top', 'middle', 'bottom']] = None, **style) -> Table
#   rows / cols：省略为全部；2；'2-4'；'2-'（到最后）；'1,3-5'；'odd' / 'even'。两者同时给时取交集
#   fill：Color 纯色底；'transparent' 透明（去掉表格样式自带的表头色、隔行色）
#   border：{'color': Color, 'weight': 1, 'sides': ['top', 'bottom']}（sides 省略为四边），或 'none' 去掉四边

shape.table.add_row(before: Optional[int] = None) -> Table   # 在第 before 行前插入，省略为末尾
shape.table.del_row(n: int) -> Table
shape.table.row_height(n: int, h: float) -> Table
shape.table.add_col(before: Optional[int] = None) -> Table   # 在第 before 列前插入，省略为末尾；新列不继承格式
shape.table.del_col(n: int) -> Table
shape.table.col_width(n: int, w: float) -> Table
```

- 同一格多次设置时，后设置的覆盖先设置的：整表、整列的设置写在前面，表头写在最后。
- 整表文字统一样式也可用 `shape.style(...)`，但它跳过空单元格；按行列区分时用 `table.style`。

## 图片

```python
# 换图：新图沿用旧图的位置、尺寸、层级、名称和动画。换图后形状 id 会变，这个 Shape 自动指向新图
shape.replace_picture(src: str, fit: Optional[Literal['contain', 'cover', 'stretch']] = None, align: Optional[str] = None, valign: Optional[str] = None) -> Shape
#   src、fit、align、valign 同 slide.add_picture，fit 默认 'cover'（铺满原图框）

shape.crop(l: float = 0, t: float = 0, r: float = 0, b: float = 0) -> Shape   # 从四边裁掉的磅数
```

插入图片、图片来源要求见 [slide.md](slide.md) 的「新建」。
