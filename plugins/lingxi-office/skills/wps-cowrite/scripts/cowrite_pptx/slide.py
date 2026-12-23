"""Slide：一页。读取本页内容，增删改页，在页上新建文本框、形状、表格、图片。"""

from __future__ import annotations

import uuid
from typing import Any, Sequence

from . import _args as A
from . import _transport
from ._errors import PptxArgError
from ._script import UNDEF, Handle, Session, Value
from .anim import Anim
from .shape import Shape, picture_options

_UNSET: Any = object()
_FIND = {"text": "text", "kind": "kind", "placeholder": "placeholder", "name": "name"}
KINDS = ("text", "shape", "picture", "table", "group", "chart", "line", "media", "diagram", "ole")


def new_tag() -> str:
    return "lx-" + uuid.uuid4().hex[:8]


def find_query(kwargs: dict[str, Any], what: str) -> dict[str, Any]:
    q = A.options({k: v for k, v in kwargs.items() if v is not None}, _FIND, what)
    if "placeholder" in q and isinstance(q["placeholder"], str):
        A.choice(q["placeholder"], ("title", "body"), what + " 的 placeholder")
    if "kind" in q:
        A.choice(q["kind"], KINDS, what + " 的 kind")
    return q


class Slide(Handle):
    _prefix = "s"
    _what = "页"

    def __init__(self, session: Session, *, tag: str | None = None) -> None:
        super().__init__(session)
        self._tag = tag

    def _locator(self) -> str | None:
        if self._bound is not None:
            ref: dict[str, Any] = {"id": self._bound[0]}
            if self._tag:
                ref["tag"] = self._tag
            return self._s.call("slide", ref)
        return self._s.call("slide", {"tag": self._tag}) if self._tag else None

    def __repr__(self) -> str:
        return "<Slide id=%s>" % (self._bound[0] if self._bound else "?")

    # ---- 读取 ----
    @property
    def id(self) -> int:
        """页 id，跨会话稳定（读取时会先执行此前攒下的操作）。"""

        return self._sync()[0]

    @property
    def index(self) -> Value:
        """当前页码。"""

        return self._s.get("%s.SlideIndex" % self._ref(), "slide.index")

    def info(self, text: bool = True, notes: bool = False, max_text: int = 300) -> Value:
        """本页结构，字段同 deck.outline() 的 slides 每项。"""

        o = {"slides": [self], "text": text, "notes": notes, "maxText": max_text}
        return self._s.get(self._s.call("outline", o) + ".slides[0]", "slide.info")

    def shapes(self, deep: bool = False, max_text: int = 300) -> Value:
        """本页全部形状的信息列表；deep=True 展开组合内部。"""

        return self._s.get(self._s.call("shapesInfo", self, bool(deep), {"maxText": max_text}), "slide.shapes")

    def shape(self, key: Any) -> Shape:
        """按形状 id（数字）或名称取形状。"""

        if not A.lazy(key) and (isinstance(key, bool) or not isinstance(key, (int, str))):
            raise PptxArgError("slide.shape 的参数须为 形状 id（数字）或形状名称，实际是 %r" % (key,))
        sh = Shape(self)
        self._s.declare(sh, self._s.call("shape", self, key), "slide.shape")
        return sh

    def find(self, text: str | None = None, kind: str | None = None, placeholder: Any = None, name: str | None = None,
             max_text: int = 300) -> Value:
        """查找本页形状，返回信息列表。条件可组合：text（包含）、kind（类别）、placeholder（'title'/'body'）、name。"""

        q = {"slide": self, **find_query({"text": text, "kind": kind, "placeholder": placeholder, "name": name}, "slide.find")}
        return self._s.get(self._s.call("findInfo", q, {"maxText": max_text}), "slide.find")

    def _placeholder(self, kind: str) -> Shape:
        sh = Shape(self)
        self._s.declare(sh, self._s.call("findOne", {"slide": self, "placeholder": kind}), "slide." + kind)
        return sh

    @property
    def title(self) -> Shape:
        """标题占位符的句柄；没有标题时对它的操作会报「形状不存在」，可用 bool(slide.title) 先判断。"""

        return self._placeholder("title")

    @property
    def body(self) -> Shape:
        """正文占位符的句柄，用法同 title。"""

        return self._placeholder("body")

    def area(self, margin: float | None = None, gap: float | None = None, title: bool = True) -> Value:
        """可放内容的安全区 {l,t,w,h,avoid}：已避开边距、母版页眉页脚装饰和本页标题。"""

        o: dict[str, Any] = {}
        if margin is not None:
            o["margin"] = A.num(margin, "area 的 margin", lo=0)
        if gap is not None:
            o["gap"] = A.num(gap, "area 的 gap", lo=0)
        if not title:
            o["title"] = False
        return self._s.get(self._s.call("area", self, o), "slide.area")

    def tables(self) -> Value:
        """本页表格的信息列表。"""

        return self._s.get(self._s.call("shapesInfo", self, True) + ".filter((x) => x.kind === 'table')", "slide.tables")

    @property
    def notes(self) -> Value:
        """演讲者备注；赋值即写入。"""

        return self._s.get(self._s.call("notes", self), "slide.notes")

    @notes.setter
    def notes(self, text: Any) -> None:
        self.set_notes(text)

    @property
    def transition(self) -> Value:
        """切换效果 {index, id, effect, duration?, advanceAfter?, advanceOnClick?}。"""

        return self._s.get(self._s.call("transition", [self]) + "[0]", "slide.transition")

    @property
    def background(self) -> Value:
        """本页背景信息 {index, id, followMaster, visible, type?, color?, transparency?}。"""

        return self._s.get(self._s.call("slideBg", self), "slide.background")

    @property
    def anim(self) -> Anim:
        """本页动画，见 Anim。"""

        return Anim(self)

    # ---- 页操作 ----
    def set_notes(self, text: Any) -> "Slide":
        """写入演讲者备注（覆盖原有备注）。"""

        self._s.do(self._s.call("setNotes", self, A.text(text, "备注")), "slide.set_notes")
        return self

    def set_background(
        self,
        color: Any = _UNSET,
        *,
        gradient: Any = None,
        picture: str | None = None,
        follow_master: bool | None = None,
    ) -> "Slide":
        """设置本页背景：精准纯色 color='#F1F5F9'、双色渐变 gradient=('#EFF6FF', '#BFDBFE')、图片 picture=...，或 follow_master=True 恢复母版背景。"""

        spec = A.fill_spec(
            color, _UNSET,
            gradient=gradient, picture=picture, follow_master=follow_master,
            allow_none=False, upload_picture=_transport.image_url, what="slide.set_background",
        )
        self._s.do(self._s.call("setSlideBg", [self], spec), "slide.set_background")
        return self

    def group(self, shapes: Sequence[Shape], *, name: str | None = None) -> Shape:
        """将本页多个顶层形状编成组合，返回组合后的 Shape 句柄。"""

        items = A.shapes(shapes, "slide.group")
        if len(items) < 2:
            raise PptxArgError("slide.group 至少需要 2 个形状")
        o: dict[str, Any] = {}
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise PptxArgError("slide.group 的 name 须为非空字符串")
            o["name"] = name
        return self._new(self._s.call("groupShapes", self, items, o), "slide.group")

    def duplicate(self, to: Any = None) -> "Slide":
        """复制本页，副本默认紧跟其后；to 指定副本的页码（数字或 'end'）。返回副本。"""

        if to is not None:
            A.position(to, "duplicate 的 to")
        copy = Slide(self._s, tag=new_tag())
        expr = self._s.call("dup", self, UNDEF if to is None else to)
        self._s.declare(copy, self._s.call("tagged", A.Raw(expr), copy._tag), "slide.duplicate", write=True)
        return copy

    def move(self, to: Any) -> "Slide":
        """移到第 to 页（数字或 'end'）。"""

        self._s.do(self._s.call("move", self, A.position(to, "move 的 to")), "slide.move")
        return self

    def delete(self) -> None:
        """删除本页。"""

        self._s.do(self._s.call("del", [self]), "slide.delete")

    def tag(self, name: str) -> "Slide":
        """给页打标记，之后的脚本用 deck.slide(tag=name) 找回。"""

        if not isinstance(name, str) or not name.strip():
            raise PptxArgError("tag 须为非空字符串，实际是 %r" % (name,))
        self._s.do(self._s.call("tag", self, name), "slide.tag")
        self._tag = name
        return self

    def split(self, groups: Sequence[Sequence[Any]], anim: str = "exit") -> list["Slide"]:
        """拆页：把顶层形状分成几组，每组一页；未列出的形状每页都保留。返回各页句柄（第 1 个是本页）。

        anim：'exit' 去掉退场动画（默认）、'all' 去掉全部动画、'keep' 保留。"""

        if not isinstance(groups, (list, tuple)) or len(groups) < 2 or not all(isinstance(g, (list, tuple)) and g for g in groups):
            raise PptxArgError("split 的 groups 须为至少 2 组形状，如 [[a], [b, c]]")
        A.choice(anim, ("exit", "all", "keep"), "split 的 anim")
        for g in groups:
            for it in g:
                if not (isinstance(it, Handle) or A.lazy(it) or (isinstance(it, (int, str)) and not isinstance(it, bool))):
                    raise PptxArgError("split 的形状须为句柄、形状 id 或名称，实际是 %r" % (it,))
        var = self._s.name("p")
        self._s.do("const %s = %s" % (var, self._s.call("splitSlide", self, [list(g) for g in groups], {"anim": anim})),
                   "slide.split", flush=False)
        pages = [self]
        for i in range(1, len(groups)):
            page = Slide(self._s, tag=new_tag())
            self._s.declare(page, self._s.call("tagged", A.Raw("%s.objs[%d]" % (var, i)), page._tag), "slide.split",
                            write=True, flush=i == len(groups) - 1)
            pages.append(page)
        return pages

    def set_transition(self, effect: Any = None, duration: float | None = None, speed: str | None = None,
                       advance_after: Any = _UNSET, advance_on_click: bool | None = None) -> "Slide":
        """设置切换效果。advance_after=秒数 自动换片，=None 取消自动换片。"""

        o: dict[str, Any] = {}
        if effect is not None:
            if not isinstance(effect, (str, int)) or isinstance(effect, bool):
                raise PptxArgError("切换效果须为名称或数值，实际是 %r" % (effect,))
            if isinstance(effect, str) and effect not in TRANSITIONS:
                raise PptxArgError("未知切换效果 %r%s；可用：%s" % (effect, A.suggest(effect, TRANSITIONS), "、".join(TRANSITIONS)))
            o["effect"] = effect
        if duration is not None:
            o["duration"] = A.num(duration, "切换的 duration", lo=0)
        if speed is not None:
            o["speed"] = A.choice(speed, ("slow", "medium", "fast"), "切换的 speed")
        if advance_after is not _UNSET:
            o["advanceAfter"] = None if advance_after is None else A.num(advance_after, "advance_after", lo=0)
        if advance_on_click is not None:
            o["advanceOnClick"] = A.flag(advance_on_click, "advance_on_click")
        if not o:
            raise PptxArgError("set_transition 至少给出一项：effect、duration、speed、advance_after、advance_on_click")
        self._s.do(self._s.call("transition", [self], o), "slide.set_transition")
        return self

    # ---- 新建内容 ----
    def _new(self, expr: str, label: str) -> Shape:
        sh = Shape(self)
        self._s.declare(sh, expr, label, write=True)
        return sh

    def add_text(self, text: Any, box: Any, **style: Any) -> Shape:
        """新建文本框。style 同 shape.style，另可给 fit（'none'/'shrink'/'grow'）、min_size。"""

        st = A.style(style, "add_text", {"fit": "fit", "min_size": "minSize"})
        return self._new(self._s.call("addText", self, A.text(text), A.box(box, "add_text 的 box"), st), "slide.add_text")

    def add_shape(self, kind: str, box: Any, fill: Any = _UNSET, line: Any = _UNSET, text: Any = None, **style: Any) -> Shape:
        """插入形状。kind 如 'rounded_rect'、'oval'、'rect'、'arrow_right'；fill=None 无填充，line=None 无边框，
        line 也可写 {'color': '#RRGGBB', 'weight': 1}。text 与 style 用来在形状里写字。"""

        o: dict[str, Any] = {}
        if fill is not _UNSET:
            o["fill"] = None if fill is None else A.color(fill, "add_shape 的 fill")
        if line is not _UNSET:
            if isinstance(line, str):
                line = {"color": line}
            if line is not None:
                line = A.options(line, {"color": "color", "weight": "weight"}, "add_shape 的 line")
                if "color" in line:
                    line["color"] = A.color(line["color"], "add_shape 的 line.color")
                if "weight" in line:
                    A.num(line["weight"], "add_shape 的 line.weight", lo=0)
            o["line"] = line
        st = A.style(style, "add_shape")
        if text is not None:
            o["text"] = A.text(text)
            if st:
                o["style"] = st
        elif st:
            raise PptxArgError("add_shape 没有 text 时不能设置文字样式：%s" % "、".join(style))
        return self._new(self._s.call("addShape", self, A.shape_type(kind), A.box(box, "add_shape 的 box"), o), "slide.add_shape")

    def add_table(self, data: Sequence[Sequence[Any]], box: Any) -> Shape:
        """新建表格。data 是二维数据（每行列数一致）。外观沿用文档的默认表格样式；样式用 shape.table.style()。"""

        if not A.lazy(data):
            if not isinstance(data, (list, tuple)) or not data or not all(isinstance(r, (list, tuple)) and r for r in data):
                raise PptxArgError("add_table 的 data 须为非空二维列表，如 [['表头1', '表头2'], ['a', 'b']]")
            if len({len(r) for r in data}) != 1:
                raise PptxArgError("add_table 的每一行列数必须一致：%s" % [len(r) for r in data])
            data = [["" if v is None else (v if A.lazy(v) else str(v)) for v in r] for r in data]
        return self._new(self._s.call("addTable", self, data, A.box(box, "add_table 的 box")), "slide.add_table")

    def add_picture(self, src: str, box: Any = None, fit: str | None = None, align: str | None = None,
                    valign: str | None = None, name: str | None = None) -> Shape:
        """插入图片，src 是本地路径或图片链接。fit：'contain'（默认）/'cover'/'stretch'。
        省略 box 时放在安全区中央、保持原尺寸，放不下才等比缩小。"""

        o = picture_options(src, fit, align, valign, "add_picture")
        if name is not None:
            o["name"] = str(name)
        b = None if box is None else A.box(box, "add_picture 的 box")
        return self._new(self._s.call("addPicture", self, o.pop("src"), b, o), "slide.add_picture")

    def add_line(
        self,
        start: Any,
        end: Any,
        *,
        color: str | None = None,
        weight: float | None = None,
        dash: str | None = None,
        begin_arrow: str | None = None,
        end_arrow: str | None = None,
        name: str | None = None,
    ) -> Shape:
        """插入直线段（可设线色、线宽、虚线样式与起止箭头）。start/end 为 (x, y) 磅坐标。"""

        p1 = A.point(start, "add_line 的 start")
        p2 = A.point(end, "add_line 的 end")
        o = A.line_style(color_val=color, weight=weight, dash=dash, begin_arrow=begin_arrow, end_arrow=end_arrow, what="add_line")
        if name is not None:
            o["name"] = str(name)
        return self._new(self._s.call("addLine", self, p1, p2, o), "slide.add_line")

    def add_connector(
        self,
        src: Shape,
        dst: Shape,
        *,
        kind: str = "elbow",
        src_site: int | None = None,
        dst_site: int | None = None,
        color: str | None = None,
        weight: float | None = None,
        dash: str | None = None,
        begin_arrow: str | None = None,
        end_arrow: str | None = None,
        reroute: bool | None = None,
        name: str | None = None,
    ) -> Shape:
        """插入连接两个形状的连接符（'straight'/'elbow'/'curve'），移动节点时端点自动联动。"""

        if not isinstance(src, Handle) or not isinstance(dst, Handle):
            raise PptxArgError("add_connector 的 src 和 dst 须为形状句柄")
        o = A.line_style(color_val=color, weight=weight, dash=dash, begin_arrow=begin_arrow, end_arrow=end_arrow, what="add_connector")
        o["kind"] = A.choice(kind, A.CONNECTOR_KINDS, "add_connector 的 kind")
        if src_site is not None:
            o["srcSite"] = A.num(src_site, "add_connector 的 src_site", lo=1, integer=True)
        if dst_site is not None:
            o["dstSite"] = A.num(dst_site, "add_connector 的 dst_site", lo=1, integer=True)
        if reroute is not None:
            o["reroute"] = A.flag(reroute, "add_connector 的 reroute")
        if name is not None:
            o["name"] = str(name)
        return self._new(self._s.call("addConnector", self, src, dst, o), "slide.add_connector")


TRANSITIONS = (
    "none cut fade fadeSmoothly dissolve random wipeLeft wipeUp wipeRight wipeDown pushLeft pushUp pushRight pushDown "
    "coverLeft coverUp coverRight coverDown uncoverLeft uncoverRight splitHorizontalOut splitVerticalOut boxIn boxOut "
    "zoomIn zoomOut blindsHorizontal blindsVertical checkerboard wheel flyFromLeft cubeLeft flipLeft morph reveal "
    "honeycomb curtains vortex ripple gallery ferrisWheel flashbulb shred conveyor pan prestige fracture crush pageCurl "
    "airplane origami"
).split()

