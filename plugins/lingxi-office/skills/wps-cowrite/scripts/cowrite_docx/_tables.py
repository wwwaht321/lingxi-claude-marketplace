"""1.1 表格结构与内容读写封装（所有索引均从 0 开始）。"""

from __future__ import annotations

import functools
from contextlib import contextmanager
from typing import Any, Iterator, Sequence
from uuid import uuid4

from ._types import (
    CLIError,
    CapabilityError,
    InvalidArgumentError,
    TableInfo,
    _int,
    _nonnegative_int,
    _positive_int,
    _text,
    _validate_nonempty_sequence,
)


def _cell_text(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return raw.replace("\r\n", "\n").replace("\r", "\n").rstrip("\x07")


class TablesMixin:
    """挂载到 Document 上的表格操作方法。"""

    def _table_dimensions(self, table_index: int) -> tuple[int, int]:
        _nonnegative_int(table_index, "table_index")
        count = self.table_count()
        if table_index >= count:
            raise InvalidArgumentError("table_index 表格索引超界")
        return self._query_table_dimensions(table_index)

    def _query_table_dimensions(self, table_index: int) -> tuple[int, int]:
        data = self._request("tables.dimensions", table_index=table_index + 1)
        rows, cols = _int(data.get("rows")), _int(data.get("cols"))
        if rows is None or cols is None or rows < 1 or cols < 1:
            raise CLIError("CLI 未提供有效的表格行列尺寸")
        return rows, cols

    def table_count(self) -> int:
        """查询文档中的表格总数。"""
        return self._count("tables.count")

    def read_table(self, table_index: int) -> TableInfo:
        """读取指定表格的维度及各行单元格文本；table_index 从 0 开始。"""
        rows, cols = self._table_dimensions(table_index)

        def query_row(row_1based: int) -> tuple[str, ...]:
            data = self._request("tables.row_content", table_index=table_index + 1, row=row_1based)
            items = data.get("cells")
            if not isinstance(items, list):
                return ()
            return tuple(_cell_text(item.get("text")) if isinstance(item, dict) else "" for item in items)

        row_values = self._parallel([functools.partial(query_row, r) for r in range(1, rows + 1)])
        return TableInfo(index=table_index, rows=rows, cols=cols, cells=tuple(row_values))

    @contextmanager
    def _table_anchor(self, start: int, text: str) -> Iterator[str]:
        # heading_table 按子串取首个匹配。只有唯一命中目标段首时才直接用原文。
        key = text[:80].rstrip()
        if key and not key[0].isspace():
            hits = self.find(key)
            if len(hits) == 1 and hits[0].start == start:
                yield key
                return

        # 重复或空白段只临时插入一段行内文字，不拆段、不覆盖已有文字。
        marker = "Cowrite" + uuid4().hex
        inserted = False
        try:
            self._update_range_text(start, start, marker)
            inserted = True
            hits = self.find(marker)
            if len(hits) != 1 or hits[0].start != start:
                raise CapabilityError("无法唯一定位建表段落")
            yield marker
        finally:
            # 插表改变字符偏移。只删除重新查到且内容完全一致的标记。
            self._remove_table_marker(marker, inserted)

    def _remove_table_marker(self, marker: str, inserted: bool) -> None:
        hits = self.find(marker)
        if not hits and not inserted:
            return  # 标记未写入，保留原始写入异常。
        if len(hits) != 1:
            raise CLIError(f"无法确认临时建表标记的位置，请检查 {marker}")
        hit = hits[0]
        current = self._request(
            "texts.content", scope="ranges", verb="query", begin=hit.start, end=hit.end
        ).get("content")
        if current != marker:
            raise CLIError(f"临时建表标记已变化，请检查 {marker}")
        self._update_range_text(hit.start, hit.end, "")

    def _table_at_offset(self, start: int, count: int) -> int:
        # heading_table 可能返回空对象。按正文顺序二分查找，不能假定新表是最后一张。
        lo, hi = 0, count
        while lo < hi:
            mid = (lo + hi) // 2
            begin = _int(self._request("tables.range", table_index=mid + 1).get("begin"))
            if begin is None:
                raise CLIError("无法读取表格范围")
            if begin == start:
                return mid
            if begin < start:
                lo = mid + 1
            else:
                hi = mid
        raise CLIError("目标位置未找到新表，请核对文档，勿重复建表")

    def create_table(
        self,
        rows: int,
        cols: int,
        *,
        before: int | None = None,
        after: int | None = None,
        headers: Sequence[str] | None = None,
        data: Sequence[Sequence[str]] | None = None,
        caption: str | None = None,
        borders: bool = True,
    ) -> TableInfo:
        """在指定正文段落前或后建表，省略位置时追加到文末。段落索引从 0 开始。"""
        _positive_int(rows, "rows")
        _positive_int(cols, "cols")
        if before is not None and after is not None:
            raise InvalidArgumentError("before 和 after 不能同时指定")
        if before is not None:
            _nonnegative_int(before, "before")
        if after is not None:
            _nonnegative_int(after, "after")
        if type(borders) is not bool:
            raise InvalidArgumentError("borders 必须是布尔值")

        full_data: dict[str, Any] = {"enable_borders": borders}
        if caption is not None:
            full_data["caption"] = _text(caption, "caption", empty=False)
        if headers is not None:
            seq = _validate_nonempty_sequence(headers, "headers")
            if len(seq) != cols:
                raise InvalidArgumentError("headers 列数必须等于 cols")
            full_data["headers"] = [_text(item, "headers 元素") for item in seq]
        parsed_rows = []
        if data is not None:
            if isinstance(data, (str, bytes)) or not isinstance(data, Sequence):
                raise InvalidArgumentError("data 必须为二维字符串列表")
            for row_item in data:
                if isinstance(row_item, (str, bytes)) or not isinstance(row_item, Sequence):
                    raise InvalidArgumentError("data 的每一行必须为字符串序列")
                if len(row_item) != cols:
                    raise InvalidArgumentError("data 每行列数必须等于 cols")
                parsed_rows.append({"cells": [_text(cell, "单元格文字") for cell in row_item]})
        missing = rows - int(headers is not None) - len(parsed_rows)
        if missing < 0:
            raise InvalidArgumentError("headers 与 data 的总行数超过 rows")
        # 完整建表接口会按实际提交的数据行数创建表格。
        parsed_rows.extend({"cells": [""] * cols} for _ in range(missing))
        if parsed_rows:
            full_data["rows"] = parsed_rows

        target = before
        if after is not None:
            count = self.count()
            if after >= count:
                raise InvalidArgumentError("after 段落索引超界")
            if after + 1 < count:
                target = after + 1
        old_count = self.table_count()
        offset = None
        if target is None:
            self._request("tables.table_full", write=True, rows=rows, cols=cols, full_data=full_data)
        else:
            span, text, _ = self._paragraph_for_edit(target)
            if caption is not None:
                # heading_table 的 caption 会拼进锚点正文，先单独插入表题段落。
                if "\r" in caption or "\n" in caption:
                    raise InvalidArgumentError("定位建表只接受单行表题")
                self.insert(caption, before=target)
                full_data.pop("caption")
                span, anchor_text, _ = self._paragraph_for_edit(target + 1)
                if anchor_text != text or self._paragraph_text(target) != caption + "\r":
                    raise CLIError("表题写入后段落发生变化，已停止建表，请核对文档")
            offset = span.start
            with self._table_anchor(span.start, text) as key:
                self._request(
                    "headings.heading_table", write=True, heading_text=key, position="HEADING_BEFORE",
                    rows=rows, cols=cols, table_full_data=full_data,
                )
        new_count = self.table_count()
        if new_count != old_count + 1:
            raise CLIError("建表后表格总数与预期不符，请核对文档，勿重复建表")
        index = old_count if offset is None else self._table_at_offset(offset, new_count)
        actual_rows, actual_cols = self._query_table_dimensions(index)
        if (actual_rows, actual_cols) != (rows, cols):
            raise CLIError(f"新表实际为 {actual_rows}×{actual_cols}，与预期不符，请勿重复建表")
        return TableInfo(index=index, rows=actual_rows, cols=actual_cols)

    def update_table_cell(self, table_index: int, row: int, col: int, text: str) -> None:
        """更新指定单元格文字；table_index / row / col 均从 0 开始，text='' 清空内容。"""
        _nonnegative_int(row, "row")
        _nonnegative_int(col, "col")
        _text(text, "单元格文字")
        rows, cols = self._table_dimensions(table_index)
        if row >= rows:
            raise InvalidArgumentError("row 行索引超界")
        if col >= cols:
            raise InvalidArgumentError("col 列索引超界")
        if text == "":
            self._request(
                "tables.cell_content",
                write=True,
                verb="delete",
                table_index=table_index + 1,
                row=row + 1,
                col=col + 1,
            )
            return
        self._request(
            "tables.cell_content",
            write=True,
            verb="update",
            table_index=table_index + 1,
            row=row + 1,
            col=col + 1,
            text=text,
        )

    def update_table_row(
        self,
        table_index: int,
        row: int,
        values: Sequence[str],
        *,
        start_col: int = 0,
    ) -> None:
        """批量写入指定行的连续单元格文字；row 与 start_col 均从 0 开始。"""
        _nonnegative_int(row, "row")
        _nonnegative_int(start_col, "start_col")
        seq = _validate_nonempty_sequence(values, "values")
        texts = [_text(item, "单元格文字") for item in seq]
        rows, cols = self._table_dimensions(table_index)
        if row >= rows:
            raise InvalidArgumentError("row 行索引超界")
        if start_col + len(texts) > cols:
            raise InvalidArgumentError("写入列范围超出表格列数")
        for offset, cell_text in enumerate(texts):
            col_1based = start_col + offset + 1
            if cell_text == "":
                self._request(
                    "tables.cell_content",
                    write=True,
                    verb="delete",
                    table_index=table_index + 1,
                    row=row + 1,
                    col=col_1based,
                )
            else:
                self._request(
                    "tables.cell_content",
                    write=True,
                    verb="update",
                    table_index=table_index + 1,
                    row=row + 1,
                    col=col_1based,
                    text=cell_text,
                )

    def insert_table_row(
        self,
        table_index: int,
        *,
        after: int | None = None,
        before: int | None = None,
        values: Sequence[str] | None = None,
    ) -> int:
        """插入表格行并返回新行 0-based 索引；省略位置时追加到表尾，可选同时填充该行文字。"""
        if before is not None and after is not None:
            raise InvalidArgumentError("before 和 after 不能同时指定")
        rows, cols = self._table_dimensions(table_index)
        texts: list[str] | None = None
        if values is not None:
            seq = _validate_nonempty_sequence(values, "values")
            if len(seq) > cols:
                raise InvalidArgumentError("values 长度超出表格列数")
            texts = [_text(item, "单元格文字") for item in seq]

        if before is not None:
            _nonnegative_int(before, "before")
            if before >= rows:
                raise InvalidArgumentError("before 行索引超界")
            anchor, position, new_index = before, "before", before
        elif after is not None:
            _nonnegative_int(after, "after")
            if after >= rows:
                raise InvalidArgumentError("after 行索引超界")
            anchor, position, new_index = after, "after", after + 1
        else:
            anchor, position, new_index = rows - 1, "after", rows

        self._request(
            "tables.row_insert",
            write=True,
            table_index=table_index + 1,
            row=anchor + 1,
            position=position,
        )
        if texts is not None:
            self.update_table_row(table_index, new_index, texts)
        return new_index

    def delete_table_row(self, table_index: int, row: int) -> None:
        """删除指定表格行；table_index 与 row 均从 0 开始。"""
        _nonnegative_int(row, "row")
        rows, _ = self._table_dimensions(table_index)
        if row >= rows:
            raise InvalidArgumentError("row 行索引超界")
        self._request("tables.row", write=True, table_index=table_index + 1, row=row + 1)

    def insert_table_column(
        self,
        table_index: int,
        *,
        after: int | None = None,
        before: int | None = None,
        values: Sequence[str] | None = None,
    ) -> int:
        """插入表格列并返回新列 0-based 索引；省略位置时追加到最右侧，可选同时填充该列文字。"""
        if before is not None and after is not None:
            raise InvalidArgumentError("before 和 after 不能同时指定")
        rows, cols = self._table_dimensions(table_index)
        texts: list[str] | None = None
        if values is not None:
            seq = _validate_nonempty_sequence(values, "values")
            if len(seq) > rows:
                raise InvalidArgumentError("values 长度超出表格行数")
            texts = [_text(item, "单元格文字") for item in seq]

        if before is not None:
            _nonnegative_int(before, "before")
            if before >= cols:
                raise InvalidArgumentError("before 列索引超界")
            anchor, position, new_index = before, "before", before
        elif after is not None:
            _nonnegative_int(after, "after")
            if after >= cols:
                raise InvalidArgumentError("after 列索引超界")
            anchor, position, new_index = after, "after", after + 1
        else:
            anchor, position, new_index = cols - 1, "after", cols

        self._request(
            "tables.column_insert",
            write=True,
            table_index=table_index + 1,
            col=anchor + 1,
            position=position,
        )
        if texts is not None:
            for row_idx, cell_text in enumerate(texts):
                self.update_table_cell(table_index, row_idx, new_index, cell_text)
        return new_index

    def delete_table_column(self, table_index: int, col: int) -> None:
        """删除指定表格列；table_index 与 col 均从 0 开始。"""
        _nonnegative_int(col, "col")
        _, cols = self._table_dimensions(table_index)
        if col >= cols:
            raise InvalidArgumentError("col 列索引超界")
        self._request("tables.column", write=True, table_index=table_index + 1, col=col + 1)

    def merge_table_cells(
        self,
        table_index: int,
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
    ) -> None:
        """合并矩形区域内的单元格（含起止行列，所有索引从 0 开始）。"""
        _nonnegative_int(start_row, "start_row")
        _nonnegative_int(start_col, "start_col")
        _nonnegative_int(end_row, "end_row")
        _nonnegative_int(end_col, "end_col")
        if end_row < start_row or end_col < start_col:
            raise InvalidArgumentError("结束行列不能小于起始行列")
        if start_row == end_row and start_col == end_col:
            raise InvalidArgumentError("合并区域至少需要包含两个单元格")
        rows, cols = self._table_dimensions(table_index)
        if end_row >= rows or end_col >= cols:
            raise InvalidArgumentError("合并区域超出表格行列范围")
        self._request(
            "tables.cell_merge",
            write=True,
            table_index=table_index + 1,
            start_row=start_row + 1,
            start_col=start_col + 1,
            end_row=end_row + 1,
            end_col=end_col + 1,
        )

    def split_table_cell(
        self,
        table_index: int,
        row: int,
        col: int,
        *,
        rows: int = 1,
        cols: int = 1,
    ) -> None:
        """将指定单元格拆分为 rows 行 cols 列；table_index / row / col 从 0 开始。"""
        _nonnegative_int(row, "row")
        _nonnegative_int(col, "col")
        _positive_int(rows, "rows")
        _positive_int(cols, "cols")
        if rows == 1 and cols == 1:
            raise InvalidArgumentError("拆分后的行列乘积必须大于 1")
        total_rows, total_cols = self._table_dimensions(table_index)
        if row >= total_rows or col >= total_cols:
            raise InvalidArgumentError("目标单元格索引超界")
        self._request(
            "tables.cell_split",
            write=True,
            table_index=table_index + 1,
            row=row + 1,
            col=col + 1,
            num_rows=rows,
            num_cols=cols,
        )
