"""1.2 页面与分节、1.4 页眉页脚、1.5 页码与分节编号封装。"""

from __future__ import annotations

import json
from typing import Any, Literal

from ._jsapi import exec_jsapi
from ._types import (
    BreakKind,
    CLIError,
    HeaderFooterKind,
    InvalidArgumentError,
    PageNumberAlignment,
    PageNumberLocation,
    PageNumberStyle,
    PageSetup,
    PageSetupPatch,
    Target,
    TextRange,
    _BREAK_TYPES,
    _KIND,
    _ORIENTATION,
    _ORIENTATION_BY_CODE,
    _PAGE_NUMBER_ALIGNMENTS,
    _PAGE_NUMBER_STYLES,
    _PAPER_SIZES,
    _boolean,
    _float,
    _int,
    _nonnegative_int,
    _patch_values,
    _text,
)


def _public_text(text: str, *, paragraph: bool = False) -> str:
    if paragraph:
        text = text.removesuffix("\r")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _to_native_text(text: str) -> str:
    return _public_text(text).replace("\n", "\r")


def _parse_page_setup(section: int, raw: dict[str, Any]) -> PageSetup:
    orient_code = _int(raw.get("orientation"))
    orientation = _ORIENTATION_BY_CODE.get(orient_code) if orient_code is not None else None
    diff_first = _boolean(raw.get("different_first"))
    diff_odd_even = _boolean(raw.get("different_odd_even"))
    return PageSetup(
        section=section,
        orientation=orientation,
        page_width_pt=_float(raw.get("page_width")),
        page_height_pt=_float(raw.get("page_height")),
        top_margin_pt=_float(raw.get("top_margin")),
        bottom_margin_pt=_float(raw.get("bottom_margin")),
        left_margin_pt=_float(raw.get("left_margin")),
        right_margin_pt=_float(raw.get("right_margin")),
        header_distance_pt=_float(raw.get("header_distance")),
        footer_distance_pt=_float(raw.get("footer_distance")),
        gutter_pt=_float(raw.get("gutter")),
        different_first_page=diff_first if isinstance(diff_first, bool) else None,
        different_odd_even=diff_odd_even if isinstance(diff_odd_even, bool) else None,
    )


def _restart_page_number_js(section_1based: int, location: PageNumberLocation, kind_code: int, starting_number: int) -> str:
    collection = "Footers" if location == "footer" else "Headers"
    return (
        "return JSON.stringify((function() {"
        f"var doc = Application.ActiveDocument;"
        f"var sec = doc.Sections.Item({section_1based});"
        f"var hf = sec.{collection}.Item({kind_code});"
        f"hf.PageNumbers.RestartNumberingAtSection = true;"
        f"hf.PageNumbers.StartingNumber = {starting_number};"
        f"return {{ok: true, section: {section_1based}, startingNumber: {starting_number}}};"
        "})());"
    )


