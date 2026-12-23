"""脚本构建：每个 Python 接口追加一条 JS 语句，提交时拼成一段脚本、一次请求发出。

- Session   攒语句、提交、把结果回填给 Value 和句柄
- Value     读取类接口的返回值：提交前是 JS 表达式（可继续传给后面的接口），提交后是普通数据
- Handle    页、形状的句柄：对应脚本里的一个 JS 变量，跨请求时按 id 重新定位
"""

from __future__ import annotations

import atexit
import json
import math
import operator
import os
import re
import sys
import time
import weakref
from typing import Any, Callable, Iterator, Mapping

from . import _jslib, _transport
from ._errors import PptxApiError, PptxArgError

_PKG = os.path.dirname(os.path.abspath(__file__))
_MAX_PRINT = 60000
# 插图失败时的重试间隔（秒）。实测引擎插图会在某份文档上连续失败一段时间（数秒到一两分钟）后自行恢复，
# 立刻重试没有用，所以按递增间隔重试；只重发失败那一步及之后的语句，之前已生效的修改不重复执行。
# 环境变量 WPS_PPTX_PIC_RETRY 可覆盖，如 "2,5"；"0" 表示不重试。
PIC_RETRY_DELAYS: tuple[float, ...] = (3, 10, 30, 60)
PIC_MARK = "[LX_PIC]"
# 服务端单次执行上限 30 秒：首批 BATCH_FIRST 步，之后按上一批的实测耗时定批量，每批目标 BATCH_SECONDS 秒。
BATCH_FIRST, BATCH_MIN, BATCH_MAX = 50, 5, 200
BATCH_SECONDS = 15.0
_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
UNDEF: Any = type("Undefined", (), {"__repr__": lambda self: "UNDEF"})()


class Raw(str):
    """原样写进脚本的 JS 源码（如引擎枚举常量名）。"""


def js_str(text: str) -> str:
    return json.dumps(text, ensure_ascii=False).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _site() -> str:
    """调用方（模型脚本）的位置，用于报错定位。"""

    frame = sys._getframe(1)
    while frame is not None and os.path.dirname(os.path.abspath(frame.f_code.co_filename)) == _PKG:
        frame = frame.f_back
    if frame is None:
        return ""
    name = os.path.basename(frame.f_code.co_filename)
    return ("%s:%d" % (name, frame.f_lineno)) if name and not name.startswith("<") else "第 %d 行" % frame.f_lineno


def _hint(error: str) -> str | None:
    if "excute faild" in error or "E_FAIL" in error:
        return "JSAPI 调用失败：检查参数类型、序号是否越界、前置条件（如形状须为文本框/表格/图片）是否满足"
    if "is not a function" in error or "is not defined" in error or "Cannot read prop" in error:
        return "对象不支持这个操作（例如对非表格形状调用表格接口），或引用的对象已不存在"
    return None


class Data(dict):
    """读取结果里的对象：普通 dict，另外可以用属性取字段（box.l 等同 box['l']）。"""

    __slots__ = ()

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError("没有字段 %r；已有字段：%s" % (name, "、".join(map(str, self)))) from None


def _wrap(x: Any) -> Any:
    if isinstance(x, dict):
        return Data((k, _wrap(v)) for k, v in x.items())
    if isinstance(x, list):
        return [_wrap(v) for v in x]
    return x


class _Stmt:
    __slots__ = ("code", "label", "site", "write", "glue")

    def __init__(self, code: str, label: str, site: str, write: bool, glue: bool = False) -> None:
        self.code, self.label, self.site, self.write = code, label, site, write
        self.glue = glue  # 必须和下一条语句在同一段脚本里发出


# ---------------------------------------------------------------------------
# Value
# ---------------------------------------------------------------------------

_PENDING, _OK, _FAILED = 0, 1, 2
_LAZY_ATTRS = ("l", "t", "w", "h")


