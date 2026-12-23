"""1.11 多级编号与列表编辑封装（语义化预设 + 自定义编号 + 重新编号/移除）。"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from ._types import (
    CLIError,
    CapabilityError,
    InvalidArgumentError,
    ListBlock,
    ListInfo,
    ListNumberStyle,
    ListStyle,
    Target,
    TextRange,
    _LIST_NUMBER_STYLES,
    _LIST_STYLES,
    _int,
    _nonnegative_int,
    _positive_int,
    _text,
    _validate_nonempty_sequence,
)


def _normalize_list_items(
    paragraphs: Sequence[int | tuple[int, int]],
    total_paragraphs: int,
) -> list[tuple[int, int]]:
    seq = _validate_nonempty_sequence(paragraphs, "paragraphs")
    normalized: list[tuple[int, int]] = []
    for entry in seq:
        if type(entry) is int:
            idx, level = entry, 1
        elif (
            isinstance(entry, tuple)
            and len(entry) == 2
            and type(entry[0]) is int
            and type(entry[1]) is int
        ):
            idx, level = entry
        else:
            raise InvalidArgumentError("paragraphs 元素必须为段落索引 int 或 (段落索引, 级别 1-9) 二元组")
        _nonnegative_int(idx, "paragraph_index")
        if idx >= total_paragraphs:
            raise InvalidArgumentError(f"段落索引 {idx} 超界")
        if not 1 <= level <= 9:
            raise InvalidArgumentError("列表级别 level 必须在 1 到 9 之间")
        normalized.append((idx, level))
    return normalized


class ListsMixin:
    """挂载到 Document 上的列表与多级编号操作方法。"""

    def apply_list(
        self,
        paragraphs: Sequence[int | tuple[int, int]],
        *,
        style: ListStyle = "decimal_outline",
        template_index: int | None = None,
        continue_previous: bool | None = None,
    ) -> list[ListInfo]:
        """为一组段落应用项目符号、编号或大纲多级列表。

        paragraphs 支持 [4, 5, 6] 或 [(4, 1), (5, 2), (6, 3)]（0-based 段落索引, 1-9 级别）。
        """
        if not isinstance(style, str) or style not in _LIST_STYLES:
            raise InvalidArgumentError("无效的列表样式，可选：" + ", ".join(_LIST_STYLES))
        gallery_type, default_template = _LIST_STYLES[style]
        if template_index is not None:
            _positive_int(template_index, "template_index")
            if template_index > 7:
                raise InvalidArgumentError("template_index 必须在 1 到 7 之间")
            tpl = template_index
        else:
            tpl = default_template
        if continue_previous is not None and type(continue_previous) is not bool:
            raise InvalidArgumentError("continue_previous 必须是布尔值")

        total = self._count()
        items = _normalize_list_items(paragraphs, total)

        if gallery_type == 3:
            payload_items = []
            for pos, (p_idx, lvl) in enumerate(items):
                entry: dict[str, Any] = {"paragraph_index": p_idx + 1, "level": lvl}
                if pos == 0 and continue_previous is not None:
                    entry["is_continue"] = continue_previous
                payload_items.append(entry)
            try:
                resp = self._request(
                    "lists.apply_with_level",
                    write=True,
                    gallery_type=3,
                    template_index=tpl,
                    items=payload_items,
                )
            except CLIError as error:
                if str(error.code) != "400100":
                    raise
                return self._apply_multilevel_fallback(items, tpl, continue_previous)
            results = resp.get("results") if isinstance(resp, Mapping) else None
            if not isinstance(results, list):
                return []
            parsed: list[ListInfo] = []
            for row in results:
                if not isinstance(row, Mapping):
                    continue
                p_1 = _int(row.get("paragraph_index"))
                if p_1 is None or p_1 < 1:
                    continue
                parsed.append(
                    ListInfo(
                        paragraph_index=p_1 - 1,
                        level=_int(row.get("list_level")),
                        text=str(row.get("list_string") or ""),
                        list_type="outline",
                    )
                )
            return parsed

        # gallery_type == 1 (bullet) 或 2 (number)：按段顺序调用 lists.data 保障续接。
        first_continue = continue_previous if continue_previous is not None else False
        for pos, (p_idx, lvl) in enumerate(items):
            self._request(
                "lists.data",
                write=True,
                scope="paragraphs",
                verb="update",
                paragraph_index=p_idx + 1,
                gallery_type=str(gallery_type),
                template_index=tpl,
                level=lvl,
                is_continue=first_continue if pos == 0 else True,
            )
        return [self.read_list_info(p_idx) for p_idx, _ in items]

    def _apply_multilevel_fallback(
        self,
        items: list[tuple[int, int]],
        template_index: int,
        continue_previous: bool | None,
    ) -> list[ListInfo]:
        first_continue = continue_previous if continue_previous is not None else False
        for pos, (p_idx, lvl) in enumerate(items):
            span = self._range(p_idx)
            if span is None:
                raise CapabilityError(f"第 {p_idx} 段无法获取字符范围，不能应用多级列表")
            self._request(
                "lists.multilevel",
                write=True,
                begin=span.start,
                end=span.end,
                level=lvl,
                template_index=template_index,
                is_continue=first_continue if pos == 0 else True,
            )
        return [self.read_list_info(p_idx) for p_idx, _ in items]

    def set_list_number_format(
        self,
        paragraph: int,
        *,
        number_format: str,
        number_style: ListNumberStyle | int = "arabic",
        level: int = 1,
        font_family: str | None = None,
    ) -> None:
        """为段落所在列表设置自定义编号格式（如 number_style='chinese', number_format='%1、'）。"""
        _nonnegative_int(paragraph, "paragraph")
        if paragraph >= self._count():
            raise InvalidArgumentError("段落索引超界")
        _text(number_format, "number_format", empty=False)
        _positive_int(level, "level")
        if level > 9:
            raise InvalidArgumentError("level 必须在 1 到 9 之间")

        if isinstance(number_style, str):
            if number_style not in _LIST_NUMBER_STYLES:
                raise InvalidArgumentError(
                    "无效的 number_style，可选：" + ", ".join(_LIST_NUMBER_STYLES)
                )
            style_code = _LIST_NUMBER_STYLES[number_style]
        elif type(number_style) is int and number_style >= 0:
            style_code = number_style
        else:
            raise InvalidArgumentError("number_style 必须为预设名称或非负整数枚举值")

        params: dict[str, Any] = {
            "paragraph_index": paragraph + 1,
            "level": level,
            "number_style": style_code,
            "number_format": number_format,
        }
        if font_family is not None:
            params["font_name"] = _text(font_family, "font_family", empty=False)
        self._request("lists.number_format", write=True, **params)

    def restart_list(self, paragraph: int) -> None:
        """从指定段落起重新开始列表编号（如重新从 1 开始）；paragraph 从 0 开始。"""
        _nonnegative_int(paragraph, "paragraph")
        if paragraph >= self._count():
            raise InvalidArgumentError("段落索引超界")
        self._request("lists.restart", write=True, paragraph_index=paragraph + 1)

    def remove_list(self, target: Target) -> None:
        """移除指定段落或字符区间的列表编号与项目符号格式。"""
        if type(target) is int:
            _nonnegative_int(target, "target")
            if target >= self._count():
                raise InvalidArgumentError("段落索引超界")
            span = self._range(target)
            if span is None:
                raise CapabilityError("该段落无法获取有效字符范围，不能移除列表格式")
            begin, end = span.start, span.end
        elif isinstance(target, TextRange):
            self._target(target)
            begin, end = target.start, target.end
        else:
            raise InvalidArgumentError("target 必须为段落索引或 TextRange")
        self._request("lists.remove", write=True, begin=begin, end=end)

    def list_blocks(self) -> list[ListBlock]:
        """枚举文档内全部连续列表块（0-based 起止段落索引，两端均包含）。"""
        blocks = self._request("lists.blocks").get("blocks")
        if not isinstance(blocks, list):
            return []
        result: list[ListBlock] = []
        for idx, item in enumerate(blocks):
            if not isinstance(item, Mapping):
                continue
            first, last = _int(item.get("first_paragraph")), _int(item.get("last_paragraph"))
            if first is None or last is None or first < 1 or last < first:
                continue
            result.append(ListBlock(index=idx, start_paragraph=first - 1, end_paragraph=last - 1))
        return result

    def read_list_info(self, paragraph: int) -> ListInfo:
        """读取指定段落当前的列表层级、编号文字与类型；paragraph 从 0 开始。"""
        _nonnegative_int(paragraph, "paragraph")
        if paragraph >= self._count():
            raise InvalidArgumentError("段落索引超界")
        info = self._request(
            "lists.data",
            scope="paragraphs",
            verb="query",
            paragraph_index=paragraph + 1,
        ).get("list_info")
        if not isinstance(info, Mapping):
            return ListInfo(paragraph_index=paragraph, level=None, text="", list_type=None)
        list_type_code = _int(info.get("list_type"))
        list_type_name = info.get("list_type_name")
        is_list = list_type_code not in (None, 0)
        return ListInfo(
            paragraph_index=paragraph,
            level=_int(info.get("list_level_number")) if is_list else None,
            text=str(info.get("list_string") or ""),
            list_type=list_type_name if isinstance(list_type_name, str) and list_type_name else None,
        )
