# Deck：整稿

## 读取

```python
# 整稿结构。修改前先调用，后续按读到的 id 定位
deck.outline(slides: Optional[SlideSel] = None, shapes: bool = True, text: bool = True, notes: bool = False, max_text: int = 300) -> {'size': Size, 'count': int, 'slides': list[SlideInfo]}
#   shapes=False 不读形状、只看页列表；text=False 形状信息不带文字；notes=True 带备注；count 为总页数

# 按条件查找形状（含组合内部）。条件同时满足才命中，都不给时返回全部形状；结果每项带 slide
deck.find(slide: Optional[SlideSel] = None, text: Optional[str] = None, kind: Optional[Kind] = None,
          placeholder: Optional[Union[Literal['title', 'body'], int]] = None, name: Optional[str] = None, max_text: int = 300) -> list[ShapeInfo]
#   text 包含该字符串（区分大小写）；name 完全相同才命中
#   placeholder：'title' 标题、居中标题、竖排标题；'body' 正文、副标题、对象；int 为占位符类型

# 提取文字、表格和备注，用于摘要、翻译、写讲稿；文字不截断。大段结果用 deck.save_text 存到本地再读
deck.extract(slides: Optional[SlideSel] = None, notes: bool = True, tables: bool = True, format: Literal['json', 'md'] = 'json') -> Union[list, str]
#   'json'：[{'index', 'id', 'title', 'texts': list[str], 'tables'?: list[list[list[str]]], 'notes'?: str}]，texts 含组合内部的文字
#   'md'：Markdown 文本，每页一个「## 第 N 页：标题」小节

deck.layouts() -> list[{'index': int, 'name': str}]          # 可用版式，name 用于 add_slide(layout=...)
deck.fonts() -> list[str]                                    # 全稿已使用的字体名清单
deck.theme() -> dict                                         # 文档与母版只读全景：templateName、designs、masterName、masterBackground、themeFonts、themeColors、headersFooters
deck.transitions(slides: SlideSel = 'all') -> list[Transition]
deck.anim_list(slides: SlideSel = 'all') -> list[dict]      # 每页同 slide.anim.list()，见 anim.md
```

## 页

```python
# 取一页，三个参数只给一个
deck.slide(n: Optional[int] = None, *, id: Optional[int] = None, tag: Optional[str] = None) -> Slide
#   n 在这一行执行时绑定到当时的那一页，之后插入、删除页不会让它指错；跨轮次用 id
#   tag 是 slide.tag('名称') 打过的标记，用来找回之前新建的页

deck.slides() -> list[Slide]                                  # 全部页；会先执行块内此前的操作
len(deck) -> int                                              # 页数；会先执行块内此前的操作

# 新建页。at 为 1…页数+1 或 'end'；layout 为版式名（来自 layouts()），省略为空白版式
deck.add_slide(at: Union[int, Literal['end']] = 'end', layout: Optional[str] = None) -> Slide
deck.delete(*slides: Union[Slide, int]) -> None
```

插页、删页、拆页会让后面的页码顺延，完成后告诉用户。复制、移动、拆分单页见 [slide.md](slide.md)。

## 整稿修改

```python
# 替换全部匹配项（含表格和组合内部），保留格式；单次调用不支持跨 \n 匹配，但框内局部多段改写应优先逐段调用本接口
# 局部改写时 target 应传目标 Shape（而非整页 Slide），避免误伤同页其他文本框
deck.replace(find: str, to: str, target: Target = 'all', match_case: bool = False) -> {'count': int}
deck.fill(mapping: dict[str, str], target: Target = 'all') -> dict[str, int]   # 把 {{key}} 换成 mapping[key]，用于套模板；返回每个 key 的替换次数
deck.style(target: Target = 'all', **style) -> {'ranges': int}                 # 范围内全部文字设样式，参数见 shape.md 的「样式参数」
deck.replace_font(old: str, new: str) -> Deck

# 按精确色值批量替换配色（自动处理 BGR 字节序），返回替换处数
# scope：'all' 或 'fill'/'text'/'line'/'background'（或其列表）
deck.replace_color(old: Color, new: Color, target: Target = 'all', scope: Union[str, list[str]] = 'all') -> {'count': int}

# 批量设置多页、全稿或母版背景（精准纯色、双色渐变、图片或恢复跟随母版）
deck.set_background(color: Optional[Color] = ..., *, slides: SlideSel = 'all',
                    gradient: Union[tuple[Color, Color], dict, None] = None,
                    picture: Optional[str] = None, follow_master: Optional[bool] = None, master: bool = False) -> Deck
#   gradient：('#EFF6FF', '#BFDBFE') 或 {'from': Color, 'to': Color, 'style'?: 'horizontal'|'vertical'|'diagonal_up'|'diagonal_down', 'variant'?: 1..4}
#   master=True 时直接修改幻灯片母版背景（不传 slides / follow_master）
```

## 排版

先分区，再放置，不要凭感觉写坐标：

```python
with deck:
    s = deck.slide(id=PAGE_ID)
    left, right = deck.divide(s.area(), 'h', [2, 1])   # 安全区内左宽右窄两栏
    s.shape(TEXT_ID).place(left)
    s.shape(PIC_ID).place(right, valign='top')
    check = deck.verify([s])
print(check)
```