class Value:
    """读取结果。提交前可以下标取值、做四则运算、传给后续接口（都不发请求）；
    打印、比较、遍历、取 len 时才需要真实数据，此时会提交已攒下的操作。提交后等同普通数据。"""

    def __init__(self, session: "Session", expr: str, *, parents: tuple = (), fn: Callable | None = None,
                 n: int | None = None) -> None:
        self._s = session
        self._expr = expr
        self._epoch = session.epoch
        self._state = _PENDING
        self._val: Any = None
        self._err: str | None = None
        self._parents = parents
        self._fn = fn
        self._n = n

    # ---- 内部 ----
    def _ready(self) -> bool:
        if self._fn is not None:
            return all(p._ready() for p in self._parents if isinstance(p, Value))
        return self._state == _OK

    def _get(self) -> Any:
        if self._fn is not None:
            return self._fn(*[p._get() if isinstance(p, Value) else p for p in self._parents])
        if self._state == _PENDING and self._epoch == self._s.epoch:
            self._s.commit()
        if self._state != _OK:
            raise PptxApiError(self._err or "这个读取结果不可用：它所在的那组操作没有执行成功")
        return self._val

    def _js(self) -> str:
        if self._ready():
            return self._s.js(self._get())
        if self._epoch == self._s.epoch and self._root_state() == _PENDING:
            return self._expr
        raise PptxApiError(self._err or "这个读取结果不可用：它所在的那组操作没有执行成功")

    def _root_state(self) -> int:
        if self._fn is None:
            return self._state
        states = [p._root_state() for p in self._parents if isinstance(p, Value)]
        return _FAILED if _FAILED in states else (_PENDING if _PENDING in states else _OK)

    def _derive(self, expr: str, fn: Callable, *parents: Any, n: int | None = None) -> Any:
        if all(p._ready() for p in parents if isinstance(p, Value)):
            return fn(*[p._get() if isinstance(p, Value) else p for p in parents])
        return Value(self._s, expr, parents=parents, fn=fn, n=n)

    def _bin(self, other: Any, sym: str, op: Callable, swap: bool = False) -> Any:
        if not isinstance(other, Value) and (isinstance(other, bool) or not isinstance(other, (int, float))):
            return NotImplemented
        a, b = (other, self) if swap else (self, other)
        return self._derive("(%s %s %s)" % (self._s.js(a), sym, self._s.js(b)), op, a, b)

    # ---- 不发请求：取成员、四则运算 ----
    @property
    def value(self) -> Any:
        """真实数据（未提交时会先提交）。"""

        return self._get()

    def __getitem__(self, key: Any) -> Any:
        if self._ready() or isinstance(key, bool) or not isinstance(key, (int, str)):
            return self._get()[unwrap(key)]
        return Value(self._s, "%s[%s]" % (self._js(), js_str(key) if isinstance(key, str) else key),
                     parents=(self, key), fn=operator.getitem)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in _LAZY_ATTRS and not self._ready():
            return self[name]
        val = self._get()
        if isinstance(val, Mapping) and name in val and not hasattr(val, name):
            return val[name]
        return getattr(val, name)

    def __add__(self, o: Any) -> Any: return self._bin(o, "+", operator.add)
    def __radd__(self, o: Any) -> Any: return self._bin(o, "+", operator.add, True)
    def __sub__(self, o: Any) -> Any: return self._bin(o, "-", operator.sub)
    def __rsub__(self, o: Any) -> Any: return self._bin(o, "-", operator.sub, True)
    def __mul__(self, o: Any) -> Any: return self._bin(o, "*", operator.mul)
    def __rmul__(self, o: Any) -> Any: return self._bin(o, "*", operator.mul, True)
    def __truediv__(self, o: Any) -> Any: return self._bin(o, "/", operator.truediv)
    def __rtruediv__(self, o: Any) -> Any: return self._bin(o, "/", operator.truediv, True)
    def __neg__(self) -> Any: return self._derive("(-%s)" % self._s.js(self), operator.neg, self)

    def __iter__(self) -> Iterator[Any]:
        if self._n is not None and not self._ready():
            return (self[i] for i in range(self._n))
        return iter(self._get())

    def __len__(self) -> int:
        return self._n if self._n is not None and not self._ready() else len(self._get())

    # ---- 需要真实数据：会提交 ----
    def __bool__(self) -> bool: return bool(self._get())
    def __eq__(self, o: Any) -> bool: return self._get() == (o._get() if isinstance(o, Value) else o)
    def __ne__(self, o: Any) -> bool: return not self.__eq__(o)
    def __lt__(self, o: Any) -> bool: return self._get() < (o._get() if isinstance(o, Value) else o)
    def __le__(self, o: Any) -> bool: return self._get() <= (o._get() if isinstance(o, Value) else o)
    def __gt__(self, o: Any) -> bool: return self._get() > (o._get() if isinstance(o, Value) else o)
    def __ge__(self, o: Any) -> bool: return self._get() >= (o._get() if isinstance(o, Value) else o)
    __hash__ = object.__hash__
    def __contains__(self, item: Any) -> bool: return item in self._get()
    def __float__(self) -> float: return float(self._get())
    def __int__(self) -> int: return int(self._get())
    def __index__(self) -> int: return operator.index(self._get())
    def __round__(self, n: int | None = None) -> Any: return round(self._get(), n)
    def __format__(self, spec: str) -> str: return format(self._get(), spec) if spec else str(self)

    def __str__(self) -> str:
        val = self._get()
        text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        if len(text) > _MAX_PRINT:
            text = text[:_MAX_PRINT] + "\n…（内容过长已截断；请缩小范围，或用 deck.save_text(结果, 'x.json') 落盘后再读取）"
        return text

    def __repr__(self) -> str:
        val = self._get()
        return repr(val) if isinstance(val, str) else str(self)


