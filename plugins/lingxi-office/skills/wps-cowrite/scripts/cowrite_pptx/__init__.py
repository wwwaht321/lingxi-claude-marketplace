"""wps-cowrite PPTX：像写 JSAPI 脚本一样写 Python。

    import cowrite_pptx
    with cowrite_pptx.open(file_id="...") as deck:
        s = deck.slide(3)
        t = s.add_text("标题", (60, 40, 600, 80), size=32, bold=True)
        s.anim.add(t, "fade")
        o = deck.outline(slides=[s])
    print(o)

每个接口只生成一段 JS；with 块结束时，这一组操作合成一段脚本，一次请求发出。
"""

from __future__ import annotations

import inspect
from typing import Any

from ._errors import PptxApiError, PptxArgError, PptxError
from ._script import Value
from .anim import Anim
from .chart import Chart
from .deck import Deck
from .shape import Shape
from .slide import Slide
from .table import Table


def open(file_id: str | None = None, link_id: str | None = None, debug: bool = False) -> Deck:  # noqa: A001
    """绑定一份云端演示文稿（file_id 与 link_id 二选一），不发请求。debug=True 时每步单独发送，用于定位引擎崩溃。"""

    return Deck(file_id=file_id, link_id=link_id, debug=debug)


_CLASSES = (Deck, Slide, Shape, Table, Chart, Anim)


def _signature(fn: object) -> str:
    parts = []
    for p in list(inspect.signature(fn).parameters.values())[1:]:
        star = "**" if p.kind is p.VAR_KEYWORD else "*" if p.kind is p.VAR_POSITIONAL else ""
        default = "" if p.default is p.empty else "=" + ("…" if type(p.default) is object else repr(p.default))
        parts.append(star + p.name + default)
    return "(" + ", ".join(parts) + ")"


_HIDDEN = {"commit", "requests"}  # 自动执行，不需要手动调用


def _members(cls: type) -> list[tuple[str, Any, Any]]:
    out = []
    for name, member in cls.__dict__.items():
        if name.startswith("_") or name in _HIDDEN:
            continue
        target = member.fget if isinstance(member, property) else member
        if callable(target):
            out.append((name, member, target))
    return out


def help(topic: str | None = None) -> str:  # noqa: A001
    """返回接口速查文本：print(help()) 全部；print(help('Shape')) 一个类；print(help('shape.place')) 一个接口的完整说明。"""

    lines: list[str] = []
    key = str(topic or "").strip().lower()
    if "." in key:
        cname, mname = key.split(".", 1)
        for cls in _CLASSES:
            if cls.__name__.lower() != cname:
                continue
            for name, member, target in _members(cls):
                if name.lower() == mname:
                    sig = "" if isinstance(member, property) else _signature(target)
                    kind = "（属性，可赋值）" if isinstance(member, property) and member.fset else "（属性）" if isinstance(member, property) else ""
                    lines.append("%s.%s%s%s" % (cls.__name__.lower(), name, sig, kind))
                    lines.extend("  " + ln.strip() for ln in (target.__doc__ or "").strip().splitlines())
        if not lines:
            lines.append("没有接口 %r；先用 help('%s') 查看这个类的接口" % (topic, cname.capitalize()))
    else:
        for cls in _CLASSES:
            if key and cls.__name__.lower() != key:
                continue
            lines.append("%s —— %s" % (cls.__name__, (cls.__doc__ or inspect.getmodule(cls).__doc__ or "").strip().splitlines()[0].split("：", 1)[-1]))
            for name, member, target in _members(cls):
                doc = (target.__doc__ or "").strip().splitlines()
                sig = "" if isinstance(member, property) else _signature(target)
                lines.append("  .%s%s%s" % (name, sig, "  # " + doc[0] if doc else ""))
            lines.append("")
        if not lines:
            lines.append("没有名为 %r 的类；可选：%s" % (topic, "、".join(c.__name__ for c in _CLASSES)))
    return "\n".join(lines)


__all__ = ["open", "help", "Deck", "Slide", "Shape", "Table", "Chart", "Anim", "Value", "PptxError", "PptxArgError", "PptxApiError"]
