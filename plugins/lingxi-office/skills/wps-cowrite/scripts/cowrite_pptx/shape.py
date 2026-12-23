"""Shape：页上的一个形状（文本框、图片、表格、组合……）。读取信息，改文字、样式、位置、层级。"""

from __future__ import annotations

from typing import Any, Sequence

from . import _args as A
from . import _transport
from ._errors import PptxArgError
from ._script import UNDEF, Handle, Value
from .chart import Chart
from .table import Table

_UNSET: Any = object()


def picture_options(src: Any, fit: Any, align: Any, valign: Any, what: str) -> dict[str, Any]:
    o: dict[str, Any] = {}
    if fit is not None:
        o["fit"] = A.choice(fit, ("contain", "cover", "stretch"), what + " 的 fit")
    if align is not None:
        o["align"] = A.choice(align, A.H_ALIGN, what + " 的 align")
    if valign is not None:
        o["valign"] = A.choice(valign, A.V_ALIGN, what + " 的 valign")
    # 上传放在参数校验之后：本地能发现的错误先报，不白传
    o["src"] = _transport.image_url(src)
    o["label"] = str(src)
    return o


class Shape(Handle):
    _prefix = "h"
    _what = "形状"

    def __init__(self, slide: Any) -> None:
        super().__init__(slide._s)
        self.slide = slide

    def _locator(self) -> str | None:
        return None if self._bound is None else self._s.call("shape", self.slide, self._bound[0])

    def __repr__(self) -> str:
        return "<Shape id=%s>" % (self._bound[0] if self._bound else "?")

    # ---- 读取 ----
    @property
    def id(self) -> int:
        """形状 id（读取时会先执行此前攒下的操作）。"""

        return self._sync()[0]

    @property
    def name(self) -> str:
        """形状名称。"""

        return self._sync()[1]

    def _read(self, fn: str, label: str, *args: Any) -> Value:
        return self._s.get(self._s.call(fn, A.Raw(self._s.call("shape", self)), *args), label)

    @property
    def info(self) -> Value:
        """形状信息，字段同 outline 的 shapes 每项，另带首字样式 style。"""

        return self._read("info", "shape.info", {"style": True})

    @property
    def kind(self) -> Value:
        """类别，取值同形状信息的 kind。"""

        return self._read("kindOf", "shape.kind")

    @property
    def box(self) -> Value:
        """坐标 {l,t,w,h}，单位磅。"""

        return self._read("box", "shape.box")

    @property
    def text(self) -> Value:
        """文本；赋值等同 set_text。"""

        return self._read("textOf", "shape.text")

    @text.setter
    def text(self, value: Any) -> None:
        self.set_text(value)

    @property
    def table(self) -> Table:
        """表格操作，见 Table（形状须为表格）。"""

        return Table(self)

    @property
    def chart(self) -> Chart:
        """已有图表查询与样式编辑，见 Chart（仅支持样式/类型/元素编辑，不支持改数据源）。"""

        return Chart(self)

    # ---- 文本与样式 ----
    def set_text(self, text: Any, fit: str | None = None, min_size: float | None = None) -> "Shape":
        """改写文本并保留原有格式，\\n 自动分段。fit：'none'（默认，溢出给提醒）、'shrink'（按比例缩字）、'grow'（增高文本框）。"""

        o = A.style({"fit": fit, "min_size": min_size}, "set_text", {"fit": "fit", "min_size": "minSize"})
        self._s.do(self._s.call("setText", self, A.text(text), o), "shape.set_text")
        return self

    def bullets(self, items: Sequence[Any], numbered: bool | None = None, level: int | None = None,
                fit: str | None = None, min_size: float | None = None) -> "Shape":
        """写入项目符号列表。items 每项是字符串或 {'text': ..., 'level': 2}。"""

        if not isinstance(items, (list, tuple)) or not items:
            raise PptxArgError("bullets 的 items 须为非空列表")
        out = []
        for it in items:
            if isinstance(it, str):
                out.append(it)
            elif isinstance(it, dict) and isinstance(it.get("text"), str) and set(it) <= {"text", "level"}:
                if "level" in it:
                    A.num(it["level"], "bullets 的 level", lo=1, hi=5, integer=True)
                out.append(dict(it))
            else:
                raise PptxArgError("bullets 的每项须为字符串或 {'text': ..., 'level': n}，实际是 %r" % (it,))
        o = A.style({"fit": fit, "min_size": min_size}, "bullets", {"fit": "fit", "min_size": "minSize"})
        if numbered is not None:
            o["numbered"] = A.flag(numbered, "bullets 的 numbered")
        if level is not None:
            o["level"] = A.num(level, "bullets 的 level", lo=1, hi=5, integer=True)
        self._s.do(self._s.call("bullets", self, out, o), "shape.bullets")
        return self

    def style(
        self,
        *,
        paragraph: int | Sequence[int] | None = None,
        match: str | None = None,
        occurrence: int | str = "all",
        match_case: bool = False,
        range: tuple[int, int] | None = None,  # noqa: A002
        **style: Any,
    ) -> "Shape":
        """设置文字样式：整框默认全部文字；传 paragraph（1起段落号/列表）、match（匹配子串）或 range=(start, length) 可局部改单段或部分字符样式。"""

        st = A.style(style, "shape.style")
        if not st:
            raise PptxArgError("style 至少给出一项样式")
        if paragraph is None and match is None and range is None:
            self._s.do(self._s.call("style", self, st), "shape.style")
            return self
        if match is not None and range is not None:
            raise PptxArgError("shape.style 的 match 与 range 不能同时传入")
        sel: dict[str, Any] = {}
        if paragraph is not None:
            ps = [paragraph] if not isinstance(paragraph, (list, tuple)) else list(paragraph)
            if not ps:
                raise PptxArgError("shape.style 的 paragraph 不能为空")
            sel["paragraphs"] = [A.num(p, "shape.style 的 paragraph", lo=1, integer=True) for p in ps]
        if match is not None:
            if not isinstance(match, str) or not match:
                raise PptxArgError("shape.style 的 match 须为非空字符串")
            sel["match"] = match
            sel["matchCase"] = A.flag(match_case, "shape.style 的 match_case")
            sel["occurrence"] = "all" if occurrence == "all" else A.num(occurrence, "shape.style 的 occurrence", lo=1, integer=True)
        if range is not None:
            if not isinstance(range, (list, tuple)) or len(range) != 2:
                raise PptxArgError("shape.style 的 range 须为 (start, length) 二元组（1起）")
            sel["range"] = [A.num(range[0], "range.start", lo=1, integer=True), A.num(range[1], "range.length", lo=1, integer=True)]
        self._s.do(self._s.call("stylePart", self, sel, st), "shape.style")
        return self

    # ---- 位置、尺寸、层级 ----
    def set_box(self, l: Any = None, t: Any = None, w: Any = None, h: Any = None, group: bool = True) -> "Shape":
        """设置位置和尺寸（可只给部分）。group=True 时，被它完全框住的形状跟着一起移动。"""

        b = {k: A.num(v, "set_box 的 " + k) for k, v in (("l", l), ("t", t), ("w", w), ("h", h)) if v is not None}
        if not b:
            raise PptxArgError("set_box 须至少给出 l/t/w/h 之一")
        for k in "wh":
            if k in b and not A.lazy(b[k]) and b[k] <= 0:
                raise PptxArgError("set_box 的 %s 必须大于 0" % k)
        self._s.do(self._s.call("setBox", self, b, {"group": A.flag(group, "set_box 的 group")}), "shape.set_box")
        return self

    def place(self, box: Any, fit: str | None = None, align: str | None = None, valign: str | None = None,
              min_size: float | None = None) -> Value:
        """把形状放进一个区域：图片/组合/图表等比缩放并居中，文本框设为该区域并按需缩字，表格设为区域宽度。
        返回 {id, kind, box, scale?, overflow?, fontSize?, ink?}。"""

        o: dict[str, Any] = {}
        if fit is not None:
            o["fit"] = A.choice(fit, ("contain", "stretch", "shrink", "grow", "none"), "place 的 fit")
        if align is not None:
            o["align"] = A.choice(align, A.H_ALIGN, "place 的 align")
        if valign is not None:
            o["valign"] = A.choice(valign, A.V_ALIGN, "place 的 valign")
        if min_size is not None:
            o["minSize"] = A.num(min_size, "place 的 min_size", lo=1)
        return self._s.get(self._s.call("place", self, A.box(box, "place 的 box"), o), "shape.place", write=True)

    def order(self, where: str) -> "Shape":
        """叠放层级：'front'、'back'、'forward'、'backward'。"""

        self._s.do(self._s.call("order", self, A.choice(where, ("front", "back", "forward", "backward"), "order")), "shape.order")
        return self

    def remove(self, force: bool = False) -> None:
        """删除形状。嵌入对象（公式等）、图表、SmartArt、带动画的形状默认不删并报错，确认要删时传 force=True。"""

        self._s.do(self._s.call("remove", [self], {"force": True} if force else UNDEF), "shape.remove")

    # ---- 图片与外观 ----
    def crop(self, l: float = 0, t: float = 0, r: float = 0, b: float = 0) -> "Shape":
        """裁剪图片，单位磅。"""

        c = {k: A.num(v, "crop 的 " + k, lo=0) for k, v in (("l", l), ("t", t), ("r", r), ("b", b))}
        self._s.do(self._s.call("crop", self, c), "shape.crop")
        return self

    def border(self, color: str | None = None, weight: float | None = None, visible: bool | None = None) -> "Shape":
        """设置边框；visible=False 去掉边框。"""

        o: dict[str, Any] = {}
        if color is not None:
            o["color"] = A.color(color, "border 的 color")
        if weight is not None:
            o["weight"] = A.num(weight, "border 的 weight", lo=0)
        if visible is not None:
            o["visible"] = A.flag(visible, "border 的 visible")
        if not o:
            raise PptxArgError("border 至少给出 color、weight、visible 之一")
        self._s.do(self._s.call("border", self, o), "shape.border")
        return self

    def round_corners(self) -> "Shape":
        """改为圆角矩形。"""

        self._s.do(self._s.call("roundCorner", self), "shape.round_corners")
        return self

    def fill(
        self,
        color: Any = _UNSET,
        *,
        transparency: float | None = None,
        gradient: Any = None,
        picture: str | None = None,
    ) -> "Shape":
        """设置已有形状填充：纯色 fill('#EEF3FB', transparency=0.2)、无填充 fill(None)、双色渐变 gradient=('#1E3A8A', '#60A5FA') 或图片填充 picture=..."""

        spec = A.fill_spec(
            color, _UNSET,
            transparency=transparency, gradient=gradient, picture=picture,
            allow_none=True, upload_picture=_transport.image_url, what="shape.fill",
        )
        self._s.do(self._s.call("shapeFill", self, spec), "shape.fill")
        return self

    def rename(self, name: str) -> "Shape":
        """重命名已有形状。"""

        if not isinstance(name, str) or not name.strip():
            raise PptxArgError("rename 的 name 须为非空字符串")
        self._s.do(self._s.call("renameShape", self, name), "shape.rename")
        return self

    def rotate(self, angle: float) -> "Shape":
        """设置形状绝对旋转角度（度，自动保持原左上角坐标不漂移）。"""

        self._s.do(self._s.call("rotateShape", self, A.num(angle, "rotate 的 angle")), "shape.rotate")
        return self

    def duplicate(
        self,
        *,
        to_slide: Any = None,
        offset: tuple[float, float] | None = None,
        name: str | None = None,
    ) -> "Shape":
        """复制已有形状（同页默认偏移 (16, 16) 磅；传 to_slide 可跨页搬运普通形状/表格/图表，默认原坐标）。返回新形状句柄。"""

        target_slide = self.slide
        dst_arg: Any = UNDEF
        if to_slide is not None:
            if not isinstance(to_slide, Handle) or getattr(to_slide, "_prefix", "") != "s":
                raise PptxArgError("duplicate 的 to_slide 须为 Slide 对象")
            target_slide = to_slide
            dst_arg = to_slide
        o: dict[str, Any] = {}
        if offset is not None:
            o["offset"] = A.point(offset, "duplicate 的 offset")
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                raise PptxArgError("duplicate 的 name 须为非空字符串")
            o["name"] = name
        copy = Shape(target_slide)
        self._s.declare(copy, self._s.call("dupShape", self, dst_arg, o), "shape.duplicate", write=True)
        return copy

    def ungroup(self) -> Value:
        """解散组合形状，返回解出的各子形状信息列表。"""

        return self._s.get(self._s.call("ungroupShape", self), "shape.ungroup", write=True)

    def replace_picture(self, src: str, fit: str | None = None, align: str | None = None, valign: str | None = None) -> "Shape":
        """换图：新图沿用旧图的位置、尺寸、层级、名称和动画，fit 默认 'cover'。本句柄随之指向新图。"""

        o = picture_options(src, fit, align, valign, "replace_picture")
        var = self._ref()
        self._s.do("%s = %s" % (var, self._s.call("replacePicture", self, o.pop("src"), o)), "shape.replace_picture")
        return self