def unwrap(x: Any) -> Any:
    """把 Value 换成真实数据（会提交）。"""

    return x._get() if isinstance(x, Value) else x


def plain(x: Any) -> Any:
    """递归把 Value 换成真实数据；没有 Value 的部分原样返回（不复制）。"""

    if isinstance(x, Value):
        return plain(x._get())
    if isinstance(x, dict):
        items = [(k, plain(v)) for k, v in x.items()]
        return dict(items) if any(v is not x[k] for k, v in items) else x
    if isinstance(x, (list, tuple)):
        items = [plain(v) for v in x]
        return items if any(a is not b for a, b in zip(items, x)) else x
    return x


# json.dumps(结果, default=str) 是常见写法：Value 不是 dict/list，会被 str() 成一段 JSON 文本再当字符串转义一遍。
# 编码前先把 Value 换成真实数据，json.dumps / json.dump 无论传什么参数都按普通数据输出。
_iterencode = json.JSONEncoder.iterencode


def _iterencode_plain(self: json.JSONEncoder, o: Any, _one_shot: bool = False) -> Any:
    return _iterencode(self, plain(o), _one_shot)


if not getattr(json.JSONEncoder.iterencode, "_cowrite_pptx", False):
    _iterencode_plain._cowrite_pptx = True  # type: ignore[attr-defined]
    json.JSONEncoder.iterencode = _iterencode_plain  # type: ignore[method-assign]


# ---------------------------------------------------------------------------
# Handle
# ---------------------------------------------------------------------------

class Handle:
    """页、形状句柄的基类：对应脚本里的一个 JS 变量。"""

    _prefix = "h"
    _what = "对象"

    def __init__(self, session: "Session") -> None:
        self._s = session
        self._var = session.name(self._prefix)
        self._epoch = -1          # JS 变量所在的脚本
        self._bound: list | None = None   # 提交后回填：页 [SlideID, 页码]，形状 [Id, 名称]
        self._gone = False        # 查找没有命中，或已被删除

    def _locator(self) -> str | None:
        raise NotImplementedError

    def _ref(self) -> str:
        """在当前脚本里引用它；上一个请求里的句柄先按 id 重新定位。"""

        if self._epoch != self._s.epoch:
            loc = None if self._gone else self._locator()
            if loc is None:
                raise PptxApiError("这个%s句柄不可用：%s" % (
                    self._what, "它不存在或已被删除" if self._gone else "它的创建或查找步骤没有执行成功"))
            self._s.declare(self, loc, "定位" + self._what, write=False, flush=False)
        return self._var

    def _sync(self) -> list:
        """拿到云端回填的 id 等信息（未提交时会先提交）。"""

        if self._epoch == self._s.epoch:
            self._s.commit()
        if self._bound is None:
            raise PptxApiError("这个%s句柄不可用：%s" % (
                self._what, "它不存在或已被删除" if self._gone else "它的创建或查找步骤没有执行成功"))
        return self._bound

    def __bool__(self) -> bool:
        """是否存在（需要云端结果，会提交）。"""

        if self._epoch == self._s.epoch:
            self._s.commit()
        return self._bound is not None and not self._gone


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------

