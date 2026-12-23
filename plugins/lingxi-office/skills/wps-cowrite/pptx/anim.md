# Anim：动画

`slide.anim` 的方法，操作本页动画。页的切换效果见 [slide.md](slide.md)。

## 概念

- **动画序列**：每页一条按顺序播放的序列，序号 `i` 从 1 开始。增删、移动后序号会变；同一块里增删之后，以返回值里的 `effects` 为准。
- **类别** `kind`：`entrance`（进入）、`exit`（退出）、`emphasis`（强调）、`path`（动作路径）。退出动画是进入类效果加 `exit=True`，如「淡出」是 `fade` 加 `exit=True`。
- **开始方式** `trigger`：`click`（单击时，每个 `click` 开始一次新的点击）、`with`（与上一条同时）、`after`（上一条结束后）。
- **帧**：按点击推演出的画面。第 0 帧是放映开始、还没点击时的画面，第 k 帧是第 k 次点击后的画面。形状的第一条进入或退出效果是进入时，它在第 0 帧隐藏；逐段进入的文本框如果有段落没有进入效果（如标题行），按一开始可见处理。

## 类型

```python
Effect = {
    'i': int,                     # 序号
    'shape': int,                 # 形状 id
    'effect': str, 'label': str,  # 英文名、中文名
    'kind': Literal['entrance', 'exit', 'emphasis', 'path'],
    'trigger': Literal['click', 'with', 'after'],
    'duration': float,            # 秒
    'delay': Optional[float], 'repeat': Optional[int], 'direction': Optional[str],
    'paragraph': Optional[int],   # 逐段动画的段落号
    'by': Optional[Literal['char', 'word']],
}

Sel = Union[int, list[int], {'shape': Union[Shape, list[Shape]]}, Literal['entrance', 'exit', 'emphasis', 'path', 'all']]
# 选择动画：序号或序号列表；这些形状的全部动画；某一类；全部

opts = {                          # add / set 的选项，没给的项不改
    'trigger': Literal['click', 'with', 'after'],   # 默认 'click'
    'exit': bool,                 # True 作为退出动画，只能配进入类效果
    'duration': float, 'delay': float,   # 秒
    'repeat': int,                # 重复次数，-1 一直重复
    'direction': str,             # 见「效果名」
    'by': Literal['paragraph', 'word', 'char'],   # 只用于有文字的形状；'paragraph' 每段一条动画，默认每段单击一次
    'para_trigger': str,          # 配合 by='paragraph'，第二段起的开始方式，如 'after' 自动接续
    'scale': Union[float, {'x': float, 'y': float}],  # 只用于 growShrink，缩放百分比，如 120
    'at': int,                    # 只用于 add，插入到第几位
}
```

## 读取

```python
# 本页动画。steps 是点击次数；onDemand 是「单击某个形状才触发」的动画作用的形状 id（这类动画只能读，不能新建）
slide.anim.list() -> {'index', 'id', 'effects': list[Effect], 'steps'?: int, 'transition': Transition, 'onDemand'?: list[int]}

# 按点击推演放映画面，没有动画时为 None
slide.anim.frames() -> {'effects': list[Effect], 'steps': int, 'frames': list[Frame]}
#   Frame = {'step', 'visible': list[形状id], 'in'?, 'out'?, 'emphasis'?, 'moved'?}
#   visible 是这一帧可见的形状；in / out 是这一帧进场、退场的形状；emphasis / moved 是播放强调、路径动画的形状
```

多页一次读用 `deck.anim_list()`；`outline` 每页的 `anim` 是动画条数，可以先用它找出有动画的页。

## 修改

