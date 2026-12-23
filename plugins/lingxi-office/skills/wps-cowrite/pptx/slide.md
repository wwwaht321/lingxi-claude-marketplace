# Slide：页

`slide` 的方法，`slide` 由 `deck.slide(...)` 取得。属性和公共类型见 [guide.md](guide.md) 的「对象」。

## 读取

```python
slide.info(text: bool = True, notes: bool = False, max_text: int = 300) -> SlideInfo   # 本页结构，参数同 deck.outline
slide.shapes(deep: bool = False, max_text: int = 300) -> list[ShapeInfo]              # 默认只列顶层，组合内部在 items 里；deep=True 平铺列出
slide.find(text: Optional[str] = None, kind: Optional[Kind] = None, placeholder: Optional[Union[Literal['title', 'body'], int]] = None,
           name: Optional[str] = None, max_text: int = 300) -> list[ShapeInfo]        # 在本页查找，条件同 deck.find
slide.tables() -> list[ShapeInfo]                                                     # 本页全部表格（含组合内部），每项带 table、cells
slide.shape(key: Union[int, str]) -> Shape        # 按形状 id（int）或名称（str）取形状；不存在时对它的操作报「形状不存在」

# 本页可放内容的安全区：已避开页边距、母版上的页眉页脚装饰和本页标题，并与它们留 gap 磅间距
slide.area(margin: Optional[float] = None, gap: Optional[float] = None, title: bool = True) -> {'l', 't', 'w', 'h', 'avoid': list[Box]}
#   margin 默认约为短边的 4.5%；gap 默认 8；title=False 时不避开标题
#   avoid 是页码、角标这类零散装饰的 box，放内容时避开
```

## 页操作

```python
slide.duplicate(to: Union[int, Literal['end'], None] = None) -> Slide   # 复制本页，返回副本；副本默认紧跟在原页后，to 为副本的页码
slide.move(to: Union[int, Literal['end']]) -> Slide
slide.delete() -> None
slide.tag(name: str) -> Slide                      # 给页打标记，之后的脚本用 deck.slide(tag=name) 找回
slide.set_notes(text: str) -> Slide                # 覆盖原有备注；也可写成 slide.notes = text

# 设置本页背景（读当前背景用属性 slide.background）
slide.set_background(color: Optional[Color] = ..., *, gradient: Union[tuple[Color, Color], dict, None] = None,
                     picture: Optional[str] = None, follow_master: Optional[bool] = None) -> Slide
#   精准纯色 color='#F1F5F9'；双色渐变 gradient=('#EFF6FF', '#BFDBFE') 或 {'from', 'to', 'style'?, 'variant'?}；
#   图片 picture=本地路径或链接；恢复跟随母版 follow_master=True

# 把本页多个顶层形状编成组合，返回组合后的 Shape 句柄（解散组合见 shape.md 的 shape.ungroup）
slide.group(shapes: list[Shape], *, name: Optional[str] = None) -> Shape

# 拆页：本页保留第 1 组，其余各组依次成为紧随其后的新页；没有列出的形状（背景、装饰）每页都保留
slide.split(groups: list[list[Union[Shape, int, str]]], anim: Literal['exit', 'all', 'keep'] = 'exit') -> list[Slide]
#   groups 是至少两组顶层形状（Shape、形状 id 或名称），如 [[a, b], [c]]
#   anim：'exit' 去掉退场动画，避免内容在放映时消失；'all' 去掉全部动画；'keep' 保留
#   返回各页，第 1 个是本页：a, b = s.split(...)
```

插页、拆页会让后面的页码顺延，完成后告诉用户。新建、删除页见 [deck.md](deck.md) 的「页」。

## 切换效果

```python
# 设置切换效果，至少给一项，没给的项不改
slide.set_transition(effect: Optional[str] = None, duration: Optional[float] = None, speed: Optional[Literal['slow', 'medium', 'fast']] = None,
                     advance_after: Optional[float] = ..., advance_on_click: Optional[bool] = None) -> Slide
#   duration 单位秒；advance_after=秒数 自动换片，advance_after=None 取消自动换片，不传不改；advance_on_click=False 禁止单击换片
```

读取用属性 `slide.transition` 或 `deck.transitions()`。