`divide`、`grid` 的结果在块内可以直接解包、下标、遍历。多轮调整时把分区结果存成变量，每轮都从它取坐标。本页安全区 `slide.area`、放置 `shape.place` 见 [slide.md](slide.md)、[shape.md](shape.md)。

```python
# 把一个区域切成几块。'h' 左右分栏，'v' 上下分行
deck.divide(box: BoxArg, direction: Literal['h', 'v'], parts: Union[int, list], gap: float = 16) -> list[Box]
#   parts：份数 3；权重 [2, 1]；可混入固定尺寸 [1, '84pt'] 或 [1, {'pt': 读取到的数值}]，适合给标题、图注留固定高度

# 切成 rows × cols 个等大区域，按行排列。给 area 时在该区域内切；否则在整页内按边距切
deck.grid(rows: int, cols: int, area: Optional[BoxArg] = None, margin: Optional[float] = None, gap: Optional[float] = None,
          top: Optional[float] = None, bottom: Optional[float] = None) -> list[Box]
#   margin 默认 36，top / bottom 单独指定上下边距；gap 默认 16

# 对齐一组形状。默认以这组形状的外框为基准，to_slide=True 以页面为基准
deck.align(shapes: list[Shape], direction: Literal['left', 'center', 'right', 'top', 'middle', 'bottom'], to_slide: bool = False, group: bool = True) -> Deck

# 等距分布。默认在首尾两个形状之间分布；to_slide=True 在整页范围内分布，边距与间距相等；gap 指定固定间距
deck.distribute(shapes: list[Shape], axis: Literal['h', 'v'], to_slide: bool = False, gap: Optional[float] = None, group: bool = True) -> Deck

# 统一尺寸，默认取第 1 个形状的尺寸，保持比例、以各自中心对齐；fit='stretch' 拉伸
deck.uniform(shapes: list[Shape], w: Optional[float] = None, h: Optional[float] = None, fit: Optional[Literal['stretch']] = None) -> Deck

# 检查越界、重叠和文字溢出；发现的问题同时作为提醒打印
deck.verify(slides: SlideSel = 'all', all: bool = False) -> {'ok': bool, 'issues': list[Issue]}
#   默认只检查同一个 with 块里改动过的形状，所以要和修改写在同一块；all=True 检查全部形状
#   Issue = {'index', 'id', 'outOfBounds': list[形状id], 'overlaps': list[(id, id)], 'overlapBoxes': list[Box], 'overflowText': list[{'id', 'over': 磅}]}

# 整页排版诊断（遮挡、越界到页眉页脚、字号过小、没对齐、动画遮挡等），返回值和用法见 layout-optimize.md
deck.audit(slides: SlideSel = 'all', mode: Optional[Literal['show', 'static']] = None, brief: bool = False, min_size: Optional[float] = None) -> list
```

**视觉组**（参数 `group`）：移动一个形状时，被它完全框住的叠放形状（如卡片上的编号、图标文字）默认一起移动；不需要时传 `group=False`。

`verify` 用于零散修改后的自查，整页排版优化用 `audit`，见 [layout-optimize.md](layout-optimize.md)。数值正确不代表画面正确：排版类修改做完后用 `snapshot` 截图确认。

## 输出

这三个接口写在 `with` 块之外，会先执行此前的全部修改，直接返回结果。

```python
# 导出到本地。format：'pdf'；'png' 逐页图片；'long' 长图（只支持连续页码）
deck.export(format: Literal['pdf', 'png', 'long'] = 'pdf', pages: Union[str, list, None] = None, dpi: Optional[Literal[96, 150, 300]] = None, to: Optional[str] = None) -> dict
#   pages：'1-3,5'、[1, 3] 或 Slide 列表，省略为全部；to 是输出路径（PDF、长图为文件，逐页图片为目录），相对路径基于当前工作目录
#   返回 {'path'}（PDF、长图）或 {'dir', 'files'}（逐页图片）

# 把页渲染成 PNG，供你读图自检
deck.snapshot(slides: SlideSel = 'all', frames: Union[bool, list[int]] = False) -> dict
#   返回 {'files', 'pages'}；frames=True 时有动画的页按放映的每一步各截一张，返回 {'files', 'frames': [{'page', 'frame', 'file'}]}
#   frames=[0, 3, 5] 只截指定帧，每页最多 30 帧；没有动画的页按普通截图处理，frame 为 None

deck.save_text(content: Union[str, list, dict], path: str) -> dict   # 写到本地文件，适合讲稿、提取结果这类大文本
```

- **结果可能是修改前的版本**：结果里有 `warning`、并打印了保存未确认或页数不符的提醒时，文件或截图可能还没包含最新修改。不要据此判断修改没生效，稍后再导出或截图一次；仍不对时如实告诉用户。
- **分帧截图会临时多出几页**：`frames=True` 会临时复制页面放到文末，截完自动删除，协作者可能短暂看到。
- **截图只表现每一帧的最终状态**：路径和强调动画的过程看不出来。
- **数值正确不代表画面正确**：回读的数值都对，渲染出来仍可能有文字溢出、遮挡、编号显示异常。排版类修改做完后，对改动过的页截图确认。
