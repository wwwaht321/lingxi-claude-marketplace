"""本地参数校验：能在本地判断的错误不发请求，文档保持不变。延迟值（Value）留给云端校验。"""

from __future__ import annotations

import difflib
import re
from numbers import Real
from typing import Any, Iterable, Mapping, Sequence

from ._errors import PptxArgError
from ._script import Handle, Raw, Value

_HEX = re.compile(r"^#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")

# 形状名 → 引擎常量 msoShapeXxx（已在云端核对）。也可直接写 'msoShapeXxx'。
SHAPES: dict[str, str] = {
    "rect": "Rectangle", "rectangle": "Rectangle", "rounded_rect": "RoundedRectangle", "rounded_rectangle": "RoundedRectangle",
    "oval": "Oval", "ellipse": "Oval", "circle": "Oval", "triangle": "IsoscelesTriangle", "right_triangle": "RightTriangle",
    "diamond": "Diamond", "parallelogram": "Parallelogram", "trapezoid": "Trapezoid", "hexagon": "Hexagon", "octagon": "Octagon",
    "pentagon": "RegularPentagon", "home_plate": "Pentagon", "chevron": "Chevron", "arrow_right": "RightArrow",
    "arrow_left": "LeftArrow", "arrow_up": "UpArrow", "arrow_down": "DownArrow", "arrow_both": "LeftRightArrow",
    "cross": "Cross", "heart": "Heart", "lightning": "LightningBolt", "sun": "Sun", "moon": "Moon", "cloud": "Cloud",
    "star": "5pointStar", "star6": "6pointStar", "donut": "Donut", "block_arc": "BlockArc", "arc": "Arc", "plaque": "Plaque",
    "can": "Can", "cube": "Cube", "wave": "Wave", "callout": "RectangularCallout", "callout_rounded": "RoundedRectangularCallout",
    "callout_oval": "OvalCallout",
}

STYLE = {"font": "font", "ea_font": "eaFont", "size": "size", "bold": "bold", "italic": "italic", "underline": "underline",
         "color": "color", "align": "align", "line_spacing": "lineSpacing", "space_before": "spaceBefore",
         "space_after": "spaceAfter", "inset": "inset"}
TEXT_ALIGN = ("left", "center", "right", "justify", "distribute")
TEXT_FIT = ("none", "shrink", "grow")
H_ALIGN = ("left", "center", "right")
V_ALIGN = ("top", "middle", "bottom")
GRADIENT_STYLES = ("horizontal", "vertical", "diagonal_up", "diagonal_down")
DASH_STYLES = ("solid", "square_dot", "round_dot", "dash", "dash_dot", "long_dash", "long_dash_dot", "long_dash_dot_dot")
ARROW_STYLES = ("none", "triangle", "open", "stealth", "diamond", "oval")
CONNECTOR_KINDS = ("straight", "elbow", "curve")
COLOR_SCOPES = ("fill", "text", "line", "background")


def suggest(word: str, options: Iterable[str]) -> str:
    close = difflib.get_close_matches(str(word), [str(o) for o in options], n=3, cutoff=0.6)
    return "，是否想写 %s" % "、".join(repr(c) for c in close) if close else ""


def lazy(value: Any) -> bool:
    return isinstance(value, Value)


def num(value: Any, what: str, *, lo: float | None = None, hi: float | None = None, integer: bool = False) -> Any:
    if lazy(value):
        return value
    if isinstance(value, bool) or not isinstance(value, Real):
        raise PptxArgError("%s 须为数字，实际是 %r" % (what, value))
    if integer and int(value) != value:
        raise PptxArgError("%s 须为整数，实际是 %r" % (what, value))
    if lo is not None and value < lo:
        raise PptxArgError("%s 不能小于 %s，实际是 %r" % (what, lo, value))
    if hi is not None and value > hi:
        raise PptxArgError("%s 不能大于 %s，实际是 %r" % (what, hi, value))
    return value


