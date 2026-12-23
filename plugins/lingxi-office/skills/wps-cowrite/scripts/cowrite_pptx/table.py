"""Table：表格形状的单元格、行、列。行列号从 1 开始。"""

from __future__ import annotations

import re
from typing import Any, Sequence

from . import _args as A
from ._errors import PptxArgError
from ._script import UNDEF, Value


class Table:
    def __init__(self, shape: Any) -> None:
        self.shape = shape
        self._s = shape._s

    def _rc(self, value: Any, what: str) -> Any:
        return A.num(value, what, lo=1, integer=True)

    def cells(self) -> Value:
        """读成二维文本数组。"""

        return self._s.get(self._s.call("tableData", self.shape, 0), "table.cells")

    def set_cells(self, data: Sequence[Sequence[Any]], r: int = 1, c: int = 1) -> "Table":
        """从 (r, c) 起写入二维数据 data；None 表示跳过该格。"""

        if not isinstance(data, (list, tuple)) or not data or not all(isinstance(x, (list, tuple)) for x in data):
            raise PptxArgError("set_cells 的 data 须为二维列表，如 [['a', 'b'], ['c', None]]")
        cells = [[v if v is None or A.lazy(v) else str(v) for v in row] for row in data]
        self._s.do(self._s.call("setCells", self.shape, cells, {"r": self._rc(r, "set_cells 的 r"), "c": self._rc(c, "set_cells 的 c")}),
                   "table.set_cells")
        return self

    def set_cell(self, r: int, c: int, value: Any) -> "Table":
        """写入第 r 行第 c 列（从 1 开始）。"""

        cell = {"r": self._rc(r, "set_cell 的 r"), "c": self._rc(c, "set_cell 的 c"), "v": value if A.lazy(value) else str(value)}
        self._s.do(self._s.call("setCells", self.shape, [cell]), "table.set_cell")
        return self

    def merge(self, r1: int, c1: int, r2: int, c2: int) -> "Table":
        """合并 (r1, c1) 到 (r2, c2)；被合并单元格的文字会拼接到一起。"""

        args = [self._rc(v, "merge 的行列号") for v in (r1, c1, r2, c2)]
        self._s.do(self._s.call("merge", self.shape, *args), "table.merge")
        return self

    def merged_ranges(self) -> Value:
        """查询当前表格的合并单元格区间列表 [{'r1', 'c1', 'r2', 'c2'}]，行列号从 1 开始。"""

        return self._s.get(self._s.call("mergedRanges", self.shape), "table.merged_ranges")

    def unmerge(self, r: int, c: int, rows: int | None = None, cols: int | None = None) -> "Table":
        """拆分 (r, c) 处的合并单元格；省略 rows/cols 时自动按原合并区间拆回单格。"""

        nr = UNDEF if rows is None else self._rc(rows, "unmerge 的 rows")
        nc = UNDEF if cols is None else self._rc(cols, "unmerge 的 cols")
        self._s.do(self._s.call("unmergeCell", self.shape, self._rc(r, "unmerge 的 r"), self._rc(c, "unmerge 的 c"), nr, nc), "table.unmerge")
        return self

    def _lines(self, value: Any, what: str) -> Any:
        """行、列选择 → JS：None 全部；'odd' / 'even'；否则 {segs: [[起, 止或 None], ...]}。"""

        if value is None or value in ("odd", "even"):
            return value
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise PptxArgError("style 的 %s 写整数或字符串，如 2、'2-4'、'2-'、'1,3,5'、'odd'，实际是 %r" % (what, value))
        if isinstance(value, int):
            n = self._rc(value, "style 的 %s" % what)
            return {"segs": [[n, n]]}
        segs = []
        for part in value.split(","):
            m = re.match(r"^\s*(\d+)\s*(-\s*(\d*)\s*)?$", part)
            if not m:
                raise PptxArgError("style 的 %s 写成 '2-4'（第 2 到 4）、'2-'（第 2 到最后）、'1,3,5'，实际是 %r" % (what, value))
            lo = self._rc(int(m.group(1)), "style 的 %s" % what)
            hi = lo if m.group(2) is None else (int(m.group(3)) if m.group(3) else None)
            if hi is not None and hi < lo:
                raise PptxArgError("style 的 %s 终点不能小于起点：%r" % (what, value))
            segs.append([lo, hi])
        return {"segs": segs}

    def style(self, rows: Any = None, cols: Any = None, fill: str | None = None, border: Any = None,
              valign: str | None = None, **style: Any) -> "Table":
        """设置一片单元格的样式，没给的项不改。rows / cols 选范围：省略为全部；2 为第 2 行（列）；'2-4' 为第 2 到 4；
        '2-' 为第 2 到最后；'1,3,5' 为指定几行（列），可混写 '1,3-5'；'odd' / 'even' 为奇数 / 偶数行（列）。两者取交集。
        fill='#RRGGBB' 纯色底，'transparent' 透明（去掉文档表格样式的表头色、隔行色）；
        border={'color', 'weight', 'sides'} 四边或指定边（top/left/bottom/right）的边框，'none' 去掉四边边框；
        valign='top'/'middle'/'bottom'；其余同 shape.style（font、size、color、bold、align、inset 等）。"""

        sel = {"rows": self._lines(rows, "rows"), "cols": self._lines(cols, "cols")}
        o: dict[str, Any] = {}
        if fill is not None:
            o["fill"] = "transparent" if fill == "transparent" else A.color(fill, "style 的 fill（或 'transparent'）")
        if border is not None:
            if border == "none":
                o["border"] = "none"
            elif not isinstance(border, dict):
                raise PptxArgError("style 的 border 写 {'color': ..., 'weight': ..., 'sides': [...]} 或 'none'，实际是 %r" % (border,))
            else:
                bd = A.options(border, {"color": "color", "weight": "weight", "sides": "sides"}, "style 的 border")
                sides = bd.get("sides", ["top", "left", "bottom", "right"])
                if isinstance(sides, str):
                    sides = [sides]
                if not isinstance(sides, (list, tuple)) or not sides:
                    raise PptxArgError("style 的 border.sides 须为 top/left/bottom/right 组成的列表，实际是 %r" % (sides,))
                o["border"] = {
                    "color": A.color(bd.get("color", "#BFBFBF"), "style 的 border.color"),
                    "weight": A.num(bd.get("weight", 1), "style 的 border.weight", lo=0.25, hi=20),
                    "sides": [A.choice(s, ("top", "left", "bottom", "right"), "style 的 border.sides") for s in sides],
                }
        if valign is not None:
            o["valign"] = A.choice(valign, A.V_ALIGN, "style 的 valign")
        st = A.style(style, "table.style")
        if st:
            o["text"] = st
        if not o:
            raise PptxArgError("table.style 至少给出一项：fill、border、valign 或文字样式")
        self._s.do(self._s.call("styleCells", self.shape, sel, o), "table.style")
        return self

    def _line(self, axis: str, method: str, label: str, *args: Any) -> "Table":
        self._s.do("%s.%s" % (self._s.call(axis, self.shape), self._s.call(method, *args)), label)
        return self

    def add_row(self, before: int | None = None) -> "Table":
        """在第 before 行前插入一行；省略则追加到末尾。"""

        return self._line("rows", "add", "table.add_row", UNDEF if before is None else self._rc(before, "add_row 的 before"))

    def del_row(self, n: int) -> "Table":
        """删除第 n 行。"""

        return self._line("rows", "del", "table.del_row", self._rc(n, "del_row 的行号"))

    def row_height(self, n: int, h: float) -> "Table":
        """设置第 n 行行高（磅）。"""

        return self._line("rows", "height", "table.row_height", self._rc(n, "row_height 的行号"), A.num(h, "行高", lo=1))

    def add_col(self, before: int | None = None) -> "Table":
        """在第 before 列前插入一列；省略则追加到末尾（新列不继承格式）。"""

        return self._line("cols", "add", "table.add_col", UNDEF if before is None else self._rc(before, "add_col 的 before"))

    def del_col(self, n: int) -> "Table":
        """删除第 n 列。"""

        return self._line("cols", "del", "table.del_col", self._rc(n, "del_col 的列号"))

    def col_width(self, n: int, w: float) -> "Table":
        """设置第 n 列列宽（磅）。"""

        return self._line("cols", "width", "table.col_width", self._rc(n, "col_width 的列号"), A.num(w, "列宽", lo=1))
