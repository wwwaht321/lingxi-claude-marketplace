"""以 Flat OPC 插入原生 OMML，用公式列表核对结果。"""

from __future__ import annotations

import unicodedata

from ._latex import formula_package, latex_to_omml
from ._types import (
    CLIError,
    CapabilityError,
    FormulaInfo,
    InvalidArgumentError,
    TextRange,
    _int,
    _nonnegative_int,
)


def _formula_text(text: str) -> str:
    # 云端回读有时将 x 显示为数学斜体 𝐱。只归一化数学字形，保留上下标语义。
    return "".join(unicodedata.normalize("NFKC", c) if 0x1D400 <= ord(c) <= 0x1D7FF else c for c in text)


class FormulasMixin:
    def list_formulas(self) -> list[FormulaInfo]:
        """按正文顺序返回公式对象，包括实际段落与字符范围。"""
        data = self._request("formulas.math", scope="documents", verb="query")
        items = data.get("items", [])
        if not isinstance(items, list) or _int(data.get("count")) != len(items):
            raise CLIError("公式列表缺失或数量不一致")
        result = []
        for i, item in enumerate(items):
            if not isinstance(item, dict) or _int(item.get("index")) != i + 1:
                raise CLIError("公式序号无效")
            paragraph = _int(item.get("paragraph_index"))
            begin, end = _int(item.get("begin")), _int(item.get("end"))
            text, kind = item.get("text"), _int(item.get("type"))
            if (paragraph is None or paragraph < 1 or begin is None or end is None
                    or not 0 <= begin < end or not isinstance(text, str) or kind not in (0, 1)):
                raise CLIError("公式的段落、范围、正文或类型无效")
            result.append(FormulaInfo(i, paragraph - 1, text, TextRange(begin, end), kind))
        return result

    def insert_formula(
        self,
        latex: str,
        *,
        after: int | None = None,
        before: int | None = None,
        paragraph_index: int | None = None,
    ) -> FormulaInfo:
        """将 LaTeX 数学表达式转为原生公式，段前/段后独立成段，paragraph_index 指定段尾。"""
        math = latex_to_omml(latex)
        positions = [i for i in (after, before, paragraph_index) if i is not None]
        if len(positions) > 1:
            raise InvalidArgumentError("after、before、paragraph_index 互斥")
        if positions:
            _nonnegative_int(positions[0], "段落索引")

        previous = self.list_formulas()
        anchor = positions[0] if positions else self.count() - 1
        if any(f.paragraph_index == anchor for f in previous):
            # 根号等对象有隐藏位置，不能用其纯文本长度推算段落边界。
            count = self.count()
            span = self._range(anchor)
            body = self._paragraph_text(anchor)
            if span is None or not body.endswith("\r") or "\x07" in body:
                raise CapabilityError("无法确认公式所在正文段落的边界")
        else:
            span, body, count = self._paragraph_for_edit(anchor)
        target = anchor
        inline = paragraph_index is not None
        leading_break = False
        if inline or (not positions and body == "\r"):
            # XML 包已有段落结束标记，只选中原段落的结束标记，避免多出一段。
            start, end = span.end - 1, span.end
            if any(f.paragraph_index == anchor and f.range.end >= start for f in previous):
                raise CapabilityError("段尾已有公式，请使用 after 独立成段")
        elif before is not None:
            start = end = span.start
        else:
            target += 1
            start = end = span.end
            if target == count:
                # 末段没有下一段的段首，用包内首个空段结束原正文。
                leading_break = True
                start -= 1

        xml = formula_package(math, inline=inline, leading_break=leading_break)
        self._request("xmls.insert", write=True, begin=start, end=end, xml=xml)
        # xmls.insert 的回执可能为空或仍指向原区间。必须按实际对象位置核实。
        current = self.list_formulas()
        expected_start = start + int(leading_break)
        matches = [f for f in current if f.paragraph_index == target and f.range.start == expected_start]
        if len(current) != len(previous) + 1 or len(matches) != 1:
            raise CLIError("目标位置未确认新增公式，请回读文档，勿重复插入")

        added = matches[0]
        # WPS 把结构边界投影为 CR，省略求和符号、根号和矩阵括号。
        expected = "".join(node.text or "" for node in math.iter("m:t"))
        structured = any(child.tag != "m:r" for child in math)
        if ((structured and "\r" not in added.text)
                or _formula_text(added.text.replace("\r", "")) != _formula_text(expected)):
            raise CLIError("新增公式的内容或结构与预期不符，请核对文档，勿重复插入")
        remaining = [_formula_text(f.text) for f in current if f is not added]
        if remaining != [_formula_text(f.text) for f in previous]:
            raise CLIError("已有公式内容发生变化，请核对文档，勿重试或批量清理公式")
        return added
