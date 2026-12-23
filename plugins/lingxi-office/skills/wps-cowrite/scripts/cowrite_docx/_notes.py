"""1.7 脚注与尾注读写、字体设置与删除封装（统一 kind='footnote'|'endnote'）。"""

from __future__ import annotations

from typing import Any, Mapping

from ._types import (
    CapabilityError,
    CharacterFormat,
    InvalidArgumentError,
    NoteInfo,
    NoteKind,
    Target,
    TextRange,
    _HIGHLIGHT_RGB,
    _UNDERLINE,
    _color,
    _int,
    _nonnegative_int,
    _patch_values,
    _text,
)


def _validate_note_kind(kind: Any) -> NoteKind:
    if kind not in ("footnote", "endnote"):
        raise InvalidArgumentError("kind 必须为 footnote 或 endnote")
    return kind


def _parse_note(item: Mapping[str, Any], kind: NoteKind, fallback_idx: int) -> NoteInfo:
    cli_index = _int(item.get("index"))
    idx = (cli_index - 1) if (cli_index is not None and cli_index >= 1) else fallback_idx
    begin, end = _int(item.get("begin")), _int(item.get("end"))
    span = TextRange(begin, end) if (begin is not None and end is not None and 0 <= begin < end) else None
    text = item.get("text")
    return NoteInfo(
        index=idx,
        kind=kind,
        text=text if isinstance(text, str) else "",
        range=span,
    )


def _note_font_style(character: CharacterFormat) -> dict[str, Any]:
    patch = _patch_values(character, CharacterFormat)
    if not patch:
        raise InvalidArgumentError("至少提供一个有效字符格式字段")
    unsupported = set(patch) - {
        "font_family",
        "font_size_pt",
        "bold",
        "italic",
        "underline",
        "strike_through",
        "color",
    }
    if unsupported:
        raise CapabilityError(
            "脚注字体设置不支持以下字段：" + ", ".join(sorted(unsupported))
        )
    font_style: dict[str, Any] = {}
    if "font_family" in patch:
        font_style["font_name"] = patch["font_family"]
    if "font_size_pt" in patch:
        font_style["font_size"] = patch["font_size_pt"]
    for src, dst in (
        ("bold", "bold"),
        ("italic", "italic"),
        ("strike_through", "strike_through"),
    ):
        if src in patch:
            font_style[dst] = patch[src]
    if "underline" in patch:
        font_style["underline"] = _UNDERLINE[patch["underline"]]
    if "color" in patch:
        color = _color(patch["color"], special="auto")
        if color == "auto":
            font_style["color_index"] = "0"
        elif color in _HIGHLIGHT_RGB:
            font_style["color_index"] = str(_HIGHLIGHT_RGB[color])
        else:
            raise CapabilityError("脚注字色仅支持 16 种 WdColorIndex 预设色或 auto")
    return font_style


class NotesMixin:
    """挂载到 Document 上的脚注与尾注操作方法。"""

    def list_notes(self, *, kind: NoteKind = "footnote") -> list[NoteInfo]:
        """列出文档中的全部脚注或尾注；返回项的 index 从 0 开始。"""
        note_kind = _validate_note_kind(kind)
        action = f"footnote_endnotes.{note_kind}_list"
        key = "footnotes" if note_kind == "footnote" else "endnotes"
        items = self._request(action).get(key)
        if not isinstance(items, list):
            return []
        return [
            _parse_note(item, note_kind, i)
            for i, item in enumerate(items)
            if isinstance(item, dict)
        ]

    def insert_note(
        self,
        target: Target,
        text: str,
        *,
        kind: NoteKind = "footnote",
    ) -> NoteInfo:
        """在指定段落或字符区间插入脚注或尾注，返回新建注释信息（0-based index）。"""
        note_kind = _validate_note_kind(kind)
        _text(text, "注释文字", empty=False)
        if type(target) is int:
            _nonnegative_int(target, "target")
            count = self._count()
            if target >= count:
                raise InvalidArgumentError("段落索引超界")
            resp = self._request(
                f"footnote_endnotes.{note_kind}_by_paragraph",
                write=True,
                paragraph_index=target + 1,
                text=text,
            )
        elif isinstance(target, TextRange):
            self._target(target)
            resp = self._request(
                f"footnote_endnotes.{note_kind}_by_range",
                write=True,
                range={"begin": target.start, "end": target.end},
                text=text,
            )
        else:
            raise InvalidArgumentError("target 必须为段落索引或 TextRange")
        item = resp.get("item") if isinstance(resp, Mapping) else None
        if isinstance(item, Mapping):
            return _parse_note(item, note_kind, 0)
        return NoteInfo(index=0, kind=note_kind, text=text)

    def update_note(
        self,
        index: int,
        text: str,
        *,
        kind: NoteKind = "footnote",
    ) -> None:
        """修改指定脚注或尾注的文字内容；index 从 0 开始。"""
        note_kind = _validate_note_kind(kind)
        _nonnegative_int(index, "index")
        _text(text, "注释文字", empty=False)
        self._request(
            f"footnote_endnotes.{note_kind}_text",
            write=True,
            index=index + 1,
            text=text,
        )

    def delete_note(
        self,
        index: int,
        *,
        kind: NoteKind = "footnote",
    ) -> None:
        """删除指定脚注或尾注；index 从 0 开始。"""
        note_kind = _validate_note_kind(kind)
        _nonnegative_int(index, "index")
        self._request(
            f"footnote_endnotes.{note_kind}_data",
            write=True,
            verb="delete",
            index=index + 1,
        )

    def set_note_font(
        self,
        index: int,
        character: CharacterFormat,
        *,
        kind: NoteKind = "footnote",
    ) -> None:
        """设置脚注字体格式；CLI 2.9.17 仅支持脚注，传入 endnote 时抛出 CapabilityError。"""
        note_kind = _validate_note_kind(kind)
        _nonnegative_int(index, "index")
        font_style = _note_font_style(character)
        if note_kind == "endnote":
            raise CapabilityError("CLI 暂仅支持设置脚注字体，不支持设置尾注字体")
        self._request(
            "footnote_endnotes.footnote_font",
            write=True,
            verb="update",
            index=index + 1,
            font_style=font_style,
        )