def flag(value: Any, what: str) -> bool:
    if not isinstance(value, bool):
        raise PptxArgError("%s 须为 True/False，实际是 %r" % (what, value))
    return value


def color(value: Any, what: str = "颜色") -> str:
    if not isinstance(value, str) or not _HEX.match(value.strip()):
        raise PptxArgError("%s 须为 '#RRGGBB'，实际是 %r" % (what, value))
    h = value.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h.upper()


def choice(value: Any, options: Iterable[str], what: str) -> Any:
    options = list(options)
    if value not in options:
        raise PptxArgError("%s 须为 %s，实际是 %r%s" % (what, "、".join(repr(o) for o in options), value, suggest(value, options)))
    return value


def box(value: Any, what: str = "box") -> Any:
    """{l,t,w,h} 或 (l,t,w,h)，单位磅；也接受读取到的延迟值（如 slide.area()、deck.grid() 的元素）。"""

    if lazy(value):
        return value
    if isinstance(value, Mapping):
        missing = [k for k in "ltwh" if k not in value]
        if missing:
            raise PptxArgError("%s 缺少 %s（需要 l,t,w,h，单位磅）" % (what, "、".join(missing)))
        b = {k: num(value[k], "%s.%s" % (what, k)) for k in "ltwh"}
    elif isinstance(value, Sequence) and not isinstance(value, str) and len(value) == 4:
        b = {k: num(v, "%s.%s" % (what, k)) for k, v in zip("ltwh", value)}
    else:
        raise PptxArgError("%s 须为 {l,t,w,h} 或 (l,t,w,h)，实际是 %r" % (what, value))
    for k in "wh":
        if not lazy(b[k]) and b[k] <= 0:
            raise PptxArgError("%s 的 w、h 必须大于 0：%r" % (what, b))
    return b


def text(value: Any, what: str = "文本") -> Any:
    if lazy(value) or isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)) and all(isinstance(x, str) for x in value):
        return list(value)
    raise PptxArgError("%s 须为字符串或字符串列表，实际是 %s" % (what, type(value).__name__))


def shape_type(value: Any) -> Raw:
    if not isinstance(value, str):
        raise PptxArgError("形状类型请用名称（如 'rounded_rect'）或 'msoShapeXxx'，实际是 %r" % (value,))
    if re.match(r"^msoShape[A-Za-z0-9]+$", value):
        return Raw(value)
    key = SHAPES.get(value.lower())
    if key:
        return Raw("msoShape" + key)
    raise PptxArgError("未知形状类型 %r%s；可用：%s，或引擎常量名 'msoShapeXxx'" % (value, suggest(value.lower(), SHAPES), "、".join(sorted(SHAPES))))


def layout(value: Any) -> Any:
    if value is None or lazy(value):
        return value
    if isinstance(value, str) and re.match(r"^ppLayout[A-Za-z0-9]+$", value):
        return Raw(value)
    if isinstance(value, str) and value:
        return value
    raise PptxArgError("版式须为版式名称（deck.layouts() 的 name）或 'ppLayoutXxx'，实际是 %r" % (value,))


def position(value: Any, what: str) -> Any:
    if value == "end" or lazy(value):
        return value
    return num(value, what, lo=1, integer=True)


def options(kwargs: Mapping[str, Any], names: Mapping[str, str], what: str) -> dict[str, Any]:
    """关键字参数 → JS 选项对象：snake_case 转 camelCase，去掉 None，未知参数报错并给出相近名。"""

    out: dict[str, Any] = {}
    for key, value in kwargs.items():
        if key not in names:
            raise PptxArgError("%s 不支持参数 %r%s；可用：%s" % (what, key, suggest(key, names), "、".join(names)))
        if value is not None:
            out[names[key]] = value
    return out