_LIVE: "weakref.WeakSet[Session]" = weakref.WeakSet()


class Session:
    def __init__(self, identity: Mapping[str, str], debug: bool = False) -> None:
        self.identity = dict(identity)
        self.debug = bool(debug or os.environ.get("WPS_PPTX_DEBUG"))
        self.epoch = 0
        self.requests = 0
        self.warnings: list[str] = []
        self.count: int | None = None
        self.title = ""
        self._seq = 0
        self._stmts: list[_Stmt] = []
        self._values: list[tuple[int, Value]] = []
        self._handles: list[Handle] = []
        self._busy = False
        _LIVE.add(self)

    # ---- 生成 JS ----
    def name(self, prefix: str) -> str:
        self._seq += 1
        return "%s%d" % (prefix, self._seq)

    def js(self, x: Any) -> str:
        if x is None:
            return "null"
        if x is UNDEF:
            return "undefined"
        if isinstance(x, Raw):
            return str(x)
        if isinstance(x, bool):
            return "true" if x else "false"
        if isinstance(x, (int, float)):
            if isinstance(x, float) and not math.isfinite(x):
                raise PptxArgError("数值无效：%r" % x)
            return repr(x)
        if isinstance(x, str):
            return js_str(x)
        if isinstance(x, Value):
            return x._js()
        if isinstance(x, Handle):
            return x._ref()
        if isinstance(x, Mapping):
            return "{" + ", ".join("%s: %s" % (js_str(str(k)), self.js(v)) for k, v in x.items()) + "}"
        if isinstance(x, (list, tuple)):
            return "[" + ", ".join(self.js(v) for v in x) + "]"
        raise PptxArgError("不支持的参数类型 %s：%r" % (type(x).__name__, x))

    def call(self, fn: str, *args: Any) -> str:
        """一次 JS 函数调用的源码；尾部的 UNDEF 省略。"""

        items = list(args)
        while items and items[-1] is UNDEF:
            items.pop()
        return "%s(%s)" % (fn, ", ".join(self.js(a) for a in items))

    # ---- 追加语句 ----
    def _push(self, code: str, label: str, write: bool, glue: bool = False) -> int:
        self._stmts.append(_Stmt(code, label, _site(), write, glue))
        return len(self._stmts) - 1

    def do(self, code: str, label: str, write: bool = True, flush: bool = True) -> None:
        """一条不取结果的语句。flush=False：后面还有必须同在一段脚本里的语句。"""

        self._push(code + ";", label, write, glue=not flush)
        if self.debug and flush:
            self.commit()

    def get(self, expr: str, label: str, write: bool = False, n: int | None = None) -> Value:
        """一条取结果的语句，返回 Value。"""

        k = len(self._stmts)
        value = Value(self, "__o[%d]" % k, n=n)
        self._push("__o[%d] = %s;" % (k, expr), label, write)
        self._values.append((k, value))
        if self.debug:
            self.commit()
        return value

    def declare(self, handle: Handle, expr: str, label: str, write: bool = False, flush: bool = True) -> None:
        """把句柄绑定到一个 JS 变量。flush=False：重新定位用，必须和随后使用它的语句在同一段脚本里。"""

        v = handle._var
        self._push("let %s = %s; __h.%s = () => %s;" % (v, expr, v, v), label, write, glue=not flush)
        handle._epoch = self.epoch
        self._handles.append(handle)
        if self.debug and flush:
            self.commit()

    @property
    def pending(self) -> int:
        return len(self._stmts)

    # ---- 提交 ----
    def _take(self) -> tuple[list[_Stmt], list[tuple[int, Value]], list[Handle]]:
        taken = (self._stmts, self._values, self._handles)
        self._stmts, self._values, self._handles = [], [], []
        self.epoch += 1
        return taken

    def discard(self) -> int:
        """放弃尚未提交的语句。"""

        stmts, values, _ = self._take()
        for _, v in values:
            v._state, v._err = _FAILED, "这个读取结果不可用：它所在的那组操作被放弃，没有发出"
        return len(stmts)

    def commit(self) -> None:
        """把攒下的语句拼成脚本发出。服务端单次执行有时限，语句多时按实测耗时分批，
        后一批开头恢复前一批的读取结果并重新定位句柄；插图暂时失败时，等一会儿从失败那一步接着发。"""

        if self._busy or not self._stmts:
            return
        stmts, values, handles = self._take()
        delays = _retry_delays()
        is_local = _transport.is_local_params(self.identity)
        out: dict[str, Any] = {}
        touched: set[str] = set()
        start, attempt, prelude, size = 0, 0, "", BATCH_FIRST
        self._busy = True
        try:
            while start < len(stmts):
                end = min(start + size, len(stmts))
                while end < len(stmts) and stmts[end - 1].glue:
                    end += 1
                body = prelude + "\n".join("__at = %d; %s" % (i, stmts[i].code) for i in range(start, end))
                tick = time.monotonic()
                try:
                    self.requests += 1
                    res = _transport.run(
                        self.identity,
                        _jslib.build(body, is_local=is_local),
                        write=any(s.write for s in stmts[start:end]),
                    )
                except PptxApiError as error:
                    for _, v in values:
                        if v._state == _PENDING:
                            v._state, v._err = _FAILED, "这个读取结果不可用：它所在的那组操作执行失败（%s）" % error.message
                    applied = sum(1 for s in stmts[:start] if s.write)
                    if applied:
                        raise PptxApiError("第 %d-%d 步：%s。此前 %d 步修改已生效，不会回滚；确认现状后只重跑未完成的部分"
                                           % (start + 1, end, error.message, applied),
                                           hint=error.hint, code=error.code, applied=applied) from None
                    raise
                out.update(res.get("o") or {})
                touched.update(str(t) for t in res.get("t") or [])
                bound = res.get("h") or {}
                for h in handles:
                    if h._var in bound:
                        info = bound[h._var]
                        h._bound, h._gone = (info, False) if info is not None else (None, True)
                if isinstance(res.get("n"), int):
                    self.count = res["n"]
                self.title = str(res.get("title") or self.title)
                fresh = [w for w in (res.get("w") or [])]
                self.warnings.extend(fresh)
                for w in fresh:
                    print("[cowrite_pptx] 提醒：" + str(w))
                for k, v in values:
                    if v._state == _PENDING and str(k) in out:
                        v._state, v._val = _OK, _wrap(out[str(k)])
                if res.get("ok"):
                    per = (time.monotonic() - tick) / (end - start)
                    size = max(BATCH_MIN, min(BATCH_MAX, int(BATCH_SECONDS / per) if per > 0 else BATCH_MAX))
                    start = end
                    if start < len(stmts):
                        prelude = self._resume(stmts, start, handles, out, touched)
                    continue
                at = res.get("at") if isinstance(res.get("at"), int) and start <= res["at"] < end else start
                raw = str(res.get("error") or "未知错误")
                if PIC_MARK in raw and attempt < len(delays):
                    wait = delays[attempt]
                    attempt += 1
                    print("[cowrite_pptx] 文档引擎暂时插不进图片，%g 秒后从第 %d 步重试（第 %d/%d 次）"
                          % (wait, at + 1, attempt, len(delays)))
                    time.sleep(wait)
                    start = at
                    prelude = self._resume(stmts, start, handles, out, touched)
                    continue
                for _, v in values:
                    if v._state == _PENDING:
                        v._state, v._err = _FAILED, "这个读取结果不可用：脚本在它之前的步骤失败了"
                st = stmts[at]
                error = raw.replace(PIC_MARK, "").split("\n")[-1].strip() or raw
                if PIC_MARK in raw and attempt:
                    error += "（已重试 %d 次，约 %g 秒）" % (attempt, sum(delays[:attempt]))
                applied = sum(1 for s in stmts[:at] if s.write)
                message = "第 %d/%d 步 %s 失败%s：%s" % (at + 1, len(stmts), st.label, "（%s）" % st.site if st.site else "", error)
                if applied:
                    message += "。此前 %d 步修改已生效，不会回滚；修正后只重跑未完成的部分" % applied
                raise PptxApiError(message, hint=_hint(error), applied=applied)
        finally:
            self._busy = False

    def _resume(self, stmts: list[_Stmt], at: int, handles: list[Handle], out: Mapping[str, Any],
                touched: set[str]) -> str:
        """续发前的开头：恢复已拿到的读取结果和改动过的形状，并按 id 重新定位后面还要用到的页和形状。
        （每次定位都要在云端遍历页内形状，只定位用得到的，否则开头本身就会耗尽执行时限。）"""

        lines = ["Object.assign(__o, %s);" % json.dumps(out, ensure_ascii=False)]
        if touched:
            lines.append("%s.forEach((k) => { __t[k] = true; });" % json.dumps(sorted(touched)))
        done = "\n".join(s.code for s in stmts[:at])
        used = set(_IDENT.findall("\n".join(s.code for s in stmts[at:])))
        for h in handles:
            if h._var not in used or ("let %s = " % h._var) not in done or h._bound is None:
                continue
            loc = _relocate(self, h)
            if loc:
                lines.append("let %s = %s; __h.%s = () => %s;" % (h._var, loc, h._var, h._var))
        return "\n".join(lines) + "\n"


