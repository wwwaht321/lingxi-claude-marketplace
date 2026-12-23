"""将常用 LaTeX 数学表达式编译为 OMML。只生成受控节点，不执行 TeX 或用户 XML。"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

from ._types import InvalidArgumentError, _text


_SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ϵ",
    "theta": "θ", "lambda": "λ", "mu": "μ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "phi": "ϕ", "omega": "ω", "Delta": "Δ", "Omega": "Ω",
    "cdot": "⋅", "times": "×", "div": "÷", "pm": "±", "infty": "∞",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "approx": "≈",
    "to": "→", "ldots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱",
}
_MATRICES = {"matrix": "", "pmatrix": "()", "bmatrix": "[]", "vmatrix": "||", "Bmatrix": "{}"}
_NARY = {r"\sum": "∑", r"\prod": "∏", r"\int": "∫"}
_TOKEN = re.compile(r"\\(?:begin|end)\{[A-Za-z]+\}|\\[A-Za-z]+|\\.|[^\s]")


def _m(tag: str, *children: ET.Element, val: str | None = None) -> ET.Element:
    el = ET.Element("m:" + tag)
    if val is not None:
        el.set("m:val", val)
    el.extend(children)
    return el


def _run(text: str) -> ET.Element:
    t = _m("t")
    t.text = text
    return _m("r", t)


def _delimited(pair: str, *body: ET.Element) -> ET.Element:
    props = _m("dPr", _m("begChr", val=pair[0]), _m("endChr", val=pair[1]))
    return _m("d", props, _m("e", *body))


class _Parser:
    def __init__(self, latex: str):
        self.tokens = _TOKEN.findall(latex)
        self.pos = 0

    @property
    def token(self) -> str:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ""

    def take(self, expected: str | None = None) -> str:
        t = self.token
        if not t or (expected is not None and t != expected):
            raise InvalidArgumentError("LaTeX 缺少 " + (expected or "操作数"))
        self.pos += 1
        return t

    def sequence(self, *stops: str) -> list[ET.Element]:
        result = []
        while self.token and self.token not in stops:
            result.append(self.term())
        if not result:
            raise InvalidArgumentError("LaTeX 表达式、参数或矩阵单元格不能为空")
        return result

    def group(self) -> list[ET.Element]:
        self.take("{")
        parts = self.sequence("}")
        self.take("}")
        return parts

    def term(self) -> ET.Element:
        op = self.token if self.token in _NARY else None
        if op:
            self.take()
            base = []
        elif self.token == "{":
            base = self.group()
        else:
            base = [self.atom()]
        scripts = {}
        while self.token in ("_", "^"):
            key = self.take()
            if key in scripts:
                raise InvalidArgumentError("LaTeX 同一项不能重复设置上标或下标")
            scripts[key] = self.group() if self.token == "{" else [self.atom()]
        sub = _m("sub", *scripts.get("_", []))
        sup = _m("sup", *scripts.get("^", []))
        if op:
            props = _m("naryPr", _m("chr", val=_NARY[op]),
                       _m("limLoc", val="subSup" if op == r"\int" else "undOvr"),
                       _m("subHide", val="0" if "_" in scripts else "1"),
                       _m("supHide", val="0" if "^" in scripts else "1"))
            operand = self.group() if self.token == "{" else [self.term()]
            return _m("nary", props, sub, sup, _m("e", *operand))
        if len(scripts) == 2:
            return _m("sSubSup", _m("e", *base), sub, sup)
        if "_" in scripts:
            return _m("sSub", _m("e", *base), sub)
        if "^" in scripts:
            return _m("sSup", _m("e", *base), sup)
        if len(base) == 1:
            return base[0]
        return _m("box", _m("e", *base))

    def atom(self) -> ET.Element:
        t = self.take()
        if t in (r"\frac", r"\dfrac", r"\tfrac"):
            return _m("f", _m("num", *self.group()), _m("den", *self.group()))
        if t == r"\sqrt":
            degree = []
            if self.token == "[":
                self.take()
                degree = self.sequence("]")
                self.take("]")
            return _m("rad", _m("radPr", _m("degHide", val="0" if degree else "1")),
                      _m("deg", *degree), _m("e", *self.group()))
        if t.startswith(r"\begin{"):
            return self.matrix(t[7:-1])
        if t == r"\left":
            left = self.take()
            body = self.sequence(r"\right")
            self.take(r"\right")
            pair = left + self.take()
            if pair not in ("()", "[]", "||"):
                raise InvalidArgumentError("不支持的 LaTeX 定界符")
            return _delimited(pair, *body)
        if t.startswith("\\") and t[1:] in _SYMBOLS:
            return _run(_SYMBOLS[t[1:]])
        if t in (r"\,", r"\;", r"\:", r"\quad"):
            return _run("\u2009" if t != r"\quad" else "\u2003")
        if len(t) == 1 and (t.isalnum() or t in "+-=*/().,[]:;!<>|"):
            return _run("−" if t == "-" else t)
        raise InvalidArgumentError("不支持或位置错误的 LaTeX 标记：" + t)

    def matrix(self, name: str) -> ET.Element:
        if name not in _MATRICES:
            raise InvalidArgumentError("不支持的 LaTeX 矩阵环境：" + name)
        end = r"\end{" + name + "}"
        rows = []
        while True:
            cells = [_m("e", *self.sequence("&", r"\\", end))]
            while self.token == "&":
                self.take()
                cells.append(_m("e", *self.sequence("&", r"\\", end)))
            if rows and len(cells) != len(rows[0]):
                raise InvalidArgumentError("矩阵各行列数必须相同")
            rows.append(_m("mr", *cells))
            if self.token == end:
                break
            self.take(r"\\")
            if self.token == end:
                break
        self.take(end)
        matrix = _m("m", *rows)
        pair = _MATRICES[name]
        return _delimited(pair, matrix) if pair else matrix


def latex_to_omml(latex: str) -> ET.Element:
    """解析数学模式正文，不兼容 Unicode 上下标字符串，不对未知命令降级。"""
    value = _text(latex, "latex", empty=False)
    if not value.isascii() or any(ord(c) < 32 and c not in "\n\r" for c in value):
        raise InvalidArgumentError(r"请用 LaTeX 命令与 _、^ 表达数学符号和上下标，例如 r'\sum_{i=1}^n a_i'")
    value = value.strip()
    for left, right in (("$$", "$$"), ("$", "$"), (r"\(", r"\)"), (r"\[", r"\]")):
        if value.startswith(left) and value.endswith(right):
            value = value[len(left):-len(right)].strip()
            break
    try:
        return _m("oMath", *_Parser(value).sequence())
    except RecursionError as exc:
        raise InvalidArgumentError("LaTeX 嵌套层数过多") from exc


# 单独的 w:p 片段会被部分 WPS 版本当作普通文字，须传入完整的 Flat OPC 包。
def formula_package(math: ET.Element, *, inline: bool = False, leading_break: bool = False) -> str:
    content = math if inline else _m("oMathPara", math)
    paragraph = ET.tostring(content, encoding="unicode")
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<?mso-application progid="Word.Document"?>'
        '<pkg:package xmlns:pkg="http://schemas.microsoft.com/office/2006/xmlPackage">'
        '<pkg:part pkg:name="/_rels/.rels" pkg:contentType="application/vnd.openxmlformats-package.relationships+xml">'
        '<pkg:xmlData><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/></Relationships></pkg:xmlData></pkg:part>'
        '<pkg:part pkg:name="/word/document.xml" '
        'pkg:contentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml">'
        '<pkg:xmlData><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><w:body>'
        + ("<w:p/>" if leading_break else "") + "<w:p>" + paragraph + "</w:p>"
        "</w:body></w:document></pkg:xmlData></pkg:part></pkg:package>"
    )