`effect` 可选：`none`、`cut`、`fade`、`fadeSmoothly`、`dissolve`、`random`、`morph`（平滑）、`reveal`、`honeycomb`、`curtains`、`vortex`、`ripple`、`gallery`、`ferrisWheel`、`flashbulb`、`shred`、`conveyor`、`pan`、`prestige`、`fracture`、`crush`、`pageCurl`、`airplane`、`origami`、`boxIn`/`boxOut`、`zoomIn`/`zoomOut`、`blindsHorizontal`/`blindsVertical`、`checkerboard`、`wheel`、`splitHorizontalOut`/`splitVerticalOut`、`cubeLeft`、`flipLeft`、`flyFromLeft`，以及 `wipe`、`push`、`cover` 加方向（`Left`/`Up`/`Right`/`Down`，如 `pushLeft`）和 `uncoverLeft`/`uncoverRight`。

方向按切换的移动方向命名：`pushLeft` 是新页向左推入（从右侧进来），`wipeUp` 是向上擦除。

## 新建

新建接口返回新形状的 `Shape`，块内可以接着用。

```python
# 新建文本框。style 见 shape.md 的「样式参数」；另可给 fit、min_size，同 shape.set_text
slide.add_text(text: Union[str, list[str]], box: BoxArg, **style) -> Shape

# 新建自选图形。text 和 style 用来在形状里写字
slide.add_shape(kind: str, box: BoxArg, fill: Optional[Color] = ..., line: Union[dict, None] = ..., text: Optional[str] = None, **style) -> Shape
#   fill=None 无填充；line=None 无边框，或 {'color': Color, 'weight': 1}；不传 fill / line 用文档默认样式
#   kind：rect、rounded_rect、oval（circle）、triangle、right_triangle、diamond、parallelogram、trapezoid、pentagon、hexagon、
#         octagon、home_plate、chevron、arrow_right、arrow_left、arrow_up、arrow_down、arrow_both、cross、heart、lightning、sun、
#         moon、cloud、star、star6、donut、block_arc、arc、plaque、can、cube、wave、callout、callout_rounded、callout_oval

# 新建表格，外观用文档的默认表格样式；之后用 shape.table 修改，见 shape.md 的「表格」
slide.add_table(data: list[list], box: BoxArg) -> Shape
#   data 是二维数据，每行列数必须一致，如 [['表头1', '表头2'], ['a', 'b']]

# 插入图片
slide.add_picture(src: str, box: Optional[BoxArg] = None, fit: Optional[Literal['contain', 'cover', 'stretch']] = None,
                  align: Optional[Literal['left', 'center', 'right']] = None, valign: Optional[Literal['top', 'middle', 'bottom']] = None,
                  name: Optional[str] = None) -> Shape
#   fit：'contain'（默认）等比放进 box；'cover' 等比铺满 box、裁掉多出的部分，align / valign 决定保留哪一侧；'stretch' 拉伸
#   省略 box 时放在本页安全区中央、保持原尺寸，放不下才等比缩小；name 设置形状名称

# 插入直线段（可设线色、线宽、虚线样式与起止箭头）。start / end 为 (x, y) 磅坐标
slide.add_line(start: tuple[float, float], end: tuple[float, float], *, color: Optional[Color] = None, weight: Optional[float] = None,
               dash: Optional[str] = None, begin_arrow: Optional[str] = None, end_arrow: Optional[str] = None, name: Optional[str] = None) -> Shape
#   dash：'solid'、'square_dot'、'round_dot'、'dash'、'dash_dot'、'long_dash'、'long_dash_dot'、'long_dash_dot_dot'
#   begin_arrow / end_arrow：'none'、'triangle'、'open'、'stealth'、'diamond'、'oval'

# 插入连接两个形状的连接符，移动节点时端点自动联动
slide.add_connector(src: Shape, dst: Shape, *, kind: Literal['straight', 'elbow', 'curve'] = 'elbow',
                    src_site: Optional[int] = None, dst_site: Optional[int] = None, color: Optional[Color] = None,
                    weight: Optional[float] = None, dash: Optional[str] = None, begin_arrow: Optional[str] = None,
                    end_arrow: Optional[str] = None, reroute: Optional[bool] = None, name: Optional[str] = None) -> Shape
#   src_site / dst_site 为连接结点编号（1 起，省略时按两形状相对位置自动选边并 RerouteConnections）
```

**图片来源** `src`：
> 本地文件的绝对路径或图片链接（`http(s)`）。支持 PNG、JPEG、GIF、BMP、WebP（SVG 先转成 PNG），单张不超过 10 MB。
> 文件不存在、下载失败、格式不支持时当场抛 `PptxArgError`，整个块都不执行，按原因处理或如实告诉用户。
> 换图见 [shape.md](shape.md) 的 `replace_picture`。