class LayoutMixin:
    """挂载到 Document 上的页面、分节、页眉页脚与页码方法。"""

    def section_count(self) -> int:
        """查询文档的节总数。"""
        return self._count("sections.count")

    def _validate_section(self, section: int) -> int:
        _nonnegative_int(section, "section")
        count = self.section_count()
        if section >= count:
            raise InvalidArgumentError("节索引超界")
        return count

    def get_page_setup(self, *, section: int = 0) -> PageSetup:
        """读取指定节的页面设置；section 从 0 开始，长度单位为磅（pt）。"""
        self._validate_section(section)
        result = self._request("sections.page_setup", verb="query", section_index=section + 1)
        info = result.get("page_setup")
        if not isinstance(info, dict):
            raise CLIError("CLI 未提供页面设置对象")
        return _parse_page_setup(section, info)

    def set_page_setup(self, setup: PageSetupPatch, *, section: int = 0) -> None:
        """局部修改指定节的页面设置；切横/竖方向时自动保留未显式修改的边距。"""
        patch = _patch_values(setup, PageSetupPatch)
        if not patch:
            raise InvalidArgumentError("至少提供一个有效页面设置字段")
        self._validate_section(section)

        need_current = "orientation" in patch or "paper_size" in patch
        current = self.get_page_setup(section=section) if need_current else None

        payload: dict[str, Any] = {}
        eff_orientation = (
            patch.get("orientation")
            or (current.orientation if current is not None else None)
            or "portrait"
        )

        if "paper_size" in patch:
            short_w, long_h = _PAPER_SIZES[patch["paper_size"]]
            if eff_orientation == "landscape":
                preset_w, preset_h = long_h, short_w
            else:
                preset_w, preset_h = short_w, long_h
            payload["page_width"] = patch.get("page_width_pt", preset_w)
            payload["page_height"] = patch.get("page_height_pt", preset_h)
        else:
            if "page_width_pt" in patch:
                payload["page_width"] = patch["page_width_pt"]
            if "page_height_pt" in patch:
                payload["page_height"] = patch["page_height_pt"]

        orientation_changed = (
            "orientation" in patch
            and current is not None
            and current.orientation is not None
            and patch["orientation"] != current.orientation
        )
        for field_name, api_key in (
            ("top_margin_pt", "top_margin"),
            ("bottom_margin_pt", "bottom_margin"),
            ("left_margin_pt", "left_margin"),
            ("right_margin_pt", "right_margin"),
        ):
            if field_name in patch:
                payload[api_key] = patch[field_name]
            elif orientation_changed and current is not None:
                existing = getattr(current, field_name)
                if existing is not None:
                    payload[api_key] = existing

        for field_name, api_key in (
            ("header_distance_pt", "header_distance"),
            ("footer_distance_pt", "footer_distance"),
            ("gutter_pt", "gutter"),
        ):
            if field_name in patch:
                payload[api_key] = patch[field_name]

        # 必须先单独设 Orientation，再通过 section_full 写宽高与边距：
        # 在同一次 section_full 中同时传 orientation 与宽高时，内核会先设宽高再按方向互换回来。
        if "orientation" in patch:
            self._request(
                "sections.page_setup",
                write=True,
                verb="update",
                section_index=section + 1,
                key="Orientation",
                value=_ORIENTATION[patch["orientation"]],
            )
        if payload:
            self._request(
                "sections.section_full",
                write=True,
                verb="update",
                section_index=section + 1,
                page_setup_full=payload,
            )

    def insert_break(
        self,
        kind: BreakKind,
        *,
        target: Target | None = None,
        position: Literal["before", "after"] = "after",
    ) -> None:
        """在指定段落或字符区间插入分页符、分节符等分隔符。"""
        if not isinstance(kind, str) or kind not in _BREAK_TYPES:
            raise InvalidArgumentError("无效的分隔符类型，可选：" + ", ".join(_BREAK_TYPES))
        if position not in ("before", "after"):
            raise InvalidArgumentError("position 必须为 before 或 after")
        break_type = _BREAK_TYPES[kind]

        if target is None:
            count = self._count()
            if count < 1:
                raise CLIError("文档没有可定位的段落")
            self._request(
                "breaks.data",
                write=True,
                scope="paragraphs",
                verb="insert",
                paragraph_index=count,
                break_type=break_type,
                position=position,
            )
            return
        if type(target) is int:
            _nonnegative_int(target, "target")
            count = self._count()
            if target >= count:
                raise InvalidArgumentError("段落索引超界")
            self._request(
                "breaks.data",
                write=True,
                scope="paragraphs",
                verb="insert",
                paragraph_index=target + 1,
                break_type=break_type,
                position=position,
            )
            return
        if not isinstance(target, TextRange):
            raise InvalidArgumentError("target 必须为段落索引、TextRange 或 None")
        params = self._target(target)
        self._request(
            "breaks.data",
            write=True,
            verb="insert",
            break_type=break_type,
            **params,
        )

    def read_header(
        self, *, section: int = 0, kind: HeaderFooterKind = "default"
    ) -> str:
        """读取指定节和类型的页眉文字；不改变首页/奇偶页版式开关。"""
        return self._read_header_footer("header", section, kind)

    def read_footer(
        self, *, section: int = 0, kind: HeaderFooterKind = "default"
    ) -> str:
        """读取指定节和类型的页脚文字；不改变首页/奇偶页版式开关。"""
        return self._read_header_footer("footer", section, kind)

    def set_header(
        self, text: str, *, section: int = 0, kind: HeaderFooterKind = "default"
    ) -> None:
        """只修改指定节：隔离相关继承链接后，整体替换为纯文字。"""
        self._set_header_footer("header", text, section, kind)

    def set_footer(
        self, text: str, *, section: int = 0, kind: HeaderFooterKind = "default"
    ) -> None:
        """只修改指定节：隔离相关继承链接后，整体替换为纯文字。"""
        self._set_header_footer("footer", text, section, kind)

    def _read_header_footer(self, part: str, section: int, kind: HeaderFooterKind) -> str:
        if not isinstance(kind, str) or kind not in _KIND:
            raise InvalidArgumentError("kind 必须为 default/first/even")
        index = self._index_param(section, section=True)
        result = self._request(
            f"header_footers.{part}_content",
            verb="query",
            section_index=index,
            header_footer_type=_KIND[kind],
        )
        value = result.get(part + "_content")
        if not isinstance(value, str):
            raise CLIError("CLI 未提供页眉页脚文字")
        return _public_text(value, paragraph=True)

    def _set_header_footer(self, part: str, text: str, section: int, kind: HeaderFooterKind) -> None:
        _text(text, "页眉页脚文字")
        text = _to_native_text(text)
        _nonnegative_int(section, "section")
        if not isinstance(kind, str) or kind not in _KIND:
            raise InvalidArgumentError("kind 必须为 default/first/even")
        count = self._count("sections.count")
        if section >= count:
            raise InvalidArgumentError("节索引超界")
        shared = {"header_footer_type": _KIND[kind]}
        # Break the following boundary BEFORE modifying the current story.
        if section + 1 < count:
            self._request(
                f"header_footers.{part}_link_previous",
                write=True,
                section_index=section + 2,
                enabled=False,
                **shared,
            )
        if section:
            self._request(
                f"header_footers.{part}_link_previous",
                write=True,
                section_index=section + 1,
                enabled=False,
                **shared,
            )
        self._request(
            f"header_footers.{part}_content",
            write=True,
            verb="update",
            section_index=section + 1,
            content=text,
            **shared,
        )

    def set_header_footer_options(
        self,
        *,
        section: int = 0,
        different_first_page: bool | None = None,
        different_odd_even: bool | None = None,
        link_header_to_previous: bool | None = None,
        link_footer_to_previous: bool | None = None,
        kind: HeaderFooterKind = "default",
    ) -> None:
        """配置首页不同、奇偶页不同以及本节页眉/页脚是否链接上一节。"""
        if not isinstance(kind, str) or kind not in _KIND:
            raise InvalidArgumentError("kind 必须为 default/first/even")
        bool_args = {
            "different_first_page": different_first_page,
            "different_odd_even": different_odd_even,
            "link_header_to_previous": link_header_to_previous,
            "link_footer_to_previous": link_footer_to_previous,
        }
        provided = {k: v for k, v in bool_args.items() if v is not None}
        if not provided:
            raise InvalidArgumentError("至少提供一个页眉页脚开关参数")
        for name, val in provided.items():
            if type(val) is not bool:
                raise InvalidArgumentError(name + " 必须是布尔值")
        self._validate_section(section)
        if section == 0 and (
            link_header_to_previous is not None or link_footer_to_previous is not None
        ):
            raise InvalidArgumentError("第 0 节没有上一节，不能设置 link_to_previous")

        if different_first_page is not None:
            self._request(
                "header_footers.different_first",
                write=True,
                section_index=section + 1,
                enabled=different_first_page,
            )
        if different_odd_even is not None:
            self._request(
                "header_footers.different_odd_even",
                write=True,
                enabled=different_odd_even,
            )
        if link_header_to_previous is not None:
            self._request(
                "header_footers.header_link_previous",
                write=True,
                section_index=section + 1,
                header_footer_type=_KIND[kind],
                enabled=link_header_to_previous,
            )
        if link_footer_to_previous is not None:
            self._request(
                "header_footers.footer_link_previous",
                write=True,
                section_index=section + 1,
                header_footer_type=_KIND[kind],
                enabled=link_footer_to_previous,
            )

    def set_page_number(
        self,
        *,
        section: int = 0,
        location: PageNumberLocation = "footer",
        kind: HeaderFooterKind = "default",
        alignment: PageNumberAlignment = "center",
        style: PageNumberStyle | None = None,
        prefix: str | None = None,
        suffix: str | None = None,
        replace: bool = True,
        restart_from: int | None = None,
        isolate_section: bool = True,
    ) -> None:
        """在指定节的页脚或页眉插入页码，可选编号样式、自定义前后缀及分节起始页码。"""
        if location not in ("footer", "header"):
            raise InvalidArgumentError("location 必须为 footer 或 header")
        if not isinstance(kind, str) or kind not in _KIND:
            raise InvalidArgumentError("kind 必须为 default/first/even")
        if alignment not in _PAGE_NUMBER_ALIGNMENTS:
            raise InvalidArgumentError("alignment 必须为 left/center/right")
        if style is not None and (not isinstance(style, str) or style not in _PAGE_NUMBER_STYLES):
            raise InvalidArgumentError(
                "无效的页码样式，可选：" + ", ".join(_PAGE_NUMBER_STYLES)
            )
        if prefix is not None:
            _text(prefix, "prefix")
        if suffix is not None:
            _text(suffix, "suffix")
        if type(replace) is not bool:
            raise InvalidArgumentError("replace 必须是布尔值")
        if type(isolate_section) is not bool:
            raise InvalidArgumentError("isolate_section 必须是布尔值")
        if restart_from is not None:
            _nonnegative_int(restart_from, "restart_from")

        count = self._validate_section(section)
        kind_code = _KIND[kind]

        if isolate_section:
            if section + 1 < count:
                self._request(
                    f"header_footers.{location}_link_previous",
                    write=True,
                    section_index=section + 2,
                    header_footer_type=kind_code,
                    enabled=False,
                )
            if section > 0:
                self._request(
                    f"header_footers.{location}_link_previous",
                    write=True,
                    section_index=section + 1,
                    header_footer_type=kind_code,
                    enabled=False,
                )

        has_custom = prefix is not None or suffix is not None
        # 先插标准页码并设置 style，再套自定义前后缀：custom 会替换为 PAGE 域，
        # 之后再调 page_number_style 会报 page number not found。
        if not has_custom or style is not None:
            self._request(
                f"header_footers.{location}_page_number",
                write=True,
                section_index=section + 1,
                header_footer_type=kind_code,
                alignment=alignment,
            )
            if style is not None:
                self._request(
                    "header_footers.page_number_style",
                    write=True,
                    section_index=section + 1,
                    header_footer_type=kind_code,
                    value=_PAGE_NUMBER_STYLES[style],
                )
        if has_custom:
            self._request(
                f"header_footers.{location}_page_number_custom",
                write=True,
                verb="update",
                section_index=section + 1,
                header_footer_type=kind_code,
                text_prefix=prefix or "",
                text_suffix=suffix or "",
                alignment=alignment,
                replace=replace,
            )

        if restart_from is not None:
            js_code = _restart_page_number_js(section + 1, location, kind_code, restart_from)
            exec_jsapi(self._identity, js_code, write=True)

    def remove_header_footer(
        self,
        *,
        section: int = 0,
        location: PageNumberLocation = "footer",
        kind: HeaderFooterKind = "default",
    ) -> None:
        """移除指定节的页脚或页眉（含其中的页码）。"""
        if location not in ("footer", "header"):
            raise InvalidArgumentError("location 必须为 footer 或 header")
        if not isinstance(kind, str) or kind not in _KIND:
            raise InvalidArgumentError("kind 必须为 default/first/even")
        self._validate_section(section)
        self._request(
            f"header_footers.{location}_remove",
            write=True,
            section_index=section + 1,
            header_footer_type=_KIND[kind],
        )
