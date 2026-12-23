"""DOCX 封装的公共数据类型、枚举映射、异常与参数校验。"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import math
import re
from typing import Any, Literal, Mapping, Sequence, TypeAlias

HeaderFooterKind: TypeAlias = Literal["default", "first", "even"]
FormatKind: TypeAlias = Literal["paragraph", "character"]
Alignment: TypeAlias = Literal["left", "center", "right", "justify", "distributed"]
Underline: TypeAlias = Literal[
    "none", "single", "words", "double", "dotted", "thick", "dashed", "dot_dash", "wavy"
]
SpacingMode: TypeAlias = Literal[
    "single", "one_and_half", "double", "at_least", "exact", "multiple"
]
Orientation: TypeAlias = Literal["portrait", "landscape"]
PaperSize: TypeAlias = Literal["A4", "A3", "A5", "Letter", "Legal", "B5"]
BreakKind: TypeAlias = Literal[
    "page",
    "next_page_section",
    "continuous_section",
    "even_page_section",
    "odd_page_section",
    "column",
    "line",
]
PageNumberLocation: TypeAlias = Literal["footer", "header"]
PageNumberAlignment: TypeAlias = Literal["left", "center", "right"]
PageNumberStyle: TypeAlias = Literal[
    "arabic", "upper_roman", "lower_roman", "upper_letter", "lower_letter"
]
ImageKind: TypeAlias = Literal["inline", "floating"]
ImageWrap: TypeAlias = Literal[
    "inline", "square", "tight", "through", "none", "top_bottom", "behind", "front"
]
NoteKind: TypeAlias = Literal["footnote", "endnote"]
ListStyle: TypeAlias = Literal[
    "bullet",
    "number",
    "chinese_number",
    "decimal_outline",
    "chinese_outline",
    "chinese_number_outline",
    "paren_outline",
    "chapter_outline",
]
ListNumberStyle: TypeAlias = Literal[
    "arabic",
    "upper_roman",
    "lower_roman",
    "upper_letter",
    "lower_letter",
    "chinese",
    "chinese_legal",
    "circled",
    "bullet",
]
# 普通颜色为 #RRGGBB；auto 表示自动色；高亮另外接受 none 表示清除。
Color: TypeAlias = str
FormatValue: TypeAlias = str | int | float | bool


class DocumentError(RuntimeError):
    """文档操作异常的基类；不携带原始 CLI 响应或回读验证数据。"""


class InvalidArgumentError(DocumentError, ValueError):
    """参数、索引、区间或互斥参数不合法。"""


class NotFoundError(DocumentError):
    """替换或目标查找时未找到对象；find 未命中则直接返回空列表。"""


class AmbiguousMatchError(DocumentError):
    """默认唯一替换出现多个命中，且调用者未指定 all=True。"""


class CapabilityError(DocumentError):
    """请求超出已支持能力，或写入前无法可靠定位目标。"""


class ConflictError(DocumentError):
    """当前文字与 expected_text 不一致；尚未执行本次写入。"""


class CLIError(DocumentError):
    """CLI 进程、认证、传输或业务操作报错；不表示已自动回滚。"""

    def __init__(self, message: str, code: int | str | None = None):
        super().__init__(message)
        self.code = code


_ALIGNMENT = {"left": 0, "center": 1, "right": 2, "justify": 3, "distributed": 4}
_UNDERLINE = {
    "none": 0,
    "single": 1,
    "words": 2,
    "double": 3,
    "dotted": 4,
    "thick": 6,
    "dashed": 7,
    "dot_dash": 9,
    "wavy": 11,
}
_SPACING = {
    "single": "0",
    "one_and_half": "1",
    "double": "2",
    "at_least": "3",
    "exact": "4",
    "multiple": "5",
}
_KIND = {"default": 1, "first": 2, "even": 3}
_BOOL_FONT = (
    "bold",
    "italic",
    "strike_through",
    "double_strike_through",
    "superscript",
    "subscript",
)
_BOOL_PARAGRAPH = (
    "keep_with_next",
    "keep_together",
    "page_break_before",
    "widow_control",
)
_PALETTE = {
    1: "#000000",
    2: "#0000FF",
    3: "#00FFFF",
    4: "#00FF00",
    5: "#FF00FF",
    6: "#FF0000",
    7: "#FFFF00",
    8: "#FFFFFF",
    9: "#000080",
    10: "#008080",
    11: "#008000",
    12: "#800080",
    13: "#800000",
    14: "#808000",
    15: "#808080",
    16: "#C0C0C0",
}
_COLOR_NAMES = dict(
    zip(
        (
            "black",
            "blue",
            "turquoise",
            "brightgreen",
            "pink",
            "red",
            "yellow",
            "white",
            "darkblue",
            "teal",
            "green",
            "violet",
            "darkred",
            "darkyellow",
            "gray50",
            "gray25",
        ),
        range(1, 17),
    )
)
_HIGHLIGHT_RGB = {color: index for index, color in _PALETTE.items()}

_ORIENTATION = {"portrait": 0, "landscape": 1}
_ORIENTATION_BY_CODE = {0: "portrait", 1: "landscape"}
# 纵向宽高（磅）
_PAPER_SIZES: dict[str, tuple[float, float]] = {
    "A4": (595.3, 841.9),
    "A3": (841.9, 1190.55),
    "A5": (419.55, 595.3),
    "Letter": (612.0, 792.0),
    "Legal": (612.0, 1008.0),
    "B5": (498.9, 708.65),
}
_BREAK_TYPES: dict[str, int] = {
    "next_page_section": 2,
    "continuous_section": 3,
    "even_page_section": 4,
    "odd_page_section": 5,
    "line": 6,
    "page": 7,
    "column": 8,
}
_PAGE_NUMBER_STYLES: dict[str, str] = {
    "arabic": "0",
    "upper_roman": "1",
    "lower_roman": "2",
    "upper_letter": "3",
    "lower_letter": "4",
}
_PAGE_NUMBER_ALIGNMENTS = ("left", "center", "right")
_IMAGE_WRAPS: dict[str, int] = {
    "square": 0,
    "tight": 1,
    "through": 2,
    "none": 3,
    "top_bottom": 4,
    "behind": 5,
    "front": 6,
    "inline": 7,
}
# 基于 kdocs-cli 2.9.17 实测验证的列表库与模板映射 (gallery_type, template_index)
_LIST_STYLES: dict[str, tuple[int, int]] = {
    "bullet": (1, 1),
    "chinese_number": (2, 1),          # 一、 / 二、 / 三、
    "number": (2, 3),                  # 1. / 2. / 3.
    "chinese_outline": (3, 1),         # 一、 / （一） / 1．
    "chinese_number_outline": (3, 2),  # 一、 / 1． / （1）
    "paren_outline": (3, 3),           # （一） / 1． / （1）
    "chapter_outline": (3, 4),         # 第一章 / 一、 / 1．
    "decimal_outline": (3, 5),         # 1. / 1.1. / 1.1.1.
}
_LIST_NUMBER_STYLES: dict[str, int] = {
    "arabic": 0,
    "upper_roman": 1,
    "lower_roman": 2,
    "upper_letter": 3,
    "lower_letter": 4,
    "circled": 18,
    "bullet": 23,
    "chinese_legal": 38,
    "chinese": 39,
}


def _text(value: Any, label: str, *, empty: bool = True) -> str:
    if not isinstance(value, str) or (not empty and not value):
        raise InvalidArgumentError(label + " 必须为" + ("非空" if not empty else "") + "字符串")
    return value


def _nonnegative_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 0:
        raise InvalidArgumentError(label + " 必须是非负整数，不能使用布尔值或负索引")
    return value


def _positive_int(value: Any, label: str) -> int:
    if type(value) is not int or value < 1:
        raise InvalidArgumentError(label + " 必须是正整数")
    return value


def _number(value: Any, label: str, *, minimum: float | None = None, strict: bool = False) -> float:
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise InvalidArgumentError(label + " 必须是有限数值")
    if minimum is not None and (value < minimum or (strict and value == minimum)):
        raise InvalidArgumentError(label + " 超出允许范围")
    return float(value)


def _color(value: Any, *, special: str) -> str:
    if not isinstance(value, str):
        raise InvalidArgumentError("颜色必须为 #RRGGBB 字符串")
    if value.lower() == special:
        return special
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise InvalidArgumentError("颜色必须为 #RRGGBB 或 " + special)
    return value.upper()


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _int(value: Any) -> int | None:
    number = _float(value)
    return int(number) if number is not None and number.is_integer() else None


def _boolean(value: Any) -> bool | str | None:
    if type(value) is bool:
        return value
    if str(value).lower() in ("true", "false"):
        return str(value).lower() == "true"
    number = _int(value)
    if number in (0, 1, -1):
        return number != 0
    return "mixed" if number in (9999999, -9999999) else None


def _number_text(value: float) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else repr(number)


def _read_color(value: Any, *, indexed: bool = False, highlight: bool = False) -> str | None:
    if isinstance(value, str):
        if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            return value.upper()
        name = value.lower()
        if name in ("auto", "none", "nohighlight"):
            return "none" if highlight else "auto"
        if name in _COLOR_NAMES:
            return _PALETTE[_COLOR_NAMES[name]]
    number = _int(value)
    if number in (9999999, -9999999):
        return "mixed"
    if number == -16777216:
        return "auto"
    if indexed:
        if number == 0:
            return "none" if highlight else "auto"
        if number in _PALETTE:
            return _PALETTE[number]
        if highlight:
            return None
    if number is not None and 0 <= number <= 0xFFFFFF:
        return "#%02X%02X%02X" % (number & 255, (number >> 8) & 255, (number >> 16) & 255)
    return None


@dataclass(frozen=True)
class TextRange:
    """正文选区 [start, end)；使用读取或搜索返回的位置。"""

    start: int
    end: int

    def __post_init__(self) -> None:
        _nonnegative_int(self.start, "start")
        _nonnegative_int(self.end, "end")
        if self.end <= self.start:
            raise InvalidArgumentError("end 必须大于 start")


Target: TypeAlias = int | TextRange


@dataclass(frozen=True)
class FormulaInfo:
    """可编辑 OMath 公式。公式、段落均从 0 编号，math_type 为 0（独立）或 1（行内）。"""

    index: int
    paragraph_index: int
    text: str
    range: TextRange
    math_type: int


@dataclass(frozen=True)
class ParagraphInfo:
    """段落正文及位置；空段或无法定位时 range 为 None，index 从 0 开始。

    level 为大纲级别（0 正文，1-9 标题），style 为段落样式名；未能读取时为 None。
    """

    index: int
    text: str
    range: TextRange | None = None
    level: int | None = None
    style: str | None = None

    def __str__(self) -> str:
        """显示段落索引、结构、可用范围和正文。"""
        parts = [f"[{self.index}]"]
        if self.level is not None:
            parts.append(f"level={self.level}")
        if self.style:
            parts.append(f"style={self.style}")
        if self.range is None:
            parts.append("range=None")
        else:
            parts.append(f"range={self.range.start}-{self.range.end}")
        return " ".join(parts) + f" | {self.text}"

    __repr__ = __str__


@dataclass(frozen=True)
class LineSpacing:
    """exact/at_least 的 value 是磅；multiple 的 value 是倍率。

    single/one_and_half/double 不传 value。
    """

    mode: SpacingMode
    value: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or self.mode not in _SPACING:
            raise InvalidArgumentError("无效的行距模式")
        if self.mode in ("single", "one_and_half", "double"):
            if self.value is not None:
                raise InvalidArgumentError("固定倍率行距不接受 value")
        else:
            _number(self.value, "行距", minimum=0, strict=True)


@dataclass(frozen=True)
class ParagraphFormat:
    """段落格式补丁；None 表示不修改，0 表示显式归零，长度单位为磅。"""

    alignment: Alignment | None = None
    left_indent_pt: float | None = None
    right_indent_pt: float | None = None
    first_line_indent_pt: float | None = None
    space_before_pt: float | None = None
    space_after_pt: float | None = None
    line_spacing: LineSpacing | None = None
    keep_with_next: bool | None = None
    keep_together: bool | None = None
    page_break_before: bool | None = None
    widow_control: bool | None = None

    def __post_init__(self) -> None:
        if self.alignment is not None and (not isinstance(self.alignment, str) or self.alignment not in _ALIGNMENT):
            raise InvalidArgumentError("无效的段落对齐方式")
        for name in ("left_indent_pt", "right_indent_pt", "first_line_indent_pt"):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name)
        for name in ("space_before_pt", "space_after_pt"):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name, minimum=0)
        if self.line_spacing is not None and not isinstance(self.line_spacing, LineSpacing):
            raise InvalidArgumentError("line_spacing 必须为 LineSpacing")
        for name in _BOOL_PARAGRAPH:
            value = getattr(self, name)
            if value is not None and type(value) is not bool:
                raise InvalidArgumentError(name + " 必须是布尔值")


@dataclass(frozen=True)
class CharacterFormat:
    """字符格式补丁；None 不修改，False 明确取消对应效果。

    color 接受 #RRGGBB/auto；highlight 接受 #RRGGBB/none。
    高亮仅支持底层可精确表示的颜色，其他颜色在写入前拒绝。
    """

    font_family: str | None = None
    font_size_pt: float | None = None
    bold: bool | None = None
    italic: bool | None = None
    underline: Underline | None = None
    strike_through: bool | None = None
    double_strike_through: bool | None = None
    superscript: bool | None = None
    subscript: bool | None = None
    color: Color | None = None
    highlight: Color | None = None
    character_spacing_pt: float | None = None
    scale_percent: float | None = None

    def __post_init__(self) -> None:
        if self.font_family is not None:
            _text(self.font_family, "字体名称", empty=False)
        for name in _BOOL_FONT:
            if getattr(self, name) is not None and type(getattr(self, name)) is not bool:
                raise InvalidArgumentError(name + " 必须是布尔值")
        for name in ("font_size_pt", "scale_percent"):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name, minimum=0, strict=True)
        if self.character_spacing_pt is not None:
            _number(self.character_spacing_pt, "character_spacing_pt")
        if self.underline is not None and (not isinstance(self.underline, str) or self.underline not in _UNDERLINE):
            raise InvalidArgumentError("无效的下划线类型")
        if self.color is not None:
            _color(self.color, special="auto")
        if self.highlight is not None:
            color = _color(self.highlight, special="none")
            if color != "none" and color not in _HIGHLIGHT_RGB:
                raise CapabilityError("该高亮色无法由 CLI 精确表示")


@dataclass(frozen=True)
class FormatReading:
    """CLI 实际返回的已规范化字段；缺失字段省略，不补造完整格式片段。"""

    kind: FormatKind
    target: Target
    values: Mapping[str, FormatValue] = field(default_factory=dict)


@dataclass(frozen=True)
class TableInfo:
    """表格维度与内容；index、行号、列号均从 0 开始。"""

    index: int
    rows: int
    cols: int
    cells: tuple[tuple[str, ...], ...] = ()

    def __str__(self) -> str:
        header = f"[table {self.index}] {self.rows}x{self.cols}"
        if not self.cells:
            return header
        lines = [header]
        for r_idx, row in enumerate(self.cells):
            lines.append(f"  row {r_idx}: " + " | ".join(row))
        return "\n".join(lines)

    __repr__ = __str__


@dataclass(frozen=True)
class PageSetup:
    """节的页面设置读取结果；长度单位均为磅（pt），section 从 0 开始。"""

    section: int
    orientation: Orientation | None = None
    page_width_pt: float | None = None
    page_height_pt: float | None = None
    top_margin_pt: float | None = None
    bottom_margin_pt: float | None = None
    left_margin_pt: float | None = None
    right_margin_pt: float | None = None
    header_distance_pt: float | None = None
    footer_distance_pt: float | None = None
    gutter_pt: float | None = None
    different_first_page: bool | None = None
    different_odd_even: bool | None = None


@dataclass(frozen=True)
class PageSetupPatch:
    """节页面设置补丁；None 表示保持原样，长度单位均为磅（pt）。

    paper_size 与 page_width_pt/page_height_pt 可单独或组合使用（显式宽高优先）。
    """

    orientation: Orientation | None = None
    paper_size: PaperSize | None = None
    page_width_pt: float | None = None
    page_height_pt: float | None = None
    top_margin_pt: float | None = None
    bottom_margin_pt: float | None = None
    left_margin_pt: float | None = None
    right_margin_pt: float | None = None
    header_distance_pt: float | None = None
    footer_distance_pt: float | None = None
    gutter_pt: float | None = None

    def __post_init__(self) -> None:
        if self.orientation is not None and (
            not isinstance(self.orientation, str) or self.orientation not in _ORIENTATION
        ):
            raise InvalidArgumentError("orientation 必须为 portrait 或 landscape")
        if self.paper_size is not None and (
            not isinstance(self.paper_size, str) or self.paper_size not in _PAPER_SIZES
        ):
            raise InvalidArgumentError("不支持的 paper_size，可选：" + ", ".join(_PAPER_SIZES))
        for name in ("page_width_pt", "page_height_pt"):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name, minimum=0, strict=True)
        for name in (
            "top_margin_pt",
            "bottom_margin_pt",
            "left_margin_pt",
            "right_margin_pt",
            "header_distance_pt",
            "footer_distance_pt",
            "gutter_pt",
        ):
            if getattr(self, name) is not None:
                _number(getattr(self, name), name, minimum=0)


@dataclass(frozen=True)
class ImageInfo:
    """文档图片信息（同时覆盖内联图与环绕后的浮动图片）。"""

    id: str
    kind: ImageKind
    index: int
    paragraph_index: int | None = None
    width_pt: float | None = None
    height_pt: float | None = None
    name: str | None = None
    title: str | None = None
    range: TextRange | None = None

    def __str__(self) -> str:
        parts = [f"[{self.id}]", f"kind={self.kind}"]
        if self.paragraph_index is not None:
            parts.append(f"para={self.paragraph_index}")
        if self.width_pt is not None and self.height_pt is not None:
            parts.append(f"size={self.width_pt:g}x{self.height_pt:g}pt")
        if self.name:
            parts.append(f"name={self.name}")
        return " ".join(parts)

    __repr__ = __str__


ImageTarget: TypeAlias = ImageInfo | str | int


@dataclass(frozen=True)
class OleObjectInfo:
    """浮动嵌入式 OLE 对象的快照。形状编号在增删后可能被复用。"""

    id: str
    name: str
    left_pt: float | None
    top_pt: float | None
    width_pt: float | None
    height_pt: float | None
    _doc_id: str = field(repr=False)


@dataclass(frozen=True)
class NoteInfo:
    """脚注或尾注读取结果；index 从 0 开始。"""

    index: int
    kind: NoteKind
    text: str
    range: TextRange | None = None

    def __str__(self) -> str:
        loc = f"range={self.range.start}-{self.range.end}" if self.range else "range=None"
        return f"[{self.kind} {self.index}] {loc} | {self.text}"

    __repr__ = __str__


@dataclass(frozen=True)
class ListBlock:
    """连续列表段落区间；段落索引从 0 开始，两端均包含。"""

    index: int
    start_paragraph: int
    end_paragraph: int


@dataclass(frozen=True)
class ListInfo:
    """段落当前列表属性；paragraph_index 从 0 开始，level 为 1-9（非列表时为 None）。"""

    paragraph_index: int
    level: int | None
    text: str
    list_type: str | None = None


def _patch_values(value: Any, expected: type) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, expected):
        raise InvalidArgumentError("格式参数必须为 " + expected.__name__)
    value.__post_init__()
    return {
        item.name: getattr(value, item.name)
        for item in fields(value)
        if getattr(value, item.name) is not None
    }


def _validate_nonempty_sequence(value: Any, label: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or not value:
        raise InvalidArgumentError(label + " 必须为非空列表或元组")
    return value