```python
slide.anim.add(shape: Shape, effect: str, **opts) -> {'slide', 'at', 'count', 'effects': list[Effect]}   # 默认追加到末尾；effects 为新加的几条
slide.anim.set(sel: Sel, effect: Optional[str] = None, **opts) -> {'slide', 'changed', 'effects': list[Effect]}   # effect 换效果；opts 不含 at
slide.anim.delete(sel: Sel) -> {'slide', 'removed': int, 'count': int}
slide.anim.move(from_: int, to: Union[int, Literal['end']]) -> {'slide', 'effects': list[Effect]}

# 按形状位置重排：'reading' 从上到下、从左到右；'left' 从左到右；或给出 Shape 列表。同一形状的多条动画保持原有相对顺序
slide.anim.sort(by: Union[Literal['reading', 'left'], list[Shape]] = 'reading') -> {'slide', 'effects': list[Effect]}

# 动画刷：把源形状的全部动画按顺序追加到目标形状上；trigger 设置每个目标第一条动画的开始方式
slide.anim.copy(source: Shape, targets: Union[Shape, list[Shape]], trigger: Optional[str] = None) -> {'from', 'added', 'effects': list[Effect]}

slide.anim.clear(only: Literal['exit', 'all'] = 'exit') -> {'removed': int}   # 默认只清退场
```

## 效果名

`effect` 写英文名或中文名。

| 类别 | 常用英文名（中文名） |
| --- | --- |
| 进入 / 退出 | `appear`（出现）、`fade`（淡化）、`fly`（飞入）、`wipe`（擦除）、`zoom`（缩放）、`split`（劈裂）、`peek`（切入）、`float`（浮动）、`riseUp`（上升）、`wheel`（轮子）、`blinds`（百叶窗）、`box`（盒状）、`dissolve`（溶解）、`randomBars`（随机线条）、`stretch`（拉伸）、`swivel`（旋转）、`bounce`（弹跳）、`expand`（展开）、`fadedZoom`（渐变缩放）、`glide`（滑翔）、`credits`（字幕式）、`colorReveal`（颜色打字机） |
| 强调 | `growShrink`（放大/缩小）、`spin`（陀螺旋转）、`transparency`（透明）、`flashBulb`（闪烁灯泡）、`teeter`（跷跷板）、`wave`（波浪）、`boldFlash`（加粗闪烁）、`boldReveal`（加粗展示）、`changeFontColor`（字体颜色）、`changeFillColor`（填充颜色）、`darken`（加深）、`lighten`（变淡）、`desaturate`（去饱和） |
| 动作路径 | `pathLeft`、`pathRight`、`pathUp`、`pathDown`、`pathArcUp`、`pathArcDown`、`pathArcLeft`、`pathArcRight`、`pathCircle`、`pathDiagonalDownRight`、`pathDiagonalUpRight`、`pathTurnDown`、`pathTurnUp`、`pathTurnRight`、`pathZigzag`、`pathSineWave`、`pathWave`、`pathSpring`、`pathStairsDown`、`pathHeart`、`pathSquare`；其余路径写中文名，如 `路径:漏斗` |

**方向** `direction` 写的是来源方向，如 `fly` 加 `'left'` 是从左侧飞入。只给带方向的效果设置，路径动画不需要：

- 飞入、擦除、切入：`left`、`right`、`up`、`down`、`topLeft`、`topRight`、`bottomLeft`、`bottomRight`。
- 百叶窗、随机线条：`horizontal`、`vertical`。
- 缩放：`in`、`out`、`inCenter`（从屏幕中心放大）、`outCenter`、`inSlightly`、`outSlightly`。
- 旋转类：`clockwise`、`counterclockwise`。

## 规则

1. **整页重做**：先 `slide.anim.clear('all')`，再按顺序 `add`，不要在旧动画上叠加。
2. **多个形状依次出现**：第一条用 `click`，其余用 `after`；或者每条都用 `click`，按用户要求来。用户说「全部同时」时，每一条（包括第一条）都用 `with`。
3. **多个形状作为整体播放**：给它们所在的组合加一条动画，不要给组合里的每个形状各加一条。
4. **先定文字，再加动画**：改写带逐段动画的文字会重置这些段落动画的开始方式，文字改完后再 `add` 或 `set`。
5. **不支持**，遇到时如实告诉用户：单击指定形状才触发的动画（触发器）、三维效果、自定义路径。
6. **复核**：改完读 `slide.anim.list()`；需要看效果时用 `deck.snapshot([slide], frames=True)` 按帧截图，见 [deck.md](deck.md) 的「输出」。