def style(kwargs: Mapping[str, Any], what: str, extra: Mapping[str, str] | None = None) -> dict[str, Any]:
    o = options(kwargs, {**STYLE, **(extra or {})}, what)
    if "color" in o:
        o["color"] = color(o["color"], what + " 的 color")
    if "align" in o:
        choice(o["align"], TEXT_ALIGN, what + " 的 align")
    if "size" in o:
        num(o["size"], what + " 的 size", lo=1, hi=600)
    for k in ("bold", "italic", "underline"):
        if k in o:
            flag(o[k], "%s 的 %s" % (what, k))
    for k in ("spaceBefore", "spaceAfter"):
        if k in o:
            num(o[k], "%s 的 %s" % (what, k), lo=0)
    for k in ("font", "eaFont"):
        if k in o and (not isinstance(o[k], str) or not o[k].strip()):
            raise PptxArgError("%s 的字体名须为非空字符串，实际是 %r" % (what, o[k]))
    if "lineSpacing" in o:
        v = o["lineSpacing"]
        if isinstance(v, str):
            if not re.match(r"^\d+(\.\d+)?\s*pt$", v):
                raise PptxArgError("%s 的 line_spacing 写数字（倍数，如 1.5）或 '20pt'（固定值），实际是 %r" % (what, v))
        else:
            num(v, what + " 的 line_spacing", lo=0.1, hi=10)
    if "inset" in o:
        o["inset"] = inset(o["inset"], what + " 的 inset")
    if "fit" in o:
        choice(o["fit"], TEXT_FIT, what + " 的 fit")
    if "minSize" in o:
        num(o["minSize"], what + " 的 min_size", lo=1)
    return o


def inset(value: Any, what: str) -> dict[str, Any]:
    """文本框内边距，顺序同 CSS padding：一个数（四边相同）、(上下, 左右)、(上, 右, 下, 左)，或 {'l','t','r','b'} 的子集。"""

    if isinstance(value, Mapping):
        bad = set(value) - {"l", "t", "r", "b"}
        if bad or not value:
            raise PptxArgError("%s 的键只能是 l/t/r/b，实际是 %r" % (what, value))
        out = dict(value)
    elif isinstance(value, (list, tuple)) and len(value) in (2, 4):
        v = list(value)
        t, r, b, l = v if len(v) == 4 else (v[0], v[1], v[0], v[1])
        out = {"l": l, "t": t, "r": r, "b": b}
    elif isinstance(value, (list, tuple)):
        raise PptxArgError("%s 写一个数、(上下, 左右) 或 (上, 右, 下, 左)，实际是 %r" % (what, value))
    else:
        out = dict.fromkeys("ltrb", value)
    for k, v in out.items():
        num(v, "%s 的 %s" % (what, k), lo=0, hi=200)
    return out


def shapes(value: Any, what: str) -> list[Any]:
    """形状列表：句柄、形状 id 或名称。"""

    items = list(value) if isinstance(value, (list, tuple)) else [value]
    if not items:
        raise PptxArgError("%s 至少需要 1 个形状" % what)
    for it in items:
        if not isinstance(it, Handle):
            raise PptxArgError("%s 的元素须为形状句柄（如 slide.shape(id) 的返回值），实际是 %r" % (what, it))
    return items


def point(value: Any, what: str) -> list[Any]:
    """二维坐标 (x, y) 或 {'x': x, 'y': y}，单位磅。"""

    if isinstance(value, Mapping):
        if "x" not in value or "y" not in value:
            raise PptxArgError("%s 须为 (x, y) 或 {'x': ..., 'y': ...}，实际是 %r" % (what, value))
        return [num(value["x"], what + ".x"), num(value["y"], what + ".y")]
    if isinstance(value, Sequence) and not isinstance(value, str) and len(value) == 2:
        return [num(value[0], what + ".x"), num(value[1], what + ".y")]
    raise PptxArgError("%s 须为 (x, y) 或 {'x': ..., 'y': ...}，实际是 %r" % (what, value))