def _retry_delays() -> tuple[float, ...]:
    raw = os.environ.get("WPS_PPTX_PIC_RETRY")
    if raw is None:
        return PIC_RETRY_DELAYS
    try:
        vals = tuple(float(x) for x in raw.split(",") if x.strip())
    except ValueError:
        return PIC_RETRY_DELAYS
    return tuple(v for v in vals if v > 0)


def _relocate(s: "Session", h: Handle) -> str | None:
    """不经过 _ref 的定位表达式（续发时用，不能再往待发队列里加语句）。"""

    if h._bound is None:
        return None
    slide = getattr(h, "slide", None)
    if slide is None:  # 页
        ref: dict[str, Any] = {"id": h._bound[0]}
        if getattr(h, "_tag", None):
            ref["tag"] = h._tag
        return "slide(%s)" % s.js(ref)
    parent = _relocate(s, slide)
    return None if parent is None else "shape(%s, %s)" % (parent, s.js(h._bound[0]))


_crashed = False
_prev_hook = sys.excepthook


def _on_crash(kind: Any, value: Any, tb: Any) -> None:
    global _crashed
    _crashed = True
    _prev_hook(kind, value, tb)


sys.excepthook = _on_crash


def drop_stale(keep: "Session | None" = None) -> None:
    """常驻进程里，上一段脚本没提交的操作不能留到以后再发：丢弃并说明。"""

    for s in list(_LIVE):
        if s is not keep and s.pending:
            print("[cowrite_pptx] 之前有 %d 步操作没有提交（缺少 with 或 deck.commit()），已丢弃，文档未改动" % s.discard())


@atexit.register
def _flush_at_exit() -> None:
    """脚本正常结束但忘了提交：补发这最后一次请求；脚本是报错退出的则不发，避免只生效一半。"""

    for s in list(_LIVE):
        if not s.pending:
            continue
        if _crashed:
            print("[cowrite_pptx] 脚本出错退出，尚未提交的 %d 步操作没有发出" % s.discard(), file=sys.stderr)
            continue
        try:
            s.commit()
        except Exception as error:  # noqa: BLE001 - 退出阶段只报告
            print("[cowrite_pptx] 退出时提交失败：%s" % error, file=sys.stderr)
