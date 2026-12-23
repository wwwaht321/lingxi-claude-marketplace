"""JS 片段库：js/*.js 里每个顶层 function / const 是一个片段。

Python 接口只生成一行调用语句；拼装脚本时按语句里出现的名字取出所需片段及其依赖，
没用到的片段不会发送，脚本因此保持精简。
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

_DIR = Path(__file__).resolve().parent / "js"
_DECL = re.compile(r"^(?:function|const|let)\s+([A-Za-z_$][\w$]*)", re.M)
_COMMENT = re.compile(r"/\*.*?\*/", re.S)


class _Lib:
    def __init__(self) -> None:
        self.src: dict[str, str] = {}
        self.order: list[str] = []
        for path in sorted(_DIR.glob("*.js")):
            text = _COMMENT.sub("", path.read_text(encoding="utf-8"))
            marks = list(_DECL.finditer(text))
            for i, m in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
                name = m.group(1)
                if name in self.src:
                    raise RuntimeError("JS 片段重名：%s（%s）" % (name, path.name))
                self.src[name] = "\n".join(ln.rstrip() for ln in text[m.start():end].splitlines() if ln.strip())
                self.order.append(name)
        # 函数：name( 形式的调用，或作为回调传入（如 .map(box)）；常量：独立出现的名字
        names = sorted(self.src, key=len, reverse=True)
        self._ref = re.compile(r"(?<![.\w$])(%s)(?![\w$])" % "|".join(re.escape(n) for n in names))
        self.deps = {n: frozenset(self.uses(s) - {n}) for n, s in self.src.items()}

    def uses(self, code: str) -> set[str]:
        out: set[str] = set()
        for m in self._ref.finditer(code):
            name = m.group(1)
            if self.src[name].startswith("function"):
                after = code[m.end():m.end() + 8].lstrip()[:1]
                before = code[max(0, m.start() - 8):m.start()].rstrip()[-1:]
                if not (after == "(" or (before in ("(", ",") and after in (")", ","))):
                    continue
            out.add(name)
        return out

    def closure(self, code: str) -> list[str]:
        need: set[str] = set()
        stack = list(self.uses(code))
        while stack:
            n = stack.pop()
            if n not in need:
                need.add(n)
                stack.extend(self.deps[n])
        return [n for n in self.order if n in need]

    def bundle(self, code: str) -> str:
        return "\n".join(self.src[n] for n in self.closure(code))


@lru_cache(maxsize=1)
def lib() -> _Lib:
    return _Lib()


# 执行通道取脚本顶层 return 的值
_WRAPPER = """return JSON.stringify((function () {
const pres = Application.ActivePresentation;
const __isLocal = %(is_local)s;
const __o = {}, __w = [], __t = {}, __h = {};
let __at = -1;
%(lib)s
function __fin(ok, err) {
const h = {};
Object.keys(__h).forEach((k) => {
try {
const x = __h[k]();
h[k] = x === null || x === undefined ? null : (typeof x.SlideID === 'number' ? [x.SlideID, x.SlideIndex] : [x.Id, String(x.Name || '')]);
} catch (e) { h[k] = null; }
});
let n = null, title = '';
try { n = pres.Slides.Count; title = String(pres.Name || ''); } catch (e) {}
const r = { ok: ok, o: __o, h: h, w: __w, t: Object.keys(__t), n: n, title: title };
if (!ok) { r.error = err; r.at = __at; }
return r;
}
try {
%(body)s
return __fin(true);
} catch (e) { return __fin(false, String((e && e.message) || e)); }
})(), (k, v) => (typeof v === 'bigint' ? Number(v) : v))"""


def build(body: str, *, is_local: bool = False) -> str:
    """把语句体拼成一段完整脚本：只带上用到的片段。"""

    return _WRAPPER % {"lib": lib().bundle(body), "body": body, "is_local": "true" if is_local else "false"}
