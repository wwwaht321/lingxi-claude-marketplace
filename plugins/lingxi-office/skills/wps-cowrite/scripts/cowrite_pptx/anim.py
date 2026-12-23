"""Anim：一页的动画序列（slide.anim）。序号从 1 开始，增删移动后序号会变。"""

from __future__ import annotations

from typing import Any, Mapping

from . import _args as A
from ._errors import PptxArgError
from ._script import Handle, Value

TRIGGERS = ("click", "with", "after")
DIRECTIONS = (
    "up right down left upLeft upRight downRight downLeft top bottom topLeft topRight bottomRight bottomLeft "
    "horizontal vertical across in out clockwise counterclockwise center inSlightly inCenter inBottom outSlightly outCenter"
).split()
KINDS = ("all", "entrance", "exit", "emphasis", "path")
_OPTS = {"trigger": "trigger", "exit": "exit", "duration": "duration", "delay": "delay", "repeat": "repeat",
         "direction": "direction", "by": "by", "para_trigger": "paraTrigger", "scale": "scale", "at": "at"}


def _effect(effect: Any, what: str) -> Any:
    if isinstance(effect, bool) or not isinstance(effect, (str, int)) or effect == "":
        raise PptxArgError("%s 的 effect 须为效果名（如 'fade'、'飞入'）或 MsoAnimEffect 数值，实际是 %r" % (what, effect))
    if isinstance(effect, int) and 151 <= effect <= 154:
        raise PptxArgError("云端不支持三维动画")
    return effect


def _options(kwargs: Mapping[str, Any], what: str, allow_at: bool) -> dict[str, Any]:
    o = A.options(kwargs, _OPTS, what)
    if "at" in o and not allow_at:
        raise PptxArgError("%s 不支持 at（只用于 add）" % what)
    if "trigger" in o:
        A.choice(o["trigger"], TRIGGERS, what + " 的 trigger")
    if "paraTrigger" in o:
        A.choice(o["paraTrigger"], TRIGGERS, what + " 的 para_trigger")
    if "exit" in o:
        A.flag(o["exit"], what + " 的 exit")
    if "duration" in o:
        A.num(o["duration"], what + " 的 duration", lo=0)
    if "delay" in o:
        A.num(o["delay"], what + " 的 delay", lo=0)
    if "repeat" in o:
        A.num(o["repeat"], what + " 的 repeat", lo=-1, integer=True)
    if "direction" in o and not isinstance(o["direction"], int):
        A.choice(o["direction"], DIRECTIONS, what + " 的 direction")
    if "by" in o:
        A.choice(o["by"], ("paragraph", "word", "char"), what + " 的 by")
    if "at" in o:
        A.num(o["at"], what + " 的 at", lo=1, integer=True)
    if "scale" in o and not A.lazy(o["scale"]):
        sc = o["scale"]
        if isinstance(sc, Mapping):
            if set(sc) != {"x", "y"}:
                raise PptxArgError("%s 的 scale 写百分比数字或 {'x': ..., 'y': ...}" % what)
            o["scale"] = {k: A.num(v, what + " 的 scale." + k, lo=1) for k, v in sc.items()}
        else:
            A.num(sc, what + " 的 scale", lo=1)
    return o


class Anim:
    def __init__(self, slide: Any) -> None:
        self.slide = slide
        self._s = slide._s

    def _sel(self, sel: Any, what: str) -> Any:
        """选择动画：序号、序号列表、{'shape': 形状或列表}、'entrance'/'exit'/'emphasis'/'path'、'all'。"""

        if isinstance(sel, str):
            return A.choice(sel, KINDS, what + " 的选择")
        if isinstance(sel, Mapping):
            if set(sel) != {"shape"}:
                raise PptxArgError("%s 按形状选择时写 {'shape': 形状} 或 {'shape': [形状, ...]}" % what)
            return {"shape": A.shapes(sel["shape"], what)}
        if isinstance(sel, (list, tuple)):
            return [A.num(i, what + " 的动画序号", lo=1, integer=True) for i in sel]
        return A.num(sel, what + " 的动画序号", lo=1, integer=True)

    def list(self) -> Value:
        """本页动画 {index, id, effects, steps?, transition, onDemand?}。"""

        return self._s.get(self._s.call("animList", [self.slide]) + "[0]", "anim.list")

    def frames(self) -> Value:
        """按点击推演放映画面 {effects, steps, frames}；没有动画时为 None。"""

        return self._s.get(self._s.call("animFrames", self.slide), "anim.frames")

    def add(self, shape: Any, effect: Any, **opts: Any) -> Value:
        """添加动画，默认追加到末尾。opts：trigger、exit、duration、delay、repeat、direction、by、para_trigger、scale、at。
        返回 {slide, at, count, effects}。"""

        if not isinstance(shape, Handle):
            raise PptxArgError("anim.add 的第一个参数须为形状句柄，实际是 %r" % (shape,))
        o = _options(opts, "anim.add", True)
        return self._s.get(self._s.call("animAdd", shape, _effect(effect, "anim.add"), o), "anim.add", write=True)

    def set(self, sel: Any, effect: Any = None, **opts: Any) -> Value:
        """修改动画；effect 用来换效果，opts 同 add（不含 at）。返回 {slide, changed, effects}。"""

        o = _options(opts, "anim.set", False)
        if effect is not None:
            o["effect"] = _effect(effect, "anim.set")
        if not o:
            raise PptxArgError("anim.set 至少给出一项修改")
        return self._s.get(self._s.call("animSet", self.slide, self._sel(sel, "anim.set"), o), "anim.set", write=True)

    def delete(self, sel: Any) -> Value:
        """删除动画，返回 {removed, count}。"""

        return self._s.get(self._s.call("animDel", self.slide, self._sel(sel, "anim.delete")), "anim.delete", write=True)

    def move(self, from_: int, to: Any) -> Value:
        """把第 from_ 条移到第 to 位（数字或 'end'）。"""

        return self._s.get(self._s.call("animMove", self.slide, A.num(from_, "anim.move 的 from_", lo=1, integer=True),
                                        A.position(to, "anim.move 的 to")), "anim.move", write=True)

    def sort(self, by: Any = "reading") -> Value:
        """按形状重排：'reading'（从上到下、从左到右）、'left'（从左到右）或形状列表。"""

        if isinstance(by, str):
            A.choice(by, ("reading", "top", "left"), "anim.sort 的 by")
        else:
            by = A.shapes(by, "anim.sort 的 by")
        return self._s.get(self._s.call("animSort", self.slide, by), "anim.sort", write=True)

    def copy(self, source: Any, targets: Any, trigger: str | None = None) -> Value:
        """动画刷：把源形状的全部动画按顺序追加到目标形状上；trigger 设置每个目标第一条动画的开始方式。"""

        if not isinstance(source, Handle):
            raise PptxArgError("anim.copy 的 source 须为形状句柄")
        o = {} if trigger is None else {"trigger": A.choice(trigger, TRIGGERS, "anim.copy 的 trigger")}
        return self._s.get(self._s.call("animCopy", source, A.shapes(targets, "anim.copy 的 targets"), o), "anim.copy", write=True)

    def clear(self, only: str = "exit") -> Value:
        """清除动画：'exit'（默认，只清退场）或 'all'。返回 {removed}。"""

        return self._s.get(self._s.call("clearAnim", [self.slide], {"only": A.choice(only, ("exit", "all"), "anim.clear 的 only")}),
                           "anim.clear", write=True)
