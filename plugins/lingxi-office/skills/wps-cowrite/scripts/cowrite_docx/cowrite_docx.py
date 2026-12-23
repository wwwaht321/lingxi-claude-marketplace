"""DOCX 协同编辑统一封装入口。

保持 `from cowrite_docx import cowrite_docx` 与既有 `Document` 接口完全兼容，
内部按能力域拆分至 `_transport`、`_jsapi`、`_types`、`_tables`、`_layout`、
`_images`、`_notes`、`_lists`、`_formulas`。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import functools
import json
import re
import subprocess  # noqa: F401 - 供测试 patch cowrite_docx.subprocess.run 使用
from typing import Any, Mapping

from cowrite_canvas import begin_canvas_edit
from cowrite_save import save_document

from ._formulas import FormulasMixin
from ._images import ImagesMixin
from ._jsapi import exec_jsapi
from ._layout import LayoutMixin
from ._lists import ListsMixin
from ._notes import NotesMixin
from ._tables import TablesMixin
from ._transport import (
    _DOC_TYPE,
    _DRIVE_ACTIONS,
    _WPS_ACTIONS,
    TransportError,
    _cli_path,
    _invoke_cli,
    _safe_message,
    _stderr_error,
    _unwrap,
)
from ._types import (
    Alignment,
    AmbiguousMatchError,
    BreakKind,
    CLIError,
    CapabilityError,
    CharacterFormat,
    Color,
    ConflictError,
    DocumentError,
    FormatKind,
    FormatReading,
    FormulaInfo,
    FormatValue,
    HeaderFooterKind,
    ImageInfo,
    ImageKind,
    ImageTarget,
    ImageWrap,
    InvalidArgumentError,
    LineSpacing,
    ListBlock,
    ListInfo,
    ListNumberStyle,
    ListStyle,
    NotFoundError,
    NoteInfo,
    NoteKind,
    OleObjectInfo,
    Orientation,
    PageNumberAlignment,
    PageNumberLocation,
    PageNumberStyle,
    PageSetup,
    PageSetupPatch,
    PaperSize,
    ParagraphFormat,
    ParagraphInfo,
    SpacingMode,
    Target,
    TableInfo,
    TextRange,
    Underline,
    _ALIGNMENT,
    _BOOL_FONT,
    _COLOR_NAMES,
    _HIGHLIGHT_RGB,
    _KIND,
    _PALETTE,
    _SPACING,
    _UNDERLINE,
    _boolean,
    _color,
    _float,
    _int,
    _nonnegative_int,
    _number,
    _number_text,
    _patch_values,
    _read_color,
    _text,
)


# wps.texts.border 使用 WdBorderType、WdLineStyle 和 WdLineWidth（1/8 磅）。
_BORDER_SIDES = {-1: "top", -2: "left", -3: "bottom", -4: "right"}
_BORDER_STYLES = {"single": 1, "dotted": 2, "dashed": 3, "double": 7, "triple": 8}
_BORDER_NAMES = {code: name for name, code in _BORDER_STYLES.items()}
_BORDER_NAMES[0] = "none"
_BORDER_WIDTHS_PT = (0.25, 0.5, 0.75, 1, 1.5, 2.25, 3, 4.5, 6)
_BORDER_PT_BY_WIDTH = {int(pt * 8): pt for pt in _BORDER_WIDTHS_PT}



def _text_units(text: str) -> int:
    """WPS 正文字符位置按 UTF-16 code unit 计数。"""
    try:
        return len(text.encode("utf-16-le")) // 2
    except UnicodeEncodeError:
        raise InvalidArgumentError("文字包含无效的 Unicode 字符") from None


def _text_slice(text: str, start: int, end: int) -> str:
    try:
        return text.encode("utf-16-le")[start * 2 : end * 2].decode("utf-16-le")
    except UnicodeError:
        raise InvalidArgumentError("字符位置不能拆开一个 Unicode 字符") from None


def _public_text(text: str, *, paragraph: bool = False) -> str:
    # Strip only the implicit ending, preserving explicit blank paragraphs.
    if paragraph:
        text = text.removesuffix("\r")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _to_native_text(text: str) -> str:
    return _public_text(text).replace("\n", "\r")


def _expected_text(actual: str, expected: str | None, *, paragraph: bool = False) -> None:
    if expected is None:
        return
    _text(expected, "expected_text")
    if _public_text(actual, paragraph=paragraph) == _public_text(expected, paragraph=paragraph):
        return
    raise ConflictError("目标文字已变化，请重新读取并定位后再修改")


# Paragraph ends as WPS counts them (measured): \r; \r\x07 at a table cell end;
# and a section break \x0c, which ends its paragraph without a following \r.
# A page break is its own paragraph "\x0c\r", so that \x0c is paragraph text.
_PARAGRAPH_END = re.compile("\r\x07?|\x0c(?!\r)")


def _split_paragraphs(native: str, formulas: tuple[FormulaInfo, ...] = ()) -> tuple[list[tuple[str, int]], int]:
    """按段落标记切分全文，返回 [(段落正文, 起始位置)] 和正文位置总长。

    表格单元格结尾 \\r\\x07 在全文中占两个字符，在 WPS 位置中只占一个位置。
    """
    paragraphs: list[tuple[str, int]] = []
    # OMath 的 CR 是结构分隔符；根号隐藏的次数等位置未必出现在纯文本里。
    separators: dict[int, int] = {}
    hidden: dict[int, int] = {}
    for formula in formulas:
        i = formula.paragraph_index
        separators[i] = separators.get(i, 0) + formula.text.count("\r")
        hidden[i] = hidden.get(i, 0) + formula.range.end - formula.range.start - _text_units(formula.text)
    position = last = 0
    for mark in _PARAGRAPH_END.finditer(native):
        i = len(paragraphs)
        if separators.get(i, 0) and mark.group() == "\r":
            separators[i] -= 1
            continue
        body = native[last:mark.start()]
        paragraphs.append((body, position))
        position += _text_units(body) + hidden.get(i, 0) + 1
        last = mark.end()
    if last < len(native):
        paragraphs.append((native[last:], position))
        position += _text_units(native[last:]) + hidden.get(len(paragraphs) - 1, 0)
    return paragraphs, position


_MAX_TEXT_WRITES = 3
_MERGE_GAP = 4


def _merge_edits(
    old: str, new: str, blocks: list[tuple[int, int, int, int]]
) -> list[tuple[int, int, str]]:
    """合并相邻的差量片段，减少写入次数；返回 [(old 起点, old 终点, 新文字)]。"""

    def mergeable(left: tuple[int, int, int, int], right: tuple[int, int, int, int]) -> bool:
        return "\r" not in old[left[1] : right[0]]

    merged: list[tuple[int, int, int, int]] = []
    for block in blocks:
        if merged and block[0] - merged[-1][1] < _MERGE_GAP and mergeable(merged[-1], block):
            merged[-1] = (merged[-1][0], block[1], merged[-1][2], block[3])
        else:
            merged.append(block)
    while len(merged) > _MAX_TEXT_WRITES:
        gaps = [
            (merged[k + 1][0] - merged[k][1], k)
            for k in range(len(merged) - 1)
            if mergeable(merged[k], merged[k + 1])
        ]
        if not gaps:
            break
        _, k = min(gaps)
        merged[k : k + 2] = [(merged[k][0], merged[k + 1][1], merged[k][2], merged[k + 1][3])]
    return [(i, j, new[a:b]) for i, j, a, b in merged]


def _outline_level(value: Any) -> int | None:
    level = _int(value)
    if level in (0, 10):
        return 0
    return level if level is not None and 1 <= level <= 9 else None


def _font_values(info: Mapping[str, Any]) -> dict[str, FormatValue]:
    result: dict[str, Any] = {}
    if isinstance(info.get("font_name"), str) and info["font_name"]:
        result["font_family"] = info["font_name"]
    for source, target in (
        ("font_size", "font_size_pt"),
        ("spacing", "character_spacing_pt"),
        ("scaling", "scale_percent"),
    ):
        value = _float(info.get(source))
        if value is not None:
            result[target] = value
    for key in _BOOL_FONT:
        value = _boolean(info.get(key))
        if value is not None:
            result[key] = value
    underline = _int(info.get("underline"))
    if underline in _UNDERLINE.values():
        result["underline"] = next(key for key, number in _UNDERLINE.items() if number == underline)
    color = (
        _read_color(info["color"])
        if "color" in info
        else _read_color(info.get("color_index"), indexed=True)
    )
    if color is not None:
        result["color"] = color
    if "highlight_color" in info:
        highlight = _read_color(info["highlight_color"], indexed=True, highlight=True)
        if highlight is not None:
            result["highlight"] = highlight
    return result


def _paragraph_values(info: Mapping[str, Any]) -> dict[str, FormatValue]:
    result: dict[str, Any] = {}
    alignment = _int(info.get("alignment"))
    if alignment in _ALIGNMENT.values():
        result["alignment"] = next(key for key, number in _ALIGNMENT.items() if number == alignment)
    for name in ("left_indent", "right_indent", "first_line_indent", "space_before", "space_after"):
        value = _float(info.get(name))
        if value is not None:
            result[name + "_pt"] = value
    spacing = info.get("line_spacing")
    value = _float(spacing.get("spacing_value")) if isinstance(spacing, dict) else _float(spacing)
    if value is not None:
        result["line_spacing_pt"] = value
    # The service normalizes line-spacing rules. Do not invent the original mode.
    outline = _outline_level(info.get("outline_level"))
    if outline is not None:
        result["outline_level"] = outline
    for key in ("keep_with_next", "keep_together", "page_break_before", "widow_control"):
        value = _boolean(info.get(key))
        if value is not None:
            result[key] = value
    return result


def _format_operations(
    paragraph: ParagraphFormat | None, character: CharacterFormat | None
) -> list[tuple[str, dict[str, Any]]]:
    # One batch call per format kind; each item is a WPS property name/value pair.
    p = _patch_values(paragraph, ParagraphFormat)
    c = _patch_values(character, CharacterFormat)
    operations: list[tuple[str, dict[str, Any]]] = []
    items: list[dict[str, str]] = []
    if "alignment" in p:
        items.append({"key": "Alignment", "value": str(_ALIGNMENT[p["alignment"]])})
    for name, key in (
        ("left_indent_pt", "LeftIndent"),
        ("right_indent_pt", "RightIndent"),
        ("first_line_indent_pt", "FirstLineIndent"),
        ("space_before_pt", "SpaceBefore"),
        ("space_after_pt", "SpaceAfter"),
    ):
        if name in p:
            items.append({"key": key, "value": _number_text(p[name])})
    if "line_spacing" in p:
        spacing = p["line_spacing"]
        items.append({"key": "LineSpacingRule", "value": _SPACING[spacing.mode]})
        if spacing.value is not None:
            # A multiple is stored as points: one line is 12pt.
            points = spacing.value * 12 if spacing.mode == "multiple" else spacing.value
            items.append({"key": "LineSpacing", "value": _number_text(points)})
    for name, key in (
        ("keep_with_next", "KeepWithNext"),
        ("keep_together", "KeepTogether"),
        ("page_break_before", "PageBreakBefore"),
        ("widow_control", "WidowControl"),
    ):
        if name in p:
            items.append({"key": key, "value": "true" if p[name] else "false"})
    if items:
        operations.append(("texts.format_batch", {"format_items": items}))

    font: list[dict[str, str]] = []
    for name, key in (
        ("font_family", "Name"),
        ("font_size_pt", "Size"),
        ("character_spacing_pt", "Spacing"),
        ("scale_percent", "Scaling"),
    ):
        if name in c:
            font.append(
                {"key": key, "value": c[name] if name == "font_family" else _number_text(c[name])}
            )
    for name, key in (
        ("bold", "Bold"),
        ("italic", "Italic"),
        ("strike_through", "StrikeThrough"),
        ("double_strike_through", "DoubleStrikeThrough"),
        ("superscript", "Superscript"),
        ("subscript", "Subscript"),
    ):
        if name in c:
            font.append({"key": key, "value": "true" if c[name] else "false"})
    if "underline" in c:
        font.append({"key": "Underline", "value": str(_UNDERLINE[c["underline"]])})
    if "color" in c:
        color = _color(c["color"], special="auto")
        # WPS colors are BGR integers; -16777216 is the automatic color.
        value = -16777216 if color == "auto" else int(color[5:7] + color[3:5] + color[1:3], 16)
        font.append({"key": "Color", "value": str(value)})
    if font:
        operations.append(("texts.font_batch", {"font_items": font}))
    if "highlight" in c:
        color = _color(c["highlight"], special="none")
        index = 0 if color == "none" else _HIGHLIGHT_RGB[color]
        operations.append(("texts.highlight", {"font_style": {"highlight_color": index}}))
    return operations


class Document(TablesMixin, LayoutMixin, ImagesMixin, NotesMixin, ListsMixin, FormulasMixin):
    """绑定一个 DOCX 的统一入口。

    file_id 与 link_id 二选一，调用 CLI 时使用同名参数。构造器只保存标识，不发起请求。
    写方法以底层写入响应为准，不自动回读验证；调用方可按需读取确认。
    """

    def __init__(self, link_id: str | None = None, *, file_id: str | None = None) -> None:
        if (file_id is None) == (link_id is None):
            raise InvalidArgumentError("file_id 与 link_id 必须且只能传一个")
        name, value = ("link_id", link_id) if file_id is None else ("file_id", file_id)
        if not isinstance(value, str) or not value.strip():
            raise InvalidArgumentError(name + " 必须是非空字符串")
        value = value.strip()
        if "://" in value:
            raise InvalidArgumentError("请传入 " + name + "，而非完整文档链接")
        self._doc_id = value
        self._identity = {name: value}

    def _request(self, action: str, *, write: bool = False, **params: Any) -> Mapping[str, Any]:
        if write:
            # 经 stderr 发出 skill 指令，宿主据此打开 c_canvas_edit 组件；同一文档由宿主去重。
            begin_canvas_edit(self._identity, _DOC_TYPE)
        try:
            data = _invoke_cli("wps", action, {**self._identity, **params})
        except TransportError as error:
            raise CLIError(str(error), error.code) from None
        if write:
            save_document(self._doc_id)
        return data

    def _exec_jsapi(self, js_code: str, *, write: bool = False) -> Any:
        """通用文字 JSAPI 执行入口（不区分 _local）。"""
        return exec_jsapi(self._identity, js_code, write=write)

    def _count(self, action: str = "texts.count") -> int:
        count = _int(self._request(action).get("count"))
        if count is None or count < 0:
            raise CLIError("CLI 未提供有效数量")
        return count

    def _index_param(self, index: int, *, section: bool = False) -> int:
        _nonnegative_int(index, "section" if section else "index")
        return index + 1

    def _range(self, index: int) -> TextRange | None:
        data = self._request("texts.range", paragraph_index=index + 1)
        start, end = _int(data.get("range_begin")), _int(data.get("range_end"))
        if start is None or end is None or start < 0 or end <= start:
            return None
        return TextRange(start, end)

    def _paragraph_text(self, index: int) -> str:
        value = self._request(
            "texts.content", scope="paragraphs", verb="query", paragraph_index=index + 1
        ).get("content")
        if not isinstance(value, str):
            raise CLIError("CLI 未提供段落文本")
        return value

    def _target(self, target: Target) -> dict[str, Any]:
        if type(target) is int:
            return {"scope": "paragraphs", "paragraph_index": self._index_param(target)}
        if not isinstance(target, TextRange):
            raise InvalidArgumentError("target 必须为段落索引或 TextRange")
        target.__post_init__()
        count = self._count()
        limit = self._range(count - 1) if count else None
        if limit is None:
            raise CapabilityError("CLI 无法提供正文范围上界")
        if target.end > limit.end:
            raise InvalidArgumentError("字符区间超出正文范围")
        return {"scope": "ranges", "begin": target.start, "end": target.end}

    def _paragraph_format(self, index: int) -> Mapping[str, Any]:
        # 2.7.1 needs key even though its reference query example omits it.
        result = self._request(
            "texts.format", scope="paragraphs", verb="query", paragraph_index=index + 1, key="Alignment"
        )
        info = result.get("format_info")
        if not isinstance(info, dict):
            raise CLIError("CLI 未提供段落格式对象")
        return info

    def count(self) -> int:
        """查询正文段落总数，包含空段落；每次调用均从 CLI 读取。"""
        return self._count()

    def read_text(self) -> str:
        """读取正文纯文本，换行统一为普通换行，不包含页眉页脚。"""
        content = self._request("texts.content", scope="documents", verb="query").get("content")
        if not isinstance(content, str):
            raise CLIError("CLI 未提供正文文本")
        return _public_text(content, paragraph=True)

    def read_paragraph(self, index: int) -> ParagraphInfo:
        """读取第 index 段的正文、正文范围和结构；空段正文为空字符串。"""
        self._index_param(index)
        content, span, structure = self._parallel([
            lambda: self._paragraph_text(index),
            lambda: self._optional_range(index),
            lambda: self._structures([index]),
        ])
        if span is not None:
            end = span.end - 1 if content.endswith("\r") else span.end
            if _text_units(content) != span.end - span.start or end <= span.start:
                span = None
            else:
                span = TextRange(span.start, end)
        level, style = structure.get(index, (None, None))
        return ParagraphInfo(index, _public_text(content, paragraph=True), span, level, style)

    def read_paragraphs(self, start: int = 0, end: int | None = None) -> list[ParagraphInfo]:
        """一次读取 [start, end) 段落的正文、正文范围和结构；end 省略时读到文末。"""
        _nonnegative_int(start, "start")
        if end is not None and (_nonnegative_int(end, "end") <= start):
            raise InvalidArgumentError("end 必须大于 start")
        content, count = self._parallel([
            lambda: self._request("texts.content", scope="documents", verb="query").get("content"),
            self.count,
        ])
        if not isinstance(content, str):
            raise CLIError("CLI 未提供正文文本")
        paragraphs, total = _split_paragraphs(content)
        if len(paragraphs) > count:
            paragraphs, total = _split_paragraphs(content, tuple(self.list_formulas()))
        if len(paragraphs) != count:
            raise CapabilityError("正文与段落数不一致，无法可靠定位段落，请按段落索引读取")
        if start >= count:
            raise InvalidArgumentError("start 段落索引超界")
        indexes = list(range(start, count if end is None else min(end, count)))
        last, structure = self._parallel([
            lambda: self._optional_range(count - 1),
            lambda: self._structures(indexes),
        ])
        # Offsets come from the full text; use them only when they match WPS.
        located = last is not None and last.start == paragraphs[-1][1] and last.end == total
        result = []
        for index in indexes:
            body, begin = paragraphs[index]
            units = _text_units(body)
            span_end = paragraphs[index + 1][1] - 1 if index + 1 < count else begin + units
            if index == count - 1 and content.endswith(("\r", "\r\x07", "\x0c")):
                span_end = total - 1
            span = TextRange(begin, span_end) if located and units and span_end > begin else None
            level, style = structure.get(index, (None, None))
            result.append(ParagraphInfo(index, _public_text(body), span, level, style))
        return result

    def _parallel(self, calls: list[Any]) -> list[Any]:
        """并发执行互不依赖的读操作，按传入顺序返回结果。"""
        if not calls:
            return []
        with ThreadPoolExecutor(max_workers=min(len(calls), 8)) as pool:
            futures = [pool.submit(call) for call in calls]
            return [future.result() for future in futures]

    def _optional_range(self, index: int) -> TextRange | None:
        try:
            return self._range(index)
        except CLIError:
            return None

    def _structures(self, indexes: list[int]) -> dict[int, tuple[int | None, str | None]]:
        """批量读取段落大纲级别和样式名；不可用时返回空映射，不影响正文读取。"""
        chunks = [indexes[i : i + 100] for i in range(0, len(indexes), 100)]

        def query(chunk: list[int]) -> list[Any]:
            try:
                items = self._request(
                    "texts.structure", paragraph_indexes=[i + 1 for i in chunk]
                ).get("structures")
            except CLIError:
                return []
            return items if isinstance(items, list) else []

        result: dict[int, tuple[int | None, str | None]] = {}
        for items in (
            self._parallel([functools.partial(query, chunk) for chunk in chunks]) if chunks else []
        ):
            for item in items:
                index = _int(item.get("paragraph_index")) if isinstance(item, dict) else None
                if index is None or index < 1:
                    continue
                style = item.get("style_name")
                result[index - 1] = (
                    _outline_level(item.get("outline_level")),
                    style if isinstance(style, str) and style else None,
                )
        return result

    def find(self, text: str) -> list[TextRange]:
        """按 CLI 内置搜索语义返回全部命中；未命中返回 []，空搜索词非法。"""
        _text(text, "搜索词", empty=False)
        text = _to_native_text(text)
        trimmed = text.strip()
        if trimmed != text:
            return self._find_with_whitespace(text, trimmed)
        return self._search(text)

    def _search(self, text: str) -> list[TextRange]:
        ranges = self._request("texts.search", find_text=text, is_all=True).get("ranges")
        if not isinstance(ranges, list):
            raise CLIError("CLI 未提供搜索结果数组")
        result = []
        for item in ranges:
            if not isinstance(item, dict):
                raise CLIError("CLI 搜索区间无效")
            begin, end = _int(item.get("begin")), _int(item.get("end"))
            if begin is None or end is None or begin < 0 or end <= begin:
                raise CLIError("CLI 搜索区间无效")
            result.append(TextRange(begin, end))
        return result

    def _find_with_whitespace(self, text: str, trimmed: str) -> list[TextRange]:
        hits = self._search(trimmed) if trimmed else None
        if hits == []:
            return []
        native, _ = self._native_text(for_search=True)
        body = native.removesuffix("\r")
        result = []
        if hits is None:
            offset = previous = 0
            length = _text_units(text)
            for match in re.finditer(re.escape(text), body):
                start = offset + _text_units(body[previous : match.start()])
                offset = start + length
                result.append(TextRange(start, offset))
                previous = match.end()
            return result

        leading, _, trailing = text.partition(trimmed)
        prefix, suffix = leading.encode("utf-16-le"), trailing.encode("utf-16-le")
        encoded = body.encode("utf-16-le")
        needle = trimmed.casefold()
        next_start = 0
        for hit in sorted(hits, key=lambda hit: hit.start):
            begin, end = hit.start * 2, hit.end * 2
            start, stop = begin - len(prefix), end + len(suffix)
            if start < next_start or stop > len(encoded):
                continue
            if encoded[start:begin] != prefix or encoded[end:stop] != suffix:
                continue
            if encoded[begin:end].decode("utf-16-le", errors="surrogatepass").casefold() == needle:
                result.append(TextRange(start // 2, stop // 2))
                next_start = stop
        return result

    def _paragraph_for_edit(self, index: int) -> tuple[TextRange, str, int]:
        _nonnegative_int(index, "index")
        count = self._count()
        if index >= count:
            raise InvalidArgumentError("段落索引超界")
        text = self._paragraph_text(index)
        span = self._range(index)
        if span is None or not text.endswith("\r") or any(char in text for char in ("\x07", "\x0c")):
            raise CapabilityError("该段落包含复杂内容，无法可靠修改")
        if _text_units(text) != span.end - span.start:
            raise CapabilityError("段落文字与字符范围不一致，无法可靠修改")
        return span, text, count

    def _native_text(self, *, for_search: bool = False) -> tuple[str, int]:
        count = self._count()
        limit = self._range(count - 1) if count else None
        if limit is None:
            raise CapabilityError("CLI 无法提供正文范围上界")
        text = self._request("texts.content", scope="documents", verb="query").get("content")
        if isinstance(text, str):
            if _text_units(text) == limit.end:
                return text, limit.end
            if for_search:
                # WPS counts a cell's CR + cell mark as one position.
                text = text.replace("\r\x07", "\x07")
                if _text_units(text) == limit.end:
                    return text, limit.end
        raise CapabilityError("正文文字与字符范围不一致，无法可靠定位")

    def _selected_text(self, target: TextRange) -> tuple[str, str, int]:
        if not isinstance(target, TextRange):
            raise InvalidArgumentError("target 必须为段落索引或 TextRange")
        target.__post_init__()
        text, limit = self._native_text()
        if target.end > limit:
            raise InvalidArgumentError("字符区间超出正文范围")
        # Validate both boundaries, including a collapsed Unicode surrogate.
        _text_slice(text, 0, target.start)
        return _text_slice(text, target.start, target.end), text, limit

    def _update_range_text(self, begin: int, end: int, content: str) -> None:
        self._request(
            "texts.content",
            write=True,
            scope="ranges",
            verb="update",
            begin=begin,
            end=end,
            content=content,
        )

    def _restore_paragraph(self, index: int, style: str, before: Mapping[str, Any]) -> None:
        info = self._request("texts.style", paragraph_index=index + 1).get("style_info")
        current_style = info.get("style_name") if isinstance(info, dict) else None
        if current_style != style:
            self._request(
                "styles.data",
                write=True,
                scope="paragraphs",
                paragraph_index=index + 1,
                style_name=style,
            )
        properties = {
            "alignment": "Alignment",
            "first_line_indent": "FirstLineIndent",
            "left_indent": "LeftIndent",
            "right_indent": "RightIndent",
            "space_before": "SpaceBefore",
            "space_after": "SpaceAfter",
            "line_spacing_rule": "LineSpacingRule",
            "line_spacing": "LineSpacing",
            "outline_level": "OutlineLevel",
            "keep_with_next": "KeepWithNext",
            "keep_together": "KeepTogether",
            "page_break_before": "PageBreakBefore",
            "widow_control": "WidowControl",
        }
        # The CLI omits zero and false values, so a missing key means 0.
        actual = self._paragraph_format(index)
        changed = {name for name in properties if before.get(name, 0) != actual.get(name, 0)}
        if changed & {"line_spacing", "line_spacing_rule"}:
            # Setting the rule can rewrite the spacing value; restore them together.
            changed |= {"line_spacing", "line_spacing_rule"}
        items = [
            {"key": key, "value": json.dumps(before.get(name, 0))}
            for name, key in properties.items()
            if name in changed
        ]
        if items:
            self._request(
                "texts.format_batch",
                write=True,
                scope="paragraphs",
                verb="update",
                paragraph_index=index + 1,
                format_items=items,
            )

    def _update_text_parts(self, begin: int, old: str, new: str) -> None:
        # Equal blocks stay in the document with their original run formatting.
        # Apply right to left so earlier coordinates remain valid after a write.
        offsets = [0]
        for char in old:
            offsets.append(offsets[-1] + _text_units(char))
        blocks = [
            (i, j, a, b)
            for tag, i, j, a, b in SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
            if tag != "equal"
        ]
        for start, end, content in reversed(_merge_edits(old, new, blocks)):
            self._update_range_text(begin + offsets[start], begin + offsets[end], content)

    def update_text(self, target: Target, text: str, *, expected_text: str | None = None) -> None:
        """更新段落正文或选区；未改动的文字保留原有字符格式。"""
        _text(text, "更新文字")
        text = _to_native_text(text)
        _text_units(text)
        if expected_text is not None:
            _text(expected_text, "expected_text")
        if type(target) is int:
            if "\x0c" in text:
                raise InvalidArgumentError("更新文字不能包含分页；请按段落编辑")
            span, raw, _ = self._paragraph_for_edit(target)
            _expected_text(raw, expected_text, paragraph=True)
            old = raw[:-1]
            begin = span.start
        else:
            if not isinstance(target, TextRange):
                raise InvalidArgumentError("target 必须为段落索引或 TextRange")
            old, _, limit = self._selected_text(target)
            final = target.end == limit and old.endswith("\r")
            _expected_text(old, expected_text, paragraph=final)
            begin = target.start
            if final:
                old = old[:-1]
        if any(char in old + text for char in ("\x01", "\x07", "\x13", "\x14", "\x15", "\ufffc")):
            raise CapabilityError("目标包含域、嵌入对象或表格结构，无法作为纯文字更新")
        self._update_text_parts(begin, old, text)

    def delete(self, target: Target, *, expected_text: str | None = None) -> None:
        """删除选区文字或完整段落；文档至少保留一个段落。"""
        if expected_text is not None:
            _text(expected_text, "expected_text")
        restore_from: tuple[int, str, Mapping[str, Any]] | None = None
        if type(target) is int:
            span, old, count = self._paragraph_for_edit(target)
            _expected_text(old, expected_text, paragraph=True)
            if count <= 1:
                raise CapabilityError('文档至少需要保留一个段落；清空正文请使用 update_text(index, "")')
            if target == count - 1:
                previous, _, current_count = self._paragraph_for_edit(target - 1)
                if current_count != count or previous.end != span.start:
                    raise ConflictError("段落结构已变化，请重新读取并定位")
                style_info = self._request("texts.style", paragraph_index=target).get("style_info")
                previous_style = style_info.get("style_name") if isinstance(style_info, dict) else None
                if not isinstance(previous_style, str) or not previous_style:
                    raise CapabilityError("无法确认前一段的样式，不能可靠删除末段")
                previous_format = self._paragraph_format(target - 1)
                restore_from = target - 1, previous_style, previous_format
                # Word protects the final paragraph mark. Remove the preceding
                # separator and last paragraph's text, leaving that final mark.
                span = TextRange(previous.end - 1, span.end - 1)
        else:
            if not isinstance(target, TextRange):
                raise InvalidArgumentError("target 必须为段落索引或 TextRange")
            old, _, limit = self._selected_text(target)
            final = target.end == limit and old.endswith("\r")
            _expected_text(old, expected_text, paragraph=final)
            end = target.end - 1 if final else target.end
            if end == target.start:
                return
            span = TextRange(target.start, end)
            if final:
                old = old[:-1]
        if "\x07" in old:
            raise CapabilityError("不能通过文字选区删除表格结构，请缩小选区")
        self._update_range_text(span.start, span.end, "")
        if restore_from is not None:
            self._restore_paragraph(*restore_from)

    def insert_inline(self, text: str, *, at: int) -> None:
        """在正文字符位置插入非空文字；不创建新段落，格式由插入点继承。"""
        _text(text, "插入文字", empty=False)
        _text_units(text)
        _nonnegative_int(at, "at")
        if any(char in text for char in ("\r", "\n", "\x07", "\x0c", "\x13", "\x14", "\x15")):
            raise InvalidArgumentError("行内插入只接受单行文字；多段文字请使用 insert() 或 update_text()")
        body, limit = self._native_text()
        if at >= limit:
            raise InvalidArgumentError("插入位置超出正文范围，请使用读取或搜索返回的位置")
        _text_slice(body, 0, at)
        self._update_range_text(at, at, text)

    def replace(self, old: str, new: str, *, all: bool = False) -> None:
        """默认恰好一个命中才替换；all=True 替换全部；new='' 删除命中文字。"""
        _text(old, "原文字", empty=False)
        _text(new, "替换文字")
        old, new = _to_native_text(old), _to_native_text(new)
        if type(all) is not bool:
            raise InvalidArgumentError("all 必须为布尔值")
        hits = self.find(old)
        if not hits:
            raise NotFoundError("未找到待替换文字")
        if not all and len(hits) != 1:
            raise AmbiguousMatchError("搜索结果不唯一；显式指定 all=True 才能全部替换")
        if old != old.strip():
            for hit in reversed(hits):
                self._update_range_text(hit.start, hit.end, new)
            return
        self._request(
            "texts.replace",
            write=True,
            scope="documents",
            find_text=old,
            replace_text=new,
            is_all=all,
        )

    def insert(
        self,
        text: str,
        *,
        after: int | None = None,
        before: int | None = None,
        paragraph: ParagraphFormat | None = None,
        character: CharacterFormat | None = None,
    ) -> None:
        """插入新段落；before/after 互斥，省略位置时追加到文尾。"""
        _text(text, "插入文字", empty=False)
        explicit = _format_operations(paragraph, character)
        if before is not None and after is not None:
            raise InvalidArgumentError("before 和 after 不能同时指定")
        if before is not None:
            _nonnegative_int(before, "before")
        if after is not None:
            _nonnegative_int(after, "after")
        count = self._count()
        if count < 1:
            raise CapabilityError("CLI 未提供可插入的初始段落")
        if after is not None and after >= count:
            raise InvalidArgumentError("after 段落索引超界")
        if before is not None and before >= count:
            raise InvalidArgumentError("before 段落索引超界")
        position = before if before is not None else count if after is None else after + 1
        normalized = _to_native_text(text)
        inserted = normalized.count("\r") + 1
        placeholder = count == 1 and not self._paragraph_text(0).strip("\r\n")
        if placeholder:
            position = 0
            self._request(
                "texts.content",
                write=True,
                scope="paragraphs",
                verb="update",
                paragraph_index=1,
                content=normalized,
            )
        elif before is not None:
            self._request(
                "texts.content",
                write=True,
                scope="paragraphs",
                verb="insert",
                paragraph_index=position + 1,
                position="before",
                text=normalized + "\r",
            )
        elif not self._insert_by_split(position - 1, normalized):
            self._request(
                "texts.content",
                write=True,
                scope="paragraphs",
                verb="insert",
                paragraph_index=position,
                position="after",
                text="\r" + normalized,
            )
        if explicit:
            for target in range(position, position + inserted):
                self._apply(explicit, {"scope": "paragraphs", "paragraph_index": target + 1})

    def _insert_by_split(self, index: int, normalized: str) -> bool:
        """在第 index 段之后插入段落，并让新段落完整继承该段格式。"""
        text, span = self._parallel([
            lambda: self._paragraph_text(index),
            lambda: self._optional_range(index),
        ])
        body = text[:-1] if text.endswith("\r") else ""
        if (
            not body
            or span is None
            or _text_units(text) != span.end - span.start
            or any(char in body for char in ("\x01", "\x07", "\x0c", "\x13", "\x14", "\x15", "\ufffc"))
        ):
            return False
        last = body[-1]
        if ord(last) < 32:
            return False
        at = span.start + _text_units(body) - _text_units(last)
        inserted = last + "\r" + normalized
        self._update_range_text(at, at, inserted)
        duplicate = at + _text_units(inserted)
        self._update_range_text(duplicate, duplicate + _text_units(last), "")
        return True

    def _border_paragraph(self, target: Target) -> int:
        """将选区映射到唯一的 1-based 段落，使用含段落标记的原生范围。"""
        if type(target) is int:
            index = self._index_param(target)
            if index > self._count():
                raise InvalidArgumentError("段落索引超界")
            return index
        if not isinstance(target, TextRange):
            raise InvalidArgumentError("target 必须为段落索引或 TextRange")
        lo, hi = 0, self._count()
        while lo < hi:
            mid = (lo + hi) // 2
            span = self._range(mid)
            if span is None:
                raise CapabilityError("无法获取段落范围，请核实后传入段落索引")
            if target.start < span.start:
                hi = mid
            elif target.start >= span.end:
                lo = mid + 1
            elif target.end > span.end:
                raise InvalidArgumentError("边框选区必须在同一段落内")
            else:
                return mid + 1
        raise InvalidArgumentError("选区不在正文段落范围内")

    def set_paragraph_border(
        self,
        target: Target,
        *,
        line_style: str = "single",
        color: str | None = None,
        line_width_pt: float | None = None,
    ) -> None:
        """给目标段落四边设置统一边框。颜色用 #RRGGBB，线宽用磅。"""
        if not isinstance(line_style, str) or line_style not in _BORDER_STYLES:
            raise InvalidArgumentError("line_style 可选 " + "、".join(_BORDER_STYLES))
        style: dict[str, Any] = {"line_style": _BORDER_STYLES[line_style]}
        if color is not None:
            if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                raise InvalidArgumentError("color 必须为 #RRGGBB")
            style["color"] = color.upper()
        if line_width_pt is not None:
            width = _number(line_width_pt, "line_width_pt")
            if width not in _BORDER_WIDTHS_PT:
                raise InvalidArgumentError(f"line_width_pt 须为 {_BORDER_WIDTHS_PT} 中的磅值")
            style["line_width"] = int(width * 8)
        self._request(
            "texts.border", write=True, scope="paragraphs", verb="update",
            paragraph_index=self._border_paragraph(target), border_style={"all": style},
        )

    def get_paragraph_border(self, target: Target) -> dict[str, dict[str, Any]]:
        """按 top、left、bottom、right 返回各边的线型、颜色和磅值。"""
        result = self._request(
            "texts.border", scope="paragraphs", verb="query",
            paragraph_index=self._border_paragraph(target),
        )
        items = result.get("border_info")
        if not isinstance(items, list):
            raise CLIError("CLI 未提供段落边框信息")
        sides = {}
        for item in items:
            if not isinstance(item, Mapping):
                raise CLIError("段落边框数据无效")
            side = _BORDER_SIDES.get(_int(item.get("side")))
            if side is None:
                continue
            code = _int(item.get("line_style"))
            if code is None or side in sides:
                raise CLIError("段落边框线型缺失或边重复")
            width = _int(item.get("line_width"))
            sides[side] = {
                "line_style": _BORDER_NAMES.get(code, code),
                "color": _read_color(item.get("color")),
                "line_width_pt": _BORDER_PT_BY_WIDTH.get(width) if code else None,
            }
        if len(sides) != 4:
            raise CLIError("CLI 未返回完整的四边信息")
        return sides

    def get_format(self, target: Target, *, kind: FormatKind) -> FormatReading:
        """读取 CLI 支持的格式信息。"""
        if not isinstance(kind, str) or kind not in ("paragraph", "character"):
            raise InvalidArgumentError("kind 必须为 paragraph/character")
        if kind == "paragraph":
            if type(target) is not int:
                raise InvalidArgumentError("段落格式读取必须指定段落索引")
            return FormatReading(kind, target, _paragraph_values(self._paragraph_format(target)))
        params = self._target(target)
        info = self._request("texts.font", verb="query", **params).get("font_style_info")
        if not isinstance(info, dict):
            raise CLIError("CLI 未提供字符格式对象")
        return FormatReading(kind, target, _font_values(info))

    def set_format(
        self,
        target: Target,
        *,
        paragraph: ParagraphFormat | None = None,
        character: CharacterFormat | None = None,
    ) -> None:
        """局部更新格式；至少传入一个含有效字段的补丁。"""
        operations = _format_operations(paragraph, character)
        if not operations:
            raise InvalidArgumentError("至少提供一个有效格式字段")
        params = self._target(target)
        self._apply(operations, params)

    def _apply(
        self, operations: list[tuple[str, dict[str, Any]]], target: Mapping[str, Any]
    ) -> None:
        for action, params in operations:
            self._request(action, write=True, **target, **params)


__all__ = [
    "Document",
    "TextRange",
    "ParagraphInfo",
    "LineSpacing",
    "ParagraphFormat",
    "CharacterFormat",
    "FormatReading",
    "FormulaInfo",
    "TableInfo",
    "PageSetup",
    "PageSetupPatch",
    "ImageInfo",
    "OleObjectInfo",
    "NoteInfo",
    "ListBlock",
    "ListInfo",
    "DocumentError",
    "InvalidArgumentError",
    "NotFoundError",
    "AmbiguousMatchError",
    "CapabilityError",
    "ConflictError",
    "CLIError",
]