def fill_spec(
    color_val: Any,
    unset: Any,
    *,
    transparency: float | None = None,
    gradient: Any = None,
    picture: str | None = None,
    follow_master: bool | None = None,
    allow_none: bool = True,
    upload_picture: Any = None,
    what: str = "fill",
) -> dict[str, Any]:
    """统一校验纯色、渐变、图片、无填充及跟随母版背景参数。"""

    modes = []
    if color_val is not unset:
        modes.append("color")
    if gradient is not None:
        modes.append("gradient")
    if picture is not None:
        modes.append("picture")
    if follow_master is True:
        modes.append("follow_master")
    elif follow_master is not None:
        flag(follow_master, what + " 的 follow_master")
    if not modes:
        raise PptxArgError("%s 须给出填充方式（color、gradient、picture%s）" % (what, " 或 follow_master=True" if not allow_none else ""))
    if len(modes) > 1:
        raise PptxArgError("%s 的 %s 不能同时传入" % (what, "、".join(modes)))
    mode = modes[0]
    if mode == "follow_master":
        return {"kind": "follow_master"}
    if mode == "color":
        if color_val is None:
            if not allow_none:
                raise PptxArgError("%s 不支持 color=None；恢复母版背景请传 follow_master=True" % what)
            if transparency is not None:
                raise PptxArgError("%s 取消填充时不能同时传 transparency" % what)
            return {"kind": "none"}
        out: dict[str, Any] = {"kind": "solid", "color": color(color_val, what + " 的 color")}
        if transparency is not None:
            out["transparency"] = num(transparency, what + " 的 transparency", lo=0, hi=1)
        return out
    if transparency is not None:
        raise PptxArgError("%s 的 transparency 仅支持与纯色 color 搭配" % what)
    if mode == "gradient":
        if isinstance(gradient, Sequence) and not isinstance(gradient, str) and len(gradient) == 2:
            return {"kind": "gradient", "from": color(gradient[0], what + " 的 gradient[0]"),
                    "to": color(gradient[1], what + " 的 gradient[1]"), "style": "horizontal", "variant": 1}
        if isinstance(gradient, Mapping):
            g = options(gradient, {"from": "from", "to": "to", "style": "style", "variant": "variant"}, what + " 的 gradient")
            if "from" not in g or "to" not in g:
                raise PptxArgError("%s 的 gradient 须含 'from' 和 'to' 两种颜色，或写 ('#RRGGBB', '#RRGGBB')" % what)
            g["from"] = color(g["from"], what + " 的 gradient.from")
            g["to"] = color(g["to"], what + " 的 gradient.to")
            g["style"] = choice(g.get("style", "horizontal"), GRADIENT_STYLES, what + " 的 gradient.style")
            g["variant"] = num(g.get("variant", 1), what + " 的 gradient.variant", lo=1, hi=4, integer=True)
            return {"kind": "gradient", **g}
        raise PptxArgError("%s 的 gradient 写 ('#RRGGBB', '#RRGGBB') 或 {'from': ..., 'to': ..., 'style'?: ..., 'variant'?: 1..4}" % what)
    if upload_picture is None:
        raise PptxArgError("%s 缺少图片上传处理函数" % what)
    return {"kind": "picture", "src": upload_picture(picture)}


def line_style(
    *,
    color_val: str | None = None,
    weight: float | None = None,
    dash: str | None = None,
    begin_arrow: str | None = None,
    end_arrow: str | None = None,
    what: str = "line",
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if color_val is not None:
        out["color"] = color(color_val, what + " 的 color")
    if weight is not None:
        out["weight"] = num(weight, what + " 的 weight", lo=0.25, hi=100)
    if dash is not None:
        out["dash"] = choice(dash, DASH_STYLES, what + " 的 dash")
    if begin_arrow is not None:
        out["beginArrow"] = choice(begin_arrow, ARROW_STYLES, what + " 的 begin_arrow")
    if end_arrow is not None:
        out["endArrow"] = choice(end_arrow, ARROW_STYLES, what + " 的 end_arrow")
    return out
